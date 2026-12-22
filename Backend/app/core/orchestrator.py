"""ลำดับงานของหนึ่งข้อความ: agent หลัก -> auth กลาง -> sub agent -> ตรวจคำตอบ

    ข้อความจากระบบ (widget)
      │ 1. agent หลักเลือก sub agent (router)
      │ 2. ขอ token ของระบบนั้น: ระบบที่ฝัง widget ใช้ session ในหน้าเว็บ / ระบบอื่นใช้ token ที่ผูกไว้ (vault)
      │    ยังไม่ผูก -> ตอบ link_required ให้ widget แสดงฟอร์มล็อกอินระบบนั้น
      │ 3. sub agent วนเรียกเครื่องมือ (native / openapi) ภายใต้กฎความปลอดภัยของแกนกลาง
      ▼ 4. ตอบกลับ + งานรอยืนยัน (ถ้ามี) สถานะระหว่างทางส่งผ่าน WebSocket hub
"""
import asyncio
import hashlib
import logging
import uuid

from app.auth import vault
from app.core import llm
from app.core.router import route
from app.errors import AuditUnavailable, OutcomeUnknown
from app.schemas import AgentInfo, ChatResponse, ConfirmResponse
from app.services import audit, bridge, pending
from app.services.turns import owner_of
from app.subagent import registry
from app.subagent.base import AgentCtx, SubAgent
from app.subagent.toolset import SYSTEM_NOTE, SubAgentToolset, execute_confirmed

log = logging.getLogger("assistant")

MAX_HISTORY = 20
MAX_SEEN_IDS = 5000


class _Session:
    def __init__(self):
        self.history: list[dict] = []
        self.last_agent: str | None = None
        self.seen_ids: dict[str, set[str]] = {}   # ต่อ sub agent: id ที่เคยอ่านเจอ (กันโมเดลเดา id)
        self.named: dict[str, dict[str, set[str]]] = {}   # ต่อ sub agent: ชื่อรายการ -> id ของมัน


_sessions: dict[str, _Session] = {}


def _session_key(tenant_id: str, user_token: str, session_id: str) -> str:
    # ผูก session กับ client+ผู้ใช้ คนอื่นที่รู้ session_id จึงอ่านประวัติหรือ id ที่เห็นไม่ได้
    return hashlib.sha256(f"{tenant_id}:{user_token}:{session_id}".encode()).hexdigest()


def agent_info(agent: SubAgent, tenant_id: str, owner: str) -> AgentInfo:
    host = registry.host_agent(tenant_id)
    linked = (not agent.requires_auth) or agent.name == host or vault.get(owner, agent.name) is not None
    return AgentInfo(name=agent.name, title=agent.title, linked=linked,
                     can_login=agent.login_cfg is not None, examples=list(agent.examples))


def make_ctx(agent: SubAgent, tenant_id: str, user_token: str, user_msg: str = "") -> AgentCtx | None:
    """เตรียมบริบทของ sub agent: token มาจากไหน และเรียก API ทางไหน
    คืน None ถ้าต้องผูกบัญชีระบบนี้ก่อน"""
    owner = owner_of(tenant_id, user_token)
    if agent.name == registry.host_agent(tenant_id):
        # ระบบที่ฝัง widget: ใช้ token ของหน้าเว็บ และถ้ามี bridge ให้หน้าเว็บเรียก API เอง (cookie httpOnly)
        return AgentCtx(agent=agent, tenant_id=tenant_id, owner=owner, token=user_token,
                        user_msg=user_msg, via_browser=bridge.current() is not None, is_host=True)
    token = vault.get(owner, agent.name) or ""
    if agent.requires_auth and not token:
        return None
    return AgentCtx(agent=agent, tenant_id=tenant_id, owner=owner, token=token, user_msg=user_msg)


async def chat(tenant_id: str, user_token: str, message: str,
               session_id: str | None = None) -> ChatResponse:
    session_id = session_id or str(uuid.uuid4())
    key = _session_key(tenant_id, user_token, session_id)
    sess = _sessions.setdefault(key, _Session())
    owner = owner_of(tenant_id, user_token)

    candidates = registry.agents_for(tenant_id)
    if len(candidates) > 1:
        await bridge.emit(owner, {"type": "status", "text": "กำลังพิจารณาว่าเป็นงานของระบบไหน"})
    r = await route(message, candidates, sess.last_agent)
    agent = r.agent
    log.info("ROUTE agent=%s how=%s", agent.name, r.how)
    await bridge.emit(owner, {"type": "status", "agent": agent.name,
                              "text": f"ส่งให้ผู้ช่วยของ {agent.title}"})

    ctx = make_ctx(agent, tenant_id, user_token, message)
    if ctx is None:
        info = agent_info(agent, tenant_id, owner)
        how = "ล็อกอินในกล่องด้านล่าง" if info.can_login else "ติดต่อผู้ดูแลระบบ"
        return ChatResponse(
            session_id=session_id, agent=agent.name, agent_title=agent.title, link_required=info,
            reply=f"งานนี้ต้องใช้ระบบ “{agent.title}” ซึ่งคุณยังไม่ได้ผูกบัญชีกับผู้ช่วย กรุณา{how} แล้วสั่งใหม่อีกครั้ง")

    seen = sess.seen_ids.setdefault(agent.name, set())
    named = sess.named.setdefault(agent.name, {})
    if len(seen) > MAX_SEEN_IDS:
        seen.clear()
        named.clear()
    toolset = SubAgentToolset(agent, seen, named)

    reply = await llm.run_tools(sess.history, message, toolset, ctx)
    if not reply:
        reply = ("กรุณากดยืนยันในหน้าจอเพื่อดำเนินการต่อ" if ctx.pending
                 else "ขออภัย ตอนนี้ยังตอบไม่ได้ ลองถามใหม่อีกครั้งนะคะ")
    # กันโมเดลพูดว่า "กดยืนยัน" ทั้งที่ไม่มีงานรอยืนยันจริง
    # บันทึกของระบบเขียนได้โดยระบบเท่านั้น (โมเดลเลียนแบบจากประวัติแชตได้)
    reply = SYSTEM_NOTE.sub("", reply).strip() or reply
    if ctx.pending is None and toolset.claims_confirm(reply):
        toolset.reject_reply(reply, ctx)
        reply = toolset.no_pending_reply
    # กันโมเดลอ้างว่าทำงานเขียน/ลบสำเร็จ ทั้งที่ยังไม่ได้ทำ (แก้ตัวแล้วยังผิด)
    elif toolset.check_reply(reply, ctx, message):
        toolset.reject_reply(reply, ctx)
        reply = toolset.false_success_reply

    sess.history = (sess.history + [{"role": "user", "content": message},
                                    {"role": "assistant", "content": reply}])[-MAX_HISTORY:]
    if ctx.pending is not None:
        pending.tag(ctx.pending.id, key)
    sess.last_agent = agent.name
    return ChatResponse(session_id=session_id, reply=reply, agent=agent.name,
                        agent_title=agent.title, pending_action=ctx.pending, actions=ctx.actions)


def _note(rec, text: str) -> None:
    """บันทึกผลของงานรอยืนยันลงบทสนทนาเดิม ข้อความถัดไปโมเดลจึงรู้ว่าข้อมูลในระบบเปลี่ยนแล้ว
    (การยืนยัน/ยกเลิกเกิดนอกแชต ถ้าไม่บันทึก โมเดลจะเห็นแค่ "กรุณากดยืนยัน" แล้วเข้าใจว่ายังไม่ได้ทำ)"""
    sess = _sessions.get(rec.session) if rec.session else None
    if sess is None:
        return
    note = f"(บันทึกจากระบบ: {text})"
    if sess.history and sess.history[-1]["role"] == "assistant":
        last = sess.history[-1]
        sess.history[-1] = {"role": "assistant", "content": f"{last['content']}\n\n{note}"}
    else:
        sess.history.append({"role": "assistant", "content": note})


async def confirm(rec, tenant_id: str, user_token: str) -> ConfirmResponse:
    """ทำงานที่ผู้ใช้กดยืนยัน ใน sub agent เจ้าของงาน (rec มาจาก pending.take แล้ว)
    audit: บันทึก confirmed ให้ได้ก่อนส่งให้ระบบ (ไม่ได้ = ไม่ส่ง) แล้วบันทึกผล succeeded / failed / unknown
    (บันทึกผลไม่ได้ ไม่เปลี่ยนสิ่งที่ผู้ใช้เห็น เพราะระบบทำรายการไปแล้วจริง)"""
    agent = registry.get_agent(rec.agent)
    who = {**audit.of_pending(rec), "scrub": (user_token,)}
    try:
        audit.record("confirmed", **who)
    except AuditUnavailable:
        _note(rec, f"ผู้ใช้กดยืนยัน “{rec.summary}” แต่ระบบบันทึกประวัติไม่ได้ จึงยังไม่ได้ทำ ยังไม่มีการเปลี่ยนแปลง")
        raise
    ctx = make_ctx(agent, tenant_id, user_token)
    if ctx is None:
        audit.record_quietly("failed", detail="บัญชีของระบบนี้หมดอายุหรือถูกยกเลิกการผูก ไม่ได้ส่งให้ระบบ", **who)
        _note(rec, f"ผู้ใช้กดยืนยัน “{rec.summary}” แต่ทำไม่ได้เพราะบัญชี {agent.title} หมดอายุ ยังไม่มีการเปลี่ยนแปลง")
        raise PermissionError(f"บัญชี {agent.title} หมดอายุหรือถูกยกเลิกการผูก กรุณาผูกบัญชีใหม่")
    try:
        message = await execute_confirmed(agent, rec, ctx)
    except (OutcomeUnknown, asyncio.CancelledError) as e:
        # ส่งไปแล้วแต่ไม่ได้ผล หรือเซิร์ฟเวอร์กำลังปิดระหว่างทำ: ไม่สรุปว่าสำเร็จหรือล้มเหลว
        audit.record_quietly("unknown", detail=str(e) or "งานถูกหยุดระหว่างทำ ระบบอาจทำรายการนี้ไปแล้ว", **who)
        _note(rec, f"ผู้ใช้กดยืนยัน “{rec.summary}” แต่ไม่ได้รับผลจากระบบ อาจทำไปแล้วหรือยังไม่ได้ทำ "
                   "ต้องอ่านข้อมูลล่าสุดก่อนตอบหรือทำซ้ำ")
        raise
    except Exception as e:
        audit.record_quietly("failed", detail=f"{type(e).__name__}: {e}", **who)
        _note(rec, f"ผู้ใช้กดยืนยัน “{rec.summary}” แต่ระบบทำไม่สำเร็จ: {e}")
        raise
    audit.record_quietly("succeeded", detail=message, **who)
    _note(rec, f"ผู้ใช้กดยืนยันแล้ว และ{message} ข้อมูลในระบบเปลี่ยนไปแล้ว "
               "ข้อมูลที่อ่านไว้ก่อนหน้านี้ในบทสนทนาไม่เป็นปัจจุบัน")
    log.info("CONFIRMED agent=%s tool=%s risk=%s tenant=%s args=%s",
             rec.agent, rec.tool, rec.risk, rec.tenant_id, audit.redact(rec.args, (user_token,)))
    return ConfirmResponse(message=message, agent=agent.name, actions=ctx.actions)


def cancel(action_id: str, tenant_id: str, user_token: str) -> bool:
    """ผู้ใช้กดยกเลิกงานที่รอยืนยัน: ไม่ทำ และบันทึกลงบทสนทนาว่ายกเลิกแล้ว"""
    rec = pending.take(action_id, tenant_id, user_token)
    if rec is None:
        return False
    audit.record_quietly("cancelled", scrub=(user_token,), **audit.of_pending(rec))
    _note(rec, f"ผู้ใช้กดยกเลิก “{rec.summary}” ไม่มีการเปลี่ยนแปลง")
    return True


async def link(tenant_id: str, user_token: str, agent_name: str, username: str, password: str) -> AgentInfo:
    """auth กลาง: ล็อกอินระบบหนึ่งด้วยบัญชีของผู้ใช้ แล้วเก็บ token ไว้ให้ sub agent ใช้"""
    agent = registry.get_agent(agent_name)
    if agent_name not in {a.name for a in registry.agents_for(tenant_id)}:
        raise KeyError(f"client นี้ใช้ระบบ {agent_name} ไม่ได้")
    owner = owner_of(tenant_id, user_token)
    token = await agent.login(username, password)
    vault.put(owner, agent.name, token)
    log.info("LINKED agent=%s tenant=%s", agent.name, tenant_id)
    return agent_info(agent, tenant_id, owner)


def agents_status(tenant_id: str, user_token: str) -> list[AgentInfo]:
    owner = owner_of(tenant_id, user_token)
    return [agent_info(a, tenant_id, owner) for a in registry.agents_for(tenant_id)]

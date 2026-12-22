"""Sub agent: ผู้ช่วยเฉพาะของระบบรอบข้าง 1 ระบบ (1:1)

แต่ละระบบมีเงื่อนไขต่างกัน เราจึงเขียน sub agent เองทีละระบบ ในโฟลเดอร์ agents/<ชื่อ>/
ภายใน sub agent ประกอบจากความสามารถ 3 แบบ (ใช้แบบใดก็ได้ หรือผสมกัน):

1. skill.md        ความรู้ (symmetric function) ใส่ใน prompt: โครงสร้างข้อมูล ศัพท์ ขั้นตอนที่ควรทำ
2. functions       native function: โค้ด Python ตายตัว เหมาะกับ API ที่คงที่/ต้องแปลงข้อมูลเยอะ
3. openapi         เอกสาร OpenAPI ให้ AI เรียนรู้ action เอง ถ้ามีมาก จะค้นผ่าน search_actions
                   แทนการส่งรายการทั้งหมด (ประหยัด token)

กฎความปลอดภัยทั้งหมด (ยืนยันก่อนเขียน/ลบ, ห้ามเดา id ฯลฯ) อยู่ที่แกนกลาง sub agent ไม่ต้องเขียนเอง
"""
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from app.config import BASE_DIR, HTTP_TIMEOUT
from app.errors import NotSupported, OutcomeUnknown, UpstreamError
from app.schemas import ActionStep, PendingAction
from app.services import bridge

# ต่อระบบไม่ติดตั้งแต่แรก: คำสั่งยังไม่ถูกส่งแน่นอน
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol)

log = logging.getLogger("assistant")

RISK_LEVELS = ("read", "write", "destructive")


@dataclass
class NativeFunction:
    """ฟังก์ชันที่เขียนด้วยโค้ด
    run(ctx, args) คืน str หรือข้อมูลที่แปลงเป็น JSON ได้
    risk = write/destructive: ไม่ถูกเรียกระหว่างแชต จะถูกเรียกหลังผู้ใช้กดยืนยันเท่านั้น
    summarize(args): ข้อความในกล่องยืนยัน (สร้างจากโค้ด ห้ามใช้ข้อความจากโมเดล)
    label: ชื่อสั้นที่ผู้ใช้อ่านเข้าใจ แสดงในรายการ action ของแชต (ไม่ใส่ = ใช้ name)"""
    name: str
    description: str
    input_schema: dict
    run: Callable[["AgentCtx", dict], Awaitable[Any]]
    risk: str = "read"
    summarize: Callable[[dict], str] | None = None
    label: str | None = None

    def __post_init__(self):
        if self.risk not in RISK_LEVELS:
            raise ValueError(f"risk ไม่ถูกต้อง: {self.name} -> {self.risk}")


@dataclass
class OpenAPI:
    """แหล่ง action จากเอกสาร OpenAPI 3 (JSON)
    spec: ชื่อไฟล์ในโฟลเดอร์ของ agent หรือ URL
    policy: blocked_tags / blocked / risk / labels / defaults / synonyms / not_ids (ดู app/openapi/spec.py)
    search_threshold: ถ้าจำนวน action มากกว่านี้ จะไม่ใส่รายการทั้งหมดใน prompt ให้โมเดลค้นด้วย search_actions"""
    spec: str
    policy: dict = field(default_factory=dict)
    search_threshold: int = 40


class Retry(str):
    """เหตุผลจาก hook check ที่โมเดลแก้เองได้ (เช่น พารามิเตอร์ไม่ครบหรืออ้างผิดส่วน)
    แกนกลางบอกให้โมเดลแก้แล้วเรียกใหม่ทันที ไม่ส่งไปให้ผู้ใช้ และไม่บันทึกเป็นงานที่ล้มเหลว
    คืน str ธรรมดา = เรื่องที่ผู้ใช้ต้องรู้หรือต้องตัดสินใจ (แกนกลางให้โมเดลบอกผู้ใช้ตามข้อความ)"""


class SubAgent:
    def __init__(
        self,
        name: str,
        title: str,
        description: str,
        *,
        keywords: tuple[str, ...] | list[str] = (),
        base_url: str = "",
        auth: dict | None = None,
        login: dict | Callable[["SubAgent", str, str], Awaitable[str]] | None = None,
        functions: list[NativeFunction] | tuple = (),
        openapi: OpenAPI | None = None,
        requires_auth: bool | None = None,
        max_rounds: int = 8,
        ui: "UiHook | None" = None,
        examples: tuple[str, ...] | list[str] = (),
        present: "PresentHook | None" = None,
        check: "CheckHook | None" = None,
        adapt: "AdaptHook | None" = None,
        summarize: "SummarizeHook | None" = None,
        prepare: "PrepareHook | None" = None,
        widget: dict | None = None,
    ):
        self.name = name
        self.title = title
        # ใช้โดย agent หลักตอนเลือกว่าข้อความนี้เป็นงานของระบบไหน
        self.description = description
        self.keywords = tuple(keywords)
        self.base_url = base_url.rstrip("/")
        self.auth = auth or {"type": "bearer"}
        self.login_cfg = login
        self.functions: dict[str, NativeFunction] = {f.name: f for f in functions}
        self.openapi = openapi
        # ต้องมี token ของระบบนี้ก่อนใช้งาน (ค่าเริ่มต้น: มี openapi หรือมีวิธีล็อกอิน)
        self.requires_auth = (bool(openapi or login) if requires_auth is None else requires_auth)
        self.max_rounds = max_rounds
        self.ui = ui
        # ขั้นตอนบนหน้าจอจากไฟล์ usecases.yaml ของระบบ (registry โหลดให้) ใช้เมื่อไม่มี hook ui
        self.usecases = None
        # ปรับผลการอ่านก่อนส่งให้โมเดล เช่น จัดข้อมูลที่ต้องจับคู่ id เองให้อยู่ในรูปที่อ่านตรง ๆ ได้
        self.present = present
        # ตรวจเงื่อนไขของระบบก่อนสร้างกล่องยืนยัน (ด้วยโค้ด ไม่ให้โมเดลตัดสินเอง) คืนเหตุผลถ้ายังทำไม่ได้
        self.check = check
        # แปลงผล API ดิบให้อยู่ในรูปที่แกนกลางเข้าใจ (เช่น ใส่ name ให้รายการที่ระบบไม่มีช่องชื่อ)
        self.adapt = adapt
        # รายละเอียดในกล่องยืนยันของ openapi action (ข้อความจากโค้ด แทนการแสดงพารามิเตอร์ดิบ)
        self.summarize = summarize
        # เติม/ปรับพารามิเตอร์ของงานเขียนด้วยโค้ด (ค่าจากระบบจริง) ก่อน check และกล่องยืนยัน
        # เช่น ช่องที่ระบบบังคับแต่โมเดลไม่ควรต้องเดา ค่าที่คืนคือสิ่งที่ผู้ใช้เห็นในกล่องยืนยันและถูกส่งจริง
        self.prepare = prepare
        # ตัวอย่างคำสั่งที่ widget แสดงให้ผู้ใช้ลองพิมพ์ (แกนกลางไม่รู้ว่าแต่ละระบบทำอะไรได้)
        self.examples = tuple(examples)
        # เมื่อฝัง widget ในหน้าเว็บของระบบนี้: widget อ่าน session ของผู้ใช้จากไหน และเรียก API ของระบบอย่างไร
        # รูปแบบเดียวกับ "widget" ใน tenants.json (ดู app/security.py) ค่าใน tenants.json ทับค่านี้ได้
        self.widget = widget
        self.folder: Path = BASE_DIR      # registry ตั้งค่าให้
        self.skill: str = ""              # เนื้อหา skill.md (registry โหลดให้)
        self.transport: httpx.AsyncBaseTransport | None = None  # ใส่ transport จำลองในเทสต์
        self._catalog = None
        self._spec: dict | None = None

    def __repr__(self) -> str:
        return f"SubAgent({self.name!r})"

    def ui_steps(self, action: str, args: dict, result: Any, phase: str) -> list[dict]:
        """ขั้นตอนบนหน้าจอของ action นี้ (จาก usecases.yaml หรือ hook ui ของ agent) พังต้องไม่ทำให้งานหลักพัง"""
        source = self.ui or self.usecases
        if source is None:
            return []
        try:
            steps = source(action, args or {}, result, phase) or []
        except Exception:
            log.exception("UI hook error agent=%s action=%s phase=%s", self.name, action, phase)
            return []
        return [s for s in steps if _valid_step(s)]

    def present_result(self, action: str, args: dict, data: Any) -> Any:
        """ผลการอ่านในรูปที่ส่งให้โมเดล (hook present ของ agent) hook พังให้ใช้ผลเดิม"""
        if self.present is None:
            return data
        try:
            return self.present(action, args or {}, data)
        except Exception:
            log.exception("present hook error agent=%s action=%s", self.name, action)
            return data

    def adapt_result(self, action: str, args: dict, data: Any) -> Any:
        """ผล API หลังผ่าน hook adapt (hook พัง = ใช้ผลเดิม)"""
        if self.adapt is None:
            return data
        try:
            return self.adapt(action, args or {}, data)
        except Exception:
            log.exception("adapt hook error agent=%s action=%s", self.name, action)
            return data

    async def summarize_action(self, action: str, args: dict, ctx: "AgentCtx") -> str | None:
        """รายละเอียดในกล่องยืนยัน (hook summarize) หรือ None = ให้แกนกลางแสดงพารามิเตอร์เอง
        hook อ่านชื่อจริงจากระบบผ่าน ctx ได้ (เช่น id บัญชี -> ชื่อบัญชี)"""
        if self.summarize is None:
            return None
        try:
            text = await self.summarize(action, args or {}, ctx)
        except Exception:
            log.exception("summarize hook error agent=%s action=%s", self.name, action)
            return None
        return text.strip() if isinstance(text, str) and text.strip() else None

    async def prepare_args(self, action: str, args: dict, ctx: "AgentCtx") -> dict:
        """พารามิเตอร์หลังผ่าน hook prepare (ไม่มี hook / คืน None = ใช้ของเดิม)
        hook พังให้ exception ไหลออกไป: แกนกลางไม่สร้างกล่องยืนยันจากพารามิเตอร์ที่เตรียมไม่สำเร็จ"""
        if self.prepare is None:
            return args
        out = await self.prepare(action, dict(args or {}), ctx)
        if out is None:
            return args
        if not isinstance(out, dict):
            raise TypeError(f"prepare ของ {self.name} ต้องคืน dict หรือ None")
        return out

    async def run_check(self, action: str, args: dict, ctx: "AgentCtx") -> str | None:
        """เหตุผลที่ยังทำ action นี้ไม่ได้ (hook check ของ agent) หรือ None
        hook พัง = ไม่ขวาง (ระบบปลายทางยังตรวจซ้ำตอนทำจริง)"""
        if self.check is None:
            return None
        try:
            reason = await self.check(action, args or {}, ctx)
        except Exception:
            log.exception("check hook error agent=%s action=%s", self.name, action)
            return None
        if not isinstance(reason, str) or not reason.strip():
            return None
        return Retry(reason.strip()) if isinstance(reason, Retry) else reason.strip()

    # ------------------------------------------------------------ openapi
    def load_spec(self, spec: dict) -> None:
        """ใส่ spec ตรง ๆ (ใช้ในเทสต์ หรือเมื่อ agent สร้าง spec เอง)"""
        self._spec = spec
        self._catalog = None

    @property
    def catalog(self):
        """แคตตาล็อก action จาก OpenAPI (None ถ้า agent นี้ไม่ใช้ openapi)"""
        if self.openapi is None:
            return None
        if self._catalog is None:
            from app.openapi.catalog import Catalog
            spec = self._spec if self._spec is not None else _load_spec(self.folder, self.openapi.spec)
            self._catalog = Catalog(spec, self.openapi.policy, self.openapi.search_threshold)
            log.info("CATALOG agent=%s actions=%d", self.name, len(self._catalog.actions))
        return self._catalog

    # ------------------------------------------------------------ เรียก API ระบบ (ฝั่งเซิร์ฟเวอร์)
    def headers(self, token: str) -> dict:
        if not token:
            return {}
        if self.auth.get("type") == "header":
            return {self.auth.get("name", "X-Api-Key"): token}
        return {"Authorization": f"Bearer {token}"}

    async def request(self, method: str, path: str, query: dict | None, body,
                      body_format: str, token: str) -> tuple[int, object]:
        if not self.base_url:
            raise UpstreamError(f"ยังไม่ได้ตั้งค่า base_url ของ {self.title}")
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, transport=self.transport) as client:
                r = await client.request(method, f"{self.base_url}{path}", params=query or None,
                                         headers=self.headers(token),
                                         **_body_kwargs(body_format, body))
        except httpx.HTTPError as e:
            # ต่อไม่ติดเลย = ยังไม่ได้ส่ง แต่ถ้าหลุดหลังเริ่มส่ง งานเขียน/ลบอาจถูกทำไปแล้ว
            if method != "GET" and not isinstance(e, _NOT_SENT):
                raise OutcomeUnknown(f"การเชื่อมต่อกับ {self.title} ขาดหาย: {type(e).__name__}") from e
            raise UpstreamError(f"เชื่อมต่อ {self.title} ไม่ได้ ({type(e).__name__})") from e
        log.info("API[%s] %s %s -> %s", self.name, method, path, r.status_code)
        try:
            data = r.json() if r.content else {}
        except ValueError:
            data = {"text": r.text[:500]}
        return r.status_code, data

    async def login(self, username: str, password: str) -> str:
        """ล็อกอินระบบนี้ด้วยบัญชีของผู้ใช้ คืน token (ใช้ตอนผูกบัญชีกับ auth กลาง)"""
        if self.login_cfg is None:
            raise NotSupported(f"{self.title} ไม่รองรับการล็อกอินผ่านผู้ช่วย")
        if callable(self.login_cfg):
            return await self.login_cfg(self, username, password)
        cfg = self.login_cfg
        body = {k: v.replace("{username}", username).replace("{password}", password)
                if isinstance(v, str) else v
                for k, v in cfg.get("body", {}).items()}
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, transport=self.transport) as client:
                r = await client.post(f"{self.base_url}{cfg['path']}", json=body)
        except httpx.HTTPError as e:
            raise UpstreamError(f"เชื่อมต่อ {self.title} ไม่ได้ ({type(e).__name__})") from e
        if r.status_code >= 400:
            step = ""
            try:
                step = r.json().get("step") or ""
            except ValueError:
                pass
            if step:
                raise UpstreamError(f"ต้องทำขั้นตอน “{step}” ในหน้าเว็บของ {self.title} ก่อน แล้วค่อยล็อกอินใหม่")
            raise UpstreamError("ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง")
        token = r.json().get(cfg.get("token_field", "token"))
        if not token:
            raise UpstreamError(f"ไม่ได้รับ token จาก {self.title}")
        return token


@dataclass
class AgentCtx:
    """บริบทของงานหนึ่งครั้งใน sub agent: ใครสั่ง ใช้ token อะไร และเรียก API ผ่านทางไหน"""
    agent: SubAgent
    tenant_id: str
    owner: str
    token: str = ""
    user_msg: str = ""
    # True = ระบบนี้คือระบบที่ฝัง widget อยู่ ให้หน้าเว็บเรียก API แทน (ใช้ cookie/session ของผู้ใช้)
    via_browser: bool = False
    # True = ระบบนี้คือระบบที่ฝัง widget อยู่ จึงพาผู้ใช้ไปดูบนหน้าจอได้ (ระบบอื่นไม่ได้เปิดอยู่ในหน้านี้)
    is_host: bool = False
    pending: PendingAction | None = None
    # สิ่งที่ทำกับระบบในงานนี้ตามลำดับ (ส่งกลับใน ChatResponse/ConfirmResponse.actions)
    actions: list[ActionStep] = field(default_factory=list)

    async def http(self, method: str, path: str, query: dict | None = None, body=None,
                   body_format: str = "json") -> tuple[int, object]:
        """เรียก API ของระบบนี้ path เทียบกับ base_url ของ agent เช่น /api/tickets/1"""
        b = bridge.current() if self.via_browser else None
        if b is not None:
            try:
                status, data = await b.http(method, path, query or {}, body, body_format)
            except TimeoutError as e:                 # ส่งให้หน้าเว็บแล้วแต่ไม่ได้ผลกลับมา
                if method != "GET":
                    raise OutcomeUnknown(str(e) or "หน้าเว็บไม่ตอบ") from e
                raise
            log.info("API(browser)[%s] %s %s -> %s", self.agent.name, method, path, status)
            if status <= 0:                           # หน้าเว็บเรียกแล้วแต่ไม่ได้คำตอบจากระบบ (เน็ตหลุด / กำลังปิดหน้า)
                reason = data.get("message") if isinstance(data, dict) else None
                reason = str(reason or "หน้าเว็บไม่ได้รับคำตอบจากระบบ")
                raise OutcomeUnknown(reason) if method != "GET" else UpstreamError(reason)
            return status, data
        return await self.agent.request(method, path, query, body, body_format, self.token)

    async def emit(self, text: str) -> None:
        """แสดงสถานะที่หน้าเว็บแบบเรียลไทม์ (ผ่าน WebSocket hub)"""
        await bridge.emit(self.owner, {"type": "status", "agent": self.agent.name, "text": text})

    async def show(self, action: str, args: dict, result: Any, phase: str,
                   risk: str = "read") -> list[dict]:
        """พาผู้ใช้ไปดูบนหน้าจอของระบบที่ฝัง widget (เปลี่ยนหน้า / ไฮไลต์) ตาม hook ui ของ agent
        phase: read = หลังอ่านข้อมูล, pending = ตอนรอยืนยัน, done = หลังทำรายการเสร็จ
        คืนขั้นตอนที่ส่งไป (ใช้แนบกับรายการ action ให้ผู้ใช้กดดูซ้ำได้)"""
        if not self.is_host:
            return []
        steps = self.agent.ui_steps(action, args, result, phase)
        if not steps:
            return []
        if phase == "pending" and risk == "destructive":
            for s in steps:
                if s["do"] in UI_TARGETED:
                    s.setdefault("tone", "danger")
        await bridge.emit(self.owner, {"type": "ui", "agent": self.agent.name, "phase": phase,
                                       "steps": steps})
        return steps

    async def record(self, action: str, label: str, risk: str, phase: str, *,
                     target: str | None = None, request: str | None = None,
                     detail: str | None = None, ui: list[dict] | None = None) -> ActionStep:
        """บันทึกหนึ่งขั้นที่ทำกับระบบ และส่งไปแสดงในรายการ action ของแชตทันที (ข้อความ "action")"""
        step = ActionStep(agent=self.agent.name, agent_title=self.agent.title, action=action,
                          label=label or action, risk=risk, phase=phase, target=target,
                          request=request, detail=detail, ui=ui or [])
        self.actions.append(step)
        await bridge.emit(self.owner, {"type": "action", **step.model_dump()})
        return step


# ---------------------------------------------------------------- ขั้นตอนบนหน้าจอ (ui)
#
# hook ui(action, args, result, phase) -> list[step] ของแต่ละ agent บอกว่าหลังทำ action นี้
# ควรพาผู้ใช้ไปดูตรงไหน (หน้าจอและ selector เป็นความรู้เฉพาะระบบ อยู่ใน agents/<ระบบ>/ เท่านั้น)
# ระบบส่วนใหญ่เขียนเป็นไฟล์ agents/<ระบบ>/usecases.yaml แทน (app/subagent/usecases.py, docs/usecases.md)
# step ที่ widget รู้จัก:
#   {"do": "navigate", "path": "/tickets/1"}                    เปลี่ยนหน้า (path ภายในเว็บเดียวกันเท่านั้น)
#   {"do": "highlight", "selector": "...", "text": "คำอธิบาย",  เลื่อนไปหา + วาดกรอบ + เคอร์เซอร์ชี้
#    "tone": "info"|"danger", "wait": ms}                        wait = รอให้องค์ประกอบโผล่ (ค่าเริ่มต้น 5000)
#   {"do": "click", "selector", "text"?}                        เคอร์เซอร์เลื่อนไปกด (ภาพเคลื่อนไหวเท่านั้น ไม่กดจริง)
#   {"do": "type", "selector", "value", "text"?}                พิมพ์ value ให้ดูทับช่องนั้น (ไม่แตะค่าในช่องจริง)
#   ทุกขั้นที่มี selector ใส่ "optional": true ได้ = หาไม่เจอให้ข้ามเงียบ ๆ
#   (ไม่ใส่ = หาไม่เจอแล้วหยุดขั้นที่เหลือ และบอกผู้ใช้ในแชตว่าหาไม่เจอ ผลของรายการไม่เปลี่ยน)

UiHook = Callable[[str, dict, Any, str], "list[dict] | None"]
# present(action, args, data) -> data ที่จะส่งให้โมเดล (id/ข้อมูลดิบยังถูกใช้ตรวจ id ตามเดิม)
PresentHook = Callable[[str, dict, Any], Any]
# adapt(action, args, data) -> data ที่แกนกลางใช้ทุกที่ (ตรวจ id, ชื่อในกล่องยืนยัน, ui, present)
AdaptHook = Callable[[str, dict, Any], Any]
# summarize(action, args, ctx) -> รายละเอียดในกล่องยืนยัน หรือ None (async: อ่านชื่อจริงจากระบบได้)
SummarizeHook = Callable[[str, dict, "AgentCtx"], Awaitable["str | None"]]
# check(action, args, ctx) -> เหตุผลที่ยังทำไม่ได้ (ข้อความถึงผู้ใช้) หรือ None = ทำต่อได้
CheckHook = Callable[[str, dict, "AgentCtx"], Awaitable["str | None"]]
# prepare(action, args, ctx) -> พารามิเตอร์ใหม่ หรือ None = ไม่เปลี่ยน
PrepareHook = Callable[[str, dict, "AgentCtx"], Awaitable["dict | None"]]
UI_TONES = ("info", "danger")
UI_TARGETED = ("highlight", "click", "type")     # ขั้นที่ชี้องค์ประกอบบนหน้าจอด้วย selector


def navigate(path: str, *, reload: bool = False) -> dict:
    """reload=True สำหรับเว็บที่ไม่ใช่ SPA: widget รอให้งานที่กำลังทำเสร็จ เก็บแชตไว้ แล้วโหลดหน้าใหม่
    ขั้นตอนที่ตามหลังจะทำต่อบนหน้าใหม่"""
    step = {"do": "navigate", "path": path}
    if reload:
        step["reload"] = True
    return step


def highlight(selector: str, text: str = "", *, tone: str | None = None, wait: int | None = None) -> dict:
    step = {"do": "highlight", "selector": selector, "text": text}
    if tone:
        step["tone"] = tone
    if wait is not None:
        step["wait"] = wait
    return step


def _valid_step(s) -> bool:
    if not isinstance(s, dict):
        return False
    if s.get("do") == "navigate":
        p = s.get("path")
        return (isinstance(p, str) and p.startswith("/") and not p.startswith("//") and "\\" not in p
                and isinstance(s.get("reload", False), bool))
    if s.get("do") in UI_TARGETED:
        return (isinstance(s.get("selector"), str) and bool(s["selector"].strip())
                and isinstance(s.get("text", ""), str) and s.get("tone", "info") in UI_TONES
                and isinstance(s.get("optional", False), bool)
                and (s["do"] != "type" or isinstance(s.get("value"), str)))
    return False


# ---------------------------------------------------------------- ตัวช่วย

def form_value(v) -> str:
    """ค่าในฟอร์มต้องเป็นข้อความ: bool -> true/false, object -> JSON"""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _body_kwargs(fmt: str, body) -> dict:
    if body is None:
        return {}
    if fmt == "multipart":
        # (None, value) = ช่องข้อความใน multipart ไม่ใช่ไฟล์ (httpx ต้องมี files จึงส่งแบบ multipart)
        return {"files": {k: (None, form_value(v)) for k, v in body.items()}}
    if fmt == "form":
        return {"data": {k: form_value(v) for k, v in body.items()}}
    return {"json": body}


def _load_spec(folder: Path, source: str) -> dict:
    if source.startswith(("http://", "https://")):
        r = httpx.get(source, timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json()
    with open(folder / source, encoding="utf-8") as f:
        return json.load(f)

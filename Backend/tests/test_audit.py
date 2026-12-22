"""เทสต์ audit log (app/services/audit.py): ทุกสถานะของคำขอเขียน/ลบ, รหัสเดียวผูกทุกสถานะ,
ไม่มีข้อมูลลับ, เขียนต่อท้ายอย่างเดียว, รีสตาร์ทแล้วไม่หาย และพฤติกรรมเมื่อบันทึกไม่ได้

ไฟล์ log ของแต่ละเทสต์อยู่ใน tmp (conftest.py: audit_file)"""
import asyncio
import json

import httpx
import pytest

from app.auth import vault
from app.core import orchestrator
from app.errors import AuditUnavailable, UpstreamError, describe_error
from app.services import audit, pending
from app.services.turns import owner_of
from app.subagent import registry
from app.subagent.base import NativeFunction, Retry, SubAgent
from app.subagent.toolset import AUDIT_DOWN, SubAgentToolset
from tests.test_catalog import Ctx, make_agent

TOKEN = "user-session-token-SECRET-1234"          # token ของหน้าเว็บผู้ใช้
UPSTREAM = "upstream-bearer-SECRET-5678"           # token ของระบบที่ผูกไว้ใน auth กลาง
OWNER = owner_of("t1", TOKEN)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def client_t1(monkeypatch):
    """client t1 ที่ไม่มีระบบ host (sub agent ใช้ token จาก auth กลาง) และงานรอยืนยันว่างทุกเทสต์"""
    monkeypatch.setitem(registry.TENANTS, "t1", {})
    monkeypatch.setattr(pending, "_store", {})


def entries() -> list[dict]:
    return list(audit.read())


def statuses(request_id: str) -> list[str]:
    return [e["status"] for e in audit.trail(request_id)]


@pytest.fixture
def demo():
    """sub agent แบบ openapi ที่ลงทะเบียนจริง (orchestrator.confirm หา agent จาก registry) และผูกบัญชีไว้แล้ว"""
    reqs: list = []
    agent = registry.register(make_agent(reqs, name="auditdemo"))
    vault.put(OWNER, "auditdemo", UPSTREAM)
    yield agent, reqs
    vault.remove(OWNER, "auditdemo")
    registry.unregister("auditdemo")


def ask(agent, action_id, args, seen=("c1", "l1")):
    """ให้ toolset ทำงานหนึ่งครั้งเหมือนโมเดลเรียก call_action"""
    ts = SubAgentToolset(agent, seen_ids=set(seen))
    ctx = Ctx("t1", TOKEN, agent=agent)
    text, err = run(ts.run("call_action", {"action_id": action_id, "args": args}, ctx))
    return ctx, text, err


def only_request() -> str:
    ids = {e["id"] for e in entries()}
    assert len(ids) == 1, entries()
    return ids.pop()


# ------------------------------------------------------------------ สถานะ

def test_pending_confirmed_succeeded_share_one_id(demo):
    agent, reqs = demo
    ctx, _, err = ask(agent, "deleteCard", {"id": "c1"})
    assert not err and ctx.pending is not None
    rid = only_request()
    [p] = entries()
    assert p["status"] == "pending"
    assert (p["tenant"], p["user"], p["agent"], p["tool"], p["risk"]) == \
        ("t1", OWNER, "auditdemo", "deleteCard", "destructive")
    assert p["args"] == {"id": "c1"} and "ทบทวนฐานข้อมูล" in p["summary"]
    assert p["ts"] and p["id"] != ctx.pending.id          # ไม่ใช้รหัสของกล่องยืนยัน (ใช้กดยืนยันได้)
    assert ctx.pending.id not in audit.PATH.read_text(encoding="utf-8")

    rec = pending.take(ctx.pending.id, "t1", TOKEN)
    out = run(orchestrator.confirm(rec, "t1", TOKEN))
    assert "เรียบร้อย" in out.message and ("DELETE", "/api/cards/c1") in reqs
    assert statuses(rid) == ["pending", "confirmed", "succeeded"]
    assert all(e["tool"] == "deleteCard" and e["user"] == OWNER for e in audit.trail(rid))


def test_cancelled(demo):
    agent, reqs = demo
    ctx, _, _ = ask(agent, "deleteCard", {"id": "c1"})
    assert orchestrator.cancel(ctx.pending.id, "t1", TOKEN)
    assert statuses(only_request()) == ["pending", "cancelled"]
    assert ("DELETE", "/api/cards/c1") not in reqs


def test_expired(demo, monkeypatch):
    agent, reqs = demo
    ctx, _, _ = ask(agent, "deleteCard", {"id": "c1"})
    now = pending.time.time()
    monkeypatch.setattr(pending.time, "time", lambda: now + pending.TTL_SECONDS + 1)
    assert pending.take(ctx.pending.id, "t1", TOKEN) is None
    rid = only_request()
    assert statuses(rid) == ["pending", "expired"]
    assert audit.trail(rid)[-1]["detail"] == "หมดเวลายืนยัน"


def test_failed_when_system_refuses(demo):
    agent, reqs = demo
    agent.transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"item": {"id": "c1", "name": "การ์ด"}})
                                          if r.method == "GET" else httpx.Response(500, json={"message": "boom"}))
    ctx, _, _ = ask(agent, "deleteCard", {"id": "c1"})
    rec = pending.take(ctx.pending.id, "t1", TOKEN)
    with pytest.raises(UpstreamError):
        run(orchestrator.confirm(rec, "t1", TOKEN))
    rid = only_request()
    assert statuses(rid) == ["pending", "confirmed", "failed"]
    assert "500" in audit.trail(rid)[-1]["detail"]


def test_failed_when_account_link_expired_before_confirm(demo):
    agent, reqs = demo
    ctx, _, _ = ask(agent, "deleteCard", {"id": "c1"})
    vault.remove(OWNER, "auditdemo")
    rec = pending.take(ctx.pending.id, "t1", TOKEN)
    with pytest.raises(PermissionError):
        run(orchestrator.confirm(rec, "t1", TOKEN))
    rid = only_request()
    assert statuses(rid) == ["pending", "confirmed", "failed"]
    assert "หมดอายุ" in audit.trail(rid)[-1]["detail"]
    assert not [r for r in reqs if r[0] == "DELETE"]


# ------------------------------------------------------------------ กฎความปลอดภัยปฏิเสธ

def rejected() -> dict:
    [e] = entries()
    assert e["status"] == "rejected" and e["tenant"] == "t1" and e["user"] == OWNER
    return e


def test_rejected_schema(demo):
    agent, _ = demo
    _, _, err = ask(agent, "createCard", {"listId": "l1"})          # ขาด name
    e = rejected()
    assert err and (e["rule"], e["tool"], e["risk"]) == ("schema", "createCard", "write")
    assert "name" in e["detail"]


def test_rejected_guessed_id(demo):
    agent, _ = demo
    _, _, err = ask(agent, "deleteCard", {"id": "c999"})
    e = rejected()
    assert err and e["rule"] == "unseen_ids" and "c999" in e["detail"] and e["args"] == {"id": "c999"}


def test_rejected_second_write_in_one_message(demo):
    agent, _ = demo
    ts = SubAgentToolset(agent, seen_ids={"c1", "l1"})
    ctx = Ctx("t1", TOKEN, agent=agent)
    run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx))
    _, err = run(ts.run("call_action", {"action_id": "clearList", "args": {"id": "l1"}}, ctx))
    assert err
    first, second = entries()
    assert first["status"] == "pending"
    assert (second["status"], second["rule"], second["tool"]) == ("rejected", "one_write_per_message", "clearList")
    assert first["id"] != second["id"]                               # คนละคำขอ


@pytest.mark.parametrize("reason, rule", [("ต้องทำในหน้าเว็บ", "check"), (Retry("ใส่ journal id"), "check_retry")])
def test_rejected_by_agent_check(demo, reason, rule):
    agent, _ = demo

    async def check(action, args, ctx):
        return reason
    agent.check = check
    ctx, _, err = ask(agent, "deleteCard", {"id": "c1"})
    e = rejected()
    assert err and ctx.pending is None and e["rule"] == rule and e["detail"] == str(reason)


def test_rejected_when_prepare_hook_breaks(demo):
    agent, _ = demo

    async def prepare(action, args, ctx):
        raise RuntimeError("bug")
    agent.prepare = prepare
    _, _, err = ask(agent, "deleteCard", {"id": "c1"})
    e = rejected()
    assert err and e["rule"] == "prepare_failed" and "bug" in e["detail"]


def test_rejected_when_target_not_found(demo):
    agent, _ = demo
    _, _, err = ask(agent, "deleteCard", {"id": "gone"}, seen=("gone",))   # GET /cards/gone = 404
    e = rejected()
    assert err and e["rule"] == "target_not_found"


def test_reads_are_not_audited(demo):
    agent, _ = demo
    _, _, err = ask(agent, "getCard", {"id": "c1"})
    _, _, err2 = ask(agent, "getCard", {"id": "c999"})                # read ที่เดา id ก็ไม่ใช่คำขอเขียน
    assert not err and err2 and entries() == []


# ------------------------------------------------------------------ native function (ไม่ใช่ openapi)

@pytest.fixture
def shop():
    done = []

    async def add_item(ctx, args):
        done.append(args)
        return f"เพิ่ม {args['name']} แล้ว"
    agent = registry.register(SubAgent("auditshop", "ร้าน", "ระบบทดสอบ", functions=[
        NativeFunction("add_item", "เพิ่มของ", {
            "type": "object", "required": ["name"],
            "properties": {"name": {"type": "string"}, "password": {"type": "string"},
                           "note": {"type": "string"}, "headers": {"type": "object"}}},
            add_item, risk="write", summarize=lambda a: f"เพิ่ม “{a['name']}” {a.get('note', '')}"),
    ]))
    yield agent, done
    registry.unregister("auditshop")


def test_native_function_is_audited_through_the_same_core(shop):
    agent, done = shop
    ts = SubAgentToolset(agent)
    ctx = Ctx("t1", TOKEN, agent=agent)
    _, err = run(ts.run("add_item", {}, ctx))                          # ขาด name
    assert err and rejected()["rule"] == "schema"
    run(ts.run("add_item", {"name": "ปากกา"}, ctx))
    rec = pending.take(ctx.pending.id, "t1", TOKEN)
    run(orchestrator.confirm(rec, "t1", TOKEN))
    rid = entries()[-1]["id"]
    assert statuses(rid) == ["pending", "confirmed", "succeeded"]
    assert audit.trail(rid)[0]["tool"] == "add_item" and done == [{"name": "ปากกา"}]


# ------------------------------------------------------------------ ข้อมูลลับ

def test_no_token_password_or_cookie_in_log(shop, demo):
    agent, _ = shop
    ts = SubAgentToolset(agent)
    ctx = Ctx("t1", TOKEN, agent=agent)
    args = {"name": "กุญแจ", "password": "hunter2-very-secret", "note": f"ref {TOKEN}",
            "headers": {"Cookie": "sid=cookie-SECRET-9999", "Authorization": f"Bearer {UPSTREAM}",
                        "X-Trace": "ok"}}
    run(ts.run("add_item", args, ctx))
    rec = pending.take(ctx.pending.id, "t1", TOKEN)
    run(orchestrator.confirm(rec, "t1", TOKEN))
    demo_agent, _ = demo                                    # งานที่ใช้ token ของระบบที่ผูกไว้ (UPSTREAM)
    dctx, _, _ = ask(demo_agent, "deleteCard", {"id": "c1"})
    run(orchestrator.confirm(pending.take(dctx.pending.id, "t1", TOKEN), "t1", TOKEN))

    text = audit.PATH.read_text(encoding="utf-8")
    for secret in (TOKEN, UPSTREAM, "hunter2-very-secret", "cookie-SECRET-9999", "sid="):
        assert secret not in text, secret
    p = audit.trail(entries()[0]["id"])[0]
    assert p["args"]["password"] == "***"
    assert p["args"]["headers"] == {"Cookie": "***", "Authorization": "***", "X-Trace": "ok"}
    assert p["args"]["note"] == "ref ***" and TOKEN not in p["summary"]


def test_server_log_lines_hide_secrets_too(shop, caplog):
    """ล็อกของเซิร์ฟเวอร์ (TOOL CALL / CONFIRMED) ใช้กฎปิดข้อมูลลับเดียวกับ audit log"""
    agent, _ = shop
    ctx = Ctx("t1", TOKEN, agent=agent)
    with caplog.at_level("INFO", logger="assistant"):
        run(SubAgentToolset(agent).run("add_item", {"name": "กุญแจ", "password": "hunter2-very-secret",
                                                     "note": TOKEN}, ctx))
        run(orchestrator.confirm(pending.take(ctx.pending.id, "t1", TOKEN), "t1", TOKEN))
    text = caplog.text
    assert "TOOL CALL" in text and "CONFIRMED" in text
    assert "hunter2-very-secret" not in text and TOKEN not in text


def test_secret_fields_are_masked_at_any_depth():
    audit.record("rejected", id="r1", tenant="t", user="u", agent="a", tool="x", risk="write", rule="schema",
                 args={"user": {"accessToken": "abc123456", "api_key": "k-123456", "items": [{"passwd": "p"}]},
                       "session_id": "s-123456", "title": "ปกติ"})
    [e] = entries()
    assert e["args"] == {"user": {"accessToken": "***", "api_key": "***", "items": [{"passwd": "***"}]},
                         "session_id": "***", "title": "ปกติ"}


# ------------------------------------------------------------------ บันทึกไม่ได้

def break_audit(monkeypatch, tmp_path, when=lambda status: True):
    """ทำให้เขียน log ไม่ได้ (ไฟล์ปลายทางเป็นโฟลเดอร์) เฉพาะสถานะที่ when คืน True"""
    real = audit.record

    def record(status, **kw):
        if when(status):
            monkeypatch.setattr(audit, "PATH", tmp_path)            # os.open โฟลเดอร์ = OSError
            try:
                return real(status, **kw)
            finally:
                monkeypatch.setattr(audit, "PATH", tmp_path / "audit.jsonl")
        return real(status, **kw)
    monkeypatch.setattr(audit, "record", record)


def test_no_confirm_box_when_pending_cannot_be_logged(demo, monkeypatch, tmp_path):
    agent, reqs = demo
    break_audit(monkeypatch, tmp_path)
    ctx, text, err = ask(agent, "deleteCard", {"id": "c1"})
    assert err and text == AUDIT_DOWN and ctx.pending is None
    assert pending._store == {}
    assert ctx.actions[-1].phase == "failed" and "บันทึกประวัติ" in ctx.actions[-1].detail   # ผู้ใช้เห็นในแชต
    assert not [r for r in reqs if r[0] == "DELETE"]


def test_not_executed_when_confirmed_cannot_be_logged(demo, monkeypatch, tmp_path):
    agent, reqs = demo
    ctx, _, _ = ask(agent, "deleteCard", {"id": "c1"})
    break_audit(monkeypatch, tmp_path, when=lambda s: s == "confirmed")
    rec = pending.take(ctx.pending.id, "t1", TOKEN)
    with pytest.raises(AuditUnavailable) as e:
        run(orchestrator.confirm(rec, "t1", TOKEN))
    assert not [r for r in reqs if r[0] == "DELETE"]               # ไม่ส่งให้ระบบ
    status, detail = describe_error(e.value)
    assert status == 503 and "ยังไม่ได้ทำรายการ" in detail
    assert statuses(entries()[0]["id"]) == ["pending"]


def test_success_is_reported_even_if_result_cannot_be_logged(demo, monkeypatch, tmp_path):
    agent, reqs = demo
    ctx, _, _ = ask(agent, "deleteCard", {"id": "c1"})
    break_audit(monkeypatch, tmp_path, when=lambda s: s == "succeeded")
    rec = pending.take(ctx.pending.id, "t1", TOKEN)
    out = run(orchestrator.confirm(rec, "t1", TOKEN))
    assert "เรียบร้อย" in out.message and ("DELETE", "/api/cards/c1") in reqs
    assert statuses(entries()[0]["id"]) == ["pending", "confirmed"]


def test_real_failure_is_reported_even_if_result_cannot_be_logged(demo, monkeypatch, tmp_path):
    agent, _ = demo
    agent.transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"item": {"id": "c1", "name": "x"}})
                                          if r.method == "GET" else httpx.Response(500, json={}))
    ctx, _, _ = ask(agent, "deleteCard", {"id": "c1"})
    break_audit(monkeypatch, tmp_path, when=lambda s: s == "failed")
    with pytest.raises(UpstreamError):                               # ไม่กลายเป็นข้อผิดพลาดของ audit
        run(orchestrator.confirm(pending.take(ctx.pending.id, "t1", TOKEN), "t1", TOKEN))


# ------------------------------------------------------------------ ถาวร / เขียนต่อท้ายอย่างเดียว

def test_log_survives_restart_and_unfinished_requests_become_expired(demo):
    agent, _ = demo
    ctx, _, _ = ask(agent, "deleteCard", {"id": "c1"})
    waiting = entries()[0]["id"]
    ctx2, _, _ = ask(agent, "clearList", {"id": "l1"})
    run(orchestrator.confirm(pending.take(ctx2.pending.id, "t1", TOKEN), "t1", TOKEN))
    pending._store.clear()                                    # รีสตาร์ท: งานรอยืนยันในหน่วยความจำหายหมด

    assert audit.expire_unfinished() == 1
    assert statuses(waiting) == ["pending", "expired"]
    assert "รีสตาร์ท" in audit.trail(waiting)[-1]["detail"]
    assert audit.trail(waiting)[-1]["tool"] == "deleteCard"
    assert audit.expire_unfinished() == 0                     # เปิดซ้ำไม่บันทึกซ้ำ


def test_server_startup_runs_the_sweep(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    called = []
    monkeypatch.setattr(audit, "expire_unfinished", lambda: called.append(1) or 0)
    with TestClient(app):
        pass
    assert called == [1]


def test_append_only():
    audit.record("rejected", id="a", tenant="t", user="u", agent="x", tool="y", risk="write", rule="schema")
    before = audit.PATH.read_bytes()
    audit.record("rejected", id="b", tenant="t", user="u", agent="x", tool="y", risk="write", rule="check")
    after = audit.PATH.read_bytes()
    assert after.startswith(before) and len(after.splitlines()) == 2
    public = {n for n in dir(audit) if not n.startswith("_") and callable(getattr(audit, n))
              and getattr(getattr(audit, n), "__module__", "") == audit.__name__}
    assert public == {"record", "record_quietly", "read", "trail", "new_id", "of_pending", "split_tool",
                      "expire_unfinished", "redact"}
    assert not [n for n in public if any(w in n for w in ("update", "delete", "remove", "clear", "edit", "truncate"))]


def test_each_line_is_json_with_required_fields(demo):
    agent, _ = demo
    ask(agent, "deleteCard", {"id": "c1"})
    line = audit.PATH.read_text(encoding="utf-8").splitlines()[0]
    e = json.loads(line)
    assert {"ts", "id", "status", "tenant", "user", "agent", "tool", "risk"} <= e.keys()


def test_unknown_status_or_rule_is_a_bug():
    with pytest.raises(ValueError):
        audit.record("done", id="a", tenant="t", user="u", agent="x", tool="y", risk="write")
    with pytest.raises(ValueError):
        audit.record("rejected", id="a", tenant="t", user="u", agent="x", tool="y", risk="write", rule="nope")

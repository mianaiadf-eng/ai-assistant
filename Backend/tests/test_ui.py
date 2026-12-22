"""เทสต์การพาผู้ใช้ไปดูบนหน้าจอ (ข้อความ "ui" ไปยัง widget)"""
import asyncio

from app.services import bridge, pending
from app.subagent.base import AgentCtx, highlight, navigate
from app.subagent.toolset import execute_confirmed
from tests.test_catalog import Ctx, toolset


class FakeBridge:
    """bridge จำลอง: เซิร์ฟเวอร์เรียก API เอง (ไม่ผ่านเบราว์เซอร์) และเก็บเหตุการณ์ที่ส่งไปหน้าเว็บ"""
    def __init__(self, owner: str):
        self.owner = owner
        self.events: list[dict] = []

    async def emit(self, event: dict) -> None:
        self.events.append(event)

    def ui(self) -> list[dict]:
        return [e for e in self.events if e["type"] == "ui"]


def demo_ui(action, args, result, phase):
    if action == "getCard" and phase == "read":
        return [navigate("/boards/b1"), highlight('[data-id="c1"]', "การ์ดที่กำลังดู")]
    if action == "deleteCard" and phase == "pending":
        return [highlight('[data-id="c1"]', "จะลบการ์ดนี้")]
    if action == "createCard" and phase == "done":
        return [navigate("/boards/b1"), highlight(f'[data-id="{result["item"]["id"]}"]', "การ์ดใหม่")]
    return []


def host_ctx(agent, user_msg: str = "") -> AgentCtx:
    ctx = Ctx("t1", "tok", user_msg, agent=agent)
    ctx.is_host = True
    return ctx


def setup(**kw):
    ts, agent = toolset([], seen_ids={"c1", "l1"}, **kw)
    agent.ui = demo_ui
    return ts, agent


def test_read_on_host_sends_ui_steps():
    async def main():
        ts, agent = setup()
        ctx = host_ctx(agent)
        fb = FakeBridge(ctx.owner)
        bridge.use(fb)
        _, err = await ts.run("call_action", {"action_id": "getCard", "args": {"id": "c1"}}, ctx)
        assert not err
        [ev] = fb.ui()
        assert ev["phase"] == "read" and ev["agent"] == "demo"
        assert [s["do"] for s in ev["steps"]] == ["navigate", "highlight"]
    asyncio.run(main())


def test_non_host_agent_never_moves_the_screen():
    async def main():
        ts, agent = setup()
        ctx = Ctx("t1", "tok", agent=agent)          # ระบบอื่น ไม่ได้เปิดอยู่ในหน้านี้
        fb = FakeBridge(ctx.owner)
        bridge.use(fb)
        await ts.run("call_action", {"action_id": "getCard", "args": {"id": "c1"}}, ctx)
        assert fb.ui() == []
    asyncio.run(main())


def test_pending_destructive_highlight_is_danger_and_nothing_is_deleted_yet():
    async def main():
        reqs = []
        ts, agent = toolset(reqs, seen_ids={"c1"})
        agent.ui = demo_ui
        ctx = host_ctx(agent, "ลบการ์ด ทบทวนฐานข้อมูล")
        fb = FakeBridge(ctx.owner)
        bridge.use(fb)
        await ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx)
        [ev] = fb.ui()
        assert ev["phase"] == "pending" and ev["steps"][0]["tone"] == "danger"
        assert ("DELETE", "/api/cards/c1") not in reqs
    asyncio.run(main())


def test_done_shows_the_created_item():
    async def main():
        ts, agent = setup()
        ctx = host_ctx(agent, "สร้างการ์ด ใหม่")
        await ts.run("call_action", {"action_id": "createCard",
                                     "args": {"listId": "l1", "name": "ใหม่"}}, ctx)
        rec = pending.take(ctx.pending.id, "t1", "tok")
        confirm_ctx = host_ctx(agent)
        fb = FakeBridge(confirm_ctx.owner)
        bridge.use(fb)
        await execute_confirmed(agent, rec, confirm_ctx)
        [ev] = fb.ui()
        assert ev["phase"] == "done"
        assert ev["steps"][1]["selector"] == '[data-id="ok"]'   # id จากผลของ POST (transport จำลองคืน "ok")
    asyncio.run(main())


def test_bad_steps_are_dropped_and_broken_hook_is_harmless():
    async def main():
        ts, agent = setup()
        agent.ui = lambda *a: [navigate("//evil.example/x"), navigate("https://evil.example"),
                               {"do": "eval", "code": "alert(1)"}, highlight("", "ว่าง"),
                               highlight(".x", "ok", tone="purple"), navigate("/ok")]
        assert agent.ui_steps("getCard", {}, None, "read") == [navigate("/ok")]

        def boom(*a):
            raise RuntimeError("พัง")
        agent.ui = boom
        ctx = host_ctx(agent)
        bridge.use(FakeBridge(ctx.owner))
        text, err = await ts.run("call_action", {"action_id": "getCard", "args": {"id": "c1"}}, ctx)
        assert not err and "ทบทวนฐานข้อมูล" in text      # งานหลักยังได้ผลปกติ
    asyncio.run(main())


def test_navigate_reload_flag_is_validated():
    from app.subagent.base import _valid_step, navigate
    assert navigate("/a", reload=True) == {"do": "navigate", "path": "/a", "reload": True}
    assert navigate("/a") == {"do": "navigate", "path": "/a"}
    assert _valid_step(navigate("/a", reload=True))
    assert not _valid_step({"do": "navigate", "path": "/a", "reload": "yes"})

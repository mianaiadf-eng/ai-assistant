"""เทสต์รายการ action ในแชต: ทุกครั้งที่ผู้ช่วยแตะระบบจริง ต้องมีบันทึกให้ผู้ใช้เห็นว่าทำอะไร ที่ไหน"""
import asyncio

from app.errors import UpstreamError
from app.openapi.catalog import describe_result
from app.services import bridge, pending
from app.subagent.base import NativeFunction, SubAgent, highlight
from app.subagent.toolset import SubAgentToolset, execute_confirmed
from tests.test_catalog import Ctx, toolset
from tests.test_ui import FakeBridge, demo_ui, host_ctx


def actions(fb: FakeBridge) -> list[dict]:
    return [e for e in fb.events if e["type"] == "action"]


def test_read_is_recorded_with_system_label_target_and_request():
    async def main():
        ts, agent = toolset([], seen_ids={"c1"})
        ctx = Ctx("t1", "tok", agent=agent)
        fb = FakeBridge(ctx.owner)
        bridge.use(fb)
        _, err = await ts.run("call_action", {"action_id": "getCard", "args": {"id": "c1"}}, ctx)
        assert not err
        [step] = ctx.actions
        assert (step.agent, step.agent_title, step.phase, step.risk) == ("demo", "Demo", "read", "read")
        assert step.target == "ทบทวนฐานข้อมูล"
        assert step.request == "GET /api/cards/c1"
        assert step.ui == []                                   # ไม่ใช่ระบบที่ฝัง widget
        [ev] = actions(fb)                                     # ส่งไปแสดงที่ widget ทันที
        assert ev["label"] == step.label and ev["target"] == "ทบทวนฐานข้อมูล"
    asyncio.run(main())


def test_search_and_describe_are_not_system_actions():
    async def main():
        ts, agent = toolset([])
        ctx = Ctx("t1", "tok", agent=agent)
        bridge.use(FakeBridge(ctx.owner))
        await ts.run("describe_actions", {"action_ids": ["getCard"]}, ctx)
        assert ctx.actions == []
    asyncio.run(main())


def test_failed_read_is_recorded():
    async def main():
        ts, agent = toolset([], seen_ids={"gone"})
        ctx = Ctx("t1", "tok", agent=agent)
        bridge.use(FakeBridge(ctx.owner))
        _, err = await ts.run("call_action", {"action_id": "getCard", "args": {"id": "gone"}}, ctx)
        assert err
        [step] = ctx.actions
        assert step.phase == "failed" and "404" in step.detail
    asyncio.run(main())


def test_pending_then_done_carry_target_and_host_ui():
    async def main():
        reqs = []
        ts, agent = toolset(reqs, seen_ids={"c1"})
        agent.ui = demo_ui
        ctx = host_ctx(agent, "ลบการ์ด ทบทวนฐานข้อมูล")
        bridge.use(FakeBridge(ctx.owner))
        await ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx)
        [step] = ctx.actions
        assert (step.phase, step.risk, step.label) == ("pending", "destructive", "ลบการ์ด")
        assert step.target == "ทบทวนฐานข้อมูล" and step.request == "DELETE /api/cards/c1"
        assert step.ui and step.ui[0]["tone"] == "danger"     # กดดูซ้ำบนหน้าจอได้
        assert ("DELETE", "/api/cards/c1") not in reqs

        rec = pending.take(ctx.pending.id, "t1", "tok")
        cctx = host_ctx(agent)
        bridge.use(FakeBridge(cctx.owner))
        await execute_confirmed(agent, rec, cctx)
        [done] = cctx.actions
        assert done.phase == "done" and done.target == "ทบทวนฐานข้อมูล"   # ชื่อจากตอนรอยืนยัน
        assert ("DELETE", "/api/cards/c1") in reqs
    asyncio.run(main())


def test_rejected_confirm_is_recorded_as_failed():
    async def main():
        ts, agent = toolset([], seen_ids={"c1"})
        ctx = Ctx("t1", "tok", "ลบการ์ด ทบทวนฐานข้อมูล", agent=agent)
        bridge.use(FakeBridge(ctx.owner))
        await ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx)
        rec = pending.take(ctx.pending.id, "t1", "tok")

        import httpx
        agent.transport = httpx.MockTransport(lambda r: httpx.Response(403, json={"message": "no"}))
        cctx = Ctx("t1", "tok", agent=agent)
        bridge.use(FakeBridge(cctx.owner))
        try:
            await execute_confirmed(agent, rec, cctx)
            raise AssertionError("ต้อง error")
        except UpstreamError:
            pass
        [step] = cctx.actions
        assert step.phase == "failed" and "403" in step.detail
    asyncio.run(main())


def test_native_functions_use_their_label():
    async def get_items(ctx, args):
        return {"count": 2, "items": [{"name": "a"}, {"name": "b"}]}

    async def submit(ctx, args):
        return "ส่งแล้ว"

    agent = SubAgent("native", "ระบบ N", "ทดสอบ", functions=[
        NativeFunction("get_items", "ดูรายการ", {"type": "object"}, get_items, label="ดูรายการ"),
        NativeFunction("submit", "ส่ง", {"type": "object"}, submit, risk="write",
                       summarize=lambda a: "ส่งคำขอ"),
    ])
    agent.ui = lambda action, args, result, phase: [highlight("#x", "ตรงนี้")]

    async def main():
        ts = SubAgentToolset(agent)
        ctx = host_ctx(agent, "ส่งคำขอ")
        bridge.use(FakeBridge(ctx.owner))
        await ts.run("get_items", {}, ctx)
        await ts.run("submit", {}, ctx)
        read, pend = ctx.actions
        assert (read.label, read.target, read.request) == ("ดูรายการ", "2 รายการ", None)
        assert read.ui[0]["selector"] == "#x"
        assert (pend.label, pend.phase) == ("submit", "pending")          # ไม่ตั้ง label = ใช้ชื่อ
    asyncio.run(main())


def test_describe_result_is_generic():
    assert describe_result({"item": {"id": 1, "title": "งาน A"}}) == "งาน A"
    assert describe_result({"items": [1, 2, 3]}) == "3 รายการ"
    assert describe_result([1]) == "1 รายการ"
    assert describe_result({"count": 0}) == "0 รายการ"
    assert describe_result({"item": {"id": 1}}) is None
    assert describe_result("ok") is None


# ------------------------------------------------ โมเดลหยิบ id ผิดช่อง (เหตุการณ์จริงกับ Planka)
# ผลการอ่านมี id หลายชนิดหน้าตาคล้ายกัน เช่น id โปรเจกต์ กับ ownerProjectManagerId
# โมเดลใช้ id ผู้จัดการแทน id โปรเจกต์ -> ระบบตอบ 404 แล้วโมเดลไปบอกผู้ใช้ว่า "ไม่พบ"

READ_RESULT = {
    "items": [{"id": "c1", "name": "ทดลองสร้าง17/12", "ownerManagerId": "m1"}],
    "included": {"managers": [{"id": "m1", "userId": "u1"}]},
}


def test_wrong_kind_of_id_on_delete_tells_model_the_right_id():
    async def main():
        reqs = []
        ts, agent = toolset(reqs)
        ts._remember_ids(READ_RESULT)                     # เหมือนอ่าน getProjects มาแล้ว
        ctx = Ctx("t1", "tok", "ลบการ์ด ทดลองสร้าง17/12", agent=agent)
        bridge.use(FakeBridge(ctx.owner))
        text, err = await ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "m1"}}, ctx)
        assert err and ctx.pending is None
        assert "m1" in text and "“ทดลองสร้าง17/12” id=c1" in text
        assert "อย่าเพิ่งบอกผู้ใช้ว่าไม่พบ" in text
        assert ("DELETE", "/api/cards/m1") not in reqs
        assert ctx.actions[-1].phase == "failed"

        # แก้ id แล้วเรียกใหม่ -> ได้กล่องยืนยันตามปกติ
        text, err = await ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx)
        assert not err and ctx.pending is not None
    asyncio.run(main())


def test_read_404_and_unseen_id_also_get_the_hint():
    async def main():
        ts, agent = toolset([])
        ts._remember_ids(READ_RESULT)
        ctx = Ctx("t1", "tok", "ดูการ์ด ทดลองสร้าง17/12", agent=agent)
        bridge.use(FakeBridge(ctx.owner))
        text, err = await ts.run("call_action", {"action_id": "getCard", "args": {"id": "m1"}}, ctx)
        assert err and "id=c1" in text
        # id ยาวที่โมเดลคัดลอกผิดหลัก -> ไม่เคยเห็น -> บอก id ที่ถูกด้วย
        text, err = await ts.run("call_action", {"action_id": "getCard", "args": {"id": "c2"}}, ctx)
        assert err and "ไม่ได้มาจากผลการอ่าน" in text and "id=c1" in text
    asyncio.run(main())


def test_no_hint_when_user_names_nothing_known():
    ts, _ = toolset([])
    ts._remember_ids(READ_RESULT)
    assert ts._id_hint("ลบทุกอย่าง") == ""


# ------------------------------------------------ hook present / check ของ sub agent

def test_present_changes_what_model_sees_but_not_id_tracking():
    async def main():
        ts, agent = toolset([], seen_ids={"c1"})
        agent.present = lambda action, args, data: {"note": "จัดรูปแล้ว"}
        ctx = Ctx("t1", "tok", agent=agent)
        bridge.use(FakeBridge(ctx.owner))
        text, err = await ts.run("call_action", {"action_id": "getCard", "args": {"id": "c1"}}, ctx)
        assert not err and "จัดรูปแล้ว" in text and "ทบทวนฐานข้อมูล" not in text
        assert ctx.actions[-1].target == "ทบทวนฐานข้อมูล"     # รายการ action ใช้ผลจริง

        agent.present = lambda *a: 1 / 0                      # hook พัง = ใช้ผลเดิม
        text, err = await ts.run("call_action", {"action_id": "getCard", "args": {"id": "c1"}}, ctx)
        assert not err and "ทบทวนฐานข้อมูล" in text
    asyncio.run(main())


def test_check_blocks_before_confirm_box():
    async def main():
        reqs = []
        ts, agent = toolset(reqs, seen_ids={"c1"})

        async def check(action, args, ctx):
            return "ยังมีของข้างใน 2 รายการ" if action == "deleteCard" else None
        agent.check = check
        ctx = Ctx("t1", "tok", "ลบการ์ด ทบทวนฐานข้อมูล", agent=agent)
        bridge.use(FakeBridge(ctx.owner))
        text, err = await ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx)
        assert err and ctx.pending is None and "ยังมีของข้างใน 2 รายการ" in text
        assert ctx.actions[-1].phase == "failed" and ctx.actions[-1].detail == "ยังมีของข้างใน 2 รายการ"
        assert not any(m == "DELETE" for m, _ in reqs)

        async def broken(*a):
            raise RuntimeError("พัง")
        agent.check = broken                                  # hook พัง = ไม่ขวาง ระบบปลายทางตรวจซ้ำเอง
        text, err = await ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx)
        assert not err and ctx.pending is not None
    asyncio.run(main())

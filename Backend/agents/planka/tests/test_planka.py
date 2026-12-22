"""เทสต์เฉพาะของ sub agent Planka: การค้น action ด้วยศัพท์ของ Planka และขั้นตอนบนหน้าจอ (usecases.yaml)"""
from app.subagent import registry
from app.subagent.base import highlight, navigate

ui = registry.get_agent("planka").usecases       # ขั้นตอนบนหน้าจอจาก agents/planka/usecases.yaml


# ------------------------------------------------------------------ ค้น action

def test_search_finds_actions_with_planka_words():
    cat = registry.get_agent("planka").catalog
    assert cat.use_search
    assert cat.search("ลบการ์ด", 1)[0]["action_id"] == "deleteCard"      # policy.synonyms: การ์ด -> card
    assert cat.search("create list", 1)[0]["action_id"] == "createList"
    assert cat.search("list boards", 1)[0]["action_id"] == "getBoard"
    assert all(a["action_id"] != "getUsers" for a in cat.search("users", 20))   # ถูก block


# ------------------------------------------------------------------ หน้าจอ (usecases.yaml)

def test_created_card_goes_to_board_and_highlights_card():
    steps = ui("createCard", {"listId": "l1", "name": "x"},
               {"item": {"id": "c9", "boardId": "b1", "listId": "l1"}}, "done")
    assert steps == [navigate("/boards/b1"),
                     highlight('[data-rbd-draggable-id="card:c9"]', "การ์ดใหม่อยู่ตรงนี้")]


def test_pending_highlights_target_without_navigating():
    steps = ui("deleteCard", {"id": "c1"}, None, "pending")
    assert [s["do"] for s in steps] == ["highlight"]
    assert steps[0]["selector"] == '[data-rbd-draggable-id="card:c1"]'
    assert ui("createCard", {"listId": "l1"}, None, "pending")[0]["selector"] \
        == '[data-rbd-draggable-id="list:l1"]'


def test_comment_opens_card_and_unknown_actions_do_nothing():
    assert ui("createComment", {"cardId": "c1", "text": "x"}, {"item": {}}, "done") \
        == [navigate("/cards/c1")]
    assert ui("getProjects", {}, {"items": []}, "read") == []
    assert ui("getCard", {"id": "c1"}, {}, "read") \
        == [{**highlight('[data-rbd-draggable-id="card:c1"]', "การ์ดที่กำลังดู"), "optional": True}]  # ไม่รู้บอร์ด -> ไฮไลต์อย่างเดียว


def test_every_step_passes_core_validation():
    """ทุก step ที่ usecases.yaml สร้างต้องผ่านการตรวจของแกนกลาง (ไม่ถูกทิ้งเงียบ ๆ)"""
    agent = registry.get_agent("planka")
    item = {"item": {"id": "x1", "boardId": "b1"}}
    args = {"id": "x1", "listId": "l1", "cardId": "c1", "boardId": "b1"}
    for phase in ("read", "pending", "done"):
        for action in agent.catalog.actions:
            raw = ui(action, args, item, phase)
            assert agent.ui_steps(action, args, item, phase) == raw, (action, phase)


def test_usecases_match_old_ui():
    """usecases.yaml ให้ขั้นตอนเหมือน ui.py เดิมทุกกรณี (ตารางผลเดิมเก็บไว้ใน tests/ui_baseline.json)
    ต่างกันแค่ optional: true ที่ใส่ให้ขั้นตอนตอนอ่าน/ตอนรอยืนยัน (หาไม่เจอ = ข้ามเงียบ ๆ เหมือนเดิม)"""
    import json
    from pathlib import Path
    base = json.loads((Path(__file__).parent / "ui_baseline.json").read_text(encoding="utf-8"))
    for action, phase, ai, ri, old in base["cases"]:
        new = ui(action, dict(base["args"][ai]), base["results"][ri], phase)
        assert [{k: v for k, v in s.items() if k != "optional"} for s in new] == old, (action, phase, ai, ri)
        for s in new:
            if s["do"] != "navigate":
                assert s.get("optional", False) == (phase != "done"), (action, phase, s)


# ------------------------------------------------------------------ rules.py (present / check)

import asyncio

from agents.planka import rules

PROJECTS = {
    "items": [{"id": "1932138620068562024", "name": "ทดลองสร้าง17/12"},
              {"id": "1906017265132766212", "name": "มหาวิทยาลัยทดสอบ"}],
    "included": {"boards": [{"id": "1906017266936316934", "name": "ตารางสอบ",
                             "projectId": "1906017265132766212"}],
                 "users": [{"id": "u1", "name": "Demo"}]},
}


def test_projects_carry_their_own_boards():
    out = rules.present("getProjects", {}, PROJECTS)
    empty, uni = out["items"]
    assert empty["boardCount"] == 0 and empty["boards"] == []      # เหตุการณ์จริง: โปรเจกต์ว่าง
    assert uni["boardCount"] == 1 and uni["boards"][0]["name"] == "ตารางสอบ"
    assert "boards" not in out["included"] and out["included"]["users"]
    assert rules.present("getBoard", {}, PROJECTS) is PROJECTS         # action อื่นไม่แตะ


def test_boardcount_zero_survives_result_text():
    from app.openapi.catalog import result_text
    text = result_text(rules.present("getProjects", {}, PROJECTS))
    assert '"name":"ทดลองสร้าง17/12","boardCount":0' in text


class FakeCtx:
    def __init__(self, status, data):
        self.calls, self.status, self.data = [], status, data

    async def http(self, method, path, query=None, body=None, body_format="json"):
        self.calls.append((method, path))
        return self.status, self.data


def test_delete_project_checks_boards_in_planka():
    async def main():
        has = FakeCtx(200, {"item": {"id": "p1", "name": "มหาวิทยาลัยทดสอบ"},
                            "included": {"boards": [{"id": "b1", "name": "ตารางสอบ", "projectId": "p1"}]}})
        reason = await rules.check("deleteProject", {"id": "p1"}, has)
        assert has.calls == [("GET", "/api/projects/p1")]
        assert "ตารางสอบ" in reason and "1 บอร์ด" in reason

        empty = FakeCtx(200, {"item": {"id": "p2", "name": "ทดลองสร้าง17/12"}, "included": {"boards": []}})
        assert await rules.check("deleteProject", {"id": "p2"}, empty) is None
        assert await rules.check("deleteProject", {"id": "x"}, FakeCtx(404, {})) is None
        assert await rules.check("deleteBoard", {"id": "b1"}, has) is None
    asyncio.run(main())

"""เทสต์เฉพาะของ sub agent Planka: การค้น action ด้วยศัพท์ของ Planka และแผนที่หน้าจอ (ui.py)"""
from agents.planka.ui import ui
from app.subagent import registry
from app.subagent.base import highlight, navigate


# ------------------------------------------------------------------ ค้น action

def test_search_finds_actions_with_planka_words():
    cat = registry.get_agent("planka").catalog
    assert cat.use_search
    assert cat.search("ลบการ์ด", 1)[0]["action_id"] == "deleteCard"      # policy.synonyms: การ์ด -> card
    assert cat.search("create list", 1)[0]["action_id"] == "createList"
    assert cat.search("list boards", 1)[0]["action_id"] == "getBoard"
    assert all(a["action_id"] != "getUsers" for a in cat.search("users", 20))   # ถูก block


# ------------------------------------------------------------------ หน้าจอ (ui.py)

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
        == [highlight('[data-rbd-draggable-id="card:c1"]', "การ์ดที่กำลังดู")]   # ไม่รู้บอร์ด -> ไฮไลต์อย่างเดียว


def test_every_step_passes_core_validation():
    """ทุก step ที่ ui.py สร้างต้องผ่านการตรวจของแกนกลาง (ไม่ถูกทิ้งเงียบ ๆ)"""
    agent = registry.get_agent("planka")
    item = {"item": {"id": "x1", "boardId": "b1"}}
    args = {"id": "x1", "listId": "l1", "cardId": "c1", "boardId": "b1"}
    for phase in ("read", "pending", "done"):
        for action in agent.catalog.actions:
            raw = ui(action, args, item, phase)
            assert agent.ui_steps(action, args, item, phase) == raw, (action, phase)

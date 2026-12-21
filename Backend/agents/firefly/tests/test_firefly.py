"""เทสต์เฉพาะของ sub agent Firefly III: นโยบาย action, การค้นด้วยศัพท์ไทย, rules.py และหน้าจอ (ui.py)
ข้อมูลตัวอย่างย่อจากผลจริงของ Firefly 6.7 (JSON:API)"""
import asyncio

from agents.firefly import rules
from agents.firefly.ui import account_row, tx_row, ui
from app.openapi.catalog import flatten_jsonapi, item_name
from app.subagent import registry
from app.subagent.base import highlight, navigate

SPLIT = {
    "user": "1", "transaction_journal_id": "4", "type": "withdrawal",
    "date": "2026-12-21T00:00:00+07:00", "order": 0, "currency_id": "41", "currency_code": "THB",
    "currency_symbol": "฿", "currency_decimal_places": 2, "primary_currency_code": "THB",
    "amount": "50.000000000000", "pc_amount": "50.000000000000", "foreign_amount": None,
    "source_balance_after": "-50.000000000000", "description": "ข้าวมันไก่",
    "source_id": "1", "source_name": "บัญชีกสิกร", "source_type": "Asset account",
    "destination_id": "7", "destination_name": "ร้านข้าวมันไก่", "destination_type": "Expense account",
    "budget_id": "1", "budget_name": "ค่าอาหาร", "category_id": "1", "category_name": "อาหาร",
    "tags": [], "notes": None, "reconciled": False, "import_hash_v2": "abc",
}
TX_LIST = {
    "data": [{"type": "transactions", "id": "4", "attributes": {
        "created_at": "2026-12-21T23:59:00+07:00", "user": "1", "group_title": None,
        "transactions": [SPLIT]}, "links": {"self": "x"}}],
    "meta": {"pagination": {"total": 1, "count": 1, "per_page": 50, "current_page": 1, "total_pages": 1}},
}
ACCOUNT = {"data": {"type": "accounts", "id": "1", "attributes": {
    "created_at": "x", "active": True, "order": 0, "name": "บัญชีกสิกร", "type": "asset",
    "account_role": "defaultAsset", "currency_id": "41", "currency_code": "THB",
    "currency_decimal_places": 2, "current_balance": "23136.000000000000", "iban": None,
    "virtual_balance": "0.000000000000", "object_group_id": None, "zoom_level": None}}}


def flat(raw, action="listTransaction"):
    return rules.adapt(action, {}, flatten_jsonapi(raw))


# ------------------------------------------------------------------ นโยบาย action

def test_policy_blocks_admin_and_keeps_money_actions():
    actions = registry.get_agent("firefly").catalog.actions
    for blocked in ("listUser", "storeWebhook", "destroyData", "exportTransactions",
                    "updateConfiguration", "deleteTransactionJournal", "storeRule", "storeRecurrence",
                    "enableCurrency"):
        assert blocked not in actions, blocked
    for ok in ("listRule", "listCurrency", "listAccount", "storeTransaction", "updateTransaction",
               "insightExpenseCategory", "getBasicSummary"):
        assert ok in actions, ok
    assert actions["deleteTransaction"].risk == "destructive"
    assert actions["deleteAccount"].risk == "destructive"
    assert actions["storeTransaction"].risk == "write"
    assert actions["storeTransaction"].defaults == {"error_if_duplicate_hash": True}


def test_search_finds_actions_with_thai_money_words():
    cat = registry.get_agent("firefly").catalog
    assert cat.use_search
    assert cat.search("บันทึกรายจ่าย", 1)[0]["action_id"] == "storeTransaction"
    assert cat.search("สรุปรายจ่ายตามหมวด", 1)[0]["action_id"] == "insightExpenseCategory"
    assert cat.search("ลบรายการ", 1)[0]["action_id"] == "deleteTransaction"
    assert "listAccount" in [a["action_id"] for a in cat.search("list account", 3)]
    assert all(a["action_id"] != "listUser" for a in cat.search("users", 20))


# ------------------------------------------------------------------ rules.py

def test_adapt_gives_transaction_groups_a_name():
    items = flat(TX_LIST)["items"]
    assert item_name(items[0]) == "ข้าวมันไก่"
    titled = {"data": {"type": "transactions", "id": "9", "attributes": {
        "group_title": "ทริปเชียงใหม่", "transactions": [SPLIT, {**SPLIT, "description": "ที่พัก"}]}}}
    assert item_name(flat(titled, "getTransaction")["item"]) == "ทริปเชียงใหม่"
    split_only = {"data": {"type": "transactions", "id": "9", "attributes": {
        "group_title": None, "transactions": [SPLIT, {**SPLIT, "description": "ที่พัก"}]}}}
    assert item_name(flat(split_only, "getTransaction")["item"]) == "ข้าวมันไก่ + ที่พัก"
    assert rules.adapt("x", {}, ["not", "a", "dict"]) == ["not", "a", "dict"]


def test_present_keeps_only_what_answers_the_user():
    out = rules.present("listTransaction", {}, flat(TX_LIST))
    assert out["items"] == [{
        "id": "4", "date": "2026-12-21", "type": "withdrawal", "description": "ข้าวมันไก่",
        "amount": "50", "currency_code": "THB", "source_name": "บัญชีกสิกร",
        "source_type": "Asset account", "destination_name": "ร้านข้าวมันไก่",
        "destination_type": "Expense account", "category_name": "อาหาร", "budget_name": "ค่าอาหาร"}]
    assert out["pagination"] == {"total": 1, "current_page": 1, "total_pages": 1}

    acc = rules.present("getAccount", {}, flat(ACCOUNT, "getAccount"))["item"]
    assert acc == {"id": "1", "name": "บัญชีกสิกร", "type": "asset", "account_role": "defaultAsset",
                   "active": True, "current_balance": "23136", "currency_code": "THB",
                   "virtual_balance": "0"}


def test_present_cleans_insight_numbers():
    raw = [{"id": "3", "name": "ค่าบ้าน", "difference": "-1200.000000000000", "difference_float": -1200,
            "currency_id": "41", "currency_code": "THB"}]
    assert rules.present("insightExpenseCategory", {}, raw) == [
        {"id": "3", "name": "ค่าบ้าน", "difference": "-1200", "difference_float": -1200, "currency_code": "THB"}]


class FakeCtx:
    """ctx จำลอง: อ่านบัญชี id 1 ได้ บัญชีอื่นไม่พบ"""
    def __init__(self):
        self.calls = []

    async def http(self, method, path, query=None, body=None, body_format="json"):
        self.calls.append((method, path))
        if path == "/api/v1/accounts/1":
            return 200, ACCOUNT
        return 404, {"message": "not found"}


def summarize(action, args, ctx=None):
    return asyncio.run(rules.summarize(action, args, ctx or FakeCtx()))


def test_summarize_reads_like_a_sentence_with_real_account_names():
    ctx = FakeCtx()
    text = summarize("storeTransaction", {"transactions": [{
        "type": "withdrawal", "date": "2026-12-22", "amount": "50", "currency_code": "THB",
        "description": "ข้าวมันไก่", "source_id": "1", "destination_name": "ร้านป้า",
        "category_name": "อาหาร"}]}, ctx)
    assert text == ("รายจ่าย 50 บาท “ข้าวมันไก่” วันที่ อังคาร 22 ธ.ค. 2569 "
                    "จาก บัญชีกสิกร → ร้านป้า หมวด อาหาร")
    assert ctx.calls == [("GET", "/api/v1/accounts/1")]        # ชื่อมาจากระบบ ไม่ใช่จากโมเดล
    transfer = summarize("storeTransaction", {"transactions": [{
        "type": "transfer", "amount": "10", "source_id": "1", "destination_id": "99"}]})
    assert transfer == "โอน 10 จาก บัญชีกสิกร → บัญชี id 99"     # อ่านไม่ได้ = แสดง id
    assert summarize("updateTransaction", {"id": "4", "transactions": [{"amount": "60"}]}) == "แก้เป็น 60"
    assert summarize("deleteTransaction", {"id": "4"}) is None
    assert summarize("storeTransaction", {}) is None


# ------------------------------------------------------------------ หน้าจอ (ui.py)

def test_done_opens_the_new_item_with_page_reload():
    assert ui("storeTransaction", {}, {"item": {"id": "12"}}, "done") \
        == [navigate("/transactions/show/12", reload=True)]
    assert ui("updateAccount", {"id": "3"}, {"item": {"id": "3"}}, "done") \
        == [navigate("/accounts/show/3", reload=True)]
    assert ui("deleteTransaction", {"id": "4"}, None, "done") == []      # ไม่มีหน้าให้เปิดแล้ว


def test_pending_and_read_only_highlight_never_reload():
    assert ui("deleteTransaction", {"id": "4"}, None, "pending") \
        == [highlight(tx_row("4"), "จะลบรายการนี้", wait=1500)]
    assert ui("updateAccount", {"id": "1"}, None, "pending")[0]["selector"] == account_row("1")
    assert ui("getTransaction", {"id": "4"}, {}, "read")[0]["do"] == "highlight"
    assert ui("listTransaction", {}, {"items": []}, "read") == []


def test_every_step_passes_core_validation():
    agent = registry.get_agent("firefly")
    item = {"item": {"id": "5"}}
    for phase in ("read", "pending", "done"):
        for action in agent.catalog.actions:
            raw = ui(action, {"id": "5"}, item, phase)
            assert agent.ui_steps(action, {"id": "5"}, item, phase) == raw, (action, phase)

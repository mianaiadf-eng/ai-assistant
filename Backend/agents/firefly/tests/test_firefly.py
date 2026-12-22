"""เทสต์เฉพาะของ sub agent Firefly III: นโยบาย action, การค้นด้วยศัพท์ไทย, rules.py และหน้าจอ (usecases.yaml)
ข้อมูลตัวอย่างย่อจากผลจริงของ Firefly 6.7 (JSON:API)"""
import asyncio

from agents.firefly import rules
from app.openapi.catalog import flatten_jsonapi, item_name
from app.subagent import registry
from app.subagent.base import highlight, navigate

ui = registry.get_agent("firefly").usecases      # ขั้นตอนบนหน้าจอจาก agents/firefly/usecases.yaml


def tx_row(group_id) -> str:
    return f'tr[data-id="{group_id}"][data-count]'


def account_row(account_id) -> str:
    return f'tr[data-id="{account_id}"]:not([data-count]):not([data-date])'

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
        "id": "4", "transaction_journal_id": "4",       # ใช้แก้/คงส่วนนี้ไว้ (ดู rules.plan_update)
        "date": "2026-12-21", "type": "withdrawal", "description": "ข้าวมันไก่",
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


# ------------------------------------------------------------------ หน้าจอ (usecases.yaml)

def test_done_opens_the_new_item_with_page_reload():
    assert ui("storeTransaction", {}, {"item": {"id": "12"}}, "done") \
        == [navigate("/transactions/show/12", reload=True)]
    assert ui("updateAccount", {"id": "3"}, {"item": {"id": "3"}}, "done") \
        == [navigate("/accounts/show/3", reload=True)]
    assert ui("deleteTransaction", {"id": "4"}, None, "done") == []      # ไม่มีหน้าให้เปิดแล้ว


def test_pending_and_read_only_highlight_never_reload():
    assert ui("deleteTransaction", {"id": "4"}, None, "pending") \
        == [{**highlight(tx_row("4"), "จะลบรายการนี้", wait=1500), "optional": True}]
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


# ------------------------------------------------------------------ กล่องยืนยันและการตรวจ id (ผ่าน toolset จริง)
# Firefly จำลอง: บัญชี 1 "บัญชีกสิกร", บัญชี 2 "บัญชีออมทรัพย์", รายการ 4 (ส่วนเดียว, journal 4),
# รายการ 10 แยกจ่าย 2 ส่วน (journal 21 "ค่าอาหาร", journal 22 "ค่าเดินทาง")

import json as _json

import httpx

from app.services.turns import owner_of
from app.subagent.base import AgentCtx
from app.subagent.toolset import SubAgentToolset


def _account(acc_id, name):
    return {"data": {"type": "accounts", "id": acc_id, "attributes": {"name": name, "type": "asset"}}}


SPLIT_GROUP = {"data": {"type": "transactions", "id": "10", "attributes": {
    "group_title": "ซื้อของตลาด", "transactions": [
        {**SPLIT, "transaction_journal_id": "21", "description": "ค่าอาหาร", "amount": "300.000000000000"},
        {**SPLIT, "transaction_journal_id": "22", "description": "ค่าเดินทาง", "amount": "80.000000000000"},
    ]}}}
SINGLE_GROUP = {"data": TX_LIST["data"][0]}
FIREFLY = {
    "/api/v1/accounts/1": _account("1", "บัญชีกสิกร"),
    "/api/v1/accounts/2": _account("2", "บัญชีออมทรัพย์"),
    "/api/v1/accounts": {"data": [_account("1", "บัญชีกสิกร")["data"], _account("2", "บัญชีออมทรัพย์")["data"]]},
    "/api/v1/transactions": {"data": [SPLIT_GROUP["data"], SINGLE_GROUP["data"]]},
    "/api/v1/transactions/10": SPLIT_GROUP,
    "/api/v1/transactions/4": SINGLE_GROUP,
}


def firefly(monkeypatch, reqs: list, routes: dict | None = None):
    """sub agent Firefly จริง (spec + policy + rules) ที่คุยกับ Firefly จำลอง (บันทึกทุก request ใน reqs)"""
    routes = FIREFLY if routes is None else routes
    agent = registry.get_agent("firefly")

    def handler(request: httpx.Request) -> httpx.Response:
        body = _json.loads(request.content) if request.content else None
        reqs.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path in routes:
            return httpx.Response(200, json=routes[request.url.path])
        if request.method == "GET":
            return httpx.Response(404, json={"message": "Resource not found"})
        return httpx.Response(200, json={"data": {"type": "transactions", "id": "99", "attributes": {}}})

    monkeypatch.setattr(agent, "transport", httpx.MockTransport(handler))
    ts = SubAgentToolset(agent)
    ctx = AgentCtx(agent=agent, tenant_id="t", owner=owner_of("t", "tok"), token="tok")
    return ts, ctx


def call(ts, ctx, action_id, args):
    return asyncio.run(ts.run("call_action", {"action_id": action_id, "args": args}, ctx))


def read_accounts_and_groups(ts, ctx):
    """อ่านข้อมูลก่อน (แบบที่โมเดลต้องทำ) id ที่ได้จะถือว่าเคยเห็น"""
    for action_id, args in (("listAccount", {}), ("listTransaction", {}), ("getTransaction", {"id": "10"}),
                            ("getTransaction", {"id": "4"})):
        text, err = call(ts, ctx, action_id, args)
        assert not err, text


def writes(reqs):
    return [(m, p, b) for m, p, b in reqs if m != "GET"]


# ---- 1. กล่องยืนยันต้องแสดงชื่อบัญชีตาม id (Firefly ใช้ id ก่อนชื่อเสมอ)

def test_confirm_box_shows_the_account_of_the_id_not_the_model_name(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "storeTransaction", {"transactions": [{
        "type": "withdrawal", "date": "2026-12-22", "amount": "50", "description": "ข้าวมันไก่",
        "source_id": "2", "source_name": "บัญชีกสิกร", "destination_name": "ร้านป้า"}]})
    assert not err, text
    summary = ctx.pending.summary
    assert "บัญชีออมทรัพย์" in summary                      # บัญชีที่ Firefly จะตัดเงินจริง
    assert "จาก บัญชีกสิกร" not in summary                  # ไม่แสดงชื่อจากโมเดลเหมือนเป็นชื่อที่ถูก
    assert "⚠" in summary and "“บัญชีกสิกร”" in summary     # แต่บอกว่าชื่อที่ส่งมาไม่ตรง
    assert writes(reqs) == []                               # ยังไม่ได้บันทึกจริง


def test_confirm_box_checks_destination_side_too():
    ctx = FakeCtx()      # บัญชี 1 = บัญชีกสิกร, บัญชีอื่นอ่านไม่ได้
    text = summarize("storeTransaction", {"transactions": [{
        "type": "transfer", "amount": "10", "source_name": "บัญชีกสิกร",
        "destination_id": "1", "destination_name": "บัญชีออมทรัพย์"}]}, ctx)
    assert text.startswith("โอน 10 จาก บัญชีกสิกร → บัญชีกสิกร (⚠")
    assert "“บัญชีออมทรัพย์”" in text and ("GET", "/api/v1/accounts/1") in ctx.calls


def test_unreadable_account_never_shows_model_name_as_fact():
    text = summarize("storeTransaction", {"transactions": [{
        "type": "withdrawal", "amount": "10", "source_id": "77", "source_name": "บัญชีกสิกร",
        "destination_name": "ร้านป้า"}]})
    assert text.startswith("รายจ่าย 10 จาก บัญชี id 77 (⚠")   # ชื่อจริงอ่านไม่ได้: แสดง id พร้อมคำเตือน
    assert "จาก บัญชีกสิกร" not in text


def test_matching_name_and_id_shows_plain_name():
    text = summarize("storeTransaction", {"transactions": [{
        "type": "withdrawal", "amount": "10", "source_id": "1", "source_name": " บัญชีกสิกร ",
        "destination_name": "ร้านป้า"}]})
    assert text == "รายจ่าย 10 จาก บัญชีกสิกร → ร้านป้า"


# ---- 2. id ที่ซ้อนอยู่ใน transactions[] ต้องผ่านกฎ R6 (ห้ามเดา id)

def test_guessed_account_id_inside_transactions_is_rejected(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    for field in ("source_id", "destination_id", "category_id", "budget_id", "bill_id"):
        text, err = call(ts, ctx, "storeTransaction", {"transactions": [{
            "type": "withdrawal", "date": "2026-12-22", "amount": "50", "description": "x",
            "source_id": "1", "destination_name": "ร้านป้า", field: "555"}]})
        assert err and "555" in text, field
        assert ctx.pending is None
    # ทุก split ถูกตรวจ ไม่ใช่แค่ split แรก
    text, err = call(ts, ctx, "storeTransaction", {"transactions": [
        {"type": "withdrawal", "date": "2026-12-22", "amount": "5", "description": "a", "source_id": "1"},
        {"type": "withdrawal", "date": "2026-12-22", "amount": "5", "description": "b", "source_id": "8"}]})
    assert err and "8" in text and ctx.pending is None
    assert writes(reqs) == []


def test_seen_nested_ids_and_free_text_ids_still_pass(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "storeTransaction", {"transactions": [{
        "type": "transfer", "date": "2026-12-22", "amount": "50", "description": "โอนเก็บ",
        "source_id": "1", "destination_id": "2",
        "external_id": "INV-2026-001"}]})                  # ข้อความอิสระของผู้ใช้ ไม่ใช่การอ้างถึงข้อมูล
    assert not err, text
    assert ctx.pending is not None


# ---- 3. แก้รายการแยกจ่าย: ส่วนอื่นต้องไม่หาย

def test_present_shows_journal_ids_of_split_groups():
    shown = rules.present("getTransaction", {"id": "10"}, flatten_jsonapi(SPLIT_GROUP))
    assert [s["transaction_journal_id"] for s in shown["item"]["splits"]] == ["21", "22"]
    single = rules.present("getTransaction", {"id": "4"}, flatten_jsonapi(SINGLE_GROUP))
    assert single["item"]["transaction_journal_id"] == "4"  # ใช้คงส่วนเดิมไว้ตอนเพิ่มส่วนใหม่


def test_split_update_without_journal_id_is_refused(monkeypatch):
    """Firefly สร้างส่วนใหม่ให้ split ที่ไม่มี transaction_journal_id แล้วลบทุกส่วนเดิมที่ไม่ได้อ้างถึง"""
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "updateTransaction", {"id": "10", "transactions": [{"amount": "350"}]})
    assert err and ctx.pending is None
    assert "21" in text and "22" in text                    # บอกโมเดลว่ามีส่วนไหนบ้าง
    assert "call_action ใหม่" in text and "บอกผู้ใช้" not in text   # โมเดลแก้เองได้ ไม่ต้องรบกวนผู้ใช้
    assert writes(reqs) == []


def test_split_update_with_journal_of_another_group_is_refused(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)                        # journal 4 เคยเห็น แต่เป็นของรายการ 4
    text, err = call(ts, ctx, "updateTransaction", {"id": "10", "transactions": [
        {"transaction_journal_id": "4", "amount": "1"}, {"transaction_journal_id": "21"},
        {"transaction_journal_id": "22"}]})
    assert err and ctx.pending is None and writes(reqs) == []


def test_guessed_journal_id_is_rejected_by_r6(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "updateTransaction", {"id": "10", "transactions": [
        {"transaction_journal_id": "21", "amount": "350"}, {"transaction_journal_id": "23"}]})
    assert err and "23" in text and "ไม่ได้มาจากผลการอ่าน" in text
    assert ctx.pending is None and writes(reqs) == []


def test_editing_one_split_keeps_the_others(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    args = {"id": "10", "group_title": "ซื้อของตลาด", "transactions": [
        {"transaction_journal_id": "21", "amount": "350"}, {"transaction_journal_id": "22"}]}
    text, err = call(ts, ctx, "updateTransaction", args)
    assert not err, text
    summary = ctx.pending.summary
    assert "ค่าอาหาร" in summary and "350" in summary
    assert "“ค่าเดินทาง” คงเดิม" in summary
    assert "ชื่อรายการเป็น" not in summary                 # ส่งชื่อเดิมกลับมาตามที่ Firefly บังคับ ไม่ใช่การเปลี่ยนชื่อ

    from app.services import pending
    from app.subagent.toolset import execute_confirmed
    rec = pending.take(ctx.pending.id, "t", "tok")
    asyncio.run(execute_confirmed(ctx.agent, rec, AgentCtx(agent=ctx.agent, tenant_id="t",
                                                            owner=owner_of("t", "tok"), token="tok")))
    put = [b for m, p, b in reqs if m == "PUT"]
    assert len(put) == 1
    journals = {s["transaction_journal_id"] for s in put[0]["transactions"]}
    assert journals == {"21", "22"}                         # Firefly จะไม่ลบส่วนไหน


def test_single_split_update_needs_no_journal_id(monkeypatch):
    """รายการส่วนเดียว: Firefly แก้ส่วนนั้นเสมอ (GroupUpdateService) ไม่ต้องระบุ journal"""
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "updateTransaction", {"id": "4", "transactions": [{"amount": "60"}]})
    assert not err, text
    assert ctx.pending is not None


def test_split_check_fails_closed_when_group_cannot_be_read(monkeypatch):
    reqs = []
    routes = {k: v for k, v in FIREFLY.items() if k != "/api/v1/transactions/10"}
    ts, ctx = firefly(monkeypatch, reqs, routes)
    ts.seen_ids.update({"10", "21", "22"})
    text, err = call(ts, ctx, "updateTransaction", {"id": "10", "group_title": "ซื้อของตลาด", "transactions": [
        {"transaction_journal_id": "21", "amount": "350"}, {"transaction_journal_id": "22"}]})
    assert err and ctx.pending is None and writes(reqs) == []


def confirm(ctx):
    """กดยืนยันงานที่รออยู่ แล้วคืน body ของ PUT ที่ส่งให้ Firefly จริง"""
    from app.services import pending
    from app.subagent.toolset import execute_confirmed
    rec = pending.take(ctx.pending.id, "t", "tok")
    asyncio.run(execute_confirmed(ctx.agent, rec, AgentCtx(agent=ctx.agent, tenant_id="t",
                                                            owner=owner_of("t", "tok"), token="tok")))


def sent(reqs):
    put = [b for m, p, b in reqs if m == "PUT"]
    assert len(put) == 1
    return put[0]


def test_unmentioned_split_is_kept_and_title_filled_by_code(monkeypatch):
    """โมเดลส่งแค่ส่วนที่แก้ ระบบเติมส่วนที่เหลือ (คงเดิม) และ group_title เดิมจาก Firefly ให้เอง"""
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "updateTransaction", {"id": "10", "transactions": [
        {"transaction_journal_id": "21", "amount": "350"}]})
    assert not err, text
    assert "“ค่าอาหาร”: แก้เป็น 350" in ctx.pending.summary and "“ค่าเดินทาง” คงเดิม" in ctx.pending.summary
    assert writes(reqs) == []
    confirm(ctx)
    body = sent(reqs)
    assert body["transactions"] == [{"transaction_journal_id": "21", "amount": "350"},
                                    {"transaction_journal_id": "22"}]
    assert body["group_title"] == "ซื้อของตลาด"


def test_add_split_to_split_group(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "updateTransaction", {"id": "10", "transactions": [
        {"description": "ค่าน้ำ", "amount": "20", "destination_name": "ร้านน้ำ"}]})
    assert not err, text
    summary = ctx.pending.summary
    assert "เพิ่มส่วนใหม่: รายจ่าย 20 “ค่าน้ำ” จาก บัญชีกสิกร → ร้านน้ำ" in summary
    assert "“ค่าอาหาร” คงเดิม" in summary and "“ค่าเดินทาง” คงเดิม" in summary
    confirm(ctx)
    new, *kept = sent(reqs)["transactions"]
    # type และบัญชีร่วม (ต้นทางของรายจ่าย) มาจากรายการเดิม: ขาดไป Firefly จะไม่สร้างส่วนใหม่โดยไม่แจ้ง
    assert new == {"description": "ค่าน้ำ", "amount": "20", "destination_name": "ร้านน้ำ",
                   "type": "withdrawal", "source_id": "1"}
    assert kept == [{"transaction_journal_id": "21"}, {"transaction_journal_id": "22"}]


def test_new_split_needs_its_own_side_or_model_asks(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "updateTransaction", {"id": "10", "transactions": [
        {"description": "ค่าน้ำ", "amount": "20"}]})
    assert err and ctx.pending is None
    assert "destination_name" in text and "ถามผู้ใช้" in text and "call_action ใหม่" in text
    assert writes(reqs) == []


def test_add_split_to_single_split_transaction(monkeypatch):
    """รายการส่วนเดียว (ยังไม่มีชื่อรายการ) กลายเป็นรายการแยกจ่าย: ต้องมีชื่อรายการจากผู้ใช้"""
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    new = {"description": "น้ำแข็ง", "amount": "10", "destination_name": "ร้านข้าวมันไก่"}
    text, err = call(ts, ctx, "updateTransaction", {"id": "4", "transactions": [new, dict(new)]})
    assert err and "group_title" in text and "ถามผู้ใช้" in text and ctx.pending is None
    text, err = call(ts, ctx, "updateTransaction", {"id": "4", "group_title": "มื้อเที่ยง",
                                                    "transactions": [new]})
    # ส่งมาส่วนเดียวในรายการส่วนเดียว = แก้ส่วนนั้น (Firefly แก้ส่วนเดียวที่มีเสมอ)
    assert not err and "แก้เป็น" in ctx.pending.summary


def test_add_split_with_title_keeps_original_split(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "updateTransaction", {"id": "4", "group_title": "มื้อเที่ยง", "transactions": [
        {"transaction_journal_id": "4"},
        {"description": "น้ำแข็ง", "amount": "10", "destination_name": "ร้านข้าวมันไก่"}]})
    assert not err, text
    assert "ชื่อรายการเป็น “มื้อเที่ยง”" in ctx.pending.summary
    assert "“ข้าวมันไก่” คงเดิม" in ctx.pending.summary and "เพิ่มส่วนใหม่" in ctx.pending.summary
    confirm(ctx)
    body = sent(reqs)
    assert body["group_title"] == "มื้อเที่ยง"
    assert body["transactions"][0] == {"transaction_journal_id": "4"}
    assert body["transactions"][1]["type"] == "withdrawal" and body["transactions"][1]["source_id"] == "1"


def test_changing_shared_account_or_type_of_split_group_goes_to_user(monkeypatch):
    """Firefly เปลี่ยนบัญชีร่วมของทุกส่วนพร้อมกัน (ตรวจกับ Firefly จริงแล้ว) จึงไม่ทำผ่านผู้ช่วย"""
    for change in ({"source_id": "2"}, {"source_name": "บัญชีออมทรัพย์"}, {"type": "deposit"}):
        reqs = []
        ts, ctx = firefly(monkeypatch, reqs)
        read_accounts_and_groups(ts, ctx)
        text, err = call(ts, ctx, "updateTransaction", {"id": "10", "transactions": [
            {"transaction_journal_id": "21", **change}]})
        assert err and ctx.pending is None, change
        assert "หน้าเว็บ Firefly" in text and "บอกผู้ใช้" in text, change   # ไม่ใช่ Retry
        assert writes(reqs) == []


def test_same_shared_account_by_name_is_fine(monkeypatch):
    reqs = []
    ts, ctx = firefly(monkeypatch, reqs)
    read_accounts_and_groups(ts, ctx)
    text, err = call(ts, ctx, "updateTransaction", {"id": "10", "transactions": [
        {"description": "ค่าน้ำ", "amount": "20", "source_name": "บัญชีกสิกร", "destination_name": "ร้านน้ำ"}]})
    assert not err, text
    confirm(ctx)
    new = sent(reqs)["transactions"][0]
    assert new["source_id"] == "1" and "source_name" not in new


def test_check_alone_refuses_unprepared_split_update():
    """ถ้า prepare ไม่ได้ทำงาน (หรือเติมไม่ครบ) check ต้องไม่ปล่อยให้ส่วนเดิมถูกลบ"""
    class Ctx:
        async def http(self, method, path, query=None, body=None, body_format="json"):
            return (200, SPLIT_GROUP) if path == "/api/v1/transactions/10" else (404, {})

    reason = asyncio.run(rules.check("updateTransaction", {"id": "10", "transactions": [
        {"transaction_journal_id": "21", "amount": "350"}]}, Ctx()))
    assert reason and "ไม่ครบ" in reason


def _group(type_, journals=(("21", "ก"), ("22", "ข")), title="กลุ่ม"):
    shared = {"withdrawal": {"source": ("1", "บัญชีกสิกร")},
              "deposit": {"destination": ("1", "บัญชีกสิกร")},
              "transfer": {"source": ("1", "บัญชีกสิกร"), "destination": ("2", "บัญชีออมทรัพย์")}}[type_]
    return rules.SplitGroup(title, type_, list(journals), shared)


def test_plan_fills_shared_accounts_for_each_type():
    """ตามที่ทดสอบกับ Firefly 6.7.21: รายรับ = ปลายทางร่วม (ส่วนใหม่ต้องมีต้นทาง), โอน = ร่วมทั้งสองฝั่ง"""
    args, reason = rules.plan_update({"id": "9", "transactions": [
        {"description": "ค่าจ้าง", "amount": "5", "source_name": "ลูกค้า"}]}, _group("deposit"))
    assert reason is None
    assert args["transactions"][0] == {"description": "ค่าจ้าง", "amount": "5", "source_name": "ลูกค้า",
                                       "type": "deposit", "destination_id": "1"}
    _, reason = rules.plan_update({"id": "9", "transactions": [
        {"description": "ค่าจ้าง", "amount": "5"}]}, _group("deposit"))
    assert isinstance(reason, rules.Retry) and "source_name" in reason
    args, reason = rules.plan_update({"id": "9", "transactions": [
        {"description": "โอนเพิ่ม", "amount": "5"}]}, _group("transfer"))
    assert reason is None
    assert args["transactions"][0]["source_id"] == "1" and args["transactions"][0]["destination_id"] == "2"


def test_plan_is_idempotent():
    g = _group("withdrawal")
    once, r1 = rules.plan_update({"id": "9", "transactions": [
        {"transaction_journal_id": "22", "amount": "1"},
        {"description": "ใหม่", "amount": "2", "destination_name": "ร้าน"}]}, g)
    twice, r2 = rules.plan_update(once, g)
    assert r1 is None and r2 is None and twice == once

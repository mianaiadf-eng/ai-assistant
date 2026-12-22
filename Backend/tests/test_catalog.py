"""เทสต์แคตตาล็อก action จาก OpenAPI และกฎการยืนยัน (ไม่ต้องต่อเครือข่ายจริง)
รัน: .venv\\Scripts\\python -m pytest -q   (จากโฟลเดอร์ Backend)"""
import asyncio
import json

import httpx
import pytest

from app.openapi.spec import build_actions
from app.services import pending
from app.services.turns import owner_of
from app.subagent.base import AgentCtx, OpenAPI, SubAgent
from app.subagent.toolset import CALL_ACTION, SubAgentToolset, execute_confirmed

SPEC = {
    "openapi": "3.0.0",
    "info": {"title": "Demo"},
    "servers": [{"url": "/api"}],
    "components": {"schemas": {"CardBody": {
        "type": "object",
        "required": ["name"],
        "properties": {
            "name": {"type": "string", "example": "x"},
            "kind": {"type": "string", "enum": ["a", "b"]},
        },
    }}},
    "paths": {
        "/cards/{id}": {
            "get": {"operationId": "getCard", "summary": "Get card", "tags": ["Cards"],
                    "parameters": [{"name": "id", "in": "path", "required": True,
                                    "schema": {"type": "string"}}]},
            "delete": {"operationId": "deleteCard", "summary": "Delete card", "tags": ["Cards"],
                       "parameters": [{"name": "id", "in": "path", "required": True,
                                       "schema": {"type": "string"}}]},
        },
        "/lists/{listId}/cards": {
            "post": {"operationId": "createCard", "summary": "Create card", "tags": ["Cards"],
                     "parameters": [{"name": "listId", "in": "path", "required": True,
                                     "schema": {"type": "string"}}],
                     "requestBody": {"required": True, "content": {"application/json": {
                         "schema": {"$ref": "#/components/schemas/CardBody"}}}}},
        },
        "/lists/{id}": {
            "get": {"operationId": "getList", "summary": "Get list", "tags": ["Lists"],
                    "parameters": [{"name": "id", "in": "path", "required": True,
                                    "schema": {"type": "string"}}]},
        },
        "/lists/{id}/clear": {
            "post": {"operationId": "clearList", "summary": "Clear list", "tags": ["Lists"],
                     "parameters": [{"name": "id", "in": "path", "required": True,
                                     "schema": {"type": "string"}}]},
        },
        "/users": {
            "get": {"operationId": "getUsers", "summary": "Get users", "tags": ["Users"]},
        },
        "/cards/{id}/attachments": {
            "post": {"operationId": "createAttachment", "summary": "Upload", "tags": ["Cards"],
                     "parameters": [{"name": "id", "in": "path", "required": True,
                                     "schema": {"type": "string"}}],
                     "requestBody": {"content": {"multipart/form-data": {"schema": {
                         "type": "object", "required": ["file"],
                         "properties": {"file": {"type": "string", "format": "binary"},
                                        "name": {"type": "string"}}}}}}},
        },
    },
}

POLICY = {
    "blocked_tags": ["Users"],
    "risk": {"clearList": "destructive"},
    "labels": {"deleteCard": "ลบการ์ด"},
}


def make_agent(requests: list, spec: dict | None = None, policy: dict | None = POLICY,
               name: str = "demo") -> SubAgent:
    """sub agent จำลองที่ใช้ openapi (ไม่ต่อเครือข่ายจริง: ทุก request ถูกบันทึกใน requests)"""
    agent = SubAgent(name, "Demo", "ระบบทดสอบ", base_url="http://host",
                     openapi=OpenAPI(spec="x", policy=policy or {}))
    agent.load_spec(spec or SPEC)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.raw_path.decode()))
        if request.method == "GET" and request.url.path == "/api/cards/c1":
            return httpx.Response(200, json={"item": {"id": "c1", "name": "ทบทวนฐานข้อมูล"}})
        if request.method == "GET" and request.url.path == "/api/lists/l1":
            return httpx.Response(200, json={"item": {"id": "l1", "name": "งานที่ต้องทำ"}})
        if request.method == "GET" and request.url.path.startswith("/api/cards/"):
            return httpx.Response(404, json={"code": "E_NOT_FOUND"})
        return httpx.Response(200, json={"item": {"id": "ok"}})

    agent.transport = httpx.MockTransport(handler)
    return agent


def make_catalog(requests: list):
    return make_agent(requests).catalog


def Ctx(tenant: str, token: str, user_msg: str = "", *, agent: SubAgent,
        via_browser: bool = False) -> AgentCtx:
    return AgentCtx(agent=agent, tenant_id=tenant, owner=owner_of(tenant, token),
                    token=token, user_msg=user_msg, via_browser=via_browser)


def toolset(requests: list, seen_ids=None, **kw):
    agent = make_agent(requests, **kw)
    return SubAgentToolset(agent, seen_ids=seen_ids), agent


# ------------------------------------------------------------------ spec

def test_risk_from_method_and_policy():
    actions = build_actions(SPEC, POLICY)
    assert actions["getCard"].risk == "read"
    assert actions["createCard"].risk == "write"
    assert actions["deleteCard"].risk == "destructive"
    assert actions["clearList"].risk == "destructive"   # override จาก policy


def test_blocked_and_multipart_are_hidden():
    actions = build_actions(SPEC, POLICY)
    assert "getUsers" not in actions          # blocked_tags
    assert "createAttachment" not in actions  # อัปโหลดไฟล์ทำผ่านแชตไม่ได้


def test_body_ref_is_resolved_and_slimmed():
    schema = build_actions(SPEC, POLICY)["createCard"].input_schema()
    assert set(schema["properties"]) == {"listId", "name", "kind"}
    assert set(schema["required"]) == {"listId", "name"}
    assert "example" not in schema["properties"]["name"]


def test_validate():
    cat = make_catalog([])
    a = cat.actions["createCard"]
    assert cat.validate(a, {"listId": "l1", "name": "n"}) == []
    errs = " ".join(cat.validate(a, {"listId": "l1", "kind": "zzz", "hack": 1}))
    assert "name" in errs and "kind" in errs and "hack" in errs


def test_path_params_cannot_escape_endpoint():
    cat = make_catalog([])
    path, _, _ = cat.request_parts(cat.actions["deleteCard"], {"id": "../users/1"})
    assert path == "/api/cards/..%2Fusers%2F1"


# ------------------------------------------------------------ การยืนยัน

def run(coro):
    return asyncio.run(coro)


def test_read_runs_immediately():
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"c1"})
    ctx = Ctx("t1", "tok", agent=agent)
    text, err = run(ts.run("call_action", {"action_id": "getCard", "args": {"id": "c1"}}, ctx))
    assert not err and "ทบทวนฐานข้อมูล" in text
    assert reqs == [("GET", "/api/cards/c1")]
    assert ctx.pending is None


def test_guessed_id_is_rejected():
    reqs = []
    ts, agent = toolset(reqs)
    ctx = Ctx("t1", "tok", agent=agent)
    text, err = run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx))
    assert err and "ห้ามเดา id" in text
    assert reqs == [] and ctx.pending is None
    # การอ่านด้วย id ที่ไม่เคยเห็นก็ถูกปฏิเสธเช่นกัน
    _, err = run(ts.run("call_action", {"action_id": "getCard", "args": {"id": "c1"}}, ctx))
    assert err and reqs == []
    # หลังผลการอ่านรายการมี id นี้ (เช่นจาก GET รายการการ์ด) จึงใช้ได้
    ts._remember_ids({"items": [{"id": "c1", "listId": "l1"}]})
    _, err = run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx))
    assert not err and ctx.pending is not None


def test_action_name_used_as_tool_name():
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"c1"})
    ctx = Ctx("t1", "tok", agent=agent)
    _, err = run(ts.run("deleteCard", {"id": "c1"}, ctx))
    assert not err and ctx.pending is not None          # ยังต้องยืนยันเหมือนเดิม
    assert ("DELETE", "/api/cards/c1") not in reqs


def test_destructive_never_runs_without_confirm():
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"c1"})
    ctx = Ctx("t1", "tok", agent=agent)
    text, err = run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx))
    assert not err
    assert ("DELETE", "/api/cards/c1") not in reqs         # ยังไม่ลบจริง
    assert ctx.pending is not None and ctx.pending.risk == "destructive"
    assert ctx.pending.agent == "demo"                      # จำว่างานเป็นของ sub agent ตัวไหน
    # ข้อความยืนยันสร้างจากโค้ด มีชื่อจริงของการ์ดที่ดึงจาก GET
    assert "ลบการ์ด" in ctx.pending.summary and "ทบทวนฐานข้อมูล" in ctx.pending.summary

    # ทำได้ทีละรายการ
    _, err2 = run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx))
    assert err2

    # ผู้ใช้อื่นยืนยันแทนไม่ได้
    assert pending.take(ctx.pending.id, "t1", "someone-else") is None

    rec = pending.take(ctx.pending.id, "t1", "tok")
    assert rec.tool == CALL_ACTION and rec.agent == "demo"
    run(execute_confirmed(agent, rec, Ctx("t1", "tok", agent=agent)))
    assert ("DELETE", "/api/cards/c1") in reqs              # ลบหลังยืนยันเท่านั้น
    assert pending.take(ctx.pending.id, "t1", "tok") is None  # ใช้ซ้ำไม่ได้


def test_expired_pending_cannot_be_confirmed(monkeypatch):
    """รายการรอยืนยันที่เกินอายุ (TTL_SECONDS = 300 วินาที) ยืนยันไม่ได้ และไม่มีคำขอไประบบเดิม"""
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"c1"})
    ctx = Ctx("t1", "tok", agent=agent)
    run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx))
    assert ctx.pending is not None

    now = pending.time.time()
    monkeypatch.setattr(pending.time, "time", lambda: now + pending.TTL_SECONDS + 1)
    assert pending.take(ctx.pending.id, "t1", "tok") is None   # หมดอายุแล้ว
    assert ("DELETE", "/api/cards/c1") not in reqs              # ไม่มีคำขอลบถูกส่งออกไป


def test_destructive_with_unknown_id_is_rejected_before_confirm():
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"nope"})
    ctx = Ctx("t1", "tok", agent=agent)
    text, err = run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "nope"}}, ctx))
    assert err and ctx.pending is None


def test_unknown_or_blocked_action_rejected():
    ts, agent = toolset([])
    ctx = Ctx("t1", "tok", agent=agent)
    for aid in ("getUsers", "createAttachment", "made_up"):
        _, err = run(ts.run("call_action", {"action_id": aid, "args": {}}, ctx))
        assert err


def test_describe_actions():
    ts, agent = toolset([])
    text, err = run(ts.run("describe_actions", {"action_ids": ["createCard"]}, Ctx("t1", "tok", agent=agent)))
    assert not err
    assert json.loads(text)[0]["args_schema"]["required"] == ["listId", "name"]


@pytest.mark.parametrize("risk", ["write", "destructive"])
def test_summary_marks_risk(risk):
    actions = build_actions(SPEC, POLICY)
    a = actions["createCard"] if risk == "write" else actions["deleteCard"]
    s = SubAgentToolset._summary(a, {"listId": "l1", "name": "X"}, None)
    assert ("แก้ไขข้อมูล" if risk == "write" else "ย้อนกลับไม่ได้") in s


# ------------------------------------------------------------- เวลา/ค่าเริ่มต้น

def test_local_time_input_is_sent_as_utc():
    from app.openapi.catalog import to_utc
    assert to_utc("2026-11-12T18:00") == "2026-11-12T11:00:00.000Z"        # เวลาไทย
    assert to_utc("2026-11-12T11:00:00.000Z") == "2026-11-12T11:00:00.000Z"  # UTC อยู่แล้ว


def test_results_show_local_time():
    from app.openapi.catalog import result_text
    text = result_text({"item": {"dueDate": "2026-11-13T02:00:00.000Z", "name": None}})
    assert "2026-11-13T09:00+07:00" in text and "13 พ.ย. 2569" in text
    assert "name" not in text  # ค่าว่างถูกตัดทิ้ง


def test_policy_defaults_fill_missing_args():
    spec = json.loads(json.dumps(SPEC))
    spec["components"]["schemas"]["CardBody"]["properties"]["position"] = {"type": "number"}
    cat = make_agent([], spec=spec,
                     policy={"defaults": {"createCard": {"position": 65536, "name": "d"}}}).catalog
    a = cat.actions["createCard"]
    assert cat.validate(a, {"listId": "l1"}) == []  # name มีค่าเริ่มต้นแล้ว
    _, _, body = cat.request_parts(a, {"listId": "l1", "name": "จริง"})
    assert body == {"name": "จริง", "position": 65536}  # ค่าที่โมเดลส่งชนะค่าเริ่มต้น


# ------------------------------------------------- กันโมเดลอ้างว่าทำสำเร็จ

@pytest.mark.parametrize("user_msg,reply,flagged", [
    ("ลบการ์ด อ่านบทที่ 3", "การ์ด \"อ่านบทที่ 3\" ได้ถูกลบเรียบร้อยแล้วครับ", True),
    ("สร้างการ์ดชื่อ A", "สร้างการ์ดให้แล้วครับ", True),
    ("ลบการ์ด X", "ลบไม่สำเร็จ เพราะไม่พบการ์ดชื่อนี้", False),
    ("ลบการ์ด X", "พบการ์ดชื่อ X สองใบ ต้องการลบใบไหนครับ", False),
    ("สัปดาห์นี้มีสอบอะไร", "นี่คือตารางสอบ เรียบร้อยครับ", False),  # ไม่ได้สั่งเขียน
    ("บันทึกรายจ่าย ชานม 45 บาท", "บันทึกรายจ่ายชานม 45 บาท เรียบร้อยแล้ว", True),
    ("โอนเงิน 500 เข้าบัญชีออม", "โอนเงินให้แล้วครับ", True),
    ("ยอดเงินเหลือเท่าไหร่", "ยอดเงินคงเหลือ 500 บาท", False),
])
def test_false_success_claim(user_msg, reply, flagged):
    ts, agent = toolset([])
    assert bool(ts.check_reply(reply, Ctx("t1", "tok", agent=agent), user_msg)) is flagged


def test_success_claim_allowed_when_pending_exists():
    ts, agent = toolset([], seen_ids={"c1"})
    ctx = Ctx("t1", "tok", agent=agent)
    run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx))
    assert ts.check_reply("เตรียมลบเรียบร้อย กรุณากดยืนยัน", ctx, "ลบการ์ด") is None


def test_popup_warns_when_target_differs_from_user_words():
    ts, agent = toolset([], seen_ids={"c1"})
    ctx = Ctx("t1", "tok", user_msg="ลบการ์ด อ่านบทที่ 3", agent=agent)   # การ์ด c1 ชื่อ ทบทวนฐานข้อมูล
    text, _ = run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx))
    assert ctx.pending.summary.startswith("⚠") and "ไม่ตรง" in text

    ctx2 = Ctx("t1", "tok", user_msg="ลบการ์ด “ทบทวน ฐานข้อมูล”", agent=agent)
    run(ts.run("call_action", {"action_id": "deleteCard", "args": {"id": "c1"}}, ctx2))
    assert not ctx2.pending.summary.startswith("⚠")


def test_popup_shows_parent_name_for_create():
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"l1"})
    ctx = Ctx("t1", "tok", user_msg="สร้างการ์ด A", agent=agent)
    _, err = run(ts.run("call_action", {"action_id": "createCard",
                                        "args": {"listId": "l1", "name": "A"}}, ctx))
    assert not err
    assert "ใน “งานที่ต้องทำ”" in ctx.pending.summary
    assert ("POST", "/api/lists/l1/cards") not in reqs   # ยังไม่สร้างจริง


def test_create_on_collection_with_same_path_get():
    """ระบบแบบ Planka มี GET /lists/{listId}/cards (รายการ) ที่ path เดียวกับ POST สร้างการ์ด"""
    spec = json.loads(json.dumps(SPEC))
    spec["paths"]["/lists/{listId}/cards"]["get"] = {
        "operationId": "getCards", "summary": "Get cards", "tags": ["Cards"],
        "parameters": [{"name": "listId", "in": "path", "required": True, "schema": {"type": "string"}}]}
    ts, agent = toolset([], seen_ids={"l1"}, spec=spec, policy={})
    ctx = Ctx("t1", "tok", user_msg="สร้างการ์ด A", agent=agent)
    run(ts.run("call_action", {"action_id": "createCard", "args": {"listId": "l1", "name": "A"}}, ctx))
    assert "ใน “งานที่ต้องทำ”" in ctx.pending.summary and "⚠" not in ctx.pending.summary


def test_multipart_without_required_file_is_usable():
    spec = json.loads(json.dumps(SPEC))
    spec["paths"]["/projects/{projectId}/boards"] = {"post": {
        "operationId": "createBoard", "summary": "Create board", "tags": ["Boards"],
        "parameters": [{"name": "projectId", "in": "path", "required": True, "schema": {"type": "string"}}],
        "requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
            "type": "object", "required": ["name", "position"],
            "properties": {"name": {"type": "string"}, "position": {"type": "number"},
                           "importFile": {"type": "string", "format": "binary"}}}}}}}}
    agent = make_agent([], spec=spec, policy={})
    cat = agent.catalog
    a = cat.actions["createBoard"]
    assert a.body_format == "multipart"
    assert set(a.input_schema()["properties"]) == {"projectId", "name", "position"}  # ตัดช่องไฟล์ออก

    seen = {}

    def handler(request):
        seen["ctype"] = request.headers["content-type"]
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"item": {"id": "b1"}})
    agent.transport = httpx.MockTransport(handler)
    status, _ = run(cat.call(a, {"projectId": "p1", "name": "open", "position": 65536},
                             Ctx("t1", "tok", agent=agent)))
    assert status == 200 and seen["ctype"].startswith("multipart/form-data")
    assert 'name="name"' in seen["body"] and "open" in seen["body"]


def test_thai_nouns_come_from_agent_synonyms_not_core():
    """แกนกลางรู้แค่กริยาไทย ศัพท์ของระบบ (เช่น ชื่อไทยของสิ่งของ) มาจาก policy.synonyms ของ sub agent"""
    from app.openapi.catalog import Catalog
    plain = Catalog(SPEC, {"blocked_tags": ["Users"]})
    assert plain.search("โน้ต") == []
    with_words = Catalog(SPEC, {"blocked_tags": ["Users"], "synonyms": {"โน้ต": "card"}})
    assert {a["action_id"] for a in with_words.search("โน้ต")} >= {"getCard", "deleteCard", "createCard"}


# ------------------------------------------------ ชื่อของรายการที่ถูกอ้างถึง (กันโมเดลจับคู่ id ยาวผิด)

def test_result_text_names_every_reference():
    """เหตุการณ์จริง: getProjects คืนบอร์ดของทุกโปรเจกต์รวมกัน โมเดลจับคู่ projectId 19 หลักผิด
    แล้วบอกว่าบอร์ดของโปรเจกต์อื่นอยู่ในโปรเจกต์ที่จะลบ"""
    import json as _json
    from app.openapi.catalog import result_text
    data = {
        "items": [
            {"id": "1932138620068562024", "name": "ทดลองสร้าง17/12",
             "ownerProjectManagerId": "1932138620320220265"},
            {"id": "1906017265132766212", "name": "มหาวิทยาลัยทดสอบ"},
        ],
        "included": {
            "boards": [{"id": "1906017266936316934", "name": "ตารางสอบ",
                        "projectId": "1906017265132766212"}],
            "users": [{"id": "u1", "name": "Demo"}],
            "projectManagers": [{"id": "1932138620320220265", "userId": "u1",
                                 "projectId": "1932138620068562024"}],
        },
    }
    out = _json.loads(result_text(data))
    [board] = out["included"]["boards"]
    assert board["projectId_name"] == "มหาวิทยาลัยทดสอบ"          # ไม่ต้องจับคู่ตัวเลขเอง
    assert board["projectId"] == "1906017265132766212"           # id เดิมยังอยู่ ใช้เรียก API ต่อได้
    pm = out["included"]["projectManagers"][0]
    assert pm["projectId_name"] == "ทดลองสร้าง17/12" and pm["userId_name"] == "Demo"
    assert "ownerProjectManagerId_name" not in out["items"][0]   # ผู้จัดการไม่มีชื่อ: ไม่เดา
    assert "id_name" not in out["items"][0]


def test_result_text_annotates_id_lists_and_keeps_existing_keys():
    import json as _json
    from app.openapi.catalog import result_text
    data = {"items": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
            "group": {"memberIds": ["a", "b"], "ownerId": "a", "ownerId_name": "เดิม"}}
    g = _json.loads(result_text(data))["group"]
    assert g["memberIds_name"] == ["A", "B"]
    assert g["ownerId_name"] == "เดิม"                           # ไม่เขียนทับช่องที่ระบบมีอยู่แล้ว


# ------------------------------------------------------------------ JSON:API และ hook adapt / summarize

from app.openapi.catalog import flatten_jsonapi


def test_jsonapi_is_flattened_to_item_and_items():
    one = {"data": {"type": "accounts", "id": "7", "attributes": {"name": "กสิกร", "type": "asset"},
                    "links": {"self": "x"}}}
    assert flatten_jsonapi(one) == {"item": {"id": "7", "name": "กสิกร", "type": "asset"}}
    many = {"data": [{"type": "tags", "id": "1", "attributes": {"tag": "a"}}],
            "meta": {"pagination": {"total": 1}}}
    out = flatten_jsonapi(many)
    assert out["items"] == [{"id": "1", "tag": "a", "type": "tags"}] and out["meta"] == many["meta"]
    assert flatten_jsonapi({"data": [], "meta": {}}) == {"items": [], "meta": {}}
    # ไม่ใช่ JSON:API: คืนเดิม
    for raw in ({"item": {"id": "1"}}, [{"id": 1}], {"data": [1, 2]}, {"data": {"id": "1"}}, "x"):
        assert flatten_jsonapi(raw) == raw


JSONAPI_SPEC = {
    "openapi": "3.0.0", "info": {"title": "J"}, "servers": [{"url": "/api"}],
    "paths": {
        "/groups/{id}": {
            "get": {"operationId": "getGroup", "tags": ["groups"],
                    "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}]},
            "put": {"operationId": "updateGroup", "tags": ["groups"],
                    "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "requestBody": {"content": {"application/json": {"schema": {
                        "type": "object", "properties": {"lines": {"type": "array", "items": {"type": "object"}}}}}}}},
            "delete": {"operationId": "deleteGroup", "tags": ["groups"],
                       "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}]},
        },
        "/rules": {
            "get": {"operationId": "listRule", "tags": ["rules"]},
            "post": {"operationId": "storeRule", "tags": ["rules"]},
        },
    },
}


def jsonapi_agent(requests, **hooks):
    agent = SubAgent("j", "J", "jsonapi", base_url="http://host",
                     openapi=OpenAPI(spec="x", policy={"readonly_tags": ["rules"]}), **hooks)
    agent.load_spec(JSONAPI_SPEC)

    def handler(request):
        requests.append((request.method, request.url.path))
        return httpx.Response(200, json={"data": {"type": "groups", "id": "g1", "attributes": {
            "lines": [{"description": "ข้าวมันไก่"}]}}})

    agent.transport = httpx.MockTransport(handler)
    return agent


def test_readonly_tags_keep_reads_and_drop_writes():
    actions = jsonapi_agent([]).catalog.actions
    assert "listRule" in actions and "storeRule" not in actions
    assert {"getGroup", "updateGroup", "deleteGroup"} <= set(actions)


def test_adapt_hook_names_items_for_the_core():
    """ระบบที่ไม่มีช่อง name: adapt ใส่ชื่อให้ กล่องยืนยันจึงมีชื่อจริงของสิ่งที่จะลบ"""
    def adapt(action, args, data):
        item = data.get("item") if isinstance(data, dict) else None
        if isinstance(item, dict) and item.get("lines"):
            return {**data, "item": {**item, "name": item["lines"][0]["description"]}}
        return data

    reqs = []
    agent = jsonapi_agent(reqs, adapt=adapt)
    ts = SubAgentToolset(agent, seen_ids={"g1"})
    ctx = Ctx("t1", "tok", agent=agent)
    text, err = run(ts.run("call_action", {"action_id": "getGroup", "args": {"id": "g1"}}, ctx))
    assert not err and '"name":"ข้าวมันไก่"' in text
    _, err = run(ts.run("call_action", {"action_id": "deleteGroup", "args": {"id": "g1"}}, ctx))
    assert not err and "ข้าวมันไก่" in ctx.pending.summary
    assert ("DELETE", "/api/groups/g1") not in reqs


def test_broken_adapt_hook_keeps_raw_result():
    def adapt(action, args, data):
        raise RuntimeError("boom")
    agent = jsonapi_agent([], adapt=adapt)
    assert agent.adapt_result("getGroup", {}, {"item": {"id": "1"}}) == {"item": {"id": "1"}}


def test_summarize_hook_replaces_raw_args_in_popup():
    async def summarize(action, args, ctx):
        return f"{len(args.get('lines', []))} บรรทัด" if action == "updateGroup" else None

    agent = jsonapi_agent([], summarize=summarize)
    ts = SubAgentToolset(agent, seen_ids={"g1"})
    ctx = Ctx("t1", "tok", agent=agent)
    _, err = run(ts.run("call_action", {"action_id": "updateGroup",
                                        "args": {"id": "g1", "lines": [{"amount": "1"}, {"amount": "2"}]}}, ctx))
    assert not err and ctx.pending.summary.endswith("— 2 บรรทัด")
    assert '"amount"' not in ctx.pending.summary
    async def broken(action, args, ctx):
        raise RuntimeError("boom")
    bad = jsonapi_agent([], summarize=broken)
    assert run(bad.summarize_action("updateGroup", {}, ctx)) is None


def test_search_keeps_list_verb_when_spec_uses_it():
    actions = jsonapi_agent([]).catalog
    assert actions.search("list rules", 1)[0]["action_id"] == "listRule"


@pytest.mark.parametrize("reply,flagged", [
    ("กรุณาคลิกยืนยันในป๊อปอัปเพื่อลบรายการ", True),
    ("โปรดยืนยันในหน้าต่างที่ปรากฏ", True),
    ("รับทราบ\n\n(บันทึกจากระบบ: ผู้ใช้กดยกเลิก)", True),       # โมเดลแต่งบันทึกของระบบเอง
    ("คุณกดยืนยันแล้ว รายการถูกลบไปแล้ว", False),
    ("ยังไม่ได้ลบ เพราะคุณกดยกเลิกที่ป๊อปอัป", False),
])
def test_popup_claim_without_pending_sends_model_back(reply, flagged):
    """โมเดลบอกให้กดยืนยันทั้งที่ไม่ได้เรียกเครื่องมือ (ไม่มีป๊อปอัปจริง) -> ให้แก้ตัว"""
    ts, agent = toolset([])
    ctx = Ctx("t1", "tok", agent=agent)
    assert bool(ts.check_reply(reply, ctx, "ดูรายการ")) is flagged


def test_system_note_written_by_model_is_removed():
    from app.subagent.toolset import SYSTEM_NOTE
    assert SYSTEM_NOTE.sub("", "กรุณารอ\n\n(บันทึกจากระบบ: ผู้ใช้กดยกเลิก “[ลบ] x — y” ไม่มีการลบ)") == "กรุณารอ"


# ------------------------------------------------------------------ R6: id ที่ซ้อนอยู่ใน body

NESTED_SPEC = {**SPEC, "paths": {**SPEC["paths"], "/orders": {"post": {
    "operationId": "createOrder", "summary": "Create order", "tags": ["Orders"],
    "requestBody": {"required": True, "content": {"application/json": {"schema": {
        "type": "object", "properties": {
            "note": {"type": "string"},
            "customer": {"type": "object", "properties": {"customerId": {"type": "string"}}},
            "lines": {"type": "array", "items": {"type": "object", "properties": {
                "product_id": {"type": "string"}, "qty": {"type": "integer"},
                "external_id": {"type": "string"}}}}}}}}}}}}}


def test_nested_ids_in_body_must_come_from_reads():
    """R6 เดิมตรวจแค่ id ชั้นนอก id ใน lines[] / customer ที่โมเดลเดาเองผ่านไปถึงกล่องยืนยันได้"""
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"p1", "c1"}, spec=NESTED_SPEC)
    for body, guessed in (
        ({"lines": [{"product_id": "p1", "qty": 1}, {"product_id": "p9", "qty": 2}]}, "p9"),  # split ที่ 2
        ({"customer": {"customerId": "c7"}, "lines": [{"product_id": "p1"}]}, "c7"),           # object ซ้อน
        ({"lines": [{"product_id": 42}]}, "42"),                                                 # id เป็นตัวเลข
    ):
        ctx = Ctx("t1", "tok", agent=agent)
        text, err = run(ts.run("call_action", {"action_id": "createOrder", "args": body}, ctx))
        assert err and guessed in text, body
        assert ctx.pending is None
    assert not [r for r in reqs if r[0] != "GET"]


def test_nested_seen_ids_pass_and_policy_can_mark_free_text_ids():
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"p1", "c1"}, spec=NESTED_SPEC,
                        policy={**POLICY, "not_ids": ["external_id"]})
    ctx = Ctx("t1", "tok", agent=agent)
    text, err = run(ts.run("call_action", {"action_id": "createOrder", "args": {
        "customer": {"customerId": "c1"},
        "lines": [{"product_id": "p1", "qty": 1, "external_id": "PO-2026-7"}]}}, ctx))
    assert not err, text
    assert ctx.pending is not None


# ------------------------------------------------------------------ hook prepare และ Retry

def test_prepare_fills_args_before_check_and_confirm():
    """prepare เติมพารามิเตอร์ด้วยโค้ด (ค่าจากระบบ) ก่อน check / กล่องยืนยัน และค่านี้คือสิ่งที่ส่งจริงหลังยืนยัน"""
    reqs, seen_by_check = [], []
    ts, agent = toolset(reqs, seen_ids={"l1"})

    async def prepare(action, args, ctx):
        return {**args, "kind": "a"} if action == "createCard" else None

    async def check(action, args, ctx):
        seen_by_check.append(dict(args))
        return None

    agent.prepare, agent.check = prepare, check
    ctx = Ctx("t1", "tok", agent=agent)
    text, err = run(ts.run("call_action", {"action_id": "createCard",
                                           "args": {"listId": "l1", "name": "n"}}, ctx))
    assert not err, text
    assert seen_by_check == [{"listId": "l1", "name": "n", "kind": "a"}]
    rec = pending.take(ctx.pending.id, "t1", "tok")
    assert rec.args["args"] == {"listId": "l1", "name": "n", "kind": "a"}


def test_prepare_error_or_invalid_result_never_reaches_confirm():
    for bad in ("raise", "invalid"):
        reqs = []
        ts, agent = toolset(reqs, seen_ids={"l1"})

        async def prepare(action, args, ctx, bad=bad):
            if bad == "raise":
                raise RuntimeError("boom")
            return {**args, "hack": 1}

        agent.prepare = prepare
        ctx = Ctx("t1", "tok", agent=agent)
        text, err = run(ts.run("call_action", {"action_id": "createCard",
                                               "args": {"listId": "l1", "name": "n"}}, ctx))
        assert err and ctx.pending is None, bad
        assert not [r for r in reqs if r[0] != "GET"]


def test_retry_reason_asks_model_to_fix_itself_not_the_user():
    from app.subagent.base import Retry
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"l1"})

    async def check(action, args, ctx):
        return Retry("ต้องใส่ kind") if "kind" not in args else None

    agent.check = check
    ctx = Ctx("t1", "tok", agent=agent)
    text, err = run(ts.run("call_action", {"action_id": "createCard",
                                           "args": {"listId": "l1", "name": "n"}}, ctx))
    assert err and ctx.pending is None
    assert "ต้องใส่ kind" in text and "call_action ใหม่" in text
    assert "บอกผู้ใช้" not in text
    assert not [a for a in ctx.actions if a.phase == "failed"]   # แก้เองได้ ไม่ขึ้นเป็นงานล้มเหลวในแชต
    text, err = run(ts.run("call_action", {"action_id": "createCard",
                                           "args": {"listId": "l1", "name": "n", "kind": "a"}}, ctx))
    assert not err and ctx.pending is not None                    # ส่งใหม่ถูกแล้วผ่าน


def test_plain_check_reason_still_goes_to_the_user():
    reqs = []
    ts, agent = toolset(reqs, seen_ids={"l1"})

    async def check(action, args, ctx):
        return "ลิสต์นี้ถูกล็อก"

    agent.check = check
    ctx = Ctx("t1", "tok", agent=agent)
    text, err = run(ts.run("call_action", {"action_id": "createCard",
                                           "args": {"listId": "l1", "name": "n"}}, ctx))
    assert err and "ลิสต์นี้ถูกล็อก" in text and "บอกผู้ใช้" in text
    assert [a for a in ctx.actions if a.phase == "failed"]

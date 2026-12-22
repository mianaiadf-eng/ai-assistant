"""เทสต์ use case document (app/subagent/usecases.py): ตรวจรูปแบบ บอกตำแหน่งที่ผิด ความปลอดภัย และการแทนค่า"""
import textwrap

import pytest

from app.subagent import registry, usecases
from app.subagent.base import NativeFunction, SubAgent, _valid_step
from app.subagent.usecases import UseCaseError, parse

GOOD = """
version: 1
selectors:
  card: '[data-id="card:{id}"]'
usecases:
  - name: สร้างการ์ด
    description: เปิดบอร์ดแล้วพาไปดูการ์ดใหม่
    tools: [createCard]
    start: /boards/{result.boardId}
    steps:
      - highlight: card
        id: "{result.id}"
        text: การ์ดใหม่ {result.name}
      - click: '#open-{result.id}'
        text: กดเปิดการ์ด
        tone: danger
        wait: 800
      - type: textarea.comment
        value: "{args.text}"
        optional: true
  - name: รอยืนยันลบ
    tools: [deleteCard, archiveCard]
    when: pending
    steps:
      - {highlight: card, id: "{args.id | args.cardId}", text: จะลบ, optional: true}
"""


def err(text) -> UseCaseError:
    with pytest.raises(UseCaseError) as e:
        parse(textwrap.dedent(text), "agents/x/usecases.yaml")
    return e.value


# ------------------------------------------------------------------ แทนค่าและสร้างขั้นตอน

def test_renders_steps_from_args_and_result():
    uc = parse(GOOD)
    steps = uc.steps("createCard", {"text": "สวัสดี"}, {"item": {"id": "c9", "boardId": "b1", "name": "งาน"}}, "done")
    assert steps == [
        {"do": "navigate", "path": "/boards/b1"},
        {"do": "highlight", "selector": '[data-id="card:c9"]', "text": "การ์ดใหม่ งาน"},
        {"do": "click", "selector": "#open-c9", "text": "กดเปิดการ์ด", "tone": "danger", "wait": 800},
        {"do": "type", "selector": "textarea.comment", "text": "", "value": "สวัสดี", "optional": True},
    ]
    assert all(_valid_step(s) for s in steps)
    assert uc("createCard", {}, None, "pending") == []                  # ผิด phase
    assert uc("updateCard", {}, None, "done") == []                     # ไม่อยู่ใน tools


def test_fallback_and_missing_values():
    uc = parse(GOOD)
    assert uc.steps("archiveCard", {"cardId": "c2"}, None, "pending")[0]["selector"] == '[data-id="card:c2"]'
    assert uc.steps("deleteCard", {"id": "c1", "cardId": "c2"}, None, "pending")[0]["selector"] == '[data-id="card:c1"]'
    assert uc.steps("deleteCard", {}, None, "pending") == []           # ไม่มีค่า = ตัดขั้นนั้นทิ้ง
    # ไม่รู้บอร์ดและไม่มีข้อความ: เหลือแค่ขั้นที่มีค่าครบ
    steps = uc.steps("createCard", {}, {"item": {"id": "c9", "name": "n"}}, "done")
    assert [s["do"] for s in steps] == ["highlight", "click"]
    assert uc.steps("createCard", {}, {"items": [{"id": "c9"}]}, "done") == []   # result.x อ่านจาก item เท่านั้น
    num = uc.steps("deleteCard", {"id": 42}, None, "pending")
    assert num[0]["selector"] == '[data-id="card:42"]'                # ตัวเลขใช้ได้


def test_values_cannot_break_out_of_selectors_or_paths():
    uc = parse(GOOD)
    bad = uc.steps("deleteCard", {"id": '1"],body,[x="'}, None, "pending")
    assert bad == []                                                    # อักขระพิเศษใน selector = ตัดขั้นนั้น
    path = uc.steps("createCard", {}, {"item": {"boardId": "../../admin?x=1#y"}}, "done")[0]["path"]
    assert path == "/boards/..%2F..%2Fadmin%3Fx%3D1%23y"               # ค่าใน path ถูก encode
    assert parse(GOOD.replace("/boards/{result.boardId}", "/{result.boardId}")) \
        .steps("createCard", {}, {"item": {"boardId": "/evil.com"}}, "done")[0]["path"] == "/%2Fevil.com"


def test_reload_page_load_marks_navigation():
    uc = parse("version: 1\npage_load: reload\nusecases:\n  - {name: a, tools: [x], start: '/t/{args.id}'}\n")
    assert uc.steps("x", {"id": "5"}, None, "done") == [{"do": "navigate", "path": "/t/5", "reload": True}]


# ------------------------------------------------------------------ ไฟล์ผิด: บอกไฟล์ บรรทัด และตำแหน่ง

def test_unknown_step_kind_reports_line_and_location():
    e = err("""
        version: 1
        usecases:
          - name: a
            tools: [x]
            steps:
              - highlight: '#a'
              - eval: alert(1)
        """)
    assert e.line == 8 and e.where == "usecases[0].steps[1].eval"
    assert "eval" in e.message and "open, highlight, click, type" in e.message
    assert str(e).startswith("agents/x/usecases.yaml บรรทัด 8 (usecases[0].steps[1].eval): ")


@pytest.mark.parametrize("snippet, where, words", [
    ("version: 2\nusecases: []", "version", "version: 1"),
    ("version: 1\nusecases: []", "usecases", "อย่างน้อย"),
    ("version: 1\nscript: x\nusecases: []", "script", "ไม่รู้จักคีย์"),
    ("version: 1\npage_load: fast\nusecases: [{name: a, tools: [x], start: /}]", "page_load", "spa"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], run: ls, start: /}", "usecases[0].run", "ไม่รู้จักคีย์"),
    ("version: 1\nusecases:\n  - {name: a, tools: [], start: /}", "usecases[0].tools", "tools"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], when: later, start: /}", "usecases[0].when", "read, pending, done"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x]}", "usecases[0]", "start หรือ steps"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], start: /}\n  - {name: a, tools: [y], start: /}",
     "usecases[1].name", "ซ้ำ"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{highlight: '#a', click: '#b'}]}",
     "usecases[0].steps[0]", "ชนิดเดียว"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{highlight: '#a', value: v}]}",
     "usecases[0].steps[0].value", "ไม่รู้จักคีย์"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{type: '#a'}]}",
     "usecases[0].steps[0].value", "ไม่ว่าง"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{click: '#a', tone: red}]}",
     "usecases[0].steps[0].tone", "info, danger"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{click: '#a', wait: 999999}]}",
     "usecases[0].steps[0].wait", "15000"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{click: '#a', optional: yes please}]}",
     "usecases[0].steps[0].optional", "true หรือ false"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{open: /a, text: t}]}",
     "usecases[0].steps[0].text", "ไม่รู้จักคีย์"),
    ("version: 1\nselectors: {card: '#c-{id}'}\nusecases:\n  - {name: a, tools: [x], steps: [{highlight: card}]}",
     "usecases[0].steps[0]", "id:"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{highlight: '#a', id: '1'}]}",
     "usecases[0].steps[0].id", "selectors"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], start: '/t/{args.id'}", "usecases[0].start", "{ }"),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], start: '/t/{env.SECRET}'}", "usecases[0].start", "args."),
    ("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{click: '#{__import__}'}]}",
     "usecases[0].steps[0].click", "args."),
    ("version: 1\nusecases:\n  - {name: '" + "ก" * 101 + "', tools: [x], start: /}", "usecases[0].name", "ยาวเกิน"),
])
def test_bad_files_say_what_and_where(snippet, where, words):
    e = err(snippet)
    assert e.where == where, str(e)
    assert words in e.message, str(e)
    assert e.line is not None


@pytest.mark.parametrize("path", [
    "https://evil.example/x", "//evil.example/x", "/a\\\\b", "javascript:alert(1)", "evil", "/a b", "{args.url}",
])
def test_open_only_pages_inside_the_system(path):
    e = err(f'version: 1\nusecases:\n  - name: a\n    tools: [x]\n    steps:\n      - open: "{path}"\n')
    assert e.where == "usecases[0].steps[0].open" and e.line == 6
    assert "เฉพาะหน้าในระบบนี้" in e.message


def test_yaml_tags_never_run_code(tmp_path):
    marker = tmp_path / "pwned"
    e = err(f"""
        version: 1
        usecases:
          - name: !!python/object/apply:os.system ['echo x > "{marker.as_posix()}"']
            tools: [x]
            start: /
        """)
    assert e.line == 4 and "YAML" in e.message and "python/object" in e.message   # ปฏิเสธที่ tag ไม่ใช่ที่ไวยากรณ์
    assert not marker.exists()


def test_yaml_syntax_error_has_a_line():
    e = err("version: 1\nusecases:\n  - name: a\n    tools: [x\n    start: /\n")
    assert e.line is not None and e.line >= 4 and "YAML" in e.message


def test_empty_and_non_mapping_files():
    assert "ว่าง" in err("").message
    assert "key: value" in err("- a\n- b\n").message


# ------------------------------------------------------------------ ตอนโหลด sub agent

def _agent(tmp_path, text, ui=None, functions=()):
    (tmp_path / "usecases.yaml").write_text(textwrap.dedent(text), encoding="utf-8")
    agent = SubAgent("demo_uc", "Demo", "demo", ui=ui, functions=functions)
    registry.load_usecases(agent, tmp_path)
    return agent


def test_registry_loads_usecases_and_ui_steps_uses_them(tmp_path):
    async def ping(ctx, args):
        return {}
    agent = _agent(tmp_path, """
        version: 1
        usecases:
          - name: ping
            tools: [ping]
            when: read
            steps:
              - {click: '#ping', text: ปุ่ม ping}
              - {type: '#q', value: "{args.q}"}
        """, functions=[NativeFunction("ping", "ping", {"type": "object"}, ping)])
    assert agent.ui_steps("ping", {"q": "hi"}, None, "read") == [
        {"do": "click", "selector": "#ping", "text": "ปุ่ม ping"},
        {"do": "type", "selector": "#q", "text": "", "value": "hi"},
    ]
    assert agent.ui_steps("ping", {}, None, "done") == []


def test_unknown_tool_is_rejected_with_line(tmp_path):
    with pytest.raises(UseCaseError) as e:
        _agent(tmp_path, "version: 1\nusecases:\n  - name: a\n    tools: [nope]\n    start: /\n")
    assert e.value.line == 3 and e.value.where == "usecases[0].tools" and "nope" in e.value.message


def test_file_and_python_ui_hook_cannot_both_be_used(tmp_path):
    with pytest.raises(UseCaseError, match="อย่างใดอย่างหนึ่ง"):
        _agent(tmp_path, "version: 1\nusecases: [{name: a, tools: [x], start: /}]\n", ui=lambda *a: [])


def test_real_agents_ship_valid_files():
    for name in ("planka", "firefly"):
        agent = registry.get_agent(name)
        assert agent.usecases is not None and agent.ui is None
        assert len(agent.usecases.usecases) > 5


def test_core_validation_of_new_step_kinds():
    assert _valid_step({"do": "click", "selector": "#a"})
    assert _valid_step({"do": "type", "selector": "#a", "value": "x", "optional": True})
    assert not _valid_step({"do": "type", "selector": "#a"})               # ไม่มี value
    assert not _valid_step({"do": "click", "selector": "#a", "optional": "yes"})
    assert not _valid_step({"do": "submit", "selector": "form"})
    assert not _valid_step({"do": "click", "selector": " "})


# ------------------------------------------------------------------ ตรวจไฟล์จากบรรทัดคำสั่ง

def test_cli_check(tmp_path, capsys):
    good = tmp_path / "good.yaml"
    good.write_text(GOOD, encoding="utf-8")
    assert usecases._main(["check", str(good)]) == 0
    assert "ถูกต้อง: 2 ยูสเคส 5 ขั้นตอน" in capsys.readouterr().out

    spec = tmp_path / "openapi.json"
    spec.write_text('{"paths": {"/c": {"post": {"operationId": "createCard"}}}}', encoding="utf-8")
    assert usecases._main(["check", str(good), str(spec)]) == 1            # deleteCard ไม่มีใน openapi
    assert "deleteCard" in capsys.readouterr().out

    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 1\nusecases:\n  - {name: a, tools: [x], steps: [{eval: x}]}\n", encoding="utf-8")
    assert usecases._main(["check", str(bad)]) == 1
    assert "บรรทัด 3" in capsys.readouterr().out
    assert usecases._main([]) == 2


def test_template_file_is_valid():
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "agents" / "_template" / "usecases.yaml"
    uc = usecases.load(path)
    assert uc.usecases and any(s.kind == "type" for u in uc.usecases for s in u.steps)

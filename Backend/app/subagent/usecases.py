"""Use case document: ขั้นตอนพาผู้ใช้ไปดูบนหน้าจอ ที่เจ้าของระบบเขียนเป็นไฟล์ (ไม่ต้องเขียน Python)

ไฟล์ agents/<ระบบ>/usecases.yaml ถูกโหลดอัตโนมัติ (แทน hook ui= ใน agent.py) คู่มือ: docs/usecases.md

ถือว่าไฟล์จากเจ้าของระบบไม่น่าเชื่อถือ:
- อ่านด้วย yaml SafeLoader (ไม่สร้าง object / ไม่รันโค้ด) และรับเฉพาะคีย์กับชนิดขั้นตอนที่กำหนด
- open เปิดได้เฉพาะ path ในเว็บเดียวกัน (ขึ้นต้นด้วย / ห้าม // หรือ \\) widget ตรวจซ้ำอีกชั้น
- click / type เป็นภาพเคลื่อนไหวที่ widget เล่นให้ดูเท่านั้น ไม่ส่ง event จริงให้หน้าเว็บ
  (การเขียน/ลบข้อมูลต้องผ่าน API และกล่องยืนยันเสมอ ขั้นตอนบนหน้าจอจึงกดบันทึกหรือลบซ้ำไม่ได้)
- ค่าที่แทนใน selector ต้องเป็นตัวอักษร ตัวเลข หรือ - _ . : เท่านั้น ค่าที่แทนใน path ถูก encode

ไฟล์ผิด = UseCaseError ที่บอกไฟล์ บรรทัด และตำแหน่ง เช่น  usecases.yaml บรรทัด 12 (usecases[1].steps[0]): ...
ตรวจไฟล์เองก่อนส่ง:  python -m app.subagent.usecases check agents/<ระบบ>/usecases.yaml
"""
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import yaml

FILE_NAME = "usecases.yaml"
VERSION = 1
PHASES = ("read", "pending", "done")
STEP_KINDS = ("open", "highlight", "click", "type")
TONES = ("info", "danger")
PAGE_LOADS = ("spa", "reload")
MAX_WAIT = 15000
LIMITS = {"name": 100, "description": 500, "text": 200, "selector": 300, "path": 300, "value": 200}

_TEMPLATE = re.compile(r"\{([^{}]*)\}")
_REF = re.compile(r"^(args|result)(\.[A-Za-z0-9_]+)+$")
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.:-]+$")      # ค่าที่แทนลงใน selector ได้
_SELECTOR_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


class UseCaseError(ValueError):
    """ไฟล์ usecases ผิดรูปแบบ: ข้อความบอกไฟล์ บรรทัด และตำแหน่งในไฟล์"""

    def __init__(self, message: str, *, source: str = "", line: int | None = None, where: str = ""):
        self.message, self.source, self.line, self.where = message, source, line, where
        loc = source or FILE_NAME
        if line:
            loc += f" บรรทัด {line}"
        if where:
            loc += f" ({where})"
        super().__init__(f"{loc}: {message}")


# ------------------------------------------------------------------ โครงสร้างหลังตรวจแล้ว

@dataclass
class Step:
    kind: str                     # open | highlight | click | type
    target: str                   # path (open) หรือ selector template
    text: str = ""
    tone: str | None = None
    wait: int | None = None
    optional: bool = False
    value: str | None = None      # type: ข้อความที่แสดงว่ากำลังพิมพ์


@dataclass
class UseCase:
    name: str
    tools: tuple[str, ...]
    when: str
    description: str = ""
    start: str | None = None
    steps: list[Step] = field(default_factory=list)
    line: int | None = None       # บรรทัดในไฟล์ (ใช้บอกตำแหน่งตอนตรวจชื่อเครื่องมือ)


class UseCases:
    """ยูสเคสทั้งหมดของหนึ่งระบบ: steps(action, args, result, phase) ใช้แทน hook ui"""

    def __init__(self, usecases: list[UseCase], page_load: str = "spa", source: str = ""):
        self.usecases, self.page_load, self.source = usecases, page_load, source

    def check_tools(self, known) -> None:
        """tools ทุกตัวต้องเป็น action / function ที่ระบบนี้มีจริง"""
        known = set(known)
        for i, uc in enumerate(self.usecases):
            for t in uc.tools:
                if t not in known:
                    raise UseCaseError(f"ไม่มีเครื่องมือ “{t}” ในระบบนี้ (ดูชื่อ operationId ใน openapi หรือชื่อ function)",
                                       source=self.source, line=uc.line, where=f"usecases[{i}].tools")

    def __call__(self, action: str, args: dict, result, phase: str) -> list[dict]:
        return self.steps(action, args, result, phase)

    def steps(self, action: str, args: dict, result, phase: str) -> list[dict]:
        data = {"args": args if isinstance(args, dict) else {}, "result": _item(result)}
        out: list[dict] = []
        for uc in self.usecases:
            if uc.when != phase or action not in uc.tools:
                continue
            if uc.start is not None:
                path = _fill(uc.start, data, _path_value)
                if path is not None:
                    out.append(self._open(path))
            for s in uc.steps:
                step = self._render(s, data)
                if step is not None:
                    out.append(step)
        return out

    def _open(self, path: str) -> dict:
        step = {"do": "navigate", "path": path}
        if self.page_load == "reload":
            step["reload"] = True
        return step

    def _render(self, s: Step, data: dict) -> dict | None:
        """ขั้นตอนที่ส่งให้ widget หรือ None ถ้าค่าที่ต้องใช้ไม่มี (ตัดขั้นนี้ทิ้ง)"""
        if s.kind == "open":
            path = _fill(s.target, data, _path_value)
            return None if path is None else self._open(path)
        selector = _fill(s.target, data, _selector_value)
        text = _fill(s.text, data, _text_value)
        if selector is None or text is None:
            return None
        step = {"do": "highlight" if s.kind == "highlight" else s.kind, "selector": selector, "text": text}
        if s.kind == "type":
            value = _fill(s.value or "", data, _text_value)
            if value is None:
                return None
            step["value"] = value
        if s.tone:
            step["tone"] = s.tone
        if s.wait is not None:
            step["wait"] = s.wait
        if s.optional:
            step["optional"] = True
        return step


# ------------------------------------------------------------------ แทนค่า {args.x | result.y}

def _item(result) -> dict:
    item = result.get("item") if isinstance(result, dict) else None
    return item if isinstance(item, dict) else {}


def _lookup(data: dict, ref: str):
    cur = data
    for part in ref.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    if isinstance(cur, bool) or cur is None:
        return None
    if isinstance(cur, (int, float)):
        cur = str(cur)
    return cur if isinstance(cur, str) and cur != "" else None


def _selector_value(v: str) -> str | None:
    return v if _SAFE_VALUE.match(v) else None


def _path_value(v: str) -> str:
    return quote(v, safe="")


def _text_value(v: str) -> str:
    return v[:LIMITS["text"]]


def _fill(template: str, data: dict, clean) -> str | None:
    """แทน {a | b} ด้วยค่าแรกที่มี ค่าใดไม่มีหรือใช้ไม่ได้ = None (ตัดขั้นนี้)"""
    missing = False

    def sub(m):
        nonlocal missing
        for ref in (r.strip() for r in m.group(1).split("|")):
            v = _lookup(data, ref)
            if v is not None:
                v = clean(v)
                if v is not None:
                    return v
        missing = True
        return ""
    out = _TEMPLATE.sub(sub, template)
    return None if missing else out


# ------------------------------------------------------------------ อ่านและตรวจไฟล์

class _Doc:
    """เอกสาร YAML พร้อมเลขบรรทัดของทุกตำแหน่ง (ใช้บอกว่าผิดตรงไหน)"""

    def __init__(self, text: str, source: str):
        self.source = source
        self.lines: dict[tuple, int] = {}
        try:
            loader = yaml.SafeLoader(text)
            try:
                node = loader.get_single_node()
                if node is None:
                    raise UseCaseError("ไฟล์ว่าง", source=source)
                self._index(node, ())
                self.data = loader.construct_document(node)
            finally:
                loader.dispose()
        except yaml.MarkedYAMLError as e:
            mark = e.problem_mark or e.context_mark
            raise UseCaseError(f"YAML ไม่ถูกต้อง: {e.problem or e.context}", source=source,
                               line=mark.line + 1 if mark else None) from None
        except yaml.YAMLError as e:
            raise UseCaseError(f"YAML ไม่ถูกต้อง: {e}", source=source) from None

    def _index(self, node, path: tuple) -> None:
        self.lines[path] = node.start_mark.line + 1
        if isinstance(node, yaml.MappingNode):
            for k, v in node.value:
                self._index(v, path + (getattr(k, "value", None),))
                self.lines.setdefault(path + (getattr(k, "value", None),), k.start_mark.line + 1)
        elif isinstance(node, yaml.SequenceNode):
            for i, v in enumerate(node.value):
                self._index(v, path + (i,))

    def error(self, path: tuple, message: str) -> UseCaseError:
        where = ""
        for p in path:
            where += f"[{p}]" if isinstance(p, int) else (f".{p}" if where else str(p))
        line = None
        for n in range(len(path), -1, -1):
            if path[:n] in self.lines:
                line = self.lines[path[:n]]
                break
        return UseCaseError(message, source=self.source, line=line, where=where)


def _str(doc: _Doc, path: tuple, v, limit: str, *, required: bool = True) -> str | None:
    if v is None and not required:
        return None
    if not isinstance(v, str) or not v.strip():
        raise doc.error(path, "ต้องเป็นข้อความที่ไม่ว่าง")
    if len(v) > LIMITS[limit]:
        raise doc.error(path, f"ยาวเกิน {LIMITS[limit]} ตัวอักษร")
    return v


def _keys(doc: _Doc, path: tuple, obj, allowed: set, what: str) -> dict:
    if not isinstance(obj, dict):
        raise doc.error(path, f"{what} ต้องเป็น key: value")
    extra = [k for k in obj if k not in allowed]
    if extra:
        raise doc.error(path + (extra[0],), f"ไม่รู้จักคีย์ “{extra[0]}” ใน{what} ใช้ได้: {', '.join(sorted(allowed))}")
    return obj


def _template(doc: _Doc, path: tuple, text: str, *, allow_id: bool = False) -> None:
    for m in _TEMPLATE.finditer(text):
        for ref in (r.strip() for r in m.group(1).split("|")):
            if allow_id and ref == "id":
                continue
            if not _REF.match(ref):
                raise doc.error(path, f"ค่าแทน “{{{m.group(1)}}}” ใช้ไม่ได้ ใช้ได้แค่ args.<ชื่อ> หรือ result.<ชื่อ> "
                                      "คั่นค่าสำรองด้วย |")
    rest = _TEMPLATE.sub("", text)
    if "{" in rest or "}" in rest:
        raise doc.error(path, "วงเล็บ { } ไม่ครบคู่")


def _path(doc: _Doc, path: tuple, v) -> str:
    v = _str(doc, path, v, "path")
    bare = _TEMPLATE.sub("x", v)                     # ตรวจเฉพาะส่วนที่ไม่ใช่ค่าแทน {...}
    if not bare.startswith("/") or bare.startswith("//") or "\\" in bare or re.search(r"[\s\"'<>]", bare):
        raise doc.error(path, "เปิดได้เฉพาะหน้าในระบบนี้: ต้องขึ้นต้นด้วย / (ห้ามใส่โดเมน, //, \\ หรือช่องว่าง)")
    _template(doc, path, v)
    return v


def _step(doc: _Doc, path: tuple, raw, selectors: dict) -> Step:
    if not isinstance(raw, dict):
        raise doc.error(path, f"ขั้นตอนต้องเป็น key: value เช่น highlight: <selector>")
    kinds = [k for k in raw if k in STEP_KINDS]
    if len(kinds) != 1:
        unknown = [k for k in raw if k not in ("text", "tone", "wait", "optional", "value", "id")]
        if unknown and not kinds:
            raise doc.error(path + (unknown[0],), f"ไม่รู้จักชนิดขั้นตอน “{unknown[0]}” ใช้ได้: {', '.join(STEP_KINDS)}")
        raise doc.error(path, f"หนึ่งขั้นต้องมีชนิดเดียว: {', '.join(STEP_KINDS)}")
    kind = kinds[0]
    allowed = {kind} | ({"text", "tone", "wait", "optional", "id"} if kind != "open" else set())
    if kind == "type":
        allowed.add("value")
    _keys(doc, path, raw, allowed, f"ขั้นตอน {kind}")

    if kind == "open":
        return Step("open", _path(doc, path + (kind,), raw[kind]))

    target = _str(doc, path + (kind,), raw[kind], "selector")
    if target in selectors:                                   # selector ที่ตั้งชื่อไว้ เช่น highlight: card
        named = selectors[target]
        if "{id}" in named:
            if "id" not in raw:
                raise doc.error(path, f"selector “{target}” ต้องใส่ id: เช่น id: \"{{args.id}}\"")
            rid = _str(doc, path + ("id",), str(raw["id"]) if isinstance(raw["id"], int) else raw["id"], "value")
            _template(doc, path + ("id",), rid)
            target = named.replace("{id}", rid)
        elif "id" in raw:
            raise doc.error(path + ("id",), f"selector “{target}” ไม่มี {{id}} จึงไม่ต้องใส่ id")
        else:
            target = named
    else:
        if "id" in raw:
            raise doc.error(path + ("id",), f"ไม่มี selector ชื่อ “{target}” ในหัวข้อ selectors (id ใช้คู่กับ selector ที่ตั้งชื่อไว้)")
        _template(doc, path + (kind,), target)

    text = raw.get("text", "")
    if text != "":
        text = _str(doc, path + ("text",), text, "text")
        _template(doc, path + ("text",), text)
    tone = raw.get("tone")
    if tone is not None and tone not in TONES:
        raise doc.error(path + ("tone",), f"tone ใช้ได้: {', '.join(TONES)}")
    wait = raw.get("wait")
    if wait is not None and (isinstance(wait, bool) or not isinstance(wait, int) or not 0 <= wait <= MAX_WAIT):
        raise doc.error(path + ("wait",), f"wait ต้องเป็นจำนวนเต็ม 0–{MAX_WAIT} (มิลลิวินาที)")
    optional = raw.get("optional", False)
    if not isinstance(optional, bool):
        raise doc.error(path + ("optional",), "optional ต้องเป็น true หรือ false")
    value = None
    if kind == "type":
        value = _str(doc, path + ("value",), raw.get("value"), "value")
        _template(doc, path + ("value",), value)
    return Step(kind, target, text=text, tone=tone, wait=wait, optional=optional, value=value)


def parse(text: str, source: str = FILE_NAME) -> UseCases:
    doc = _Doc(text, source)
    top = _keys(doc, (), doc.data, {"version", "page_load", "selectors", "usecases"}, "ไฟล์")
    if top.get("version") != VERSION:
        raise doc.error(("version",), f"ต้องมี version: {VERSION}")
    page_load = top.get("page_load", "spa")
    if page_load not in PAGE_LOADS:
        raise doc.error(("page_load",), f"page_load ใช้ได้: {', '.join(PAGE_LOADS)}")

    selectors = top.get("selectors") or {}
    if not isinstance(selectors, dict):
        raise doc.error(("selectors",), "selectors ต้องเป็น ชื่อ: selector")
    for name, sel in selectors.items():
        if not isinstance(name, str) or not _SELECTOR_NAME.match(name) or name in STEP_KINDS:
            raise doc.error(("selectors", name), f"ชื่อ selector “{name}” ใช้ไม่ได้ (ตัวอักษรอังกฤษ/ตัวเลข/-/_)")
        sel = _str(doc, ("selectors", name), sel, "selector")
        _template(doc, ("selectors", name), sel, allow_id=True)

    raw_list = top.get("usecases")
    if not isinstance(raw_list, list) or not raw_list:
        raise doc.error(("usecases",), "ต้องมี usecases เป็นรายการอย่างน้อยหนึ่งยูสเคส")
    out, names = [], set()
    for i, raw in enumerate(raw_list):
        p = ("usecases", i)
        raw = _keys(doc, p, raw, {"name", "description", "tools", "when", "start", "steps"}, "ยูสเคส")
        name = _str(doc, p + ("name",), raw.get("name"), "name")
        if name in names:
            raise doc.error(p + ("name",), f"ชื่อยูสเคส “{name}” ซ้ำ")
        names.add(name)
        description = _str(doc, p + ("description",), raw.get("description"), "description", required=False) or ""
        tools = raw.get("tools")
        if isinstance(tools, str):
            tools = [tools]
        if not isinstance(tools, list) or not tools or not all(isinstance(t, str) and t.strip() for t in tools):
            raise doc.error(p + ("tools",), "tools ต้องเป็นรายการชื่อเครื่องมืออย่างน้อยหนึ่งชื่อ")
        when = raw.get("when", "done")
        if when not in PHASES:
            raise doc.error(p + ("when",), f"when ใช้ได้: {', '.join(PHASES)}")
        start = _path(doc, p + ("start",), raw["start"]) if raw.get("start") is not None else None
        steps_raw = raw.get("steps") or []
        if not isinstance(steps_raw, list):
            raise doc.error(p + ("steps",), "steps ต้องเป็นรายการขั้นตอน")
        if not steps_raw and start is None:
            raise doc.error(p, "ต้องมี start หรือ steps อย่างน้อยหนึ่งอย่าง")
        steps = [_step(doc, p + ("steps", j), s, selectors) for j, s in enumerate(steps_raw)]
        out.append(UseCase(name, tuple(t.strip() for t in tools), when, description, start, steps,
                           line=doc.lines.get(p)))
    return UseCases(out, page_load, source)


def load(path: Path | str) -> UseCases:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise UseCaseError(f"อ่านไฟล์ไม่ได้: {e}", source=str(path)) from None
    return parse(text, _show_path(path))


def _show_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd()).as_posix()
    except ValueError:
        return path.as_posix()


# ------------------------------------------------------------------ ตรวจไฟล์จากบรรทัดคำสั่ง

def _main(argv: list[str]) -> int:
    """python -m app.subagent.usecases check <usecases.yaml> [openapi.json]
    ตรวจรูปแบบ และถ้าใส่ openapi.json ตรวจด้วยว่า tools ทุกตัวมี operationId นี้จริง"""
    if len(argv) < 2 or argv[0] != "check":
        print(_main.__doc__)
        return 2
    try:
        uc = load(argv[1])
        if len(argv) > 2:
            import json
            spec = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
            ops = {op.get("operationId") for item in (spec.get("paths") or {}).values() if isinstance(item, dict)
                   for op in item.values() if isinstance(op, dict)}
            uc.check_tools(ops - {None})
    except UseCaseError as e:
        print(f"ผิด: {e}")
        return 1
    n = sum(len(u.steps) + (u.start is not None) for u in uc.usecases)
    print(f"ถูกต้อง: {len(uc.usecases)} ยูสเคส {n} ขั้นตอน")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(_main(sys.argv[1:]))

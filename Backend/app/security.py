"""ตรวจสิทธิ์เรียก API ของผู้ช่วย (ทั้ง HTTP และ WebSocket)

มี key 2 แบบ
- APP_API_KEY (ใน .env): key หลักของผู้ดูแล ใช้ได้ทุก client ห้ามฝังในหน้าเว็บ
- public_key ของแต่ละ client (ใน tenants.json): ฝังใน widget ได้ เพราะ
    * ใช้ได้กับ client ของตัวเองเท่านั้น
    * ต้องมาจากหน้าเว็บที่อยู่ใน allowed_origins (ตรวจ header Origin ที่เบราว์เซอร์ส่งมา)
  หมายเหตุ: Origin ปลอมได้ถ้าไม่ได้เรียกจากเบราว์เซอร์ จึงยังต้องมี token ของผู้ใช้ในระบบทุกครั้ง
  (key นี้กันแค่การนำ widget ไปใช้บนเว็บอื่น ไม่ได้แทนการยืนยันตัวตนของผู้ใช้)
"""
import re
import secrets
import time

from fastapi import HTTPException, Request

from app.config import APP_API_KEY, TENANTS
from app.services import audit


def _eq(a: str, b: str) -> bool:
    return bool(a) and bool(b) and secrets.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


# origin ที่ถูกปฏิเสธลง audit log (กฎ R8) ใครก็ยิงเข้ามาได้ จึงจำกัดไม่ให้ log โตไม่หยุด:
# ต้นทางเดิมบันทึกครั้งเดียวต่อช่วงเวลา และรวมไม่เกิน ORIGIN_LOG_MAX บรรทัดต่อช่วง
ORIGIN_LOG_WINDOW = 60
ORIGIN_LOG_MAX = 20
_origin_log: dict = {"start": 0.0, "seen": set()}


def _log_bad_origin(origin: str, tenant_id: str) -> None:
    now = time.monotonic()
    if now - _origin_log["start"] >= ORIGIN_LOG_WINDOW:
        _origin_log.update(start=now, seen=set())
    seen, who = _origin_log["seen"], (tenant_id, origin[:200])
    if who in seen or len(seen) >= ORIGIN_LOG_MAX:
        return
    seen.add(who)
    # ถูกปฏิเสธก่อนรู้ว่าใครสั่งอะไร จึงไม่มีผู้ใช้ ระบบ และเครื่องมือ
    audit.record_quietly("rejected", id=audit.new_id(), tenant=tenant_id, user="", agent="", tool="(access)",
                         risk="write", rule="origin", detail=f"Origin: {who[1] or '(ไม่มี)'}")


def check_access(key: str, origin: str, tenant_id: str) -> None:
    if _eq(key, APP_API_KEY):
        return

    tenant = TENANTS.get(tenant_id) or {}
    if not _eq(key, tenant.get("public_key", "")):
        raise HTTPException(status_code=401, detail="invalid api key")

    if origin not in (tenant.get("allowed_origins") or []):
        _log_bad_origin(origin, tenant_id)
        raise HTTPException(status_code=403, detail="เว็บไซต์นี้ไม่ได้รับอนุญาตให้ใช้ผู้ช่วยของระบบนี้")


def authorize(request: Request, tenant_id: str) -> None:
    check_access(request.headers.get("x-api-key", ""), request.headers.get("origin", ""), tenant_id)


# ---------------------------------------------------------------- ค่าตั้งของ widget ต่อ client
#
# แต่ละระบบเก็บตัวตนผู้ใช้และยืนยันตัวตนกับ API ต่างกัน จึงไม่เขียนตายตัวใน widget
# ค่านี้เป็นความรู้ของระบบ จึงตั้งที่ SubAgent(widget=...) ใน agents/<ระบบ>/agent.py
# client ใน tenants.json ใช้ค่าของ host_agent อัตโนมัติ (ใส่ "widget" ใน tenants.json เพื่อทับเฉพาะที่ติดตั้งนั้น)
#   widget = {
#     "token":   {"from": "cookie"|"localStorage"|"sessionStorage"|"meta"|"global", "name": "...", "field"?: "a.b"},
#     "request": {
#       "auth":    "bearer" (ค่าเริ่มต้นเมื่อมี token) | "none" | {"header": "X-Auth-Token", "prefix": ""},
#       "csrf":    {"from": "cookie"|"meta", "name": "XSRF-TOKEN", "header": "X-XSRF-TOKEN"},
#       "headers": {"X-Requested-With": "XMLHttpRequest"}
#     }
#   }
TOKEN_SOURCES = ("cookie", "localStorage", "sessionStorage", "meta", "global")
CSRF_SOURCES = ("cookie", "meta")
_HEADER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
_PATH = re.compile(r"^[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)*$")
# header ที่ widget ตั้งเอง หรือเบราว์เซอร์ไม่ยอมให้ตั้ง
_RESERVED_HEADERS = {"cookie", "host", "origin", "referer", "content-length", "content-type"}


def _str(cfg: dict, key: str, where: str, required: bool = True) -> str | None:
    v = cfg.get(key)
    if v is None and not required:
        return None
    if not isinstance(v, str) or not v.strip() or "\r" in v or "\n" in v:
        raise ValueError(f"{where}.{key} ต้องเป็นข้อความที่ไม่ว่าง")
    return v.strip()


def _header(name, where: str) -> str:
    if not isinstance(name, str) or not _HEADER_NAME.match(name) or name.lower() in _RESERVED_HEADERS:
        raise ValueError(f"{where}: ชื่อ header {name!r} ใช้ไม่ได้")
    return name


def _token(cfg, where: str) -> dict | None:
    if cfg is None:
        return None
    if not isinstance(cfg, dict) or cfg.get("from") not in TOKEN_SOURCES:
        raise ValueError(f"{where}.from ต้องเป็นหนึ่งใน {TOKEN_SOURCES}")
    out = {"from": cfg["from"], "name": _str(cfg, "name", where)}
    if cfg["from"] == "global" and not _PATH.match(out["name"]):
        raise ValueError(f"{where}.name ต้องเป็นชื่อตัวแปรใน window เช่น App.user.token")
    field = _str(cfg, "field", where, required=False)
    if field is not None:
        if not _PATH.match(field):
            raise ValueError(f"{where}.field ต้องเป็นชื่อช่องแบบ a.b.c")
        out["field"] = field
    return out


def _request(cfg, has_token: bool, where: str) -> dict:
    cfg = cfg or {}
    if not isinstance(cfg, dict):
        raise ValueError(f"{where} ต้องเป็น object")
    auth = cfg.get("auth", "bearer" if has_token else "none")
    if auth == "bearer":
        auth = {"header": "Authorization", "prefix": "Bearer "}
    elif auth == "none":
        auth = None
    elif isinstance(auth, dict):
        prefix = auth.get("prefix", "")
        if not isinstance(prefix, str) or "\r" in prefix or "\n" in prefix:
            raise ValueError(f"{where}.auth.prefix ต้องเป็นข้อความ")
        auth = {"header": _header(auth.get("header"), f"{where}.auth"), "prefix": prefix}
    else:
        raise ValueError(f"{where}.auth ต้องเป็น \"bearer\", \"none\" หรือ {{\"header\", \"prefix\"}}")
    if auth is not None and not has_token:
        raise ValueError(f"{where}.auth ต้องตั้ง widget.token ด้วย (ไม่รู้ว่าจะเอา token จากไหน)")

    csrf = cfg.get("csrf")
    if csrf is not None:
        if not isinstance(csrf, dict) or csrf.get("from") not in CSRF_SOURCES:
            raise ValueError(f"{where}.csrf.from ต้องเป็นหนึ่งใน {CSRF_SOURCES}")
        csrf = {"from": csrf["from"], "name": _str(csrf, "name", f"{where}.csrf"),
                "header": _header(csrf.get("header"), f"{where}.csrf")}

    headers = cfg.get("headers") or {}
    if not isinstance(headers, dict):
        raise ValueError(f"{where}.headers ต้องเป็น object")
    clean = {}
    for k, v in headers.items():
        if not isinstance(v, str) or "\r" in v or "\n" in v:
            raise ValueError(f"{where}.headers.{k} ต้องเป็นข้อความบรรทัดเดียว")
        clean[_header(k, f"{where}.headers")] = v
    return {"auth": auth, "csrf": csrf, "headers": clean}


def check_widget(widget, where: str) -> dict:
    """ตรวจค่าตั้ง widget และเติมค่าเริ่มต้น (ValueError ถ้าตั้งผิด)"""
    widget = widget or {}
    if not isinstance(widget, dict):
        raise ValueError(f"{where} ต้องเป็น object")
    token = _token(widget.get("token"), f"{where}.token")
    return {"token": token, "request": _request(widget.get("request"), token is not None, f"{where}.request")}


def widget_host(tenant_id: str) -> dict:
    """ค่าตั้งของ widget ของ client นี้: "widget" ใน tenants.json ถ้ามี ไม่งั้นใช้ของ host_agent"""
    tenant = TENANTS.get(tenant_id) or {}
    if "widget" in tenant:
        return check_widget(tenant["widget"], f"tenants.json [{tenant_id}].widget")
    host = tenant.get("host_agent")
    if not host:
        return check_widget(None, f"tenants.json [{tenant_id}].widget")
    from app.subagent import registry      # import ตอนใช้ (registry โหลด agents/* ซึ่ง import แกนกลาง)
    agent = registry.all_agents().get(host)
    return check_widget(agent.widget if agent else None, f"agents/{host}/agent.py: widget")


def validate_tenants() -> None:
    """ตรวจ tenants.json ตอนเปิดเซิร์ฟเวอร์ ตั้งผิดให้รู้ทันที ไม่ใช่ไปพังตอนผู้ใช้เปิด widget"""
    from app.subagent import registry
    available = registry.all_agents()
    for tenant_id, tenant in TENANTS.items():
        where = f"tenants.json [{tenant_id}]"
        host = tenant.get("host_agent")
        if host is not None and host not in available:
            raise ValueError(f"{where}.host_agent: ไม่มี sub agent ชื่อ {host!r} ใน agents/ (หรือโหลดไม่สำเร็จ ดู log)")
        unknown = [n for n in tenant.get("agents") or [] if n not in available]
        if unknown:
            raise ValueError(f"{where}.agents: ไม่มี sub agent ชื่อ {unknown} ใน agents/ (หรือโหลดไม่สำเร็จ ดู log)")
        widget_host(tenant_id)


def widget_config(tenant_id: str) -> dict:
    """ค่าที่ widget ต้องรู้ (ไม่มีความลับ)"""
    tenant = TENANTS.get(tenant_id) or {}
    host = widget_host(tenant_id)
    return {
        "tenant_id": tenant_id,
        "title": tenant.get("title") or tenant_id,
        # token ของผู้ใช้เอามาจากไหนในหน้าเว็บระบบหลัก เช่น {"from": "cookie", "name": "accessToken"}
        # ไม่ตั้ง = widget สร้างรหัสผู้ใช้ชั่วคราวเอง แล้วให้ผู้ใช้ผูกบัญชีทีละระบบ
        "token": host["token"],
        # วิธีเรียก API ของระบบที่ฝัง widget จากหน้าเว็บ: header ยืนยันตัวตน, CSRF, header เพิ่มเติม
        "request": host["request"],
        # ระบบที่ฝัง widget: เมื่อแก้ข้อมูลระบบนี้สำเร็จ widget จะแจ้งหน้าเว็บให้อัปเดต
        "host_agent": tenant.get("host_agent"),
    }

"""เทสต์สิทธิ์เรียก API: key หลัก vs public key ต่อ tenant + origin"""
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app import security

TENANTS = {
    "t1": {"public_key": "pk_one", "allowed_origins": ["http://host-one"],
           "title": "One", "widget": {"token": {"from": "cookie", "name": "accessToken"}}},
    "t2": {"public_key": "pk_two", "allowed_origins": ["http://host-two"]},
}


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(security, "TENANTS", TENANTS)
    monkeypatch.setattr(security, "APP_API_KEY", "admin-secret")


def req(key: str = "", origin: str = "") -> Request:
    headers = []
    if key:
        headers.append((b"x-api-key", key.encode()))
    if origin:
        headers.append((b"origin", origin.encode()))
    return Request({"type": "http", "headers": headers})


def status(key, origin, tenant):
    try:
        security.authorize(req(key, origin), tenant)
        return 200
    except HTTPException as e:
        return e.status_code


def test_admin_key_works_for_any_tenant():
    assert status("admin-secret", "", "t1") == 200
    assert status("admin-secret", "http://evil", "t2") == 200


def test_public_key_only_for_its_tenant_and_origin():
    assert status("pk_one", "http://host-one", "t1") == 200
    assert status("pk_one", "http://host-one", "t2") == 401   # key ของ tenant อื่น
    assert status("pk_one", "http://evil", "t1") == 403       # เว็บที่ไม่ได้รับอนุญาต
    assert status("pk_one", "", "t1") == 403                  # ไม่มี origin (ไม่ได้มาจากเบราว์เซอร์)


def test_missing_or_wrong_key():
    assert status("", "http://host-one", "t1") == 401
    assert status("nope", "http://host-one", "t1") == 401
    assert status("pk_one", "http://host-one", "unknown") == 401


def test_widget_config_has_no_secrets():
    cfg = security.widget_config("t1")
    assert cfg == {"tenant_id": "t1", "title": "One",
                   "token": {"from": "cookie", "name": "accessToken"},
                   # ค่าเดิม (มี token ไม่ตั้ง request) = Authorization: Bearer <token>
                   "request": {"auth": {"header": "Authorization", "prefix": "Bearer "},
                               "csrf": None, "headers": {}},
                   "host_agent": cfg["host_agent"]}
    assert cfg["host_agent"] is None or isinstance(cfg["host_agent"], str)
    assert "public_key" not in str(cfg) and "pk_one" not in str(cfg)


def host(widget):
    security.TENANTS["x"] = {"widget": widget}
    try:
        return security.widget_host("x")
    finally:
        del security.TENANTS["x"]


def test_without_token_widget_sends_no_auth_header():
    assert host(None) == {"token": None, "request": {"auth": None, "csrf": None, "headers": {}}}


def test_session_cookie_system_with_csrf():
    """เช่นระบบที่ใช้ session cookie แบบ httpOnly + CSRF: ตัวตนอ่านจาก meta และไม่ส่ง Authorization"""
    h = host({"token": {"from": "meta", "name": "csrf-token"},
              "request": {"auth": "none",
                          "csrf": {"from": "cookie", "name": "XSRF-TOKEN", "header": "X-XSRF-TOKEN"},
                          "headers": {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}}})
    assert h["token"] == {"from": "meta", "name": "csrf-token"}
    assert h["request"] == {"auth": None,
                            "csrf": {"from": "cookie", "name": "XSRF-TOKEN", "header": "X-XSRF-TOKEN"},
                            "headers": {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}}


def test_token_in_local_storage_json_with_custom_header():
    h = host({"token": {"from": "localStorage", "name": "auth", "field": "user.token"},
              "request": {"auth": {"header": "X-Auth-Token"}}})
    assert h["token"]["field"] == "user.token"
    assert h["request"]["auth"] == {"header": "X-Auth-Token", "prefix": ""}


@pytest.mark.parametrize("widget", [
    {"token": {"from": "eval", "name": "x"}},                               # แหล่งที่ไม่รู้จัก
    {"token": {"from": "cookie"}},                                          # ไม่มีชื่อ
    {"token": {"from": "global", "name": "a[0]"}},                          # ไม่ใช่ชื่อตัวแปร
    {"token": {"from": "cookie", "name": "t", "field": "a..b"}},
    {"request": {"auth": "bearer"}},                                        # bearer แต่ไม่มี token
    {"token": {"from": "cookie", "name": "t"}, "request": {"auth": "basic"}},
    {"token": {"from": "cookie", "name": "t"}, "request": {"auth": {"header": "Cookie"}}},
    {"token": {"from": "cookie", "name": "t"}, "request": {"headers": {"X-A": "1\r\nX-B: 2"}}},
    {"token": {"from": "cookie", "name": "t"}, "request": {"headers": {"Bad Header": "1"}}},
    {"token": {"from": "cookie", "name": "t"}, "request": {"csrf": {"from": "global", "name": "c", "header": "X-C"}}},
])
def test_bad_widget_config_is_rejected(widget):
    with pytest.raises(ValueError):
        host(widget)


def test_validate_tenants_names_the_broken_client(monkeypatch):
    monkeypatch.setattr(security, "TENANTS", {**TENANTS, "broken": {"widget": {"token": {"from": "x"}}}})
    with pytest.raises(ValueError, match="broken"):
        security.validate_tenants()


def _with_host_agent(monkeypatch, widget):
    from app.subagent import registry
    from app.subagent.base import SubAgent
    agent = SubAgent("hostsys", "Host", "ระบบทดสอบ", widget=widget)
    registry.register(agent)
    monkeypatch.setitem(security.TENANTS, "h", {"public_key": "pk_h", "allowed_origins": [],
                                                "host_agent": "hostsys"})
    return registry


def test_widget_comes_from_host_agent(monkeypatch):
    """ความรู้ว่า session อยู่ตรงไหนเป็นของระบบ: client ไม่ต้องใส่ widget เอง"""
    registry = _with_host_agent(monkeypatch, {"token": {"from": "meta", "name": "csrf-token"},
                                              "request": {"auth": "none"}})
    try:
        h = security.widget_host("h")
        assert h["token"] == {"from": "meta", "name": "csrf-token"}
        assert h["request"]["auth"] is None
    finally:
        registry.unregister("hostsys")


def test_tenant_widget_overrides_host_agent(monkeypatch):
    registry = _with_host_agent(monkeypatch, {"token": {"from": "meta", "name": "csrf-token"}})
    try:
        security.TENANTS["h"]["widget"] = {"token": {"from": "cookie", "name": "other"}}
        assert security.widget_host("h")["token"] == {"from": "cookie", "name": "other"}
    finally:
        registry.unregister("hostsys")


def test_bad_widget_in_agent_names_the_agent(monkeypatch):
    registry = _with_host_agent(monkeypatch, {"token": {"from": "eval", "name": "x"}})
    try:
        with pytest.raises(ValueError, match="agents/hostsys"):
            security.widget_host("h")
    finally:
        registry.unregister("hostsys")


@pytest.mark.parametrize("cfg, field", [
    ({"host_agent": "no_such_system"}, "host_agent"),
    ({"agents": ["no_such_system"]}, "agents"),
])
def test_validate_tenants_rejects_unknown_agent(monkeypatch, cfg, field):
    monkeypatch.setattr(security, "TENANTS", {**TENANTS, "typo": cfg})
    with pytest.raises(ValueError, match=f"typo.*{field}"):
        security.validate_tenants()


def test_check_access_used_by_websocket():
    security.check_access("pk_one", "http://host-one", "t1")
    with pytest.raises(HTTPException) as e:
        security.check_access("pk_one", "http://evil", "t1")
    assert e.value.status_code == 403

"""มาตรฐานของ agents/<ระบบ>/ ที่ทุกระบบต้องทำตาม (รันกับโฟลเดอร์จริง ไม่ใช้ระบบจำลอง)

ยิ่งต่อระบบมาก ยิ่งต้องให้ทุกระบบหน้าตาเหมือนกัน คนที่เปิดโฟลเดอร์ระบบไหนก็ต้องเจอของที่เดิม
เทสต์นี้จึงตรวจโครงสร้างแทนการพึ่งให้คนจำ:
- AGENT.name ตรงกับชื่อโฟลเดอร์ และมี README.md
- ระบบที่ฝัง widget (มี widget=) ต้องมี embed/ ที่ใช้ nginx กลาง ไม่มี nginx ของตัวเอง
- image ระบุเวอร์ชันตายตัว port ไม่ซ้ำกัน client id = <ระบบ>-web
- tenants.example.json อ้างถึง sub agent ที่มีอยู่จริง
"""
import json
import re

import pytest

from app.config import AGENTS_DIR, BASE_DIR
from app.security import check_widget
from app.subagent import registry

SHARED_NGINX = BASE_DIR / "embed" / "inject.conf.template"
NGINX_MOUNT = "../../../embed/inject.conf.template:/etc/nginx/templates/default.conf.template:ro"
ASSISTANT_VARS = ("ASSISTANT_URL", "ASSISTANT_WS", "ASSISTANT_TENANT", "ASSISTANT_KEY")

FOLDERS = sorted(p for p in AGENTS_DIR.iterdir()
                 if (p / "agent.py").is_file() and not p.name.startswith(("_", ".")))
AGENTS = registry.all_agents()


def embedded():
    """ระบบที่ฝัง widget (มีค่า widget ใน agent.py)"""
    return [f for f in FOLDERS if f.name in AGENTS and AGENTS[f.name].widget is not None]


def compose(folder) -> str:
    return (folder / "embed" / "docker-compose.yml").read_text(encoding="utf-8")


def proxy_port(text: str) -> str | None:
    m = re.search(r"^\s+proxy:\s*$(.*?)(?=^\s{2}\S|\Z)", text, re.M | re.S)
    port = re.search(r'-\s*"?(\d+):80"?', m.group(1)) if m else None
    return port.group(1) if port else None


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda f: f.name)
def test_agent_loads_with_folder_name(folder):
    assert folder.name in AGENTS, f"agents/{folder.name}/agent.py โหลดไม่สำเร็จ หรือ AGENT.name ไม่ตรงกับชื่อโฟลเดอร์"
    assert re.fullmatch(r"[a-z][a-z0-9_]*", folder.name), "ชื่อระบบใช้ a-z 0-9 _ (ใช้ใน AGENT_<ชื่อ>_BASE_URL)"
    assert (folder / "__init__.py").is_file()
    assert (folder / "README.md").is_file(), "ทุกระบบต้องมี README.md ของตัวเอง"


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda f: f.name)
def test_widget_config_is_valid(folder):
    agent = AGENTS[folder.name]
    if agent.widget is not None:
        check_widget(agent.widget, f"agents/{folder.name}/agent.py: widget")


def test_shared_nginx_exists():
    text = SHARED_NGINX.read_text(encoding="utf-8")
    for var in ("UPSTREAM", *ASSISTANT_VARS):
        assert "${" + var + "}" in text


@pytest.mark.parametrize("folder", embedded(), ids=lambda f: f.name)
def test_embed_follows_standard(folder):
    embed = folder / "embed"
    assert (embed / "docker-compose.yml").is_file() and (embed / ".env.example").is_file(), \
        "ระบบที่ฝัง widget ต้องมี embed/docker-compose.yml และ embed/.env.example"

    own_nginx = [p.name for p in embed.rglob("*") if p.is_file() and ("nginx" in p.name or p.suffix == ".conf")]
    assert not own_nginx, f"ใช้ nginx กลาง Backend/embed/inject.conf.template แทน: {own_nginx}"

    text = compose(folder)
    assert re.search(rf"^name:\s*{folder.name}-assistant\s*$", text, re.M), f"ตั้ง name: {folder.name}-assistant"
    assert NGINX_MOUNT in text, f"service proxy ต้อง mount {NGINX_MOUNT}"
    assert re.search(r"^\s+UPSTREAM:\s*\S+", text, re.M), "service proxy ต้องตั้ง UPSTREAM"
    for var in ASSISTANT_VARS:
        assert re.search(rf"^\s+{var}:\s*\$\{{{var}", text, re.M), f"service proxy ต้องส่ง {var} จาก .env"
    assert proxy_port(text), "service proxy ต้องเปิด port \"<port>:80\""

    for image in re.findall(r"^\s+image:\s*(\S+)", text, re.M):
        if "nginx" in image:
            continue
        tag = image.rsplit(":", 1)[1] if ":" in image.rsplit("/", 1)[-1] else ""
        assert tag and tag != "latest", f"{image}: ระบุเวอร์ชันที่ทดสอบแล้ว ห้ามใช้ latest"

    env = (embed / ".env.example").read_text(encoding="utf-8")
    for var in ASSISTANT_VARS:
        assert re.search(rf"^{var}=", env, re.M), f".env.example ต้องมี {var}"
    assert re.search(rf"^ASSISTANT_TENANT={folder.name}-web\s*$", env, re.M), \
        f"client id ของระบบนี้คือ {folder.name}-web"


def test_embed_ports_are_unique():
    ports: dict[str, str] = {}
    for folder in embedded():
        port = proxy_port(compose(folder))
        assert port not in ports, f"port {port} ซ้ำกันระหว่าง {ports.get(port)} และ {folder.name}"
        ports[port] = folder.name
    assert "8000" not in ports, "port 8000 เป็นของ backend ผู้ช่วย"


def test_example_tenants_point_to_real_agents():
    tenants = json.loads((BASE_DIR / "tenants.example.json").read_text(encoding="utf-8"))
    for tenant_id, cfg in tenants.items():
        for name in [cfg.get("host_agent"), *(cfg.get("agents") or [])]:
            assert name is None or name in AGENTS, f"tenants.example.json [{tenant_id}]: ไม่มี sub agent {name!r}"
        if cfg.get("host_agent"):
            assert tenant_id == f"{cfg['host_agent']}-web", f"client ของระบบที่ฝัง widget ชื่อ <ระบบ>-web"
            assert "widget" not in cfg, "วิธีอ่าน session อยู่ใน widget= ของ agent.py ไม่ใช่ tenants.json"

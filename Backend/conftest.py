"""ค่าที่ใช้ร่วมกันของเทสต์ทุกชุด (tests/ และ agents/<ระบบ>/tests/)"""
import pytest

from app.services import audit


@pytest.fixture(autouse=True)
def audit_file(tmp_path, monkeypatch):
    """audit log ของแต่ละเทสต์อยู่ในไฟล์ชั่วคราว ไม่ปนกับ data/audit.jsonl ของเซิร์ฟเวอร์จริง"""
    path = tmp_path / "audit.jsonl"
    monkeypatch.setattr(audit, "PATH", path)
    return path

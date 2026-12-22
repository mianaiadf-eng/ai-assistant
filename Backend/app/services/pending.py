"""เก็บงานเขียนที่รอผู้ใช้ยืนยัน (ใน memory ปิดเซิร์ฟเวอร์แล้วหาย งานจริงย้ายไป Redis/DB)
- id เดาไม่ได้ ใช้ได้ครั้งเดียว หมดอายุใน 5 นาที ผูกกับผู้ใช้+client
- จำว่างานนี้เป็นของ sub agent ตัวไหน เพื่อให้ /confirm ส่งกลับไปทำที่ตัวเดิม
- audit_id = รหัสของคำขอใน audit log (ผูกทุกสถานะ) งานที่หมดอายุถูกบันทึกเป็น expired ตอนล้างออก"""
import secrets
import time
from dataclasses import dataclass

from app.services import audit
from app.services.turns import owner_of

TTL_SECONDS = 300


@dataclass
class PendingRecord:
    id: str
    agent: str
    tool: str
    args: dict
    summary: str
    risk: str
    tenant_id: str
    owner: str
    expires_at: float
    target: str | None = None   # ชื่อรายการที่จะแก้/ลบ (แสดงในรายการ action หลังทำเสร็จ)
    session: str | None = None  # บทสนทนาที่สร้างงานนี้ (ผลของการยืนยัน/ยกเลิกถูกบันทึกกลับไปที่นี่)
    audit_id: str | None = None # รหัสคำขอใน audit log (ไม่ใช่ id ที่ใช้กดยืนยัน)


_store: dict[str, PendingRecord] = {}


def _purge() -> None:
    now = time.time()
    for k in [k for k, v in _store.items() if v.expires_at < now]:
        rec = _store.pop(k)
        if rec.audit_id:
            audit.record_quietly("expired", detail="หมดเวลายืนยัน", **audit.of_pending(rec))


def create(agent: str, tool: str, args: dict, summary: str, risk: str,
           tenant_id: str, owner: str, target: str | None = None,
           audit_id: str | None = None) -> PendingRecord:
    _purge()
    rec = PendingRecord(
        id=secrets.token_urlsafe(16), agent=agent,
        tool=tool, args=args, summary=summary, risk=risk,
        tenant_id=tenant_id, owner=owner,
        expires_at=time.time() + TTL_SECONDS, target=target, audit_id=audit_id,
    )
    _store[rec.id] = rec
    return rec


def tag(action_id: str, session: str) -> None:
    """ผูกงานกับบทสนทนาที่สร้างมัน"""
    rec = _store.get(action_id)
    if rec is not None:
        rec.session = session


def take(action_id: str, tenant_id: str, user_token: str) -> PendingRecord | None:
    """ดึงงานออกมา (ใช้ได้ครั้งเดียว) ต้องเป็นเจ้าของและยังไม่หมดอายุ"""
    _purge()
    rec = _store.get(action_id)
    if rec is None:
        return None
    who = owner_of(tenant_id, user_token)
    if not secrets.compare_digest(rec.owner, who):
        if rec.audit_id:      # ใช้รหัสของคำขอเดิม แต่ user คือคนที่กด (รายการยังอยู่ เจ้าของยืนยันได้ตามปกติ)
            audit.record_quietly("rejected", rule="not_owner", detail=audit.RULES["not_owner"],
                                 **{**audit.of_pending(rec), "tenant": tenant_id, "user": who})
        return None
    return _store.pop(action_id)

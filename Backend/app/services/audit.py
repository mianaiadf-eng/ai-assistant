"""Audit log: ประวัติคำขอเขียน/ลบข้อมูลทุกครั้งที่ผ่านผู้ช่วย (ทุก sub agent ใช้ร่วมกันที่แกนกลาง)

เก็บเป็นไฟล์ JSONL (หนึ่งบรรทัด = หนึ่งเหตุการณ์) ที่ AUDIT_LOG_PATH (ค่าเริ่มต้น Backend/data/audit.jsonl)
- เขียนต่อท้ายได้อย่างเดียว: โมดูลนี้ไม่มีฟังก์ชันแก้หรือลบ เปิดไฟล์แบบ O_APPEND และ fsync ทุกบรรทัด
  (รีสตาร์ทแล้วไม่หาย ค้นด้วย grep / jq ได้ เช่น  jq 'select(.id=="...")' data/audit.jsonl)
- คำขอหนึ่งรายการมีรหัส id เดียวกันทุกสถานะ (ไม่ใช่รหัสของกล่องยืนยัน ซึ่งใช้กดยืนยันได้)
- ไม่บันทึก token / รหัสผ่าน / cookie: ช่องที่ชื่อบอกว่าเป็นความลับถูกแทนด้วย "***" ทุกชั้น
  และค่าที่ตรงกับ token ของผู้ใช้ถูกลบออกจากทุกข้อความ ผู้ใช้ระบุด้วย owner (hash ของ client + token)

สถานะ (status):
  pending    สร้างกล่องยืนยันแล้ว (บันทึกก่อนแสดง: บันทึกไม่ได้ = ไม่สร้างกล่องยืนยัน)
  confirmed  ผู้ใช้กดยืนยัน (บันทึกก่อนส่งให้ระบบ: บันทึกไม่ได้ = ไม่ส่ง)
  cancelled  ผู้ใช้กดยกเลิก
  expired    หมดเวลายืนยัน หรือเซิร์ฟเวอร์รีสตาร์ทก่อนยืนยัน (detail บอกว่าแบบไหน)
  rejected   กฎความปลอดภัยไม่ให้ทำ (rule บอกว่ากฎไหน ดู RULES)
  succeeded  ระบบทำรายการสำเร็จ
  failed     ระบบทำรายการไม่สำเร็จ หรือทำไม่ได้หลังยืนยัน (detail บอกเหตุผล)
  unknown    ส่งแล้วแต่ไม่ได้รับผล เช่น ผู้ใช้ปิดหน้าเว็บ หมดเวลา หรือเซิร์ฟเวอร์หยุดระหว่างส่ง (ต้องตรวจในระบบเอง)
บันทึกผลหลังส่งให้ระบบแล้ว (succeeded / failed / unknown) ไม่สำเร็จ = ไม่กระทบผลที่ผู้ใช้เห็น (ลง log ของเซิร์ฟเวอร์แทน)
"""
import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.config import BASE_DIR, env
from app.errors import AuditUnavailable

log = logging.getLogger("assistant")

PATH = Path(env("AUDIT_LOG_PATH") or "data/audit.jsonl")
if not PATH.is_absolute():          # ทางแบบสัมพัทธ์นับจากโฟลเดอร์ Backend ไม่ใช่โฟลเดอร์ที่สั่งรัน
    PATH = BASE_DIR / PATH

STATUSES = frozenset({"pending", "confirmed", "cancelled", "expired", "rejected", "succeeded", "failed",
                      "unknown"})
RULES = {
    "schema": "พารามิเตอร์ไม่ตรงกับ schema ของ action / ขาดข้อมูลที่จำเป็น",
    "unseen_ids": "R6 ใช้ id ที่ไม่ได้มาจากผลการอ่าน (เดา id)",
    "one_write_per_message": "มีงานรอยืนยันอยู่แล้ว ทำงานเขียนได้ทีละรายการต่อข้อความ",
    "prepare_failed": "hook prepare ของ sub agent พังหรือให้พารามิเตอร์ที่ผิด schema",
    "check": "hook check ของ sub agent ไม่ให้ทำ (ต้องบอกผู้ใช้)",
    "check_retry": "hook check ของ sub agent ให้โมเดลแก้พารามิเตอร์แล้วส่งใหม่",
    "target_not_found": "ระบบไม่พบรายการตาม id ที่ระบุ",
    "blocked": "policy ของ sub agent ห้ามใช้ action นี้",
    "not_owner": "R2 ผู้ที่กดยืนยันหรือยกเลิกไม่ใช่เจ้าของรายการ",
    "path": "R8 ค่าใน URL พาออกนอก endpoint ที่อนุญาต",
    "origin": "R8 เรียกจากเว็บไซต์ที่ไม่ได้รับอนุญาต",
    "false_claim": "R9 โมเดลอ้างว่าทำสำเร็จหรือให้กดยืนยัน ทั้งที่ไม่มีรายการรอยืนยัน",
}

# ชื่อช่องที่เป็นความลับ (เทียบทั้งชื่อ ไม่สนตัวพิมพ์) เช่น password, accessToken, set-cookie, api_key
SECRET_FIELD = re.compile(r"pass(word|wd|phrase)?|secret|token|cookie|authori[sz]ation|api[-_]?key|"
                          r"credential|private[-_]?key|session", re.I)
MASK = "***"
MIN_SCRUB = 6          # ค่าลับที่สั้นกว่านี้ไม่ไล่ลบในข้อความ (กันลบคำธรรมดาทิ้ง)

_lock = threading.Lock()


def new_id() -> str:
    return uuid.uuid4().hex


def _clean(value, scrub: tuple[str, ...]):
    if isinstance(value, dict):
        return {k: MASK if SECRET_FIELD.search(str(k)) else _clean(v, scrub) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v, scrub) for v in value]
    if isinstance(value, str):
        for s in scrub:
            value = value.replace(s, MASK)
        return value
    return value


def redact(value, scrub: tuple[str, ...] = ()):
    """ค่าที่ปิดข้อมูลลับแล้ว (กฎเดียวกับ audit log) ใช้ก่อนพิมพ์ args ลงล็อกของเซิร์ฟเวอร์"""
    return _clean(value, tuple(s for s in scrub if isinstance(s, str) and len(s) >= MIN_SCRUB))


def record(status: str, *, id: str, tenant: str, user: str, agent: str, tool: str, risk: str,
           summary: str | None = None, args: dict | None = None, rule: str | None = None,
           detail: str | None = None, scrub: tuple[str, ...] = ()) -> None:
    """เขียนหนึ่งเหตุการณ์ต่อท้ายไฟล์ เขียนไม่สำเร็จ = AuditUnavailable (ผู้เรียกตัดสินว่าจะหยุดงานหรือไม่)
    scrub = ค่าลับที่ต้องไม่ปรากฏในบรรทัดนี้ (เช่น token ของผู้ใช้)"""
    if status not in STATUSES:
        raise ValueError(f"audit status ไม่รู้จัก: {status}")
    if status == "rejected" and rule not in RULES:
        raise ValueError(f"audit rule ไม่รู้จัก: {rule}")
    scrub = tuple(s for s in scrub if isinstance(s, str) and len(s) >= MIN_SCRUB)
    entry = {
        "ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds"),
        "id": id, "status": status, "tenant": tenant, "user": user, "agent": agent,
        "tool": tool, "risk": risk, "summary": summary, "args": args, "rule": rule, "detail": detail,
    }
    line = json.dumps(_clean({k: v for k, v in entry.items() if v is not None}, scrub),
                      ensure_ascii=False, default=str) + "\n"
    try:
        with _lock:
            PATH.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
    except OSError as e:
        log.error("AUDIT WRITE FAILED status=%s id=%s: %s", status, id, e)
        raise AuditUnavailable() from e


def record_quietly(status: str, **fields) -> bool:
    """บันทึกสิ่งที่เกิดไปแล้ว (ผลหลังส่งให้ระบบ ยกเลิก หมดอายุ ถูกปฏิเสธ): บันทึกไม่ได้ไม่ทำให้งานล้ม"""
    try:
        record(status, **fields)
        return True
    except AuditUnavailable:
        return False
    except Exception:
        log.exception("AUDIT ERROR status=%s", status)
        return False


def split_tool(tool: str, args: dict) -> tuple[str, dict]:
    """ชื่อเครื่องมือจริงและพารามิเตอร์ของงานรอยืนยัน
    ("call_action", {"action_id": x, "args": a}) -> (x, a)   ("fn:name", a) -> (name, a)"""
    if tool == "call_action":
        inner = (args or {}).get("args")
        return str((args or {}).get("action_id") or tool), inner if isinstance(inner, dict) else {}
    if tool.startswith("fn:"):
        return tool[3:], args or {}
    return tool, args or {}


def of_pending(rec) -> dict:
    """ช่องที่ใช้ร่วมกันของทุกสถานะหลังสร้างกล่องยืนยัน (rec = PendingRecord)"""
    return {"id": rec.audit_id or "", "tenant": rec.tenant_id, "user": rec.owner,
            "agent": rec.agent, "tool": split_tool(rec.tool, rec.args)[0], "risk": rec.risk}


def read() -> Iterator[dict]:
    """อ่านทุกเหตุการณ์ตามลำดับ (บรรทัดที่เสียถูกข้าม)"""
    try:
        f = open(PATH, encoding="utf-8")
    except FileNotFoundError:
        return
    with f:
        for line in f:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def trail(request_id: str) -> list[dict]:
    """ทุกสถานะของคำขอหนึ่งรายการ ตามลำดับเวลา"""
    return [e for e in read() if e.get("id") == request_id]


# สถานะที่ค้างจากก่อนรีสตาร์ท -> (สถานะที่บันทึกปิดท้าย, เหตุผล)
_UNFINISHED = {
    "pending": ("expired", "เซิร์ฟเวอร์รีสตาร์ทก่อนผู้ใช้ยืนยัน"),
    "confirmed": ("unknown", "เซิร์ฟเวอร์หยุดก่อนบันทึกผล ระบบอาจทำรายการนี้ไปแล้ว"),
}


def expire_unfinished() -> int:
    """ตอนเปิดเซิร์ฟเวอร์: งานรอยืนยันอยู่ในหน่วยความจำ รีสตาร์ทแล้วหาย
    คำขอที่สถานะล่าสุดยังเป็น pending จึงถูกบันทึกเพิ่มเป็น expired (ไม่แก้บรรทัดเดิม)
    คำขอที่ค้างที่ confirmed (เซิร์ฟเวอร์หยุดระหว่างส่ง) ไม่รู้ผลจริง จึงบันทึกเป็น unknown ไม่เดาให้"""
    last: dict[str, dict] = {}
    for e in read():
        if e.get("id") and e.get("status") != "rejected":     # คนอื่นกดยืนยันแล้วถูกปฏิเสธ ไม่ได้ปิดคำขอ
            last[e["id"]] = e
    n = 0
    for e in last.values():
        closing = _UNFINISHED.get(e.get("status"))
        if closing:
            fields = {k: e.get(k, "") for k in ("id", "tenant", "user", "agent", "tool", "risk")}
            n += record_quietly(closing[0], detail=closing[1], **fields)
    if n:
        log.info("AUDIT closed %d request(s) left unfinished from before restart", n)
    return n

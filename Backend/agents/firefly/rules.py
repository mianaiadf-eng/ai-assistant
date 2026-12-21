"""กฎของ Firefly III ที่ทำด้วยโค้ด (hook adapt / present / summarize ของ SubAgent)

ผลของ Firefly เป็น JSON:API (แกนกลางแปลงเป็น item/items ให้แล้ว) แต่ยังมีเรื่องเฉพาะของ Firefly:
- adapt:     รายการ (transaction group) ไม่มีช่อง name -> ใส่ name จาก group_title หรือคำอธิบายของ split
             แกนกลางจึงแสดงชื่อในกล่องยืนยัน / รายการ action และใช้บอก id ที่ถูกเมื่อโมเดลหยิบ id ผิดได้
- present:   ผลดิบยาวมาก (รายการละ ~2,000 ตัวอักษร จำนวนเงิน "65.000000000000") ผลยาวเกินจะถูกตัด
             โมเดลจึงเห็นแค่ไม่กี่รายการ -> เหลือเฉพาะช่องที่ใช้ตอบผู้ใช้
- summarize: กล่องยืนยันของการบันทึก/แก้รายการ แสดงเป็นประโยค แทน JSON ของ transactions[]
"""
import re
from datetime import datetime

from app.core.thai import thai_date

TYPE_TH = {"withdrawal": "รายจ่าย", "deposit": "รายรับ", "transfer": "โอน",
           "opening balance": "ยอดยกมา", "reconciliation": "กระทบยอด"}

_NUM = re.compile(r"^-?\d+\.\d+$")
_MIDNIGHT = re.compile(r"^(\d{4}-\d{2}-\d{2})T00:00:00(\.0+)?([+-]\d{2}:\d{2}|Z)?$")

# ช่องของ split ที่ใช้ตอบผู้ใช้
_SPLIT_KEYS = ("date", "type", "description", "amount", "currency_code", "foreign_amount",
               "foreign_currency_code", "source_name", "source_type", "destination_name",
               "destination_type", "category_name", "budget_name", "bill_name", "subscription_name",
               "tags", "notes")
_ACCOUNT_KEYS = ("id", "name", "type", "account_role", "active", "current_balance", "currency_code",
                 "iban", "account_number", "notes", "liability_type", "current_debt",
                 "credit_card_type", "monthly_payment_date", "virtual_balance")
# ช่องเชิงเทคนิคที่ไม่ช่วยตอบผู้ใช้ (ตัดทิ้งทุกที่)
_NOISE = re.compile(r"^(created_at|updated_at|user|user_group|links|relationships|order|"
                    r"object_has_currency_setting|primary_currency_.*|pc_.*|.*_decimal_places|"
                    r"currency_id|currency_name|currency_symbol|.*_balance_dirty|object_group_.*|"
                    r"native_.*|zoom_level|longitude|latitude|has_attachments|import_hash_v2|"
                    r"transaction_journal_id|.*_iban|original_source|recurrence_.*|sepa_.*|"
                    r"interest.*|bunq_.*|external_.*|internal_reference|reconciled|"
                    r"source_balance_after|destination_balance_after)$")


# ------------------------------------------------------------------ adapt

def _group_name(group: dict) -> str | None:
    if isinstance(group.get("group_title"), str) and group["group_title"].strip():
        return group["group_title"].strip()
    splits = group.get("transactions")
    if isinstance(splits, list):
        names = [s.get("description") for s in splits if isinstance(s, dict) and s.get("description")]
        if names:
            return " + ".join(names[:3]) + (" …" if len(names) > 3 else "")
    return None


def _name_groups(x):
    if isinstance(x, dict) and isinstance(x.get("transactions"), list) and not x.get("name"):
        name = _group_name(x)
        if name:
            return {**x, "name": name}
    return x


def adapt(action: str, args: dict, data):
    if not isinstance(data, dict):
        return data
    out = dict(data)
    if isinstance(out.get("item"), dict):
        out["item"] = _name_groups(out["item"])
    if isinstance(out.get("items"), list):
        out["items"] = [_name_groups(x) for x in out["items"]]
    return out


# ------------------------------------------------------------------ present

def _clean(v):
    if isinstance(v, str):
        if _NUM.match(v):
            v = v.rstrip("0").rstrip(".") if "." in v else v
            return "0" if v in ("", "-", "-0") else v
        m = _MIDNIGHT.match(v)
        return m.group(1) if m else v
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items() if not _NOISE.match(k)}
    return v


def _split(s: dict) -> dict:
    return {k: _clean(s.get(k)) for k in _SPLIT_KEYS if s.get(k) not in (None, "", [])}


def _group(g: dict) -> dict:
    splits = [s for s in g.get("transactions") or [] if isinstance(s, dict)]
    if len(splits) == 1:
        return {"id": g.get("id"), **_split(splits[0])}
    out = {"id": g.get("id"), "group_title": g.get("group_title") or g.get("name"),
           "splits": [_split(s) for s in splits]}
    return {k: v for k, v in out.items() if v not in (None, "")}


def _account(a: dict) -> dict:
    return {k: _clean(a.get(k)) for k in _ACCOUNT_KEYS if a.get(k) not in (None, "")}


def _shape(x):
    if not isinstance(x, dict):
        return _clean(x)
    if isinstance(x.get("transactions"), list):
        return _group(x)
    if x.get("type") in ("asset", "expense", "revenue", "liability", "liabilities", "cash",
                         "initial-balance", "reconciliation") and "current_balance" in x:
        return _account(x)
    return _clean(x)


def present(action: str, args: dict, data):
    if not isinstance(data, dict):
        return _clean(data)
    out = {}
    if "item" in data:
        out["item"] = _shape(data["item"])
    if isinstance(data.get("items"), list):
        out["items"] = [_shape(x) for x in data["items"]]
    page = (data.get("meta") or {}).get("pagination") if isinstance(data.get("meta"), dict) else None
    if isinstance(page, dict):
        out["pagination"] = {k: page.get(k) for k in ("total", "current_page", "total_pages")}
    if not out:                                  # insight / summary / autocomplete: แค่ทำความสะอาด
        return _clean(data)
    return out


# ------------------------------------------------------------------ summarize (กล่องยืนยัน)

def _date_th(v) -> str:
    if not isinstance(v, str) or not v:
        return ""
    try:
        return thai_date(datetime.fromisoformat(v.replace("Z", "+00:00")))
    except ValueError:
        return v


CURRENCY_TH = {"THB": "บาท"}


async def account_name(ctx, account_id) -> str:
    """ชื่อจริงของบัญชีจาก Firefly (อ่านไม่ได้ = แสดง id)"""
    try:
        status, data = await ctx.http("GET", f"/api/v1/accounts/{account_id}")
        if status < 400 and isinstance(data, dict):
            name = ((data.get("data") or {}).get("attributes") or {}).get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    except Exception:
        pass
    return f"บัญชี id {account_id}"


async def _side(s: dict, side: str, ctx) -> str:
    if s.get(f"{side}_name"):
        return str(s[f"{side}_name"])
    if s.get(f"{side}_id"):
        return await account_name(ctx, s[f"{side}_id"])
    return ""


async def _split_text(s: dict, ctx) -> str:
    parts = []
    head = TYPE_TH.get(s.get("type"), s.get("type") or "")
    amount = s.get("amount")
    if amount not in (None, ""):
        head += f" {amount}"
        code = s.get("currency_code")
        head += f" {CURRENCY_TH.get(code, code)}" if code else ""
    if s.get("description"):
        head += f" “{s['description']}”"
    parts.append(head.strip())
    if s.get("date"):
        parts.append(f"วันที่ {_date_th(s['date'])}")
    src, dst = await _side(s, "source", ctx), await _side(s, "destination", ctx)
    if src or dst:
        parts.append(f"จาก {src or 'ไม่ระบุ'} → {dst or 'ไม่ระบุ'}")
    for key, th in (("category_name", "หมวด"), ("budget_name", "งบ"), ("bill_name", "บิล")):
        if s.get(key):
            parts.append(f"{th} {s[key]}")
    if s.get("tags"):
        parts.append("แท็ก " + ", ".join(map(str, s["tags"])))
    if s.get("notes"):
        parts.append(f"หมายเหตุ {s['notes']}")
    return " ".join(p for p in parts if p)


async def summarize(action: str, args: dict, ctx) -> str | None:
    """กล่องยืนยันของการบันทึก/แก้รายการ เป็นประโยค (ชื่อบัญชีอ่านจากระบบจริง ไม่ใช่จากโมเดล)"""
    if action not in ("storeTransaction", "updateTransaction"):
        return None
    splits = [s for s in args.get("transactions") or [] if isinstance(s, dict)]
    if not splits:
        return None
    text = "; ".join([await _split_text(s, ctx) for s in splits])
    if args.get("group_title"):
        text = f"“{args['group_title']}”: {text}"
    if action == "updateTransaction":
        text = "แก้เป็น " + text
    return text

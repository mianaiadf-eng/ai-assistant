"""กฎของ Firefly III ที่ทำด้วยโค้ด (hook adapt / present / summarize ของ SubAgent)

ผลของ Firefly เป็น JSON:API (แกนกลางแปลงเป็น item/items ให้แล้ว) แต่ยังมีเรื่องเฉพาะของ Firefly:
- adapt:     รายการ (transaction group) ไม่มีช่อง name -> ใส่ name จาก group_title หรือคำอธิบายของ split
             แกนกลางจึงแสดงชื่อในกล่องยืนยัน / รายการ action และใช้บอก id ที่ถูกเมื่อโมเดลหยิบ id ผิดได้
- present:   ผลดิบยาวมาก (รายการละ ~2,000 ตัวอักษร จำนวนเงิน "65.000000000000") ผลยาวเกินจะถูกตัด
             โมเดลจึงเห็นแค่ไม่กี่รายการ -> เหลือเฉพาะช่องที่ใช้ตอบผู้ใช้
- summarize: กล่องยืนยันของการบันทึก/แก้รายการ แสดงเป็นประโยค แทน JSON ของ transactions[]
             ชื่อบัญชีอ่านจาก Firefly ตาม id (Firefly ใช้ id ก่อนชื่อเสมอ) ไม่ใช่ชื่อที่โมเดลส่งมา
- check:     แก้รายการที่แยกจ่ายหลายส่วน ต้องระบุ transaction_journal_id ของทุกส่วน
             (Firefly สร้างส่วนใหม่ให้ split ที่ไม่มี id แล้วลบทุกส่วนเดิมที่ไม่ได้อ้างถึง:
              GroupUpdateService::update ใน firefly-iii 6.7)
"""
import re
from datetime import datetime

from app.core.thai import thai_date
from app.openapi.catalog import flatten_jsonapi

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
    # รายการแยกจ่าย: โมเดลต้องเห็น transaction_journal_id เพื่อบอก Firefly ว่าแก้ส่วนไหน (ดู check)
    out = {"id": g.get("id"), "group_title": g.get("group_title") or g.get("name"),
           "splits": [{"transaction_journal_id": s.get("transaction_journal_id"), **_split(s)}
                      if s.get("transaction_journal_id") not in (None, "") else _split(s)
                      for s in splits]}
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


async def real_account_name(ctx, account_id) -> str | None:
    """ชื่อจริงของบัญชีจาก Firefly หรือ None ถ้าอ่านไม่ได้"""
    try:
        status, data = await ctx.http("GET", f"/api/v1/accounts/{account_id}")
        if status < 400 and isinstance(data, dict):
            name = ((data.get("data") or {}).get("attributes") or {}).get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    except Exception:
        pass
    return None


async def account_name(ctx, account_id) -> str:
    """ชื่อจริงของบัญชีจาก Firefly (อ่านไม่ได้ = แสดง id)"""
    return await real_account_name(ctx, account_id) or f"บัญชี id {account_id}"


def _same_name(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


async def _side(s: dict, side: str, ctx) -> str:
    """บัญชีต้นทาง/ปลายทางที่ Firefly จะใช้จริง
    Firefly หาบัญชีจาก id ก่อน ถ้าเจอจะไม่ดูชื่อเลย (JournalServiceTrait::getAccount)
    จึงแสดงชื่อจริงตาม id และไม่แสดงชื่อที่โมเดลส่งมาเหมือนเป็นชื่อที่ถูกต้อง"""
    acc_id, given = s.get(f"{side}_id"), s.get(f"{side}_name")
    given = str(given).strip() if given not in (None, "") else ""
    if acc_id not in (None, ""):
        real = await real_account_name(ctx, acc_id)
        if real is None:
            return f"บัญชี id {acc_id}" + (f" (⚠ ตรวจชื่อ “{given}” กับระบบไม่ได้)" if given else "")
        if given and not _same_name(given, real):
            return f"{real} (⚠ ไม่ใช่ “{given}” ที่ระบุมา)"
        return real
    return given            # ไม่มี id: Firefly ใช้ชื่อนี้ (หาหรือสร้างบัญชีตามชื่อ)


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


async def _group_info(ctx, group_id) -> tuple[str, list[tuple[str, str]]] | None:
    """(ชื่อรายการ, [(transaction_journal_id, คำอธิบาย)]) ตามที่อยู่ใน Firefly หรือ None ถ้าอ่านไม่ได้"""
    status, data = await ctx.http("GET", f"/api/v1/transactions/{group_id}")
    if status >= 400 or not isinstance(data, dict):
        return None
    flat = flatten_jsonapi(data)
    item = flat.get("item") if isinstance(flat, dict) else None
    splits = item.get("transactions") if isinstance(item, dict) else None
    if not isinstance(splits, list):
        return None
    out = [(str(s.get("transaction_journal_id")), str(s.get("description") or ""))
           for s in splits if isinstance(s, dict) and s.get("transaction_journal_id") not in (None, "")]
    if len(out) != len(splits):
        return None
    return str(item.get("group_title") or "").strip(), out


def _journal_id(s: dict) -> str:
    v = s.get("transaction_journal_id")
    return str(v).strip() if v not in (None, "") else ""


async def summarize(action: str, args: dict, ctx) -> str | None:
    """กล่องยืนยันของการบันทึก/แก้รายการ เป็นประโยค (ชื่อบัญชีอ่านจากระบบจริง ไม่ใช่จากโมเดล)"""
    if action not in ("storeTransaction", "updateTransaction"):
        return None
    splits = [s for s in args.get("transactions") or [] if isinstance(s, dict)]
    if not splits:
        return None
    if action == "storeTransaction":
        text = "; ".join([await _split_text(s, ctx) for s in splits])
        return f"“{args['group_title']}”: {text}" if args.get("group_title") else text

    # แก้รายการ: บอกว่าแต่ละส่วนแก้เป็นอะไร หรือคงเดิม (ชื่อส่วนอ่านจาก Firefly)
    info = None
    if any(_journal_id(s) for s in splits) or args.get("group_title"):
        try:
            info = await _group_info(ctx, args.get("id"))
        except Exception:
            info = None
    names = dict(info[1]) if info else {}
    parts = []
    for s in splits:
        jid = _journal_id(s)
        label = (f"“{names[jid]}”" if names.get(jid) else f"ส่วน id {jid}") if jid else ""
        change = {k: v for k, v in s.items() if k != "transaction_journal_id"}
        if not change:
            parts.append(f"{label} คงเดิม")
            continue
        text = await _split_text(change, ctx)
        parts.append(f"{label}: แก้เป็น {text}" if label else f"แก้เป็น {text}")
    text = "; ".join(parts)
    title = str(args.get("group_title") or "").strip()
    if title and not (info and _same_name(title, info[0])):   # ส่งชื่อเดิมกลับมา (Firefly บังคับ) = ไม่ต้องแสดง
        text = f"ชื่อรายการเป็น “{title}”; {text}"
    return text


# ------------------------------------------------------------------ check (ก่อนสร้างกล่องยืนยัน)

async def check(action: str, args: dict, ctx) -> str | None:
    """แก้รายการที่แยกจ่ายหลายส่วน: ต้องระบุ transaction_journal_id ให้ครบทุกส่วนของรายการนี้

    Firefly (GroupUpdateService::update) เมื่อรายการมีหลายส่วน หรือส่งมาหลายส่วน:
    split ที่ไม่มี transaction_journal_id = สร้างส่วนใหม่, ส่วนเดิมที่ไม่ได้อ้างถึง = ถูกลบ
    ส่วนที่ส่งมาแค่ {"transaction_journal_id": X} = คงเดิม
    ส่งมากกว่าหนึ่งส่วนต้องมี group_title (GroupValidation::validateGroupDescription ไม่งั้นตอบ 422)
    อ่านรายการไม่ได้ = ไม่ให้ทำ (ตรวจไม่ได้ว่าจะลบส่วนไหน)
    ตรวจกับ Firefly 6.7.21 จริงแล้ว: ส่งส่วนเดียวในรายการ 2 ส่วน = อีกส่วนหายไป"""
    if action != "updateTransaction":
        return None
    splits = args.get("transactions")
    if not isinstance(splits, list) or not splits:
        return None                                   # แก้แค่ชื่อรายการ ไม่แตะส่วนใด
    try:
        info = await _group_info(ctx, args.get("id"))
    except Exception:
        info = None
    if info is None:
        return ("อ่านรายการนี้จาก Firefly ไม่ได้ จึงตรวจไม่ได้ว่าจะแก้ส่วนไหน "
                "ให้อ่านรายการด้วย getTransaction แล้วลองใหม่")
    title, journals = info
    existing = [j for j, _ in journals]
    if len(existing) == 1 and len(splits) == 1:
        return None                                   # รายการส่วนเดียว: Firefly แก้ส่วนนั้นเสมอ

    listing = "; ".join(f"transaction_journal_id {j} = “{d}”" for j, d in journals)
    given = [_journal_id(s) if isinstance(s, dict) else "" for s in splits]
    how = (f" รายการนี้มี {len(existing)} ส่วน: {listing} ให้ส่ง transactions ครบทุกส่วน "
           "ส่วนที่แก้ใส่ transaction_journal_id พร้อมช่องที่แก้ ส่วนที่ไม่แก้ใส่แค่ "
           "{\"transaction_journal_id\": \"<id>\"} (การเพิ่มส่วนใหม่ให้ทำในหน้าเว็บ Firefly)")
    if not all(given):
        return "ระบุไม่ได้ว่าแก้ส่วนไหน: ทุกส่วนที่ส่งมาต้องมี transaction_journal_id" + how
    foreign = [g for g in given if g not in existing]
    if foreign:
        return f"transaction_journal_id {', '.join(foreign)} ไม่ใช่ส่วนของรายการนี้" + how
    if len(set(given)) != len(given):
        return "ส่ง transaction_journal_id เดียวกันซ้ำ" + how
    missing = [(j, d) for j, d in journals if j not in given]
    if missing:
        lost = ", ".join(f"{j} “{d}”" for j, d in missing)
        return f"ส่วนที่ไม่ได้ส่งมาจะถูก Firefly ลบทิ้ง: {lost}" + how
    if len(splits) > 1 and not str(args.get("group_title") or "").strip():
        return ("Firefly บังคับให้ส่ง group_title เมื่อส่งมากกว่าหนึ่งส่วน "
                + (f"(ชื่อเดิมของรายการนี้คือ “{title}” ถ้าไม่เปลี่ยนชื่อให้ส่งค่านี้)" if title
                   else "(รายการนี้ยังไม่มีชื่อ ให้ถามผู้ใช้ว่าจะตั้งชื่อรายการว่าอะไร)"))
    return None

"""กฎของ Firefly III ที่ทำด้วยโค้ด (hook adapt / present / summarize ของ SubAgent)

ผลของ Firefly เป็น JSON:API (แกนกลางแปลงเป็น item/items ให้แล้ว) แต่ยังมีเรื่องเฉพาะของ Firefly:
- adapt:     รายการ (transaction group) ไม่มีช่อง name -> ใส่ name จาก group_title หรือคำอธิบายของ split
             แกนกลางจึงแสดงชื่อในกล่องยืนยัน / รายการ action และใช้บอก id ที่ถูกเมื่อโมเดลหยิบ id ผิดได้
- present:   ผลดิบยาวมาก (รายการละ ~2,000 ตัวอักษร จำนวนเงิน "65.000000000000") ผลยาวเกินจะถูกตัด
             โมเดลจึงเห็นแค่ไม่กี่รายการ -> เหลือเฉพาะช่องที่ใช้ตอบผู้ใช้
- summarize: กล่องยืนยันของการบันทึก/แก้รายการ แสดงเป็นประโยค แทน JSON ของ transactions[]
             ชื่อบัญชีอ่านจาก Firefly ตาม id (Firefly ใช้ id ก่อนชื่อเสมอ) ไม่ใช่ชื่อที่โมเดลส่งมา
- prepare:   แก้รายการแยกจ่าย: เติมส่วนที่ไม่ได้แตะ (คงเดิม), group_title และบัญชีร่วมของส่วนใหม่
             จากรายการจริงใน Firefly (ไม่งั้น Firefly ลบส่วนที่ไม่ได้อ้างถึง ดูหัวข้อ "รายการแยกจ่าย")
- check:     ปฏิเสธสิ่งที่เติมให้ไม่ได้ (Retry = โมเดลแก้เองได้, ข้อความธรรมดา = ต้องบอกผู้ใช้)
"""
import re
from datetime import datetime

from app.core.thai import thai_date
from app.openapi.catalog import flatten_jsonapi
from app.subagent.base import Retry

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


def _split_with_journal(s: dict) -> dict:
    # โมเดลต้องเห็น transaction_journal_id เพื่อบอก Firefly ว่าแก้ส่วนไหน หรือคงส่วนเดิมไว้ตอนเพิ่มส่วนใหม่
    jid = s.get("transaction_journal_id")
    return {"transaction_journal_id": jid, **_split(s)} if jid not in (None, "") else _split(s)


def _group(g: dict) -> dict:
    splits = [s for s in g.get("transactions") or [] if isinstance(s, dict)]
    if len(splits) == 1:
        return {"id": g.get("id"), **_split_with_journal(splits[0])}
    out = {"id": g.get("id"), "group_title": g.get("group_title") or g.get("name"),
           "splits": [_split_with_journal(s) for s in splits]}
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


# ------------------------------------------------------------------ รายการแยกจ่าย (split)
#
# พฤติกรรมของ Firefly 6.7.21 (ตรวจกับ source และกับ Firefly จริงแล้ว) เมื่อแก้รายการที่มีหลายส่วน
# หรือส่ง transactions มากกว่าหนึ่งส่วน (GroupUpdateService::update + validation ของ UpdateRequest):
# - ส่วนที่มี transaction_journal_id = แก้ส่วนนั้น ส่งแค่ id = คงเดิม
# - ส่วนที่ไม่มี transaction_journal_id = สร้างส่วนใหม่
# - ส่วนเดิมที่ไม่ได้อ้างถึง = ถูกลบ
# - ต้องมี group_title (ไม่งั้นตอบ 422)
# - ทุกส่วนต้องมี type เดียวกัน: ส่วนใหม่ต้องใส่ type (ส่วนที่ส่งแค่ id ใช้ type เดิม)
# - บัญชีที่ทุกส่วนใช้ร่วมกัน (รายจ่าย = ต้นทาง, รายรับ = ปลายทาง, โอน = ทั้งสองฝั่ง) ต้องเหมือนกันทุกส่วน
#   ส่วนใหม่ที่ไม่ระบุบัญชีนี้: Firefly ตอบ 200 แต่ไม่สร้างส่วนใหม่ (หายเงียบ)
#   ส่วนใหม่ที่ใช้บัญชีอื่น: Firefly เปลี่ยนบัญชีของทุกส่วนตาม
# - รายรับ: ส่วนใหม่ต้องระบุต้นทาง (ไม่งั้นตอบ 422) รายจ่ายไม่ระบุปลายทาง Firefly ใส่เป็น Cash account
#
# ผู้ช่วยจึงให้โมเดลบอกแค่สิ่งที่ผู้ใช้สั่ง แล้วโค้ดเติมส่วนที่เหลือจากรายการจริงใน Firefly (prepare):
# ส่วนที่ไม่ได้อ้างถึง -> ส่งแค่ id (คงเดิม), group_title เดิม, type และบัญชีร่วมของส่วนใหม่
# ส่วนที่ระบบเติมให้ไม่ได้หรือไม่ควรเติมเอง -> ปฏิเสธ (check)

SHARED_SIDES = {"withdrawal": ("source",), "deposit": ("destination",), "transfer": ("source", "destination")}
# ฝั่งที่ส่วนใหม่ต้องระบุเอง (ไม่ใช้ร่วมกัน)
OWN_SIDE = {"withdrawal": "destination", "deposit": "source"}
SIDE_TH = {"source": "ต้นทาง", "destination": "ปลายทาง"}


class SplitGroup:
    """รายการใน Firefly ที่จะแก้: ชื่อ, ประเภท, ส่วนต่าง ๆ และบัญชีที่ทุกส่วนใช้ร่วมกัน"""

    def __init__(self, title: str, type_: str, journals: list[tuple[str, str]],
                 shared: dict[str, tuple[str, str]]):
        self.title, self.type, self.journals, self.shared = title, type_, journals, shared

    @property
    def ids(self) -> list[str]:
        return [j for j, _ in self.journals]

    def listing(self) -> str:
        return "; ".join(f"transaction_journal_id {j} = “{d}”" for j, d in self.journals)


async def read_group(ctx, group_id) -> SplitGroup | None:
    """อ่านรายการจาก Firefly หรือ None ถ้าอ่านไม่ได้ / ข้อมูลไม่ครบ"""
    status, data = await ctx.http("GET", f"/api/v1/transactions/{group_id}")
    if status >= 400 or not isinstance(data, dict):
        return None
    flat = flatten_jsonapi(data)
    item = flat.get("item") if isinstance(flat, dict) else None
    splits = item.get("transactions") if isinstance(item, dict) else None
    if not isinstance(splits, list) or not splits or not all(isinstance(s, dict) for s in splits):
        return None
    journals = [(str(s.get("transaction_journal_id")), str(s.get("description") or ""))
                for s in splits if s.get("transaction_journal_id") not in (None, "")]
    type_ = str(splits[0].get("type") or "").lower()
    if len(journals) != len(splits) or type_ not in SHARED_SIDES:
        return None
    shared = {}
    for side in SHARED_SIDES[type_]:
        acc_id, name = splits[0].get(f"{side}_id"), splits[0].get(f"{side}_name")
        if acc_id in (None, ""):
            return None
        shared[side] = (str(acc_id), str(name or ""))
    return SplitGroup(str(item.get("group_title") or "").strip(), type_, journals, shared)


def _journal_id(s: dict) -> str:
    v = s.get("transaction_journal_id")
    return str(v).strip() if v not in (None, "") else ""


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def plan_update(args: dict, g: SplitGroup) -> tuple[dict, str | None]:
    """(พารามิเตอร์ที่จะส่งให้ Firefly, เหตุผลที่ส่งไม่ได้) สำหรับ updateTransaction
    ไม่มีเหตุผล = ส่งได้ (ส่วนที่ไม่ได้อ้างถึงถูกเติมเป็น "คงเดิม" แล้ว) ใช้ทั้งใน prepare และ check
    ใส่พารามิเตอร์ที่เตรียมแล้วซ้ำ จะได้ค่าเดิม (prepare ซ้ำได้ และ check ใช้ตรวจว่าเตรียมครบแล้ว)"""
    splits = args.get("transactions")
    if not isinstance(splits, list) or not splits:
        return args, None                                # แก้แค่ชื่อรายการ ไม่แตะส่วนใด
    if not all(isinstance(s, dict) for s in splits):
        return args, Retry("transactions ต้องเป็นรายการของ object")
    if len(g.journals) == 1 and len(splits) == 1:
        return args, None                                # รายการส่วนเดียว: Firefly แก้ส่วนนั้นเสมอ

    how = (f" รายการนี้มี {len(g.journals)} ส่วน: {g.listing()} "
           "แก้ส่วนเดิม = ใส่ transaction_journal_id พร้อมช่องที่แก้ (ส่วนที่ไม่แก้ไม่ต้องส่ง ระบบคงไว้ให้) "
           "เพิ่มส่วนใหม่ = ไม่ใส่ transaction_journal_id แต่ต้องมี description และ amount"
           + (f" และบัญชี{SIDE_TH[OWN_SIDE[g.type]]} ({OWN_SIDE[g.type]}_name หรือ {OWN_SIDE[g.type]}_id)"
              if g.type in OWN_SIDE else ""))
    out, given = [], set()
    for s in splits:
        type_ = s.get("type")
        if not _blank(type_) and str(type_).lower() != g.type:
            return args, (f"รายการแยกจ่ายทุกส่วนต้องเป็นประเภทเดียวกัน (รายการนี้เป็น {TYPE_TH.get(g.type, g.type)}) "
                          "การเปลี่ยนประเภทของรายการแยกจ่ายต้องทำในหน้าเว็บ Firefly")
        for side in SHARED_SIDES[g.type]:
            cur_id, cur_name = g.shared[side]
            acc_id, name = s.get(f"{side}_id"), s.get(f"{side}_name")
            if (not _blank(acc_id) and str(acc_id).strip() != cur_id) or \
                    (_blank(acc_id) and not _blank(name) and not _same_name(str(name), cur_name)):
                return args, (f"บัญชี{SIDE_TH[side]}ของรายการแยกจ่ายใช้ร่วมกันทุกส่วน (ตอนนี้คือ “{cur_name}”) "
                              "ถ้าเปลี่ยน Firefly จะเปลี่ยนทุกส่วนพร้อมกัน จึงต้องทำในหน้าเว็บ Firefly")
        jid = _journal_id(s)
        if jid:
            if jid not in g.ids:
                return args, Retry(f"transaction_journal_id {jid} ไม่ใช่ส่วนของรายการนี้" + how)
            if jid in given:
                return args, Retry(f"ส่ง transaction_journal_id {jid} ซ้ำ" + how)
            given.add(jid)
            out.append(s)
            continue
        own = OWN_SIDE.get(g.type)
        missing = [f for f in ("description", "amount") if _blank(s.get(f))]
        if own and _blank(s.get(f"{own}_id")) and _blank(s.get(f"{own}_name")):
            missing.append(f"{own}_name หรือ {own}_id")
        if missing:
            return args, Retry(
                f"ส่วนที่ไม่มี transaction_journal_id คือการเพิ่มส่วนใหม่ แต่ยังขาด {', '.join(missing)} "
                "ถ้าตั้งใจแก้ส่วนเดิมให้ใส่ transaction_journal_id ของส่วนนั้น "
                "ถ้าตั้งใจเพิ่มส่วนใหม่และผู้ใช้ยังไม่ได้บอกข้อมูลที่ขาด ให้ถามผู้ใช้" + how)
        new = {**s, "type": g.type}
        for side in SHARED_SIDES[g.type]:                # บัญชีร่วม: ใช้ id ของรายการเดิม
            new[f"{side}_id"] = g.shared[side][0]
            new.pop(f"{side}_name", None)
        out.append(new)
    out += [{"transaction_journal_id": j} for j in g.ids if j not in given]   # ส่วนที่ไม่ได้แตะ = คงเดิม

    prepared = {**args, "transactions": out}
    if len(out) > 1:
        title = str(args.get("group_title") or "").strip() or g.title
        if not title:
            return args, ("รายการที่มีหลายส่วนต้องมีชื่อรายการ (group_title) และรายการนี้ยังไม่มีชื่อ "
                          "ให้ถามผู้ใช้ว่าจะตั้งชื่อรายการว่าอะไร แล้วส่ง group_title มาด้วย")
        prepared["group_title"] = title
    return prepared, None


async def prepare(action: str, args: dict, ctx) -> dict | None:
    """เติมพารามิเตอร์ของ updateTransaction จากรายการจริงใน Firefly (ดูหัวข้อด้านบน)
    อ่านรายการไม่ได้ / ส่งไม่ได้ = ไม่เปลี่ยน (check จะปฏิเสธพร้อมเหตุผล)"""
    if action != "updateTransaction" or not isinstance(args.get("transactions"), list):
        return None
    g = await read_group(ctx, args.get("id"))
    if g is None:
        return None
    prepared, reason = plan_update(args, g)
    return None if reason else prepared


# ------------------------------------------------------------------ summarize (กล่องยืนยัน)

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

    # แก้รายการ: บอกว่าแต่ละส่วนแก้เป็นอะไร คงเดิม หรือเพิ่มใหม่ (ชื่อส่วนอ่านจาก Firefly)
    g = None
    if len(splits) > 1 or any(_journal_id(s) for s in splits) or args.get("group_title"):
        try:
            g = await read_group(ctx, args.get("id"))
        except Exception:
            g = None
    names = dict(g.journals) if g else {}
    split_mode = len(splits) > 1 or (g is not None and len(g.journals) > 1)
    parts = []
    for s in splits:
        jid = _journal_id(s)
        if not jid:
            text = await _split_text(s, ctx)
            parts.append(f"เพิ่มส่วนใหม่: {text}" if split_mode else f"แก้เป็น {text}")
            continue
        label = f"“{names[jid]}”" if names.get(jid) else f"ส่วน id {jid}"
        change = {k: v for k, v in s.items() if k != "transaction_journal_id"}
        if not change:
            parts.append(f"{label} คงเดิม")
            continue
        parts.append(f"{label}: แก้เป็น {await _split_text(change, ctx)}")
    text = "; ".join(parts)
    title = str(args.get("group_title") or "").strip()
    if title and not (g and _same_name(title, g.title)):    # ส่งชื่อเดิมกลับมา (Firefly บังคับ) = ไม่ต้องแสดง
        text = f"ชื่อรายการเป็น “{title}”; {text}"
    return text


# ------------------------------------------------------------------ check (ก่อนสร้างกล่องยืนยัน)

async def check(action: str, args: dict, ctx) -> str | None:
    """ตรวจ updateTransaction ด้วยรายการจริงใน Firefly หลัง prepare เติมพารามิเตอร์แล้ว
    ส่งได้ก็ต่อเมื่อพารามิเตอร์ครบตาม plan_update (ไม่มีส่วนใดถูกลบ หรือหายเงียบ)
    อ่านรายการไม่ได้ / hook พัง = ไม่ให้ทำ (แกนกลางปล่อยผ่านถ้า check พัง จึงจับ error เอง)"""
    if action != "updateTransaction" or not isinstance(args.get("transactions"), list) \
            or not args["transactions"]:
        return None
    try:
        g = await read_group(ctx, args.get("id"))
        if g is None:
            return ("อ่านรายการนี้จาก Firefly ไม่ได้ จึงตรวจไม่ได้ว่าจะแก้ส่วนไหน "
                    "ให้บอกผู้ใช้ว่ายังแก้รายการนี้ไม่ได้ในตอนนี้")
        prepared, reason = plan_update(args, g)
        if reason:
            return reason
        if prepared != args:      # prepare ไม่ได้เติมให้ครบ: ส่งไปแล้วส่วนเดิมอาจหาย
            return "ระบบเตรียมข้อมูลไม่ครบ ยังส่งไม่ได้ ให้บอกผู้ใช้ว่ายังแก้รายการนี้ไม่ได้ในตอนนี้"
        return None
    except Exception:
        return "ตรวจรายการกับ Firefly ไม่สำเร็จ ให้บอกผู้ใช้ว่ายังแก้รายการนี้ไม่ได้ในตอนนี้"

"""พาผู้ใช้ไปดูบนหน้าจอ Firefly III (hook ui ของ SubAgent)

Firefly เป็นเว็บแบบ server-render (ไม่ใช่ SPA) การเปลี่ยนหน้าจึงต้องโหลดหน้าใหม่: navigate(..., reload=True)
widget จะรอให้งานเสร็จ เก็บแชตไว้ แล้วค่อยเปิดหน้านั้น (ขั้นที่ตามหลังทำต่อบนหน้าใหม่)
จึงใช้ navigate เฉพาะหลังทำรายการเสร็จ (done) ตอนอ่านข้อมูลไม่ย้ายหน้า

selector (ไม่ต้องแก้โค้ด Firefly):
- แถวรายการในตารางธุรกรรม  tr[data-id="<group id>"][data-count]   resources/views/components/lists/groups-large.blade.php
- แถวบัญชีในหน้ารายการบัญชี  tr[data-id="<account id>"]:not([data-count]):not([data-date])
                                                                     resources/views/accounts/index.blade.php
"""
from app.subagent.base import highlight, navigate


def tx_row(group_id) -> str:
    return f'tr[data-id="{group_id}"][data-count]'


def account_row(account_id) -> str:
    return f'tr[data-id="{account_id}"]:not([data-count]):not([data-date])'


def _id(result) -> str | None:
    item = result.get("item") if isinstance(result, dict) else None
    return str(item["id"]) if isinstance(item, dict) and item.get("id") not in (None, "") else None


# หลังสร้าง/แก้เสร็จ เปิดหน้าของสิ่งนั้น
_SHOW = {
    "storeTransaction": "/transactions/show/{}", "updateTransaction": "/transactions/show/{}",
    "storeAccount": "/accounts/show/{}", "updateAccount": "/accounts/show/{}",
    "storeCategory": "/categories/show/{}", "updateCategory": "/categories/show/{}",
    "storeBudget": "/budgets/show/{}", "updateBudget": "/budgets/show/{}",
    "storeTag": "/tags/show/{}", "updateTag": "/tags/show/{}",
    "storeBill": "/bills/show/{}", "updateBill": "/bills/show/{}",
    "storePiggyBank": "/piggy-banks/show/{}", "updatePiggyBank": "/piggy-banks/show/{}",
}

_PENDING_TX = {"updateTransaction": "จะแก้ไขรายการนี้", "deleteTransaction": "จะลบรายการนี้"}
_PENDING_ACCOUNT = {"updateAccount": "จะแก้ไขบัญชีนี้", "deleteAccount": "จะลบบัญชีนี้"}


def ui(action: str, args: dict, result, phase: str) -> list[dict]:
    if phase == "read":
        # ไม่ย้ายหน้าระหว่างที่ AI อ่าน (ต้องโหลดหน้าใหม่) ชี้แถวเฉพาะเมื่ออยู่บนหน้าจออยู่แล้ว
        if action == "getTransaction" and args.get("id"):
            return [highlight(tx_row(args["id"]), "รายการที่กำลังดู", wait=800)]
        if action == "getAccount" and args.get("id"):
            return [highlight(account_row(args["id"]), "บัญชีที่กำลังดู", wait=800)]
        return []

    if phase == "pending":
        if action in _PENDING_TX and args.get("id"):
            return [highlight(tx_row(args["id"]), _PENDING_TX[action], wait=1500)]
        if action in _PENDING_ACCOUNT and args.get("id"):
            return [highlight(account_row(args["id"]), _PENDING_ACCOUNT[action], wait=1500)]
        return []

    if phase == "done" and action in _SHOW:
        new_id = _id(result) or (str(args["id"]) if args.get("id") else None)
        return [navigate(_SHOW[action].format(new_id), reload=True)] if new_id else []
    return []

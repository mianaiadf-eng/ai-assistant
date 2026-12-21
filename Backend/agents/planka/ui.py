"""พาผู้ใช้ไปดูบนหน้าจอ Planka: action ไหน -> เปิดหน้าไหน ไฮไลต์อะไร (ดู "ขั้นตอนบนหน้าจอ" ใน app/subagent/base.py)

selector ใช้ data-rbd-draggable-id ที่ react-beautiful-dnd ใส่ให้การ์ดและลิสต์ของ Planka
("card:<id>" / "list:<id>") จึงไม่ต้องแก้โค้ด Planka และไม่ขึ้นกับชื่อ class ที่เปลี่ยนทุก build
หน้า Planka: /projects/:id  /boards/:id  /cards/:id (เปิดบอร์ดพร้อมหน้าต่างการ์ด)

ข้อมูลบนบอร์ดอัปเดตเองผ่าน socket ของ Planka เมื่อทำรายการเสร็จจึงไม่ต้องรีเฟรชหน้า
"""
from app.subagent.base import highlight, navigate


def card(card_id) -> str:
    return f'[data-rbd-draggable-id="card:{card_id}"]'


def lst(list_id) -> str:
    return f'[data-rbd-draggable-id="list:{list_id}"]'


def _item(result) -> dict:
    item = result.get("item") if isinstance(result, dict) else None
    return item if isinstance(item, dict) else {}


def _board(board_id) -> list[dict]:
    return [navigate(f"/boards/{board_id}")] if board_id else []


# ตอนรอยืนยัน: ไฮไลต์สิ่งที่จะถูกแก้/ลบ ถ้ามีอยู่บนหน้าจอ (ไม่เปลี่ยนหน้า ผู้ใช้กำลังอ่านกล่องยืนยัน)
_PENDING_CARD = {
    "updateCard": "จะแก้ไขการ์ดนี้", "deleteCard": "จะลบการ์ดนี้", "duplicateCard": "จะทำสำเนาการ์ดนี้",
    "createComment": "จะเพิ่มความคิดเห็นในการ์ดนี้", "createCardLabel": "จะติดป้ายกำกับให้การ์ดนี้",
    "deleteCardLabel": "จะเอาป้ายกำกับออกจากการ์ดนี้", "createTaskList": "จะเพิ่มรายการงานย่อยในการ์ดนี้",
    "createCardMembership": "จะเพิ่มสมาชิกในการ์ดนี้", "deleteCardMembership": "จะเอาสมาชิกออกจากการ์ดนี้",
}
_PENDING_LIST = {
    "createCard": "การ์ดใหม่จะอยู่ในลิสต์นี้", "updateList": "จะแก้ไขลิสต์นี้", "deleteList": "จะลบลิสต์นี้",
    "clearList": "จะล้างการ์ดทั้งหมดในลิสต์นี้", "sortList": "จะเรียงการ์ดในลิสต์นี้",
    "moveListCards": "จะย้ายการ์ดทั้งหมดออกจากลิสต์นี้",
}
# หลังทำเสร็จ: เปิดหน้าการ์ดให้เห็นสิ่งที่เพิ่มเข้าไปข้างใน
_DONE_IN_CARD = ("createComment", "createCardLabel", "deleteCardLabel", "createTaskList",
                 "createCardMembership", "deleteCardMembership")


def ui(action: str, args: dict, result, phase: str) -> list[dict]:
    item = _item(result)

    if phase == "read":
        # เดินตามที่ AI กำลังอ่าน ผู้ใช้จึงเห็นว่า AI ไปดูตรงไหนอยู่
        if action == "getProject":
            return [navigate(f"/projects/{args['id']}")]
        if action == "getBoard":
            return [navigate(f"/boards/{args['id']}")]
        if action == "getList":
            return _board(item.get("boardId")) + [highlight(lst(args["id"]), "ลิสต์ที่กำลังดู")]
        if action == "getCard":
            return _board(item.get("boardId")) + [highlight(card(args["id"]), "การ์ดที่กำลังดู")]
        return []

    if phase == "pending":
        if action in _PENDING_CARD:
            cid = args.get("id") or args.get("cardId")
            return [highlight(card(cid), _PENDING_CARD[action], wait=1500)] if cid else []
        if action in _PENDING_LIST:
            lid = args.get("id") or args.get("listId")
            return [highlight(lst(lid), _PENDING_LIST[action], wait=1500)] if lid else []
        if action in ("createList", "createLabel", "updateBoard"):
            return _board(args.get("boardId") or args.get("id"))
        return []

    if phase == "done":
        if action in ("createCard", "duplicateCard"):
            return _board(item.get("boardId")) + [highlight(card(item.get("id")), "การ์ดใหม่อยู่ตรงนี้")]
        if action == "updateCard":
            return _board(item.get("boardId")) + [highlight(card(args["id"]), "การ์ดที่แก้ไขแล้ว")]
        if action == "createList":
            return _board(item.get("boardId")) + [highlight(lst(item.get("id")), "ลิสต์ใหม่อยู่ตรงนี้")]
        if action in ("updateList", "sortList"):
            return [highlight(lst(args["id"]), "ลิสต์ที่แก้ไขแล้ว")]
        if action == "moveListCards" and args.get("listId"):
            return [highlight(lst(args["listId"]), "การ์ดย้ายมาอยู่ลิสต์นี้แล้ว")]
        if action in _DONE_IN_CARD and args.get("cardId"):
            return [navigate(f"/cards/{args['cardId']}")]
        if action == "createBoard" and item.get("id"):
            return [navigate(f"/boards/{item['id']}")]
        if action == "updateBoard":
            return [navigate(f"/boards/{args['id']}")]
        if action == "createProject" and item.get("id"):
            return [navigate(f"/projects/{item['id']}")]
        if action == "updateProject":
            return [navigate(f"/projects/{args['id']}")]
        return []

    return []

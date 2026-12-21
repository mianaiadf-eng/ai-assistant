"""เทสต์ WebSocket hub: ผู้ใช้กดยกเลิกคำสั่งที่กำลังทำ (ข้อความ "stop")"""
import asyncio

from app.core import orchestrator
from app.hub.ws import Connection
from app.schemas import ChatResponse, ConfirmResponse
from app.services import pending
from app.services.turns import owner_of


class FakeWS:
    def __init__(self):
        self.sent: list[dict] = []

    async def send_json(self, event: dict) -> None:
        self.sent.append(event)


def connect() -> tuple[Connection, FakeWS]:
    ws = FakeWS()
    conn = Connection(ws, "t1")
    conn.user_token, conn.owner = "tok", owner_of("t1", "tok")
    return conn, ws


def test_stop_cancels_chat_and_next_message_is_accepted(monkeypatch):
    async def main():
        stopped = []

        async def chat(tenant, token, message, session_id):
            if message == "ช้า":
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    stopped.append(message)
                    raise
            return ChatResponse(session_id="s", reply=message)
        monkeypatch.setattr(orchestrator, "chat", chat)

        conn, ws = connect()
        await conn.handle({"type": "chat", "req_id": "r1", "message": "ช้า"})
        await asyncio.sleep(0)
        await conn.handle({"type": "stop", "target": "r1"})
        await conn.handle({"type": "chat", "req_id": "r2", "message": "ใหม่"})   # ส่งต่อได้ทันที ไม่ติด 409
        await conn.job
        assert stopped == ["ช้า"]
        assert [(e["type"], e.get("req_id")) for e in ws.sent] == [("stopped", None), ("reply", "r2")]
        assert ws.sent[0]["stopped"] is True
    asyncio.run(main())


def test_late_stop_does_not_cancel_the_next_chat(monkeypatch):
    async def main():
        async def chat(tenant, token, message, session_id):
            await asyncio.sleep(0.01)
            return ChatResponse(session_id="s", reply=message)
        monkeypatch.setattr(orchestrator, "chat", chat)

        conn, ws = connect()
        await conn.handle({"type": "chat", "req_id": "r2", "message": "ใหม่"})
        await conn.handle({"type": "stop", "target": "r1"})      # r1 จบไปแล้ว
        await conn.handle({"type": "stop"})                      # ไม่บอกว่าหยุดงานไหน
        await conn.job
        assert [e.get("stopped") for e in ws.sent[:2]] == [False, False]
        assert ws.sent[-1]["type"] == "reply"
    asyncio.run(main())


def test_confirmed_action_cannot_be_stopped(monkeypatch):
    """ยืนยันแล้ว = อาจส่งคำสั่งแก้ข้อมูลไปแล้ว ต้องทำให้จบและรายงานผลจริง"""
    async def main():
        async def confirm(rec, tenant, token):
            await asyncio.sleep(0.01)
            return ConfirmResponse(message="เรียบร้อย")
        monkeypatch.setattr(orchestrator, "confirm", confirm)

        conn, ws = connect()
        rec = pending.create("demo", "deleteCard", {}, "ลบ", "destructive", "t1", conn.owner)
        await conn.handle({"type": "confirm", "req_id": "r1", "action_id": rec.id})
        await conn.handle({"type": "stop", "target": "r1"})
        await conn.job
        assert ws.sent[0]["stopped"] is False
        assert ws.sent[-1]["type"] == "confirmed"
    asyncio.run(main())

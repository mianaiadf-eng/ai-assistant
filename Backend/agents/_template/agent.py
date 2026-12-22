"""sub agent ของ <ชื่อระบบ> — ต้นแบบ: คัดลอกโฟลเดอร์ _template เป็น agents/<ชื่อ>/ แล้วแก้ทุกจุดที่มี <...>
เอกสารของระบบนี้ (หน้าจอ, selector, วิธีรัน, ข้อมูลทดสอบ): agents/<ชื่อ>/README.md

base_url เปลี่ยนได้ใน .env: AGENT_<ชื่อตัวพิมพ์ใหญ่>_BASE_URL=https://...
"""
from app.subagent.base import OpenAPI, SubAgent

AGENT = SubAgent(
    name="<ชื่อ>",                       # ต้องตรงกับชื่อโฟลเดอร์ (ตัวพิมพ์เล็ก a-z 0-9 _)
    title="<ชื่อที่แสดง>",
    description="<ระบบนี้ทำอะไร มีข้อมูลอะไร (agent หลักใช้เลือกระบบ)>",
    keywords=["<คำที่ผู้ใช้พิมพ์แล้วรู้ทันทีว่าเป็นระบบนี้>"],
    base_url="http://localhost:<port ของ embed>",
    auth={"type": "bearer"},
    # วิธีที่ widget ในหน้าเว็บระบบนี้อ่าน session ของผู้ใช้ (ดูรูปแบบใน app/security.py)
    # ไม่ฝัง widget ในระบบนี้ = ลบ widget ออก
    widget={"token": {"from": "cookie", "name": "<ชื่อ cookie ที่เก็บ token>"}},
    examples=["<ตัวอย่างคำสั่งที่ทดสอบกับระบบจริงแล้ว>"],
    openapi=OpenAPI(
        spec="openapi.json",
        search_threshold=40,
        policy={
            "blocked_tags": [],       # หมวดที่ AI ห้ามแตะ: ผู้ใช้/สิทธิ์, ตั้งค่าระบบ, webhook ...
            "readonly_tags": [],      # หมวดที่อ่านได้อย่างเดียว
            "synonyms": {},           # คำไทย -> คำในเอกสาร API
            "labels": {},             # operationId -> ชื่อไทยที่แสดงในแชต
        },
    ),
)

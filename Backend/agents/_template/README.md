# sub agent: <ชื่อระบบ>

ผู้ช่วยของ <ชื่อระบบ + ลิงก์ repo ต้นทาง> เอกสารเฉพาะของระบบนี้ทั้งหมดอยู่ในโฟลเดอร์นี้
แกนกลาง (`Backend/app/`) ไม่มีความรู้เรื่องระบบนี้

| ไฟล์ | หน้าที่ |
|---|---|
| `agent.py` | `SubAgent(...)`: policy, ชื่อไทย, ศัพท์ไทย, `widget` และตัวอย่างคำสั่ง |
| `openapi.json` | เอกสาร API (ดูหัวข้อ "สร้าง spec ใหม่") |
| `skill.md` | ความรู้ที่ส่งให้โมเดล |
| `rules.py` | hook `adapt` / `present` / `check` / `summarize` (ถ้ามี) |
| `usecases.yaml` | ขั้นตอนพาผู้ใช้ไปดูบนหน้าจอ (ถ้ามี ต้นแบบในโฟลเดอร์นี้ คู่มือ `docs/usecases.md`) |
| `seed.py` | สร้างข้อมูลทดสอบ |
| `embed/` | ระบบเวอร์ชันที่ทดสอบแล้ว + nginx กลางที่แทรก widget โดยไม่แก้โค้ดของระบบ |
| `tests/` | เทสต์เฉพาะระบบ |

---

## ขอบเขตงาน (policy ใน `agent.py`)
<ทำอะไรได้ อ่านอย่างเดียว ปิดอะไร และเพราะอะไร>

## หน้าจอ (UI)
<SPA หรือ server-render, path ของหน้า, selector ที่ตรวจกับ source แล้ว (ระบุไฟล์และเวอร์ชัน), action → สิ่งที่ผู้ใช้เห็น>

---

## ติดตั้งและรัน (`embed/`)
```
cd Backend/agents/<ชื่อ>/embed
copy .env.example .env        # แล้วตั้งค่า
docker compose up -d          # <ชื่อระบบ> ที่ http://localhost:<port>
```
- `proxy` ใช้ nginx กลาง `Backend/embed/inject.conf.template` (ดู `Backend/embed/README.md`)
- <ข้อมูลทดสอบ: สมัคร/ล็อกอินอย่างไร รัน seed.py อย่างไร>
- อย่าหยุด container โดยไม่ถามผู้ใช้ และ `docker compose down -v` ลบข้อมูลทั้งหมด

### client ใน `Backend/tenants.json`
```json
"<ชื่อ>-web": {
  "title": "<ชื่อระบบ>",
  "public_key": "<ASSISTANT_KEY เดียวกับใน embed/.env>",
  "allowed_origins": ["http://localhost:<port>"],
  "host_agent": "<ชื่อ>",
  "agents": ["<ชื่อ>"]
}
```
วิธีที่ widget อ่าน session ของผู้ใช้อยู่ใน `widget=` ของ `agent.py` ไม่ต้องใส่ใน `tenants.json`

## ตัวอย่างคำสั่ง (ทดสอบกับระบบจริงแล้ว)
- <...>

## สร้าง spec ใหม่เมื่อระบบเปลี่ยนเวอร์ชัน
<ที่มาของ spec และคำสั่ง>

## ข้อเท็จจริงของระบบที่ spec ไม่ได้บอก
- <...>

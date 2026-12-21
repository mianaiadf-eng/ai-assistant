# sub agent: Planka

ผู้ช่วยของ [Planka](https://github.com/plankanban/planka) (บอร์ดคัมบัง) เอกสารเฉพาะของ Planka ทั้งหมดอยู่ในโฟลเดอร์นี้
ส่วนแกนกลาง (`Backend/app/`) ไม่มีความรู้เรื่อง Planka เลย

| ไฟล์ | หน้าที่ |
|---|---|
| `agent.py` | `SubAgent(...)` ค่าตั้ง ล็อกอิน policy ของ OpenAPI ศัพท์ไทย และตัวอย่างคำสั่ง |
| `openapi.json` | เอกสาร API ของ Planka (สร้างจาก source ดูหัวข้อ "สร้าง spec ใหม่") |
| `skill.md` | ความรู้ที่ส่งให้โมเดล: โครงสร้างข้อมูล และควรเริ่มอ่านจาก action ไหน |
| `ui.py` | แผนที่ action → หน้าจอ (พาผู้ใช้ไปดูบนหน้าจอ) |
| `seed.py` | สร้างข้อมูลทดสอบ (โปรเจกต์ "มหาวิทยาลัยทดสอบ" + บอร์ดตารางสอบ) |
| `tests/` | เทสต์เฉพาะของ Planka (รันพร้อมเทสต์แกนกลางด้วย `pytest`) |
| `embed/` | วิธีฝัง widget ด้วย nginx แบบเก่า (ดูหัวข้อ "ฝัง widget") |

---

## หน้าจอ (UI)

### หน้าของ Planka
| path | หน้า |
|---|---|
| `/projects/:id` | โปรเจกต์ (รายการบอร์ด) |
| `/boards/:id` | บอร์ด (ลิสต์ + การ์ด) |
| `/cards/:id` | บอร์ดของการ์ดนั้น พร้อมเปิดหน้าต่างการ์ด |

Planka เป็น SPA ใช้ `history` v5 กับ react-router จึงเปลี่ยนหน้าด้วย `pushState` + `popstate` ได้โดยไม่โหลดหน้าใหม่
(ตรวจกับ `planka/client/src/history.js` และ `node_modules/history`)

### selector
| สิ่งที่ไฮไลต์ | selector | ที่มา |
|---|---|---|
| การ์ด | `[data-rbd-draggable-id="card:<id>"]` | `client/src/components/cards/DraggableCard/DraggableCard.jsx` |
| ลิสต์ | `[data-rbd-draggable-id="list:<id>"]` | `client/src/components/lists/List/List.jsx` |

react-beautiful-dnd ใส่ attribute นี้ให้เอง จึงไม่ต้องแก้โค้ด Planka
อย่าใช้ชื่อ class เพราะ Planka ใช้ CSS modules ทำให้ชื่อเปลี่ยนทุก build
ถ้าอัปเกรด Planka แล้วไฮไลต์ไม่ขึ้น ให้ตรวจ `draggableId` ในสองไฟล์ข้างบนก่อน

### action → สิ่งที่ผู้ใช้เห็น (`ui.py`)
| phase | action | บนหน้าจอ |
|---|---|---|
| read | `getProject` / `getBoard` | เปิดหน้าโปรเจกต์ / บอร์ดที่ AI กำลังอ่าน |
| read | `getList` / `getCard` | เปิดบอร์ด แล้วไฮไลต์ลิสต์/การ์ดที่ AI อ่าน (ใช้ `boardId` จากผลลัพธ์) |
| pending | งานกับการ์ด: `updateCard` `deleteCard` `duplicateCard` `createComment` `createCardLabel` `deleteCardLabel` `createTaskList` `createCardMembership` `deleteCardMembership` | ไฮไลต์การ์ดเป้าหมาย พร้อมคำอธิบาย เช่น "จะลบการ์ดนี้" (งานลบได้กรอบแดง) ไม่เปลี่ยนหน้า |
| pending | งานกับลิสต์: `createCard` `updateList` `deleteList` `clearList` `sortList` `moveListCards` | ไฮไลต์ลิสต์เป้าหมาย |
| pending | `createList` `createLabel` `updateBoard` | เปิดบอร์ดนั้น |
| done | `createCard` `duplicateCard` | เปิดบอร์ด แล้วเคอร์เซอร์ชี้การ์ดใหม่ |
| done | `updateCard` | เปิดบอร์ด แล้วไฮไลต์การ์ดที่แก้ |
| done | `createList` / `updateList` `sortList` / `moveListCards` | ไฮไลต์ลิสต์ใหม่ / ที่แก้ / ลิสต์ปลายทาง |
| done | งานภายในการ์ด (ความคิดเห็น ป้าย สมาชิก รายการงานย่อย) | เปิดหน้าต่างการ์ด `/cards/:id` |
| done | `createBoard` `updateBoard` / `createProject` `updateProject` | เปิดหน้าบอร์ด / โปรเจกต์ |

- **หลังทำรายการไม่ต้องรีเฟรช:** Planka ส่ง `cardCreate`, `listCreate` และอื่น ๆ ทาง socket ไปที่ห้อง `board:<id>` บอร์ดจึงอัปเดตเอง
  (`server/api/helpers/cards/create-one.js`)
- **ยังไม่รองรับ:** `createTask` / `updateTask` เพราะผลลัพธ์มีแค่ `taskListId` ไม่รู้ว่าอยู่การ์ดไหน และงานลบหลังทำเสร็จก็ไม่มีอะไรให้ชี้แล้ว
- ถ้า Planka ติดตั้งใต้ path ย่อย (`BASE_PATH`) ต้องเติม path นั้นหน้า `navigate(...)` ใน `ui.py`

---

## ติดตั้งและตั้งค่า

### `.env` ของ backend
```
AGENT_PLANKA_BASE_URL=http://localhost:1337    # ที่อยู่ API ของ Planka (ค่าเริ่มต้นใน agent.py)
```

### client ใน `Backend/tenants.json`
```json
"planka-api": {
  "title": "Planka",
  "public_key": "pk_ค่าสุ่ม",
  "allowed_origins": ["http://localhost:3000"],
  "widget": {"token": {"from": "cookie", "name": "accessToken"}},
  "host_agent": "planka",
  "agents": ["planka"]
}
```
- Planka เก็บ token ไว้ใน cookie `accessToken` แบบ httpOnly ฝั่งเซิร์ฟเวอร์จึงเรียก API แทนไม่ได้ ต้องให้หน้าเว็บเป็นคนเรียก (`host_agent`)
- `agents: ["planka"]` ทำให้ผู้ใช้เห็นแค่ Planka ถ้าจะให้สั่งงานระบบอื่นจากหน้า Planka ได้ ให้เพิ่มชื่อระบบนั้นเข้าไป

### ฝัง widget
ตอนนี้ใช้วิธีเพิ่มหนึ่งบรรทัดใน `planka/client/index.html`:
```html
<script src="http://localhost:8000/widget.js" data-tenant="planka-api" data-key="pk_..." defer></script>
```
ส่วน `embed/` เป็นวิธีเก่าที่ใช้ nginx แทรกสคริปต์โดยไม่แก้ไฟล์ของ Planka
แต่ `embed/assistant/widget.js` เป็น widget รุ่นแรก (HTTP ล้วน ยังไม่มี WebSocket, auth กลาง และการพาไปดูบนหน้าจอ)
ถ้าจะใช้ nginx ต่อ ให้เปลี่ยนให้แทรก `widget.js` ของ backend แทน

---

## สภาพแวดล้อมทดสอบในเครื่อง

Planka อยู่ที่ `C:\aucc2027\planka` บัญชี `demo` / `demo`
- **รันแบบ dev:** `docker compose -f docker-compose-dev.yml up -d` API อยู่ที่ :1337 หน้าเว็บที่ :3000 (ส่งต่อ `/api` ให้)
  - แบบ production ใช้ port 3000 เหมือนกัน เปิดได้ทีละแบบ
  - อย่าหยุด container ของผู้ใช้โดยไม่ถาม และ `down -v` ลบข้อมูลทั้งหมด ต้องถามก่อน
- **สร้างข้อมูลทดสอบ** (จากโฟลเดอร์ `Backend`): `.venv\Scripts\python agents\planka\seed.py http://localhost:1337`
- **สร้าง spec ใหม่เมื่อ Planka เปลี่ยนเวอร์ชัน:**
  `MSYS_NO_PATHCONV=1 docker exec -w /app planka-planka-server-1 node -e "const c=require('./config/swagger');process.stdout.write(JSON.stringify(require('swagger-jsdoc')(c)))" > agents/planka/openapi.json`

### ตัวอย่างคำสั่ง (อยู่ใน `examples` ของ `agent.py` ด้วย)
- ในบอร์ดตารางสอบมีการ์ดอะไรบ้าง
- สร้างการ์ดชื่อ อ่านบทที่ 5 ในลิสต์ งานที่ต้องทำ กำหนดส่งพรุ่งนี้ 18:00
- ลบการ์ด อ่านบทที่ 5

### ข้อเท็จจริงที่ spec ของ Planka ไม่ได้บอก (แก้ใน `agent.py` แล้ว)
- การสร้างหลายอย่างบังคับต้องมี `position` (`policy.defaults`)
- `createBoard` ประกาศว่ารับแค่ multipart แต่รับ JSON ก็ได้
- ล็อกอินครั้งแรกต้องยอมรับข้อตกลง (terms) ในหน้าเว็บก่อน
- `clearList` ไม่ใช่ DELETE แต่ย้อนกลับไม่ได้ จึงตั้งเป็น `destructive`

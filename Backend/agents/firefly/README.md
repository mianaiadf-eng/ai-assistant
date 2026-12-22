# sub agent: Firefly III

ผู้ช่วยของ [Firefly III](https://github.com/firefly-iii/firefly-iii) (จัดการเงินส่วนตัว) เอกสารเฉพาะของ Firefly ทั้งหมดอยู่ในโฟลเดอร์นี้
แกนกลาง (`Backend/app/`) ไม่มีความรู้เรื่อง Firefly เลย ทั้งหมดเป็นของทั่วไปที่ระบบอื่นใช้ได้ด้วย
(เช่น การแปลง JSON:API และ hook `adapt` / `summarize`)

| ไฟล์ | หน้าที่ |
|---|---|
| `agent.py` | `SubAgent(...)`: สิทธิ์ของ action (policy), ชื่อไทย, ศัพท์ไทย→อังกฤษ, `widget` (อ่าน session จากหน้าเว็บ) และตัวอย่างคำสั่ง |
| `openapi.json` | เอกสาร API ของ Firefly (แปลงจาก YAML ของ `firefly-iii/api-docs` ดูหัวข้อ "สร้าง spec ใหม่") |
| `skill.md` | ความรู้ที่ส่งให้โมเดล: ประเภทบัญชีและรายการ อ่านอะไรจากไหน วิธีบันทึก/แก้/ลบ |
| `rules.py` | กฎที่ทำด้วยโค้ด: `adapt` ตั้งชื่อรายการ, `present` ย่อผล, `summarize` เขียนกล่องยืนยันเป็นประโยค |
| `usecases.yaml` | use case document: action → หน้าจอ (ไฮไลต์แถว และเปิดหน้าของรายการที่เพิ่งสร้าง รูปแบบใน `docs/usecases.md`) |
| `seed.py` | สร้างข้อมูลทดสอบ (บัญชีไทย เงินบาท หมวด งบ และรายการเดือนนี้) |
| `embed/` | Firefly 6.7.21 + Postgres + nginx กลาง (`Backend/embed/`) ที่แทรก widget ให้ โดยไม่แก้โค้ด Firefly |
| `tests/` | เทสต์เฉพาะของ Firefly (รันพร้อมเทสต์แกนกลางด้วย `pytest`) |

---

## ขอบเขตงาน (policy ใน `agent.py`)

| ทำได้ | หมวด |
|---|---|
| อ่าน + สร้าง/แก้ (ต้องกดยืนยัน) + ลบ (กล่องยืนยันสีแดง) | รายการ (transactions), บัญชี, หมวดหมู่, งบประมาณ + วงเงิน, แท็ก, บิล, กระปุกออมเงิน |
| อ่านอย่างเดียว (`readonly_tags`) | กฎอัตโนมัติ, รายการประจำ, สกุลเงิน, กลุ่ม, งบที่มีให้ใช้ |
| อ่านอย่างเดียว | ค้นหา, สรุป (`summary`), insight, autocomplete |
| ปิด (`blocked_tags`) | ผู้ใช้/สิทธิ์, ค่าระบบ, webhook, ส่งออก/ลบข้อมูลทั้งหมด (`data`), ค่าส่วนตัว, กราฟ, ไฟล์แนบ, ลิงก์ระหว่างรายการ, อัตราแลกเปลี่ยน |

- `deleteTransactionJournal` ถูกปิด (ลบ split เดียวทำให้รายการที่แยกจ่ายเหลือครึ่งเดียว) ใช้ `deleteTransaction`
- `storeTransaction` ส่ง `error_if_duplicate_hash: true` เสมอ (`policy.defaults`) กันบันทึกซ้ำ

---

## หน้าจอ (UI)

Firefly เป็นเว็บแบบ server-render (Laravel + Blade) **ไม่ใช่ SPA** เปลี่ยนหน้า = โหลดหน้าใหม่
`usecases.yaml` จึงตั้ง `page_load: reload`: widget รอให้งานเสร็จ เก็บแชตไว้ใน sessionStorage แล้วเปิดหน้าใหม่
ขั้นตอนที่ตามหลังจะทำต่อบนหน้าใหม่ และระหว่างที่ AI อ่านข้อมูล widget จะไม่ย้ายหน้า

### หน้าของ Firefly
| path | หน้า |
|---|---|
| `/accounts/{asset\|expense\|revenue\|liabilities}` | รายการบัญชีตามประเภท |
| `/accounts/show/{id}` | บัญชี (รายการเดินบัญชี) |
| `/transactions/{withdrawal\|deposit\|transfers}` | รายการตามประเภท |
| `/transactions/show/{groupId}` | รายการ |
| `/budgets/show/{id}`, `/categories/show/{id}`, `/tags/show/{id}`, `/bills/show/{id}`, `/piggy-banks/show/{id}` | หน้าของแต่ละอย่าง |

### selector (ตรวจกับ source 6.7.21)
| สิ่งที่ชี้ | selector | ไฟล์ใน Firefly |
|---|---|---|
| แถวรายการในตาราง | `tr[data-id="<group id>"][data-count]` | `resources/views/components/lists/groups-large.blade.php` |
| แถวบัญชี | `tr[data-id="<account id>"]:not([data-count]):not([data-date])` | `resources/views/accounts/index.blade.php` |

ปุ่ม `a.clone-transaction` ก็มี `data-id` จึงต้องระบุ `tr`

### action → สิ่งที่ผู้ใช้เห็น (`usecases.yaml`)
| ช่วง | action | หน้าจอ |
|---|---|---|
| อ่าน | `getTransaction`, `getAccount` | ไฮไลต์แถวนั้น ถ้าอยู่บนหน้าจออยู่แล้ว |
| รอยืนยัน | `updateTransaction`, `deleteTransaction`, `updateAccount`, `deleteAccount` | ไฮไลต์แถวที่จะถูกแก้/ลบ (ลบ = สีแดง) |
| ทำแล้ว | `store*` / `update*` ของรายการ บัญชี หมวด งบ แท็ก บิล กระปุก | โหลดหน้าของสิ่งนั้น (`/…/show/{id}`) |

---

## ติดตั้งและรัน (`embed/`)

```
cd Backend/agents/firefly/embed
copy .env.example .env        # แล้วใส่ APP_KEY (32 ตัวอักษร), DB_PASSWORD และ ASSISTANT_KEY
docker compose up -d          # Firefly ที่ http://localhost:8090
```
- `proxy` ใช้ nginx กลาง `Backend/embed/inject.conf.template` (`UPSTREAM: http://app:8080`) ส่งต่อทุกอย่างให้ Firefly
  และแทรก `<script src="$ASSISTANT_URL/widget.js">` ก่อน `</body>`
- Firefly ใช้ CSP แบบ nonce + `strict-dynamic`: nginx กลางดึง nonce จาก header ของ Firefly มาใส่ในสคริปต์ที่แทรก
  และเพิ่ม `ASSISTANT_URL` / `ASSISTANT_WS` ใน `connect-src` (ไม่ได้ปิด CSP)
- ครั้งแรกให้สมัครบัญชีที่ `/register` (บัญชีแรกเป็น owner) แล้วสร้างข้อมูลทดสอบ:
  `.venv\Scripts\python agents\firefly\seed.py` (จากโฟลเดอร์ `Backend` อ่านอีเมล/รหัสผ่านจาก `FIREFLY_DEMO_*` ใน `embed/.env`)
- อย่าหยุด container โดยไม่ถามผู้ใช้ และ `docker compose down -v` ลบข้อมูลทั้งหมด

### client ใน `Backend/tenants.json`
```json
"firefly-web": {
  "title": "Firefly III",
  "public_key": "<ASSISTANT_KEY เดียวกับใน embed/.env>",
  "allowed_origins": ["http://localhost:8090"],
  "host_agent": "firefly",
  "agents": ["firefly"]
}
```
วิธีอ่าน session อยู่ใน `widget=` ของ `agent.py` (ไม่ต้องใส่ใน `tenants.json`):
`token` จาก `<meta name="csrf-token">`, `request.auth: "none"`, CSRF จาก meta เดียวกันส่งเป็น `X-CSRF-TOKEN`
และ header `X-Requested-With: XMLHttpRequest`, `Accept: application/json`
- Firefly (Laravel Passport) ตั้ง cookie `laravel_token` ให้ทุกหน้าเว็บ API `/api/v1/*` รับ cookie นี้คู่กับ `X-CSRF-TOKEN`
  หน้าเว็บจึงเรียก API ด้วย session ของผู้ใช้ได้เลย ไม่ต้องมี token แยก (`auth: "none"` + `csrf`)
- `token` ของ widget ใช้แยกผู้ใช้แต่ละ session (ค่า CSRF เปลี่ยนเมื่อล็อกอินใหม่)
  หน้า login ก็มี meta นี้ ปุ่มผู้ช่วยจึงขึ้นในหน้า login ด้วย แต่เรียก API ไม่ได้จนกว่าจะล็อกอิน
- ถ้าจะให้เซิร์ฟเวอร์เรียกเอง (ไม่ผ่านหน้าเว็บ) ใช้ Personal Access Token จาก Options → Profile → OAuth
  และตั้ง `AGENT_FIREFLY_BASE_URL` ใน `.env` ของ backend

### Chrome: Local Network Access
Chrome รุ่นใหม่ถามสิทธิ์ "เข้าถึงอุปกรณ์ในเครือข่าย" เมื่อหน้าเว็บโหลดสคริปต์จาก port อื่นของเครื่อง
ครั้งแรกให้กดอนุญาต ถ้าปฏิเสธไปแล้ว widget จะไม่ขึ้น (ใน console เห็น `LocalNetworkAccessPermissionDenied`)
แก้ได้ที่ไอคอนหน้า URL → Site settings

---

## ตัวอย่างคำสั่ง (ทดสอบกับ Firefly จริงแล้ว)
- ยอดเงินในแต่ละบัญชีเหลือเท่าไหร่
- เดือนนี้ใช้เงินไปกับหมวดไหนบ้าง
- บันทึกรายจ่าย ก๋วยเตี๋ยว 60 บาท จากบัญชีกสิกร หมวดอาหาร → กล่องยืนยัน → เปิดหน้ารายการที่สร้าง
- แก้รายการก๋วยเตี๋ยววันนี้เป็น 70 บาท (ไฮไลต์แถวก่อนยืนยัน)
- ลบรายการก๋วยเตี๋ยววันนี้ (กล่องยืนยันสีแดง)

## สร้าง spec ใหม่เมื่อ Firefly เปลี่ยนเวอร์ชัน
spec อยู่ที่ `https://github.com/firefly-iii/api-docs` (`dist/firefly-iii-<version>-v1.yaml`)
ไฟล์ปัจจุบันมาจาก v6.7.8 (ล่าสุดที่เผยแพร่ ใช้กับ 6.7.21 ได้) แปลงเป็น JSON ด้วย:
```
.venv\Scripts\python -c "import json,sys,yaml; json.dump(yaml.safe_load(open(sys.argv[1],encoding='utf-8')), open('agents/firefly/openapi.json','w',encoding='utf-8'), ensure_ascii=False, indent=1)" firefly-iii-6.7.8-v1.yaml
```

## ข้อเท็จจริงของ Firefly ที่ spec ไม่ได้บอก
- POST ที่ไม่มี body ต้องมี `Content-Type` (ไม่งั้นตอบ 415) แกนกลางส่ง `{}` เป็น JSON ให้แล้ว
- รายการ (transaction group) ไม่มีช่อง `name` → `rules.adapt` ใช้ `group_title` หรือคำอธิบายของ split
- ผลดิบยาวรายการละ ~2,000 ตัวอักษร จำนวนเงินเป็น `"65.000000000000"` → `rules.present` ย่อเหลือ ~10%
- `budget_name` ต้องเป็นงบที่มีอยู่แล้ว แต่ `category_name` / `destination_name` ที่ยังไม่มี Firefly สร้างให้เอง
- รายจ่ายที่ไม่ใส่ปลายทาง Firefly ใส่เป็น `(cash)`

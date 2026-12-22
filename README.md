# AI Assistant (Plug-in)

ผู้ช่วย AI แบบ microservice ที่เสียบเข้ากับระบบเว็บใดก็ได้ ผู้ใช้พิมพ์สั่งงานเป็นภาษาไทยในหน้าระบบเดิม แล้ว AI ทำรายการให้ด้วยสิทธิ์ของผู้ใช้คนนั้น และสั่งงานข้ามไปยังระบบอื่นที่เชื่อมไว้ได้ด้วย

ระบบที่ต่อไว้แล้วดูได้ในโฟลเดอร์ `Backend/agents/` (หรือที่ `/health`) แต่ละระบบมี `README.md` ของตัวเอง

- **ระบบรอบข้างไม่ต้องแก้โค้ด** nginx กลางแทรก `<script>` ของ widget ให้ (หรือเพิ่ม `<script>` บรรทัดเดียวเองก็ได้)
- **agent หลัก 1 ตัว + sub agent 1:1 กับแต่ละระบบ** เราเขียน sub agent เองทีละระบบ เพราะแต่ละระบบมีเงื่อนไขต่างกัน
- **งานที่แก้ไขข้อมูลต้องยืนยันก่อนเสมอ** งานลบต้องยืนยันทุกครั้ง และกฎนี้บังคับด้วยโค้ด โมเดลข้ามไม่ได้
- **ใช้ Typhoon** (API รูปแบบ OpenAI) เป็น LLM หลัก
- **แกนกลางเป็นกลาง** `Backend/app/` และเอกสารนี้ไม่มีความรู้เฉพาะระบบใด
  ทุกอย่างที่เฉพาะระบบ เช่น ศัพท์ หน้าจอ selector วิธีรัน และข้อมูลทดสอบ อยู่ใน `Backend/agents/<ระบบ>/` เท่านั้น

---

## สถาปัตยกรรม

```
 หน้าเว็บระบบ A
  └─ widget.js ──────── WebSocket hub (/ws) ── แสดงสถานะเรียลไทม์ / ขอให้หน้าเว็บเรียก API ของระบบ A
                                │
                                ▼
                     agent หลัก (router)  ── วิเคราะห์ว่าข้อความนี้เป็นงานของระบบไหน
                                │
               ┌────────────────┼──────────────────┐
               ▼                ▼                  ▼
         sub agent A       sub agent B        sub agent C          ← agents/<ชื่อ>/ (1 ระบบ = 1 โฟลเดอร์)
         ├ skill.md        ├ skill.md         ├ ...
         ├ native fn       ├ native fn
         └ openapi ─┐      └ ...
                    ▼
            service ค้น action (search_actions) ── ส่งให้โมเดลเฉพาะ action ที่เกี่ยวข้อง
                                │
                     auth กลาง (vault) ── token ของแต่ละระบบที่ผู้ใช้ผูกไว้
```

### ลำดับงานของหนึ่งข้อความ
1. **widget ส่งข้อความ** ผ่าน WebSocket
2. **agent หลักเลือก sub agent** โดยเรียก LLM ให้น้อยที่สุด (Typhoon ช้า):
   - มี sub agent ตัวเดียว → ใช้เลย
   - ข้อความมีคำสำคัญ (`keywords`) ของระบบเดียว → ใช้ระบบนั้น
   - ข้อความสั้นแบบต่อเนื่อง เช่น "ใช่" → ใช้ระบบเดิมของบทสนทนา
   - นอกนั้นถาม LLM ด้วย prompt สั้น ๆ ให้ตอบชื่อระบบคำเดียว
3. **ขอ token ของระบบนั้นจาก auth กลาง**
   - ระบบที่ฝัง widget อยู่ (host): ใช้ session ของหน้าเว็บ และให้หน้าเว็บเป็นคนเรียก API (cookie httpOnly)
   - ระบบอื่น: ใช้ token ที่ผู้ใช้ผูกไว้ ถ้ายังไม่ผูก widget จะแสดงฟอร์มล็อกอินระบบนั้นในแชต
4. **sub agent วนเรียกเครื่องมือ** ภายใต้กฎความปลอดภัยของแกนกลาง
5. **ตอบกลับ** พร้อมกล่องยืนยัน (ถ้ามีงานเขียน/ลบ) สถานะระหว่างทางแสดงแบบเรียลไทม์
   และ**รายการ action** ค้างไว้ในแชต: ทุกครั้งที่ผู้ช่วยแตะระบบจริง ผู้ใช้เห็นว่าทำอะไร กับระบบไหน รายการไหน (ดูหัวข้อ "รายการ action ในแชต")
6. **พาไปดูบนหน้าจอ** (เฉพาะระบบที่ฝัง widget) ระหว่างที่ AI อ่านข้อมูล ตอนรอยืนยัน และหลังทำเสร็จ
   หน้าเว็บจะเปลี่ยนไปหน้าที่เกี่ยวข้อง เลื่อนไปหา และไฮไลต์รายการพร้อมเคอร์เซอร์ชี้ (ดูหัวข้อ "พาไปดูบนหน้าจอ")

### สั่งด้วยเสียง (ทุกระบบที่ฝัง widget)
ปุ่ม 🎤 ข้างช่องพิมพ์ใน widget: กดแล้วพูด ข้อความจะขึ้นในช่องพิมพ์ทันทีที่พูด กดอีกครั้งเพื่อหยุด แล้วตรวจหรือแก้ก่อนกดส่ง (ไม่ส่งเอง)
- ใช้ Web Speech API ของเบราว์เซอร์ (Chrome, Edge, Safari) ไม่ผ่าน backend และไม่ต้องตั้งค่าเพิ่ม ภาษาเริ่มต้น `th-TH`
  เปลี่ยนได้ด้วย `data-lang` ใน `<script>` ของ widget
- ไม่แสดงปุ่มเมื่อ: เบราว์เซอร์ไม่รองรับ (เช่น Firefox), หน้าเว็บไม่ใช่ https หรือ localhost,
  หรือหน้าของระบบปิดไมโครโฟนด้วย `Permissions-Policy` (nginx กลางเปิดให้แล้ว ดู `Backend/embed/README.md`)
- Chrome และ Edge ส่งเสียงไปแปลงที่เซิร์ฟเวอร์ของผู้ผลิตเบราว์เซอร์ (Google / Microsoft)
- พิมพ์เอง กดส่ง ปิดหน้าต่าง หรือผู้ช่วยเริ่มทำงาน = หยุดฟังทันที เสียงที่แปลงมาช้าจะไม่เขียนทับช่องพิมพ์

### ความสามารถ 3 แบบใน sub agent

| แบบ | ไฟล์ | เหมาะกับ |
|---|---|---|
| **skill (ความรู้)** | `skill.md` | โครงสร้างข้อมูล ศัพท์ ขั้นตอนที่ควรทำ ส่วนที่เอกสาร API ไม่บอก |
| **native function** | `agent.py` (`functions=[...]`) | API ที่คงที่หรือเปลี่ยนน้อย, งานที่ต้องแปลงข้อมูลเยอะ, ระบบที่ไม่มี OpenAPI |
| **openapi** | `openapi.json` + `OpenAPI(...)` | ให้ AI เรียนรู้ action เองจากเอกสาร ถ้ามี action มากกว่า `search_threshold` (ค่าเริ่มต้น 40) จะไม่ส่งรายการทั้งหมด แต่ให้โมเดลค้นด้วย `search_actions` แทน เพื่อประหยัด token |

### ระดับความเสี่ยงของ action

| ระดับ | กำหนดจาก (ค่าเริ่มต้น) | พฤติกรรม |
|---|---|---|
| `read` | `GET` / native `risk="read"` | ทำทันที |
| `write` | `POST` `PUT` `PATCH` / native `risk="write"` | หยุดและแสดงกล่องยืนยันก่อน |
| `destructive` | `DELETE` หรือกำหนดใน policy | ยืนยันทุกครั้ง ใช้ปุ่มสีแดง |
| ปิดใช้ | `blocked` / `blocked_tags` | AI มองไม่เห็นและเรียกไม่ได้ |
| อ่านอย่างเดียว | `readonly_tags` | หมวดนั้นเหลือแค่ `GET` |

### กฎที่บังคับด้วยโค้ด (โมเดลข้ามไม่ได้ และ sub agent ไม่ต้องเขียนเอง)
- **ข้อความในกล่องยืนยันสร้างจากโค้ด** แสดงชื่อจริงของรายการที่จะแก้หรือลบ (openapi) หรือข้อความจาก `summarize` (native)
- **ชื่อไม่ตรงกับที่ผู้ใช้พิมพ์** กล่องยืนยันจะขึ้นคำเตือน ⚠
- **โมเดลบอกให้กดยืนยัน หรืออ้างว่าทำสำเร็จ ทั้งที่ไม่ได้เรียกเครื่องมือ** ระบบส่งกลับให้โมเดลแก้ตัว (เรียกเครื่องมือจริง)
  ถ้ายังผิดจะแทนคำตอบด้วยข้อความว่ายังไม่ได้ทำ และบันทึก `(บันทึกจากระบบ: …)` ที่โมเดลเขียนเองจะถูกลบทิ้ง
- **id ต้องมาจากผลการอ่านข้อมูลก่อน** โมเดลเดา id เองไม่ได้ ตรวจทั้งพารามิเตอร์ชั้นนอกและ id ที่ซ้อนอยู่ใน body (เช่น `transactions[].source_id`)
- **โมเดลอ้างว่าทำสำเร็จทั้งที่ยังไม่ได้ทำ** ระบบให้แก้ตัวหนึ่งครั้ง ถ้ายังผิดจะตอบตามจริงแทน
- **ทำงานเขียนได้ทีละรายการ** งานที่รอยืนยันหมดอายุใน 5 นาที ใช้ได้ครั้งเดียว และผู้ใช้อื่นยืนยันแทนไม่ได้
- **ระบบอื่นไม่ถูกเรียกผ่านหน้าเว็บของระบบที่ฝัง widget** (กันส่ง request ข้ามระบบ)

### Audit log (ประวัติคำขอเขียนและลบ)
แกนกลางบันทึกคำขอเขียนและลบทุกครั้งให้อัตโนมัติ ทุก sub agent ได้ใช้โดยไม่ต้องเขียนเพิ่ม (`Backend/app/services/audit.py`)
- **เก็บที่** `Backend/data/audit.jsonl` (เปลี่ยนได้ด้วย `AUDIT_LOG_PATH` ใน `.env`)
  - หนึ่งบรรทัดคือหนึ่งเหตุการณ์ เขียนต่อท้ายอย่างเดียว ไม่มีฟังก์ชันแก้หรือลบ
  - เขียนลงดิสก์ทันทีทุกบรรทัด ไฟล์นี้ไม่ commit
- **แต่ละบรรทัดมี** `ts`, `id` (รหัสคำขอ ผูกทุกสถานะของคำขอเดียวกัน), `status`, `tenant`, `user` (owner hash ไม่ใช่ token), `agent`, `tool`, `risk`
  - บรรทัด `pending` มี `summary` (ข้อความในกล่องยืนยัน) และ `args` เพิ่ม
  - บรรทัด `rejected` มี `rule` และ `args` เพิ่ม
- **สถานะ**
  | สถานะ | ความหมาย |
  |---|---|
  | `pending` | สร้างกล่องยืนยันแล้ว |
  | `confirmed` | ผู้ใช้กดยืนยัน |
  | `cancelled` | ผู้ใช้กดยกเลิก |
  | `expired` | หมดเวลายืนยัน หรือเซิร์ฟเวอร์รีสตาร์ทก่อนยืนยัน |
  | `rejected` | กฎไม่ให้ทำ `rule` บอกว่ากฎไหน (ตารางถัดไป) |
  | `succeeded` / `failed` | ผลหลังส่งให้ระบบ |
  | `unknown` | ส่งแล้วแต่ไม่ได้รับผล (ปิดหน้าเว็บ, หมดเวลา, การเชื่อมต่อหลุด, เซิร์ฟเวอร์หยุดระหว่างส่ง) ต้องตรวจในระบบเอง |

  | `rule` | ปฏิเสธเพราะ |
  |---|---|
  | `schema`, `prepare_failed`, `check`, `check_retry`, `target_not_found`, `one_write_per_message` | พารามิเตอร์หรือเงื่อนไขของระบบไม่ผ่าน |
  | `blocked` | policy ห้ามใช้ action นี้ (`blocked`, `blocked_tags`, `readonly_tags`) |
  | `not_owner` | ผู้ที่กดยืนยันหรือยกเลิกไม่ใช่เจ้าของรายการ (`user` คือคนที่กด `id` คือคำขอเดิม) |
  | `unseen_ids` | id ไม่ได้มาจากผลการอ่าน |
  | `origin` | เรียกจากเว็บไซต์ที่ไม่ได้รับอนุญาต ยังไม่รู้ผู้ใช้และเครื่องมือ ต้นทางเดิมบันทึกนาทีละครั้ง รวมไม่เกิน 20 บรรทัดต่อนาที |
  | `path` | ค่าใน URL พาออกนอก endpoint |
  | `false_claim` | โมเดลอ้างว่าทำสำเร็จหรือให้กดยืนยัน ทั้งที่ไม่มีรายการรอยืนยัน |
- **ปิดหน้าเว็บหลังกดยืนยัน:** งานทำต่อจนจบและบันทึกผลเสมอ ถ้าระบบถูกเรียกผ่านหน้าเว็บที่ปิดไปแล้ว บันทึกเป็น `unknown`
- **บันทึกก่อนทำ**
  - บันทึก `pending` ไม่ได้ = ไม่สร้างกล่องยืนยัน
  - บันทึก `confirmed` ไม่ได้ = ไม่ส่งให้ระบบ ผู้ใช้เห็นข้อความว่ายังไม่ได้ทำรายการ
  - บันทึกผลหลังส่งไม่ได้ = ผู้ใช้ยังเห็นผลจริง ความผิดพลาดไปลงล็อกของเซิร์ฟเวอร์แทน
- **ไม่มีข้อมูลลับ**
  - ช่องที่ชื่อเกี่ยวกับ password, token, secret, cookie, authorization, api key หรือ session ถูกแทนด้วย `***` ทุกชั้น
  - token ของผู้ใช้ถูกลบออกจากทุกข้อความ
- **ค้นย้อนหลัง** เช่น `jq 'select(.id=="<รหัส>")' Backend/data/audit.jsonl` หรือใช้ `audit.trail("<รหัส>")` ใน Python
- **ข้อจำกัด**
  - `user` ผูกกับ token ของหน้าเว็บ ผู้ใช้ล็อกอินใหม่แล้ว hash จะเปลี่ยน
  - ยังไม่หมุนไฟล์ (rotation) และรองรับเซิร์ฟเวอร์ process เดียว

---

## วิธีรัน

ต้องมี Python 3.11 ขึ้นไป (ทดสอบกับ 3.13)

```powershell
cd Backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt

copy .env.example .env                # แล้วแก้ค่าในไฟล์ (อย่างน้อย LLM_API_KEY ของ Typhoon)
copy tenants.example.json tenants.json

uvicorn app.main:app --reload --port 8000
```

| URL | ใช้ทำอะไร |
|---|---|
| http://localhost:8000/playground | หน้าทดสอบแชต (client `playground` ผูกบัญชีทีละระบบ) |
| http://localhost:8000/docs | Swagger ของ API |
| http://localhost:8000/widget.js | ไฟล์ widget สำหรับฝังในระบบ |
| http://localhost:8000/health | สถานะ + รายชื่อ sub agent ที่โหลดได้ |

เทสต์ (ไม่ต้องต่อเครือข่าย): `python -m pytest -q`

backend อ่าน `.env`, `tenants.json` และไฟล์ใน `agents/` แค่ตอนเปิด แก้แล้วต้องรีสตาร์ท

### `.env`
- **`LLM_API_KEY`:** key ของ Typhoon (ค่าเริ่มต้นชี้ `https://api.opentyphoon.ai/v1` และโมเดล `typhoon-v2.5-30b-a3b-instruct`)
- **`APP_API_KEY`:** key หลักของผู้ดูแล ห้ามฝังในหน้าเว็บ
- **`AGENT_<ชื่อ>_BASE_URL`:** เปลี่ยนที่อยู่ระบบของ sub agent ตามที่ติดตั้ง เช่น `AGENT_HELPDESK_BASE_URL` (ค่าของแต่ละระบบดูใน `agents/<ชื่อ>/README.md`)
- **`LINK_TTL`:** token ที่ผู้ใช้ผูกไว้หมดอายุหลังไม่ได้ใช้กี่วินาที (ค่าเริ่มต้น 8 ชั่วโมง)

---

## ต่อระบบใหม่ (เขียน sub agent)

ทุกระบบใช้มาตรฐานเดียวกัน เพื่อให้ต่อระบบเพิ่มได้เรื่อย ๆ โดยแกนกลางไม่ต้องแก้ และเปิดโฟลเดอร์ระบบไหนก็เจอของที่เดิม
`Backend/tests/test_agent_standard.py` ตรวจมาตรฐานนี้ให้ทุกครั้งที่รัน `pytest` ระบบที่ไม่ผ่านจะทำให้เทสต์แดง

| หลัก | รายละเอียด |
|---|---|
| **1 ระบบ = 1 โฟลเดอร์** | ทุกอย่างของระบบอยู่ใน `Backend/agents/<ชื่อ>/` เท่านั้น ทั้งโค้ด ความรู้ วิธีอ่าน session ของหน้าเว็บ วิธีรัน และข้อมูลทดสอบ |
| **ไม่แตะ repo ของระบบ** | ไม่แก้และไม่ fork โค้ดของระบบรอบข้าง ฝัง widget ด้วย nginx กลาง (`Backend/embed/`) อัปเกรดระบบ = เปลี่ยนเวอร์ชัน image |
| **แกนกลางเป็นกลาง** | `Backend/app/` ไม่มีชื่อหรือความรู้ของระบบใด ถ้าต้องเพิ่มความสามารถให้แกนกลาง ต้องเป็นของทั่วไปที่ระบบอื่นใช้ได้ (เช่น hook) |
| **แยกความรู้ของระบบออกจากค่าที่ติดตั้ง** | วิธีทำงานกับระบบ (รวม `widget=`) อยู่ใน `agent.py` ส่วนค่าที่ต่างกันตามที่ติดตั้ง (key, origin, URL) อยู่ใน `tenants.json` / `.env` |
| **ชื่อเดียวกันทุกที่** | โฟลเดอร์ `agents/<ชื่อ>/` = `AGENT.name` = client `<ชื่อ>-web` = compose `<ชื่อ>-assistant` = `AGENT_<ชื่อ>_BASE_URL` |

### port ของระบบที่ฝัง widget (ห้ามซ้ำ ระบบใหม่ใช้เลขถัดไป)

| port | ระบบ | ที่มา |
|---|---|---|
| 8000 | backend ผู้ช่วย | `uvicorn` |
| 8090 | Firefly III | `agents/firefly/embed/` |
| 8091 | Planka | `agents/planka/embed/` |

**1. คัดลอก `Backend/agents/_template/` เป็น `Backend/agents/<ชื่อ>/`** แล้วแก้ทุกจุดที่มี `<...>`
(loader ข้ามโฟลเดอร์ที่ขึ้นต้นด้วย `_` ต้นแบบจึงไม่ถูกโหลด) ทุกอย่างของระบบนี้อยู่ในโฟลเดอร์นี้ที่เดียว

| ไฟล์ | บังคับ | หน้าที่ |
|---|---|---|
| `__init__.py` | ✓ | ไฟล์ว่าง |
| `agent.py` | ✓ | `AGENT = SubAgent(...)` |
| `README.md` | ✓ | เอกสารของระบบนี้: หน้าจอ (path, selector, action → สิ่งที่ผู้ใช้เห็น), ค่าใน `.env`, client ใน `tenants.json`, วิธีฝัง widget, วิธีรันและข้อมูลทดสอบ, สิ่งที่ spec ไม่ได้บอก |
| `skill.md` | | ความรู้ที่ส่งให้โมเดล |
| `openapi.json` | | เอกสาร API |
| `usecases.yaml` | | use case document: ขั้นตอนพาผู้ใช้ไปดูบนหน้าจอ เจ้าของระบบเขียนเองได้โดยไม่ต้องเขียน Python ([คู่มือ](docs/usecases.md)) |
| `rules.py` | | hook `adapt` / `present` / `check` / `summarize`: กฎของระบบที่ไม่ควรให้โมเดลคิดเอง |
| `embed/` | ✓ ถ้าฝัง widget | `docker-compose.yml` + `.env.example`: ระบบเวอร์ชันที่ทดสอบแล้ว + nginx กลาง (ดูข้อ 4) |
| `seed.py` | | สร้างข้อมูลทดสอบในระบบจาก `embed/` |
| `tests/` | | เทสต์เฉพาะระบบ (`pytest` รันให้พร้อมเทสต์แกนกลาง) |

```python
# agents/helpdesk/agent.py
from app.subagent.base import NativeFunction, OpenAPI, SubAgent

async def get_tickets(ctx, args):
    status, data = await ctx.http("GET", "/api/tickets", {"status": args.get("status")})
    return data                                   # ใช้ token ของผู้ใช้ให้เอง

AGENT = SubAgent(
    name="helpdesk",
    title="ระบบแจ้งปัญหา",
    description="ตั๋วแจ้งปัญหา สถานะงานซ่อม ผู้รับผิดชอบ",   # agent หลักใช้เลือกระบบ
    keywords=["ตั๋ว", "แจ้งปัญหา", "helpdesk"],             # ตรงคำ = ไม่ต้องเรียก LLM เพื่อเลือกระบบ
    base_url="https://helpdesk.example.com",
    auth={"type": "bearer"},                          # หรือ {"type": "header", "name": "X-Api-Key"}
    widget={"token": {"from": "cookie", "name": "accessToken"}},   # ฝัง widget ในระบบนี้: อ่าน session จากไหน
    login={"path": "/api/login",                      # ใช้ตอนผู้ใช้ผูกบัญชี (หรือส่งเป็นฟังก์ชัน async)
           "body": {"username": "{username}", "password": "{password}"},
           "token_field": "token"},
    functions=[
        NativeFunction("get_tickets", "ดูตั๋วแจ้งปัญหาของผู้ใช้",
                       {"type": "object", "properties": {"status": {"type": "string"}}},
                       get_tickets),
    ],
    openapi=OpenAPI(                                  # ไม่บังคับ
        spec="openapi.json",
        policy={
            "blocked_tags": ["Users", "Admin"],
            "blocked": ["deleteEverything"],
            "risk": {"closeTicket": "destructive"},
            "labels": {"createTicket": "แจ้งปัญหา"},
            "synonyms": {"ตั๋ว": "ticket", "ผู้รับผิดชอบ": "assignee"},
            "defaults": {"createTicket": {"channel": "web"}},
        },
    ),
    examples=["ตั๋วของฉันที่ยังไม่ปิดมีอะไรบ้าง"],      # widget แสดงเป็นตัวอย่างให้ผู้ใช้ลองพิมพ์
)
```

| ค่า | ความหมาย |
|---|---|
| `functions` | native function: `run(ctx, args)` คืนข้อความหรือข้อมูล ถ้า `risk="write"`/`"destructive"` จะถูกเรียกหลังผู้ใช้กดยืนยันเท่านั้น และควรมี `summarize(args)` สำหรับกล่องยืนยัน กับ `label` (ชื่อสั้นที่แสดงในรายการ action) |
| `ctx.http(...)` | เรียก API ของระบบนี้ ถ้าเป็นระบบที่ฝัง widget จะเรียกผ่านหน้าเว็บของผู้ใช้ ถ้าไม่ใช่จะเรียกจากเซิร์ฟเวอร์ด้วย token จาก auth กลาง |
| `policy.blocked_tags` / `blocked` | ซ่อน action ทั้งหมวด หรือทีละตัว |
| `policy.readonly_tags` | หมวดที่ AI อ่านได้อย่างเดียว (ซ่อน POST/PUT/PATCH/DELETE ของหมวดนั้น) |
| `policy.risk` | ปรับระดับความเสี่ยงราย action |
| `policy.labels` | ชื่อไทยที่แสดงในกล่องยืนยัน และช่วยให้ค้นด้วยภาษาไทยเจอ |
| `policy.synonyms` | คำไทยที่ผู้ใช้เรียกสิ่งของในระบบนี้ → คำในเอกสาร API ให้ค้น action ด้วยภาษาไทยเจอ (แกนกลางรู้แค่กริยาไทยทั่วไป เช่น ลบ สร้าง แก้) |
| `policy.defaults` | ค่าที่ส่งให้เองเมื่อ spec บอกไม่ครบ (ไม่แสดงในกล่องยืนยัน) |
| `policy.not_ids` | ช่องที่ชื่อเหมือน id (`*_id`, `*Id`) แต่เป็นข้อความอิสระของผู้ใช้ ไม่ใช่การอ้างถึงข้อมูล เช่น `external_id` กฎห้ามเดา id ไม่ตรวจช่องเหล่านี้ |
| `examples` | ตัวอย่างคำสั่ง widget แสดงในข้อความต้อนรับ |
| `widget` | เมื่อฝัง widget ในหน้าเว็บของระบบนี้: widget อ่านตัวตนผู้ใช้จากไหน และเรียก API ของระบบอย่างไร (ดูข้อ 3) ไม่ฝัง = ไม่ต้องใส่ |
| `search_threshold` | จำนวน action ที่เกินแล้วจะเปลี่ยนเป็นโหมดค้นหา |
| `present` | `present(action, args, data)` ปรับผลการอ่านก่อนส่งให้โมเดล เช่น จัดข้อมูลที่ผูกกันด้วย id ยาว ๆ ให้อยู่ในรูปที่อ่านตรง ๆ ได้ (การตรวจ id ยังใช้ผลดิบ) |
| `prepare` | `async prepare(action, args, ctx)` เติมหรือปรับพารามิเตอร์ของงานเขียนด้วยโค้ด ใช้ค่าจากระบบจริง ก่อน `check` และกล่องยืนยัน คืน dict ใหม่ หรือ `None` = ไม่เปลี่ยน ใช้กับช่องที่ระบบบังคับแต่โมเดลไม่ควรต้องเดา (เช่น ส่วนที่ไม่ได้แก้ของรายการแยกจ่ายใน Firefly) ค่าที่คืนคือสิ่งที่ผู้ใช้เห็นในกล่องยืนยันและถูกส่งจริง id ที่ hook เติมเองไม่ต้องผ่านกฎห้ามเดา id เพราะมาจากระบบ ส่วนพารามิเตอร์ที่ได้ต้องผ่าน schema อีกรอบ ถ้า hook พัง จะไม่สร้างกล่องยืนยัน |
| `check` | `async check(action, args, ctx)` ตรวจเงื่อนไขของระบบด้วยโค้ดก่อนขึ้นกล่องยืนยัน คืน `None` หรือเหตุผลที่ยังทำไม่ได้ (โมเดลได้ข้อความนี้แทนกล่องยืนยัน) เหตุผลแบบข้อความธรรมดาคือเรื่องที่ต้องบอกผู้ใช้ ส่วน `Retry("...")` (จาก `app.subagent.base`) คือเรื่องที่โมเดลแก้พารามิเตอร์เองได้ แกนกลางจะบอกให้แก้แล้วเรียกใหม่ทันที โดยไม่รบกวนผู้ใช้และไม่บันทึกเป็นงานล้มเหลว |
| `adapt` | `adapt(action, args, data)` แปลงผล API ดิบให้อยู่ในรูปที่แกนกลางเข้าใจ ใช้กับทุกส่วน (ตรวจ id, ชื่อในกล่องยืนยัน, `ui`, `present`) เช่น ใส่ `name` ให้สิ่งที่ระบบไม่มีช่องชื่อ |
| `summarize` | `async summarize(action, args, ctx)` รายละเอียดในกล่องยืนยันของ openapi action เป็นประโยค แทนการแสดงพารามิเตอร์ดิบ อ่านชื่อจริงจากระบบผ่าน `ctx.http` ได้ คืน `None` = ใช้แบบเดิม |

ผลแบบ JSON:API (`{"data": {"id", "type", "attributes"}}`) แกนกลางแปลงเป็น `{"item": {...}}` / `{"items": [...]}` ให้เองก่อนถึง `adapt`

**ไม่บังคับ: พาผู้ใช้ไปดูบนหน้าจอ** วาง `usecases.yaml` ในโฟลเดอร์ของระบบ โหลดให้อัตโนมัติ (ดูหัวข้อ "พาไปดูบนหน้าจอ")

**2. เขียน `skill.md`** อธิบายโครงสร้างข้อมูล และควรเริ่มอ่านจาก action ไหน ช่วยลดอาการโมเดลยอมแพ้

**3. บอกวิธีอ่าน session ของหน้าเว็บ (`widget=` ใน `agent.py`)** เฉพาะระบบที่ฝัง widget
แต่ละระบบเก็บ session ต่างกัน และเป็นความรู้ของระบบ (ทุกที่ที่ติดตั้งระบบนี้ใช้ค่าเดียวกัน) จึงอยู่ใน `agent.py` ไม่ต้องแก้ `widget.js`
(เซิร์ฟเวอร์ตรวจค่าตอนเปิด ถ้าตั้งผิดจะเปิดไม่ขึ้นและบอกว่าผิดที่ไหน)

| ช่อง | ค่าที่ใช้ได้ |
|---|---|
| `token` | ที่อยู่ของ token/ตัวตนผู้ใช้ในหน้าเว็บ `{"from", "name", "field"?}` ถ้าไม่ตั้ง widget จะสร้างรหัสผู้ใช้ชั่วคราวเอง แล้วให้ผูกบัญชีทีละระบบ |
| `token.from` | `cookie` · `localStorage` · `sessionStorage` · `meta` (`<meta name=...>`) · `global` (ตัวแปรใน `window` เช่น `App.user.token`) |
| `token.field` | ถ้าค่าที่เก็บเป็น JSON ให้ระบุช่อง เช่น `user.token` |
| `request.auth` | `"bearer"` (ค่าเริ่มต้นเมื่อมี token) · `"none"` (ใช้ cookie ของหน้าเว็บอย่างเดียว) · `{"header": "X-Auth-Token", "prefix": ""}` |
| `request.csrf` | `{"from": "cookie" หรือ "meta", "name": "...", "header": "..."}` อ่านใหม่ทุกครั้งที่เรียก |
| `request.headers` | header คงที่เพิ่มเติม เช่น `{"X-Requested-With": "XMLHttpRequest"}` (ตั้ง `Cookie` `Origin` `Content-Type` ฯลฯ ไม่ได้) |

```python
widget={"token": {"from": "cookie", "name": "accessToken"}}                      # token ใน cookie ส่งเป็น Bearer (Planka)
widget={"token": {"from": "meta", "name": "csrf-token"},                         # session cookie แบบ httpOnly + CSRF (Firefly)
        "request": {"auth": "none",
                    "csrf": {"from": "meta", "name": "csrf-token", "header": "X-CSRF-TOKEN"},
                    "headers": {"X-Requested-With": "XMLHttpRequest"}}}
widget={"token": {"from": "localStorage", "name": "auth", "field": "user.token"},  # token เป็น JSON ใน localStorage
        "request": {"auth": {"header": "X-Auth-Token"}}}
```
แบบที่สองใช้ค่าที่อ่านได้และเปลี่ยนตามการล็อกอิน (CSRF) เป็นตัวตนผู้ใช้ เพราะ session จริงเป็น cookie ที่ JavaScript อ่านไม่ได้

**4. ฝัง widget ด้วย nginx กลาง (`embed/`)** ไม่แก้โค้ดของระบบ
`Backend/embed/inject.conf.template` คือ nginx ตัวเดียวที่ทุกระบบใช้ร่วมกัน (รายละเอียดใน `Backend/embed/README.md`)
ส่งต่อทุก request ให้ระบบ (รวม WebSocket) แทรก `<script src=".../widget.js">` ก่อน `</body>` และปรับ CSP ให้ widget ทำงานได้โดยไม่ปิด CSP

`agents/<ชื่อ>/embed/docker-compose.yml` (ต้นแบบใน `agents/_template/embed/`):
- `name: <ชื่อ>-assistant`
- image ของระบบระบุเวอร์ชันที่ทดสอบแล้ว ห้ามใช้ `latest` (selector ใน `usecases.yaml` และ `openapi.json` ผูกกับเวอร์ชัน)
- service `proxy` mount `../../../embed/inject.conf.template` และตั้ง `UPSTREAM` เป็นที่อยู่ของระบบในเครือข่าย docker
- `ASSISTANT_URL` / `ASSISTANT_WS` / `ASSISTANT_TENANT` / `ASSISTANT_KEY` มาจาก `embed/.env`
- port ไม่ซ้ำกับระบบอื่น (ดูตาราง port ด้านบน แล้วเพิ่มระบบใหม่ลงตาราง)
- ห้ามมี nginx ของตัวเอง ถ้า nginx กลางยังไม่รองรับระบบนี้ (เช่น CSP แบบอื่น) ให้แก้ nginx กลางให้รองรับแบบทั่วไป

ที่ติดตั้งจริงที่มี reverse proxy อยู่แล้ว ใช้ไฟล์ nginx กลางนี้ได้เลย โดยตั้ง `UPSTREAM` ชี้ไปที่ระบบเดิม
ถ้าระบบยอมให้แก้หน้าเว็บเอง จะใส่สคริปต์ตรง ๆ ก็ได้ (แต่ตัวที่ใช้ทดสอบในเครื่องต้องใช้ nginx กลาง):
```html
<script src="https://assistant.example/widget.js" data-tenant="helpdesk-web" data-key="pk_ค่าสุ่ม" defer></script>
```

**5. เปิดให้ client ใช้** ใน `Backend/tenants.json` (เก็บเฉพาะค่าที่ต่างกันตามที่ติดตั้ง ไฟล์นี้ไม่ commit ต้นแบบคือ `tenants.example.json`)

```json
"helpdesk-web": {
  "title": "ระบบแจ้งปัญหา",
  "public_key": "pk_ค่าสุ่ม",
  "allowed_origins": ["https://helpdesk.example.com"],
  "host_agent": "helpdesk",
  "agents": ["helpdesk", "crm"]
}
```

| ช่อง | ความหมาย |
|---|---|
| client id | `<ชื่อ>-web` สำหรับระบบที่ฝัง widget (ใช้เป็น `ASSISTANT_TENANT` ใน `embed/.env`) |
| `public_key` | key ที่ฝังใน widget ได้ ใช้ได้เฉพาะ client นี้ และเฉพาะ request จาก `allowed_origins` (ค่าเดียวกับ `ASSISTANT_KEY`) |
| `host_agent` | sub agent ของระบบที่ฝัง widget (ใช้ session ของหน้าเว็บตาม `widget=` ของ agent นั้น ไม่ต้องผูกบัญชี) |
| `agents` | sub agent ที่ผู้ใช้ของ client นี้สั่งงานได้ (ไม่ใส่ = ทุกตัว) |
| `widget` | ไม่ต้องใส่ ใส่เฉพาะเมื่อที่ติดตั้งนี้เก็บ session ต่างจากปกติ (ทับค่า `widget=` ของ `host_agent`) |

เซิร์ฟเวอร์ตรวจตอนเปิด: `host_agent` / `agents` ต้องเป็น sub agent ที่โหลดได้จริง ถ้าพิมพ์ผิดจะเปิดไม่ขึ้นและบอกว่าผิดที่ client ไหน

**6. รัน `python -m pytest -q`** ให้ผ่านทั้งเทสต์มาตรฐาน (`tests/test_agent_standard.py`) และเทสต์ของระบบ แล้วเขียน `README.md` ของระบบให้ครบตามต้นแบบ

### รายการ action ในแชต

แกนกลางบันทึกเองทุกครั้งที่ sub agent แตะระบบจริง sub agent ไม่ต้องเขียนอะไรเพิ่ม (การค้นหรือดูรายละเอียด action ไม่นับ)
widget แสดงเป็นบรรทัดค้างไว้ใต้ข้อความของผู้ใช้ และในกล่องยืนยันหลังกดยืนยัน

| ช่อง (`ActionStep`) | ความหมาย |
|---|---|
| `phase` | `read` อ่านแล้ว · `pending` รอยืนยัน · `done` ทำแล้ว · `failed` ระบบปฏิเสธ/เรียกไม่สำเร็จ (`detail` บอกเหตุผล) |
| `agent_title` · `label` | ระบบไหน ทำอะไร (`label` มาจาก `policy.labels` / summary ใน spec / `NativeFunction.label`) |
| `target` | รายการที่เกี่ยวข้อง: ชื่อจากผลของ API (`name` `title` ...) หรือ "N รายการ" |
| `request` | endpoint ที่เรียก เช่น `DELETE /api/tickets/1` (เฉพาะ openapi) |
| `ui` | ขั้นตอนบนหน้าจอจาก hook `ui` ของ sub agent (เฉพาะระบบที่ฝัง widget) widget แสดงปุ่ม "ดูบนหน้าจอ" ให้ชี้ตำแหน่งซ้ำ |

ระหว่างทำงานส่งทีละขั้นด้วยข้อความ `action` และคำตอบสุดท้ายมีรายการครบใน `actions` ของ `/chat` และ `/confirm`

### พาไปดูบนหน้าจอ (use case document)

ระบบที่ฝัง widget บอกได้ว่าหลังทำ action หนึ่ง ควรพาผู้ใช้ไปดูตรงไหน ด้วยไฟล์ `agents/<ระบบ>/usecases.yaml`
ที่เจ้าของระบบเขียนเองได้ (แบบเดียวกับส่ง `openapi.json`) ไม่ต้องเขียน Python
**คู่มือและรูปแบบไฟล์: [docs/usecases.md](docs/usecases.md)** ต้นแบบ: `agents/_template/usecases.yaml`

```yaml
version: 1
page_load: spa
selectors:
  ticket-row: 'tr[data-ticket-id="{id}"]'
usecases:
  - name: สร้างตั๋ว
    tools: [createTicket]
    start: /tickets/{result.id}
    steps:
      - {highlight: ticket-row, id: "{result.id}", text: ตั๋วใหม่อยู่ตรงนี้}
```

- ขั้นตอนมี 4 ชนิด: `open` `highlight` `click` `type` ส่วน `click` / `type` เป็นภาพเคลื่อนไหวให้ดูเท่านั้น
  (เคอร์เซอร์เลื่อนไปกด / ตัวอักษรขึ้นทีละตัว) ไม่ส่ง event จริงและไม่แตะค่าในช่อง การเขียน/ลบยังต้องผ่าน API และกล่องยืนยัน
- ถือว่าไฟล์ไม่น่าเชื่อถือ: อ่านด้วย YAML แบบปลอดภัย รับเฉพาะคีย์และชนิดขั้นตอนที่กำหนด เปิดได้เฉพาะ path ในระบบเดียวกัน
  ค่าที่แทนลงใน selector ต้องเป็น `A-Z a-z 0-9 - _ . :` และ `tools` ต้องมีอยู่จริงในระบบนั้น
- ไฟล์ผิด = เซิร์ฟเวอร์เปิดไม่ขึ้น พร้อมบอกไฟล์ บรรทัด และตำแหน่ง ตรวจเองได้ด้วย `python -m app.subagent.usecases check <ไฟล์>`
- หาองค์ประกอบไม่เจอ: ขั้นที่ไม่ใช่ `optional` จะหยุดขั้นที่เหลือของชุดนั้น และบอกผู้ใช้ในแชต (ผลของรายการที่ทำแล้วไม่เปลี่ยน)

ระบบที่ต้องคำนวณขั้นตอนด้วยโค้ดยังใส่ hook `ui=` ใน `SubAgent(...)` ได้ (ใช้ได้อย่างใดอย่างหนึ่งกับ `usecases.yaml`)
hook คือฟังก์ชัน `ui(action, args, result, phase)` ที่คืนรายการขั้นตอน ทั้งสองแบบถูกเรียกใน 3 จังหวะ

| phase | เมื่อไร | ควรทำอะไร |
|---|---|---|
| `read` | หลัง AI อ่านข้อมูลสำเร็จ | เดินตาม AI เช่น เปิดหน้ารายการที่ AI กำลังดู |
| `pending` | ตอนแสดงกล่องยืนยัน | ไฮไลต์สิ่งที่จะถูกแก้/ลบ (งานลบได้กรอบสีแดงเอง) ไม่ควรเปลี่ยนหน้า |
| `done` | หลังผู้ใช้ยืนยันและทำเสร็จ | เปิดหน้าที่เห็นผล แล้วไฮไลต์รายการใหม่ (`result` คือผลจาก API) |

```python
from app.subagent.base import highlight, navigate

def ui(action, args, result, phase):
    if action == "createTicket" and phase == "done":
        tid = result["item"]["id"]
        return [navigate(f"/tickets/{tid}"), highlight(f'[data-ticket-id="{tid}"]', "ตั๋วใหม่อยู่ตรงนี้")]
    return []
```

| step | ความหมาย |
|---|---|
| `navigate(path)` | เปลี่ยนหน้าแบบ SPA (`pushState` + `popstate` ไม่โหลดหน้าใหม่) รับเฉพาะ path ในเว็บเดียวกัน ถ้าผู้ใช้กำลังพิมพ์อยู่ในหน้าระบบจะไม่ย้ายหน้า |
| `navigate(path, reload=True)` | สำหรับเว็บที่ไม่ใช่ SPA: widget รอให้งานที่กำลังทำเสร็จ เก็บแชตไว้ แล้วโหลดหน้าใหม่ step ที่ตามหลังจะทำต่อบนหน้าใหม่ (ถ้าอยู่หน้านั้นแล้วจะไม่โหลดซ้ำ) |
| `highlight(selector, text, tone=, wait=)` | รอองค์ประกอบโผล่ (ค่าเริ่มต้น 5 วินาที) เลื่อนไปหา วาดกรอบ แสดงคำอธิบาย และเคอร์เซอร์จำลองเลื่อนไปชี้ (จากปุ่มแชต หรือต่อจากจุดก่อนหน้าในชุดเดียวกัน) |
| `{"do": "click", "selector", "text"?}` | เคอร์เซอร์เลื่อนไปกดให้ดู (ยุบ + วงกระเพื่อม + ปุ่มดูเหมือนถูกกด) ไม่กดจริง |
| `{"do": "type", "selector", "value", "text"?}` | กดที่ช่องแล้วพิมพ์ `value` ให้ดูทีละตัวทับช่องนั้น (ฟอนต์เดียวกับช่อง) ไม่แตะค่าในช่องจริง |
| `"optional": true` | ใส่ได้กับทุกขั้นที่มี selector: หาไม่เจอให้ข้ามเงียบ ๆ (ไม่ใส่ = หยุดชุดนั้นและบอกผู้ใช้) |

- ใช้ selector ที่ไม่เปลี่ยนตาม build เช่น `data-*` (อย่าใช้ชื่อ class ที่ถูก hash)
- ระบบอื่นที่ไม่ได้เปิดอยู่ในหน้านี้จะไม่ถูกส่ง `ui` เลย และ hook ที่พังจะไม่ทำให้งานหลักพัง
- หน้าเว็บที่ใช้ router แบบอื่น ฟัง `ai-assistant:navigate` แล้วเรียก `event.preventDefault()` เพื่อเปลี่ยนหน้าเองได้
- หลังทำรายการ ถ้ามี `done` step widget จะไม่แสดงปุ่ม "รีเฟรชหน้า" (ถือว่าหน้าจออัปเดตเองแล้ว)
  ระบบที่ไม่อัปเดตข้อมูลเองแบบเรียลไทม์จึงไม่ควรคืน step ใน `done`

หน้าของระบบ selector ที่ใช้ และตาราง action → สิ่งที่ผู้ใช้เห็น ให้เขียนไว้ใน `agents/<ระบบ>/README.md` หัวข้อ "หน้าจอ (UI)"

---

## API ของ service

ทุก endpoint (ยกเว้น `/health`, `/widget.js`, `/playground`) ต้องมี key ซึ่งใช้ได้สองแบบ:
- `APP_API_KEY`
- `public_key` ของ client คู่กับ header `Origin` ที่อยู่ใน `allowed_origins`

### WebSocket `/ws?tenant=<client>&key=<key>` (ช่องทางหลักของ widget)

| ทิศทาง | ข้อความ |
|---|---|
| widget → | `hello {user_token}`, `chat {message, session_id?}`, `stop {target}` (หยุดแชตที่กำลังทำ `target` = `req_id` ของ chat), `confirm`/`cancel {action_id}`, `link {agent, username, password}`, `unlink {agent}`, `call_result {call_id, status, body}` |
| → widget | `ready {agents}`, `status {text, agent?}`, `call {call_id, method, path, query, body, format}`, `ui {agent, phase, steps}`, `action {...ActionStep}`, `reply`, `stopped {stopped}`, `confirmed`, `cancelled`, `linked`, `error {status, detail}` |

ใส่ `req_id` ในข้อความได้ คำตอบจะมี `req_id` เดียวกัน

### HTTP (สำหรับสคริปต์และไคลเอนต์ที่ไม่ใช้ WebSocket)

| Endpoint | หน้าที่ |
|---|---|
| `POST /chat` | ส่งข้อความ `{tenant_id, user_token, message, session_id?, client_exec?}` |
| `POST /confirm` / `POST /cancel` | ยืนยันหรือยกเลิกงานที่รอยืนยัน `{tenant_id, user_token, action_id, client_exec?}` |
| `POST /turn/{turn_id}` | ส่งผลการเรียก API ระบบที่ฝัง widget กลับมา `{tenant_id, user_token, call_id, status, body}` |
| `POST /auth/link` / `POST /auth/unlink` | ผูก/ยกเลิกบัญชีระบบหนึ่ง `{tenant_id, user_token, agent, username?, password?}` |
| `POST /agents` | รายการ sub agent ที่ใช้ได้และสถานะการผูกบัญชี `{tenant_id, user_token}` |
| `GET /widget/config/{tenant_id}` | ค่าตั้งที่ widget ต้องรู้ (ไม่มีความลับ) |

เมื่อส่ง `client_exec: true` คำตอบของ `/chat` หรือ `/confirm` อาจเป็น `{turn_id, call}` แทนคำตอบจริง
แปลว่า service ขอให้ไคลเอนต์เรียก API ตาม `call` แล้วส่งผลที่ `/turn/{turn_id}` ทำซ้ำจนได้คำตอบจริงกลับมา
ถ้าผู้ใช้เปิด widget อยู่ สถานะของงานที่เริ่มจาก HTTP จะแสดงที่ widget ผ่าน hub ด้วย

---

## โครงสร้างโค้ด

```
Backend/
  agents/                 sub agent ของแต่ละระบบ (โค้ดเฉพาะระบบอยู่ที่นี่เท่านั้น)
    _template/            ต้นแบบของระบบใหม่ (ไม่ถูกโหลด)
    <ระบบ>/               agent.py + README.md (+ skill.md, openapi.json, usecases.yaml, rules.py, seed.py, tests/)
      embed/              ระบบเวอร์ชันที่ทดสอบแล้ว + nginx กลาง (docker compose)
  embed/
    inject.conf.template  nginx กลาง: ฝัง widget ในระบบใดก็ได้โดยไม่แก้โค้ดของระบบ (ทุกระบบใช้ไฟล์นี้)
  app/
    main.py               endpoint HTTP + WebSocket
    security.py           ตรวจ key / origin ต่อ client
    core/
      router.py           agent หลัก: เลือก sub agent
      orchestrator.py     ลำดับงาน: router → auth กลาง → sub agent → ตรวจคำตอบ
      llm.py              คุยกับ LLM (Typhoon / OpenAI-compatible, Claude เป็นทางเลือก)
    subagent/
      base.py             SubAgent, NativeFunction, OpenAPI, AgentCtx
      toolset.py          เครื่องมือที่ให้โมเดล + กฎความปลอดภัยทั้งหมด
      registry.py         โหลด agents/*, client → sub agent ที่ใช้ได้
      usecases.py         อ่านและตรวจ usecases.yaml (ขั้นตอนบนหน้าจอ) บอกบรรทัดที่ผิด
    openapi/
      spec.py             อ่าน OpenAPI → action + ระดับความเสี่ยง + policy
      catalog.py          แคตตาล็อก action, แปลงเวลา, ดึงชื่อรายการ
      search.py           service ค้น action (ประหยัด token)
    auth/vault.py         auth กลาง: token ของแต่ละระบบที่ผู้ใช้ผูกไว้
    hub/ws.py             WebSocket hub
    services/
      pending.py          งานที่รอผู้ใช้ยืนยัน
      bridge.py           ช่องทางกลับไปหาหน้าเว็บ (WebSocket หรือ HTTP turn)
      turns.py            bridge แบบ HTTP
    static/               widget.js, playground.html
  tests/                  เทสต์ของแกนกลาง (ใช้ระบบจำลอง ไม่ผูกกับระบบใด)
    test_agent_standard.py  ตรวจว่าทุก agents/<ระบบ>/ ทำตามมาตรฐาน
  tenants.json            client ที่ฝัง widget: key, origin, ระบบที่ใช้ได้ (ไม่ commit ใช้ tenants.example.json เป็นต้นแบบ)
```

---

## สถานะตอนนี้

| เฟส | งาน | สถานะ |
|---|---|---|
| 1 | แคตตาล็อก action จาก OpenAPI + กฎยืนยัน | ✅ ใช้งานได้ |
| 2 | key ต่อ client + จำกัด origin | ✅ บางส่วน (ยังไม่มี rate limit, client ยังเก็บเป็นไฟล์) |
| 3 | widget ฝังในระบบหลัก ใช้ session ผู้ใช้ เรียก API จากเบราว์เซอร์ | ✅ รุ่นทดลอง |
| 4 | agent หลัก + sub agent ต่อระบบ, ค้น action, auth กลาง, WebSocket hub | ✅ รุ่นแรก |
| 4.5 | พาไปดูบนหน้าจอ (open + highlight + click/type ให้ดู) จาก use case document | ✅ รุ่นแรก ยังไม่มีโหมดสอนให้ผู้ใช้กดเองทีละขั้น |
| 5 | หน้าแอดมิน, audit log, ย้ายข้อมูลออกจากหน่วยความจำ | บางส่วน (audit log ใช้งานได้แล้ว ที่เหลือยังไม่เริ่ม) |
| 6 | SSO / OAuth2 token exchange แทนการผูกบัญชีด้วยรหัสผ่าน | ยังไม่เริ่ม |

### ข้อจำกัดที่รู้อยู่
- **คุณภาพโมเดล:** Typhoon ตอบช้า 1–3 นาทีต่อข้อความ บางครั้งเลือกรายการผิดหรือยอมแพ้เร็ว
  กฎในโค้ดกันความเสียหายได้ แต่ผู้ใช้ต้องอ่านกล่องยืนยันทุกครั้ง
  agent หลักจึงพยายามเลือกระบบด้วยคำสำคัญก่อน เพื่อลดการเรียก LLM
- **ข้อมูลอยู่ในหน่วยความจำ:** session, งานรอยืนยัน, งานที่พักไว้, การเชื่อมต่อ WebSocket และ token ที่ผูกไว้
  หายเมื่อรีสตาร์ท และยังรันหลาย instance ไม่ได้
- **auth กลางรุ่นแรก:** ผูกบัญชีด้วยการล็อกอินผ่าน widget token ผูกกับ token ของหน้าเว็บที่ฝัง widget
  ถ้าผู้ใช้ล็อกอินระบบหลักใหม่ต้องผูกบัญชีใหม่
- **agent หลักส่งงานได้ 1 ระบบต่อข้อความ** งานที่ต้องใช้หลายระบบในข้อความเดียวต้องสั่งแยกกัน
- **service ค้น action เป็นการค้นด้วยคำสำคัญ** ภาษาไทยค้นเจอเมื่อมี `policy.labels` / `policy.synonyms` หรือเป็นคำกริยาพื้นฐาน
- **spec ไม่ตรงกับระบบจริง:** เจอบ่อย แก้ด้วย `policy` ใน `agent.py`

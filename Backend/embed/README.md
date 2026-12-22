# nginx กลาง: ฝัง widget ในระบบใดก็ได้โดยไม่แก้โค้ดของระบบ

`inject.conf.template` เป็น nginx ไฟล์เดียวที่ทุกระบบใช้ร่วมกัน
`agents/<ระบบ>/embed/docker-compose.yml` mount ไฟล์นี้เข้า service `proxy` (image `nginx:alpine` แทนค่า `${...}` ให้ตอนเริ่ม)
ห้ามคัดลอกไปแก้ในโฟลเดอร์ของระบบ ถ้าระบบไหนยังใช้ไม่ได้ ให้แก้ไฟล์นี้ให้รองรับแบบทั่วไป แล้วตรวจกับทุกระบบที่มีอยู่

## ค่าที่ต้องตั้ง (environment ของ service `proxy`)

| ตัวแปร | ตัวอย่าง | ความหมาย |
|---|---|---|
| `UPSTREAM` | `http://app:8080` | ที่อยู่ของระบบในเครือข่าย docker (ตั้งตรงใน `docker-compose.yml` เพราะเป็นค่าคงที่ของ compose นั้น) |
| `ASSISTANT_URL` | `http://localhost:8000` | ที่อยู่ backend ผู้ช่วยที่เบราว์เซอร์เห็น |
| `ASSISTANT_WS` | `ws://localhost:8000` | ที่อยู่เดียวกันแบบ WebSocket |
| `ASSISTANT_TENANT` | `firefly-web` | client id ใน `Backend/tenants.json` |
| `ASSISTANT_KEY` | `pk_...` | `public_key` ของ client นั้น |

## สิ่งที่ทำ

| เรื่อง | วิธี |
|---|---|
| ส่งต่อ request | ทุก path ไปที่ `UPSTREAM` พร้อม `Host` เดิม, `X-Forwarded-*` และ WebSocket (`Upgrade`) เช่น socket.io ของ Planka |
| แทรก widget | `sub_filter` แทรก `<script src="$ASSISTANT_URL/widget.js" data-tenant data-key defer>` ก่อน `</body>` ตัวแรกของหน้า HTML (ปิดการบีบอัดจากระบบเพื่อให้อ่าน HTML ได้) |
| CSP แบบ nonce | ดึง nonce จาก header `Content-Security-Policy` ของระบบ มาใส่ในสคริปต์ที่แทรก (เช่น Firefly ที่ใช้ `'strict-dynamic'`) |
| CSP อื่น ๆ | เติม `ASSISTANT_URL` ใน `script-src` และ `ASSISTANT_URL` `ASSISTANT_WS` ใน `connect-src` ส่วนอื่นคงเดิม |
| ระบบที่ไม่มี CSP | ไม่เพิ่ม CSP (`add_header` ที่ค่าว่างจะไม่ถูกส่ง) |
| ไมโครโฟน (ปุ่มสั่งด้วยเสียง) | `Permissions-Policy` ที่มี `microphone=()` (ปิดไมค์ทั้งหน้า เช่น Firefly) เปลี่ยนเป็น `microphone=(self)` ส่วนอื่นคงเดิม (กล้อง ตำแหน่ง ฯลฯ ยังปิดตามเดิม) ระบบที่ไม่ส่ง header นี้ ไมค์ใช้ได้อยู่แล้ว |

## ระบบที่ใช้อยู่ (ตรวจแล้ว)

| ระบบ | port | CSP | หมายเหตุ |
|---|---|---|---|
| Firefly III 6.7.21 | 8090 | nonce + `strict-dynamic` | server-render (Laravel) ส่ง `Permissions-Policy: microphone=()` (nginx เปิดเป็น `self`) |
| Planka 2.3.1 | 8091 | ไม่มี | SPA + socket.io (HTML มี `</body>` เกินมาหนึ่งตัวในหน้าของ Planka เอง สคริปต์ยังอยู่ใน body และทำงานปกติ) |

## ข้อจำกัด
- CSP ที่มีแค่ `default-src` (ไม่มี `script-src` / `connect-src`) ยังไม่รองรับ ต้องเติมการจัดการในไฟล์นี้ก่อน
- CSP ที่ส่งเป็น `<meta http-equiv>` ในหน้า HTML แทน header nginx แก้ไม่ได้
- หน้า HTML ที่ไม่มี `</body>` จะไม่ถูกแทรก widget
- `Permissions-Policy` ที่จำกัดไมค์แบบอื่น (เช่น `microphone=("https://x")`) หรือ header `Feature-Policy` แบบเก่า ยังไม่ปรับให้ ปุ่มไมค์จะไม่แสดง
- แก้ไฟล์นี้แล้ว ต้องสั่งให้ container ของ nginx อ่านใหม่ เช่น `docker compose up -d --force-recreate proxy`
  หรือ `docker exec <proxy> sh -c '/docker-entrypoint.d/20-envsubst-on-templates.sh && nginx -s reload'` (ไม่หยุด container)

## ใช้กับที่ติดตั้งจริง
ใช้ไฟล์นี้กับ nginx ที่มีอยู่แล้วได้ โดยตั้ง `UPSTREAM` ชี้ไปที่ระบบเดิม และตั้ง `ASSISTANT_URL` / `ASSISTANT_WS` เป็นโดเมนจริงของ backend (https / wss)

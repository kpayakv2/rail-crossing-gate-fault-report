# ส่งต่องาน: LINE → n8n → เว็บเครื่องกั้นถนน

อัปเดตล่าสุด: 15 ธ.ค. 2569 (เวลาไทย) — เพิ่มความทนทานต่อ Gemini 429 (`maxTries: 5`, `forwardStatus = "ocr_failed"`), รองรับ replay รูปที่ OCR ล้มเหลวย้อนหลัง, และแก้กฎอ่านรูป/ตัวแยกข้อความเข้าของ 5 แขวงจริง

## สถานะสั้น ๆ

| ส่วน | สถานะ |
|---|---|
| LINE OA เครื่องกั้น | ตั้ง Webhook มาที่ n8n แล้ว มีข้อความและรูปจริงเข้ามา |
| `LINE Gate Relay + Backup` (`JJrKCWOUipnwcFFj`) | **เผยแพร่และใช้งานจริงแล้ว** (`ebbc1f33-346f-4872-aa3f-4f7d04974c0f`, `active: true`): รับข้อความ+ดึงรูป+`senderUserId` ลง `line_gate_images` + OCR + ส่งต่อรูปเข้าเว็บ + แจ้ง `unsend` |
| Sub-workflow `Gate OCR Read Image` (`0KC72p4AAS7zv1Gi`) | **เผยแพร่และใช้งานจริงแล้ว** (`a5901871-b9da-4bf7-a001-23662af24467`, `active: true`): `models/gemini-3.6-flash`, `maxOutputTokens: 32768`, ตั้ง retry `maxTries: 5` ห่าง `5000ms` และคุม prompt ไม่นับเครื่องไม่ได้ใช้งาน/ยกเลิกแล้วใน `normal`, กรองอุปกรณ์นอก `ก.0`–`ข.2`, กันซ้ำ `open_fault_items`/`resolved_items`, บังคับภาษาไทย |
| Sub-workflow `Gate Process and Forward Image` (`fZ9aryKaBadAWD5p`) | **เผยแพร่และใช้งานจริงแล้ว** (`66141124-79b9-4924-b73c-bb6a149d8b77`, `active: true`): อ่านแถวจาก `line_gate_images`, ใช้ผล OCR เดิมถ้าอ่านแล้ว, รวมสาขาผ่าน `Combine OCR Payload`, ส่งรูป+`senderUserId`+OCR JSON เข้าเว็บ แล้วตั้ง `forwardStatus = 'ocr_failed'` เมื่อ HTTP 200/201 แต่ `ocrStatus === 'failed'` |
| `LINE Gate Replay Failed` (`rGlr5fsgIxaiFepy`) | **พร้อมใช้ (กดรันเอง, `active: false`)** (`a187fdee-3ce0-48f9-84c6-40bb3e24581b`): ดึงแถวรูปที่ `forwardStatus != 'forwarded'` หรือ `ocrStatus = 'failed'` แล้วกรอง `fetchStatus = 'fetched'` เพื่ออ่าน OCR ซ้ำและส่งทับแถวเดิมแบบ idempotent |
| เซิร์ฟเวอร์ gate + Cloudflare Tunnel | รันบนเครื่องของกาน (`127.0.0.1:8000` -> `gate.smilesboo.com`) จัดการและเฝ้าระวังผ่าน `tools/run/gate_supervisor.py` (log ที่ `C:\gate-data\logs\`) และตั้งเปิดอัตโนมัติพร้อม Windows แล้ว |

## ลำดับการทำงาน (ระยะที่ 1 + ระยะที่ 2)

```mermaid
flowchart LR
  LINE["LINE OA เครื่องกั้น"] -->|"POST + X-Line-Signature"| WH["n8n Webhook /webhook/line-gate"]
  WH -->|"ตอบ 200 ทันที"| LINE
  WH --> CAP["Capture Raw Body"] --> DT1["line_gate_inbox (insert pending)"]
  DT1 --> FWD["HTTP POST /webhook/line"] --> DT2["Update forwarded/failed"]
  DT1 --> EXT["Extract Image & Unsend Events"]
  EXT -->|"image (line)"| FETCH["Fetch LINE Image (LINE OA Gate Bearer)"] --> STORE["line_gate_images (insert)"]
  STORE -->|"fetched"| SUB2["Gate Process and Forward Image"]
  SUB2 -->|"ไม่มี OCR / failed"| SUB1["Gate OCR Read Image (Gemini 3.6 Flash, retry 5x5s)"] --> SAVEOCR["อัปเดต ocrStatus/ocrEngine/ocrText"] --> COMBINE["Combine OCR Payload"]
  SUB2 -->|"มี OCR แล้ว"| COMBINE --> POSTWEB["HTTP POST /api/internal/line-images (Gate Server Internal Bearer)"] --> UPDIMG["อัปเดต forwardStatus (forwarded / ocr_failed / failed)"]
  EXT -->|"unsend"| DEL["ลบแถวใน line_gate_images"] --> UNSEND["HTTP POST /api/internal/line-images/unsend"]
```

- URL ใน LINE Developers Console: `https://n8n.smilesboo.com/webhook/line-gate`
- ข้อมูล n8n API / Data Tables อยู่ในโปรเจกต์ส่วนตัวของกาน (`Payak Aonanoy <payak46@gmail.com>`, ID `hZLJoMrIsNLUOM6N`):
  - `line_gate_inbox` (`sm1BzW4QyZdQabCH`): `received_at`, `signature`, `raw_body`, `event_count`, `forward_status`, `forward_code`, `forward_response`, `forwarded_at`
  - `line_gate_images` (`Cvrt5t4fGEJXIBUe`): `messageId`, `webhookEventId`, `inboxId`, `receivedAt`, **`senderUserId`**, `imageSetId`, `imageSetIndex`, `imageSetTotal`, `contentProviderType`, `fetchStatus`, `fetchHttpCode`, `mimeType`, `byteSize`, `imageBase64`, `ocrStatus`, `ocrText`, `forwardStatus`, `ocrEngine`, `forwardHttpCode`, `forwardResponse`, `forwardedAt`
- Credential ที่อนุญาตใน n8n:
  - `LINE OA Gate (Bearer)` (`zfTlPVU3oewMykF6`, `httpBearerAuth`) — ดึงรูปจาก LINE Content API
  - `Google Gemini(PaLM) Api account` (`DRPwhwvtLQV5KO1z`, `googlePalmApi`) — Paid tier สำหรับ `models/gemini-3.6-flash`
  - `Gate Server Internal (Bearer)` (`7sgBnTXMG1vs3cvF`, `httpBearerAuth`) — ส่งรูป+OCR และ unsend เข้าเว็บ
  - `Gmail (Gate Alert)` (`Ehulk5zQJ0XSt1wI`, `gmailOAuth2`)
- **หมายเหตุ Cloudflare / WAF:** ทุก HTTP Request ไป `gate.smilesboo.com` ต้องตั้ง `User-Agent: LineBotWebhook/2.0`

## ฝั่งเว็บเซิร์ฟเวอร์ (#20)

- **ความลับแยกต่างหาก:** `tools/server.py` โหลด `GATE_INTERNAL_SECRET` จาก `<data_dir>/secrets/.env` (`C:\gate-data\secrets\.env`) อัตโนมัติ (นอก Git และนอก Google Drive) แยกจาก `LINE_CHANNEL_SECRET` สำหรับตรวจ Bearer token ที่:
  - `POST /api/internal/line-images` — บันทึกไฟล์รูปลง `C:\gate-data\images\` และแถว `line_image` (ถ้าระบุ `webhookEventId` เดิมตอน `ocr_status` ก่อนหน้ายังไม่ `done` แล้วส่งใหม่พร้อม `ocrStatus = 'done'` จะอัปเดตผล OCR ทับแถวเดิมและสร้างข้อเสนอแบบ idempotent โดยคืน HTTP `200` `updated_from_ocr: true`), แยกแขวงที่ยังไม่ลงทะเบียนใน `gate` เป็น `triage_status = 'other_district'`
  - `POST /api/internal/line-images/unsend` — บันทึก `line_unsent_tombstone`, ถอน/ทำเครื่องหมายข้อเสนอที่มาจากรูปนั้น, ลบไฟล์รูป และล้างข้อมูล
- **อายุการเก็บรูป (`POST /api/maintenance/cleanup`):**
  - `'รูปอื่น'` (`other_pending`) ที่ยังไม่ถูกเปลี่ยนเป็นรายงาน/ผูกเหตุขัดข้อง: ลบเมื่อพ้น **24 ชม.** (ยกเว้นรูปที่ `ocr_status = 'failed'` จะตั้ง `expires_at = None` เพื่อไม่ให้ถูกลบก่อนซ่อม/Replay)
  - รูปที่ติดรายงาน/ผูกเหตุขัดข้อง: เก็บไว้ตลอดช่วงที่เหตุยังค้าง และลบเมื่อพ้น **90 วัน** หลังปิดเหตุล่าสุดที่ผูกไว้ (หรือ 90 วันจากวันที่รายงาน/รับรูปหากไม่มีเหตุผูก)
- **หน้ายืนยันข้อเสนอและการนำเข้าอัตโนมัติระดับ 2 (`prototype/index.html` + `tools/server.py`):**
  - รายการจาก LINE ที่มั่นใจสูง (รู้แขวง + จับคู่ กม. เครื่องเดียว ≤ 50 ม. + ไม่ยกเลิก + มีโทรเลขหรือวันปิดจริง และไม่ใช่ `resolved_items` ที่ขาดวันแจ้ง) ถูกนำเข้าฐานจริงอัตโนมัติทั้ง 3 แบบ (เปิดเหตุ / อัปเดตความคืบหน้าที่ค่าเปลี่ยน / ปิดงาน) พร้อมบันทึก `daily_confirmation` (`method = 'line_auto'`) ให้อัตโนมัติ, ข้ามความคืบหน้าซ้ำที่ไม่มีค่าเปลี่ยน (`has_change = False`), และไม่สร้าง `type_count_mismatch` เดิมซ้ำหลังปัดตก
  - คิวหน้าเว็บเหลือเฉพาะข้อยกเว้นรอคนตรวจ พร้อมรายการล่าสุดที่ **"นำเข้าอัตโนมัติจาก LINE"** ซึ่งกด **"ย้อนกลับ (Undo)"** (`POST /api/proposals/<id>/undo`) ได้ทันทีหากคนยังไม่แก้ทับ, ปุ่มปัดตกหลายรายการพร้อมกัน (`POST /api/proposals/dismiss-batch`), และจัดแขวงทีเดียวทั้งชุด `imageSetId`
  - แสดงภาพต้นฉบับข้างข้อเสนอ พร้อมสลับหน้ารูปใน `imageSet` และคลิกขยาย (lightbox)
  - มีส่วนจัดการ **'รูปอื่น' (รอตรวจ 24 ชม.)**: `เป็นรายงาน`, `สร้างข้อเสนอจากรูปนี้`, `ผูกกับเหตุขัดข้อง` (ทำบนเว็บโดยใช้ `ocr_json` ที่เก็บไว้ ไม่ต้องยิงกลับไป n8n) และหมวดแสดงรูปจากแขวงอื่นแยกต่างหาก
- **บอตถามกลับเมื่อข้อความไม่ครบ (16 ธ.ค., ยังไม่เปิดใช้):** ข้อความแบบคำขึ้นต้น (`แจ้งเสีย`/`แจ้งซ่อม`/`ความคืบหน้า`/`แจ้งใช้ได้`) ที่ขาดแขวง เครื่องกั้น หรือหัวข้อบังคับ `server.py` ตอบคำถามพร้อมปุ่ม Quick Reply ทาง LINE Reply API (reply token หมดอายุแล้วค่อย push) แล้วรับ event `postback` และข้อความตอบบรรทัดเดียวของคนเดิมภายใน 15 นาที สถานะอยู่ในตาราง `line_ask` และกันกดซ้ำ/ส่งซ้ำด้วย `line_event_seen`
  - เปิดใช้: กานใส่ `LINE_CHANNEL_ACCESS_TOKEN` (channel access token ของ LINE OA เครื่องกั้น) ใน `C:\gate-data\secrets\.env` แล้ว `gate_supervisor.py restart` · ยังไม่ใส่ = ไม่ถาม ข้อความไม่ครบเป็นข้อเสนอรอคนตรวจทันทีแบบเดิม
  - ฝั่ง n8n ไม่ต้องแก้: ใน `n8n/workflows/line-gate-relay-backup.json` เส้น `LINE Webhook → Capture Raw Body → Store Raw Inbox → Forward to Gate Server` ส่ง body ดิบทุก event ไม่กรองชนิด event `postback` จึงมาถึง `server.py` เอง (JSON สำรองอาจเก่ากว่าตัวจริง ให้ทดสอบกดปุ่มจริงหนึ่งครั้งก่อนประกาศใช้ ถ้าต้องแก้ relay เป็นงานระดับ 2 ต้องขอกานก่อน)
  - ถ้า relay ส่งต่อช้า (เช่น ผ่าน `LINE Gate Replay Failed`) reply token จะหมดอายุ ระบบจะ push แทน ซึ่งนับโควตาข้อความของ LINE OA

## การเปิดใช้งานจริงและคำสั่งดูแลระบบ (#18 + #20 + #23)

1. ฝั่ง n8n อัปเดตและเผยแพร่แล้ว (15 ธ.ค. 2569) — `Gate OCR Read Image` (`a5901871-b9da-4bf7-a001-23662af24467`), `Gate Process and Forward Image` (`66141124-79b9-4924-b73c-bb6a149d8b77`), และ `LINE Gate Replay Failed` (`a187fdee-3ce0-48f9-84c6-40bb3e24581b`, manual trigger) (`LINE Gate Relay + Backup` คงเวอร์ชัน `ebbc1f33-346f-4872-aa3f-4f7d04974c0f`)
2. ฝั่งเครื่องของกานจัดการผ่าน `tools/run/gate_supervisor.py` (`start` / `stop` / `restart` / `status`) และตั้งเปิดอัตโนมัติเมื่อเข้า Windows ไว้ผ่าน `tools/run/install_windows_startup.py` (`Startup\start-gate-services.cmd` -> `C:\gate-data\run-gate-startup.py` รอ Google Drive `G:` แล้วค่อยเปิดบริการ)
3. หลังอัปเดตโค้ด `tools/server.py` ให้รัน `python tools/run/gate_supervisor.py restart` เพื่อให้ `migrate_db` และ endpoint ใหม่ทำงานทันที

## ข้อควรรู้

- ห้ามคัดลอก `groupId`, `userId`, `messageId`, ข้อความ/รูปจริง หรือรหัสลับจาก n8n มาลงรีโป (`docs/adr/0001-n8n-agent-access-rules.md`)
- ไฟล์สำรอง workflow อยู่ใน [n8n/workflows/](../n8n/workflows/) (`gate-ocr-read-image.json`, `gate-process-and-forward-image.json`, `line-gate-relay-backup.json`, `line-gate-replay-failed.json`)

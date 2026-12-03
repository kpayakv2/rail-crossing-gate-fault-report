# ส่งต่องาน: LINE → n8n → เว็บเครื่องกั้นถนน

อัปเดตล่าสุด: 3 ธ.ค. 2569 (เวลาไทย) — รองรับระยะที่ 2 (#18 OCR รูปบน n8n + #20 รับรูป/แสดงข้างข้อเสนอ/จัดการรูปอื่น/เก็บรูป 90 วัน/unsend)

## สถานะสั้น ๆ

| ส่วน | สถานะ |
|---|---|
| LINE OA เครื่องกั้น | ตั้ง Webhook มาที่ n8n แล้ว มีข้อความและรูปจริงเข้ามา |
| `LINE Gate Relay + Backup` (`JJrKCWOUipnwcFFj`) | รุ่นที่ใช้อยู่ (`348a8674-...`) รับข้อความ+ดึงรูปลง `line_gate_images` / รุ่นร่าง (`0ec33418-...`) เพิ่ม OCR+ส่งต่อรูปเข้าเว็บและแจ้ง `unsend` (รอยืนยัน publish หลังรีสตาร์ตเซิร์ฟเวอร์) |
| Sub-workflow `Gate OCR Read Image` (`0KC72p4AAS7zv1Gi`) | **ร่างพร้อมใช้**: รองรับ `ocrProvider` (`gemini` = `models/gemini-3.6-flash`, `maxOutputTokens: 32768`; `typhoon_local` placeholder; `skip`) |
| Sub-workflow `Gate Process and Forward Image` (`fZ9aryKaBadAWD5p`) | **ร่างพร้อมใช้**: อ่านแถวจาก `line_gate_images`, ใช้ผล OCR เดิมถ้าอ่านแล้ว, ส่งรูป+OCR JSON เข้าเว็บ แล้วอัปเดตสถานะ |
| `LINE Gate Replay Failed` (`rGlr5fsgIxaiFepy`) | **ร่างพร้อมใช้**: เพิ่มสาขาส่งซ้ำแถวรูปที่ `fetchStatus=fetched` และ `forwardStatus=failed` |
| เซิร์ฟเวอร์ gate + Cloudflare Tunnel | รันบนเครื่องของกาน (`127.0.0.1:8000` -> `gate.smilesboo.com`) — ต้องรีสตาร์ตหลังอัปเดตโค้ดเพื่อให้ `migrate_db` และ `/api/internal/line-images*` ทำงาน |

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
  SUB2 -->|"ยังไม่มี OCR"| SUB1["Gate OCR Read Image (Gemini 3.6 Flash)"] --> SAVEOCR["อัปเดต ocrStatus/ocrEngine/ocrText"] --> POSTWEB
  SUB2 -->|"มี OCR แล้ว"| POSTWEB["HTTP POST /api/internal/line-images (Gate Server Internal Bearer)"] --> UPDIMG["อัปเดต forwardStatus/Code/Response/At"]
  EXT -->|"unsend"| DEL["ลบแถวใน line_gate_images"] --> UNSEND["HTTP POST /api/internal/line-images/unsend"]
```

- URL ใน LINE Developers Console: `https://n8n.smilesboo.com/webhook/line-gate`
- ข้อมูล n8n API / Data Tables อยู่ในโปรเจกต์ส่วนตัวของกาน (`Payak Aonanoy <payak46@gmail.com>`, ID `hZLJoMrIsNLUOM6N`):
  - `line_gate_inbox` (`sm1BzW4QyZdQabCH`): `received_at`, `signature`, `raw_body`, `event_count`, `forward_status`, `forward_code`, `forward_response`, `forwarded_at`
  - `line_gate_images` (`Cvrt5t4fGEJXIBUe`): `messageId`, `webhookEventId`, `inboxId`, `receivedAt`, `imageSetId`, `imageSetIndex`, `imageSetTotal`, `contentProviderType`, `fetchStatus`, `fetchHttpCode`, `mimeType`, `byteSize`, `imageBase64`, `ocrStatus`, `ocrText`, `forwardStatus`, **`ocrEngine`**, **`forwardHttpCode`**, **`forwardResponse`**, **`forwardedAt`**
- Credential ที่อนุญาตใน n8n:
  - `LINE OA Gate (Bearer)` (`zfTlPVU3oewMykF6`, `httpBearerAuth`) — ดึงรูปจาก LINE Content API
  - `Google Gemini(PaLM) Api account` (`DRPwhwvtLQV5KO1z`, `googlePalmApi`) — Paid tier สำหรับ `models/gemini-3.6-flash`
  - `Gate Server Internal (Bearer)` (`7sgBnTXMG1vs3cvF`, `httpBearerAuth`) — ส่งรูป+OCR และ unsend เข้าเว็บ
  - `Gmail (Gate Alert)` (`Ehulk5zQJ0XSt1wI`, `gmailOAuth2`)
- **หมายเหตุ Cloudflare / WAF:** ทุก HTTP Request ไป `gate.smilesboo.com` ต้องตั้ง `User-Agent: LineBotWebhook/2.0`

## ฝั่งเว็บเซิร์ฟเวอร์ (#20)

- **ความลับแยกต่างหาก:** `tools/server.py` โหลด `GATE_INTERNAL_SECRET` จาก `<data_dir>/secrets/.env` (`C:\gate-data\secrets\.env`) อัตโนมัติ (นอก Git และนอก Google Drive) แยกจาก `LINE_CHANNEL_SECRET` สำหรับตรวจ Bearer token ที่:
  - `POST /api/internal/line-images` — บันทึกไฟล์รูปลง `C:\gate-data\images\` และแถว `line_image`, กรณีแขวงขอนแก่นสร้าง/รวมข้อเสนอจาก `ocrResult` (รองรับหลายรูปใน `imageSetId` เรียงตาม `imageSetIndex` และกันซ้ำ), กรณีแขวงอื่นที่ยังไม่ลงทะเบียนใน `gate` จะแยกเก็บเป็น `triage_status = 'other_district'` โดยไม่ไปจับคู่กับเครื่องกั้นขอนแก่น
  - `POST /api/internal/line-images/unsend` — บันทึก `line_unsent_tombstone`, ถอน/ทำเครื่องหมายข้อเสนอที่มาจากรูปนั้น, ลบไฟล์รูป และล้างข้อมูล
- **อายุการเก็บรูป (`POST /api/maintenance/cleanup`):**
  - `'รูปอื่น'` (`other_pending`) ที่ยังไม่ถูกเปลี่ยนเป็นรายงาน/ผูกเหตุขัดข้อง: ลบเมื่อพ้น **24 ชม.**
  - รูปที่ติดรายงาน/ผูกเหตุขัดข้อง: เก็บไว้ตลอดช่วงที่เหตุยังค้าง และลบเมื่อพ้น **90 วัน** หลังปิดเหตุล่าสุดที่ผูกไว้ (หรือ 90 วันจากวันที่รายงาน/รับรูปหากไม่มีเหตุผูก)
- **หน้ายืนยันข้อเสนอ (`prototype/index.html`):**
  - แสดงภาพต้นฉบับข้างข้อเสนอ พร้อมสลับหน้ารูปใน `imageSet` และคลิกขยาย (lightbox)
  - มีส่วนจัดการ **'รูปอื่น' (รอตรวจ 24 ชม.)**: `เป็นรายงาน`, `สร้างข้อเสนอจากรูปนี้`, `ผูกกับเหตุขัดข้อง` (ทำบนเว็บโดยใช้ `ocr_json` ที่เก็บไว้ ไม่ต้องยิงกลับไป n8n) และหมวดแสดงรูปจากแขวงอื่นแยกต่างหาก

## ขั้นตอนเปิดใช้งานจริง (#18 + #20)

1. กานรีสตาร์ต `tools/server.py` บนเครื่องก่อน เพื่อให้ `migrate_db` สร้างตาราง `line_image` / `line_unsent_tombstone`, โหลด `GATE_INTERNAL_SECRET` จาก `C:\gate-data\secrets\.env`, และเปิด endpoint `/api/internal/line-images*`
2. ยืนยันในแชตเพื่อให้ AI `publish_workflow` สำหรับ `LINE Gate Relay + Backup` (`JJrKCWOUipnwcFFj`, draft `0ec33418-3ef0-4c28-b5da-3430a321fd43`) — ส่วน sub-workflow ทั้ง 2 ตัวและ `LINE Gate Replay Failed` ไม่มี production trigger จึงพร้อมถูกเรียกใช้งานทันทีที่บันทึกแล้ว

## ข้อควรรู้

- ห้ามคัดลอก `groupId`, `userId`, `messageId`, ข้อความ/รูปจริง หรือรหัสลับจาก n8n มาลงรีโป (`docs/adr/0001-n8n-agent-access-rules.md`)
- ไฟล์สำรอง workflow อยู่ใน [n8n/workflows/](../n8n/workflows/) (`gate-ocr-read-image.json`, `gate-process-and-forward-image.json`, `line-gate-relay-backup.json`, `line-gate-replay-failed.json`)

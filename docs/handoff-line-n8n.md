# ส่งต่องาน: LINE → n8n → เว็บเครื่องกั้นถนน

อัปเดตล่าสุด: 30 พ.ย. 2569 (เวลาไทย)

## สถานะสั้น ๆ

| ส่วน | สถานะ |
|---|---|
| LINE OA เครื่องกั้น (OA ใหม่ แยกจาก `loco`) | ตั้ง Webhook มาที่ n8n แล้ว บอตอยู่ในกลุ่มแล้ว มีข้อความจริงเข้ามา |
| n8n Workflow `LINE Gate Relay + Backup` | เปิดใช้งาน รับและเก็บข้อความครบ |
| ส่งต่อไป `gate.smilesboo.com/webhook/line` | **ผ่านแล้ว**: เปลี่ยน Channel Secret เป็นของ OA ใหม่ และส่งซ้ำ 5 รายการที่ค้าง ได้ `200` ครบ |
| n8n Workflow `LINE Gate Replay Failed` | กดรันเองได้ ใช้ส่งซ้ำแถว `failed` (ID `rGlr5fsgIxaiFepy`) |
| เซิร์ฟเวอร์ gate + Cloudflare Tunnel | รันอยู่บนเครื่องของกาน (`127.0.0.1:8000`) |

**ปัญหาเดิม (แก้แล้ว 30 พ.ย. 09:40):** `LINE_CHANNEL_SECRET` ที่เก็บไว้เป็นของ OA ตัวเก่า ข้อความจริงเลยโดนตอบ `401` ทั้งหมด เปลี่ยนคีย์ใน OpenBot Vault และรีสตาร์ตเซิร์ฟเวอร์แล้ว

**ยังไม่มีข้อเสนอใหม่บนหน้าเว็บ:** ทั้ง 5 รายการได้ `stored: 0` ซึ่งถูกตามที่ออกแบบไว้ เพราะเป็นการกด Verify, event ตอนบอตเข้ากลุ่ม, รูป 2 รูป และข้อความ "รับทราบครับ" ที่ `classify_line_text` จัดเป็น `other` ตามมติ #5 ต้องรอรายงานประจำวันที่เป็นข้อความตัวอักษรจริงก่อน

## ลำดับการทำงาน

```mermaid
flowchart LR
  LINE["LINE OA เครื่องกั้น"] -->|"POST + X-Line-Signature"| WH["n8n Webhook /webhook/line-gate"]
  WH -->|"ตอบ 200 ทันที"| LINE
  WH --> CAP["Capture Raw Body: แปลง binary เป็นข้อความ UTF-8"]
  CAP --> DT1["Data Table line_gate_inbox: insert สถานะ pending"]
  DT1 --> FWD["HTTP POST gate.smilesboo.com/webhook/line"]
  FWD --> DT2["Update สถานะ forwarded หรือ failed + รหัสตอบกลับ"]
  FWD -.->|"Cloudflare Tunnel"| GATE["tools/server.py บนเครื่องกาน ตรวจ HMAC-SHA256"]
```

- URL ที่ตั้งใน LINE Developers Console: `https://n8n.smilesboo.com/webhook/line-gate`
- n8n Workflow ID `JJrKCWOUipnwcFFj`, Data Table `line_gate_inbox` (ID `sm1BzW4QyZdQabCH`) อยู่ในโปรเจกต์ส่วนตัวของกาน
- ส่งต่อ Raw Body ทั้งก้อนแบบไม่แตะข้อมูล พร้อม `X-Line-Signature` ตัวเดิม ทำให้ฝั่ง gate ตรวจลายเซ็นเองได้ ไม่ต้องแก้โค้ด
- ตั้ง `User-Agent: LineBotWebhook/2.0` ไว้ ถ้าใช้ค่าเริ่มต้นของบางไลบรารี Cloudflare จะบล็อกด้วย `403 error 1010`
- ขั้นส่งต่อลองซ้ำ 3 ครั้ง ห่างกันครั้งละ 3 วินาที ถ้าส่งไม่ผ่านจะบันทึกเป็น `failed` และไปต่อ ไม่หยุด Workflow

### คอลัมน์ใน `line_gate_inbox`

`received_at`, `signature`, `raw_body`, `event_count`, `forward_status` (`pending` / `forwarded` / `failed`), `forward_code`, `forward_response`, `forwarded_at`

## ผลทดสอบ

| เวลา (ไทย) | แหล่ง | ผล |
|---|---|---|
| 29 พ.ย. 14:40 | สคริปต์ทดสอบ เซ็นด้วย Secret ที่เก็บไว้ (มีข้อความภาษาไทย) | `200` forwarded แปลว่าส่งต่อได้ตรงทุกไบต์ |
| 29 พ.ย. 14:41 | สคริปต์ทดสอบ ลายเซ็นปลอม | `401` failed ตามที่ควรเป็น |
| 29 พ.ย. 16:29 | LINE กด Verify (`events: []`) | `401` |
| 30 พ.ย. 08:44 | LINE event `join` (บอตเข้ากลุ่ม) | `401` |
| 30 พ.ย. 08:45–08:57 | LINE ข้อความจริง 3 รายการ (รูป 2, ข้อความ 1) | `401` |

แถวที่ 1–5 ในตารางเป็นข้อมูลทดสอบ (`destination: Urelaytest`) ลบได้ แถวที่ 1–2 ล้มเพราะตั้งค่าขั้นส่งต่อผิดรอบแรก ซึ่งแก้แล้ว
แถวที่ 6 เป็นต้นไปเป็นข้อมูลจริงจาก LINE

## ขั้นต่อไป

1. ~~ใส่ Channel Secret ของ OA ใหม่~~ ทำแล้ว 30 พ.ย.
2. ~~ส่งซ้ำแถวที่ `failed`~~ ทำแล้วผ่าน `LINE Gate Replay Failed` (กดรันเองได้ ยังไม่ได้ตั้งเวลา ถ้าจะให้รันเองอัตโนมัติ เพิ่ม Schedule Trigger ได้)
3. รอรายงานประจำวันที่เป็นข้อความตัวอักษรจริงในกลุ่ม แล้วเช็กว่ากลายเป็นข้อเสนอรอยืนยันบนหน้าเว็บ (`pending_proposals` ตอนนี้ `4`)
4. ข้อความรูปภาพยังไม่ได้ใช้ ฝั่ง gate อ่านเฉพาะข้อความตัวอักษร ถ้าจะใช้รูปต้องดึงจาก LINE Content API ด้วย Channel Access Token

## ข้อควรรู้

- เซิร์ฟเวอร์ gate กับอุโมงค์รันจากสคริปต์ในพื้นที่ทำงานของเอเจนต์ mind (`runtime-logs/run_gate_server.py`, `run_gate_tunnel.py`) ไม่ได้อยู่ในรีโป และอ่านคีย์จาก OpenBot Vault ตอนเริ่มรัน
- ถ้าคอมเครื่องนี้ปิด ข้อความยังถูกเก็บใน n8n แต่จะขึ้น `failed`
- 29 พ.ย. ช่วงเย็นเคยเจอ `n8n.smilesboo.com` ตอบ `530` (Cloudflare ต่อไปหาเครื่องที่รัน n8n ไม่ได้) ตอนนี้กลับมาแล้ว แต่ยังไม่ทราบสาเหตุ ช่วงที่ n8n ล่ม LINE ส่งข้อความไม่ถึง และข้อความช่วงนั้นจะไม่ถูกเก็บ
- `gate.smilesboo.com/webhook/line` ยังเปิดรับตรงอยู่ แต่มีการตรวจลายเซ็นกันไว้
- ในตารางมี `groupId` / `userId` ของ LINE เก็บอยู่ใน n8n เท่านั้น อย่าคัดลอกมาลงรีโป
- ทั้ง `LINE Gate Relay + Backup` (`JJrKCWOUipnwcFFj`) และ `LINE Gate Replay Failed` (`rGlr5fsgIxaiFepy`) ติดแท็ก `gate` แล้ว เก็บ JSON สำรองไว้ใน `n8n/workflows/` และมี Data Table `line_gate_images` (`Cvrt5t4fGEJXIBUe`) สำหรับเก็บรูปจาก LINE และลบเมื่อ unsend
- กติกาการเข้าถึง n8n สำหรับเอเจนต์ AI อยู่ที่ `docs/adr/0001-n8n-agent-access-rules.md`

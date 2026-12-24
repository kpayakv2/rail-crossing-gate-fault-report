# ปรับปรุงหน้าเว็บรายงานเครื่องกั้นถนนชำรุด

จัดทำโดย กาน (พยัคฆ์ อ่อนสระน้อย) แขวงบำรุงรักษาอาณัติสัญญาณขอนแก่น (สสญ.ขอ.)

**ส่วนหลักที่พร้อมส่งต่อให้ทีมนำไปเชื่อมต่อกับแกนระบบอื่น (เช่น แอปแขวง ส.101)** คือ **ฝั่งรับข้อมูลอัตโนมัติ (LINE → n8n → Gemini OCR/Parser → สัญญา JSON + จับคู่ กม.)** ส่วนเว็บต้นแบบ (`prototype/` + `tools/server.py`) เป็นเดโมอ้างอิงที่ทำงานได้จริงพร้อมความต้องการและภาพร่างจากการประชุมปรับปรุงระบบ 9 พ.ย. 2569

---

## ฝั่งรับข้อมูล (LINE → n8n → Gemini → สัญญา JSON)

ท่อรับข้อมูลแยกฝั่งรับข้อความ/รูปจาก LINE และงานอ่าน AI ไว้ใน n8n เพื่อส่งออกเป็น JSON ตามสัญญาเดียวกับตัวจับคู่ กม. ก่อนให้คนแขวงกดยืนยันเข้าแอปแกนหลัก

```mermaid
flowchart LR
  LINE["LINE OA เครื่องกั้น"] -->|"POST + X-Line-Signature"| WH["n8n Webhook<br/>/webhook/line-gate"]
  WH -->|"สำรอง raw body"| INBOX["line_gate_inbox"]
  WH -->|"ดึงรูป + senderUserId"| IMG["line_gate_images"]
  INBOX -->|"ข้อความ"| OCR["Gate OCR Read Image<br/>(Gemini 3.6 Flash)"]
  IMG -->|"รูปภาพ"| OCR
  OCR -->|"JSON ตาม schema"| SCHEMA["gemini-response-schema.json"]
  SCHEMA -->|"match_km ≤ 50 ม."| PARSER["tools/parse_line_report.py"]
  PARSER -->|"ข้อเสนอให้คนยืนยัน"| CORE["แอปแกนหลัก (ส.101) / เว็บเดโม"]
  CORE -->|"สรุปสถานะ"| MAP["แผนที่ ทส./รวก."]
```

### Workflows ใน [`n8n/workflows/`](n8n/workflows/)

| ไฟล์ | ชื่อ Workflow | หน้าที่ | สถานะ |
|---|---|---|---|
| [`n8n/workflows/line-gate-relay-backup.json`](n8n/workflows/line-gate-relay-backup.json) | `LINE Gate Relay + Backup` | รับ LINE Webhook, สำรอง raw body ลง `line_gate_inbox`, ดึงรูป + `senderUserId` ลง `line_gate_images`, ส่งต่อข้อความและเหตุการณ์ `unsend` | **ใช้งานจริง** |
| [`n8n/workflows/gate-ocr-read-image.json`](n8n/workflows/gate-ocr-read-image.json) | `Gate OCR Read Image` | Sub-workflow อ่านรูป/ข้อความด้วย Gemini (`models/gemini-3.6-flash`) แล้วคืนค่าเป็น JSON | **พร้อมใช้** |
| [`n8n/workflows/gate-process-and-forward-image.json`](n8n/workflows/gate-process-and-forward-image.json) | `Gate Process and Forward Image` | Sub-workflow อ่านแถวรูปจาก `line_gate_images`, เรียก OCR (แคชผลเดิม), ส่งรูป + `senderUserId` + OCR JSON เข้าปลายทาง | **ใช้งานจริง** |
| [`n8n/workflows/line-gate-replay-failed.json`](n8n/workflows/line-gate-replay-failed.json) | `LINE Gate Replay Failed` | กดรันส่งซ้ำแถวข้อความและรูปที่ส่งไม่สำเร็จ (`failed`) | **พร้อมใช้** |

### เอกสารและสัญญาเชื่อมต่อ (สำหรับทีมพัฒนาแกนหลัก)

- [`docs/merge-scope/field-schema.md`](docs/merge-scope/field-schema.md) — สัญญาข้อมูล 4 ชั้น, ช่อง JSON (`open_fault_items`, `resolved_items`, `out_of_service_items`), กติกาจับคู่ กม., และตัวอย่างเรียก Gemini จาก Apps Script
- [`docs/merge-scope/gemini-response-schema.json`](docs/merge-scope/gemini-response-schema.json) — JSON Schema กลางที่ใช้ร่วมกันทั้งข้อความและรูป
- [`docs/merge-scope/examples/`](docs/merge-scope/examples/) — ตัวอย่างข้อความสมมติ 4 เคส (`01-fault-notice`, `02-progress`, `03-resolved`, `04-other`) พร้อมผลอ่าน JSON
- [`docs/handoff-line-n8n.md`](docs/handoff-line-n8n.md) — รายละเอียด Data Tables, endpoint ปลายทาง (`/webhook/line`, `/api/internal/line-images`, `/api/internal/line-images/unsend`), และนโยบายเก็บรูป 24 ชม. / 90 วัน
- [`docs/adr/0001-n8n-agent-access-rules.md`](docs/adr/0001-n8n-agent-access-rules.md) — กติกาความปลอดภัยและเขตอนุญาตสำหรับ n8n
- [`tools/parse_line_report.py`](tools/parse_line_report.py) — โค้ดจับคู่ กม. (`match_km` ≤ 50 ม.) และสร้างข้อเสนอจากผลอ่าน

### ตรวจสัญญา JSON และตัวแยกข้อความ LINE

```powershell
$env:PYTHONIOENCODING = "utf-8"
python tools/test_merge_scope_contract.py -v
python tools/test_parse_line_report.py -v
```

> **ข้อควรระวังเรื่องข้อมูลจริงและความลับ:** ห้ามนำ `groupId`, `userId`, ข้อความจริง/รูปจริงจาก LINE หรือค่าลับ (`LINE_CHANNEL_SECRET`, `GATE_INTERNAL_SECRET`, API key) ขึ้นรีโปหรือ Issue/PR (อ่านกติกาทีมเต็มที่ [`CONTRIBUTING.md`](CONTRIBUTING.md))

---

## ลิงก์อ้างอิง (ภาพร่างและเอกสารเดิม)
- ภาพร่าง (Claude Design): https://claude.ai/artifact/PXrx3RXyiuHtAhKwXwRQvj
- ข้อเสนอปรับปรุงระบบ (Claude Docs): https://claude.ai/artifact/H5RheWD4uRLpCdip9U1rjY
- บันทึกการประชุม 9 พ.ย. 2569 (Claude Docs): https://claude.ai/artifact/Uian4iaynhftBfuDt9NPGm

## โครงสร้างรีโป
```
CLAUDE.md              บริบทสำหรับเอเจนต์ AI
CONTEXT.md             คำศัพท์มาตรฐาน
CONTRIBUTING.md        กติกาทีม การรันทดสอบ และการเปิด PR
.github/               GitHub Actions CI, CODEOWNERS และเทมเพลต Issue/PR
n8n/workflows/         ไฟล์สำรอง workflow ของท่อรับข้อมูล LINE → n8n → Gemini
docs/merge-scope/      สัญญา JSON ฝั่งรับข้อมูล (LINE + Gemini Parser → ส.101) และตัวอย่าง 4 เคส
docs/handoff-line-n8n.md  รายละเอียดการเชื่อมต่อ LINE → n8n → เว็บเครื่องกั้น
docs/requirements.md   ความต้องการหน้าเว็บ 5 หน้า + ค่าในช่องเลือก
docs/plan.md           สถานะ การตัดสินใจ งานค้าง
docs/README.md         บอกว่าไฟล์ใน docs อยู่ตรงไหน
design/claude-design/  ไฟล์ภาพร่าง .dc.html 5 หน้า + canvas.json
design/assets/         ภาพแผนที่ที่ใช้ในภาพร่าง
data/source/           ข้อมูลต้นทาง: Excel เครื่องกั้น, เขตรับผิดชอบ, แบบรายงาน 151, แผนที่ รฟท., รายงาน LINE, ถอดความประชุม
data/seed.json         ตัวเลขตั้งต้น พิกัดเครื่องกั้นที่ชำรุด และตารางรูป /_blob/
data/khonkaen.sql      ฐานข้อมูล SQLite ในรูปไฟล์ข้อความสำหรับดู diff ใน git และรีเซ็ตข้อมูล
prototype/             หน้าเว็บเดโม (index.html + data.js)
data/registry_lamchi.json  ทะเบียนเครื่องกั้นแขวงลำชี (ร่าง รอแขวงยืนยัน)
data/registry_nakhonsawan.json  ทะเบียนเครื่องกั้นแขวงนครสวรรค์ (ร่าง รอแขวงยืนยัน)
data/registry_lampang.json  ทะเบียนเครื่องกั้นแขวงลำปาง (ร่าง รอแขวงยืนยัน)
data/registry_kaengkhoi.json  ทะเบียนเครื่องกั้นแขวงแก่งคอย (ร่าง รอแขวงยืนยัน)
data/gate_codes.json  รหัสถาวรของเครื่องกั้นทุกเครื่อง (ห้ามลบหรือเปลี่ยนรหัสที่ออกแล้ว)
tools/gate_codes.py  ออกรหัสให้เครื่องใหม่หลังสร้างทะเบียน และเติมรหัสในฐานเก่า
tools/build_crossing_registries.py  สร้างทะเบียนร่าง 5 แขวงจากบัญชีทางผ่าน (ระบุไฟล์ด้วย --xlsx)
tools/parse_line_report.py  ตัวแยกข้อความและจับคู่ กม. จากรายงาน LINE / OCR JSON
tools/build_lamchi_registry.py  สร้างทะเบียนลำชีจาก Excel ใน data/source/
tools/build_nakhonsawan_registry.py, tools/build_lampang_registry.py  สร้างทะเบียนนครสวรรค์และลำปาง
tools/build_kaengkhoi_registry.py  สร้างทะเบียนแก่งคอยจากตารางที่จัดจาก PDF
tools/build_question_files.py  สร้างไฟล์คำถามถึงแขวง (docs/คำถามถึงแขวง/)
tools/build_answer_page.py  สร้างข้อมูลของหน้าตอบคำถามรวมทุกแขวง (answer-page/questions.json)
tools/import_khaengs.py     นำทะเบียนร่าง 4 แขวงเข้าฐานข้อมูลเดโมแยก (data/runtime/all-khaeng.db)
answer-page/                หน้าตอบคำถามรวมทุกแขวง (artifact)
tools/init_db.py       นำเข้าทะเบียนจาก xlsx ลงฐานข้อมูล SQLite และส่งออก data/khonkaen.sql
tools/server.py        เว็บเซิร์ฟเวอร์ + API ฐานข้อมูล + LINE webhook (ใช้เฉพาะไลบรารีมาตรฐาน Python)
tools/run/             สคริปต์เปิด-ปิดและเฝ้าระวัง server + cloudflared และเปิดอัตโนมัติพร้อม Windows
tools/map/             สคริปต์ทำภาพแผนที่
```

## รันเว็บเดโมอ้างอิงบนเครื่อง (Windows + Python มาตรฐาน)

ไม่ต้องติดตั้งแพ็กเกจเพิ่ม ใช้ Python 3 ที่ติดตั้งในเครื่องได้เลย (โฟลเดอร์มีอักษรไทย ให้ตั้ง `PYTHONIOENCODING=utf-8`):

```powershell
$env:PYTHONIOENCODING = "utf-8"
python tools/server.py --port 8000
```

หรือเปิดทั้งเว็บเซิร์ฟเวอร์และ Cloudflare Tunnel แบบเบื้องหลังพร้อมเปิดอัตโนมัติเมื่อเข้า Windows (รายละเอียดเพิ่มเติมใน `tools/run/README.md`):

```powershell
$env:PYTHONIOENCODING = "utf-8"
python tools/run/gate_supervisor.py start     # หรือ status / restart / stop
python tools/run/install_windows_startup.py   # ติดตั้งให้รันอัตโนมัติพร้อม Windows
```

เปิดเบราว์เซอร์ไปที่ `http://localhost:8000` (หรือรันผ่านคอนฟิกใน `.claude/launch.json`)

- **เริ่มใหม่ (ล้างกลับเป็นข้อมูลตัวอย่างเริ่มต้น):**
  - กดปุ่ม **"เริ่มใหม่"** บนแถบหัวเว็บ หรือรันคำสั่ง:
    ```powershell
    python tools/server.py --reset
    ```
- **ฐานข้อมูล SQLite กับ Google Drive:**
  - ไฟล์ SQLite ตอนรันอยู่ที่ `data/runtime/khonkaen.db` (ถูก ignore ใน `.gitignore` เพื่อไม่ให้ซิงก์ชนกับ Google Drive)
  - ทุกการแก้ไขผ่าน API จะส่งออกเป็นไฟล์ข้อความ `data/khonkaen.sql` อัตโนมัติ

## ตั้งค่า LINE Webhook (ไม่ใส่ค่าลับใน git)

สร้างไฟล์ `.env` ที่รากรีโป (ถูก ignore ใน `.gitignore` แล้ว):

```env
LINE_CHANNEL_SECRET=ค่าที่ได้จากแท็บ_Basic_settings
LINE_CHANNEL_ACCESS_TOKEN=ค่าที่ได้จากแท็บ_Messaging_API
```

endpoint รับ webhook คือ `POST /webhook/line` (ตรวจลายเซ็น `X-Line-Signature` ด้วย HMAC-SHA256 กับ body ดิบก่อนบันทึกเสมอ)

## รันชุดทดสอบทั้งหมด

ติดตั้งแพ็กเกจเสริมสำหรับชุดทดสอบ (`pip install openpyxl jsonschema`) ดูรายละเอียดเพิ่มเติมที่ [`CONTRIBUTING.md`](CONTRIBUTING.md):

```powershell
$env:PYTHONIOENCODING = "utf-8"
python -m unittest discover -s tools -p "test_*.py" -v
```

### ใช้ชุดทดสอบใน VS Code

เปิดโฟลเดอร์รีโปใน VS Code แล้วเลือก Python interpreter 3.12 ขึ้นไป จากแถบ **Testing** จะค้นพบชุดทดสอบ `unittest` ใน `tools/` ตามคำสั่ง CI หากต้องการไล่ทีละขั้น ให้เลือก **Python: Debug unit tests (tools)** ใน Run and Debug

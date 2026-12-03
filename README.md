# ปรับปรุงหน้าเว็บรายงานเครื่องกั้นถนนชำรุด

ภาพร่างหน้าเว็บ 5 หน้า เดโมทำงานจริงสำหรับแขวงขอนแก่น และความต้องการสำหรับทีมพัฒนา จากการประชุมปรับปรุงระบบ 9 พ.ย. 2569
จัดทำโดย กาน (พยัคฆ์ อ่อนสระน้อย) แขวงบำรุงรักษาอาณัติสัญญาณขอนแก่น (สสญ.ขอ.)

## ลิงก์
- ภาพร่าง (Claude Design): https://claude.ai/artifact/PXrx3RXyiuHtAhKwXwRQvj
- ข้อเสนอปรับปรุงระบบ (Claude Docs): https://claude.ai/artifact/H5RheWD4uRLpCdip9U1rjY
- บันทึกการประชุม 9 พ.ย. 2569 (Claude Docs): https://claude.ai/artifact/Uian4iaynhftBfuDt9NPGm

## โครงสร้าง
```
CLAUDE.md              บริบทสำหรับ Claude Code
CONTEXT.md             คำศัพท์มาตรฐาน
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

## รันเดโมบนเครื่อง (Windows + Python มาตรฐาน)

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

## รันชุดทดสอบ

```powershell
$env:PYTHONIOENCODING = "utf-8"
python tools/test_init_db.py
python tools/test_server.py
python tools/test_build_lamchi_registry.py
python tools/test_build_north_registries.py
python tools/test_build_question_files.py
python tools/test_build_answer_page.py
python tools/test_import_khaengs.py
python tools/test_build_kaengkhoi_registry.py
python tools/test_gate_supervisor.py
```

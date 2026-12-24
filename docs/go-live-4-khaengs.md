# คู่มือขึ้นระบบจริง 4 แขวงใหม่ (ลำชี · นครสวรรค์ · ลำปาง · แก่งคอย)

คู่มือนี้ใช้สำหรับนำทะเบียนร่าง 4 แขวง (`data/registry_lamchi.json`, `data/registry_nakhonsawan.json`, `data/registry_lampang.json`, `data/registry_kaengkhoi.json`) ขึ้นเว็บจริงบน `C:\gate-data` พร้อมระบบบัญชีผู้ใช้และรหัสผ่าน 6 บัญชี โดยไม่กระทบข้อมูลเดิมของแขวงขอนแก่น และไม่ปล่อยให้เว็บจริงรีเซ็ตฐานข้อมูลได้

> [!CAUTION]
> - ห้ามแก้ข้อมูลจริงก่อนสำรองด้วย `tools/backup_gate_data.py` และตรวจ `integrity_check = "ok"` เรียบร้อยแล้ว
> - ห้ามสั่งรัน `--allow-reset` บนเครื่องจริงเด็ดขาด (ค่าเริ่มต้นของ `tools/server.py` ปิด `/api/reset` เป็น `403` อยู่แล้ว)

---

## 1. ซ้อมบนสำเนาชั่วคราวก่อนขึ้นจริง (แนะนำให้ทำทุกครั้ง)

คัดลอก `C:\gate-data` ไปไว้ในโฟลเดอร์ชั่วคราว เช่น `C:\temp\gate-rehearsal` แล้วทดสอบนำเข้า + ตั้งรหัสผ่าน + เปิดเซิร์ฟเวอร์บนพอร์ตแยก `8010`:

```powershell
$env:PYTHONIOENCODING = "utf-8"

# 1) สำรอง/คัดลอกข้อมูลจริงไปโฟลเดอร์ซ้อม
python tools\backup_gate_data.py backup --data-dir C:\gate-data --out-dir C:\temp\gate-rehearsal

# 2) ทดลองนำเข้า 4 แขวงลงฐานซ้อม (ระบุวันที่เปิดใช้งานจริงเป็น --live-since YYYY-MM-DD)
python tools\import_khaengs.py --db C:\temp\gate-rehearsal\khonkaen.db --live-since 2026-12-05

# 3) ทดลองตั้งรหัสผ่าน (พิมพ์แบบซ่อนตัวอักษร)
python tools\manage_accounts.py set-passwords --db C:\temp\gate-rehearsal\khonkaen.db

# 4) ทดลองเปิดเว็บซ้อมที่พอร์ต 8010 (คนละพอร์ตกับเว็บจริง)
python tools\server.py --host 127.0.0.1 --port 8010 --data-dir C:\temp\gate-rehearsal
```

ตรวจบนเบราว์เซอร์ที่ `http://127.0.0.1:8010`:
- ก่อนล็อกอิน ต้องเห็นหน้า **เข้าสู่ระบบ** (และเมื่อเรียก `/api/bootstrap` ตรงๆ ต้องได้ `401`)
- ล็อกอินด้วย `hq`, `khonkaen`, `lampang` แล้วตรวจ:
  - ยอดรวมทั้งประเทศหน้าภาพรวม = **1,247** เครื่อง
  - แขวงขอนแก่น: **180** เครื่อง + เหตุค้าง/ประวัติ/รูป LINE เดิมอยู่ครบ
  - แขวงลำชี: **124** เครื่องใช้งาน + ยกเลิกแล้ว **3** แห่ง
  - แขวงนครสวรรค์: **96** เครื่องใช้งาน + ยกเลิกแล้ว **12** แห่ง
  - แขวงลำปาง: **110** เครื่องใช้งาน + ข้อเสนอจาก `151.pdf` รอยืนยัน **4** แห่ง
  - แขวงแก่งคอย: **57** เครื่องใช้งาน
- เมื่อทดสอบเสร็จ กด `Ctrl+C` เพื่อปิดเซิร์ฟเวอร์ซ้อม แล้วลบ `C:\temp\gate-rehearsal` เมื่อไม่ใช้แล้ว

---

## 2. ขั้นตอนขึ้นระบบจริงบน `C:\gate-data`

### ขั้นที่ 1: หยุดบริการเว็บจริงชั่วคราว

ปิดตัวควบคุม `gate_supervisor.py` / Scheduled Task หรือโปรเซสของเซิร์ฟเวอร์จริงให้เรียบร้อย เพื่อไม่ให้มีการเขียน SQLite / WAL ระหว่างนำเข้าข้อมูล

```powershell
# ตรวจว่าไม่มี python รัน tools\server.py หรือ gate_supervisor.py ค้างอยู่
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "server\.py|gate_supervisor\.py" } | Select-Object ProcessId, CommandLine
```

### ขั้นที่ 2: สำรองข้อมูล `C:\gate-data` ทั้งโฟลเดอร์

```powershell
$env:PYTHONIOENCODING = "utf-8"
python tools\backup_gate_data.py backup --data-dir C:\gate-data --out-dir C:\gate-backups\before-4-khaengs-$(Get-Date -Format yyyyMMdd_HHmmss)
```

ตรวจสอบผล JSON ที่พิมพ์ออกมา:
- `"db_integrity": "ok"`
- มีไฟล์ `backup_manifest.json`, `khonkaen.db`, และโฟลเดอร์สื่อ (`line_images`, `uploads`, ฯลฯ) ครบ

### ขั้นที่ 3: รันสคริปต์นำเข้า 4 แขวง

```powershell
python tools\import_khaengs.py --db C:\gate-data\khonkaen.db --live-since (Get-Date -Format yyyy-MM-dd)
```

ตรวจสอบผล JSON ที่พิมพ์ออกมา:
- `"active_gates_after"`: แสดงขอนแก่น 180 + ลำชี 124 + นครสวรรค์ 96 + ลำปาง 110 + แก่งคอย 57
- `"retired_gates"`: รวม 15 แห่ง (ลำชี 3 + นครสวรรค์ 12)
- `"unknown_status_applied"`: 13 แห่ง (ลำชี 3 + นครสวรรค์ 10)
- `"resolved_fixes_applied"`: 5 รายการ (`นว-31`, `ลป-10`, `ลช-07`, `ลช-08`, `ลช-10`) พร้อมประวัติใน `registry_history`
- `"lampang_151_proposals"`: 4 ข้อเสนอ
- ถ้ารันซ้ำอีกครั้งโดยไม่แก้ไฟล์ข้อมูล สคริปต์ต้อง idempotent (ไม่สร้างเครื่องกั้นหรือข้อเสนอซ้ำ)

### ขั้นที่ 4: ตั้งรหัสผ่านให้ทั้ง 6 บัญชี

```powershell
python tools\manage_accounts.py set-passwords --db C:\gate-data\khonkaen.db
```

ระบบจะถามรหัสผ่านทีละบัญชีแบบซ่อนตัวอักษร:
1. `khonkaen` — แขวงขอนแก่น
2. `lamchi` — แขวงลำชี
3. `nakhonsawan` — แขวงนครสวรรค์
4. `lampang` — แขวงลำปาง
5. `kaengkhoi` — แขวงแก่งคอย
6. `hq` — ฝ่าย สส. (ดูอย่างเดียว)

ตรวจสอบสถานะบัญชีหลังตั้งค่า (ต้องขึ้น `"has_password": 1` ครบทุกบัญชี):

```powershell
python tools\manage_accounts.py list --db C:\gate-data\khonkaen.db
```

### ขั้นที่ 5: เปิดเซิร์ฟเวอร์จริงกลับและตรวจสอบ

1. เปิด `gate_supervisor.py` (หรือ Scheduled Task ตามที่ตั้งไว้) ซึ่งจะตรวจสุขภาพผ่าน `/api/health` อัตโนมัติ
2. ตรวจสอบบนเว็บจริง:
   - เปิดหน้าแรก -> ต้องขอให้ **เข้าสู่ระบบ** (และ `/api/health` ได้ `{"ok": true, ...}`)
   - ลองล็อกอินด้วย `hq` และล็อกอินด้วยบัญชีแขวง
   - ตรวจยอดรวม **1,247** เครื่อง และการกรองรายแขวงทั้ง 5 แขวง
   - แจ้งให้ผู้รับผิดชอบทั้ง 4 แขวงใหม่ล็อกอิน กรอก **ชื่อผู้บันทึก** ด้านบน ตรวจข้อเสนอค้างชุดแรก (เช่น ลำปางมี 4 ข้อเสนอจาก `151.pdf`) แล้วกด **"ยืนยันเหตุค้างชุดแรก (เริ่มใช้งานจริง)"**

---

## 3. การกู้คืนฉุกเฉิน (Rollback)

หากพบปัญหาหลังขึ้นระบบจริง:
1. หยุดเซิร์ฟเวอร์ / `gate_supervisor.py` ก่อน
2. สั่งกู้คืนจากโฟลเดอร์สำรอง:

```powershell
python tools\backup_gate_data.py restore --backup-dir C:\gate-backups\before-4-khaengs-YYYYMMDD_HHMMSS --data-dir C:\gate-data
```

คำสั่งนี้จะตรวจ `PRAGMA integrity_check` ของไฟล์สำรองก่อน จากนั้นย้ายโฟลเดอร์เดิมไปเก็บเป็น `C:\gate-data.before-restore-...` แล้วสลับข้อมูลสำรองกลับมาอย่างปลอดภัย

---

## 4. งานดูแลหลังเปิดใช้งานจริง (สิทธิ์เฉพาะผู้ดูแลส่วนกลาง / กาน)

หน้าเว็บเปิดให้แขวงแก้ไขข้อมูลเครื่องกั้นและเสนอเปิดกลับเครื่องที่ยกเลิกแล้วได้ แต่ **ล็อกไม่ให้แก้เลข กม. หรือลบ/ยกเลิกเครื่องกั้นเอง** หากแขวงแจ้งแก้ไขให้ทำผ่าน CLI ดังนี้ (ทุกคำสั่งบันทึกประวัติใน `registry_history`):

- **แก้เลข กม. ที่พิมพ์ผิด:**
  ```powershell
  python tools\manage_accounts.py fix-km --db C:\gate-data\khonkaen.db --gate-id <GATE_ID> --new-km "621+204.80" --reason "แขวงลำปางแจ้งแก้เลข กม. ตามแบบ"
  ```
- **ดูเครื่องที่ยังไม่มีรหัสถาวร และตั้งรหัสให้** (ใช้เมื่ออัปเกรดแล้วระบบจับคู่เองไม่ได้ รหัสเลือกจาก `data/gate_codes.json`):
  ```powershell
  python tools\gate_codes.py --db C:\gate-data\khonkaen.db
  python tools\gate_codes.py --db C:\gate-data\khonkaen.db --gate-id <GATE_ID> --code "ขอ-007"
  ```
- **ทำเครื่องหมายเครื่องกั้นว่ายกเลิกแล้ว (ต้องไม่มีเหตุขัดข้องค้างอยู่):**
  ```powershell
  python tools\manage_accounts.py retire-gate --db C:\gate-data\khonkaen.db --gate-id <GATE_ID> --reason "แขวงแจ้งรื้อถอนทางผ่านแล้ว"
  ```

---

## 5. เปิดใช้บัญชีผู้ดูแลระบบ `superuser` (แก้ได้ทุกแขวง)

บัญชีนี้กานใช้คนเดียว บนเว็บแก้ได้ทุกแขวงที่มีบัญชีแขวง ก่อนบันทึกต้องเลือกแขวงในช่อง **"ทำแทนแขวง"** ที่หัวเว็บ และพิมพ์ชื่อผู้บันทึก ประวัติจะจดว่าบันทึกโดยบัญชี `superuser` ส่วนการแก้ กม. และการยกเลิกเครื่องยังใช้คำสั่งในหัวข้อ 4

1. เปิดเซิร์ฟเวอร์ใหม่ ระบบจะเพิ่มบัญชี `superuser` (ยังไม่มีรหัส จึงยังล็อกอินไม่ได้):
   ```powershell
   python tools\run\gate_supervisor.py restart
   ```
2. ตั้งรหัสให้บัญชีนี้บัญชีเดียว:
   ```powershell
   python tools\manage_accounts.py set-passwords --db C:\gate-data\khonkaen.db --usernames superuser
   ```
3. ตรวจว่า `superuser` ขึ้น `"has_password": 1`:
   ```powershell
   python tools\manage_accounts.py list --db C:\gate-data\khonkaen.db
   ```

> [!WARNING]
> ถ้าสั่ง `set-passwords` โดยไม่ใส่ `--usernames` ระบบจะถามและตั้งรหัสใหม่ทุกบัญชี ทุกคนที่ล็อกอินอยู่จะหลุด และต้องใช้รหัสใหม่

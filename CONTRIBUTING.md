# แนวทางการร่วมพัฒนาระบบ (Contributing Guide)

เอกสารนี้สรุปกติกา วิธีรัน และขั้นตอนการทำงานร่วมกันในรีโป `rail-crossing-gate-fault-report`

## 1. แหล่งความจริงและคำศัพท์
- ภาพรวมโครงสร้างและวิธีรัน: [README.md](README.md)
- คำศัพท์มาตรฐาน: [CONTEXT.md](CONTEXT.md) (ใช้คำตามนี้เสมอ เช่น **เหตุขัดข้อง** ไม่ใช่ "รายการชำรุด", **สาเหตุ** ไม่ใช่ "เหตุ")
- ความต้องการระบบ: [docs/requirements.md](docs/requirements.md) — หากแก้ไขภาพร่างหรือพฤติกรรมหน้าจอ ต้องอัปเดตไฟล์นี้ให้ตรงกันในคราวเดียว
- สถานะ งานค้าง และการตัดสินใจ: [docs/plan.md](docs/plan.md)
- ระบบติดตามงานและป้ายกำกับ: [docs/agents/issue-tracker.md](docs/agents/issue-tracker.md) และ [docs/agents/triage-labels.md](docs/agents/triage-labels.md)

## 2. ตั้งค่าและรันในเครื่อง (Windows / Python 3.12+)
เซิร์ฟเวอร์เว็บเดโม (`tools/server.py`) ใช้ไลบรารีมาตรฐาน Python ล้วน แต่ชุดทดสอบบางไฟล์ต้องใช้ `openpyxl` และ `jsonschema`

```powershell
$env:PYTHONIOENCODING = "utf-8"
pip install openpyxl jsonschema
```

- **รันเว็บเดโมในเครื่อง:**
  ```powershell
  python tools/server.py --port 8000
  ```
- **รันชุดทดสอบทั้งหมด:**
  ```powershell
  python -m unittest discover -s tools -p "test_*.py" -v
  ```
  > หมายเหตุบน Windows: หากตั้ง `core.autocrlf=true` อาจทำให้ `answer-page/questions.json` ถูกแปลงเป็น CRLF จน `test_build_answer_page.py` (`test_saved_file_is_current`) แจ้งไม่ตรง LF ให้เช็กเอาต์เป็น LF หรือรันบน GitHub Actions CI (`ubuntu-latest`) เพื่อยืนยันผล
- **พิสูจน์หน้าเว็บและ API แบบครบวงจร:**
  ใช้สกิล `verify-gate-web` (`.claude/skills/verify-gate-web/SKILL.md`) บนอินสแตนซ์ชั่วคราวพอร์ต `8020+` เสมอ — **ห้าม** ทดสอบบนพอร์ต `8000` ของเว็บจริง หรือแตะข้อมูลใน `C:\gate-data`

## 3. ขั้นตอน Git และ Pull Request
- แตกสาขาจาก `main` ทุกครั้งด้วยชื่อที่สื่อความหมาย เช่น `feat/...`, `fix/...`, `docs/...`
- **ห้าม push ตรงเข้า `main`** (เปิด Ruleset `Protect main` บน GitHub แล้ว: บังคับผ่าน PR, ต้องได้รับอนุมัติจาก `CODEOWNERS` อย่างน้อย 1 คน, ต้องผ่าน CI `Python unit tests`, และห้าม force-push หรือลบสาขา)
- เปิด Pull Request เข้า `main` กรอกรายละเอียดตามเทมเพลต รอผล CI (`Python unit tests`) ให้ผ่าน และรอ `@kpayakv2` รีวิวก่อน merge
- ติดตามงานผ่าน GitHub Issues โดยใช้ triage labels มาตรฐาน: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`

## 4. ข้อควรระวังเรื่องข้อมูลและความลับ
- **ห้าม commit** ไฟล์ `.env`, รหัสผ่าน, โทเค็น LINE, ฐานข้อมูล `data/runtime/*.db`, หรือไฟล์จาก `C:\gate-data`
- **ห้ามคัดลอก** `groupId`, `userId`, ข้อความจริง หรือรูปจริงจากกลุ่ม LINE ลงในรีโป เอกสาร หรือ GitHub Issue/PR ให้ใช้ข้อมูลจำลองแทน
- ตัวเลขทุกตัวในเอกสารต้องอ้างอิงกลับไปยังไฟล์ต้นทางใน `data/source/` ได้
- ห้ามออกแบบให้ผู้ใช้พิมพ์ กม. เอง ต้องบังคับเลือกเครื่องกั้นจากทะเบียนเสมอ
- งานที่เกี่ยวข้องกับ n8n ต้องปฏิบัติตามกติกาใน [docs/adr/0001-n8n-agent-access-rules.md](docs/adr/0001-n8n-agent-access-rules.md) อย่างเคร่งครัด

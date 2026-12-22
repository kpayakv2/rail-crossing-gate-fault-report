# CLAUDE.md

ภาพร่างและความต้องการ "หน้าเว็บรายงานเครื่องกั้นถนนชำรุด" ของฝ่ายอาณัติสัญญาณ การรถไฟแห่งประเทศไทย เจ้าของงานคือกาน (แขวง สสญ.ขอ.) ยังไม่มีโค้ดระบบจริง งานตอนนี้คือขัดภาพร่างและความต้องการให้พร้อมส่งทีมพัฒนา

กติกาข้ามเอเจนต์อยู่ที่ `AGENTS.md`; ให้อ่านร่วมกับไฟล์นี้และ `CONTEXT.md`

## วิธีทำงานกับกาน
- คุยภาษาไทย เป็นเพื่อนคู่คิด เสนอไอเดียและแย้งได้
- คำศัพท์ใช้ตาม `CONTEXT.md` เท่านั้น (เช่น "เหตุขัดข้อง" ไม่ใช่ "รายการชำรุด", "สาเหตุ" ไม่ใช่ "เหตุ")
- ตัวเลขทุกตัวต้องชี้กลับไปที่ไฟล์ใน `data/source/` ได้ ถ้าไม่มีที่มา ให้ถามกาน

## แหล่งความจริง
- ความต้องการ: `docs/requirements.md` — แก้ภาพร่างเมื่อไร แก้ไฟล์นี้ให้ตรงกันในคราวเดียว
- สถานะ การตัดสินใจ งานค้าง: `docs/plan.md`
- ภาพร่างตัวจริงอยู่บน Claude Design: https://claude.ai/artifact/PXrx3RXyiuHtAhKwXwRQvj
  `design/claude-design/` คือสำเนา ณ 26 พ.ย. 2569 (เวอร์ชัน 1795667008-fc04) ถ้ากานแก้บนเว็บต่อ สำเนานี้จะเก่า ให้ดึงใหม่ก่อนแก้

## ภาพร่าง `.dc.html`
- ไฟล์ละหนึ่งหน้า: Main (ภาพรวมประเทศ), Khaeng (แขวงขอนแก่น), Gate (เครื่องกั้น ข.1 กม.537+279.35), Report (เปิดงาน), Close (อัปเดต/ปิดงาน); `canvas.json` จัดวางบอร์ดและโน้ต
- รูปแบบ Claude Design: `<x-dc>` + `{{hole}}`, `<sc-for>`, `<sc-if>`, และ `class Component extends DCLogic` ที่ `renderVals()` คืนค่าที่หน้าใช้ เปิดตรงในเบราว์เซอร์ไม่ได้ ต้องเปิดผ่าน Claude Design
- รูปอ้างแบบ `/_blob/<id>` ตารางจับคู่กับไฟล์ใน `design/assets/` อยู่ที่ `data/seed.json` → `design_blob_map`
- ทดสอบ logic ได้ด้วย node: ดึง class ออกมา ใส่ DCLogic จำลอง แล้วเรียก `renderVals()`

## ข้อควรระวังเรื่องข้อมูล
- เว็บเดิมพิมพ์ กม. ผิด (537+297.35 แทน 537+279.35) ภาพร่างจึงบังคับเลือกเครื่องกั้นจากรายชื่อ อย่าย้อนกลับไปให้พิมพ์ กม.
- รายงาน LINE เป็นข้อมูลขาเข้า (อ่าน → เทียบ → คนยืนยัน) ไม่ใช่ขาออก
- ชื่อกองยังไม่มี อย่าเดา ใช้ "[รอรายชื่อกอง]"
- จำนวนเครื่องกั้นต่อแขวงมาจาก `เขตพื้นที่รับผิดชอบ-สส.xlsx` (รวม 1,234) บางแขวงไม่ตรงรายงานรายสัปดาห์

## แผนที่
`tools/map/` สร้างภาพพื้นแผนที่จาก Natural Earth และระบายสีเขตแขวงบนแผนที่ รฟท. วิธีรันดู `tools/map/README.md`

## กติกาการเข้าถึง n8n
ยึดรายละเอียดเต็มตาม `docs/adr/0001-n8n-agent-access-rules.md` สำหรับเอเจนต์ AI ทุกตัว:
- **ช่องทางและเขตอนุญาต:** เข้าผ่าน **n8n MCP เท่านั้น** (ห้าม REST API ตรง, เบราว์เซอร์ UI, หรือไฟล์/ฐานข้อมูล n8n; ห้ามเก็บคีย์ในรีโป) แตะได้เฉพาะ workflow ที่มีคำว่า `Gate` + แท็ก `gate`, Data Table `line_gate_*`, และ Credential ตามกลุ่มที่อนุญาต — **ห้ามแตะของนอกเขตเด็ดขาด** (เช่น `loco`, `LINE Bot Header Auth`, `Bearer Auth account`)
- **ลำดับก่อนแก้ + แบ็กอัป 2 ชั้น:** อ่าน `CLAUDE.md` → `CONTEXT.md` → `docs/adr/0001-n8n-agent-access-rules.md` → n8n skills → ค้นกรองเฉพาะเขต `gate`/`Gate`/`line_gate` → เรียก `get_workflow_details` + จด `versionId` จาก `get_workflow_history` และเซฟ JSON สำรองลง `n8n/workflows/` ก่อนเสนอแผนให้กานยืนยัน
- **ระดับสิทธิ์:** ระดับ 1 (อ่าน/กรอง/validate/ดีบัก) ทำได้เลย · ระดับ 2 (สร้าง/แก้ draft, publish/unpublish, test/execute, สร้าง/เพิ่มคอลัมน์ Data Table, ผูก Credential ใช้ร่วม) **ต้องแจ้งแผนและขอกานยืนยันก่อนทุกครั้ง** · ระดับ 3 (สร้าง/แก้/ลบ Credential, archive/ลบ workflow, ลบคอลัมน์/ลบแถวจริงด้วยคำสั่งตรง) **ห้ามทำเด็ดขาด**
- **ข้อมูลจริงและรูปจริง:** ดูข้อมูลใน `line_gate_inbox`, `line_gate_images` (รวมรูปจริง) และ execution เพื่อดีบักได้ แต่ **ห้ามคัดลอก `groupId`, `userId`, ข้อความจริง, หรือรูปจริงลงรีโป เอกสาร หรือ GitHub Issue**
- **ก่อนเผยแพร่และหลังแก้:** ตรวจครบ `validate_workflow` → `get_workflow_details` (ตรวจ `connections`) → `test_workflow` (ข้อมูลจำลอง) แล้วค่อยขอเผยแพร่ จากนั้นแจ้ง `versionId` ก่อน-หลังแก้ อัปเดต JSON ใน `n8n/workflows/` และ `docs/handoff-line-n8n.md`

## Agent skills

### Issue tracker

งานค้างและ issue อยู่ใน GitHub Issues ของ `kpayakv2/rail-crossing-gate-fault-report` ใช้ `gh` CLI — ดู `docs/agents/issue-tracker.md`.

### Triage labels

ใช้ label มาตรฐานห้าตัว: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix` — ดู `docs/agents/triage-labels.md`.

### Domain docs

single-context: `CONTEXT.md` ที่ root และ ADR ใน `docs/adr/` — ดู `docs/agents/domain.md`.

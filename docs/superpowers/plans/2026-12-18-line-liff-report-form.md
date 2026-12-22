# ฟอร์มแจ้งเหตุใน LINE (LIFF) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** คนในกลุ่ม LINE ทดสอบกดปุ่มที่บอทตอบ เปิดฟอร์มแจ้งเสีย/แจ้งซ่อม/แจ้งใช้ได้ เลือกเครื่องกั้นจากทะเบียน แล้วข้อความที่ระบบเรียงถูกส่งเข้ากลุ่มในชื่อคนกด จากนั้นบันทึกผ่านเส้นทางเดิมของข้อความแพทเทิร์น

**Architecture:**
- `tools/line_form.py` (ใหม่ ไม่แตะฐานข้อมูล) เรียงข้อความจากค่าในฟอร์ม และตรวจช่องบังคับ
- `tools/server.py` เพิ่มลิงก์อายุสั้นผูกกลุ่ม (`line_form_link`), รายการรอส่ง (`line_form_submission`), เส้นทาง `/api/liff/*` กับหน้า `/liff/` และการจับคู่ข้อความที่กลับมาทาง webhook
- ข้อความที่จับคู่ได้วิ่งต่อด้วย `_advance_ask` → `_finalize_pattern_report` เหมือนข้อความที่พิมพ์เอง โดยระบุ `gate_id` และ `khaeng_answer` ให้ ไม่ต้องจับคู่ กม.

**Tech Stack:** Python 3.12 stdlib (`http.server`, `sqlite3`, `unittest`), LIFF SDK v2 จาก `https://static.line-scdn.net/liff/edge/2/sdk.js`, HTML/JS ไฟล์เดียวไม่มีขั้น build

**Spec:** `docs/superpowers/specs/2026-12-18-line-liff-report-form-design.md`

## Global Constraints

- ห้ามส่ง `groupId` หรือ `userId` ออกไปเบราว์เซอร์ และห้ามเขียนของจริงลงรีโป ในเทสต์ใช้ค่าปลอมแบบ `Cfake-…` และ `Ufake-…` (ADR-0001)
- งานนี้ไม่เพิ่ม push ใหม่ ทุกข้อความของบอทเป็นการตอบกลับ (reply) ส่วน `_default_line_sender` เดิมห้ามแก้
- ทั้งหมดทำงานเฉพาะบนฐานของ OA ทดสอบ ซึ่งคือ AppContext ที่ `is_proto=True` (`ctx.get_proto_ctx(allow_without_secret=True)`) ไม่แตะ n8n และ OA จริง
- ลิงก์ฟอร์มอายุ **15 นาที** รายการรอส่งอายุ **30 นาที**
- ค่าตัวเลือกใช้ตาม `CONTEXT.md`
  - สภาพการใช้งาน: `ใช้งานได้ปกติ` / `ใช้ได้บางส่วน` / `ใช้ไม่ได้`
  - จัดคนเฝ้า: `จัดแล้ว` / `ยังไม่จัด` / `จัดไม่ได้` / `ไม่ต้องจัด`
- คำขึ้นต้นที่ระบบเรียง: `แจ้งเสีย`, `แจ้งซ่อม`, `แจ้งใช้ได้` ตัวอ่านรับ `แจ้งซ่อมเสร็จ` เป็นการปิดงานด้วย
- รูปแบบวันเวลาในข้อความ: `17 ธ.ค.69 12.09 น.` (วัน เดือนย่อ ปี พ.ศ. 2 หลัก, ชั่วโมงกับนาทีคั่นด้วยจุด)
- เปิดฟีเจอร์เมื่อมีครบ 3 ค่า: `LINE_PROTO_LIFF_ID`, `LINE_PROTO_LOGIN_CHANNEL_ID`, `GATE_PUBLIC_BASE_URL` ขาดค่าใดค่าหนึ่ง ทางเข้าและปุ่มทั้งหมดต้องไม่ปรากฏ
- ไฟล์ `tools/server.py`, `tools/line_pattern.py`, `tools/init_db.py` มีงานอื่นที่ยังไม่ commit ค้างอยู่ใน working tree (รองรับอุปกรณ์ในสถานี) อ่านไฟล์ใหม่ก่อนแก้ทุกครั้ง และ commit เฉพาะส่วนของงานนี้ด้วย `git add -p`
- รันเทสต์จาก `tools/` ด้วย `python -X utf8 -m unittest <โมดูล> -v` (ถ้าไม่ใส่ `-X utf8` ภาษาไทยจะพังบน Windows)

## Review Focus

1. **คนส่งข้อความเดิมซ้ำ** เช่นกดลองใหม่หลังส่งสำเร็จไปแล้ว หรือ webhook ถูกส่งซ้ำ ต้องบันทึกครั้งเดียว ส่วนข้อความที่สองถือเป็นข้อความแพทเทิร์นธรรมดา (เทสต์ใน Task 6)
2. **คนแก้ข้อความก่อนส่ง** ข้อความจะไม่ตรงทุกตัวอักษร ต้องไม่ผูกกับรายการรอส่ง และเข้าเส้นทางแพทเทิร์นตามปกติโดยไม่ error (Task 6)
3. **เวลาในฟอร์มอยู่ในอนาคต หรือเวลาซ่อมเสร็จก่อนเวลาเปิดเรื่อง** ต้องปฏิเสธด้วย 400 และบอกว่าช่องไหนผิด (Task 3 และ Task 5)
4. **มีคนส่งแขวงอื่นแทน แล้วแขวงนั้นไม่มีในทะเบียน** ต้องได้ 400 ห้ามสร้างรายการรอส่ง (Task 5)
5. **เครื่องกั้นที่ยกเลิกแล้ว หรือเลือกเรื่องที่ปิดไปแล้วระหว่างเปิดฟอร์ม** ต้องได้ 409 พร้อมเหตุผล ห้ามส่งข้อความ (Task 5)

---

### Task 1: ตัวอ่านแพทเทิร์นรับข้อความแบบใหม่

**Files:**
- Modify: `tools/line_pattern.py`
- Test: `tools/test_line_ask.py` (คลาส `TestLinePatternParse`)

**Interfaces:**
- Produces:
  - `PREFIX_KIND["แจ้งซ่อมเสร็จ"] == "close"`
  - alias หัวข้อใหม่: `"การแก้ไข" → "repair_detail"`, `"รับแจ้ง" → "reported_at"`, `"ซ่อมเสร็จ" → "repaired_at"`
  - `FIELD_LABEL`: `"reported_at": "รับแจ้ง"`, `"repaired_at": "ซ่อมเสร็จ"`
  - `CHOICE_ALIASES["watchkeeper"]` เพิ่ม `("ยกเลิกแล้ว", "ไม่ต้องจัด")`
  - ข้อความในวงเล็บหลังค่าตัวเลือกไปอยู่ใน `fields["note"]` ถ้ามี note อยู่แล้ว ให้ต่อท้ายด้วย `"; "`
  - `parse_thai_datetime(raw: str) -> str | None` คืน ISO `YYYY-MM-DDTHH:MM:SS+07:00`
  - `event_time_iso(report: dict) -> str | None` ถ้าเป็นการปิดงานอ่าน `repaired_at` นอกนั้นอ่าน `reported_at` แล้วแปลงด้วย `parse_thai_datetime`
  - `is_form_menu_request(text: str) -> bool` เป็นจริงเมื่อข้อความหลังตัดช่องว่างเท่ากับ `"แจ้ง"` พอดี

- [ ] **Step 1: เขียนเทสต์ที่ต้องล้มก่อน** ใส่ใน `TestLinePatternParse`

```python
CLOSE_TYPED = (
    "แจ้งซ่อมเสร็จ แขวงขอนแก่น กม.537+279.35\n"
    "อาการ คานด้าน B ไม่ทำงาน\n"
    "การแก้ไข เปลี่ยนมอเตอร์ด้าน B\n"
    "สภาพการใช้งาน ใช้ได้\n"
    "จัดคนเฝ้า ยกเลิกแล้ว\n"
    "ซ่อมเสร็จ 17 ธ.ค.69 15.30 น.\n"
    "โทรเลข อง.92 ลว.17 ธ.ค.69 15.40 น."
)

def test_repair_done_prefix_closes(self) -> None:
    r = lp.parse_report(CLOSE_TYPED, ["ขอนแก่น"])
    self.assertEqual(r["kind"], "close")
    self.assertEqual(r["fields"]["repair_detail"], "เปลี่ยนมอเตอร์ด้าน B")
    self.assertEqual(r["fields"]["watchkeeper"], "ไม่ต้องจัด")
    self.assertEqual(r["fields"]["repaired_at"], "17 ธ.ค.69 15.30 น.")
    self.assertEqual(r["unparsed"], [])
    self.assertEqual(lp.event_time_iso(r), "2026-12-17T15:30:00+07:00")

def test_paren_after_choice_becomes_note(self) -> None:
    r = lp.parse_report("แจ้งเสีย กม.537+279.35\nจัดคนเฝ้า จัดแล้ว (เข็นแผงกั้นแล้ว)", ["ขอนแก่น"])
    self.assertEqual(r["fields"]["watchkeeper"], "จัดแล้ว")
    self.assertEqual(r["fields"]["note"], "เข็นแผงกั้นแล้ว")

def test_reported_at_header(self) -> None:
    r = lp.parse_report("แจ้งซ่อม กม.537+279.35\nรายการ ไฟวาบดับ\nรับแจ้ง 13 ธ.ค.69 22.10 น.", ["ขอนแก่น"])
    self.assertEqual(lp.event_time_iso(r), "2026-12-13T22:10:00+07:00")

def test_thai_datetime_rejects_garbage(self) -> None:
    self.assertIsNone(lp.parse_thai_datetime("พรุ่งนี้เช้า"))
    self.assertEqual(lp.parse_thai_datetime("๑๗ ธ.ค. ๖๙ ๐๘.๐๕ น."), "2026-12-17T08:05:00+07:00")

def test_menu_word_is_not_a_pattern(self) -> None:
    self.assertTrue(lp.is_form_menu_request(" แจ้ง "))
    self.assertFalse(lp.is_form_menu_request("แจ้งเสีย กม.1+000"))
    self.assertFalse(lp.is_pattern_message("แจ้ง"))
```

- [ ] **Step 2: รันให้เห็นว่าล้ม**
  `python -X utf8 -m unittest test_line_ask.TestLinePatternParse -v` → ต้อง FAIL ทั้ง 5 เทสต์ใหม่ (ไม่มีฟังก์ชัน หรือ `kind == "open_repair"`)
- [ ] **Step 3: ทำให้ผ่าน** ตาม Interfaces ด้านบน
  - `parse_thai_datetime` ใช้ `plr.to_arabic` แล้ว regex `(\d{1,2})\s*([ก-๙]{1,3}\.[ก-๙]{1,2}\.)\s*(\d{2,4})\s+(\d{1,2})[.:](\d{2})` (เดือนต้องรับ `มี.ค.` และ `เม.ย.` ได้ด้วย) แปลงวันที่ด้วย `plr.date_to_iso` ของส่วนวันที่
  - การตัดวงเล็บทำใน `_parse_field_line` เฉพาะคีย์ที่อยู่ใน `CHOICES` ให้คืนค่าที่สามเป็น note แล้ว `parse_report` เป็นคนรวมเข้า `fields["note"]`
- [ ] **Step 4: รันเทสต์ทั้งไฟล์ให้ผ่าน** `python -X utf8 -m unittest test_line_ask -v` → OK
- [ ] **Step 5: Commit** `git add -p tools/line_pattern.py tools/test_line_ask.py` แล้ว `git commit -m "ตัวอ่านแพทเทิร์นรับแจ้งซ่อมเสร็จ การแก้ไข และหัวข้อเวลา"`

### Task 2: ระบบใช้เวลาในข้อความแทนเวลาที่ข้อความเข้า

**Files:**
- Modify: `tools/server.py` (`_pattern_report_to_proposal`, `_finalize_pattern_report`)
- Test: `tools/test_line_ask.py` (คลาสเทสต์ webhook ที่มี `self.text(...)`)

**Interfaces:**
- Consumes: `lp.event_time_iso(report)` จาก Task 1
- Produces: ทั้งสองฟังก์ชันเริ่มด้วย `received_at = lp.event_time_iso(report) or received_at` ส่วน `is_before_live_since` ยังใช้เวลาที่ข้อความเข้าจริง จึงต้องเก็บค่าเดิมไว้ก่อนแทน

- [ ] **Step 1: เขียนเทสต์ที่ต้องล้มก่อน**

```python
def test_reported_at_overrides_receive_time(self) -> None:
    self.text("แจ้งซ่อม แขวงขอนแก่น กม.537+279.35\nรายการ ไฟวาบดับ\nรับแจ้ง 13 ธ.ค.69 22.10 น.")
    conn = self.ctx.connect()
    try:
        row = conn.execute("SELECT opened_at FROM repair_item ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    self.assertEqual(row["opened_at"], "2026-12-13T22:10:00+07:00")

def test_fault_date_comes_from_reported_at_without_telegram(self) -> None:
    self.text("แจ้งเสีย แขวงขอนแก่น กม.537+279.35\nอาการ คานไม่ขึ้น\nสภาพ ใช้ไม่ได้\nจัดคนเฝ้า จัดแล้ว\nรับแจ้ง 13 ธ.ค.69 22.10 น.")
    self.assertEqual(self.proposals()[-1]["payload"]["fault_date"], "13 ธ.ค. 69")
```

(ถ้าคีย์วันที่ใน payload ไม่ได้ชื่อ `fault_date` ให้เปิดดู `plr._build_item_proposal` แล้วใช้คีย์ที่มันใช้จริง ค่าที่คาดยังเป็น `"13 ธ.ค. 69"`)

- [ ] **Step 2: รันให้เห็นว่าล้ม** `python -X utf8 -m unittest test_line_ask -v` → 2 เทสต์ใหม่ต้อง FAIL
- [ ] **Step 3: ทำให้ผ่าน** ตาม Interfaces
- [ ] **Step 4: รันเทสต์ให้ผ่าน** `test_line_ask` และ `test_server` → OK ทั้งคู่
- [ ] **Step 5: Commit** `git commit -m "ใช้เวลารับแจ้ง/ซ่อมเสร็จในข้อความแทนเวลาที่ข้อความเข้า"`

### Task 3: ตัวเรียงข้อความและตรวจฟอร์ม (`tools/line_form.py`)

**Files:**
- Create: `tools/line_form.py`
- Create: `tools/test_line_liff.py` (คลาส `TestCompose`)

**Interfaces:**
- Consumes: `lp.parse_report`, `lp.event_time_iso`, `lp.CHOICES`
- Produces:
  - `FORM_KINDS = ("open_fault", "open_repair", "close")`
  - `format_thai_datetime(iso: str) -> str` → `"17 ธ.ค.69 12.09 น."`
  - `validate_form(kind: str, values: dict, *, is_fault_close: bool, now_iso: str) -> list[str]` คืนรายชื่อคีย์ที่ผิดหรือขาด ว่าง = ผ่าน
  - `compose_message(kind: str, khaeng: str, km: str, values: dict, *, item_no: int | None = None) -> str`
- คีย์ใน `values` ใช้ชื่อเดียวกับ `fields` ของตัวอ่าน ได้แก่ `symptom`, `item_text`, `usability`, `watchkeeper`, `note`, `cause`, `telegram`, `repair_detail`, `spare_parts`, `fixed_by`, `police_report_no`, `counterparty`, `damage` และ `reported_at` / `repaired_at` ซึ่งรับเป็น ISO
- ช่องบังคับ
  - `open_fault`: `symptom`, `usability`, `watchkeeper`, `reported_at`
  - `open_repair`: `item_text`, `reported_at`
  - `close`: `repair_detail`, `repaired_at` และ `telegram` เมื่อ `is_fault_close`
  - ค่าตัวเลือกต้องอยู่ใน `lp.CHOICES`
  - เวลาต้องไม่เกิน `now_iso` + 5 นาที ถ้าผิดคืนคีย์นั้น
- ลำดับบรรทัดและชื่อหัวข้อ:
  - `open_fault`: `แจ้งเสีย แขวง{k} กม.{km}` / `อาการ` / `สภาพการใช้งาน` / `จัดคนเฝ้า {ค่า}` (มี note ต่อท้าย ` ({note})`) / `สาเหตุ` / `รับแจ้ง` / `โทรเลข`
  - `open_repair`: `แจ้งซ่อม แขวง{k} กม.{km}` / `รายการ` / `รับแจ้ง`
  - `close`: `แจ้งใช้ได้ แขวง{k} กม.{km}` แล้ว ` #{item_no}` ถ้าเป็นข้อรอซ่อม / `การซ่อม` / `สภาพการใช้งาน` / `ซ่อมเสร็จ` / `โทรเลข` / `อะไหล่` / `ผู้แก้ไข` / `แจ้งความ` / `คู่กรณี` / `ความเสียหาย`
  - ข้ามบรรทัดที่ไม่มีค่า

- [ ] **Step 1: เขียนเทสต์ไป-กลับที่ต้องล้มก่อน**

```python
NOW = "2026-12-17T16:00:00+07:00"
CASES = [
    ("open_fault", None, {"symptom": "คานด้าน B ไม่ทำงาน", "usability": "ใช้ไม่ได้", "watchkeeper": "จัดแล้ว",
                          "note": "เข็นแผงกั้นแล้ว", "cause": "มอเตอร์ชำรุด", "reported_at": "2026-12-17T12:09:00+07:00",
                          "telegram": "อง.91 ลว.17 ธ.ค.69 12.15 น."}),
    ("open_repair", None, {"item_text": "หลอดไฟวาบด้าน A ดับ 1 ดวง", "reported_at": "2026-12-17T12:09:00+07:00"}),
    ("close", None, {"repair_detail": "เปลี่ยนมอเตอร์ด้าน B", "usability": "ใช้งานได้ปกติ",
                     "repaired_at": "2026-12-17T15:30:00+07:00", "telegram": "อง.92 ลว.17 ธ.ค.69 15.40 น."}),
    ("close", 2, {"repair_detail": "เปลี่ยนหลอด", "repaired_at": "2026-12-17T15:30:00+07:00"}),
]

def test_compose_then_parse_round_trip(self) -> None:
    for kind, item_no, values in CASES:
        with self.subTest(kind=kind, item_no=item_no):
            text = lf.compose_message(kind, "อยุธยา", "98+610.00", values, item_no=item_no)
            r = lp.parse_report(text, ["อยุธยา"])
            self.assertEqual(r["kind"], kind)
            self.assertEqual((r["khaeng_text"], r["raw_km"], r["item_ref"]), ("อยุธยา", "98+610.00", item_no))
            self.assertEqual(r["unparsed"], [])
            expected = {k: v for k, v in values.items() if k not in ("reported_at", "repaired_at")}
            self.assertEqual({k: r["fields"][k] for k in expected}, expected)
            self.assertEqual(lp.event_time_iso(r), values.get("reported_at") or values.get("repaired_at"))

def test_first_line_matches_picture(self) -> None:
    text = lf.compose_message("open_fault", "อยุธยา", "98+610.00", CASES[0][2])
    self.assertEqual(text.splitlines()[0], "แจ้งเสีย แขวงอยุธยา กม.98+610.00")
    self.assertIn("จัดคนเฝ้า จัดแล้ว (เข็นแผงกั้นแล้ว)", text)
    self.assertIn("รับแจ้ง 17 ธ.ค.69 12.09 น.", text)

def test_validate_required_and_times(self) -> None:
    self.assertEqual(lf.validate_form("open_fault", CASES[0][2], is_fault_close=False, now_iso=NOW), [])
    self.assertEqual(lf.validate_form("close", {"repair_detail": "x", "repaired_at": NOW}, is_fault_close=True, now_iso=NOW), ["telegram"])
    self.assertIn("usability", lf.validate_form("open_fault", {**CASES[0][2], "usability": "พังนิดหน่อย"}, is_fault_close=False, now_iso=NOW))
    self.assertIn("reported_at", lf.validate_form("open_repair", {"item_text": "x", "reported_at": "2026-12-18T09:00:00+07:00"}, is_fault_close=False, now_iso=NOW))
```

(ส่วนหัวไฟล์เทสต์ทำแบบเดียวกับ `test_line_ask.py`: ใส่ `tools/` ลง `sys.path` แล้ว `import line_form as lf, line_pattern as lp`)

- [ ] **Step 2: รันให้เห็นว่าล้ม** `python -X utf8 -m unittest test_line_liff -v` → FAIL (`No module named line_form`)
- [ ] **Step 3: สร้าง `tools/line_form.py`** ตาม Interfaces ด้านบน
- [ ] **Step 4: รันให้ผ่าน** ต้อง OK
- [ ] **Step 5: Commit** `git add tools/line_form.py tools/test_line_liff.py` แล้ว `git commit -m "ตัวเรียงข้อความฟอร์มแจ้งเหตุ LINE และตรวจช่องบังคับ"`

### Task 4: ตาราง ลิงก์อายุสั้น และปุ่มของบอท

**Files:**
- Modify: `tools/init_db.py` (เพิ่มตารางทั้งใน schema หลักและใน `migrate_db` เหมือนที่ทำกับ `line_ask`)
- Modify: `tools/server.py` (AppContext + `_process_line_webhook_events` + `_advance_ask`)
- Modify: `tools/line_pattern.py` (`add_uri_button`)
- Test: `tools/test_line_liff.py` (คลาส `TestLinksAndButtons` ใช้ fixture แบบ `test_line_ask.py` แต่สร้าง `srv.AppContext(..., is_proto=True, public_base_url="https://example.test", liff_id="0000000000-fake", liff_login_channel_id="1000000000")`)

**Interfaces:**
- ตารางใหม่:

```sql
CREATE TABLE IF NOT EXISTS line_form_link (
    token TEXT PRIMARY KEY,          -- secrets.token_urlsafe(16)
    group_id TEXT NOT NULL,
    form TEXT NOT NULL,              -- menu / close
    target_json TEXT,                -- {"gate_id":..,"ref":"fault"|เลขข้อ} สำหรับปุ่มบนการ์ด
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS line_form_submission (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL REFERENCES line_form_link(token),
    sender_user_id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    khaeng TEXT NOT NULL,
    gate_id INTEGER NOT NULL REFERENCES gate(id),
    kind TEXT NOT NULL,              -- open_fault / open_repair / close
    item_no INTEGER,
    values_json TEXT NOT NULL,
    message_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', -- pending / linked
    line_message_id INTEGER REFERENCES line_message(id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
```

- พารามิเตอร์ใหม่ของ `AppContext.__init__`: `liff_id: str | None = None`, `liff_login_channel_id: str | None = None`, `liff_verifier: Callable[[str], str | None] | None = None`
  ถ้าไม่ส่งมา `get_proto_ctx` อ่านจาก env `LINE_PROTO_LIFF_ID` และ `LINE_PROTO_LOGIN_CHANNEL_ID`
- `AppContext.liff_enabled() -> bool` เป็นจริงเมื่อ `is_proto` และมีครบ liff_id, login channel id และ public base url
- `AppContext.issue_form_link(conn, group_id: str, form: str, target: dict | None, now_iso: str) -> str` คืน URL `https://liff.line.me/{liff_id}?t={token}` บวก `&f={kind}` ตามปุ่ม
- `resolve_form_link(conn, token: str, now_iso: str) -> sqlite3.Row | None` (ระดับโมดูล) คืน None ถ้าไม่มีหรือหมดอายุ
- `lp.add_uri_button(message: dict, label: str, url: str) -> dict` ใช้กับการ์ดแบบเดียวกับ `add_view_button` (ให้ `add_view_button` เรียกตัวนี้)
- `lp.form_menu_message(urls: dict[str, str]) -> dict` การ์ด Flex มีปุ่ม `แจ้งเสีย` / `แจ้งซ่อม` / `แจ้งใช้ได้` ตามคีย์ `open_fault` / `open_repair` / `close`
- `_advance_ask` ตอน `done` คืนคีย์เพิ่ม: `"kind"`, `"gate_id"`, `"item_no"` (เลขข้อที่เพิ่งเปิดถ้ามี)
- ใน webhook:
  - ข้อความที่ `lp.is_form_menu_request` เป็นจริง และ `liff_enabled()` และมี `group_id` → ตอบ `form_menu_message` (ลิงก์ 1 token ฟอร์ม `menu` ต่อการ์ด)
  - ถ้าไม่เปิดใช้ ไม่ตอบอะไร
  - การ์ดสรุปของ `open_fault` / `open_repair` ที่บันทึกแล้ว → เติมปุ่ม "แจ้งใช้ได้" (ฟอร์ม `close` และ target ของเรื่องนั้น)

- [ ] **Step 1: เขียนเทสต์ที่ต้องล้มก่อน**

```python
def test_menu_word_replies_with_three_form_buttons(self) -> None:
    self.text("แจ้ง")
    uris = [b["action"]["uri"] for b in _flex_buttons(self.sent[-1][1][0])]
    self.assertEqual(len(uris), 3)
    self.assertTrue(all(u.startswith("https://liff.line.me/0000000000-fake?t=") for u in uris))
    self.assertNotIn(GROUP, json.dumps(self.sent[-1][1], ensure_ascii=False))

def test_menu_word_silent_when_liff_not_configured(self) -> None:
    self.ctx.liff_id = None
    self.text("แจ้ง")
    self.assertEqual(self.sent, [])

def test_link_expires_after_15_minutes(self) -> None:
    conn = self.ctx.connect()
    try:
        url = self.ctx.issue_form_link(conn, GROUP, "menu", None, "2026-12-17T12:00:00+07:00")
        tok = url.split("t=")[1].split("&")[0]
        self.assertIsNotNone(srv.resolve_form_link(conn, tok, "2026-12-17T12:14:59+07:00"))
        self.assertIsNone(srv.resolve_form_link(conn, tok, "2026-12-17T12:15:01+07:00"))
        self.assertIsNone(srv.resolve_form_link(conn, "forged", "2026-12-17T12:00:01+07:00"))
    finally:
        conn.close()

def test_saved_fault_card_has_close_form_button(self) -> None:
    self.text(FULL_AYUTTHAYA)  # ข้อความแจ้งเสียครบช่องของเครื่องในทะเบียนทดสอบ
    labels = [b["action"]["label"] for b in _flex_buttons(self.sent[-1][1][0])]
    self.assertIn("แจ้งใช้ได้", labels)
```

(`_flex_buttons` เป็นตัวช่วยในไฟล์เทสต์ เดินหา node `type == "button"` ใน footer)
(`FULL_AYUTTHAYA` คือข้อความแจ้งเสียครบช่อง ที่ใช้ กม. ของเครื่องแรกในฐานทดสอบ ให้อ่านจาก `SELECT km, khaeng FROM gate LIMIT 1` ใน setUp)

- [ ] **Step 2: รันให้เห็นว่าล้ม** `python -X utf8 -m unittest test_line_liff.TestLinksAndButtons -v` → FAIL
- [ ] **Step 3: ทำให้ผ่าน** ตาม Interfaces (ตาราง → AppContext → ลิงก์ → ปุ่ม)
- [ ] **Step 4: รันเทสต์ให้ผ่าน** `test_line_liff`, `test_line_ask`, `test_server`, `test_init_db` → OK ทั้งหมด
- [ ] **Step 5: Commit** `git commit -m "ลิงก์ฟอร์มอายุ 15 นาทีผูกกลุ่ม ปุ่มแจ้ง และปุ่มแจ้งใช้ได้บนการ์ด"`

### Task 5: เส้นทาง `/api/liff/*`

**Files:**
- Modify: `tools/server.py` (`do_POST` + ตัวจัดการใหม่ใน `DemoHandler`)
- Test: `tools/test_line_liff.py` (คลาส `TestLiffApi` ใช้ fixture ของ Task 4 และ `liff_verifier=lambda tok: {"tok-a": USER, "tok-b": OTHER_USER}.get(tok)`)

**Interfaces:**
- Consumes:
  - `resolve_form_link`, `line_form_submission` จาก Task 4
  - `lf.validate_form`, `lf.compose_message` จาก Task 3
  - `resolve_khaeng_for_incoming`, `line_sender_binding`
- Produces: `_verify_line_id_token(id_token: str, channel_id: str) -> str | None` (ระดับโมดูล)
  - ส่ง `POST https://api.line.me/oauth2/v2.1/verify` แบบ form-encoded `id_token` + `client_id` แล้วคืน `sub` เมื่อได้ 200
  - หมดเวลา 5 วินาที ถ้าผิดพลาดใด ๆ คืน None
  - ใช้เมื่อไม่ได้ส่ง `liff_verifier` มา
- ทุกเส้นทางรับ JSON ที่มี `id_token` และ `t`
  - token ไม่ผ่าน → 401 `{"error": "ยืนยันตัวตน LINE ไม่ผ่าน"}`
  - ลิงก์ไม่มีหรือหมดอายุ → 410 `{"error": "ลิงก์หมดอายุ พิมพ์ แจ้ง ในกลุ่มใหม่"}`
  - ทำงานบน `ctx.get_proto_ctx(allow_without_secret=True)`
  - คำตอบห้ามมี userId หรือ groupId
- `POST /api/liff/session` → 200:
  - `{"khaeng": str|null, "khaengs": [...ถ้ายังไม่ผูก], "gates": [{"id","km","gate_type","between_stations","has_open_fault"}], "open_items": [{"gate_id","km","ref","text","level"}], "form": str, "target": {...}|null}`
  - gates เอาเฉพาะ `is_active = 1` และ `gate_status != 'ยกเลิกแล้ว'` เรียงตาม `km_meters`
  - ref ของเหตุขัดข้องคือ `"fault"` level `"ด่วนที่สุด"` · ref ของข้อรอซ่อมคือเลขข้อ level `"ปกติ"`
  - ถ้าใส่ `khaeng` มาในคำขอ (ส่งแทนแขวงอื่น) จะคืนรายชื่อของแขวงนั้นแทน
- `POST /api/liff/bind-khaeng` `{khaeng}`
  - เพิ่มแถวใน `line_sender_binding` โดย `bound_by = "liff"` → 200 `{"khaeng"}`
  - แขวงไม่อยู่ในทะเบียน → 400
  - ผูกแล้ว → 409 (เปลี่ยนแขวงที่ผูกไม่ได้ทางนี้)
- `POST /api/liff/submit` `{kind, gate_id, item_ref?, values, khaeng?}`
  - แขวงที่ใช้ = `khaeng` ในคำขอ ถ้าไม่มีใช้แขวงที่ผูกไว้ ไม่มีทั้งคู่ → 400
  - เครื่องไม่อยู่ในแขวงนั้น ยกเลิกแล้ว หรือไม่ active → 409
  - `open_fault` กับเครื่องที่มีเหตุค้าง → 409 `{"error": "has_open_fault"}`
  - ปิดงานกับเรื่องที่ไม่ค้างแล้ว → 409
  - `validate_form` ไม่ผ่าน → 400 `{"error": "กรอกไม่ครบ", "missing": [...]}`
  - ปิดงานที่ `repaired_at` ก่อนเวลาเปิดเรื่อง (`fault` วันที่แจ้ง หรือ `repair_item.opened_at`) → 400 โดย `missing` มี `"repaired_at"`
  - ผ่าน → เพิ่ม `line_form_submission` (หมดอายุ 30 นาที, group_id จากลิงก์) แล้ว 200 `{"submission_id", "text"}`

- [ ] **Step 1: เขียนเทสต์ที่ต้องล้มก่อน**

```python
def test_session_requires_valid_token_and_link(self) -> None:
    self.assertEqual(self.api("session", id_token="bad", t=self.tok)[0], 401)
    self.assertEqual(self.api("session", id_token="tok-a", t="forged")[0], 410)

def test_unbound_sender_binds_once(self) -> None:
    st, body = self.api("session", id_token="tok-a", t=self.tok)
    self.assertEqual((st, body["khaeng"]), (200, None))
    self.assertIn(self.khaeng, body["khaengs"])
    self.assertEqual(self.api("bind-khaeng", id_token="tok-a", t=self.tok, khaeng=self.khaeng)[0], 200)
    self.assertEqual(self.api("bind-khaeng", id_token="tok-a", t=self.tok, khaeng=self.khaeng)[0], 409)

def test_session_never_leaks_line_ids(self) -> None:
    _st, body = self.api("session", id_token="tok-a", t=self.tok, khaeng=self.khaeng)
    raw = json.dumps(body, ensure_ascii=False)
    self.assertNotIn(USER, raw)
    self.assertNotIn(GROUP, raw)

def test_submit_returns_composed_text(self) -> None:
    st, body = self.api("submit", id_token="tok-a", t=self.tok, khaeng=self.khaeng, kind="open_fault",
                        gate_id=self.gate_id, values=OPEN_FAULT_VALUES)
    self.assertEqual(st, 200)
    self.assertTrue(body["text"].startswith(f"แจ้งเสีย แขวง{self.khaeng} กม.{self.gate_km}"))

def test_submit_rejects_missing_and_future_time(self) -> None:
    st, body = self.api("submit", id_token="tok-a", t=self.tok, khaeng=self.khaeng, kind="open_fault",
                        gate_id=self.gate_id, values={**OPEN_FAULT_VALUES, "usability": "", "reported_at": "2030-01-01T00:00:00+07:00"})
    self.assertEqual(st, 400)
    self.assertEqual(set(body["missing"]), {"usability", "reported_at"})

def test_submit_rejects_unknown_khaeng(self) -> None:
    self.assertEqual(self.api("submit", id_token="tok-a", t=self.tok, khaeng="ไม่มีแขวงนี้", kind="open_repair",
                              gate_id=self.gate_id, values={"item_text": "x", "reported_at": NOW_ISO})[0], 400)

def test_submit_rejects_second_open_fault_and_closed_target(self) -> None:
    _open_fault_directly(self.ctx, self.gate_id)
    self.assertEqual(self.api("submit", id_token="tok-a", t=self.tok, khaeng=self.khaeng, kind="open_fault",
                              gate_id=self.gate_id, values=OPEN_FAULT_VALUES)[1]["error"], "has_open_fault")
    self.assertEqual(self.api("submit", id_token="tok-a", t=self.tok, khaeng=self.khaeng, kind="close",
                              gate_id=self.gate_id, item_ref=99, values=CLOSE_ITEM_VALUES)[0], 409)

def test_close_before_open_time_rejected(self) -> None:
    item_no = _open_repair_item_directly(self.ctx, self.gate_id)  # เปิดผ่าน webhook ตอนนี้
    st, body = self.api("submit", id_token="tok-a", t=self.tok, khaeng=self.khaeng, kind="close", gate_id=self.gate_id,
                        item_ref=item_no, values={"repair_detail": "x", "repaired_at": "2026-01-01T08:00:00+07:00"})
    self.assertEqual((st, body["missing"]), (400, ["repaired_at"]))

def test_cancelled_gate_is_hidden_and_rejected(self) -> None:
    _cancel_gate(self.ctx, self.gate_id)
    _st, body = self.api("session", id_token="tok-a", t=self.tok, khaeng=self.khaeng)
    self.assertNotIn(self.gate_id, [g["id"] for g in body["gates"]])
    self.assertEqual(self.api("submit", id_token="tok-a", t=self.tok, khaeng=self.khaeng, kind="open_repair",
                              gate_id=self.gate_id, values={"item_text": "x", "reported_at": NOW_ISO})[0], 409)
```

- ตัวช่วยในไฟล์เทสต์:
  - `self.api(name, **body) -> (status, json)` ส่ง POST ไป `/api/liff/{name}`
  - `_open_fault_directly` ใช้ข้อความแจ้งเสียผ่าน webhook
  - `_cancel_gate` สั่ง `UPDATE gate SET gate_status='ยกเลิกแล้ว'`
- ค่าใน setUp:
  - `self.tok` ได้จาก `issue_form_link`
  - `NOW_ISO` คือเวลาปัจจุบันของเครื่อง เพราะเส้นทางจริงใช้ `now_iso()`
  - `OPEN_FAULT_VALUES` และ `CLOSE_ITEM_VALUES` ใช้ `NOW_ISO` เป็นเวลา

- [ ] **Step 2: รันให้เห็นว่าล้ม** `python -X utf8 -m unittest test_line_liff.TestLiffApi -v` → FAIL (404)
- [ ] **Step 3: ทำให้ผ่าน** ตาม Interfaces
- [ ] **Step 4: รันเทสต์ทั้งไฟล์ให้ผ่าน** `test_line_liff`, `test_line_ask`, `test_server` → OK
- [ ] **Step 5: Commit** `git commit -m "เส้นทาง /api/liff session bind-khaeng submit ตรวจ ID token และลิงก์"`

### Task 6: จับคู่ข้อความที่กลับมาทาง webhook

**Files:**
- Modify: `tools/server.py` (`_process_line_webhook_events` ในสาขาข้อความแพทเทิร์น)
- Test: `tools/test_line_liff.py` (คลาส `TestEcho`)

**Interfaces:**
- Consumes: `line_form_submission` (Task 4) และ `/api/liff/submit` (Task 5)
- Produces: `_take_form_submission(conn, group_id: str | None, sender_user_id: str | None, text: str, now_iso: str) -> sqlite3.Row | None`
  - เลือกแถว `status='pending'` ที่ group, sender และ `message_text` ตรงทุกตัวอักษร และ `expires_at >= now_iso`
  - ถ้ามีหลายแถวเอาแถวล่าสุด
  - ยังไม่แก้สถานะในฟังก์ชันนี้
- ถ้าเจอแถว ให้สร้าง `report = lp.parse_report(text, known_k)` แล้วตั้งค่าดังนี้
  - `report["gate_id"] = row["gate_id"]`
  - `report["khaeng_answer"] = row["khaeng"]`
  - `report["item_ref"] = row["item_no"]` เมื่อเป็นการปิดข้อรอซ่อม
- ใช้ `khaeng = row["khaeng"]` และ `k_status = "resolved"` ตอนเพิ่ม `line_message` แล้วเรียก `_advance_ask` ตามเดิม
- หลังได้ `line_message_id` ให้ `UPDATE line_form_submission SET status='linked', line_message_id=?`
- webhook ที่ส่งซ้ำถูกกันด้วยการเช็ก `webhook_event_id` เดิมอยู่แล้ว และต้องเช็กก่อนจับคู่

- [ ] **Step 1: เขียนเทสต์ที่ต้องล้มก่อน**
  ใช้ตัวช่วย `submit_then_echo(user=USER, group=GROUP, text_override=None, minutes=1)` ที่เรียก `/api/liff/submit` แล้วส่ง event ข้อความด้วยข้อความที่ได้

```python
def test_echo_saves_with_chosen_gate_and_replies_card(self) -> None:
    self.submit_then_echo()
    self.assertIn("บันทึกแล้ว", json.dumps(self.sent[-1][1], ensure_ascii=False))
    sub = self.row("SELECT status, line_message_id FROM line_form_submission")
    self.assertEqual(sub["status"], "linked")
    self.assertEqual(self.row("SELECT gate_id FROM fault ORDER BY id DESC LIMIT 1")["gate_id"], self.gate_id)

def test_echo_from_other_user_or_group_is_not_linked(self) -> None:
    self.submit_then_echo(user=OTHER_USER)
    self.submit_then_echo(group="Cfake-group-0002")
    self.assertEqual(self.row("SELECT COUNT(*) AS n FROM line_form_submission WHERE status='linked'")["n"], 0)

def test_expired_submission_is_not_linked(self) -> None:
    self.submit_then_echo(minutes=31)
    self.assertEqual(self.row("SELECT status FROM line_form_submission")["status"], "pending")

def test_edited_text_falls_back_to_pattern_path(self) -> None:
    self.submit_then_echo(text_override=lambda t: t + "\nหมายเหตุ เพิ่มเอง")
    self.assertEqual(self.row("SELECT status FROM line_form_submission")["status"], "pending")
    self.assertEqual(self.row("SELECT COUNT(*) AS n FROM line_message")["n"], 1)

def test_same_text_sent_twice_saves_once(self) -> None:
    text = self.submit_then_echo()
    self.text(text, minutes=2)
    self.assertEqual(self.row("SELECT COUNT(*) AS n FROM line_form_submission WHERE status='linked'")["n"], 1)
    self.assertEqual(self.row("SELECT COUNT(*) AS n FROM fault")["n"], 1)
```

`submit_then_echo` คืนข้อความที่ส่ง ข้อความที่สองที่เหมือนกันเข้าเส้นทางแพทเทิร์น แล้วถูกกฎเปิดได้ทีละเหตุกันไว้ จึงต้องไม่มี fault แถวที่สอง

- [ ] **Step 2: รันให้เห็นว่าล้ม** `python -X utf8 -m unittest test_line_liff.TestEcho -v` → FAIL
- [ ] **Step 3: ทำให้ผ่าน** ตาม Interfaces
- [ ] **Step 4: รันเทสต์ทุกไฟล์ให้ผ่าน** `test_line_liff`, `test_line_ask`, `test_server`, `test_init_db` → OK
- [ ] **Step 5: Commit** `git commit -m "จับคู่ข้อความจากฟอร์มที่กลับมาทาง webhook แล้วบันทึกด้วยเครื่องกั้นที่เลือก"`

### Task 7: หน้าฟอร์ม `/liff/` และโหมดทดสอบบนเครื่อง

**Files:**
- Create: `prototype/liff.html`
- Modify: `tools/server.py` (`do_GET` เสิร์ฟ `/liff/` และ `/liff` ส่วน `_verify` รับ token แบบ dev)
- Test: `tools/test_line_liff.py` (คลาส `TestLiffPage`), ตรวจในเบราว์เซอร์ด้วย skill `verify-gate-web`

**Interfaces:**
- Consumes: `/api/liff/*` (Task 5), `/api/proto/simulate` (มีอยู่แล้ว รับ `{kind:"text", text, user_id, group_id}` เฉพาะ localhost)
- Produces:
  - `GET /liff/` ส่ง `prototype/liff.html` พร้อม header `Cache-Control: no-store` และ `Referrer-Policy: no-referrer`
  - หน้าอ่าน LIFF ID จาก `GET /api/liff/config` → `{"liff_id": str|null}` (ไม่ต้องใช้ token)
- **โหมด dev**: ใช้ได้เมื่อ env `GATE_LIFF_DEV=1` และคำขอมาจาก `127.0.0.1` เท่านั้น
  - id_token รูปแบบ `dev:<userId>` ผ่านการตรวจ
  - ลิงก์ token `dev` ผ่านเสมอ โดยผูกกับกลุ่ม `Cproto-group-01`
  - หน้าเปิดโหมดนี้เมื่อ URL มี `?dev=1` แล้วข้าม SDK ไปเลย
  - ขั้นส่งข้อความเปลี่ยนเป็นเรียก `/api/proto/simulate` ด้วย user `Uproto-tester-01` และกลุ่ม `Cproto-group-01`
- **ลำดับของหน้า**:
  1. `liff.init({liffId})`
  2. ถ้า `liff.getContext().type !== "group"` แสดงว่าให้เปิดจากกลุ่ม แล้วหยุด
  3. `session`
  4. ถ้ายังไม่ผูกแขวง ให้เลือกแขวง แล้วเรียก `bind-khaeng`
  5. ฟอร์มตาม `f` (หรือหน้าเลือก 3 อย่างถ้าเป็น `menu`)
  6. `submit`
  7. `liff.sendMessages([{type:"text", text}])`
  8. สำเร็จ: ขึ้นว่า "ส่งเข้ากลุ่มแล้ว ส่งรูปต่อในกลุ่มได้เลย" แล้ว `liff.closeWindow()` หลัง 1.5 วินาที
  9. ล้มเหลว: ขึ้นว่า "ยังไม่ได้ส่งเข้ากลุ่ม" พร้อมปุ่มลองใหม่ ปุ่มนี้ส่งข้อความเดิม ไม่ submit ใหม่
- ช่องและปุ่มตามตารางในสเปก
  - ฟอร์มแจ้งเสียกับเครื่องที่ `has_open_fault` ให้เตือนก่อนกรอก พร้อมปุ่มไปแจ้งใช้ได้
  - ฟอร์มแจ้งใช้ได้ แสดงระยะเวลาเสียถึงเสร็จ คำนวณจากเวลาเปิดเรื่องใน `open_items`
  - ถ้าต้องใช้เวลาเปิดเรื่อง ให้เพิ่มคีย์ `opened_at` ใน `open_items` ของ Task 5
- ตัวอักษรอย่างน้อย 16px ปุ่มสูงอย่างน้อย 44px ผ่าน WCAG 2.1 AA ตาม `docs/requirements.md`

- [ ] **Step 1: เขียนเทสต์ที่ต้องล้มก่อน**

```python
def test_liff_page_served_without_cache(self) -> None:
    with urllib.request.urlopen(f"{self.base}/liff/", timeout=10) as resp:
        self.assertEqual(resp.headers["Cache-Control"], "no-store")
        self.assertIn("static.line-scdn.net/liff/edge/2/sdk.js", resp.read().decode("utf-8"))

def test_dev_token_rejected_without_dev_env(self) -> None:
    self.assertEqual(self.api("session", id_token="dev:Ufake-user-0001", t="dev")[0], 401)
```

- [ ] **Step 2: รันให้เห็นว่าล้ม** `python -X utf8 -m unittest test_line_liff.TestLiffPage -v` → FAIL
- [ ] **Step 3: ต่อ `prototype/liff.html` (มีหน้าตาและโหมดตัวอย่างแล้ว ตามที่กานขอ 18 ธ.ค.) เข้ากับเส้นทางจริง** ตาม Interfaces · ตัวเรียงข้อความใน JS (`composeMessage`) ต้องให้ผลตรงกับ `line_form.compose_message` ทุกตัวอักษร
- [ ] **Step 4: รันเทสต์ให้ผ่าน** `test_line_liff` → OK
- [ ] **Step 5: ตรวจในเบราว์เซอร์** ใช้ skill `verify-gate-web`
  - เปิดเซิร์ฟเวอร์ด้วย `GATE_LIFF_DEV=1` แล้วเปิด `http://127.0.0.1:8000/liff/?dev=1&t=dev&f=menu`
  - กรอกแจ้งเสีย → ส่ง
  - ตรวจว่า `/proto` มีข้อความและผล "บันทึกแล้ว"
  - กรอกแจ้งใช้ได้ของเรื่องเดียวกัน → เหตุปิด
  - ถ่ายภาพหน้าจอมือถือ (375×812) ทั้งสองฟอร์ม
- [ ] **Step 6: Commit** `git add prototype/liff.html` แล้ว `git add -p tools/server.py tools/test_line_liff.py` แล้ว `git commit -m "หน้าฟอร์ม LIFF แจ้งเสีย แจ้งซ่อม แจ้งใช้ได้ และโหมดทดสอบบนเครื่อง"`

### Task 8: เอกสาร

**Files:**
- Modify: `docs/plan.md`, `docs/requirements.md`, `CONTEXT.md`, `docs/merge-scope/proto-setup-checklist.md`

- [ ] **Step 1: `docs/plan.md`**
  - เพิ่มมติ `(18 ธ.ค.)` ใต้ส่วนการตัดสินใจ
    - เปิดใช้ฟอร์ม LIFF เป็นทางเลือกคู่กับการพิมพ์ กลับมติ 16 ธ.ค. ข้อ 11
    - เข้าได้จากปุ่มที่บอทตอบเท่านั้น ลิงก์อายุ 15 นาทีผูกกลุ่ม
    - บันทึกเมื่อข้อความขึ้นกลุ่มแล้ว
    - กานอนุมัติ Bypass Cloudflare ของ `liff/*` และ `api/liff/*`
    - ลิงก์ไปสเปก
  - เพิ่มงานค้าง `[ ]` สำหรับขั้นตั้งค่าของกาน
- [ ] **Step 2: `docs/requirements.md`** เพิ่มหัวข้อ `## ฟอร์มแจ้งเหตุใน LINE (โปรโตไทป์ OA ทดสอบ)` สรุปช่องบังคับ ทางเข้า และกติกากันกลุ่มผิด ตามสเปก
- [ ] **Step 3: `CONTEXT.md`** เพิ่มแถวในตารางคำศัพท์
  - "ฟอร์มแจ้งเหตุใน LINE"
  - "แจ้งซ่อมเสร็จ" (คำที่พิมพ์ได้ ความหมายเท่ากับแจ้งใช้ได้)
  - หัวข้อ "รับแจ้ง" / "ซ่อมเสร็จ"
- [ ] **Step 4: `docs/merge-scope/proto-setup-checklist.md`** เพิ่มขั้นตอนใหม่ตามหัวข้อ "ขั้นที่กานต้องทำเอง" ในสเปก ได้แก่
  - ช่อง LINE Login
  - Linked OA
  - LIFF app
  - เปลี่ยนเป็น Published
  - Bypass Cloudflare ของ `liff/*` และ `api/liff/*`
  - ค่า 2 ตัวใน `.env` แล้วรีสตาร์ตด้วย `gate_supervisor.py restart`
  - ทดลองพิมพ์ "แจ้ง" ในกลุ่มทดสอบ
- [ ] **Step 5: Commit** `git add -p docs/plan.md docs/requirements.md CONTEXT.md docs/merge-scope/proto-setup-checklist.md` แล้ว `git commit -m "บันทึกมติและคู่มือตั้งค่าฟอร์มแจ้งเหตุใน LINE"`

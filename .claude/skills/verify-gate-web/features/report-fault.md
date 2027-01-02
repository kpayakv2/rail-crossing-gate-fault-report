# Report a fault

A khaeng user opens a new เหตุขัดข้อง by picking a เครื่องกั้น from the registry list (never by typing a กม.), filling in the date, the report telegram, the อาการ, สภาพการใช้งาน, จัดคนเฝ้า, and the สาเหตุ, then saving. The fault appears in `งานค้าง`. A gate can have only one open fault at a time.

## Sub-features

- `report-pick` searches by กม. or station, then picks a gate from `#selRepGate`.
- `report-save` stores a new fault and shows the green banner.
- `report-validate` blocks a save with missing fields and lists them in a red banner.
- `report-no-telegram` opens a fault without a number when `#chkRepNoTel` is ticked. The fault is stored with `report_telegram` NULL and shows the badge `รอโทรเลข`.
- `report-one-open` refuses a second open fault on the same gate (amber banner in the UI, 409 from the API).
- `report-scope` lets a khaeng account report only its own khaeng's gates (403 otherwise). `hq` cannot report (403).

## How to get to it (user POV)

- Nav button `4. แจ้งเหตุขัดข้อง` (shown only to khaeng and superuser accounts).
- On the gate page, button `แจ้งเหตุขัดข้องเครื่องนี้` (`#btnGateToReport`) opens this form with that gate picked. A gate with an open fault shows `#btnGateToClose` instead.
- On the khaeng page, button `#btnKhaengToReport`.

## Driving it with the browser pane + verify_gate.py

Preconditions:

- Signed in as `khonkaen`. The header textbox `ชื่อผู้บันทึก` (`#inpRecorderName`) is filled, or the save is refused with an error under that field (`#inpRecorderNameErr`).
- A Khon Kaen gate with no open fault. Find one with `verify_gate.py db "SELECT g.id, g.km FROM gate g WHERE g.khaeng='ขอนแก่น' AND g.is_active=1 AND g.id NOT IN (SELECT gate_id FROM fault WHERE cancel_telegram IS NULL) LIMIT 3"`. On a fresh seed, the [registered marker `153+163.40`](<../../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx>) is available; use the ID returned by the query.
- Save the before count: `verify_gate.py db "SELECT COUNT(*) n FROM fault" --save report-count-before`.

- **Open the form.** Click nav button `4. แจ้งเหตุขัดข้อง`. The heading reads `แจ้งเหตุขัดข้อง (เปิดงาน · แขวงขอนแก่น)`.
- **Search.** `form_input` textbox `พิมพ์ กม. หรือชื่อสถานี` (`#inpRepSearch`) = `153+163` (from the [source registry](<../../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx>)). The combobox `#selRepGate` now starts with `— เลือกเครื่องกั้น —` (the form starts with no gate picked), and the match is an option below it.
- **Pick.** `form_input` on `#selRepGate` with the gate ID returned by the query. The status line (`#repPicked`) reads `ข.1 กม.153+163.40 · หินซ้อน- แก่งเสือเต้น ...`; the kilometer marker is from the [source registry](<../../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx>).
- **Fill.** Textbox `วันที่ชำรุด *` = `14 ธ.ค. 69` (Thai short date, Buddhist year). Textbox `เลขที่โทรเลขแจ้งขัดข้อง *` = `VERIFY-001`. Click chip button `คานไม่ลง`. Find again, then fill textbox `รายละเอียดสาเหตุ *`. สภาพการใช้งาน, จัดคนเฝ้า, สาเหตุ (`#selRepCause`), and สถานะงานซ่อม (`#selRepWork`) start empty and are required. Pick each one.
- **Save.** Click button `บันทึกเปิดเหตุขัดข้อง` (`#btnSaveNewIncident`). A green banner reads `เปิดเหตุขัดข้อง กม.153+163.40 แล้ว · เพิ่มเข้าเมนู "งานค้าง"` (marker from the [source registry](<../../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx>)). The `5. งานค้าง` badge goes up by one, and the form goes blank. Pick the same gate again: an amber banner `เครื่องนี้ยังมีเหตุขัดข้องที่ยังไม่ยกเลิก (แจ้ง VERIFY-001 ...)` appears, with the save button disabled.
- **Proof.** Take a screenshot and copy it to `evidence\report-saved.jpg`. Run `verify_gate.py db "SELECT id, gate_id, report_telegram, symptom, usability, watchkeeper_status, cause, created_by, account_username FROM fault WHERE report_telegram='VERIFY-001'" --save report-row` (expect `account_username` `khonkaen`), `verify_gate.py db "SELECT COUNT(*) n FROM fault" --save report-count-after` (before + 1), and `verify_gate.py api GET api/faults --as hq --save report-hq-view` (contains `VERIFY-001`).
- **One open fault.** Run `verify_gate.py api POST api/faults --as khonkaen --json-file <body>` on the same gate, with `actor` and `recorder_name` in the body. Expect status `409` and an error that names `VERIFY-001`.
- **Scope.** The same body as `lamchi` on a Khon Kaen gate returns `403 ไม่มีสิทธิ์แก้ไขข้อมูลของแขวงอื่น`. As `hq` it returns `403 บัญชีฝ่าย สส. ดูอย่างเดียว ...`.

## Gotchas

- Typing in the search box does not change the picked gate. The old pick stays until you choose an option. Assert `#repPicked`, not the search text.
- Every fill or chip click re-renders the form. Values persist in app state, but refs go stale. Run `find` again before the next action.
- The API needs `actor` or `recorder_name` (the UI sends both from `ชื่อผู้บันทึก`). Without one it returns 400 "กรุณาระบุชื่อผู้บันทึกก่อนบันทึก" before it checks permissions, so a missing name hides a 403.
- Required API fields: `gate_id report_telegram` (or `telegram_pending: true`) `reported_at symptom cause usability watchkeeper_status repair_status`. `reported_at` is ISO (`2026-12-14`). The UI converts the Thai date.
- A telegram number that matches another fault of the same khaeng shows `#repTelWarn`, and saving asks a `confirm()`. Accept it to save anyway.
- A gate whose status is `ยกเลิกแล้ว` cannot take a fault (400).

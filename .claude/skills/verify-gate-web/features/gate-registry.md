# Gate registry page

Tab `3. เครื่องกั้น` shows one เครื่องกั้น at a time: its identity, status, fault history, and photos. Users filter by khaeng, search by รหัส, กม., station, ตอน, or ถนน, and pick from the list. A khaeng user can edit gate data, which becomes a change with history, and can start a fault report for that gate. Retired gates (`ยกเลิกแล้ว`) are read-only and offer `ส่งข้อเสนอเปิดกลับ` instead.

## Sub-features

- `gate-search` filters with `#selGateKhaeng` and `#inpGateSearch`, then picks in `#selGateKm`.
- `gate-to-report` opens the report form with this gate picked.
- `gate-edit` opens the edit form, changes a field, and saves it to history.
- `gate-confirm` confirms the whole gate with `#btnConfirmGate`; the `รอแขวงยืนยัน` pill goes away.
- `gate-reactivate` proposes reopening a retired gate.

## How to get to it (user POV)

- Nav button `3. เครื่องกั้น`.
- From the overview map, button `#btnOpenGateFromMap` after selecting a gate marker.

## Driving it with the browser pane + verify_gate.py

Preconditions:

- Signed in as `khonkaen` (edit) or `hq` (view only, no edit buttons).

- **Find a gate.** Click nav `3. เครื่องกั้น`. `form_input` `#selGateKhaeng` = `ขอนแก่น`. `form_input` textbox `ค้นหาในทะเบียน ...` (`#inpGateSearch`) = [`537+279`](<../../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx>). `#gateCount` shows the matches. Pick an option in `#selGateKm`. The H1 reads `เครื่องกั้น <ชนิด> กม.<กม.> (ขอนแก่น)`.
- **To report.** Click `#btnGateToReport` (only on a gate without an open fault; otherwise `#btnGateToClose` opens that fault in งานค้าง). The report tab opens with this gate picked (see report-fault.md).
- **Edit.** Click `#btnToggleGateEdit`. Change one field, such as the `[data-field="caretaker"]` input. Click `#btnSaveGateEdit`. Prove it with `verify_gate.py db "SELECT * FROM registry_history WHERE gate_id=<id> ORDER BY id DESC LIMIT 3" --save gate-edit-history` and a reload of the page.
- **Confirm.** Sign in as the gate's khaeng, type the recorder name, click `#btnConfirmGate`. `#gateConfirm` shows who and when; `#gateSource` shows file, sheet, and row. The button is hidden while the gate has open questions, for `hq`, and once confirmed. Prove it with `verify_gate.py db "SELECT gate_code, confirmed_by, confirmed_at FROM gate WHERE confirmed_at IS NOT NULL"`.

## Gotchas

- Search and manual edit were driven in a disposable run. The caretaker value was restored to its seeded value and both edits appeared in `registry_history`. The report-from-gate and retired-gate reactivation paths remain untested.
- The old site had a mistyped gate marker. The registered marker, such as [`537+279.35`](<../../../../data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx>), is the source of truth. Select a gate from the registry; never require an exact typed กม. match.
- กม. and retirement are protected fields. The web cannot change them. They change only through `tools/manage_accounts.py` (`fix-km`, `retire-gate`), and verification must not use that CLI on a real DB.

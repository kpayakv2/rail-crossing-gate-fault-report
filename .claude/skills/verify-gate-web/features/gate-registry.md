# Gate registry page

Tab `3. เครื่องกั้น` shows one เครื่องกั้น at a time: its identity, status, fault history, and photos. Users filter by khaeng, search by กม., station, or ตอน, and pick from the list. A khaeng user can edit gate data, which becomes a change with history, and can start a fault report for that gate. Retired gates (`ยกเลิกแล้ว`) are read-only and offer `ส่งข้อเสนอเปิดกลับ` instead.

## Sub-features

- `gate-search` filters with `#selGateKhaeng` and `#inpGateSearch`, then picks in `#selGateKm`.
- `gate-to-report` opens the report form with this gate picked.
- `gate-edit` opens the edit form, changes a field, and saves it to history.
- `gate-reactivate` proposes reopening a retired gate.

## How to get to it (user POV)

- Nav button `3. เครื่องกั้น`.
- From the overview map, button `#btnOpenGateFromMap` after selecting a gate marker.

## Driving it with the browser pane + verify_gate.py

Preconditions:

- Signed in as `khonkaen` (edit) or `hq` (view only, no edit buttons).

- **Find a gate.** Click nav `3. เครื่องกั้น`. `form_input` `#selGateKhaeng` = `ขอนแก่น`. `form_input` textbox `ค้นหาในทะเบียน ...` (`#inpGateSearch`) = `537+279`. `#gateCount` shows the matches. Pick an option in `#selGateKm`. The H1 reads `เครื่องกั้น <ชนิด> กม.<กม.> (ขอนแก่น)`.
- **To report.** Click `#btnGateToReport`. The report tab opens with this gate picked (see report-fault.md).
- **Edit.** Click `#btnToggleGateEdit`. Change one field, such as the `[data-field="caretaker"]` input. Click `#btnSaveGateEdit`. Prove it with `verify_gate.py db "SELECT * FROM registry_history WHERE gate_id=<id> ORDER BY id DESC LIMIT 3" --save gate-edit-history` and a reload of the page.

## Gotchas

- Not yet driven end to end in a verification run. The first run that does should fix any step above that differs and remove this line.
- The real gate km in the old site was mistyped (537+297.35 against 537+279.35). The search is the user path. Never assert on a typed กม. matching exactly.
- กม. and retirement are protected fields. The web cannot change them. They change only through `tools/manage_accounts.py` (`fix-km`, `retire-gate`), and verification must not use that CLI on a real DB.

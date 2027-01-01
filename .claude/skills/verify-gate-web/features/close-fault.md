# Update and close a fault

In `งานค้าง` a khaeng user picks an open เหตุขัดข้อง, records progress (repair status, สภาพการใช้งาน, จัดคนเฝ้า, a note, a related telegram), and finally closes it with the cancel telegram, the date it worked again, and the repair detail. Closing sets the gate back to `ปกติ`.

## Sub-features

- `close-pick` selects an open fault from the left list.
- `close-progress` adds a progress row without closing.
- `close-preset` uses `ตั้งค่า: ส่งเรื่องจัดซื้อจัดจ้าง` to prefill a procurement update.
- `close-add-telegram` fills the missing report telegram (`#inpAddTel`, `#inpAddTelDate`, `#btnAddTel`), shown only while the fault waits for one.
- `close-incomplete` closes with fields missing: `#btnCloseJob` lists what is missing in `#closeMissing`, then `#btnCloseIncomplete` closes. The working-again date is still required; missing values are stored as `ไม่มีข้อมูล`.
- `close-job` closes the fault. The gate status returns to `ปกติ`.
- `close-validate` refuses a close date before the report date (400), a close time before the report time on the same day (400), and a second close (409).

## How to get to it (user POV)

- Nav button `5. งานค้าง` (khaeng and superuser accounts).
- On the report page, button `ไปบันทึกความคืบหน้าเหตุเดิม` (`#btnGoCloseExisting`) when the gate already has an open fault.

## Driving it with the browser pane + verify_gate.py

Preconditions:

- Signed in as `khonkaen` with `ชื่อผู้บันทึก` filled.
- An open fault you own, ideally one from report-fault.md (`VERIFY-001`). Save its row first: `verify_gate.py db "SELECT id, repair_status, cancel_telegram FROM fault WHERE report_telegram='VERIFY-001'" --save close-before`.

- **Pick.** Click nav `5. งานค้าง`. Click the list button for the open fault created in report-fault.md (class `btn-pick-close`). The heading `#closeTitle` should show the registered marker selected there.
- **Progress.** Click chip `กำลังดำเนินการ` under `สถานะงานซ่อม`. Fill `หมายเหตุความคืบหน้า` (`#inpCloseNote`), then click `บันทึกความคืบหน้า` (`#btnSaveProgress`). A new line appears under `บันทึกความคืบหน้า:`. Prove it with `verify_gate.py db "SELECT * FROM fault_progress WHERE fault_id=<id>" --save close-progress`.
- **Close.** Fill `วันที่ใช้การได้ปกติ *` (`#inpCloseDate`, for example `14 ธ.ค. 69`), `เวลา *` (`#inpCloseTime`, `16:30`), `เลขที่โทรเลขยกเลิกขัดข้อง *` (`#inpCloseTel`, `VERIFY-CLOSE-001`), and `รายละเอียดการซ่อม *` (`#inpCloseFix`). Click `ปิดงาน (ยกเลิกขัดข้อง)` (`#btnCloseJob`). The fault leaves the list, and the `5. งานค้าง` badge goes down by one.
- **Proof.** Copy a screenshot into `evidence\`. Run `verify_gate.py db "SELECT f.cancel_telegram, f.cancelled_time, g.gate_status FROM fault f JOIN gate g ON g.id=f.gate_id WHERE f.report_telegram='VERIFY-001'" --save close-after`: expect `VERIFY-CLOSE-001`, `16:30` and `ปกติ`. Then check that `verify_gate.py api GET api/faults --as hq` no longer lists it as open.

## Gotchas

- Proven end to end in a disposable run: selected an open fault, saved progress, closed it in the UI, verified the closed row and normal gate status in the database, and confirmed the hq open-fault list no longer includes it.
- `แก้ไขแล้ว` as repair status does not close the fault (hint `#clWorkNote`). Only `#btnCloseJob` closes it.
- The police report number (`#inpClosePoliceNo`) and damage party (`#inpCloseDamageParty`) show only for the matching สาเหตุ.
- API: `POST api/faults/<id>/progress` and `POST api/faults/<id>/close`. A number that already exists is not overwritten (`409`). `close` takes `allow_incomplete: true`. A second close returns `409 เหตุขัดข้องนี้ปิดงานไปแล้ว`.

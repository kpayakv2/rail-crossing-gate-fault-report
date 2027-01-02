# LINE proposals on the khaeng page

Tab `2. หน้าแขวง` lets a khaeng user paste a LINE daily report, have the system read it, match each line to a เครื่องกั้น, and queue proposals. A person then confirms or dismisses each proposal. LINE is input only: nothing is sent to LINE. The page also carries the daily confirmation banner and the first-batch confirmation (`ยืนยันเหตุค้างชุดแรก`) for a newly live khaeng.

## Sub-features

- `line-parse` turns pasted text in `#lineTextarea` into proposals with `#btnParseLine`.
- `line-counts` shows what the latest report yielded in `#lastReportRead` (read, needs review, station signals, cancelled). Lines the reader could not use become cards badged `บรรทัดที่ต้องให้คนตรวจ` with the original text and a reason; without a candidate gate they can only be dismissed. A dismissed line does not return when the same line is sent again.
- `line-skipped` lists the lines of the latest report that made no proposal, with the reason, in `#skippedLines` (collapsed `<details>`).
- `line-sample` loads the [sample report from 9 Nov 69](<../../../../data/source/รายงานประจำวัน-LINE-2569-11-09.txt>) with `#btnResetLineSample`.
- `line-no-telegram` opens a fault without a telegram when the gate is certain and the text clearly says broken (auto-import on). "แก้ไขแล้ว" with no open fault becomes a `gate_event` row, listed on the gate page in `#gateEvents`.
- `prop-confirm` confirms one proposal (`.btn-prop-confirm`), or a batch (`#btnPropConfirmBatch`, `#btnPropConfirmAllMatched`).
- `prop-dismiss` dismisses one proposal (`.btn-prop-dismiss`).
- `prop-edit` edits a proposal before confirming (`.btn-prop-edit`, then `#propEdit<id>`).
- `prop-match` shows typed กม. next to registry กม., distance, match method, and why a person must check (`.prop-match`). `#propGate<id>` picks or changes the gate; `#propRemember<id>` is the term to remember.
- `gate-alias` lists remembered terms in `#gateAliases` (who confirmed, when). The owning khaeng edits (`.btn-alias-edit`, `#btnAliasSave`) and deletes (`.btn-alias-delete`); `hq` only views.
- `auto-apply` shows and toggles the per-khaeng automatic recording in `#autoApplyCard` with `#btnAutoApply` (recorder name required; `hq` only views).
- `prop-repair` cards (`repair_item`) open, close, or update a ข้อรอซ่อม. `#propPlace<id>` picks the gate or station, `#propItem<id>` the open item (or `fault`, the gate's open เหตุขัดข้อง, when closing), `#propItemText<id>` the text. With no open item to close, only dismiss is offered. The paste box reads daily reports only, so repair messages must come through the LINE event handler or `/proto`.
- `daily-confirm` confirms no new reports today with `#btnConfirmNoNew`. `initial-confirm` confirms the first batch with `#btnInitialConfirm`.

## How to get to it (user POV)

- Nav button `2. หน้าแขวง (<khaeng>)`. Switch khaeng with `#selActiveKhaeng` when the account may view others.

## Driving it with the browser pane + verify_gate.py

Preconditions:

- Signed in as `khonkaen`. Save the proposal counts first: `verify_gate.py db "SELECT status, COUNT(*) n FROM proposal GROUP BY status" --save prop-before`.

- **Load sample.** Click `#btnResetLineSample`, then `#btnParseLine`. Proposal cards `#propCard<id>` appear, each with an accessible name `ข้อเสนอ #<id> กม.<กม.>`.
- **Confirm one.** In a card, click its `ยืนยัน...` button (`.btn-prop-confirm`). The card leaves the pending queue. Prove it with `verify_gate.py db "SELECT id, status, reviewed_by, account_username FROM proposal WHERE id=<id>" --save prop-confirmed` (status `confirmed`), plus the fault or progress row the proposal made.
- **Dismiss one.** Click `ปัดตก...` (`.btn-prop-dismiss`) on another card. Its status becomes `dismissed`.
- **Proof.** Save after-counts with `--save prop-after`, and take a screenshot of the queue.

## Gotchas

- The repository sample was loaded and parsed in a disposable run; one proposal was confirmed and another dismissed, with both statuses verified in the database. Daily confirmation, batch actions, and proposal editing remain untested.
- The LINE webhook (`POST /webhook/line`) and the n8n image endpoints (`/api/internal/line-images*`) are out of scope here. The verification server runs with empty secrets, so they refuse every call. Verifying them needs a separate plan under `docs/adr/0001-n8n-agent-access-rules.md`.
- Never paste real LINE text from `C:\gate-data` or n8n tables into a run. Use the repo sample (`data/source/รายงานประจำวัน-LINE-2569-11-09.txt`) or text you write.

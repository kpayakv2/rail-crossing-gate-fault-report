# n8n เขียนชีตแอปแขวงได้ในขอบเขตกติกา n8n หรือไม่

ผลค้นคว้าสำหรับ issue #43 (ส่วนหนึ่งของแผนที่ #38) ค้นเมื่อ 19 ธ.ค. 2569 จากเอกสารทางการของ Google และ n8n, ซอร์สโค้ด n8n บน GitHub, นิยาม node ที่ดึงผ่าน n8n MCP และเอกสารในรีโปนี้ · ใช้ n8n MCP แบบระดับ 1 อย่างเดียว (`search_workflows` กรอง `Gate` + แท็ก `gate`, `get_workflow_details` ของ `LINE Gate Relay + Backup`, `list_credentials` แบบ metadata, `search_nodes`, `get_node_types`, `get_workflow_best_practices`) ไม่ได้สร้าง แก้ รัน หรือทดสอบอะไร และไม่ได้เปิดชีตแอปแขวง

เครื่องหมาย: **[ยืนยันแล้ว]** = มีเอกสาร ซอร์สโค้ด หรือผล MCP รองรับตรงๆ · **[อนุมาน]** = สรุปจากหลายแหล่ง แต่ไม่มีประโยคยืนยันตรงๆ · **[ยังไม่ยืนยัน]** = ต้องทดลองกับชีตทดสอบ หรือต้องถามเจ้าของแอป

## สรุปสั้น

- **เขียนได้ทางเทคนิค** ด้วย node `Google Sheets` (`n8n-nodes-base.googleSheets` v4.7): `sheet → read` (Get row(s)) อ่านแถวด้วยตัวกรอง `PointID` / `StationID` และ `sheet → update` (Update row) เขียนเฉพาะช่องที่แมปไว้ทีละเซลล์ ไม่ทับทั้งแถว · ถ้าอยากคุมเลขแถวและเขียนทุกช่องในคำขอเดียว ใช้ `HTTP Request` ยิง `values:batchUpdate` ด้วย Credential ชุดเดียวกัน
- **Credential:** บน n8n มี Google Sheets อยู่ชุดเดียวคือ `Google Sheets account` (`ZeNrxv36KsrMyAmj`, `googleSheetsOAuth2Api`) อยู่**กลุ่ม 2 ใช้ร่วม** ของ ADR-0001 ไม่มีชุดที่มีคำว่า `Gate` สำหรับชีต และไม่มี service account (`googleApi`) · แนะนำให้**กานสร้างชุดใหม่** เช่น `Google Sheets (Gate Writer)` ให้เข้าได้เฉพาะชีตทดสอบและชีตแอปแขวง (เอเจนต์สร้าง Credential ไม่ได้ ระดับ 3)
- **กันชนกันด้วย `_ConflictVersion` ได้แค่บางส่วน:** Sheets API **ไม่มีการเขียนแบบมีเงื่อนไข** (ไม่มี etag / If-Match) และ n8n ใช้ `LockService` ของแอปไม่ได้ จึงเหลือช่องว่างระหว่าง "ตรวจรุ่น" กับ "เขียน" ที่การบันทึกของคนอาจถูกเขียนทับเงียบๆ · ปิดช่องนี้ได้จริงทางเดียวคือให้การเขียนวิ่งผ่านโค้ดของแอปเองภายใต้ล็อกของแอป (ประตูรับ `doPost` ในโปรเจกต์ B)
- **โควตา Sheets API ไม่ใช่ปัญหา:** 60 คำขอ/นาที/ผู้ใช้ และ 300 คำขอ/นาที/โปรเจกต์ ทั้งอ่านและเขียน ไม่มีเพดานรายวัน ไม่เสียเงิน · ข้อรอซ่อมหลักสิบต่อวัน ครั้งละ 4–5 คำขอ ใช้โควตาไม่ถึง 1%
- **ADR-0001 ควรแก้ และควรเขียน ADR ใหม่:** ADR-0001 ไม่ได้ห้าม แต่ก็ไม่ได้คุมว่า workflow `Gate` เขียนชีตไหนได้ (Credential กลุ่ม 2 เขียนได้ทุกชีตของบัญชีนั้น) และการเขียนชีตแอปแขวงตรงขัดกับนิยาม "ตะกร้าส่งแอปแขวง" ใน `CONTEXT.md` ที่ว่า "ผ่านกฎของแอปเอง ไม่ใช่เขียนทับข้อมูลดิบ"

---

## 1. Node ที่อ่านแถวและแก้เฉพาะช่อง

### 1.1 `Google Sheets` → Get row(s) (`resource: sheet`, `operation: read`)

- **[ยืนยันแล้ว]** node มี operation `read` "Retrieve one or more rows from a sheet" และ `update` "Update an existing row in a sheet" (ผล `search_nodes` ผ่าน n8n MCP, node v4.7)
- **[ยืนยันแล้ว]** ตัวกรอง `filtersUI.values[] = { lookupColumn, lookupValue }` และ `options.returnAllMatches` ค่าเริ่มต้นคืนแถวแรกที่ตรง (`get_node_types` ของ `googleSheets` v4.7) เอกสาร n8n: "If your filter matches multiple rows, n8n returns the first result." — https://docs.n8n.io/integrations/builtin/app-nodes/n8n-nodes-base.googlesheets/sheet-operations/
- **[ยืนยันแล้ว]** `outputFormatting` ตั้งได้เป็น `UNFORMATTED_VALUE` / `FORMATTED_VALUE` / `FORMULA` ค่าเริ่มต้น `UNFORMATTED_VALUE` (`get_node_types`) · ช่อง `RepairItems` เป็นข้อความ JSON จึงอ่านแบบ unformatted ได้ตรง
- **[ยังไม่ยืนยัน]** ผลการอ่านมีเลขแถว (`row_number`) ติดมาด้วย ต้องลองกับชีตทดสอบ ถ้าจะใช้เลขแถวเขียนตรงด้วย `HTTP Request`

### 1.2 `Google Sheets` → Update row (`resource: sheet`, `operation: update`)

- **[ยืนยันแล้ว]** ต้องตั้ง `columns.matchingColumns` (หัวคอลัมน์ที่ระบุแถวได้ไม่ซ้ำ) ไม่งั้นพังตอนรัน (`get_node_types`: "`matchingColumns` is REQUIRED for this operation") · ใช้ `PointID` สำหรับแผ่น `BarrierPoints` และ `StationID` สำหรับแผ่น `Stations`
- **[ยืนยันแล้ว]** เขียน**ทีละเซลล์เฉพาะช่องที่ส่งมา** ไม่ทับทั้งแถว: `prepareDataForUpdateOrUpsert` สร้างรายการ `range: ${name}!${columnToUpdate}${updateRowIndex}`, `values: [[updateValue]]` แล้วส่งผ่าน `values:batchUpdate` — https://github.com/n8n-io/n8n/blob/master/packages/nodes-base/nodes/Google/Sheet/v2/helpers/GoogleSheet.ts
- **[ยืนยันแล้ว]** ก่อนเขียน node **อ่านเอง** แถวหัวคอลัมน์และคอลัมน์กุญแจทั้งคอลัมน์ (`values.get`) แล้วหาแถว**แรก**ที่ตรง (`getKeyIndex` หยุดที่ตัวแรก) — ไฟล์เดียวกัน · ถ้ากุญแจซ้ำ จะแก้แค่แถวแรก
- **[ยืนยันแล้ว]** ไม่มีกลไกกันชนกันในโค้ดนี้ (ไม่มี etag, If-Match, revision หรือ lock) — ไฟล์เดียวกัน
- **[ยืนยันแล้ว]** `options.cellFormat` ค่าเริ่มต้น `USER_ENTERED` (`get_node_types`) **[อนุมาน]** ควรตั้ง `RAW` สำหรับช่อง `RepairItems` และข้อความ เพื่อไม่ให้ Sheets แปลงค่าที่หน้าตาเหมือนวันที่หรือตัวเลขเอง
- เอกสาร n8n: "This operation only updates existing rows." — https://docs.n8n.io/integrations/builtin/app-nodes/n8n-nodes-base.googlesheets/sheet-operations/ · **ห้ามใช้ `appendOrUpdate`** กับชีตแอปแขวง เพราะถ้ากุญแจไม่ตรงมันจะเพิ่มแถวใหม่เข้าทะเบียนจุดของแอป

### 1.3 ทางเลือก: `HTTP Request` ยิง Sheets API ตรงด้วย Credential เดิม

- **[ยืนยันแล้ว]** HTTP Request เลือก Authentication แบบ "Predefined Credential Type" แล้วใช้ Credential ของ node อื่นได้ — https://docs.n8n.io/integrations/custom-operations/
- **[อนุมาน]** ใช้ยิง `POST /v4/spreadsheets/{id}/values:batchUpdate` ครั้งเดียว ใส่ทุกช่อง (`RepairItems`, `NeedsRepair`, `RepairNote`, `RepairDate`, `RepairHistoryText`, `_ConflictVersion`) ตามเลขแถวที่อ่านมา ลดจำนวนคำขอและช่องว่างเวลาเทียบกับ Update row ที่อ่านคอลัมน์กุญแจเองอีกรอบ · `values:batchUpdate` ทั้งคำขอเป็นการเรียกครั้งเดียว — https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/batchUpdate
- ข้อเสีย: ต้องรู้ตัวอักษรคอลัมน์ของแต่ละหัว (อ่านแถวหัวก่อน) และถ้าแถวเลื่อน (มีคนแทรก/ลบแถวระหว่างอ่านกับเขียน) จะเขียนผิดแถว ต้องตรวจกุญแจซ้ำตอนอ่านกลับ (ข้อ 3.2 ขั้น 5)

### 1.4 workflow `Gate` ที่มีอยู่

- **[ยืนยันแล้ว]** workflow ในเขต 5 ตัว (`LINE Gate Relay + Backup`, `LINE Gate Replay Failed`, `Gate Process and Forward Image`, `Gate OCR Read Image`, `LINE Gate OCR Prototype`) และ JSON สำรอง 4 ไฟล์ใน `n8n/workflows/` **ไม่มีตัวไหนใช้ node Google Sheets** (ใช้ Data Table, HTTP Request, Gemini, Code)
- **[ยืนยันแล้ว]** `LINE Gate Relay + Backup` มีร่างที่ยังไม่เผยแพร่ (`versionId` `a0d66f90-0080-4c26-a7fd-2cbe43950d2a`) ต่างจากรุ่นที่ใช้งานจริง (`activeVersionId` `ebbc1f33-346f-4872-aa3f-4f7d04974c0f`) ใครจะแก้ workflow นี้ต่อต้องดูร่างนี้ก่อน
- **[ยืนยันแล้ว]** webhook ของ relay ไม่ตรวจ `X-Line-Signature` เอง (ส่งต่อให้ `server.py` ตรวจ) ถ้าย้ายตัวอ่านแพทเทิร์นและตัวเขียนชีตมาอยู่ใน n8n ทั้งหมด ต้องตรวจลายเซ็นใน n8n ก่อนเขียนชีต ตามกฎ Webhook ข้อ 1 ของ ADR-0001 ข้อ 8

## 2. Credential

ผล `list_credentials` (metadata เท่านั้น ไม่มีค่าลับ):

| ชื่อ | ID | ชนิด | กลุ่มตาม ADR-0001 ข้อ 6 |
| --- | --- | --- | --- |
| `Google Sheets account` | `ZeNrxv36KsrMyAmj` | `googleSheetsOAuth2Api` | 2 ใช้ร่วม (ต้องระบุในแผนให้กานยืนยันก่อนผูก) |
| `Gate Server Internal (Bearer)` | `7sgBnTXMG1vs3cvF` | `httpBearerAuth` | 1 |
| `Gmail (Gate Alert)` | `Ehulk5zQJ0XSt1wI` | `gmailOAuth2` | 1 |
| `LINE OA Gate (Bearer)` | `zfTlPVU3oewMykF6` | `httpBearerAuth` | 1 |
| (ชนิด `googleApi` / service account) | — | — | **ไม่มี** |

- **[ยืนยันแล้ว]** node Google Sheets รับ Credential 2 แบบ: `googleSheetsOAuth2Api` และ `googleApi` (service account) (`get_node_types`)
- **[ยืนยันแล้ว]** `googleSheetsOAuth2Api` ขอสิทธิ์ `https://www.googleapis.com/auth/spreadsheets` ซึ่งครอบคลุม**ทุกชีต**ที่บัญชี Google นั้นแก้ได้ (+ `drive.file`, `drive.metadata`) — https://github.com/n8n-io/n8n/blob/master/packages/nodes-base/credentials/GoogleSheetsOAuth2Api.credentials.ts
- **[ยังไม่ยืนยัน]** `Google Sheets account` ผูกกับบัญชี Google ใด และบัญชีนั้นเป็นผู้แก้ไข (Editor) ของชีตแอปแขวงอยุธยาหรือไม่ metadata ไม่บอก ต้องถามกาน
- **[ยังไม่ยืนยัน]** Credential นี้มี workflow นอกเขตใช้อยู่ด้วยหรือไม่ (ตรวจไม่ได้เพราะห้ามดู workflow นอกเขต) ถ้ามี โควตาต่อผู้ใช้ (ข้อ 4) จะใช้ร่วมกัน

**ข้อเสนอ (ให้กานตัดสินใจ เอเจนต์สร้างเองไม่ได้):**

1. **service account ใหม่** ชื่อเช่น `Google Sheets (Gate Writer)` (ชนิด `googleApi`) แล้วแชร์ให้เป็น Editor **เฉพาะ**ชีตทดสอบและชีตแอปแขวง → ขอบเขตเสียหายแคบสุด เจ้าของแอปเห็นในรายชื่อผู้แชร์ว่าใครเขียน และถอนสิทธิ์ได้เอง
   - **[ยืนยันแล้ว]** service account เข้าไฟล์ได้เฉพาะที่แชร์ให้อีเมลของมัน และต้องเปิด Sheets API + Drive API ในโปรเจกต์ Google Cloud — https://docs.n8n.io/integrations/builtin/credentials/google/service-account/
   - **[ยังไม่ยืนยัน]** เอกสาร n8n หน้าเดียวกันเตือนว่า service account ที่สร้างหลัง 15 เม.ย. 2025 เข้า My Drive ไม่ได้ เข้าได้เฉพาะ shared drive แต่หาประกาศของ Google ที่ยืนยันวันที่นี้ไม่เจอ เอกสาร Google ที่เจอพูดแค่ว่า service account ไม่มีพื้นที่เก็บไฟล์ใน My Drive ของตัวเอง ถ้าชีตแอปแขวงอยู่ใน My Drive ของเจ้าของแอป **ต้องลองแชร์ชีตทดสอบให้ service account แล้วเขียนดูก่อน**
2. **OAuth ชุดใหม่ของบัญชีกลางที่เจ้าของแอปแชร์ชีตให้** (ไม่ใช่บัญชีส่วนตัวของกาน) ชื่อเช่น `Google Sheets OAuth (Gate Writer)` ถ้าข้อ 1 เข้า My Drive ไม่ได้ · ข้อเสีย: สิทธิ์ `spreadsheets` ยังครอบทุกชีตของบัญชีนั้น
3. ใช้ `Google Sheets account` เดิม (กลุ่ม 2) → ทำได้ตาม ADR-0001 ถ้ากานยืนยันในแผน แต่**ไม่แนะนำ** สำหรับชีตจริง เพราะการเขียนจะออกในนามบัญชีนั้น และ workflow `Gate` ใดก็เขียนชีตอื่นของบัญชีนั้นได้

## 3. อ่าน–ตรวจ–เขียนด้วย `_ConflictVersion` และชนกันที่ยังเหลือ

### 3.1 สิ่งที่ไม่มีให้ใช้

- **[ยืนยันแล้ว]** `spreadsheets.values.batchUpdate` มีแค่ `valueInputOption`, `data[]`, `includeValuesInResponse`, `responseValueRenderOption`, `responseDateTimeRenderOption` ไม่มี precondition, etag, revision หรือ If-Match — https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/batchUpdate · Sheets API จึง**ทำ compare-and-set ในคำขอเดียวไม่ได้**
- **[ยืนยันแล้ว]** `LockService` "Prevents concurrent access to sections of code" กันได้เฉพาะโค้ดสคริปต์ที่เรียกล็อกเดียวกัน — https://developers.google.com/apps-script/reference/lock/lock-service · **[อนุมาน]** คำขอ Sheets API จาก n8n ไม่ได้วิ่งในสคริปต์ของแอป จึงไม่รอล็อกของแอป และแอปก็ไม่รู้ว่า n8n กำลังเขียน
- **[ยืนยันแล้ว]** ในรีโปนี้ไม่มีโค้ดหรือเอกสารที่อธิบาย `_ConflictVersion` (ค้นทั้งรีโปไม่เจอ) สำเนาโค้ดโปรเจกต์ B อยู่นอกรีโป · **[ยังไม่ยืนยัน]** ต้องถามเจ้าของแอป (#44): ค่าเป็นตัวนับหรือเวลา, แอปตรวจค่านี้ตอนบันทึกภายใต้ `LockService` หรือไม่, และหน้า `InfraMobile` ทำอย่างไรเมื่อรุ่นไม่ตรง (โหลดใหม่ / แจ้งคน)

### 3.2 ลำดับที่ทำได้ใน n8n (สมมุติว่าแอปตรวจ `_ConflictVersion` ตอนบันทึก)

1. **อ่าน:** Get row(s) กรอง `PointID` (หรือ `StationID`) ได้ `RepairItems`, ช่องสรุป, `_ConflictVersion = v0` (และเลขแถว)
2. **คำนวณ:** Code node แตก `RepairItems` เพิ่ม/ปิดข้อ แล้วคำนวณ `NeedsRepair`, `RepairNote`, `RepairDate`, `RepairHistoryText` ตามกติกาเดียวกับแอป (กฎ `repairNormalize_`, ข้อค้าง ≤20, ข้อเสร็จ 12 เดือน/≤60, `text` ≤300 ตัวอักษร, ข้อปิดแล้วล็อก — `docs/plan.md` 16–18 ธ.ค., `docs/merge-scope/data-flow-appscript.md` ส่วน 4 ข้อควรระวัง) ตั้ง `v1` ตามวิธีเลื่อนรุ่นของแอป
3. **อ่านซ้ำตรวจรุ่น:** อ่านแถวเดิมอีกครั้ง ถ้า `_ConflictVersion ≠ v0` หรือกุญแจไม่ตรงแถวเดิม → ทิ้งผลแล้วกลับไปข้อ 1 (จำกัดจำนวนรอบ เช่น 3 รอบ แล้วส่งให้คนตรวจ)
4. **เขียน:** Update row (match `PointID`) หรือ `values:batchUpdate` ครั้งเดียว ทุกช่องรวม `_ConflictVersion = v1` ด้วย `RAW`
5. **อ่านกลับยืนยัน:** อ่านแถวอีกครั้ง ถ้า `_ConflictVersion = v1` และข้อที่เราเพิ่ม/ปิดอยู่ใน `RepairItems` → สำเร็จ ถ้าไม่ → ถือว่าชน บันทึกสถานะ "ชน" และแจ้งคน (Gmail Gate Alert) ไม่เขียนซ้ำอัตโนมัติแบบไม่มีที่สิ้นสุด
6. **เก็บสำเนาก่อนเขียน:** เก็บค่า `RepairItems` และ `_ConflictVersion` เดิมลง Data Table `line_gate_*` (เช่น `line_gate_sheet_writes`) เพื่อย้อนด้วยมือได้ เพราะลบแถวในชีตไม่ได้และไม่ควรลบ

**คิวเขียนทีละรายการ:** **[อนุมาน]** n8n ไม่มีล็อกข้ามการรัน ถ้า LINE สองข้อความของจุดเดียวกันมาติดกัน สอง execution จะชนกันเอง ให้เข้าคิวใน Data Table `line_gate_*` แล้วให้ workflow ตัวเดียว (Schedule ทุก 1 นาที) หยิบทีละรายการตามลำดับ

**คำขอต่อหนึ่งข้อรอซ่อม:** อ่าน 3 ครั้ง (ข้อ 1, 3, 5) + เขียน 1 ครั้ง ถ้าใช้ Update row ของ n8n จะมีอ่านหัวคอลัมน์และคอลัมน์กุญแจเพิ่มอีก 1–2 ครั้ง (ข้อ 1.2) รวมราว 4–6 คำขอ

### 3.3 ชนกันที่ยังเหลือ

| กรณี | เกิดอะไร | ตรวจเจอไหม |
| --- | --- | --- |
| A. คนในแอปบันทึกจุดเดียวกัน **หลัง**ที่เราเขียน | ถ้าแอปตรวจ `_ConflictVersion` ภายใต้ล็อก การบันทึกของคนถูกปฏิเสธเพราะรุ่นเลื่อนแล้ว คนต้องโหลดใหม่ → **ข้อมูลไม่หาย** | แอปเป็นคนจับ (ต้องยืนยันกับเจ้าของแอปว่าตรวจจริง) |
| B. แอปอ่าน–บันทึกภายใต้ล็อก **คร่อม**ช่วงเราเขียน (แอปอ่าน v0 → เราเขียน v1 → แอปเขียนทับ) | ข้อของเราหาย | **เจอ** ที่ข้อ 5 อ่านกลับ แล้วลองใหม่หรือแจ้งคน |
| C. แอปบันทึกในช่วงระหว่างข้อ 3 กับข้อ 4 ของเรา (เราตรวจได้ v0 → แอปเขียน v0+1 → เราเขียนทับด้วย v1) | **การบันทึกของคนหายเงียบ** | **ไม่เจอ** อ่านกลับแล้วเห็นรุ่นของเราเอง (ยกเว้นแอปเลื่อนรุ่นเป็นค่าที่ไม่ซ้ำ เช่น เวลา แล้วเราเทียบได้ แต่ก็สายไปแล้ว ข้อมูลถูกทับ) |
| D. มีคนแทรก/ลบ/เรียงแถวใหม่ระหว่างอ่านกับเขียน (เขียนด้วยเลขแถว) | เขียนผิดแถว | เจอที่ข้อ 5 ถ้าตรวจกุญแจ แต่แถวอื่นเสียไปแล้ว · ใช้ Update row แบบ match กุญแจลดความเสี่ยงนี้ |

- **[อนุมาน]** ช่องว่างของกรณี C คือเวลาระหว่างคำขออ่านกับคำขอเขียนหนึ่งคู่ (ราววินาที) กับงานหลักสิบรายการต่อวันและคนแก้จุดเดียวกันพร้อมกันไม่บ่อย โอกาสต่ำแต่ไม่เป็นศูนย์ และเมื่อเกิด **ไม่มีใครรู้**
- **ทางปิดกรณี B–D ได้จริง:** ให้เจ้าของแอปเพิ่มประตูรับในโปรเจกต์ B (`doPost` หรือฟังก์ชันที่ n8n เรียกผ่าน HTTP Request) ที่รับข้อรอซ่อมแล้วบันทึกด้วย `saveBarrierPointUnlocked_` ภายใต้ `LockService` เดียวกับแอป (ตั้ง `REPAIR_URG_MOBILE_ = true` ตาม `docs/merge-scope/data-flow-appscript.md` ข้อควรระวัง 1) แอปจะคำนวณช่องสรุปและเลื่อน `_ConflictVersion` เอง เราไม่ต้องลอกกติกาของแอป · ตรงกับข้อควรระวังที่บันทึกไว้แล้วใน `docs/plan.md` (18 ธ.ค.) และควรเป็นหัวข้อหนึ่งในการขออนุญาตเจ้าของแอป (#44)

## 4. โควตา Google Sheets API

- **[ยืนยันแล้ว]** อ่าน: 300 คำขอ/นาที/โปรเจกต์ และ 60 คำขอ/นาที/ผู้ใช้/โปรเจกต์ · เขียน: เท่ากัน · "no limit to the number of requests you can make per day" ถ้าไม่เกินรายนาที — https://developers.google.com/workspace/sheets/api/limits
- **[ยืนยันแล้ว]** เกินโควตาได้ `429: Too many requests` ให้ถอยแบบ exponential backoff (สุ่มเพิ่มไม่เกิน 1 วินาที เพดาน 32–64 วินาที) · คำขอที่ประมวลผลเกิน 180 วินาทีหมดเวลา · แนะนำ payload ไม่เกิน 2 MB · ใช้ Sheets API ไม่มีค่าใช้จ่าย — หน้าเดียวกัน
- **[อนุมาน]** งานหลักสิบรายการต่อวัน × 4–6 คำขอ = ไม่กี่ร้อยคำขอต่อวัน กระจายทั้งวัน ห่างจากเพดาน 60/นาทีมาก ถ้าเปิดทุกแขวงที่มีแอปแขวงก็ยังไม่ถึง · ความเสี่ยงจริงคือ Credential ที่ใช้ร่วมกับ workflow อื่น (ข้อ 2) และช่วงที่ replay ย้อนหลังหลายสิบรายการพร้อมกัน → ตั้ง `retryOnFail` + `waitBetweenTries` บน node และให้คิวหยิบทีละรายการ
- **[อนุมาน]** โควตาต่อผู้ใช้นับตามบัญชีของ Credential (OAuth = บัญชี Google ที่ผูก, service account = ตัว service account) ใน Google Cloud project ของ OAuth client ที่ n8n ใช้
- ขนาดช่อง: **[ยืนยันแล้ว]** ไฟล์ Sheets มีได้ถึง 20 ล้านเซลล์ และตอนแปลงจาก Excel "any cell with more than 50,000 characters will be removed" — https://support.google.com/drive/answer/37603 · **[อนุมาน]** ช่อง `RepairItems` (ข้อค้าง ≤20 + ข้อเสร็จ ≤60, `text` ≤300 ตัวอักษร, `tg1`/`tg2`, `pics` ≤6×600 ตัวอักษร) เข้าใกล้ 50,000 ตัวอักษรได้ถ้ามีรูปครบ ตัวเขียนควรตรวจความยาวก่อนเขียน

## 5. ต้องแก้ ADR-0001 หรือไม่

**ADR-0001 ไม่ได้ห้าม แต่ไม่ครอบเรื่องนี้ ควรแก้ และควรเขียน ADR ใหม่**

- ทำได้ตามกติกาเดิม: สร้าง workflow ชื่อมี `Gate` + แท็ก `gate` (ระดับ 2 ขอกานก่อน), ผูก `Google Sheets account` กลุ่ม 2 (ระบุในแผน), ใช้ Data Table `line_gate_*` เป็นคิวและสำเนา (ข้อ 2, 5, 6 ของ ADR-0001)
- **ช่องโหว่ของ ADR-0001:** allowlist คุมแค่ของ**บน n8n** (workflow, Data Table, Credential) ไม่คุม**ปลายทางนอก n8n** · Credential กลุ่ม 2 มีสิทธิ์ `spreadsheets` ทุกชีตของบัญชี · `test_workflow` / `execute_workflow` เป็นระดับ 2 ที่ถ้ากานยืนยันจะ**เขียนชีตจริง**ได้ทันที · ระดับ 3 ห้ามลบแถวใน Data Table แต่ไม่พูดถึงการลบหรือเขียนทับแถวในชีตของคนอื่น · ข้อตกลงในแผนที่ #38 "ห้ามเขียนชีตจริงของโปรเจกต์ A/B/C จนกว่าเจ้าของแอปอนุญาต" ยังไม่อยู่ใน ADR
- **ขัดกับ `CONTEXT.md`:** นิยาม "ตะกร้าส่งแอปแขวง" บอกว่านำรายการลงชีตเดิม "เหมือนคนกรอกในแอป (ผ่านกฎของแอปเอง ไม่ใช่เขียนทับข้อมูลดิบ)" การให้ตัวเขียนของเราเขียน `RepairItems` และช่องสรุปตรงคือเขียนข้อมูลดิบ _ขัดกับ `CONTEXT.md` แต่ควรเปิดคุยใหม่ เพราะแผนที่ #38 ตัดสินแล้วว่าเราเป็นฝ่ายเขียน_ ถ้าเลือกทางประตูรับของแอป (ข้อ 3.3) จะไม่ขัด

**ข้อเสนอแก้ (ให้กานตัดสิน ไม่ได้แก้ไฟล์ในงานนี้):**

1. ADR-0001 ข้อ 2 เพิ่มแถว **"ปลายทางนอก n8n"**: ชีตทดสอบ (เขียนได้หลังกานยืนยันแผน) · ชีตจริงของแอปแขวง (เขียนได้หลังมีข้อตกลงเป็นลายลักษณ์อักษรจากเจ้าของแอปตาม #44 และระบุแผ่น/ช่องที่เขียนได้) · ห้ามปลายทางอื่น
2. ADR-0001 ข้อ 5: การเปลี่ยน `documentId` จากชีตทดสอบเป็นชีตจริง และการรัน/ทดสอบที่ชี้ชีตจริง เป็นระดับ 2 ที่ต้องอ้างข้อตกลงกับเจ้าของแอปทุกครั้ง · `test_workflow` ใช้ชีตทดสอบเท่านั้น · ลบแถวหรือล้างช่องในชีตแอปแขวง = ระดับ 3
3. ADR-0001 ข้อ 6: ย้าย Credential เขียนชีตแอปแขวงไปกลุ่ม 1 เป็นชุดเฉพาะ (ข้อ 2 ข้างบน) ที่กานสร้าง และห้ามใช้ `Google Sheets account` กลุ่ม 2 เขียนชีตแอปแขวง
4. **ADR ใหม่ (0003)** บันทึกการตัดสินใจ "ตัวเขียนของเราเขียนชีตแอปแขวงตรง" หรือ "เขียนผ่านประตูรับของแอป" พร้อมเหตุผลเรื่องชนกัน (ข้อ 3.3) เพราะย้อนกลับยากและขัดกับนิยามเดิม แล้วแก้ `CONTEXT.md` ให้ตรง

## ยังเปิดอยู่ (ส่งต่อ #44 / #45)

- `_ConflictVersion` ทำงานอย่างไรในโปรเจกต์ B (ข้อ 3.1)
- เจ้าของแอปยอมเพิ่มประตูรับใน B หรือยอมให้เขียนช่องตรง และให้บัญชีไหนเขียน (#44)
- บัญชี Google ของ `Google Sheets account` และสิทธิ์บนชีตแอปแขวง (ข้อ 2)
- service account เข้าชีตใน My Drive ได้หรือไม่ ต้องลองกับชีตทดสอบ (ข้อ 2)
- ตัวเขียนอยู่ใน n8n หรือ `server.py` (#45) ถ้าอยู่ใน `server.py` ข้อ 1 ใช้ไม่ได้ตรงๆ แต่ข้อ 3–4 ยังใช้ได้ทั้งหมด

## แหล่งอ้างอิง

- Google Sheets API usage limits — https://developers.google.com/workspace/sheets/api/limits
- `spreadsheets.values.batchUpdate` — https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/batchUpdate
- Apps Script `LockService` — https://developers.google.com/apps-script/reference/lock/lock-service
- Google Drive: files you can store (ขีดจำกัด Sheets) — https://support.google.com/drive/answer/37603
- n8n Google Sheets sheet operations — https://docs.n8n.io/integrations/builtin/app-nodes/n8n-nodes-base.googlesheets/sheet-operations/
- n8n custom API operations (HTTP Request + predefined credential) — https://docs.n8n.io/integrations/custom-operations/
- n8n Google service account credential — https://docs.n8n.io/integrations/builtin/credentials/google/service-account/
- ซอร์ส n8n `GoogleSheet.ts` — https://github.com/n8n-io/n8n/blob/master/packages/nodes-base/nodes/Google/Sheet/v2/helpers/GoogleSheet.ts
- ซอร์ส n8n `GoogleSheetsOAuth2Api.credentials.ts` — https://github.com/n8n-io/n8n/blob/master/packages/nodes-base/credentials/GoogleSheetsOAuth2Api.credentials.ts
- n8n MCP (19 ธ.ค. 2569): `search_nodes(["google sheets"])`, `get_node_types(googleSheets v4.7 read/update/appendOrUpdate)`, `list_credentials`, `search_workflows(query "Gate", tags ["gate"])`, `get_workflow_details(JJrKCWOUipnwcFFj)`, `get_workflow_best_practices("data_persistence")`
- ในรีโป: `docs/adr/0001-n8n-agent-access-rules.md`, `CONTEXT.md` (แอปแขวง, ข้อรอซ่อม, จุด, ตะกร้าส่งแอปแขวง), `docs/plan.md` (16–18 ธ.ค.), `docs/merge-scope/data-flow-appscript.md` (ส่วน 4 ข้อควรระวัง), `docs/handoff-line-n8n.md`, `n8n/workflows/*.json`

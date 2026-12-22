/**
 * ตัวรับ "ตะกร้าส่งแอปแขวง" สำหรับ Google Sheet ทดสอบ (โปรโตไทป์ 18 ธ.ค.)
 * วิธีวาง: เปิด Google Sheet ทดสอบ -> ส่วนขยาย (Extensions) -> Apps Script
 * วางโค้ดนี้ -> ตั้ง WEBHOOK_SECRET ให้ตรงกับ PROTO_GSHEET_WEBHOOK_SECRET ใน .env (หรือเว้นว่างถ้าทดสอบ)
 * แล้วกด Deploy -> New deployment -> Web app (Execute as: Me, Who has access: Anyone)
 * นำ Web app URL ไปใส่ใน PROTO_GSHEET_WEBHOOK_URL ของ C:\gate-data\secrets\.env
 */
const TAB_NAME = 'ตะกร้าส่งแอปแขวง';
const WEBHOOK_SECRET = ''; // ตั้งรหัสลับตรงกับ PROTO_GSHEET_WEBHOOK_SECRET (ถ้าต้องการตรวจ)

function doPost(e) {
  try {
    const body = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    if (WEBHOOK_SECRET && body.secret !== WEBHOOK_SECRET) {
      return jsonOut({ ok: false, error: 'unauthorized' });
    }
    const headers = Array.isArray(body.headers) ? body.headers : [];
    const rows = Array.isArray(body.rows) ? body.rows : [];
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    let sheet = ss.getSheetByName(TAB_NAME);
    if (!sheet) {
      sheet = ss.insertSheet(TAB_NAME);
    }
    if (sheet.getLastRow() === 0 && headers.length > 0) {
      sheet.getRange(1, 1, 1, headers.length).setValues([headers]).setFontWeight('bold');
      sheet.setFrozenRows(1);
    } else if (headers.length > sheet.getLastColumn()) {
      // ชีตเดิมมีหัวคอลัมน์น้อยกว่าที่ส่งมา (เช่น เพิ่ม RepairText ต่อท้าย) เติมเฉพาะหัวที่ขาด ไม่แตะแถวเดิม
      const have = sheet.getLastColumn();
      sheet.getRange(1, have + 1, 1, headers.length - have).setValues([headers.slice(have)]).setFontWeight('bold');
    }

    const existingIds = new Set();
    const lastRow = sheet.getLastRow();
    if (lastRow >= 2) {
      const colA = sheet.getRange(2, 1, lastRow - 1, 1).getValues();
      colA.forEach(r => { if (r[0]) existingIds.add(String(r[0])); });
    }

    const toAppend = rows.filter(r => r && r[0] && !existingIds.has(String(r[0])));
    if (toAppend.length > 0) {
      sheet.getRange(sheet.getLastRow() + 1, 1, toAppend.length, toAppend[0].length).setValues(toAppend);
    }
    return jsonOut({ ok: true, appended: toAppend.length, skipped: rows.length - toAppend.length });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err) });
  }
}

function jsonOut(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

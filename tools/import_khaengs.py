#!/usr/bin/env python3
"""นำทะเบียนร่าง 4 แขวง (ลำชี นครสวรรค์ ลำปาง แก่งคอย) เข้าฐานข้อมูล

- ใช้สร้างฐานข้อมูลเดโมแยก (data/runtime/all-khaeng.db) หรือเพิ่มเข้าฐานเดิม (--data-dir / --db) โดยไม่ล้างข้อมูลขอนแก่น
- ใช้ค่าที่กานแก้ 5 ข้อตามมติ grill ข้อ 13–14 พร้อมบันทึก registry_history
- ตั้งสถานะเครื่องกั้น (13 เครื่อง 'ไม่มีข้อมูล', 10 เครื่องนครสวรรค์ 'ไม่ได้ใช้งาน', 17 เครื่อง 'ยกเลิกแล้ว')
- ติดป้าย 'รอแขวงยืนยัน' รายช่องในตาราง gate_pending_flag (เฉพาะช่องที่มีค่า ไม่ติดที่ช่อง 'ไม่มีข้อมูล' ยกเว้นสถานะ 13 เครื่อง)
- ใส่เหตุค้างลำปาง 4 เครื่องจาก 151.pdf เป็นข้อเสนอ pending และตั้ง khaeng_setting ของ 4 แขวงใหม่
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sqlite3
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import build_question_files as q
import gate_codes
import init_db

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

ND = "ไม่มีข้อมูล"
DB = q.ROOT / "data" / "runtime" / "all-khaeng.db"
TZ_BKK = dt.timezone(dt.timedelta(hours=7))

# ค่าที่กานแก้ก่อนขึ้นเว็บ 5 ข้อ (มติ grill ข้อ 13–14)
RESOLVED_FIXES: dict[tuple[str, str], dict[str, Any]] = {
    ("นครสวรรค์", "382+692.00"): {
        "question_code": "นว-31",
        "field": "posts",
        "old_value": "282/14-15",
        "new_value": "382/14-15",
        "reason": "แก้ตามมติข้อ 14 (นว-31): กม. 382 เสาโทรเลขเครื่องก่อนและหลังคือ 381 และ 383 เลข 282 พิมพ์ผิดจาก 382",
    },
    ("ลำปาง", "515+426.00"): {
        "question_code": "ลป-10",
        "field": "km",
        "old_value": "515+426.00",
        "new_value": "515+451.30",
        "new_km_meters": 515451.3,
        "reason": "แก้ตามมติข้อ 14 (ลป-10): ชีต 30.6.69 และหมายเหตุใน Excel ระบุว่าขยับจุดจาก 515+426.00 เป็น 515+451.30 แล้ว",
    },
    ("ลำชี", "376+573.67"): {
        "question_code": "ลช-10",
        "field": "open_date",
        "old_value": "1 พ.ย. 17",
        "new_value": "1 พ.ย. 2560",
        "clear_date_warning": True,
        "reason": "แก้ตามมติข้อ 14 (ลช-10): Excel เก็บ ค.ศ. 2017 (พ.ศ. 2560) สอดคล้องกับเครื่อง TRACK อื่นของลำชีที่เปิดใช้ พ.ศ. 2556–2560",
    },
    ("ลำชี", "265+759.50"): {
        "question_code": "ลช-07",
        "field": "open_date",
        "old_value": "22 ก.ย. 27",
        "new_value": "22 ก.ย. 2527",
        "clear_date_warning": True,
        "reason": "แก้ตามมติข้อ 14 (ลช-07): ปี 2527 กานเป็นผู้กำหนด ไม่มีไฟล์ยืนยัน",
    },
    ("ลำชี", "265+919.50"): {
        "question_code": "ลช-08",
        "field": "open_date",
        "old_value": "25 เม.ย. 27",
        "new_value": "25 เม.ย. 2527",
        "clear_date_warning": True,
        "reason": "แก้ตามมติข้อ 14 (ลช-08): ปี 2527 กานเป็นผู้กำหนด ไม่มีไฟล์ยืนยัน",
    },
}
RESOLVED_QUESTION_CODES = {v["question_code"] for v in RESOLVED_FIXES.values()}

# เครื่องที่ต้นฉบับไม่แน่ใจว่าใช้งานแล้วหรือยัง 13 เครื่อง (มติข้อ 6)
UNKNOWN_STATUS_13: set[tuple[str, str]] = {
    ("นครสวรรค์", "172+780.00"),
    ("ลำปาง", "515+426.00"),
    ("ลำปาง", "522+647.05"),
    ("ลำปาง", "554+449.73"),
    ("แก่งคอย", "152+561.30"),
    ("แก่งคอย", "127+405.20"),
    ("แก่งคอย", "135+500.00"),
    ("แก่งคอย", "138+778.00"),
    ("แก่งคอย", "156+845.00"),
    ("แก่งคอย", "214+050.55"),
    ("แก่งคอย", "260+454.38"),
    ("แก่งคอย", "113+896.00"),
    ("แก่งคอย", "118+072.27"),
}

# เหตุค้างจาก 151.pdf ณ 1 พ.ย. 2569 ของแขวงลำปาง 4 เครื่อง (มติข้อ 9)
LAMPANG_151_FAULTS = (
    "621+204.80",
    "632+196.00",
    "633+461.27",
    "634+992.00",
)

TOPIC_TO_FIELD: dict[str, str] = {
    "สถานะ": "gate_status",
    "ทดลองใช้งาน": "gate_status",
    "รอสร้างใหม่": "gate_status",
    "เครื่องใหม่": "gate_status",
    "กำลังดำเนินการ": "gate_status",
    "ปรับปรุงไม่เสร็จ": "gate_status",
    "ยกเลิก": "gate_status",
    "เครื่องที่ยกเลิก": "is_active",
    "วันเปิดใช้": "open_date",
    "วันขัดกัน": "open_date",
    "ชนิด": "gate_type",
    "ก.1 ตอนลำปาง": "gate_type",
    "ชื่อสถานี": "between_stations",
    "ตอน": "ton",
    "ยี่ห้อ": "brand",
    "ระบบ": "system_type",
    "เสาโทรเลข": "posts",
    "พิกัด": "lat",
    "ประกัน": "warranty",
    "กม.": "km",
    "วันซ่อมล่าสุด": "note",
    "วันที่ปรับปรุง": "note",
    "สาย": "note",
}


def now_iso() -> str:
    return dt.datetime.now(TZ_BKK).isoformat(timespec="seconds")


def _clean_opt_text(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return None if not s or s == ND else s


def refresh_gate_pending_confirm(conn: sqlite3.Connection, gate_id: int) -> str | None:
    """อัปเดตคอลัมน์สรุป gate.pending_confirm จากตาราง gate_pending_flag ที่ status = 'pending'"""
    rows = conn.execute(
        "SELECT question_code, topic, question_text FROM gate_pending_flag WHERE gate_id = ? AND status = 'pending' ORDER BY question_code",
        (gate_id,),
    ).fetchall()
    summary = " · ".join(f"{r[0]} {r[1]}: {r[2]}" for r in rows) if rows else None
    conn.execute("UPDATE gate SET pending_confirm = ? WHERE id = ?", (summary, gate_id))
    return summary


def import_khaeng(
    conn: sqlite3.Connection,
    code: str,
    reg: dict[str, Any],
    *,
    live_since: str | None = None,
) -> int:
    """นำเข้าหนึ่งแขวง เครื่องที่มีรหัสนี้อยู่แล้วจะข้าม ไม่เขียนทับ แม้ กม. ในฐานจะถูกแก้ไปแล้ว"""
    init_db.migrate_db(conn, now_str=init_db.SEED_TIMESTAMP)
    khaeng = reg["khaeng"]
    gate_codes.require_all_coded(conn, [khaeng])
    entries = gate_codes.require_entries(reg)
    have = {r[0] for r in conn.execute("SELECT gate_code FROM gate WHERE gate_code IS NOT NULL")}
    center_row = conn.execute("SELECT center FROM unit_ton WHERE khaeng = ?", (khaeng,)).fetchone()
    if not center_row:
        raise ValueError(f"ไม่พบข้อมูล unit_ton ของแขวง {khaeng}")
    center = center_row[0]

    added_active = 0
    # 1. นำเข้าเครื่องกั้นที่ใช้งาน (is_active = 1)
    for g, entry in zip(reg["gates"], entries):
        orig_km = g["km"]
        fix = RESOLVED_FIXES.get((khaeng, orig_km))
        km_val = fix["new_value"] if (fix and fix["field"] == "km") else orig_km
        if entry["code"] in have:
            continue

        km_meters_val = fix["new_km_meters"] if (fix and fix["field"] == "km") else g["km_meters"]
        open_date_val = fix["new_value"] if (fix and fix["field"] == "open_date") else g["open_date"]
        date_warning_val = None if (fix and fix.get("clear_date_warning")) else g["date_warning"]
        posts_raw = _clean_opt_text(g.get("posts"))
        posts_val = fix["new_value"] if (fix and fix["field"] == "posts") else posts_raw

        if (khaeng, orig_km) in UNKNOWN_STATUS_13:
            gate_status = ND
        elif g.get("system_status") == "ปิดระบบ":
            gate_status = "ไม่ได้ใช้งาน"
        else:
            gate_status = "ปกติ"

        cur = conn.execute(
            """
            INSERT INTO gate (
                seq, km, km_meters, center, division, khaeng, ton, between_stations, gate_type, system_type,
                brand, installer, double_track, open_date, date_warning, caretaker, warranty,
                gate_status, lat, lng, is_active, posts, note, updated_at, pending_confirm
            ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, NULL)
            """,
            (
                g["seq"],
                km_val,
                km_meters_val,
                center,
                khaeng,
                g["ton"],
                g["between"],
                g["type"],
                g["system"],
                g["brand"],
                g["installer"],
                g["double_track"],
                open_date_val,
                date_warning_val,
                g["owner"],
                g["warranty"],
                gate_status,
                g["lat"],
                g["lon"],
                posts_val,
                _clean_opt_text(g["note"]),
                init_db.SEED_TIMESTAMP,
            ),
        )
        gid = cur.lastrowid
        gate_codes.stamp(conn, gid, entry)
        added_active += 1

        if fix:
            exists_hist = conn.execute(
                "SELECT 1 FROM registry_history WHERE gate_id = ? AND change_kind = 'initial_fix' AND field_name = ?",
                (gid, fix["field"]),
            ).fetchone()
            if not exists_hist:
                conn.execute(
                    """
                    INSERT INTO registry_history (
                        gate_id, proposal_id, line_message_id, change_kind,
                        field_name, old_value, new_value, source_date, source_label,
                        reason, confirmed_by, confirmed_at, account_username
                    ) VALUES (?, NULL, NULL, 'initial_fix', ?, ?, ?, '2026-12-03', 'มติ grill ข้อ 13–14', ?, 'กาน', ?, 'admin')
                    """,
                    (
                        gid,
                        fix["field"],
                        fix["old_value"],
                        fix["new_value"],
                        fix["reason"],
                        init_db.SEED_TIMESTAMP,
                    ),
                )

    # 2. นำเข้าเครื่องกั้นที่ยกเลิกแล้ว (is_active = 0, gate_status = 'ยกเลิกแล้ว')
    for g, entry in zip(reg.get("retired", []), entries[len(reg["gates"]):]):
        orig_km = g["km"]
        if entry["code"] in have:
            continue
        gate_type_val = g["type"] if g.get("type") in q.TYPES else ND
        posts_val = _clean_opt_text(g.get("posts"))
        cur = conn.execute(
            """
            INSERT INTO gate (
                seq, km, km_meters, center, division, khaeng, ton, between_stations, gate_type, system_type,
                brand, installer, double_track, open_date, date_warning, caretaker, warranty,
                gate_status, lat, lng, is_active, posts, note, updated_at, pending_confirm
            ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ยกเลิกแล้ว', ?, ?, 0, ?, ?, ?, NULL)
            """,
            (
                g.get("seq"),
                orig_km,
                g["km_meters"],
                center,
                khaeng,
                g["ton"],
                g["between"],
                gate_type_val,
                g.get("system", ND),
                g.get("brand", ND),
                g.get("installer", ND),
                g.get("double_track", ND),
                g.get("open_date", ND),
                g.get("date_warning"),
                g.get("owner", ND),
                g.get("warranty", ND),
                g.get("lat"),
                g.get("lon"),
                posts_val,
                _clean_opt_text(g.get("note")),
                init_db.SEED_TIMESTAMP,
            ),
        )
        gate_codes.stamp(conn, cur.lastrowid, entry)

    # 3. สร้างป้าย "รอแขวงยืนยัน" รายช่อง (gate_pending_flag)
    cur_g = conn.execute("SELECT * FROM gate WHERE khaeng = ?", (khaeng,))
    col_names = [d[0] for d in cur_g.description]
    gate_rows = cur_g.fetchall()
    gate_by_code = {d["gate_code"]: d for d in (dict(zip(col_names, row)) for row in gate_rows)}
    # หาแถวในฐานจาก กม. ของทะเบียนต้นทาง ผ่านรหัส จึงยังเจอแม้ กม. ในฐานถูกแก้
    gate_by_km: dict[str, dict[str, Any]] = {
        g["km"]: gate_by_code[e["code"]]
        for g, e in zip([*reg["gates"], *reg.get("retired", [])], entries)
        if e["code"] in gate_by_code
    }

    touched_gate_ids: set[int] = set()
    for i, row in enumerate(q.QUESTIONS[khaeng](reg), 1):
        qcode = f"{code}-{i:02d}"
        if qcode in RESOLVED_QUESTION_CODES:
            continue
        g_orig = row.get("gate")
        if not g_orig:
            continue
        g_row = gate_by_km.get(g_orig["km"])
        if not g_row:
            continue
        field_name = TOPIC_TO_FIELD.get(row["topic"], "note")
        if field_name == "brand" and g_row.get("brand") == ND:
            # กรณีมีเบาะแสยี่ห้อในหมายเหตุ (เช่น กค-29) แต่ช่อง brand ยังว่าง
            field_name = "note"
        # มติข้อ 4: ช่องว่างแสดง "ไม่มีข้อมูล" ไม่ติดป้ายรอแขวงยืนยัน (ยกเว้นสถานะ 13 เครื่องตามมติข้อ 6 และเครื่องยกเลิกแล้ว)
        if field_name not in ("gate_status", "is_active"):
            cur_val = g_row.get(field_name)
            if cur_val is None or str(cur_val).strip() in ("", ND):
                continue
        conn.execute(
            """
            INSERT OR IGNORE INTO gate_pending_flag (
                gate_id, question_code, field_name, topic, current_note, question_text, status
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending')
            """,
            (g_row["id"], qcode, field_name, row["topic"], str(row["now"]), str(row["ask"])),
        )
        touched_gate_ids.add(g_row["id"])

    for gid in touched_gate_ids:
        refresh_gate_pending_confirm(conn, gid)

    # 4. ตั้งค่าวันขึ้นเว็บและรอการยืนยันเหตุค้างชุดแรก (มติข้อ 9 และ 12)
    effective_live = live_since if live_since is not None else now_iso()
    conn.execute(
        """
        INSERT OR IGNORE INTO khaeng_setting (khaeng, live_since, initial_confirmed_at)
        VALUES (?, ?, NULL)
        """,
        (khaeng, effective_live),
    )

    # 5. เหตุค้างลำปาง 4 เครื่องจาก 151.pdf ณ 1 พ.ย. 2569 -> สร้างเป็นข้อเสนอ pending (มติข้อ 9)
    if khaeng == "ลำปาง":
        for km_151 in LAMPANG_151_FAULTS:
            g_row = gate_by_km.get(km_151)
            if not g_row:
                continue
            exists_prop = conn.execute(
                "SELECT 1 FROM proposal WHERE source_kind = 'report_151' AND gate_id = ?",
                (g_row["id"],),
            ).fetchone()
            if exists_prop:
                continue
            payload = {
                "km": g_row["km"],
                "between": g_row["between_stations"],
                "type": g_row["gate_type"],
                "symptom": "ยังไม่ระบุ",
                "cause": "โจรกรรม/ทำลายทรัพย์สิน",
                "usability": "ใช้ไม่ได้",
                "watchkeeper_status": "ยังไม่ระบุ",
                "repair_status": "รออะไหล่",
                "report_telegram": "151.pdf",
                "reported_at": "2025-09-25",
                "is_closed_today": False,
                "note": "จากรายงาน 151.pdf ณ 1 พ.ย. 69 · โจรกรรม 25–26 ก.ย. 68 รออนุมัติยกเลิกรื้อถอน (กรุณาตรวจว่าปิดแล้วหรือยังก่อนยืนยัน)",
            }
            conn.execute(
                """
                INSERT INTO proposal (
                    line_message_id, line_image_id, image_set_id, khaeng_name,
                    source_kind, source_label, proposal_kind, registry_change_kind,
                    gate_id, fault_id, raw_km, km_match_status, km_diff_meters,
                    proposed_payload_json, status
                ) VALUES (NULL, NULL, NULL, 'ลำปาง', 'report_151', '151.pdf (ณ 1 พ.ย. 2569)', 'open_fault', NULL, ?, NULL, ?, 'จับคู่ได้', 0.0, ?, 'pending')
                """,
                (g_row["id"], g_row["km"], json.dumps(payload, ensure_ascii=False)),
            )

    return added_active


def import_all(conn: sqlite3.Connection, *, live_since: str | None = None) -> dict[str, int]:
    return {khaeng: import_khaeng(conn, code, q.load(name), live_since=live_since) for code, khaeng, name in q.KHAENG}


def build(db_path: pathlib.Path = DB, *, live_since: str | None = None) -> dict[str, int]:
    """สร้างฐานข้อมูลเดโมแยกใหม่ทั้งไฟล์"""
    init_db.init_database(db_path=db_path, export_sql_file=False)
    conn = sqlite3.connect(db_path)
    try:
        added = import_all(conn, live_since=live_since)
        conn.commit()
    finally:
        conn.close()
    return added


def import_into_existing_db(db_path: pathlib.Path, *, live_since: str | None = None) -> dict[str, int]:
    """เพิ่ม 4 แขวงเข้าฐานข้อมูลที่มีอยู่เดิม (เช่น C:\\gate-data\\khonkaen.db) โดยไม่ล้างข้อมูลขอนแก่น"""
    if not db_path.is_file():
        raise FileNotFoundError(f"ไม่พบฐานข้อมูล: {db_path}")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        added = import_all(conn, live_since=live_since)
        conn.commit()
    finally:
        conn.close()
    return added


def main() -> None:
    parser = argparse.ArgumentParser(description="นำทะเบียนร่าง 4 แขวงเข้าฐานข้อมูล SQLite")
    parser.add_argument("--db", default=None, help="พาธไฟล์ฐานข้อมูลที่มีอยู่เดิมเพื่อเพิ่ม 4 แขวงโดยไม่ล้างข้อมูลเก่า")
    parser.add_argument("--data-dir", default=None, help="โฟลเดอร์ข้อมูลที่มี khonkaen.db (เช่น C:\\gate-data)")
    parser.add_argument("--live-since", default=None, help="เวลาเริ่มนับข้อความ LINE สำหรับ 4 แขวงใหม่ (ISO 8601)")
    args = parser.parse_args()

    target_db: pathlib.Path | None = None
    if args.db:
        target_db = pathlib.Path(args.db).expanduser()
    elif args.data_dir:
        target_db = pathlib.Path(args.data_dir).expanduser() / "khonkaen.db"

    if target_db is not None:
        added = import_into_existing_db(target_db, live_since=args.live_since)
        for khaeng, n in added.items():
            print(f"[OK] {khaeng}: เพิ่ม {n} เครื่อง")
        print(f"[OK] อัปเดตฐานข้อมูลเดิมเรียบร้อย: {target_db}")
        return

    for khaeng, n in build(live_since=args.live_since).items():
        print(f"[OK] {khaeng}: {n} เครื่อง")
    print(f"[OK] {DB}")


if __name__ == "__main__":
    main()

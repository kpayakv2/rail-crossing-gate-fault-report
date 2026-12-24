#!/usr/bin/env python3
"""นำทะเบียนร่าง 5 แขวงจากบัญชีทางผ่าน (ฉะเชิงเทรา ศรีราชา หัวหิน ทุ่งสง หาดใหญ่) เข้าฐานข้อมูล

- เพิ่มเข้าฐานข้อมูลเดิมแบบ idempotent โดยไม่กระทบ 5 แขวงเดิมและไม่แตะ DEFAULT_ACCOUNTS ใน init_db.py
- สร้างบัญชีผู้ใช้และ khaeng_setting (auto_apply_enabled = 1) ให้ครบ 5 แขวง
- ปรับชื่อ 'แขวง สสญ.ฉท.' / 'สสญ.ฉท.' ที่เคยรับเข้ามาแล้วให้เป็น 'ฉะเชิงเทรา'
- เลื่อนรูป 'other_district' ของ 5 แขวงเป็น 'report_ready' และสามารถ replay วันที่ระบุ (เช่น 2026-12-15) เพื่อสร้างข้อเสนอได้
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

import gate_codes
import init_db
import server

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parent.parent
TZ_BKK = dt.timezone(dt.timedelta(hours=7))

CROSSING_KHAENGS: list[tuple[str, str, str, str]] = [
    ("ฉะเชิงเทรา", "registry_chachoengsao.json", "chachoengsao", "สสญ.ฉท. (ฉะเชิงเทรา)"),
    ("ศรีราชา", "registry_sriracha.json", "sriracha", "สสญ.ศช. (ศรีราชา)"),
    ("หัวหิน", "registry_huahin.json", "huahin", "สสญ.หห. (หัวหิน)"),
    ("ทุ่งสง", "registry_thungsong.json", "thungsong", "สสญ.ทส. (ทุ่งสง)"),
    ("หาดใหญ่", "registry_hatyai.json", "hatyai", "สสญ.หด. (หาดใหญ่)"),
]

CHACHOENGSAO_ALIASES = ("แขวง สสญ.ฉท.", "สสญ.ฉท.")


def _now_iso() -> str:
    return dt.datetime.now(TZ_BKK).isoformat(timespec="seconds")


PENDING_TEXT = "ข้อมูลตั้งต้นจากบัญชีทางผ่าน รฟท. รอแขวงยืนยัน"
PENDING_TON_TEXT = PENDING_TEXT + " · ตอนใส่ตามแถวใกล้เคียงในบัญชี"


def _move_gate(conn: sqlite3.Connection, row: sqlite3.Row | tuple[Any, ...], khaeng: str, ton: str, ts: str) -> None:
    """ย้ายเครื่องที่เคยแบ่งแขวงผิด โดยใช้แถวเดิม เหตุขัดข้องจึงตามไปด้วย"""
    gate_id, old_khaeng, old_ton = row
    conn.execute("UPDATE gate SET khaeng = ?, ton = ?, updated_at = ? WHERE id = ?", (khaeng, ton, ts, gate_id))
    for field, old, new in (("khaeng", old_khaeng, khaeng), ("ton", old_ton, ton)):
        conn.execute(
            """
            INSERT INTO registry_history (
                gate_id, change_kind, field_name, old_value, new_value, source_date, source_label,
                reason, confirmed_by, confirmed_at, account_username
            ) VALUES (?, 'khaeng_fix', ?, ?, ?, ?, 'บัญชีทางผ่าน รฟท.', 'แบ่งแขวงใหม่ตามช่องแขวงของบัญชีต้นทาง', 'ระบบนำเข้าทะเบียน', ?, 'admin')
            """,
            (gate_id, field, old, new, ts[:10], ts),
        )


def import_crossing_khaengs(
    conn: sqlite3.Connection,
    *,
    data_dir: pathlib.Path | None = None,
    live_since: str | None = None,
    replay_date: str | None = None,
) -> dict[str, Any]:
    """นำเข้า 5 แขวงจาก registry JSON เข้าฐานข้อมูล SQLite แบบ idempotent"""
    init_db.migrate_db(conn, now_str=init_db.SEED_TIMESTAMP)
    src_dir = data_dir or (ROOT / "data")
    effective_live = live_since if live_since is not None else _now_iso()
    ts = _now_iso()

    added_gates: dict[str, int] = {}
    moved_gates: list[str] = []
    new_khaeng_names = [k for k, _, _, _ in CROSSING_KHAENGS]
    gate_codes.require_all_coded(conn, new_khaeng_names)

    for khaeng, filename, username, display_name in CROSSING_KHAENGS:
        reg_path = src_dir / filename
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        center_row = conn.execute("SELECT center FROM unit_ton WHERE khaeng = ? LIMIT 1", (khaeng,)).fetchone()
        center = center_row[0] if center_row else "ส่วนภูมิภาค"

        added = 0
        for g, entry in zip(reg["gates"], gate_codes.require_entries(reg)):
            row = conn.execute("SELECT id, khaeng, ton FROM gate WHERE gate_code = ?", (entry["code"],)).fetchone()
            if row:
                if row[1] != khaeng:
                    _move_gate(conn, row, khaeng, g["ton"], ts)
                    moved_gates.append(entry["code"])
                continue
            cur = conn.execute(
                """
                INSERT INTO gate (
                    seq, km, km_meters, center, division, khaeng, ton, between_stations,
                    gate_type, system_type, brand, installer, double_track, open_date, date_warning,
                    caretaker, warranty, gate_status, lat, lng, is_active, posts, note, updated_at, pending_confirm
                ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ปกติ', ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    g["seq"],
                    g["km"],
                    g["km_meters"],
                    center,
                    khaeng,
                    g["ton"],
                    g["between"],
                    g["type"],
                    g.get("system") or "ไม่มีข้อมูล",
                    g.get("brand") or "ไม่มีข้อมูล",
                    g.get("installer") or "ไม่มีข้อมูล",
                    g.get("double_track") or "ไม่มีข้อมูล",
                    g.get("open_date") or "ไม่มีข้อมูล",
                    g.get("date_warning"),
                    g.get("owner") or "ไม่มีข้อมูล",
                    g.get("warranty") or "ไม่มีข้อมูล",
                    g.get("lat"),
                    g.get("lon"),
                    g.get("posts"),
                    g.get("note"),
                    init_db.SEED_TIMESTAMP,
                    PENDING_TON_TEXT if g["ton_uncertain"] else PENDING_TEXT,
                ),
            )
            gate_codes.stamp(conn, cur.lastrowid, entry)
            added += 1
        added_gates[khaeng] = added

        conn.execute(
            """
            INSERT OR IGNORE INTO khaeng_setting (khaeng, live_since, initial_confirmed_at, auto_apply_enabled)
            VALUES (?, ?, NULL, 1)
            """,
            (khaeng, effective_live),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO account (username, role, khaeng, display_name, password_hash, updated_at)
            VALUES (?, 'khaeng', ?, ?, NULL, ?)
            """,
            (username, khaeng, display_name, init_db.SEED_TIMESTAMP),
        )

    # ปรับชื่อ 'แขวง สสญ.ฉท.' / 'สสญ.ฉท.' เดิมให้เป็น 'ฉะเชิงเทรา'
    alias_placeholders = ",".join("?" for _ in CHACHOENGSAO_ALIASES)
    cur_img_norm = conn.execute(
        f"UPDATE line_image SET khaeng_name = 'ฉะเชิงเทรา' WHERE khaeng_name IN ({alias_placeholders})",
        CHACHOENGSAO_ALIASES,
    )
    cur_msg_norm = conn.execute(
        f"UPDATE line_message SET khaeng_name = 'ฉะเชิงเทรา' WHERE khaeng_name IN ({alias_placeholders})",
        CHACHOENGSAO_ALIASES,
    )
    for alias in CHACHOENGSAO_ALIASES:
        conn.execute(
            "UPDATE line_message SET raw_text = REPLACE(raw_text, ?, 'ฉะเชิงเทรา') WHERE khaeng_name = 'ฉะเชิงเทรา' AND raw_text LIKE ?",
            (alias, f"%{alias}%"),
        )

    # อัปเดต triage_status ของรูปในระบบที่เคยติด other_district ให้พร้อมใช้งาน
    kh_placeholders = ",".join("?" for _ in new_khaeng_names)
    cur_ready = conn.execute(
        f"""
        UPDATE line_image
        SET triage_status = 'report_ready', khaeng_status = 'resolved', khaeng_note = NULL
        WHERE deleted_at IS NULL
          AND ocr_status = 'done'
          AND triage_status = 'other_district'
          AND image_category IN ('daily_report', 'fault_notice')
          AND khaeng_name IN ({kh_placeholders})
        """,
        tuple(new_khaeng_names),
    )

    replayed_images = 0
    replayed_proposals = 0
    replayed_auto_applied = 0
    if replay_date:
        rows = conn.execute(
            f"""
            SELECT id, line_message_id, image_set_id, khaeng_name, received_at, ocr_json
            FROM line_image
            WHERE deleted_at IS NULL
              AND ocr_status = 'done'
              AND image_category IN ('daily_report', 'fault_notice')
              AND khaeng_name IN ({kh_placeholders})
              AND received_at LIKE ?
            ORDER BY id
            """,
            (*new_khaeng_names, f"{replay_date}%"),
        ).fetchall()
        for r in rows:
            already_has_prop = conn.execute(
                "SELECT 1 FROM proposal WHERE line_image_id = ? LIMIT 1",
                (r["id"],),
            ).fetchone()
            if already_has_prop:
                continue
            ocr_obj = server._parse_ocr_result(r["ocr_json"])
            if not ocr_obj:
                continue
            res = server._generate_and_store_ocr_proposals(
                conn,
                line_message_id=r["line_message_id"],
                line_image_id=r["id"],
                image_set_id=r["image_set_id"],
                ocr_obj=ocr_obj,
                khaeng_override=r["khaeng_name"],
                auto_apply=True,
                received_at=r["received_at"] or ts,
            )
            replayed_images += 1
            replayed_proposals += len(res.get("created_proposals") or [])
            replayed_auto_applied += int(res.get("auto_applied_count") or 0)

    return {
        "added_gates": added_gates,
        "moved_gates": moved_gates,
        "normalized_images": cur_img_norm.rowcount,
        "normalized_messages": cur_msg_norm.rowcount,
        "promoted_ready_images": cur_ready.rowcount,
        "replayed_images": replayed_images,
        "replayed_proposals": replayed_proposals,
        "replayed_auto_applied": replayed_auto_applied,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="นำเข้าทะเบียนร่าง 5 แขวงจากบัญชีทางผ่านเข้า SQLite")
    parser.add_argument("--db", default=None, help="พาธไฟล์ฐานข้อมูล SQLite")
    parser.add_argument("--data-dir", default=None, help="โฟลเดอร์ข้อมูลที่มี khonkaen.db")
    parser.add_argument("--live-since", default=None, help="เวลาเริ่มนับข้อมูล (ISO 8601)")
    parser.add_argument("--replay-date", default=None, help="วันที่ (YYYY-MM-DD) ของรูปที่ต้องการสร้างข้อเสนอซ้ำ")
    args = parser.parse_args()

    if args.db:
        db_path = pathlib.Path(args.db).expanduser()
    elif args.data_dir:
        db_path = pathlib.Path(args.data_dir).expanduser() / "khonkaen.db"
    else:
        raise SystemExit("กรุณาระบุ --db หรือ --data-dir")

    if not db_path.is_file():
        raise FileNotFoundError(f"ไม่พบฐานข้อมูล: {db_path}")

    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            res = import_crossing_khaengs(
                conn,
                live_since=args.live_since,
                replay_date=args.replay_date,
            )
    finally:
        conn.close()

    for khaeng, cnt in res["added_gates"].items():
        print(f"[OK] {khaeng}: เพิ่ม {cnt} เครื่อง")
    if res["moved_gates"]:
        print(f"[OK] ย้ายแขวงตามบัญชีต้นทาง: {', '.join(res['moved_gates'])}")
    print(
        f"[OK] normalized_images={res['normalized_images']} "
        f"normalized_messages={res['normalized_messages']} "
        f"promoted_ready={res['promoted_ready_images']} "
        f"replayed_images={res['replayed_images']} "
        f"replayed_proposals={res['replayed_proposals']} "
        f"replayed_auto_applied={res['replayed_auto_applied']}"
    )


if __name__ == "__main__":
    main()

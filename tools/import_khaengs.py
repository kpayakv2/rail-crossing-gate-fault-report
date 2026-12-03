#!/usr/bin/env python3
"""นำทะเบียนร่าง 4 แขวง (ลำชี นครสวรรค์ ลำปาง แก่งคอย) เข้าฐานข้อมูลเดโมแยก

สร้าง data/runtime/all-khaeng.db = ขอนแก่น (จาก init_db) + 4 แขวง ไม่แตะฐานข้อมูลที่เว็บใช้อยู่ (C:\\gate-data)
ไม่เดาค่า ช่องที่ว่างเป็น "ไม่มีข้อมูล" เครื่องที่มีคำถามค้างเก็บในช่อง pending_confirm ("รอแขวงยืนยัน")
"""

from __future__ import annotations

import pathlib
import sqlite3
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import build_question_files as q
import init_db

ND = "ไม่มีข้อมูล"
DB = q.ROOT / "data" / "runtime" / "all-khaeng.db"


def pending_by_km(code: str, reg: dict[str, Any]) -> dict[str, str]:
    """คำถามที่ยังค้างของแต่ละเครื่อง ใช้เลขข้อเดียวกับไฟล์ Excel และหน้าตอบคำถาม"""
    out: dict[str, list[str]] = {}
    for i, row in enumerate(q.QUESTIONS[reg["khaeng"]](reg), 1):
        if row["gate"]:
            out.setdefault(row["gate"]["km"], []).append(f"{code}-{i:02d} {row['topic']}: {row['ask']}")
    return {km: " · ".join(v) for km, v in out.items()}


def import_khaeng(conn: sqlite3.Connection, code: str, reg: dict[str, Any]) -> int:
    """นำเข้าหนึ่งแขวง เครื่องที่มีอยู่แล้ว (แขวงและ กม. เดียวกัน) จะข้าม ไม่เขียนทับ"""
    if "pending_confirm" not in {r[1] for r in conn.execute("PRAGMA table_info(gate)")}:
        conn.execute("ALTER TABLE gate ADD COLUMN pending_confirm TEXT")
    have = {r[0] for r in conn.execute("SELECT km FROM gate WHERE khaeng = ?", (reg["khaeng"],))}
    center = conn.execute("SELECT center FROM unit_ton WHERE khaeng = ?", (reg["khaeng"],)).fetchone()[0]
    pending = pending_by_km(code, reg)
    added = 0
    for g in reg["gates"]:
        if g["km"] in have:
            continue
        closed = g.get("system_status") == "ปิดระบบ"
        conn.execute(
            """
            INSERT INTO gate (
                seq, km, km_meters, center, division, khaeng, ton, between_stations, gate_type, system_type,
                brand, installer, double_track, open_date, date_warning, caretaker, warranty,
                gate_status, lat, lng, is_active, note, updated_at, pending_confirm
            ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (
                g["seq"], g["km"], g["km_meters"], center, reg["khaeng"], g["ton"], g["between"], g["type"],
                g["system"], g["brand"], g["installer"], g["double_track"], g["open_date"], g["date_warning"],
                g["owner"], g["warranty"], "ไม่ได้ใช้งาน" if closed else "ปกติ", g["lat"], g["lon"],
                None if g["note"] == ND else g["note"], init_db.SEED_TIMESTAMP, pending.get(g["km"]),
            ),
        )
        added += 1
    return added


def import_all(conn: sqlite3.Connection) -> dict[str, int]:
    return {khaeng: import_khaeng(conn, code, q.load(name)) for code, khaeng, name in q.KHAENG}


def build(db_path: pathlib.Path = DB) -> dict[str, int]:
    """สร้างฐานข้อมูลเดโมแยกใหม่ทั้งไฟล์"""
    init_db.init_database(db_path=db_path, export_sql_file=False)
    conn = sqlite3.connect(db_path)
    try:
        added = import_all(conn)
        conn.commit()
    finally:
        conn.close()
    return added


def main() -> None:
    for khaeng, n in build().items():
        print(f"[OK] {khaeng}: {n} เครื่อง")
    print(f"[OK] {DB}")


if __name__ == "__main__":
    main()

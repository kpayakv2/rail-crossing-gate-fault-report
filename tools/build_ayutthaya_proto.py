#!/usr/bin/env python3
"""สร้างทะเบียนร่างแขวงอยุธยาสำหรับโปรโตไทป์ (จากบัญชีทางผ่าน รฟท. หรือนำเข้าไฟล์จริงที่มี PointID)
และสร้างฐานข้อมูลทดสอบแยกของอยุธยาโดยไม่แตะฐานข้อมูลหลัก
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import sqlite3
import sys
from typing import Any

import openpyxl

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import build_crossing_registries as bcr
import init_db
import normalize_registry as nr

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

TZ_BKK = dt.timezone(dt.timedelta(hours=7))
DEFAULT_OUT_JSON = ROOT / "data" / "registry_ayutthaya_proto.json"
DEFAULT_STATIONS_JSON = ROOT / "data" / "registry_ayutthaya_stations.json"
SOURCE_XLSX = ROOT / "data" / "source" / "บัญชีทางผ่าน" / "บัญชีทางผ่านการรถไฟแห่งประเทศไทย มกราคม.xlsx"
UNITS_JSON = ROOT / "data" / "units_all_tons.json"
NO_DATA = "ไม่มีข้อมูล"


def _now_iso() -> str:
    return dt.datetime.now(TZ_BKK).isoformat(timespec="seconds")


def _ton_for_ayutthaya(sheet_name: str, km_meters: float) -> str:
    if sheet_name == "สายตะวันออกเฉียงเหนือ":
        return "ชุมทางบ้านภาชี"
    if km_meters < 84000.0:
        return "อยุธยา"
    if km_meters < 103000.0:
        return "ชุมทางบ้านภาชี"
    if km_meters < 122000.0:
        return "ลพบุรี ที่บ้านหมอ"
    return "ลพบุรี"


def build_ayutthaya_draft_registry(
    xlsx_path: pathlib.Path = SOURCE_XLSX,
    units_path: pathlib.Path = UNITS_JSON,
) -> dict[str, Any]:
    """สร้างทะเบียนร่างแขวงอยุธยาจากบัญชีทางผ่าน รฟท. พร้อม PointID ชั่วคราว BP-AY-001.."""
    units_data = json.loads(units_path.read_text(encoding="utf-8"))["units"]
    unit = next((u for u in units_data if u["name"] == "อยุธยา"), None)

    gates: list[dict[str, Any]] = []
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        ranges = (
            ("สายเหนือ", 69000.0, 145000.0),
            ("สายตะวันออกเฉียงเหนือ", 89000.0, 96000.0),
        )
        for sheet_name, m_min, m_max in ranges:
            ws = wb[sheet_name]
            for row_num, row in enumerate(ws.iter_rows(values_only=True), 1):
                if row_num <= 3:
                    continue
                vals = list(row[:15]) + [None] * max(0, 15 - len(row[:15]))
                gate_type, illegal_tag = bcr.extract_gate_type(vals[8])
                if not gate_type:
                    continue
                km_parsed = bcr.parse_crossing_km(vals[4])
                if not km_parsed:
                    continue
                km, km_meters = km_parsed
                if not (m_min <= km_meters <= m_max):
                    continue
                between = bcr._clean_cell(vals[2]) or NO_DATA
                road = bcr._clean_cell(vals[3])
                posts = bcr._clean_cell(vals[5]) or NO_DATA
                lat, lon = bcr.parse_thailand_coords(vals[6], vals[7])
                district = bcr._clean_cell(vals[13])
                province = bcr._clean_cell(vals[14])
                gates.append(
                    {
                        "km": km,
                        "km_raw": bcr._clean_cell(vals[4]) or km,
                        "km_meters": km_meters,
                        "khaeng": "อยุธยา",
                        "center": "ส่วนกลาง",
                        "line": sheet_name,
                        "ton": _ton_for_ayutthaya(sheet_name, km_meters),
                        "between": between,
                        "type": gate_type,
                        "system": NO_DATA,
                        "brand": NO_DATA,
                        "installer": NO_DATA,
                        "double_track": NO_DATA,
                        "open_date": NO_DATA,
                        "date_warning": None,
                        "owner": NO_DATA,
                        "warranty": NO_DATA,
                        "posts": posts,
                        "lat": lat,
                        "lon": lon,
                        "note": bcr._build_note(road, district, province, illegal_tag),
                        "source_row": row_num,
                    }
                )
    finally:
        wb.close()

    gates.sort(key=lambda g: (g["km_meters"], g["line"]))
    for idx, g in enumerate(gates, 1):
        g["seq"] = idx
        g["point_id"] = f"BP-AY-{idx:03d}"

    return {
        "_draft": True,
        "_note": "ทะเบียนร่างสำหรับโปรโตไทป์อยุธยา ใช้ PointID ชั่วคราว BP-AY-xxx จนกว่าจะนำเข้าไฟล์จริง 24 เครื่องจาก สสญ.อย.",
        "_source_file": str(xlsx_path.name),
        "khaeng": "อยุธยา",
        "center": "ส่วนกลาง",
        "total": len(gates),
        "unit_expected_total": unit["total"] if unit else 24,
        "by_type": {t: sum(1 for g in gates if g["type"] == t) for t in bcr.TYPES},
        "gates": gates,
    }


def import_real_ayutthaya_registry(src_path: pathlib.Path) -> dict[str, Any]:
    """แปลงไฟล์จริงจากแขวงอยุธยา (JSON หรือ CSV ที่มี point_id, km, type, between, ton) เป็น registry_ayutthaya_proto.json"""
    if src_path.suffix.lower() == ".json":
        raw = json.loads(src_path.read_text(encoding="utf-8"))
        rows = raw["gates"] if isinstance(raw, dict) and "gates" in raw else raw
    elif src_path.suffix.lower() == ".csv":
        with src_path.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    else:
        raise ValueError(f"รองรับเฉพาะ .json หรือ .csv (ได้รับ {src_path.suffix})")

    gates: list[dict[str, Any]] = []
    for idx, r in enumerate(rows, 1):
        raw_km = r.get("km") or r.get("KM") or r.get("กม.") or ""
        km, km_m, _ = nr.normalize_km(raw_km)
        gate_type = str(r.get("type") or r.get("gate_type") or r.get("Category") or r.get("ชนิด") or "ก.1").strip()
        point_id = str(r.get("point_id") or r.get("PointID") or f"BP-AY-{idx:03d}").strip()
        gates.append(
            {
                "seq": idx,
                "point_id": point_id,
                "km": km,
                "km_raw": str(raw_km).strip(),
                "km_meters": km_m,
                "khaeng": "อยุธยา",
                "center": "ส่วนกลาง",
                "ton": str(r.get("ton") or r.get("ตอน") or "อยุธยา").strip(),
                "between": str(r.get("between") or r.get("between_stations") or r.get("BetweenStations") or NO_DATA).strip(),
                "type": gate_type,
                "system": str(r.get("system") or r.get("system_type") or NO_DATA).strip(),
                "brand": str(r.get("brand") or NO_DATA).strip(),
                "installer": str(r.get("installer") or NO_DATA).strip(),
                "double_track": str(r.get("double_track") or NO_DATA).strip(),
                "open_date": str(r.get("open_date") or NO_DATA).strip(),
                "date_warning": None,
                "owner": str(r.get("owner") or r.get("caretaker") or NO_DATA).strip(),
                "warranty": str(r.get("warranty") or NO_DATA).strip(),
                "posts": str(r.get("posts") or NO_DATA).strip(),
                "lat": r.get("lat"),
                "lon": r.get("lon") or r.get("lng"),
                "note": str(r.get("note") or "").strip(),
            }
        )

    return {
        "_draft": False,
        "_note": "ทะเบียนจริงแขวงอยุธยาสำหรับโปรโตไทป์ (ไม่มีข้อมูลส่วนบุคคล)",
        "_source_file": src_path.name,
        "khaeng": "อยุธยา",
        "center": "ส่วนกลาง",
        "total": len(gates),
        "unit_expected_total": len(gates),
        "by_type": {t: sum(1 for g in gates if g["type"] == t) for t in bcr.TYPES},
        "gates": gates,
    }


def import_stations_from_app_export(xlsx_path: pathlib.Path) -> dict[str, Any]:
    """อ่านแผ่น Stations (งานสัญญาณ) จากไฟล์ส่งออกของแอปแขวง เก็บเฉพาะช่องที่ไม่ใช่ข้อมูลบุคคล

    StationID คือกุญแจที่แอปแขวง (โปรเจกต์ B) ใช้หาแถวสถานีเพื่อลงข้อรอซ่อม (RepairItems)
    ช่อง abbr (ตัวย่อสถานี เช่น อย.) ไม่มีในแอปแขวง ปล่อยว่างไว้ให้แขวงเติมเอง
    """
    import openpyxl

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    rows = list(wb["Stations"].iter_rows(values_only=True))
    head = list(rows[0])

    def cell(r: tuple[Any, ...], key: str) -> str:
        v = r[head.index(key)] if key in head and head.index(key) < len(r) else None
        return str(v).strip() if v not in (None, "") else ""

    stations = [
        {
            "station_id": cell(r, "StationID"),
            "name": cell(r, "StationName"),
            "km": cell(r, "Position"),
            "ton": cell(r, "Team"),
            "type": cell(r, "Type"),
            "status": cell(r, "Status"),
            "parent": cell(r, "ParentStation"),
            "abbr": "",
        }
        for r in rows[1:]
        if r and cell(r, "StationID")
    ]
    stations.sort(key=lambda s: (s["ton"], s["station_id"]))
    return {
        "_source_file": f"{xlsx_path.name} แผ่น Stations (ส่งออกจากแอปแขวง สสญ.อย.)",
        "_note": "เฉพาะ StationID ชื่อ กม. ตอน ชนิด สถานะ ไม่มีชื่อหรือเบอร์โทรผู้ประสานงาน · abbr รอแขวงเติม",
        "khaeng": "อยุธยา",
        "total": len(stations),
        "stations": stations,
    }


def seed_stations(conn: sqlite3.Connection, stations_path: pathlib.Path | None = None) -> int:
    """ใส่หรืออัปเดตทะเบียนสถานีอยุธยาตาม StationID ใช้ซ้ำได้ ไม่แตะข้อรอซ่อมของสถานีที่มีอยู่"""
    st_file = stations_path or DEFAULT_STATIONS_JSON
    st_data = json.loads(st_file.read_text(encoding="utf-8")) if st_file.is_file() else {"stations": []}
    for s in st_data["stations"]:
        conn.execute(
            """INSERT INTO station (khaeng, station_id, name, km, ton, station_type, status, abbr)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(station_id) DO UPDATE SET
                 khaeng = excluded.khaeng, name = excluded.name, km = excluded.km, ton = excluded.ton,
                 station_type = excluded.station_type, status = excluded.status,
                 abbr = COALESCE(excluded.abbr, station.abbr)""",
            ("อยุธยา", s["station_id"], s["name"], s.get("km") or None, s.get("ton") or None,
             s.get("type") or None, s.get("status") or None, s.get("abbr") or None),
        )
    return len(st_data["stations"])


def init_ayutthaya_proto_db(
    db_path: pathlib.Path,
    *,
    registry_path: pathlib.Path | None = None,
    units_path: pathlib.Path | None = None,
    stations_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    """สร้าง/รีเซ็ตฐานข้อมูลโปรโตไทป์อยุธยา (แยกขาดจาก khonkaen.db)"""
    reg_file = registry_path or DEFAULT_OUT_JSON
    if not reg_file.is_file():
        reg_data = build_ayutthaya_draft_registry()
        reg_file.parent.mkdir(parents=True, exist_ok=True)
        reg_file.write_text(json.dumps(reg_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        reg_data = json.loads(reg_file.read_text(encoding="utf-8"))

    u_file = units_path or UNITS_JSON
    units_data = json.loads(u_file.read_text(encoding="utf-8"))

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    ts = _now_iso()
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(init_db.SCHEMA_SQL)
        init_db.migrate_db(conn, now_str=ts)

        for u in units_data["units"]:
            for t in u["tons"]:
                bt = t["by_type"]
                conn.execute(
                    """
                    INSERT INTO unit_ton (
                        center, division, khaeng, khaeng_full_name, ton, area,
                        total_gates, count_g0, count_g1, count_g2, count_g3, count_g4, count_k1, count_k2, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        u["center"],
                        None,
                        u["name"],
                        u["full_name"],
                        t["short_name"],
                        t["area"],
                        t["total"],
                        bt["ก.0"],
                        bt["ก.1"],
                        bt["ก.2"],
                        bt["ก.3"],
                        bt["ก.4"],
                        bt["ข.1"],
                        bt["ข.2"],
                        t["note"] or None,
                    ),
                )

        for g in reg_data["gates"]:
            conn.execute(
                """
                INSERT INTO gate (
                    seq, km, km_meters, center, division, khaeng, ton,
                    between_stations, gate_type, system_type, brand, installer,
                    double_track, open_date, date_warning, caretaker, warranty,
                    gate_status, lat, lng, is_active, posts, point_id, note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ปกติ', ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    g.get("seq"),
                    g["km"],
                    g["km_meters"],
                    g.get("center") or "ส่วนกลาง",
                    None,
                    "อยุธยา",
                    g.get("ton") or "อยุธยา",
                    g.get("between") or NO_DATA,
                    g.get("type") or "ก.1",
                    g.get("system") or NO_DATA,
                    g.get("brand") or NO_DATA,
                    g.get("installer") or NO_DATA,
                    g.get("double_track") or NO_DATA,
                    g.get("open_date") or NO_DATA,
                    g.get("date_warning"),
                    g.get("owner") or NO_DATA,
                    g.get("warranty") or NO_DATA,
                    g.get("lat"),
                    g.get("lon"),
                    g.get("posts") if g.get("posts") != NO_DATA else None,
                    g.get("point_id"),
                    g.get("note") or None,
                    ts,
                ),
            )

        stations_count = seed_stations(conn, stations_path)

        conn.execute(
            """
            INSERT OR REPLACE INTO khaeng_setting (
                khaeng, live_since, initial_confirmed_at, initial_confirmed_by, auto_apply_enabled
            ) VALUES ('อยุธยา', NULL, ?, 'โปรโตไทป์อยุธยา', 1)
            """,
            (ts,),
        )
        init_db.ensure_default_accounts(conn, updated_at=ts)
        conn.execute(
            """
            INSERT OR IGNORE INTO account (username, role, khaeng, display_name, password_hash, updated_at)
            VALUES ('ayutthaya', 'khaeng', 'อยุธยา', 'สสญ.อย. (อยุธยา - ทดสอบ)', NULL, ?)
            """,
            (ts,),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "db_path": str(db_path),
        "gates_count": len(reg_data["gates"]),
        "stations_count": stations_count,
        "is_draft": bool(reg_data.get("_draft", True)),
        "by_type": reg_data.get("by_type", {}),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="สร้างทะเบียนร่างอยุธยา (JSON) และ/หรือฐานข้อมูลโปรโตไทป์")
    parser.add_argument("--out", default=str(DEFAULT_OUT_JSON), help="ปลายทาง JSON ทะเบียนอยุธยา")
    parser.add_argument("--import-real", default=None, help="นำเข้าไฟล์จริง (.json / .csv) ที่มี PointID แทนทะเบียนร่าง")
    parser.add_argument("--init-db", default=None, help="พาธ SQLite ปลายทางถ้าต้องการสร้างฐานข้อมูลด้วย")
    parser.add_argument("--import-stations", default=None, help="ไฟล์ส่งออกของแอปแขวง (.xlsx) อ่านแผ่น Stations เป็นทะเบียนสถานี")
    parser.add_argument("--seed-stations-into", default=None, help="พาธ SQLite ที่มีอยู่แล้ว ใส่/อัปเดตทะเบียนสถานีโดยไม่ล้างข้อมูลอื่น แล้วจบ")
    args = parser.parse_args()

    if args.seed_stations_into:
        conn = sqlite3.connect(args.seed_stations_into)
        try:
            init_db.migrate_db(conn, now_str=dt.datetime.now().isoformat(timespec="seconds"))
            with conn:
                n = seed_stations(conn)
        finally:
            conn.close()
        print(f"[OK] ใส่ทะเบียนสถานี {n} แห่งลง {args.seed_stations_into}")
        return

    if args.import_stations:
        st = import_stations_from_app_export(pathlib.Path(args.import_stations))
        DEFAULT_STATIONS_JSON.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[OK] เขียน {DEFAULT_STATIONS_JSON}: {st['total']} สถานี")

    out_path = pathlib.Path(args.out)
    if args.import_real:
        reg = import_real_ayutthaya_registry(pathlib.Path(args.import_real))
    else:
        reg = build_ayutthaya_draft_registry()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] เขียน {out_path}: {reg['total']} เครื่อง (draft={reg['_draft']}, เป้าหมายในเขตพื้นที่={reg['unit_expected_total']})")
    print(f"     แยกตามชนิด: {reg['by_type']}")

    if args.init_db:
        res = init_ayutthaya_proto_db(pathlib.Path(args.init_db), registry_path=out_path)
        print(f"[OK] สร้างฐานข้อมูลโปรโตไทป์: {res['db_path']} ({res['gates_count']} เครื่อง)")


if __name__ == "__main__":
    main()

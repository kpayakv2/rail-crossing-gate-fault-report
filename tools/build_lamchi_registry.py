#!/usr/bin/env python3
"""สร้างทะเบียนเครื่องกั้นของแขวงลำชี (data/registry_lamchi.json) จาก Excel ของแขวง

หลัก: ไม่เดาค่า จุดที่ไม่แน่ใจเก็บค่าเดิมไว้และใส่คำเตือนให้แขวงยืนยัน
"""

from __future__ import annotations

import datetime as dt
import json
import math
import pathlib
import re
from typing import Any

import openpyxl

import normalize_registry as nr

SOURCE = "data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ลช.xlsx"
SHEET = "เครื่องกั้น-สสญ.ลช."
NO_DATA = "ไม่มีข้อมูล"
NO_ASSET = "ไม่มีในระบบ"
TYPES = ["ก.0", "ก.1", "ก.2", "ก.3", "ก.4", "ข.1", "ข.2"]
RETIRED = "ยกเลิกการใช้งาน"
EXPECTED_COLUMNS = 30

# ชื่อตอนใน Excel -> ชื่อตอนใน units_all_tons.json
TON_MAP = {
    "นตส.จร. ที่ รส.": "ชุมทางจิระ",
    "นตส.จร. ที่ ลำ.": "ชุมทางจิระ ที่ลำปลายมาศ",
    "นตส.ลช.": "ลำชี",
    "นตส.ลช. ที่ อน.": "ลำชี ที่อุบลราชธานี",
}
MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
          "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
WARN_YEAR = "Excel แสดงปีสองหลัก ยังไม่ยืนยันว่าเป็น พ.ศ. หรือ ค.ศ."
WARN_YEAR_ODD = "Excel เก็บปีเป็น {y} ต่างจากเครื่องส่วนใหญ่ ต้องให้แขวงบอกปีจริง"


def clean(v: Any) -> str:
    """ตัดช่องว่างและการขึ้นบรรทัด ช่องว่างหรือขีดเดียวถือว่าไม่มีข้อมูล"""
    if isinstance(v, float) and v.is_integer():
        v = int(v)  # Excel เก็บเลขเป็น 506204249.0
    s = re.sub(r"\s+", " ", str(v if v is not None else "")).strip()
    return s if s not in ("", "-") else NO_DATA


def show_date(v: Any) -> tuple[str, str | None]:
    """คืน (วันที่แบบที่ Excel แสดง, คำเตือน) ไม่แปลงปีเป็น พ.ศ. เอง"""
    if isinstance(v, (dt.datetime, dt.date)):
        text = f"{v.day} {MONTHS[v.month - 1]} {v.year % 100:02d}"
        if v.year >= 2000:
            return text, WARN_YEAR_ODD.format(y=v.year)
        return text, WARN_YEAR
    if v is None or str(v).strip() == "":
        return NO_DATA, None
    text, warning = nr.validate_open_date(v)
    return text, warning or WARN_YEAR


def split_km(raw: Any) -> tuple[str, float, str | None]:
    s = str(raw).strip()
    m = re.fullmatch(r"(.+?)\s*\((.+)\)", s)
    if m:
        km, meters, _ = nr.normalize_km(m.group(1))
        return km, meters, f"Excel เขียน '{s}' ยังไม่รู้ว่า {m.group(2)} คืออะไร"
    km, meters, _ = nr.normalize_km(s)
    return km, meters, None


def distance_m(a: dict[str, Any], b: dict[str, Any]) -> float:
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lon"] - a["lon"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def read_rows(wb: Any) -> list[dict[str, Any]]:
    ws = wb[SHEET]
    heads = {re.sub(r"\s+", " ", str(c.value)).strip(): c.column for c in ws[1] if c.value}
    if len(heads) != EXPECTED_COLUMNS:
        raise ValueError(f"คาดว่ามี {EXPECTED_COLUMNS} คอลัมน์ แต่พบ {len(heads)}")
    rows = []
    for r in range(2, ws.max_row + 1):
        row = {h: ws.cell(r, c).value for h, c in heads.items()}
        if row["กม."]:
            row["_row"] = r
            rows.append(row)
    return rows


def read_links(wb: Any) -> dict[str, str]:
    """ระบบที่เครื่องกั้นทำงานสัมพันธ์ด้วย จากชีต สัมพันธ์"""
    out = {}
    for row in wb["สัมพันธ์"].iter_rows(values_only=True):
        if row[1] and re.match(r"\s*\d+\s*\+", str(row[1])):
            out[split_km(row[1])[0]] = clean(row[5])
    return out


def build_gate(row: dict[str, Any], links: dict[str, str]) -> dict[str, Any]:
    km, meters, km_warning = split_km(row["กม."])
    opened, repaired = row["เปิดใช้งาน"], row["ซ่อม/ปรับปรุง ล่าสุด"]
    open_text, open_warning = show_date(opened)
    repair_text, repair_warning = show_date(repaired)
    note, company, brand = clean(row["หมายเหตุ"]), clean(row["บริษัทฯ"]), clean(row["ยี่ห้อ"])
    ton_raw = clean(row["เขตพื้นที่ที่ นตส. รับผิดชอบ"])

    warnings = []
    if km_warning:
        warnings.append({"code": "กม.", "text": km_warning})
    if open_warning:
        warnings.append({"code": "วันเปิดใช้", "text": open_warning})
    if repair_warning:
        warnings.append({"code": "วันซ่อมล่าสุด", "text": repair_warning})
    if isinstance(opened, dt.datetime) and isinstance(repaired, dt.datetime) and repaired < opened:
        warnings.append({"code": "วันขัดกัน", "text": f"วันซ่อมล่าสุด ({repair_text}) มาก่อนวันเปิดใช้ ({open_text})"})
    if "(TRACK)" in company and brand != "TRACK":
        warnings.append({"code": "ยี่ห้อ", "text": f"บริษัทฯ เขียน '{company}' แต่ยี่ห้อเขียน '{brand}'"})
    contract = re.search(r"สส\./ผจจ\./\S+", note)

    return {
        "seq": int(row["ลำดับ"]),
        "source_row": row["_row"],
        "km": km,
        "km_raw": str(row["กม."]),
        "km_meters": meters,
        "khaeng": "ลำชี",
        "ton": TON_MAP[ton_raw],
        "ton_raw": ton_raw,
        "between": clean(row["ชื่อสถานี, ที่หยุดรถ, ป้ายหยุดรถ"]),
        "type": clean(row["ประเภทเครื่องกั้นถนน"]),
        "system": NO_DATA,  # คอลัมน์ นับล้อ / วงจรไฟตอน ว่างทุกแถว
        "brand": NO_DATA if brand in TYPES or brand == "ยกเลิก" else brand,
        "installer": company,
        "double_track": NO_DATA,  # คอลัมน์ทางคู่ว่างทุกแถว
        "open_date": open_text,
        "open_date_stored": str(opened)[:10],
        "date_warning": open_warning,
        "last_repair": repair_text,
        "owner": NO_DATA,  # Excel ไม่มีคอลัมน์ผู้ดูแล
        "warranty": NO_DATA,
        "contract_in_note": contract.group(0) if contract else NO_DATA,
        "note": note,
        "asset_id": clean(row["รหัสสินทรัพย์"]),
        "lat": float(row["Longitude"]),  # หัวคอลัมน์ใน Excel สลับกัน
        "lon": float(row["Latitude"]),
        "map_url": clean(row["Google Map"]),
        "road": clean(row["ชื่อถนนที่ตัดผ่าน ทางรถไฟ"]),
        "posts": clean(row["ระหว่าง เสาโทรลข"]),
        "width": clean(row["ความกว้าง ของ ทางผ่าน"]),
        "surface": clean(row["ชนิดผิวจราจร"]),
        "subdistrict": clean(row["ตำบล"]),
        "district": clean(row["อำเภอ"]),
        "province": clean(row["จังหวัด"]),
        "status_box": clean(row["กล่องแสดงสถานะเครื่องกั้นฯ"]),
        "linked_system": links.get(km, NO_DATA),
        "warnings": warnings,
    }


def compare_tons(gates: list[dict[str, Any]], unit: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for t in unit["tons"]:
        mine = [g for g in gates if g["ton"] == t["short_name"]]
        out.append({
            "ton": t["short_name"],
            "registry": len(mine),
            "area_file": t["total"],
            "by_type_registry": {k: sum(g["type"] == k for g in mine) for k in TYPES},
            "by_type_area_file": t["by_type"],
        })
    return out


def check_coordinates(gates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """เส้นตรงระหว่างเครื่องที่ติดกันยาวกว่าระยะตาม กม. เกิน 10% และ 100 ม. = พิกัดหรือ กม. น่าสงสัย"""
    out = []
    for a, b in zip(gates, gates[1:]):
        rail, line = b["km_meters"] - a["km_meters"], distance_m(a, b)
        if line > rail * 1.1 and line - rail > 100:
            out.append({"from": a["km"], "to": b["km"], "rail_m": round(rail), "straight_m": round(line)})
    return out


def build(xlsx: pathlib.Path, unit: dict[str, Any]) -> dict[str, Any]:
    wb = openpyxl.load_workbook(xlsx, data_only=True)
    links = read_links(wb)
    everything = [build_gate(r, links) for r in read_rows(wb)]
    gates = [g for g in everything if g["type"] != RETIRED]
    retired = [g for g in everything if g["type"] == RETIRED]

    unknown = {g["type"] for g in gates} - set(TYPES)
    if unknown:
        raise ValueError(f"ชนิดที่ไม่รู้จัก: {unknown}")
    if len({g["km"] for g in everything}) != len(everything):
        raise ValueError("มี กม. ซ้ำ")

    by_code = {
        c: [g["km"] for g in gates if any(w["code"] == c for w in g["warnings"])]
        for c in ["วันเปิดใช้", "วันซ่อมล่าสุด", "วันขัดกัน", "กม.", "ยี่ห้อ"]
    }
    odd = [g["km"] for g in gates if g["date_warning"] not in (None, WARN_YEAR)]
    boundary = [g["km"] for g in gates if g["between"].replace(" ", "") == "สำโรงทาบ-ห้วยทับทัน"]
    coords = check_coordinates(gates)

    questions = [
        {"topic": "ปีในวันเปิดใช้", "ask": "ปีสองหลัก เช่น 60 คือ พ.ศ. 2560 ใช่หรือไม่", "count": len(by_code["วันเปิดใช้"])},
        {"topic": "วันเปิดใช้ที่อ่านไม่ได้แน่", "ask": "วันเปิดใช้จริงคือวันไหน", "km": odd},
        {"topic": "วันขัดกัน", "ask": "วันเปิดใช้หรือวันซ่อมล่าสุด วันไหนผิด", "km": by_code["วันขัดกัน"]},
        {"topic": "กม.", "ask": "ตัวเลขในวงเล็บคืออะไร", "km": by_code["กม."]},
        {"topic": "ตอน", "ask": "ยอดสองตอนต่างจากไฟล์เขตพื้นที่ตอนละ 1 เครื่อง เครื่องไหนอยู่ตอนไหน (รายชื่อคือเครื่องช่วงรอยต่อ)", "km": boundary},
        {"topic": "ยี่ห้อ", "ask": "ยี่ห้อที่ถูกคืออะไร", "km": by_code["ยี่ห้อ"]},
        {"topic": "บริษัทฯ", "ask": "คอลัมน์ 'บริษัทฯ' คือผู้ติดตั้งใช่หรือไม่", "count": sum(g["installer"] != NO_DATA for g in gates)},
        {"topic": "สัญญา", "ask": "สัญญาในหมายเหตุเป็นสัญญาดูแลหรือสัญญาติดตั้ง", "count": sum(g["contract_in_note"] != NO_DATA for g in gates)},
        {"topic": "ระบบ (นับล้อ / วงจรไฟตอน)", "ask": "ขอให้เติม (เฉพาะ ข.1)", "count": sum(g["type"] == "ข.1" for g in gates)},
        {"topic": "ในทางคู่ / นอกทางคู่", "ask": "ขอให้เติม", "count": len(gates)},
        {"topic": "รหัสสินทรัพย์", "ask": "ขอให้เติม", "count": sum(g["asset_id"] in (NO_DATA, NO_ASSET) for g in gates)},
    ]
    if coords:
        questions.append({"topic": "พิกัด", "ask": "พิกัดหรือ กม. ของเครื่องไหนผิด", "pairs": coords})

    return {
        "_source": SOURCE,
        "_sheet": SHEET,
        "_status": "ร่าง รอแขวงลำชียืนยัน",
        "khaeng": "ลำชี",
        "total": len(gates),
        "by_type": {t: sum(g["type"] == t for g in gates) for t in TYPES},
        "ton_compare": compare_tons(gates, unit),
        "warning_counts": {c: len(v) for c, v in by_code.items()},
        "questions_for_khaeng": questions,
        "gates": gates,
        "retired_total": len(retired),
        "retired": retired,
    }


def main() -> None:
    root = pathlib.Path(__file__).resolve().parent.parent
    units = json.loads((root / "data" / "units_all_tons.json").read_text(encoding="utf-8"))["units"]
    unit = next(u for u in units if u["name"] == "ลำชี")
    reg = build(root / SOURCE, unit)

    if reg["total"] != unit["total"] or reg["by_type"] != unit["by_type"]:
        raise SystemExit(f"ยอดไม่ตรงไฟล์เขตพื้นที่: {reg['by_type']} กับ {unit['by_type']}")

    out = root / "data" / "registry_lamchi.json"
    out.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"[OK] {out.name}: ใช้งาน {reg['total']} เครื่อง, ยกเลิก {reg['retired_total']} เครื่อง")
    print("     คำเตือน:", reg["warning_counts"])
    for q in reg["questions_for_khaeng"]:
        print("     -", q)
    for t in reg["ton_compare"]:
        print(f"     ตอน {t['ton']}: ทะเบียน {t['registry']} / ไฟล์เขตพื้นที่ {t['area_file']}")


if __name__ == "__main__":
    main()

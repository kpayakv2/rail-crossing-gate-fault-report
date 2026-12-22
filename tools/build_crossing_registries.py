#!/usr/bin/env python3
"""สร้างทะเบียนเครื่องกั้นร่าง 5 แขวง (ฉะเชิงเทรา ศรีราชา หัวหิน ทุ่งสง หาดใหญ่)
จากบัญชีทางผ่านการรถไฟแห่งประเทศไทย (สายตะวันออก และ สายใต้)
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
from typing import Any

import openpyxl

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import normalize_registry as nr
from build_lamchi_registry import NO_DATA, TYPES, compare_tons

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE_XLSX = ROOT / "data" / "source" / "บัญชีทางผ่าน" / "บัญชีทางผ่านการรถไฟแห่งประเทศไทย มกราคม.xlsx"
UNITS_JSON = ROOT / "data" / "units_all_tons.json"
CANONICAL_TYPE_SET = set(TYPES)

KHAENG_OUTPUTS: list[tuple[str, str, str]] = [
    ("ฉะเชิงเทรา", "สายตะวันออก", "registry_chachoengsao.json"),
    ("ศรีราชา", "สายตะวันออก", "registry_sriracha.json"),
    ("หัวหิน", "สายใต้", "registry_huahin.json"),
    ("ทุ่งสง", "สายใต้", "registry_thungsong.json"),
    ("หาดใหญ่", "สายใต้", "registry_hatyai.json"),
]

# แผนที่ช่วงแถวใน Excel -> (แขวง, ตอนตาม unit_ton.short_name, รหัสสาย/แขนง)
RANGE_RULES: dict[str, list[tuple[int, int, str, str, str]]] = {
    "สายตะวันออก": [
        (54, 74, "ฉะเชิงเทรา", "ฉะเชิงเทรา", "main_east"),
        (75, 82, "ฉะเชิงเทรา", "องครักษ์ ที่คลองสิบเก้า", "main_east"),
        (83, 154, "ฉะเชิงเทรา", "ปราจีนบุรี", "main_east"),
        (155, 198, "ฉะเชิงเทรา", "ปราจีนบุรี ที่อรัญประเทศ", "main_east"),
        (199, 215, "ฉะเชิงเทรา", "ปราจีนบุรี", "main_east_dup"),
        (216, 247, "ฉะเชิงเทรา", "ปราจีนบุรี ที่อรัญประเทศ", "main_east_dup"),
        (282, 339, "ฉะเชิงเทรา", "ฉะเชิงเทรา", "branch_sattahip"),
        (509, 529, "ฉะเชิงเทรา", "องครักษ์ ที่คลองสิบเก้า", "branch_k19"),
        (530, 551, "ฉะเชิงเทรา", "องครักษ์", "branch_k19"),
        (340, 372, "ศรีราชา", "ศรีราชา ที่ชลบุรี", "branch_sattahip"),
        (373, 390, "ศรีราชา", "ศรีราชา", "branch_sattahip"),
        (391, 434, "ศรีราชา", "พลูตาหลวง ที่บางละมุง", "branch_sattahip"),
        (435, 457, "ศรีราชา", "พลูตาหลวง", "branch_sattahip"),
        (459, 480, "ศรีราชา", "ศรีราชา", "branch_lcb"),
        (482, 507, "ศรีราชา", "พลูตาหลวง", "branch_mtp"),
    ],
    "สายใต้": [
        (124, 184, "หัวหิน", "เพชรบุรี", "main_south"),
        (185, 250, "หัวหิน", "หัวหิน", "main_south"),
        (251, 298, "หัวหิน", "ประจวบคีรีขันธ์", "main_south"),
        (299, 349, "หัวหิน", "บางสะพานใหญ่", "main_south"),
        (350, 401, "หัวหิน", "ชุมพร", "main_south"),
        (402, 451, "ทุ่งสง", "สุราษฎ์ธานี ที่ชุมพร", "main_south"),
        (452, 471, "ทุ่งสง", "สุราษฎ์ธานี ที่หลังสวน", "main_south"),
        (472, 495, "ทุ่งสง", "สุราษฎ์ธานี ที่ท่าชนะ", "main_south"),
        (496, 547, "ทุ่งสง", "สุราษฎ์ธานี", "main_south"),
        (548, 607, "ทุ่งสง", "ทุ่งสง ที่สุราษฎ์ธานี", "main_south"),
        (608, 671, "ทุ่งสง", "ทุ่งสง", "main_south"),
        (672, 695, "ทุ่งสง", "เขาชุมทอง ที่ทุ่งสง", "main_south"),
        (958, 1063, "ทุ่งสง", "เขาชุมทอง ที่ทุ่งสง", "branch_kantang"),
        (1487, 1523, "ทุ่งสง", "สุราษฎ์ธานี", "branch_kirirat"),
        (1525, 1565, "ทุ่งสง", "เขาชุมทอง ที่ทุ่งสง", "branch_nakhonsi"),
        (696, 746, "หาดใหญ่", "หาดใหญ่ ที่พัทลุง", "main_south"),
        (747, 812, "หาดใหญ่", "หาดใหญ่", "main_south"),
        (813, 867, "หาดใหญ่", "ยะลา", "main_south"),
        (868, 893, "หาดใหญ่", "รือเสาะ ที่ยะลา", "main_south"),
        (894, 920, "หาดใหญ่", "ยะลา ที่สุไหงโก-ลก", "main_south"),
        (922, 956, "หาดใหญ่", "หาดใหญ่", "branch_padang"),
    ],
}


def extract_gate_type(raw_type: Any) -> tuple[str | None, str | None]:
    """คืน (ชนิดมาตรฐานหรือ None, ป้ายเดิมถ้าเป็นทางลักผ่าน)"""
    s = nr.to_arabic(raw_type or "")
    s = re.sub(r"\s+", " ", s).strip()
    if s in CANONICAL_TYPE_SET:
        return s, None
    if "ทางลักผ่าน" in s:
        m = re.search(r"(ก\.[0-4]|ข\.[12])$", s)
        if m and m.group(1) in CANONICAL_TYPE_SET:
            return m.group(1), s
    return None, None


def parse_crossing_km(raw_km: Any) -> tuple[str, float] | None:
    """แปลง กม. ทั้งแบบ xxx+yyy.yy และตัวเลขเมตรล้วนเป็นรูปแบบมาตรฐาน"""
    s = nr.to_arabic(raw_km or "")
    s = re.sub(r"\s+", "", s)
    if not s or s == "-":
        return None
    if "+" in s:
        try:
            km, meters, _ = nr.normalize_km(s)
            return km, meters
        except ValueError:
            return None
    try:
        meters_val = float(s)
    except ValueError:
        return None
    if meters_val < 0:
        return None
    total_cents = round(meters_val * 100)
    km_part, rem_cents = divmod(total_cents, 100000)
    m_part = rem_cents / 100.0
    km, meters, _ = nr.normalize_km(f"{km_part}+{m_part:06.2f}")
    return km, meters


def parse_thailand_coords(raw_a: Any, raw_b: Any) -> tuple[float | None, float | None]:
    """ตรวจและสลับพิกัดให้อยู่ในช่วงประเทศไทย (lat 5..21, lon 97..106)"""
    nums: list[float] = []
    for raw in (raw_a, raw_b):
        s = nr.to_arabic(raw or "").replace(",", "")
        if not s or s == "-":
            continue
        try:
            v = float(s)
        except ValueError:
            continue
        if v != v:  # NaN
            continue
        nums.append(v)

    lat: float | None = None
    lon: float | None = None
    for v in nums:
        if 5.0 <= v <= 21.0 and lat is None:
            lat = round(v, 6)
        elif 97.0 <= v <= 106.0 and lon is None:
            lon = round(v, 6)
    if lat is None or lon is None:
        return None, None
    return lat, lon


def _clean_cell(val: Any) -> str:
    s = re.sub(r"\s+", " ", nr.to_arabic(val or "")).strip()
    return "" if s in ("", "-") else s


def _build_note(road: str, district: str, province: str, illegal_tag: str | None) -> str:
    parts = ["ตั้งต้นจากบัญชีทางผ่าน รฟท."]
    if illegal_tag:
        parts.append(illegal_tag)
    if road:
        parts.append(road)
    loc = " ".join(p for p in (district, province) if p)
    if loc:
        parts.append(loc)
    return " · ".join(parts)


def _match_range(sheet_name: str, row_num: int) -> tuple[str, str, str] | None:
    for r1, r2, khaeng, ton, branch in RANGE_RULES.get(sheet_name, []):
        if r1 <= row_num <= r2:
            return khaeng, ton, branch
    return None


def build_all(
    xlsx_path: pathlib.Path = SOURCE_XLSX,
    units_path: pathlib.Path = UNITS_JSON,
) -> dict[str, dict[str, Any]]:
    units_data = json.loads(units_path.read_text(encoding="utf-8"))["units"]
    unit_by_name = {u["name"]: u for u in units_data}

    collected: dict[str, list[dict[str, Any]]] = {k: [] for k, _, _ in KHAENG_OUTPUTS}
    east_main_kms: list[float] = []

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        for sheet_name in ("สายตะวันออก", "สายใต้"):
            ws = wb[sheet_name]
            for row_num, row in enumerate(ws.iter_rows(values_only=True), 1):
                if row_num <= 3:
                    continue
                matched = _match_range(sheet_name, row_num)
                if not matched:
                    continue
                khaeng, ton, branch = matched
                vals = list(row[:15]) + [None] * max(0, 15 - len(row[:15]))
                gate_type, illegal_tag = extract_gate_type(vals[8])
                if not gate_type:
                    continue
                km_parsed = parse_crossing_km(vals[4])
                if not km_parsed:
                    continue
                km, km_meters = km_parsed

                if branch == "main_east":
                    east_main_kms.append(km_meters)
                elif branch == "main_east_dup":
                    if any(abs(km_meters - m) <= 100.0 for m in east_main_kms):
                        continue

                between = _clean_cell(vals[2]) or NO_DATA
                road = _clean_cell(vals[3])
                posts = _clean_cell(vals[5]) or NO_DATA
                lat, lon = parse_thailand_coords(vals[6], vals[7])
                district = _clean_cell(vals[13])
                province = _clean_cell(vals[14])

                collected[khaeng].append({
                    "km": km,
                    "km_raw": _clean_cell(vals[4]) or km,
                    "km_meters": km_meters,
                    "khaeng": khaeng,
                    "line": sheet_name,
                    "branch": "main_east" if branch == "main_east_dup" else branch,
                    "ton": ton,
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
                    "note": _build_note(road, district, province, illegal_tag),
                    "source_row": row_num,
                })
    finally:
        wb.close()

    results: dict[str, dict[str, Any]] = {}
    for khaeng, sheet_name, _filename in KHAENG_OUTPUTS:
        gates = collected[khaeng]
        for idx, g in enumerate(gates, 1):
            g["seq"] = idx
        unit = unit_by_name[khaeng]
        by_type = {t: sum(1 for g in gates if g["type"] == t) for t in TYPES}
        ton_compare = compare_tons(gates, unit)
        results[khaeng] = {
            "_source": "data/source/บัญชีทางผ่าน/บัญชีทางผ่านการรถไฟแห่งประเทศไทย มกราคม.xlsx",
            "_sheet": sheet_name,
            "_status": f"ร่างจากบัญชีทางผ่าน รฟท. รอแขวง{khaeng}ยืนยัน",
            "khaeng": khaeng,
            "total": len(gates),
            "by_type": by_type,
            "area_file_total": unit["total"],
            "ton_compare": ton_compare,
            "gates": gates,
            "retired": [],
        }
    return results


def main() -> None:
    results = build_all()
    data_dir = ROOT / "data"
    for khaeng, _sheet, filename in KHAENG_OUTPUTS:
        reg = results[khaeng]
        out_path = data_dir / filename
        out_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(
            f"[OK] {filename}: {reg['total']} เครื่อง "
            f"(เขตพื้นที่ สส. {reg['area_file_total']}) | {reg['by_type']}"
        )


if __name__ == "__main__":
    main()

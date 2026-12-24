#!/usr/bin/env python3
"""สร้างทะเบียนเครื่องกั้นร่าง 5 แขวง (ฉะเชิงเทรา ศรีราชา หัวหิน ทุ่งสง หาดใหญ่)
จากบัญชีทางผ่านการรถไฟแห่งประเทศไทย (สายตะวันออก และ สายใต้)
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from collections import Counter
from typing import Any, Iterator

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
SOURCE_LABEL = "data/source/บัญชีทางผ่าน/บัญชีทางผ่านการรถไฟแห่งประเทศไทย มกราคม.xlsx"
UNITS_JSON = ROOT / "data" / "units_all_tons.json"
CANONICAL_TYPE_SET = set(TYPES)

KHAENG_OUTPUTS: list[tuple[str, str, str]] = [
    ("ฉะเชิงเทรา", "สายตะวันออก", "registry_chachoengsao.json"),
    ("ศรีราชา", "สายตะวันออก", "registry_sriracha.json"),
    ("หัวหิน", "สายใต้", "registry_huahin.json"),
    ("ทุ่งสง", "สายใต้", "registry_thungsong.json"),
    ("หาดใหญ่", "สายใต้", "registry_hatyai.json"),
]

# ช่อง "ในพื้นที่ สสญ." (คอลัมน์ P) คือตัวบอกแขวงของแต่ละแถว
KHAENG_COL = 15
KHAENG_BY_CELL = {
    "สสญ.ฉท.": "ฉะเชิงเทรา", "สสญ.ศช.": "ศรีราชา", "สสญ.หห.": "หัวหิน", "สสญ.ทส.": "ทุ่งสง",
    "สสญ.หใ.": "หาดใหญ่", "สสญ.อย.": "อยุธยา",
}

# แผนที่ช่วงแถวใน Excel -> (แขวง, ตอนตาม unit_ton.short_name, รหัสสาย/แขนง)
# ใช้หา "ตอน" กับแขนงเท่านั้น แขวงอ่านจากช่องแขวงของแถวเสมอ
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


def _ton_for_row(sheet_name: str, row_num: int, khaeng: str) -> tuple[str, str, bool]:
    """คืน (ตอน, แขนง, ไม่แน่ใจ) จากช่วงแถวของแขวงนั้น แถวนอกช่วงใช้ช่วงที่ใกล้ที่สุดและให้แขวงยืนยัน"""
    def gap(rule: tuple[int, int, str, str, str]) -> int:
        return max(rule[0] - row_num, row_num - rule[1], 0)

    rule = min((r for r in RANGE_RULES[sheet_name] if r[2] == khaeng), key=gap)
    return rule[3], rule[4], gap(rule) > 0


def read_ledger_rows(ws: Any, sheet_name: str) -> Iterator[dict[str, Any]]:
    """อ่านทุกแถวของบัญชีทางผ่านหนึ่งแผ่น แถวที่ไม่รู้แขวง ชนิด หรือ กม. ได้ค่า None ให้ผู้เรียกตัดสิน"""
    for row_num, row in enumerate(ws.iter_rows(values_only=True), 1):
        if row_num <= 3:
            continue
        vals = (list(row) + [None] * (KHAENG_COL + 1))[:KHAENG_COL + 1]
        gate_type, illegal_tag = extract_gate_type(vals[8])
        km_parsed = parse_crossing_km(vals[4])
        lat, lon = parse_thailand_coords(vals[6], vals[7])
        road = _clean_cell(vals[3])
        khaeng_cell = _clean_cell(vals[KHAENG_COL])
        yield {
            "khaeng_cell": khaeng_cell,
            "khaeng": KHAENG_BY_CELL.get(khaeng_cell),
            "type_cell": _clean_cell(vals[8]),
            "type": gate_type,
            "gate": {
                "km": km_parsed[0] if km_parsed else None,
                "km_raw": _clean_cell(vals[4]) or (km_parsed[0] if km_parsed else NO_DATA),
                "km_meters": km_parsed[1] if km_parsed else None,
                "khaeng": KHAENG_BY_CELL.get(khaeng_cell),
                "line": sheet_name,
                "between": _clean_cell(vals[2]) or NO_DATA,
                "road": road or NO_DATA,
                "type": gate_type,
                "system": NO_DATA,
                "brand": NO_DATA,
                "installer": NO_DATA,
                "double_track": NO_DATA,
                "open_date": NO_DATA,
                "date_warning": None,
                "owner": NO_DATA,
                "warranty": NO_DATA,
                "posts": _clean_cell(vals[5]) or NO_DATA,
                "lat": lat,
                "lon": lon,
                "note": _build_note(road, _clean_cell(vals[13]), _clean_cell(vals[14]), illegal_tag),
                "source_row": row_num,
            },
        }


def skipped_row(gate: dict[str, Any], reason: str) -> dict[str, Any]:
    """แถวที่มีชนิดเครื่องกั้นแต่ไม่ได้เข้าทะเบียน เก็บไว้ให้คนตรวจ"""
    return {k: gate[k] for k in ("line", "source_row", "km_raw", "between", "type")} | {"reason": reason}


def print_skipped(khaeng: str, skipped: list[dict[str, Any]]) -> None:
    for s in skipped:
        print(f"     [ข้าม] {khaeng} {s['line']} แถว {s['source_row']} กม.{s['km_raw']} {s['type']}: {s['reason']}")


def build_all(
    xlsx_path: pathlib.Path = SOURCE_XLSX,
    units_path: pathlib.Path = UNITS_JSON,
) -> dict[str, dict[str, Any]]:
    units_data = json.loads(units_path.read_text(encoding="utf-8"))["units"]
    unit_by_name = {u["name"]: u for u in units_data}

    collected: dict[str, list[dict[str, Any]]] = {k: [] for k, _, _ in KHAENG_OUTPUTS}
    skipped: dict[str, list[dict[str, Any]]] = {k: [] for k in collected}
    not_gate: dict[str, Counter[str]] = {k: Counter() for k in collected}
    other_units: dict[str, Counter[str]] = {"สายตะวันออก": Counter(), "สายใต้": Counter()}
    east_main: list[tuple[float, int]] = []

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        for sheet_name in other_units:
            for r in read_ledger_rows(wb[sheet_name], sheet_name):
                g, khaeng = r["gate"], r["khaeng"]
                row_num = g["source_row"]
                if khaeng not in collected:
                    if r["type"] and not r["khaeng_cell"]:
                        # ไม่รู้แขวง จึงแจ้งไว้กับแขวงของช่วงแถวที่ใกล้ที่สุดให้คนตรวจ
                        near = min(RANGE_RULES[sheet_name], key=lambda x: max(x[0] - row_num, row_num - x[1], 0))[2]
                        skipped[near].append(skipped_row(g, "ช่องแขวงในบัญชีว่าง"))
                    elif r["type"]:
                        other_units[sheet_name][r["khaeng_cell"]] += 1
                    continue
                if not r["type"]:
                    not_gate[khaeng][r["type_cell"] or "ช่องชนิดว่าง"] += 1
                    continue
                if g["km"] is None:
                    skipped[khaeng].append(skipped_row(g, "อ่าน กม. ไม่ออก"))
                    continue
                ton, branch, uncertain = _ton_for_row(sheet_name, row_num, khaeng)
                if branch == "main_east":
                    east_main.append((g["km_meters"], row_num))
                elif branch == "main_east_dup":
                    same = next((n for m, n in east_main if abs(g["km_meters"] - m) <= 100.0), None)
                    if same:
                        skipped[khaeng].append(skipped_row(g, f"ซ้ำกับแถว {same} (ห่างกันไม่เกิน 100 ม.)"))
                        continue
                    branch = "main_east"
                collected[khaeng].append({**g, "branch": branch, "ton": ton, "ton_uncertain": uncertain})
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
            "_source": SOURCE_LABEL,
            "_sheet": sheet_name,
            "_status": f"ร่างจากบัญชีทางผ่าน รฟท. รอแขวง{khaeng}ยืนยัน",
            "khaeng": khaeng,
            "total": len(gates),
            "by_type": by_type,
            "area_file_total": unit["total"],
            "ton_compare": ton_compare,
            "gates": gates,
            "retired": [],
            "skipped": skipped[khaeng],
            "not_gate_rows": dict(not_gate[khaeng]),
            "other_unit_rows": dict(other_units[sheet_name]),
        }
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="สร้างทะเบียนร่าง 5 แขวงจากบัญชีทางผ่าน")
    parser.add_argument("--xlsx", type=pathlib.Path, default=SOURCE_XLSX, help="ไฟล์บัญชีทางผ่าน (ไม่อยู่ในรีโป)")
    results = build_all(parser.parse_args().xlsx)
    data_dir = ROOT / "data"
    for khaeng, _sheet, filename in KHAENG_OUTPUTS:
        reg = results[khaeng]
        out_path = data_dir / filename
        out_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(
            f"[OK] {filename}: {reg['total']} เครื่อง "
            f"(เขตพื้นที่ สส. {reg['area_file_total']}) | {reg['by_type']}"
        )
        print_skipped(khaeng, reg["skipped"])
        print(f"     [ไม่ใช่เครื่องกั้น] {reg['not_gate_rows']}")
        print(f"     [แถวของหน่วยอื่นใน{_sheet}] {reg['other_unit_rows']}")
        for g in reg["gates"]:
            if g["ton_uncertain"]:
                print(f"     [ตรวจตอน] แถว {g['source_row']} กม.{g['km']} อยู่นอกช่วงแถวที่รู้ ใส่ตอน{g['ton']}ตามแถวใกล้เคียง")
        for t in reg["ton_compare"]:
            if t["registry"] != t["area_file"]:
                print(f"     [ยอดต่าง] ตอน{t['ton']}: บัญชีทางผ่าน {t['registry']} / ไฟล์เขตพื้นที่ {t['area_file']}")
    print("ต่อไปให้รัน python tools/gate_codes.py เพื่อออกรหัสให้เครื่องใหม่")


if __name__ == "__main__":
    main()

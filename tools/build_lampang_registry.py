#!/usr/bin/env python3
"""สร้างทะเบียนเครื่องกั้นของแขวงลำปาง (data/registry_lampang.json) จาก Excel ของแขวง

ใช้ชีตแรก (Update 29.6.69) และเทียบรายชื่อกับชีตวันที่ 30.6.69 และ 9.3.69
หลัก: ไม่เดาค่า จุดที่ไม่แน่ใจเก็บค่าเดิมไว้และใส่คำเตือนให้แขวงยืนยัน
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
from typing import Any

import openpyxl

import normalize_registry as nr
from build_lamchi_registry import NO_DATA, TYPES, check_coordinates, clean, compare_tons
from build_nakhonsawan_registry import posts_mismatch

SOURCE = "data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ลป.xlsx"
SHEET = "ทะเบียนข้อมูลอุปกรณ์ทั้งหมดที่ท"
NEWER_SHEET = "คัดให้ วสญ.1 30.6.69"
OLDER_SHEET = "ให้พี่หนึงเข้าสอบ9.3.69"
CANCELLED_SHEET = "24.3.68 ทั้งหมด+ชุดกุญแจ"  # ชีตล่าสุดที่หมายเหตุเขียนว่ายกเลิก
K1_SHEET = "8.6.64แยก ก.1"

HEADS = {3: "ลำดับ เครื่องกั้นฯ", 8: "ระหว่างสถานี", 9: "ศูนย์กลางทางผ่าน และสถานี", 10: "ระหว่าง เสาโทรเลข",
         12: "ลองติจูด", 13: "ละติจูด", 15: "ประเภท ทางผ่าน", 28: "ประเภทเครื่องกั้น", 51: "บริษัท",
         52: "ยี่ห้อ (รีเลย์, นับล้อ)", 63: "สถานะประกัน", 64: "หมายเหตุ"}
SUBHEADS = {31: "ข.๑ Track Circuit (ไฟตอน)", 32: "ข.๑ Axle Counter (นับล้อ)", 49: "นายตรวจสาย (ตอน)",
            55: "คำสั่ง ดร.", 56: "ให้เริ่มใช้ ตั้งแต่ วัน/เดือน/ปี"}
# ชื่อสถานีที่สะกดต่างจากแถวอื่นในชีตเดียวกัน
ODD_SPELLING = {"ห้วยไร้": "ห้วยไร่", "แม่จ่าง": "แม่จาง"}
DAYS = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
SHORT_MONTHS = ["มค", "กพ", "มีค", "เมย", "พค", "มิย", "กค", "สค", "กย", "ตค", "พย", "ธค"]


def read_date(v: Any) -> tuple[str, str | None]:
    """ชีตนี้เก็บปีเป็น พ.ศ. อยู่แล้ว (เช่น 2560) จึงแสดงตามนั้น"""
    if v is None or clean(v) == NO_DATA:
        return NO_DATA, "Excel ไม่มีวันเปิดใช้"
    if isinstance(v, (dt.datetime, dt.date)):
        if v.year < 2400:
            return f"{v.day:02d}/{v.month:02d}/{v.year}", f"ปี {v.year} ไม่ใช่ พ.ศ."
        return f"{v.day:02d}/{v.month:02d}/{v.year}", None
    s = clean(v)
    m = re.fullmatch(r"(\d{1,2})\s*([ก-๙.]+?)\.?\s*(\d{4})", s)
    month = m.group(2).replace(".", "") if m else ""
    if not m or month not in SHORT_MONTHS:
        return s, f"อ่านวันที่ไม่ออก: '{s}'"
    if int(m.group(1)) > DAYS[SHORT_MONTHS.index(month)]:
        return s, f"วันที่ '{s}' ไม่มีจริง"
    return s, None


def check_heads(ws: Any) -> None:
    for rows, heads in (((1,), HEADS), ((2, 3), SUBHEADS)):
        for col, want in heads.items():
            got = [clean(ws.cell(r, col).value) for r in rows]
            if want not in got:
                raise ValueError(f"หัวตารางคอลัมน์ {col}: คาดว่า '{want}' แต่พบ {got}")


def sheet_kms(ws: Any) -> dict[str, str]:
    """กม. -> ชนิด ของชีตอื่น หาคอลัมน์จากหัวตาราง"""
    cols: dict[str, int] = {}
    for r in range(1, 4):
        for c in range(1, ws.max_column + 1):
            cols.setdefault(clean(ws.cell(r, c).value), c)
    km_col = next(c for h, c in cols.items() if h.startswith("ศูนย์กลาง"))
    type_col = next(c for h, c in cols.items() if h.startswith("ประเภทเครื่องกั้น"))
    out = {}
    for r in range(2, ws.max_row + 1):
        if clean(ws.cell(r, type_col).value) in TYPES:
            out[nr.normalize_km(ws.cell(r, km_col).value)[0]] = clean(ws.cell(r, type_col).value)
    return out


def build_gate(ws: Any, r: int) -> dict[str, Any]:
    def val(c: int) -> Any:
        return ws.cell(r, c).value

    km, meters, _ = nr.normalize_km(val(9))
    between, posts, gtype = clean(val(8)), clean(val(10)), clean(val(28))
    open_text, open_warning = read_date(val(56))
    repaired = val(60)
    repair_text = NO_DATA if repaired is None else read_date(repaired)[0]
    crossing_type = clean(val(15))
    axle, track = bool(val(32)), bool(val(31))
    if axle and track:
        raise ValueError(f"แถว {r} ติ๊กทั้งนับล้อและไฟตอน")

    warnings = []
    if open_warning:
        warnings.append({"code": "วันเปิดใช้", "text": open_warning})
    if crossing_type != gtype:
        warnings.append({"code": "ชนิด", "text": f"ช่องประเภททางผ่านเขียน '{crossing_type}' แต่ประเภทเครื่องกั้นเขียน '{gtype}'"})
    for odd, usual in ODD_SPELLING.items():
        if odd in between:
            warnings.append({"code": "ชื่อสถานี", "text": f"เขียน '{odd}' แถวอื่นเขียน '{usual}'"})
    if posts_mismatch(km, posts):
        warnings.append({"code": "เสาโทรเลข", "text": f"กม. {km} แต่เสาโทรเลขเขียน {posts}"})
    if isinstance(val(56), dt.datetime) and isinstance(repaired, dt.datetime) and repaired < val(56):
        warnings.append({"code": "วันขัดกัน", "text": f"วันซ่อม ({repair_text}) มาก่อนวันเปิดใช้ ({open_text})"})

    return {
        "seq": int(val(3)),
        "source_row": r,
        "km": km,
        "km_raw": str(val(9)),
        "km_meters": meters,
        "khaeng": "ลำปาง",
        "ton": clean(val(49)),
        "between": between,
        "type": gtype,
        "system": "นับล้อ" if axle else "วงจรไฟตอน" if track else NO_DATA,
        "brand": clean(val(52)),
        "installer": clean(val(51)),
        "double_track": NO_DATA,  # Excel ไม่มีคอลัมน์ทางคู่
        "open_date": open_text,
        "date_warning": open_warning,
        "open_order": clean(val(55)) if not isinstance(val(55), dt.datetime) else NO_DATA,
        "last_repair": repair_text,
        "last_repair_by": clean(val(62)),
        "owner": NO_DATA,
        "warranty": NO_DATA,  # ช่องสถานะประกันใน Excel กรอกเฉพาะเครื่องที่เคยซ่อม จึงแยกไว้ช่องถัดไป
        "repair_warranty_status": clean(val(63)),
        "project": clean(val(54)),
        "note": clean(val(64)),
        "posts": posts,
        "lat": float(val(12)),  # หัวคอลัมน์ใน Excel สลับกัน
        "lon": float(val(13)),
        "road": clean(val(7)),
        "width": clean(val(11)),
        "surface": clean(val(18)),
        "district": clean(val(20)),
        "province": clean(val(21)),
        "status_box": clean(val(50)),
        "linked_gates": clean(val(48)),
        "warnings": warnings,
    }


def cancelled_gates(wb: Any, active_kms: set[str]) -> list[dict[str, Any]]:
    """เครื่องที่หมายเหตุเขียนว่ายกเลิก ชีตหลักไม่ให้ลำดับแล้ว จึงอ่านจากชีต 24.3.68"""
    ws = wb[CANCELLED_SHEET]
    if clean(ws.cell(1, 41).value) != "หมายเหตุ" or not clean(ws.cell(1, 6).value).startswith("ศูนย์กลาง"):
        raise ValueError(f"หัวตารางชีต {CANCELLED_SHEET} เปลี่ยนไป")
    k1 = {str(wb[K1_SHEET].cell(r, 4).value).removeprefix("กม.").strip() for r in range(4, wb[K1_SHEET].max_row + 1)}
    out = []
    for r in range(4, ws.max_row + 1):
        note = clean(ws.cell(r, 41).value)
        if "ยกเลิก" not in note:
            continue
        raw_km = str(ws.cell(r, 6).value)
        km, meters, _ = nr.normalize_km(raw_km.removeprefix("กม."))
        if km in active_kms:
            continue
        open_text, open_warning = read_date(ws.cell(r, 38).value)
        lat, lon = ws.cell(r, 9).value, ws.cell(r, 10).value
        out.append({
            "seq": None,
            "source_sheet": CANCELLED_SHEET,
            "source_row": r,
            "km": km,
            "km_raw": raw_km,
            "km_meters": meters,
            "khaeng": "ลำปาง",
            "ton": clean(ws.cell(r, 32).value),
            "between": clean(ws.cell(r, 5).value),
            "type": "ก.1" if km in k1 else NO_DATA,
            "system": NO_DATA,
            "brand": clean(ws.cell(r, 35).value),
            "installer": clean(ws.cell(r, 34).value),
            "double_track": NO_DATA,
            "open_date": open_text,
            "date_warning": open_warning,
            "owner": NO_DATA,
            "warranty": NO_DATA,
            "note": note,
            "posts": clean(ws.cell(r, 7).value),
            "lat": float(lat) if lat else None,
            "lon": float(lon) if lon else None,
            "road": clean(ws.cell(r, 4).value),
        })
    return out


def build(xlsx: pathlib.Path, unit: dict[str, Any]) -> dict[str, Any]:
    wb = openpyxl.load_workbook(xlsx, data_only=True)
    ws = wb[SHEET]
    check_heads(ws)
    rows = [r for r in range(4, ws.max_row + 1) if isinstance(ws.cell(r, 3).value, (int, float))]
    gates = [build_gate(ws, r) for r in rows]
    if {g["type"] for g in gates} - set(TYPES):
        raise ValueError("มีชนิดที่ไม่รู้จัก")
    if len({g["km"] for g in gates}) != len(gates):
        raise ValueError("มี กม. ซ้ำ")
    if {g["ton"] for g in gates} != {t["short_name"] for t in unit["tons"]}:
        raise ValueError("ชื่อตอนไม่ตรงไฟล์เขตพื้นที่")

    kms = {g["km"] for g in gates}
    newer, older = set(sheet_kms(wb[NEWER_SHEET])), set(sheet_kms(wb[OLDER_SHEET]))
    moved = {"main_only": sorted(kms - newer), "newer_only": sorted(newer - kms)}
    added = sorted(kms - older)

    retired = cancelled_gates(wb, kms)

    codes = ["วันเปิดใช้", "ชนิด", "ชื่อสถานี", "เสาโทรเลข", "วันขัดกัน"]
    by_code = {c: [g["km"] for g in gates if any(w["code"] == c for w in g["warnings"])] for c in codes}
    tons = compare_tons(gates, unit)
    more = [t for t in tons if t["registry"] != t["area_file"]]
    coords = check_coordinates(gates)
    lampang_k1 = [g["km"] for g in gates if g["ton"] == "ลำปาง" and g["type"] == "ก.1"]

    questions = [
        {"topic": "ยอดรวม", "ask": f"ทะเบียนมี {len(gates)} เครื่อง ไฟล์เขตพื้นที่มี {unit['total']} ยอดไหนถูก",
         "tons": [{"ton": t["ton"], "registry": t["registry"], "area_file": t["area_file"]} for t in more]},
        {"topic": "เครื่องที่เพิ่มหลัง 9.3.69", "ask": "สามเครื่องนี้ใช้งานแล้วหรือยัง เปิดใช้วันไหน", "km": added},
        {"topic": "ตอนลำปาง ก.1", "ask": "ไฟล์เขตพื้นที่มี ก.1 เครื่องเดียว เครื่องไหนเพิ่มมา", "km": lampang_k1},
        {"topic": "กม. ที่ขยับ", "ask": "กม. ไหนคือค่าปัจจุบัน (ชีต 29.6.69 กับชีต 30.6.69)",
         "km": moved["main_only"], "newer_sheet_km": moved["newer_only"]},
        {"topic": "วันเปิดใช้", "ask": "ขอวันเปิดใช้ที่ถูกต้อง", "km": by_code["วันเปิดใช้"]},
        {"topic": "ชื่อสถานี", "ask": "ชื่อที่ถูกคืออะไร", "km": by_code["ชื่อสถานี"]},
        {"topic": "ชนิด", "ask": "ช่องประเภททางผ่านว่าง ใช้ชนิดเดียวกับประเภทเครื่องกั้นใช่หรือไม่", "km": by_code["ชนิด"]},
        {"topic": "ผู้ติดตั้ง", "ask": "คอลัมน์ 'บริษัท' คือผู้ติดตั้งใช่หรือไม่",
         "count": sum(g["installer"] != NO_DATA for g in gates)},
        {"topic": "ยี่ห้อ", "ask": "ขอยี่ห้อของเครื่อง ข.1 ที่ว่าง",
         "count": sum(g["type"] == "ข.1" and g["brand"] == NO_DATA for g in gates)},
        {"topic": "ในทางคู่ / นอกทางคู่ ผู้ดูแล ประกันอุปกรณ์", "ask": "Excel ไม่มีคอลัมน์เหล่านี้ ขอให้เติม", "count": len(gates)},
    ]
    for code, ask in (("เสาโทรเลข", "กม. หรือเลขเสาโทรเลข ค่าไหนผิด"), ("วันขัดกัน", "วันเปิดใช้หรือวันซ่อม วันไหนผิด")):
        if by_code[code]:
            questions.append({"topic": code, "ask": ask, "km": by_code[code]})
    if coords:
        questions.append({"topic": "พิกัด", "ask": "พิกัดหรือ กม. ของเครื่องไหนผิด", "pairs": coords})

    return {
        "_source": SOURCE,
        "_sheet": SHEET,
        "_status": "ร่าง รอแขวงลำปางยืนยัน",
        "khaeng": "ลำปาง",
        "total": len(gates),
        "by_type": {t: sum(g["type"] == t for g in gates) for t in TYPES},
        "area_file_total": unit["total"],
        "ton_compare": tons,
        "warning_counts": {c: len(v) for c, v in by_code.items()},
        "questions_for_khaeng": questions,
        "gates": gates,
        "retired_total": len(retired),
        "retired": retired,
    }


def main() -> None:
    root = pathlib.Path(__file__).resolve().parent.parent
    units = json.loads((root / "data" / "units_all_tons.json").read_text(encoding="utf-8"))["units"]
    reg = build(root / SOURCE, next(u for u in units if u["name"] == "ลำปาง"))
    out = root / "data" / "registry_lampang.json"
    out.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"[OK] {out.name}: {reg['total']} เครื่อง / ไฟล์เขตพื้นที่ {reg['area_file_total']}", reg["by_type"])
    for q in reg["questions_for_khaeng"]:
        print("     -", q)
    for t in reg["ton_compare"]:
        print(f"     ตอน {t['ton']}: ทะเบียน {t['registry']} / ไฟล์เขตพื้นที่ {t['area_file']}")


if __name__ == "__main__":
    main()

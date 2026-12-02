#!/usr/bin/env python3
"""สร้างทะเบียนเครื่องกั้นของแขวงนครสวรรค์ (data/registry_nakhonsawan.json) จาก Excel ของแขวง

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
from build_lamchi_registry import NO_DATA, TYPES, clean, compare_tons, show_date

SOURCE = "data/source/ข้อมูลเครื่องกั้นถนน-สสญ.นว.xlsx"
SHEET = "Sheet1"
CANCELLED = "ยกเลิกทางผ่าน"
TRIAL = "อยู่ระหว่างทดลองใช้งาน"
REBUILD = "อยู่ระหว่างก่อสร้างใหม่"

# ชื่อตอนใน Excel -> ชื่อตอนใน units_all_tons.json
TON_MAP = {
    "ช่องแค": "ช่องแค",
    "นครสวรรค์": "นครสวรรค์",
    "ตะพานหิน": "นครสวรรค์ ที่ตะพานหิน",
    "พิษณุโลก": "พิษณุโลก",
    "บ้านดารา": "พิษณุโลก ที่ชุมทางบ้านดารา",
}
HEADS = {1: "ลำดับที่", 2: "ระหว่างสถานี", 3: "ศูนย์กลางถนน", 4: "ระหว่าง เสาโทรเลข", 5: "ประเภท",
         9: "เขตรับผิดชอบ", 10: "เปิดใช้งาน", 11: "ซ่อมปรับปรุงล่าสุด", 12: "สถานะปัจจุบัน", 15: "หมายเหตุ"}
SUBHEADS = {6: "นับล้อ", 7: "ไฟตอน", 8: "ยี่ห้อ", 12: "ในโครงการทางคู่", 13: "นอกโครงการทางคู่", 14: "ระบบ"}


def posts_mismatch(km: str, posts: str) -> bool:
    """กม. กับเลขหลักเสาโทรเลขควรขึ้นต้นด้วยเลขเดียวกัน"""
    m = re.match(r"(\d+)", posts)
    return bool(m) and int(m.group(1)) != int(km.split("+")[0])


def check_heads(ws: Any) -> None:
    for row, heads in ((3, HEADS), (4, SUBHEADS)):
        for col, want in heads.items():
            got = clean(ws.cell(row, col).value)
            if got != want:
                raise ValueError(f"หัวตารางแถว {row} คอลัมน์ {col}: คาดว่า '{want}' แต่พบ '{got}'")


def build_gate(ws: Any, r: int, line: str) -> dict[str, Any]:
    v = {c: ws.cell(r, c).value for c in range(1, 16)}
    km, meters, _ = nr.normalize_km(v[3])
    opened, repaired = v[10], v[11]
    if clean(opened) == "ไม่มี":
        open_text, open_warning = NO_DATA, None
    else:
        open_text, open_warning = nr.validate_open_date(opened)
    repair_text, repair_warning = show_date(repaired)
    posts, status, note = clean(v[4]), clean(v[14]), clean(v[15])
    ton_raw = clean(v[9])

    warnings = []
    if open_warning:
        warnings.append({"code": "วันเปิดใช้", "text": open_warning})
    if open_text == NO_DATA:
        warnings.append({"code": "ไม่มีวันเปิดใช้", "text": "Excel ไม่มีวันเปิดใช้"})
    if repair_warning:
        warnings.append({"code": "วันซ่อมล่าสุด", "text": repair_warning})
    if posts_mismatch(km, posts):
        warnings.append({"code": "เสาโทรเลข", "text": f"กม. {km} แต่เสาโทรเลขเขียน {posts}"})
    if status == NO_DATA:
        warnings.append({"code": "สถานะ", "text": "Excel ไม่ระบุว่าปกติหรือปิดระบบ"})

    axle, track = bool(v[6]), bool(v[7])
    if axle and track:
        raise ValueError(f"แถว {r} ติ๊กทั้งนับล้อและไฟตอน")
    inside, outside = bool(v[12]), bool(v[13])
    if inside == outside:
        raise ValueError(f"แถว {r} ติ๊กในและนอกทางคู่ไม่ถูกต้อง")
    planned = re.search(r"เป็น ([กข]\.\d)", note)

    return {
        "seq": int(v[1]),
        "source_row": r,
        "km": km,
        "km_raw": str(v[3]),
        "km_meters": meters,
        "khaeng": "นครสวรรค์",
        "line": line,
        "ton": TON_MAP[ton_raw],
        "ton_raw": ton_raw,
        "between": clean(v[2]),
        "type": clean(v[5]),
        "planned_type": planned.group(1) if planned else NO_DATA,
        "system": "นับล้อ" if axle else "วงจรไฟตอน" if track else NO_DATA,
        "brand": clean(v[8]),
        "installer": NO_DATA,  # Excel ไม่มีคอลัมน์ผู้ติดตั้ง
        "double_track": "ในทางคู่" if inside else "นอกทางคู่",
        "system_status": status,
        "open_date": open_text,
        "open_date_raw": opened.date().isoformat() if isinstance(opened, dt.datetime) else clean(opened),
        "date_warning": open_warning,
        "last_repair": repair_text,
        "owner": NO_DATA,
        "warranty": NO_DATA,
        "note": note,
        "posts": posts,
        "lat": None,  # Excel ไม่มีพิกัด
        "lon": None,
        "warnings": warnings,
    }


def read_gates(wb: Any) -> list[dict[str, Any]]:
    ws = wb[SHEET]
    check_heads(ws)
    line, out = "สายเหนือ", []
    for r in range(5, ws.max_row + 1):
        first = ws.cell(r, 1).value
        if isinstance(first, (int, float)):
            out.append(build_gate(ws, r, line))
        elif first and str(first).startswith("ทางแยก"):
            line = clean(first)
    return out


def build(xlsx: pathlib.Path, unit: dict[str, Any]) -> dict[str, Any]:
    everything = read_gates(openpyxl.load_workbook(xlsx, data_only=True))
    gates = [g for g in everything if g["note"] != CANCELLED]
    retired = [g for g in everything if g["note"] == CANCELLED]
    if {g["type"] for g in everything} - set(TYPES):
        raise ValueError("มีชนิดที่ไม่รู้จัก")
    if len({(g["line"], g["km"]) for g in everything}) != len(everything):
        raise ValueError("มี กม. ซ้ำในสายเดียวกัน")

    def kms(test: Any) -> list[str]:
        return [g["km"] for g in gates if test(g)]

    def with_code(code: str) -> list[str]:
        return kms(lambda g: any(w["code"] == code for w in g["warnings"]))

    codes = ["วันเปิดใช้", "ไม่มีวันเปิดใช้", "วันซ่อมล่าสุด", "เสาโทรเลข", "สถานะ"]
    by_code = {c: with_code(c) for c in codes}
    rebuild = kms(lambda g: g["note"].startswith(REBUILD))
    tons = compare_tons(gates, unit)
    more = [t for t in tons if t["registry"] != t["area_file"]]

    questions = [
        {"topic": "ยอดรวม", "ask": f"ทะเบียนมี {len(gates)} เครื่อง ไฟล์เขตพื้นที่มี {unit['total']} ยอดไหนถูก",
         "tons": [{"ton": t["ton"], "registry": t["registry"], "area_file": t["area_file"]} for t in more]},
        {"topic": "ทดลองใช้งาน", "ask": "เครื่องที่ทดลองใช้งานนับเป็นเครื่องของแขวงแล้วหรือยัง",
         "km": kms(lambda g: g["note"] == TRIAL)},
        {"topic": "รอสร้างใหม่", "ask": "ระหว่างปิดระบบ ให้นับเป็นเครื่องของแขวงหรือไม่", "km": rebuild},
        {"topic": "สถานะ", "ask": "เครื่องนี้ใช้งานแล้วหรือยัง (หมายเหตุว่าทางลักผ่าน ก่อสร้าง ก.1)", "km": by_code["สถานะ"]},
        {"topic": "ชนิด", "ask": "สร้างใหม่เป็น ก.1 แล้วหรือยัง (ทะเบียนยังใส่ชนิดเดิม)",
         "km": kms(lambda g: g["planned_type"] != NO_DATA)},
        {"topic": "วันเปิดใช้ 2 ต.ค. 57 กับ 2 ต.ค. 67", "ask": "วันเดือนเดียวกันห่าง 10 ปีพอดี พิมพ์ปีผิดหรือไม่ (รายชื่อคือปี 67)",
         "km": kms(lambda g: g["open_date"] == "2 ต.ค. 67")},
        {"topic": "วันเปิดใช้มีแค่ปี", "ask": "ขอวันและเดือน", "km": by_code["วันเปิดใช้"]},
        {"topic": "ไม่มีวันเปิดใช้", "ask": "ขอวันเปิดใช้", "km": by_code["ไม่มีวันเปิดใช้"]},
        {"topic": "วันซ่อมล่าสุด", "ask": "ปีสองหลัก 63 คือ พ.ศ. 2563 ใช่หรือไม่", "km": by_code["วันซ่อมล่าสุด"]},
        {"topic": "เสาโทรเลข", "ask": "กม. หรือเลขเสาโทรเลข ค่าไหนผิด", "km": by_code["เสาโทรเลข"]},
        {"topic": "ยี่ห้อ", "ask": "ขอยี่ห้อของเครื่อง ข.1 ที่ว่าง",
         "count": len(kms(lambda g: g["type"] == "ข.1" and g["brand"] == NO_DATA))},
        {"topic": "ผู้ติดตั้ง ผู้ดูแล ประกัน พิกัด", "ask": "Excel ไม่มีคอลัมน์เหล่านี้ ขอให้เติม", "count": len(gates)},
    ]
    return {
        "_source": SOURCE,
        "_sheet": SHEET,
        "_status": "ร่าง รอแขวงนครสวรรค์ยืนยัน",
        "khaeng": "นครสวรรค์",
        "total": len(gates),
        "by_type": {t: sum(g["type"] == t for g in gates) for t in TYPES},
        "by_status": {s: len(kms(lambda g, s=s: g["system_status"] == s)) for s in ["ปกติ", "ปิดระบบ", NO_DATA]},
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
    reg = build(root / SOURCE, next(u for u in units if u["name"] == "นครสวรรค์"))
    out = root / "data" / "registry_nakhonsawan.json"
    out.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"[OK] {out.name}: {reg['total']} เครื่อง {reg['by_status']}, ยกเลิก {reg['retired_total']} เครื่อง")
    print(f"     ไฟล์เขตพื้นที่: {reg['area_file_total']} เครื่อง", reg["by_type"])
    for q in reg["questions_for_khaeng"]:
        print("     -", q)
    for t in reg["ton_compare"]:
        print(f"     ตอน {t['ton']}: ทะเบียน {t['registry']} / ไฟล์เขตพื้นที่ {t['area_file']}")


if __name__ == "__main__":
    main()

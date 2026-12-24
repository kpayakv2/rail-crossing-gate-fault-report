#!/usr/bin/env python3
"""สร้างทะเบียนเครื่องกั้นของแขวงแก่งคอย (data/registry_kaengkhoi.json)

ที่มาคือ PDF ของแขวง แต่อ่านจากฉบับ Markdown ที่จัดตารางจาก PDF นั้น
(ชุดทดสอบเทียบ กม. วันที่ และตัวเลขกับ PDF อีกครั้ง)
หลัก: ไม่เดาค่า จุดที่ไม่แน่ใจเก็บค่าเดิมไว้และใส่คำเตือนให้แขวงยืนยัน
"""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any

import normalize_registry as nr
from build_lamchi_registry import MONTHS, NO_DATA, TYPES, clean, compare_tons

SOURCE = "data/source/ข้อมูลเครื่องกั้นถนน ในเขตพื้นที่รับผิดช.pdf"
TABLE = "docs/markdown/ข้อมูลเครื่องกั้นถนน ในเขตพื้นที่รับผิดช.pdf.md"
HEADS = ["ลำดับที่", "ทางตัดผ่าน (กม.)", "ระหว่างสถานี", "ประเภทเครื่องกั้นถนน", "ระบบ (ช่องซ้าย)", "ระบบ (ช่องขวา)",
         "ยี่ห้อ", "บริษัทที่ติดตั้ง", "ตอนบำรุงรักษา", "เปิดใช้งาน", "วันที่ปรับปรุง", "ระยะประกัน", "หมายเหตุ", "นอกทางคู่", "ในทางคู่"]
NOT_GATES = ("ไฟกระพริบ", "ป้ายจราจร")  # ไม่ใช่ชนิดเครื่องกั้นตาม CONTEXT.md
TONS = ("แก่งคอย", "ปากช่อง", "นครราชสีมา")
PROJECT = "อยู่ในระหว่างดำเนินการ"
TRIAL = "ทดลองใช้"
UNFINISHED = "ไม่เสร็จ"


def read_rows(table: pathlib.Path) -> list[list[str]]:
    lines = [l for l in table.read_text(encoding="utf-8").splitlines() if l.startswith("|")]
    rows = [[c.strip() for c in l.strip()[1:-1].split("|")] for l in lines]
    if rows[0] != HEADS:
        raise ValueError("หัวตารางไม่ตรงที่คาดไว้")
    for r in rows[2:]:
        if len(r) != len(HEADS):
            raise ValueError(f"จำนวนช่องไม่ครบ: {r}")
    return rows[2:]


def date_key(text: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"(\d{1,2}) (\S+) (\d{4})", text)
    return (int(m[3]), MONTHS.index(m[2]) + 1, int(m[1])) if m and m[2] in MONTHS else None


def build_gate(r: list[str]) -> dict[str, Any]:
    v = [clean(x) for x in r]
    km, meters, _ = nr.normalize_km(r[1])
    note, kind = v[12], v[3]
    open_text, open_warning = (NO_DATA, None) if v[9] == NO_DATA else nr.validate_open_date(v[9])
    improved, improved_warning = (NO_DATA, None) if v[10] == NO_DATA else nr.validate_open_date(v[10])
    system = " และ ".join(x for x in (v[4], v[5]) if x != NO_DATA) or NO_DATA
    if (r[13] == "√") == (r[14] == "√"):
        raise ValueError(f"กม. {km} ติ๊กในและนอกทางคู่ไม่ถูกต้อง")

    warnings = []

    def warn(code: str, text: str) -> None:
        warnings.append({"code": code, "text": text})

    if open_warning:
        warn("วันเปิดใช้", open_warning)
    if open_text == NO_DATA and kind in TYPES:
        warn("ไม่มีวันเปิดใช้", "PDF ไม่มีวันเปิดใช้")
    if improved_warning:
        warn("วันที่ปรับปรุง", improved_warning)
    a, b = date_key(open_text), date_key(improved)
    if a and b and b < a:
        warn("วันขัดกัน", f"ปรับปรุง {improved} ก่อนเปิดใช้ {open_text}")
    if " และ " in system:
        warn("ระบบ", f"PDF เขียนสองระบบ: {system}")
    if kind == "ก.4" and system != NO_DATA:
        warn("ชนิด", f"PDF เขียนชนิด ก.4 แต่มีระบบ{system}")
    if note.startswith("ยกเลิก"):
        warn("ยกเลิก", f"หมายเหตุเขียน '{note}' แต่ยังอยู่ในบัญชีเป็นชนิด {kind}")
    if note.startswith(PROJECT):
        warn("กำลังดำเนินการ", note)
    if UNFINISHED in note:
        warn("ปรับปรุงไม่เสร็จ", note)
    if v[11] == "อยู่ในประกัน" and b:
        warn("ประกัน", f"เขียนว่าอยู่ในประกัน แต่วันที่ปรับปรุงคือ {improved}")

    return {
        "seq": int(r[0]),
        "source_sheet": "ตารางใน PDF (นับตามช่องลำดับ)",
        "source_row": int(r[0]),
        "km": km,
        "km_raw": r[1],
        "km_meters": meters,
        "khaeng": "แก่งคอย",
        "line": NO_DATA,  # PDF ไม่มีคอลัมน์สาย
        "ton": v[8],
        "between": v[2],
        "type": kind,
        "system": system,
        "brand": v[6],
        "installer": v[7],
        "double_track": "ในทางคู่" if r[14] == "√" else "นอกทางคู่",
        "open_date": open_text,
        "date_warning": open_warning,
        "improved_date": improved,
        "last_repair": NO_DATA,  # PDF มีแค่ "วันที่ปรับปรุง" ยังไม่ยืนยันว่าเป็นวันซ่อมล่าสุด
        "owner": NO_DATA,
        "warranty": v[11],
        "trial": TRIAL in note,
        "note": note,
        "lat": None,  # PDF ไม่มีพิกัด
        "lon": None,
        "warnings": warnings,
    }


def build(table: pathlib.Path, unit: dict[str, Any]) -> dict[str, Any]:
    everything = [build_gate(r) for r in read_rows(table)]
    gates = [g for g in everything if g["type"] not in NOT_GATES]
    others = [g for g in everything if g["type"] in NOT_GATES]
    if {g["type"] for g in gates} - set(TYPES):
        raise ValueError("มีชนิดที่ไม่รู้จัก")
    if {g["ton"] for g in everything} - set(TONS):
        raise ValueError("มีตอนที่ไม่รู้จัก")
    if len({g["km"] for g in everything}) != len(everything):
        raise ValueError("มี กม. ซ้ำ")
    if [g["seq"] for g in everything] != list(range(1, len(everything) + 1)):
        raise ValueError("ลำดับไม่ต่อเนื่อง")

    def kms(test: Any) -> list[str]:
        return [g["km"] for g in gates if test(g)]

    codes = ["วันเปิดใช้", "ไม่มีวันเปิดใช้", "วันที่ปรับปรุง", "วันขัดกัน", "ระบบ", "ชนิด", "ยกเลิก", "กำลังดำเนินการ", "ปรับปรุงไม่เสร็จ", "ประกัน"]
    by_code = {c: kms(lambda g, c=c: any(w["code"] == c for w in g["warnings"])) for c in codes}
    tons = compare_tons(gates, unit)
    by_type = {t: sum(g["type"] == t for g in gates) for t in TYPES}
    back = [b["km"] for a, b in zip(everything, everything[1:]) if b["km_meters"] < a["km_meters"]]

    questions = [
        {"topic": "ยอดรวม", "ask": f"ทะเบียนมี {len(gates)} เครื่อง ไฟล์เขตพื้นที่มี {unit['total']} ต่างกันที่ ก.4 ให้นับ ก.4 หรือไม่",
         "km": kms(lambda g: g["type"] == "ก.4"),
         "tons": [{"ton": t["ton"], "registry": t["registry"], "area_file": t["area_file"]} for t in tons if t["registry"] != t["area_file"]]},
        {"topic": "ข.1 แยกตอน", "ask": "ยอด ข.1 ต่อตอนไม่ตรงไฟล์เขตพื้นที่ เครื่องไหนอยู่ผิดตอน",
         "tons": [{"ton": t["ton"], "registry": t["by_type_registry"]["ข.1"], "area_file": t["by_type_area_file"]["ข.1"]}
                  for t in tons if t["by_type_registry"]["ข.1"] != t["by_type_area_file"]["ข.1"]]},
        {"topic": "ชนิด", "ask": "เป็น ก.4 จริงหรือไม่ เพราะมีระบบแบบ ข.1", "km": by_code["ชนิด"]},
        {"topic": "ยกเลิก", "ask": "หมายเหตุ 'ยกเลิก 7 ธ.ค. 2561 (ก.3)' คือเครื่องนี้ยกเลิกแล้ว หรือเปลี่ยนจาก ก.3 เป็น ก.4", "km": by_code["ยกเลิก"]},
        {"topic": "ทดลองใช้งาน", "ask": "เครื่องที่ทดลองใช้นับเป็นเครื่องของแขวงแล้วหรือยัง", "km": kms(lambda g: g["trial"])},
        {"topic": "กำลังดำเนินการ", "ask": "โครงการ 130 แห่งปี 2559 เสร็จหรือยัง ขอวันเปิดใช้", "km": by_code["กำลังดำเนินการ"]},
        {"topic": "ปรับปรุงไม่เสร็จ", "ask": "ตอนนี้เครื่องใช้งานได้หรือไม่", "km": by_code["ปรับปรุงไม่เสร็จ"]},
        {"topic": "ระบบ", "ask": "ใช้นับล้อ วงจรไฟตอน หรือทั้งสองระบบ", "km": by_code["ระบบ"]},
        {"topic": "วันเปิดใช้", "ask": "ขอวันและเดือนให้ครบ", "km": by_code["วันเปิดใช้"]},
        {"topic": "ไม่มีวันเปิดใช้", "ask": "ขอวันเปิดใช้", "km": by_code["ไม่มีวันเปิดใช้"]},
        {"topic": "วันขัดกัน", "ask": "วันปรับปรุงมาก่อนวันเปิดใช้ วันไหนผิด", "km": by_code["วันขัดกัน"]},
        {"topic": "วันที่ปรับปรุง", "ask": "ขอวันที่ให้ครบ", "km": by_code["วันที่ปรับปรุง"]},
        {"topic": "ประกัน", "ask": "ยังอยู่ในประกันหรือไม่ และหมดวันไหน", "km": by_code["ประกัน"]},
        {"topic": "สาย", "ask": "กม. ย้อนกลับตรงจุดนี้ แต่ละช่วงอยู่สายไหน", "km": back},
        {"topic": "ยี่ห้อ", "ask": "ขอยี่ห้อของเครื่อง ข.1 ที่ว่าง",
         "count": len(kms(lambda g: g["type"] == "ข.1" and g["brand"] == NO_DATA))},
        {"topic": "ไฟกระพริบและป้ายจราจร", "ask": "ยืนยันว่าไม่นับเป็นเครื่องกั้น", "count": len(others)},
        {"topic": "ผู้ดูแล พิกัด วันซ่อมล่าสุด", "ask": "PDF ไม่มีข้อมูลเหล่านี้ ขอให้เติม", "count": len(gates)},
    ]
    return {
        "_source": SOURCE,
        "_table": TABLE,
        "_status": "ร่าง รอแขวงแก่งคอยยืนยัน",
        "khaeng": "แก่งคอย",
        "total": len(gates),
        "by_type": by_type,
        "area_file_total": unit["total"],
        "ton_compare": tons,
        "warning_counts": {c: len(v) for c, v in by_code.items()},
        "questions_for_khaeng": questions,
        "gates": gates,
        "not_gates_total": len(others),
        "not_gates": others,
    }


def main() -> None:
    root = pathlib.Path(__file__).resolve().parent.parent
    units = json.loads((root / "data" / "units_all_tons.json").read_text(encoding="utf-8"))["units"]
    reg = build(root / TABLE, next(u for u in units if u["name"] == "แก่งคอย"))
    out = root / "data" / "registry_kaengkhoi.json"
    out.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"[OK] {out.name}: {reg['total']} เครื่อง, ไม่ใช่เครื่องกั้น {reg['not_gates_total']} แห่ง")
    print(f"     ไฟล์เขตพื้นที่: {reg['area_file_total']} เครื่อง", reg["by_type"])
    for q in reg["questions_for_khaeng"]:
        print("     -", q)
    for t in reg["ton_compare"]:
        print(f"     ตอน {t['ton']}: ทะเบียน {t['registry']} / ไฟล์เขตพื้นที่ {t['area_file']}")


if __name__ == "__main__":
    main()

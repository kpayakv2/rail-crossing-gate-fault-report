#!/usr/bin/env python3
"""สร้างไฟล์ Excel คำถามให้แต่ละแขวงยืนยันทะเบียนเครื่องกั้น (docs/คำถามถึงแขวง/)

คำถามมาจากทะเบียนร่างใน data/ ห้ามพิมพ์ตัวเลขเอง
ไฟล์ที่แขวงตอบแล้วจะไม่ถูกเขียนทับ ถ้าต้องการสร้างใหม่ให้ใส่ --force
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "คำถามถึงแขวง"
ND = "ไม่มีข้อมูล"
EMPTY = (None, ND, "ไม่มีในระบบ")

KHAENG = [
    ("ลช", "ลำชี", "registry_lamchi.json"),
    ("นว", "นครสวรรค์", "registry_nakhonsawan.json"),
    ("ลป", "ลำปาง", "registry_lampang.json"),
    ("กค", "แก่งคอย", "registry_kaengkhoi.json"),
]
FONT = "Tahoma"
TYPES = ("ก.0", "ก.1", "ก.2", "ก.3", "ก.4", "ข.1", "ข.2")
YES_NO = ["ใช่", "ไม่ใช่"]
YELLOW = PatternFill("solid", fgColor="FFF2B3")
GREY = PatternFill("solid", fgColor="EEF1F4")
HEAD = PatternFill("solid", fgColor="1F3A5F")
BAND = PatternFill("solid", fgColor="DCE6F1")
LINE = Border(*[Side(style="thin", color="B8C2CC")] * 4)

Row = dict[str, Any]


def general(topic: str, now: str, ask: str, choices: list[str] | None = None) -> Row:
    return {"topic": topic, "gate": None, "now": now, "ask": ask, "choices": choices}


def per_gate(reg: dict, topic: str, short: str, now: Any, ask: str, choices: list[str] | None = None) -> list[Row]:
    """หนึ่งแถวต่อเครื่อง ตามรายชื่อ กม. ในคำถามของทะเบียน"""
    kms = next(q for q in reg["questions_for_khaeng"] if q["topic"] == topic)["km"]
    by_km = {g["km"]: g for g in reg["gates"]}
    return [{"topic": short, "gate": by_km[k], "now": now(by_km[k]), "ask": ask, "choices": choices} for k in kms]


def warning_text(code: str) -> Any:
    return lambda g: next(w["text"] for w in g["warnings"] if w["code"] == code)


def total_rows(reg: dict) -> list[Row]:
    """ตอนและชนิดที่ยอดไม่ตรงไฟล์เขตพื้นที่ (เครื่องที่จะสร้างใหม่นับตามชนิดใหม่)"""
    rows = []
    for t in reg["ton_compare"]:
        for kind, want in t["by_type_area_file"].items():
            have = sum(
                g["ton"] == t["ton"]
                and (g["planned_type"] if g.get("planned_type", ND) != ND else g["type"]) == kind
                for g in reg["gates"]
            )
            if have != want:
                rows.append(general(
                    "ยอดเครื่องกั้น",
                    f"ตอน{t['ton']} ชนิด {kind}: ทะเบียน {have} เครื่อง / ไฟล์เขตพื้นที่ {want} เครื่อง",
                    "ยอดไหนถูก และ กม. ไหนที่เกินหรือขาด",
                ))
    return rows


def retired_rows(reg: dict) -> list[Row]:
    return [{"topic": "เครื่องที่ยกเลิก", "gate": g, "now": g["note"],
             "ask": "ยกเลิกถาวรแล้วใช่หรือไม่", "choices": YES_NO} for g in reg.get("retired", [])]


def questions_lamchi(reg: dict) -> list[Row]:
    gates = reg["gates"]
    first = gates[0]
    rows = [
        general("ชื่อกอง", "ชีต 'ระบบสัญญาณ' เขียนว่า กองบำรุงรักษาเขต 1", "แขวงอยู่กองนี้ใช่หรือไม่ ถ้าไม่ใช่ อยู่กองใด"),
        general("ปี", f"ทุกเครื่องเขียนปีสองหลัก เช่น กม. {first['km']} เปิดใช้ {first['open_date']}",
                "ปีสองหลักทั้งวันเปิดใช้และวันซ่อมเป็น พ.ศ. ใช่หรือไม่ (60 = พ.ศ. 2560)", YES_NO),
        general("บริษัทฯ", f"คอลัมน์ 'บริษัทฯ' มีข้อมูล {sum(g['installer'] != ND for g in gates)} เครื่อง",
                "คือผู้ติดตั้งใช่หรือไม่ ถ้าไม่ใช่ คืออะไร"),
    ]
    contracts = sorted({g["contract_in_note"] for g in gates} - {ND})
    for c in contracts:
        n = sum(g["contract_in_note"] == c for g in gates)
        rows.append(general("สัญญาในหมายเหตุ", f"{c} ({n} เครื่อง)", "เป็นสัญญาอะไร",
                            ["สัญญาดูแล", "สัญญาติดตั้ง", "ทั้งสองอย่าง", "อื่นๆ (เขียนในช่องหมายเหตุ)"]))
    gec = [g["km"] for g in gates if "GEC" in g["linked_system"]]
    rows.append(general("ระบบ GEC", f"ชีต 'สัมพันธ์' มี {len(gec)} เครื่อง แต่ตารางสรุปเขียน 4: {', '.join(gec)}",
                        "เครื่องไหนสัมพันธ์กับระบบ GEC จริง"))
    def odd(g: dict) -> str:
        year = re.match(r"(\d{4})-", str(g["open_date_stored"]))
        return g["open_date"] + (f" (Excel เก็บเป็นปี {year[1]})" if year else "")

    rows += per_gate(reg, "วันเปิดใช้ที่อ่านไม่ได้แน่", "วันเปิดใช้", odd, "วันเปิดใช้จริงคือวันไหน")
    rows += per_gate(reg, "วันขัดกัน", "วันขัดกัน", lambda g: f"เปิดใช้ {g['open_date']} / ซ่อมล่าสุด {g['last_repair']}",
                     "วันไหนผิด และวันที่ถูกคืออะไร")
    rows += per_gate(reg, "กม.", "กม.", lambda g: g["km_raw"], "ตัวเลขในวงเล็บคืออะไร")
    rows += per_gate(reg, "ตอน", "ตอน", lambda g: f"Excel เขียน {g['ton_raw']}", "อยู่ตอนไหน",
                     ["ลำชี", "ลำชี ที่อุบลราชธานี"])
    rows += per_gate(reg, "ยี่ห้อ", "ยี่ห้อ", lambda g: f"บริษัทฯ: {g['installer']} / ยี่ห้อ: {g['brand']}", "ยี่ห้อไหนถูก",
                     ["TRACK", "THALES"])
    return rows + retired_rows(reg)


def questions_nakhonsawan(reg: dict) -> list[Row]:
    rows = [general("ชื่อกอง", "ยังไม่มีข้อมูล", "แขวงอยู่กองใด")] + total_rows(reg)
    rows += per_gate(reg, "ทดลองใช้งาน", "ทดลองใช้งาน", lambda g: g["note"], "นับเป็นเครื่องของแขวงแล้วหรือยัง",
                     ["นับแล้ว", "ยังไม่นับ"])
    rows += per_gate(reg, "สถานะ", "สถานะ", lambda g: g["note"], "เครื่องนี้ใช้งานแล้วหรือยัง", ["ใช้งานแล้ว", "ยังไม่ใช้งาน"])
    rows += per_gate(reg, "รอสร้างใหม่", "รอสร้างใหม่", lambda g: f"{g['system_status']} / {g['note']}",
                     "ระหว่างปิดระบบ ให้นับเป็นเครื่องของแขวงหรือไม่", ["นับ", "ไม่นับ"])
    rows += per_gate(reg, "ชนิด", "ชนิด", lambda g: f"Excel เขียน {g['type']} / {g['note']}",
                     "ตอนนี้ให้ใช้ชนิดไหน", ["ข.1", "ก.1"])
    rows += per_gate(reg, "วันเปิดใช้ 2 ต.ค. 57 กับ 2 ต.ค. 67", "วันเปิดใช้", lambda g: g["open_date"],
                     "ปีไหนถูก (เครื่องอื่นเขียน 2 ต.ค. 57)", ["2 ต.ค. 57", "2 ต.ค. 67"])
    rows += per_gate(reg, "วันซ่อมล่าสุด", "วันซ่อมล่าสุด", lambda g: g["last_repair"],
                     "ปี 63 คือ พ.ศ. 2563 ใช่หรือไม่", YES_NO)
    rows += per_gate(reg, "เสาโทรเลข", "เสาโทรเลข", warning_text("เสาโทรเลข"), "ค่าไหนผิด และค่าที่ถูกคืออะไร")
    closed_n = sum(g["system_status"] == "ปิดระบบ" for g in reg["gates"])
    retired_n = len(reg.get("retired", []))
    return rows + retired_rows(reg) + [general(
        "ยกเลิก / ปิดระบบในทางคู่",
        f"รายงาน 151.pdf (26 ต.ค.–1 พ.ย. 69) ในทางคู่เขียน 'เปิดใช้งานปกติ 11 แห่ง / ยกเลิก 10 แห่ง' (ก.1 2, ข.1 8) "
        f"แต่ Excel เขียน 'ปิดระบบ / อยู่ระหว่างก่อสร้างใหม่' {closed_n} เครื่อง และ 'ยกเลิกทางผ่าน' {retired_n} เครื่อง",
        "10 เครื่องที่ปิดระบบรอสร้างใหม่ใน Excel ตอนนี้ใช้งานแล้วหรือยัง และที่ยกเลิกจริงในทางคู่มีกี่แห่ง (10 หรือ 12 แห่ง)",
    )]


def lampang_new_now(g: dict) -> str:
    if g["km"] == "515+426.00":
        return "ชีต 9.3.69 เป็นงานป้ายหยุด/ไฟกระพริบ (เขียน 515+426.30) ยังไม่ใช่เครื่องกั้น · ชีต 7.7.2568 และ 29.6.69 เป็น ข.1 แล้ว แต่ไม่มีวันเปิดใช้"
    if g["km"] == "522+647.05":
        return "ชีต 9.3.69 เป็นงานป้ายหยุด/ป้ายเตือนกระพริบแสง ยังไม่ใช่เครื่องกั้น · ชีต 7.7.2568 และ 29.6.69 เป็น ข.1 แล้ว แต่ไม่มีวันเปิดใช้"
    return "ชีต 9.3.69 เป็นงานป้ายหยุด/ไฟกระพริบ ยังไม่ใช่เครื่องกั้น · ชีต 7.7.2568 และ 29.6.69 เป็น ข.1 แล้ว แต่ไม่มีวันเปิดใช้"


def questions_lampang(reg: dict) -> list[Row]:
    gates = reg["gates"]
    rows = [general("ชื่อกอง", "ยังไม่มีข้อมูล", "แขวงอยู่กองใด")] + total_rows(reg)
    rows.append(general("บริษัท", f"คอลัมน์ 'บริษัท' มีข้อมูล {sum(g['installer'] != ND for g in gates)} เครื่อง",
                        "คือผู้ติดตั้งใช่หรือไม่ ถ้าไม่ใช่ คืออะไร"))
    rows += per_gate(reg, "เครื่องที่เพิ่มหลัง 9.3.69", "เครื่องใหม่", lampang_new_now,
                     "ใช้งานแล้วหรือยัง", ["ใช้งานแล้ว", "ยังไม่ใช้งาน"])
    rows += per_gate(reg, "ตอนลำปาง ก.1", "ก.1 ตอนลำปาง", lambda g: f"เปิดใช้ {g['open_date']}",
                     "เป็นเครื่องที่เพิ่มจากไฟล์เขตพื้นที่หรือไม่", YES_NO)
    moved = next(q for q in reg["questions_for_khaeng"] if q["topic"] == "กม. ที่ขยับ")
    both = moved["km"] + moved["newer_sheet_km"]
    rows += per_gate(reg, "กม. ที่ขยับ", "กม.", lambda g: f"ชีต 29.6.69: {both[0]} / ชีต 30.6.69: {both[1]}",
                     "กม. ไหนคือค่าปัจจุบัน", both)
    rows += per_gate(reg, "วันเปิดใช้", "วันเปิดใช้", warning_text("วันเปิดใช้"), "วันเปิดใช้จริงคือวันไหน")
    rows += per_gate(reg, "ชื่อสถานี", "ชื่อสถานี", warning_text("ชื่อสถานี"), "ชื่อที่ถูกคืออะไร")
    rows += per_gate(reg, "ชนิด", "ชนิด", lambda g: f"ช่องประเภททางผ่านว่าง แต่ประเภทเครื่องกั้นเขียน {g['type']}",
                     f"เป็นชนิด ข.1 ใช่หรือไม่", YES_NO)
    rows += per_gate(reg, "เสาโทรเลข", "เสาโทรเลข", warning_text("เสาโทรเลข"), "ค่าไหนผิด และค่าที่ถูกคืออะไร")
    coords = next((q for q in reg["questions_for_khaeng"] if q["topic"] == "พิกัด"), {"pairs": []})
    by_km = {g["km"]: g for g in gates}
    for p in coords["pairs"]:
        for km in (p["from"], p["to"]):
            g = by_km[km]
            rows.append({"topic": "พิกัด", "gate": g, "now": f"{g['lat']}, {g['lon']}",
                         "ask": f"พิกัดถูกหรือไม่ (ห่างกันตาม กม. {p['rail_m']:,} ม. แต่ตามพิกัด {p['straight_m']:,} ม.)",
                         "choices": None})
    return rows + retired_rows(reg)


def questions_kaengkhoi(reg: dict) -> list[Row]:
    gates = reg["gates"]
    rows = [general("ชื่อกอง", "ยังไม่มีข้อมูล", "แขวงอยู่กองใด")] + total_rows(reg)
    others = reg["not_gates"]
    for kind in sorted({g["type"] for g in others}):
        kms = [g["km"] for g in others if g["type"] == kind]
        rows.append(general(kind, f"{len(kms)} แห่ง: {', '.join(kms)}", "ยืนยันว่าไม่นับเป็นเครื่องกั้น ใช่หรือไม่", YES_NO))
    rows.append(general("วันที่ปรับปรุง", f"มีข้อมูล {sum(g['improved_date'] != ND for g in gates)} เครื่อง",
                        "คือวันซ่อมล่าสุดใช่หรือไม่", YES_NO))
    rows += per_gate(reg, "สาย", "สาย", lambda g: f"ลำดับ {g['seq']} กม. น้อยกว่าลำดับก่อนหน้า",
                     "ลำดับไหนถึงลำดับไหน อยู่สายอะไร")
    rows += per_gate(reg, "ชนิด", "ชนิด", warning_text("ชนิด"), "ชนิดที่ถูกคืออะไร", ["ก.4", "ข.1"])
    rows += per_gate(reg, "ยกเลิก", "ยกเลิก", lambda g: g["note"], "หมายความว่าอย่างไร",
                     ["เครื่องนี้ยกเลิกแล้ว", "เปลี่ยนจาก ก.3 เป็น ก.4", "อื่นๆ (เขียนในช่องหมายเหตุ)"])
    rows += per_gate(reg, "ทดลองใช้งาน", "ทดลองใช้งาน", lambda g: g["note"], "นับเป็นเครื่องของแขวงแล้วหรือยัง",
                     ["นับแล้ว", "ยังไม่นับ"])
    rows += per_gate(reg, "กำลังดำเนินการ", "กำลังดำเนินการ", lambda g: g["note"], "ใช้งานแล้วหรือยัง",
                     ["ใช้งานแล้ว", "ยังไม่ใช้งาน"])
    rows += per_gate(reg, "ปรับปรุงไม่เสร็จ", "ปรับปรุงไม่เสร็จ", lambda g: g["note"], "ตอนนี้ใช้งานได้หรือไม่",
                     ["ใช้งานได้", "ใช้งานไม่ได้"])
    rows += per_gate(reg, "ระบบ", "ระบบ", lambda g: g["system"], "ใช้ระบบไหน", ["นับล้อ", "วงจรไฟตอน", "ทั้งสองระบบ"])
    rows += per_gate(reg, "วันขัดกัน", "วันขัดกัน", lambda g: f"เปิดใช้ {g['open_date']} / ปรับปรุง {g['improved_date']}",
                     "วันไหนผิด และวันที่ถูกคืออะไร")
    rows += per_gate(reg, "วันที่ปรับปรุง", "วันที่ปรับปรุง", lambda g: g["improved_date"], "ขอวัน เดือน ปี ให้ครบ")
    rows += per_gate(reg, "ประกัน", "ประกัน", lambda g: f"{g['warranty']} / ปรับปรุง {g['improved_date']}",
                     "ยังอยู่ในประกันหรือไม่ ถ้าอยู่ หมดวันไหน")
    rows += [{"topic": "ยี่ห้อ", "gate": g, "now": g["note"], "ask": "ยี่ห้อคือ THALES ใช่หรือไม่", "choices": YES_NO}
             for g in gates if g["brand"] == ND and "THALES" in g["note"]]
    return rows


QUESTIONS = {"ลำชี": questions_lamchi, "นครสวรรค์": questions_nakhonsawan, "ลำปาง": questions_lampang,
             "แก่งคอย": questions_kaengkhoi}

# 5 ข้อที่กานแก้ก่อนขึ้นเว็บตามมติ grill ข้อ 13–14 — ตัดออกจากชุดคำถามโดยคงเลขข้อเดิมไม่เลื่อน
RESOLVED_CODES = {"ลช-07", "ลช-08", "ลช-10", "นว-31", "ลป-10"}
# กม. ที่กานแก้แล้ว (ลป-10) ให้แสดงค่าใหม่ในคำถามข้ออื่นและชีตเติมข้อมูล
KM_OVERRIDES = {("ลำปาง", "515+426.00"): "515+451.30"}


def display_km(khaeng: str, km: str) -> str:
    return KM_OVERRIDES.get((khaeng, km), km)


def active_questions(code: str, reg: dict) -> list[tuple[str, Row]]:
    """คืน [(รหัสข้อ, แถวคำถาม)] เฉพาะข้อที่ยังถามแขวง โดยคงเลขข้อเดิมไม่เลื่อน"""
    khaeng = reg["khaeng"]
    out: list[tuple[str, Row]] = []
    for i, row in enumerate(QUESTIONS[khaeng](reg), 1):
        qid = f"{code}-{i:02d}"
        if qid in RESOLVED_CODES:
            continue
        g = row["gate"]
        if g and (khaeng, g["km"]) in KM_OVERRIDES:
            row = {**row, "gate": {**g, "km": KM_OVERRIDES[(khaeng, g["km"])]}}
        out.append((qid, row))
    return out

# (หัวคอลัมน์, ช่องในทะเบียน, เฉพาะชนิด ข.1, ตัวเลือก)
FILL = [
    ("ระบบ", "system", True, ["นับล้อ", "วงจรไฟตอน"]),
    ("ยี่ห้อ", "brand", True, None),
    ("ผู้ติดตั้ง", "installer", False, None),
    ("ในทางคู่ / นอกทางคู่", "double_track", False, ["ในทางคู่", "นอกทางคู่"]),
    ("วันเปิดใช้", "open_date", False, None),
    ("ผู้ดูแล", "owner", False, None),
    ("ประกันอุปกรณ์", "warranty", False, None),
    ("พิกัด (ละติจูด, ลองจิจูด)", "lat", False, None),
    ("รหัสสินทรัพย์", "asset_id", False, None),
]


def fill_state(reg: dict, g: dict, field: str, only_k1: bool) -> tuple[str, str]:
    """คืน (ค่าที่แสดง, สถานะ) สถานะ: มีแล้ว / ต้องเติม / ไม่ใช้"""
    if field not in g or (only_k1 and g["type"] != "ข.1"):
        return "-", "ไม่ใช้"
    if g[field] in EMPTY:
        return "", "ต้องเติม"
    if field == "open_date" and g["date_warning"] and reg["khaeng"] in ("นครสวรรค์", "แก่งคอย"):
        return g[field], "ต้องเติม"  # วันที่ไม่ครบ
    return (f"{g['lat']}, {g['lon']}" if field == "lat" else str(g[field])), "มีแล้ว"


def fill_columns(reg: dict) -> list[tuple]:
    """เอาเฉพาะคอลัมน์ที่มีช่องต้องเติม วันเปิดใช้ของลำปางถามในชีตคำถามแล้ว"""
    out = []
    for col in FILL:
        if reg["khaeng"] == "ลำปาง" and col[1] == "open_date":
            continue
        if any(fill_state(reg, g, col[1], col[2])[1] == "ต้องเติม" for g in reg["gates"]):
            out.append(col)
    return out


def put(ws: Any, r: int, c: int, value: Any, *, fill: Any = None, bold: bool = False, color: str = "1A1A1A",
        size: int = 10, center: bool = False, border: bool = True) -> Any:
    cell = ws.cell(r, c, value)
    cell.font = Font(name=FONT, size=size, bold=bold, color=color)
    cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center" if center else "left")
    if fill:
        cell.fill = fill
    if fill is YELLOW:
        cell.number_format = "@"  # เก็บคำตอบเป็นข้อความตามที่พิมพ์ ไม่ให้ Excel แปลงวันที่
    if border:
        cell.border = LINE
    return cell


def head_row(ws: Any, r: int, names: list[str]) -> None:
    for c, n in enumerate(names, 1):
        put(ws, r, c, n, fill=HEAD, bold=True, color="FFFFFF", center=True)
    ws.row_dimensions[r].height = 34


def page(ws: Any, widths: list[float], title_row: int) -> None:
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.oddFooter.center.text = "หน้า &P / &N"
    if title_row:
        ws.print_title_rows = f"{title_row}:{title_row}"


def add_choices(ws: Any, cells: dict[tuple, list[str]]) -> None:
    for choices, refs in cells.items():
        dv = DataValidation(type="list", formula1='"' + ",".join(choices) + '"', allow_blank=True, showErrorMessage=False)
        dv.promptTitle, dv.prompt, dv.showInputMessage = "เลือกคำตอบ", "เลือกจากรายการ หรือพิมพ์เองได้", True
        ws.add_data_validation(dv)
        for ref in refs:
            dv.add(ref)


def lines_needed(text: Any, width: float) -> int:
    return -(-len(str(text or "")) // max(1, int(width * 0.95))) or 1


def sheet_how(wb: Workbook, code: str, reg: dict, n_questions: int, n_fill: int) -> None:
    ws = wb.active
    ws.title = "วิธีตอบ"
    page(ws, [26, 24, 44, 40], 0)
    put(ws, 1, 1, f"ขอให้ยืนยันทะเบียนเครื่องกั้นถนน แขวงบำรุงรักษาอาณัติสัญญาณ{reg['khaeng']}", bold=True, size=15, border=False)
    put(ws, 2, 1, "ใช้เป็นข้อมูลตั้งต้นของหน้าเว็บรายงานเครื่องกั้นถนนชำรุด", size=11, border=False)
    for r in (1, 2):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=4)
    ws.row_dimensions[1].height, ws.row_dimensions[2].height = 30, 20
    put(ws, 4, 1, "สรุป", bold=True, size=12, border=False)
    facts = [("เครื่องกั้นในทะเบียนร่าง", f"{reg['total']} เครื่อง"),
             ("ชีต 'คำถาม'", f"{n_questions} ข้อ"), ("ชีต 'เติมข้อมูล'", f"{n_fill} ช่องที่ยังว่างหรือไม่ครบ"),
             ("ที่มาของข้อมูล", reg["_source"].split("/")[-1] + (f" (ชีต {reg['_sheet']})" if "_sheet" in reg else ""))]
    for i, (a, b) in enumerate(facts, 5):
        put(ws, i, 1, a, fill=BAND, bold=True)
        put(ws, i, 2, b)
        for c in (3, 4):
            put(ws, i, c, None)
        ws.merge_cells(start_row=i, start_column=2, end_row=i, end_column=4)
        ws.row_dimensions[i].height = 22
    put(ws, 10, 1, "วิธีตอบ", bold=True, size=12, border=False)
    steps = ["1. กรอกเฉพาะช่องสีเหลือง ช่องสีอื่นไม่ต้องแก้",
             "2. ทำชีต 'คำถาม' ก่อน แล้วทำชีต 'เติมข้อมูล'",
             "3. ช่องที่มีลูกศร เลือกจากรายการ หรือพิมพ์เองได้",
             "4. วันที่ให้เขียน วัน/เดือน/ปี พ.ศ. สี่หลัก เช่น 22/05/2563",
             "5. ถ้าไม่รู้คำตอบ ให้เขียนว่า ไม่ทราบ",
             "6. ช่องเหลืองที่มีข้อความอยู่แล้ว แปลว่าข้อมูลยังไม่ครบ ให้พิมพ์ทับ",
             "7. กรอกชื่อผู้ตอบด้านล่าง แล้วส่งไฟล์กลับ สสญ.ขอ."]
    for i, s in enumerate(steps, 11):
        put(ws, i, 1, s, border=False, size=11)
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=4)
        ws.row_dimensions[i].height = 20
    put(ws, 19, 1, "ตัวอย่างการตอบ (ไม่ใช่ข้อมูลจริง)", bold=True, size=12, border=False)
    ws.merge_cells("A19:D19")
    head_row(ws, 20, ["เรื่อง", "ข้อมูลที่มีตอนนี้", "คำถาม", "คำตอบของแขวง"])
    for c, v in enumerate(["วันเปิดใช้", "2563", "วันเปิดใช้จริงคือวันไหน"], 1):
        put(ws, 21, c, v, fill=GREY)
    put(ws, 21, 4, "22/05/2563", fill=YELLOW)
    put(ws, 23, 1, "ผู้ตอบ", bold=True, size=12, border=False)
    for i, a in enumerate(["ชื่อ - นามสกุล", "ตำแหน่ง", "วันที่ตอบ"], 24):
        put(ws, i, 1, a, fill=BAND, bold=True)
        for c in (2, 3):
            put(ws, i, c, None, fill=YELLOW)
        ws.merge_cells(start_row=i, start_column=2, end_row=i, end_column=3)
        ws.row_dimensions[i].height = 24
    ws.page_setup.fitToHeight = 1


def sheet_questions(wb: Workbook, rows: list[tuple[str, Row]]) -> None:
    ws = wb.create_sheet("คำถาม")
    widths = [9, 17, 14, 27, 23, 8, 42, 42, 26, 24]
    page(ws, widths, 1)
    head_row(ws, 1, ["ข้อ", "เรื่อง", "กม.", "ระหว่างสถานี", "ตอน", "ชนิด", "ข้อมูลที่มีตอนนี้", "คำถาม", "คำตอบของแขวง", "หมายเหตุ"])
    ws.freeze_panes = "D2"
    picks: dict[tuple, list[str]] = {}
    for r, (qid, q) in enumerate(rows, 2):
        g = q["gate"]
        info = [g["km"], g["between"], g["ton"], g["type"] if g["type"] in TYPES else "-"] if g else ["ทั้งแขวง", "-", "-", "-"]
        values = [qid, q["topic"], *info, q["now"], q["ask"]]
        for c, v in enumerate(values, 1):
            put(ws, r, c, v, fill=GREY if c <= 7 else None, bold=c in (1, 3), center=c in (1, 3, 6))
        put(ws, r, 9, None, fill=YELLOW)
        put(ws, r, 10, None, fill=YELLOW)
        if q["choices"]:
            picks.setdefault(tuple(q["choices"]), []).append(f"I{r}")
        n = max(lines_needed(v, w) for v, w in zip(values, widths))
        ws.row_dimensions[r].height = max(24, 15 * n + 6)
    add_choices(ws, picks)


def sheet_fill(wb: Workbook, reg: dict) -> int:
    ws = wb.create_sheet("เติมข้อมูล")
    cols = fill_columns(reg)
    page(ws, [7, 14, 27, 25, 8] + [19] * len(cols), 1)
    head_row(ws, 1, ["ลำดับ", "กม.", "ระหว่างสถานี", "ตอน", "ชนิด"] + [c[0] for c in cols])
    ws.freeze_panes = "C2"
    picks: dict[tuple, list[str]] = {}
    count = 0
    for r, g in enumerate(reg["gates"], 2):
        km_shown = display_km(reg["khaeng"], g["km"])
        for c, v in enumerate([g["seq"], km_shown, g["between"], g["ton"], g["type"]], 1):
            put(ws, r, c, v, fill=GREY, bold=c == 2, center=c in (1, 2, 5))
        for c, (_, field, only_k1, choices) in enumerate(cols, 6):
            value, state = fill_state(reg, g, field, only_k1)
            todo = state == "ต้องเติม"
            put(ws, r, c, value or None, fill=YELLOW if todo else GREY, center=value == "-")
            count += todo
            if todo and choices:
                picks.setdefault(tuple(choices), []).append(f"{get_column_letter(c)}{r}")
        shown = [str(ws.cell(r, c).value or '') for c in range(6, 6 + len(cols))]
        ws.row_dimensions[r].height = max(30, 15 * max(lines_needed(v, 15) for v in shown) + 6)
    owner = [i for i, c in enumerate(cols, 6) if c[1] == "owner"]
    if owner:
        letter = get_column_letter(owner[0])
        dv = DataValidation(allow_blank=True, showInputMessage=True, promptTitle="ผู้ดูแล",
                            prompt="เขียน การรถไฟฯ หรือเลขที่สัญญาของผู้รับจ้าง")
        ws.add_data_validation(dv)
        dv.add(f"{letter}2:{letter}{len(reg['gates']) + 1}")
    add_choices(ws, picks)
    return count


def build(code: str, reg: dict) -> tuple[Workbook, int, int]:
    rows = active_questions(code, reg)
    wb = Workbook()
    wb.active.title = "วิธีตอบ"
    sheet_questions(wb, rows)
    n_fill = sheet_fill(wb, reg)
    sheet_how(wb, code, reg, len(rows), n_fill)
    return wb, len(rows), n_fill


def load(name: str) -> dict:
    return json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))


def main() -> None:
    force = "--force" in sys.argv[1:]
    OUT.mkdir(parents=True, exist_ok=True)
    for code, khaeng, name in KHAENG:
        path = OUT / f"คำถามทะเบียนเครื่องกั้น-สสญ.{code}.xlsx"
        if path.exists() and not force:
            print(f"[ข้าม] มีอยู่แล้ว: {path.name} (ใส่ --force ถ้าต้องการสร้างทับ)")
            continue
        wb, n_q, n_fill = build(code, load(name))
        wb.save(path)
        print(f"[OK] {path.name}: คำถาม {n_q} ข้อ, ช่องให้เติม {n_fill} ช่อง")


if __name__ == "__main__":
    main()

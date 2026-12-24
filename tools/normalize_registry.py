#!/usr/bin/env python3
"""แปลงทะเบียนเครื่องกั้นถนน (Excel) และไฟล์เขตพื้นที่รับผิดชอบ สส. เป็น JSON มาตรฐาน"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
from typing import Any

import openpyxl

THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")

THAI_MONTHS = {
    "ม.ค.": 1, "มค": 1, "มกราคม": 1,
    "ก.พ.": 2, "กพ": 2, "กุมภาพันธ์": 2,
    "มี.ค.": 3, "มีค": 3, "มีนาคม": 3,
    "เม.ย.": 4, "เมย": 4, "เมษายน": 4,
    "พ.ค.": 5, "พค": 5, "พฤษภาคม": 5,
    "มิ.ย.": 6, "มิย": 6, "มิถุนายน": 6,
    "ก.ค.": 7, "กค": 7, "กรกฎาคม": 7,
    "ส.ค.": 8, "สค": 8, "สิงหาคม": 8,
    "ก.ย.": 9, "กย": 9, "กันยายน": 9,
    "ต.ค.": 10, "ตค": 10, "ตุลาคม": 10,
    "พ.ย.": 11, "พย": 11, "พฤศจิกายน": 11,
    "ธ.ค.": 12, "ธค": 12, "ธันวาคม": 12,
}

KHAENG_SHORT_MAP = {
    "แขวงบำรุงรักษาอาณัติสัญญาณภาคกลาง": ("ภาคกลาง", "ส่วนกลาง"),
    "งานอาณัติสัญญาณย่านพิเศษ": ("ย่านพิเศษ", "ส่วนกลาง"),
    "แขวงบำรุงรักษาอาณัติสัญญาณอยุธยา": ("อยุธยา", "ส่วนกลาง"),
    "แขวงบำรุงรักษาอาณัติสัญญาณธนบุรี": ("ธนบุรี", "ส่วนกลาง"),
    "แขวงบำรุงรักษาอาณัติสัญญาณแก่งคอย": ("แก่งคอย", "ส่วนภูมิภาค"),
    "แขวงบำรุงรักษาอาณัติสัญญาณลำชี": ("ลำชี", "ส่วนภูมิภาค"),
    "แขวงบำรุงรักษาอาณัติสัญญาณขอนแก่น": ("ขอนแก่น", "ส่วนภูมิภาค"),
    "แขวงบำรุงรักษาอาณัติสัญญาณนครสวรรค์": ("นครสวรรค์", "ส่วนภูมิภาค"),
    "แขวงบำรุงรักษาอาณัติสัญญาณลำปาง": ("ลำปาง", "ส่วนภูมิภาค"),
    "แขวงบำรุงรักษาอาณัติสัญญาณหัวหิน": ("หัวหิน", "ส่วนภูมิภาค"),
    "แขวงบำรุงรักษาอาณัติสัญญาณทุ่งสง": ("ทุ่งสง", "ส่วนภูมิภาค"),
    "แขวงบำรุงรักษาอาณัติสัญญาณหาดใหญ่": ("หาดใหญ่", "ส่วนภูมิภาค"),
    "แขวงบำรุงรักษาอาณัติสัญญาณฉะเชิงเทรา": ("ฉะเชิงเทรา", "ส่วนภูมิภาค"),
    "แขวงบำรุงรักษาอาณัติสัญญาณศรีราชา": ("ศรีราชา", "ส่วนภูมิภาค"),
}


def to_arabic(text: Any) -> str:
    if text is None:
        return ""
    return str(text).translate(THAI_DIGITS).strip()


def normalize_km(raw: Any) -> tuple[str, float, bool]:
    """แปลง กม. เป็นรูปแบบมาตรฐาน xxx+yyy.yy เลขอารบิก และคำนวณระยะเป็นเมตร"""
    s_raw = str(raw or "")
    s = to_arabic(s_raw)
    s_compact = re.sub(r"\s+", "", s)
    m = re.fullmatch(r"(\d+)\+(\d+(?:\.\d+)?)", s_compact)
    if not m:
        raise ValueError(f"ไม่สามารถแปลงรูปแบบ กม.: {raw!r}")
    km_part = int(m.group(1))
    m_part = float(m.group(2))
    normalized = f"{km_part:03d}+{m_part:06.2f}"
    meters = round(km_part * 1000.0 + m_part, 2)
    changed = (s_raw != normalized)
    return normalized, meters, changed


def validate_open_date(raw: Any) -> tuple[str, str | None]:
    """ตรวจสอบวันเปิดใช้งาน: คืนค่า (ข้อความสำหรับแสดง, คำเตือนหากอ่านไม่ออกหรือข้อมูลไม่ครบ)"""
    if raw is None or str(raw).strip() == "":
        return "ไม่มีข้อมูล", None
    if isinstance(raw, (dt.datetime, dt.date)):
        be_year = raw.year + 543 if raw.year < 2400 else raw.year
        return f"{raw.day:02d}/{raw.month:02d}/{be_year}", None

    s = to_arabic(raw)
    # กรณีมีเฉพาะปี เช่น "2569" หรือ "2558"
    if re.fullmatch(r"\d{4}", s):
        return s, "มีเฉพาะปี ขาดวันและเดือน (ควรให้แขวงเติมให้ครบ)"

    # กรณีรูปแบบ dd/mm/yyyy หรือ dd-mm-yyyy
    m_slash = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})", s)
    if m_slash:
        d, mo, y = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        if not (1 <= d <= 31 and 1 <= mo <= 12):
            return s, f"วัน/เดือนไม่อยู่ในช่วงที่ถูกต้อง ({s})"
        return s, None

    # กรณีรูปแบบไทย เช่น "22 พ.ค.2563", "07 ก.ค. 59", "16 ก.ค. 2562"
    m_th = re.fullmatch(r"(\d{1,2})\s*([^\d\s]+)\s*(\d{2,4})", s)
    if m_th:
        d = int(m_th.group(1))
        mon_txt = m_th.group(2)
        if mon_txt in THAI_MONTHS and 1 <= d <= 31:
            return s, None

    return s, f"รูปแบบวันที่อ่านไม่ออกหรือไม่มาตรฐาน: '{s}' (ควรแก้ก่อนนำเข้า)"


def clean_str(val: Any, default: str = "ไม่มีข้อมูล") -> str:
    if val is None:
        return default
    s = str(val).strip()
    return s if s else default


def build_khonkaen_registry(xlsx_path: pathlib.Path) -> dict[str, Any]:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    ws_all = wb["จำนวนเครื่องกั้นถนน ทั้งหมด"]
    ws_bn = wb["เครื่องกั้นถนน บัวใหญ่-หนองคาย"]

    # ดึงคอลัมน์ผู้ดูแลและประกันอุปกรณ์จากชีต บัวใหญ่-หนองคาย (หัวตารางแถว 2-3, ข้อมูลเริ่มแถว 4)
    bn_extra: dict[str, dict[str, str]] = {}
    for r in range(4, ws_bn.max_row + 1):
        seq = ws_bn.cell(r, 1).value
        if not isinstance(seq, (int, float)):
            continue
        km_raw = ws_bn.cell(r, 3).value
        km_norm, _, _ = normalize_km(km_raw)
        contract = clean_str(ws_bn.cell(r, 5).value, "")
        srt_care = clean_str(ws_bn.cell(r, 6).value, "")
        warranty = clean_str(ws_bn.cell(r, 15).value, "")
        if contract:
            owner = f"ผู้รับจ้าง (สัญญา {contract})"
        elif srt_care:
            owner = "การรถไฟฯ"
        else:
            owner = "ไม่มีข้อมูล"
        bn_extra[km_norm] = {
            "owner": owner,
            "warranty": warranty if warranty else "ไม่มีข้อมูล",
        }

    gates: list[dict[str, Any]] = []
    km_changes: list[dict[str, str]] = []
    date_warnings: list[dict[str, Any]] = []
    owner_counts = {"ผู้รับจ้าง": 0, "การรถไฟฯ": 0, "ไม่มีข้อมูล": 0}

    for r in range(5, ws_all.max_row + 1):
        seq = ws_all.cell(r, 1).value
        if not isinstance(seq, (int, float)):
            continue
        raw_km = ws_all.cell(r, 2).value
        km_norm, km_meters, changed = normalize_km(raw_km)
        if changed:
            km_changes.append({"seq": int(seq), "raw": str(raw_km), "normalized": km_norm})

        between = clean_str(ws_all.cell(r, 3).value)
        gate_type = clean_str(ws_all.cell(r, 4).value)
        system = clean_str(ws_all.cell(r, 5).value)
        brand = clean_str(ws_all.cell(r, 6).value)
        installer = clean_str(ws_all.cell(r, 7).value)
        ton = clean_str(ws_all.cell(r, 8).value)
        raw_open_date = ws_all.cell(r, 9).value
        open_date, date_warn = validate_open_date(raw_open_date)
        note = clean_str(ws_all.cell(r, 10).value)

        out_dt = ws_all.cell(r, 11).value
        in_dt = ws_all.cell(r, 12).value
        double_track = "ในทางคู่" if (in_dt and str(in_dt).strip()) else "นอกทางคู่"

        extra = bn_extra.get(km_norm, {})
        owner = extra.get("owner", "ไม่มีข้อมูล")
        warranty = extra.get("warranty", "ไม่มีข้อมูล")

        if owner.startswith("ผู้รับจ้าง"):
            owner_counts["ผู้รับจ้าง"] += 1
        elif owner == "การรถไฟฯ":
            owner_counts["การรถไฟฯ"] += 1
        else:
            owner_counts["ไม่มีข้อมูล"] += 1

        if date_warn:
            date_warnings.append({
                "seq": int(seq),
                "km": km_norm,
                "ton": ton,
                "raw_date": str(raw_open_date),
                "warning": date_warn,
            })

        gates.append({
            "seq": int(seq),
            "source_row": r,
            "km": km_norm,
            "km_raw": str(raw_km),
            "km_meters": km_meters,
            "khaeng": "ขอนแก่น",
            "ton": ton,
            "between": between,
            "type": gate_type,
            "system": system,
            "brand": brand,
            "installer": installer,
            "double_track": double_track,
            "open_date": open_date,
            "date_warning": date_warn,
            "owner": owner,
            "warranty": warranty,
            "note": note,
        })

    return {
        "_source": "data/source/ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx",
        "_sheet": ws_all.title,
        "khaeng": "ขอนแก่น",
        "total": len(gates),
        "km_normalized_count": len(km_changes),
        "km_normalized_examples": km_changes,
        "date_warning_count": len(date_warnings),
        "date_warnings": date_warnings,
        "owner_counts": owner_counts,
        "gates": gates,
    }


def build_all_units_and_tons(xlsx_path: pathlib.Path) -> dict[str, Any]:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    ws = wb["Sheet1"]

    type_cols = [("ก.0", 14), ("ก.1", 15), ("ก.2", 16), ("ก.3", 17), ("ก.4", 18), ("ข.1", 19), ("ข.2", 20)]
    units: list[dict[str, Any]] = []
    cur_unit: dict[str, Any] | None = None
    cur_ton_name = ""

    for r in range(4, ws.max_row + 1):
        seq = ws.cell(r, 1).value
        khaeng_full = ws.cell(r, 2).value
        if isinstance(seq, (int, float)) and khaeng_full:
            full_clean = str(khaeng_full).strip()
            short_name, center = KHAENG_SHORT_MAP[full_clean]
            cur_unit = {
                "seq": int(seq),
                "name": short_name,
                "full_name": full_clean,
                "center": center,
                "total": 0,
                "by_type": {t: 0 for t, _ in type_cols},
                "tons": [],
            }
            units.append(cur_unit)
            cur_ton_name = ""
            continue

        if cur_unit is None:
            continue

        ton_cell = ws.cell(r, 3).value
        st1 = clean_str(ws.cell(r, 10).value, "")
        st2 = clean_str(ws.cell(r, 11).value, "")
        dist = clean_str(ws.cell(r, 13).value, "")
        note = clean_str(ws.cell(r, 22).value, "")

        counts = {}
        row_total = 0
        for t_name, col_idx in type_cols:
            v = ws.cell(r, col_idx).value
            n = int(v) if isinstance(v, (int, float)) else 0
            counts[t_name] = n
            row_total += n
            cur_unit["by_type"][t_name] += n
        cur_unit["total"] += row_total

        if ton_cell and str(ton_cell).strip():
            cur_ton_name = re.sub(r"\s+", " ", str(ton_cell).strip())
            cur_unit["tons"].append({
                "name": cur_ton_name,
                "short_name": cur_ton_name.replace("นายตรวจสาย", "").strip(),
                "area": f"{st1} – {st2}".strip(" –") if (st1 or st2) else "ไม่มีข้อมูล",
                "distance": dist or "ไม่มีข้อมูล",
                "total": row_total,
                "by_type": counts,
                "note": note,
            })
        elif row_total > 0 or st1 or st2:
            # แถวย่อยของตอนเดียวกัน (เช่น นายตรวจสายมักกะสัน มักกะสัน–บางจาก) ให้รวมยอดเข้าตอนเดิมและต่อข้อความพื้นที่
            last_ton = cur_unit["tons"][-1]
            last_ton["total"] += row_total
            for t_name, _ in type_cols:
                last_ton["by_type"][t_name] += counts[t_name]
            extra_area = f"{st1} – {st2}".strip(" –")
            if extra_area:
                last_ton["area"] = f"{last_ton['area']} / {extra_area}"

    grand_total = sum(u["total"] for u in units)
    grand_by_type = {t: sum(u["by_type"][t] for u in units) for t, _ in type_cols}
    return {
        "_source": "data/source/เขตพื้นที่รับผิดชอบ-สส.xlsx",
        "units_count": len(units),
        "tons_count": sum(len(u["tons"]) for u in units),
        "grand_total": grand_total,
        "grand_by_type": grand_by_type,
        "units": units,
    }


def main() -> None:
    root = pathlib.Path(__file__).resolve().parent.parent
    kk_xlsx = root / "data" / "source" / "ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx"
    area_xlsx = root / "data" / "source" / "เขตพื้นที่รับผิดชอบ-สส.xlsx"

    reg = build_khonkaen_registry(kk_xlsx)
    units_data = build_all_units_and_tons(area_xlsx)

    assert reg["total"] == 180, f"คาดว่าได้ 180 เครื่อง แต่ได้ {reg['total']}"
    assert units_data["units_count"] == 14, f"คาดว่าได้ 14 แขวง แต่ได้ {units_data['units_count']}"
    assert units_data["grand_total"] == 1234, f"คาดว่ายอดรวม 1234 แต่ได้ {units_data['grand_total']}"

    out_reg = root / "data" / "registry_khonkaen.json"
    out_units = root / "data" / "units_all_tons.json"
    out_reg.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
    out_units.write_text(json.dumps(units_data, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[OK] สร้าง {out_reg.name}: {reg['total']} เครื่อง, normalize กม. {reg['km_normalized_count']} รายการ, เตือนวันที่ {reg['date_warning_count']} รายการ")
    print(f"     ผู้ดูแล: {reg['owner_counts']}")
    for w in reg["date_warnings"]:
        print(f"     - คำเตือนวันที่ seq={w['seq']} กม.{w['km']} ({w['ton']}): raw={w['raw_date']!r} -> {w['warning']}")
    print(f"[OK] สร้าง {out_units.name}: {units_data['units_count']} แขวง, {units_data['tons_count']} ตอน, รวม {units_data['grand_total']} เครื่อง")
    print(f"     แยกชนิดทั้งประเทศ: {units_data['grand_by_type']}")


if __name__ == "__main__":
    main()

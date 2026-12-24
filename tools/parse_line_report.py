#!/usr/bin/env python3
"""ตัวอ่านข้อความรายงานประจำวันจาก LINE และตัวจับคู่ กม. กับทะเบียนเครื่องกั้น"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
from collections import Counter
from typing import Any

import daily_report_lines as drl

THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")

THAI_MONTHS = [
    "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]
THAI_MONTH_MAP = {
    **{m: idx + 1 for idx, m in enumerate(THAI_MONTHS)},
    "มค": 1, "มกราคม": 1,
    "กพ": 2, "กุมภาพันธ์": 2,
    "มีค": 3, "มีนาคม": 3,
    "เมย": 4, "เมษายน": 4,
    "พค": 5, "พฤษภาคม": 5,
    "มิย": 6, "มิถุนายน": 6,
    "กค": 7, "กรกฎาคม": 7,
    "สค": 8, "สิงหาคม": 8,
    "กย": 9, "กันยายน": 9,
    "ตค": 10, "ตุลาคม": 10,
    "พย": 11, "พฤศจิกายน": 11,
    "ธค": 12, "ธันวาคม": 12,
}

_THAI_DATE_PREFIX_RE = re.compile(
    r"^(?:ประจำ\s*วัน\s*(?:(?:จันทร์|อังคาร|พุธ|พฤหัสบดี|พฤหัส|ศุกร์|เสาร์|อาทิตย์)\s*)?(?:ที่\s*)?|"
    r"(?:วัน\s*)?(?:จันทร์|อังคาร|พุธ|พฤหัสบดี|พฤหัส|ศุกร์|เสาร์|อาทิตย์)\s*(?:ที่\s*)?|"
    r"ประจำ\s*วันที่\s*|วันที่\s*)"
)


# จำนวนที่บอกคนหลังอ่านรายงานประจำวัน
REPORT_COUNT_KEYS = ("items_count", "unread_count", "station_count", "inactive_count")


def _strip_thai_date_prefix(raw: str) -> str:
    return _THAI_DATE_PREFIX_RE.sub("", raw.strip()).strip()


def _gate_between(g: dict[str, Any]) -> str:
    return g.get("between") or g.get("between_stations") or ""


def _gate_type(g: dict[str, Any]) -> str:
    return g.get("type") or g.get("gate_type") or ""


def _candidate_dict(g: dict[str, Any], diff_m: float, transposed_hint: bool = False) -> dict[str, Any]:
    d: dict[str, Any] = {
        "km": g["km"],
        "between": _gate_between(g),
        "ton": g.get("ton", ""),
        "type": _gate_type(g),
        "diff_m": diff_m,
    }
    if "id" in g:
        d["gate_id"] = g["id"]
    if transposed_hint:
        d["transposed_hint"] = True
    return d


def to_arabic(text: str) -> str:
    return text.translate(THAI_DIGITS).strip()


def find_transposed_km_candidates(km_int: int, m_part: float, gates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """ตรวจจับกรณีพิมพ์เลข กม. สลับหลัก 2 หลักติดกัน เช่น 479+029.00 <-> 497+029.00"""
    s = str(km_int)
    swapped_nums: set[int] = set()
    for i in range(len(s) - 1):
        if s[i] != s[i + 1]:
            cand = s[:i] + s[i + 1] + s[i] + s[i + 2:]
            swapped_nums.add(int(cand))
    hits: list[dict[str, Any]] = []
    for g in gates:
        g_km = int(g["km_meters"] // 1000)
        g_m = round(g["km_meters"] % 1000, 2)
        if g_km in swapped_nums and abs(g_m - m_part) <= 50.0:
            hits.append(g)
    return hits


def match_km(
    raw_km: str,
    gates: list[dict[str, Any]],
    max_dist_m: float = 50.0,
) -> dict[str, Any]:
    """
    จับคู่ข้อความ กม. จากรายงาน LINE/เว็บเดิม กับทะเบียนเครื่องกั้นในแขวงเดียวกัน
    กติกา:
    - รูปแบบ กม./เสา (เช่น 486/5-6 หรือ สทบ.468/11-22): ขึ้น "กม. ไม่ตรงทะเบียน" เสมอ (เสา n ~ n * 50 ม.)
    - รูปแบบ กม.+เมตร: หาเครื่องกั้นในทะเบียนที่ใกล้ที่สุด ถ้าห่าง <= 50 ม. (เครื่องเดียว) จับคู่ให้และบอกระยะต่าง
    - ถ้าห่าง > 50 ม. หรือกำกวม (มีหลายเครื่องในระยะ <= 50 ม.): ขึ้น "กม. ไม่ตรงทะเบียน" พร้อมตัวเลือกใกล้ที่สุด
    """
    cleaned = re.sub(r"\s+", "", to_arabic(raw_km))
    cleaned_no_prefix = re.sub(r"^(?:กม\.?|สทบ\.?)+", "", cleaned)

    # 1. กรณีรูปแบบ กม./เสา เช่น 468/11-22 หรือ 486/5-6
    m_pole = re.fullmatch(r"(\d+)/(\d+)(?:-(\d+))?", cleaned_no_prefix)
    if m_pole:
        km_num = int(m_pole.group(1))
        pole_n = int(m_pole.group(2))
        est_meters = km_num * 1000.0 + pole_n * 50.0
        ranked = sorted(gates, key=lambda g: abs(g["km_meters"] - est_meters))
        candidates = [
            _candidate_dict(g, round(abs(g["km_meters"] - est_meters), 2))
            for g in ranked[:3]
        ]
        return {
            "status": "กม. ไม่ตรงทะเบียน",
            "matched": False,
            "reason": "รูปแบบ กม./เสา ต้องให้คนเลือกเครื่องกั้นเอง",
            "input": raw_km,
            "estimated_km": f"{km_num:03d}+{pole_n * 50:06.2f}",
            "matched_gate": None,
            "diff_m": None,
            "candidates": candidates,
        }

    # 2. กรณีรูปแบบมาตรฐาน กม.+เมตร (เช่น 241+515, 486+254.30, 561+705.50)
    m_km = re.fullmatch(r"(\d+)\+(\d+(?:\.\d+)?)", cleaned_no_prefix)
    if not m_km:
        return {
            "status": "กม. ไม่ตรงทะเบียน",
            "matched": False,
            "reason": "รูปแบบ กม. ไม่สามารถอ่านเป็น กม.+เมตร ได้",
            "input": raw_km,
            "matched_gate": None,
            "diff_m": None,
            "candidates": [],
        }

    km_part = int(m_km.group(1))
    m_part = float(m_km.group(2))
    target_meters = km_part * 1000.0 + m_part

    ranked = sorted(gates, key=lambda g: abs(g["km_meters"] - target_meters))
    within = [g for g in ranked if abs(g["km_meters"] - target_meters) <= max_dist_m]

    if len(within) == 1:
        best = within[0]
        diff_m = round(abs(best["km_meters"] - target_meters), 2)
        matched_info: dict[str, Any] = {
            "km": best["km"],
            "between": _gate_between(best),
            "ton": best.get("ton", ""),
            "type": _gate_type(best),
        }
        if "id" in best:
            matched_info["id"] = best["id"]
        return {
            "status": "จับคู่ได้",
            "matched": True,
            "reason": "ตรงกับทะเบียน" if diff_m == 0 else f"กม. ห่างทะเบียน {diff_m:.2f} ม. (<= {int(max_dist_m)} ม.)",
            "input": raw_km,
            "matched_gate": matched_info,
            "diff_m": diff_m,
            "candidates": [],
        }

    # กำกวม (มีหลายเครื่องในระยะ <= 50 ม.) หรือห่างเกิน 50 ม.
    transposed = find_transposed_km_candidates(km_part, m_part, gates)
    cand_pool = transposed + [g for g in ranked[:3] if g not in transposed]
    candidates = [
        _candidate_dict(g, round(abs(g["km_meters"] - target_meters), 2), transposed_hint=(g in transposed))
        for g in cand_pool[:4]
    ]
    if len(within) > 1:
        reason = f"พบเครื่องกั้น {len(within)} เครื่องในระยะ <= {int(max_dist_m)} ม. (กำกวม)"
    elif transposed:
        reason = f"ห่างทะเบียนเกิน {int(max_dist_m)} ม. และพบเลข กม. ที่อาจพิมพ์สลับหลัก ({transposed[0]['km']})"
    elif ranked:
        nearest_diff = round(abs(ranked[0]["km_meters"] - target_meters), 2)
        reason = f"ห่างจากเครื่องกั้นที่ใกล้ที่สุด {nearest_diff:.2f} ม. (เกิน {int(max_dist_m)} ม.)"
    else:
        reason = "ไม่พบเครื่องกั้นในทะเบียน"

    return {
        "status": "กม. ไม่ตรงทะเบียน",
        "matched": False,
        "reason": reason,
        "input": raw_km,
        "matched_gate": None,
        "diff_m": round(abs(ranked[0]["km_meters"] - target_meters), 2) if ranked else None,
        "candidates": candidates,
    }


def extract_symptom(text: str) -> str:
    if "คานลงแล้วไม่ขึ้น" in text:
        return "คานลงแล้วไม่ขึ้น"
    if "คานลงช้า" in text:
        return "คานลงช้า"
    if "คานไม่ลง" in text:
        return "คานไม่ลง"
    if "ไฟวาบไม่ติด" in text:
        return "ไฟวาบไม่ติด"
    if "ไม่ทำงานด้านขบวนขึ้นหรือลง" in text:
        return "ไม่ทำงานด้านขบวนขึ้นหรือลง"
    if "ขัดข้อง" in text and "คานต้น" in text:
        return "อื่นๆ (คานต้น เอ.ขัดข้อง)"
    return ""


def extract_cause(text: str) -> str:
    if any(k in text for k in ("ขโมย", "งัดตู้", "ลัก")):
        return "โจรกรรม/ทำลายทรัพย์สิน"
    if any(k in text for k in ("หม้อแปลง", "ตัวต้านทาน", "สายไฟ", "ไฟฟ้า")):
        return "ระบบไฟฟ้า"
    if any(k in text for k in ("นับล้อ", "นับเพลา", "เพลาล้อ", "ไฟตอน", "เซนเซอร์", "เซ็นเซอร์", "ควบคุม")):
        return "ระบบควบคุม"
    if any(k in text for k in ("ไฮดรอลิค", "มอเตอร์", "เฟือง", "สปริง", "สลัก", "กลไก", "โซ่", "ลวดสลิง")):
        return "กลไกคาน"
    if any(k in text for k in ("น้ำท่วม", "อุทกภัย")):
        return "อุทกภัย"
    if any(k in text for k in ("ชน", "อุบัติเหตุ")):
        return "อุบัติเหตุ"
    return "ไม่ทราบสาเหตุ"


def extract_work_status(text: str) -> str:
    if "แก้ไขแล้ว" in text:
        return "แก้ไขแล้ว"
    if "รออะไหล่" in text:
        return "รออะไหล่"
    if "รอดำเนินการ" in text:
        return "รอดำเนินการ"
    if "กำลัง" in text:
        return "กำลังดำเนินการ"
    return ""


def normalize_thai_date(txt: str) -> str:
    s = re.sub(r"\.\.+", ".", to_arabic(txt))
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"([ก-ฮ]\.)\s*(\d{2,4})", r"\1 \2", s)
    return s


def extract_telegram_and_date(text: str) -> tuple[str, str]:
    tel = ""
    date_txt = ""
    m_tam = re.search(
        r"ตาม\s+(?:โทรเลข|ท\.)\s*([^\s]+)\s+เลขที่\s*([^\s]+)\s+(?:ลงวันที่|ลว\.?)\s*(\d{1,2}\s*[^\s\d]+\s*\d{2,4})",
        text,
    )
    if m_tam:
        prefix = m_tam.group(1).strip()
        if not prefix.startswith("ท."):
            prefix = f"ท.{prefix}"
        tel = f"{prefix} เลขที่ {m_tam.group(2).strip()}"
        date_txt = normalize_thai_date(m_tam.group(3))
        return tel, date_txt

    m_tel = re.search(
        r"โทรเลข\s+([^\s]+\.(?:\s*\d+[^\s]*|[^\s]*)|[^\s]+)\s+ลว\.?\s*(\d{1,2}\s*[^\s\d]+\s*\d{2,4})",
        text,
    )
    if m_tel:
        tel = re.sub(r"\s+", " ", m_tel.group(1)).strip()
        date_txt = normalize_thai_date(m_tel.group(2))
        return tel, date_txt

    m_tam_only = re.search(r"ตาม\s+(?:โทรเลข|ท\.)\s*([^\s]+)\s+เลขที่\s*([^\s]+)", text)
    if m_tam_only:
        prefix = m_tam_only.group(1).strip()
        if not prefix.startswith("ท."):
            prefix = f"ท.{prefix}"
        tel = f"{prefix} เลขที่ {m_tam_only.group(2).strip()}"
    else:
        m_tel_only = re.search(r"โทรเลข\s+([^\s]+\.(?:\s*\d+[^\s]*|[^\s]*)|[^\s]+)", text)
        if m_tel_only:
            tel = re.sub(r"\s+", " ", m_tel_only.group(1)).strip()

    m_date = re.search(r"(?:ชำรุดวันที่|ลงวันที่|ลว\.?)\s*(\d{1,2}\s*[^\s\d]+\s*\d{2,4})", text)
    if m_date:
        date_txt = normalize_thai_date(m_date.group(1))
    return tel, date_txt


def _report_item(
    raw_km: str, body: str, scope: str, report_date: str, gates: list[dict[str, Any]]
) -> dict[str, Any]:
    """ข้อมูลของเครื่องกั้นหนึ่งเครื่องจากข้อความหนึ่งรายการ"""
    km_res = match_km(raw_km, gates) if raw_km else {"status": "ไม่พบ กม.", "matched": False}
    tel, fault_date = extract_telegram_and_date(body)
    work_status = extract_work_status(body)
    return {
        "scope": scope or "ไม่ระบุ",
        "raw_km": raw_km,
        "km_match": km_res,
        "km_display": km_res["matched_gate"]["km"] if km_res.get("matched") else raw_km,
        "symptom": extract_symptom(body) or "ยังไม่ระบุ",
        "cause": extract_cause(body),
        "work_status": work_status or "—",
        "telegram": tel or "—",
        "date": fault_date or report_date,
        "is_closed_today": work_status == "แก้ไขแล้ว",
        "raw_text": body,
    }


def parse_line_message(text: str, gates: list[dict[str, Any]]) -> dict[str, Any]:
    """อ่านเฉพาะรายการที่ขึ้นต้นแบบ "1)" ใช้กับข้อความแจ้งเหตุระหว่างวัน (รายงานประจำวันใช้ parse_daily_report)"""
    lines = [ln.strip() for ln in to_arabic(text).splitlines() if ln.strip()]
    report_date = ""
    scope_section = ""
    items: list[dict[str, Any]] = []
    out_of_service: list[dict[str, Any]] = []

    i = 0
    while i < len(lines):
        ln = lines[i]
        m_date = re.search(r"ประจำวันที่\s*(\d{1,2}\s*[^\d\s]+\s*\d{2,4})", ln)
        if m_date and not report_date:
            report_date = normalize_thai_date(m_date.group(1))

        if "นอกทางโครงการทางคู่" in ln:
            scope_section = "นอกทางคู่"
        elif "ในเขตโครงการทางคู่" in ln:
            scope_section = "ในทางคู่"

        # ตรวจจับรายการ ก.3 ไม่ได้ใช้งานที่ระบุแบบบรรทัดสรุป
        if "ไม่ได้ใช้งาน" in ln:
            kms = re.findall(r"(?:กม\.?\s*|สทบ\.?\s*)(\d+(?:\+\d+(?:\.\d+)?|/\d+(?:-\d+)?))", ln)
            for km_raw in kms:
                out_of_service.append({
                    "raw_km": km_raw,
                    "match": match_km(km_raw, gates),
                    "note": ln,
                })

        # ตรวจจับรายการที่มีเลขลำดับ เช่น "1) กม.481+724.00 ..."
        m_item = re.match(r"^\d+\)\s*(.+)$", ln)
        if m_item:
            body = m_item.group(1)
            # รวมบรรทัดถัดไปถ้าขึ้นต้นด้วย เวลา หรือไม่ใช่หัวข้อ/เลขข้อใหม่
            while i + 1 < len(lines) and not re.match(r"^(\d+\)|ก\.\d|ข\.\d|นอกทาง|ในเขต|-แก้ไข|เครื่องกั้น)", lines[i + 1]):
                i += 1
                body += " " + lines[i]

            m_km = re.search(r"(?:กม\.?\s*)?((?:สทบ\.?\s*)?\d+(?:\+\d+(?:\.\d+)?|/\d+(?:-\d+)?))", body)
            raw_km = m_km.group(1).strip() if m_km else ""
            items.append(_report_item(raw_km, body, scope_section, report_date, gates))
        i += 1

    return {
        "report_date": report_date,
        "items_count": len(items),
        "items": items,
        "out_of_service": out_of_service,
    }


def parse_daily_report(text: str, gates: list[dict[str, Any]]) -> dict[str, Any]:
    """อ่านรายงานประจำวันทุกรูปแบบที่พบ คืนรายการเครื่องกั้น พร้อมสิ่งที่แยกออกและบรรทัดที่อ่านไม่ออก"""
    norm = to_arabic(text)
    m_date = re.search(r"ประจำวันที่\s*(\d{1,2}\s*[^\d\s]+\s*\d{2,4})", norm)
    report_date = normalize_thai_date(m_date.group(1)) if m_date else ""
    entries = drl.read_entries(norm)
    items = [
        _report_item(km, e.text, e.scope, report_date, gates)
        for e in entries if e.kind == drl.FAULT for km in e.kms
    ]
    unread = [{"text": e.text, "kms": e.kms, "reason": e.reason} for e in entries if e.kind == drl.UNREAD]
    return {
        "report_date": report_date,
        "items_count": len(items),
        "items": items,
        "out_of_service": [
            {"raw_km": km, "match": match_km(km, gates), "note": e.text}
            for e in entries if e.kind == drl.NOT_IN_USE for km in e.kms
        ],
        "unread": unread,
        "unread_count": len(unread),
        "station_count": sum(e.kind == drl.STATION for e in entries),
        "inactive_count": sum(len(e.kms) for e in entries if e.kind == drl.INACTIVE),
    }


def _date_parts(raw: str | None, *, slash: bool) -> tuple[int, int, int] | None:
    """แยกวันที่ที่รู้จักรูปแบบเป็น (ปี ค.ศ., เดือน, วัน) โดยยังไม่ตรวจว่ามีในปฏิทินหรือไม่"""
    s = _strip_thai_date_prefix(normalize_thai_date(str(raw or "")))
    m_iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    m_slash = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})", s) if slash else None
    m_th = re.fullmatch(r"(\d{1,2})\s*([^\d\s]+)\s*(\d{2,4})", s)
    if m_iso:
        y, m, d = (int(x) for x in m_iso.groups())
    elif m_slash:
        d, m, y = (int(x) for x in m_slash.groups())
    elif m_th and m_th.group(2) in THAI_MONTH_MAP:
        d, m, y = int(m_th.group(1)), THAI_MONTH_MAP[m_th.group(2)], int(m_th.group(3))
    else:
        return None
    if y < 100 and not m_iso:
        y += 2500 - 543
    elif y >= 2400:
        y -= 543
    return y, m, d


def date_to_iso(raw: str | None, *, slash: bool = False) -> str | None:
    """แปลงวันที่ไทยหรือ YYYY-MM-DD เป็น YYYY-MM-DD (อ่านไม่ได้หรือไม่มีในปฏิทิน = None) slash=True รับ 10/11/2569 ด้วย"""
    parts = _date_parts(raw, slash=slash)
    if parts is None:
        return None
    try:
        return dt.date(*parts).isoformat()
    except ValueError:
        return None


def is_impossible_date(raw: str | None) -> bool:
    """รูปแบบเป็นวันที่ แต่ไม่มีวันนั้นในปฏิทิน เช่น 31 พ.ย. (รูปแบบที่ไม่รู้จักไม่นับ)"""
    return _date_parts(raw, slash=True) is not None and date_to_iso(raw, slash=True) is None


def unreadable_date_reason(*raw_dates: str) -> str:
    return f"อ่านวันที่ไม่ได้: {', '.join(dict.fromkeys(raw_dates))} ไม่มีในปฏิทิน"


def iso_to_thai_short(iso_str: str | None) -> str:
    if not iso_str:
        return ""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(iso_str).strip()[:10])
    if not m:
        return str(iso_str)
    y_be = str(int(m.group(1)) + 543)[-2:]
    mon = THAI_MONTHS[int(m.group(2)) - 1]
    return f"{int(m.group(3))} {mon} {y_be}"


def parse_line_type_counts(text: str) -> dict[tuple[str, str], int]:
    """อ่านจำนวนเครื่องกั้นแยก (ในทางคู่/นอกทางคู่, ชนิด) จากรายงานประจำวัน LINE"""
    counts: dict[tuple[str, str], int] = {}
    scope = ""
    for raw_ln in to_arabic(text).splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        if "นอกทางโครงการทางคู่" in ln:
            scope = "นอกทางคู่"
            continue
        if "ในเขตโครงการทางคู่" in ln:
            scope = "ในทางคู่"
            continue
        m = re.match(r"^([กข]\.\d)\s*=\s*(\d+)\s*แห่ง", ln)
        if m and scope:
            counts[(scope, m.group(1))] = int(m.group(2))
    return counts


KHAENG_ALIAS_MAP: dict[str, str] = {
    "ภาคกลาง": "ภาคกลาง",
    "ภก": "ภาคกลาง",
    "กท": "ภาคกลาง",
    "กรุงเทพ": "ภาคกลาง",
    "ย่านพิเศษ": "ย่านพิเศษ",
    "ยพ": "ย่านพิเศษ",
    "อยุธยา": "อยุธยา",
    "อย": "อยุธยา",
    "ธนบุรี": "ธนบุรี",
    "ธบ": "ธนบุรี",
    "แก่งคอย": "แก่งคอย",
    "กค": "แก่งคอย",
    "ลำชี": "ลำชี",
    "ลช": "ลำชี",
    "ขอนแก่น": "ขอนแก่น",
    "ขอ": "ขอนแก่น",
    "นครสวรรค์": "นครสวรรค์",
    "นว": "นครสวรรค์",
    "ลำปาง": "ลำปาง",
    "ลป": "ลำปาง",
    "หัวหิน": "หัวหิน",
    "หห": "หัวหิน",
    "ทุ่งสง": "ทุ่งสง",
    "ทส": "ทุ่งสง",
    "หาดใหญ่": "หาดใหญ่",
    "หใ": "หาดใหญ่",
    "หด": "หาดใหญ่",
    "ฉะเชิงเทรา": "ฉะเชิงเทรา",
    "ฉช": "ฉะเชิงเทรา",
    "ฉท": "ฉะเชิงเทรา",
    "ศรีราชา": "ศรีราชา",
    "ศช": "ศรีราชา",
    "ศศ": "ศรีราชา",
}

CANONICAL_GATE_TYPES = {"ก.0", "ก.1", "ก.2", "ก.3", "ก.4", "ข.1", "ข.2"}
_NON_GATE_KEYWORDS = ("ไฟกระพริบ", "ป้ายจราจร", "ป้ายหยุด", "เซ็นเซอร์", "เซนเซอร์", "สัญญาณไฟจราจร")


def _is_non_gate_type(raw_type: str | None) -> bool:
    txt = to_arabic(raw_type or "")
    if not txt or txt in CANONICAL_GATE_TYPES:
        return False
    return any(k in txt for k in _NON_GATE_KEYWORDS)


def _normalize_scope_name(raw_scope: str | None) -> str:
    s = to_arabic(raw_scope or "")
    if "นอก" in s and "ทางคู่" in s:
        return "นอกทางคู่"
    if "ใน" in s and "ทางคู่" in s:
        return "ในทางคู่"
    return ""

CANONICAL_SYMPTOMS = {
    "คานลงแล้วไม่ขึ้น",
    "คานลงช้า",
    "คานไม่ลง",
    "ไฟวาบไม่ติด",
    "ไม่ทำงานด้านขบวนขึ้นหรือลง",
}

CANONICAL_CAUSES = {
    "โจรกรรม/ทำลายทรัพย์สิน",
    "ระบบไฟฟ้า",
    "ระบบควบคุม",
    "กลไกคาน",
    "อุทกภัย",
    "อุบัติเหตุ",
    "งานก่อสร้างภายนอก",
    "ไม่ทราบสาเหตุ",
}


def normalize_khaeng_name(raw_name: str | None, known_khaengs: list[str] | None = None) -> str:
    """แปลงชื่อแขวงหรือตัวย่อ (เช่น 'สสญ.ขอ.', 'แขวงบำรุงรักษาอาณัติสัญญาณขอนแก่น') เป็นชื่อแขวงมาตรฐาน"""
    text = to_arabic(raw_name or "")
    if not text:
        return ""
    candidates = list(known_khaengs or []) + [k for k in KHAENG_ALIAS_MAP if len(k) > 2]
    for k in candidates:
        if k and k in text:
            return KHAENG_ALIAS_MAP.get(k, k)
    cleaned = re.sub(r"(?:แขวงบำรุงรักษาอาณัติสัญญาณ|แขวงฯ?|สสญ\.?)", "", text)
    cleaned = re.sub(r"[\s().]+", "", cleaned)
    if cleaned in KHAENG_ALIAS_MAP:
        return KHAENG_ALIAS_MAP[cleaned]
    for abbr, full in KHAENG_ALIAS_MAP.items():
        if len(abbr) == 2 and re.search(rf"(?:^|[.\s(]){re.escape(abbr)}\.?(?:$|[.\s)])", text):
            return full
    return text.strip()


def detect_khaeng_in_text(text: str, known_khaengs: list[str] | None = None) -> tuple[str | None, list[str]]:
    """
    ตรวจจับชื่อแขวงจากข้อความ LINE โดยแยกจากชื่อสถานีในบรรทัดเหตุขัดข้อง
    คืน (ชื่อแขวงเดียวที่ชัดเจนหรือ None, รายชื่อแขวงทั้งหมดที่พบ)
    """
    norm_text = to_arabic(text or "")
    if not norm_text:
        return None, []
    valid_khaengs = set(KHAENG_ALIAS_MAP.values()) | set(known_khaengs or [])
    found: list[str] = []

    def _add_candidate(raw_tok: str) -> None:
        resolved = normalize_khaeng_name(raw_tok, known_khaengs)
        if resolved in valid_khaengs and resolved not in found:
            found.append(resolved)

    patterns = (
        r"แขวงบำรุงรักษาอาณัติสัญญาณ\s*([^\s().,]+)",
        r"ในเขตแขวง\s*(?:สสญ\.?)?\s*([^\s().,]+)",
        r"แขวง\s*([^\s().,]+)",
        r"สสญ\.?\s*([^\s().,]+)\.?",
    )
    for pat in patterns:
        for m in re.finditer(pat, norm_text):
            _add_candidate(m.group(1))

    if not found:
        header_lines = [ln.strip() for ln in norm_text.splitlines() if ln.strip()][:3]
        full_names = list(known_khaengs or []) + [k for k in KHAENG_ALIAS_MAP if len(k) > 2]
        for ln in header_lines:
            if any(tok in ln for tok in ("กม.", "สทบ.", "ระหว่าง", "-")):
                continue
            for name in full_names:
                if name and name in ln:
                    _add_candidate(name)

    if len(found) == 1:
        return found[0], found
    return None, found


def _normalize_symptom(raw_sym: str | None) -> str:
    txt = to_arabic(raw_sym or "")
    if not txt:
        return "ยังไม่ระบุ"
    if txt in CANONICAL_SYMPTOMS or txt.startswith("อื่นๆ"):
        return txt
    extracted = extract_symptom(txt)
    return extracted or txt


def _normalize_cause(raw_cause: str | None, fallback_text: str = "") -> str:
    txt = to_arabic(raw_cause or "")
    if txt in CANONICAL_CAUSES:
        return txt
    if any(k in txt for k in ("งานก่อสร้าง", "ผู้รับเหมา")):
        return "งานก่อสร้างภายนอก"
    if txt:
        inferred = extract_cause(txt)
        if inferred != "ไม่ทราบสาเหตุ":
            return inferred
    if fallback_text:
        return extract_cause(fallback_text)
    return "ไม่ทราบสาเหตุ"


def _build_item_proposal(
    raw_km: str,
    gates: list[dict[str, Any]],
    open_by_km: dict[str, dict[str, Any]],
    gate_id_by_km: dict[str, int | None],
    *,
    symptom: str,
    cause: str,
    work_status: str,
    usability: str,
    watchkeeper_status: str,
    telegram: str,
    fault_date: str,
    is_closed_today: bool,
    raw_text: str,
    note_prefix: str = "อ่านจากรายงานประจำวัน",
    extra_payload: dict[str, Any] | None = None,
    retired_gates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """สร้างข้อเสนอ open_fault หรือ fault_progress จากหนึ่งรายการเหตุขัดข้องโดยใช้ match_km"""
    extra = dict(extra_payload or {})
    if not raw_km.strip():
        km_res: dict[str, Any] = {
            "status": "กม. ไม่ตรงทะเบียน",
            "matched": False,
            "reason": "ไม่พบเลข กม. ในภาพ (ระบุแบบรวมจำนวน)",
            "candidates": [],
            "diff_m": None,
        }
    else:
        km_res = match_km(raw_km, gates)

    use_val = usability or ("ใช้ได้บางส่วน" if symptom == "คานลงช้า" else "ใช้ไม่ได้")
    guard_val = watchkeeper_status or "ยังไม่ระบุ"
    work_val = "แก้ไขแล้ว" if is_closed_today else (work_status if work_status not in ("—", "") else "รอดำเนินการ")

    if not km_res.get("matched"):
        retired_res = match_km(raw_km, retired_gates) if (raw_km.strip() and retired_gates) else None
        if retired_res and retired_res.get("matched"):
            rg = retired_res["matched_gate"]
            payload = {
                "raw_km": raw_km,
                "km": None,
                "retired_gate": {
                    "id": rg.get("id"),
                    "km": rg["km"],
                    "between": _gate_between(rg),
                    "ton": rg.get("ton", ""),
                },
                "reason": f"กม.{rg['km']} อยู่ในทะเบียนเป็น 'ยกเลิกแล้ว' (แจ้งเหตุไม่ได้จนกว่าจะเปิดกลับผ่านข้อเสนอปรับทะเบียน)",
                "candidates": [],
                "symptom": symptom or "ยังไม่ระบุ",
                "cause": cause,
                "usability": use_val,
                "watchkeeper_status": guard_val,
                "repair_status": work_val,
                "report_telegram": telegram or "—",
                "reported_at": fault_date,
                "is_closed_today": is_closed_today,
                "note": extra.get("note") or (f"{note_prefix} ({raw_text})" if raw_text else note_prefix),
                "raw_text": raw_text,
            }
            for k, v in extra.items():
                if k not in payload and v:
                    payload[k] = v
            return {
                "proposal_kind": "open_fault",
                "registry_change_kind": None,
                "gate_id": None,
                "fault_id": None,
                "raw_km": raw_km,
                "km_match_status": "ยกเลิกแล้ว",
                "km_diff_meters": retired_res.get("diff_m"),
                "proposed_payload": payload,
            }

        payload = {
            "raw_km": raw_km,
            "km": None,
            "reason": km_res.get("reason", "กม. ไม่ตรงทะเบียน"),
            "candidates": km_res.get("candidates", []),
            "symptom": symptom or "ยังไม่ระบุ",
            "cause": cause,
            "usability": use_val,
            "watchkeeper_status": guard_val,
            "repair_status": work_val,
            "report_telegram": telegram or "—",
            "reported_at": fault_date,
            "is_closed_today": is_closed_today,
            "note": extra.get("note") or (f"{note_prefix} ({raw_text})" if raw_text else note_prefix),
            "raw_text": raw_text,
        }
        for k, v in extra.items():
            if k not in payload and (v or isinstance(v, bool)):
                payload[k] = v
        return {
            "proposal_kind": "open_fault",
            "registry_change_kind": None,
            "gate_id": None,
            "fault_id": None,
            "raw_km": raw_km,
            "km_match_status": km_res.get("status", "กม. ไม่ตรงทะเบียน"),
            "km_diff_meters": km_res.get("diff_m"),
            "proposed_payload": payload,
        }

    mg = km_res["matched_gate"]
    km = mg["km"]
    gate_id = mg.get("id") or gate_id_by_km.get(km)
    existing = open_by_km.get(km)

    if existing is None:
        payload = {
            "km": km,
            "between": mg.get("between", ""),
            "type": mg.get("type", ""),
            "symptom": symptom or "ยังไม่ระบุ",
            "cause": cause,
            "usability": use_val,
            "watchkeeper_status": guard_val,
            "repair_status": work_val,
            "report_telegram": telegram or "—",
            "reported_at": fault_date,
            "is_closed_today": is_closed_today,
            "note": extra.get("note") or (f"{note_prefix} ({raw_text})" if raw_text else note_prefix),
            "raw_text": raw_text,
        }
        for k, v in extra.items():
            if k not in payload and (v or isinstance(v, bool)):
                payload[k] = v
        return {
            "proposal_kind": "open_fault",
            "registry_change_kind": None,
            "gate_id": gate_id,
            "fault_id": None,
            "raw_km": raw_km,
            "km_match_status": km_res.get("status", "จับคู่ได้"),
            "km_diff_meters": km_res.get("diff_m"),
            "proposed_payload": payload,
        }

    diffs: list[str] = []
    web_iso = date_to_iso(existing.get("reported_at") or existing.get("date"))
    line_iso = date_to_iso(fault_date)
    if web_iso and line_iso and web_iso != line_iso:
        diffs.append(f"วันที่ไม่ตรง (เว็บ {iso_to_thai_short(web_iso)} / LINE {fault_date})")
    web_work = existing.get("repair_status") or existing.get("work") or ""
    if work_status not in ("—", "") and web_work and work_status != web_work:
        diffs.append(f"สถานะใหม่ ({web_work} → {work_status})")
    if is_closed_today and not any("แก้ไขแล้ว" in d for d in diffs):
        diffs.append("แก้ไขแล้ววันนี้")
    web_tel = existing.get("report_telegram") or existing.get("tel") or "—"
    if telegram not in ("—", "") and web_tel in ("—", "", None):
        diffs.append(f"พบเลขโทรเลข {telegram}")
    # ความคืบหน้าใช้เฉพาะค่าที่ข้อความบอกจริง ค่าตั้งต้นของเหตุใหม่ห้ามไปทับเหตุเดิม
    stated: dict[str, str] = {}
    for key, value, label in (
        ("usability", usability, "สภาพการใช้งานใหม่"),
        ("watchkeeper_status", watchkeeper_status, "จัดคนเฝ้าใหม่"),
    ):
        if not value or value == "ยังไม่ระบุ":
            continue
        stated[key] = value
        if existing.get(key) and value != existing[key]:
            diffs.append(f"{label} ({existing[key]} → {value})")
    if not diffs:
        diffs.append("ข้อมูลตรงกับเหตุขัดข้องที่เปิดค้างอยู่")

    payload = {
        "km": km,
        "between": mg.get("between", ""),
        "repair_status": work_val if work_status not in ("—", "") or is_closed_today else web_work,
        "related_telegram": None if telegram in ("—", "") else telegram,
        "reported_at_line": fault_date,
        "is_closed_today": is_closed_today,
        "diff_summary": " · ".join(diffs),
        "has_change": not (len(diffs) == 1 and diffs[0].startswith("ข้อมูลตรง")),
        "note": f"เทียบรายงาน LINE: {' · '.join(diffs)}",
        "raw_text": raw_text,
        **stated,
    }
    for k, v in extra.items():
        if k not in payload and (v or isinstance(v, bool)):
            payload[k] = v
    return {
        "proposal_kind": "fault_progress",
        "registry_change_kind": None,
        "gate_id": gate_id,
        "fault_id": existing.get("id"),
        "raw_km": raw_km,
        "km_match_status": km_res.get("status", "จับคู่ได้"),
        "km_diff_meters": km_res.get("diff_m"),
        "proposed_payload": payload,
    }


def _build_type_mismatch_proposals(
    line_counts: dict[tuple[str, str], int],
    gates: list[dict[str, Any]],
    source_label: str = "รายงาน LINE",
) -> list[dict[str, Any]]:
    """เทียบยอดจำนวนเครื่องกั้นแยก (ในทางคู่/นอกทางคู่, ชนิด) กับทะเบียน"""
    if not line_counts:
        return []
    reg_counts = Counter((g["double_track"], _gate_type(g)) for g in gates)
    reported_types = sorted({t for _, t in line_counts})
    out: list[dict[str, Any]] = []
    for gate_type in reported_types:
        # ถ้าทะเบียนมีเครื่องชนิดนี้ที่ยังไม่รู้ว่าเป็นในหรือนอกทางคู่ ให้ข้ามไม่เสนอ 'ชนิดไม่ตรง'
        if any(
            _gate_type(g) == gate_type and g.get("double_track") not in ("ในทางคู่", "นอกทางคู่")
            for g in gates
        ):
            continue
        reg_out = reg_counts.get(("นอกทางคู่", gate_type), 0)
        reg_in = reg_counts.get(("ในทางคู่", gate_type), 0)
        line_out = line_counts.get(("นอกทางคู่", gate_type), 0)
        line_in = line_counts.get(("ในทางคู่", gate_type), 0)
        if (reg_out, reg_in) != (line_out, line_in):
            out.append({
                "proposal_kind": "registry_change",
                "registry_change_kind": "type_count_mismatch",
                "gate_id": None,
                "fault_id": None,
                "raw_km": None,
                "km_match_status": None,
                "km_diff_meters": None,
                "proposed_payload": {
                    "gate_type": gate_type,
                    "registry_total": reg_out + reg_in,
                    "registry_by_double_track": {"นอกทางคู่": reg_out, "ในทางคู่": reg_in},
                    "line_total": line_out + line_in,
                    "line_by_double_track": {"นอกทางคู่": line_out, "ในทางคู่": line_in},
                    "reason": (
                        f"ชนิด {gate_type} ยอดรวมทะเบียน ({reg_out + reg_in} แห่ง) "
                        f"แยกในทางคู่/นอกทางคู่: ทะเบียน Excel ({reg_out}/{reg_in}) "
                        f"ต่างจาก{source_label} ({line_out}/{line_in})"
                    ),
                },
            })
    return out


def _unread_line_proposal(unread: dict[str, Any], report_date: str, gates: list[dict[str, Any]]) -> dict[str, Any]:
    """บรรทัดที่อ่านไม่ออก: ไม่ผูกเครื่องกั้นให้ จึงไม่มีทางนำเข้าอัตโนมัติ คนเลือกเครื่องกั้นเองหรือปัดตก"""
    candidates: list[dict[str, Any]] = []
    for km in unread["kms"]:
        res = match_km(km, gates)
        found = [_candidate_dict(res["matched_gate"], res["diff_m"])] if res["matched"] else res["candidates"]
        candidates.extend(c for c in found if c["km"] not in {x["km"] for x in candidates})
    return {
        "proposal_kind": "open_fault",
        "registry_change_kind": None,
        "gate_id": None,
        "fault_id": None,
        "raw_km": unread["kms"][0] if len(unread["kms"]) == 1 else "",
        "km_match_status": "กม. ไม่ตรงทะเบียน",
        "km_diff_meters": None,
        "proposed_payload": {
            "unread_line": True,
            "km": None,
            "reason": unread["reason"],
            "candidates": candidates,
            "symptom": extract_symptom(unread["text"]) or "ยังไม่ระบุ",
            "cause": extract_cause(unread["text"]),
            "usability": "ใช้ไม่ได้",
            "watchkeeper_status": "ยังไม่ระบุ",
            "repair_status": "รอดำเนินการ",
            "report_telegram": extract_telegram_and_date(unread["text"])[0] or "—",
            "reported_at": extract_telegram_and_date(unread["text"])[1] or report_date,
            "is_closed_today": False,
            "note": f"บรรทัดที่ต้องให้คนตรวจ ({unread['text']})",
            "raw_text": unread["text"],
        },
    }


def generate_proposals_from_daily_report(
    text: str,
    gates: list[dict[str, Any]],
    open_faults: list[dict[str, Any]],
    retired_gates: list[dict[str, Any]] | None = None,
    parsed: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    อ่านรายงานประจำวัน LINE แล้วจำแนกเป็นชุดข้อเสนอรอคนยืนยัน:
    - open_fault: เครื่องที่ยังไม่มีเหตุค้าง (หรือ กม. ไม่ตรงทะเบียนให้คนเลือก)
    - fault_progress: เครื่องที่มีเหตุค้างอยู่แล้ว (ไม่เปิดเหตุใหม่)
    - registry_change: เครื่องที่ระบุ 'ไม่ได้ใช้งาน' หรือยอดแยกชนิด/ทางคู่ไม่ตรงกับทะเบียน
    - บรรทัดที่อ่านไม่ออก: open_fault ที่ไม่ผูกเครื่องกั้นและมี unread_line พร้อมเหตุผล
    ส่ง parsed มาเองเมื่ออ่านข้อความด้วยตัวอ่านอื่นไว้แล้ว (ข้อความแจ้งเหตุระหว่างวัน)
    """
    parsed = parsed or parse_daily_report(text, gates)
    gate_id_by_km = {g["km"]: g.get("id") for g in gates}
    gate_by_id = {g.get("id"): g for g in gates if "id" in g}

    open_by_km: dict[str, dict[str, Any]] = {}
    for f in open_faults:
        km = f.get("km")
        if not km and f.get("gate_id") in gate_by_id:
            km = gate_by_id[f["gate_id"]]["km"]
        if km:
            open_by_km[km] = f

    proposals: list[dict[str, Any]] = []

    for it in parsed["items"]:
        proposals.append(
            _build_item_proposal(
                it["raw_km"],
                gates,
                open_by_km,
                gate_id_by_km,
                symptom=it["sym"] if "sym" in it else it["symptom"],
                cause=it["cause"],
                work_status=it["work_status"],
                usability="",
                watchkeeper_status="",
                telegram=it["telegram"],
                fault_date=it["date"],
                is_closed_today=it["is_closed_today"],
                raw_text=it["raw_text"],
                retired_gates=retired_gates,
            )
        )

    # ข้อเสนอปรับทะเบียน (1): รายการ "ไม่ได้ใช้งาน"
    for oos in parsed["out_of_service"]:
        km_res = oos["match"]
        mg = km_res.get("matched_gate")
        retired_res = (
            match_km(oos["raw_km"], retired_gates)
            if (not mg and oos["raw_km"] and retired_gates)
            else None
        )
        if not mg and retired_res and retired_res.get("matched"):
            rg = retired_res["matched_gate"]
            proposals.append({
                "proposal_kind": "registry_change",
                "registry_change_kind": "status_change",
                "gate_id": None,
                "fault_id": None,
                "raw_km": oos["raw_km"],
                "km_match_status": "ยกเลิกแล้ว",
                "km_diff_meters": retired_res.get("diff_m"),
                "proposed_payload": {
                    "field": "gate_status",
                    "old_value": "ยกเลิกแล้ว",
                    "new_value": "ยกเลิกแล้ว",
                    "km": rg["km"],
                    "retired_gate": {
                        "id": rg.get("id"),
                        "km": rg["km"],
                        "between": _gate_between(rg),
                        "ton": rg.get("ton", ""),
                    },
                    "reason": f"กม.{rg['km']} อยู่ในทะเบียนเป็น 'ยกเลิกแล้ว'",
                    "source_line": oos["note"],
                },
            })
            continue
        gate_km = mg["km"] if mg else oos["raw_km"]
        gate_id = (mg.get("id") or gate_id_by_km.get(gate_km)) if mg else None
        proposals.append({
            "proposal_kind": "registry_change",
            "registry_change_kind": "status_change",
            "gate_id": gate_id,
            "fault_id": None,
            "raw_km": oos["raw_km"],
            "km_match_status": km_res.get("status", "กม. ไม่ตรงทะเบียน"),
            "km_diff_meters": km_res.get("diff_m"),
            "proposed_payload": {
                "field": "gate_status",
                "old_value": "ปกติ",
                "new_value": "ไม่ได้ใช้งาน",
                "km": gate_km,
                "reason": f"รายงานประจำวัน {parsed['report_date'] or ''} ระบุว่าไม่ได้ใช้งาน".strip(),
                "source_line": oos["note"],
            },
        })

    # ข้อเสนอปรับทะเบียน (2): เทียบยอดจำนวนเครื่องกั้นแยก (ในทางคู่/นอกทางคู่, ชนิด) เมื่อรายงานระบุยอดแยกชนิด
    line_counts = parse_line_type_counts(text)
    proposals.extend(_build_type_mismatch_proposals(line_counts, gates))

    proposals.extend(_unread_line_proposal(u, parsed["report_date"], gates) for u in parsed.get("unread", []))

    return {
        "report_date": parsed["report_date"],
        **{k: parsed.get(k, 0) for k in REPORT_COUNT_KEYS},
        "proposals": proposals,
    }


def generate_proposals_from_ocr_payload(
    ocr_data: dict[str, Any],
    gates: list[dict[str, Any]],
    open_faults: list[dict[str, Any]],
    known_khaengs: list[str] | None = None,
    khaeng_override: str | None = None,
    retired_gates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    แปลงผลอ่าน JSON จากรูปรายงาน LINE เป็นชุดข้อเสนอ (แยกตามแขวงและเทียบทะเบียนด้วย match_km)
    - กรองทะเบียนและเหตุค้างเฉพาะแขวงที่ตรงกับ khaeng_name เพื่อไม่ให้ยอดต่างแขวงปนกัน
    - แขวงที่ยังไม่มีทะเบียนในตาราง gate จะคืน has_registry=False และ proposals=[]
    """
    raw_khaeng = khaeng_override if khaeng_override is not None else ocr_data.get("khaeng_name")
    khaeng = normalize_khaeng_name(raw_khaeng, known_khaengs)
    report_date = normalize_thai_date(str(ocr_data.get("report_date") or ""))
    image_category = str(ocr_data.get("image_category") or ("daily_report" if ocr_data.get("is_daily_report") else "other")).strip()
    notes_or_anomalies = ocr_data.get("notes_or_anomalies") if isinstance(ocr_data.get("notes_or_anomalies"), list) else []
    summary = ocr_data.get("summary") if isinstance(ocr_data.get("summary"), dict) else {}

    khaeng_gates = [g for g in gates if khaeng and g.get("khaeng") == khaeng] if khaeng else []
    khaeng_retired = [g for g in (retired_gates or []) if khaeng and g.get("khaeng") == khaeng] if khaeng else []
    if not khaeng_gates:
        return {
            "khaeng": khaeng,
            "has_registry": False,
            "image_category": image_category,
            "report_date": report_date,
            "items_count": len(ocr_data.get("open_fault_items") or []) + len(ocr_data.get("resolved_items") or []),
            "proposals": [],
            "notes_or_anomalies": notes_or_anomalies,
            "summary": summary,
        }

    gate_id_by_km = {g["km"]: g.get("id") for g in khaeng_gates}
    gate_by_id = {g.get("id"): g for g in khaeng_gates if "id" in g}
    open_by_km: dict[str, dict[str, Any]] = {}
    for f in open_faults:
        gid = f.get("gate_id")
        if gid not in gate_by_id:
            continue
        km = gate_by_id[gid]["km"]
        open_by_km[km] = f

    proposals: list[dict[str, Any]] = []
    open_items = ocr_data.get("open_fault_items") if isinstance(ocr_data.get("open_fault_items"), list) else []
    resolved_items = ocr_data.get("resolved_items") if isinstance(ocr_data.get("resolved_items"), list) else []
    oos_items = ocr_data.get("out_of_service_items") if isinstance(ocr_data.get("out_of_service_items"), list) else []

    resolved_keys: set[tuple[str, Any]] = set()
    for it in resolved_items:
        if not isinstance(it, dict) or _is_non_gate_type(it.get("gate_type")):
            continue
        r_km = to_arabic(str(it.get("km") or ""))
        if not r_km.strip():
            continue
        resolved_keys.add(("raw_km", re.sub(r"\s+", "", r_km)))
        km_res = match_km(r_km, khaeng_gates)
        if km_res.get("matched"):
            mg = km_res["matched_gate"]
            gid = mg.get("id") or gate_id_by_km.get(mg["km"])
            if gid is not None:
                resolved_keys.add(("gate_id", gid))

    for it in open_items:
        if not isinstance(it, dict) or _is_non_gate_type(it.get("gate_type")):
            continue
        raw_km = to_arabic(str(it.get("km") or ""))
        if raw_km.strip():
            if ("raw_km", re.sub(r"\s+", "", raw_km)) in resolved_keys:
                continue
            km_res = match_km(raw_km, khaeng_gates)
            if km_res.get("matched"):
                mg = km_res["matched_gate"]
                gid = mg.get("id") or gate_id_by_km.get(mg["km"])
                if gid is not None and ("gate_id", gid) in resolved_keys:
                    continue
        note = to_arabic(str(it.get("note") or ""))
        raw_sym = to_arabic(str(it.get("symptom") or ""))
        raw_cause = to_arabic(str(it.get("cause") or ""))
        raw_work = to_arabic(str(it.get("repair_status") or ""))
        raw_use = to_arabic(str(it.get("usage_status") or ""))
        raw_guard = to_arabic(str(it.get("guard_status") or ""))
        tel = to_arabic(str(it.get("telegram") or "")) or "—"
        f_date = normalize_thai_date(str(it.get("fault_date") or "")) or report_date
        work_norm = extract_work_status(raw_work) or raw_work
        raw_line = " · ".join(x for x in (raw_km, raw_sym, raw_cause, tel if tel != "—" else "", note) if x)
        proposals.append(
            _build_item_proposal(
                raw_km,
                khaeng_gates,
                open_by_km,
                gate_id_by_km,
                symptom=_normalize_symptom(raw_sym),
                cause=_normalize_cause(raw_cause, fallback_text=f"{raw_sym} {note}"),
                work_status=work_norm,
                usability=raw_use,
                watchkeeper_status=raw_guard,
                telegram=tel,
                fault_date=f_date,
                is_closed_today=(work_norm == "แก้ไขแล้ว"),
                raw_text=raw_line,
                note_prefix="อ่านจากรูปรายงาน LINE",
                extra_payload={"note": note} if note else None,
                retired_gates=khaeng_retired,
            )
        )

    for it in resolved_items:
        if not isinstance(it, dict) or _is_non_gate_type(it.get("gate_type")):
            continue
        raw_km = to_arabic(str(it.get("km") or ""))
        sym_cause = to_arabic(str(it.get("symptom_or_cause") or ""))
        open_tel = to_arabic(str(it.get("open_telegram") or ""))
        close_tel = to_arabic(str(it.get("close_telegram") or ""))
        raw_open_date = normalize_thai_date(str(it.get("open_date") or ""))
        raw_close_date = normalize_thai_date(str(it.get("close_date") or ""))
        close_date = raw_close_date or report_date
        open_date = raw_open_date or close_date or report_date
        close_time = to_arabic(str(it.get("close_time") or ""))
        tel = open_tel or close_tel or "—"
        raw_line = " · ".join(x for x in (raw_km, sym_cause, f"เปิด {open_tel}" if open_tel else "", f"ปิด {close_tel}" if close_tel else "") if x)
        extra_resolved: dict[str, Any] = {
            "cancel_telegram": close_tel or None,
            "close_telegram": close_tel or None,
            "close_date": close_date or None,
            "cancelled_at": close_date or None,
            "close_time": close_time or None,
            "open_date_missing": (not bool(raw_open_date)),
            "repair_detail": f"แก้ไขแล้วตามรายงาน LINE ({close_tel or '—'} {close_date} {close_time})".strip(),
        }
        if not raw_open_date and raw_close_date:
            extra_resolved["note"] = (
                f"อ่านจากรูปรายงาน LINE (แก้ไขแล้ว · ไม่ระบุวันแจ้งขัดข้อง ใช้ตามวันยกเลิก {close_date} กรุณาตรวจก่อนยืนยัน)"
                + (f" ({raw_line})" if raw_line else "")
            )
        proposals.append(
            _build_item_proposal(
                raw_km,
                khaeng_gates,
                open_by_km,
                gate_id_by_km,
                symptom=_normalize_symptom(sym_cause),
                cause=_normalize_cause("", fallback_text=sym_cause),
                work_status="แก้ไขแล้ว",
                usability="ใช้งานได้ปกติ",
                watchkeeper_status="ไม่ต้องจัด",
                telegram=tel,
                fault_date=open_date,
                is_closed_today=True,
                raw_text=raw_line,
                note_prefix="อ่านจากรูปรายงาน LINE (แก้ไขแล้ว)",
                extra_payload=extra_resolved,
                retired_gates=khaeng_retired,
            )
        )

    for oos in oos_items:
        if not isinstance(oos, dict) or _is_non_gate_type(oos.get("gate_type")):
            continue
        raw_km = to_arabic(str(oos.get("km") or ""))
        km_res = match_km(raw_km, khaeng_gates) if raw_km else {"status": "กม. ไม่ตรงทะเบียน", "matched": False, "diff_m": None}
        mg = km_res.get("matched_gate")
        note_txt = " · ".join(x for x in (to_arabic(str(oos.get("cause") or "")), to_arabic(str(oos.get("note") or ""))) if x)
        retired_res = (
            match_km(raw_km, khaeng_retired)
            if (not mg and raw_km and khaeng_retired)
            else None
        )
        if not mg and retired_res and retired_res.get("matched"):
            rg = retired_res["matched_gate"]
            proposals.append({
                "proposal_kind": "registry_change",
                "registry_change_kind": "status_change",
                "gate_id": None,
                "fault_id": None,
                "raw_km": raw_km,
                "km_match_status": "ยกเลิกแล้ว",
                "km_diff_meters": retired_res.get("diff_m"),
                "proposed_payload": {
                    "field": "gate_status",
                    "old_value": "ยกเลิกแล้ว",
                    "new_value": "ยกเลิกแล้ว",
                    "km": rg["km"],
                    "retired_gate": {
                        "id": rg.get("id"),
                        "km": rg["km"],
                        "between": _gate_between(rg),
                        "ton": rg.get("ton", ""),
                    },
                    "reason": f"กม.{rg['km']} อยู่ในทะเบียนเป็น 'ยกเลิกแล้ว'",
                    "source_line": note_txt,
                },
            })
            continue
        gate_km = mg["km"] if mg else raw_km
        gate_id = (mg.get("id") or gate_id_by_km.get(gate_km)) if mg else None
        proposals.append({
            "proposal_kind": "registry_change",
            "registry_change_kind": "status_change",
            "gate_id": gate_id,
            "fault_id": None,
            "raw_km": raw_km,
            "km_match_status": km_res.get("status", "กม. ไม่ตรงทะเบียน"),
            "km_diff_meters": km_res.get("diff_m"),
            "proposed_payload": {
                "field": "gate_status",
                "old_value": "ปกติ",
                "new_value": "ไม่ได้ใช้งาน",
                "km": gate_km,
                "reason": f"รูปรายงาน {report_date or ''} ระบุว่าไม่ได้ใช้งาน".strip(),
                "source_line": note_txt,
            },
        })

    # เทียบยอดแยกชนิด/ทางคู่ เฉพาะเมื่อภาพมีหมวด 'นอกทางคู่' หรือ 'ในทางคู่' ชัดเจน
    by_scope = ocr_data.get("by_scope") if isinstance(ocr_data.get("by_scope"), list) else []
    line_counts: dict[tuple[str, str], int] = {}
    for sc in by_scope:
        if not isinstance(sc, dict):
            continue
        scope_name = _normalize_scope_name(sc.get("scope"))
        if not scope_name:
            continue
        for bt in (sc.get("by_type") or []):
            if not isinstance(bt, dict):
                continue
            gt = to_arabic(str(bt.get("gate_type") or ""))
            tot = bt.get("total")
            if gt in CANONICAL_GATE_TYPES and isinstance(tot, (int, float)):
                line_counts[(scope_name, gt)] = int(tot)
    if line_counts:
        proposals.extend(_build_type_mismatch_proposals(line_counts, khaeng_gates, source_label="รูปรายงาน LINE"))

    return {
        "khaeng": khaeng,
        "has_registry": True,
        "image_category": image_category,
        "report_date": report_date,
        "items_count": len(open_items) + len(resolved_items),
        "proposals": proposals,
        "notes_or_anomalies": notes_or_anomalies,
        "summary": summary,
    }


def compare_with_web(parsed: dict[str, Any], web_open: list[dict[str, Any]], gates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """เทียบผลจากข้อความ LINE กับเหตุขัดข้องที่เปิดค้างอยู่บนเว็บ"""
    web_by_km = {w["km"]: w for w in web_open}
    seen_web_kms: set[str] = set()
    diffs: list[dict[str, Any]] = []

    for it in parsed["items"]:
        km_res = it["km_match"]
        if not km_res.get("matched"):
            diffs.append({
                "km": it["raw_km"],
                "diff": "กม. ไม่ตรงทะเบียน",
                "action": f"ให้คนเลือกเครื่องกั้นเอง ({km_res.get('reason', '')})",
                "needs_change": True,
                "candidates": km_res.get("candidates", []),
            })
            continue

        km = km_res["matched_gate"]["km"]
        seen_web_kms.add(km)
        km_note = f" ({km_res['reason']})" if km_res.get("diff_m", 0) > 0 else ""

        if it["is_closed_today"]:
            if km in web_by_km:
                diffs.append({
                    "km": km,
                    "diff": "แก้ไขแล้ววันนี้" + km_note,
                    "action": "ปิดเหตุขัดข้องเดิม",
                    "needs_change": True,
                })
            else:
                diffs.append({
                    "km": km,
                    "diff": "ไม่มีในเว็บ" + km_note,
                    "action": "บันทึกเป็นประวัติ เปิดและปิดในวันเดียว",
                    "needs_change": True,
                })
            continue

        if km not in web_by_km:
            diffs.append({
                "km": km,
                "diff": "ไม่มีในเว็บ" + km_note,
                "action": "สร้างเหตุขัดข้องใหม่",
                "needs_change": True,
            })
            continue

        w = web_by_km[km]
        changes = []
        if it["date"] and w.get("date") and normalize_thai_date(it["date"]) != normalize_thai_date(w["date"]):
            changes.append(f"วันที่ไม่ตรง (เว็บ {w['date']} / LINE {it['date']})")
        if it["work_status"] != "—" and w.get("work") and it["work_status"] != w["work"]:
            changes.append(f"สถานะใหม่ ({w['work']} → {it['work_status']})")
        if changes:
            diffs.append({
                "km": km,
                "diff": " · ".join(changes),
                "action": "ถามยืนยัน / อัปเดตเหตุขัดข้องเดิม",
                "needs_change": True,
            })
        else:
            diffs.append({
                "km": km,
                "diff": "ตรงกัน",
                "action": "—",
                "needs_change": False,
            })

    # ตรวจรายการที่มีบนเว็บแต่ไม่อยู่ในข้อความ LINE
    for w in web_open:
        if w["km"] not in seen_web_kms:
            # ตรวจสอบว่า กม. ในเว็บตรงทะเบียนหรือไม่ (เช่น สทบ.468/11-22)
            km_check = match_km(w["km"], gates)
            if not km_check["matched"]:
                diffs.append({
                    "km": w["km"],
                    "diff": "มีในเว็บแต่ไม่อยู่ในข้อความ · กม. ไม่ตรงทะเบียน",
                    "action": "ให้แขวงเลือกเครื่องกั้นในทะเบียนและรวมในรายงานวันถัดไป",
                    "needs_change": False,
                    "candidates": km_check["candidates"],
                })
            else:
                diffs.append({
                    "km": w["km"],
                    "diff": "มีในเว็บแต่ไม่อยู่ในข้อความ",
                    "action": "เตือนให้แขวงตรวจสอบหรือรวมในรายงานวันถัดไป",
                    "needs_change": False,
                })

    return diffs


def run_tests(gates: list[dict[str, Any]], line_txt_path: pathlib.Path) -> None:
    print("=== ทดสอบตัวจับคู่ กม. 5 เคสจริง ===")
    # เคส 1: 241+515 -> 241+515.15
    c1 = match_km("241+515", gates)
    assert c1["matched"] is True and c1["matched_gate"]["km"] == "241+515.15" and c1["diff_m"] == 0.15, c1
    print(f"[PASS] เคส 1: 241+515 -> {c1['matched_gate']['km']} (ห่าง {c1['diff_m']} ม.)")

    # เคส 2: 486+254.30 -> 486+254.50
    c2 = match_km("486+254.30", gates)
    assert c2["matched"] is True and c2["matched_gate"]["km"] == "486+254.50" and c2["diff_m"] == 0.20, c2
    print(f"[PASS] เคส 2: 486+254.30 -> {c2['matched_gate']['km']} (ห่าง {c2['diff_m']} ม.)")

    # เคส 3: 479+029.00 -> เตือน (สลับหลักจาก 497+029.00)
    c3 = match_km("479+029.00", gates)
    assert c3["matched"] is False and c3["status"] == "กม. ไม่ตรงทะเบียน", c3
    assert any(cand["km"] == "497+029.00" and cand.get("transposed_hint") for cand in c3["candidates"]), c3
    print(f"[PASS] เคส 3: 479+029.00 -> {c3['status']} | {c3['reason']}")

    # เคส 4: 561+705.50 -> 561+702.50
    c4 = match_km("561+705.50", gates)
    assert c4["matched"] is True and c4["matched_gate"]["km"] == "561+702.50" and c4["diff_m"] == 3.00, c4
    print(f"[PASS] เคส 4: 561+705.50 -> {c4['matched_gate']['km']} (ห่าง {c4['diff_m']} ม.)")

    # เคส 5: สทบ.468/11-22 -> เตือน + ตัวเลือก 467+651.75 / 468+932.50 / 469+725.25
    c5 = match_km("สทบ.468/11-22", gates)
    assert c5["matched"] is False and c5["status"] == "กม. ไม่ตรงทะเบียน", c5
    cand_kms = {cand["km"] for cand in c5["candidates"]}
    assert {"467+651.75", "468+932.50", "469+725.25"}.issubset(cand_kms), c5
    print(f"[PASS] เคส 5: สทบ.468/11-22 -> {c5['status']} | ตัวเลือก: {[x['km'] for x in c5['candidates']]}")

    print("\n=== ทดสอบตัวอ่านข้อความ LINE 9 พ.ย. 69 ===")
    txt = line_txt_path.read_text(encoding="utf-8")
    parsed = parse_line_message(txt, gates)
    assert parsed["items_count"] == 8, f"คาดว่าอ่านได้ 8 รายการ (แก้แล้ว 1 + ค้าง 7) แต่ได้ {parsed['items_count']}"
    assert len(parsed["out_of_service"]) == 2, parsed["out_of_service"]
    print(f"[PASS] อ่านข้อความ LINE วันที่ {parsed['report_date']}: พบเหตุขัดข้อง {parsed['items_count']} รายการ, ไม่ได้ใช้งาน {len(parsed['out_of_service'])} เครื่อง")

    web_before = [
        {"km": "486+254.50", "date": "7 ส.ค. 69", "work": "รอดำเนินการ"},
        {"km": "497+029.00", "date": "17 ส.ค. 69", "work": "รอดำเนินการ"},
        {"km": "613+116.30", "date": "21 ส.ค. 69", "work": "—"},
        {"km": "614+558.92", "date": "21 ส.ค. 69", "work": "—"},
        {"km": "481+724.00", "date": "21 ก.ย. 69", "work": "รอดำเนินการ"},
        {"km": "504+642.00", "date": "6 ต.ค. 69", "work": "รอดำเนินการ"},
        {"km": "สทบ.468/11-22", "date": "9 พ.ย. 69", "work": "รอดำเนินการ"},
    ]
    diffs = compare_with_web(parsed, web_before, gates)
    for d in diffs:
        print(f"  - {d['km']}: {d['diff']} -> {d['action']}")


def main() -> None:
    root = pathlib.Path(__file__).resolve().parent.parent
    reg = json.loads((root / "data" / "registry_khonkaen.json").read_text(encoding="utf-8"))
    line_txt = root / "data" / "source" / "รายงานประจำวัน-LINE-2569-11-09.txt"
    run_tests(reg["gates"], line_txt)


if __name__ == "__main__":
    main()

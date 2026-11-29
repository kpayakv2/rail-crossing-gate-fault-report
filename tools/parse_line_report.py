#!/usr/bin/env python3
"""ตัวอ่านข้อความรายงานประจำวันจาก LINE และตัวจับคู่ กม. กับทะเบียนเครื่องกั้น"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
from collections import Counter
from typing import Any

THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")

THAI_MONTHS = [
    "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]
THAI_MONTH_MAP = {m: idx + 1 for idx, m in enumerate(THAI_MONTHS)}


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
    if any(k in text for k in ("นับล้อ", "ไฟตอน", "เซนเซอร์", "ควบคุม")):
        return "ระบบควบคุม"
    if any(k in text for k in ("ไฮดรอลิค", "มอเตอร์", "คาน")):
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
    m_tel = re.search(r"โทรเลข\s+([^\s]+)\s+ลว\.?\s*(\d{1,2}\s*[^\s\d]+\s*\d{2,4})", text)
    if m_tel:
        tel = m_tel.group(1).strip()
        date_txt = normalize_thai_date(m_tel.group(2))
        return tel, date_txt
    m_tel_only = re.search(r"โทรเลข\s+([^\s]+)", text)
    if m_tel_only:
        tel = m_tel_only.group(1).strip()
    m_date = re.search(r"ชำรุดวันที่\s*(\d{1,2}\s*[^\s\d]+\s*\d{2,4})", text)
    if m_date:
        date_txt = normalize_thai_date(m_date.group(1))
    return tel, date_txt


def parse_line_message(text: str, gates: list[dict[str, Any]]) -> dict[str, Any]:
    """อ่านข้อความรายงานประจำวันจาก LINE แล้วแยกข้อมูลแต่ละจุดพร้อมจับคู่ กม. กับทะเบียน"""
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
            km_res = match_km(raw_km, gates) if raw_km else {"status": "ไม่พบ กม.", "matched": False}
            tel, fault_date = extract_telegram_and_date(body)
            work_status = extract_work_status(body)
            symptom = extract_symptom(body)
            cause = extract_cause(body)

            items.append({
                "scope": scope_section or "ไม่ระบุ",
                "raw_km": raw_km,
                "km_match": km_res,
                "km_display": km_res["matched_gate"]["km"] if km_res.get("matched") else raw_km,
                "symptom": symptom or "ยังไม่ระบุ",
                "cause": cause,
                "work_status": work_status or "—",
                "telegram": tel or "—",
                "date": fault_date or report_date,
                "is_closed_today": work_status == "แก้ไขแล้ว",
                "raw_text": body,
            })
        i += 1

    return {
        "report_date": report_date,
        "items_count": len(items),
        "items": items,
        "out_of_service": out_of_service,
    }


def date_to_iso(raw: str | None) -> str | None:
    """แปลงวันที่ไทยหรือ YYYY-MM-DD เป็น YYYY-MM-DD สำหรับเทียบความต่างวันที่"""
    if not raw:
        return None
    s = normalize_thai_date(str(raw))
    m_iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m_iso:
        y = int(m_iso.group(1))
        if y >= 2400:
            y -= 543
        return dt.date(y, int(m_iso.group(2)), int(m_iso.group(3))).isoformat()
    m_th = re.fullmatch(r"(\d{1,2})\s*([^\d\s]+)\s*(\d{2,4})", s)
    if m_th:
        d = int(m_th.group(1))
        mon = m_th.group(2)
        y = int(m_th.group(3))
        if mon in THAI_MONTH_MAP:
            if y < 100:
                y = 2500 + y - 543
            elif y >= 2400:
                y -= 543
            return dt.date(y, THAI_MONTH_MAP[mon], d).isoformat()
    return None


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


def generate_proposals_from_daily_report(
    text: str,
    gates: list[dict[str, Any]],
    open_faults: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    อ่านรายงานประจำวัน LINE แล้วจำแนกเป็นชุดข้อเสนอรอคนยืนยัน:
    - open_fault: เครื่องที่ยังไม่มีเหตุค้าง (หรือ กม. ไม่ตรงทะเบียนให้คนเลือก)
    - fault_progress: เครื่องที่มีเหตุค้างอยู่แล้ว (ไม่เปิดเหตุใหม่)
    - registry_change: เครื่องที่ระบุ 'ไม่ได้ใช้งาน' หรือยอดแยกชนิด/ทางคู่ไม่ตรงกับทะเบียน
    """
    parsed = parse_line_message(text, gates)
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
        km_res = it["km_match"]
        if not km_res.get("matched"):
            proposals.append({
                "proposal_kind": "open_fault",
                "registry_change_kind": None,
                "gate_id": None,
                "fault_id": None,
                "raw_km": it["raw_km"],
                "km_match_status": km_res.get("status", "กม. ไม่ตรงทะเบียน"),
                "km_diff_meters": km_res.get("diff_m"),
                "proposed_payload": {
                    "raw_km": it["raw_km"],
                    "km": None,
                    "reason": km_res.get("reason", "กม. ไม่ตรงทะเบียน"),
                    "candidates": km_res.get("candidates", []),
                    "symptom": it["sym"] if "sym" in it else it["symptom"],
                    "cause": it["cause"],
                    "usability": "ใช้ได้บางส่วน" if it["symptom"] == "คานลงช้า" else "ใช้ไม่ได้",
                    "watchkeeper_status": "ยังไม่ระบุ",
                    "repair_status": "รอดำเนินการ" if it["work_status"] == "—" else it["work_status"],
                    "report_telegram": it["telegram"],
                    "reported_at": it["date"],
                    "is_closed_today": it["is_closed_today"],
                    "raw_text": it["raw_text"],
                },
            })
            continue

        mg = km_res["matched_gate"]
        km = mg["km"]
        gate_id = mg.get("id") or gate_id_by_km.get(km)
        existing = open_by_km.get(km)

        if existing is None:
            work_val = it["work_status"] if it["work_status"] != "—" else "รอดำเนินการ"
            proposals.append({
                "proposal_kind": "open_fault",
                "registry_change_kind": None,
                "gate_id": gate_id,
                "fault_id": None,
                "raw_km": it["raw_km"],
                "km_match_status": km_res.get("status", "จับคู่ได้"),
                "km_diff_meters": km_res.get("diff_m"),
                "proposed_payload": {
                    "km": km,
                    "between": mg.get("between", ""),
                    "type": mg.get("type", ""),
                    "symptom": it["symptom"],
                    "cause": it["cause"],
                    "usability": "ใช้ได้บางส่วน" if it["symptom"] == "คานลงช้า" else "ใช้ไม่ได้",
                    "watchkeeper_status": "ยังไม่ระบุ",
                    "repair_status": work_val,
                    "report_telegram": it["telegram"],
                    "reported_at": it["date"],
                    "is_closed_today": it["is_closed_today"],
                    "note": f"อ่านจากรายงานประจำวัน ({it['raw_text']})",
                    "raw_text": it["raw_text"],
                },
            })
        else:
            diffs: list[str] = []
            web_iso = date_to_iso(existing.get("reported_at") or existing.get("date"))
            line_iso = date_to_iso(it["date"])
            if web_iso and line_iso and web_iso != line_iso:
                diffs.append(f"วันที่ไม่ตรง (เว็บ {iso_to_thai_short(web_iso)} / LINE {it['date']})")
            web_work = existing.get("repair_status") or existing.get("work") or ""
            if it["work_status"] != "—" and web_work and it["work_status"] != web_work:
                diffs.append(f"สถานะใหม่ ({web_work} → {it['work_status']})")
            web_tel = existing.get("report_telegram") or existing.get("tel") or "—"
            if it["telegram"] != "—" and web_tel in ("—", "", None):
                diffs.append(f"พบเลขโทรเลข {it['telegram']}")
            if not diffs:
                diffs.append("ข้อมูลตรงกับเหตุขัดข้องที่เปิดค้างอยู่")

            proposals.append({
                "proposal_kind": "fault_progress",
                "registry_change_kind": None,
                "gate_id": gate_id,
                "fault_id": existing.get("id"),
                "raw_km": it["raw_km"],
                "km_match_status": km_res.get("status", "จับคู่ได้"),
                "km_diff_meters": km_res.get("diff_m"),
                "proposed_payload": {
                    "km": km,
                    "between": mg.get("between", ""),
                    "repair_status": it["work_status"] if it["work_status"] != "—" else web_work,
                    "related_telegram": None if it["telegram"] == "—" else it["telegram"],
                    "reported_at_line": it["date"],
                    "is_closed_today": it["is_closed_today"],
                    "diff_summary": " · ".join(diffs),
                    "has_change": not (len(diffs) == 1 and diffs[0].startswith("ข้อมูลตรง")),
                    "note": f"เทียบรายงาน LINE: {' · '.join(diffs)}",
                    "raw_text": it["raw_text"],
                },
            })

    # ข้อเสนอปรับทะเบียน (1): รายการ "ไม่ได้ใช้งาน"
    for oos in parsed["out_of_service"]:
        km_res = oos["match"]
        mg = km_res.get("matched_gate")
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
    if line_counts:
        reg_counts = Counter((g["double_track"], _gate_type(g)) for g in gates)
        reported_types = sorted({t for _, t in line_counts})
        for gate_type in reported_types:
            reg_out = reg_counts.get(("นอกทางคู่", gate_type), 0)
            reg_in = reg_counts.get(("ในทางคู่", gate_type), 0)
            line_out = line_counts.get(("นอกทางคู่", gate_type), 0)
            line_in = line_counts.get(("ในทางคู่", gate_type), 0)
            if (reg_out, reg_in) != (line_out, line_in):
                proposals.append({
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
                            f"ชนิด {gate_type} ยอดรวมตรงกัน ({reg_out + reg_in} แห่ง) "
                            f"แต่แยกในทางคู่/นอกทางคู่ไม่ตรง: ทะเบียน Excel ({reg_out}/{reg_in}) "
                            f"ต่างจากรายงาน LINE ({line_out}/{line_in})"
                        ),
                    },
                })

    return {
        "report_date": parsed["report_date"],
        "items_count": parsed["items_count"],
        "proposals": proposals,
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

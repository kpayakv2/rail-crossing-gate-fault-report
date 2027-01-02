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
import gate_match as gm
import telegram_reader as tgr
from gate_match import THAI_DIGITS, to_arabic  # noqa: F401  (ผู้ใช้เดิมเรียกผ่านโมดูลนี้)
from telegram_reader import (  # noqa: F401  (ผู้ใช้เดิมเรียกผ่านโมดูลนี้)
    THAI_MONTH_MAP, THAI_MONTHS, is_telegram_number, normalize_thai_date, read_report_date, read_telegrams, same_telegram, telegram_key,
    telegram_or_none,
)

_THAI_DATE_PREFIX_RE = re.compile(
    r"^(?:ประจำ\s*วัน\s*(?:(?:จันทร์|อังคาร|พุธ|พฤหัสบดี|พฤหัส|ศุกร์|เสาร์|อาทิตย์)\s*)?(?:ที่\s*)?|"
    r"(?:วัน\s*)?(?:จันทร์|อังคาร|พุธ|พฤหัสบดี|พฤหัส|ศุกร์|เสาร์|อาทิตย์)\s*(?:ที่\s*)?|"
    r"ประจำ\s*วันที่\s*|วันที่\s*)"
)


# จำนวนที่บอกคนหลังอ่านรายงานประจำวัน
# บรรทัดที่อ่านแล้วไม่สร้างข้อเสนอ แสดงบนหน้าแขวงพร้อมเหตุผล
_SKIP_REASONS = {
    drl.STATION: "อาณัติสัญญาณสถานี",
    drl.INACTIVE: "ยกเลิก ปิดระบบ หรือกำลังก่อสร้าง",
    drl.NORMAL: "บอกว่าปกติ",
}

REPORT_COUNT_KEYS = ("items_count", "unread_count", "station_count", "inactive_count")


def _strip_thai_date_prefix(raw: str) -> str:
    return _THAI_DATE_PREFIX_RE.sub("", raw.strip()).strip()


def _gate_between(g: dict[str, Any]) -> str:
    return g.get("between") or g.get("between_stations") or ""


def _gate_type(g: dict[str, Any]) -> str:
    return g.get("type") or g.get("gate_type") or ""


def match_km(raw_km: str, gates: list[dict[str, Any]], max_dist_m: float = 50.0) -> dict[str, Any]:
    """จับคู่จาก กม. หรือเสาอย่างเดียว (ไม่มีข้อความ ไม่มีคำที่จำไว้) ใช้ตัวจับคู่เดียวกับ gate_match.match_gate"""
    return gm.match_gate(raw_km, gates, max_dist_m=max_dist_m)


def index_open_faults(open_faults: list[dict[str, Any]], gates: list[dict[str, Any]]) -> dict[Any, dict[str, Any]]:
    """เหตุที่เปิดค้างตาม id เครื่อง (เครื่องที่ กม. ซ้ำกันจึงไม่ปนกัน) ถ้าไม่รู้ id ใช้ กม."""
    ids_by_km = {g["km"]: g.get("id") for g in gates}
    return {f.get("gate_id") or ids_by_km.get(f.get("km")) or f.get("km"): f for f in open_faults}


def extract_symptom(text: str) -> str:
    if re.search(r"คาน(?:ลง)?(?:แล้ว)?ไม่(?:ยก)?ขึ้น", text):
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
    if drl.says_theft(text):
        return "โจรกรรม/ทำลายทรัพย์สิน"
    if any(k in text for k in ("หม้อแปลง", "ตัวต้านทาน", "สายไฟ", "ไฟฟ้า")):
        return "ระบบไฟฟ้า"
    if any(k in text for k in ("นับล้อ", "นับเพลา", "เพลาล้อ", "ไฟตอน", "เซนเซอร์", "เซ็นเซอร์", "ควบคุม")):
        return "ระบบควบคุม"
    if any(k in text for k in ("ไฮดรอลิค", "มอเตอร์", "เฟือง", "สปริง", "สลัก", "กลไก", "โซ่", "ลวดสลิง")):
        return "กลไกคาน"
    if any(k in text for k in ("น้ำท่วม", "อุทกภัย")):
        return "อุทกภัย"
    if "อุบัติเหตุ" in text or re.search(r"(?<!ชุม)(?<!เ)ชน(?!ิด|บท|แดน|วน|ะ|ก)", text):
        return "อุบัติเหตุ"
    return "ไม่ทราบสาเหตุ"


def extract_work_status(text: str) -> str:
    if tgr.says_fixed(text) and not tgr.broken_after_fix(text):
        return "แก้ไขแล้ว"
    if "รออะไหล่" in text:
        return "รออะไหล่"
    if "รอดำเนินการ" in text:
        return "รอดำเนินการ"
    if "กำลัง" in text:
        return "กำลังดำเนินการ"
    return "กำลังดำเนินการ" if tgr.on_trial(text) else ""


def extract_usability(text: str) -> str:
    """สภาพการใช้งานที่ข้อความบอกตรง ๆ ("" = ไม่ได้บอก) คำปฏิเสธมาก่อนเสมอ"""
    s = re.sub(r"\s+", "", to_arabic(text))
    if re.search(r"ใช้(?:งาน|การ)?ได้(?:แค่|เพียง)?บางส่วน", s):
        return "ใช้ได้บางส่วน"
    if re.search(r"งดใช้|ใช้(?:งาน|การ)?ไม่ได้|ไม่สามารถใช้", s):
        return "ใช้ไม่ได้"
    return ""


def extract_watchkeeper(text: str) -> str:
    """การจัดคนเฝ้าที่ข้อความบอกตรง ๆ รวมคำว่าจัดคนเข็นแผง ("" = ไม่ได้บอก)"""
    s = re.sub(r"\s+", "", to_arabic(text))
    who = r"(?:คน|พนักงาน|เจ้าหน้าที่|พนง\.?|จนท\.?)"
    job = r"\S{0,12}?(?:เข็นแผง|เฝ้า|กั้นถนน|ประจำเครื่องกั้น)"
    if re.search(rf"ไม่ต้องจัด{who}", s):
        return "ไม่ต้องจัด"
    if re.search(rf"จัด{who}\S{{0,12}}ไม่ได้|ไม่สามารถจัด{who}", s):
        return "จัดไม่ได้"
    if re.search(rf"(?:ยังไม่(?:ได้)?|ไม่ได้|ไม่มี)(?:จัด)?{who}{job}|(?:ยังไม่(?:ได้)?|ไม่ได้)จัด{who}|รอจัด{who}", s):
        return "ยังไม่จัด"
    if re.search(rf"(?:จัด|มี|ใช้){who}{job}", s):
        return "จัดแล้ว"
    return ""


# อายุวันที่ที่ยังเชื่อได้ นับถอยจากวันที่ส่ง เกินนี้หรือเป็นวันในอนาคตให้คนตรวจ
# รายงานประจำวันลงเหตุที่ค้างมานานได้ ส่วนข้อความระหว่างวันควรเป็นเรื่องที่เพิ่งเกิด
DAILY_MAX_AGE_DAYS = 365
LIVE_MAX_AGE_DAYS = 30
REPORT_DATE_MAX_AGE_DAYS = 7


_TOO_OLD = "ห่างจากวันที่ส่งข้อความ"


def _is_known_old_fault(fault: dict[str, Any], telegram: str, line_date: str | None) -> bool:
    """วันที่แจ้งเก่ามากในข้อความเป็นของเหตุที่เปิดค้างบนเว็บอยู่แล้ว ไม่ใช่อ่านวันที่ผิด"""
    web_tel = fault.get("report_telegram") or fault.get("tel")
    if telegram_key(telegram) and telegram_key(telegram) == telegram_key(web_tel):
        return True
    web_iso, line_iso = date_to_iso(fault.get("reported_at") or fault.get("date")), date_to_iso(line_date)
    return bool(web_iso and line_iso) and web_iso <= line_iso


def far_date_reason(raw: str | None, sent: str | None, max_age_days: int, label: str) -> str:
    """เหตุผลที่ต้องให้คนตรวจ เมื่อวันที่อ่านไม่ออก อยู่หลังวันที่ส่ง หรือเก่ากว่าที่ควรเป็น ("" = ใช้ได้)"""
    if not raw or is_impossible_date(raw):
        return ""  # วันที่ที่ไม่มีในปฏิทินมีเหตุผลของตัวเองอยู่แล้ว
    iso = date_to_iso(raw)
    if iso is None:
        return f"อ่าน{label}ไม่ออก: {raw}"
    if not sent:
        return ""
    age = (dt.date.fromisoformat(sent[:10]) - dt.date.fromisoformat(iso)).days
    if age < 0:
        return f"{label} {raw} อยู่หลังวันที่ส่งข้อความ"
    if age > max_age_days:
        return f"{label} {raw} {_TOO_OLD} {age} วัน"
    return ""


BOTH_WAITING_AND_FIXED = "ข้อความบอกทั้งรอหรือกำลังแก้ไข และแก้ไขแล้ว แยกไม่ออกว่าเครื่องนี้ใช้ได้แล้วหรือยัง"


def read_item_facts(
    text: str, *, report_date: str = "", received_at: str | None = None, max_age_days: int = DAILY_MAX_AGE_DAYS
) -> dict[str, Any]:
    """ทุกอย่างที่อ่านได้จากข้อความของเครื่องกั้นหนึ่งเครื่อง พร้อมเหตุผลที่ต้องให้คนตรวจ (reasons)

    เหตุที่แก้ไขแล้วโดยไม่มีโทรเลขยกเลิกหรือวันยกเลิก ติดธง cancel_unknown ไว้ ไม่ยืมของโทรเลขแจ้งมาใช้
    """
    sent = max(filter(None, (date_to_iso(report_date), (received_at or "")[:10])), default=None)
    default_date = report_date or iso_to_thai_short((received_at or "")[:10])
    t = read_telegrams(text, sent)
    work, reasons, extra = extract_work_status(text), list(t.doubts), {}
    broken_again, trial = tgr.broken_after_fix(text), tgr.on_trial(text)
    closed = work == "แก้ไขแล้ว" or bool(t.cancel) and not broken_again and not trial
    if t.cancel and trial:
        reasons.append("ข้อความมีโทรเลขยกเลิก แต่บอกว่ายังทดลองใช้หรือยังไม่คืนดี")
    if tgr.maybe_fixed(text) and not closed:
        reasons.append('ข้อความบอกว่า "ใช้งานได้ปกติ" ไม่แน่ใจว่าแก้ไขแล้วทั้งเครื่องหรือไม่')
    if closed and tgr.fixed_but_waiting(text):
        reasons.append(BOTH_WAITING_AND_FIXED)
    if broken_again:
        reasons.append("ข้อความบอกว่าแก้ไขแล้ว แต่ยังมีคำว่าเสียหรือใช้ไม่ได้")
    if closed:
        if not (t.cancel or t.cancel_date):
            if t.unsure_date:
                reasons.append(f"ข้อความบอกว่าแก้ไขแล้ว มีวันที่ {t.unsure_date} แต่ไม่แน่ใจว่าเป็นวันยกเลิก")
        extra = {
            "cancel_unknown": not (t.cancel or t.cancel_date or t.unsure_date),
            "cancelled_at_from": "message" if t.cancel_date else "report" if report_date else "sent",
            "cancel_telegram": t.cancel or None,
            "cancelled_at": t.cancel_date or default_date or None,
            "close_time": t.cancel_time or None,
            "cancel_by_position": bool(t.cancel) and not t.cancel_sure,
        }
        reasons.append(far_date_reason(t.cancel_date, sent, max_age_days, "วันที่ยกเลิก"))
    reasons.append(far_date_reason(t.report_date, sent, max_age_days, "วันที่แจ้ง"))
    return {
        "symptom": extract_symptom(text) or "ยังไม่ระบุ",
        "cause": extract_cause(text),
        "work_status": "แก้ไขแล้ว" if closed else work or "—",
        "telegram": t.report or "—",
        "date": t.report_date or (closed and t.cancel_date) or default_date,
        "is_closed_today": closed,
        "usability": "" if closed else extract_usability(text),
        "watchkeeper": "" if closed else extract_watchkeeper(text),
        "open_date_known": bool(t.report_date),
        "date_from": ("telegram" if t.report else "message") if t.report_date else "report" if report_date else "sent",
        "reasons": [r for r in dict.fromkeys(reasons) if r],
        "extra": extra,
    }


def extract_telegram_and_date(text: str, near: str | None = None) -> tuple[str, str]:
    """โทรเลขแจ้งขัดข้องและวันที่ (โทรเลขยกเลิกอ่านด้วย read_telegrams)"""
    t = read_telegrams(text, near)
    return t.report, t.report_date


SECTION_MAX_AGE_DAYS = 7  # เท่ากับเกณฑ์วันที่ของรายงานประจำวัน


def _report_item(
    raw_km: str, body: str, scope: str, report_date: str, gates: list[dict[str, Any]],
    *, received_at: str | None = None, max_age_days: int = DAILY_MAX_AGE_DAYS, headed: bool = False, whole: str | None = None,
) -> dict[str, Any]:
    """ข้อมูลของเครื่องกั้นหนึ่งเครื่องจากข้อความหนึ่งรายการ (headed, whole ดู drl.broken_doubt)"""
    km_res = gm.match_gate(raw_km, gates, text=body) if raw_km else {"status": "ไม่พบ กม.", "matched": False}
    return {
        "scope": scope or "ไม่ระบุ",
        "raw_km": raw_km,
        "km_match": km_res,
        "km_display": km_res["matched_gate"]["km"] if km_res.get("matched") else raw_km,
        **read_item_facts(body, report_date=report_date, received_at=received_at, max_age_days=max_age_days),
        "broken_doubt": drl.broken_doubt(body, headed=headed, whole=whole),
        "live": whole is not None,
        "raw_text": body,
    }


def parse_line_message(text: str, gates: list[dict[str, Any]], received_at: str | None = None) -> dict[str, Any]:
    """อ่านเฉพาะรายการที่ขึ้นต้นแบบ "1)" ใช้กับข้อความแจ้งเหตุระหว่างวัน (รายงานประจำวันใช้ parse_daily_report)"""
    lines = [ln.strip() for ln in to_arabic(text).splitlines() if ln.strip()]
    report_date = ""
    scope_section = ""
    items: list[dict[str, Any]] = []
    out_of_service: list[dict[str, Any]] = []

    i = 0
    while i < len(lines):
        ln = lines[i]
        report_date = report_date or read_report_date(ln, received_at)

        if "นอกทางโครงการทางคู่" in ln:
            scope_section = "นอกทางคู่"
        elif "ในเขตโครงการทางคู่" in ln:
            scope_section = "ในทางคู่"

        # ตรวจจับรายการ ก.3 ไม่ได้ใช้งานที่ระบุแบบบรรทัดสรุป
        if "ไม่ได้ใช้งาน" in ln:
            kms = drl.read_kms(ln)
            for km_raw in kms:
                out_of_service.append({
                    "raw_km": km_raw,
                    "match": gm.match_gate(km_raw, gates, text=ln),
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

            for kms, own in drl.split_by_gate(body) or [([""], body)]:
                items += [
                    _report_item(km, own, scope_section, report_date, gates, received_at=received_at, whole=text,
                                 max_age_days=DAILY_MAX_AGE_DAYS if report_date else LIVE_MAX_AGE_DAYS)
                    for km in kms
                ]
        i += 1

    return {
        "report_date": report_date,
        "items_count": len(items),
        "items": items,
        "out_of_service": out_of_service,
    }


def parse_daily_report(text: str, gates: list[dict[str, Any]], received_at: str | None = None) -> dict[str, Any]:
    """อ่านรายงานประจำวันทุกรูปแบบที่พบ คืนรายการเครื่องกั้น พร้อมสิ่งที่แยกออกและบรรทัดที่อ่านไม่ออก"""
    norm = to_arabic(text)
    report_date = read_report_date(norm, received_at)
    entries = drl.read_entries(norm, received_at)
    items = [
        {**_report_item(km, e.text, e.scope, e.day or report_date, gates, received_at=received_at, headed=e.headed), **({"details": e.details} if e.details else {})}
        for e in entries if e.kind == drl.FAULT for km in e.kms
    ]
    unread = [
        {"text": " ".join([e.text, *e.details]), "kms": e.kms, "reason": e.reason} for e in entries if e.kind == drl.UNREAD
    ]
    return {
        "report_date": report_date,
        "items_count": len(items),
        "items": items,
        "out_of_service": [
            {"raw_km": km, "match": gm.match_gate(km, gates, text=e.text), "note": e.text}
            for e in entries if e.kind == drl.NOT_IN_USE for km in e.kms
        ],
        "unread": unread,
        "unread_count": len(unread),
        "skipped": [
            {"text": e.text, "why": _SKIP_REASONS.get(e.kind) or e.reason}
            for e in entries if e.kind == drl.SKIPPED or e.kind in _SKIP_REASONS
        ],
        "station_count": sum(e.kind == drl.STATION for e in entries),
        "inactive_count": sum(len(e.kms) for e in entries if e.kind == drl.INACTIVE),
    }


def parse_sectioned_message(text: str, gates: list[dict[str, Any]], received_at: str | None = None) -> dict[str, Any]:
    """ข้อความระหว่างวันที่เขียนเป็นส่วนแบบรายงาน อ่านทีละส่วนเหมือนรายงานประจำวัน แต่ไม่นับเป็นการยืนยันข้อมูลประจำวัน

    บรรทัดที่อ่านไม่ออกเข้าคิวเฉพาะที่พูดถึงเครื่องกั้นเสียหรือมี กม.
    """
    parsed = parse_daily_report(text, gates, received_at)
    unread = [u for u in parsed["unread"] if u["kms"] or drl.reports_gate_fault(u["text"])]
    for it in parsed["items"]:
        closed_on = it["extra"].get("cancelled_at") if it["extra"].get("cancelled_at_from") == "report" else ""
        day = closed_on or (it["date"] if it["date_from"] == "report" else "")
        it["reasons"] += [r for r in [far_date_reason(day, received_at, SECTION_MAX_AGE_DAYS, "วันที่ของรายงาน")] if r]
    return {**parsed, "unread": unread, "unread_count": len(unread)}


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


def _date_mismatch_known(fault: dict[str, Any], web_iso: str, line_iso: str) -> bool:
    """วันที่คู่นี้ (เว็บกับ LINE) เคยบันทึกหรือมีคนตรวจกับเหตุนี้แล้ว รายงานส่งซ้ำทุกวันจึงไม่ต้องลงอีก"""
    web_part = f"วันที่ไม่ตรง (เว็บ {iso_to_thai_short(web_iso)} /"
    return any(
        web_part in str(p.get("diff_summary") or "") and date_to_iso(p.get("reported_at_line")) == line_iso
        for p in json.loads(fault.get("reviewed_progress_json") or "[]")
    )


def _build_item_proposal(
    raw_km: str, gates: list[dict[str, Any]], open_by_gate: dict[Any, dict[str, Any]], **given: Any
) -> dict[str, Any]:
    """ข้อเสนอของหนึ่งรายการ พร้อมข้อมูลที่ใช้เทียบกับเหตุที่ปิดแล้ว (_facts) และวิธีสร้างใหม่ (_rebuild) ไม่บันทึกลงฐาน"""
    extra = given.get("extra_payload") or {}
    closed = bool(given["is_closed_today"])

    def rebuild(*, keep_open: bool, **changed: Any) -> dict[str, Any]:
        again = _build_item_proposal(raw_km, gates, open_by_gate if keep_open else {}, **{**given, **changed})
        if again["proposal_kind"] == "open_fault" and proposal.get("_details"):
            _attach_details(again, proposal["_details"], [])
        return again

    proposal = _item_proposal(raw_km, gates, open_by_gate, **given)
    proposal["_facts"] = {
        "closed": closed,
        "telegram": given["telegram"],
        "date": given["fault_date"] if given.get("open_date_known", True) else None,
        "cancel": extra.get("cancel_telegram") if closed else None,
        "cancel_date": extra.get("cancelled_at") if closed else None,
    }
    proposal["_rebuild"] = rebuild
    return proposal


def _item_proposal(
    raw_km: str,
    gates: list[dict[str, Any]],
    open_by_gate: dict[Any, dict[str, Any]],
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
    aliases: list[dict[str, Any]] | None = None,
    match: dict[str, Any] | None = None,
    open_date_known: bool = True,
    review_reasons: list[str] | None = None,
    typed: dict[str, str] | None = None,
    date_from: str | None = None,
    broken_doubt: str = "",
    live: bool = False,
) -> dict[str, Any]:
    """สร้างข้อเสนอ open_fault หรือ fault_progress จากหนึ่งรายการเหตุขัดข้อง (ส่ง match มาเองได้ถ้าจับคู่ไว้แล้ว)"""
    extra = dict(extra_payload or {})
    typed = {k: v for k, v in (typed or {}).items() if v}
    reasons = list(review_reasons or [])
    by_position = extra.pop("cancel_by_position", False)
    cancel_unknown = extra.pop("cancel_unknown", False)
    no_telegram = not is_telegram_number(telegram)
    if no_telegram:
        telegram = "—"
    if date_from:
        extra["reported_at_from"] = date_from
    km_res = match or gm.match_gate(raw_km, gates, retired_gates=retired_gates, aliases=aliases, text=raw_text)
    match_info = gm.match_summary(km_res, raw_km, raw_text)

    use_val = usability or ("ใช้ได้บางส่วน" if symptom == "คานลงช้า" else "ใช้ไม่ได้")
    guard_val = watchkeeper_status or "ยังไม่ระบุ"
    work_val = "แก้ไขแล้ว" if is_closed_today else (work_status if work_status not in ("—", "") else "รอดำเนินการ")

    opens = not km_res.get("matched") or not open_by_gate.get(km_res["matched_gate"].get("id") or km_res["matched_gate"]["km"])
    if opens:
        cancel_tel = telegram_or_none(extra.get("cancel_telegram"))
        if is_closed_today and no_telegram and not (open_date_known and cancel_tel):
            extra["history_only"] = True  # ไม่มีเหตุให้ปิด เก็บเป็นประวัติของเครื่อง
            if cancel_tel and by_position:
                reasons.append(f"แยกไม่ออกว่า {cancel_tel} เป็นโทรเลขแจ้งหรือโทรเลขยกเลิก และไม่มีเหตุที่เปิดค้างของเครื่องนี้")
        elif is_closed_today:
            if cancel_unknown:
                reasons.append("ข้อความบอกว่าแก้ไขแล้ว แต่ไม่มีโทรเลขยกเลิกหรือวันยกเลิก")
            if not open_date_known:
                extra["open_date_missing"] = True
                reasons.append("ไม่บอกวันที่แจ้งขัดข้อง และไม่มีเหตุที่เปิดค้างของเครื่องนี้")
        elif no_telegram and broken_doubt:
            reasons.append(broken_doubt)
        elif live and broken_doubt == drl.NOT_CLEARLY_BROKEN:
            reasons.append(f"มีโทรเลข แต่{broken_doubt} และไม่มีเหตุที่เปิดค้างของเครื่องนี้")
        if typed.get("cause") and cause == "ไม่ทราบสาเหตุ":
            extra["note"] = " · ".join(
                x for x in (f"สาเหตุที่พิมพ์: {typed['cause']}", extra.get("note") or (f"{note_prefix} ({raw_text})" if raw_text else note_prefix)) if x
            )
        if reasons:
            extra["review_reason"] = " · ".join(dict.fromkeys(reasons))

    if not km_res.get("matched"):
        rg = km_res.get("retired_gate")
        if rg:
            payload = {
                "match": match_info,
                "raw_km": raw_km,
                "km": None,
                "retired_gate": {
                    "id": rg.get("id"),
                    "km": rg["km"],
                    "between": _gate_between(rg),
                    "ton": rg.get("ton", ""),
                },
                "reason": km_res["reason"],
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
                "km_diff_meters": km_res.get("diff_m"),
                "proposed_payload": payload,
            }

        payload = {
            "match": match_info,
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
    gate_id = mg.get("id")
    existing = open_by_gate.get(gate_id or km)

    if existing is None:
        payload = {
            "match": match_info,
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

    if _is_known_old_fault(existing, telegram, fault_date):
        # เกณฑ์อายุวันที่แจ้งมีไว้กันเปิดเหตุใหม่ผิดวัน ไม่ขวางความคืบหน้าหรือการปิดของเหตุที่ค้างนาน
        reasons = [r for r in reasons if not (r.startswith("วันที่แจ้ง ") and _TOO_OLD in r)]
    diffs: list[str] = []
    web_iso = date_to_iso(existing.get("reported_at") or existing.get("date"))
    line_iso = date_to_iso(fault_date)
    if open_date_known and web_iso and line_iso and web_iso != line_iso and not _date_mismatch_known(existing, web_iso, line_iso):
        diffs.append(f"วันที่ไม่ตรง (เว็บ {iso_to_thai_short(web_iso)} / LINE {fault_date})")
    person_values = existing.get("person_values") or {}  # ค่าที่คนแขวงตั้งไว้ล่าสุด
    told_values = existing.get("told_values") or {}
    kept: list[str] = []

    def person_wins(key: str, value: str) -> bool:
        """ไม่มีโทรเลข หรือย้ำค่าที่ LINE เคยบอกก่อนคนแขวงแก้ ไม่ใช่ข่าวใหม่ที่จะเปลี่ยนค่าของคนได้เอง"""
        return person_values.get(key) == existing.get(key) and (no_telegram or value in told_values.get(key, ()))

    web_work = existing.get("repair_status") or existing.get("work") or ""
    if work_status not in ("—", "", web_work) and web_work and person_wins("repair_status", work_status):
        kept.append(f"สถานะงานซ่อม {web_work}")
    if work_status not in ("—", "") and web_work and work_status != web_work:
        diffs.append(f"สถานะใหม่ ({web_work} → {work_status})")
    if is_closed_today and not any("แก้ไขแล้ว" in d for d in diffs):
        diffs.append("แก้ไขแล้ววันนี้")
    web_tel = existing.get("report_telegram") or existing.get("tel") or "—"
    if telegram != "—" and not is_telegram_number(web_tel):
        diffs.append(f"พบเลขโทรเลข {telegram}")
        by_person = existing.get("reported_at_from") == "web" or (
            existing.get("source_channel") == "web" and not existing.get("reported_at_from")
        )
        if by_person and open_date_known and web_iso and line_iso and web_iso != line_iso:
            reasons.append(f"วันที่ในโทรเลข {fault_date} ไม่ตรงกับวันแจ้งที่คนแขวงกรอกไว้ {iso_to_thai_short(web_iso)}")
    cancel_tel = extra.get("cancel_telegram") if is_closed_today else None
    if cancel_tel:
        if telegram_key(cancel_tel) == telegram_key(web_tel):
            reasons.append(f"โทรเลขที่ใช้ปิดเหตุเป็นเลขเดียวกับโทรเลขแจ้ง ({cancel_tel})")
        elif by_position and not is_telegram_number(web_tel):
            reasons.append(f"แยกไม่ออกว่า {cancel_tel} เป็นโทรเลขแจ้งหรือโทรเลขยกเลิก")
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
            if person_wins(key, value):
                kept.append(existing[key])
    if kept and not is_closed_today:
        reasons.append(f"คนแขวงตั้งไว้เป็น {', '.join(kept)} จึงไม่เปลี่ยนให้เอง")
    if not is_closed_today and existing.get("symptom"):
        known = " ".join(str(x) for x in (
            existing["symptom"], existing.get("symptom_detail"), existing.get("cause"), *existing.get("seen_texts", ())
        ) if x)
        new_kinds = [k for k in drl.symptom_kinds(raw_text) if k not in drl.symptom_kinds(known)]
        if symptom not in ("", "ยังไม่ระบุ") and existing["symptom"] in ("ยังไม่ระบุ", "—", "ไม่มีข้อมูล"):
            stated["symptom"] = symptom
            new_kinds = [symptom, *(k for k in new_kinds if k != symptom)]
        if new_kinds:
            diffs.append(f"อาการใหม่: {', '.join(new_kinds)}")
    web_cause = existing.get("cause")
    if cause != "ไม่ทราบสาเหตุ" and web_cause in ("", "—", "ยังไม่ระบุ", "ไม่มีข้อมูล", "ไม่ทราบสาเหตุ"):
        stated["cause"] = cause
        diffs.append(f"สาเหตุ {typed.get('cause') or cause}")
    elif typed.get("cause") and typed["cause"] != web_cause and (cause == "ไม่ทราบสาเหตุ" or cause != web_cause):
        diffs.append(f"สาเหตุที่พิมพ์: {typed['cause']}")
    elif cause not in ("ไม่ทราบสาเหตุ", web_cause) and not is_closed_today and not typed.get("cause"):
        if cause not in map(extract_cause, existing.get("seen_texts", ())):  # สาเหตุบนเว็บไม่เปลี่ยนเอง จดไว้ครั้งเดียว
            diffs.append(f"ข้อความบอกสาเหตุต่างไป ({web_cause} → {cause})")
    if typed.get("spare_parts") and typed["spare_parts"] != existing.get("spare_parts"):
        diffs.append(f"อะไหล่: {typed['spare_parts']}")
    for key, label in (("repair_detail", "การซ่อม"), ("note", "หมายเหตุ")):
        if typed.get(key):
            diffs.append(f"{label}: {typed[key]}")
    if not diffs:
        diffs.append("ข้อมูลตรงกับเหตุขัดข้องที่เปิดค้างอยู่")

    payload = {
        "match": match_info,
        "km": km,
        "between": mg.get("between", ""),
        "repair_status": work_val if work_status not in ("—", "") or is_closed_today else web_work,
        # ปิดเหตุแสดงโทรเลขยกเลิก ไม่แสดงโทรเลขแจ้ง เพราะคนตรวจแก้เลขที่ใช้ปิดจากช่องนี้
        "related_telegram": cancel_tel or None if is_closed_today else None if telegram == "—" else telegram,
        "reported_at_line": fault_date,
        "is_closed_today": is_closed_today,
        "diff_summary": " · ".join(diffs),
        "has_change": not (len(diffs) == 1 and diffs[0].startswith("ข้อมูลตรง")),
        "note": f"เทียบรายงาน LINE: {' · '.join(diffs)}" + (" · ไม่มีโทรเลขยกเลิก" if is_closed_today and cancel_unknown else ""),
        "raw_text": raw_text,
        **stated,
    }
    if reasons:
        extra["review_reason"] = " · ".join(dict.fromkeys(reasons))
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


def _unread_line_proposal(
    unread: dict[str, Any],
    report_date: str,
    gates: list[dict[str, Any]],
    retired_gates: list[dict[str, Any]] | None = None,
    aliases: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """บรรทัดที่อ่านไม่ออก: ไม่ผูกเครื่องกั้นให้ จึงไม่มีทางนำเข้าอัตโนมัติ คนเลือกเครื่องกั้นเองหรือปัดตก"""
    candidates: list[dict[str, Any]] = []
    first: dict[str, Any] | None = None
    for km in unread["kms"] or [""]:
        res = gm.match_gate(km, gates, retired_gates=retired_gates, aliases=aliases, text=unread["text"])
        first = first or res
        hit = res["matched_gate"]
        found = [gm.candidate_dict(hit, res["diff_m"])] if hit else res["candidates"]
        candidates.extend(c for c in found if c.get("gate_id", c["km"]) not in {x.get("gate_id", x["km"]) for x in candidates})
    typed = unread["kms"][0] if len(unread["kms"]) == 1 else ""
    telegrams = read_telegrams(unread["text"], date_to_iso(report_date))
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
            "match": {
                **gm.match_summary(first or {}, typed, unread["text"]),
                "remember_suggest": typed or ("" if unread["kms"] else gm.suggest_name(unread["text"])),
            },
            "km": None,
            "reason": unread["reason"],
            "candidates": candidates,
            "symptom": extract_symptom(unread["text"]) or "ยังไม่ระบุ",
            "cause": extract_cause(unread["text"]),
            "usability": "ใช้ไม่ได้",
            "watchkeeper_status": "ยังไม่ระบุ",
            "repair_status": "รอดำเนินการ",
            "report_telegram": telegrams.report or "—",
            "reported_at": telegrams.report_date or report_date,
            "is_closed_today": False,
            "note": f"บรรทัดที่ต้องให้คนตรวจ ({unread['text']})",
            "raw_text": unread["text"],
        },
    }


def unread_line_key(payload: dict[str, Any]) -> tuple[str, bool]:
    """บอกว่าบรรทัดที่อ่านไม่ออกเป็นบรรทัดเดิมหรือไม่ บรรทัดที่รอเพราะวันที่ผิดไม่นับเป็นบรรทัดเดียวกับที่วันที่ถูก"""
    return drl.line_key(str(payload.get("raw_text") or "")), is_impossible_date(payload.get("reported_at"))


def _attach_details(proposal: dict[str, Any], details: list[str], open_faults: list[dict[str, Any]]) -> None:
    """ต่อบรรทัดรายละเอียดเข้าหมายเหตุ ไม่แตะโทรเลข วันที่ อาการ และสถานะของรายการ"""
    payload = proposal["proposed_payload"]
    proposal["_details"] = details
    payload["raw_text"] = " ".join([payload["raw_text"], *details])
    if proposal["proposal_kind"] == "open_fault":
        payload["note"] = f"อ่านจากรายงานประจำวัน ({payload['raw_text']})"
        return
    fault = next((f for f in open_faults if f.get("id") == proposal["fault_id"]), {})
    seen = [drl.line_key(t) for t in fault.get("seen_texts", ())]
    new = [
        d for d in details
        if not any(re.search(rf"(?<!\d){re.escape(drl.line_key(d))}(?!\d)", s) for s in seen)
    ]
    if not new:
        return
    added = f"รายละเอียดเพิ่ม: {' · '.join(new)}"
    if payload["has_change"]:
        payload["diff_summary"] += f" · {added}"
    else:
        # มีแค่รายละเอียดใหม่ ให้คนอ่านก่อน ไม่นำเข้าอัตโนมัติ
        payload.update(diff_summary=added, has_change=True, detail_only=True)
    payload["note"] = f"เทียบรายงาน LINE: {payload['diff_summary']}"


def _tells_gate_status(item: dict[str, Any]) -> bool:
    """รายการบอกสถานะเครื่องกั้นจริง ไม่ใช่รายการงานอื่นที่มีแค่ กม. เช่น ทาสี ตัดหญ้า"""
    return bool(
        item["is_closed_today"] or not item.get("broken_doubt") or is_telegram_number(item["telegram"])
        or item["work_status"] != "—" or item["usability"]
    )


def ocr_was_read(ocr_data: dict[str, Any]) -> bool:
    """รูปรายงานอ่านได้จริง: มีรายการที่บอก กม. หรือยอดของชนิดใดชนิดหนึ่ง โครงว่างไม่นับ"""
    def rows(value: Any) -> list[dict[str, Any]]:
        return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []

    items = [it for k in ("open_fault_items", "resolved_items", "out_of_service_items") for it in rows(ocr_data.get(k))]
    counts = [t for s in rows(ocr_data.get("by_scope")) for t in (s, *rows(s.get("by_type")))]
    return any(str(it.get("km") or "").strip() for it in items) or any(
        re.search(r"\d", to_arabic(str(v))) for t in counts for k, v in t.items() if k not in ("scope", "gate_type", "by_type") and v is not None
    )


def generate_proposals_from_daily_report(
    text: str,
    gates: list[dict[str, Any]],
    open_faults: list[dict[str, Any]],
    retired_gates: list[dict[str, Any]] | None = None,
    parsed: dict[str, Any] | None = None,
    aliases: list[dict[str, Any]] | None = None,
    received_at: str | None = None,
) -> dict[str, Any]:
    """
    อ่านรายงานประจำวัน LINE แล้วจำแนกเป็นชุดข้อเสนอรอคนยืนยัน:
    - open_fault: เครื่องที่ยังไม่มีเหตุค้าง (หรือ กม. ไม่ตรงทะเบียนให้คนเลือก)
    - fault_progress: เครื่องที่มีเหตุค้างอยู่แล้ว (ไม่เปิดเหตุใหม่)
    - registry_change: เครื่องที่ระบุ 'ไม่ได้ใช้งาน' หรือยอดแยกชนิด/ทางคู่ไม่ตรงกับทะเบียน
    - บรรทัดที่อ่านไม่ออก: open_fault ที่ไม่ผูกเครื่องกั้นและมี unread_line พร้อมเหตุผล
    ส่ง parsed มาเองเมื่ออ่านข้อความด้วยตัวอ่านอื่นไว้แล้ว (ข้อความแจ้งเหตุระหว่างวัน)
    """
    parsed = parsed or parse_daily_report(text, gates, received_at)
    open_by_gate = index_open_faults(open_faults, gates)

    proposals: list[dict[str, Any]] = []

    # บรรทัดที่ไม่มี กม. แต่มีชื่อที่แขวงเคยยืนยันไว้ เป็นรายการปกติที่รอคนยืนยัน
    items, unread = list(parsed["items"]), []
    for u in parsed.get("unread", []):
        named = not u["kms"] and u["reason"] == drl.WHY_NO_KM and aliases and gm.match_gate(
            "", gates, retired_gates=retired_gates, aliases=aliases, text=u["text"]
        )["method"]
        if named:
            items.append(_report_item("", u["text"], "", parsed["report_date"], gates, received_at=received_at))
        else:
            unread.append(u)

    for it in items:
        proposals.append(
            _build_item_proposal(
                it["raw_km"],
                gates,
                open_by_gate,
                symptom=it["sym"] if "sym" in it else it["symptom"],
                cause=it["cause"],
                work_status=it["work_status"],
                usability=it["usability"],
                watchkeeper_status=it["watchkeeper"],
                telegram=it["telegram"],
                fault_date=it["date"],
                is_closed_today=it["is_closed_today"],
                raw_text=it["raw_text"],
                extra_payload=it["extra"],
                open_date_known=it["open_date_known"],
                review_reasons=it["reasons"],
                date_from=it.get("date_from"),
                broken_doubt=it.get("broken_doubt", ""),
                live=it.get("live", False),
                retired_gates=retired_gates,
                aliases=aliases,
            )
        )
        if it.get("details"):
            _attach_details(proposals[-1], it["details"], open_faults)

    # ข้อเสนอปรับทะเบียน (1): รายการ "ไม่ได้ใช้งาน"
    was_read = bool(parsed["out_of_service"]) or any(map(_tells_gate_status, parsed["items"])) or drl.says_gate_totals_or_normal(to_arabic(text))
    for oos in parsed["out_of_service"]:
        km_res = gm.match_gate(oos["raw_km"], gates, retired_gates=retired_gates, aliases=aliases, text=oos["note"])
        mg, rg = km_res["matched_gate"], km_res["retired_gate"]
        match_info = gm.match_summary(km_res, oos["raw_km"])
        if rg:
            proposals.append({
                "proposal_kind": "registry_change",
                "registry_change_kind": "status_change",
                "gate_id": None,
                "fault_id": None,
                "raw_km": oos["raw_km"],
                "km_match_status": "ยกเลิกแล้ว",
                "km_diff_meters": km_res.get("diff_m"),
                "proposed_payload": {
                    "match": match_info,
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
        gate_id = mg.get("id") if mg else None
        proposals.append({
            "proposal_kind": "registry_change",
            "registry_change_kind": "status_change",
            "gate_id": gate_id,
            "fault_id": None,
            "raw_km": oos["raw_km"],
            "km_match_status": km_res.get("status", "กม. ไม่ตรงทะเบียน"),
            "km_diff_meters": km_res.get("diff_m"),
            "proposed_payload": {
                "match": match_info,
                **({} if mg else {"candidates": km_res["candidates"]}),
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

    proposals.extend(_unread_line_proposal(u, parsed["report_date"], gates, retired_gates, aliases) for u in unread)

    return {
        "report_date": parsed["report_date"],
        "was_read": was_read,
        **{k: parsed.get(k, 0) for k in REPORT_COUNT_KEYS},
        "proposals": proposals,
    }


def _ocr_date_from(own_date: Any, telegram: str, report_date: str) -> str:
    if own_date:
        return "telegram" if is_telegram_number(telegram) else "message"
    return "report" if report_date else "sent"


def generate_proposals_from_ocr_payload(
    ocr_data: dict[str, Any],
    gates: list[dict[str, Any]],
    open_faults: list[dict[str, Any]],
    known_khaengs: list[str] | None = None,
    khaeng_override: str | None = None,
    retired_gates: list[dict[str, Any]] | None = None,
    aliases_by_khaeng: dict[str, list[dict[str, Any]]] | None = None,
    received_at: str | None = None,
) -> dict[str, Any]:
    """
    แปลงผลอ่าน JSON จากรูปรายงาน LINE เป็นชุดข้อเสนอ (แยกตามแขวงและเทียบทะเบียนด้วยตัวจับคู่กลาง)
    - กรองทะเบียนและเหตุค้างเฉพาะแขวงที่ตรงกับ khaeng_name เพื่อไม่ให้ยอดต่างแขวงปนกัน
    - แขวงที่ยังไม่มีทะเบียนในตาราง gate จะคืน has_registry=False และ proposals=[]
    """
    raw_khaeng = khaeng_override if khaeng_override is not None else ocr_data.get("khaeng_name")
    khaeng = normalize_khaeng_name(raw_khaeng, known_khaengs)
    near = (received_at or "")[:10] or None
    report_date = normalize_thai_date(str(ocr_data.get("report_date") or ""), near)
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

    khaeng_ids = {g.get("id") for g in khaeng_gates}
    open_by_gate = index_open_faults([f for f in open_faults if f.get("gate_id") in khaeng_ids], khaeng_gates)
    aliases = (aliases_by_khaeng or {}).get(khaeng, [])

    def match(km: str, text: str = "") -> dict[str, Any]:
        return gm.match_gate(km, khaeng_gates, retired_gates=khaeng_retired, aliases=aliases, text=text)

    sent = max(filter(None, (date_to_iso(report_date), (received_at or "")[:10])), default=None)
    proposals: list[dict[str, Any]] = []
    open_items = ocr_data.get("open_fault_items") if isinstance(ocr_data.get("open_fault_items"), list) else []
    resolved_items = ocr_data.get("resolved_items") if isinstance(ocr_data.get("resolved_items"), list) else []
    oos_items = ocr_data.get("out_of_service_items") if isinstance(ocr_data.get("out_of_service_items"), list) else []

    # รายการเดียวกันที่อยู่ทั้งในช่องเสียและช่องแก้ไขแล้ว ใช้ช่องแก้ไขแล้ว แต่ถ้าโทรเลขหรืออาการต่างกันเป็นคนละเหตุ
    resolved_by_key: dict[tuple[str, Any], list[dict[str, Any]]] = {}

    def is_resolved(key: tuple[str, Any], it: dict[str, Any]) -> bool:
        tel = to_arabic(str(it.get("telegram") or ""))
        sym = _normalize_symptom(to_arabic(str(it.get("symptom") or "")))
        for r in resolved_by_key.get(key, ()):
            opened = to_arabic(str(r.get("open_telegram") or ""))
            if is_telegram_number(tel) and is_telegram_number(opened):
                if same_telegram(tel, opened):
                    return True
            elif not is_telegram_number(tel) and sym in ("ยังไม่ระบุ", _normalize_symptom(to_arabic(str(r.get("symptom_or_cause") or "")))):
                return True
        return False

    for it in resolved_items:
        if not isinstance(it, dict) or _is_non_gate_type(it.get("gate_type")):
            continue
        r_km = to_arabic(str(it.get("km") or ""))
        if not r_km.strip():
            continue
        resolved_by_key.setdefault(("raw_km", re.sub(r"\s+", "", r_km)), []).append(it)
        mg = match(r_km)["matched_gate"]
        if mg and mg.get("id") is not None:
            resolved_by_key.setdefault(("gate_id", mg["id"]), []).append(it)

    for it in open_items:
        if not isinstance(it, dict) or _is_non_gate_type(it.get("gate_type")):
            continue
        raw_km = to_arabic(str(it.get("km") or ""))
        if raw_km.strip():
            if is_resolved(("raw_km", re.sub(r"\s+", "", raw_km)), it):
                continue
            mg = match(raw_km)["matched_gate"]
            if mg and mg.get("id") is not None and is_resolved(("gate_id", mg["id"]), it):
                continue
        note = to_arabic(str(it.get("note") or ""))
        raw_sym = to_arabic(str(it.get("symptom") or ""))
        raw_cause = to_arabic(str(it.get("cause") or ""))
        raw_work = to_arabic(str(it.get("repair_status") or ""))
        raw_use = to_arabic(str(it.get("usage_status") or ""))
        raw_guard = to_arabic(str(it.get("guard_status") or ""))
        tel = to_arabic(str(it.get("telegram") or "")) or "—"
        f_date = normalize_thai_date(str(it.get("fault_date") or ""), near) or report_date
        work_norm = extract_work_status(raw_work) or raw_work
        fixed = work_norm == "แก้ไขแล้ว"
        reasons = [far_date_reason(f_date if it.get("fault_date") else "", sent, DAILY_MAX_AGE_DAYS, "วันที่แจ้ง")]
        extra: dict[str, Any] = {"note": note} if note else {}
        if fixed:
            extra.update(cancel_unknown=True, cancelled_at=report_date or None, cancelled_at_from="report" if report_date else "sent")
        said = " ".join(x for x in (raw_sym, raw_cause, raw_work, raw_use, note) if x)
        if fixed and tgr.says_waiting(said):
            reasons.append(BOTH_WAITING_AND_FIXED)
        # รวมค่าทุกช่องที่รูปบอก ไม่อย่างนั้นรูปวันถัดไปที่เปลี่ยนแค่คนเฝ้าหรือสถานะจะดูเหมือนข้อความเดิม
        raw_line = " · ".join(x for x in (raw_km, raw_sym, raw_cause, tel if tel != "—" else "", raw_work, raw_use, raw_guard, note) if x)
        proposals.append(
            _build_item_proposal(
                raw_km,
                khaeng_gates,
                open_by_gate,
                symptom=_normalize_symptom(raw_sym),
                cause=_normalize_cause(raw_cause, fallback_text=f"{raw_sym} {note}"),
                work_status=work_norm,
                usability=raw_use,
                watchkeeper_status=raw_guard,
                telegram=tel,
                fault_date=f_date,
                is_closed_today=fixed,
                raw_text=raw_line,
                open_date_known=bool(it.get("fault_date")),
                review_reasons=[r for r in reasons if r],
                typed={"cause": raw_cause},
                note_prefix="อ่านจากรูปรายงาน LINE",
                extra_payload=extra,
                date_from=_ocr_date_from(it.get("fault_date"), tel, report_date),
                broken_doubt=drl.broken_doubt(said, headed=image_category == "daily_report" and bool(raw_sym or raw_cause)),
                retired_gates=khaeng_retired,
                aliases=aliases,
            )
        )

    for it in resolved_items:
        if not isinstance(it, dict) or _is_non_gate_type(it.get("gate_type")):
            continue
        raw_km = to_arabic(str(it.get("km") or ""))
        sym_cause = to_arabic(str(it.get("symptom_or_cause") or ""))
        open_tel = to_arabic(str(it.get("open_telegram") or ""))
        close_tel = to_arabic(str(it.get("close_telegram") or ""))
        close_tel = close_tel if is_telegram_number(close_tel) else ""
        raw_open_date = normalize_thai_date(str(it.get("open_date") or ""), near)
        raw_close_date = normalize_thai_date(str(it.get("close_date") or ""), near)
        close_date = raw_close_date or report_date
        open_date = raw_open_date or close_date or report_date
        close_time = to_arabic(str(it.get("close_time") or ""))
        tel = open_tel or "—"
        reasons = [
            far_date_reason(raw_open_date, sent, DAILY_MAX_AGE_DAYS, "วันที่แจ้ง"),
            far_date_reason(raw_close_date, sent, DAILY_MAX_AGE_DAYS, "วันที่ยกเลิก"),
        ]
        if tgr.says_waiting(sym_cause):
            reasons.append(BOTH_WAITING_AND_FIXED)
        if close_tel and telegram_key(close_tel) == telegram_key(open_tel):
            reasons.append(f"โทรเลขยกเลิกเป็นเลขเดียวกับโทรเลขแจ้ง ({close_tel})")
        raw_line = " · ".join(x for x in (raw_km, sym_cause, f"เปิด {open_tel}" if open_tel else "", f"ปิด {close_tel}" if close_tel else "") if x)
        extra_resolved: dict[str, Any] = {
            "cancel_telegram": close_tel or None,
            "close_telegram": close_tel or None,
            "close_date": close_date or None,
            "cancelled_at": close_date or None,
            "close_time": close_time or None,
            "cancel_unknown": not (close_tel or raw_close_date),
            "cancelled_at_from": "message" if raw_close_date else "report" if report_date else "sent",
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
                open_by_gate,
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
                open_date_known=bool(raw_open_date),
                date_from=_ocr_date_from(raw_open_date, open_tel, report_date),
                review_reasons=[r for r in reasons if r],
                extra_payload=extra_resolved,
                retired_gates=khaeng_retired,
                aliases=aliases,
            )
        )

    for oos in oos_items:
        if not isinstance(oos, dict) or _is_non_gate_type(oos.get("gate_type")):
            continue
        raw_km = to_arabic(str(oos.get("km") or ""))
        note_txt = " · ".join(x for x in (to_arabic(str(oos.get("cause") or "")), to_arabic(str(oos.get("note") or ""))) if x)
        km_res = match(raw_km, note_txt)
        mg, rg = km_res["matched_gate"], km_res["retired_gate"]
        match_info = gm.match_summary(km_res, raw_km)
        if rg:
            proposals.append({
                "proposal_kind": "registry_change",
                "registry_change_kind": "status_change",
                "gate_id": None,
                "fault_id": None,
                "raw_km": raw_km,
                "km_match_status": "ยกเลิกแล้ว",
                "km_diff_meters": km_res.get("diff_m"),
                "proposed_payload": {
                    "match": match_info,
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
        gate_id = mg.get("id") if mg else None
        proposals.append({
            "proposal_kind": "registry_change",
            "registry_change_kind": "status_change",
            "gate_id": gate_id,
            "fault_id": None,
            "raw_km": raw_km,
            "km_match_status": km_res.get("status", "กม. ไม่ตรงทะเบียน"),
            "km_diff_meters": km_res.get("diff_m"),
            "proposed_payload": {
                "match": match_info,
                **({} if mg else {"candidates": km_res["candidates"]}),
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
        km_note = f" ({km_res['reason']})" if (km_res.get("diff_m") or 0) > 0 else ""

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

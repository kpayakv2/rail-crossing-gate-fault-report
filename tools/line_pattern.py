#!/usr/bin/env python3
"""อ่านข้อความ LINE ตามแพทเทิร์นใหม่ (คำขึ้นต้น + กม. แล้วบรรทัดละหัวข้อ) และสร้างคำถามกลับพร้อมปุ่ม

โมดูลนี้ไม่แตะฐานข้อมูลหรือเครือข่าย เซิร์ฟเวอร์ส่งบริบท (แขวง เครื่องกั้นที่จับคู่ได้ เหตุที่เปิดอยู่) เข้ามา
แล้วได้คำถามข้อถัดไปกลับไป หลักคือคนหน้างานจำแค่แพทเทิร์น ส่วนที่ขาดให้บอตถามแล้วกดปุ่มตอบ
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs

import daily_report_lines as drl
import parse_line_report as plr

PREFIX_KIND = {
    "แจ้งเสีย": "open_fault",
    "แจ้งซ่อม": "open_repair",
    "ความคืบหน้า": "progress",
    "แจ้งใช้ได้": "close",
    "แจ้งคืนดี": "close",
}

# ชื่อหัวข้อ (ยาวก่อนสั้น) -> คีย์
FIELD_ALIASES: list[tuple[str, str]] = sorted(
    [
        ("อาการเสีย", "symptom"),
        ("อาการ", "symptom"),
        ("อุปกรณ์", "equipment"),
        ("สถานี", "station"),
        ("ตอน", "ton"),
        ("สาเหตุ", "cause"),
        ("สภาพการใช้งาน", "usability"),
        ("สภาพ", "usability"),
        ("จัดคนเฝ้า", "watchkeeper"),
        ("คนเฝ้า", "watchkeeper"),
        ("โทรเลข", "telegram"),
        ("สถานะงานซ่อม", "repair_status"),
        ("สถานะ", "repair_status"),
        ("หมายเหตุ", "note"),
        ("รายการ", "item_text"),
        ("รายละเอียดการซ่อม", "repair_detail"),
        ("การซ่อม", "repair_detail"),
        ("อะไหล่", "spare_parts"),
        ("แก้ไขโดย", "fixed_by"),
        ("ผู้แก้ไข", "fixed_by"),
        ("เลขที่แจ้งความ", "police_report_no"),
        ("แจ้งความ", "police_report_no"),
        ("คู่กรณี", "counterparty"),
        ("ความเสียหาย", "damage"),
        ("ชนิด", "gate_type"),
        ("กม.", "km"),
        ("กม", "km"),
        ("แขวง", "khaeng"),
    ],
    key=lambda p: -len(p[0]),
)

FIELD_LABEL = {
    "symptom": "อาการ",
    "cause": "สาเหตุ",
    "usability": "สภาพการใช้งาน",
    "watchkeeper": "จัดคนเฝ้า",
    "telegram": "โทรเลข",
    "repair_status": "สถานะ",
    "note": "หมายเหตุ",
    "item_text": "รายการ",
    "repair_detail": "การซ่อม",
    "spare_parts": "อะไหล่",
    "fixed_by": "แก้ไขโดย",
    "police_report_no": "แจ้งความ",
    "counterparty": "คู่กรณี",
    "damage": "ความเสียหาย",
    "gate_type": "ชนิด",
}

# ตัวเลือก (เรียงให้คำยาวถูกเช็กก่อน เช่น "ใช้ได้บางส่วน" ก่อน "ใช้ได้")
# ค่าตาม CONTEXT.md: คำที่พิมพ์ (ซ้าย) -> ค่ามาตรฐาน (ขวา) เช็กตามลำดับ คำยาวหรือคำปฏิเสธก่อน
CHOICE_ALIASES: dict[str, tuple[tuple[str, str], ...]] = {
    "usability": (
        ("ใช้ได้บางส่วน", "ใช้ได้บางส่วน"),
        ("บางส่วน", "ใช้ได้บางส่วน"),
        ("ใช้ไม่ได้", "ใช้ไม่ได้"),
        ("ใช้งานไม่ได้", "ใช้ไม่ได้"),
        ("ใช้งานได้ปกติ", "ใช้งานได้ปกติ"),
        ("ใช้ได้ปกติ", "ใช้งานได้ปกติ"),
        ("ปกติ", "ใช้งานได้ปกติ"),
        ("ใช้ได้", "ใช้งานได้ปกติ"),
    ),
    "watchkeeper": (
        ("ยังไม่จัด", "ยังไม่จัด"),
        ("จัดไม่ได้", "จัดไม่ได้"),
        ("ไม่ต้องจัด", "ไม่ต้องจัด"),
        ("จัดแล้ว", "จัดแล้ว"),
    ),
}
CHOICES: dict[str, tuple[str, ...]] = {
    "usability": ("ใช้งานได้ปกติ", "ใช้ได้บางส่วน", "ใช้ไม่ได้"),
    "watchkeeper": ("จัดแล้ว", "ยังไม่จัด", "จัดไม่ได้", "ไม่ต้องจัด"),
}

REQUIRED: dict[str, tuple[str, ...]] = {
    "open_fault": ("symptom", "usability", "watchkeeper"),
    "open_repair": ("item_text",),
}
PROGRESS_ANY = ("telegram", "repair_status", "usability", "watchkeeper", "note")

# อุปกรณ์อื่นนอกจากเครื่องกั้น คำที่พิมพ์ (ยาวก่อน) -> ชื่อที่ใช้ในแอปแขวง
EQUIPMENT_ALIASES: tuple[tuple[str, str], ...] = (
    ("ประแจตกราง", "ประแจตกราง"),
    ("ตกราง", "ประแจตกราง"),
    ("ประแจ", "ประแจ"),
    ("เสาสัญญาณ", "สัญญาณ"),
    ("ไฟสัญญาณ", "สัญญาณ"),
    ("สัญญาณ", "สัญญาณ"),
    ("แทร็ค", "แทร็ค"),
    ("แทรค", "แทร็ค"),
    ("วงจรทาง", "แทร็ค"),
)
# เลขอุปกรณ์ (ตัวเลขหรืออักษรอังกฤษ) ตามด้วยตัวย่อสถานีได้ เช่น 101อย. -> ("101", "อย.")
EQUIPMENT_REF_RE = re.compile(r"^\s*([0-9][0-9A-Za-z/]*)\s*([ก-ฮ]{1,3}\.)?")

QUICK_REPLY_MAX = 13
LABEL_MAX = 20


def _first_line(text: str) -> str:
    for ln in (text or "").splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def detect_prefix(text: str) -> str | None:
    head = plr.to_arabic(_first_line(text))
    for prefix in sorted(PREFIX_KIND, key=len, reverse=True):
        if head.startswith(prefix):
            return prefix
    return None


def is_pattern_message(text: str) -> bool:
    return detect_prefix(text) is not None


def normalize_choice(key: str, raw: str) -> str | None:
    val = re.sub(r"\s+", "", raw or "")
    for alias, canon in CHOICE_ALIASES.get(key, ()):
        if alias in val:
            return canon
    return None


def _read_km(raw: str) -> str | None:
    """กม. หรือเสาตัวแรก เก็บตัวเลขครบทุกหลัก (ตัวเลขเกินรูปแบบให้ตัวจับคู่ส่งคนตรวจ ไม่ตัดทิ้ง)"""
    kms = drl.read_kms(plr.to_arabic(raw or "").strip())
    return re.sub(r"\s+", "", kms[0]) if kms else None


def read_equipment(text: str) -> tuple[dict[str, Any], str] | None:
    """อ่านอุปกรณ์จากต้นข้อความ คืน ({equipment, ref, station_text}, ข้อความที่เหลือ) หรือ None"""
    s = plr.to_arabic(text or "").strip()
    for alias, canon in EQUIPMENT_ALIASES:
        if s.startswith(alias):
            rest = s[len(alias):]
            m = EQUIPMENT_REF_RE.match(rest)
            ref = m.group(1) if m else None
            station_text = m.group(2) if m and m.group(2) else None
            remain = rest[m.end():] if m else rest
            return {"equipment": canon, "ref": ref, "station_text": station_text}, remain.strip(" :：\t")
    return None


def _parse_field_line(line: str) -> tuple[str, str] | None:
    """อ่านหนึ่งบรรทัดเป็น (คีย์, ค่า) ถ้าขึ้นต้นด้วยชื่อหัวข้อ หรือเดาจากค่าตัวเลือก"""
    s = plr.to_arabic(line).strip()
    if not s:
        return None
    for alias, key in FIELD_ALIASES:
        if s.startswith(alias):
            rest = s[len(alias):]
            if key == "km":
                km = _read_km(s)
                return ("km", km) if km else None
            if rest and not (rest[0] in " :：\t" or key in ("khaeng", "station")):
                continue
            value = rest.lstrip(" :：\t").strip()
            if not value:
                return None
            if key in CHOICES:
                return key, (normalize_choice(key, value) or value)
            return key, value
    for key in ("usability", "watchkeeper"):
        val = normalize_choice(key, s)
        if val:
            return key, val
    return None


def parse_report(text: str, known_khaengs: list[str] | None = None) -> dict[str, Any]:
    """อ่านข้อความแพทเทิร์นใหม่ คืน dict ของคำขึ้นต้น แขวง กม. #เลขข้อ และหัวข้อ"""
    prefix = detect_prefix(text)
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    head = plr.to_arabic(lines[0].strip()) if lines else ""
    rest_head = head[len(prefix):] if prefix else head
    m_ref = re.search(r"#\s*(\d+)", rest_head)
    khaeng_text, _found = plr.detect_khaeng_in_text(rest_head, known_khaengs)
    fields: dict[str, str] = {}
    unparsed: list[str] = []
    asset: dict[str, Any] = {}

    def take_equipment(text: str) -> bool:
        got_eq = read_equipment(text)
        if got_eq is None or asset.get("equipment"):
            return False
        eq, remain = got_eq
        asset.update({k: v for k, v in eq.items() if v or k not in asset})
        if remain and not fields.get("symptom"):
            fields["symptom"] = remain
        return True

    head_rest = rest_head.strip()
    m_ton = re.search(r"ตอน\s*([ก-๙.]+)", head_rest)
    if m_ton:
        asset["ton_text"] = m_ton.group(1)
    take_equipment(head_rest)
    for ln in lines[1:]:
        if take_equipment(ln):
            continue
        got = _parse_field_line(ln)
        if got is None:
            unparsed.append(ln.strip())
            continue
        key, val = got
        if key == "equipment":
            if not take_equipment(val):
                asset["equipment"] = val
            continue
        if key in ("station", "ton"):
            asset[f"{key}_text"] = val
            continue
        if key == "khaeng":
            k2, _ = plr.detect_khaeng_in_text("แขวง" + val, known_khaengs)
            khaeng_text = khaeng_text or k2
            continue
        if key == "km":
            continue
        fields[key] = val
    return {
        "prefix": prefix,
        "kind": PREFIX_KIND.get(prefix or ""),
        "khaeng_text": khaeng_text,
        "raw_km": _read_km(rest_head),
        "gate_text": rest_head.strip(),
        "item_ref": int(m_ref.group(1)) if m_ref else None,
        "fields": fields,
        "unparsed": unparsed,
        "asset": (
            {"equipment": asset["equipment"], "ref": asset.get("ref"),
             "station_text": asset.get("station_text"), "ton_text": asset.get("ton_text")}
            if asset.get("equipment") else None
        ),
    }


def parse_followup(text: str, known_khaengs: list[str] | None = None) -> dict[str, Any] | None:
    """อ่านข้อความตอบคำถามแบบพิมพ์ (ไม่มีคำขึ้นต้น) ต้องอ่านได้ทุกบรรทัด ไม่อย่างนั้นถือว่าไม่ใช่คำตอบ"""
    if is_pattern_message(text):
        return None
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return None
    out: dict[str, Any] = {"fields": {}}
    for ln in lines:
        got = _parse_field_line(ln)
        if got is None:
            return None
        key, val = got
        if key == "km":
            out["raw_km"] = val
        elif key == "khaeng":
            k2, _ = plr.detect_khaeng_in_text("แขวง" + val, known_khaengs)
            if not k2:
                return None
            out["khaeng_text"] = k2
        elif key in ("station", "ton"):
            out[f"{key}_text"] = val
        else:
            out["fields"][key] = val
    return out


def merge_followup(report: dict[str, Any], followup: dict[str, Any]) -> dict[str, Any]:
    merged = {**report, "fields": {**report.get("fields", {}), **followup.get("fields", {})}}
    if followup.get("raw_km"):
        merged["raw_km"] = followup["raw_km"]
        merged["gate_text"] = ""  # กม. ใหม่แทนของเดิมทั้งบรรทัด
        merged.pop("gate_id", None)
    if followup.get("khaeng_text"):
        merged["khaeng_answer"] = followup["khaeng_text"]
    if merged.get("asset") and (followup.get("station_text") or followup.get("ton_text")):
        merged["asset"] = {**merged["asset"], **{k: followup[k] for k in ("station_text", "ton_text") if followup.get(k)}}
        merged.pop("station_ref", None)
    return merged


def missing_fields(report: dict[str, Any], ctx: dict[str, Any] | None = None) -> list[str]:
    """หัวข้อที่ยังขาดตามชนิดข้อความ (ไม่รวมแขวงกับเครื่องกั้น)

    แจ้งความ คู่กรณี และความเสียหายไม่บังคับใน LINE คนแขวงเติมได้ตอนยืนยัน ส.101 (requirements.md)
    """
    ctx = ctx or {}
    kind = report.get("kind")
    fields = report.get("fields", {})
    if report.get("asset"):
        # อุปกรณ์ที่สถานีไม่มีสภาพการใช้งาน/คนเฝ้าแบบเครื่องกั้น ต้องมีแค่อาการหรือรายการ
        if kind in ("open_fault", "open_repair") and not (fields.get("symptom") or fields.get("item_text")):
            return ["symptom"]
        if kind == "progress" and not any(fields.get(k) for k in PROGRESS_ANY):
            return ["progress_any"]
        return []
    missing = [k for k in REQUIRED.get(kind or "", ()) if not fields.get(k)]
    for k in ("usability", "watchkeeper"):
        if fields.get(k) and fields[k] not in CHOICES[k] and k not in missing:
            missing.append(k)
    if kind == "progress" and not any(fields.get(k) for k in PROGRESS_ANY):
        missing.append("progress_any")
    if kind == "close" and close_target(report, ctx) == "fault" and not fields.get("telegram"):
        missing.append("telegram")
    return missing


def close_target(report: dict[str, Any], ctx: dict[str, Any]) -> str | int | None:
    """แจ้งใช้ได้ปิดอะไร: 'fault' (เหตุขัดข้อง), เลขข้อรอซ่อม หรือ None ถ้ายังต้องถาม"""
    if report.get("close_target") is not None:
        return report["close_target"]
    if report.get("item_ref") is not None:
        return int(report["item_ref"])
    items = ctx.get("open_repair_items") or []
    has_fault = bool(ctx.get("has_open_fault"))
    if report.get("fields", {}).get("telegram") and has_fault:
        return "fault"
    if has_fault and not items:
        return "fault"
    if not has_fault and len(items) == 1:
        return int(items[0]["ref"])
    if not has_fault and not items:
        return "fault"
    return None


def _opt(label: str, value: Any) -> dict[str, Any]:
    return {"label": label[:LABEL_MAX], "value": value}


def equipment_label(asset: dict[str, Any]) -> str:
    return " ".join(x for x in (asset.get("equipment"), asset.get("ref")) if x)


def station_close_target(report: dict[str, Any], ctx: dict[str, Any]) -> int | None:
    """แจ้งใช้ได้ของอุปกรณ์ที่สถานีปิดข้อไหน: ข้อที่ตรงกับอุปกรณ์ที่พิมพ์ หรือข้อเดียวที่ค้าง None = ต้องถาม/ไม่มีข้อค้าง"""
    if report.get("close_target") is not None:
        return int(report["close_target"])
    items = ctx.get("open_station_items") or []
    label = equipment_label(report.get("asset") or {})
    same = [it for it in items if it.get("equipment") == label]
    if len(same) == 1:
        return int(same[0]["ref"])
    if len(items) == 1:
        return int(items[0]["ref"])
    return None


def _next_station_question(report: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any] | None:
    """ลำดับของอุปกรณ์ที่สถานี: แขวง → ตอน (เมื่อสถานีเกินปุ่ม) → สถานี → ปิดข้อไหน → หัวข้อที่ขาด"""
    if not ctx.get("khaeng"):
        return {"key": "khaeng", "prompt": "ยังไม่รู้ว่าเป็นแขวงไหน พิมพ์ตอบ เช่น แขวงอยุธยา", "options": [], "free_text": True}
    if not ctx.get("station"):
        asked = (report.get("asset") or {}).get("station_text")
        head = f"ไม่พบสถานี {asked} " if asked else ""
        cands = ctx.get("station_candidates") or []
        if cands and len(cands) <= QUICK_REPLY_MAX:
            return {
                "key": "station",
                "prompt": f"{head}อุปกรณ์นี้อยู่สถานีไหน".strip(),
                "options": [_opt(c["name"], c["id"]) for c in cands],
                "free_text": False,
            }
        tons = ctx.get("ton_candidates") or []
        if tons:
            return {
                "key": "ton",
                "prompt": f"{head}อุปกรณ์นี้อยู่ตอนไหน".strip(),
                "options": [_opt(t, t) for t in tons[:QUICK_REPLY_MAX]],
                "free_text": False,
            }
        return {"key": "station", "prompt": "อุปกรณ์นี้อยู่สถานีไหน พิมพ์ตอบ เช่น สถานี อยุธยา", "options": [], "free_text": True}
    kind = report.get("kind")
    if kind in ("close", "progress") and station_close_target(report, ctx) is None and len(ctx.get("open_station_items") or []) > 1:
        opts = [_opt(f"#{it['ref']} {it.get('equipment', '')}", int(it["ref"])) for it in ctx["open_station_items"]]
        return {"key": "close_target", "prompt": "เรื่องไหนของสถานีนี้", "options": opts[:QUICK_REPLY_MAX], "free_text": False}
    for key in missing_fields(report, ctx):
        if key == "progress_any":
            return {"key": key, "prompt": "มีอะไรเปลี่ยน พิมพ์ตอบอย่างน้อยหนึ่งบรรทัด เช่น สถานะ รออะไหล่", "options": [], "free_text": True}
        return {"key": key, "prompt": "ขาดอาการ พิมพ์ตอบ เช่น อาการ สั่งกลับไม่ได้", "options": [], "free_text": True}
    return None


def next_question(report: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any] | None:
    """คำถามข้อถัดไปที่ต้องถามคนส่ง หรือ None ถ้าครบแล้ว

    ลำดับ: แขวง → เครื่องกั้น → ปิดอะไร (แจ้งใช้ได้) → หัวข้อตัวเลือก (กดปุ่ม) → หัวข้อข้อความ (พิมพ์ตอบ)
    อุปกรณ์อื่นที่สถานีไปทาง _next_station_question
    """
    if report.get("asset"):
        return _next_station_question(report, ctx)
    if not ctx.get("khaeng"):
        cands = list(ctx.get("khaeng_candidates") or [])
        if ctx.get("khaeng_conflict"):
            cands = list(ctx["khaeng_conflict"])
        if cands:
            return {
                "key": "khaeng",
                "prompt": "เครื่องกั้นนี้อยู่แขวงไหน",
                "options": [_opt(c, c) for c in cands[:QUICK_REPLY_MAX]],
                "free_text": False,
            }
        return {
            "key": "khaeng",
            "prompt": "ยังไม่รู้ว่าเป็นแขวงไหน พิมพ์ตอบ เช่น แขวงขอนแก่น",
            "options": [],
            "free_text": True,
        }
    known_gate = report.get("gate_id") or ctx.get("gate_id") or ctx.get("gate_needs_review")
    if not report.get("raw_km") and not known_gate:
        return {"key": "km", "prompt": "เครื่องกั้นที่ กม. เท่าไร พิมพ์ตอบ เช่น กม.537+279.35", "options": [], "free_text": True}
    if not known_gate:
        cands = ctx.get("gate_candidates") or []
        if cands:
            return {
                "key": "gate",
                "prompt": f"กม.{report.get('raw_km')} ตรงกับเครื่องกั้นไหน",
                "options": [_opt(f"{c.get('type', '')} {c['km']}".strip(), c["gate_id"]) for c in cands[:QUICK_REPLY_MAX]],
                "free_text": False,
            }
        why = ctx.get("gate_reason") or "ไม่พบเครื่องกั้นในระยะ 50 ม."
        return {"key": "km", "prompt": f"กม.{report.get('raw_km')}: {why} พิมพ์ กม. ใหม่", "options": [], "free_text": True}
    if report.get("kind") == "close" and close_target(report, ctx) is None:
        opts = []
        if ctx.get("has_open_fault"):
            opts.append(_opt("เหตุขัดข้อง", "fault"))
        for it in ctx.get("open_repair_items") or []:
            opts.append(_opt(f"#{it['ref']} {it.get('text', '')}", int(it["ref"])))
        return {"key": "close_target", "prompt": "แจ้งใช้ได้สำหรับเรื่องไหน", "options": opts[:QUICK_REPLY_MAX], "free_text": False}
    missing = missing_fields(report, ctx)
    for key in ("usability", "watchkeeper"):
        if key in missing:
            return {
                "key": key,
                "prompt": f"{FIELD_LABEL[key]}?",
                "options": [_opt(v, v) for v in CHOICES[key]],
                "free_text": False,
            }
    for key in missing:
        if key == "progress_any":
            return {
                "key": key,
                "prompt": "มีอะไรเปลี่ยน พิมพ์ตอบอย่างน้อยหนึ่งบรรทัด เช่น สถานะ รออะไหล่",
                "options": [],
                "free_text": True,
            }
        example = {"symptom": "อาการ คานลงแล้วไม่ขึ้น", "item_text": "รายการ ไฟวาบดวงซ้ายไม่ติด", "telegram": "โทรเลข อง.95 ลว.14 ธ.ค.69 11.20 น."}.get(key, f"{FIELD_LABEL.get(key, key)} ...")
        return {"key": key, "prompt": f"ขาด{FIELD_LABEL.get(key, key)} พิมพ์ตอบ เช่น {example}", "options": [], "free_text": True}
    return None


def apply_answer(report: dict[str, Any], key: str, value: Any) -> dict[str, Any]:
    """ใส่คำตอบจากปุ่มลงในรายงาน คืนสำเนาใหม่"""
    out = {**report, "fields": dict(report.get("fields", {}))}
    if key == "khaeng":
        out["khaeng_answer"] = value
        out.pop("gate_id", None)
    elif key == "ton":
        out["asset"] = {**(report.get("asset") or {}), "ton_text": value, "station_text": None}
    elif key == "station":
        out["station_ref"] = int(value)
    elif key == "gate":
        out["gate_id"] = int(value)
    elif key == "close_target":
        out["close_target"] = value if value == "fault" else int(value)
    elif key in CHOICES:
        out["fields"][key] = value
    else:
        raise ValueError(f"คำถาม {key} ต้องตอบด้วยการพิมพ์")
    return out


def postback_data(report_id: int, key: str, index: int) -> str:
    return f"r={report_id}&k={key}&i={index}"


def parse_postback(data: str) -> tuple[int, str, int] | None:
    q = parse_qs(data or "")
    try:
        return int(q["r"][0]), q["k"][0], int(q["i"][0])
    except (KeyError, ValueError, IndexError):
        return None


def question_message(question: dict[str, Any], report_id: int) -> dict[str, Any]:
    """ข้อความ LINE หนึ่งข้อความ คำถามพร้อมปุ่มตอบด่วน (Quick Reply) ที่ส่ง postback กลับมา"""
    text = question["prompt"]
    if question["free_text"]:
        text += "\n(พิมพ์ตอบในข้อความถัดไปภายใน 15 นาที)"
        return {"type": "text", "text": text}
    items = [
        {
            "type": "action",
            "action": {
                "type": "postback",
                "label": opt["label"],
                "data": postback_data(report_id, question["key"], idx),
                "displayText": opt["label"],
            },
        }
        for idx, opt in enumerate(question["options"][:QUICK_REPLY_MAX])
    ]
    return {"type": "text", "text": text + "\n(กดปุ่มด้านล่าง)", "quickReply": {"items": items}}


def _summary_rows(
    report: dict[str, Any], ctx: dict[str, Any], *, applied: bool = False, result: str | None = None
) -> tuple[str, list[tuple[str, str]]]:
    what = {"open_fault": "เปิดเหตุขัดข้อง", "open_repair": "ข้อรอซ่อม", "progress": "ความคืบหน้า", "close": "แจ้งใช้ได้"}.get(
        report.get("kind") or "", ""
    )
    result_text = result or f"{'บันทึกแล้ว' if applied else 'รอคนแขวงตรวจ'}: {what}".rstrip(": ")
    rows: list[tuple[str, str]] = [("ผล", result_text)]
    rows.append(("แขวง", str(ctx.get("khaeng") or "")))
    asset = report.get("asset")
    if asset:
        rows.append(("อุปกรณ์", equipment_label(asset)))
        if ctx.get("station"):
            rows.append(("สถานี", f"{ctx['station']['name']} ({ctx['station']['station_id']})"))
    elif ctx.get("gate_label"):
        rows.append(("เครื่องกั้น", ctx["gate_label"]))
    if asset:
        target = station_close_target(report, ctx) if report.get("kind") in ("close", "progress") else None
    else:
        target = close_target(report, ctx) if report.get("kind") == "close" else None
    if isinstance(target, int):
        rows.append(("ปิดข้อรอซ่อม", f"#{target}"))
    for key, val in report.get("fields", {}).items():
        rows.append((FIELD_LABEL.get(key, key), val))
    rows.append(("แก้ไข", "ยกเลิกข้อความแล้วส่งใหม่ภายใน 24 ชม."))
    return result_text, rows


def summary_message(report: dict[str, Any], ctx: dict[str, Any], *, applied: bool = False, result: str | None = None) -> dict[str, Any]:
    """การ์ดสรุป หัวข้อซ้าย ค่าขวา (ฉบับข้อความ)"""
    _, rows = _summary_rows(report, ctx, applied=applied, result=result)
    return {"type": "text", "text": "บันทึกจากข้อความนี้\n" + "\n".join(f"{k} | {v}" for k, v in rows)}


def summary_flex_message(report: dict[str, Any], ctx: dict[str, Any], *, applied: bool = False, result: str | None = None) -> dict[str, Any]:
    """การ์ด Flex สรุปผล หัวข้อซ้าย ค่าขวา สำหรับตอบกลับในกลุ่ม LINE"""
    result_text, rows = _summary_rows(report, ctx, applied=applied, result=result)
    is_saved = result_text.startswith("บันทึกแล้ว") or applied
    badge_bg = "#0F766E" if is_saved else "#B45309"
    body_rows = [r for r in rows if r[0] not in ("ผล", "แก้ไข")]
    body_contents: list[dict[str, Any]] = []
    for idx, (label, val) in enumerate(body_rows):
        if idx > 0:
            body_contents.append({"type": "separator", "margin": "sm", "color": "#E2E8F0"})
        body_contents.append(
            {
                "type": "box",
                "layout": "horizontal",
                "margin": "sm",
                "spacing": "sm",
                "contents": [
                    {
                        "type": "text",
                        "text": str(label),
                        "size": "xs",
                        "color": "#52606D",
                        "flex": 2,
                        "wrap": True,
                    },
                    {
                        "type": "text",
                        "text": str(val or "—"),
                        "size": "xs",
                        "color": "#102A43",
                        "weight": "bold",
                        "flex": 3,
                        "wrap": True,
                        "align": "end",
                    },
                ],
            }
        )
    bubble: dict[str, Any] = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#1B365D",
            "paddingAll": "14px",
            "spacing": "xs",
            "contents": [
                {"type": "text", "text": "บันทึกจากข้อความนี้", "color": "#FFFFFF", "weight": "bold", "size": "md"},
                {
                    "type": "box",
                    "layout": "baseline",
                    "backgroundColor": badge_bg,
                    "cornerRadius": "4px",
                    "paddingStart": "8px",
                    "paddingEnd": "8px",
                    "paddingTop": "3px",
                    "paddingBottom": "3px",
                    "margin": "xs",
                    "contents": [
                        {"type": "text", "text": result_text, "color": "#FFFFFF", "size": "xs", "weight": "bold", "wrap": True}
                    ],
                },
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "14px",
            "spacing": "xs",
            "contents": body_contents,
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "10px",
            "backgroundColor": "#F8FAFC",
            "contents": [
                {
                    "type": "text",
                    "text": "แก้ไข: ยกเลิกข้อความแล้วส่งใหม่ภายใน 24 ชม.",
                    "size": "xxs",
                    "color": "#64748B",
                    "wrap": True,
                }
            ],
        },
    }
    return {
        "type": "flex",
        "altText": f"บันทึกจากข้อความนี้: {result_text}"[:400],
        "contents": bubble,
    }


def add_view_button(message: dict[str, Any], url: str) -> dict[str, Any]:
    """เติมปุ่ม "ดูในเว็บ" ที่ท้ายการ์ด Flex สรุปผล (ข้อความแบบอื่นคืนตามเดิม)"""
    bubble = message.get("contents") if message.get("type") == "flex" else None
    if not isinstance(bubble, dict) or not isinstance(bubble.get("footer"), dict):
        return message
    button = {
        "type": "button",
        "style": "primary",
        "height": "sm",
        "color": "#1B365D",
        "action": {"type": "uri", "label": "ดูในเว็บ", "uri": url},
    }
    footer = {**bubble["footer"], "spacing": "sm", "contents": [button, *bubble["footer"].get("contents", [])]}
    return {**message, "contents": {**bubble, "footer": footer}}

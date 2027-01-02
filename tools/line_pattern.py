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
        ("โทรเลขที่", "telegram"),
        ("โทรเลขแจ้ง", "telegram_report"),
        ("โทรเลขแจ้งขัดข้อง", "telegram_report"),
        ("โทรเลขยกเลิก", "telegram_cancel"),
        ("โทรเลขยกเลิกขัดข้อง", "telegram_cancel"),
        ("โทรเลขแจ้งยกเลิก", "telegram_cancel"),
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
    "telegram_report": "โทรเลขแจ้ง",
    "telegram_cancel": "โทรเลขยกเลิก",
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
_EQUIPMENT_WORDS = "|".join(alias for alias, _ in EQUIPMENT_ALIASES)
# เลขอุปกรณ์ เช่น 21, 21ก, S5 ตามด้วยตัวย่อสถานีได้ เช่น 101อย. -> ("101", "อย.") จำนวนนับ เช่น "2 ดวง" ไม่ใช่เลขอุปกรณ์
EQUIPMENT_REF_RE = re.compile(
    r"^\s*(?:หมายเลข|เลขที่|เบอร์|ที่)?\s*(?![0-9]+\s*(?:ดวง|จุด|แห่ง|ชุด|ต้น|อัน|ครั้ง|วัน|ฝั่ง|ด้าน|เส้น|ตัว(?!ล็อ)))"
    r"([A-Za-z]{0,3}[0-9][0-9A-Za-z/]*(?:[ก-ฮ](?![ก-๙.]))?)\s*([ก-ฮ]{1,3}\.)?"
)
_MORE_EQUIPMENT_RE = re.compile(
    rf"^(?:และ|กับ|ถึง|[,/+-])\s*(?:หมายเลข|เลขที่|เบอร์|ที่)?\s*(?:[A-Za-z]{{0,3}}[0-9]|{_EQUIPMENT_WORDS})"
)
# สัญญาณของเครื่องกั้นเอง (ไฟวาบ เสียงเตือน ระฆัง) ไม่ใช่เสาสัญญาณของสถานี ซึ่งบอกสีเขียว เหลือง แดง
_GATE_SIGNAL_RE = re.compile(
    r"^(?:เสา|ไฟ)?สัญญาณ\s*(?:ไฟ(?!เขียว|เหลือง|แดง)|แสง|เสียง|เตือน|วาบ|กระพริบ|กะพริบ|ระฆัง|กระดิ่ง|เครื่องกั้น|กั้นถนน|จราจร|คาน)"
)
# จุดแบ่งท่อนของข้อความบรรทัดเดียว "ระหว่างสถานี ก - ข" ไม่ใช่การบอกสถานีของอุปกรณ์
_HEAD_PIECE_RE = re.compile(
    rf"(?<!\S)(?<!ระหว่าง )(?={_EQUIPMENT_WORDS}|สถานี|ตอน|อาการ|รายการ|สาเหตุ|โทรเลข|สถานะ|หมายเหตุ|การซ่อม|อะไหล่)"
)
_ITEM_REF_RE = re.compile(r"#\s*(\d+)|(?<!\S)ข้อ(?:รอซ่อม)?(?:ที่)?\s*#?\s*(\d+)(?!\S)")
UNSURE_SIGNAL = "ไม่แน่ใจว่าเป็นสัญญาณของเครื่องกั้นหรือของสถานี"
UNSURE_MANY = "ข้อความเดียวพูดถึงหลายอุปกรณ์"

QUICK_REPLY_MAX = 13
LABEL_MAX = 20


def _first_line(text: str) -> str:
    for ln in (text or "").splitlines():
        if ln.strip():
            return ln.strip()
    return ""


_TONE = "[่้๊๋]?"
# คำขึ้นต้นที่สะกดเพี้ยน (วรรณยุกต์ตก เว้นวรรค ใ/ไ สลับ สระอิอีอึอืสลับ) เรียงให้คำที่เจาะจงกว่ามาก่อน
_PREFIX_RES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(p), prefix)
    for p, prefix in (
        (rf"แจ{_TONE}ง\s*ซ{_TONE}อม\s*(?:แล้ว\s*)?(?:เสร็จ(?:แล้ว|เรียบร้อย)?|เรียบร้อย(?:แล้ว)?)", "แจ้งใช้ได้"),
        (rf"แจ{_TONE}ง\s*ซ{_TONE}อม(?!บำรุง|แซม)", "แจ้งซ่อม"),
        (rf"แจ{_TONE}ง\s*เส[ิีึื]ย(?!ใจ|ง|หาย|ชีวิต|เวลา|สละ|ดาย)", "แจ้งเสีย"),
        (rf"แจ{_TONE}ง\s*[ใไ]ช{_TONE}\s*(?:งาน|การ)?\s*[ใไ]ด{_TONE}", "แจ้งใช้ได้"),
        (rf"แจ{_TONE}ง\s*ค[ึื]น\s*ด[ิี]", "แจ้งคืนดี"),
        (rf"ความ\s*ค[ิีึื]บ\s*หน{_TONE}า", "ความคืบหน้า"),
    )
)
_LEAD_IN_RE = re.compile(r"(?:ขออนุญาต|ขอ|รบกวน|สวัสดี|เรียน(?:ทุกท่าน)?|ครับ|ค่ะ|คะ|นะ|[^0-9A-Za-zก-๙])*")
_POLITE_RE = re.compile(
    r"^(?:ขอบคุณ|ขอบพระคุณ|จึงเรียน|เรียน|เพื่อ(?:โปรด)?ทราบ|สวัสดี|ผู้แจ้ง|ผู้รายงาน|ลงชื่อ|(?:นะ)?(?:ครับ|ค่ะ|คะ)$)|^[^0-9A-Za-zก-๙]*$"
)


def _prefix_at(line: str) -> tuple[str, int] | None:
    """คำขึ้นต้นมาตรฐานและตำแหน่งที่จบ ยอมให้มีขีด คำทักทาย หรือคำว่า "ขอ" นำหน้า"""
    start = _LEAD_IN_RE.match(line).end()
    for pattern, prefix in _PREFIX_RES:
        m = pattern.match(line, start)
        if m:
            return prefix, m.end()
    return None


def _lines(text: str) -> list[str]:
    return [s for s in (plr.to_arabic(ln) for ln in (text or "").splitlines()) if s]


def _prefix_line(lines: list[str]) -> int | None:
    """บรรทัดแรกที่เป็นคำขึ้นต้น บรรทัดก่อนหน้าต้องเป็นแค่คำทักทายหรือชื่อแขวง ไม่ใช่เนื้อเรื่อง"""
    for i, ln in enumerate(lines[:4]):
        if _prefix_at(ln):
            return i
        if not (_POLITE_RE.search(ln) or re.fullmatch(r"(?:แขวง|สสญ)\S*(?:\s+\S+)?", ln)):
            return None
    return None


def detect_prefix(text: str) -> str | None:
    lines = _lines(text)
    i = _prefix_line(lines)
    return None if i is None else _prefix_at(lines[i])[0]


def is_pattern_message(text: str) -> bool:
    return detect_prefix(text) is not None


def split_messages(text: str) -> list[str]:
    """ข้อความเดียวที่มีหลายเรื่อง แยกที่คำขึ้นต้นถัดไปซึ่งบอก กม. หรืออุปกรณ์ของตัวเอง (ไม่อย่างนั้นยังเป็นเรื่องเดิม)"""
    lines = _lines(text)
    first = _prefix_line(lines)
    if first is None:
        return [text]
    starts = [0]
    for i in range(first + 1, len(lines)):
        found = _prefix_at(lines[i])
        if found and (_read_km(lines[i][found[1]:]) or read_equipment(lines[i][found[1]:])):
            starts.append(i)
    if len(starts) == 1:
        return [text]
    return ["\n".join(lines[a:b]) for a, b in zip(starts, [*starts[1:], len(lines)])]


def normalize_choice(key: str, raw: str) -> str | None:
    val = re.sub(r"\s+", "", plr.to_arabic(raw or ""))
    said = {"usability": plr.extract_usability, "watchkeeper": plr.extract_watchkeeper}.get(key, lambda _t: "")(val)
    if said:
        return said
    if key == "usability" and re.search(r"(?:ไม่|ผิด)ปกติ", val):
        return None  # บอกแค่ว่าไม่ปกติ ยังไม่รู้ว่าใช้ได้บางส่วนหรือใช้ไม่ได้ ให้ถามกลับ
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


def _labelled_field(line: str) -> tuple[str, str] | None:
    """อ่านหนึ่งบรรทัดที่ขึ้นต้นด้วยชื่อหัวข้อ เป็น (คีย์, ค่า)"""
    s = plr.to_arabic(line)
    for alias, key in FIELD_ALIASES:
        if s.startswith(alias):
            rest = s[len(alias):]
            if key == "km":
                km = _read_km(s)
                return ("km", km) if km else None
            joined = key in ("khaeng", "station") or key in CHOICES and normalize_choice(key, rest)
            joined = joined or key.startswith("telegram") and plr.is_telegram_number(rest)
            if rest and not (rest[0] in " :：\t" or joined):
                continue
            value = rest.lstrip(" :：\t").strip()
            if not value:
                return None
            if key in CHOICES:
                return key, (normalize_choice(key, value) or value)
            return key, value
    return None


_CHOICE_WORDS_RE = re.compile(
    r"ใช้|งดใช้|งาน|การ|ได้|ไม่|สามารถ|บางส่วน|ปกติ|จัด|ยัง|ต้อง|แล้ว|คน|พนักงาน|เจ้าหน้าที่|เฝ้า|เข็นแผง|กั้นถนน|เครื่องกั้น|ถนน"
    r"|ตอนนี้|ขณะนี้|ครับ|ค่ะ|คะ|นะ|[^0-9A-Za-zก-๙]"
)


def _guessed_fields(line: str) -> dict[str, str]:
    """บรรทัดที่ไม่มีหัวข้อ อ่านเป็นตัวเลือกเมื่อทั้งบรรทัดมีแต่คำของตัวเลือกเท่านั้น"""
    s = plr.to_arabic(line)
    if _CHOICE_WORDS_RE.sub("", s):
        return {}
    return {k: v for k in ("usability", "watchkeeper") if (v := normalize_choice(k, s))}


def _parse_field_line(line: str) -> tuple[str, str] | None:
    """อ่านหนึ่งบรรทัดเป็น (คีย์, ค่า) ถ้าขึ้นต้นด้วยชื่อหัวข้อ หรือเดาจากค่าตัวเลือก"""
    return _labelled_field(line) or next(iter(_guessed_fields(line).items()), None)


_MANY_KM = "ข้อความเดียวมีหลาย กม. ระบบใช้ กม. แรก"


def _head_pieces(rest_head: str) -> list[str]:
    """แบ่งบรรทัดแรกเป็นท่อนตามอุปกรณ์และชื่อหัวข้อ หลังตัดแขวงกับ กม. ออก"""
    s = re.sub(r"(?:แขวง|สสญ\.?)\s*\S+", " ", plr.to_arabic(rest_head))
    s = re.sub(r"กม\.?\s*[0-9][0-9+.]*", " ", s)
    s = re.sub(r"ระหว่าง\s+", "ระหว่าง", s)
    return [pc.strip() for pc in _HEAD_PIECE_RE.split(s) if pc.strip()]


def parse_report(text: str, known_khaengs: list[str] | None = None) -> dict[str, Any]:
    """อ่านข้อความแพทเทิร์นใหม่ คืน dict ของคำขึ้นต้น แขวง กม. #เลขข้อ และหัวข้อ"""
    lines = _lines(text)
    at = _prefix_line(lines)
    prefix, cut = (_prefix_at(lines[at]) or (None, 0)) if at is not None else (None, 0)
    before, lines = " ".join(lines[:at or 0]), lines[at or 0:]
    rest_head = lines[0][cut:] if lines else ""
    kind = PREFIX_KIND.get(prefix or "")
    unsure: list[str] = []  # เรื่องที่ระบบตัดสินเองไม่ได้ ต้องให้คนดู
    item_ref: int | None = None
    if kind in ("close", "progress"):
        refs: list[str] = []
        body: list[str] = []
        for i, ln in enumerate([rest_head, *lines[1:]]):
            # "ข้อ 2" กลางประโยคอาจหมายถึงอย่างอื่น นับเฉพาะบรรทัดแรกหรือทั้งบรรทัด ส่วน #2 นับทุกที่
            found = [m for m in _ITEM_REF_RE.finditer(ln) if m.group(1) or i == 0 or m.group(0).strip() == ln.strip()]
            refs += [m.group(1) or m.group(2) for m in found]
            for m in reversed(found):
                ln = f"{ln[:m.start()]} {ln[m.end():]}"
            if ln.strip() or i == 0:
                body.append(ln if i == 0 else ln.strip())
        rest_head, lines = body[0], [lines[0], *body[1:]] if lines else lines
        if refs:
            item_ref = int(refs[0])
        if len(set(map(int, refs))) > 1:
            unsure.append("พิมพ์เลขข้อรอซ่อมมาหลายข้อ")
    khaeng_text, _found = plr.detect_khaeng_in_text(rest_head, known_khaengs)
    if not khaeng_text and before:
        khaeng_text, _found = plr.detect_khaeng_in_text(before, known_khaengs)
    raw_km = _read_km(rest_head)
    fields: dict[str, str] = {}
    guessed: dict[str, str] = {}
    unparsed: list[str] = []
    doubts: list[str] = []
    if len(drl.split_by_gate(rest_head)) > 1 or len(drl.read_kms(rest_head)) > 1:
        doubts.append(_MANY_KM)
    asset: dict[str, Any] = {}

    pieces = _head_pieces(rest_head)
    said = [*pieces, *lines[1:]]
    has_km = bool(raw_km) or any((_labelled_field(ln) or ("",))[0] == "km" for ln in lines[1:])
    has_station = any((_labelled_field(ln) or ("",))[0] == "station" for ln in said)
    named_in_head = any(re.match(_EQUIPMENT_WORDS, pc) for pc in pieces)

    def is_gate_signal(text: str) -> bool:
        """บรรทัดที่พูดถึงสัญญาณ เป็นของเครื่องกั้นหรือไม่ ถ้าหลักฐานก้ำกึ่งจดไว้ให้คนดู"""
        got = read_equipment(text)
        if got is None or got[0]["equipment"] != "สัญญาณ":
            return False
        if _GATE_SIGNAL_RE.match(plr.to_arabic(text).strip()):
            if has_station:
                unsure.append(UNSURE_SIGNAL)
            return True
        if not has_km:
            return False
        signs = sum((named_in_head, bool(got[0]["ref"]), has_station or bool(got[0]["station_text"]),
                     bool(re.match(r"(?:ไฟ)?\s*(?:เขียว|เหลือง)", got[1]))))
        if signs == 1:
            unsure.append(UNSURE_SIGNAL)
        return signs < 2

    def add_symptom(text: str) -> None:
        if text and not fields.get("symptom"):
            fields["symptom"] = text

    def take_equipment(text: str) -> bool:
        got_eq = read_equipment(text)
        if got_eq is None or is_gate_signal(text):
            return False
        eq, remain = got_eq
        if _MORE_EQUIPMENT_RE.match(remain):
            unsure.append(UNSURE_MANY)
        if asset.get("equipment"):
            if eq["equipment"] != asset["equipment"] or eq["ref"] and asset.get("ref") and eq["ref"] != asset["ref"]:
                unsure.append(UNSURE_MANY)
                return False
        asset.update({k: v for k, v in eq.items() if v or k not in asset})
        add_symptom(remain)
        return True

    m_ton = re.search(r"ตอน\s*([ก-๙.]+)", rest_head)
    if m_ton:
        asset["ton_text"] = m_ton.group(1)
    gate_lines = [pc for pc in pieces if not take_equipment(pc) and is_gate_signal(pc)]
    if asset.get("equipment") or item_ref is not None and not has_km:
        for pc in pieces:
            key, val = _labelled_field(pc) or ("", "")
            if key == "station":
                asset["station_text"] = val
            elif key in FIELD_LABEL:
                fields[key] = f"{fields[key]} · {val}" if fields.get(key) else val
    for ln in lines[1:]:
        if take_equipment(ln):
            continue
        if is_gate_signal(ln):
            gate_lines.append(ln)
            continue
        got = _labelled_field(ln)
        if got is None:
            guess = _guessed_fields(ln)
            if not guess and kind == "open_fault" and plr.extract_symptom(ln) and not _read_km(ln):
                guess = {"symptom": ln}
            if not guess and re.search(r"โทรเลข|^(?:ตาม\s*)?ท\.", ln) and plr.read_telegrams(ln).report:
                guess = {"telegram": ln}
            if guess:
                for key, val in guess.items():
                    guessed.setdefault(key, val)
            elif not _POLITE_RE.search(ln):
                unparsed.append(ln)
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
            if raw_km is None:
                raw_km, rest_head = val, f"{rest_head} {ln}"
            elif val != raw_km:
                doubts.append(_MANY_KM)
            continue
        if key in fields and fields[key] != val:
            if key in CHOICES:
                doubts.append(f"{FIELD_LABEL[key]} พิมพ์มาสองค่า ({fields[key]} / {val})")
            else:
                fields[key] += f" · {val}"
            continue
        fields[key] = val
    if gate_lines:
        about = {"open_fault": "symptom", "progress": "note"}.get(kind or "", "item_text")
        if fields.get(about):
            unparsed += gate_lines
        else:
            fields[about] = " · ".join(gate_lines)
    for key, val in guessed.items():
        fields.setdefault(key, val)  # ค่าที่มีหัวข้อกำกับมาก่อนค่าที่เดาจากบรรทัดอื่นเสมอ
    named = "telegram_cancel" if kind == "close" else "telegram_report"
    if fields.get(named) and not fields.get("telegram"):
        fields["telegram"] = fields.pop(named)
    if unparsed:
        doubts.append(f"มีบรรทัดที่ระบบอ่านไม่ออก: {' / '.join(unparsed)}")
    if kind == "open_repair" and _MANY_KM in doubts:
        unsure.append("ข้อความเดียวมีหลาย กม.")
    if kind == "open_repair" and re.match(r"\s*(?:ยัง)?ไม่\s*(?:แล้ว)?\s*เสร็จ", rest_head):
        unsure.append("พิมพ์มาว่ายังซ่อมไม่เสร็จ ไม่แน่ใจว่าเป็นเรื่องใหม่หรือความคืบหน้าของเรื่องเดิม")
    by_number = item_ref is not None and not raw_km and asset.get("station_text")  # แจ้งใช้ได้ #2 สถานี บ้านม้า
    return {
        "prefix": prefix,
        "kind": kind,
        "khaeng_text": khaeng_text,
        "raw_km": raw_km,
        "gate_text": rest_head.strip(),
        "item_ref": item_ref,
        "fields": fields,
        "unparsed": unparsed,
        "doubts": list(dict.fromkeys(doubts)),
        "unsure": list(dict.fromkeys(unsure)),
        "says_repaired": bool(lines and cut and "ซ" in lines[0][:cut] and kind == "close"),
        "asset": (
            {"equipment": asset.get("equipment"), "ref": asset.get("ref"),
             "station_text": asset.get("station_text"), "ton_text": asset.get("ton_text")}
            if asset.get("equipment") or by_number else None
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
    if kind == "close" and close_target(report, ctx) == "fault" and not fields.get("telegram") and ctx.get("has_open_fault", True):
        missing.append("telegram")
    return missing


def clear_without_asking(report: dict[str, Any], ctx: dict[str, Any]) -> bool:
    """กรอกไม่ครบแต่รู้เครื่องและชัดว่าเสียหรือใช้ได้แล้ว บันทึกได้เลยโดยช่องที่ขาดเป็นยังไม่ระบุ (issue #61)"""
    if report.get("asset") or not ctx.get("gate_id"):
        return False
    missing, fields = missing_fields(report, ctx), report.get("fields", {})
    if report.get("kind") == "open_fault":
        return not any(fields.get(k) for k in missing)  # มีค่าแต่ไม่รู้จัก ให้คนดู
    return report.get("kind") == "close" and close_target(report, ctx) == "fault" and missing in ([], ["telegram"])


def text_key(text: str | None) -> str:
    """ข้อความสำหรับเทียบว่าเป็นเรื่องเดียวกัน ไม่นับช่องว่าง เครื่องหมาย และคำลงท้าย"""
    s = re.sub(r"[^0-9A-Za-zก-๙]", "", plr.to_arabic(text or "")).lower()
    return re.sub(r"(?:นะ)?(?:ครับผม|ครับ|ค่ะ|คะ)$", "", s)


def maybe_same_text(a: str | None, b: str | None) -> bool:
    """สองข้อความอาจเป็นเรื่องเดียวกัน: ข้อความสั้นเป็นส่วนหนึ่งของข้อความยาว หรือต่างกันแค่คำที่ตกไป"""
    short, long = sorted((text_key(a), text_key(b)), key=len)
    if not short or short in long:
        return True
    rest = iter(long)
    return len(short) * 2 >= len(long) and all(ch in rest for ch in short)


def split_label(label: str | None) -> tuple[str, str]:
    """ "ประแจ 21" -> ("ประแจ", "21") อุปกรณ์นอกรายชื่อคืนทั้งคำโดยไม่มีเลข"""
    text = " ".join(str(label or "").split())
    for canon in {c for _, c in EQUIPMENT_ALIASES}:
        if text == canon or text.startswith(canon + " "):
            return canon, text[len(canon):].strip().lower()
    return text, ""


def _items_text(items: list[dict[str, Any]]) -> str:
    return ", ".join(f"#{it['ref']} {it.get('equipment') or it.get('text') or ''}".strip() for it in items)


def find_item(report: dict[str, Any], ctx: dict[str, Any]) -> tuple[int | None, list[dict[str, Any]], str]:
    """ข้อรอซ่อมที่ข้อความพูดถึง คืน (เลขข้อ, ข้อที่ให้คนส่งเลือกได้, เหตุผลที่ตัดสินเองไม่ได้)"""
    asset = report.get("asset")
    items = (ctx.get("open_station_items") if asset else ctx.get("open_repair_items")) or []
    chosen = report.get("close_target") if isinstance(report.get("close_target"), int) else report.get("item_ref")
    label = equipment_label(asset or {})
    kind, ref = split_label(label)
    if chosen is not None:
        item = next((it for it in items if int(it["ref"]) == int(chosen)), None)
        if item is None:
            return None, [], f"ไม่พบข้อรอซ่อม #{chosen} ที่ค้างอยู่ของจุดนี้"
        its_kind, its_ref = split_label(item.get("equipment"))
        if label and (kind != its_kind or ref and its_ref and ref != its_ref):
            return None, [], f"#{chosen} เป็น {item.get('equipment')} แต่พิมพ์มาเป็น {label}"
        return int(chosen), [], ""
    if not items:
        typed = report.get("fields", {}).get("item_text")
        about = f"ของ {label}" if label else f' "{typed}" ' if typed else ""
        return None, [], f"ไม่มีข้อรอซ่อมค้าง{about}ที่จุดนี้"
    if asset:
        same_kind = [it for it in items if split_label(it.get("equipment"))[0] == kind]
        exact = [it for it in same_kind if split_label(it.get("equipment"))[1] == ref]
        if len(exact) == 1 and (ref or len(same_kind) == 1):
            return int(exact[0]["ref"]), [], ""
        maybe = exact if ref and exact else [
            it for it in same_kind if not ref or not split_label(it.get("equipment"))[1]
        ]
        if maybe:
            return None, maybe, f"{label} อาจเป็นข้อใดข้อหนึ่ง: {_items_text(maybe)}"
        return None, [], f"ไม่พบข้อรอซ่อมของ {label} ที่ค้างอยู่ (ที่ค้างคือ {_items_text(items)})"
    fields = report.get("fields", {})
    about = fields.get("item_text") or (None if ctx.get("has_open_fault") else fields.get("symptom"))
    if about:
        exact = [it for it in items if text_key(it.get("text")) == text_key(about)]
        if len(exact) == 1:
            return int(exact[0]["ref"]), [], ""
        maybe = exact or [it for it in items if maybe_same_text(it.get("text"), about)]
        if maybe:
            return None, maybe, f'"{about}" อาจเป็นข้อใดข้อหนึ่ง: {_items_text(maybe)}'
        return None, [], f'ไม่พบข้อรอซ่อม "{about}" ที่ค้างอยู่ (ที่ค้างคือ {_items_text(items)})'
    if len(items) == 1 and not ctx.get("has_open_fault"):
        return int(items[0]["ref"]), [], ""
    return None, items, f"เครื่องนี้มีหลายเรื่องค้างอยู่ ไม่รู้ว่าเรื่องไหน: {open_matters_text(ctx)}"


def _names_the_fault(text: str | None, ctx: dict[str, Any]) -> bool:
    """ข้อความที่พิมพ์คืออาการของเหตุขัดข้องที่เปิดอยู่ และไม่ใกล้เคียงข้อรอซ่อมข้อไหน"""
    symptom = (ctx.get("open_fault") or {}).get("symptom")
    if not text_key(text) or not symptom or symptom in ("ยังไม่ระบุ", "อื่นๆ"):
        return False
    items = ctx.get("open_repair_items") or []
    if any(maybe_same_text(it.get("text"), text) for it in items):
        return False
    # ฐานเก็บอาการเป็นคำมาตรฐาน เทียบผ่านคำมาตรฐานได้เฉพาะเมื่อเหตุเป็นเรื่องเดียวที่ค้าง
    return text_key(text) == text_key(symptom) or not items and plr._normalize_symptom(text) == symptom


def open_matters_text(ctx: dict[str, Any]) -> str:
    """ทุกเรื่องที่ค้างของเครื่องกั้นนี้ ทั้งเหตุขัดข้องและข้อรอซ่อม"""
    fault = ctx.get("open_fault") or {}
    parts = [f"เหตุขัดข้อง ({fault.get('symptom') or 'ยังไม่ระบุ'})"] if ctx.get("has_open_fault") else []
    return ", ".join([*parts, *filter(None, [_items_text(ctx.get("open_repair_items") or [])])])


def close_target(report: dict[str, Any], ctx: dict[str, Any]) -> str | int | None:
    """แจ้งใช้ได้ของเครื่องกั้นปิดอะไร: 'fault' (เหตุขัดข้อง), เลขข้อรอซ่อม หรือ None ถ้ายังต้องถามหรือให้คนตรวจ"""
    if report.get("close_target") == "fault":
        return "fault"
    typed = report.get("item_ref") is not None or report.get("close_target") is not None
    fields = report.get("fields", {})
    if not typed and ctx.get("has_open_fault") and _names_the_fault(fields.get("item_text") or fields.get("symptom"), ctx):
        return "fault"
    if not typed and not report.get("fields", {}).get("item_text"):
        has_fault = bool(ctx.get("has_open_fault"))
        if has_fault and (report.get("fields", {}).get("telegram") or not ctx.get("open_repair_items")):
            return "fault"
        if not has_fault and not ctx.get("open_repair_items"):
            # ไม่มีอะไรค้าง: แจ้งใช้ได้เก็บเป็นประวัติเครื่อง (issue #61) ส่วนแจ้งซ่อมเสร็จต้องมีข้อรอซ่อมให้ปิด
            return None if report.get("says_repaired") and ctx.get("has_open_fault") is False else "fault"
    return find_item(report, ctx)[0]


def _opt(label: str, value: Any) -> dict[str, Any]:
    return {"label": label[:LABEL_MAX], "value": value}


def equipment_label(asset: dict[str, Any]) -> str:
    return " ".join(x for x in (asset.get("equipment"), asset.get("ref")) if x)


def _next_station_question(report: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any] | None:
    """ลำดับของอุปกรณ์ที่สถานี: แขวง → ตอน (เมื่อสถานีเกินปุ่ม) → สถานี → ปิดข้อไหน → หัวข้อที่ขาด"""
    if not ctx.get("khaeng"):
        return {"key": "khaeng", "prompt": "ยังไม่รู้ว่าเป็นแขวงไหน พิมพ์ตอบ เช่น แขวงอยุธยา", "options": [], "free_text": True}
    if report.get("unsure"):
        return None  # ถามต่อไม่ช่วย ให้คนแขวงดูข้อความ
    if not ctx.get("station"):
        if ctx.get("has_stations") is False:
            return None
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
    if kind in ("close", "progress"):
        target, maybe, _why = find_item(report, ctx)
        if maybe:
            opts = [_opt(f"#{it['ref']} {it.get('equipment', '')}", int(it["ref"])) for it in maybe]
            return {"key": "close_target", "prompt": "เรื่องไหนของสถานีนี้", "options": opts[:QUICK_REPLY_MAX], "free_text": False}
        if target is None:
            return None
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
    if report.get("unsure"):
        return None  # ถามต่อไม่ช่วย ให้คนแขวงดูข้อความ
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
        maybe = find_item(report, ctx)[1]
        if not maybe and ctx.get("has_open_fault") and report.get("item_ref") is None:
            maybe = ctx.get("open_repair_items") or []
        elif not maybe:
            return None  # ไม่มีข้อที่ตรงให้เลือก ให้คนแขวงตรวจ
        opts = []
        if ctx.get("has_open_fault"):
            opts.append(_opt("เหตุขัดข้อง", "fault"))
        for it in maybe:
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
        elif asset.get("station_text"):
            rows.append(("สถานี", f"{asset['station_text']} (ยังจับคู่ไม่ได้)"))
    elif ctx.get("gate_label"):
        rows.append(("เครื่องกั้น", ctx["gate_label"]))
    kind, target = report.get("kind"), None
    if kind == "progress" and (asset or report.get("item_ref") is not None):
        target = find_item(report, ctx)[0]
    elif kind == "close":
        target = find_item(report, ctx)[0] if asset else close_target(report, ctx)
    if isinstance(target, int):
        closed = kind == "close" and result_text.startswith("บันทึกแล้ว")
        rows.append(("ปิดข้อรอซ่อม" if closed else "ข้อรอซ่อม", f"#{target}"))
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

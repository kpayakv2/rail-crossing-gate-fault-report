#!/usr/bin/env python3
"""แตกข้อความรายงานประจำวันเป็นรายการ โดยไม่ทิ้งบรรทัดใดไปเงียบ ๆ

โมดูลนี้ดูข้อความอย่างเดียว ไม่รู้จักทะเบียนหรือฐานข้อมูล ทุกบรรทัดจะลงเอยเป็นอย่างใดอย่างหนึ่ง:
รายการ (Entry) ส่วนต่อของรายการก่อนหน้า หรือหัวข้อ/บรรทัดสรุปที่ไม่ต้องทำอะไร
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ชนิดรายการ
FAULT = "fault"            # เครื่องกั้นชำรุด (หรือแก้ไขแล้วในวันนั้น)
NOT_IN_USE = "not_in_use"  # "ไม่ได้ใช้งาน" → ข้อเสนอปรับทะเบียน
INACTIVE = "inactive"      # ยกเลิก ปิดระบบ หรือกำลังก่อสร้าง
NORMAL = "normal"
STATION = "station"        # อาณัติสัญญาณที่สถานี
UNREAD = "unread"

# บริบทจากหัวข้อเท่านั้น: รายการข้างใต้แก้ไขเสร็จแล้ว / หัวข้อรวมทั้งเครื่องชำรุดและเครื่องที่ยกเลิก
_FIXED = "fixed"
_MIXED = "mixed"


@dataclass
class Entry:
    kind: str
    text: str
    kms: list[str] = field(default_factory=list)
    scope: str = ""
    reason: str = ""
    numbered: bool = False


# "กม." เว้นได้เมื่อมีเครื่องหมาย + ส่วนแบบ กม./เสา ต้องมีคำนำหน้า ไม่อย่างนั้นจะปนกับวันที่และเลขโทรเลข
_KM_RE = re.compile(
    r"(?:กม[.\s]*)?(?P<plus>(?:สทบ[.\s]*)?(?<![\d+/])\d+\s*\+\s*\d+(?:\.\d+)?)"
    r"|กม[.\s]*(?P<pole>(?:สทบ[.\s]*)?\d+/\d+(?:\s*-\s*\d+(?:/\d+)?)?(?![\d/]))"
    r"|(?P<stb>(?:สทบ|เสา(?:โทรเลข)?(?:\s*ที่)?)[.\s]*\d+/\d+(?:\s*-\s*\d+(?:/\d+)?)?(?![\d/]))"
)
_BARE_POLE_RE = re.compile(r"^\d+/\d+(?:-\d+(?:/\d+)?)?(?![\d/])")
_NUMBER_RE = re.compile(
    r"^(?:\(?\d{1,2}(?:\.\d{1,2})*\s*[).]|\d{1,2}(?:\.\d{1,2})+)(?![\d+/])(?!\s*(?:น\.|kva|kw|a\b|v\b|โวลต์|แอมป์|เมตร|ม\.))\s*",
    re.IGNORECASE,
)
_BULLET_RE = re.compile(r"^[-–—•*▪]+\s*")
_CONNECTOR_RE = re.compile(r"^(?:[\s,.;:/&()]|และ|กับ|หรือ|-)*$")
_REFERENCE_RE = re.compile(r"(?:จาก|ยืม|ย้ายไป|ถึง|ใกล้|แทน|เหมือน|เช่นเดียวกับ)\s*$")

_TYPE_RE = re.compile(r"^(?:ชนิด\s*)?[กข]\s*\.\s*\d")
_SCOPE_RE = re.compile(r"(?P<out>นอกทางโครงการทางคู่)|(?P<in>ในเขตโครงการทางคู่)")
_COUNT_RE = re.compile(r"(?:\d+|-|–|ไม่มี)\s*(?:แห่ง|เครื่อง|รายการ|จุด|สถานี)")
_TITLE_RE = re.compile(
    r"ประจำ\s*วัน|^(?:แจ้ง|รายงาน)\s*(?:สถานะ|เครื่องกั้น|แขวง|สสญ)|^(?:แขวง|สสญ)"
)
# วันที่หรือเวลาลอย ๆ: ถ้าอยู่ใต้รายการถือเป็นส่วนต่อของรายการนั้น
_WHEN_RE = re.compile(r"^(?:วันที่\s*)?\d{1,2}\s*[ก-ฮ][ก-๙]*\.?(?:[ก-ฮ]\.)?\s*\d{2,4}$|^(?:เวลา\s*)?\d{1,2}[.:]\d{2}\s*น\.?$")
_CLOSING_RE = re.compile(r"^(?:เรื่อง|เรียน|จึงเรียน|ขอบคุณ|ขอบพระคุณ|ผู้รายงาน|ลงชื่อ|สวัสดี|(?:นะ)?(?:ครับ|ค่ะ)$)")

_NO_FAULT_RE = re.compile(
    r"ไม่(?:มี|พบ)\S*\s*(?:เสีย|ชำรุด|ขัดข้อง|เหตุ)\S*|ไม่(?:มี|พบ)\S*(?:เสีย|ชำรุด|ขัดข้อง|เหตุ)\S*"
    r"|(?:เสีย|ชำรุด|ขัดข้อง)\s*[=:]*\s*(?:0(?!\d)|ไม่มี|[-–](?=\s*(?:แห่ง|เครื่อง|ปกติ|[,/)]|$)))"
)
_ZERO_INACTIVE_RE = re.compile(
    r"(?:ยกเลิก|ไม่ได้ใช้งาน|ปิดระบบ|ก่อสร้าง|แก้ไขแล้ว(?:เสร็จ)?)\s*[=:]*\s*(?:0(?!\d)|ไม่มี|[-–](?=\s*(?:แห่ง|เครื่อง|[,/)]|$)))"
)
_COUNT_HEAD_RE = re.compile(
    r"^(?:เสีย|ชำรุด|ขัดข้อง|ปกติ|ยกเลิก|ไม่ได้ใช้งาน|แก้ไข|รวม|ทั้งหมด|คงเหลือ|อยู่ระหว่าง|กำลังก่อสร้าง|ใช้งาน|ปิดระบบ|เครื่องกั้น)"
)
_GATE_HEAD_RE = re.compile(r"^(?:รายการ)?เครื่องกั้น(?:ถนน)?\s*(?:ที่)?(?:ยัง)?\s*(?:ชำรุด|เสีย|ขัดข้อง|ยกเลิก|ไม่ได้ใช้งาน|แก้ไข)")
_SYMPTOM_RE = re.compile(
    r"คาน\S*(?:ไม่|ช้า|หัก|ค้าง|ชำรุด|ขัดข้อง)|ไม่(?:ลง|ขึ้น|ติด|ทำงาน|กลับ|ดัง)|ลงช้า|ขโมย|งัดตู้|ลัก(?:ขโมย|ตัด|ลอบ|ทรัพย์|สาย)|(?:ถูก|โดน|ร้าย)ลัก|(?<!ชุม)(?<!เ)ชน(?!ิด|บท|แดน|ะ)|หัก|สายขาด|ผิดปกติ|ไม่ปกติ"
)
_FAULT_RE = re.compile(
    _SYMPTOM_RE.pattern + r"|ชำรุด|เสีย(?![มว])|ขัดข้อง|ใช้(?:งาน|การ)?ไม่ได้|รออะไหล่|รอดำเนินการ|กำลังดำเนินการ|กำลังตรวจ|กำลังแก้|แก้ไข"
)
_NORMAL_RE = re.compile(r"(?<!ไม่)(?<!ผิด)ปกติ")
_NOT_IN_USE_RE = re.compile(r"ไม่ได้ใช้งาน")
_CANCELLED_RE = re.compile(r"(?<!โทรเลข)(?<!โทรเลข )(?<!ท\.)(?<!ท\. )ยกเลิก(?!\s*(?:ขัดข้อง|โทรเลข|ท\.|เลขที่))|เลิกใช้|ปิดระบบ|ปิดการใช้งาน")
_CONSTRUCTION_RE = re.compile(r"(?:กำลัง|ระหว่าง(?:การ)?)\s*ก่อสร้าง")

_GATE_WORD_RE = re.compile(r"คาน|เครื่องกั้น|ไฟวาบ|(?<![ก-ฮ])[กข]\.\s*\d")
_SIGNAL_RE = re.compile(
    r"ประแจ|แทร็?ค|วงจรทาง|เครื่องตกราง|เครื่องทางสะดวก|(?:เสา|โคม|ไฟ)สัญญาณ(?!จราจร|เตือน)|สัญญาณ(?:เข้าเขต|ออก|ประจำที่|เตือนใน|ไฟสี)"
)
_STATION_HEAD_RE = re.compile(r"^(?:งาน|ระบบ|เหตุ|รายงาน|ด้าน|อุปกรณ์)*\s*อาณัติสัญญาณ")

WHY_NO_KM = "อ่านไม่ออก: มีอาการชำรุดแต่ไม่พบเลข กม."
_WHY_UNKNOWN = "อ่านไม่ออก: ไม่ตรงกับรูปแบบรายงานที่รู้จัก"
_WHY_NO_STATUS = "พบ กม. แต่ไม่บอกว่าชำรุดหรือปกติ"
_WHY_CONFLICT = "ข้อความขัดกัน: มีทั้งอาการชำรุดและคำว่ายกเลิกหรือปิดระบบ"
_WHY_IN_INACTIVE = "อยู่ใต้หัวข้อยกเลิกหรือกำลังก่อสร้าง แต่รายการบอกว่าชำรุด"
_WHY_IN_FIXED = "อยู่ใต้หัวข้อแก้ไขแล้วเสร็จ แต่รายการไม่บอกว่าแก้ไขแล้ว"
_WHY_SIGNAL = "มี กม. และชื่ออุปกรณ์อาณัติสัญญาณ แยกไม่ออกว่าเป็นเครื่องกั้นหรือของสถานี"


def _find_kms(text: str, numbered: bool = False) -> list[tuple[int, int, str]]:
    """ตำแหน่งและค่าของ กม. ทุกตัว (เริ่ม, จบ, กม.)"""
    out = []
    for m in _KM_RE.finditer(text):
        raw = m.group("plus") or m.group("pole") or m.group("stb")
        out.append((m.start(), m.end(), re.sub(r"\s*\+\s*", "+", raw).strip()))
    if not out and numbered:
        # รูปแบบเดิม "1) 486/5-6 ..." ที่ไม่มีคำว่า กม.
        # ต้องอยู่ต้นรายการ ไม่อย่างนั้นวันที่หรือเลขโทรเลขจะถูกอ่านเป็นเสา
        m2 = _BARE_POLE_RE.search(text)
        if m2:
            out.append((m2.start(), m2.end(), m2.group(0)))
    return out


def _without_posts_of(kms: list[str]) -> list[str]:
    """กม. ตัวเดียวที่เขียนเสากำกับไว้คือเครื่องเดียว เสายังอยู่ในข้อความให้ตัวจับคู่ใช้ตรวจ"""
    plus = [k for k in kms if "+" in k]
    return plus if len(plus) == 1 else kms


def read_kms(text: str) -> list[str]:
    """กม. หรือเสาทุกตัวในข้อความหนึ่งรายการ ตามลำดับ เก็บตัวเลขครบทุกหลัก"""
    found = _find_kms(text, numbered=True)
    if not found:
        return []
    return [k for ks, _ in _split_items(text, found)[1] for k in ks]


def says_fault(text: str) -> bool:
    return _status(text) == FAULT


def reports_gate_fault(text: str) -> bool:
    """ข้อความบอกอาการชำรุดของเครื่องกั้น (ไม่ใช่อุปกรณ์สัญญาณ)"""
    return says_fault(text) and bool(_GATE_WORD_RE.search(text))


def _status(text: str) -> str | None:
    """ข้อความช่วงนี้บอกสถานะอะไร คืน None ถ้าไม่บอก และ UNREAD ถ้าขัดกันเอง"""
    clean = _NO_FAULT_RE.sub(" ปกติ ", text)
    symptom = bool(_SYMPTOM_RE.search(clean))
    if _NOT_IN_USE_RE.search(clean):
        return NOT_IN_USE
    if _CANCELLED_RE.search(clean):
        return UNREAD if symptom else INACTIVE
    if _CONSTRUCTION_RE.search(clean) and not symptom:
        return INACTIVE
    if _FAULT_RE.search(clean):
        return FAULT
    if _NORMAL_RE.search(clean):
        return NORMAL
    return None


def _heading_context(body: str) -> str | None:
    """หัวข้อที่ไม่มี กม. เปลี่ยนบริบทของรายการข้างใต้เป็นอะไร"""
    if _STATION_HEAD_RE.search(body):
        return STATION
    body = _NO_FAULT_RE.sub(" ปกติ ", _ZERO_INACTIVE_RE.sub(" ", body))
    inactive = _NOT_IN_USE_RE.search(body) or _CANCELLED_RE.search(body) or _CONSTRUCTION_RE.search(body)
    if inactive and re.search(r"(?:เสีย|ชำรุด|ขัดข้อง)\s*[=:]*\s*\d", body):
        return _MIXED
    if _NOT_IN_USE_RE.search(body):
        return NOT_IN_USE
    if _CANCELLED_RE.search(body) or _CONSTRUCTION_RE.search(body):
        return INACTIVE
    if "แก้ไขแล้ว" in body:
        return _FIXED
    status = _status(body)
    return status if status in (FAULT, NORMAL) else None


def _is_heading(line: str, body: str, *, numbered: bool, in_item: bool) -> bool:
    """บรรทัดที่ไม่มี กม. เป็นหัวข้อหรือบรรทัดสรุป ไม่ใช่เหตุขัดข้องหนึ่งรายการ"""
    if _STATION_HEAD_RE.search(body):
        return True
    if _SYMPTOM_RE.search(_NO_FAULT_RE.sub(" ", body)):
        return False
    if _TYPE_RE.search(body) or _SCOPE_RE.search(body) or body.endswith(":"):
        return True
    if _COUNT_RE.search(body) and (_COUNT_HEAD_RE.search(body) or not in_item and not _FAULT_RE.search(body)):
        return True
    if re.match(r"^[-–]\s*แก้ไข", line) or _GATE_HEAD_RE.search(body):
        return True
    says_fault = bool(_FAULT_RE.search(_NO_FAULT_RE.sub(" ", body)))
    if "เครื่องกั้น" in body and not says_fault:
        return True
    if in_item and not numbered:
        return False
    return bool(_COUNT_HEAD_RE.search(body)) and "เครื่องกั้น" not in body or _heading_context(body) == NORMAL


def _split_items(text: str, kms: list[tuple[int, int, str]]) -> tuple[str, list[tuple[list[str], str]]]:
    """แยก กม. หลายตัวเป็นกลุ่ม กม. ที่เขียนติดกันใช้คำอธิบายร่วมกัน คืน (ข้อความนำ, [(กม., ข้อความของกลุ่ม)])"""
    groups: list[list[tuple[int, int, str]]] = []
    for km in kms:
        gap = text[groups[-1][-1][1]:km[0]] if groups else ""
        if groups and _CONNECTOR_RE.match(gap):
            groups[-1].append(km)
        elif groups and _REFERENCE_RE.search(gap):
            continue
        else:
            groups.append([km])
    starts = [g[0][0] for g in groups] + [len(text)]
    parts = [
        (_without_posts_of(list(dict.fromkeys(k[2] for k in g))), text[starts[i]:starts[i + 1]].strip())
        for i, g in enumerate(groups)
    ]
    return text[: starts[0]].strip(), parts


def _resolve(status: str | None, text: str, context: str | None, numbered: bool) -> tuple[str, str]:
    """รวมสถานะในข้อความกับหัวข้อที่ครอบอยู่ คืน (ชนิด, เหตุผลถ้าต้องให้คนตรวจ)"""
    if status == UNREAD:
        return UNREAD, _WHY_CONFLICT
    if context == STATION:
        if _GATE_WORD_RE.search(text):
            context = None
        elif _SIGNAL_RE.search(text):
            return STATION, ""
        else:
            return UNREAD, _WHY_SIGNAL
    elif _SIGNAL_RE.search(text) and not _GATE_WORD_RE.search(text):
        return UNREAD, _WHY_SIGNAL
    if status == FAULT:
        if context in (INACTIVE, NOT_IN_USE):
            return UNREAD, _WHY_IN_INACTIVE
        if context == _FIXED and "แก้ไขแล้ว" not in text:
            return UNREAD, _WHY_IN_FIXED
        return FAULT, ""
    if status:
        return status, ""
    if context in (INACTIVE, NOT_IN_USE, NORMAL, FAULT):
        return context, ""
    if context == _FIXED:
        return UNREAD, _WHY_IN_FIXED
    if numbered and context != _MIXED:
        return FAULT, ""
    return UNREAD, _WHY_NO_STATUS


@dataclass
class _Block:
    line: str       # ข้อความพร้อมส่วนต่อ (ตัดเลขข้อแล้ว)
    numbered: bool  # เลขข้อแบบเดิม "1)" ซึ่งนับเป็นเหตุแม้ไม่บอกอาการ
    context: str | None
    scope: str


def _entries_of(block: _Block) -> list[Entry]:
    text, ctx, scope = block.line, block.context, block.scope
    kms = _find_kms(text, block.numbered)
    if not kms:
        if not _GATE_WORD_RE.search(text) and (ctx == STATION or _SIGNAL_RE.search(text)):
            return [Entry(STATION, text, scope=scope)]
        if _status(text) == NORMAL:
            return [Entry(NORMAL, text, scope=scope)]
        why = WHY_NO_KM if _status(text) == FAULT else _WHY_UNKNOWN
        return [Entry(UNREAD, text, scope=scope, reason=why)]

    lead, parts = _split_items(text, kms)
    if len(parts) == 1:
        kind, why = _resolve(_status(text), text, ctx, block.numbered)
        return [Entry(kind, text, parts[0][0], scope, why, block.numbered)]

    all_kms = [k for ks, _ in parts for k in ks]
    lead_status = _status(lead)
    statuses = [_status(t) for _, t in parts]
    if _NOT_IN_USE_RE.search(text) and not any(s == NOT_IN_USE for s in statuses[:-1]):
        return [Entry(NOT_IN_USE, text, all_kms, scope)]
    if lead_status and any(s and s != lead_status for s in statuses):
        # บอกไม่ได้ว่าคำบอกสถานะเป็นของ กม. ตัวหน้าหรือตัวหลัง
        return [Entry(UNREAD, text, all_kms, scope, "หลาย กม. ในบรรทัดเดียวแต่บอกสถานะต่างกัน")]
    out = []
    for (group, own), status in zip(parts, statuses):
        full = f"{lead} {own}".strip() if lead_status else own
        kind, why = _resolve(status or lead_status, full, ctx, False)
        out.append(Entry(kind, full, group, scope, why, block.numbered))
    return out


def _drop_repeats(entries: list[Entry]) -> list[Entry]:
    """เครื่องเดียวกันที่อยู่ทั้งในบรรทัดสรุปและรายการแจกแจง ให้เหลือรายการที่ละเอียดกว่า"""
    def rank(e: Entry) -> tuple[bool, int]:
        return e.numbered, len(e.text)

    best: dict[str, Entry] = {}
    for e in entries:
        if e.kind == FAULT:
            for km in e.kms:
                if km not in best or (not (e.numbered and best[km].numbered) and rank(e) > rank(best[km])):
                    best[km] = e
    out = []
    for e in entries:
        if e.kind == FAULT:
            e.kms = [km for km in e.kms if best[km] is e or (e.numbered and best[km].numbered)]
            if not e.kms:
                continue
        elif e.kind == UNREAD and e.kms and e.reason == _WHY_NO_STATUS and all(km in best for km in e.kms):
            continue
        out.append(e)
    return out


def read_entries(text: str) -> list[Entry]:
    """อ่านรายงานประจำวัน (เลขอารบิกแล้ว) คืนทุกรายการตามลำดับในข้อความ"""
    blocks: list[_Block] = []
    current: _Block | None = None
    context: str | None = None
    scope = ""

    for line in (ln.strip() for ln in text.splitlines()):
        if not re.search(r"[0-9A-Za-zก-๙]", line):
            continue
        m_scope = _SCOPE_RE.search(line)
        if m_scope:
            scope = "นอกทางคู่" if m_scope.group("out") else "ในทางคู่"

        m_no = _NUMBER_RE.match(line)
        old_number = bool(re.match(r"^\d+\)", line))
        bullet = _BULLET_RE.match(line)
        body = line[(m_no or bullet).end():].strip() if (m_no or bullet) else line
        if not body:
            continue
        has_km = bool(_find_kms(body, old_number))

        if not has_km:
            if current is None and _WHEN_RE.search(body):
                continue
            if _TITLE_RE.search(body) or (_CLOSING_RE.search(body) and not _FAULT_RE.search(body)):
                current = None
                continue
            if _is_heading(line, body, numbered=bool(m_no), in_item=current is not None):
                found = _heading_context(body)
                # หัวข้อย่อยที่ไม่บอกสถานะ เช่น ชื่อสาย ยังอยู่ใต้หัวข้อเดิม
                if found or _GATE_WORD_RE.search(body) or _SCOPE_RE.search(body):
                    context = found
                current = None
                continue
            signal = _SIGNAL_RE.search(body) and not _GATE_WORD_RE.search(body)
            # อาการใหม่ใต้รายการที่บอกอาการหรือสถานะจบแล้ว เป็นอีกเรื่องหนึ่ง ไม่ใช่ส่วนต่อ
            another = current and _SYMPTOM_RE.search(body) and (
                _SYMPTOM_RE.search(current.line) or _status(current.line) in (INACTIVE, NOT_IN_USE, NORMAL)
            )
            if current and not m_no and not signal and not another:
                current.line += " " + body
                continue
        elif current and not m_no and not bullet and not _find_kms(current.line, current.numbered):
            # คำอธิบายมาก่อน กม. อยู่บรรทัดถัดไป
            of_station = current.context == STATION or _SIGNAL_RE.search(current.line)
            if not _TYPE_RE.search(body) and not of_station:
                current.line += " " + body
                continue

        if _TYPE_RE.search(body):
            context = None
        current = _Block(body, old_number, context, scope)
        blocks.append(current)

    return _drop_repeats([e for b in blocks for e in _entries_of(b)])


def is_roster(text: str) -> bool:
    """ตารางเวรหรือประกาศอื่นที่ระบุ "ประจำวันที่" ไม่ใช่รายงานเครื่องกั้น"""
    head = next((ln for ln in text.splitlines() if ln.strip()), "")
    return bool(re.search(r"เวร|ประชุม|อบรม|ลงเวลา|ใบลา|เมนู", head))


def looks_like_report(text: str) -> bool:
    """ข้อความที่มี "ประจำวันที่" เป็นรายงานเครื่องกั้นจริงหรือไม่ ดูจากเนื้อหาที่บอกสถานะเครื่องกั้น"""
    lines = [_BULLET_RE.sub("", ln.strip()) for ln in text.splitlines()]
    if any(_TYPE_RE.search(ln) and (_COUNT_RE.search(ln) or _status(ln)) for ln in lines):
        return True
    if is_roster(text):
        return False
    if any(re.search(r"(?:รายงาน|แจ้ง|สถานะ|สภาพ).*เครื่องกั้น", ln) or ("เครื่องกั้น" in ln and _status(ln)) for ln in lines):
        return True
    return any(e.kind != UNREAD and e.kms for e in read_entries(text))

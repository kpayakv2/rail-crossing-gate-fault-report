#!/usr/bin/env python3
"""อ่านโทรเลข วันที่ และคำว่าแก้ไขแล้ว จากข้อความไทยที่คนพิมพ์เอง ตัวเดียวที่ทุกเส้นทางใช้ร่วมกัน (issue #60)

โทรเลขแจ้งกับโทรเลขยกเลิกแยกจากกันด้วยคำกำกับก่อน ถ้าไม่มีคำกำกับจึงดูตำแหน่งเทียบกับคำว่า "แก้ไขแล้ว"
เลขที่แยกไม่ออกว่าเป็นฉบับไหน จะบอกเหตุผลไว้ใน doubts ให้คนตรวจ ไม่เลือกให้เงียบ ๆ
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from gate_match import to_arabic

THAI_MONTHS = [
    "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]
_FULL_MONTHS = [
    "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
    "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม",
]
THAI_MONTH_MAP = {
    name: idx
    for names in (THAI_MONTHS, [m.replace(".", "") for m in THAI_MONTHS], _FULL_MONTHS)
    for idx, name in enumerate(names, start=1)
}

_MONTH = "(?:" + "|".join(
    [*_FULL_MONTHS, *(r"\.?\s*".join(p for p in m.split(".") if p) + r"\.?" for m in THAI_MONTHS)]
) + ")(?![ก-๙])"
# ปีสองหรือสี่หลัก ที่ไม่ใช่เวลา ("14 ธ.ค 10.20 น.")
_YEAR = r"(?:\d{4}|\d{2})(?!\d|[.:]\d|\s*น\.)"
_DATE = (
    rf"(?:(?P<d>\d{{1,2}})\s*(?P<m>{_MONTH})(?:[\s.]*(?:พ\.?ศ\.?\s*)?(?P<y>{_YEAR}))?"
    r"|(?P<d2>\d{1,2})\s*(?P<sep>[/-])\s*(?P<m2>\d{1,2})\s*(?P=sep)\s*(?P<y2>\d{4}|\d{2})(?!\d))"
)
_DATE_RE = re.compile(_DATE)
_ODD_DATE = r"(?P<odd>\d{1,2}\s*[^\s\d]+\s*\d{2,4})"  # เดือนที่ไม่รู้จัก เก็บคำเดิมไว้ให้คนตรวจ
_DATED = r"(?:ลว|ลงวันที่|ลง|เมื่อ(?:วันที่)?|วันที่)"
_DATE_AFTER_RE = re.compile(rf"[\s,(]*(?:{_DATED}[\s.:]*{_ODD_DATE}|{_DATED}?[\s.:]*{_DATE})")
_DATE_AFTER_KNOWN_RE = re.compile(rf"[\s,(]*{_DATED}?[\s.:]*{_DATE}")
_TIME_AFTER_RE = re.compile(r"[\s,)]*(?:เวลา\s*)?(\d{1,2}[.:]\d{2})(?!\d)(?=\s*น|\s|$|[,)])")
_LOOSE_DATE_RE = re.compile(rf"(?:ชำรุดวันที่|ลงวันที่|ลว)[\s.:]*{_DATE}")
_REPORT_DAY = r"ประจำ\s*วัน\s*(?:(?:จันทร์|อังคาร|พุธ|พฤหัสบดี|พฤหัส|ศุกร์|เสาร์|อาทิตย์)\s*)?(?:ที่\s*)?"
_REPORT_DATE_RE = re.compile(rf"{_REPORT_DAY}{_DATE}")
_REPORT_ODD_DATE_RE = re.compile(rf"{_REPORT_DAY}{_ODD_DATE}")

# คำว่าแก้ไขเสร็จ ที่ไม่ได้ตามหลังคำว่า รอ กำลัง หรือ ยังไม่
_FIXED_RE = re.compile(
    r"แก้ไข\s*(?:(?:ได้|เป็น|จน|ให้|กลับมา|ใช้(?:งาน|การ)?ได้)\s*)*(?:แล้ว|เสร็จ|เรียบร้อย|ปกติ)"
    r"|ซ่อม\s*(?:แล้ว)?\s*(?:เสร็จ|เรียบร้อย)|ยกเลิก(?:เหตุ)?ขัดข้องแล้ว"
)
_NOT_YET_RE = re.compile(r"(?:รอ|กำลัง|ไม่|ไม่ได้|จะ|เพื่อ|หาก|ถ้า|ก่อน)\s*(?:การ|ทำการ|ดำเนินการ)?$")
_STILL_BROKEN_RE = re.compile(
    r"ยัง(?:คง)?\s*(?:ใช้(?:งาน|การ)?\s*ไม่ได้|เสีย|ชำรุด|ขัดข้อง|ไม่หาย|ไม่ลง|ไม่ขึ้น|งดใช้)|กลับมา\s*(?:เสีย|ชำรุด|ขัดข้อง)"
    r"|(?:เสีย|ชำรุด|ขัดข้อง)\s*(?:อีก|ซ้ำ|ใหม่)|ใช้(?:งาน|การ)?ไม่ได้|ไม่ปกติ|ผิดปกติ|งดใช้"
)

LEAD = "ก-ฮเ-ไาะ"  # ตัวแรกของตัวย่อหน่วยงาน มีที่ขึ้นต้นด้วยสระ เช่น โอ. าญ. และ ะน.
_ORG = rf"(?:ท\.\s*)?[{LEAD}][ก-ฮะ-์]{{0,9}}\.(?:\s*[{LEAD}][ก-ฮะ-์]{{0,9}}\.)*"
_NO = (
    rf"\d{{1,4}}(?:/\d{{2,4}})?(?![\d+/-]|[.:]\d|\s*\+|\s*น\.|\s*(?:วัน|แห่ง|เครื่อง|ฉบับ|จุด|สถานี|คน|ครั้ง)|\s*{_MONTH})"
)
_FILLER = r"(?:แจ้ง|ยกเลิก|ขัดข้อง|เหตุ|ตาม|ที่|เลขที่|เลข|ฉบับ|[\s.:(])*"
_NUMBER_RE = re.compile(
    rf"(?P<org>(?<![ก-๙.]){_ORG}|(?<=ที่){_ORG}|(?<=แจ้ง){_ORG}|(?<=ยกเลิก){_ORG}|(?<=โทรเลข){_ORG}|(?<=ตาม){_ORG})"
    rf"\s*(?:เลข)?(?:ที่)?\s*(?P<no>{_NO})"
    rf"|โทรเลข{_FILLER}(?P<plain>(?:[{LEAD}][ก-ฮ]{{1,4}}\s*)?{_NO})"
)
_OTHER_EVENT_RE = re.compile(r"แจ้ง|เสีย|ชำรุด|ขัดข้อง|โทรเลข|รอ(?!ย)|จะ|นัด|กำหนด|ถึง|ตั้งแต่|ลว|ลงวันที่")
_ANNOUNCED_RE = re.compile(rf"(?:โทรเลข|ตาม|ยกเลิก|แจ้ง){_FILLER}$")
_NO_TELEGRAM_RE = re.compile(r"(?:ยังไม่ได้รับ|ยังไม่มี|ไม่มี|รอ(?:แจ้ง|รับ|เลข)?)\s*(?:โทรเลข)?\s*$")
_CANCEL_WORD_RE = re.compile(r"ยกเลิก")
_REPORT_WORD_RE = re.compile(r"โทรเลข\s*(?:ที่\s*)?แจ้ง|แจ้ง(?:เหตุ|ขัดข้อง|เสีย|ชำรุด)")
_NOT_AN_ORG = {"กม", "ลว", "น", "ก", "ข", "ถ", "ม", "พศ", "เวลา", "โทร", "เบอร์", "เสา", "สทบ", "ซ", "ต", "อ", "จ", "รอ", *THAI_MONTH_MAP}
# ตัวย่อสถานีจริงที่สะกดเหมือนเดือนหรือคำอื่น เช่น กค. แก่งคอย รับเมื่อรอบข้างบอกว่าเป็นโทรเลขเท่านั้น
_ORG_LIKE_WORD = {"กค", "กย", "ตค", "พค", "พย", "มค", "สค", "กม", "รอ", "ลว"}
_DAY_BEFORE_RE = re.compile(r"(?<![\d.:+/-])(?:0?[1-9]|[12]\d|3[01])\s*$")
_WORD_BEFORE_RE = re.compile(r"(?:(?P<tel>โทรเลข)|ยกเลิก)\s*(?:เลข)?(?:ที่)?\s*$")
_ISSUED_RE = re.compile(r"[\s,(]*(?:ลว|ลงวันที่|ลง)")

# คำที่คนพิมพ์แทนเลขโทรเลข เมื่อยังไม่มีเลขจริง
_NOT_A_NUMBER_RE = re.compile(r"รอ(?!ง|\.\s*\d)|ยังไม่|ไม่มี|ไม่ได้|ไม่ทราบ|แก้ไข")


@dataclass
class Telegrams:
    report: str = ""
    report_date: str = ""
    cancel: str = ""
    cancel_date: str = ""
    cancel_time: str = ""
    unsure_date: str = ""  # วันที่หลังคำว่าแก้ไขแล้ว ที่ไม่แน่ใจว่าเป็นวันยกเลิก
    cancel_sure: bool = False  # มีคำว่ายกเลิกกำกับ หรือมีโทรเลขแจ้งคู่กัน ไม่ได้ดูจากตำแหน่งอย่างเดียว
    doubts: list[str] = field(default_factory=list)


def _month_text(raw: str) -> str:
    bare = re.sub(r"[\s.]", "", raw)
    return bare if bare in _FULL_MONTHS else THAI_MONTHS[THAI_MONTH_MAP[bare] - 1]


def _iso(raw: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(raw or "")[:10])
    except ValueError:
        return None


def _date_text(m: re.Match[str], near: str | None) -> str:
    """วันที่ที่จับได้ในรูป "14 ธ.ค. 69" ถ้าไม่ได้พิมพ์ปี ใช้ปีที่ใกล้วันอ้างอิงที่สุด"""
    if m.groupdict().get("odd"):
        known = _DATE_RE.fullmatch(m.group("odd").strip())
        return _date_text(known, near) if known else re.sub(r"\s+", " ", m.group("odd")).strip()
    if m.group("d2"):
        day, month, year = int(m.group("d2")), int(m.group("m2")), int(m.group("y2"))
        try:
            dt.date(year - 543 if year > 2400 else year if year > 99 else 2500 + year - 543, month, day)
        except ValueError:  # วันที่ไม่มีในปฏิทิน เก็บตามที่พิมพ์ไว้ให้คนตรวจ
            return re.sub(r"\s+", "", m.group(0)[m.start("d2") - m.start():])
        return f"{m.group('d2')} {THAI_MONTHS[month - 1]} {m.group('y2')}"
    day, month_txt, year = m.group("d"), _month_text(m.group("m")), m.group("y")
    if not year:
        ref = _iso(near)
        if ref is None:
            return f"{day} {month_txt}"
        month, found = THAI_MONTH_MAP[month_txt], []
        for y in (ref.year, ref.year - 1, ref.year + 1):
            try:
                found.append((abs((dt.date(y, month, int(day)) - ref).days), y))
            except ValueError:
                continue
        year = str((min(found)[1] if found else ref.year) + 543)[-2:]
    return f"{day} {month_txt} {year}"


def normalize_thai_date(txt: str, near: str | None = None) -> str:
    s = re.sub(r"\.\.+", ".", to_arabic(txt))
    s = re.sub(r"\s+", " ", s).strip()
    known = _DATE_RE.fullmatch(s)
    if known and (known.group("d2") or known.group("y") or near):
        return _date_text(known, near)
    return re.sub(r"([ก-ฮ]\.)\s*(\d{2,4})", r"\1 \2", s)


def read_report_date(text: str, near: str | None = None) -> str:
    """วันที่ของรายงาน จากคำว่า "ประจำวันที่" """
    norm = to_arabic(text)
    m = _REPORT_DATE_RE.search(norm) or _REPORT_ODD_DATE_RE.search(norm)
    return _date_text(m, near) if m else ""


def _fixed_spans(text: str) -> list[tuple[int, int]]:
    return [m.span() for m in _FIXED_RE.finditer(text) if not _NOT_YET_RE.search(text[max(0, m.start() - 24):m.start()])]


def says_fixed(text: str) -> bool:
    return bool(_fixed_spans(to_arabic(text)))


def broken_after_fix(text: str) -> bool:
    """บอกว่าแก้ไขแล้ว แต่ต่อท้ายว่ายังเสียหรือเสียอีก"""
    s = to_arabic(text)
    spans = _fixed_spans(s)
    return bool(spans) and bool(_STILL_BROKEN_RE.search(s, spans[-1][1]))


def is_telegram_number(raw: object) -> bool:
    """เลขโทรเลขจริง ไม่ใช่คำว่า ยังไม่ได้รับ รอแจ้ง ไม่มีโทรเลข หรือแก้ไขแล้ว"""
    s = to_arabic(str(raw or ""))
    return bool(re.search(r"\d", s)) and not _NOT_A_NUMBER_RE.search(s) and not _DATE_RE.fullmatch(s)


def telegram_key(raw: object) -> str:
    """เลขโทรเลขสำหรับเทียบว่าเป็นฉบับเดียวกัน ไม่สนช่องว่าง คำนำ และเลขศูนย์ข้างหน้า"""
    if not is_telegram_number(raw):
        return ""
    s = re.sub(r"\s+|โทรเลข|เลขที่|ที่", "", to_arabic(str(raw)))
    s = re.sub(r"^ท\.", "", s)
    return re.sub(r"(?<!\d)0+(?=\d)", "", s).replace(".", "")


def same_telegram(a: object, b: object) -> bool:
    """เลขโทรเลขสองเลขเป็นฉบับเดียวกันได้หรือไม่ ฝ่ายหนึ่งพิมพ์ตัวย่อไม่ครบก็ยังถือว่าตรง (กข.3 / ท.นสน.กข. เลขที่ 03 / 3)"""
    pair = [re.match(r"(\D*)(\d+)", telegram_key(x)) for x in (a, b)]
    if not all(pair) or pair[0].group(2) != pair[1].group(2):
        return False
    orgs = sorted((m.group(1) for m in pair), key=len)
    return orgs[1].endswith(orgs[0])


def _is_org_like_word(text: str, m: re.Match[str], org: str, dated: bool) -> bool:
    """ตัวย่อที่เหมือนเดือนหรือคำอื่นตรงนี้เป็นโทรเลขหรือไม่ เช่น "กค.04 ลว.23 ธ.ค. 69" ใช่ แต่ "23 กค.69" ไม่ใช่"""
    typed = m.group("org")
    if org not in _ORG_LIKE_WORD or not typed or re.sub(r"^ท\.\s*", "", typed) != f"{org}.":
        return False  # "ก.ค." มีจุดคั่น จึงเป็นเดือน
    before = text[:m.start("org")]
    if _DAY_BEFORE_RE.search(before):
        return False
    issued = dated and bool(_ISSUED_RE.match(text, m.end()))
    if org == "ลว":
        return issued
    lead = _WORD_BEFORE_RE.search(before)
    if typed.startswith("ท.") or lead and lead.group("tel") and issued:
        return True
    if org == "กม":  # กม.537 คือที่ตั้ง
        return bool(lead) and m.group("no").startswith("0")
    looks_like_year = bool(re.match(r"(?:[6-9]\d|25\d\d)(?!\d)", m.group("no")))
    return issued or bool(lead) and not looks_like_year


def _numbers(text: str, near: str | None) -> list[dict]:
    out: list[dict] = []
    for m in _NUMBER_RE.finditer(text):
        if m.group("plain"):
            start = m.start("plain")
            number = m.group("plain")
            org = re.sub(r"[\s\d/]", "", number)
            announced = True
        else:
            start, number = m.start("org"), m.group(0)
            org = re.sub(r"[\s.]", "", re.sub(r"^ท\.(?=\s*[ก-๙])", "", m.group("org")))
            announced = bool(_ANNOUNCED_RE.search(text[:start])) or m.group("org").startswith("ท.")
        before = text[(out[-1]["end"] if out else 0):start]
        after = _DATE_AFTER_KNOWN_RE.match(text, m.end()) or _DATE_AFTER_RE.match(text, m.end())
        real_org = org not in _NOT_AN_ORG or _is_org_like_word(text, m, org, bool(after))
        if not real_org or _NO_TELEGRAM_RE.search(before):
            continue
        if not (announced or after or _fixed_spans(before) and _fixed_spans(before)[-1][1] >= len(before.rstrip(" :"))):
            continue
        number = re.sub(r"\s+", " ", number).strip()
        if "เลขที่" in number and not number.startswith("ท.") and re.search(r"ตาม\s*(?:โทรเลข|ท\.)?\s*$", text[:start]):
            number = f"ท.{number}"
        end = after.end() if after else m.end()
        clock = _TIME_AFTER_RE.match(text, end)
        out.append({
            "number": number, "start": start, "end": clock.end() if clock else end,
            "date": _date_text(after, near) if after else "", "time": clock.group(1) if clock else "",
        })
    return out


def _read_later_date(tail: str, near: str | None, out: Telegrams) -> None:
    """แก้ไขแล้ว <รายละเอียด> เวลา 13.30 น. วันที่ 24 ธ.ค. 69: เป็นวันยกเลิกเมื่อมีวันเดียวและไม่ใช่วันของเรื่องอื่น"""
    dates = list(_DATE_RE.finditer(tail))
    if not dates:
        return
    before = tail[:dates[0].start()]
    if len(dates) > 1 or not re.search(r"วันที่[\s.:]*$", before) or _OTHER_EVENT_RE.search(before):
        out.unsure_date = _date_text(dates[0], near)
        return
    out.cancel_date = _date_text(dates[0], near)
    clock = _TIME_AFTER_RE.match(tail, dates[0].end()) or re.search(r"เวลา\s*(\d{1,2}[.:]\d{2})(?!\d)", before)
    out.cancel_time = clock.group(1) if clock else ""


def read_telegrams(text: str, near: str | None = None) -> Telegrams:
    """โทรเลขแจ้งและโทรเลขยกเลิกในข้อความหนึ่งรายการ near คือวันที่ส่ง (ISO) ใช้เติมปีที่ไม่ได้พิมพ์"""
    s = to_arabic(text)
    out = Telegrams()
    fixed = _fixed_spans(s)
    prev_end, seen = 0, 0
    times: dict[str, str] = {}
    for n in _numbers(s, near):
        gap = s[prev_end:n["start"]]
        said = [(m.start(), "cancel", True) for m in _CANCEL_WORD_RE.finditer(gap)]
        said += [(m.start(), "report", True) for m in _REPORT_WORD_RE.finditer(gap)]
        said += [(a, "cancel", False) for a, _ in _fixed_spans(gap)]
        prev_end = n["end"]
        role, sure = max(said)[1:] if said else ("", False)
        if not role:
            role = "report" if seen == 0 else "cancel" if fixed and not out.cancel else "extra"
            if role == "cancel":
                out.doubts.append(f"มีโทรเลขสองฉบับ แยกไม่ออกว่า {n['number']} เป็นโทรเลขแจ้งหรือโทรเลขยกเลิก")
        seen += 1
        held = getattr(out, role, "") if role != "extra" else ""
        if role != "extra" and not held:
            setattr(out, role, n["number"])
            setattr(out, f"{role}_date", n["date"])
            times[role] = n["time"]
            if role == "cancel":
                out.cancel_sure = sure or bool(out.report)
        elif telegram_key(n["number"]) not in (telegram_key(out.report), telegram_key(out.cancel)):
            out.doubts.append(f"มีโทรเลขหลายฉบับ ยังไม่ได้ใช้ {n['number']}")
    out.cancel_time = times.get("cancel", "")
    if out.cancel and out.report:
        out.cancel_sure = True

    if not out.report_date:
        m = _LOOSE_DATE_RE.search(s)
        if m and not (fixed and m.start() > fixed[0][0]) and not out.cancel_date:
            out.report_date = _date_text(m, near)
    if fixed and not out.cancel and not out.cancel_date:
        m = _DATE_AFTER_KNOWN_RE.match(s, fixed[-1][1])
        if m:
            out.cancel_date = _date_text(m, near)
            clock = _TIME_AFTER_RE.match(s, m.end())
            out.cancel_time = clock.group(1) if clock else ""
        else:
            _read_later_date(s[fixed[-1][1]:], near, out)
    if out.cancel and telegram_key(out.cancel) == telegram_key(out.report):
        out.doubts.append(f"โทรเลขยกเลิกเป็นเลขเดียวกับโทรเลขแจ้ง ({out.cancel})")
    return out

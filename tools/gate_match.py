#!/usr/bin/env python3
"""จับคู่ข้อความกับเครื่องกั้นในแขวงเดียว ตัวเดียวที่ทุกเส้นทางใช้ร่วมกัน (issue #56)

ลำดับ: 1) กม. ตรงทะเบียน 2) ชื่อหรือ กม. ที่คนของแขวงเคยยืนยัน 3) เสาโทรเลขตรงกับช่อง posts
4) ห่างไม่เกิน 50 ม. และมีเครื่องเดียว 5) นอกนั้นให้คนเลือก
ขั้นใดพบหลายเครื่อง หรือข้อมูลในข้อความขัดกัน จะไม่เลือกให้ ชื่อถนน สถานี และชนิดใช้เรียงตัวเลือกเท่านั้น

ผลลัพธ์มี method (ขั้นที่ใช้) และ reason_code (เหตุที่ต้องให้คนดู) เป็นค่าคงที่ให้โค้ดอื่นอ่าน ส่วน reason เป็นข้อความให้คนอ่าน
"""

from __future__ import annotations

import re
from typing import Any, Iterable

THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
MAX_NEAR_M = 50.0

MATCHED = "จับคู่ได้"
NOT_MATCHED = "กม. ไม่ตรงทะเบียน"
RETIRED = "ยกเลิกแล้ว"

# ขั้นที่ใช้จับคู่
KM_EXACT = "km_exact"
CONFIRMED_ALIAS = "confirmed_alias"
POST = "post"
NEAR = "near"
SENDER_CHOICE = "sender_choice"  # คนส่งกดปุ่มเลือกเครื่องใน LINE เมื่อมีหลายเครื่องในระยะ 50 ม.
METHOD_LABELS = {
    KM_EXACT: "กม. ตรงทะเบียน",
    CONFIRMED_ALIAS: "คำที่แขวงเคยยืนยันไว้",
    POST: "เสาโทรเลขตรงทะเบียน",
    NEAR: "กม. ใกล้ที่สุดไม่เกิน 50 ม.",
    SENDER_CHOICE: "คนส่งเลือกเครื่องเอง",
}
# คำที่จำไว้กับเสาโทรเลขช่วยเติมเครื่องให้ แต่ต้องมีคนกดยืนยันเสมอ
AUTO_APPLY_METHODS = frozenset({KM_EXACT, NEAR, SENDER_CHOICE})

# เหตุที่ต้องให้คนดู
MULTIPLE = "multiple_gates"
CONFLICT = "conflict"
BAD_FORMAT = "bad_km_format"
RETIRED_GATE = "retired_gate"
TOO_FAR = "too_far"
POST_NOT_FOUND = "post_not_found"
NO_LOCATION = "no_location"

_POST_EXPR = r"\d+\s*/\s*\d+(?:\s*-\s*\d+(?:\s*/\s*\d+)?)?(?![\d/])"
_PREFIX_RE = re.compile(r"^(?:กม|สทบ|เสา(?:โทรเลข)?(?:ที่)?|\.)+")
_KM_OK_RE = re.compile(r"(\d{1,4})\+(\d{1,3}(?:\.\d{1,2}0*)?)")
_POST_OK_RE = re.compile(r"(\d+)/(\d+)(?:-(?:(\d+)/)?(\d+))?")
_POST_IN_TEXT_RE = re.compile(r"(?:กม|สทบ|เสา(?:โทรเลข)?(?:\s*ที่)?)[.\s]*(" + _POST_EXPR + ")")
_PLUS_RE = re.compile(r"\d+\s*\+\s*\d+(?:\.\d+)?")

_WORD = "ก-๙A-Za-z0-9"
_BEFORE_NAME = rf"(?:^|(?<=[^{_WORD}])|(?<=ที่)|(?<=ถนน)|(?<=กั้น)|(?<=ผ่าน))"
_AFTER_NAME = rf"(?=$|[^{_WORD}]|คาน|ไม่|ชำรุด|เสีย|ขัดข้อง|ไฟ|แก้ไข|ใช้|ยัง|กม)"
_STATUS_WORD_RE = re.compile(r"คาน|ไม่|ชำรุด|เสีย|ขัดข้อง|ไฟ|แก้ไข|ใช้|ยัง|โทรเลข|ตาม|\n|,")
_GENERIC_RE = re.compile(
    r"เครื่องกั้น|เครื่อง|กั้น|ถนน|ทางผ่าน|คาน|ไม่|ลง|ขึ้น|ช้า|แล้ว|ชำรุด|เสีย|ขัดข้อง|ไฟวาบ|ไฟ|ติด|แจ้ง|โทรเลข|"
    r"สถานี|แขวง|ใช้|ได้|งาน|กม|สทบ|เสา|ที่|บ้าน|วัด|รอดำเนินการ|รออะไหล่|ครับ|ค่ะ|[^ก-๙A-Za-z]"
)


# พิมพ์ผิดที่ตามองไม่เห็นหรือแทบไม่เห็น: สระเอสองตัวแทนสระแอ สระแอเกินสระเอ นิคหิตกับสระอา และช่องว่างความกว้างศูนย์
_TYPOS = (("เเ", "แ"), ("แเ", "แ"), ("ํา", "ำ"), ("\u200b", ""), ("\u200c", ""), ("\u200d", ""), ("\ufeff", ""), ("\xa0", " "))


# "153+163. 40" คือ 153+163.40 เลขสองหลักที่เป็นวันที่ เวลา จำนวน หรือเลขข้อถัดไป ไม่ใช่ทศนิยมของ กม.
_MONTH_START = (
    r"(?:ม\.?\s?ค|ก\.?\s?พ|มี\.?\s?ค|เม\.?\s?ย|พ\.?\s?ค|มิ\.?\s?ย|ก\.?\s?ค|ส\.?\s?ค|ก\.?\s?ย|ต\.?\s?ค|พ\.?\s?ย|ธ\.?\s?ค)(?![ก-๙])"
    r"|มกรา|กุมภา|มีนา|เมษา|พฤษภา|มิถุนา|กรกฎา|สิงหา|กันยา|ตุลา|พฤศจิกา|ธันวา"
)
_SPLIT_KM_RE = re.compile(
    r"(\d[ \t]*\+[ \t]*\d{1,3})(?:[ \t]+\.[ \t]*|\.[ \t]+)(\d{2})"
    rf"(?!\d|[ \t]*[.:/+)-][ \t]*\d|[ \t]*\)|[ \t]*(?:แห่ง|เครื่อง|จุด|สถานี|รายการ|คน|วัน|ครั้ง|น\.|นาฬิกา|นาที|เมตร|ม\.(?!\s?ค)|{_MONTH_START}))"
)


def to_arabic(text: str) -> str:
    """ตัวเลขไทยเป็นอารบิก และแก้ตัวพิมพ์ผิดที่ทำให้คำเดียวกันเทียบกันไม่ตรง"""
    for typed, meant in _TYPOS:
        text = text.replace(typed, meant)
    return _SPLIT_KM_RE.sub(r"\1.\2", text.translate(THAI_DIGITS)).strip()


def _squash(text: str | None) -> str:
    return re.sub(r"\s+", "", to_arabic(text or "")).lower()


def _between(g: dict[str, Any]) -> str:
    return g.get("between") or g.get("between_stations") or ""


def _type(g: dict[str, Any]) -> str:
    return g.get("type") or g.get("gate_type") or ""


def candidate_dict(g: dict[str, Any], diff_m: float | None, transposed_hint: bool = False) -> dict[str, Any]:
    d: dict[str, Any] = {"km": g["km"], "between": _between(g), "ton": g.get("ton", ""), "type": _type(g), "diff_m": diff_m}
    if "id" in g:
        d["gate_id"] = g["id"]
    if transposed_hint:
        d["transposed_hint"] = True
    if g.get("is_active") == 0:
        d["retired"] = True
    return d


def gate_info(g: dict[str, Any]) -> dict[str, Any]:
    out = {"km": g["km"], "between": _between(g), "ton": g.get("ton", ""), "type": _type(g)}
    if "id" in g:
        out["id"] = g["id"]
    return out


# ---------- อ่าน กม. และเสา ----------

def _strip_prefix(raw: str | None) -> str:
    return _PREFIX_RE.sub("", _squash(raw))


def km_to_meters(raw: str | None) -> float | None:
    """กม.+เมตร ที่ถูกรูปแบบเท่านั้น (เมตรไม่เกิน 3 หลัก) ตัวเลขเกินคืน None ไม่ตัดทิ้ง"""
    m = _KM_OK_RE.fullmatch(_strip_prefix(raw))
    return round(int(m.group(1)) * 1000 + float(m.group(2)), 2) if m else None


def parse_posts(raw: str | None) -> frozenset[tuple[int, int]]:
    """ช่วงเสาโทรเลขเป็นชุด (กม., เสา) ค่าที่ตีความได้ไม่แน่ชัดคืนชุดว่าง"""
    m = _POST_OK_RE.fullmatch(_strip_prefix(raw).rstrip("."))
    if not m:
        return frozenset()
    km, first = int(m.group(1)), int(m.group(2))
    if m.group(4) is None:
        return frozenset({(km, first)})
    end_km, last = int(m.group(3) or km), int(m.group(4))
    if end_km == km and first < last <= first + 40:
        return frozenset((km, n) for n in range(first, last + 1))
    # "149/16-1" และ "149/16-150/1" คือคร่อมหลัก กม.
    crosses = end_km == km + 1 or (m.group(3) is None and last <= 2 and first >= 12)
    return frozenset({(km, first), (km + 1, last)}) if crosses else frozenset()


def posts_in_text(text: str | None) -> set[str]:
    """เสาที่เขียนพร้อมคำนำ (กม. สทบ. เสา) เท่านั้น ไม่อย่างนั้นจะปนกับวันที่และเลขโทรเลข"""
    return {_squash(m) for m in _POST_IN_TEXT_RE.findall(to_arabic(text or ""))}


def find_transposed_km_candidates(km_int: int, m_part: float, gates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """ตรวจจับกรณีพิมพ์เลข กม. สลับหลัก 2 หลักติดกัน เช่น 479+029.00 <-> 497+029.00"""
    s = str(km_int)
    swapped = {int(s[:i] + s[i + 1] + s[i] + s[i + 2:]) for i in range(len(s) - 1) if s[i] != s[i + 1]}
    return [
        g for g in gates
        if int(g["km_meters"] // 1000) in swapped and abs(round(g["km_meters"] % 1000, 2) - m_part) <= MAX_NEAR_M
    ]


def gates_near(raw_km: str, gates: list[dict[str, Any]], max_dist_m: float = MAX_NEAR_M) -> list[dict[str, Any]]:
    """เครื่องทั้งหมดในระยะ เรียงจากใกล้"""
    at = km_to_meters(raw_km)
    if at is None:
        return []
    return [g for g in sorted(gates, key=lambda g: abs(g["km_meters"] - at)) if _diff(g, at) <= max_dist_m]


def _diff(g: dict[str, Any], at: float) -> float:
    return round(abs(g["km_meters"] - at), 2)


# ---------- คำที่จำไว้ ----------

def term_key(term: str | None) -> str:
    """รูปที่ใช้เทียบ: กม. และเสาที่เขียนต่างรูปแต่ค่าเดียวกันได้คีย์เดียวกัน ชื่อตัดช่องว่าง"""
    bare = _strip_prefix(term)
    at = km_to_meters(bare)
    if at is not None:
        return f"{int(at // 1000)}+{at % 1000:06.2f}"
    return bare if re.match(r"\d+[+/]\d", bare) else _squash(term)


def is_location_term(term: str | None) -> bool:
    return bool(re.fullmatch(r"\d+[+/][\d./+-]+", term_key(term)))


def term_problem(term: str | None) -> str | None:
    """เหตุที่จำคำนี้ไม่ได้ หรือ None ถ้าใช้ได้"""
    if is_location_term(term):
        return None
    key = _squash(term)
    if len(key) < 4 or len(key) > 60:
        return "คำที่ให้จำต้องยาว 4 ถึง 60 ตัวอักษร"
    if len(_GENERIC_RE.sub("", key)) < 2:
        return "คำนี้กว้างเกินไป ใช้ชี้เครื่องกั้นเครื่องเดียวไม่ได้"
    return None


def _name_spans(term: str, text: str) -> list[tuple[int, int]]:
    body = r"\s*".join(re.escape(ch) for ch in _squash(term))
    return [m.span() for m in re.finditer(_BEFORE_NAME + body + _AFTER_NAME, to_arabic(text), re.IGNORECASE)]


def term_in_text(term: str, text: str) -> bool:
    if is_location_term(term):
        return _strip_prefix(term) in _squash(text)
    return bool(_name_spans(term, text))


def suggest_name(text: str | None) -> str:
    """เดาชื่อที่คนเรียกจากต้นข้อความ ให้คนแก้หรือลบก่อนจำ"""
    head = _STATUS_WORD_RE.split(to_arabic(text or "").replace("เครื่องกั้นถนน", "เครื่องกั้น"), maxsplit=1)[0]
    head = re.sub(r"^(?:[-–—•*\s]|\(?\d{1,2}[).]|แจ้งเสีย|แจ้ง|แขวง\s*\S+|เครื่องกั้น|ที่)+", "", head)
    head = re.sub(r"\s+", " ", head).strip(" .:-")
    return head if len(head) <= 40 and not term_problem(head) else ""


def _alias_hits(raw: str, text: str, aliases: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """คืน (คำแบบ กม./เสา ที่ตรงกับที่พิมพ์, ชื่อที่พบในข้อความ) ชื่อสั้นที่อยู่ในชื่อยาวกว่าไม่นับ"""
    key = term_key(raw) if raw else ""
    located = [a for a in aliases if key and is_location_term(a["term"]) and term_key(a["term"]) == key]
    spans = [(s, a) for a in aliases if not is_location_term(a["term"]) for s in _name_spans(a["term"], text)]
    names = [
        a for (b, e), a in spans
        if not any(b2 <= b and e <= e2 and (b2, e2) != (b, e) for (b2, e2), _ in spans)
    ]
    return located, names


# ---------- เรียงตัวเลือก ----------

def _hint_score(g: dict[str, Any], squashed_text: str) -> int:
    if not squashed_text:
        return 0
    road = re.sub(r"^(?:ถนน|ถ\.)", "", _squash(g.get("road")))
    score = 4 if len(road) >= 3 and road in squashed_text else 0
    score += sum(2 for s in re.split(r"[-–—]", _squash(_between(g))) if len(s) >= 3 and s in squashed_text)
    kind = _squash(_type(g))
    return score + (1 if kind and kind in squashed_text else 0)


def _unique(gates: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for g in gates:
        if not any(g is x for x in out):
            out.append(g)
    return out


# ---------- ตัวจับคู่ ----------

def match_gate(
    raw_km: str | None,
    gates: list[dict[str, Any]],
    *,
    retired_gates: list[dict[str, Any]] | None = None,
    aliases: Iterable[dict[str, Any]] | None = None,
    text: str = "",
    max_dist_m: float = MAX_NEAR_M,
) -> dict[str, Any]:
    """หาเครื่องกั้นจาก กม. หรือเสาที่พิมพ์ (raw_km) และข้อความทั้งรายการ (text) ในทะเบียนของแขวงเดียว

    เครื่องที่ยกเลิกแล้วจับคู่ได้แต่ matched เป็น False เสมอ (retired_gate บอกว่าเครื่องไหน) เพื่อให้คนตรวจก่อน
    """
    raw = to_arabic(raw_km or "")
    pool = list(gates) + [{**g, "is_active": 0} for g in (retired_gates or [])]
    by_id = {g["id"]: g for g in pool if g.get("id") is not None}
    hint_text = _squash(text)
    at = km_to_meters(raw)
    typed_posts = parse_posts(raw)
    if not typed_posts and len({_squash(k) for k in _PLUS_RE.findall(to_arabic(text))}) <= 1:
        found = posts_in_text(text)
        typed_posts = parse_posts(next(iter(found))) if len(found) == 1 else frozenset()

    def diff(g: dict[str, Any]) -> float | None:
        return _diff(g, at) if at is not None else None

    located, names = _alias_hits(raw, text, list(aliases or []))
    name_gates = _unique(by_id[a["gate_id"]] for a in names if a["gate_id"] in by_id)
    alias_gates = _unique([by_id[a["gate_id"]] for a in located if a["gate_id"] in by_id] + name_gates)
    exact = [g for g in pool if at is not None and _diff(g, at) == 0]
    near = gates_near(raw, pool, max_dist_m)
    post_gates = [g for g in pool if typed_posts and typed_posts <= parse_posts(g.get("posts"))]

    def result(**kw: Any) -> dict[str, Any]:
        return {
            "status": NOT_MATCHED, "matched": False, "method": None, "reason_code": None, "reason": "", "input": raw_km or "",
            "matched_gate": None, "retired_gate": None, "diff_m": None, "candidates": [], **kw,
        }

    def ranked(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(found, key=lambda g: (-_hint_score(g, hint_text), diff(g) or 0))

    def review(code: str, reason: str, first: list[dict[str, Any]], fill: list[dict[str, Any]] = [], limit: int = 0) -> dict[str, Any]:
        swapped = find_transposed_km_candidates(int(at // 1000), round(at % 1000, 2), gates) if at is not None else []
        found = _unique(ranked(first) + fill)
        shown = found[: max(limit, len(first))]
        nearest = min((diff(g) for g in gates), default=None) if at is not None else None
        return result(reason_code=code, reason=reason, diff_m=nearest,
                      candidates=[candidate_dict(g, diff(g), any(g is s for s in swapped)) for g in shown])

    malformed = bool(raw) and at is None and not parse_posts(raw)
    if malformed and not located:
        km_no = int(m.group(0)) if (m := re.match(r"\d{1,4}(?=\+)", _strip_prefix(raw))) else None
        same_km = [g for g in gates if km_no is not None and int(g["km_meters"] // 1000) == km_no]
        return review(BAD_FORMAT, f"ตัวเลข กม. ที่พิมพ์ ({raw}) ไม่ถูกรูปแบบ กม.+เมตร ระบบไม่ตัดตัวเลขให้เอง",
                      _unique(alias_gates + post_gates), same_km, 5)

    by_distance = sorted(gates, key=lambda g: diff(g) or 0) if at is not None else []
    for method, hits in ((KM_EXACT, exact), (CONFIRMED_ALIAS, alias_gates), (POST, post_gates), (NEAR, near)):
        if not hits:
            continue
        if len(hits) > 1:
            where = {
                KM_EXACT: "กม. นี้ตรงกับทะเบียน", CONFIRMED_ALIAS: "คำที่แขวงเคยยืนยันไว้ชี้",
                POST: "เสาโทรเลขนี้ตรงกับทะเบียน", NEAR: f"ในระยะ {int(max_dist_m)} ม. มี",
            }[method]
            fill = by_distance[:3] if method in (KM_EXACT, NEAR) else []
            return review(MULTIPLE, f"{where} {len(hits)} เครื่อง", hits, fill, 4)
        g = hits[0]
        own_posts = parse_posts(g.get("posts"))
        clash = []
        if method != CONFIRMED_ALIAS and any(n is not g for n in name_gates):
            clash.append("ชื่อที่แขวงเคยยืนยันไว้ชี้อีกเครื่อง")
        if typed_posts and method != POST:
            if post_gates and not any(p is g for p in post_gates):
                clash.append("เสาโทรเลขชี้อีกเครื่อง")
            elif not post_gates and own_posts and not (own_posts & typed_posts):
                clash.append(f"เสาโทรเลขไม่ตรงกับทะเบียน ({g['posts']})")
        if at is not None and not located and method in (CONFIRMED_ALIAS, POST) and diff(g) > max_dist_m:
            clash.append(f"กม. ที่พิมพ์ห่างจากเครื่องนี้ {diff(g):,.2f} ม.")
        if clash:
            return review(CONFLICT, f"ข้อมูลในข้อความขัดกัน: {' และ '.join(clash)}",
                          _unique([g] + name_gates + post_gates + near))
        info = {"method": method, "diff_m": diff(g)}
        if method == CONFIRMED_ALIAS:
            a = next(x for x in located + names if x["gate_id"] == g["id"])
            info["alias"] = {k: a.get(k) for k in ("id", "term", "confirmed_by", "confirmed_at")}
        if g.get("is_active") == 0:
            return result(**info, status=RETIRED, reason_code=RETIRED_GATE, retired_gate=gate_info(g),
                          reason=f"กม.{g['km']} อยู่ในทะเบียนเป็น 'ยกเลิกแล้ว' (แจ้งเหตุไม่ได้จนกว่าจะเปิดกลับผ่านข้อเสนอปรับทะเบียน)")
        reason = {
            KM_EXACT: "ตรงกับทะเบียน",
            NEAR: f"กม. ห่างทะเบียน {info['diff_m'] or 0:.2f} ม. (<= {int(max_dist_m)} ม.)",
            POST: f"เสาโทรเลขตรงกับทะเบียน ({g.get('posts')})",
        }.get(method) or f"ตรงกับคำที่แขวงเคยยืนยันไว้ ({info['alias']['term']})"
        return result(**info, status=MATCHED, matched=True, reason=reason, matched_gate=gate_info(g))

    if typed_posts and at is None:
        mid = next(iter(typed_posts))[0] * 1000 + 500
        same = sorted(gates, key=lambda g: abs(g["km_meters"] - mid))
        return review(POST_NOT_FOUND, "ไม่พบเสาโทรเลขนี้ในทะเบียน", [], same, 3)
    if at is None:
        likely = [g for g in gates if _hint_score(g, hint_text) >= 2]
        why = "ไม่พบเลข กม. เสาโทรเลข หรือชื่อที่แขวงเคยยืนยันไว้ในข้อความ"
        return review(NO_LOCATION, why, ranked(likely)[:5])
    swapped = find_transposed_km_candidates(int(at // 1000), round(at % 1000, 2), gates)
    if swapped:
        reason = f"ห่างทะเบียนเกิน {int(max_dist_m)} ม. และพบเลข กม. ที่อาจพิมพ์สลับหลัก ({swapped[0]['km']})"
    elif by_distance:
        reason = f"ห่างจากเครื่องกั้นที่ใกล้ที่สุด {diff(by_distance[0]):.2f} ม. (เกิน {int(max_dist_m)} ม.)"
    else:
        reason = "ไม่พบเครื่องกั้นในทะเบียน"
    return review(TOO_FAR, reason, [], swapped + by_distance[:3], 4)


def match_summary(res: dict[str, Any], typed: str | None, text: str = "") -> dict[str, Any]:
    """ส่วน match ใน payload ของข้อเสนอ: วิธีที่ใช้ เหตุที่ไม่แน่ใจ และ กม. สองค่าให้คนเทียบ"""
    gate = res.get("matched_gate") or res.get("retired_gate")
    alias = res.get("alias") or {}
    out = {
        "method": res.get("method"),
        "method_label": METHOD_LABELS.get(res.get("method") or ""),
        "reason_code": res.get("reason_code"),
        "reason": res.get("reason"),
        "typed": typed or "",
        "registry_km": gate["km"] if gate else None,
        "diff_m": res.get("diff_m") if gate else None,
    }
    if alias:
        out.update(alias_term=alias["term"], confirmed_by=alias["confirmed_by"], confirmed_at=alias["confirmed_at"])
    # กม. ที่ตรงทะเบียนอยู่แล้วมาก่อนคำที่จำไว้เสมอ และข้อมูลที่ขัดกันไม่ควรถูกจำ จึงไม่ชวนให้จำ
    if not res.get("matched") and res.get("reason_code") not in (RETIRED_GATE, CONFLICT) and res.get("diff_m") != 0:
        out["remember_suggest"] = typed if typed else suggest_name(text)
    return out

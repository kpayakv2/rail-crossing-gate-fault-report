#!/usr/bin/env python3
"""เทียบรายงานที่เข้ามากับเหตุที่ปิดแล้วและข้อเสนอที่คนเคยตัดสิน ก่อนสร้างข้อเสนอ (issue #63)

ตัวอ่านเห็นเฉพาะเหตุที่ยังเปิด รายงานที่พูดซ้ำถึงเหตุที่ปิดแล้วจึงเคยกลายเป็นเหตุใหม่ทุกครั้ง
หลักตัดสิน: โทรเลขและวันที่บอกว่าเป็นเหตุเดียวกัน ไม่ใช่แค่เครื่องเดียวกัน ถ้าไม่ชัดให้คนตรวจ
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import Any

import daily_report_lines as drl
import parse_line_report as plr
from telegram_reader import is_telegram_number, read_telegrams, same_telegram

# ข้อความที่ไม่มีเลขโทรเลขกำกับ เชื่อว่าเป็นเรื่องเดิมได้ไม่เกินกี่วันหลังปิดเหตุ
SAME_TEXT_DAYS = 30
# โทรเลขเลขเดียวกันแต่วันที่ห่างเกินนี้ เป็นเลขที่วนกลับมาใช้ใหม่ ไม่ใช่ฉบับเดิม
SAME_NUMBER_DAYS = 180

_UNKNOWN = (None, "", "—", "ยังไม่ระบุ", "ไม่ทราบสาเหตุ", "ไม่มีข้อมูล")


def _days_apart(a: str | None, b: str | None) -> int | None:
    a_iso, b_iso = (plr.date_to_iso(x.split("T")[0] if x else x) for x in (a, b))
    if not (a_iso and b_iso):
        return None
    return abs((dt.date.fromisoformat(a_iso) - dt.date.fromisoformat(b_iso)).days)


def _json(raw: str | None) -> dict[str, Any]:
    try:
        got = json.loads(raw or "")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def _why(p: dict[str, Any], reason: str) -> None:
    payload = p["proposed_payload"]
    payload["review_reason"] = " · ".join(x for x in (payload.get("review_reason"), reason) if x)


def _kinds(payload: dict[str, Any]) -> set[str]:
    return set(drl.symptom_kinds(f"{payload.get('raw_text') or ''} {payload.get('symptom') or ''}"))


def _told_date(payload: dict[str, Any]) -> str | None:
    """วันที่แจ้งที่ข้อความบอกเอง ไม่ใช่วันของรายงานที่ระบบเติมให้"""
    reported = plr.date_to_iso(payload.get("reported_at") or payload.get("reported_at_line"))
    return read_telegrams(str(payload.get("raw_text") or ""), reported).report_date or None


def same_story(kind: str, waiting: dict[str, Any], new: dict[str, Any]) -> bool:
    """ข้อเสนอใหม่เป็นเรื่องเดียวกับที่รออยู่ของเครื่องเดียวกันหรือไม่ ถ้ามีข้อมูลที่ของเดิมไม่มี ถือเป็นคนละเรื่องเพื่อไม่ให้หาย"""
    if drl.line_key(str(waiting.get("raw_text") or "")) == drl.line_key(str(new.get("raw_text") or "")) != "":
        return True
    old_cancel, new_cancel = waiting.get("cancel_telegram"), new.get("cancel_telegram")
    if is_telegram_number(new_cancel) and not same_telegram(old_cancel, new_cancel):
        return False
    old_tel, new_tel = (p.get("report_telegram") or p.get("related_telegram") for p in (waiting, new))
    old_day, new_day = _told_date(waiting), _told_date(new)
    gap = _days_apart(old_day, new_day)
    if is_telegram_number(new_tel):
        if not same_telegram(old_tel, new_tel) or (gap or 0) > SAME_NUMBER_DAYS:
            return False
        if kind == "open_fault":
            return True
    elif gap:
        return False
    if kind != "open_fault":
        return waiting.get("diff_summary") == new.get("diff_summary")
    if new.get("symptom") in (None, "", "ยังไม่ระบุ"):  # อาการที่ไม่อยู่ในรายการ เช่น คานหัก เทียบจากคำในข้อความ
        old_words, new_words = (drl.symptom_words(str(p.get("raw_text") or "")) for p in (waiting, new))
        if not new_words <= old_words:
            return False
    return all(
        new.get(key) in (None, "", unknown, waiting.get(key)) for key, unknown in (("symptom", "ยังไม่ระบุ"), ("cause", "ไม่ทราบสาเหตุ"))
    )


class _History:
    """เหตุและข้อเสนอเดิมของแขวง (exclude_message_id = มองย้อนไปก่อนข้อความนี้ ใช้แสดงผลย้อนหลัง)"""

    def __init__(self, conn: sqlite3.Connection, khaeng: str, exclude_message_id: int | None = None) -> None:
        self.faults: dict[int, dict[str, Any]] = {}
        self.decided: list[dict[str, Any]] = []
        skip_faults: set[int] = set()
        skip_proposals: set[int] = set()
        for r in conn.execute(
            "SELECT p.id, p.line_message_id, p.proposal_kind, p.gate_id, p.fault_id, p.raw_km, p.status, p.reviewed_at, p.proposed_payload_json,"
            " m.received_at FROM proposal p LEFT JOIN line_message m ON m.id = p.line_message_id"
            " WHERE p.khaeng_name = ? AND p.proposal_kind IN ('open_fault', 'fault_progress')"
            " AND p.status IN ('confirmed', 'auto_applied', 'dismissed') ORDER BY p.reviewed_at, p.id",
            (khaeng,),
        ):
            d = dict(r)
            if exclude_message_id is not None and d["line_message_id"] == exclude_message_id:
                skip_proposals.add(d["id"])
                if d["fault_id"]:
                    skip_faults.add(d["fault_id"])
                continue
            d["payload"] = _json(d.pop("proposed_payload_json"))
            if d["payload"].get("unread_line"):
                continue
            d["text"] = drl.line_key(str(d["payload"].get("raw_text") or ""))
            d["told_on"] = d["payload"].get("told_on") or (d["received_at"] or "")[:10]  # ข้อเสนอเก่าไม่ได้จดวันของข่าวไว้
            self.decided.append(d)
        for r in conn.execute("SELECT f.* FROM fault f JOIN gate g ON g.id = f.gate_id WHERE g.khaeng = ?", (khaeng,)):
            if r["id"] not in skip_faults and r["source_proposal_id"] not in skip_proposals:
                self.faults[r["id"]] = {**dict(r), "telegrams": [r["report_telegram"]]}
        for r in conn.execute("SELECT fault_id, related_telegram FROM fault_progress WHERE related_telegram IS NOT NULL"):
            if r["fault_id"] in self.faults:
                self.faults[r["fault_id"]]["telegrams"].append(r["related_telegram"])
        self.usable_on: dict[int, str] = {}  # วันล่าสุดที่แจ้งว่าใช้ได้แล้วโดยไม่มีเหตุเปิด
        for r in conn.execute(
            "SELECT e.gate_id, MAX(e.event_date) AS day FROM gate_event e JOIN gate g ON g.id = e.gate_id"
            " WHERE g.khaeng = ? AND e.line_message_id IS NOT ? GROUP BY e.gate_id",
            (khaeng, exclude_message_id if exclude_message_id is not None else -1),
        ):
            self.usable_on[r["gate_id"]] = r["day"] or ""

    def closed_fault(self, gate_id: int, facts: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
        """เหตุที่ปิดแล้วซึ่งข้อความพูดถึง และแน่ใจหรือไม่ (โทรเลขตรงแต่วันที่ไม่ตรง = ไม่แน่ใจ)"""
        unsure = None
        for f in reversed(list(self.faults.values())):
            if f["gate_id"] != gate_id or f["cancel_telegram"] is None:
                continue
            by_report = same_telegram(facts["telegram"], f["report_telegram"])
            by_cancel = same_telegram(facts["cancel"], f["cancel_telegram"])
            cancel_gap = _days_apart(facts["cancel_date"], f["cancelled_at"])
            if by_cancel and (cancel_gap is None or cancel_gap <= SAME_TEXT_DAYS):
                if by_report or not is_telegram_number(facts["telegram"]) or not is_telegram_number(f["report_telegram"]):
                    return f, True
            if by_report:
                gap = _days_apart(facts["date"], f["reported_at"])
                if not gap:
                    return f, True
                if gap <= SAME_NUMBER_DAYS:
                    unsure = unsure or f
        return unsure, False

    def last_closed(self, gate_id: int) -> tuple[dict[str, Any], str] | None:
        """เหตุที่ปิดล่าสุดของเครื่อง และวันที่ปิด (ISO)"""
        ended = [(plr.date_to_iso(f["cancelled_at"]) or "", f["id"], f) for f in self.faults.values()
                 if f["gate_id"] == gate_id and f["cancel_telegram"] is not None]
        ended = [e for e in ended if e[0]]
        return (max(ended)[2], max(ended)[0]) if ended else None

    def closed_without_number(self, gate_id: int, tel_day: str) -> dict[str, Any] | None:
        """เหตุที่ปิดไปโดยยังไม่มีเลขโทรเลขแจ้ง ซึ่งโทรเลขที่ลงวันที่นี้อาจเป็นของเหตุนั้น"""
        for f in reversed(list(self.faults.values())):
            if f["gate_id"] != gate_id or f["cancel_telegram"] is None or is_telegram_number(f["report_telegram"]):
                continue
            gap = _days_apart(tel_day, f["reported_at"])
            if gap is not None and gap <= SAME_TEXT_DAYS and tel_day <= (plr.date_to_iso(f["cancelled_at"]) or ""):
                return f
        return None

    def last_news(self, p: dict[str, Any]) -> str:
        """วันของข่าวล่าสุดที่บันทึกกับเหตุนี้แล้ว"""
        return max((d["told_on"] for d in self.decided if d["status"] != "dismissed" and self._about(d, p)), default="")

    def accepted_text(self, p: dict[str, Any], *, closed: bool) -> bool:
        """ข้อความเดียวกันของเครื่องนี้ เคยใช้เปิด (หรือปิด) เหตุอื่นไปแล้ว"""
        text = drl.line_key(str(p["proposed_payload"].get("raw_text") or ""))
        return bool(text) and any(
            d["status"] != "dismissed" and d["gate_id"] == p["gate_id"] and d["text"] == text
            and bool(d["payload"].get("is_closed_today")) == closed and not (p["fault_id"] and self._about(d, p))
            for d in self.decided
        )

    def fault_of(self, d: dict[str, Any]) -> dict[str, Any]:
        """เหตุที่ข้อเสนอเดิมสร้างหรือแก้ ({} = ถูกย้อนกลับไปแล้ว)"""
        by_source = (f for f in self.faults.values() if f["source_proposal_id"] == d["id"])
        return self.faults.get(d["fault_id"]) or next(by_source, {})

    def _about(self, d: dict[str, Any], p: dict[str, Any]) -> bool:
        """ข้อเสนอเดิมเป็นเรื่องของเป้าหมายเดียวกัน: เหตุที่เปิดค้างเหตุเดียวกัน หรือเครื่องเดียวกันถ้ายังไม่มีเหตุ"""
        if p["fault_id"]:
            fault = self.faults.get(p["fault_id"], {})
            return d["fault_id"] == p["fault_id"] or fault.get("source_proposal_id") == d["id"]
        if p["gate_id"]:
            # ครั้งก่อนข้อความนี้อาจปิดเหตุที่ยังเปิดอยู่ (ความคืบหน้า) ครั้งนี้ไม่มีเหตุเปิดแล้วจึงมาเป็นเปิดเหตุ
            both_close = p["_facts"]["closed"] and d["payload"].get("is_closed_today")
            return d["gate_id"] == p["gate_id"] and bool(d["proposal_kind"] == p["proposal_kind"] or both_close)
        return d["gate_id"] is None and d["raw_km"] == p["raw_km"]

    def last_with_text(self, p: dict[str, Any], *, refused: bool) -> dict[str, Any] | None:
        text = drl.line_key(str(p["proposed_payload"].get("raw_text") or ""))
        if not text:
            return None
        for d in reversed(self.decided):
            if (d["status"] == "dismissed") == refused and d["text"] == text and self._about(d, p):
                return d
        return None

    def refused_same_facts(self, p: dict[str, Any], seen_on: str) -> bool:
        """ครั้งล่าสุดที่คนตัดสินเรื่องนี้คือปัดตก และข่าวนี้ไม่บอกอะไรเพิ่ม แม้เขียนต่างไปหรือมาคนละช่องทาง"""
        for d in reversed(self.decided):
            if d["proposal_kind"] == p["proposal_kind"] and self._about(d, p) and not self._adds_news(d, p, seen_on):
                return bool(d["status"] == "dismissed")
        return False

    def _adds_news(self, d: dict[str, Any], p: dict[str, Any], seen_on: str) -> bool:
        """ข่าวนี้มีสิ่งที่แยกจากเรื่องที่ตัดสินไปแล้ว: โทรเลข วันที่ที่บอกเอง หรืออาการใหม่ (ความคืบหน้านับค่าที่เปลี่ยนด้วย)"""
        old, new, facts = d["payload"], p["proposed_payload"], p["_facts"]
        if bool(old.get("is_closed_today")) != facts["closed"]:
            return True
        numbered = is_telegram_number(facts["telegram"])
        if numbered and not same_telegram(facts["telegram"], old.get("report_telegram") or old.get("related_telegram")):
            return True
        if facts["date"] and _days_apart(facts["date"], old.get("reported_at") or old.get("reported_at_line")):
            return True
        if is_telegram_number(facts["cancel"]) and not same_telegram(facts["cancel"], old.get("cancel_telegram")):
            return True
        if facts["closed"] and new.get("cancelled_at_from") == "message" and _days_apart(facts["cancel_date"], old.get("cancelled_at")):
            return True
        progress = p["proposal_kind"] == "fault_progress"
        if (progress or not numbered) and (_days_apart(d["told_on"], seen_on) or 0) > SAME_TEXT_DAYS:
            return True
        if _kinds(new) - _kinds(old):
            return True
        if not progress or facts["closed"]:
            return False
        now = self.faults.get(p["fault_id"], {})
        if new.get("repair_status") not in (old.get("repair_status"), now.get("repair_status")):
            return True
        return any(
            new.get(k) not in (*_UNKNOWN, old.get(k))
            for k in ("usability", "watchkeeper_status", "cause", "spare_parts", "repair_detail", "note_text")
        )


def _closed_label(f: dict[str, Any]) -> str:
    ended = plr.date_to_iso(f["cancelled_at"])
    name = f"เหตุโทรเลข {f['report_telegram']}" if is_telegram_number(f["report_telegram"]) else "เหตุก่อนหน้านี้ (ไม่มีโทรเลข)"
    return f"{name} ปิดแล้วเมื่อ {plr.iso_to_thai_short(ended) if ended else f['cancelled_at']}"


def _after_closing(h: _History, p: dict[str, Any], seen_on: str) -> str:
    """ข้อความที่ไม่มีโทรเลขบอกว่าเสีย ทั้งที่เหตุของเครื่องนี้ปิดไปแล้ว: เรื่องเดิม เหตุใหม่ หรือต้องให้คนดู"""
    last = h.last_closed(p["gate_id"])
    if not last:
        return ""
    fault, ended = last
    label, own_day = _closed_label(fault), plr.date_to_iso(p["_facts"]["date"])
    same_words = h.accepted_text(p, closed=False)
    if seen_on < ended or seen_on == ended and same_words:
        return label
    if seen_on == ended:
        _why(p, f"{label} วันเดียวกับข้อความนี้ แยกไม่ออกว่าเป็นเรื่องเดิมหรือเสียใหม่")
    elif own_day and own_day <= ended:
        _why(p, f"{label} แต่ข้อความนี้ยังบอกว่าเสียตั้งแต่ก่อนปิด")
    elif same_words and (_days_apart(ended, seen_on) or 0) <= SAME_TEXT_DAYS:
        _why(p, f"{label} แต่ข้อความเดิมยังบอกว่าเสียอยู่")
    return ""


def _maybe_late_telegram(h: _History, p: dict[str, Any], seen_on: str) -> None:
    """โทรเลขที่เพิ่งมาหลังปิดเหตุซึ่งไม่มีเลข อาจเป็นของเหตุเดิม ต้องไม่เปิดเป็นเหตุที่สองเอง"""
    tel = p["_facts"]["telegram"]
    if not is_telegram_number(tel):
        return
    past = h.closed_without_number(p["gate_id"], plr.date_to_iso(p["_facts"]["date"]) or seen_on)
    if past:
        _why(p, f"{_closed_label(past)} {tel} อาจเป็นโทรเลขของเหตุเดิม ถ้าใช่ให้ปัดตก")


def _hold_older_news(h: _History, p: dict[str, Any], seen_on: str) -> None:
    """รายงานที่มาช้าและเก่ากว่าข่าวล่าสุดของเหตุ ไม่ปิดเหตุและไม่เปลี่ยนค่าเอง (โทรเลขหรืออาการใหม่ยังเติมได้)"""
    news = h.last_news(p)
    if seen_on >= news:
        return
    if not p["_facts"]["closed"]:
        bare = p["_rebuild"](keep_open=True, work_status="—", usability="", watchkeeper_status="", extra_payload=None)
        if all(bare["proposed_payload"].get(k) == p["proposed_payload"].get(k) for k in ("repair_status", "usability", "watchkeeper_status")):
            return
    _why(p, f"ข่าวของวันที่ {plr.iso_to_thai_short(seen_on)} เก่ากว่าข่าวล่าสุดของเหตุนี้ ({plr.iso_to_thai_short(news)})")


def _repeat_reason(h: _History, p: dict[str, Any], seen_on: str, *, may_drop: bool) -> str:
    """เหตุผลที่รายการนี้เป็นเรื่องเดิมทั้งหมด ไม่ต้องสร้างข้อเสนอ ("" = ยังต้องสร้าง) เรื่องที่ไม่ชัดจดเหตุผลให้คนตรวจ"""
    facts, gate_id = p["_facts"], p["gate_id"]
    has_number = is_telegram_number(facts["telegram"]) or is_telegram_number(facts["cancel"])
    opened = h.faults.get(p["fault_id"]) if p["fault_id"] else None

    refused = h.last_with_text(p, refused=True)
    if refused and (opened is None or facts["closed"]):
        if has_number or p["proposed_payload"].get("history_only"):
            return "คนแขวงปัดตกหรือย้อนกลับรายการนี้ไปแล้ว"
        # ไม่มีโทรเลข แยกไม่ออกว่าเป็นเรื่องเดิมหรือเสียใหม่ การปัดตกครั้งก่อนต้องไม่บังเหตุใหม่
        _why(p, "คนแขวงเคยปัดตกข้อความเดียวกันนี้ ไม่มีโทรเลขให้แยกว่าเป็นเหตุใหม่หรือไม่")
    elif refused and not may_drop or not refused and h.refused_same_facts(p, seen_on):
        _why(p, "คนแขวงเคยปัดตกหรือย้อนกลับรายการที่มีข้อมูลเดียวกันนี้")

    if not gate_id:
        return ""
    if opened and any(same_telegram(facts["telegram"], t) for t in opened["telegrams"]):
        return ""

    past, sure = h.closed_fault(gate_id, facts)
    if past and sure:
        ended, label = plr.date_to_iso(past["cancelled_at"]), _closed_label(past)
        if facts["closed"] or (ended and seen_on <= ended):
            return label
        _why(p, f"{label} แต่ข้อความนี้ยังบอกว่าเสียอยู่")
        return ""
    if past:
        _why(p, f"โทรเลขเลขเดียวกับเหตุที่ปิดแล้ว ({past['report_telegram']}) แต่วันที่ไม่ตรงกัน")
        return ""
    if not facts["closed"]:
        if opened:
            return ""
        usable = h.usable_on.get(gate_id, "")
        if seen_on < usable:
            _why(p, f"เครื่องนี้แจ้งว่าใช้ได้แล้วเมื่อ {plr.iso_to_thai_short(usable)} หลังวันของข่าวนี้")
        if is_telegram_number(facts["telegram"]):
            _maybe_late_telegram(h, p, seen_on)
            return ""
        return _after_closing(h, p, seen_on)

    if opened:
        if not has_number and h.accepted_text(p, closed=True):
            _why(p, "ข้อความเดียวกันนี้เคยใช้ปิดเหตุก่อนหน้านี้แล้ว")
        if is_telegram_number(facts["telegram"]) and is_telegram_number(opened["report_telegram"]):
            _why(p, f"โทรเลขแจ้ง {facts['telegram']} ไม่ตรงกับเหตุที่เปิดค้างอยู่ ({opened['report_telegram']})")
        cancel_iso, open_iso = plr.date_to_iso(facts["cancel_date"]), plr.date_to_iso(opened["reported_at"])
        if cancel_iso and open_iso and cancel_iso < open_iso:
            _why(p, "วันที่ยกเลิกอยู่ก่อนวันที่แจ้งของเหตุที่เปิดค้างอยู่")
        return ""
    _maybe_late_telegram(h, p, seen_on)
    handled = h.last_with_text(p, refused=False)
    history = p["proposed_payload"].get("history_only")
    if handled and may_drop:
        ended = h.fault_of(handled).get("cancelled_at") or handled["payload"].get("cancelled_at")
        gap = _days_apart(ended or handled["reviewed_at"], seen_on)
        if gap is None or gap <= SAME_TEXT_DAYS:
            return "เหตุนี้บันทึกและปิดแล้วจากข้อความเดียวกัน"
        if not history:
            _why(p, "ข้อความเดียวกันเคยใช้ปิดเหตุก่อนหน้านี้ อาจเป็นเหตุใหม่")
    last = h.last_closed(gate_id) if history and may_drop else None
    if last and last[1] >= (plr.date_to_iso(facts["cancel_date"]) or seen_on):
        return _closed_label(last[0])
    return ""


def _without_old_news(h: _History, p: dict[str, Any]) -> dict[str, Any] | None:
    """ข้อความเดิมของเหตุที่ยังเปิด ไม่เขียนทับค่าที่คนแก้บนเว็บทีหลัง เหลือเฉพาะวันที่ที่ยังไม่ตรงกับเว็บ"""
    decided = [d for d in h.decided if h._about(d, p)]
    text = drl.line_key(str(p["proposed_payload"].get("raw_text") or ""))
    refused = any(d["status"] == "dismissed" and d["text"] == text for d in decided)
    accepted = [d for d in decided if d["status"] != "dismissed"]
    if not refused and not (accepted and accepted[-1]["text"] == text):
        return p
    bare = p["_rebuild"](
        keep_open=True, work_status="—", usability="", watchkeeper_status="", cause="ไม่ทราบสาเหตุ", typed=None, extra_payload=None
    )
    return bare if "วันที่ไม่ตรง" in bare["proposed_payload"].get("diff_summary", "") else None


def _without_repeated_details(h: _History, p: dict[str, Any]) -> dict[str, Any]:
    """ข้อความที่คนพิมพ์ซ้ำทั้งข้อความ: สาเหตุ อะไหล่ และหมายเหตุเดิมไม่ใช่ความคืบหน้าใหม่ แต่ค่าที่ต่างจากเว็บยังนับ"""
    if not h.last_with_text(p, refused=False):
        return p
    bare = p["_rebuild"](keep_open=True, typed=None)
    return p if bare["proposed_payload"]["has_change"] else bare


def _separate_new_faults(h: _History, kept: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """เครื่องที่ปิดเหตุเก่าและเสียใหม่ในรายงานเดียวกัน: เรื่องใหม่เป็นเหตุใหม่ ไม่ใช่ความคืบหน้าของเหตุที่กำลังปิด"""
    closing: dict[int, dict[str, Any]] = {}
    for p in kept:
        if p.get("_facts") and p["gate_id"] and p["_facts"]["closed"]:
            closing.setdefault(p["gate_id"], p)
    out = []
    for p in kept:
        end = closing.get(p.get("gate_id")) if p.get("_facts") and not p["_facts"]["closed"] else None
        if end and p["fault_id"] == end["fault_id"]:
            tel = p["_facts"]["telegram"]
            old = [end["_facts"]["telegram"], end["_facts"]["cancel"]]
            old += h.faults[p["fault_id"]]["telegrams"] if p["fault_id"] in h.faults else []
            if any(same_telegram(tel, t) for t in old):
                _why(p, "รายงานเดียวกันบอกทั้งว่าแก้ไขแล้วและยังเสีย ด้วยโทรเลขเดียวกัน")
            elif p["fault_id"]:
                reason = p["proposed_payload"].get("review_reason")
                p = p["_rebuild"](keep_open=False)
                if reason and reason != p["proposed_payload"].get("review_reason"):
                    _why(p, reason)
            if not is_telegram_number(tel):
                _why(p, "รายงานเดียวกันบอกว่าเหตุเดิมแก้ไขแล้ว และยังเสียอยู่ โดยไม่มีโทรเลขแยกเหตุ")
        out.append(p)
    # ปิดเหตุเก่าก่อนเปิดเหตุใหม่ เพราะเครื่องหนึ่งมีเหตุเปิดได้ทีละเหตุ
    return sorted(out, key=lambda p: not (p.get("_facts") and p["_facts"]["closed"]))


def sort_out(
    conn: sqlite3.Connection,
    khaeng: str,
    proposals: list[dict[str, Any]],
    *,
    report_date: str | None = None,
    received_at: str | None = None,
    may_drop: bool = True,
    exclude_message_id: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """คืน (ข้อเสนอที่ยังต้องสร้าง, เรื่องเดิมที่ข้ามพร้อมเหตุผล)

    may_drop=False ใช้กับข้อความที่คนพิมพ์แจ้งเอง: เรื่องเดิมเข้าคิวคนตรวจพร้อมเหตุผล ไม่ข้ามเงียบ ๆ
    """
    if not any(p.get("_facts") for p in proposals):
        return proposals, []
    h = _History(conn, khaeng, exclude_message_id)
    seen_on = plr.date_to_iso(report_date) or (received_at or dt.date.today().isoformat())[:10]
    kept: list[dict[str, Any]] = []
    repeated: list[dict[str, str]] = []
    for p in proposals:
        if not p.get("_facts"):
            kept.append(p)
            continue
        why = _repeat_reason(h, p, seen_on, may_drop=may_drop)
        if why and may_drop:
            repeated.append({"text": str(p["proposed_payload"].get("raw_text") or ""), "why": why})
            continue
        if why:
            _why(p, why)
        elif may_drop and p["fault_id"] and not p["_facts"]["closed"]:
            fresh = _without_old_news(h, p)
            if fresh is None:
                continue
            p = fresh
        elif p["fault_id"] and not p["_facts"]["closed"]:
            p = _without_repeated_details(h, p)
        if p["fault_id"] and not why:
            _hold_older_news(h, p, seen_on)
        kept.append(p)
    out = _separate_new_faults(h, kept)
    for p in out:
        if p.get("_facts"):
            p["proposed_payload"]["told_on"] = seen_on
    return out, repeated

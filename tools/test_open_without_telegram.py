#!/usr/bin/env python3
"""เปิด เติม และปิดเหตุขัดข้องได้โดยไม่ต้องรอโทรเลข (issue #61) · ข้อความแต่งขึ้นทั้งหมด"""

from __future__ import annotations

import json
import pathlib
import sqlite3
import tempfile
import unittest

import daily_report_lines as drl
import init_db
import parse_line_report as plr
import seeded_test_db
import server as srv
from test_repeat_reports import NEXT, NEXT_HEAD, RepeatCase
from test_telegram_and_words import HEAD, KK, KM, KM2, payload

BROKEN = f"1) กม.{KM} คานไม่ลง\n"
FIXED = f"1) กม.{KM} คานไม่ลง แก้ไขแล้ว\n"
DAY3 = "2026-12-27T08:00:00+07:00"
DAY3_HEAD = HEAD.replace("25 ธ.ค.", "27 ธ.ค.")


class NoTelegramCase(RepeatCase):
    def next_day(self, body: str) -> list[dict]:
        return self.daily(body, head=NEXT_HEAD, at=NEXT)

    def day3(self, body: str) -> list[dict]:
        return self.daily(body, head=DAY3_HEAD, at=DAY3)

    def events(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT e.*, g.km FROM gate_event e JOIN gate g ON g.id = e.gate_id ORDER BY e.id")]

    def progress(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM fault_progress ORDER BY id")]

    def basket_rows(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM app_basket ORDER BY id")]

    def gate_id(self, km: str = KM) -> int:
        return self.conn.execute("SELECT id FROM gate WHERE km = ? AND khaeng = ?", (km, KK)).fetchone()[0]

    def gate_status(self, km: str = KM) -> str:
        return self.conn.execute("SELECT gate_status FROM gate WHERE id = ?", (self.gate_id(km),)).fetchone()[0]

    def why(self, p: dict) -> str:
        return payload(p).get("review_reason") or ""

    def web_fault(self, km: str = KM, **cols: object) -> int:
        """เหตุที่คนแขวงแจ้งเองบนเว็บ"""
        row = {
            "gate_id": self.gate_id(km), "report_telegram": None, "reported_at": "2026-12-24", "symptom": "คานไม่ลง", "cause": "กลไกคาน",
            "usability": "ใช้ไม่ได้", "watchkeeper_status": "จัดแล้ว", "repair_status": "รออะไหล่", "source_channel": "web",
            "created_by": "คนแขวง", "created_at": "t0", "updated_by": "คนแขวง", "updated_at": "t0", "account_username": "khonkaen", **cols,
        }
        fid = self.conn.execute(
            f"INSERT INTO fault ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())
        ).lastrowid
        self.conn.execute(
            "INSERT INTO fault_progress (fault_id, repair_status, usability, watchkeeper_status, note, source_channel, recorded_by, recorded_at,"
            " account_username) VALUES (?, ?, ?, ?, 'แจ้งจากเว็บ', 'web', 'คนแขวง', 't0', 'khonkaen')",
            (fid, row["repair_status"], row["usability"], row["watchkeeper_status"]),
        )
        return fid


class TestOpenWithoutTelegram(NoTelegramCase):
    def test_daily_report_opens_the_fault(self) -> None:
        [p] = self.daily(BROKEN)
        self.assertEqual(p["status"], "auto_applied", self.why(p))
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["reported_at"], f["reported_at_from"]), (None, "2026-12-25", "report"))
        self.assertEqual(self.gate_status(), "ชำรุด")
        self.assertEqual([r["related_telegram"] for r in self.progress()], [None])

    def test_message_between_reports_opens_the_fault(self) -> None:
        [p] = self.incident(f"กม.{KM} คานไม่ลง")
        self.assertEqual(p["status"], "auto_applied", self.why(p))
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["reported_at"], f["reported_at_from"]), (None, "2026-12-25", "sent"))

    def test_date_in_the_message_comes_before_the_report_date(self) -> None:
        self.daily(f"1) กม.{KM} คานไม่ลง ชำรุดวันที่ 22 ธ.ค. 69\n")
        [f] = self.faults()
        self.assertEqual((f["reported_at"], f["reported_at_from"]), ("2026-12-22", "message"))

    def test_telegram_date_is_marked(self) -> None:
        self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69\n")
        self.assertEqual([(f["report_telegram"], f["reported_at_from"]) for f in self.faults()], [("กข.04", "telegram")])

    def test_words_instead_of_a_number_are_not_stored(self) -> None:
        for words in ("ยังไม่ได้รับโทรเลข", "รอโทรเลข", "ไม่มีโทรเลข"):
            with self.subTest(words):
                for table in ("app_basket", "fault_progress", "proposal", "fault"):
                    self.conn.execute(f"DELETE FROM {table}")
                self.daily(f"1) กม.{KM} คานไม่ลง {words}\n")
                self.assertEqual([f["report_telegram"] for f in self.faults()], [None])

    def test_theft_of_a_gate_opens(self) -> None:
        self.daily(f"1) กม.{KM} เครื่องกั้นถูกโจรกรรมอุปกรณ์\n")
        self.assertEqual([f["report_telegram"] for f in self.faults()], [None])

    def test_item_under_a_broken_heading_opens(self) -> None:
        self.daily(f"เครื่องกั้นที่ชำรุด\n1. กม.{KM} รออะไหล่\n")
        self.assertEqual(len(self.faults()), 1, [self.why(p) for p in self.pending()])

    def test_basket_has_no_telegram_and_no_telegram_date(self) -> None:
        self.daily(BROKEN)
        [b] = self.basket_rows()
        self.assertEqual((b["action"], b["tg1_from"], b["tg1_no"], b["tg1_date"]), ("open", None, None, None))

    def test_picture_opens_too(self) -> None:
        [p] = self.ocr(open_fault_items=[{"km": KM, "symptom": "คานไม่ลง", "telegram": "", "fault_date": ""}])
        self.assertEqual(p["status"], "auto_applied", self.why(p))
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["reported_at"], f["reported_at_from"]), (None, "2026-12-25", "report"))

    def test_pattern_message_opens_too(self) -> None:
        self.line(f"แจ้งเสีย แขวงขอนแก่น กม.{KM}\nอาการ คานไม่ลง\nสภาพ ใช้ไม่ได้\nจัดคนเฝ้า จัดแล้ว\nโทรเลข รอเลข")
        fs = self.faults()
        self.assertEqual([f["report_telegram"] for f in fs], [None], [(p["status"], self.why(p)) for p in self.proposals()])


class TestUnsureWaitsForAPerson(NoTelegramCase):
    def assertWaits(self, created: list[dict], reason: str = "") -> None:
        self.assertEqual(self.faults(), [])
        self.assertTrue(created)
        for p in created:
            self.assertEqual(p["status"], "pending")
            self.assertTrue(self.why(p) or payload(p).get("reason"), payload(p))
            if reason:
                self.assertIn(reason, self.why(p))

    def test_question_or_guess(self) -> None:
        for words in ("คานไม่ลงหรือไม่", "คานไม่ลงหรือเปล่า", "คานไม่ลงใช่ไหม", "น่าจะคานไม่ลง", "อาจจะชำรุด", "เคยชำรุด", "คานไม่ลง?"):
            with self.subTest(words):
                self.conn.execute("DELETE FROM proposal")
                self.assertWaits(self.incident(f"เครื่องกั้น กม.{KM} {words}"), "ไม่แน่ใจ")

    def test_nothing_says_broken(self) -> None:
        self.assertWaits(self.daily(f"1) กม.{KM} รอดำเนินการ\n"), "ไม่บอกชัดว่าเสีย")
        self.conn.execute("DELETE FROM proposal")
        self.assertWaits(self.incident(f"เครื่องกั้น กม.{KM} ขอเบิกของ"), "ไม่บอกชัดว่าเสีย")

    def test_not_broken(self) -> None:
        for words in ("ไม่ชำรุด", "ไม่ได้เสีย"):
            with self.subTest(words):
                self.conn.execute("DELETE FROM proposal")
                self.assertWaits(self.incident(f"เครื่องกั้น กม.{KM} {words}"))

    def test_other_equipment_at_the_same_km(self) -> None:
        self.assertWaits(self.incident(f"กม.{KM} ประแจขัดข้อง"), "เครื่องกั้น")
        self.conn.execute("DELETE FROM proposal")
        self.assertWaits(self.incident(f"กม.{KM} รางชำรุด"), "เครื่องกั้น")

    def test_gate_is_not_known(self) -> None:
        self.assertWaits(self.daily("1) กม.999+111.00 คานไม่ลง\n"))

    def test_remembered_name_still_needs_a_person(self) -> None:
        srv.remember_gate_alias(self.conn, KK, "บ้านสมมติ", self.gate_id(), actor="t", account_username="t")
        got = self.incident("เครื่องกั้นบ้านสมมติ คานไม่ลง")
        self.assertEqual((self.faults(), [p["status"] for p in got]), ([], ["pending"]))

    def test_switch_is_off(self) -> None:
        self.conn.execute("UPDATE khaeng_setting SET auto_apply_enabled = 0 WHERE khaeng = ?", (KK,))
        self.daily(BROKEN)
        self.assertEqual((self.faults(), len(self.pending())), ([], 1))

    def test_report_date_that_cannot_be_trusted(self) -> None:
        got = self.daily(BROKEN, head=HEAD.replace("25 ธ.ค.", "2 ธ.ค."))
        self.assertWaits(got, "วันที่ของรายงาน")


class TestSameStoryNextDay(NoTelegramCase):
    def test_same_words(self) -> None:
        self.daily(BROKEN)
        before = (len(self.progress()), self.baskets())
        self.next_day(BROKEN)
        self.day3(BROKEN)
        self.assertEqual((len(self.faults()), len(self.progress()), self.baskets(), self.pending()), (1, *before, []))

    def test_same_story_in_other_words(self) -> None:
        self.daily(f"1) กม.{KM} คานลงไม่ขึ้น\n")
        self.next_day(f"1) เครื่องกั้น กม.{KM} คานลงแล้วไม่ขึ้น\n")
        self.assertEqual((len(self.faults()), len(self.progress()), self.pending()), (1, 1, []))

    def test_new_symptom_becomes_progress_once(self) -> None:
        self.daily(BROKEN)
        for send in (self.next_day, self.day3):
            send(f"1) กม.{KM} คานไม่ลง คานหัก\n")
        self.assertEqual(len(self.faults()), 1)
        notes = [r["note"] for r in self.progress()]
        self.assertEqual(len(notes), 2, notes)
        self.assertIn("คานหัก", notes[1])

    def test_unknown_symptom_is_filled_and_undo_restores(self) -> None:
        self.daily(f"1) เครื่องกั้น กม.{KM} ชำรุด\n")
        self.assertEqual(self.faults()[0]["symptom"], "ยังไม่ระบุ")
        [p] = self.next_day(BROKEN)
        self.assertEqual(self.faults()[0]["symptom"], "คานไม่ลง")
        self.undo(p)
        self.assertEqual(self.faults()[0]["symptom"], "ยังไม่ระบุ")


class TestTelegramArrivesLater(NoTelegramCase):
    LATER = f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.24 ธ.ค. 69\n"

    def test_fills_the_same_fault(self) -> None:
        self.daily(BROKEN)
        [p] = self.next_day(self.LATER)
        self.assertEqual(p["status"], "auto_applied", self.why(p))
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["reported_at"], f["reported_at_from"]), ("กข.04", "2026-12-24", "telegram"))
        self.assertEqual([(b["tg1_no"], b["tg1_date"]) for b in self.basket_rows()], [(None, None), ("04", "2026-12-24")])

    def test_number_without_a_date_keeps_the_date(self) -> None:
        self.daily(BROKEN)
        self.next_day(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04\n")
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["reported_at"], f["reported_at_from"]), ("กข.04", "2026-12-25", "report"))

    def test_undo_takes_back_the_telegram_and_the_date(self) -> None:
        self.daily(BROKEN)
        before = self.faults()[0]
        [p] = self.next_day(self.LATER)
        self.undo(p)
        self.assertEqual(self.faults()[0], before)

    def test_telegram_only_message(self) -> None:
        self.daily(BROKEN)
        self.incident(f"เครื่องกั้น กม.{KM} โทรเลข กข.04 ลว.24 ธ.ค. 69", at=NEXT)
        self.assertEqual([f["report_telegram"] for f in self.faults()], ["กข.04"])

    def test_telegram_only_message_without_an_open_fault_waits(self) -> None:
        [p] = self.incident(f"เครื่องกั้น กม.{KM} โทรเลข กข.04 ลว.24 ธ.ค. 69")
        self.assertEqual((self.faults(), p["status"]), ([], "pending"))
        self.assertIn("ไม่มีเหตุที่เปิดค้าง", self.why(p))

    def test_number_already_there_is_kept(self) -> None:
        self.web_fault(report_telegram="กข.01", reported_at="2026-12-20")
        self.next_day(self.LATER)
        self.assertEqual([(f["report_telegram"], f["reported_at"]) for f in self.faults()], [("กข.01", "2026-12-20")])

    def test_date_a_person_typed_is_not_replaced_silently(self) -> None:
        self.web_fault(reported_at="2026-12-20", reported_at_from="web")
        [p] = self.next_day(self.LATER)
        self.assertEqual((p["status"], self.faults()[0]["report_telegram"], self.faults()[0]["reported_at"]), ("pending", None, "2026-12-20"))
        self.assertIn("วันที่", self.why(p))

    def test_old_dash_still_counts_as_missing(self) -> None:
        self.web_fault(report_telegram="—", reported_at="2026-12-24")
        self.next_day(self.LATER)
        self.assertEqual([f["report_telegram"] for f in self.faults()], ["กข.04"])


class TestPersonsValuesAreKept(NoTelegramCase):
    def test_status_a_person_set_is_not_overwritten(self) -> None:
        self.web_fault()
        [p] = self.daily(f"1) กม.{KM} คานไม่ลง รอดำเนินการ\n")
        self.assertEqual((p["status"], self.faults()[0]["repair_status"]), ("pending", "รออะไหล่"))
        self.assertIn("คนแขวง", self.why(p))

    def test_status_the_system_set_moves_on(self) -> None:
        self.daily(BROKEN)
        [p] = self.next_day(f"1) กม.{KM} คานไม่ลง รออะไหล่\n")
        self.assertEqual((p["status"], self.faults()[0]["repair_status"]), ("auto_applied", "รออะไหล่"), self.why(p))


class TestCloseWithoutTelegram(NoTelegramCase):
    def test_closes_and_says_there_is_no_telegram(self) -> None:
        self.daily(BROKEN)
        [p] = self.next_day(FIXED)
        self.assertEqual(p["status"], "auto_applied", self.why(p))
        [f] = self.faults()
        self.assertEqual((f["cancel_telegram"], f["cancelled_at"], f["report_telegram"]), ("ไม่มีข้อมูล", "2026-12-26", None))
        self.assertEqual(self.gate_status(), "ปกติ")
        self.assertEqual((self.basket_rows()[-1]["action"], self.basket_rows()[-1]["tg2_no"]), ("close", None))

    def test_undo_opens_it_again(self) -> None:
        self.daily(BROKEN)
        before = self.faults()[0]
        [p] = self.next_day(FIXED)
        self.undo(p)
        self.assertEqual((self.faults()[0], self.gate_status()), (before, "ชำรุด"))

    def test_not_usable_yet_does_not_close(self) -> None:
        self.daily(BROKEN)
        for words in ("แก้ไขแล้วทดลองใช้งาน ยังไม่คืนดี", "แก้ไขแล้ว แต่ยังใช้งานไม่ได้", "ใช้งานได้ปกติ"):
            with self.subTest(words):
                self.next_day(f"1) กม.{KM} คานไม่ลง {words}\n")
                self.assertEqual(len(self.open_faults()), 1)

    def test_older_report_does_not_close_a_newer_fault(self) -> None:
        self.next_day(BROKEN)
        self.daily(FIXED)
        self.assertEqual(len(self.open_faults()), 1)

    def test_same_fixed_message_sent_again_does_not_close_the_next_fault(self) -> None:
        self.daily(BROKEN)
        self.next_day(FIXED)
        self.incident(f"เครื่องกั้น กม.{KM} คานหัก", at="2026-12-27T07:00:00+07:00")
        self.assertEqual(len(self.open_faults()), 1)
        [p] = self.day3(FIXED)
        self.assertEqual((p["status"], len(self.open_faults())), ("pending", 1))


class TestFixedWithNothingOpen(NoTelegramCase):
    def test_goes_to_the_history_of_the_gate(self) -> None:
        [p] = self.daily(FIXED)
        self.assertEqual(p["status"], "auto_applied", self.why(p))
        self.assertEqual((self.faults(), self.pending(), self.baskets()), ([], [], 0))
        [e] = self.events()
        self.assertEqual((e["km"], e["event_date"], e["date_from"], e["cancel_telegram"]), (KM, "2026-12-25", "report", None))
        self.assertIn("แก้ไขแล้ว", e["detail"])
        self.assertEqual(self.gate_status(), "ปกติ")

    def test_message_between_reports(self) -> None:
        self.incident(f"เครื่องกั้น กม.{KM} แก้ไขแล้ว ใช้งานได้ปกติ")
        self.assertEqual((self.faults(), self.pending(), len(self.events())), ([], [], 1))

    def test_same_words_again_are_recorded_once(self) -> None:
        self.daily(FIXED)
        self.daily(FIXED)
        self.next_day(FIXED)
        self.incident(f"เครื่องกั้น กม.{KM2} แก้ไขแล้ว")
        self.incident(f"เครื่องกั้น กม.{KM2} แก้ไขแล้ว")
        self.assertEqual(([e["km"] for e in self.events()], self.pending()), ([KM, KM2], []))

    def test_undo_removes_it(self) -> None:
        [p] = self.daily(FIXED)
        self.undo(p)
        self.assertEqual(self.events(), [])

    def test_person_confirms_when_the_switch_is_off(self) -> None:
        self.conn.execute("UPDATE khaeng_setting SET auto_apply_enabled = 0 WHERE khaeng = ?", (KK,))
        self.daily(FIXED)
        self.assertEqual(self.events(), [])
        self.review(self.pending()[0])
        self.assertEqual((self.faults(), len(self.events())), ([], 1))

    def test_unsent_message_takes_the_event_away(self) -> None:
        [p] = self.daily(FIXED)
        srv._undo_auto_applied_proposal(self.conn, p["id"], actor="t", account_username="t", session_khaeng=KK, after_status="withdrawn")
        self.assertEqual(self.events(), [])

    def test_bootstrap_carries_the_history(self) -> None:
        self.daily(FIXED)
        self.assertEqual([e["event_date"] for e in srv.build_bootstrap_payload(self.conn)["gate_events"]], ["2026-12-25"])

    def test_two_telegrams_still_make_a_closed_fault(self) -> None:
        self.daily(f"1) กม.{KM} คานไม่ลง โทรเลขแจ้ง กข.04 ลว.23 ธ.ค. 69 โทรเลขยกเลิก กข.05 ลว.24 ธ.ค. 69\n")
        self.assertEqual((len(self.faults()), self.events()), (1, []))


class TestBrokenAgainAfterClosing(NoTelegramCase):
    def setUp(self) -> None:
        super().setUp()
        self.daily(BROKEN)
        self.next_day(FIXED)

    def test_older_report_changes_nothing(self) -> None:
        self.daily(BROKEN)
        self.assertEqual((len(self.faults()), self.pending()), (1, []))

    def test_new_words_on_a_later_day_open_a_new_fault(self) -> None:
        self.day3(f"1) กม.{KM} คานหัก\n")
        self.assertEqual((len(self.faults()), len(self.open_faults())), (2, 1))

    def test_same_words_on_a_later_day_wait(self) -> None:
        [p] = self.day3(BROKEN)
        self.assertEqual((p["status"], len(self.open_faults())), ("pending", 0))
        self.assertIn("ปิดแล้ว", self.why(p))

    def test_other_words_on_the_closing_day_wait(self) -> None:
        [p] = self.incident(f"เครื่องกั้น กม.{KM} คานหัก", at=NEXT)
        self.assertEqual((p["status"], len(self.open_faults())), ("pending", 0))


class TestItemsAlreadyInTheQueue(NoTelegramCase):
    def old_item(self, **changed: object) -> dict:
        """รายการที่ค้างในคิวก่อนมีกติกาใหม่"""
        data = {
            "match": {"method": "km_exact"}, "km": KM, "symptom": "คานไม่ลง", "cause": "ไม่ทราบสาเหตุ", "usability": "ใช้ไม่ได้",
            "watchkeeper_status": "ยังไม่ระบุ", "repair_status": "รอดำเนินการ", "report_telegram": "—", "reported_at": "20 ธ.ค. 69",
            "is_closed_today": False, "note": "อ่านจากรายงานประจำวัน", "raw_text": f"กม.{KM} คานไม่ลง", **changed,
        }
        mid = self._message("รายงานเก่า", "daily_report", "2026-12-20T08:00:00+07:00")
        pid = self.conn.execute(
            "INSERT INTO proposal (line_message_id, khaeng_name, source_kind, proposal_kind, gate_id, raw_km, km_match_status, km_diff_meters,"
            " proposed_payload_json, status) VALUES (?, ?, 'line', 'open_fault', ?, ?, 'จับคู่ได้', 0, ?, 'pending')",
            (mid, KK, self.gate_id(), KM, json.dumps(data, ensure_ascii=False)),
        ).lastrowid
        return dict(self.conn.execute("SELECT * FROM proposal WHERE id = ?", (pid,)).fetchone())

    def test_starting_the_server_opens_nothing(self) -> None:
        old = self.old_item()
        self.conn.commit()
        for _ in range(2):
            self.ctx.ensure_db()
        self.assertEqual((self.faults(), self.pending()), ([], [old]))

    def test_a_new_report_opens_and_the_old_item_stays(self) -> None:
        old = self.old_item()
        self.daily(BROKEN)
        self.assertEqual((len(self.open_faults()), self.pending()), (1, [old]))

    def test_confirming_the_old_item_joins_the_open_fault(self) -> None:
        old = self.old_item()
        self.daily(BROKEN)
        self.review(old)
        [f] = self.faults()
        self.assertEqual((f["cancel_telegram"], f["reported_at"], self.pending()), (None, "2026-12-20", []))
        self.assertEqual(self.proposals()[0]["fault_id"], f["id"])

    def test_old_item_does_not_put_old_values_back(self) -> None:
        old = self.old_item()
        self.web_fault(cause="กลไกคาน")
        self.review(old)
        [f] = self.faults()
        self.assertEqual((f["repair_status"], f["watchkeeper_status"], f["cause"], f["reported_at"]), ("รออะไหล่", "จัดแล้ว", "กลไกคาน", "2026-12-24"))

    def test_confirming_after_the_fault_was_closed_is_refused(self) -> None:
        old = self.old_item()
        self.daily(BROKEN)
        self.next_day(FIXED)
        with self.assertRaises(srv._ApiError) as e:
            self.review(old)
        self.assertIn("ปิดไปแล้ว", e.exception.message)
        self.assertEqual(len(self.faults()), 1)

    def test_confirming_when_nothing_else_happened_opens(self) -> None:
        self.review(self.old_item())
        self.assertEqual([(f["report_telegram"], f["reported_at"]) for f in self.faults()], [(None, "2026-12-20")])

    def test_old_fixed_item_does_not_close_a_newer_fault(self) -> None:
        old = self.old_item(is_closed_today=True, cancelled_at="20 ธ.ค. 69", repair_status="แก้ไขแล้ว")
        self.daily(BROKEN)
        self.review(old)
        self.assertEqual((len(self.faults()), len(self.open_faults()), len(self.events())), (1, 1, 1))


class MigrationCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = pathlib.Path(tmp.name) / "old.db"
        seeded_test_db.copy_to(self.path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)

    def make_old(self) -> None:
        """ถอยตาราง fault กลับเป็นแบบก่อน #61: บังคับมีโทรเลข"""
        c = self.conn
        c.execute("PRAGMA foreign_keys = OFF")
        c.execute("DROP TABLE IF EXISTS gate_event")
        ddl = c.execute("SELECT sql FROM sqlite_master WHERE name = 'fault'").fetchone()[0]
        ddl = ddl.replace("report_telegram TEXT,", "report_telegram TEXT NOT NULL,", 1)
        ddl = "\n".join(ln for ln in ddl.splitlines() if "reported_at_from" not in ln)
        ddl = ddl.replace("auto_applied INTEGER NOT NULL DEFAULT 0,", "auto_applied INTEGER NOT NULL DEFAULT 0")
        self.assertIn("report_telegram TEXT NOT NULL", ddl)
        extra = [r[0] for r in c.execute("SELECT sql FROM sqlite_master WHERE tbl_name = 'fault' AND type IN ('index', 'trigger') AND sql IS NOT NULL")]
        c.execute("UPDATE fault SET report_telegram = '—' WHERE report_telegram IS NULL")
        c.execute("PRAGMA legacy_alter_table = ON")  # ตารางอื่นยังต้องอ้างชื่อ fault
        c.execute("ALTER TABLE fault RENAME TO fault_now")
        for r in c.execute("SELECT name FROM sqlite_master WHERE tbl_name = 'fault_now' AND type = 'index' AND sql IS NOT NULL").fetchall():
            c.execute(f"DROP INDEX {r[0]}")
        c.execute(ddl)
        cols = ", ".join(r[1] for r in c.execute("PRAGMA table_info(fault)"))
        c.execute(f"INSERT INTO fault ({cols}) SELECT {cols} FROM fault_now")
        c.execute("DROP TABLE fault_now")
        c.execute("PRAGMA legacy_alter_table = OFF")
        for sql in extra:
            c.execute(sql)
        c.execute("UPDATE sqlite_sequence SET seq = 777 WHERE name = 'fault'")
        c.commit()
        c.execute("PRAGMA foreign_keys = ON")

    def rows(self, table: str = "fault") -> list[dict]:
        return [dict(r) for r in self.conn.execute(f"SELECT * FROM {table} ORDER BY id")]

    def nullable(self) -> bool:
        return not next(r[3] for r in self.conn.execute("PRAGMA table_info(fault)") if r[1] == "report_telegram")


class TestMigration(MigrationCase):
    def setUp(self) -> None:
        super().setUp()
        self.make_old()

    def test_keeps_every_row_and_can_run_again(self) -> None:
        self.assertFalse(self.nullable())
        before, prog, props = self.rows(), self.rows("fault_progress"), self.rows("proposal")
        self.assertIn("—", [f["report_telegram"] for f in before])
        indexes = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE tbl_name = 'fault' AND type = 'index'")}
        for _ in range(3):
            init_db.migrate_db(self.conn)
            self.assertTrue(self.nullable())
            self.assertEqual([{k: v for k, v in f.items() if k != "reported_at_from"} for f in self.rows()], before)
            self.assertEqual((self.rows("fault_progress"), self.rows("proposal")), (prog, props))
        self.assertEqual({f["reported_at_from"] for f in self.rows()}, {None})
        self.assertEqual({r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE tbl_name = 'fault' AND type = 'index'")}, indexes)
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_numbers_of_deleted_faults_are_not_used_again(self) -> None:
        init_db.migrate_db(self.conn)
        self.assertEqual(self.conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'fault'").fetchall()[0][0], 777)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sqlite_sequence WHERE name = 'fault'").fetchone()[0], 1)

    def test_still_one_open_fault_per_gate(self) -> None:
        init_db.migrate_db(self.conn)
        gid = self.conn.execute("SELECT gate_id FROM fault WHERE cancel_telegram IS NULL").fetchone()[0]
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO fault (gate_id, reported_at, symptom, cause, usability, watchkeeper_status, repair_status, source_channel,"
                " created_by, created_at, updated_by, updated_at) VALUES (?, 'd', 's', 'c', 'u', 'w', 'r', 'web', 'x', 'x', 'x', 'x')", (gid,))

    def test_failure_leaves_the_old_table(self) -> None:
        before = self.rows()
        self.conn.execute("CREATE TABLE fault_new (x)")
        self.conn.commit()
        with self.assertRaises(sqlite3.OperationalError):
            init_db.migrate_db(self.conn)
        self.assertEqual((self.nullable(), self.rows()), (False, before))


class TestMigrationWithTime(MigrationCase):
    """ช่องเวลากับตารางที่ไม่บังคับโทรเลขมาคนละรอบ ฐานจึงค้างอยู่ตรงกลางแบบไหนก็ได้"""

    TIMES = ("reported_time", "cancelled_time")

    def drop_times(self) -> None:
        for col in self.TIMES:
            self.conn.execute(f"ALTER TABLE fault DROP COLUMN {col}")
        self.conn.commit()

    def fill_times(self) -> None:
        self.conn.execute("UPDATE fault SET reported_time = printf('%02d:05', id % 24)")
        self.conn.execute("UPDATE fault SET cancelled_time = '23:59' WHERE cancel_telegram IS NOT NULL")
        self.conn.commit()

    def start_server_twice(self) -> None:
        """ทุกแถวเดิมต้องเหมือนเดิมทุกช่อง และโครงสร้างต้องครบเหมือนกันไม่ว่ามาจากฐานแบบไหน"""
        tables = [r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        count = {t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
        before, progress = self.rows(), self.rows("fault_progress")
        self.assertTrue(before)
        for _ in range(2):
            srv.AppContext(db_path=self.path, images_dir=self.path.parent / "img", channel_secret="x", internal_secret="y")
            after = self.rows()
            self.assertEqual([{k: v for k, v in f.items() if k in before[0]} for f in after], before)
            added = {"reported_at_from", *self.TIMES} - set(before[0])
            self.assertEqual({f[k] for f in after for k in added}, {None} if added else set())
            self.assertEqual(self.rows("fault_progress"), progress)
            self.assertEqual({t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}, count)
            self.assertTrue(self.nullable())
            self.assertLessEqual({"reported_at_from", *self.TIMES}, set(after[0]))
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM gate_event").fetchone()[0], 0)
            self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_before_both(self) -> None:
        self.make_old()
        self.drop_times()
        self.assertFalse(self.nullable())
        self.start_server_twice()

    def test_no_telegram_rule_first_then_time(self) -> None:
        self.drop_times()
        self.assertTrue(self.nullable())
        self.start_server_twice()

    def test_time_first_then_no_telegram_rule(self) -> None:
        self.make_old()
        self.fill_times()
        self.assertFalse(self.nullable())
        self.start_server_twice()
        self.assertTrue(all(f["reported_time"] for f in self.rows()))

    def test_time_columns_added_last_survive_the_rebuild(self) -> None:
        """ฐานจริงได้ช่องเวลาจาก ALTER TABLE จึงอยู่ท้ายตาราง ไม่ใช่กลางตารางแบบฐานสร้างใหม่"""
        self.make_old()
        self.drop_times()
        for col in self.TIMES:
            self.conn.execute(f"ALTER TABLE fault ADD COLUMN {col} TEXT")
        self.fill_times()
        self.start_server_twice()

    def test_already_up_to_date(self) -> None:
        self.fill_times()
        self.start_server_twice()


class TestTimeFollowsTheReportedDay(NoTelegramCase):
    """เวลาที่ชำรุดเป็นของวันแจ้ง วันเปลี่ยนเมื่อไรเวลาเดิมใช้ต่อไม่ได้ ไม่ว่าวันเปลี่ยนจากทางไหน"""

    def day_time(self) -> tuple:
        [f] = self.faults()
        return f["reported_at"], f["reported_time"]

    def test_telegram_from_line(self) -> None:
        self.daily(BROKEN)
        self.conn.execute("UPDATE fault SET reported_time = '09:05'")
        before = self.faults()[0]
        [p] = self.next_day(TestTelegramArrivesLater.LATER)
        self.assertEqual(self.day_time(), ("2026-12-24", None))
        self.undo(p)
        self.assertEqual(self.faults()[0], before)

    def test_telegram_of_the_same_day(self) -> None:
        self.daily(BROKEN)
        self.conn.execute("UPDATE fault SET reported_at = '2026-12-24', reported_time = '09:05'")
        self.next_day(TestTelegramArrivesLater.LATER)
        self.assertEqual(self.faults()[0]["report_telegram"], "กข.04")
        self.assertEqual(self.day_time(), ("2026-12-24", "09:05"))

    def test_item_from_the_queue(self) -> None:
        old = TestItemsAlreadyInTheQueue.old_item(self)
        self.daily(BROKEN)
        self.conn.execute("UPDATE fault SET reported_time = '09:05'")
        self.review(old)
        self.assertEqual(self.day_time(), ("2026-12-20", None))


class TestShortPatternMessages(NoTelegramCase):
    """ข้อความแพทเทิร์นที่กรอกไม่ครบ: รู้เครื่องและชัดแล้วต้องไม่ค้างในคิว ช่องที่ขาดขึ้นว่ายังไม่ระบุ"""

    BROKEN = f"แจ้งเสีย แขวงขอนแก่น กม.{KM}\nอาการ คานไม่ลง"
    FIXED = f"แจ้งใช้ได้ แขวงขอนแก่น กม.{KM}\nการซ่อม เปลี่ยนฟิวส์"

    def test_missing_fields_are_shown_as_unknown(self) -> None:
        self.line(self.BROKEN)
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["usability"], f["watchkeeper_status"]), (None, "ยังไม่ระบุ", "ยังไม่ระบุ"))

    def test_unanswered_question_does_not_hold_the_fault(self) -> None:
        self.ctx._custom_sender = lambda *a: "captured"
        self.line(self.BROKEN)
        self.assertEqual(self.faults(), [])  # กำลังถามกลับ
        self.assertEqual(srv.expire_line_asks(self.conn, "2026-12-25T23:00:00+07:00"), 1)
        self.assertEqual([f["symptom"] for f in self.faults()], ["คานไม่ลง"])

    def test_unknown_choice_waits_for_a_person(self) -> None:
        self.line(self.BROKEN + "\nสภาพ พอไหวมั้ง")
        self.assertEqual((self.faults(), len(self.proposals())), ([], 1))

    def test_unknown_gate_waits_for_a_person(self) -> None:
        self.line("แจ้งเสีย แขวงขอนแก่น กม.999+999\nอาการ คานไม่ลง")
        self.assertEqual(self.faults(), [])

    def test_fixed_without_telegram(self) -> None:
        self.ctx._custom_sender = lambda *a: "captured"
        self.line(self.FIXED)  # ไม่มีเหตุเปิด ไม่ต้องถามหาโทรเลข
        self.assertEqual((self.faults(), len(self.events())), ([], 1))

    def test_fixed_without_telegram_closes_after_asking(self) -> None:
        self.daily(f"1) กม.{KM} คานไม่ลง\n", at="2026-12-25T06:00:00+07:00")
        self.ctx._custom_sender = lambda *a: "captured"
        self.line(self.FIXED)
        self.assertIsNone(self.faults()[0]["cancel_telegram"])
        srv.expire_line_asks(self.conn, "2026-12-25T23:00:00+07:00")
        [f] = self.faults()
        self.assertEqual((f["cancel_telegram"], f["cancelled_at"], f["repair_detail"]), ("ไม่มีข้อมูล", "2026-12-25", "เปลี่ยนฟิวส์"))

    def test_fixed_but_text_says_not_usable(self) -> None:
        self.daily(f"1) กม.{KM} คานไม่ลง\n", at="2026-12-25T06:00:00+07:00")
        self.line(self.FIXED + "\nหมายเหตุ ยังใช้งานไม่ได้")
        self.assertIsNone(self.faults()[0]["cancel_telegram"])


class TestNotAReport(NoTelegramCase):
    def test_talk_about_breaking_is_not_a_fault(self) -> None:
        for said in ("ถ้าเสียให้โทรแจ้ง", "หากชำรุดแจ้งด้วย", "ป้องกันการชำรุด", "ซ้อมกรณีคานไม่ลง"):
            with self.subTest(said):
                self.assertTrue(drl.broken_doubt(f"เครื่องกั้น กม.{KM} {said}", whole=f"เครื่องกั้น กม.{KM} {said}"))
        self.assertEqual(drl.broken_doubt("คานไม่ลง หากฝนตก", headed=True), "")

    def test_usable_under_the_broken_heading_waits(self) -> None:
        self.daily(f"1) กม.{KM} ใช้งานได้ปกติ\n")
        self.assertEqual(self.faults(), [])


class TestSectionedReport(NoTelegramCase):
    """รายงานสถานการณ์ที่แยกส่วน เครื่องที่ยังรอแก้มาก่อน แล้วตามด้วยส่วน "แก้ไขแล้ว" (ข้อความแต่งขึ้น)"""

    FIXED_KMS = ("155+833.85", "161+983.70", "165+314.00")
    AT_MS = 1798246800000  # 26 ธ.ค. 2569 08:00 น.

    def report(self, state: str = "รอดำเนินการแก้ไข", fixed: tuple[str, ...] = FIXED_KMS[:1], mark: str = ".") -> str:
        items = "".join(
            f"{i}{mark} เครื่องกั้นฯ กม.{km} (ข.1) (คานหักงอ)\n   - แจ้งขัดข้องเวลา 16.35 น.\n"
            "   - ดำเนินการแก้ไข เวลา 16.40 น.\n   - คืนดี เวลา 19.40 น.\n"
            for i, km in enumerate(fixed, 1)
        )
        return (
            "แขวงบำรุงรักษาอาณัติสัญญาณขอนแก่น\nรายงานสถานการณ์\nวันที่ 26 ธันวาคม 2569\n\n"
            f"ข.1 จำนวน 96 แห่ง  สถานะ  ใช้งานปกติ 95 แห่ง {state} 1 แห่ง\n   - กม.{KM} {state}\n\n"
            "ในส่วนระบบอาณัติสัญญาณและเครื่องกั้นถนนฯ ขัดข้อง\nณ วันที่ 25 ธันวาคม 2569 มีรายละเอียดดังนี้\n\n"
            f"เครื่องกั้นถนนฯ ขัดข้องได้รับการแก้ไขแล้วมีจำนวน {len(fixed)} เครื่อง\n{items}\n"
            "ระบบอาณัติสัญญาณ ขัดข้องได้รับการแก้ไขแล้วมีจำนวน 0 แห่ง\n"
        )

    def check(self, fixed: tuple[str, ...]) -> None:
        self.assertEqual([(f["km"], f["cancel_telegram"], f["reported_at"]) for f in self.faults()], [(KM, None, "2026-12-26")])
        events = self.events()
        self.assertEqual([(e["km"], e["event_date"]) for e in events], [(km, "2026-12-25") for km in fixed])
        for e in events:
            self.assertIn(e["km"], e["detail"])
            self.assertIn("คืนดี", e["detail"])
            for other in ("รายงานสถานการณ์", "จำนวน", KM, *(set(self.FIXED_KMS) - {e["km"]})):
                self.assertNotIn(other, e["detail"])
        self.assertEqual([p for p in self.proposals() if p["status"] == "pending"], [])

    def test_waiting_gate_is_broken_and_the_next_section_is_fixed(self) -> None:
        for state in ("รอดำเนินการแก้ไข", "อยู่ระหว่างดำเนินการแก้ไข"):
            for n in (0, 1, 3):
                for mark in (".", ")"):
                    with self.subTest(state=state, fixed=n, mark=mark):
                        self.doCleanups()
                        self.setUp()
                        self.line(self.report(state, self.FIXED_KMS[:n], mark), at_ms=self.AT_MS)
                        self.check(self.FIXED_KMS[:n])

    def test_open_fault_of_the_waiting_gate_stays_open(self) -> None:
        self.web_fault()
        self.line(self.report(), at_ms=self.AT_MS)
        self.assertEqual([(f["km"], f["cancel_telegram"]) for f in self.faults()], [(KM, None)])

    def test_open_fault_of_the_fixed_gate_is_closed_on_that_day(self) -> None:
        km = self.FIXED_KMS[0]
        self.web_fault(km)
        self.line(self.report(), at_ms=self.AT_MS)
        self.assertEqual([(f["km"], f["cancelled_at"]) for f in self.faults() if f["cancel_telegram"]], [(km, "2026-12-25")])

    def test_sending_again_adds_nothing(self) -> None:
        self.line(self.report(), self.report(), at_ms=self.AT_MS)
        self.check(self.FIXED_KMS[:1])

    def test_switch_is_off(self) -> None:
        self.conn.execute("UPDATE khaeng_setting SET auto_apply_enabled = 0 WHERE khaeng = ?", (KK,))
        self.line(self.report(), at_ms=self.AT_MS)
        self.assertEqual((self.faults(), self.events()), ([], []))
        self.assertEqual({p["raw_km"]: payload(p)["is_closed_today"] for p in self.proposals()}, {KM: False, self.FIXED_KMS[0]: True})


class TestWaitingAndFixedInOneText(NoTelegramCase):
    """กันพลาด: ข้อความของเครื่องเดียวมีทั้งยังรอแก้และแก้ไขแล้ว ระบบไม่ตัดสินเอง"""

    def waits(self) -> None:
        self.assertEqual(self.events(), [])
        self.assertTrue(all(f["cancel_telegram"] is None for f in self.faults()))
        [p] = [p for p in self.proposals() if p["status"] == "pending"]
        self.assertIn("รอหรือกำลังแก้ไข", self.why(p))

    def test_nothing_open(self) -> None:
        for said in ("รอดำเนินการแก้ไข", "อยู่ระหว่างดำเนินการแก้ไข", "กำลังแก้ไข", "รออะไหล่"):
            with self.subTest(said):
                self.doCleanups()
                self.setUp()
                self.line(f"แขวงขอนแก่น กม.{KM} คานไม่ลง {said}\nรายการอื่นได้รับการแก้ไขแล้ว")
                self.waits()

    def test_fault_open(self) -> None:
        self.web_fault()
        self.line(f"แขวงขอนแก่น กม.{KM} คานไม่ลง รอดำเนินการแก้ไข\nรายการอื่นได้รับการแก้ไขแล้ว")
        self.waits()

    def test_pattern_message(self) -> None:
        self.web_fault()
        self.line(f"แจ้งใช้ได้ แขวงขอนแก่น กม.{KM}\nการซ่อม รออะไหล่")
        self.waits()

    def test_picture(self) -> None:
        for data in (
            {"resolved_items": [{"km": KM, "symptom_or_cause": "คานไม่ลง รอดำเนินการแก้ไข"}]},
            {"open_fault_items": [{"km": KM, "symptom": "คานไม่ลง", "repair_status": "แก้ไขแล้ว", "note": "รออะไหล่"}]},
        ):
            with self.subTest(data):
                self.doCleanups()
                self.setUp()
                self.ocr(**data)
                self.waits()

    def test_times_of_a_finished_repair_do_not_wait(self) -> None:
        self.line(f"แขวงขอนแก่น กม.{KM} คานหักงอ แจ้งขัดข้องเวลา 16.35 น. ดำเนินการแก้ไข เวลา 16.40 น. คืนดี เวลา 19.40 น.")
        self.assertEqual((self.faults(), len(self.events())), ([], 1))


class TestClosingDateAfterTheTime(NoTelegramCase):
    """โทรเลขยกเลิกที่เขียนเวลาก่อนวันที่ เช่น "คืนดี กข.5 10.30น.23 ธ.ค.69" วันปิดคือวันในข้อความ ไม่ใช่วันของรายงาน"""

    def test_fault_is_closed_on_the_day_in_the_text(self) -> None:
        for said in (
            "แก้ไขแล้ว 22/12/69  คืนดี กข.5 10.30น.23 ธ.ค.69",
            "แก้ไขแล้ว คืนดี ท.นสน.กข.5 เวลา10.30น.ลว.23 ธ.ค.69",
            "แก้ไขแล้ว กข.5 เวลา 10.30 น. วันที่ 23 ธ.ค. 69",
            "แก้ไขแล้ว กข.5 ลว.23 ธ.ค. 69 เวลา 10.30 น.",
        ):
            with self.subTest(said):
                self.doCleanups()
                self.setUp()
                self.web_fault(report_telegram="กข.4", reported_at="2026-12-22")
                self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.4 {said}\n")
                [f] = self.faults()
                self.assertIn("กข.5", f["cancel_telegram"] or "")
                self.assertEqual(f["cancelled_at"], "2026-12-23")

    def test_far_or_impossible_day_waits_for_a_person(self) -> None:
        for day in ("31 พ.ย. 69", "29 ธ.ค. 69"):
            with self.subTest(day):
                self.doCleanups()
                self.setUp()
                self.web_fault(report_telegram="กข.4", reported_at="2026-12-22")
                [p] = self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.4 แก้ไขแล้ว คืนดี กข.5 10.30 น. {day}\n")
                self.assertEqual((p["status"], self.faults()[0]["cancel_telegram"]), ("pending", None), self.why(p))

    def test_both_telegrams_keep_their_own_day(self) -> None:
        t = plr.read_telegrams("โทรเลข กข.4 17.30 น. ลว.22 ธ.ค.69  แก้ไขแล้ว กข.5 เวลา 10.30น.ลว. 23/12/69", "2026-12-25")
        self.assertEqual((t.report, t.report_date, t.cancel, t.cancel_date), ("กข.4", "22 ธ.ค. 69", "กข.5", "23 ธ.ค. 69"))

    def test_report_telegram_does_not_take_that_day(self) -> None:
        t = plr.read_telegrams("โทรเลข กข.4 เวลา 09.00 น. วันที่ 23 ธ.ค. 69 แก้ไขแล้ว", "2026-12-25")
        self.assertEqual((t.report, t.report_date), ("กข.4", ""))


class TestSameGateInTheFixedSection(NoTelegramCase):
    def test_still_on_trial_belongs_to_the_open_fault(self) -> None:
        tel = "โทรเลข พอ.13 ลว.24 ธ.ค. 69"
        for opened_with in ("อง.13", "พอ.13"):
            with self.subTest(opened_with):
                self.doCleanups()
                self.setUp()
                self.web_fault(report_telegram=opened_with)
                self.daily(
                    f"เครื่องกั้นชำรุด\n- กม.{KM} คานไม่ลง {tel} กำลังดำเนินการแก้ไข\n"
                    f"รายการที่แก้ไขแล้ว\n- กม.{KM} คานไม่ลง {tel} แก้ไขแล้วทดลองใช้งาน ยังไม่คืนดี\n"
                )
                [f] = self.faults()
                self.assertEqual((f["report_telegram"], f["cancel_telegram"], f["repair_status"]), (opened_with, None, "กำลังดำเนินการ"))
                self.assertTrue(all(p["gate_id"] == f["gate_id"] and p["fault_id"] == f["id"] for p in self.proposals()))


class TestNumberOrNothing(unittest.TestCase):
    def test_only_real_numbers_are_kept(self) -> None:
        for raw in (None, "", "—", "-", "จากรายงาน LINE", "ไม่มีข้อมูล", "รอโทรเลข", "ยังไม่ได้รับ", "25 ธ.ค. 69"):
            with self.subTest(raw):
                self.assertIsNone(plr.telegram_or_none(raw))
        self.assertEqual(plr.telegram_or_none(" กข.04 "), "กข.04")


if __name__ == "__main__":
    unittest.main()

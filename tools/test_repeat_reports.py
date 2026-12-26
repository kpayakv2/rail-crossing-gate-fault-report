#!/usr/bin/env python3
"""ส่งรายงานซ้ำต้องไม่เกิดเหตุซ้ำ แต่เครื่องเดิมที่เสียใหม่จริงต้องเปิดเหตุใหม่ได้ (issue #63) · ข้อความแต่งขึ้นทั้งหมด"""

from __future__ import annotations

import json
import unittest

import server as srv
from test_telegram_and_words import AT, HEAD, KK, KM, KM2, TWO, DbCase, payload

NEXT = "2026-12-26T08:00:00+07:00"
NEXT_HEAD = HEAD.replace("25 ธ.ค.", "26 ธ.ค.")
OPEN = f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69\n"
CLOSED = f"1) กม.{KM} {TWO}\n"
NEW = f"2) กม.{KM} คานหัก โทรเลข กข.09 ลว.25 ธ.ค. 69\n"


class RepeatCase(DbCase):
    def baskets(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM app_basket").fetchone()[0]

    def pending(self) -> list[dict]:
        return [p for p in self.proposals() if p["status"] == "pending"]

    def open_faults(self) -> list[dict]:
        return [f for f in self.faults() if f["cancel_telegram"] is None]

    def review(self, prop: dict, action: str = "confirm", **edits: object) -> None:
        srv._apply_proposal_review(
            self.conn, prop["id"], action=action, actor="ผู้ทดสอบ", account_username="t", session_khaeng=KK, edits=edits
        )

    def undo(self, prop: dict) -> None:
        srv._undo_auto_applied_proposal(self.conn, prop["id"], actor="ผู้ทดสอบ", account_username="t", session_khaeng=KK, after_status="dismissed")

    def ocr(self, at: str = AT, **data: object) -> list[dict]:
        obj = {"is_daily_report": True, "image_category": "daily_report", "khaeng_name": KK, "report_date": "25 ธ.ค. 69", **data}
        mid = self._message("[รูปรายงาน]", "daily_report", at)
        return srv._generate_and_store_ocr_proposals(
            self.conn, line_message_id=mid, line_image_id=None, image_set_id=None, ocr_obj=obj, received_at=at
        )["created_proposals"]


class TestSameReportAgain(RepeatCase):
    def assertStable(self, send, times: int = 3) -> None:
        send()
        first = (len(self.faults()), self.baskets(), len(self.pending()))
        for _ in range(times - 1):
            send()
        self.assertEqual((len(self.faults()), self.baskets(), len(self.pending())), first)

    def test_closed_fault_three_times(self) -> None:
        self.assertStable(lambda: self.daily(CLOSED))
        self.assertEqual(len(self.faults()), 1)

    def test_open_and_closed_three_times(self) -> None:
        self.assertStable(lambda: self.daily(CLOSED + f"2) กม.{KM2} คานไม่ลง โทรเลข กข.06 ลว.24 ธ.ค. 69\n"))
        self.assertEqual(len(self.faults()), 2)

    def test_fault_opened_earlier_then_closed_report_repeats(self) -> None:
        self.daily(OPEN)
        self.assertStable(lambda: self.daily(CLOSED))
        self.assertEqual(len(self.faults()), 1)

    def test_next_day_report_still_mentions_the_closed_fault(self) -> None:
        self.daily(CLOSED)
        before = self.baskets()
        self.daily(CLOSED, head=NEXT_HEAD, at=NEXT)
        self.assertEqual((len(self.faults()), self.baskets(), self.pending()), (1, before, []))

    def test_closed_fault_worded_differently(self) -> None:
        self.daily(CLOSED)
        self.daily(f"1) กม.{KM} คานลงไม่ขึ้น โทรเลขแจ้ง กข. 4 ลว.23/12/69 โทรเลขยกเลิก กข. 5 ลว.24/12/69\n", head=NEXT_HEAD, at=NEXT)
        self.assertEqual((len(self.faults()), self.pending()), (1, []))

    def test_only_cancel_telegram_is_repeated(self) -> None:
        self.daily(CLOSED)
        self.daily(f"1) กม.{KM} แก้ไขแล้ว โทรเลขยกเลิก กข.05 ลว.24 ธ.ค. 69\n", head=NEXT_HEAD, at=NEXT)
        self.assertEqual((len(self.faults()), self.pending()), (1, []))

    def test_closed_without_telegram_confirmed_by_person_then_repeated(self) -> None:
        line = f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 แก้ไขแล้ว\n"
        self.daily(line)
        self.review(self.pending()[0])
        self.daily(line, head=NEXT_HEAD, at=NEXT)
        self.assertEqual((len(self.faults()), self.pending()), (1, []))

    def test_image_three_times(self) -> None:
        item = {"km": KM, "symptom_or_cause": "คานไม่ลง", "open_telegram": "กข.04", "open_date": "23 ธ.ค. 69",
                "close_telegram": "กข.05", "close_date": "24 ธ.ค. 69"}
        self.assertStable(lambda: self.ocr(resolved_items=[item]))
        self.assertEqual(len(self.faults()), 1)

    def test_image_with_unlisted_cause_does_not_add_progress_every_time(self) -> None:
        self.daily(OPEN)
        item = {"km": KM, "symptom": "คานไม่ลง", "cause": "สายพานสมมติขาด", "telegram": "กข.04", "fault_date": "23 ธ.ค. 69"}
        self.assertStable(lambda: self.ocr(open_fault_items=[item]))

    def test_org_starting_with_a_vowel(self) -> None:
        for org in ("โอ.", "าญ."):
            with self.subTest(org):
                for table in ("app_basket", "fault_progress", "proposal", "fault"):
                    self.conn.execute(f"DELETE FROM {table}")
                self.assertStable(lambda: self.daily(CLOSED.replace("กข.", org)))
                self.daily(NEW.replace("กข.", org), head=NEXT_HEAD, at=NEXT)
                got = [(f["report_telegram"], f["cancel_telegram"]) for f in self.faults()]
                self.assertEqual(got, [(f"{org}04", f"{org}05"), (f"{org}09", None)])
                self.assertEqual(self.pending(), [])

    def test_fixed_date_after_detail_three_times(self) -> None:
        self.daily(OPEN)
        line = f"1) กม.{KM} คานไม่ลง แก้ไขแล้ว เปลี่ยนฟิวส์ เวลา 13.30 น. วันที่ 24 ธ.ค.69 ไม่มีโทรเลข\n"
        self.assertStable(lambda: self.daily(line))
        self.assertEqual((len(self.faults()), self.pending()), (1, []))

    def test_long_standing_fault_closed_then_repeated(self) -> None:
        self.daily(OPEN)
        self.conn.execute("UPDATE fault SET reported_at = '2025-06-10'")
        line = f"1) กม.{KM} {TWO}\n".replace("23 ธ.ค. 69", "10 มิ.ย. 68")
        self.assertStable(lambda: self.daily(line))
        self.assertEqual([f["cancel_telegram"] for f in self.faults()], ["กข.05"])

    def test_text_then_image_of_the_same_closed_fault(self) -> None:
        self.daily(CLOSED)
        self.ocr(resolved_items=[{"km": KM, "symptom_or_cause": "คานไม่ลง", "open_telegram": "กข.04", "open_date": "23 ธ.ค. 69",
                                  "close_telegram": "กข.05", "close_date": "24 ธ.ค. 69"}])
        self.assertEqual((len(self.faults()), self.pending()), (1, []))


class TestStaleAndNew(RepeatCase):
    def test_old_report_after_close_does_not_reopen(self) -> None:
        self.daily(CLOSED)
        self.daily(OPEN, head=HEAD.replace("25 ธ.ค.", "24 ธ.ค."))
        self.assertEqual((len(self.faults()), self.pending()), (1, []))

    def test_later_report_says_closed_fault_is_still_open(self) -> None:
        self.daily(CLOSED)
        self.daily(OPEN, head=NEXT_HEAD, at=NEXT)
        self.assertEqual(len(self.faults()), 1)
        self.assertEqual(len(self.pending()), 1)
        self.assertIn("ปิดแล้ว", payload(self.pending()[0])["review_reason"])

    def test_new_telegram_opens_a_new_fault(self) -> None:
        self.daily(CLOSED)
        self.daily(NEW, head=NEXT_HEAD, at=NEXT)
        self.assertEqual([f["report_telegram"] for f in self.open_faults()], ["กข.09"])
        self.assertEqual(len(self.faults()), 2)

    def test_same_number_in_another_year_is_not_hidden(self) -> None:
        self.daily(CLOSED)
        self.conn.execute("UPDATE fault SET reported_at = '2025-12-23', cancelled_at = '2025-12-24'")
        self.daily(CLOSED)
        self.assertEqual(len(self.faults()) + len(self.pending()), 2)

    def test_repeating_old_close_does_not_close_the_new_fault(self) -> None:
        self.daily(CLOSED)
        self.daily(NEW)
        self.daily(CLOSED, head=NEXT_HEAD, at=NEXT)
        self.assertEqual([f["report_telegram"] for f in self.open_faults()], ["กข.09"])
        self.assertEqual(self.pending(), [])

    def test_closing_an_unknown_fault_does_not_close_the_open_one(self) -> None:
        self.daily(NEW)
        self.daily(CLOSED)
        self.assertEqual([f["report_telegram"] for f in self.open_faults()], ["กข.09"])
        self.assertIn("ไม่ตรง", payload(self.pending()[0])["review_reason"])


class TestCloseAndBreakInOneReport(RepeatCase):
    def test_old_fault_closes_and_new_one_opens(self) -> None:
        for order in (CLOSED + NEW, NEW + CLOSED):
            with self.subTest(order):
                for table in ("app_basket", "fault_progress", "proposal", "fault"):
                    self.conn.execute(f"DELETE FROM {table}")
                self.daily(OPEN, at="2026-12-24T08:00:00+07:00", head=HEAD.replace("25 ธ.ค.", "24 ธ.ค."))
                for _ in range(3):
                    self.daily(order)
                got = [(f["report_telegram"], f["cancel_telegram"]) for f in self.faults()]
                self.assertEqual(got, [("กข.04", "กข.05"), ("กข.09", None)])
                self.assertEqual(self.pending(), [])
                status = self.conn.execute("SELECT gate_status FROM gate WHERE km = ?", (KM,)).fetchone()[0]
                self.assertEqual(status, "ชำรุด")

    def test_without_an_open_fault_on_the_web(self) -> None:
        self.daily(NEW + CLOSED)
        got = sorted((f["report_telegram"], f["cancel_telegram"]) for f in self.faults())
        self.assertEqual(got, [("กข.04", "กข.05"), ("กข.09", None)])

    def test_unnumbered_lines(self) -> None:
        self.daily((CLOSED + NEW).replace("1) ", "").replace("2) ", ""))
        self.assertEqual(len(self.faults()), 2)

    def test_new_fault_without_telegram_waits_for_a_person(self) -> None:
        self.daily(OPEN)
        self.daily(CLOSED + f"2) กม.{KM} คานหัก\n")
        self.assertEqual(self.open_faults(), [])
        self.assertEqual([p["proposal_kind"] for p in self.pending()], ["open_fault"])

    def test_image(self) -> None:
        self.daily(OPEN)
        closed = {"km": KM, "symptom_or_cause": "คานไม่ลง", "open_telegram": "กข.04", "open_date": "23 ธ.ค. 69",
                  "close_telegram": "กข.05", "close_date": "24 ธ.ค. 69"}
        new = {"km": KM, "symptom": "คานหัก", "telegram": "กข.09", "fault_date": "25 ธ.ค. 69"}
        for _ in range(2):
            self.ocr(open_fault_items=[new], resolved_items=[closed])
        got = [(f["report_telegram"], f["cancel_telegram"]) for f in self.faults()]
        self.assertEqual(got, [("กข.04", "กข.05"), ("กข.09", None)])


class TestNextDay(RepeatCase):
    def test_next_day_same_fault_keeps_changes(self) -> None:
        self.daily(OPEN)
        self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 รออะไหล่\n", head=NEXT_HEAD, at=NEXT)
        self.assertEqual(len(self.faults()), 1)
        self.assertEqual(self.faults()[0]["repair_status"], "รออะไหล่")

    def test_resending_old_text_does_not_undo_a_web_edit(self) -> None:
        self.daily(OPEN)
        line = f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 รออะไหล่\n"
        self.daily(line)
        self.conn.execute("UPDATE fault SET repair_status = 'กำลังดำเนินการ'")
        self.daily(line, head=NEXT_HEAD, at=NEXT)
        self.assertEqual(self.faults()[0]["repair_status"], "กำลังดำเนินการ")


class TestRefusedStaysRefused(RepeatCase):
    def test_undone_fault_does_not_come_back(self) -> None:
        self.undo(self.daily(OPEN)[0])
        self.daily(OPEN, head=NEXT_HEAD, at=NEXT)
        self.assertEqual((self.faults(), self.pending()), ([], []))

    def test_undone_close_does_not_come_back(self) -> None:
        self.daily(OPEN)
        self.undo(self.daily(CLOSED)[0])
        self.daily(CLOSED, head=NEXT_HEAD, at=NEXT)
        self.assertEqual((len(self.open_faults()), self.pending()), (1, []))

    def test_dismissed_proposal_does_not_come_back(self) -> None:
        line = f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 แก้ไขแล้ว\n"
        self.review(self.daily(line)[0], "dismiss")
        self.daily(line, head=NEXT_HEAD, at=NEXT)
        self.assertEqual(self.pending(), [])

    def test_new_information_comes_in(self) -> None:
        self.review(self.daily(f"1) กม.{KM} คานไม่ลง\n")[0], "dismiss")
        self.daily(OPEN, head=NEXT_HEAD, at=NEXT)
        self.assertEqual(len(self.faults()), 1)

    def test_same_facts_in_other_words_need_a_person(self) -> None:
        self.undo(self.daily(OPEN)[0])
        self.daily(OPEN.replace("คานไม่ลง", "คานไม่ลงครับ"), head=NEXT_HEAD, at=NEXT)
        self.assertEqual(self.faults(), [])
        self.assertIn("ปัดตก", payload(self.pending()[0])["review_reason"])

    def test_refused_line_without_telegram_asks_again_with_a_reason(self) -> None:
        line = f"1) กม.{KM} คานไม่ลง\n"
        self.review(self.daily(line)[0], "dismiss")
        self.daily(line, head=NEXT_HEAD, at=NEXT)
        self.assertEqual(self.faults(), [])
        self.assertIn("เคยปัดตก", payload(self.pending()[0])["review_reason"])

    def test_withdrawn_message_can_be_sent_again(self) -> None:
        p = self.daily(OPEN)[0]
        srv._undo_auto_applied_proposal(self.conn, p["id"], actor="t", account_username="t", session_khaeng=KK, after_status="withdrawn")
        self.daily(OPEN)
        self.assertEqual(len(self.faults()), 1)


class TestPrefixMessages(RepeatCase):
    CLOSE = f"แจ้งใช้ได้ กม.{KM} แขวงขอนแก่น\nโทรเลขแจ้ง กข.04 ลว.23 ธ.ค. 69\nโทรเลขยกเลิก กข.05 ลว.24 ธ.ค. 69"

    def test_repeated_close_never_adds_a_fault(self) -> None:
        self.daily(CLOSED)
        for _ in range(3):
            self.line(self.CLOSE)
        self.assertEqual(len(self.faults()), 1)

    def test_a_message_someone_typed_is_not_dropped_silently(self) -> None:
        self.daily(CLOSED)
        self.line(self.CLOSE)
        self.assertEqual(len(self.pending()), 1)
        self.assertIn("ปิดแล้ว", payload(self.pending()[0])["review_reason"])


class TestDayCounted(RepeatCase):
    def days(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM daily_confirmation WHERE method = 'line_auto'").fetchone()[0]

    def test_unreadable_report_does_not_count(self) -> None:
        self.daily("บ้านสมมติ หม้อแปลงชำรุด\n")
        self.assertEqual(self.days(), 0)

    def test_header_only_does_not_count(self) -> None:
        self.daily("")
        self.assertEqual(self.days(), 0)

    def test_report_with_items_or_all_normal_counts(self) -> None:
        for body in (OPEN, "ข.1 = 65 แห่ง ปกติ 65 เสีย -\n", "เครื่องกั้นถนนใช้งานได้ปกติทุกแห่ง\n"):
            with self.subTest(body):
                self.conn.execute("DELETE FROM daily_confirmation")
                self.daily(body)
                self.assertEqual(self.days(), 1)

    def test_resent_report_still_counts(self) -> None:
        self.daily(CLOSED)
        self.daily(CLOSED, head=NEXT_HEAD, at=NEXT)
        self.assertEqual(self.days(), 2)

    def test_auto_import_switched_off(self) -> None:
        self.conn.execute("UPDATE khaeng_setting SET auto_apply_enabled = 0 WHERE khaeng = ?", (KK,))
        self.daily(OPEN)
        self.assertEqual(self.days(), 0)

    def test_empty_image_does_not_count(self) -> None:
        self.ocr(open_fault_items=[], resolved_items=[])
        self.assertEqual(self.days(), 0)

    def test_image_with_counts(self) -> None:
        self.ocr(by_scope=[{"scope": "นอกทางคู่", "by_type": [{"gate_type": "ก.2", "total": 9, "normal": 9, "faulty": 0}]}])
        self.assertEqual(self.days(), 1)


class TestSkippedLinesAreShown(RepeatCase):
    def test_page_lists_repeated_line_with_reason(self) -> None:
        self.daily(CLOSED)
        self.daily(CLOSED, head=NEXT_HEAD, at=NEXT)
        read = next(r for r in srv.latest_daily_report_reads(self.conn) if r["khaeng_name"] == KK)
        self.assertTrue(any("ปิดแล้ว" in s["why"] for s in read["skipped"]), json.dumps(read, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()

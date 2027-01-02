#!/usr/bin/env python3
"""เรื่องเดียวที่ถูกพูดถึงหลายวัน ต้องเป็นเหตุเดียว ไม่ว่ามาทางข้อความ แพทเทิร์น หรือรูป (issue #63) · ข้อความแต่งขึ้นทั้งหมด"""

from __future__ import annotations

import datetime as dt
import unittest

import daily_report_lines as drl
import server as srv
from test_open_without_telegram import NoTelegramCase
from test_telegram_and_words import KM, KM2, payload

TEL = "โทรเลข กข.04 ลว.24 ธ.ค. 69"
BROKEN = "คานไม่ลง"
FIXED = "คานไม่ลง แก้ไขแล้ว"
OPEN_PATTERN = f"แจ้งเสีย แขวงขอนแก่น กม.{KM}\nอาการ คานไม่ลง\nสภาพ ใช้ไม่ได้\nจัดคนเฝ้า จัดแล้ว\n"
CLOSE_PATTERN = f"แจ้งใช้ได้ แขวงขอนแก่น กม.{KM}\nการซ่อม เปลี่ยนฟิวส์\nโทรเลข กข.05 ลว.27 ธ.ค. 69"


class DaysCase(NoTelegramCase):
    """ส่งข่าวของวันที่ต่าง ๆ ในเดือน ธ.ค. 69 · told = วันของรายงาน ถ้ารายงานมาช้ากว่าวันนั้น"""

    def at(self, day: int) -> str:
        return f"2026-12-{day:02d}T08:00:00+07:00"

    def report(self, day: int, *items: str, told: int | None = None) -> list[dict]:
        head = f"แจ้งสถานะเครื่องกั้นถนน แขวงขอนแก่น\nประจำวันที่ {told or day} ธ.ค. 69\n"
        body = "".join(f"{i}) กม.{KM} {text}\n" for i, text in enumerate(items, 1))
        return self.daily(body, head=head, at=self.at(day))

    def message(self, day: int, text: str) -> list[dict]:
        return self.incident(f"เครื่องกั้น กม.{KM} {text}", at=self.at(day))

    def pattern(self, day: int, text: str) -> None:
        self.line(text, at_ms=int(dt.datetime.fromisoformat(self.at(day)).timestamp() * 1000))

    def image(self, day: int, *, broken: dict | None = None, fixed: dict | None = None) -> list[dict]:
        return self.ocr(
            at=self.at(day), report_date=f"{day} ธ.ค. 69",
            open_fault_items=[{"km": KM, "symptom": "คานไม่ลง", **broken}] if broken is not None else [],
            resolved_items=[{"km": KM, "symptom_or_cause": "คานไม่ลง", **fixed}] if fixed is not None else [],
        )

    def last(self) -> dict:
        return self.proposals()[-1]

    def person_sets(self, **cols: str) -> None:
        """คนแขวงอัปเดตเหตุบนเว็บ"""
        fid = self.faults()[0]["id"]
        for col, value in cols.items():
            self.conn.execute(f"UPDATE fault SET {col} = ? WHERE id = ?", (value, fid))
        self.conn.execute(
            "INSERT INTO fault_progress (fault_id, repair_status, usability, watchkeeper_status, note, source_channel, recorded_by, recorded_at,"
            " account_username) SELECT id, repair_status, usability, watchkeeper_status, 'เว็บ', 'web', 'คนแขวง', 't', 'khonkaen' FROM fault WHERE id = ?",
            (fid,),
        )

    def actions(self) -> list[str]:
        return [b["action"] for b in self.basket_rows()]

    def assertWaits(self, reason: str) -> None:
        self.assertEqual(len(self.pending()), 1, [self.why(p) for p in self.pending()])
        self.assertIn(reason, self.why(self.pending()[0]))


class TestWholeStory(DaysCase):
    """เปิดไม่มีโทรเลข → พูดซ้ำ → โทรเลขมา → พูดซ้ำ → แก้ไขแล้ว → พูดว่าแก้ไขแล้วซ้ำ"""

    def assertOneStory(self, *, cancel: str = "ไม่มีข้อมูล") -> None:
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["reported_at"], f["cancel_telegram"], f["cancelled_at"]), ("กข.04", "2026-12-24", cancel, "2026-12-27"))
        self.assertEqual(self.actions(), ["open", "progress", "close"])
        self.assertEqual(self.gate_status(), "ปกติ")

    def test_daily_reports(self) -> None:
        for day, text in enumerate((BROKEN, BROKEN, f"{BROKEN} {TEL}", f"{BROKEN} {TEL}", FIXED, FIXED, FIXED), 23):
            self.report(day, text)
        self.assertOneStory()
        self.assertEqual(self.pending(), [])

    def test_messages_between_reports(self) -> None:
        for day, text in enumerate((BROKEN, BROKEN, TEL, f"{BROKEN} {TEL}", FIXED, FIXED), 23):
            self.message(day, text)
        self.assertOneStory()
        self.assertEqual(self.pending(), [])

    def test_patterns(self) -> None:
        for day, tel in ((23, "โทรเลข รอเลข"), (24, "โทรเลข รอเลข"), (25, TEL), (26, TEL)):
            self.pattern(day, OPEN_PATTERN + tel)
        self.pattern(27, CLOSE_PATTERN)
        self.pattern(28, CLOSE_PATTERN)
        self.assertOneStory(cancel="กข.05")
        self.assertWaits("ปิดแล้ว")

    def test_images(self) -> None:
        tel = {"telegram": "กข.04", "fault_date": "24 ธ.ค. 69"}
        for day, item in ((23, {}), (24, {}), (25, tel), (26, tel)):
            self.image(day, broken=item)
        for day in (27, 28, 29):
            self.image(day, fixed={})
        self.assertOneStory()
        self.assertEqual(self.pending(), [])

    def test_mixed_channels(self) -> None:
        self.message(23, BROKEN)
        self.report(24, BROKEN)
        self.image(25, broken={"telegram": "กข.04", "fault_date": "24 ธ.ค. 69"})
        self.report(26, f"{BROKEN} {TEL}")
        self.message(27, "แก้ไขแล้ว")
        self.report(28, FIXED)
        self.image(29, fixed={})
        self.assertOneStory()
        self.assertEqual(self.pending(), [])


class TestChangesAreKept(DaysCase):
    def test_image_next_day_with_new_watchkeeper_and_status(self) -> None:
        self.image(23, broken={"guard_status": "ยังไม่จัด"})
        self.image(24, broken={"guard_status": "จัดแล้ว"})
        self.assertEqual(self.faults()[0]["watchkeeper_status"], "จัดแล้ว")
        self.image(25, broken={"guard_status": "จัดแล้ว", "usage_status": "ใช้ได้บางส่วน", "repair_status": "รออะไหล่"})
        self.image(26, broken={"guard_status": "จัดแล้ว", "usage_status": "ใช้ได้บางส่วน", "repair_status": "รออะไหล่"})
        [f] = self.faults()
        self.assertEqual((f["usability"], f["repair_status"]), ("ใช้ได้บางส่วน", "รออะไหล่"))
        self.assertEqual((self.baskets(), len(self.progress())), (3, 3))

    def test_new_cause_is_recorded_once_and_old_cause_stays(self) -> None:
        self.report(23, "คานไม่ลง ระบบไฟฟ้าขัดข้อง")
        for day in (24, 25):
            self.report(day, "คานไม่ลง แผงวงจรควบคุมเสีย")
        self.report(26, "คานไม่ลงครับ แผงวงจรควบคุมเสีย")
        self.assertEqual([f["cause"] for f in self.faults()], ["ระบบไฟฟ้า"])
        notes = [r["note"] for r in self.progress()]
        self.assertEqual(len(notes), 2, notes)
        self.assertIn("ระบบไฟฟ้า → ระบบควบคุม", notes[1])

    def test_same_pattern_every_day_adds_nothing(self) -> None:
        text = OPEN_PATTERN + "โทรเลข รอเลข\nสาเหตุ หนูกัดสาย\nอะไหล่ มอเตอร์\nหมายเหตุ รอรถยก"
        for day in (23, 24, 25):
            self.pattern(day, text)
        self.assertEqual((len(self.faults()), self.baskets(), len(self.progress()), self.pending()), (1, 1, 1, []))

    def test_same_progress_pattern_every_day_is_recorded_once(self) -> None:
        self.report(23, BROKEN)
        text = f"ความคืบหน้า แขวงขอนแก่น กม.{KM}\nสถานะ รออะไหล่\nการซ่อม ถอดมอเตอร์\nหมายเหตุ รอรถยก"
        for day in (24, 25, 26):
            self.pattern(day, text)
        self.assertEqual((self.baskets(), len(self.progress()), self.pending()), (2, 2, []))

    def test_same_pattern_after_the_status_moved_on_is_recorded(self) -> None:
        self.report(23, BROKEN)
        text = f"ความคืบหน้า แขวงขอนแก่น กม.{KM}\nสถานะ รออะไหล่"
        self.pattern(24, text)
        self.report(25, "คานไม่ลง กำลังดำเนินการ")
        self.pattern(26, text)
        self.assertEqual(self.faults()[0]["repair_status"], "รออะไหล่")

    def test_known_telegram_does_not_overwrite_what_a_person_set(self) -> None:
        line = f"{BROKEN} {TEL} ยังไม่จัดคนเฝ้า รอดำเนินการ"
        self.report(24, line)
        self.person_sets(repair_status="รออะไหล่", watchkeeper_status="จัดแล้ว", cause="กลไกคาน")
        self.report(25, line)
        self.assertEqual(self.pending(), [])
        self.report(26, line + " ครับ")
        [f] = self.faults()
        self.assertEqual((f["repair_status"], f["watchkeeper_status"], f["cause"]), ("รออะไหล่", "จัดแล้ว", "กลไกคาน"))
        self.assertWaits("คนแขวงตั้งไว้")

    def test_new_status_with_a_telegram_still_changes_what_a_person_set(self) -> None:
        self.report(24, f"{BROKEN} {TEL}")
        self.person_sets(repair_status="รออะไหล่")
        self.report(25, f"{BROKEN} {TEL} กำลังดำเนินการ")
        self.assertEqual((self.faults()[0]["repair_status"], self.pending()), ("กำลังดำเนินการ", []))

    def test_later_telegram_still_fills_what_a_person_set(self) -> None:
        self.report(23, BROKEN)
        self.person_sets(repair_status="รออะไหล่", watchkeeper_status="จัดแล้ว")
        self.report(24, f"{BROKEN} {TEL}")
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["repair_status"], f["watchkeeper_status"], self.pending()), ("กข.04", "รออะไหล่", "จัดแล้ว", []))


class TestClosedThenBrokenAgain(DaysCase):
    def test_on_different_days(self) -> None:
        self.report(23, BROKEN)
        self.report(24, FIXED)
        for day in (25, 26):
            self.report(day, "คานหัก โทรเลข กข.09 ลว.25 ธ.ค. 69")
        self.report(27, "คานหัก แก้ไขแล้ว")
        self.assertEqual([(f["report_telegram"], f["cancelled_at"]) for f in self.faults()], [(None, "2026-12-24"), ("กข.09", "2026-12-27")])
        self.assertEqual((self.actions(), self.pending()), (["open", "close", "open", "close"], []))

    def test_in_one_report_then_repeated(self) -> None:
        self.report(23, BROKEN)
        new = "คานหัก โทรเลข กข.09 ลว.24 ธ.ค. 69"
        for day in (24, 25, 26):
            self.report(day, FIXED, new)
        self.assertEqual([(f["report_telegram"], f["cancel_telegram"]) for f in self.faults()], [(None, "ไม่มีข้อมูล"), ("กข.09", None)])
        self.assertEqual(self.actions(), ["open", "close", "open"])
        self.assertWaits("เคยใช้ปิดเหตุก่อนหน้านี้")

    def test_patterns(self) -> None:
        self.pattern(23, OPEN_PATTERN + "โทรเลข กข.01 ลว.23 ธ.ค. 69")
        self.pattern(24, CLOSE_PATTERN.replace("กข.05 ลว.27", "กข.02 ลว.24"))
        self.pattern(26, OPEN_PATTERN + "โทรเลข กข.03 ลว.26 ธ.ค. 69")
        self.assertEqual([(f["report_telegram"], f["cancel_telegram"]) for f in self.faults()], [("กข.01", "กข.02"), ("กข.03", None)])


class TestTelegramAfterClosing(DaysCase):
    """เหตุที่ปิดไปโดยไม่มีโทรเลข แล้วโทรเลขเพิ่งมา ต้องไม่กลายเป็นเหตุที่สอง"""

    def setUp(self) -> None:
        super().setUp()
        self.report(23, BROKEN)
        self.report(25, FIXED)

    def test_report_telegram(self) -> None:
        for day in (26, 27):
            self.report(day, f"{BROKEN} {TEL}")
        self.assertEqual((len(self.faults()), self.baskets()), (1, 2))
        self.assertWaits("อาจเป็นโทรเลขของเหตุเดิม")

    def test_both_telegrams(self) -> None:
        for day in (26, 27):
            self.report(day, f"{BROKEN} {TEL} แก้ไขแล้ว กข.05 ลว.25 ธ.ค. 69")
        self.assertEqual((len(self.faults()), self.baskets()), (1, 2))
        self.assertWaits("อาจเป็นโทรเลขของเหตุเดิม")

    def test_image(self) -> None:
        self.image(26, fixed={"open_telegram": "กข.04", "open_date": "24 ธ.ค. 69", "close_telegram": "กข.05", "close_date": "25 ธ.ค. 69"})
        self.assertEqual(len(self.faults()), 1)
        self.assertWaits("อาจเป็นโทรเลขของเหตุเดิม")

    def test_report_from_before_closing(self) -> None:
        self.report(26, f"{BROKEN} โทรเลข กข.04", told=24)
        self.assertEqual(len(self.faults()), 1)
        self.assertWaits("อาจเป็นโทรเลขของเหตุเดิม")

    def test_telegram_dated_after_closing_is_a_new_fault(self) -> None:
        self.report(26, f"{BROKEN} โทรเลข กข.04 ลว.26 ธ.ค. 69")
        self.assertEqual([f["report_telegram"] for f in self.open_faults()], ["กข.04"])


class TestReportsOutOfOrder(DaysCase):
    def test_older_report_does_not_overwrite_newer_status(self) -> None:
        for tel in ("", f" {TEL}"):
            with self.subTest(tel):
                self.doCleanups()
                self.setUp()
                self.report(24, BROKEN + tel)
                self.report(26, f"{BROKEN}{tel} รออะไหล่ จัดคนเฝ้าแล้ว")
                self.report(26, f"{BROKEN}{tel} กำลังดำเนินการ ยังไม่จัดคนเฝ้า", told=25)
                [f] = self.faults()
                self.assertEqual((f["repair_status"], f["watchkeeper_status"]), ("รออะไหล่", "จัดแล้ว"))
                self.assertWaits("เก่ากว่าข่าวล่าสุด")

    def test_older_report_does_not_close_what_a_newer_one_says_is_broken(self) -> None:
        self.report(24, BROKEN)
        self.report(26, f"{BROKEN} รออะไหล่")
        self.report(26, FIXED, told=25)
        self.assertEqual(len(self.open_faults()), 1)
        self.assertWaits("เก่ากว่าข่าวล่าสุด")

    def test_older_report_still_brings_the_telegram(self) -> None:
        self.report(24, BROKEN)
        self.report(26, f"{BROKEN} รออะไหล่")
        self.report(26, f"{BROKEN} {TEL}", told=25)
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["repair_status"], self.pending()), ("กข.04", "รออะไหล่", []))

    def test_next_report_in_order_goes_on(self) -> None:
        self.report(24, BROKEN)
        self.report(26, f"{BROKEN} รออะไหล่")
        self.report(27, FIXED)
        self.assertEqual((self.open_faults(), self.pending()), ([], []))

    def test_open_report_that_comes_after_its_fixed_report(self) -> None:
        for tel in ("", f" {TEL}"):
            with self.subTest(tel):
                self.clear_faults()
                self.report(26, FIXED)
                self.report(26, BROKEN + tel, told=25)
                self.assertEqual(self.faults(), [])
                self.assertWaits("แจ้งว่าใช้ได้แล้วเมื่อ 26 ธ.ค. 69")

    def test_older_reports_of_the_same_words(self) -> None:
        self.report(25, BROKEN, told=24)
        self.report(25, BROKEN, told=23)
        self.report(26, BROKEN)
        self.assertEqual((len(self.faults()), self.baskets(), self.pending()), (1, 1, []))


class TestRefusedDoesNotComeBackByItself(DaysCase):
    def refuse(self) -> None:
        self.undo(self.last())
        self.assertEqual(self.faults(), [])

    def test_no_telegram_in_any_channel(self) -> None:
        sends = {
            "ข้อความ": lambda day: self.message(day, BROKEN),
            "แพทเทิร์น": lambda day: self.pattern(day, OPEN_PATTERN + "โทรเลข รอเลข"),
            "รูป": lambda day: self.image(day, broken={}),
            "รายงาน": lambda day: self.report(day, BROKEN),
            "เขียนต่างไป": lambda day: self.report(day, "คานไม่ลงครับ"),
        }
        for first in sends:
            for again in sends:
                with self.subTest(f"{first} → {again}"):
                    self.clear_faults()
                    sends[first](23)
                    self.refuse()
                    sends[again](24)
                    self.assertEqual((len(self.faults()), len(self.pending())), (0, 1))

    def test_same_telegram_from_another_channel(self) -> None:
        self.pattern(24, OPEN_PATTERN + TEL)
        self.refuse()
        self.report(25, f"{BROKEN} {TEL}")
        self.image(26, broken={"telegram": "กข.04", "fault_date": "24 ธ.ค. 69"})
        self.assertEqual(self.faults(), [])
        self.assertWaits("เคยปัดตก")

    def test_report_without_the_telegram_that_was_refused(self) -> None:
        self.report(24, f"{BROKEN} {TEL}")
        self.refuse()
        self.report(25, BROKEN)
        self.assertEqual(self.faults(), [])
        self.assertWaits("เคยปัดตก")

    def test_new_symptom_or_telegram_comes_in(self) -> None:
        for news in ("คานหัก", f"{BROKEN} {TEL}"):
            with self.subTest(news):
                self.clear_faults()
                self.report(23, BROKEN)
                self.refuse()
                self.report(25, news)
                self.assertEqual(len(self.faults()), 1)

    def test_same_symptom_long_after_is_a_new_fault(self) -> None:
        self.incident(f"เครื่องกั้น กม.{KM} คานไม่ลง", at="2026-10-01T08:00:00+07:00")
        self.refuse()
        self.report(25, "คานไม่ลงครับ")
        self.assertEqual(len(self.faults()), 1)

    def test_undone_progress(self) -> None:
        self.report(23, BROKEN)
        self.report(24, f"{BROKEN} รออะไหล่")
        self.undo(self.last())
        self.report(25, f"{BROKEN} รออะไหล่")
        self.assertEqual(self.pending(), [])
        self.report(26, f"{BROKEN} รออะไหล่ ครับ")
        self.assertEqual(self.faults()[0]["repair_status"], "รอดำเนินการ")
        self.assertWaits("เคยปัดตก")

    def test_undone_progress_pattern(self) -> None:
        self.report(23, BROKEN)
        text = f"ความคืบหน้า แขวงขอนแก่น กม.{KM}\nสถานะ รออะไหล่"
        self.pattern(24, text)
        self.undo(self.last())
        self.pattern(25, text)
        self.assertEqual(self.faults()[0]["repair_status"], "รอดำเนินการ")
        self.assertWaits("เคยปัดตก")

    def test_undone_closing(self) -> None:
        self.report(23, BROKEN)
        self.report(24, FIXED)
        self.undo(self.last())
        self.report(25, FIXED)
        self.image(26, fixed={})
        self.report(27, "แก้ไขแล้ว")
        self.assertEqual(len(self.open_faults()), 1)
        self.assertEqual({p["status"] for p in self.proposals()[2:]}, {"pending"})

    def test_undone_closing_then_cancel_telegram(self) -> None:
        self.report(23, BROKEN)
        self.report(24, FIXED)
        self.undo(self.last())
        self.report(26, "แก้ไขแล้ว โทรเลขยกเลิก กข.05 ลว.26 ธ.ค. 69")
        self.assertEqual([f["cancel_telegram"] for f in self.faults()], ["กข.05"])

    def test_accepted_after_a_refusal_counts_as_accepted(self) -> None:
        self.report(23, BROKEN)
        self.refuse()
        self.report(24, BROKEN)
        self.review(self.pending()[0])
        self.report(25, f"{BROKEN} แก้ไขแล้ว")
        self.report(28, "เครื่องกั้นคานไม่ลง")
        self.assertEqual(len(self.open_faults()), 1)


class TestChatIsNotAReportDay(DaysCase):
    def days(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT confirm_date FROM daily_confirmation WHERE method = 'line_auto'")]

    def test_chat_with_the_report_words(self) -> None:
        for text in (
            "รายชื่อเวรประจำวันที่ 25 ธ.ค. 69 แขวงขอนแก่น\n1) ช่างหนึ่ง",
            "ขอรายงานเครื่องกั้นประจำวันที่ 25 ธ.ค. 69 แขวงขอนแก่นด้วยครับ",
            "แขวงขอนแก่น ประจำวันที่ 25 ธ.ค. 69 ยังไม่ได้ส่งรายงานเครื่องกั้นชำรุด",
            "แจ้งสถานะเครื่องกั้น แขวงขอนแก่น ประจำวันที่ 25 ธ.ค. 69 ส่งหรือยังครับ",
            "แขวงขอนแก่น ประจำวันที่ 25 ธ.ค. 69 เครื่องกั้นใช้งานได้ปกติทุกแห่งหรือยัง",
            "แขวงขอนแก่น ประจำวันที่ 25 ธ.ค. 69 ขอให้ดูแลเครื่องกั้นให้ใช้งานได้ปกติ",
            f"แขวงขอนแก่น ตรวจเครื่องกั้นประจำวันที่ 25 ธ.ค. 69\n1) กม.{KM} ทาสี\n2) กม.{KM2} ตัดหญ้า",
            f"แขวงขอนแก่น แผนงานประจำวันที่ 25 ธ.ค. 69\n1) กม.{KM} ซ่อมเครื่องกั้นชำรุด",
        ):
            with self.subTest(text):
                self.clear_faults()
                self.conn.execute("DELETE FROM daily_confirmation")
                self.pattern(25, text)
                self.assertEqual(self.days(), [])

    def test_work_plan_is_still_read_as_a_message(self) -> None:
        self.assertEqual(srv.classify_line_text(f"แผนงานประจำวันที่ 25 ธ.ค. 69\n1) กม.{KM} ซ่อมเครื่องกั้นชำรุด"), "incident")

    def test_report_still_counts(self) -> None:
        for body in (f"1) กม.{KM} รอดำเนินการ", f"1) กม.{KM} {BROKEN}", f"1) กม.{KM} แก้ไขแล้ว", "เครื่องกั้นใช้งานได้ปกติทุกแห่ง จึงเรียนมาเพื่อโปรดทราบ",
                     "ตรวจสอบแล้วเครื่องกั้นทุกแห่งใช้งานได้ปกติ ไม่มีเหตุทำให้ขบวนรถล่าช้า"):
            with self.subTest(body):
                self.clear_faults()
                self.conn.execute("DELETE FROM daily_confirmation")
                self.pattern(25, f"แขวงขอนแก่น รายงานเครื่องกั้นประจำวันที่ 25 ธ.ค. 69\n{body}")
                self.assertEqual(self.days(), ["2026-12-25"])

    def test_image_that_gave_nothing(self) -> None:
        for data in (
            {"by_scope": [{"scope": "นอกทางคู่", "by_type": []}]},
            {"by_scope": [{"scope": "นอกทางคู่", "by_type": [{"gate_type": "ก.2", "total": None}]}]},
            {"open_fault_items": [{"km": "", "symptom": ""}]},
        ):
            with self.subTest(data):
                self.ocr(**data)
                self.assertEqual(self.days(), [])

    def test_question_is_not_a_normal_report(self) -> None:
        self.assertFalse(drl.says_gate_totals_or_normal("เครื่องกั้นปกติไหมครับ"))
        self.assertTrue(drl.says_gate_totals_or_normal("เครื่องกั้นปกติครับ"))


if __name__ == "__main__":
    unittest.main()

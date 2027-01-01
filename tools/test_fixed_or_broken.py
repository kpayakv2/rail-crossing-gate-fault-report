#!/usr/bin/env python3
"""เครื่องที่ยังเสียกับเครื่องที่แก้ไขแล้วต้องไม่สลับกัน ข้อความทั้งหมดแต่งขึ้น ไม่ใช่ข้อความจริงจากกลุ่ม LINE"""

from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import daily_report_lines as drl
import parse_line_report as plr
import telegram_reader as tgr
from gate_match import to_arabic
from test_telegram_and_words import AT, HEAD, KK, KM, KM2, DbCase, payload

KM3 = "539+715.50"
KM4 = "537+279.35"


class ReaderCase(unittest.TestCase):
    def read(self, body: str) -> dict:
        return plr.parse_daily_report(HEAD + body, [], AT)

    def items(self, body: str) -> dict[str, bool]:
        """กม. → แก้ไขแล้วหรือไม่ เฉพาะรายการที่ระบบเชื่อได้โดยไม่ต้องมีคนดู"""
        return {i["raw_km"]: i["is_closed_today"] for i in self.read(body)["items"] if not self.doubts(i)}

    def doubts(self, item: dict) -> list[str]:
        return [r for r in item["reasons"] if "ไม่มีโทรเลขยกเลิกหรือวันยกเลิก" not in r]

    def one(self, words: str) -> dict:
        got = self.read(f"1) กม.{KM} คานไม่ลง {words}\n")["items"]
        self.assertEqual(len(got), 1, got)
        return got[0]


class TestFixedHeadingIsNotPartOfTheItemAbove(ReaderCase):
    def test_numbering_that_starts_again_means_a_new_section(self) -> None:
        for head in ("แก้ไขแล้ว", "แก้ไขแล้วเสร็จ", "รายการที่แก้ไขแล้ว", "เครื่องที่แก้ไขแล้ว"):
            with self.subTest(head):
                got = self.items(
                    f"เครื่องกั้นที่ขัดข้อง\n1. กม.{KM} คานไม่ลง รอดำเนินการ\n2. กม.{KM2} คานหัก รออะไหล่\n"
                    f"{head}\n1. กม.{KM3} คานไม่ลง แก้ไขแล้ว\n"
                )
                self.assertEqual(got, {KM: False, KM2: False, KM3: True})

    def test_empty_fixed_section_does_not_close_the_item_above(self) -> None:
        for none in ("ไม่มี", "-", "- ไม่มี", "ไม่มีรายการ"):
            with self.subTest(none):
                self.assertEqual(self.items(f"เครื่องกั้นขัดข้อง\n1) กม.{KM} คานไม่ลง รอแก้ไข\nแก้ไขแล้ว\n{none}\n"), {KM: False})

    def test_numbering_that_goes_on_means_the_item_is_fixed(self) -> None:
        self.assertEqual(
            self.items(f"เครื่องกั้นขัดข้อง\n1) กม.{KM} คานไม่ลง\nแก้ไขแล้ว\n2) กม.{KM2} คานหัก\n"), {KM: True, KM2: False})
        self.assertEqual(self.items(f"กม.{KM} คานไม่ลง\nแก้ไขแล้ว\n"), {KM: True})

    def test_unclear_heading_goes_to_a_person(self) -> None:
        for body in (
            f"เครื่องกั้นขัดข้อง\nกม.{KM} คานไม่ลง\nแก้ไขแล้ว\nกม.{KM3} คานหัก\n",
            f"เครื่องกั้นขัดข้อง\n1. กม.{KM} คานไม่ลง รอแก้ไข\nแก้ไขแล้ว\n- กม.{KM3} คานหัก\n",
        ):
            with self.subTest(body):
                r = self.read(body)
                self.assertEqual([i for i in r["items"] if i["is_closed_today"]], [])
                self.assertEqual(self.items(body), {})
                self.assertIn("แก้ไขแล้ว", " ".join(u["reason"] for u in r["unread"]))


class TestStillOnTrial(ReaderCase):
    def test_fixed_but_not_restored_stays_open(self) -> None:
        for words in (
            "แก้ไขแล้วทดลองใช้งาน ยังไม่คืนดี", "แก้ไขแล้ว อยู่ระหว่างทดลองใช้งาน", "แก้ไขแล้วทดลองใช้งาน",
            "แก้ไขแล้ว รอทดสอบ", "แก้ไขแล้ว ยังไม่คืนดี", "ซ่อมเสร็จแล้ว กำลังทดลองใช้งาน", "ยังไม่คืนดี", "รอคืนดี",
        ):
            with self.subTest(words):
                self.assertFalse(self.one(words)["is_closed_today"])

    def test_trial_that_passed_is_fixed(self) -> None:
        for words in ("แก้ไขแล้วทดลองใช้งานได้ปกติ", "แก้ไขแล้ว ทดลองใช้งานแล้ว", "แก้ไขแล้ว ทดสอบแล้วใช้ได้ดี", "แก้ไขแล้วทดลองใช้งาน คืนดีแล้ว"):
            with self.subTest(words):
                self.assertTrue(self.one(words)["is_closed_today"])


class TestOtherWaysToSayFixed(ReaderCase):
    def test_words(self) -> None:
        for words in (
            "ทดลองใช้งานได้ปกติ", "แก้ไขเวลาแล้ว 13.00 น.", "เเก้ไขปกติเวลา 21.20 น.", "แก้ไขแเล้ว", "คืนดีแล้ว", "ใช้งานได้ปกติแล้ว",
        ):
            with self.subTest(words):
                item = self.one(words)
                self.assertTrue(item["is_closed_today"])
                self.assertEqual(self.doubts(item), [])

    def test_clock_after_the_word(self) -> None:
        for words, at in (("แก้ไขเวลาแล้ว 13.00 น.", "13.00"), ("เเก้ไขปกติเวลา 21.20 น.", "21.20"), ("แก้ไขแล้ว เวลา 9.05 น.", "9.05")):
            with self.subTest(words):
                self.assertEqual(tgr.read_telegrams(f"คานไม่ลง {words}", "2026-12-25").cancel_time, at)

    def test_one_part_working_is_not_the_gate_fixed(self) -> None:
        for words in (
            "ไฟวาบใช้งานได้ปกติ", "ด้านเหนือ ใช้งานได้ปกติ", "ทดลองใช้งานไม่ปกติ", "เปิดปิดด้วยมือใช้งานได้ปกติ",
            "ใช้งานได้ปกติแล้วเฉพาะด้านเหนือ", "ใช้งานได้ปกติบางส่วน",
        ):
            with self.subTest(words):
                self.assertFalse(self.one(words)["is_closed_today"])

    def test_bare_usable_goes_to_a_person(self) -> None:
        item = self.one("ใช้งานได้ปกติ")
        self.assertFalse(item["is_closed_today"])
        self.assertIn("ใช้งานได้ปกติ", " ".join(item["reasons"]))


class TestOneItemOverSeveralLines(ReaderCase):
    def test_km_and_km_on_the_next_line(self) -> None:
        for a, b in (("", ""), ("1. ", ""), ("- ", "- ")):
            with self.subTest(a + b):
                got = self.read(
                    f"{a}กม.{KM} และ\n{b}กม.{KM2} ชำรุด\nโทรเลข กข.04 ลว.23 ธ.ค. 69\nแก้ไขแล้ว\n")
                self.assertEqual(
                    [(i["raw_km"], i["telegram"], i["is_closed_today"]) for i in got["items"]],
                    [(KM, "กข.04", True), (KM2, "กข.04", True)])
                self.assertEqual(got["unread"], [])

    def test_next_item_keeps_its_own_words(self) -> None:
        got = self.read(
            f"1. กม.{KM} และ\nกม.{KM2} ชำรุด\nโทรเลข กข.04 ลว.23 ธ.ค. 69\n2. กม.{KM3} คานไม่ลง\nโทรเลข กข.06 ลว.24 ธ.ค. 69\nแก้ไขแล้ว\n")
        self.assertEqual([(i["raw_km"], i["telegram"], i["is_closed_today"]) for i in got["items"]],
                         [(KM, "กข.04", False), (KM2, "กข.04", False), (KM3, "กข.06", True)])


class TestKmTypedWithGaps(ReaderCase):
    def test_gap_around_dot_and_plus(self) -> None:
        for typed, km in (("กม.153+163. 40", "153+163.40"), ("กม. 153 + 163 .40", "153+163.40"), ("กม 657 +126", "657+126"),
                          ("กม.657+ 126", "657+126"), ("กม.153+163 . 40", "153+163.40")):
            with self.subTest(typed):
                self.assertEqual(list(self.items(f"1) {typed} คานไม่ลง\n")), [km])

    def test_other_numbers_are_not_swallowed(self) -> None:
        for tail in ("40 แห่ง", "10 ธ.ค. 69", "10 ธันวาคม 2569", "13.00 น.", "10/12/69", "12 เม.ย. 69", "400 เมตร"):
            with self.subTest(tail):
                self.assertEqual(drl.read_kms(to_arabic(f"กม.153+163. {tail} ชำรุด")), ["153+163"])


class TestTheftOfAGate(ReaderCase):
    def test_theft_named_as_a_gate_is_broken(self) -> None:
        for text in (f"เครื่องกั้น กม.{KM} ถูกโจรกรรม", f"เครื่องกั้น กม.{KM} โจรกรรมอุปกรณ์", f"ข.1 กม.{KM} ถูกโจรกรรมสายไฟ"):
            with self.subTest(text):
                self.assertEqual(self.items(f"1. {text}\n"), {KM: False})

    def test_no_theft_or_no_gate_named(self) -> None:
        for text in (f"กม.{KM} โจรกรรมอุปกรณ์", f"เครื่องกั้น กม.{KM} ไม่มีการโจรกรรม", f"เครื่องกั้น กม.{KM} ติดตั้งอุปกรณ์ป้องกันโจรกรรม"):
            with self.subTest(text):
                self.assertEqual(self.items(f"1. {text}\n"), {})


NOTE = "หมายเหตุ : อีก 1 แห่ง ที่ชำรุด เนื่องจากระหว่าง ทุ่งลอง - ห้วยแต่ง ปิดทางไม่มีการเดินขบวนรถ"


class TestNoteAboutOneMoreGate(ReaderCase):
    def test_note_is_shown_to_a_person_on_its_own(self) -> None:
        second = "หมายเหตุ มีเครื่องกั้นชำรุดอีก 1 แห่ง ระหว่างสถานี หนองใหม่ - บ้านสวน"
        r = self.read(f"1) กม.{KM} คานไม่ลง\n{NOTE}\n{second}\n")
        self.assertEqual([i["raw_text"] for i in r["items"]], [f"กม.{KM} คานไม่ลง"])
        self.assertEqual([u["text"] for u in r["unread"]], [NOTE, second])


class TestNoteInQueue(DbCase):
    def waiting(self) -> list[dict]:
        return [p for p in self.proposals() if p["status"] == "pending"]

    def test_same_note_every_day_is_one_card(self) -> None:
        import server as srv
        self.daily(NOTE + "\n")
        self.daily(NOTE + "\n", head=HEAD.replace("25 ธ.ค.", "26 ธ.ค."), at="2026-12-26T08:00:00+07:00")
        cards = self.waiting()
        self.assertEqual(len(cards), 1)
        self.assertIsNone(cards[0]["gate_id"])
        # คนเลือกเครื่องให้แล้ว และเหตุนั้นยังเปิดอยู่ ไม่ถามซ้ำอีก
        gate = self.conn.execute("SELECT id FROM gate WHERE km = ?", (KM2,)).fetchone()["id"]
        srv._apply_proposal_review(
            self.conn, cards[0]["id"], action="confirm", actor="ผู้ตรวจ", account_username="t", session_khaeng=KK,
            edits={"gate_id": gate, "report_telegram": "กข.40", "reported_at": "25 ธ.ค. 69"})
        self.daily(NOTE + "\n", head=HEAD.replace("25 ธ.ค.", "27 ธ.ค."), at="2026-12-27T08:00:00+07:00")
        self.assertEqual(self.waiting(), [])
        self.assertEqual(len(self.faults()), 1)
        # ปิดเหตุนั้นไปแล้วแต่หมายเหตุยังอยู่ ต้องถามใหม่
        self.conn.execute("UPDATE fault SET cancel_telegram = 'กข.41', cancelled_at = '2026-12-27'")
        self.daily(NOTE + "\n", head=HEAD.replace("25 ธ.ค.", "28 ธ.ค."), at="2026-12-28T08:00:00+07:00")
        self.assertEqual(len(self.waiting()), 1)


FAR = "481+990.00"  # ไม่ตรงทะเบียน จึงต้องรอคนเลือกเครื่อง


class TestNewFaultIsNotSwallowedByAnOldCard(DbCase):
    def queue(self, *lines: str) -> list[str]:
        """ส่งทีละข้อความคนละวัน คืนข้อความในการ์ดที่รออยู่"""
        self.conn.execute("DELETE FROM proposal")
        for i, line in enumerate(lines):
            day = 25 + i
            self.daily(f"1) กม.{FAR} {line}\n", head=HEAD.replace("25 ธ.ค.", f"{day} ธ.ค."), at=f"2026-12-{day}T08:00:00+07:00")
        return [payload(p)["raw_text"].replace(f"กม.{FAR} ", "") for p in self.proposals() if p["status"] == "pending"]

    def test_different_fault_of_the_same_gate_gets_its_own_card(self) -> None:
        for a, b in (
            ("คานไม่ลง โทรเลข กข.04 ลว.20 ธ.ค. 69", "คานไม่ลง โทรเลข กข.09 ลว.26 ธ.ค. 69"),
            ("คานไม่ลง โทรเลข กข.04 ลว.20 ธ.ค. 69", "คานหัก รอโทรเลข"),
            ("คานไม่ลง ชำรุดวันที่ 20 ธ.ค. 69", "คานไม่ลง ชำรุดวันที่ 26 ธ.ค. 69"),
            ("คานไม่ลง", "คานหัก รถชน"),
        ):
            with self.subTest(b):
                self.assertEqual(self.queue(a, b), [a, b])

    def test_same_fault_sent_again_is_one_card(self) -> None:
        for a, b in (
            ("คานไม่ลง โทรเลข กข.04 ลว.20 ธ.ค. 69", "คานไม่ลง โทรเลข กข.04 ลว.20 ธ.ค. 69"),
            ("คานไม่ลง โทรเลข กข.04 ลว.20 ธ.ค. 69", "คานลงแล้วไม่ขึ้น โทรเลข กข. 4 ลว.20/12/69 รออะไหล่"),
            ("คานไม่ลง รอดำเนินการ", "คานไม่ลง รออะไหล่"),
            ("คานไม่ลง โทรเลข กข.04 ลว.20 ธ.ค. 69", "คานไม่ลง รออะไหล่"),
        ):
            with self.subTest(b):
                self.assertEqual(self.queue(a, b), [a])

    def test_telegram_that_comes_later_is_not_lost(self) -> None:
        a, b = "คานไม่ลง รอโทรเลข", "คานไม่ลง โทรเลข กข.04 ลว.26 ธ.ค. 69"
        self.assertEqual(self.queue(a, b), [a, b])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""อ่านโทรเลขและคำที่คนพิมพ์จริงให้ถูก (issue #60) ข้อความทั้งหมดแต่งขึ้น ไม่ใช่ข้อความจริงจากกลุ่ม LINE"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import basket as bsk
import line_pattern as lp
import parse_line_report as plr
import seeded_test_db
import server as srv

AT = "2026-12-25T08:00:00+07:00"
KK = "ขอนแก่น"
KM = "481+724.00"
KM2 = "504+642.00"
HEAD = "แจ้งสถานะเครื่องกั้นถนน แขวงขอนแก่น\nประจำวันที่ 25 ธ.ค. 69\n"
TWO = "คานลงแล้วไม่ขึ้น โทรเลข กข.04 ลว.23 ธ.ค. 69 แก้ไขแล้ว กข.05 ลว. 24 ธ.ค. 69 เวลา 15.00 น."


class DbCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name)
        seeded_test_db.copy_to(base / "t.db")
        ctx = srv.AppContext(
            root=ROOT, db_path=base / "t.db", images_dir=base / "img", sql_path=base / "t.sql",
            channel_secret="x", internal_secret="y", allow_reset=True,
        )
        self.ctx = ctx
        self.conn = ctx.connect()
        self.addCleanup(self.conn.close)
        self.conn.execute("DELETE FROM app_basket")
        self.conn.execute("DELETE FROM fault_progress")
        self.conn.execute("DELETE FROM proposal")
        self.conn.execute("DELETE FROM fault")
        self.conn.execute("UPDATE gate SET gate_status = 'ปกติ' WHERE gate_status = 'ชำรุด'")

    def clear_faults(self) -> None:
        """ลบเหตุและข้อเสนอที่ข้อก่อนหน้าสร้าง ให้ข้อถัดไปเริ่มจากฐานว่าง"""
        for table in ("app_basket", "line_ask", "fault_progress", "gate_event", "fault", "proposal"):
            self.conn.execute(f"DELETE FROM {table}")

    def _message(self, text: str, kind: str, at: str) -> int:
        return self.conn.execute(
            "INSERT INTO line_message (message_kind, raw_text, received_at, khaeng_name, khaeng_status)"
            " VALUES (?, ?, ?, ?, 'resolved')", (kind, text, at, KK),
        ).lastrowid

    def daily(self, body: str, head: str = HEAD, at: str = AT) -> list[dict]:
        text = head + body
        return srv.ingest_daily_report_into_db(
            self.conn, self._message(text, "daily_report", at), text, khaeng_name=KK, received_at=at, auto_apply=True
        )["created_proposals"]

    def incident(self, text: str, at: str = AT) -> list[dict]:
        return srv.ingest_incident_text_into_db(
            self.conn, self._message(text, "incident", at), text, khaeng_name=KK, received_at=at
        )["created_proposals"]

    def line(self, *texts: str, at_ms: int = 1798160400000) -> dict:
        """ส่งข้อความผ่านทางเดียวกับ webhook (25 ธ.ค. 2569)"""
        self.n = getattr(self, "n", 0)
        events = []
        for t in texts:
            self.n += 1
            events.append({
                "type": "message", "webhookEventId": f"ev-{self.n}", "replyToken": f"rt-{self.n}", "timestamp": at_ms + self.n * 1000,
                "source": {"type": "group", "groupId": "Cfake", "userId": "Ufake"},
                "message": {"type": "text", "id": f"m{self.n}", "text": t},
            })
        self.conn.commit()
        return srv._process_line_webhook_events(self.ctx, events)

    def faults(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT f.*, g.km FROM fault f JOIN gate g ON g.id = f.gate_id ORDER BY f.id")]

    def proposals(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM proposal ORDER BY id")]


def payload(p: dict) -> dict:
    return json.loads(p["proposed_payload_json"])


class TestReadTelegram(unittest.TestCase):
    def read(self, text: str) -> tuple[str, str, str, str]:
        t = plr.read_telegrams(text, "2026-12-25")
        return t.report, t.report_date, t.cancel, t.cancel_date

    def test_two_telegrams_in_one_line(self) -> None:
        self.assertEqual(self.read(f"กม.{KM} {TWO}"), ("กข.04", "23 ธ.ค. 69", "กข.05", "24 ธ.ค. 69"))
        self.assertEqual(plr.read_telegrams(TWO, "2026-12-25").cancel_time, "15.00")

    def test_ways_of_writing_two_telegrams(self) -> None:
        want = ("กข.04", "23 ธ.ค. 69", "กข.05", "24 ธ.ค. 69")
        for text in (
            "คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 แก้ไขแล้ว โทรเลข กข.05 ลว.24 ธ.ค. 69",
            "คานไม่ลง โทรเลขแจ้ง กข.04 ลว.23 ธ.ค. 69 โทรเลขยกเลิก กข.05 ลว.24 ธ.ค. 69",
            "คานไม่ลง โทรเลขแจ้งขัดข้อง กข.04 ลงวันที่ 23 ธ.ค. 69 ยกเลิกขัดข้อง กข.05 ลงวันที่ 24 ธ.ค. 69",
            "คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 แก้ไขแเล้ว กข.05 ลว.24 ธ.ค. 69",
            "คานไม่ลง โทรเลข ที่ กข.04 ลว 23 ธ.ค. 69 แก้ไขเรียบร้อย ตาม ที่ กข.05 ลว 24 ธ.ค. 69",
            "คานไม่ลง แก้ไขแล้ว โทรเลขยกเลิก กข.05 ลว.24 ธ.ค. 69 โทรเลขแจ้ง กข.04 ลว.23 ธ.ค. 69",
        ):
            with self.subTest(text):
                self.assertEqual(self.read(text), want)

    def test_fixed_word_is_never_a_telegram(self) -> None:
        for text in ("คานไม่ลง โทรเลข แก้ไขแล้ว", "คานไม่ลง โทรเลข แก้ไขแเล้ว ลว.24 ธ.ค. 69", "คานไม่ลง โทรเลขแก้ไขแล้ว"):
            with self.subTest(text):
                t = plr.read_telegrams(text, "2026-12-25")
                self.assertEqual((t.report, t.cancel), ("", ""))

    def test_words_that_mean_no_telegram(self) -> None:
        for word in ("ยังไม่ได้รับ", "รอแจ้ง", "ไม่มีโทรเลข", "รอ", "ยังไม่มี", "ไม่มี", "รอ นสน.แจ้ง", "- ลว.24 ธ.ค. 69"):
            with self.subTest(word):
                t = plr.read_telegrams(f"คานไม่ลง โทรเลข {word}", "2026-12-25")
                self.assertEqual((t.report, t.cancel), ("", ""))

    def test_number_shapes(self) -> None:
        for text, number in (
            ("ตาม ท.นสน.กข. เลขที่ 03 ลว.23 ธ.ค. 69", "ท.นสน.กข. เลขที่ 03"),
            ("ท.นสน.กข. 03 ลว.23 ธ.ค. 69", "ท.นสน.กข. 03"),
            ("โทรเลข ท.นสน.กข.03 ลว.23 ธ.ค. 69", "ท.นสน.กข.03"),
            ("โทรเลข กข. 8 ลว.23 ธ.ค. 69", "กข. 8"),
            ("โทรเลขที่ กข.03 ลว.23 ธ.ค. 69", "กข.03"),
            ("โทรเลข กข.20/2569 ลว.23 ธ.ค. 69", "กข.20/2569"),
            ("โทรเลข 91 ลว.23 ธ.ค. 69", "91"),
            ("โทรเลข กข.๐๔ ลว.๒๓ ธ.ค. ๖๙", "กข.04"),
        ):
            with self.subTest(text):
                self.assertEqual(self.read(f"กม.{KM} คานไม่ลง {text}")[:2], (number, "23 ธ.ค. 69"))

    def test_other_numbers_are_not_telegrams(self) -> None:
        for text in (
            f"กม.{KM} คานไม่ลง", "คานไม่ลง เวลา 15.00 น.", "ก.1 เสีย 1 แห่ง", "คานไม่ลง โทรเลข 23 ธ.ค. 69", "คานไม่ลง ลว.23 ธ.ค. 69",
        ):
            with self.subTest(text):
                self.assertEqual(self.read(text)[0], "")

    def test_date_shapes(self) -> None:
        for raw, want in (
            ("14/12/69", "14 ธ.ค. 69"), ("14/12/2569", "14 ธ.ค. 2569"), ("14-12-69", "14 ธ.ค. 69"),
            ("14 ธ.ค 10.20 น.", "14 ธ.ค. 69"), ("14 ธ.ค. 10:20 น.", "14 ธ.ค. 69"), ("14 ธค 69 10.20 น.", "14 ธ.ค. 69"),
            ("14 ธันวาคม 2569", "14 ธันวาคม 2569"), ("14 ธ.ค.69", "14 ธ.ค. 69"), ("14 ธ.ค.", "14 ธ.ค. 69"),
        ):
            with self.subTest(raw):
                self.assertEqual(plr.date_to_iso(self.read(f"คานไม่ลง โทรเลข กข.04 ลว.{raw}")[1]), "2026-12-14")
                self.assertEqual(plr.date_to_iso(want), "2026-12-14")

    def test_date_without_year_near_new_year(self) -> None:
        t = plr.read_telegrams("โทรเลข กข.04 ลว.30 ธ.ค 10.20 น.", "2027-01-02")
        self.assertEqual(plr.date_to_iso(t.report_date), "2026-12-30")


class TestWords(unittest.TestCase):
    def test_says_fixed(self) -> None:
        for text in ("แก้ไขแล้ว", "แก้ไขแเล้ว", "เเก้ไขเเล้ว", "แก้ไขปกติเวลา 15.00 น.", "แก้ไขแล้วเสร็จ", "แก้ไขเสร็จ", "แก้ไขเรียบร้อย", "แก้ไขได้แล้ว"):
            with self.subTest(text):
                self.assertEqual(plr.extract_work_status(f"คานไม่ลง {text}"), "แก้ไขแล้ว")

    def test_not_fixed_yet(self) -> None:
        for text in ("รอแก้ไข", "กำลังแก้ไข", "ยังไม่ได้แก้ไข", "แก้ไขไม่ได้", "ยังไม่แก้ไขแล้วเสร็จ", "รอการแก้ไขแล้วเสร็จ"):
            with self.subTest(text):
                self.assertNotEqual(plr.extract_work_status(f"คานไม่ลง {text}"), "แก้ไขแล้ว")

    def test_beam_does_not_rise(self) -> None:
        self.assertEqual(plr.extract_symptom("คานไม่ขึ้น"), "คานลงแล้วไม่ขึ้น")

    def test_theft_words_do_not_match_place_names(self) -> None:
        self.assertEqual(plr.extract_cause("ถูกโจรกรรมสายไฟ"), "โจรกรรม/ทำลายทรัพย์สิน")
        for text in ("หลักสมมติ คานไม่ลง", "ชุมชนสมมติ คานไม่ลง", "ลักษณะคานไม่ลง"):
            self.assertEqual(plr.extract_cause(text), "ไม่ทราบสาเหตุ", text)

    def test_choices_read_negatives_first(self) -> None:
        self.assertIsNone(lp.normalize_choice("usability", "ไม่ปกติ"))
        self.assertIsNone(lp.normalize_choice("usability", "ผิดปกติ"))
        for text in ("งดใช้งาน", "งดใช้เครื่องกั้น", "ไม่สามารถใช้งานได้", "ใช้การไม่ได้"):
            self.assertEqual(lp.normalize_choice("usability", text), "ใช้ไม่ได้", text)
        self.assertEqual(lp.normalize_choice("watchkeeper", "จัดคนเข็นแผง"), "จัดแล้ว")
        self.assertEqual(lp.normalize_choice("watchkeeper", "ยังไม่ได้จัดคนเข็นแผง"), "ยังไม่จัด")


class TestPatternFields(unittest.TestCase):
    def fields(self, body: str, head: str = f"แจ้งเสีย แขวงขอนแก่น กม.{KM}") -> dict:
        return lp.parse_report(f"{head}\n{body}", [KK])["fields"]

    def test_labelled_value_is_not_overwritten(self) -> None:
        f = self.fields("อาการ คานไม่ลง\nสภาพ ใช้ไม่ได้\nจัดคนเฝ้า จัดแล้ว\nรอตรวจ ก่อนหน้านี้ใช้งานได้ปกติ")
        self.assertEqual(f["usability"], "ใช้ไม่ได้")
        f = self.fields("ใช้ได้ปกติ\nสภาพ ใช้ไม่ได้")
        self.assertEqual(f["usability"], "ใช้ไม่ได้")

    def test_not_normal_is_asked_again(self) -> None:
        r = lp.parse_report(f"แจ้งเสีย แขวงขอนแก่น กม.{KM}\nอาการ คานไม่ลง\nสภาพ ไม่ปกติ\nจัดคนเฝ้า จัดแล้ว", [KK])
        self.assertIn("usability", lp.missing_fields(r))

    def test_plain_words_without_labels(self) -> None:
        f = self.fields("คานไม่ขึ้น\nงดใช้เครื่องกั้น\nจัดคนเข็นแผง")
        self.assertEqual((f["usability"], f["watchkeeper"]), ("ใช้ไม่ได้", "จัดแล้ว"))
        self.assertEqual(plr._normalize_symptom(f["symptom"]), "คานลงแล้วไม่ขึ้น")

    def test_repeated_free_text_is_kept(self) -> None:
        f = self.fields("หมายเหตุ เรื่องแรก\nหมายเหตุ เรื่องที่สอง")
        self.assertIn("เรื่องแรก", f["note"])
        self.assertIn("เรื่องที่สอง", f["note"])

    def test_prefix_variants(self) -> None:
        for head, kind in (
            ("ขอแจ้งเสีย", "open_fault"), ("- แจ้งเสีย", "open_fault"), ("แจ้ง เสีย", "open_fault"), ("แจงเสีย", "open_fault"),
            ("แจ้งใช้ใด้", "close"), ("แจ้งไช้ได้", "close"), ("แจ้งซ่อมเสร็จ", "close"), ("แจ้งซ่อม", "open_repair"),
            ("ความคีบหน้า", "progress"), ("สวัสดีครับ แจ้งเสีย", "open_fault"), ("ขออนุญาตแจ้งคืนดี", "close"),
            ("เรียนทุกท่าน\nแจ้งเสีย", "open_fault"),
        ):
            with self.subTest(head):
                r = lp.parse_report(f"{head} แขวงขอนแก่น กม.{KM}\nอาการ คานไม่ลง", [KK])
                self.assertEqual((r["kind"], r["raw_km"], r["khaeng_text"]), (kind, KM, KK))

    def test_words_that_only_look_like_a_prefix(self) -> None:
        for text in ("แจ้งเสียใจกับครอบครัว", "แจ้งเสียงดังที่สถานี", "แจ้งเพื่อทราบ"):
            self.assertFalse(lp.is_pattern_message(text), text)


class TestDailyReport(DbCase):
    def test_two_telegrams_close_with_the_cancel_one(self) -> None:
        self.daily(f"1) กม.{KM} {TWO}\n")
        [f] = self.faults()
        self.assertEqual(
            (f["report_telegram"], f["reported_at"], f["cancel_telegram"], f["cancelled_at"]),
            ("กข.04", "2026-12-23", "กข.05", "2026-12-24"),
        )

    def test_cancel_telegram_closes_the_open_fault(self) -> None:
        self.daily(f"1) กม.{KM} คานลงแล้วไม่ขึ้น โทรเลข กข.04 ลว.23 ธ.ค. 69 รอดำเนินการ\n")
        self.daily(f"1) กม.{KM} {TWO}\n")
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["cancel_telegram"], f["cancelled_at"]), ("กข.04", "กข.05", "2026-12-24"))

    def test_report_telegram_is_not_the_cancel_telegram(self) -> None:
        fixed = "คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 แก้ไขแล้ว\n"
        [p] = self.daily(f"1) กม.{KM} {fixed}")  # ไม่มีเหตุเปิด: ให้คนดู
        self.assertEqual((p["status"], self.faults()), ("pending", []))
        self.assertIn("โทรเลขยกเลิก", payload(p)["review_reason"])
        self.daily(f"1) กม.{KM2} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 รอดำเนินการ\n")
        self.daily(f"1) กม.{KM2} {fixed}")  # มีเหตุเปิด: ปิดด้วยวันของรายงาน ไม่ยืมเลขหรือวันของโทรเลขแจ้ง
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["cancel_telegram"], f["cancelled_at"]), ("กข.04", "ไม่มีข้อมูล", "2026-12-25"))

    def test_person_confirming_without_cancel_telegram_does_not_copy_the_report_one(self) -> None:
        [p] = self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 แก้ไขแล้ว\n")
        srv._apply_proposal_review(self.conn, p["id"], action="confirm", actor="ผู้ทดลอง", account_username="khonkaen", session_khaeng=KK)
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["cancel_telegram"]), ("กข.04", "ไม่มีข้อมูล"))

    def test_same_number_for_both_goes_to_review(self) -> None:
        [p] = self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 แก้ไขแล้ว กข.04 ลว.23 ธ.ค. 69\n")
        self.assertEqual(p["status"], "pending")

    def test_no_telegram_words_are_not_kept_as_a_number(self) -> None:
        for word in ("ยังไม่ได้รับ", "รอแจ้ง", "ไม่มีโทรเลข"):
            with self.subTest(word):
                self.clear_faults()
                [p] = self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข {word} รอดำเนินการ\n")
                self.assertEqual((p["status"], [f["report_telegram"] for f in self.faults()]), ("auto_applied", [None]))

    def test_out_of_use_words(self) -> None:
        for body in ("งดใช้งาน", "งดใช้เครื่องกั้น จัดคนเข็นแผง", "คานไม่ขึ้น งดใช้งาน"):
            with self.subTest(body):
                self.clear_faults()
                [p] = self.daily(f"1) กม.{KM} {body}\n")
                pl = payload(p)
                self.assertEqual((p["proposal_kind"], pl["usability"]), ("open_fault", "ใช้ไม่ได้"))
                self.assertEqual(pl["watchkeeper_status"], "จัดแล้ว" if "จัดคน" in body else "ยังไม่ระบุ")

    def test_fixed_but_still_broken_goes_to_review(self) -> None:
        [p] = self.daily(f"1) กม.{KM} {TWO} แต่ยังใช้ไม่ได้\n")
        self.assertEqual(p["status"], "pending")
        self.assertTrue(payload(p)["review_reason"])

    def test_cancelled_by_telegram_is_not_a_cancelled_gate(self) -> None:
        [p] = self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 ยกเลิก กข.05 ลว.24 ธ.ค. 69\n")
        self.assertEqual((p["proposal_kind"], payload(p).get("cancel_telegram")), ("open_fault", "กข.05"))

    def test_far_dates_go_to_review(self) -> None:
        for date in ("23 ธ.ค. 65", "23 ธ.ค. 79", "28 ธ.ค. 69"):
            with self.subTest(date):
                self.conn.execute("DELETE FROM proposal")
                [p] = self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.{date} รอดำเนินการ\n")
                self.assertEqual(p["status"], "pending")
                self.assertIn("วันที่", payload(p)["review_reason"])

    def test_old_but_plausible_open_fault_still_opens(self) -> None:
        [p] = self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ส.ค. 69 รอดำเนินการ\n")
        self.assertEqual(p["status"], "auto_applied")

    def test_report_date_far_from_today_does_not_confirm_a_day(self) -> None:
        for date in ("25 ม.ค. 69", "26 ธ.ค. 70"):
            self.daily(f"1) กม.{KM} คานไม่ลง\n", head=f"แจ้งสถานะเครื่องกั้นถนน แขวงขอนแก่น\nประจำวันที่ {date}\n")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM daily_confirmation WHERE method = 'line_auto'").fetchone()[0], 0)

    def test_report_date_with_slashes(self) -> None:
        self.daily(f"1) กม.{KM} คานไม่ลง\n", head="แจ้งสถานะเครื่องกั้นถนน แขวงขอนแก่น\nประจำวันที่ 24/12/69\n")
        self.assertEqual(
            self.conn.execute("SELECT confirm_date FROM daily_confirmation WHERE method = 'line_auto'").fetchone()[0], "2026-12-24")

    def test_typed_cause_and_note_stay_with_an_open_fault(self) -> None:
        self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69 รอดำเนินการ\n")
        self.daily(f"1) กม.{KM} คานไม่ลง สาเหตุ เฟืองแตก โทรเลข กข.04 ลว.23 ธ.ค. 69 รอดำเนินการ\n")
        self.assertEqual(self.faults()[0]["cause"], "กลไกคาน")


class TestOcr(DbCase):
    def read(self, item: dict) -> dict:
        res = plr.generate_proposals_from_ocr_payload(
            {"is_daily_report": True, "image_category": "daily_report", "khaeng_name": KK, "report_date": "25 ธ.ค. 69",
             "resolved_items": [{"km": KM, "symptom_or_cause": "คานไม่ลง", **item}]},
            [dict(r) for r in self.conn.execute("SELECT * FROM gate WHERE khaeng = ?", (KK,))], [], [KK],
        )
        return res["proposals"][0]["proposed_payload"]

    def test_close_telegram_is_not_used_as_the_report_one(self) -> None:
        p = self.read({"open_telegram": "", "open_date": "23 ธ.ค. 69", "close_telegram": "กข.05", "close_date": "24 ธ.ค. 69"})
        self.assertEqual((p["report_telegram"], p["cancel_telegram"]), ("—", "กข.05"))

    def test_no_telegram_words(self) -> None:
        p = self.read({"open_telegram": "กข.04", "open_date": "23 ธ.ค. 69", "close_telegram": "ยังไม่ได้รับ", "close_date": ""})
        self.assertFalse(p.get("cancel_telegram"))
        self.assertTrue(p["review_reason"])


class TestLiveMessages(DbCase):
    FULL = f"แจ้งเสีย แขวงขอนแก่น กม.{KM}\nอาการ คานไม่ลง\nสภาพ ใช้ไม่ได้\nจัดคนเฝ้า จัดแล้ว\nโทรเลข กข.04 ลว.24 ธ.ค 10.20 น."

    def test_date_without_year(self) -> None:
        self.line(self.FULL)
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["reported_at"]), ("กข.04", "2026-12-24"))

    def test_waiting_for_telegram_is_not_a_telegram(self) -> None:
        for word in ("ยังไม่ได้รับ", "รอแจ้ง", "ไม่มีโทรเลข"):
            with self.subTest(word):
                self.clear_faults()
                self.line(self.FULL.replace("กข.04 ลว.24 ธ.ค 10.20 น.", word))
                self.assertEqual([f["report_telegram"] for f in self.faults()], [None])

    def test_close_keeps_labelled_report_telegram_apart(self) -> None:
        self.line(self.FULL)
        self.line(f"แจ้งใช้ได้ แขวงขอนแก่น กม.{KM}\nโทรเลขแจ้ง กข.04 ลว.24 ธ.ค. 69\nโทรเลขยกเลิก กข.05 ลว.25 ธ.ค. 69")
        [f] = self.faults()
        self.assertEqual((f["report_telegram"], f["cancel_telegram"], f["cancelled_at"]), ("กข.04", "กข.05", "2026-12-25"))

    def test_report_telegram_does_not_close(self) -> None:
        self.line(self.FULL)
        self.line(f"แจ้งใช้ได้ แขวงขอนแก่น กม.{KM}\nโทรเลข กข.04 ลว.24 ธ.ค. 69")
        self.assertIsNone(self.faults()[0]["cancel_telegram"])

    def test_progress_keeps_cause_parts_and_note(self) -> None:
        self.line(self.FULL)
        self.line(f"ความคืบหน้า แขวงขอนแก่น กม.{KM}\nสถานะ รออะไหล่\nสาเหตุ เฟืองแตก\nอะไหล่ เฟืองชุดสมมติ\nหมายเหตุ นัดช่างสมมติ\nโทรเลข กข.04 ลว.24 ธ.ค. 69")
        [f] = self.faults()
        self.assertEqual((f["cause"], f["spare_parts"], f["repair_status"]), ("กลไกคาน", "เฟืองชุดสมมติ", "รออะไหล่"))
        note = self.conn.execute("SELECT note FROM fault_progress WHERE fault_id = ? ORDER BY id DESC", (f["id"],)).fetchone()[0]
        self.assertIn("นัดช่างสมมติ", note)

    def test_note_only_progress_is_not_dropped(self) -> None:
        self.line(self.FULL)
        self.line(f"ความคืบหน้า แขวงขอนแก่น กม.{KM}\nหมายเหตุ นัดช่างสมมติ")
        self.assertTrue(any("นัดช่างสมมติ" in p["proposed_payload_json"] and p["proposal_kind"] == "fault_progress" for p in self.proposals()))

    def test_cause_not_in_the_list_is_kept_as_typed(self) -> None:
        self.line(self.FULL + "\nสาเหตุ นกสมมติทำรัง")
        [p] = self.proposals()
        self.assertIn("สาเหตุที่พิมพ์: นกสมมติทำรัง", payload(p)["note"])

    def test_repair_item_sends_cause_and_note_to_basket(self) -> None:
        self.line(f"แจ้งซ่อม แขวงขอนแก่น กม.{KM}\nรายการ ไฟวาบสมมติ\nสาเหตุ หลอดขาด\nหมายเหตุ รอเบิก")
        row = self.conn.execute("SELECT cause, note FROM app_basket").fetchone()
        self.assertEqual((row["cause"], row["note"]), ("หลอดขาด", "รอเบิก"))

    def test_unread_line_is_not_lost(self) -> None:
        self.line(self.FULL + "\nประโยคสมมติที่ไม่มีหัวข้อ")
        [p] = self.proposals()
        self.assertEqual(p["status"], "pending")
        self.assertIn("ประโยคสมมติที่ไม่มีหัวข้อ", payload(p)["review_reason"])

    def test_polite_endings_do_not_block(self) -> None:
        self.line(self.FULL + "\nขอบคุณครับ")
        self.assertEqual(self.proposals()[0]["status"], "auto_applied")

    def test_two_matters_in_one_message(self) -> None:
        other = self.FULL.replace(KM, KM2).replace("กข.04", "กข.06").replace(" แขวงขอนแก่น", "")
        self.line(self.FULL + "\n" + other)
        self.assertEqual(sorted((f["km"], f["report_telegram"]) for f in self.faults()), [(KM, "กข.04"), (KM2, "กข.06")])

    def test_incomplete_second_matter_waits_for_a_person(self) -> None:
        self.line(self.FULL + f"\nแจ้งซ่อม กม.{KM2}\nประโยคสมมติ")
        self.assertEqual([f["km"] for f in self.faults()], [KM])
        self.assertTrue(any(p["status"] == "pending" and "ประโยคสมมติ" in p["proposed_payload_json"] for p in self.proposals()))

    def test_plain_text_with_two_gates(self) -> None:
        ps = self.incident(f"กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.24 ธ.ค. 69 กม.{KM2} คานลงช้า โทรเลข กข.06 ลว.24 ธ.ค. 69")
        self.assertEqual([(p["raw_km"], payload(p)["report_telegram"]) for p in ps], [(KM, "กข.04"), (KM2, "กข.06")])

    def test_plain_text_far_date(self) -> None:
        [p] = self.incident(f"กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.24 ก.ย. 69")
        self.assertEqual(p["status"], "pending")


class TestBasketTelegram(unittest.TestCase):
    def test_split(self) -> None:
        self.assertEqual(bsk.split_telegram("ที่ กข.91"), ("กข.", "91"))
        self.assertEqual(bsk.split_telegram("ท.นสน.กข. เลขที่ 03"), ("ท.นสน.กข.", "03"))
        self.assertEqual(bsk.split_telegram("91"), ("", "91"))
        self.assertEqual(bsk.split_telegram("ยังไม่ได้รับ 91"), ("", ""))


class TestOrgStartingWithVowel(DbCase):
    ORGS = ("โอ.", "าญ.", "เอ.", "แอ.", "ใอ.", "ไอ.")

    def test_one_telegram(self) -> None:
        for org in self.ORGS:
            for text in (f"คานไม่ลง โทรเลข {org}04 ลว.23 ธ.ค. 69", f"คานไม่ลง ตาม ท.นสน.{org} เลขที่ 04 ลงวันที่ 23 ธ.ค. 69",
                         f"คานไม่ลง โทรเลข{org}04 ลว.23 ธ.ค. 69", f"คานไม่ลง {org}04 ลว.23 ธ.ค. 69"):
                with self.subTest(text):
                    t = plr.read_telegrams(text, "2026-12-25")
                    self.assertIn(org, t.report)
                    self.assertEqual((t.report_date, t.cancel), ("23 ธ.ค. 69", ""))

    def test_two_telegrams(self) -> None:
        for org in self.ORGS:
            with self.subTest(org):
                t = plr.read_telegrams(f"กม.{KM} {TWO}".replace("กข.", org), "2026-12-25")
                self.assertEqual((t.report, t.report_date), (f"{org}04", "23 ธ.ค. 69"))
                self.assertEqual((t.cancel, t.cancel_date, t.cancel_time), (f"{org}05", "24 ธ.ค. 69", "15.00"))

    def test_number_without_dot(self) -> None:
        self.assertEqual(plr.read_telegrams("คานไม่ลง โทรเลข โอ04 ลว.23 ธ.ค. 69").report, "โอ04")

    def test_words_with_a_leading_vowel_are_not_telegrams(self) -> None:
        for text in ("คานไม่ลง โทร.1234", "เสา.12 คานไม่ลง", "แจ้งเมื่อ 14 เม.ย. 69 คานไม่ลง", "เวลา.10 คานไม่ลง"):
            with self.subTest(text):
                t = plr.read_telegrams(text, "2026-12-25")
                self.assertEqual((t.report, t.cancel), ("", ""))

    def test_daily_report_opens_and_closes(self) -> None:
        self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข โอ.04 ลว.23 ธ.ค. 69\n")
        self.assertEqual([f["report_telegram"] for f in self.faults()], ["โอ.04"])
        self.daily(f"1) กม.{KM} คานไม่ลง แก้ไขแล้ว ยกเลิก โอ.05 ลว.24 ธ.ค. 69\n")
        self.assertEqual([(f["report_telegram"], f["cancel_telegram"]) for f in self.faults()], [("โอ.04", "โอ.05")])

    def test_basket_splits_number(self) -> None:
        self.assertEqual(bsk.split_telegram("าญ.04"), ("าญ.", "04"))


class TestOrgLikeMonthOrWord(DbCase):
    """ตัวย่อสถานีที่ขึ้นต้นด้วย ะ หรือสะกดเหมือนเดือนและคำอื่น"""

    A_ORGS = tuple(f"ะ{c}." for c in "กคจทนบปมรวสอ")
    MONTH_ORGS = ("กค.", "กย.", "ตค.", "พค.", "พย.", "มค.", "สค.")
    ORGS = (*A_ORGS, *MONTH_ORGS, "กม.", "รอ.", "ลว.")

    def test_two_telegrams(self) -> None:
        for org in self.ORGS:
            with self.subTest(org):
                t = plr.read_telegrams(f"กม.{KM} {TWO}".replace("กข.05", "โทรเลข กข.05").replace("กข.", org), "2026-12-25")
                self.assertEqual((t.report, t.report_date), (f"{org}04", "23 ธ.ค. 69"))
                self.assertEqual((t.cancel, t.cancel_date, t.cancel_time), (f"{org}05", "24 ธ.ค. 69", "15.00"))

    def test_dated_without_the_word_telegram(self) -> None:
        for org in (*self.A_ORGS, *self.MONTH_ORGS, "รอ.", "ลว."):
            for text in (f"คานไม่ลง {org}04 ลว.23 ธ.ค. 69", f"กม.{KM} {org} 04 ลงวันที่ 23 ธ.ค. 69", f"กม.504+642.35 {org}69 ลว.23 ธ.ค. 69"):
                with self.subTest(text):
                    t = plr.read_telegrams(text, "2026-12-25")
                    self.assertTrue(t.report.startswith(org), t)
                    self.assertEqual((t.report_date, t.cancel), ("23 ธ.ค. 69", ""))

    def test_announced_without_a_date(self) -> None:
        for org in (*self.A_ORGS, *self.MONTH_ORGS, "รอ."):
            for text in (f"คานไม่ลง โทรเลข {org}04", f"คานไม่ลง โทรเลขที่ {org}04", f"คานไม่ลง ท.{org}04"):
                with self.subTest(text):
                    self.assertIn(f"{org}04", plr.read_telegrams(text, "2026-12-25").report)

    def test_number_is_a_real_number(self) -> None:
        for org in self.ORGS:
            with self.subTest(org):
                self.assertTrue(plr.is_telegram_number(f"{org}04"))
                self.assertEqual(bsk.split_telegram(f"{org}04"), (org, "04"))
        self.assertFalse(plr.is_telegram_number("รอ 91"))

    def test_dates_places_and_words_are_not_telegrams(self) -> None:
        for text in (
            "คานไม่ลง เมื่อ 23 กค.69", "คานไม่ลง ลว.23 พย.69", "คานไม่ลง โทรเลข ลว.23 ธ.ค. 69", "คานไม่ลง โทรเลข ลว.23/12/69",
            "คานไม่ลง โทรเลข ลว.23 ธันวา 69", "คานไม่ลง เดือน กค.69", "คานไม่ลง ก.ค. 69 ลว.23 ธ.ค. 69", "คานไม่ลง โทรเลข ส.ค. 69",
            "คานไม่ลง 23 สค.69 ลว.24 ธ.ค. 69", "คานไม่ลง โทรเลข สค.69", "ยกเลิก กม.537 คานไม่ลง", "โทรเลขแจ้ง กม.537 คานไม่ลง",
            "กม.537 ลว.23 ธ.ค. 69", "รอ.2 วัน", "คานไม่ลง รอโทรเลข", "แจ้งเมื่อ พย.69 คานไม่ลง",
        ):
            with self.subTest(text):
                t = plr.read_telegrams(text, "2026-12-25")
                self.assertEqual((t.report, t.cancel), ("", ""))

    def test_daily_report_opens_and_closes(self) -> None:
        for org in ("ะน.", "กค.", "รอ."):
            with self.subTest(org):
                self.conn.execute("DELETE FROM app_basket")
                self.conn.execute("DELETE FROM fault_progress")
                self.conn.execute("DELETE FROM proposal")
                self.conn.execute("DELETE FROM fault")
                self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข {org}04 ลว.23 ธ.ค. 69\n")
                self.assertEqual([f["report_telegram"] for f in self.faults()], [f"{org}04"])
                self.daily(f"1) กม.{KM} คานไม่ลง แก้ไขแล้ว ยกเลิก {org}05 ลว.24 ธ.ค. 69\n")
                self.assertEqual([(f["report_telegram"], f["cancel_telegram"]) for f in self.faults()], [(f"{org}04", f"{org}05")])


class TestFixedDateAfterDetail(DbCase):
    LINE = "คานไม่ลง แก้ไขแล้ว เปลี่ยนฟิวส์ เวลา 13.30 น. วันที่ 24 ธ.ค.69 ไม่มีโทรเลข"

    def test_date_and_time_are_read(self) -> None:
        t = plr.read_telegrams(self.LINE, "2026-12-25")
        self.assertEqual((t.cancel, t.cancel_date, t.cancel_time, t.report), ("", "24 ธ.ค. 69", "13.30", ""))

    def test_closes_the_open_fault_with_that_date(self) -> None:
        self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69\n")
        self.daily(f"1) กม.{KM} {self.LINE}\n")
        f = self.faults()[0]
        self.assertEqual((f["cancel_telegram"], f["cancelled_at"][:10]), ("ไม่มีข้อมูล", "2026-12-24"))

    def test_other_dates_are_not_taken_and_reason_says_so(self) -> None:
        for text in ("คานไม่ลง แก้ไขแล้ว แจ้งเมื่อวันที่ 23 ธ.ค. 69", "คานไม่ลง แก้ไขแล้ว รอเปลี่ยนอะไหล่ วันที่ 28 ธ.ค. 69"):
            with self.subTest(text):
                facts = plr.read_item_facts(text, received_at=AT)
                self.assertEqual(plr.read_telegrams(text, "2026-12-25").cancel_date, "")
                self.assertTrue(any("ไม่แน่ใจว่าเป็นวันยกเลิก" in r for r in facts["reasons"]), facts["reasons"])


class TestLongStandingFault(DbCase):
    """เหตุที่ค้างเกินหนึ่งปีและเปิดอยู่บนเว็บแล้ว เกณฑ์อายุวันที่ต้องไม่ขวาง"""

    def setUp(self) -> None:
        super().setUp()
        self.daily(f"1) กม.{KM} คานไม่ลง โทรเลข กข.04 ลว.23 ธ.ค. 69\n")
        self.conn.execute("UPDATE fault SET reported_at = '2025-06-10'")

    OLD = "คานไม่ลง โทรเลข กข.04 ลว.10 มิ.ย. 68"

    def test_progress(self) -> None:
        for sent in (self.daily, lambda body: self.incident(body.replace("1) ", ""))):
            self.conn.execute("UPDATE fault SET repair_status = 'รอดำเนินการ'")
            sent(f"1) กม.{KM} {self.OLD} รออะไหล่\n")
            self.assertEqual(self.faults()[0]["repair_status"], "รออะไหล่")

    def test_close(self) -> None:
        self.daily(f"1) กม.{KM} {self.OLD} แก้ไขแล้ว กข.05 ลว.24 ธ.ค. 69\n")
        self.assertEqual([f["cancel_telegram"] for f in self.faults()], ["กข.05"])

    def test_old_cancel_date_still_needs_a_person(self) -> None:
        self.daily(f"1) กม.{KM} {self.OLD} แก้ไขแล้ว กข.05 ลว.24 ธ.ค. 68\n")
        self.assertIsNone(self.faults()[0]["cancel_telegram"])


if __name__ == "__main__":
    unittest.main()

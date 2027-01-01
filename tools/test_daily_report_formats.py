#!/usr/bin/env python3
"""ทดสอบการอ่านรายงานประจำวันหลายรูปแบบ (issue #57) ข้อความทั้งหมดแต่งขึ้น ไม่ใช่ข้อความจริงจากกลุ่ม LINE"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import daily_report_lines as drl
import parse_line_report as plr
import seeded_test_db
import server as srv

HEAD = "แจ้งสถานะเครื่องกั้นถนน แขวงขอนแก่น\nประจำวันที่ 5 ธ.ค. 69\n"


class DailyReportCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        reg = json.loads((ROOT / "data" / "registry_khonkaen.json").read_text(encoding="utf-8"))
        cls.gates = [{**g, "id": i} for i, g in enumerate(reg["gates"], start=1)]

    def read(self, body: str, head: str = HEAD) -> dict:
        return plr.generate_proposals_from_daily_report(head + body, self.gates, [])

    def opened(self, res: dict) -> list[str]:
        return [
            p["proposed_payload"].get("km") or p["raw_km"]
            for p in res["proposals"]
            if p["proposal_kind"] == "open_fault" and not p["proposed_payload"].get("unread_line")
        ]

    def unread(self, res: dict) -> list[dict]:
        return [p for p in res["proposals"] if p["proposed_payload"].get("unread_line")]

    def assertRead(self, body: str, kms: list[str], unread: int = 0) -> dict:
        res = self.read(body)
        self.assertEqual(self.opened(res), kms)
        self.assertEqual(res["items_count"], len(kms))
        self.assertEqual(res["unread_count"], unread, [p["proposed_payload"]["raw_text"] for p in self.unread(res)])
        self.assertEqual(len(self.unread(res)), unread)
        return res


class TestItemFormats(DailyReportCase):
    def test_items_without_number(self) -> None:
        res = self.assertRead(
            "กม.481+724.00 คานลงช้า โทรเลข ทด.01 ลว.4 ธ.ค.69 รอดำเนินการ\n"
            "- กม.504+642.00 คานไม่ลง โทรเลข ทด.02 ลว.5 ธ.ค.69 รออะไหล่\n",
            ["481+724.00", "504+642.00"],
        )
        p = res["proposals"][0]["proposed_payload"]
        self.assertEqual((p["symptom"], p["report_telegram"], p["reported_at"]), ("คานลงช้า", "ทด.01", "4 ธ.ค. 69"))

    def test_nested_and_dotted_numbers(self) -> None:
        self.assertRead(
            "2. เครื่องกั้นถนน\n2.1 เครื่องกั้นชำรุด\n"
            "2.1.1 กม.481+724.00 คานลงช้า รอดำเนินการ\n"
            "2.1.2 กม.504+642.00 คานไม่ลง รออะไหล่\n"
            "3. กม.539+715.50 ไฟวาบไม่ติด\n(4) กม.586+000 คานไม่ลง\n",
            ["481+724.00", "504+642.00", "539+715.50", "586+000"],
        )

    def test_km_without_prefix_word(self) -> None:
        self.assertRead(
            "1) 481+724.00 คานลงช้า\n504 + 642.00 คานไม่ลง\n1.539+715.50 คานลงช้า\n",
            ["481+724.00", "504+642.00", "539+715.50"],
        )

    def test_km_with_trailing_dot(self) -> None:
        self.assertRead(
            "กม. 481+724.00. คานลงช้า\n2.1 กม.504+642. คานไม่ลง\nกม..539+715.50.\nคานลงช้า\n",
            ["481+724.00", "504+642.00", "539+715.50"],
        )

    def test_many_km_sharing_one_description(self) -> None:
        res = self.assertRead(
            "1) กม.481+724.00, 504+642.00 และ กม.539+715.50 คานไม่ลง โทรเลข ทด.03 ลว.5 ธ.ค.69\n",
            ["481+724.00", "504+642.00", "539+715.50"],
        )
        self.assertEqual({p["proposed_payload"]["report_telegram"] for p in res["proposals"]}, {"ทด.03"})

    def test_many_km_each_with_own_description(self) -> None:
        res = self.assertRead(
            "กม.481+724.00 คานลงช้า โทรเลข ทด.01 ลว.4 ธ.ค.69 กม.504+642.00 คานไม่ลง โทรเลข ทด.02 ลว.5 ธ.ค.69\n",
            ["481+724.00", "504+642.00"],
        )
        got = [(p["proposed_payload"]["symptom"], p["proposed_payload"]["report_telegram"]) for p in res["proposals"]]
        self.assertEqual(got, [("คานลงช้า", "ทด.01"), ("คานไม่ลง", "ทด.02")])

    def test_description_before_many_km(self) -> None:
        self.assertRead(
            "ข.1 = 65 แห่ง ปกติ 63 ชำรุด 2 กม.481+724.00 (สถานีสมมติ ก) กม.504+642.00 (สถานีสมมติ ข)\n",
            ["481+724.00", "504+642.00"],
        )

    def test_km_mentioned_as_reference_is_not_an_item(self) -> None:
        self.assertRead("1) กม.481+724.00 คานลงช้า ใช้อะไหล่จาก กม.504+642.00\n", ["481+724.00"])

    def test_detail_line_wins_over_summary_line_of_same_gate(self) -> None:
        res = self.assertRead(
            "ข.1 = 65 แห่ง ปกติ 64 เสีย 1 กม.481+724.00\n1) กม.481+724.00 คานลงช้า โทรเลข ทด.01 ลว.4 ธ.ค.69\n",
            ["481+724.00"],
        )
        self.assertEqual(res["proposals"][0]["proposed_payload"]["report_telegram"], "ทด.01")

    def test_description_on_following_line(self) -> None:
        res = self.assertRead("กม.481+724.00\n   คานลงช้า เวลา 20.00 น.\n   20.30 น. รอดำเนินการ\n", ["481+724.00"])
        self.assertEqual(res["proposals"][0]["proposed_payload"]["symptom"], "คานลงช้า")


class TestLinesThatMustNotOpenFault(DailyReportCase):
    def test_cancelled_and_under_construction(self) -> None:
        for body in (
            "1) กม.481+724.00 ยกเลิกแล้ว\n",
            "กม.481+724.00 ยกเลิกใช้งาน\n",
            "เครื่องกั้นที่ยกเลิก 1 แห่ง\n1) กม.481+724.00\n",
            "2.2 อยู่ระหว่างก่อสร้าง\n2.2.1 กม.481+724.00\n",
            "1) กม.481+724.00 กำลังก่อสร้าง\n",
            "กม.481+724.00 ปิดระบบ\n",
        ):
            with self.subTest(body):
                self.assertEqual(self.assertRead(body, [])["inactive_count"], 1)

    def test_not_in_use_only_proposes_registry_change(self) -> None:
        for body in ("1) กม.481+724.00 ไม่ได้ใช้งาน\n", "ไม่ได้ใช้งาน 1 แห่ง\n1) 481+724.00\n"):
            with self.subTest(body):
                res = self.assertRead(body, [])
                self.assertEqual([p["registry_change_kind"] for p in res["proposals"]], ["status_change"])

    def test_normal_summaries(self) -> None:
        self.assertRead(
            "ก.1 = 5 แห่ง ปกติ 5 เสีย -\nข.1 จำนวน 65 แห่ง ใช้งานได้ปกติ\nรวม 70 แห่ง ปกติ 70 ชำรุด 0\n"
            "ไม่มีเครื่องกั้นชำรุด\nเครื่องกั้นใช้งานได้ปกติทุกแห่ง\n1) กม.481+724.00 ใช้งานได้ปกติ\nกม.504+642.00 ปกติ\n"
            "จึงเรียนมาเพื่อโปรดทราบ\nขอบคุณครับ\n-----\n",
            [],
        )

    def test_section_state_ends_at_next_heading(self) -> None:
        self.assertRead(
            "ยกเลิก 1 แห่ง\n1) กม.481+724.00\nเครื่องกั้นชำรุด 1 แห่ง\n1) กม.504+642.00 คานไม่ลง\n", ["504+642.00"]
        )

    def test_cancel_telegram_is_not_a_cancelled_gate(self) -> None:
        res = self.assertRead("1) กม.481+724.00 คานลงช้า แก้ไขแล้ว โทรเลขยกเลิก ทด.09\n", ["481+724.00"])
        self.assertTrue(res["proposals"][0]["proposed_payload"]["is_closed_today"])

    def test_fault_caused_by_construction_still_opens(self) -> None:
        self.assertRead("1) กม.481+724.00 คานไม่ลง ผู้รับเหมากำลังก่อสร้างทำสายขาด\n", ["481+724.00"])


class TestStationSignals(DailyReportCase):
    def test_station_section_after_gate_items(self) -> None:
        res = self.assertRead(
            "1) กม.481+724.00 คานลงช้า\nอาณัติสัญญาณ\n1) สถานีสมมติ ก ประแจ 101 ไม่กลับ\n2) เสาสัญญาณ กม.504+642.00 ดับ\n"
            "เครื่องกั้นถนน\n1) กม.539+715.50 คานไม่ลง\n",
            ["481+724.00", "539+715.50"],
        )
        self.assertEqual(res["station_count"], 2)
        self.assertNotIn("ประแจ", res["proposals"][0]["proposed_payload"]["raw_text"])

    def test_station_line_without_heading(self) -> None:
        res = self.assertRead("1) กม.481+724.00 คานลงช้า\nสถานีสมมติ ข แทร็ค 3 ขัดข้อง\n", ["481+724.00"])
        self.assertEqual(res["station_count"], 1)

    def test_gate_cause_words_stay_with_gate(self) -> None:
        self.assertEqual(self.assertRead("1) กม.481+724.00 คานไม่ลง ไฟตอนขัดข้อง\n", ["481+724.00"])["station_count"], 0)


class TestUnreadLines(DailyReportCase):
    def one(self, body: str, kms: list[str] | None = None) -> dict:
        p = self.unread(self.assertRead(body, kms or [], unread=1))[0]
        self.assertIsNone(p["gate_id"])
        self.assertNotEqual(p["km_match_status"], "จับคู่ได้")
        self.assertTrue(p["proposed_payload"]["reason"])
        return p

    def test_fault_without_km(self) -> None:
        p = self.one("1) บ้านสมมติ คานไม่ลง\n")
        self.assertIn("กม.", p["proposed_payload"]["reason"])
        self.assertIn("บ้านสมมติ", p["proposed_payload"]["raw_text"])

    def test_unknown_text(self) -> None:
        self.one("ข้อความสมมติที่ไม่ตรงรูปแบบใด\n")

    def test_km_without_status_offers_the_gate_to_choose(self) -> None:
        p = self.one("กม.481+724.00 สถานีสมมติ\n")
        self.assertEqual(p["raw_km"], "481+724.00")
        self.assertEqual([c["km"] for c in p["proposed_payload"]["candidates"]], ["481+724.00"])

    def test_conflicting_status(self) -> None:
        self.one("1) กม.481+724.00 ยกเลิกแล้ว คานไม่ลง\n")

    def test_fault_inside_cancelled_section(self) -> None:
        self.one("ยกเลิก 1 แห่ง\n1) กม.481+724.00 คานไม่ลง\n")

    def test_item_in_fixed_section_without_own_status(self) -> None:
        self.one("-แก้ไขแล้วเสร็จ 1 แห่ง\n1) กม.481+724.00 คานลงช้า\n")

    def test_second_symptom_line_is_not_swallowed(self) -> None:
        self.one("1) กม.481+724.00 คานลงช้า\nบ้านสมมติ คานไม่ลง\n", ["481+724.00"])

    def test_signal_equipment_with_km_in_gate_section(self) -> None:
        self.one("1) กม.481+724.00 ประแจ 101 ชำรุด\n")


class TestTrickyLayouts(DailyReportCase):
    def test_date_time_and_count_lines_continue_the_item(self) -> None:
        res = self.assertRead(
            "1) กม.481+724.00 คานลงช้า\nวันที่ 4 ธ.ค. 69\nหม้อแปลงชำรุด 1 เครื่อง รออะไหล่\n", ["481+724.00"]
        )
        p = res["proposals"][0]["proposed_payload"]
        self.assertIn("4 ธ.ค. 69", p["raw_text"])
        self.assertEqual(p["repair_status"], "รออะไหล่")

    def test_cancelled_heading_covers_items_under_a_sub_heading(self) -> None:
        self.assertEqual(self.assertRead("เครื่องกั้นที่ยกเลิก\nสายสมมติ:\n1) กม.481+724.00\n", [])["inactive_count"], 1)

    def test_heading_with_zero_cancelled_is_still_a_fault_list(self) -> None:
        self.assertRead("ข.1 = 65 แห่ง ปกติ 64 เสีย 1 ยกเลิก -\n2.1 กม.481+724.00\n", ["481+724.00"])

    def test_mixed_heading_leaves_bare_item_to_a_person(self) -> None:
        self.assertRead("ข.1 = 65 แห่ง ปกติ 63 เสีย 1 ยกเลิก 1\n1) กม.481+724.00\n2) กม.504+642.00 คานไม่ลง\n", ["504+642.00"], unread=1)

    def test_unknown_line_with_count_and_fault_is_not_dropped(self) -> None:
        for body in ("บ้านสมมติ หม้อแปลงชำรุด 1 เครื่อง\n", "เครื่องกั้นบ้านสมมติ ขัดข้อง\n", "บ้านสมมติ ยกเลิก\n"):
            with self.subTest(body):
                self.assertRead(body, [], unread=1)

    def test_many_km_with_different_status_goes_to_review(self) -> None:
        self.assertRead("ข.1 เสีย 1 กม.481+724.00 ยกเลิก 1 กม.504+642.00\n", [], unread=1)

    def test_place_names_do_not_look_like_a_status(self) -> None:
        bad = []
        for path in sorted((ROOT / "data").glob("registry_*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            for g in data.get("gates", []):
                name = f"{g.get('between') or ''} {g.get('ton') or ''}"
                if drl._status(name) or drl._SIGNAL_RE.search(name):
                    bad.append(name)
        self.assertEqual(sorted(set(bad)), [])
        for name in ("ชุมชนสมมติ", "สถานีชนบทสมมติ", "บ้านเสียมสมมติ", "หลักสมมติ"):
            self.assertIsNone(drl._status(name), name)

    def test_station_line_does_not_absorb_the_next_gate(self) -> None:
        res = self.assertRead("สถานีสมมติ ประแจ 101 ไม่กลับ\nกม.481+724.00 คานลงช้า\n", ["481+724.00"])
        self.assertEqual(res["station_count"], 1)
        self.assertRead("บ้านสมมติ คานไม่ลง\n- กม.481+724.00 คานลงช้า\n", ["481+724.00"], unread=1)

    def test_telegram_number_with_slash_is_not_a_km(self) -> None:
        self.assertRead("1) โทรเลข ทด.20/2569 กม.481+724.00 คานลงช้า\n", ["481+724.00"])


class TestOldFormatUnchanged(DailyReportCase):
    def test_sample_report_counts(self) -> None:
        text = (ROOT / "data" / "source" / "รายงานประจำวัน-LINE-2569-11-09.txt").read_text(encoding="utf-8")
        new = plr.parse_daily_report(text, self.gates)
        old = plr.parse_line_message(text, self.gates)
        for it in new["items"] + old["items"]:
            it.pop("live")  # ตัวหนึ่งอ่านเป็นรายงานประจำวัน อีกตัวเป็นข้อความระหว่างวัน
        self.assertEqual(new["items"], old["items"])
        self.assertEqual(new["out_of_service"], old["out_of_service"])
        self.assertEqual(new["report_date"], old["report_date"])
        self.assertEqual((new["items_count"], new["unread_count"], new["station_count"]), (8, 0, 0))


class TestHatYaiAbbreviation(unittest.TestCase):
    def test_new_abbreviation_heading_and_telegram(self) -> None:
        reg = json.loads((ROOT / "data" / "registry_hatyai.json").read_text(encoding="utf-8"))
        gates = [{**g, "id": i} for i, g in enumerate(reg["gates"], start=1)]
        a, b = gates[0]["km"], gates[3]["km"]
        text = f"แจ้งสถานะเครื่องกั้นถนน สสญ.หใ.\nประจำวันที่ 5 ธ.ค. 69\n{a} คานไม่ลง โทรเลข หใ.12 ลว.4 ธ.ค.69\n2.1.1 กม.{b}. คานลงช้า\n"
        self.assertEqual(srv.classify_line_text(text), "daily_report")
        self.assertEqual(plr.detect_khaeng_in_text(text)[0], "หาดใหญ่")
        res = plr.generate_proposals_from_daily_report(text, gates, [])
        self.assertEqual([p["gate_id"] for p in res["proposals"]], [1, 4])
        self.assertEqual(res["unread_count"], 0)
        self.assertEqual(res["proposals"][0]["proposed_payload"]["report_telegram"], "หใ.12")


class TestClassify(unittest.TestCase):
    def test_chat_mentioning_daily_date_is_not_a_report(self) -> None:
        for text in (
            "ตารางเวรประจำวันที่ 5 ธ.ค. 69\nนายสมมติ หนึ่ง\nนายสมมติ สอง",
            "ตารางเวรเฝ้าเครื่องกั้น ประจำวันที่ 5 ธ.ค. 69\nกม.481+724.00 นายสมมติ หนึ่ง",
            "ขอเอกสารประจำวันที่ 5 ด้วยครับ",
            "เมนูอาหารประจำวันที่ 5 ธ.ค. 69",
        ):
            with self.subTest(text):
                self.assertEqual(srv.classify_line_text(text), "other")

    def test_real_reports_are_still_reports(self) -> None:
        for text in (
            HEAD + "ก.1 = 5 แห่ง ปกติ 5",
            "รายงานแขวงสมมติ ประจำวันที่ 5 ธ.ค. 69\n1) กม.481+724.00 คานลงช้า",
            "ประจำวันที่ 5 ธ.ค. 69\n481+724.00 คานลงช้า",
            "ประจำวันที่ 5 ธ.ค. 69\nข.1 = 65 แห่ง ปกติ 65 เสีย -",
            "รายงานเครื่องกั้น ประจำวันที่ 5 ธ.ค. 69\nไม่พบเหตุขัดข้อง",
            "เครื่องกั้นถนน ประจำวันที่ 5 ธ.ค. 69 ปกติทุกแห่ง",
        ):
            with self.subTest(text):
                self.assertEqual(srv.classify_line_text(text), "daily_report")


class TestIngest(unittest.TestCase):
    """รายงานจาก LINE ลงฐานข้อมูลชั่วคราว"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name)
        seeded_test_db.copy_to(base / "t.db")
        self.ctx = srv.AppContext(
            root=ROOT, db_path=base / "t.db", images_dir=base / "img", sql_path=base / "t.sql",
            channel_secret="x", internal_secret="y", allow_reset=True,
        )
        self.conn = self.ctx.connect()
        self.addCleanup(self.conn.close)

    def ingest(self, text: str, **kw: object) -> dict:
        mid = self.conn.execute(
            "INSERT INTO line_message (message_kind, raw_text, received_at, khaeng_name, khaeng_status)"
            " VALUES ('daily_report', ?, '2026-12-05T08:00:00+07:00', 'ขอนแก่น', 'resolved')",
            (text,),
        ).lastrowid
        return srv.ingest_daily_report_into_db(
            self.conn, mid, text, khaeng_name="ขอนแก่น", received_at="2026-12-05T08:00:00+07:00", **kw
        )

    def test_unread_lines_wait_for_review_and_never_auto_apply(self) -> None:
        before = self.conn.execute("SELECT COUNT(*) FROM fault").fetchone()[0]
        res = self.ingest(
            HEAD + "กม.539+715.50 สถานีสมมติ โทรเลข ทด.01 ลว.4 ธ.ค.69\nกม.150+987.80 ยกเลิกแล้ว\nบ้านสมมติ คานไม่ลง\n",
            auto_apply=True,
        )
        self.assertEqual((res["items_count"], res["unread_count"], res["inactive_count"]), (0, 2, 1))
        self.assertEqual([p["status"] for p in res["created_proposals"]], ["pending", "pending"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fault").fetchone()[0], before)

    def daily_state(self) -> tuple[list[str], int, str]:
        """(สถานะข้อเสนอ, จำนวนการยืนยันประจำวัน, เหตุผลที่ข้อความล่าสุด)"""
        return (
            [r[0] for r in self.conn.execute("SELECT status FROM proposal WHERE line_message_id IS NOT NULL ORDER BY id")],
            self.conn.execute("SELECT COUNT(*) FROM daily_confirmation WHERE line_message_id IS NOT NULL").fetchone()[0],
            self.conn.execute("SELECT khaeng_note FROM line_message ORDER BY id DESC LIMIT 1").fetchone()[0] or "",
        )

    def test_impossible_report_date_waits_in_every_format(self) -> None:
        before = self.daily_state()[0]
        res = self.ingest(
            "แจ้งสถานะเครื่องกั้นถนน แขวงขอนแก่น\nประจำวันที่ 31 พ.ย. 69\n"
            "กม.539+715.50. คานลงช้า\n2.1.1 481+724.00 คานไม่ลง โทรเลข ทด.01 ลว.4 ธ.ค.69\nบ้านสมมติ คานไม่ลง\n",
            auto_apply=True,
        )
        self.assertEqual((res["report_date"], res["items_count"], res["unread_count"]), ("31 พ.ย. 69", 2, 1))
        statuses, confirmed, note = self.daily_state()
        # รายการที่ไม่มีวันของตัวเองใช้วันที่รายงานซึ่งผิด จึงรอ ส่วนรายการที่มีวันจริงของตัวเองนำเข้าได้
        self.assertEqual(statuses[len(before):], ["pending", "auto_applied", "pending"])
        self.assertEqual(confirmed, 0)
        self.assertIn("อ่านวันที่ไม่ได้", note)
        waiting = [json.loads(p["proposed_payload_json"]) for p in res["created_proposals"] if p["status"] == "pending"]
        for payload in waiting:
            self.assertIn("31 พ.ย. 69", payload["review_reason"])
        self.assertTrue(waiting[1]["unread_line"] and waiting[1]["reason"])
        self.assertEqual(len(srv.latest_daily_report_reads(self.conn)), 1)

    def test_impossible_item_date_waits_without_stopping_the_rest(self) -> None:
        before = self.daily_state()[0]
        self.ingest(
            HEAD + "กม.539+715.50 คานลงช้า โทรเลข ทด.01 ลว.31 พ.ย.69\n481+724.00 คานไม่ลง โทรเลข ทด.02 ลว.4 ธ.ค.69\n",
            auto_apply=True,
        )
        statuses, confirmed, _ = self.daily_state()
        self.assertEqual(statuses[len(before):], ["pending", "auto_applied"])
        self.assertEqual(confirmed, 1)

    def test_latest_report_summary_for_khaeng_page(self) -> None:
        self.ingest(HEAD + "1) กม.539+715.50 คานลงช้า\nบ้านสมมติ คานไม่ลง\n")
        [got] = srv.latest_daily_report_reads(self.conn)
        self.assertEqual(got["khaeng_name"], "ขอนแก่น")
        self.assertEqual((got["items_count"], got["unread_count"]), (1, 1))
        self.assertNotIn("raw_text", got)

    def test_incident_message_keeps_its_own_reader(self) -> None:
        text = "แจ้งพี่ ๆ ครับ\nกม.539+715.50 คานลงช้า โทรเลข ทด.02"
        res = srv.ingest_incident_text_into_db(self.conn, 1, text, khaeng_name="ขอนแก่น", received_at="2026-12-05T08:00:00+07:00")
        self.assertEqual([p["raw_km"] for p in res["created_proposals"]], ["539+715.50"])


if __name__ == "__main__":
    unittest.main()

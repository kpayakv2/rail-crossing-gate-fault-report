#!/usr/bin/env python3
"""ทดสอบว่าข้อความประจำในรายงานไม่เข้าคิว แต่เหตุขัดข้องไม่หาย ข้อความ ชื่อ และตัวเลขทั้งหมดแต่งขึ้น"""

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
AT = "2026-12-05T08:00:00+07:00"


def unread(text: str) -> list[str]:
    return [e.text for e in drl.read_entries(text) if e.kind == drl.UNREAD]


def faults(text: str) -> list[drl.Entry]:
    return [e for e in drl.read_entries(text) if e.kind == drl.FAULT]


class TestRoutineLines(unittest.TestCase):
    ROUTINE = {
        "หาดใหญ่": (
            "พื้นที่รับผิดชอบแขวงบำรุงรักษาสมมติ",
            "นายตรวจสายทดลอง 7 มีจำนวน 11 สถานี ระยะทาง 87.5 กิโลเมตร",
            "7.4.",
            "19",
        ),
        "ศรีราชา": (
            "เพื่อโปรดทราบ แขวง สสญ.สมมติ",
            "หมายเหตุ : อีก 6 แห่ง ที่ชำรุด เนื่องจากระหว่าง ทุ่งลอง - ห้วยแต่ง ปิดทางไม่มีการเดินขบวนรถ",
        ),
        "ฉะเชิงเทรา": (
            "มีสถานีที่รับผิดชอบ 17 แห่ง ระบบอาณัติสัญญาณชำรุด (4 แห่ง)",
            "สถานีทุ่งลอง ด้านใต้ ระหว่าง ทุ่งลอง - ห้วยแต่ง",
            "ประเภท ข.1 จำนวน 33 แห่งใช้งานปกติ 29 แห่ง (ชำรุด 4 แห่ง) ไม่ได้ใช้งาน 2 แห่ง",
        ),
        "ลำปาง": (
            "ในส่วนที่ขัดข้อง ข.2 6 แห่ง (ถูกโจรกรรม) รออะไหล่",
            "ในส่วนที่ขัดข้อง ข.2 6 แห่ง (ถูกลักขโมยอุปกรณ์)",
            "รอ อนุมัติการรื้อถอน",
        ),
    }

    def test_each_routine_line_is_skipped_but_still_listed(self) -> None:
        for khaeng, lines in self.ROUTINE.items():
            for line in lines:
                with self.subTest(khaeng=khaeng, line=line):
                    res = plr.parse_daily_report(HEAD + line + "\n", [])
                    self.assertEqual((res["items_count"], res["unread"]), (0, []))
                    self.assertIn(line, [s["text"] for s in res["skipped"]])
                    self.assertTrue(all(s["why"] for s in res["skipped"]))

    def test_whole_header_blocks_together(self) -> None:
        for khaeng, lines in self.ROUTINE.items():
            with self.subTest(khaeng):
                self.assertEqual(unread(HEAD + "\n".join(lines) + "\n"), [])

    def test_station_scope_and_list_count_as_station(self) -> None:
        res = plr.parse_daily_report(HEAD + "\n".join(self.ROUTINE["ฉะเชิงเทรา"]), [])
        self.assertEqual(res["station_count"], 2)

    def test_station_list_without_the_word_station(self) -> None:
        text = "มีสถานีที่รับผิดชอบ 17 แห่ง ระบบอาณัติสัญญาณชำรุด (2 แห่ง)\nทุ่งลอง - ห้วยแต่ง\nห้วยแต่ง - เขาจำลอง\n"
        self.assertEqual(unread(HEAD + text), [])

    def test_same_words_with_a_real_fault_stay_in_the_queue(self) -> None:
        for line in (
            "พื้นที่รับผิดชอบแขวงสมมติ คานไม่ลง",
            "พื้นที่รับผิดชอบแขวงสมมติ บ้านทดลอง ชำรุด",
            "เพื่อโปรดทราบ บ้านทดลอง คานไม่ลง",
            "เพื่อโปรดทราบ บ้านทดลอง ชำรุด",
            "หมายเหตุ : อีก 1 แห่ง ที่ชำรุด บ้านทดลอง",
            "หมายเหตุ : อีก 1 แห่ง คานหัก ปิดทางชั่วคราว",
            "มีสถานีที่รับผิดชอบ 17 แห่ง เครื่องกั้นบ้านทดลอง คานไม่ลง",
            "สถานีทุ่งลอง ด้านใต้ ระหว่าง ทุ่งลอง - ไฟดับ",
            "สถานีทุ่งลอง ตู้ควบคุมไหม้",
            "ทุ่งลอง - ห้วยแต่ง",
            "ประเภท ข.1 จำนวน 33 แห่งใช้งานปกติ 32 แห่ง บ้านทดลอง ชำรุด 1 แห่ง",
            "ประเภท ข.1 จำนวน 33 แห่งใช้งานปกติ 32 แห่ง คานหัก 1 แห่ง",
            "ในส่วนที่ขัดข้อง ข.2 1 แห่ง บ้านทดลอง (ถูกโจรกรรม)",
            "ในส่วนที่ขัดข้อง คานไม่ลง",
            "รออนุมัติการรื้อถอน บ้านทดลอง คานหัก",
            "หมายเหตุ บ้านทดลอง ถูกโจรกรรม",
        ):
            with self.subTest(line):
                self.assertEqual(unread(HEAD + line + "\n"), [line])

    def test_mistyped_km_alone_on_a_line_is_not_a_routine_number(self) -> None:
        for line in ("812.345.60", "812 345.60", "812"):
            for head in ("", "เครื่องกั้นถนน ข.1 มีจำนวน 20 แห่ง ชำรุด 2 แห่ง\n", "2.3.1 700+100.50\n"):
                with self.subTest(line=line, head=head):
                    self.assertIn(line, unread(f"{HEAD}{head}2.3.2 {line}\n"))

    def test_routine_line_does_not_swallow_the_next_line(self) -> None:
        for lines in self.ROUTINE.values():
            for line in lines:
                with self.subTest(line):
                    got = " ".join(unread(HEAD + line + "\nบ้านทดลอง คานไม่ลง\n"))
                    self.assertIn("บ้านทดลอง คานไม่ลง", got)

    def test_summary_does_not_decide_status_of_items_below(self) -> None:
        for line in ("ประเภท ข.1 จำนวน 33 แห่งใช้งานปกติ 31 แห่ง (ชำรุด 2 แห่ง)", "ในส่วนที่ขัดข้อง ข.2 6 แห่ง (ถูกโจรกรรม)"):
            with self.subTest(line):
                text = f"เครื่องกั้นที่ยกเลิก 1 แห่ง\n{line}\nกม.481+724.00 สถานีทดลอง\nกม.504+642.00 คานไม่ลง\n"
                self.assertEqual([e.kms for e in faults(HEAD + text)], [["504+642.00"]])
                self.assertEqual(len(unread(HEAD + text)), 1)

    def test_gate_trouble_lines_still_reach_a_person(self) -> None:
        text = "19\nกม 700+123 โจรกรรมอุปกรณ์\nกม 702 ระบบทำงานผิดปกติ\nกม.539+715.50 คานลงไม่ขึ้น แก้ไขแเล้ว เวลา 10.20 น.\n"
        got = drl.read_entries(HEAD + text)
        self.assertEqual(
            [(e.kind, e.text) for e in got if e.kind in (drl.FAULT, drl.UNREAD)],
            [
                (drl.UNREAD, "กม 700+123 โจรกรรมอุปกรณ์"),
                (drl.UNREAD, "กม 702 ระบบทำงานผิดปกติ"),
                (drl.FAULT, "กม.539+715.50 คานลงไม่ขึ้น แก้ไขแเล้ว เวลา 10.20 น."),
            ],
        )

    def test_location_under_an_item_still_belongs_to_it(self) -> None:
        [item] = faults(HEAD + "1) กม.481+724.00 คานไม่ลง\nระหว่าง ทุ่งลอง - ห้วยแต่ง\n19\n")
        self.assertIn("ทุ่งลอง - ห้วยแต่ง", item.text)

    def test_every_line_that_is_not_used_is_listed(self) -> None:
        text = HEAD + "ก.1 = 5 แห่ง ปกติ 5\nกม.481+724.00 ปิดระบบ\nกม.504+642.00 ปกติ\nสถานีทดลอง ประแจ 101 ไม่กลับ\nขอบคุณครับ\n"
        listed = " ".join(s["text"] for s in plr.parse_daily_report(text, [])["skipped"])
        for line in text.strip().splitlines():
            self.assertIn(line, listed)


ITEM = "1) กม.481+724.00 คานลงแล้วไม่ขึ้น โทรเลข ทด.1 ลว.1 ธ.ค.69 รอดำเนินการ\n"
THEFT = "วันที่ 3 ธ.ค.69 ถูกงัดตู้อุปกรณ์ ขโมยสายวงจรและรีเลย์ โทรเลข ทด.77 ลว.3 ธ.ค.69 สถานะงดใช้งาน"


class TestDetailLines(unittest.TestCase):
    def items(self, body: str) -> list[dict]:
        return plr.parse_daily_report(HEAD + body, [])["items"]

    def test_theft_lines_belong_to_the_item_above(self) -> None:
        for line in (THEFT, "รอดำเนินการและวันที่ 4 ธ.ค.69 ถูกงัดตู้ควบคุม", "ถูกงัดตู้ขโมยเครื่องชาร์จและแบตเตอรี่", "วันที่ 4 ธ.ค.69 ถูกงัดตู้ สถานะงดใช้เครื่องกั้นและรอดำเนินการ", "- โดนขโมยสายไฟในตู้"):
            with self.subTest(line):
                body = ITEM + line + "\nกม.504+642.00 คานไม่ลง\n"
                self.assertEqual(unread(HEAD + body), [])
                first, second = faults(HEAD + body)
                self.assertEqual(first.details, [line.lstrip("- ")])
                self.assertEqual((second.text, second.details), ("กม.504+642.00 คานไม่ลง", []))

    def test_detail_never_changes_the_fields_of_the_item(self) -> None:
        [plain], [full] = self.items(ITEM), self.items(ITEM + THEFT + "\n")
        self.assertEqual(full.pop("details"), [THEFT])
        self.assertEqual(plain, full)

    def test_telegram_in_detail_is_not_borrowed(self) -> None:
        for first in ("1) กม.481+724.00 คานไม่ลง", "1) กม.481+724.00 คานไม่ลง โทรเลข ทด.1"):
            for line in (THEFT, "วันที่ 3 ธ.ค.69 ถูกโจรกรรมอุปกรณ์ ตาม โทรเลข ทด.77 เลขที่ 8 ลว.3 ธ.ค.69"):
                with self.subTest(first=first, line=line):
                    [plain], [full] = self.items(first + "\n"), self.items(f"{first}\n{line}\n")
                    self.assertEqual((full["telegram"], full["date"]), (plain["telegram"], plain["date"]))

    def test_theft_line_that_is_the_only_symptom_describes_the_item(self) -> None:
        [item] = self.items("กม.481+724.00 โทรเลข ทด.1 ลว.1 ธ.ค.69\nโดนขโมยสายไฟในตู้\n")
        self.assertEqual((item["telegram"], item["cause"]), ("ทด.1", "โจรกรรม/ทำลายทรัพย์สิน"))

    def test_theft_line_that_may_be_another_gate_stays_in_the_queue(self) -> None:
        for line in (
            "ถูกงัดตู้ บ้านทดลอง ขโมยสายไฟ",
            "วันที่ 3 ธ.ค.69 ถูกงัดตู้ ที่ทุ่งลอง",
            "วันที่ 3 ธ.ค.69 ถูกงัดตู้เครื่องกั้นทุ่งลอง",
            "ทุ่งลอง ถูกงัดตู้",
            "2) ถูกงัดตู้ขโมยสายไฟ",
        ):
            with self.subTest(line):
                self.assertEqual(len(unread(HEAD + ITEM + line + "\n")), 1)

    def test_theft_under_a_normal_or_cancelled_gate_stays_in_the_queue(self) -> None:
        for status in ("ใช้งานได้ปกติ", "ยกเลิกแล้ว"):
            for line in (THEFT, "วันที่ 3 ธ.ค.69 ถูกโจรกรรมอุปกรณ์"):
                with self.subTest(status=status, line=line):
                    self.assertEqual(unread(f"{HEAD}1) กม.481+724.00 {status}\n{line}\n"), [line])

    def test_detail_saying_it_is_fixed_stays_in_the_queue(self) -> None:
        for tail in (" แก้ไขแล้ว", " แก้ไขแเล้ว เวลา 10.20 น.", "\nใช้งานได้ปกติ", "\nยกเลิกแล้ว"):
            with self.subTest(tail):
                body = ITEM + "ถูกงัดตู้ขโมยสายไฟ" + tail + "\n"
                self.assertEqual(unread(HEAD + body), [("ถูกงัดตู้ขโมยสายไฟ" + tail).replace("\n", " ")])
                self.assertEqual(faults(HEAD + body)[0].details, [])

    def test_detail_survives_when_the_same_gate_is_listed_twice(self) -> None:
        body = "กม.481+724.00 คานไม่ลง\nถูกงัดตู้ขโมยสายไฟ\n1) กม.481+724.00 คานลงแล้วไม่ขึ้น โทรเลข ทด.1 ลว.1 ธ.ค.69\n"
        [item] = faults(HEAD + body)
        self.assertEqual((item.numbered, item.details), (True, ["ถูกงัดตู้ขโมยสายไฟ"]))


class TestLineKey(unittest.TestCase):
    def test_spacing_and_item_number_do_not_matter(self) -> None:
        a = drl.line_key("บ้านทดลอง คานไม่ลง 3 ธ.ค. 69")
        for same in ("บ้านทดลอง  คานไม่ลง 3 ธ.ค.69", "4) บ้านทดลอง คานไม่ลง 3 ธ.ค. 69", "2.1.3 บ้านทดลองคานไม่ลง 3ธ.ค. 69", "- บ้านทดลอง คานไม่ลง ๓ ธ.ค. ๖๙"):
            self.assertEqual(drl.line_key(same), a, same)
        self.assertEqual(drl.line_key("1.539+715.50 สถานีทดลอง"), drl.line_key("7. 539 + 715.50 สถานีทดลอง"))

    def test_different_numbers_stay_different(self) -> None:
        self.assertNotEqual(drl.line_key("ทด.1 23 ธ.ค."), drl.line_key("ทด.12 3 ธ.ค."))
        self.assertNotEqual(drl.line_key("539+715.50 ก"), drl.line_key("540+715.50 ก"))


class TestQueue(unittest.TestCase):
    """รายงานลงฐานข้อมูลชั่วคราว แล้วคนแขวงปัดตกหรือยืนยัน"""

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
        # เครื่องที่ยังไม่มีเหตุเปิดค้าง
        self.km = self.conn.execute(
            "SELECT km FROM gate WHERE khaeng = 'ขอนแก่น' AND is_active = 1 AND id NOT IN"
            " (SELECT gate_id FROM fault WHERE cancel_telegram IS NULL) ORDER BY id LIMIT 1"
        ).fetchone()[0]

    def ingest(self, body: str, khaeng: str = "ขอนแก่น", head: str = HEAD, auto: bool = False) -> dict:
        text = head + body
        mid = self.conn.execute(
            "INSERT INTO line_message (message_kind, raw_text, received_at, khaeng_name, khaeng_status)"
            " VALUES ('daily_report', ?, ?, ?, 'resolved')", (text, AT, khaeng),
        ).lastrowid
        return srv.ingest_daily_report_into_db(self.conn, mid, text, khaeng_name=khaeng, received_at=AT, auto_apply=auto)

    def review(self, prop: dict, action: str) -> None:
        srv._apply_proposal_review(
            self.conn, prop["id"], action=action, actor="ผู้ทดลอง", account_username="khonkaen", session_khaeng=prop["khaeng_name"],
        )

    def dismiss_all(self, res: dict) -> None:
        for p in res["created_proposals"]:
            self.review(p, "dismiss")

    def test_dismissed_unread_line_does_not_come_back(self) -> None:
        for body, again in (
            ("บ้านทดลอง คานไม่ลง\n", "3)  บ้านทดลอง  คานไม่ลง\n"),
            (f"กม.{self.km} สถานีทดลอง\n", f"- กม. {self.km}  สถานีทดลอง\n"),
        ):
            with self.subTest(body):
                first = self.ingest(body)
                self.assertEqual((first["unread_count"], len(first["created_proposals"])), (1, 1))
                self.dismiss_all(first)
                second = self.ingest(again)
                self.assertEqual((second["unread_count"], second["created_proposals"]), (0, []))

    def test_skipped_and_dismissed_lines_are_visible_on_the_khaeng_page(self) -> None:
        body = "พื้นที่รับผิดชอบแขวงสมมติ\nบ้านทดลอง คานไม่ลง\nบ้านจำลอง คานไม่ลง\n"
        self.review(self.ingest(body)["created_proposals"][0], "dismiss")
        self.ingest(body)
        [got] = srv.latest_daily_report_reads(self.conn)
        self.assertEqual(got["unread_count"], 1)
        why = {s["text"]: s["why"] for s in got["skipped"]}
        self.assertIn("พื้นที่รับผิดชอบแขวงสมมติ", why)
        self.assertIn("ปัดตก", why["บ้านทดลอง คานไม่ลง"])
        self.assertNotIn("บ้านจำลอง คานไม่ลง", why)

    def test_changed_substance_comes_back(self) -> None:
        self.dismiss_all(self.ingest("กม.481+724.00 สถานีทดลอง 3 ธ.ค.69 ทด.5\nบ้านทดลอง เสีย 1 เครื่อง คานไม่ลง\n"))
        for body in (
            "กม.481+725.00 สถานีทดลอง 3 ธ.ค.69 ทด.5\n",
            "กม.481+724.00 สถานีทดลอง 4 ธ.ค.69 ทด.5\n",
            "กม.481+724.00 สถานีทดลอง 3 ธ.ค.69 ทด.6\n",
            "บ้านทดลอง เสีย 2 เครื่อง คานไม่ลง\n",
            "บ้านทดลอง เสีย 1 เครื่อง คานหัก\n",
        ):
            with self.subTest(body):
                self.assertEqual(len(self.ingest(body)["created_proposals"]), 1)

    def test_pending_line_is_not_repeated_but_changed_one_is_added(self) -> None:
        self.ingest("กม.481+724.00 สถานีทดลอง\n")
        changed = self.ingest("2) กม.481+724.00 สถานีทดลองสอง\n1.  บ้านทดลอง คานไม่ลง\n")
        self.assertEqual(changed["unread_count"], 1)
        self.assertEqual(self.ingest("กม. 481+724.00 สถานีทดลอง\n")["created_proposals"], [])

    def test_other_khaeng_is_not_affected(self) -> None:
        self.conn.execute(
            "INSERT INTO gate (seq, km, km_meters, center, khaeng, ton, between_stations, gate_type, system_type, brand, installer,"
            " double_track, open_date, caretaker, warranty, updated_at) SELECT 1, '900+100.00', 900100, center, 'หาดใหญ่', ton,"
            " between_stations, gate_type, system_type, brand, installer, double_track, open_date, caretaker, warranty, updated_at"
            " FROM gate LIMIT 1"
        )
        self.dismiss_all(self.ingest("บ้านทดลอง คานไม่ลง\n"))
        res = self.ingest("บ้านทดลอง คานไม่ลง\n", khaeng="หาดใหญ่", head="รายงานเครื่องกั้น แขวงหาดใหญ่\nประจำวันที่ 5 ธ.ค. 69\n")
        self.assertEqual(len(res["created_proposals"]), 1)

    def test_dismissing_never_blocks_a_matched_fault(self) -> None:
        body = f"กม.{self.km} คานไม่ลง\n"
        self.dismiss_all(self.ingest(f"กม.{self.km} สถานีทดลอง\n"))
        for _ in range(2):
            res = self.ingest(body)
            self.assertEqual([p["proposal_kind"] for p in res["created_proposals"]], ["open_fault"])
            self.assertIsNotNone(res["created_proposals"][0]["gate_id"])
            self.dismiss_all(res)

    def test_line_dismissed_for_a_bad_date_returns_with_the_right_date(self) -> None:
        bad = HEAD.replace("5 ธ.ค.", "31 พ.ย.")
        self.dismiss_all(self.ingest("บ้านทดลอง คานไม่ลง\n", head=bad))
        self.assertEqual(self.ingest("บ้านทดลอง คานไม่ลง\n", head=bad)["created_proposals"], [])
        self.assertEqual(len(self.ingest("บ้านทดลอง คานไม่ลง\n")["created_proposals"]), 1)

    # ---------- บรรทัดรายละเอียด ----------
    def item(self, tail: str = "", tel: str = " โทรเลข ทด.1 ลว.1 ธ.ค.69") -> str:
        return f"1) กม.{self.km} คานไม่ลง{tel} รอดำเนินการ\n{tail}"

    def payload(self, prop: dict) -> dict:
        return json.loads(prop["proposed_payload_json"])

    def test_detail_goes_into_the_note_of_a_new_fault(self) -> None:
        [p] = self.ingest(self.item(THEFT + "\n"), auto=True)["created_proposals"]
        self.assertEqual(p["status"], "auto_applied")
        pl = self.payload(p)
        self.assertIn(THEFT, pl["note"])
        self.assertIn(THEFT, pl["raw_text"])
        self.assertEqual((pl["report_telegram"], pl["reported_at"]), ("ทด.1", "1 ธ.ค. 69"))
        self.assertEqual(self.ingest(self.item(THEFT + "\n"), auto=True)["created_proposals"], [])

    def test_detail_telegram_does_not_make_an_item_auto_apply(self) -> None:
        [p] = self.ingest(self.item(THEFT + "\n", tel=""), auto=True)["created_proposals"]
        self.assertEqual((p["status"], self.payload(p)["report_telegram"]), ("pending", "—"))

    def test_new_detail_on_an_open_fault_waits_for_a_person_once(self) -> None:
        for action in ("confirm", "dismiss"):
            with self.subTest(action):
                line = THEFT if action == "confirm" else "รอดำเนินการและวันที่ 4 ธ.ค.69 ถูกงัดตู้ควบคุม"
                self.ingest(self.item(), auto=True)
                [p] = self.ingest(self.item(line + "\n"), auto=True)["created_proposals"]
                self.assertEqual((p["proposal_kind"], p["status"]), ("fault_progress", "pending"))
                self.assertIn(line, self.payload(p)["note"])
                self.assertEqual(self.ingest(self.item(line + "\n"), auto=True)["created_proposals"], [])
                self.review(p, action)
                self.assertEqual(self.ingest(self.item(line + "\n"), auto=True)["created_proposals"], [])


if __name__ == "__main__":
    unittest.main()

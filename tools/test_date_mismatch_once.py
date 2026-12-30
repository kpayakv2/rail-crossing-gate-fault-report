#!/usr/bin/env python3
"""วันที่ในรายงานไม่ตรงกับเว็บ ต้องลงความคืบหน้าครั้งเดียวจนกว่าวันที่จะเปลี่ยน ข้อความทั้งหมดแต่งขึ้น"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import seeded_test_db
import server as srv

AT = "2026-12-05T08:00:00+07:00"
KK = "ขอนแก่น"


class TestDateMismatchOnce(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name)
        seeded_test_db.copy_to(base / "t.db")
        ctx = srv.AppContext(
            root=ROOT, db_path=base / "t.db", images_dir=base / "img", sql_path=base / "t.sql",
            channel_secret="x", internal_secret="y", allow_reset=True,
        )
        self.conn = ctx.connect()
        self.addCleanup(self.conn.close)
        self.km = self.conn.execute(
            "SELECT km FROM gate WHERE khaeng = ? AND is_active = 1 AND id NOT IN"
            " (SELECT gate_id FROM fault WHERE cancel_telegram IS NULL) ORDER BY id LIMIT 1", (KK,),
        ).fetchone()[0]
        self.send("1 ธ.ค. 69")  # เปิดเหตุด้วยวันที่ 1 ธ.ค.

    def send(self, date: str, tel: str = "ทด.1", status: str = "รอดำเนินการ", auto: bool = True) -> list[dict]:
        text = (
            "แจ้งสถานะเครื่องกั้นถนน แขวงขอนแก่น\nประจำวันที่ 5 ธ.ค. 69\n"
            f"1) กม.{self.km} คานไม่ลง โทรเลข {tel} ลว.{date} {status}\n"
        )
        mid = self.conn.execute(
            "INSERT INTO line_message (message_kind, raw_text, received_at, khaeng_name, khaeng_status)"
            " VALUES ('daily_report', ?, ?, ?, 'resolved')", (text, AT, KK),
        ).lastrowid
        return srv.ingest_daily_report_into_db(
            self.conn, mid, text, khaeng_name=KK, received_at=AT, auto_apply=auto
        )["created_proposals"]

    def summary(self, prop: dict) -> str:
        return json.loads(prop["proposed_payload_json"])["diff_summary"]

    def review(self, prop: dict, action: str) -> None:
        srv._apply_proposal_review(
            self.conn, prop["id"], action=action, actor="ผู้ทดลอง", account_username="khonkaen", session_khaeng=KK,
        )

    def test_same_mismatch_is_recorded_once(self) -> None:
        [first] = self.send("3 ธ.ค. 69")
        self.assertEqual((first["proposal_kind"], first["status"]), ("fault_progress", "auto_applied"))
        self.assertIn("วันที่ไม่ตรง", self.summary(first))
        self.assertEqual(self.send("3 ธ.ค. 69"), [])
        self.assertEqual(self.send("03 ธ.ค.69"), [])

    def test_reviewed_mismatch_does_not_return(self) -> None:
        for date, action in (("3 ธ.ค. 69", "confirm"), ("4 ธ.ค. 69", "dismiss")):
            with self.subTest(action):
                [p] = self.send(date, auto=False)
                self.review(p, action)
                self.assertEqual(self.send(date, auto=False), [])

    def test_new_line_date_is_recorded(self) -> None:
        self.send("3 ธ.ค. 69")
        [p] = self.send("4 ธ.ค. 69")
        self.assertIn("LINE 4 ธ.ค. 69", self.summary(p))

    def test_changed_web_date_is_recorded_again(self) -> None:
        self.send("3 ธ.ค. 69")
        self.conn.execute("UPDATE fault SET reported_at = '2026-12-02' WHERE gate_id = (SELECT id FROM gate WHERE km = ? AND khaeng = ?)", (self.km, KK))
        [p] = self.send("3 ธ.ค. 69")
        self.assertIn("เว็บ 2 ธ.ค. 69", self.summary(p))

    def test_other_news_still_gets_through_without_the_old_mismatch(self) -> None:
        self.send("3 ธ.ค. 69")
        [p] = self.send("3 ธ.ค. 69", status="รออะไหล่")
        self.assertIn("รออะไหล่", self.summary(p))
        self.assertNotIn("วันที่ไม่ตรง", self.summary(p))

    def test_mismatch_of_an_earlier_fault_does_not_hide_the_next_one(self) -> None:
        self.send("3 ธ.ค. 69")
        self.conn.execute("UPDATE fault SET cancel_telegram = 'ทด.9', cancelled_at = '2026-12-04' WHERE cancel_telegram IS NULL")
        self.send("1 ธ.ค. 69", tel="ทด.2")
        [p] = self.send("3 ธ.ค. 69", tel="ทด.2")
        self.assertIn("วันที่ไม่ตรง", self.summary(p))


if __name__ == "__main__":
    unittest.main()

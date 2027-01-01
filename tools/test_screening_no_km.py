#!/usr/bin/env python3
"""ทดสอบว่าข้อความ LINE ที่บอกเหตุแต่ไม่มี กม. ไปถึงคิวรอคนตรวจ ข้อความและรหัสทั้งหมดแต่งขึ้น"""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import daily_report_lines as drl
import seeded_test_db
import server as srv

KK = "ขอนแก่น"
USER = "U-test-sender"


class TestClassifyWithoutKm(unittest.TestCase):
    def test_gate_word_with_fault_word_is_incident(self) -> None:
        for text in (
            "เครื่องกั้นคานหักครับ",
            "เครื่องกั้นถนนโดนรถชนครับ",
            "เครื่องกั้นเสียครับ",
            "เครื่องกั้นใช้ไม่ได้",
            "เครื่องกั้นไม่ทำงาน",
            "เครื่องกั้นแก้ไขแล้ว",
            "ไม้กั้นหัก",
            "แผงกั้นหักครับ",
            "ไม้กั้นไม่ลง",
            "เครื่องกั้นค้างครับ",
            "เครื่องกั้นถนนบ้านทดลอง ค้าง",
            "ไม้กั้นลงค้าง 2 ชั่วโมงแล้ว",
            "แผงกั้นค้างอยู่ครับ",
        ):
            with self.subTest(text):
                self.assertEqual(srv.classify_line_text(text), "incident")

    def test_talk_without_a_gate_fault_stays_out(self) -> None:
        for text in (
            "พรุ่งนี้ประชุมเรื่องเครื่องกั้น 9 โมง",
            "วันนี้เครื่องกั้นปกติทุกแห่ง",
            "เครื่องกั้นใช้ได้ปกติแล้วครับ",
            "ช่วยตรวจสอบหน่อยว่าเครื่องกั้นทำงานปกติไหม",
            "รถยางหัก",
            "งานค้างเครื่องกั้นมีอะไรบ้าง",
            "เครื่องกั้นค้างซ่อมกี่แห่ง",
            "เครื่องกั้นค้าง 3 แห่ง",
            "ขอรายชื่อเครื่องกั้นที่ค้าง",
            "เอกสารเครื่องกั้นค้างส่ง",
            "ไม้กั้นปกติครับ",
            "ตารางเวรเฝ้าเครื่องกั้น ประจำวันที่ 5 ธ.ค. 69\nนายสมมติ หนึ่ง ลาเสีย",
        ):
            with self.subTest(text):
                self.assertEqual(srv.classify_line_text(text), "other")


class TestStuckInDailyReport(unittest.TestCase):
    HEAD = "แจ้งสถานะเครื่องกั้นถนน แขวงขอนแก่น\nประจำวันที่ 9 พ.ย. 69\n"

    def last_kind(self, line: str) -> str:
        return drl.read_entries(self.HEAD + line)[-1].kind

    def test_backlog_lines_are_not_a_stuck_gate(self) -> None:
        for line in (
            "เครื่องกั้นค้างดำเนินการ 4 แห่ง",
            "เครื่องกั้นค้างซ่อม 3 แห่ง",
            "เครื่องกั้นค้าง 3 แห่ง",
            "เครื่องกั้นค้างอยู่ 3 แห่ง",
            "เครื่องกั้นชำรุดค้างจากเดือนก่อน 2 แห่ง",
        ):
            with self.subTest(line):
                self.assertEqual(self.last_kind(line), drl.SKIPPED)
        self.assertEqual(self.last_kind("1) กม.537+279.35 เครื่องกั้นยกเลิก ค้างรื้อถอน"), drl.INACTIVE)

    def test_stuck_gate_with_km_is_a_fault(self) -> None:
        for word in ("เครื่องกั้นค้าง", "ไม้กั้นค้างกลางทาง", "แผงกั้นลงค้าง"):
            with self.subTest(word):
                self.assertEqual(self.last_kind(f"1) กม.537+279.35 {word} โทรเลข ขก.99 ลว.9 พ.ย.69"), drl.FAULT)


class TestWebhookWithoutKm(unittest.TestCase):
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
        self.faults = self.count("fault")
        self.proposals = self.count("proposal")

    def count(self, table: str) -> int:
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def send(self, text: str, n: int = 1) -> int:
        return srv._process_line_webhook_events(self.ctx, [{
            "type": "message", "webhookEventId": f"ev-{n}", "timestamp": 1796518800000,
            "source": {"groupId": "G-test", "userId": USER},
            "message": {"id": f"m-{n}", "type": "text", "text": text},
        }], force_can_ask=False)["stored"]

    def test_waits_for_a_person_and_saves_no_fault(self) -> None:
        texts = ("เครื่องกั้นคานหักครับ", "ไม้กั้นหัก", "แผงกั้นหัก", "เครื่องกั้นค้างครับ")
        for n, text in enumerate(texts):
            with self.subTest(text):
                before = self.count("proposal")
                self.assertEqual(self.send(f"แขวงขอนแก่น {text}", n), 1)
                rows = self.conn.execute(
                    "SELECT status, gate_id, khaeng_name FROM proposal ORDER BY id DESC LIMIT ?",
                    (self.count("proposal") - before,),
                ).fetchall()
                self.assertEqual([tuple(r) for r in rows], [("pending", None, KK)])
        self.assertEqual(self.count("fault"), self.faults)

    def test_unknown_khaeng_is_kept_for_a_person_to_pick(self) -> None:
        self.assertEqual(self.send("เครื่องกั้นคานหักครับ"), 1)
        row = self.conn.execute("SELECT khaeng_status FROM line_message ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(row[0], "unknown")
        self.assertEqual(self.count("proposal"), self.proposals)


if __name__ == "__main__":
    unittest.main()

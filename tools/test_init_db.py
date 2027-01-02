#!/usr/bin/env python3
"""ชุดทดสอบสำหรับการนำเข้าทะเบียนเครื่องกั้นถนนจาก xlsx ลงฐานข้อมูล SQL"""

from __future__ import annotations

import json
import pathlib
import re
import sqlite3
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import init_db


class TestInitDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmpdir.name)
        cls.db_path = tmp / "test_khonkaen.db"
        cls.sql_path = tmp / "test_khonkaen.sql"
        cls.summary = init_db.init_database(
            root=ROOT,
            db_path=cls.db_path,
            sql_path=cls.sql_path,
        )
        cls.conn = sqlite3.connect(cls.db_path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls._tmpdir.cleanup()

    def test_01_schema_tables_and_unique_index_exist(self) -> None:
        tables = {
            row[0]
            for row in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        expected = {
            "unit_ton",
            "gate",
            "fault",
            "fault_progress",
            "line_message",
            "line_image",
            "line_unsent_tombstone",
            "proposal",
            "registry_history",
            "daily_confirmation",
            "account",
            "user_session",
            "khaeng_setting",
            "gate_pending_flag",
            "line_sender_binding",
            "line_ask",
            "line_event_seen",
            "repair_item",
            "app_basket",
            "station",
            "station_item",
            "repair_repeat",
            "gate_alias",
            "gate_event",
        }
        self.assertEqual(tables, expected)

        indexes = {
            row[0]
            for row in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        self.assertIn("idx_fault_one_open_per_gate", indexes)
        self.assertIn("idx_line_image_msg_key", indexes)
        self.assertIn("idx_line_image_set_id", indexes)

    def test_02_unit_ton_totals(self) -> None:
        row = self.conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT khaeng), SUM(total_gates) FROM unit_ton"
        ).fetchone()
        self.assertEqual(row, (64, 14, 1234))

    def test_03_khonkaen_gates_normalized_and_warnings_preserved(self) -> None:
        rows = self.conn.execute(
            "SELECT km, caretaker, open_date, date_warning, gate_status FROM gate"
        ).fetchall()
        self.assertEqual(len(rows), 180)

        km_pattern = re.compile(r"^\d{3}\+\d{3}\.\d{2}$")
        for km, _, _, _, _ in rows:
            self.assertRegex(km, km_pattern)

        # มี 6 เครื่องที่เปิดเหตุค้างเป็น "ชำรุด" และอีก 174 เครื่องเป็น "ปกติ" (รวม 448+517.30, 449+130.48 ที่รอคนยืนยัน)
        status_by_km = {r[0]: r[4] for r in rows}
        self.assertEqual(sum(1 for r in rows if r[4] == "ชำรุด"), 6)
        self.assertEqual(sum(1 for r in rows if r[4] == "ปกติ"), 174)
        self.assertEqual(status_by_km["448+517.30"], "ปกติ")
        self.assertEqual(status_by_km["449+130.48"], "ปกติ")

        # ตรวจเคสตัวอย่างที่เคยเว้นวรรคหรือมีช่องว่างท้าย
        kms = {r[0] for r in rows}
        self.assertIn("561+702.50", kms)
        self.assertIn("376+356.75", kms)

        # ผู้ดูแลจากชีต "เครื่องกั้นถนน บัวใหญ่-หนองคาย": สัญญา สส./ผจจ./ส110/2567 มี 6 เครื่อง, ที่เหลือ 174 "ไม่มีข้อมูล"
        contractor_count = sum(1 for _, c, _, _, _ in rows if c == "ผู้รับจ้าง (สัญญา สส./ผจจ./ส110/2567)")
        no_info_count = sum(1 for _, c, _, _, _ in rows if c == "ไม่มีข้อมูล")
        self.assertEqual(contractor_count, 6)
        self.assertEqual(no_info_count, 174)

        # คำเตือนวันที่อ่านไม่ออก/ไม่ครบ (ต้องเตือน ไม่เดาค่า)
        warn_rows = [(km, od, w) for km, _, od, w, _ in rows if w is not None]
        self.assertEqual(len(warn_rows), 21)
        bad_date_row = next((r for r in warn_rows if r[0] == "293+319.56"), None)
        self.assertIsNotNone(bad_date_row)
        self.assertEqual(bad_date_row[1], "05/012558")

    def test_04_initial_registry_proposals_from_9_nov_report(self) -> None:
        proposals = self.conn.execute(
            """
            SELECT p.proposal_kind, p.registry_change_kind, g.km, p.proposed_payload_json, p.status
            FROM proposal p
            LEFT JOIN gate g ON g.id = p.gate_id
            ORDER BY p.id
            """
        ).fetchall()
        self.assertEqual(len(proposals), 4)
        for kind, _, _, _, status in proposals:
            self.assertEqual(kind, "registry_change")
            self.assertEqual(status, "pending")

        status_changes = [r for r in proposals if r[1] == "status_change"]
        self.assertEqual({r[2] for r in status_changes}, {"448+517.30", "449+130.48"})

        mismatches = [json.loads(r[3]) for r in proposals if r[1] == "type_count_mismatch"]
        self.assertEqual({m["gate_type"] for m in mismatches}, {"ก.1", "ก.3"})

    def test_05_one_open_fault_per_gate_enforced_at_db_level(self) -> None:
        gate_id = self.conn.execute("SELECT id FROM gate WHERE km = '481+724.00'").fetchone()[0]

        # กม.481+724.00 มีเหตุเปิดค้างอยู่แล้ว (อง.20) เปิดเหตุซ้อนโดยยังไม่ปิดต้องถูก SQLite ปฏิเสธ
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                """
                INSERT INTO fault (
                    gate_id, report_telegram, reported_at, symptom, cause,
                    usability, watchkeeper_status, repair_status, source_channel,
                    created_by, created_at, updated_by, updated_at
                ) VALUES (?, 'อง.21', '2026-09-22', 'คานลงช้า', 'ระบบไฟฟ้า',
                          'ใช้ได้บางส่วน', 'ไม่ต้องจัด', 'รอดำเนินการ', 'web',
                          'สสญ.ขอ.', '2026-11-27T00:00:00+07:00', 'สสญ.ขอ.', '2026-11-27T00:00:00+07:00')
                """,
                (gate_id,),
            )

        # ปิดเหตุเดิมด้วยโทรเลขยกเลิก แล้วเปิดเหตุใหม่ต้องทำได้
        self.conn.execute(
            "UPDATE fault SET cancel_telegram = 'อง.25', cancelled_at = '2026-09-25' WHERE gate_id = ? AND cancel_telegram IS NULL",
            (gate_id,),
        )
        self.conn.execute(
            """
            INSERT INTO fault (
                gate_id, report_telegram, reported_at, symptom, cause,
                usability, watchkeeper_status, repair_status, source_channel,
                created_by, created_at, updated_by, updated_at
            ) VALUES (?, 'อง.30', '2026-10-01', 'ไฟวาบไม่ติด', 'ระบบไฟฟ้า',
                      'ใช้ได้บางส่วน', 'ไม่ต้องจัด', 'รอดำเนินการ', 'web',
                      'สสญ.ขอ.', '2026-11-27T00:00:00+07:00', 'สสญ.ขอ.', '2026-11-27T00:00:00+07:00')
            """,
            (gate_id,),
        )
        self.conn.rollback()

    def test_06_exported_sql_loads_into_fresh_memory_db(self) -> None:
        sql_text = self.sql_path.read_text(encoding="utf-8")
        mem = sqlite3.connect(":memory:")
        try:
            mem.executescript(sql_text)
            self.assertEqual(mem.execute("SELECT COUNT(*) FROM unit_ton").fetchone()[0], 64)
            self.assertEqual(mem.execute("SELECT COUNT(*) FROM gate").fetchone()[0], 180)
            self.assertEqual(mem.execute("SELECT COUNT(*) FROM fault").fetchone()[0], 9)
            self.assertEqual(mem.execute("SELECT COUNT(*) FROM proposal").fetchone()[0], 4)
        finally:
            mem.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

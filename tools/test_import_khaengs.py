#!/usr/bin/env python3
"""ชุดทดสอบการนำทะเบียนร่าง 4 แขวงเข้าฐานข้อมูลจริง/เดโม (มติ grill ข้อ 6–14)"""

from __future__ import annotations

import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import build_question_files as q
import import_khaengs as ik
import init_db


class TestImport(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls.tmp.name)

        # สร้าง DB ขอนแก่นตั้งต้นก่อน แล้วเก็บ snapshot ข้อมูลเดิมของขอนแก่นไว้เปรียบเทียบ
        cls.path = tmp / "t.db"
        init_db.init_database(db_path=cls.path, export_sql_file=False)
        before_conn = sqlite3.connect(cls.path)
        before_conn.row_factory = sqlite3.Row
        cls.kk_gates_before = [dict(r) for r in before_conn.execute("SELECT * FROM gate WHERE khaeng = 'ขอนแก่น' ORDER BY id")]
        cls.kk_faults_before = [dict(r) for r in before_conn.execute("SELECT * FROM fault ORDER BY id")]
        cls.kk_progress_before = [dict(r) for r in before_conn.execute("SELECT * FROM fault_progress ORDER BY id")]
        cls.kk_props_before = [dict(r) for r in before_conn.execute("SELECT * FROM proposal ORDER BY id")]
        cls.kk_confs_before = [dict(r) for r in before_conn.execute("SELECT * FROM daily_confirmation ORDER BY id")]
        before_conn.close()

        cls.added = ik.import_into_existing_db(cls.path, live_since="2026-12-05T00:00:00+07:00")
        cls.conn = sqlite3.connect(cls.path)
        cls.conn.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls.tmp.cleanup()

    def active_rows(self, khaeng: str) -> dict[str, sqlite3.Row]:
        return {
            r["km"]: r
            for r in self.conn.execute("SELECT * FROM gate WHERE khaeng = ? AND is_active = 1", (khaeng,))
        }

    def all_rows(self, khaeng: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM gate WHERE khaeng = ? ORDER BY id", (khaeng,)).fetchall()

    def test_counts_active_retired_and_national_total(self) -> None:
        self.assertEqual(self.added, {"ลำชี": 124, "นครสวรรค์": 96, "ลำปาง": 110, "แก่งคอย": 57})
        self.assertEqual(len(self.active_rows("ขอนแก่น")), 180)
        self.assertEqual(len(self.active_rows("ลำชี")), 124)
        self.assertEqual(len(self.active_rows("นครสวรรค์")), 96)
        self.assertEqual(len(self.active_rows("ลำปาง")), 110)
        self.assertEqual(len(self.active_rows("แก่งคอย")), 57)

        total_active_db = self.conn.execute("SELECT COUNT(*) FROM gate WHERE is_active = 1").fetchone()[0]
        self.assertEqual(total_active_db, 567)

        non_reg_unit_total = self.conn.execute(
            "SELECT SUM(total_gates) FROM unit_ton WHERE khaeng NOT IN ('ขอนแก่น', 'ลำชี', 'นครสวรรค์', 'ลำปาง', 'แก่งคอย')"
        ).fetchone()[0]
        self.assertEqual(total_active_db + non_reg_unit_total, 1247)

        retired_by_khaeng = {
            r["khaeng"]: r["cnt"]
            for r in self.conn.execute(
                "SELECT khaeng, COUNT(*) AS cnt FROM gate WHERE is_active = 0 GROUP BY khaeng"
            )
        }
        self.assertEqual(retired_by_khaeng, {"ลำชี": 3, "นครสวรรค์": 12, "ลำปาง": 2})
        retired_statuses = {
            r["gate_status"]
            for r in self.conn.execute("SELECT DISTINCT gate_status FROM gate WHERE is_active = 0")
        }
        self.assertEqual(retired_statuses, {"ยกเลิกแล้ว"})

    def test_existing_khonkaen_rows_unchanged(self) -> None:
        self.assertEqual([dict(r) for r in self.conn.execute("SELECT * FROM gate WHERE khaeng = 'ขอนแก่น' ORDER BY id")], self.kk_gates_before)
        self.assertEqual([dict(r) for r in self.conn.execute("SELECT * FROM fault ORDER BY id")], self.kk_faults_before)
        self.assertEqual([dict(r) for r in self.conn.execute("SELECT * FROM fault_progress ORDER BY id")], self.kk_progress_before)
        self.assertEqual(
            [dict(r) for r in self.conn.execute("SELECT * FROM proposal WHERE COALESCE(source_kind, '') <> 'report_151' ORDER BY id")],
            self.kk_props_before,
        )
        self.assertEqual([dict(r) for r in self.conn.execute("SELECT * FROM daily_confirmation ORDER BY id")], self.kk_confs_before)

    def test_values_and_resolved_fixes(self) -> None:
        # 5 จุดที่กานแก้แล้วต้องลง gate + registry_history และไม่อยู่ใน gate_pending_flag
        nw_31 = self.active_rows("นครสวรรค์")["382+692.00"]
        self.assertEqual(nw_31["posts"], "382/14-15")

        lp_rows = self.active_rows("ลำปาง")
        self.assertIn("515+451.30", lp_rows)
        self.assertNotIn("515+426.00", lp_rows)
        self.assertEqual(lp_rows["515+451.30"]["km_meters"], 515451.3)

        lc_rows = self.active_rows("ลำชี")
        self.assertEqual(lc_rows["376+573.67"]["open_date"], "1 พ.ย. 2560")
        self.assertEqual(lc_rows["265+759.50"]["open_date"], "22 ก.ย. 2527")
        self.assertEqual(lc_rows["265+919.50"]["open_date"], "25 เม.ย. 2527")
        for km in ("376+573.67", "265+759.50", "265+919.50"):
            self.assertIsNone(lc_rows[km]["date_warning"])

        hist = self.conn.execute("SELECT * FROM registry_history").fetchall()
        self.assertEqual(len(hist), 5)

        pending_codes = {r["question_code"] for r in self.conn.execute("SELECT question_code FROM gate_pending_flag")}
        for code in ik.RESOLVED_QUESTION_CODES:
            self.assertNotIn(code, pending_codes)

    def test_gate_statuses_unknown_13_and_nakhonsawan_10(self) -> None:
        # นครสวรรค์: 10 เครื่องปิดระบบ -> ไม่ได้ใช้งาน, 3 เครื่องทดลองเปิดใช้งาน -> ปกติ, 1 เครื่อง UNKNOWN -> ไม่มีข้อมูล
        ns_rows = self.active_rows("นครสวรรค์")
        off_count = sum(1 for r in ns_rows.values() if r["gate_status"] == "ไม่ได้ใช้งาน")
        self.assertEqual(off_count, 10)
        for g in q.load("registry_nakhonsawan.json")["gates"]:
            if g.get("system_status") == "ทดลองเปิดใช้งาน":
                self.assertEqual(ns_rows[g["km"]]["gate_status"], "ปกติ")

        # 13 เครื่องที่ไม่แน่ใจว่าใช้แล้วหรือยัง -> gate_status='ไม่มีข้อมูล'
        # (หมายเหตุ ลำปาง 515+426.00 ถูกแก้เลข กม. เป็น 515+451.30 แล้ว)
        unknown_gates = self.conn.execute(
            "SELECT khaeng, km FROM gate WHERE is_active = 1 AND gate_status = 'ไม่มีข้อมูล'"
        ).fetchall()
        self.assertEqual(len(unknown_gates), 13)
        for khaeng, km in ik.UNKNOWN_STATUS_13:
            target_km = "515+451.30" if (khaeng, km) == ("ลำปาง", "515+426.00") else km
            self.assertIn((khaeng, target_km), {(r["khaeng"], r["km"]) for r in unknown_gates})

    def test_every_ton_is_known(self) -> None:
        bad = self.conn.execute(
            "SELECT DISTINCT g.khaeng, g.ton FROM gate g LEFT JOIN unit_ton u ON u.khaeng = g.khaeng AND u.ton = g.ton "
            "WHERE u.id IS NULL AND g.khaeng <> 'ขอนแก่น'"
        ).fetchall()
        self.assertEqual([tuple(r) for r in bad], [])

    def test_pending_flags_exclude_blank_non_status_fields(self) -> None:
        # ห้ามติดป้าย 'รอแขวงยืนยัน' ที่ช่องว่างเปล่า ('ไม่มีข้อมูล') ยกเว้น field_name='gate_status' ของ 13 เครื่อง
        bad_flags = self.conn.execute(
            """
            SELECT f.question_code, f.field_name, f.current_note
            FROM gate_pending_flag f
            JOIN gate g ON g.id = f.gate_id
            WHERE f.field_name <> 'gate_status'
              AND (
                CASE f.field_name
                  WHEN 'open_date' THEN g.open_date
                  WHEN 'brand' THEN g.brand
                  WHEN 'installer' THEN g.installer
                  WHEN 'system_type' THEN g.system_type
                  WHEN 'caretaker' THEN g.caretaker
                  WHEN 'warranty' THEN g.warranty
                  WHEN 'posts' THEN g.posts
                  WHEN 'double_track' THEN g.double_track
                  WHEN 'gate_type' THEN g.gate_type
                  WHEN 'km' THEN g.km
                  WHEN 'ton' THEN g.ton
                  WHEN 'between_stations' THEN g.between_stations
                  WHEN 'note' THEN g.note
                  WHEN 'lat' THEN COALESCE(CAST(g.lat AS TEXT), '')
                  WHEN 'is_active' THEN CAST(g.is_active AS TEXT)
                  ELSE '__OTHER__'
                END
              ) IN ('ไม่มีข้อมูล', '')
            """
        ).fetchall()
        self.assertEqual([tuple(r) for r in bad_flags], [])
        self.assertGreater(self.conn.execute("SELECT COUNT(*) FROM gate_pending_flag").fetchone()[0], 20)

    def test_lampang_151_open_faults_and_khaeng_settings(self) -> None:
        lp_props = self.conn.execute(
            "SELECT * FROM proposal WHERE khaeng_name = 'ลำปาง' AND source_kind = 'report_151' ORDER BY id"
        ).fetchall()
        self.assertEqual(len(lp_props), 4)
        self.assertEqual({r["raw_km"] for r in lp_props}, set(ik.LAMPANG_151_FAULTS))
        for r in lp_props:
            self.assertIsNone(r["line_message_id"])
            self.assertEqual(r["proposal_kind"], "open_fault")
            self.assertEqual(r["status"], "pending")

        settings = {
            r["khaeng"]: r
            for r in self.conn.execute("SELECT * FROM khaeng_setting")
        }
        self.assertIsNotNone(settings["ขอนแก่น"]["initial_confirmed_at"])
        for k in ("ลำชี", "นครสวรรค์", "ลำปาง", "แก่งคอย"):
            self.assertEqual(settings[k]["live_since"], "2026-12-05T00:00:00+07:00")
            self.assertIsNone(settings[k]["initial_confirmed_at"])

    def test_second_run_is_idempotent(self) -> None:
        props_before = self.conn.execute("SELECT COUNT(*) FROM proposal").fetchone()[0]
        hist_before = self.conn.execute("SELECT COUNT(*) FROM registry_history").fetchone()[0]
        flags_before = self.conn.execute("SELECT COUNT(*) FROM gate_pending_flag").fetchone()[0]
        added_again = ik.import_all(self.conn, live_since="2026-12-05T00:00:00+07:00")
        self.assertEqual(set(added_again.values()), {0})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM proposal").fetchone()[0], props_before)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM registry_history").fetchone()[0], hist_before)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM gate_pending_flag").fetchone()[0], flags_before)


if __name__ == "__main__":
    unittest.main(verbosity=2)

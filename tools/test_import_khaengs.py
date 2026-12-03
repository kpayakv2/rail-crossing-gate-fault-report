#!/usr/bin/env python3
"""ชุดทดสอบการนำทะเบียนร่าง 4 แขวงเข้าฐานข้อมูลเดโมแยก"""

from __future__ import annotations

import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import build_question_files as q
import import_khaengs as ik


class TestImport(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        path = pathlib.Path(cls.tmp.name) / "t.db"
        cls.added = ik.build(path)
        cls.conn = sqlite3.connect(path)
        cls.conn.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls.tmp.cleanup()

    def rows(self, khaeng: str) -> dict[str, sqlite3.Row]:
        return {r["km"]: r for r in self.conn.execute("SELECT * FROM gate WHERE khaeng = ?", (khaeng,))}

    def test_counts(self) -> None:
        self.assertEqual(self.added, {"ลำชี": 124, "นครสวรรค์": 96, "ลำปาง": 110, "แก่งคอย": 57})
        self.assertEqual(len(self.rows("ขอนแก่น")), 180)

    def test_values_match_registry(self) -> None:
        pairs = {"between_stations": "between", "gate_type": "type", "system_type": "system", "brand": "brand",
                 "installer": "installer", "double_track": "double_track", "open_date": "open_date", "caretaker": "owner",
                 "warranty": "warranty", "ton": "ton", "lat": "lat", "lng": "lon", "date_warning": "date_warning"}
        for _, khaeng, name in q.KHAENG:
            rows = self.rows(khaeng)
            for g in q.load(name)["gates"]:
                for col, field in pairs.items():
                    self.assertEqual(rows[g["km"]][col], g[field], (khaeng, g["km"], col))

    def test_every_ton_is_known(self) -> None:
        bad = self.conn.execute(
            "SELECT DISTINCT g.khaeng, g.ton FROM gate g LEFT JOIN unit_ton u ON u.khaeng = g.khaeng AND u.ton = g.ton "
            "WHERE u.id IS NULL AND g.khaeng <> 'ขอนแก่น'").fetchall()
        self.assertEqual([tuple(r) for r in bad], [])

    def test_pending_has_every_gate_question(self) -> None:
        for code, khaeng, name in q.KHAENG:
            reg, rows = q.load(name), self.rows(khaeng)
            active = {g["km"] for g in reg["gates"]}
            for i, row in enumerate(q.QUESTIONS[khaeng](reg), 1):
                if row["gate"] and row["gate"]["km"] in active:
                    self.assertIn(f"{code}-{i:02d} ", rows[row["gate"]["km"]]["pending_confirm"])

    def test_closed_system_is_not_normal(self) -> None:
        for g in q.load("registry_nakhonsawan.json")["gates"]:
            want = "ไม่ได้ใช้งาน" if g["system_status"] == "ปิดระบบ" else "ปกติ"
            self.assertEqual(self.rows("นครสวรรค์")[g["km"]]["gate_status"], want)

    def test_second_run_changes_nothing(self) -> None:
        self.assertEqual(set(ik.import_all(self.conn).values()), {0})


if __name__ == "__main__":
    unittest.main()

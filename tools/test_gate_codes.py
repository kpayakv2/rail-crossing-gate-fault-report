#!/usr/bin/env python3
"""ทดสอบรหัสถาวรของเครื่องกั้น (data/gate_codes.json) และการอัปเกรดฐานเก่า"""

from __future__ import annotations

import json
import pathlib
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import gate_codes as gc
import import_crossing_khaengs as ick
import import_khaengs as ik
import init_db

ROOT = pathlib.Path(__file__).resolve().parent.parent


def reg(khaeng: str, *gates: tuple[str, str, int], retired: tuple[tuple[str, str, int], ...] = ()) -> dict:
    def g(km: str, between: str, row: int) -> dict:
        return {"km": km, "between": between, "source_row": row}
    return {"khaeng": khaeng, "_source": "data/source/x.xlsx", "_sheet": "ชีต",
            "gates": [g(*x) for x in gates], "retired": [g(*x) for x in retired]}


def by_km(entries: list[dict]) -> dict[str, str]:
    return {e["km"]: e["code"] for e in entries}


class TestIssue(unittest.TestCase):
    def setUp(self) -> None:
        self.first, _ = gc.issue([reg("ขอนแก่น", ("150+100.00", "ก - ข", 5), ("150+900.00", "ข - ค", 6))], [])

    def test_first_issue_runs_in_registry_order_with_retired_last(self) -> None:
        entries, _ = gc.issue([reg("ลำชี", ("300+000.00", "ก - ข", 5), retired=(("200+000.00", "ข - ค", 4),))], [])
        self.assertEqual([(e["code"], e["km"]) for e in entries], [("ลช-001", "300+000.00"), ("ลช-002", "200+000.00")])

    def test_running_again_changes_nothing(self) -> None:
        again, report = gc.issue([reg("ขอนแก่น", ("150+100.00", "ก - ข", 5), ("150+900.00", "ข - ค", 6))], self.first)
        self.assertEqual(again, self.first)
        self.assertEqual((report["new"], report["missing"]), ([], []))

    def test_order_in_source_does_not_matter(self) -> None:
        again, _ = gc.issue([reg("ขอนแก่น", ("149+000.00", "ฮ - ก", 5), ("150+900.00", "ข - ค", 6), ("150+100.00", "ก - ข", 7))], self.first)
        self.assertEqual(by_km(again), {"150+100.00": "ขอ-001", "150+900.00": "ขอ-002", "149+000.00": "ขอ-003"})

    def test_km_corrected_in_same_row_keeps_code_and_remembers_old_km(self) -> None:
        again, report = gc.issue([reg("ขอนแก่น", ("150+111.00", "ก - ข", 5), ("150+900.00", "ข - ค", 6))], self.first)
        self.assertEqual(by_km(again)["150+111.00"], "ขอ-001")
        self.assertEqual(again[0]["old_kms"], ["150+100.00"])
        self.assertEqual(report["new"], [])

    def test_between_corrected_keeps_code(self) -> None:
        again, _ = gc.issue([reg("ขอนแก่น", ("150+100.00", "ก - ง", 9), ("150+900.00", "ข - ค", 6))], self.first)
        self.assertEqual(by_km(again)["150+100.00"], "ขอ-001")

    def test_two_gates_with_same_km_have_their_own_codes(self) -> None:
        r = reg("ศรีราชา", ("144+375.20", "บางละมุง - พัทยา", 392), ("144+375.20", "บางละมุง แยกคลัง", 393))
        entries, _ = gc.issue([r], [])
        self.assertEqual([e["code"] for e in entries], ["ศช-001", "ศช-002"])
        r["gates"].reverse()
        self.assertEqual(gc.issue([r], entries)[0], entries)
        self.assertEqual([c["code"] for c in gc.entries_for(r, entries)], ["ศช-002", "ศช-001"])

    def test_missing_gate_keeps_its_code_and_number_is_never_reused(self) -> None:
        again, report = gc.issue([reg("ขอนแก่น", ("150+100.00", "ก - ข", 5), ("160+000.00", "ค - ง", 7))], self.first)
        self.assertEqual(by_km(again), {"150+100.00": "ขอ-001", "150+900.00": "ขอ-002", "160+000.00": "ขอ-003"})
        self.assertEqual([e["code"] for e in report["missing"]], ["ขอ-002"])
        self.assertEqual([e["code"] for e in report["new"]], ["ขอ-003"])

    def test_unknown_khaeng_abbreviation_is_not_invented(self) -> None:
        with self.assertRaisesRegex(ValueError, "ตัวย่อ"):
            gc.issue([reg("ธนบุรี", ("1+000.00", "ก - ข", 5))], [])


class TestSavedLedger(unittest.TestCase):
    def test_every_registry_gate_has_one_unique_code_without_km(self) -> None:
        entries = gc.load()
        codes = [e["code"] for e in entries]
        self.assertEqual(len(codes), len(set(codes)))
        for c in codes:
            self.assertRegex(c, r"^[ก-ฮ][ก-ฮใ]-\d{3}$")
        for r in gc.load_registries():
            got = gc.entries_for(r, entries)
            self.assertEqual(len(got), len(r["gates"]) + len(r.get("retired", [])))
            self.assertNotIn(None, got, r["khaeng"])
            self.assertTrue(all(e["code"].startswith(gc.KHAENG_ABBR[r["khaeng"]] + "-") for e in got))
            self.assertTrue(all(e["source_file"] and e["source_row"] for e in got), r["khaeng"])

    def test_saved_ledger_is_current(self) -> None:
        entries, report = gc.issue(gc.load_registries(), gc.load())
        self.assertEqual(entries, gc.load())
        self.assertEqual(report["new"], [])


class TestDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.fresh = pathlib.Path(cls.tmp.name) / "fresh.db"
        init_db.init_database(db_path=cls.fresh, export_sql_file=False)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def setUp(self) -> None:
        self.db = pathlib.Path(self.tmp.name) / "g.db"
        shutil.copyfile(self.fresh, self.db)
        self.conn = sqlite3.connect(self.db)
        self.conn.row_factory = sqlite3.Row

    def tearDown(self) -> None:
        self.conn.close()

    def make_old(self) -> None:
        """ถอดช่องที่เพิ่มในใบ #55 ออก ให้เหมือนฐานก่อนอัปเกรด"""
        self.conn.commit()
        self.conn.execute("DROP INDEX IF EXISTS idx_gate_code")
        for col in init_db.GATE_IDENTITY_COLUMNS:
            self.conn.execute(f"ALTER TABLE gate DROP COLUMN {col}")
        self.conn.commit()

    def test_new_database_has_codes_and_source_rows(self) -> None:
        rows = self.conn.execute("SELECT * FROM gate").fetchall()
        self.assertEqual(len({r["gate_code"] for r in rows}), 180)
        g = self.conn.execute("SELECT * FROM gate WHERE km = '150+987.80'").fetchone()
        self.assertEqual((g["gate_code"], g["source_row"]), ("ขอ-001", 5))
        self.assertIn("สสญ.ขอ.xlsx", g["source_file"])
        self.assertIsNone(g["confirmed_by"])
        self.assertIsNone(g["line"], "ไฟล์แขวงขอนแก่นไม่มีช่องสาย จึงต้องเว้นว่าง")

    def test_upgrade_keeps_faults_on_the_same_gate(self) -> None:
        before = self.conn.execute("SELECT f.id, f.gate_id, g.km FROM fault f JOIN gate g ON g.id = f.gate_id ORDER BY f.id").fetchall()
        codes = dict(self.conn.execute("SELECT id, gate_code FROM gate").fetchall())
        self.make_old()
        init_db.migrate_db(self.conn)
        after = self.conn.execute("SELECT f.id, f.gate_id, g.km FROM fault f JOIN gate g ON g.id = f.gate_id ORDER BY f.id").fetchall()
        self.assertEqual([tuple(r) for r in after], [tuple(r) for r in before])
        self.assertGreater(len(before), 0)
        self.assertEqual(dict(self.conn.execute("SELECT id, gate_code FROM gate").fetchall()), codes)

    def test_upgrade_finds_gate_whose_km_was_fixed(self) -> None:
        gid = self.conn.execute("SELECT id FROM gate WHERE gate_code = 'ขอ-007'").fetchone()[0]
        old = self.conn.execute("SELECT km FROM gate WHERE id = ?", (gid,)).fetchone()[0]
        self.conn.execute("UPDATE gate SET km = '999+111.00', km_meters = 999111 WHERE id = ?", (gid,))
        self.conn.execute(
            "INSERT INTO registry_history (gate_id, change_kind, field_name, old_value, new_value, confirmed_by, confirmed_at)"
            " VALUES (?, 'admin_fix_km', 'km', ?, '999+111.00', 'x', 'x')", (gid, old))
        self.make_old()
        init_db.migrate_db(self.conn)
        self.assertEqual(self.conn.execute("SELECT gate_code FROM gate WHERE id = ?", (gid,)).fetchone()[0], "ขอ-007")

    def test_gate_that_cannot_be_matched_is_left_blank(self) -> None:
        self.conn.execute("UPDATE gate SET km = '999+111.00', between_stations = 'ไม่รู้' WHERE gate_code = 'ขอ-007'")
        self.make_old()
        init_db.migrate_db(self.conn)
        rows = self.conn.execute("SELECT km FROM gate WHERE gate_code IS NULL").fetchall()
        self.assertEqual([r[0] for r in rows], ["999+111.00"])
        self.assertEqual([g["km"] for g in gc.uncoded(self.conn)], ["999+111.00"])

    def test_reimport_after_km_and_between_edits_adds_no_duplicate(self) -> None:
        ik.import_all(self.conn, live_since="x")
        ick.import_crossing_khaengs(self.conn, live_since="x")
        n = self.conn.execute("SELECT COUNT(*) FROM gate").fetchone()[0]
        self.conn.execute("UPDATE gate SET km = '888+000.00' WHERE gate_code IN ('ลช-005', 'ทส-005')")
        self.conn.execute("UPDATE gate SET between_stations = 'แก้แล้ว' WHERE gate_code IN ('นว-006', 'หห-006')")
        ik.import_all(self.conn, live_since="x")
        ick.import_crossing_khaengs(self.conn, live_since="x")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM gate").fetchone()[0], n)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM gate WHERE km = '888+000.00'").fetchone()[0], 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM gate WHERE gate_code IS NULL").fetchone()[0], 0)

    def test_import_moves_gate_stored_under_the_wrong_khaeng(self) -> None:
        ick.import_crossing_khaengs(self.conn, live_since="x")
        n = self.conn.execute("SELECT COUNT(*) FROM gate").fetchone()[0]
        g = self.conn.execute("SELECT id, gate_code FROM gate WHERE km = '103+664.00'").fetchone()
        self.assertTrue(g["gate_code"].startswith("ศช-"))
        self.conn.execute("UPDATE gate SET khaeng = 'ฉะเชิงเทรา', ton = 'ฉะเชิงเทรา' WHERE id = ?", (g["id"],))
        self.conn.execute(
            "INSERT INTO fault (gate_id, report_telegram, reported_at, symptom, cause, usability, watchkeeper_status,"
            " repair_status, source_channel, created_by, created_at, updated_by, updated_at)"
            " VALUES (?, 't', '2026-12-01', 's', 'c', 'u', 'w', 'r', 'web', 'x', 'x', 'x', 'x')", (g["id"],))
        self.make_old()
        res = ick.import_crossing_khaengs(self.conn, live_since="x")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM gate").fetchone()[0], n)
        row = self.conn.execute("SELECT * FROM gate WHERE id = ?", (g["id"],)).fetchone()
        self.assertEqual((row["khaeng"], row["ton"], row["gate_code"]), ("ศรีราชา", "ศรีราชา ที่ชลบุรี", g["gate_code"]))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM fault WHERE gate_id = ?", (g["id"],)).fetchone()[0], 1)
        self.assertEqual(res["moved_gates"], [g["gate_code"]])
        hist = self.conn.execute("SELECT field_name, old_value, new_value FROM registry_history WHERE gate_id = ?", (g["id"],)).fetchall()
        self.assertIn(("khaeng", "ฉะเชิงเทรา", "ศรีราชา"), [tuple(h) for h in hist])

    def test_import_refuses_to_guess_when_a_gate_has_no_code(self) -> None:
        ick.import_crossing_khaengs(self.conn, live_since="x")
        self.conn.execute("UPDATE gate SET gate_code = NULL, km = '777+000.00', between_stations = 'ไม่รู้' WHERE gate_code = 'ทส-005'")
        with self.assertRaisesRegex(ValueError, r"777\+000\.00"):
            ick.import_crossing_khaengs(self.conn, live_since="x")

    def test_person_can_set_code_by_hand_once(self) -> None:
        gid = self.conn.execute("SELECT id FROM gate WHERE gate_code = 'ขอ-007'").fetchone()[0]
        self.conn.execute("UPDATE gate SET gate_code = NULL, source_row = NULL WHERE id = ?", (gid,))
        gc.set_code(self.conn, gid, "ขอ-007")
        g = self.conn.execute("SELECT gate_code, source_row FROM gate WHERE id = ?", (gid,)).fetchone()
        self.assertEqual((g[0], g[1]), ("ขอ-007", 11))
        with self.assertRaises(ValueError):
            gc.set_code(self.conn, gid, "ขอ-008")

    def test_retired_gates_stay_in_registry_and_out_of_active_count(self) -> None:
        self.conn.execute("UPDATE gate SET is_active = 0, gate_status = 'ปกติ' WHERE gate_code = 'ขอ-007'")
        self.conn.commit()
        init_db.migrate_db(self.conn)
        self.assertEqual(self.conn.execute("SELECT gate_status FROM gate WHERE gate_code = 'ขอ-007'").fetchone()[0], "ยกเลิกแล้ว")
        ik.import_all(self.conn, live_since="x")
        got = dict(self.conn.execute("SELECT khaeng, COUNT(*) FROM gate WHERE gate_status = 'ยกเลิกแล้ว' AND is_active = 0 GROUP BY khaeng").fetchall())
        self.assertEqual(got, {"ขอนแก่น": 1, "ลำชี": 3, "นครสวรรค์": 12, "ลำปาง": 2})


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""ชุดทดสอบการสร้างและนำเข้าทะเบียนร่าง 5 แขวงจากบัญชีทางผ่าน รฟท."""

from __future__ import annotations

import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import build_crossing_registries as bcr
import import_crossing_khaengs as ick
import init_db

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CANONICAL_TYPES = {"ก.0", "ก.1", "ก.2", "ก.3", "ก.4", "ข.1", "ข.2"}


class TestCrossingRegistries(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.units = json.loads((DATA_DIR / "units_all_tons.json").read_text(encoding="utf-8"))["units"]
        cls.unit_tons = {u["name"]: {t["short_name"] for t in u["tons"]} for u in cls.units}

    def test_01_generated_registries_schema_coords_and_ocr_kms(self) -> None:
        counts: dict[str, int] = {}
        by_khaeng: dict[str, dict[str, Any]] = {}

        for khaeng, _sheet, filename in bcr.KHAENG_OUTPUTS:
            path = DATA_DIR / filename
            self.assertTrue(path.is_file(), f"Missing {path}")
            reg = json.loads(path.read_text(encoding="utf-8"))
            by_khaeng[khaeng] = reg
            gates = reg["gates"]
            counts[khaeng] = len(gates)
            self.assertEqual(reg["total"], len(gates))
            self.assertGreater(len(gates), 0)

            for g in gates:
                self.assertIn(g["type"], CANONICAL_TYPES)
                self.assertIn(g["ton"], self.unit_tons[khaeng], f"Unknown ton {g['ton']} in {khaeng}")
                if g["lat"] is not None or g["lon"] is not None:
                    self.assertIsNotNone(g["lat"])
                    self.assertIsNotNone(g["lon"])
                    self.assertTrue(5.0 <= g["lat"] <= 21.0, f"Invalid lat {g['lat']} in {khaeng} {g['km']}")
                    self.assertTrue(97.0 <= g["lon"] <= 106.0, f"Invalid lon {g['lon']} in {khaeng} {g['km']}")

        # ตรวจจำนวนขั้นต่ำที่คาดจากบัญชีทางผ่าน
        self.assertGreaterEqual(counts["ฉะเชิงเทรา"], 90)
        self.assertGreaterEqual(counts["ศรีราชา"], 70)
        self.assertGreaterEqual(counts["หัวหิน"], 90)
        self.assertGreaterEqual(counts["ทุ่งสง"], 120)
        self.assertGreaterEqual(counts["หาดใหญ่"], 85)

        # ฉะเชิงเทราไม่ควรมี (branch, km) ซ้ำ
        cc_pairs = [(g["branch"], g["km"]) for g in by_khaeng["ฉะเชิงเทรา"]["gates"]]
        self.assertEqual(len(cc_pairs), len(set(cc_pairs)))

        # ตรวจ กม. จริงจาก OCR เช้าวันที่ 15 ธ.ค. 2569
        hy_kms = {g["km"] for g in by_khaeng["หาดใหญ่"]["gates"]}
        for km in ("1008+908.00", "908+656.25", "955+595.50", "1102+867.02"):
            self.assertIn(km, hy_kms)

        ts_kms = {g["km"] for g in by_khaeng["ทุ่งสง"]["gates"]}
        for km in ("678+375.00", "657+162.80"):
            self.assertIn(km, ts_kms)

        cc_kms = {g["km"] for g in by_khaeng["ฉะเชิงเทรา"]["gates"]}
        self.assertIn("045+448.40", cc_kms)

    def test_02_import_into_temp_db_idempotent_and_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            db_path = pathlib.Path(tmp_str) / "test_gate.db"
            init_db.init_database(db_path=db_path, export_sql_file=False)

            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            try:
                # สร้างข้อมูลรูปจำลองที่เคยค้างเป็น other_district และชื่อ alias แขวง สสญ.ฉท.
                with conn:
                    conn.execute(
                        """
                        INSERT INTO line_message (webhook_event_id, line_message_id, message_kind, raw_text, received_at, khaeng_name, khaeng_status)
                        VALUES ('ev-cc', 'm-cc', 'daily_report', '[รูปรายงาน แขวง สสญ.ฉท. 15 ธันวาคม 2569]', '2026-12-15T01:22:35Z', 'แขวง สสญ.ฉท.', 'resolved')
                        """
                    )
                    msg_cc = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                    conn.execute(
                        """
                        INSERT INTO line_image (
                            line_message_id, webhook_event_id, line_message_key, image_category, khaeng_name,
                            report_date, ocr_engine, ocr_status, ocr_json, triage_status, received_at, khaeng_status
                        ) VALUES (?, 'ev-cc', 'm-cc', 'daily_report', 'แขวง สสญ.ฉท.', '15 ธันวาคม 2569', 'gemini', 'done', ?, 'other_district', '2026-12-15T01:22:35Z', 'resolved')
                        """,
                        (
                            msg_cc,
                            json.dumps(
                                {
                                    "image_category": "daily_report",
                                    "khaeng_name": "แขวง สสญ.ฉท.",
                                    "report_date": "15 ธันวาคม 2569",
                                    "open_fault_items": [],
                                    "resolved_items": [],
                                    "out_of_service_items": [],
                                },
                                ensure_ascii=False,
                            ),
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO line_message (webhook_event_id, line_message_id, message_kind, raw_text, received_at, khaeng_name, khaeng_status)
                        VALUES ('ev-hy', 'm-hy', 'daily_report', '[รูปรายงาน หาดใหญ่ 15 ธันวาคม 2569]', '2026-12-15T04:09:00Z', 'หาดใหญ่', 'resolved')
                        """
                    )
                    msg_hy = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                    conn.execute(
                        """
                        INSERT INTO line_image (
                            line_message_id, webhook_event_id, line_message_key, image_category, khaeng_name,
                            report_date, ocr_engine, ocr_status, ocr_json, triage_status, received_at, khaeng_status
                        ) VALUES (?, 'ev-hy', 'm-hy', 'daily_report', 'หาดใหญ่', '15 ธันวาคม 2569', 'gemini', 'done', ?, 'other_district', '2026-12-15T04:09:00Z', 'resolved')
                        """,
                        (
                            msg_hy,
                            json.dumps(
                                {
                                    "image_category": "daily_report",
                                    "khaeng_name": "หาดใหญ่",
                                    "report_date": "15 ธันวาคม 2569",
                                    "open_fault_items": [
                                        {
                                            "order": 1,
                                            "scope": "ทั้งหมด",
                                            "gate_type": "ก.0",
                                            "km": "1008+908.00",
                                            "symptom": "",
                                            "cause": "",
                                            "repair_status": "",
                                            "usage_status": "",
                                            "guard_status": "",
                                            "telegram": "",
                                            "fault_date": "",
                                            "note": "ชำรุด",
                                        }
                                    ],
                                    "resolved_items": [],
                                    "out_of_service_items": [],
                                },
                                ensure_ascii=False,
                            ),
                        ),
                    )

                with conn:
                    res1 = ick.import_crossing_khaengs(
                        conn,
                        live_since="2026-12-15T00:00:00+07:00",
                        replay_date="2026-12-15",
                    )
                self.assertEqual(sum(res1["added_gates"].values()), 516)
                self.assertEqual(res1["normalized_images"], 1)
                self.assertEqual(res1["normalized_messages"], 1)
                self.assertEqual(res1["promoted_ready_images"], 2)
                self.assertGreaterEqual(res1["replayed_proposals"], 1)

                # ตรวจบัญชี, khaeng_setting, และ alias
                for khaeng, _fn, uname, _dn in ick.CROSSING_KHAENGS:
                    ks = conn.execute("SELECT auto_apply_enabled FROM khaeng_setting WHERE khaeng = ?", (khaeng,)).fetchone()
                    self.assertIsNotNone(ks)
                    self.assertEqual(ks["auto_apply_enabled"], 1)
                    acc = conn.execute("SELECT username, role, khaeng FROM account WHERE username = ?", (uname,)).fetchone()
                    self.assertIsNotNone(acc)
                    self.assertEqual(acc["role"], "khaeng")
                    self.assertEqual(acc["khaeng"], khaeng)

                leftover_alias = conn.execute(
                    "SELECT COUNT(*) FROM line_image WHERE khaeng_name IN ('แขวง สสญ.ฉท.', 'สสญ.ฉท.')"
                ).fetchone()[0]
                self.assertEqual(leftover_alias, 0)

                # รันซ้ำอีกครั้งต้องไม่เพิ่มแถว (idempotent 100%)
                gates_before = conn.execute("SELECT COUNT(*) FROM gate").fetchone()[0]
                props_before = conn.execute("SELECT COUNT(*) FROM proposal").fetchone()[0]
                with conn:
                    res2 = ick.import_crossing_khaengs(
                        conn,
                        live_since="2026-12-15T00:00:00+07:00",
                        replay_date="2026-12-15",
                    )
                self.assertEqual(sum(res2["added_gates"].values()), 0)
                self.assertEqual(res2["replayed_proposals"], 0)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM gate").fetchone()[0], gates_before)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM proposal").fetchone()[0], props_before)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()

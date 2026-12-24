#!/usr/bin/env python3
"""ชุดทดสอบการสร้างและนำเข้าทะเบียนร่าง 5 แขวงจากบัญชีทางผ่าน รฟท."""

from __future__ import annotations

import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from typing import Any

import openpyxl

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import build_ayutthaya_proto as ayp
import build_crossing_registries as bcr
import import_crossing_khaengs as ick
import init_db
import parse_line_report as plr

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

        self.assertEqual(counts, {"ฉะเชิงเทรา": 106, "ศรีราชา": 88, "หัวหิน": 102, "ทุ่งสง": 131, "หาดใหญ่": 93})
        # แถวที่ข้ามต้องอยู่ในไฟล์ให้คนตรวจ ไม่ข้ามเงียบ
        skipped = {(k, s["source_row"]) for k, r in by_khaeng.items() for s in r["skipped"] if s["reason"].startswith("อ่าน กม.")}
        self.assertEqual(skipped, {("ฉะเชิงเทรา", 106), ("ฉะเชิงเทรา", 165), ("ทุ่งสง", 1031)})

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

    def test_hatyai_account_name_is_fixed_in_new_and_old_db(self) -> None:
        names = {k: name for k, _, _, name in ick.CROSSING_KHAENGS}
        self.assertEqual(names["หาดใหญ่"], "สสญ.หใ. (หาดใหญ่)")
        with tempfile.TemporaryDirectory() as tmp:
            db_path = pathlib.Path(tmp) / "old.db"
            init_db.init_database(db_path=db_path, export_sql_file=False)
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute(
                    "INSERT INTO account (username, role, khaeng, display_name, password_hash, updated_at)"
                    " VALUES ('hatyai', 'khaeng', 'หาดใหญ่', 'สสญ.หด. (หาดใหญ่)', 'hash-เดิม', 'x')"
                )
                conn.commit()
                init_db.migrate_db(conn)
                row = conn.execute("SELECT display_name, password_hash FROM account WHERE username = 'hatyai'").fetchone()
                self.assertEqual(tuple(row), ("สสญ.หใ. (หาดใหญ่)", "hash-เดิม"))
            finally:
                conn.close()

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
                self.assertEqual(sum(res1["added_gates"].values()), 520)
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


# ข้อความแต่งขึ้นทั้งหมด ไม่ใช่ข้อความจาก LINE จริง
CC_ABBR_TEXTS = (
    "รายงานสมมติ แขวง สสญ.ฉท.\nประจำวันที่ 1 ม.ค. 70\n1) กม.999+999.99 คานลงช้า",
    "แจ้งเหตุสมมติ สสญ.ฉท. กม.999+999.99 คานไม่ลง",
    "[รูปรายงาน แขวง สสญ.ฉท. 1 มกราคม 2570]",
    "ข้อความสมมติ ในเขตแขวง สสญ.ฉท. (ทดสอบ แขวง สสญ.ฉท. ซ้ำ)",
)


class TestImportKeepsOriginalLineText(unittest.TestCase):
    def test_import_normalizes_khaeng_name_and_keeps_raw_text(self) -> None:
        # khaeng_name มีทั้งตัวย่อที่เคยรับเข้ามา และชื่อเต็มที่ระบบรับเข้าใหม่เก็บอยู่แล้ว
        stored_names = ("แขวง สสญ.ฉท.", "สสญ.ฉท.", "แขวง สสญ.ฉท.", "ฉะเชิงเทรา")
        with tempfile.TemporaryDirectory() as tmp:
            db_path = pathlib.Path(tmp) / "raw.db"
            init_db.init_database(db_path=db_path, export_sql_file=False)
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            try:
                ids: list[int] = []
                with conn:
                    for text, name in zip(CC_ABBR_TEXTS, stored_names):
                        cur = conn.execute(
                            "INSERT INTO line_message (message_kind, raw_text, received_at, khaeng_name, khaeng_status)"
                            " VALUES ('daily_report', ?, '2027-01-01T01:00:00Z', ?, 'resolved')",
                            (text, name),
                        )
                        ids.append(cur.lastrowid)

                def stored() -> list[tuple[str, str]]:
                    return [
                        tuple(conn.execute("SELECT raw_text, khaeng_name FROM line_message WHERE id = ?", (i,)).fetchone())
                        for i in ids
                    ]

                expected = [(text, "ฉะเชิงเทรา") for text in CC_ABBR_TEXTS]
                with conn:
                    res1 = ick.import_crossing_khaengs(conn, live_since="2027-01-01T00:00:00+07:00")
                self.assertEqual(stored(), expected)
                self.assertEqual(res1["normalized_messages"], 3)

                with conn:
                    res2 = ick.import_crossing_khaengs(conn, live_since="2027-01-01T00:00:00+07:00")
                self.assertEqual(stored(), expected)
                self.assertEqual(res2["normalized_messages"], 0)
            finally:
                conn.close()

    def test_reader_knows_chachoengsao_abbr_in_original_text(self) -> None:
        for text in CC_ABBR_TEXTS:
            with self.subTest(text=text):
                self.assertEqual(plr.detect_khaeng_in_text(text)[0], "ฉะเชิงเทรา")
        for name in ("สสญ.ฉท.", "แขวง สสญ.ฉท."):
            with self.subTest(name=name):
                self.assertEqual(plr.normalize_khaeng_name(name), "ฉะเชิงเทรา")


HEAD = ["ลำดับ\nที่", "รหัส", "ระหว่างสถานี", "ชื่อถนน", "ศูนย์กลาง", "ระหว่าง\nเสาโทรเลข", "Longitude", "Latitude",
        "ประเภท\nทางผ่าน", "", "", "", "", "อำเภอ", "จังหวัด", "ในพื้นที่\nสสญ."]


def make_ledger(path: pathlib.Path, rows: dict[str, dict[int, list[Any]]]) -> pathlib.Path:
    """สมุดงานจำลองที่จัดคอลัมน์เหมือนบัญชีทางผ่าน (CI ไม่มีไฟล์จริง)"""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sheet in ("สายเหนือ", "สายตะวันออกเฉียงเหนือ", "สายใต้", "สายตะวันออก"):
        ws = wb.create_sheet(sheet)
        for c, h in enumerate(HEAD, 1):
            ws.cell(3, c, h)
        for r, (between, road, km, kind, khaeng) in rows.get(sheet, {}).items():
            for c, v in ((3, between), (4, road), (5, km), (9, kind), (16, khaeng)):
                ws.cell(r, c, v)
    wb.save(path)
    return path


class TestSplitByKhaengColumn(unittest.TestCase):
    def build(self, rows: dict[str, dict[int, list[Any]]]) -> dict[str, dict[str, Any]]:
        with tempfile.TemporaryDirectory() as tmp:
            return bcr.build_all(make_ledger(pathlib.Path(tmp) / "l.xlsx", rows))

    def test_khaeng_comes_from_the_column_not_the_row_range(self) -> None:
        out = self.build({"สายตะวันออก": {
            333: ["ก - ข", "ถ.หนึ่ง", "103+000.00", "ข.1", "สสญ.ฉท."],
            334: ["ข - ค", "ถ.สอง", "103+664.00", "ข.1", "สสญ.ศช."],
        }})
        self.assertEqual([g["km"] for g in out["ฉะเชิงเทรา"]["gates"]], ["103+000.00"])
        moved = out["ศรีราชา"]["gates"][0]
        self.assertEqual((moved["km"], moved["ton"], moved["road"], moved["source_row"]),
                         ("103+664.00", "ศรีราชา ที่ชลบุรี", "ถ.สอง", 334))
        self.assertTrue(moved["ton_uncertain"])
        self.assertFalse(out["ฉะเชิงเทรา"]["gates"][0]["ton_uncertain"])

    def test_gate_outside_the_known_rows_is_not_dropped(self) -> None:
        out = self.build({"สายใต้": {113: ["ก - ข", None, "98+006.00", "ข.1", "สสญ.หห."]}})
        g = out["หัวหิน"]["gates"][0]
        self.assertEqual((g["km"], g["ton"], g["road"]), ("098+006.00", "เพชรบุรี", "ไม่มีข้อมูล"))

    def test_skipped_rows_are_listed_with_reason(self) -> None:
        out = self.build({"สายตะวันออก": {
            60: ["ก - ข", None, "45+000.00", "ข.1", "สสญ.ฉท."],
            106: ["ข - ค", None, "130+794.60 (ยธ.130+744.60)", "ก.1", "สสญ.ฉท."],
            200: ["ก - ข", None, "45+000.00", "ข.1", "สสญ.ฉท."],
            300: ["ง - จ", None, "80+000.00", "ข.1", None],
            301: ["ง - จ", None, "81+000.00", "Overpass", "สสญ.ฉท."],
        }})
        got = {s["source_row"]: s["reason"] for s in out["ฉะเชิงเทรา"]["skipped"]}
        self.assertEqual(set(got), {106, 200, 300})
        self.assertIn("อ่าน กม.", got[106])
        self.assertIn("แถว 60", got[200])
        self.assertIn("ช่องแขวง", got[300])
        self.assertEqual(out["ฉะเชิงเทรา"]["not_gate_rows"], {"Overpass": 1})

    def test_ayutthaya_uses_the_column_and_never_makes_up_values(self) -> None:
        rows = {"สายเหนือ": {
            77: ["ก - ข", "ถ.หนึ่ง", "69+582.00", "ข.1", "สสญ.อย."],
            78: ["ข - ค", None, "70+000.00", "ข.1", "สสญ.นว."],
            140: [None, None, "146+000.00", "ก.1", "สสญ.อย."],
        }}
        with tempfile.TemporaryDirectory() as tmp:
            reg = ayp.build_ayutthaya_draft_registry(make_ledger(pathlib.Path(tmp) / "l.xlsx", rows))
        self.assertEqual([g["km"] for g in reg["gates"]], ["069+582.00", "146+000.00"])
        self.assertEqual([g["point_id"] for g in reg["gates"]], [None, None])
        self.assertEqual(reg["gates"][1]["between"], "ไม่มีข้อมูล")

    def test_real_ayutthaya_file_with_blanks_stays_blank(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "real.csv"
            src.write_text("km,point_id,type,ton\n69+582.00,,,\n", encoding="utf-8")
            g = ayp.import_real_ayutthaya_registry(src)["gates"][0]
        self.assertEqual((g["point_id"], g["type"], g["ton"], g["source_row"]), (None, "ไม่มีข้อมูล", "ไม่มีข้อมูล", 2))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""ชุดทดสอบเครื่องมือขึ้นระบบจริง: backup_gate_data.py และ manage_accounts.py"""

from __future__ import annotations

import pathlib
import sqlite3
import sys
import tempfile
import unittest

TOOLS_DIR = pathlib.Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import backup_gate_data as bgd  # noqa: E402
import import_khaengs as ik  # noqa: E402
import init_db  # noqa: E402
import manage_accounts as ma  # noqa: E402
import server as srv  # noqa: E402


class TestGoLiveTools(unittest.TestCase):
    def test_01_backup_and_restore_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = pathlib.Path(tmp_str)
            data_dir = tmp / "gate-data"
            data_dir.mkdir(parents=True)
            db_path = data_dir / "khonkaen.db"
            init_db.init_database(db_path=db_path, export_sql_file=False)
            ik.import_into_existing_db(db_path, live_since="2026-12-05T00:00:00+07:00")

            media_dir = data_dir / "images" / "2026-12"
            media_dir.mkdir(parents=True)
            sample_img = media_dir / "test.png"
            sample_img.write_bytes(b"PNG-FAKE-DATA-123")

            bak_dir = tmp / "backups" / "snap1"
            manifest = bgd.backup_gate_data(data_dir, bak_dir)
            self.assertEqual(manifest["db_integrity"], "ok")
            self.assertEqual(manifest["db_filename"], "khonkaen.db")
            self.assertEqual(manifest["counts"]["gate"], 567 + 15)
            self.assertTrue((bak_dir / "khonkaen.db").is_file())
            self.assertTrue((bak_dir / "backup_manifest.json").is_file())
            self.assertEqual((bak_dir / "images" / "2026-12" / "test.png").read_bytes(), b"PNG-FAKE-DATA-123")

            # ทำลายข้อมูลใน data_dir จำลองเหตุการณ์ผิดพลาด
            sample_img.unlink()
            conn = sqlite3.connect(db_path)
            conn.execute("DELETE FROM proposal")
            conn.execute("DELETE FROM gate WHERE khaeng = 'แก่งคอย'")
            conn.commit()
            conn.close()

            # กู้คืนจาก backup
            res = bgd.restore_gate_data(bak_dir, data_dir)
            self.assertEqual(res["db_integrity"], "ok")
            self.assertIsNotNone(res["previous_saved_at"])
            self.assertTrue(pathlib.Path(res["previous_saved_at"]).is_dir())
            self.assertEqual((data_dir / "images" / "2026-12" / "test.png").read_bytes(), b"PNG-FAKE-DATA-123")

            conn2 = sqlite3.connect(db_path)
            try:
                cnt_gk = conn2.execute("SELECT COUNT(*) FROM gate WHERE khaeng = 'แก่งคอย'").fetchone()[0]
                cnt_prop = conn2.execute("SELECT COUNT(*) FROM proposal").fetchone()[0]
                self.assertEqual(cnt_gk, 57)
                self.assertGreater(cnt_prop, 0)
            finally:
                conn2.close()

    def test_02_manage_accounts_passwords_fix_km_and_retire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            db_path = pathlib.Path(tmp_str) / "gate.db"
            init_db.init_database(db_path=db_path, export_sql_file=False)

            accs = ma.list_accounts(db_path)
            self.assertEqual(len(accs), 7)
            self.assertIn("superuser", {a["username"] for a in accs})
            self.assertTrue(all(a["has_password"] == 0 for a in accs))

            # รหัสผ่านไม่ตรงกันต้อง error
            answers = iter(["pw1", "pw2"])
            with self.assertRaises(ValueError):
                ma.set_passwords_interactive(db_path, usernames=["khonkaen"], prompt_fn=lambda _: next(answers))

            # ตั้งรหัสผ่านให้ถูกต้อง
            ok_answers = iter(["SecRet!2026", "SecRet!2026", "HqPass!2026", "HqPass!2026"])
            updated = ma.set_passwords_interactive(
                db_path,
                usernames=["khonkaen", "hq"],
                prompt_fn=lambda _: next(ok_answers),
            )
            self.assertEqual(updated, ["khonkaen", "hq"])

            accs_after = {a["username"]: a for a in ma.list_accounts(db_path)}
            self.assertEqual(accs_after["khonkaen"]["has_password"], 1)
            self.assertEqual(accs_after["hq"]["has_password"], 1)

            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            try:
                # ตรวจสอบ hash ผ่าน verify_password
                row_kk = conn.execute("SELECT password_hash FROM account WHERE username = 'khonkaen'").fetchone()
                self.assertTrue(srv.verify_password("SecRet!2026", row_kk["password_hash"]))
                self.assertFalse(srv.verify_password("wrong", row_kk["password_hash"]))

                open_gate = conn.execute(
                    "SELECT g.id FROM gate g JOIN fault f ON f.gate_id = g.id WHERE f.cancel_telegram IS NULL LIMIT 1"
                ).fetchone()
                clean_gate = conn.execute(
                    "SELECT id, km FROM gate WHERE is_active = 1 AND id NOT IN (SELECT gate_id FROM fault WHERE cancel_telegram IS NULL) LIMIT 1"
                ).fetchone()
            finally:
                conn.close()

            # 1. fix_gate_km -> อัปเดต km, km_meters และลง registry_history
            fix_res = ma.fix_gate_km(
                db_path,
                gate_id=clean_gate["id"],
                new_km="555+123.45",
                reason="ทดสอบแก้ กม. จาก CLI",
            )
            self.assertEqual(fix_res["new_km"], "555+123.45")
            self.assertEqual(fix_res["km_meters"], 555123.45)

            # 2. retire_gate บนเครื่องที่มีเหตุค้างอยู่ต้องโดนปฏิเสธ
            with self.assertRaises(ValueError):
                ma.retire_gate(db_path, gate_id=open_gate["id"], reason="ลองยกเลิกทั้งที่ยังมีเหตุค้าง")

            # 3. retire_gate บนเครื่องที่ไม่มีเหตุค้างต้องสำเร็จและลงประวัติ
            ret_res = ma.retire_gate(db_path, gate_id=clean_gate["id"], reason="แขวงแจ้งรื้อถอน")
            self.assertEqual(ret_res["is_active"], 0)
            self.assertEqual(ret_res["gate_status"], "ยกเลิกแล้ว")

            conn3 = sqlite3.connect(db_path)
            conn3.row_factory = sqlite3.Row
            try:
                hist = conn3.execute(
                    "SELECT field_name, new_value, confirmed_by, reason FROM registry_history WHERE gate_id = ? ORDER BY id",
                    (clean_gate["id"],),
                ).fetchall()
                self.assertEqual(len(hist), 2)
                self.assertEqual(hist[0]["field_name"], "km")
                self.assertEqual(hist[1]["field_name"], "gate_status")
                self.assertEqual(hist[1]["new_value"], "ยกเลิกแล้ว")
            finally:
                conn3.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

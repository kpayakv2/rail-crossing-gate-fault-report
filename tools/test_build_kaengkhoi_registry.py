#!/usr/bin/env python3
"""ชุดทดสอบทะเบียนเครื่องกั้นแขวงแก่งคอย"""

from __future__ import annotations

import json
import pathlib
import re
import sys
import unittest
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import build_kaengkhoi_registry as kk

try:
    import pdfplumber
except ImportError:
    pdfplumber = None


class TestKaengKhoi(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        units = json.loads((ROOT / "data" / "units_all_tons.json").read_text(encoding="utf-8"))["units"]
        cls.unit = next(u for u in units if u["name"] == "แก่งคอย")
        table_path = ROOT / kk.TABLE
        if table_path.exists():
            cls.reg = kk.build(table_path, cls.unit)
        else:
            cls.reg = json.loads((ROOT / "data" / "registry_kaengkhoi.json").read_text(encoding="utf-8"))
        cls.by_km = {g["km"]: g for g in cls.reg["gates"]}

    def question(self, topic: str) -> dict:
        return next(q for q in self.reg["questions_for_khaeng"] if q["topic"] == topic)

    def test_counts(self) -> None:
        self.assertEqual((self.reg["total"], self.reg["not_gates_total"]), (57, 10))
        self.assertEqual([self.reg["by_type"][t] for t in ("ก.1", "ก.3", "ก.4", "ข.1")], [8, 7, 4, 38])

    def test_only_k4_differs_from_area_file(self) -> None:
        differ = {t for t in kk.TYPES if self.reg["by_type"][t] != self.unit["by_type"][t]}
        self.assertEqual(differ, {"ก.4"})

    def test_k1_by_ton(self) -> None:
        self.assertEqual(self.question("ข.1 แยกตอน")["tons"], [
            {"ton": "แก่งคอย", "registry": 10, "area_file": 9},
            {"ton": "ปากช่อง", "registry": 4, "area_file": 5},
        ])

    def test_signs_and_flash_lights_are_not_gates(self) -> None:
        self.assertEqual(Counter(g["type"] for g in self.reg["not_gates"]), {"ป้ายจราจร": 6, "ไฟกระพริบ": 4})

    def test_two_systems_are_kept_and_flagged(self) -> None:
        self.assertEqual(self.question("ระบบ")["km"], ["115+102.00", "131+615.00"])
        self.assertEqual(self.by_km["115+102.00"]["system"], "วงจรไฟตอน และ นับล้อ")

    def test_doubtful_values_are_flagged(self) -> None:
        self.assertEqual(self.question("วันขัดกัน")["km"], ["148+332.74"])
        self.assertEqual(self.question("ชนิด")["km"], ["182+760.00", "230+149.55"])
        self.assertEqual(self.question("วันเปิดใช้")["km"], ["132+886.00", "230+149.55"])
        self.assertEqual(len(self.question("ทดลองใช้งาน")["km"]), 4)
        self.assertEqual(self.by_km["132+886.00"]["open_date"], "2548")

    def test_double_track(self) -> None:
        self.assertEqual([k for k, g in self.by_km.items() if g["double_track"] == "ในทางคู่"], ["179+410.00", "182+760.00"])

    @unittest.skipUnless((ROOT / kk.TABLE).exists(), "ย้ายไฟล์ตาราง markdown ออกจากรีโปแล้ว")
    @unittest.skipIf(pdfplumber is None, "ไม่มี pdfplumber")
    def test_matches_pdf(self) -> None:
        """เทียบทุกแถวกับ PDF: กม. และตัวเลข/อักษรอังกฤษทุกตัวในแถวต้องเท่ากัน"""
        plain = lambda s: Counter(re.findall(r"[0-9A-Z]", s))
        pdf_rows = {}
        with pdfplumber.open(ROOT / kk.SOURCE) as pdf:
            for page in pdf.pages:
                for row in page.extract_tables()[0]:
                    if row[0] and row[0].strip().isdigit():
                        pdf_rows[int(row[0])] = " ".join(c or "" for c in row[:15])
        mine = {int(r[0]): " ".join(r) for r in kk.read_rows(ROOT / kk.TABLE)}
        self.assertEqual(set(pdf_rows), set(mine))
        for n in mine:
            self.assertEqual(plain(pdf_rows[n]), plain(mine[n]), n)

    @unittest.skipUnless((ROOT / kk.TABLE).exists(), "ย้ายไฟล์ตาราง markdown ออกจากรีโปแล้ว")
    def test_saved_file_is_current(self) -> None:
        saved = json.loads((ROOT / "data" / "registry_kaengkhoi.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, self.reg)


if __name__ == "__main__":
    unittest.main()

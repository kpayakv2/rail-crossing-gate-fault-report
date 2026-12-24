#!/usr/bin/env python3
"""ชุดทดสอบทะเบียนเครื่องกั้นแขวงนครสวรรค์และลำปาง"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import build_lampang_registry as lp
import build_nakhonsawan_registry as ns


def unit(name: str) -> dict:
    units = json.loads((ROOT / "data" / "units_all_tons.json").read_text(encoding="utf-8"))["units"]
    return next(u for u in units if u["name"] == name)


def question(reg: dict, topic: str) -> dict:
    return next(q for q in reg["questions_for_khaeng"] if q["topic"] == topic)


class TestNakhonSawan(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.reg = ns.build(ROOT / ns.SOURCE, unit("นครสวรรค์"))
        cls.by_km = {g["km"]: g for g in cls.reg["gates"]}

    def test_totals_match_excel_summary(self) -> None:
        # ท้าย Excel สรุป: ในเขตทางคู่ 23 (ก.1 11, ก.2 1, ข.1 11) นอกเขต 85 (ก.0 2, ก.1 30, ข.1 53)
        rows = self.reg["gates"] + self.reg["retired"]
        count = lambda d, t: sum(g["double_track"] == d and g["type"] == t for g in rows)
        self.assertEqual([count("ในทางคู่", t) for t in ("ก.1", "ก.2", "ข.1")], [11, 1, 11])
        self.assertEqual([count("นอกทางคู่", t) for t in ("ก.0", "ก.1", "ข.1")], [2, 30, 53])
        self.assertEqual((self.reg["total"], self.reg["retired_total"]), (96, 12))
        self.assertEqual(self.reg["by_status"], {"ปกติ": 85, "ปิดระบบ": 10, "ไม่มีข้อมูล": 1})

    def test_branch_line_is_kept(self) -> None:
        self.assertEqual(self.by_km["459+550.50"]["line"], "ทางแยกสายสวรรคโลก")
        self.assertEqual(self.by_km["458+645.43"]["line"], "สายเหนือ")

    def test_planned_type_does_not_replace_type(self) -> None:
        g = self.by_km["174+156.76"]
        self.assertEqual((g["type"], g["planned_type"]), ("ข.1", "ก.1"))

    def test_bad_values_are_flagged(self) -> None:
        self.assertEqual(question(self.reg, "เสาโทรเลข")["km"], ["382+692.00"])
        self.assertEqual(self.by_km["234+907.00"]["open_date"], "ไม่มีข้อมูล")
        self.assertEqual(self.by_km["414+916.80"]["km_raw"], "414+916.8")

    def test_saved_file_is_current(self) -> None:
        saved = json.loads((ROOT / "data" / "registry_nakhonsawan.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, self.reg)


class TestLampang(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.reg = lp.build(ROOT / lp.SOURCE, unit("ลำปาง"))
        cls.by_km = {g["km"]: g for g in cls.reg["gates"]}

    def test_totals_match_excel_summary(self) -> None:
        # ท้าย Excel (Update 29.6.69) สรุป ก.0 2, ก.1 20, ข.1 88 (ไฟตอน 37, นับล้อ 51) รวม 110
        self.assertEqual(self.reg["total"], 110)
        self.assertEqual([self.reg["by_type"][t] for t in ("ก.0", "ก.1", "ข.1")], [2, 20, 88])
        systems = [g["system"] for g in self.reg["gates"]]
        self.assertEqual((systems.count("วงจรไฟตอน"), systems.count("นับล้อ")), (37, 51))

    def test_coordinates_are_swapped_back(self) -> None:
        for g in self.reg["gates"]:
            self.assertTrue(17 < g["lat"] < 19, g["km"])
            self.assertTrue(98 < g["lon"] < 101, g["km"])

    def test_dates(self) -> None:
        self.assertEqual(lp.read_date(dt.datetime(2560, 6, 26)), ("26/06/2560", None))
        self.assertIn("ไม่มีจริง", lp.read_date("31 กย. 2548")[1])
        self.assertEqual(lp.read_date("29 ธค. 2545"), ("29 ธค. 2545", None))
        self.assertEqual(lp.read_date(None)[0], "ไม่มีข้อมูล")

    def test_differences_between_sheets(self) -> None:
        self.assertEqual(question(self.reg, "เครื่องที่เพิ่มหลัง 9.3.69")["km"],
                         ["515+426.00", "522+647.05", "554+449.73"])
        self.assertEqual(question(self.reg, "กม. ที่ขยับ")["newer_sheet_km"], ["515+451.30"])

    def test_owner_is_not_guessed(self) -> None:
        self.assertEqual({g["owner"] for g in self.reg["gates"]}, {"ไม่มีข้อมูล"})

    def test_cancelled_gates_are_kept_apart(self) -> None:
        got = [(g["km"], g["type"], g["ton"], g["source_row"]) for g in self.reg["retired"]]
        self.assertEqual(got, [("492+902.72", "ไม่มีข้อมูล", "ศิลาอาสน์", 42), ("723+802.20", "ก.1", "เชียงใหม่", 168)])
        self.assertIn("ใช้สะพานยกระดับแทน", self.reg["retired"][0]["note"])
        self.assertIn("29 มี.ค. 65", self.reg["retired"][1]["note"])

    def test_saved_file_is_current(self) -> None:
        saved = json.loads((ROOT / "data" / "registry_lampang.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, self.reg)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""ชุดทดสอบทะเบียนเครื่องกั้นแขวงลำชี"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import build_lamchi_registry as lc


class TestLamchiRegistry(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        units = json.loads((ROOT / "data" / "units_all_tons.json").read_text(encoding="utf-8"))["units"]
        cls.unit = next(u for u in units if u["name"] == "ลำชี")
        cls.reg = lc.build(ROOT / lc.SOURCE, cls.unit)
        cls.by_km = {g["km"]: g for g in cls.reg["gates"]}

    def test_totals_match_area_file(self) -> None:
        self.assertEqual(self.reg["total"], 124)
        self.assertEqual(self.reg["by_type"], self.unit["by_type"])

    def test_retired_are_kept_apart(self) -> None:
        self.assertEqual([g["km"] for g in self.reg["retired"]],
                         ["301+671.95", "324+024.00", "492+697.00"])

    def test_coordinates_are_swapped_back(self) -> None:
        for g in self.reg["gates"]:
            self.assertTrue(14 < g["lat"] < 16, g["km"])
            self.assertTrue(102 < g["lon"] < 105, g["km"])
        self.assertEqual(lc.check_coordinates(self.reg["gates"]), [])

    def test_year_is_not_guessed(self) -> None:
        text, warning = lc.show_date(dt.datetime(1960, 11, 10))
        self.assertEqual((text, warning), ("10 พ.ย. 60", lc.WARN_YEAR))
        text, warning = lc.show_date(dt.datetime(2027, 9, 22))
        self.assertEqual(text, "22 ก.ย. 27")
        self.assertIn("2027", warning)
        self.assertEqual(lc.show_date(None), ("ไม่มีข้อมูล", None))

    def test_odd_km_keeps_raw_text(self) -> None:
        g = self.by_km["475+140.00"]
        self.assertEqual(g["km_raw"], "475+140.00 (101.00)")
        self.assertTrue(any(w["code"] == "กม." for w in g["warnings"]))

    def test_owner_is_not_guessed_from_note(self) -> None:
        self.assertEqual({g["owner"] for g in self.reg["gates"]}, {"ไม่มีข้อมูล"})
        self.assertEqual(self.by_km["475+140.00"]["contract_in_note"], "สส./ผจจ./ส.82/2568")

    def test_type_is_not_used_as_brand(self) -> None:
        self.assertFalse({g["brand"] for g in self.reg["gates"]} & set(lc.TYPES))

    def test_asset_id_has_no_decimal(self) -> None:
        self.assertEqual(self.by_km["265+458.62"]["asset_id"], "506204249")
        self.assertFalse([g["km"] for g in self.reg["gates"] if g["asset_id"].endswith(".0")])

    def test_saved_file_is_current(self) -> None:
        saved = json.loads((ROOT / "data" / "registry_lamchi.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, self.reg)


if __name__ == "__main__":
    unittest.main()

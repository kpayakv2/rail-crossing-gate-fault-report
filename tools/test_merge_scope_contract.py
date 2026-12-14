#!/usr/bin/env python3
"""ตรวจสัญญา JSON ของ LINE + Gemini Parser ที่ส่งให้แอปแขวง (docs/merge-scope)

1. schema ถูกรูปแบบ และตัวอย่างทุกไฟล์ผ่าน schema
2. ค่าที่เลือกได้ใน schema ตรงกับรายการที่ parse_line_report ใช้จริง
3. ตัวอย่างทุกไฟล์ป้อนเข้า generate_proposals_from_ocr_payload แล้วได้ข้อเสนอตามที่เอกสารบอก
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
import unittest

from jsonschema import Draft202012Validator

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import parse_line_report as plr  # noqa: E402

MS = ROOT / "docs" / "merge-scope"
SCHEMA = json.loads((MS / "gemini-response-schema.json").read_text(encoding="utf-8"))
EXAMPLES = sorted((MS / "examples").glob("*.json"))


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


class TestMergeScopeContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        reg = json.loads((ROOT / "data" / "registry_khonkaen.json").read_text(encoding="utf-8"))
        cls.gates = [dict(g, id=i) for i, g in enumerate(reg["gates"], start=1)]
        cls.khaeng = cls.gates[0]["khaeng"]
        cls.id_by_km = {g["km"]: g["id"] for g in cls.gates}
        cls.open_faults = [
            {"id": 5, "gate_id": cls.id_by_km["481+724.00"], "reported_at": "2026-09-21", "repair_status": "รอดำเนินการ", "report_telegram": "อง.20", "usability": "ใช้ไม่ได้", "watchkeeper_status": "จัดแล้ว"},
            {"id": 7, "gate_id": cls.id_by_km["241+515.15"], "reported_at": "2026-12-14", "repair_status": "กำลังดำเนินการ", "report_telegram": "กภ.90"},
        ]

    def _run(self, name: str) -> dict:
        data = json.loads((MS / "examples" / name).read_text(encoding="utf-8"))
        return plr.generate_proposals_from_ocr_payload(
            data, self.gates, self.open_faults, khaeng_override=self.khaeng
        )

    def test_schema_and_examples_valid(self) -> None:
        Draft202012Validator.check_schema(SCHEMA)
        validator = Draft202012Validator(SCHEMA)
        self.assertEqual(len(EXAMPLES), 4)
        for path in EXAMPLES:
            errors = [e.message for e in validator.iter_errors(json.loads(path.read_text(encoding="utf-8")))]
            self.assertEqual(errors, [], path.name)

    def test_source_text_is_copied_from_message(self) -> None:
        for path in EXAMPLES:
            data = json.loads(path.read_text(encoding="utf-8"))
            message = _squash(path.with_suffix(".txt").read_text(encoding="utf-8"))
            for item in data["open_fault_items"] + data["resolved_items"]:
                self.assertIn(_squash(item["source_text"]), message, path.name)

    def test_enums_match_parser_vocabulary(self) -> None:
        defs = SCHEMA["$defs"]
        self.assertEqual(set(defs["cause"]["enum"]), plr.CANONICAL_CAUSES)
        parser_symptoms = {s for s in plr.CANONICAL_SYMPTOMS if not s.startswith("อื่นๆ")}
        self.assertEqual(set(defs["symptom"]["enum"]) - {"อื่นๆ"}, parser_symptoms)

    def test_01_typo_km_matches_registered_gate(self) -> None:
        (p,) = self._run("01-fault-notice.json")["proposals"]
        self.assertEqual(p["proposal_kind"], "open_fault")
        self.assertEqual(p["gate_id"], self.id_by_km["537+279.35"])
        self.assertAlmostEqual(p["km_diff_meters"], 18.0, places=2)
        self.assertEqual(p["proposed_payload"]["watchkeeper_status"], "จัดแล้ว")

    def test_02_update_on_open_fault_becomes_progress(self) -> None:
        (p,) = self._run("02-progress.json")["proposals"]
        self.assertEqual(p["proposal_kind"], "fault_progress")
        self.assertEqual(p["fault_id"], 5)
        payload = p["proposed_payload"]
        self.assertEqual(payload["repair_status"], "รออะไหล่")
        self.assertEqual(payload["usability"], "ใช้ไม่ได้")
        self.assertEqual(payload["watchkeeper_status"], "จัดไม่ได้")
        self.assertIn("จัดคนเฝ้าใหม่", payload["diff_summary"])

    def test_03_resolved_closes_open_fault(self) -> None:
        (p,) = self._run("03-resolved.json")["proposals"]
        self.assertEqual(p["proposal_kind"], "fault_progress")
        self.assertEqual(p["fault_id"], 7)
        self.assertTrue(p["proposed_payload"]["is_closed_today"])
        self.assertEqual(p["proposed_payload"]["close_telegram"], "กภ.92")

    def test_04_chatter_creates_nothing(self) -> None:
        self.assertEqual(self._run("04-other.json")["proposals"], [])


if __name__ == "__main__":
    unittest.main()

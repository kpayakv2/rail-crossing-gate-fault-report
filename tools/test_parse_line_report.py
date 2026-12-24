#!/usr/bin/env python3
"""ชุดทดสอบ TDD สำหรับการอ่านรายงานประจำวัน LINE และสร้างข้อเสนอ (`tools/parse_line_report.py`)"""

from __future__ import annotations

import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import parse_line_report as plr


class TestParseLineReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        reg = json.loads((ROOT / "data" / "registry_khonkaen.json").read_text(encoding="utf-8"))
        cls.gates = []
        for idx, g in enumerate(reg["gates"], start=1):
            row = dict(g)
            row["id"] = idx
            cls.gates.append(row)
        cls.gate_id_by_km = {g["km"]: g["id"] for g in cls.gates}
        cls.line_9_nov = (ROOT / "data" / "source" / "รายงานประจำวัน-LINE-2569-11-09.txt").read_text(encoding="utf-8")

        # เหตุขัดข้องที่เปิดค้าง ณ 9 พ.ย. 69 (ก่อนนำเข้ารายงานประจำวัน)
        cls.open_faults = [
            {"id": 1, "gate_id": cls.gate_id_by_km["486+254.50"], "km": "486+254.50", "reported_at": "2026-08-07", "repair_status": "รอดำเนินการ", "report_telegram": "—"},
            {"id": 2, "gate_id": cls.gate_id_by_km["497+029.00"], "km": "497+029.00", "reported_at": "2026-08-17", "repair_status": "รอดำเนินการ", "report_telegram": "สง.13"},
            {"id": 3, "gate_id": cls.gate_id_by_km["613+116.30"], "km": "613+116.30", "reported_at": "2026-08-21", "repair_status": "รอดำเนินการ", "report_telegram": "ยน.12"},
            {"id": 4, "gate_id": cls.gate_id_by_km["614+558.92"], "km": "614+558.92", "reported_at": "2026-08-21", "repair_status": "รอดำเนินการ", "report_telegram": "ยน.13"},
            {"id": 5, "gate_id": cls.gate_id_by_km["481+724.00"], "km": "481+724.00", "reported_at": "2026-09-21", "repair_status": "รอดำเนินการ", "report_telegram": "อง.20"},
            {"id": 6, "gate_id": cls.gate_id_by_km["504+642.00"], "km": "504+642.00", "reported_at": "2026-10-06", "repair_status": "รอดำเนินการ", "report_telegram": "สง.5"},
        ]

    def test_01_five_real_km_matching_cases(self) -> None:
        c1 = plr.match_km("241+515", self.gates)
        self.assertTrue(c1["matched"])
        self.assertEqual(c1["matched_gate"]["km"], "241+515.15")
        self.assertEqual(c1["diff_m"], 0.15)

        c2 = plr.match_km("486+254.30", self.gates)
        self.assertTrue(c2["matched"])
        self.assertEqual(c2["matched_gate"]["km"], "486+254.50")
        self.assertEqual(c2["diff_m"], 0.20)

        c3 = plr.match_km("479+029.00", self.gates)
        self.assertFalse(c3["matched"])
        self.assertEqual(c3["status"], "กม. ไม่ตรงทะเบียน")
        self.assertTrue(any(c["km"] == "497+029.00" and c.get("transposed_hint") for c in c3["candidates"]))

        c4 = plr.match_km("561+705.50", self.gates)
        self.assertTrue(c4["matched"])
        self.assertEqual(c4["matched_gate"]["km"], "561+702.50")
        self.assertEqual(c4["diff_m"], 3.00)

        c5 = plr.match_km("สทบ.468/11-22", self.gates)
        self.assertFalse(c5["matched"])
        self.assertEqual(c5["status"], "กม. ไม่ตรงทะเบียน")
        self.assertTrue({"467+651.75", "468+932.50", "469+725.25"}.issubset({c["km"] for c in c5["candidates"]}))

    def test_02_generate_proposals_from_9_nov_daily_report(self) -> None:
        res = plr.generate_proposals_from_daily_report(self.line_9_nov, self.gates, self.open_faults)
        self.assertEqual(res["report_date"], "09 พ.ย. 69")
        proposals = res["proposals"]

        open_fault_props = [p for p in proposals if p["proposal_kind"] == "open_fault"]
        progress_props = [p for p in proposals if p["proposal_kind"] == "fault_progress"]
        reg_props = [p for p in proposals if p["proposal_kind"] == "registry_change"]

        # 539+715.50 (ไม่มีเหตุค้าง) และ 241+515 -> 241+515.15 (แก้ไขแล้ววันนี้) ต้องเป็น open_fault
        open_kms = {p["proposed_payload"]["km"]: p for p in open_fault_props}
        self.assertIn("539+715.50", open_kms)
        self.assertFalse(open_kms["539+715.50"]["proposed_payload"]["is_closed_today"])
        self.assertEqual(open_kms["539+715.50"]["proposed_payload"]["report_telegram"], "หพ.01")

        self.assertIn("241+515.15", open_kms)
        self.assertTrue(open_kms["241+515.15"]["proposed_payload"]["is_closed_today"])
        self.assertEqual(open_kms["241+515.15"]["km_diff_meters"], 0.15)

        # 481+724.00 (มีเหตุค้างและสถานะเปลี่ยนเป็น กำลังดำเนินการ) และ 486+254.50 (วันที่ต่าง) ต้องเป็น fault_progress
        prog_by_fid = {p["fault_id"]: p for p in progress_props}
        self.assertIn(5, prog_by_fid)
        self.assertEqual(prog_by_fid[5]["proposed_payload"]["repair_status"], "กำลังดำเนินการ")
        self.assertIn(1, prog_by_fid)
        self.assertIn("วันที่ไม่ตรง", prog_by_fid[1]["proposed_payload"]["diff_summary"])
        # รายงานประจำวันไม่ได้บอกสภาพการใช้งานและคนเฝ้า ความคืบหน้าต้องไม่เอาค่าเดาไปทับเหตุเดิม
        for p in progress_props:
            self.assertNotIn("usability", p["proposed_payload"])
            self.assertNotIn("watchkeeper_status", p["proposed_payload"])
        # เปิดเหตุใหม่ยังได้ค่าตั้งต้นเหมือนเดิม
        self.assertEqual(open_kms["539+715.50"]["proposed_payload"]["usability"], "ใช้ได้บางส่วน")
        self.assertEqual(open_kms["539+715.50"]["proposed_payload"]["watchkeeper_status"], "ยังไม่ระบุ")

        # ข้อเสนอปรับทะเบียน: ไม่ได้ใช้งาน 2 (448+517.30, 449+130.48) + ยอด ก.1 และ ก.3 แยกทางคู่ไม่ตรง
        status_changes = [p for p in reg_props if p["registry_change_kind"] == "status_change"]
        type_mismatches = [p for p in reg_props if p["registry_change_kind"] == "type_count_mismatch"]
        self.assertEqual({p["proposed_payload"]["km"] for p in status_changes}, {"448+517.30", "449+130.48"})
        self.assertEqual({p["proposed_payload"]["gate_type"] for p in type_mismatches}, {"ก.1", "ก.3"})

    def test_03_unmatched_km_creates_proposal_with_candidates_for_human_selection(self) -> None:
        sample = (
            "แจ้งสถานะเครื่องกั้นถนนในเขตแขวง สสญ.ขอ. ทั้งหมด 180 แห่ง\n"
            "ประจำวันที่ 9 พ.ย. 69\n"
            "ในเขตโครงการทางคู่ขอนแก่น - หนองคาย 82 แห่ง\n"
            "    1) สทบ.468/11-22 คานไม่ลง โทรเลข พอ.07 ลว.9 พ.ย.69 รอดำเนินการ\n"
            "    2) กม.479+029.00 คานลงแล้วไม่ขึ้น โทรเลข สง.13 ลว.17 ส.ค.69 รอดำเนินการ\n"
        )
        res = plr.generate_proposals_from_daily_report(sample, self.gates, self.open_faults)
        open_props = [p for p in res["proposals"] if p["proposal_kind"] == "open_fault"]
        self.assertEqual(len(open_props), 2)

        for p in open_props:
            self.assertIsNone(p["gate_id"])
            self.assertEqual(p["km_match_status"], "กม. ไม่ตรงทะเบียน")
            self.assertGreaterEqual(len(p["proposed_payload"]["candidates"]), 3)

    def test_04_generate_proposals_from_ocr_payload_khonkaen_and_other_district(self) -> None:
        ocr_kk = {
            "is_daily_report": True,
            "image_category": "daily_report",
            "khaeng_name": "แขวงบำรุงรักษาอาณัติสัญญาณขอนแก่น (สสญ.ขอ.)",
            "report_date": "10 พ.ย. 69",
            "summary": {"total": 180, "normal": 172, "faulty": 8, "normal_rate_pct": 95.56},
            "by_scope": [
                {
                    "scope": "นอกทางคู่",
                    "total": 98,
                    "normal": 97,
                    "faulty": 1,
                    "by_type": [{"gate_type": "ก.1", "total": 8, "normal": 8, "faulty": 0}],
                },
                {
                    "scope": "ในทางคู่",
                    "total": 82,
                    "normal": 75,
                    "faulty": 7,
                    "by_type": [{"gate_type": "ก.1", "total": 2, "normal": 2, "faulty": 0}],
                },
            ],
            "resolved_items": [
                {
                    "scope": "นอกทางคู่",
                    "gate_type": "ก.1",
                    "km": "241+515",
                    "symptom_or_cause": "คานลงช้า",
                    "open_telegram": "กภ.11",
                    "open_date": "10 พ.ย. 69",
                    "close_telegram": "กภ.12",
                    "close_date": "10 พ.ย. 69",
                    "close_time": "14:20",
                }
            ],
            "out_of_service_items": [
                {
                    "scope": "ในทางคู่",
                    "gate_type": "ก.3",
                    "km": "448+517.30",
                    "cause": "ถูกโจรกรรม",
                    "note": "ไม่ได้ใช้งานใต้ทางยกระดับ",
                }
            ],
            "open_fault_items": [
                {
                    "order": 1,
                    "scope": "ในทางคู่",
                    "gate_type": "ข.1",
                    "km": "539+715.50",
                    "symptom": "คานลงช้า",
                    "cause": "ระบบไฟฟ้า",
                    "repair_status": "รออะไหล่",
                    "usage_status": "ใช้ได้บางส่วน",
                    "guard_status": "ไม่ต้องจัด",
                    "telegram": "หพ.01",
                    "fault_date": "7 พ.ย. 69",
                    "note": "ตัวต้านทานชำรุด",
                },
                {
                    "order": 2,
                    "scope": "ในทางคู่",
                    "gate_type": "ข.1",
                    "km": "481+724.00",
                    "symptom": "คานลงแล้วไม่ขึ้น",
                    "cause": "โจรกรรม/ทำลายทรัพย์สิน",
                    "repair_status": "กำลังดำเนินการ",
                    "usage_status": "ใช้ไม่ได้",
                    "guard_status": "ยังไม่จัด",
                    "telegram": "อง.20",
                    "fault_date": "21 ก.ย. 69",
                    "note": "สายวงจร",
                },
                {
                    "order": 3,
                    "scope": "ในทางคู่",
                    "gate_type": "ข.1",
                    "km": "479+029.00",
                    "symptom": "คานลงแล้วไม่ขึ้น",
                    "cause": "โจรกรรม/ทำลายทรัพย์สิน",
                    "repair_status": "รอดำเนินการ",
                    "usage_status": "ใช้ไม่ได้",
                    "guard_status": "ยังไม่จัด",
                    "telegram": "สง.13",
                    "fault_date": "17 ส.ค. 69",
                    "note": "หม้อแปลงไฟฟ้า",
                },
                {
                    "order": 4,
                    "scope": "นอกทางคู่",
                    "gate_type": "ข.1",
                    "km": "",
                    "symptom": "ถูกโจรกรรม",
                    "cause": "โจรกรรม/ทำลายทรัพย์สิน",
                    "repair_status": "รอดำเนินการ",
                    "usage_status": "ใช้ไม่ได้",
                    "guard_status": "ยังไม่จัด",
                    "telegram": "",
                    "fault_date": "",
                    "note": "ข.1 ขัดข้องรวม 2 แห่ง (ไม่ระบุ กม. ในภาพ)",
                },
            ],
            "notes_or_anomalies": ["ตัวอย่างหมายเหตุตรวจพบจากภาพ"],
        }

        res = plr.generate_proposals_from_ocr_payload(ocr_kk, self.gates, self.open_faults)
        self.assertEqual(res["khaeng"], "ขอนแก่น")
        self.assertTrue(res["has_registry"])
        self.assertEqual(res["report_date"], "10 พ.ย. 69")

        props = res["proposals"]
        open_props = [p for p in props if p["proposal_kind"] == "open_fault"]
        prog_props = [p for p in props if p["proposal_kind"] == "fault_progress"]
        reg_props = [p for p in props if p["proposal_kind"] == "registry_change"]

        # 539+715.50 (new), 241+515 -> 241+515.15 (resolved today), 479+029.00 (unmatched), "" (aggregate)
        self.assertEqual(len(open_props), 4)
        p_539 = next(p for p in open_props if p["proposed_payload"].get("km") == "539+715.50")
        self.assertEqual(p_539["gate_id"], self.gate_id_by_km["539+715.50"])
        self.assertEqual(p_539["proposed_payload"]["report_telegram"], "หพ.01")

        p_241 = next(p for p in open_props if p["proposed_payload"].get("km") == "241+515.15")
        self.assertTrue(p_241["proposed_payload"]["is_closed_today"])
        self.assertEqual(p_241["proposed_payload"]["close_telegram"], "กภ.12")

        p_479 = next(p for p in open_props if p["raw_km"] == "479+029.00")
        self.assertIsNone(p_479["gate_id"])
        self.assertEqual(p_479["km_match_status"], "กม. ไม่ตรงทะเบียน")
        self.assertTrue(any(c["km"] == "497+029.00" and c.get("transposed_hint") for c in p_479["proposed_payload"]["candidates"]))

        p_agg = next(p for p in open_props if p["raw_km"] == "")
        self.assertIsNone(p_agg["gate_id"])
        self.assertEqual(p_agg["km_match_status"], "กม. ไม่ตรงทะเบียน")
        self.assertIn("ไม่พบเลข กม.", p_agg["proposed_payload"]["reason"])

        # 481+724.00 -> fault_progress with new status
        self.assertEqual(len(prog_props), 1)
        self.assertEqual(prog_props[0]["fault_id"], 5)
        self.assertEqual(prog_props[0]["proposed_payload"]["repair_status"], "กำลังดำเนินการ")

        # out_of_service 448+517.30 + ก.1 type_count_mismatch (registry 0/10 vs image 8/2)
        self.assertTrue(any(p["registry_change_kind"] == "status_change" and p["proposed_payload"]["km"] == "448+517.30" for p in reg_props))
        self.assertTrue(any(p["registry_change_kind"] == "type_count_mismatch" and p["proposed_payload"]["gate_type"] == "ก.1" for p in reg_props))

        # แขวงอื่นที่ยังไม่มีทะเบียนในระบบ (เช่น ลำปาง) ห้ามจับคู่เข้าทะเบียนขอนแก่นเด็ดขาด
        ocr_lampang = {
            "is_daily_report": True,
            "image_category": "daily_report",
            "khaeng_name": "สสญ.ลป.",
            "report_date": "10 พ.ย. 69",
            "open_fault_items": [
                {
                    "order": 1,
                    "scope": "นอกทางคู่",
                    "gate_type": "ข.1",
                    "km": "539+715.50",
                    "symptom": "คานลงช้า",
                    "cause": "ระบบไฟฟ้า",
                    "repair_status": "รอดำเนินการ",
                    "telegram": "ลป.01",
                    "fault_date": "10 พ.ย. 69",
                }
            ],
        }
        res_lp = plr.generate_proposals_from_ocr_payload(ocr_lampang, self.gates, self.open_faults)
        self.assertEqual(res_lp["khaeng"], "ลำปาง")
        self.assertFalse(res_lp["has_registry"])
        self.assertEqual(res_lp["proposals"], [])

    def test_05_detect_khaeng_and_kaengkhoi_abbr(self) -> None:
        self.assertEqual(plr.normalize_khaeng_name("กค"), "แก่งคอย")
        self.assertEqual(plr.normalize_khaeng_name("สสญ.กค."), "แก่งคอย")
        self.assertEqual(plr.normalize_khaeng_name("แขวงบำรุงรักษาอาณัติสัญญาณแก่งคอย"), "แก่งคอย")

    def test_hatyai_abbreviation_is_recognized(self) -> None:
        for raw in ("หใ", "สสญ.หใ.", "แขวง สสญ.หใ.", "สสญ.หใ. (หาดใหญ่)", "สสญ.หด."):
            with self.subTest(raw=raw):
                self.assertEqual(plr.normalize_khaeng_name(raw), "หาดใหญ่")
        self.assertEqual(
            plr.detect_khaeng_in_text("รายงานเครื่องกั้นชำรุด สสญ.หใ.\nวันที่ 15 ธันวาคม 2569"),
            ("หาดใหญ่", ["หาดใหญ่"]),
        )

        k1, _ = plr.detect_khaeng_in_text("รายงานเครื่องกั้น สสญ.กค. ประจำวันที่ 10 พ.ย. 69\nไม่พบเหตุขัดข้อง")
        self.assertEqual(k1, "แก่งคอย")
        k2, _ = plr.detect_khaeng_in_text("แขวงลำปาง\nประจำวันที่ 10 พ.ย. 69\n1) กม.621+204.80 คานลงแล้วไม่ขึ้น")
        self.assertEqual(k2, "ลำปาง")
        k3, _ = plr.detect_khaeng_in_text("แจ้งเหตุขัดข้อง กม.539+715.50 คานลงช้า โทรเลข หพ.01")
        self.assertIsNone(k3)

    def test_06_skip_type_mismatch_when_double_track_unknown(self) -> None:
        sample = (
            "แจ้งสถานะเครื่องกั้นถนน แขวงลำปาง\n"
            "ประจำวันที่ 10 พ.ย. 69\n"
            "ในเขตโครงการทางคู่ 0 แห่ง\n"
            "นอกทางโครงการทางคู่ 2 แห่ง\n"
            "-ชนิด ข.1 มีจำนวน 2 แห่ง\n"
        )
        gates_unknown_dt = [
            {
                "id": 9001,
                "km": "621+204.80",
                "km_meters": 621204.8,
                "between": "แม่เมาะ – ผาเสด็จ",
                "ton": "ลำปาง",
                "type": "ข.1",
                "double_track": "ไม่มีข้อมูล",
            },
            {
                "id": 9002,
                "km": "632+500.00",
                "km_meters": 632500.0,
                "between": "ปางป๋วย – แม่เมาะ",
                "ton": "ลำปาง",
                "type": "ข.1",
                "double_track": "นอกทางคู่",
            },
        ]
        res = plr.generate_proposals_from_daily_report(sample, gates_unknown_dt, [])
        mismatches = [
            p for p in res["proposals"]
            if p["proposal_kind"] == "registry_change" and p.get("registry_change_kind") == "type_count_mismatch"
        ]
        self.assertEqual(mismatches, [])

    def test_07_retired_gate_matching_daily_and_ocr(self) -> None:
        active_lc = [
            {
                "id": 8800,
                "khaeng": "ลำชี",
                "km": "220+000.00",
                "km_meters": 220000.0,
                "between": "สุรินทร์ – บุรีรัมย์",
                "ton": "ลำชี",
                "type": "ข.1",
                "double_track": "นอกทางคู่",
            }
        ]
        retired = [
            {
                "id": 8801,
                "khaeng": "ลำชี",
                "km": "225+400.00",
                "km_meters": 225400.0,
                "between": "ปากช่อง – ซับม่วง",
                "ton": "ลำชี",
                "type": "ก.1",
                "double_track": "นอกทางคู่",
                "is_active": 0,
                "gate_status": "ยกเลิกแล้ว",
            }
        ]
        sample = (
            "รายงานแขวงลำชี ประจำวันที่ 10 พ.ย. 69\n"
            "1) กม.225+400.00 คานลงช้า โทรเลข ลช.01 ลว.10 พ.ย.69 รอดำเนินการ\n"
        )
        res_txt = plr.generate_proposals_from_daily_report(sample, active_lc, [], retired_gates=retired)
        p_txt = next(p for p in res_txt["proposals"] if p["proposal_kind"] == "open_fault")
        self.assertEqual(p_txt["km_match_status"], "ยกเลิกแล้ว")
        self.assertIsNone(p_txt["gate_id"])
        self.assertEqual(p_txt["proposed_payload"]["retired_gate"]["id"], 8801)

        ocr_ret = {
            "is_daily_report": True,
            "image_category": "daily_report",
            "khaeng_name": "ลำชี",
            "report_date": "10 พ.ย. 69",
            "open_fault_items": [
                {
                    "order": 1,
                    "scope": "นอกทางคู่",
                    "gate_type": "ก.1",
                    "km": "225+400.00",
                    "symptom": "คานลงช้า",
                    "cause": "ระบบไฟฟ้า",
                    "repair_status": "รอดำเนินการ",
                    "telegram": "ลช.01",
                    "fault_date": "10 พ.ย. 69",
                }
            ],
        }
        res_ocr = plr.generate_proposals_from_ocr_payload(
            ocr_ret, active_lc, [], khaeng_override="ลำชี", retired_gates=retired
        )
        p_ocr = next(p for p in res_ocr["proposals"] if p["proposal_kind"] == "open_fault")
        self.assertEqual(p_ocr["km_match_status"], "ยกเลิกแล้ว")
        self.assertIsNone(p_ocr["gate_id"])
        self.assertEqual(p_ocr["proposed_payload"]["retired_gate"]["id"], 8801)


if __name__ == "__main__":
    unittest.main(verbosity=2)

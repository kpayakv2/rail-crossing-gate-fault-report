#!/usr/bin/env python3
"""ตรวจไฟล์คำถามถึงแขวงให้ตรงกับทะเบียนร่าง"""

import unittest

import build_question_files as q


class QuestionFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = {k: (q.load(f), *q.build(code, q.load(f))) for code, k, f in q.KHAENG}

    def test_every_km_is_asked(self):
        """ทุก กม. ในคำถามของทะเบียน ต้องมีในชีตคำถาม หรือเป็นช่องเหลืองในชีตเติมข้อมูล (ยกเว้นข้อที่กานแก้แล้ว)"""
        for khaeng, (reg, wb, _, _) in self.data.items():
            code = next(c for c, k, _ in q.KHAENG if k == khaeng)
            asked = {r[2] for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True)}
            resolved_kms = {
                q.display_km(khaeng, row["gate"]["km"])
                for i, row in enumerate(q.QUESTIONS[khaeng](reg), 1)
                if f"{code}-{i:02d}" in q.RESOLVED_CODES and row.get("gate")
            }
            asked.update(resolved_kms)
            # รวมเฉพาะช่องวันเปิดใช้ที่เหลือง เพราะช่องอื่น (เช่น ผู้ดูแล) เหลืองทุกเครื่อง
            ws = wb["เติมข้อมูล"]
            date_cols = [c.column for c in ws[1] if c.value == "วันเปิดใช้"]
            for row in ws.iter_rows(min_row=2):
                if any(c.fill == q.YELLOW for c in row if c.column in date_cols):
                    asked.add(row[1].value)
            for item in reg["questions_for_khaeng"]:
                want = {q.display_km(khaeng, k) for k in item.get("km", [])}
                self.assertLessEqual(want, asked, (khaeng, item["topic"]))

    def test_fill_sheet_has_every_gate(self):
        for reg, wb, _, _ in self.data.values():
            kms = [r[1] for r in wb["เติมข้อมูล"].iter_rows(min_row=2, values_only=True)]
            self.assertEqual(kms, [q.display_km(reg["khaeng"], g["km"]) for g in reg["gates"]])

    def test_retired_gates_are_asked(self):
        for reg, wb, _, _ in self.data.values():
            asked = {r[2] for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True) if r[1] == "เครื่องที่ยกเลิก"}
            self.assertEqual(asked, {g["km"] for g in reg.get("retired", [])})

    def test_system_and_brand_only_for_k1(self):
        for reg, wb, _, _ in self.data.values():
            ws = wb["เติมข้อมูล"]
            for c in ws[1]:
                if c.value in ("ระบบ", "ยี่ห้อ"):
                    for r, g in enumerate(reg["gates"], 2):
                        if g["type"] != "ข.1":
                            self.assertEqual(ws.cell(r, c.column).value, "-")

    def test_yellow_count_and_answer_cells(self):
        for _, wb, n_q, n_fill in self.data.values():
            yellow = sum(c.fill == q.YELLOW for row in wb["เติมข้อมูล"].iter_rows(min_row=2) for c in row)
            self.assertEqual(yellow, n_fill)
            rows = list(wb["คำถาม"].iter_rows(min_row=2))
            self.assertEqual(len(rows), n_q)
            for row in rows:
                self.assertIsNone(row[8].value)
                self.assertEqual(row[8].fill, q.YELLOW)

    def test_gate_rows_show_type(self):
        for reg, wb, _, _ in self.data.values():
            kinds = {q.display_km(reg["khaeng"], g["km"]): g["type"] for g in reg["gates"]}
            for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True):
                if r[2] in kinds:
                    self.assertEqual(r[5], kinds[r[2]])

    def test_codes_are_unique(self):
        for _, wb, _, _ in self.data.values():
            codes = [r[0] for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True)]
            self.assertEqual(len(codes), len(set(codes)))

    def test_adjusted_counts_and_preserved_ids(self):
        want_counts = {"ลำชี": 20, "นครสวรรค์": 43, "ลำปาง": 19, "แก่งคอย": 29}
        for khaeng, (_, wb, n_q, _) in self.data.items():
            self.assertEqual(n_q, want_counts[khaeng])
            codes = [r[0] for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True)]
            self.assertFalse(set(codes) & q.RESOLVED_CODES)
        lc_codes = {r[0] for r in self.data["ลำชี"][1]["คำถาม"].iter_rows(min_row=2, values_only=True)}
        self.assertTrue({"ลช-09", "ลช-11", "ลช-23"}.issubset(lc_codes))
        ns_codes = {r[0] for r in self.data["นครสวรรค์"][1]["คำถาม"].iter_rows(min_row=2, values_only=True)}
        self.assertTrue({"นว-32", "นว-43", "นว-44"}.issubset(ns_codes))
        lp_codes = {r[0] for r in self.data["ลำปาง"][1]["คำถาม"].iter_rows(min_row=2, values_only=True)}
        self.assertTrue({"ลป-11", "ลป-20"}.issubset(lp_codes))

    def test_lampang_new_gates_text_and_moved_km(self):
        wb = self.data["ลำปาง"][1]
        by_id = {r[0]: r for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True)}
        for qid in ("ลป-05", "ลป-06", "ลป-07"):
            self.assertNotIn("ไม่มีในชีต 9.3.69", by_id[qid][6])
            self.assertIn("ป้ายหยุด", by_id[qid][6])
        self.assertEqual(by_id["ลป-05"][2], "515+451.30")
        self.assertEqual(by_id["ลป-11"][2], "515+451.30")
        fill_kms = {r[0]: r[1] for r in wb["เติมข้อมูล"].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(fill_kms[35], "515+451.30")

    def test_nakhonsawan_151_question(self):
        wb = self.data["นครสวรรค์"][1]
        by_id = {r[0]: r for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True)}
        self.assertIn("151.pdf", by_id["นว-44"][6])
        self.assertIn("ยกเลิก 10 แห่ง", by_id["นว-44"][6])


if __name__ == "__main__":
    unittest.main()

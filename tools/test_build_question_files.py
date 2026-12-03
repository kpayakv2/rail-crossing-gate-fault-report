#!/usr/bin/env python3
"""ตรวจไฟล์คำถามถึงแขวงให้ตรงกับทะเบียนร่าง"""

import unittest

import build_question_files as q


class QuestionFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = {k: (q.load(f), *q.build(code, q.load(f))) for code, k, f in q.KHAENG}

    def test_every_km_is_asked(self):
        """ทุก กม. ในคำถามของทะเบียน ต้องมีในชีตคำถาม หรือเป็นช่องเหลืองในชีตเติมข้อมูล"""
        for khaeng, (reg, wb, _, _) in self.data.items():
            asked = {r[2] for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True)}
            # รวมเฉพาะช่องวันเปิดใช้ที่เหลือง เพราะช่องอื่น (เช่น ผู้ดูแล) เหลืองทุกเครื่อง
            ws = wb["เติมข้อมูล"]
            date_cols = [c.column for c in ws[1] if c.value == "วันเปิดใช้"]
            for row in ws.iter_rows(min_row=2):
                if any(c.fill == q.YELLOW for c in row if c.column in date_cols):
                    asked.add(row[1].value)
            for item in reg["questions_for_khaeng"]:
                self.assertLessEqual(set(item.get("km", [])), asked, (khaeng, item["topic"]))

    def test_fill_sheet_has_every_gate(self):
        for reg, wb, _, _ in self.data.values():
            kms = [r[1] for r in wb["เติมข้อมูล"].iter_rows(min_row=2, values_only=True)]
            self.assertEqual(kms, [g["km"] for g in reg["gates"]])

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
            kinds = {g["km"]: g["type"] for g in reg["gates"]}
            for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True):
                if r[2] in kinds:
                    self.assertEqual(r[5], kinds[r[2]])

    def test_codes_are_unique(self):
        for _, wb, _, _ in self.data.values():
            codes = [r[0] for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True)]
            self.assertEqual(len(codes), len(set(codes)))


if __name__ == "__main__":
    unittest.main()

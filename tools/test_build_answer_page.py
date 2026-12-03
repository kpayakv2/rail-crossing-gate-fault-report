#!/usr/bin/env python3
"""ชุดทดสอบข้อมูลของหน้าตอบคำถามรวมทุกแขวง"""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import build_answer_page as p
import build_question_files as q


class TestAnswerPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = p.build()

    def test_same_counts_as_excel(self) -> None:
        for (code, _, name), d in zip(q.KHAENG, self.data):
            _, n_q, n_fill = q.build(code, q.load(name))
            self.assertEqual(len(d["questions"]), n_q)
            self.assertEqual(sum(len(g["blanks"]) for g in d["gates"]), n_fill)

    def test_same_order_as_excel(self) -> None:
        for (code, _, name), d in zip(q.KHAENG, self.data):
            wb, _, _ = q.build(code, q.load(name))
            rows = [(r[0], r[7]) for r in wb["คำถาม"].iter_rows(min_row=2, values_only=True)]
            self.assertEqual(rows, [(x["id"], x["ask"]) for x in d["questions"]])

    def test_ids_are_unique(self) -> None:
        for d in self.data:
            self.assertEqual(len({x["id"] for x in d["questions"]}), len(d["questions"]))
            self.assertEqual(len({g["seq"] for g in d["gates"]}), len(d["gates"]))
            self.assertTrue(all(isinstance(g["seq"], int) for g in d["gates"]))

    def test_saved_file_is_current(self) -> None:
        self.assertEqual(p.OUT.read_bytes().decode("utf-8"), p.dump(self.data))


if __name__ == "__main__":
    unittest.main()

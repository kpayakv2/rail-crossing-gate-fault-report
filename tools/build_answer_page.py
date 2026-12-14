#!/usr/bin/env python3
"""สร้าง answer-page/questions.json ให้หน้าตอบคำถามรวมทุกแขวง

ใช้คำถามชุดเดียวกับไฟล์ Excel (build_question_files.py) เลขข้อจึงตรงกัน ห้ามพิมพ์ตัวเลขเอง
ไฟล์เป็นรายการ หนึ่งแขวงต่อหนึ่งบรรทัด
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_question_files as q

OUT = q.ROOT / "answer-page" / "questions.json"
IDS = {"ลช": "lc", "นว": "ns", "ลป": "lp", "กค": "kk"}


def khaeng_data(code: str, reg: dict) -> dict:
    questions = []
    for qid, row in q.active_questions(code, reg):
        g = row["gate"]
        item = {"id": qid, "topic": row["topic"], "now": row["now"], "ask": row["ask"],
                "choices": row["choices"] or []}
        if g:
            item |= {"km": g["km"], "between": g["between"], "ton": g["ton"],
                     "type": g["type"] if g["type"] in q.TYPES else "-"}
        questions.append(item)
    cols = q.fill_columns(reg)
    gates = []
    for g in reg["gates"]:
        blanks = {}
        for _, field, only_k1, _ in cols:
            value, state = q.fill_state(reg, g, field, only_k1)
            if state == "ต้องเติม":
                blanks[field] = value  # ค่าที่มีแต่ยังไม่ครบ หรือว่าง
        if blanks:
            gates.append({"seq": g["seq"], "km": q.display_km(reg["khaeng"], g["km"]),
                          "between": g["between"], "ton": g["ton"], "type": g["type"], "blanks": blanks})
    return {"id": IDS[code], "code": code, "name": reg["khaeng"], "total": reg["total"],
            "source": reg["_source"].split("/")[-1], "questions": questions,
            "fields": [{"key": f, "label": label, "choices": ch or []} for label, f, _, ch in cols], "gates": gates}


def build() -> list[dict]:
    return [khaeng_data(code, q.load(name)) for code, _, name in q.KHAENG]


def dump(data: list[dict]) -> str:
    lines = [json.dumps(d, ensure_ascii=False, separators=(",", ":")) for d in data]
    return "[\n" + ",\n".join(lines) + "\n]\n"


def main() -> None:
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(dump(data).encode("utf-8"))
    for d in data:
        print(f"[OK] {d['name']}: คำถาม {len(d['questions'])} ข้อ, ช่องให้เติม {sum(len(g['blanks']) for g in d['gates'])} ช่อง")


if __name__ == "__main__":
    main()

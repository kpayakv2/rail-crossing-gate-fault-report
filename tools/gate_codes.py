#!/usr/bin/env python3
"""รหัสถาวรของเครื่องกั้น (เช่น ขอ-001) ผู้ออกรหัสมีที่เดียวคือไฟล์ data/gate_codes.json

- รหัสไม่มี กม. ออกแล้วไม่เปลี่ยน ไม่ใช้เลขซ้ำ แม้เครื่องนั้นหายไปจากไฟล์ต้นทาง
- สร้างทะเบียนใหม่แล้วให้รัน `python tools/gate_codes.py` เครื่องเดิมได้รหัสเดิม เครื่องใหม่ได้เลขถัดไป
- ฐานข้อมูลเก่าได้รหัสจากไฟล์นี้ (backfill) เครื่องที่จับคู่ไม่ได้จะปล่อยว่างให้คนตรวจ ไม่ตั้งรหัสเอง
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
import sys
from typing import Any, Callable, Iterable

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parent.parent
LEDGER = ROOT / "data" / "gate_codes.json"
NO_DATA = "ไม่มีข้อมูล"

# ตัวย่อแขวงตามช่อง "ในพื้นที่ สสญ." ของบัญชีทางผ่านและชื่อไฟล์ต้นทาง แขวงที่ไม่มีในนี้ให้ถามกาน
KHAENG_ABBR: dict[str, str] = {
    "ขอนแก่น": "ขอ", "ลำชี": "ลช", "นครสวรรค์": "นว", "ลำปาง": "ลป", "แก่งคอย": "กค",
    "ฉะเชิงเทรา": "ฉท", "ศรีราชา": "ศช", "หัวหิน": "หห", "ทุ่งสง": "ทส", "หาดใหญ่": "หใ", "อยุธยา": "อย",
}
REGISTRY_FILES = (
    "registry_khonkaen.json", "registry_lamchi.json", "registry_nakhonsawan.json", "registry_lampang.json",
    "registry_kaengkhoi.json", "registry_chachoengsao.json", "registry_sriracha.json", "registry_huahin.json",
    "registry_thungsong.json", "registry_hatyai.json", "registry_ayutthaya_proto.json",
)
SOURCE_FIELDS = ("line", "road", "source_file", "source_sheet", "source_row")

Entry = dict[str, Any]


def _opt(val: Any) -> Any:
    return None if val in (None, "", NO_DATA) else val


def load(path: pathlib.Path = LEDGER) -> list[Entry]:
    return json.loads(path.read_text(encoding="utf-8"))["codes"] if path.is_file() else []


def save(entries: list[Entry], path: pathlib.Path = LEDGER) -> None:
    """หนึ่งเครื่องต่อหนึ่งบรรทัด ให้คนตรวจส่วนต่างได้ง่าย"""
    note = "รหัสถาวรของเครื่องกั้น สร้างด้วย tools/gate_codes.py ห้ามลบหรือเปลี่ยนรหัสที่ออกแล้ว"
    lines = ",\n".join("  " + json.dumps(e, ensure_ascii=False) for e in entries)
    path.write_text(f'{{\n "_note": {json.dumps(note, ensure_ascii=False)},\n "codes": [\n{lines}\n ]\n}}\n',
                    encoding="utf-8", newline="\n")


def load_registries() -> list[dict[str, Any]]:
    return [json.loads((ROOT / "data" / f).read_text(encoding="utf-8")) for f in REGISTRY_FILES]


def _registry_gates(reg: dict[str, Any]) -> list[Entry]:
    rows = [(g, False) for g in reg["gates"]] + [(g, True) for g in reg.get("retired", [])]
    return [{
        "khaeng": reg["khaeng"],
        "km": g["km"],
        "between": g["between"],
        "retired": retired,
        "line": _opt(g.get("line")),
        "road": _opt(g.get("road")),
        "source_file": reg.get("_source"),
        "source_sheet": g.get("source_sheet") or reg.get("_sheet") or _opt(g.get("line")),
        "source_row": g.get("source_row"),
    } for g, retired in rows]


def _kms(x: Entry) -> set[str]:
    return {x["km"], *x.get("old_kms", [])}


def _source_key(x: Entry) -> set[Any]:
    if not x.get("source_row"):
        return set()
    return {(x["khaeng"], x["source_file"], x["source_sheet"], x["source_row"], x["between"])}


# จับคู่จากหลักฐานแน่นที่สุดก่อน แต่ละขั้นรับเฉพาะคู่ที่มีตัวเลือกเดียวทั้งสองฝั่ง
_PASSES: tuple[Callable[[Entry], set[Any]], ...] = (
    lambda x: {(x["khaeng"], x["km"], x["between"])},
    lambda x: {(x["khaeng"], km, x["between"]) for km in _kms(x)},
    lambda x: {(x["khaeng"], km) for km in _kms(x)},
    _source_key,
)


def _any_khaeng(x: Entry) -> set[Any]:
    return {(km, x["between"]) for km in _kms(x)}


def match(gates: list[Entry], entries: list[Entry], *, across_khaeng: bool = False) -> list[Entry | None]:
    """คืนรายการรหัสตามลำดับ gates ตัวที่จับคู่ไม่ได้หรือกำกวมเป็น None"""
    found: list[Entry | None] = [None] * len(gates)
    free = {e["code"]: e for e in entries}
    for keys in (*_PASSES, _any_khaeng) if across_khaeng else _PASSES:
        by_key: dict[Any, set[str]] = {}
        for code, e in free.items():
            for k in keys(e):
                by_key.setdefault(k, set()).add(code)
        wants = {i: set().union(*(by_key.get(k, set()) for k in keys(g)))
                 for i, g in enumerate(gates) if found[i] is None}
        claims: dict[str, int] = {}
        for codes in wants.values():
            for c in codes:
                claims[c] = claims.get(c, 0) + 1
        for i, codes in wants.items():
            if len(codes) == 1 and claims[next(iter(codes))] == 1:
                found[i] = free.pop(next(iter(codes)))
    return found


def entries_for(reg: dict[str, Any], entries: list[Entry] | None = None) -> list[Entry | None]:
    """รหัสของทุกเครื่องในทะเบียน เรียงตาม gates แล้วต่อด้วย retired"""
    pool = load() if entries is None else entries
    return match(_registry_gates(reg), [e for e in pool if e["khaeng"] == reg["khaeng"]])


def require_entries(reg: dict[str, Any]) -> list[Entry]:
    found = entries_for(reg)
    missing = [g["km"] for g, e in zip(_registry_gates(reg), found) if e is None]
    if missing:
        raise ValueError(f"แขวง{reg['khaeng']}มีเครื่องที่ยังไม่มีรหัส ให้รัน python tools/gate_codes.py ก่อน: {', '.join(missing)}")
    return [e for e in found if e]


def issue(registries: Iterable[dict[str, Any]], entries: list[Entry]) -> tuple[list[Entry], dict[str, list[Entry]]]:
    """ออกรหัสให้เครื่องที่ยังไม่มี และปรับ กม./ที่มาของเครื่องเดิมให้ตรงทะเบียนล่าสุด"""
    out = [dict(e) for e in entries]
    report: dict[str, list[Entry]] = {"new": [], "missing": []}
    for reg in registries:
        khaeng = reg["khaeng"]
        abbr = KHAENG_ABBR.get(khaeng)
        if not abbr:
            raise ValueError(f"แขวง{khaeng}ยังไม่มีตัวย่อสำหรับออกรหัส ให้ถามกาน")
        mine = [e for e in out if e["khaeng"] == khaeng]
        gates = _registry_gates(reg)
        matched = match(gates, mine)
        last = max((int(e["code"].split("-")[1]) for e in mine), default=0)
        for g, e in zip(gates, matched):
            if e is None:
                last += 1
                new = {"code": f"{abbr}-{last:03d}", **g}
                out.append(new)
                report["new"].append(new)
                continue
            old_kms = [k for k in dict.fromkeys([*e.get("old_kms", []), e["km"]]) if k != g["km"]]
            e.update(g)
            if old_kms:
                e["old_kms"] = old_kms
        seen = {e["code"] for e in matched if e}
        report["missing"] += [e for e in mine if e["code"] not in seen]
    order = {k: i for i, k in enumerate(KHAENG_ABBR)}
    out.sort(key=lambda e: (order[e["khaeng"]], e["code"]))
    return out, report


def stamp(conn: sqlite3.Connection, gate_id: int, entry: Entry) -> None:
    """เขียนรหัสและที่มาลงแถวเครื่องกั้น ไม่แตะค่าอื่นที่คนอาจแก้แล้ว"""
    conn.execute(
        "UPDATE gate SET gate_code = ?, line = COALESCE(line, ?), road = COALESCE(road, ?),"
        " source_file = ?, source_sheet = ?, source_row = ? WHERE id = ?",
        (entry["code"], *(entry[f] for f in SOURCE_FIELDS), gate_id),
    )


def uncoded(conn: sqlite3.Connection, khaeng: str | None = None) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, khaeng, km, between_stations FROM gate WHERE gate_code IS NULL AND (? IS NULL OR khaeng = ?) ORDER BY id",
        (khaeng, khaeng),
    ).fetchall()
    return [dict(zip(("id", "khaeng", "km", "between"), r)) for r in rows]


def backfill(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """เติมรหัสให้เครื่องในฐานที่ยังไม่มี คืนรายการเครื่องที่จับคู่ไม่ได้"""
    blanks = uncoded(conn)
    if not blanks:
        return []
    for g in blanks:
        g["old_kms"] = [r[0] for r in conn.execute(
            "SELECT old_value FROM registry_history WHERE gate_id = ? AND field_name = 'km' AND old_value IS NOT NULL", (g["id"],))]
    used = {r[0] for r in conn.execute("SELECT gate_code FROM gate WHERE gate_code IS NOT NULL")}
    found = match(blanks, [e for e in load() if e["code"] not in used], across_khaeng=True)
    for g, e in zip(blanks, found):
        if e:
            stamp(conn, g["id"], e)
    return [g for g, e in zip(blanks, found) if e is None]


def require_all_coded(conn: sqlite3.Connection, khaengs: Iterable[str]) -> None:
    """หยุดนำเข้าเมื่อมีเครื่องที่ยังไม่รู้ว่าเป็นเครื่องไหน เพราะนำเข้าต่ออาจเกิดเครื่องซ้ำ"""
    left = [g for k in khaengs for g in uncoded(conn, k)]
    if left:
        names = ", ".join(f"id={g['id']} {g['khaeng']} กม.{g['km']}" for g in left)
        raise ValueError(f"จับคู่รหัสเครื่องกั้นไม่ได้ ให้คนตรวจแล้วตั้งด้วย tools/gate_codes.py --db --gate-id --code: {names}")


def set_code(conn: sqlite3.Connection, gate_id: int, code: str) -> None:
    """คนตั้งรหัสให้เครื่องที่จับคู่อัตโนมัติไม่ได้ เครื่องที่มีรหัสแล้วเปลี่ยนไม่ได้"""
    row = conn.execute("SELECT gate_code FROM gate WHERE id = ?", (gate_id,)).fetchone()
    if not row:
        raise ValueError(f"ไม่พบเครื่องกั้น id={gate_id}")
    if row[0]:
        raise ValueError(f"เครื่องกั้น id={gate_id} มีรหัส {row[0]} แล้ว รหัสถาวรเปลี่ยนไม่ได้")
    entry = next((e for e in load() if e["code"] == code), None)
    if not entry:
        raise ValueError(f"ไม่มีรหัส {code} ใน {LEDGER.name}")
    stamp(conn, gate_id, entry)


def main() -> None:
    parser = argparse.ArgumentParser(description="ออกรหัสถาวรให้เครื่องกั้นในทะเบียน หรือตั้งรหัสให้เครื่องในฐานเก่าที่จับคู่ไม่ได้")
    parser.add_argument("--accept-new", action="store_true", help="ยืนยันว่าเครื่องที่ขึ้นว่าใหม่เป็นคนละเครื่องกับเครื่องที่หายไป")
    parser.add_argument("--db", type=pathlib.Path, help="ฐาน SQLite ที่จะตั้งรหัส")
    parser.add_argument("--gate-id", type=int)
    parser.add_argument("--code")
    args = parser.parse_args()

    if args.db:
        if not args.db.is_file():
            raise SystemExit(f"ไม่พบฐานข้อมูล: {args.db}")
        conn = sqlite3.connect(args.db)
        try:
            if args.gate_id and args.code:
                with conn:
                    set_code(conn, args.gate_id, args.code)
                print(f"[OK] id={args.gate_id} ได้รหัส {args.code}")
            for g in uncoded(conn):
                print(f"[ไม่มีรหัส] id={g['id']} {g['khaeng']} กม.{g['km']} {g['between']}")
        finally:
            conn.close()
        return

    old = load()
    entries, report = issue(load_registries(), old)
    for label, key in (("รหัสใหม่", "new"), ("ไม่พบในทะเบียน (เก็บรหัสไว้)", "missing")):
        for e in report[key] if old else []:
            print(f"[{label}] {e['code']} กม.{e['km']} {e['between']}")
    both = {e["khaeng"] for e in report["new"]} & {e["khaeng"] for e in report["missing"]}
    if both and not args.accept_new:
        raise SystemExit(
            f"ยังไม่บันทึก: แขวง{', '.join(sorted(both))}มีทั้งเครื่องใหม่และเครื่องที่หาย อาจเป็นเครื่องเดียวกันที่แก้ กม."
            f" ถ้าใช่ให้เติม กม. ใหม่ใน old_kms ของรหัสเดิมใน {LEDGER.name} ถ้าคนละเครื่องให้รันซ้ำด้วย --accept-new")
    save(entries)
    print(f"[OK] {LEDGER.name}: {len(entries)} รหัส (ใหม่ {len(report['new'])})")


if __name__ == "__main__":
    main()

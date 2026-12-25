#!/usr/bin/env python3
"""จับคู่เครื่องกั้นจากข้อความตามลำดับ และจำชื่อที่คนเรียก (issue #56) ข้อความทั้งหมดแต่งขึ้น

ทะเบียนในส่วนแรกเป็นทะเบียนสมมติของแขวงสมมติ ส่วนที่สองใช้ทะเบียนขอนแก่นในรีโปกับฐานชั่วคราว
"""

from __future__ import annotations

import json
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import gate_match as gm  # noqa: E402
import init_db  # noqa: E402
import line_pattern as lp  # noqa: E402
import parse_line_report as plr  # noqa: E402
import server as srv  # noqa: E402

KK = "ขอนแก่น"
NOW = "2026-12-14T06:30:00+07:00"


def gate(gid: int, km: str, posts: str | None = None, **extra) -> dict:
    a, b = km.split("+")
    return {
        "id": gid, "km": km, "km_meters": int(a) * 1000 + float(b), "posts": posts, "khaeng": "สมมติ",
        "between_stations": "สถานีเอก-สถานีโท", "gate_type": "ข.1", "ton": "สมมติ", "road": None, **extra,
    }


# เสาของเครื่อง 2 ตั้งใจให้ต่างจากค่าที่คำนวณจาก กม. (100+500 ควรเป็นเสา 10 ถ้าคิดเสาละ 50 ม.)
GATES = [
    gate(1, "100+100.00", "กม.100/2-3"),
    gate(2, "100+500.00", "กม.100/7-8"),
    gate(3, "101+000.00", "100/16-101/1"),
    gate(4, "102+300.00", "กม.102/4-5"),
    gate(5, "102+330.00", "กม.102/4-5", road="ถนนทดสอบ"),
    gate(6, "103+200.00", None),
    gate(7, "538+279.00", None),
    gate(8, "537+279.35", None),
]
RETIRED = [gate(90, "110+400.00", "กม.110/7-8", is_active=0)]


def alias(term: str, gate_id: int) -> dict:
    return {"id": 1, "term": term, "gate_id": gate_id, "confirmed_by": "ผู้ทดสอบ", "confirmed_at": NOW}


def match(raw: str = "", **kw) -> dict:
    kw.setdefault("retired_gates", RETIRED)
    return gm.match_gate(raw, GATES, **kw)


class TestMatchOrder(unittest.TestCase):
    def assertGate(self, res: dict, gid: int, method: str) -> None:
        self.assertTrue(res["matched"], res["reason"])
        self.assertEqual((res["matched_gate"]["id"], res["method"]), (gid, method))
        self.assertIsNone(res["reason_code"])

    def assertReview(self, res: dict, code: str, candidates: set[int] | None = None) -> None:
        self.assertFalse(res["matched"])
        self.assertIsNone(res["matched_gate"])
        self.assertEqual(res["reason_code"], code)
        self.assertTrue(res["reason"])
        if candidates is not None:
            self.assertEqual({c["gate_id"] for c in res["candidates"]}, candidates)

    def test_1_exact_km_wins_even_with_a_close_neighbour(self) -> None:
        self.assertGate(match("102+300"), 4, "km_exact")
        self.assertGate(match("กม.๑๐๒+๓๐๐.๐๐"), 4, "km_exact")

    def test_1_exact_km_beats_remembered_word(self) -> None:
        self.assertGate(match("102+300", aliases=[alias("102+300", 6)]), 4, "km_exact")

    def test_1_two_gates_on_same_km_go_to_person(self) -> None:
        twins = GATES + [gate(9, "103+200.00")]
        res = gm.match_gate("103+200", twins)
        self.assertReview(res, "multiple_gates")
        self.assertEqual({c["gate_id"] for c in res["candidates"][:2]}, {6, 9})

    def test_2_remembered_km_and_name(self) -> None:
        self.assertGate(match("537+297.35", aliases=[alias("537+297.35", 8)]), 8, "confirmed_alias")
        text = "เครื่องกั้นบ้านสมมติคานไม่ลง"
        self.assertGate(match(text=text, aliases=[alias("บ้าน สมมติ", 6)]), 6, "confirmed_alias")

    def test_2_remembered_word_beats_post_and_near(self) -> None:
        self.assertGate(match("100+110", aliases=[alias("100+110", 2)]), 2, "confirmed_alias")

    def test_2_name_must_stand_alone_and_longest_name_wins(self) -> None:
        names = [alias("บ้านสมมติ", 6), alias("บ้านสมมติเหนือ", 1)]
        self.assertGate(match(text="บ้านสมมติเหนือ คานไม่ลง", aliases=names), 1, "confirmed_alias")
        self.assertReview(match(text="บ้านสมมติใต้ คานไม่ลง", aliases=names), "no_location")

    def test_2_two_names_for_two_gates_go_to_person(self) -> None:
        names = [alias("บ้านสมมติ", 6), alias("วัดทดลอง", 1)]
        self.assertReview(match(text="บ้านสมมติ กับ วัดทดลอง คานไม่ลง", aliases=names), "multiple_gates", {1, 6})

    def test_3_post_uses_registry_value_not_computed_from_km(self) -> None:
        self.assertGate(match("กม.100/7-8"), 2, "post")
        # 100/10 คือเสาที่คำนวณได้จาก กม.100+500 แต่ทะเบียนบอก 7-8 จึงต้องไม่จับคู่
        res = match("กม.100/10")
        self.assertReview(res, "post_not_found")
        self.assertTrue(all(c["diff_m"] is None for c in res["candidates"]))
        self.assertNotIn("estimated_km", res)

    def test_3_single_post_and_span_over_km_mark(self) -> None:
        self.assertGate(match("สทบ.100/7"), 2, "post")
        self.assertGate(match("100/16-101/1"), 3, "post")

    def test_3_post_of_two_gates_goes_to_person(self) -> None:
        self.assertReview(match("102/4-5"), "multiple_gates", {4, 5})

    def test_3_wide_post_range_is_not_a_match(self) -> None:
        self.assertReview(match("100/2-8"), "post_not_found")

    def test_4_near_one_gate_within_50_m(self) -> None:
        res = match("100+110")
        self.assertGate(res, 1, "near")
        self.assertEqual(res["diff_m"], 10.0)
        self.assertGate(match("100+150"), 1, "near")
        self.assertReview(match("100+150.01"), "too_far")

    def test_4_near_two_gates_goes_to_person(self) -> None:
        self.assertReview(match("102+310"), "multiple_gates")

    def test_5_no_location_lists_possible_gates_from_road_name_only_as_hint(self) -> None:
        res = match(text="ถนนทดสอบ คานไม่ลง")
        self.assertReview(res, "no_location", {5})

    def test_hints_only_reorder_candidates(self) -> None:
        self.assertEqual(match("102+312")["candidates"][0]["gate_id"], 4)
        res = match("102+312", text="กม.102+312 ถนนทดสอบ คานไม่ลง")
        self.assertReview(res, "multiple_gates")
        self.assertEqual(res["candidates"][0]["gate_id"], 5)

    def test_extra_digits_are_never_cut(self) -> None:
        for raw in ("537+2793", "537+1279", "537+279.355", "12537+279.35", "537+0279.35"):
            with self.subTest(raw):
                self.assertReview(match(raw), "bad_km_format")

    def test_extra_digits_remembered_by_person(self) -> None:
        self.assertGate(match("537+2793.5", aliases=[alias("537+2793.5", 8)]), 8, "confirmed_alias")

    def test_km_and_post_pointing_to_different_gates(self) -> None:
        self.assertReview(match("100+100", text="กม.100+100 เสา 100/7-8 คานไม่ลง"), "conflict", {1, 2})
        self.assertReview(match("100+110", text="กม.100+110 สทบ.100/7-8"), "conflict", {1, 2})
        # เสาไม่ตรงกับเครื่องไหน แต่ขัดกับเสาที่ทะเบียนบันทึกไว้
        self.assertReview(match("100+100", text="กม.100+100 เสา 100/12-13"), "conflict", {1})
        # กม. ที่พิมพ์ไกลจากเครื่องที่เสาชี้
        self.assertReview(match("108+000", text="กม.108+000 เสา 100/7-8"), "conflict", {2})

    def test_km_and_post_agree_or_registry_has_no_post(self) -> None:
        self.assertGate(match("100+100", text="กม.100+100 เสา 100/2-3 คานไม่ลง"), 1, "km_exact")
        self.assertGate(match("103+200", text="กม.103+200 เสา 103/4-5 คานไม่ลง"), 6, "km_exact")

    def test_km_and_remembered_name_disagree(self) -> None:
        res = match("100+100", text="กม.100+100 บ้านสมมติ คานไม่ลง", aliases=[alias("บ้านสมมติ", 6)])
        self.assertReview(res, "conflict", {1, 6})

    def test_retired_gate_is_found_but_needs_person(self) -> None:
        for raw in ("110+400", "110+410", "110/7-8"):
            with self.subTest(raw):
                res = match(raw)
                self.assertFalse(res["matched"])
                self.assertEqual((res["status"], res["reason_code"]), ("ยกเลิกแล้ว", "retired_gate"))
                self.assertEqual(res["retired_gate"]["id"], 90)
                self.assertTrue(res["method"])

    def test_exact_retired_gate_is_not_replaced_by_close_active_gate(self) -> None:
        res = gm.match_gate("110+400", GATES + [gate(10, "110+420.00")], retired_gates=RETIRED)
        self.assertEqual(res["reason_code"], "retired_gate")

    def test_dates_and_telegram_numbers_are_not_posts(self) -> None:
        self.assertEqual(gm.posts_in_text("โทรเลข ทด.100/7 ลว.10/12/69"), set())


class TestPostsParsing(unittest.TestCase):
    def test_registry_formats(self) -> None:
        for raw, want in {
            "กม.100/7-8": {(100, 7), (100, 8)},
            "172/16-173/1": {(172, 16), (173, 1)},
            "149/16 - 1": {(149, 16), (150, 1)},
            "801 / 16 - 17.": {(801, 16), (801, 17)},
            "100/7": {(100, 7)},
        }.items():
            with self.subTest(raw):
                self.assertEqual(gm.parse_posts(raw), want)

    def test_unclear_values_are_not_guessed(self) -> None:
        for raw in (None, "", "ไม่มีเสาโทรเลข", "391+15-16", "220/14/14-15", "760-760/1"):
            with self.subTest(raw):
                self.assertEqual(gm.parse_posts(raw), frozenset())


_TEMPLATE = tempfile.TemporaryDirectory()


def setUpModule() -> None:
    """สร้างฐานครั้งเดียว แต่ละข้อใช้สำเนา"""
    t = pathlib.Path(_TEMPLATE.name)
    srv.AppContext(root=ROOT, db_path=t / "m.db", images_dir=t / "i", sql_path=None, channel_secret="s", internal_secret="i")


def tearDownModule() -> None:
    _TEMPLATE.cleanup()


class DbCase(unittest.TestCase):
    """ทะเบียนขอนแก่นในรีโป ใส่ค่าเสาสมมติให้สองเครื่อง"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = pathlib.Path(tmp.name)
        shutil.copy(pathlib.Path(_TEMPLATE.name) / "m.db", t / "m.db")
        self.ctx = srv.AppContext(
            root=ROOT, db_path=t / "m.db", images_dir=t / "i", sql_path=None, channel_secret="s",
            internal_secret="i", line_sender=lambda *a: "captured",
        )
        self.conn = self.ctx.connect()
        self.addCleanup(self.conn.close)
        self.ids = {r["km"]: r["id"] for r in self.conn.execute("SELECT id, km FROM gate WHERE khaeng = ?", (KK,))}
        self.a, self.b = self.ids["539+715.50"], self.ids["504+642.00"]
        self.conn.execute("DELETE FROM proposal")
        self.conn.execute("UPDATE gate SET posts = '539/14-15' WHERE id = ?", (self.a,))
        self.conn.commit()

    def message(self, text: str, khaeng: str = KK) -> int:
        cur = self.conn.execute(
            "INSERT INTO line_message (message_kind, raw_text, received_at, khaeng_name, khaeng_status) VALUES ('incident', ?, ?, ?, 'resolved')",
            (text, NOW, khaeng),
        )
        return int(cur.lastrowid)

    def incident(self, text: str) -> dict:
        res = srv.ingest_incident_text_into_db(self.conn, self.message(text), text, khaeng_name=KK, received_at=NOW)
        [p] = res["created_proposals"]
        return {**p, "payload": json.loads(p["proposed_payload_json"])}

    def review(self, pid: int, action: str = "confirm", actor: str = "ผู้ทดสอบ", **edits) -> dict:
        return srv._apply_proposal_review(
            self.conn, pid, action=action, actor=actor, account_username="khonkaen", session_khaeng=KK, edits=edits
        )

    def aliases(self) -> list[tuple[str, int]]:
        return [(r["term"], r["gate_id"]) for r in srv.active_gate_aliases(self.conn, KK)]


TEL = "คานไม่ลง โทรเลข ทด.01 ลว.4 ธ.ค.69"


class TestAutoApply(DbCase):
    """กฎลงฐานอัตโนมัติ: เฉพาะ กม. ตรงทะเบียน หรือห่างไม่เกิน 50 ม. เครื่องเดียว"""

    def test_exact_and_near_still_apply(self) -> None:
        for text in (f"กม.539+715.50 {TEL}", f"กม.504+640 {TEL}"):
            with self.subTest(text):
                self.assertEqual(self.incident(text)["status"], "auto_applied")

    def test_exact_km_with_close_neighbour_applies(self) -> None:
        self.conn.execute(
            "INSERT INTO gate (seq, km, km_meters, center, khaeng, ton, between_stations, gate_type, system_type, brand, installer, double_track, open_date, caretaker, warranty, gate_status, is_active, updated_at) "
            "SELECT 9999, '539+740.00', 539740, center, khaeng, ton, between_stations, gate_type, system_type, brand, installer, double_track, open_date, caretaker, warranty, 'ปกติ', 1, updated_at FROM gate WHERE id = ?",
            (self.a,),
        )
        p = self.incident(f"กม.539+715.50 {TEL}")
        self.assertEqual((p["status"], p["gate_id"]), ("auto_applied", self.a))
        self.assertEqual(self.incident(f"กม.539+725 {TEL}")["status"], "pending")

    def test_post_match_waits_for_person(self) -> None:
        p = self.incident(f"กม.539/14-15 {TEL}")
        self.assertEqual((p["status"], p["gate_id"], p["payload"]["match"]["method"]), ("pending", self.a, "post"))

    def test_remembered_word_waits_for_person_even_when_near(self) -> None:
        srv.remember_gate_alias(self.conn, KK, "539+720", self.a, actor="ผู้ทดสอบ", account_username="khonkaen")
        p = self.incident(f"กม.539+720 {TEL}")
        self.assertEqual((p["status"], p["gate_id"], p["payload"]["match"]["method"]), ("pending", self.a, "confirmed_alias"))

    def test_conflict_extra_digits_and_retired_wait(self) -> None:
        self.assertEqual(self.incident(f"กม.539+715.50 เสา 539/2-3 {TEL}")["status"], "pending")
        p = self.incident(f"กม.539+7155 {TEL}")
        self.assertEqual((p["status"], p["gate_id"], p["raw_km"]), ("pending", None, "539+7155"))
        self.assertEqual(p["payload"]["match"]["reason_code"], "bad_km_format")
        self.conn.execute("DELETE FROM proposal")
        self.conn.execute("UPDATE gate SET is_active = 0, gate_status = 'ยกเลิกแล้ว' WHERE id = ?", (self.a,))
        p = self.incident(f"กม.539+715.50 {TEL}")
        self.assertEqual((p["status"], p["gate_id"], p["km_match_status"]), ("pending", None, "ยกเลิกแล้ว"))

    def test_reactivated_gate_can_then_be_confirmed(self) -> None:
        self.conn.execute("UPDATE gate SET is_active = 0, gate_status = 'ยกเลิกแล้ว' WHERE id = ?", (self.a,))
        p = self.incident(f"กม.539+715.50 {TEL}")
        with self.assertRaises(srv._ApiError):
            self.review(p["id"], gate_id=self.a)
        self.conn.execute("UPDATE gate SET is_active = 1, gate_status = 'ปกติ' WHERE id = ?", (self.a,))
        self.assertEqual(self.review(p["id"], gate_id=self.a)["status"], "confirmed")


class TestPersonSeesBothValues(DbCase):
    def test_typed_km_registry_km_and_distance(self) -> None:
        m = self.incident(f"กม.504+640 {TEL}")["payload"]["match"]
        self.assertEqual((m["typed"], m["registry_km"], m["diff_m"]), ("504+640", "504+642.00", 2.0))

    def test_pattern_message_keeps_typed_km(self) -> None:
        report = lp.parse_report("แจ้งเสีย แขวงขอนแก่น กม.504+640\nอาการ คานไม่ลง\nใช้ไม่ได้\nจัดแล้ว\nโทรเลข ทด.01 ลว.4 ธ.ค.69", [KK])
        report["raw_text"] = "x"
        res = srv._advance_ask(self.conn, ask_id=None, line_message_id=self.message("x"), report=report, group_id="g",
                               sender_user_id="u", received_at=NOW)
        [p] = res["created"]
        m = json.loads(p["proposed_payload_json"])["match"]
        self.assertEqual((p["raw_km"], p["km_diff_meters"], p["status"]), ("504+640", 2.0, "auto_applied"))
        self.assertEqual((m["typed"], m["registry_km"]), ("504+640", "504+642.00"))


class TestRemember(DbCase):
    def test_person_choice_is_remembered_and_used_next_time(self) -> None:
        p = self.incident(f"กม.539+7155 {TEL}")
        self.review(p["id"], gate_id=self.a, actor="ผู้ยืนยันสมมติ")
        [row] = srv.active_gate_aliases(self.conn, KK)
        self.assertEqual((row["term"], row["gate_id"], row["confirmed_by"], row["source_proposal_id"]),
                         ("539+7155", self.a, "ผู้ยืนยันสมมติ", p["id"]))
        self.assertTrue(row["confirmed_at"])
        self.conn.execute("UPDATE fault SET cancel_telegram = 'ทด.09', cancelled_at = '2026-12-05'")
        p2 = self.incident(f"กม.539+7155 {TEL}")
        self.assertEqual((p2["gate_id"], p2["payload"]["match"]["confirmed_by"]), (self.a, "ผู้ยืนยันสมมติ"))

    def test_name_without_km_is_queued_and_remembered(self) -> None:
        text = f"เครื่องกั้นบ้านสมมติ {TEL}"
        p = self.incident(text)
        self.assertEqual((p["status"], p["gate_id"], p["payload"]["match"]["reason_code"]), ("pending", None, "no_location"))
        self.assertEqual(p["payload"]["match"]["remember_suggest"], "บ้านสมมติ")
        self.review(p["id"], gate_id=self.a, remember_term="บ้านสมมติ")
        self.assertEqual(self.aliases(), [("บ้านสมมติ", self.a)])

    def test_name_is_not_saved_unless_person_gives_it(self) -> None:
        p = self.incident(f"เครื่องกั้นบ้านสมมติ {TEL}")
        self.review(p["id"], gate_id=self.a)
        self.assertEqual(self.aliases(), [])

    def test_person_can_opt_out(self) -> None:
        p = self.incident(f"กม.539+7155 {TEL}")
        self.review(p["id"], gate_id=self.a, remember_term="")
        self.assertEqual(self.aliases(), [])

    def test_bad_words_are_rejected_without_saving_anything(self) -> None:
        for bad in ("คานไม่ลง", "เครื่องกั้น", "กม.", "12", "บ้านอื่นที่ไม่อยู่ในข้อความ"):
            with self.subTest(bad):
                p = self.incident(f"เครื่องกั้นบ้านสมมติ 12 {TEL}")
                with self.assertRaises(srv._ApiError):
                    self.review(p["id"], gate_id=self.a, remember_term=bad)
                self.conn.rollback()

    def test_not_remembered_when_auto_dismissed_or_unchanged(self) -> None:
        self.incident(f"กม.504+640 {TEL}")
        p = self.incident(f"กม.539+7155 {TEL}")
        self.review(p["id"], action="dismiss")
        p = self.incident(f"กม.539/14-15 {TEL}")
        self.review(p["id"])
        self.assertEqual(self.aliases(), [])

    def test_only_in_its_own_khaeng(self) -> None:
        srv.remember_gate_alias(self.conn, KK, "บ้านสมมติ", self.a, actor="ก", account_username="khonkaen")
        self.assertEqual(srv.active_gate_aliases(self.conn, "ลำชี"), [])
        with self.assertRaises(srv._ApiError):
            srv.remember_gate_alias(self.conn, "ลำชี", "บ้านสมมติ", self.a, actor="ก", account_username="lamchi")

    def test_new_choice_replaces_old_and_keeps_history(self) -> None:
        for gid, who in ((self.a, "ก"), (self.b, "ข")):
            srv.remember_gate_alias(self.conn, KK, "บ้านสมมติ", gid, actor=who, account_username="khonkaen")
        self.assertEqual(self.aliases(), [("บ้านสมมติ", self.b)])
        old = self.conn.execute("SELECT * FROM gate_alias WHERE ended_at IS NOT NULL").fetchone()
        self.assertEqual((old["gate_id"], old["confirmed_by"], old["ended_by"]), (self.a, "ก", "ข"))

    def test_daily_report_line_without_km_uses_remembered_name(self) -> None:
        srv.remember_gate_alias(self.conn, KK, "บ้านสมมติ", self.a, actor="ก", account_username="khonkaen")
        text = "แจ้งสถานะเครื่องกั้น ประจำวันที่ 5 ธ.ค. 69\nบ้านสมมติ คานไม่ลง โทรเลข ทด.05 ลว.5 ธ.ค.69\n"
        res = srv.ingest_daily_report_into_db(self.conn, self.message(text), text, khaeng_name=KK, received_at=NOW, auto_apply=True)
        [p] = res["created_proposals"]
        self.assertEqual((p["gate_id"], p["status"], p["proposal_kind"]), (self.a, "pending", "open_fault"))

    def test_picture_report_uses_remembered_km(self) -> None:
        srv.remember_gate_alias(self.conn, KK, "539+7155", self.a, actor="ก", account_username="khonkaen")
        gates, retired, faults = srv._load_khaeng_scope_data(self.conn, KK)
        ocr = {"khaeng_name": KK, "report_date": "5 ธ.ค. 69", "open_fault_items": [{"km": "539+7155", "symptom": "คานไม่ลง"}]}
        res = plr.generate_proposals_from_ocr_payload(
            ocr, gates, faults, retired_gates=retired, aliases_by_khaeng={KK: srv.active_gate_aliases(self.conn, KK)})
        self.assertEqual(res["proposals"][0]["gate_id"], self.a)


class TestPatternPath(DbCase):
    def ctx_of(self, text: str) -> tuple[dict, dict]:
        report = lp.parse_report(text, [KK])
        report["raw_text"] = text
        return report, srv._ask_context(self.conn, report, None)

    def test_extra_digits_are_kept(self) -> None:
        report, ctx = self.ctx_of("แจ้งเสีย แขวงขอนแก่น กม.539+7155")
        self.assertEqual(report["raw_km"], "539+7155")
        self.assertIsNone(ctx["gate_id"])
        self.assertIn("539+7155", lp.next_question(report, ctx)["prompt"])

    def test_post_and_remembered_name(self) -> None:
        srv.remember_gate_alias(self.conn, KK, "บ้านสมมติ", self.b, actor="ก", account_username="khonkaen")
        for text, gid in (("แจ้งเสีย แขวงขอนแก่น กม.539/14-15", self.a), ("แจ้งเสีย แขวงขอนแก่น บ้านสมมติ", self.b)):
            with self.subTest(text):
                report, ctx = self.ctx_of(text)
                self.assertEqual(ctx["gate_id"], gid)
                self.assertNotIn(lp.next_question(report, ctx)["key"], ("km", "gate"))

    def test_conflict_goes_to_review_queue_not_auto(self) -> None:
        text = "แจ้งเสีย แขวงขอนแก่น กม.504+642 เสา 539/14-15\nอาการ คานไม่ลง\nใช้ไม่ได้\nจัดแล้ว\nโทรเลข ทด.01 ลว.4 ธ.ค.69"
        report, _ = self.ctx_of(text)
        res = srv._advance_ask(self.conn, ask_id=None, line_message_id=self.message(text), report=report, group_id="g",
                               sender_user_id="u", received_at=NOW)
        self.assertTrue(res["done"])
        [p] = res["created"]
        self.assertEqual((p["status"], p["gate_id"]), ("pending", None))
        self.assertEqual({c["gate_id"] for c in json.loads(p["proposed_payload_json"])["candidates"]}, {self.a, self.b})

    def test_unmatched_after_timeout_waits_for_person(self) -> None:
        text = "แจ้งเสีย แขวงขอนแก่น กม.539+7155\nอาการ คานไม่ลง\nใช้ไม่ได้\nจัดแล้ว"
        report, _ = self.ctx_of(text)
        self.assertFalse(srv._advance_ask(self.conn, ask_id=None, line_message_id=self.message(text), report=report,
                                          group_id="g", sender_user_id="u", received_at=NOW)["done"])
        srv.expire_line_asks(self.conn, "2026-12-14T09:00:00+07:00")
        [p] = self.conn.execute("SELECT * FROM proposal").fetchall()
        self.assertEqual((p["status"], p["gate_id"], p["raw_km"]), ("pending", None, "539+7155"))


class TestAliasApi(DbCase):
    def setUp(self) -> None:
        super().setUp()
        srv.remember_gate_alias(self.conn, KK, "บ้านสมมติ", self.a, actor="ผู้ยืนยันสมมติ", account_username="khonkaen")
        self.conn.commit()
        self.aid = srv.active_gate_aliases(self.conn, KK)[0]["id"]
        for name in ("khonkaen", "lamchi", "hq", "superuser"):
            acc = self.conn.execute("SELECT id FROM account WHERE username = ?", (name,)).fetchone()["id"]
            self.conn.execute("INSERT INTO user_session VALUES (?, ?, ?, 'x', NULL, ?, '2099-01-01T00:00:00+07:00')", (f"t-{name}", acc, name, NOW))
        self.conn.commit()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(self.ctx))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, path: str, user: str | None, body: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.httpd.server_address[1]}{path}", method="GET" if body is None else "POST",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **({"Cookie": f"{srv.SESSION_COOKIE_NAME}=t-{user}"} if user else {})},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_bootstrap_shows_who_and_when(self) -> None:
        [a] = self.call("/api/bootstrap", "khonkaen")[1]["gate_aliases"]
        self.assertEqual((a["term"], a["gate_id"], a["confirmed_by"], a["khaeng"]), ("บ้านสมมติ", self.a, "ผู้ยืนยันสมมติ", KK))
        self.assertTrue(a["confirmed_at"])

    def test_edit_and_delete_by_own_khaeng(self) -> None:
        st, res = self.call(f"/api/gate-aliases/{self.aid}/edit", "khonkaen",
                            {"term": "บ้านสมมติใหม่", "gate_id": self.b, "recorder_name": "ผู้แก้สมมติ"})
        self.assertEqual((st, res["alias"]["term"], res["alias"]["gate_id"], res["alias"]["confirmed_by"]),
                         (200, "บ้านสมมติใหม่", self.b, "ผู้แก้สมมติ"))
        st, _ = self.call(f"/api/gate-aliases/{res['alias']['id']}/delete", "khonkaen", {"recorder_name": "ผู้แก้สมมติ"})
        self.assertEqual((st, self.aliases()), (200, []))
        self.assertEqual(self.call(f"/api/gate-aliases/{res['alias']['id']}/delete", "khonkaen", {"recorder_name": "ก"})[0], 404)

    def test_permissions(self) -> None:
        for user, body, want in (
            (None, {"recorder_name": "ก"}, 401), ("lamchi", {"recorder_name": "ก"}, 403),
            ("hq", {"recorder_name": "ก"}, 403), ("khonkaen", {}, 400),
        ):
            for act in ("edit", "delete"):
                with self.subTest((user, act)):
                    self.assertEqual(self.call(f"/api/gate-aliases/{self.aid}/{act}", user, {"gate_id": self.b, **body})[0], want)
        self.assertEqual(self.aliases(), [("บ้านสมมติ", self.a)])
        st, _ = self.call(f"/api/gate-aliases/{self.aid}/delete", "superuser", {"recorder_name": "ก", "acting_khaeng": KK})
        self.assertEqual(st, 200)

    def test_edit_to_gate_of_other_khaeng_or_taken_word_is_refused(self) -> None:
        self.conn.execute("UPDATE gate SET khaeng = 'ลำชี' WHERE id = ?", (self.b,))
        srv.remember_gate_alias(self.conn, KK, "วัดทดลอง", self.a, actor="ก", account_username="khonkaen")
        self.conn.commit()
        self.assertEqual(self.call(f"/api/gate-aliases/{self.aid}/edit", "khonkaen", {"gate_id": self.b, "recorder_name": "ก"})[0], 403)
        self.assertEqual(self.call(f"/api/gate-aliases/{self.aid}/edit", "khonkaen", {"term": "วัด ทดลอง", "recorder_name": "ก"})[0], 409)


class TestOfflinePageMatcher(unittest.TestCase):
    """โหมดออฟไลน์ของหน้าเว็บต้องให้ผลเดียวกับตัวจับคู่กลางเมื่อมีแต่ กม. หรือเสา"""

    def test_same_result_as_python(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "ต้องมี Node.js")
        page = (ROOT / "prototype" / "index.html").read_text(encoding="utf-8")
        start = page.index("function findTransposedCandidates(")
        source = page[start:page.index("function parseLineMessage(", start)]
        raws = ["102+300", "100+110", "100+150.01", "102+310", "537+2793", "537+1279", "537+279.355", "100/7-8", "สทบ.100/7",
                "100/10", "100/16-101/1", "102/4-5", "100/2-8", "110+400", "ไม่ใช่ กม.", "กม.๑๐๒+๓๐๐"]
        script = f"""
const toArabic = s => String(s).replace(/[๐-๙]/g, d => '๐๑๒๓๔๕๖๗๘๙'.indexOf(d)).trim();
{source}
const gates = {json.dumps(GATES, ensure_ascii=False)};
console.log(JSON.stringify({json.dumps(raws, ensure_ascii=False)}.map(r => {{
  const m = matchKm(r, gates);
  return [m.matched, m.method, m.reasonCode, m.matchedGate && m.matchedGate.id, m.diffM, m.candidates.map(c => c.km)];
}})));"""
        with tempfile.TemporaryDirectory() as tmp:
            f = pathlib.Path(tmp) / "m.js"
            f.write_text(script, encoding="utf-8")
            out = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        for raw, got in zip(raws, json.loads(out.stdout), strict=True):
            m = plr.match_km(raw, GATES)
            want = [m["matched"], m["method"], m["reason_code"], (m["matched_gate"] or {}).get("id"), m["diff_m"], [x["km"] for x in m["candidates"]]]
            with self.subTest(raw):
                self.assertEqual(got, want)


class TestMigrateOldDb(DbCase):
    def test_old_db_gets_table_without_losing_data_and_can_rerun(self) -> None:
        c = self.conn
        c.execute("DROP TABLE gate_alias")
        c.commit()
        tables = ("gate", "fault", "fault_progress", "proposal", "line_message", "registry_history")
        before = {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY id")] for t in tables}
        init_db.migrate_db(c, now_str=NOW)
        self.assertEqual(self.aliases(), [])
        srv.remember_gate_alias(c, KK, "บ้านสมมติ", self.a, actor="ก", account_username="khonkaen")
        c.commit()
        init_db.migrate_db(c, now_str=NOW)
        init_db.migrate_db(c, now_str=NOW)
        self.assertEqual(self.aliases(), [("บ้านสมมติ", self.a)])
        self.assertEqual(before, {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY id")] for t in tables})
        with self.assertRaises(sqlite3.IntegrityError):
            c.execute("INSERT INTO gate_alias (khaeng, term, term_key, gate_id, confirmed_by, confirmed_at) SELECT khaeng, term, term_key, gate_id, 'ข', 'x' FROM gate_alias")

    def test_new_and_upgraded_schema_match(self) -> None:
        def shape(conn: sqlite3.Connection) -> list[tuple]:
            return [tuple(r)[1:] for r in conn.execute("PRAGMA table_info(gate_alias)")]
        want = shape(self.conn)
        self.conn.execute("DROP TABLE gate_alias")
        init_db.migrate_db(self.conn, now_str=NOW)
        self.assertEqual(shape(self.conn), want)
        self.assertIn("gate_alias", init_db.TABLE_EXPORT_ORDER)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""ข้อรอซ่อมและอุปกรณ์สถานีเปิดและปิดถูกตัว (issue #64) หนึ่งคลาสต่อหนึ่งเกณฑ์

ข้อความทั้งหมดแต่งขึ้นเอง userId/groupId เป็นของปลอม
"""

from __future__ import annotations

import json
import pathlib
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import init_db
import line_pattern as lp
import seeded_test_db
import server as srv
from test_station_items import StationCase

AY = "อยุธยา"
GATE_KM = "70+578.25"
GATE = f"แขวงอยุธยา กม.{GATE_KM}"
SWITCH_21 = "แจ้งเสีย แขวงอยุธยา\nประแจ 21\nสถานี บ้านม้า\nอาการ สั่งกลับไม่ได้"


def station(head: str, equipment: str, *lines: str, name: str = "บ้านม้า") -> str:
    return "\n".join([f"{head} แขวงอยุธยา", equipment, f"สถานี {name}", *lines])


class RepairCase(StationCase):
    can_ask = False

    def _event(self, extra: dict) -> list[dict]:
        real = srv._process_line_webhook_events
        try:
            srv._process_line_webhook_events = lambda ctx, evs, force_can_ask=None: real(ctx, evs, force_can_ask=self.can_ask)
            return super()._event(extra)
        finally:
            srv._process_line_webhook_events = real

    def sent_id(self) -> str:
        return f"st-m-{self.n}"

    def queue(self, status: str = "pending") -> list[dict]:
        return [{**r, "payload": json.loads(r["proposed_payload_json"])}
                for r in self.q("SELECT * FROM proposal WHERE status = ? ORDER BY id", (status,))]

    def items(self, table: str = "station_item") -> list[tuple]:
        return [(r["item_no"], r["status"]) for r in self.q(f"SELECT * FROM {table} ORDER BY id")]

    def actions(self) -> list[tuple]:
        return [(b["action"], b["item_ref"]) for b in self.basket()]

    def assertQueued(self, *words: str) -> dict:
        [p] = self.queue()
        self.assertEqual(p["proposal_kind"], "repair_item")
        self.assertTrue(p["payload"]["raw_text"])
        for w in words:
            self.assertIn(w, p["payload"]["review_reason"])
        return p

    def review(self, pid: int, action: str = "confirm", **edits) -> dict:
        conn = self.ctx.connect()
        try:
            with conn:
                return srv._apply_proposal_review(
                    conn, pid, action=action, actor="ผู้ตรวจสมมติ", account_username="t", session_khaeng=AY, edits=edits)
        finally:
            conn.close()

    def switch(self, on: bool) -> None:
        conn = self.ctx.connect()
        with conn:
            conn.execute("UPDATE khaeng_setting SET auto_apply_enabled = ? WHERE khaeng = ?", (int(on), AY))
        conn.close()


class TestRepairedMeansClose(RepairCase):
    """เกณฑ์ 1: แจ้งซ่อมเสร็จ ปิดข้อ ไม่เปิดข้อใหม่"""

    def test_gate(self) -> None:
        self.send(f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบดวงซ้ายไม่ติด")
        self.send(f"แจ้งซ่อมเสร็จ {GATE}\nการซ่อม เปลี่ยนหลอด")
        self.assertEqual(self.items("repair_item"), [(1, "closed")])
        self.assertEqual(self.actions(), [("open", "#1"), ("close", "#1")])

    def test_station(self) -> None:
        self.send(SWITCH_21)
        self.send(station("แจ้งซ่อมเสร็จแล้ว", "ประแจ 21"))
        self.assertEqual(self.items(), [(1, "closed")])

    def test_nothing_waiting_goes_to_a_person(self) -> None:
        self.send(f"แจ้งซ่อมเสร็จ {GATE}")
        self.assertEqual(self.items("repair_item"), [])
        self.assertQueued("ไม่มีข้อรอซ่อมค้าง")
        self.assertEqual(self.q("SELECT 1 FROM gate_event"), [])

    def test_repair_word_with_finished_text_is_not_opened(self) -> None:
        self.send(f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบดวงซ้าย ซ่อมเสร็จเรียบร้อยแล้ว")
        self.assertEqual(self.items("repair_item"), [])
        self.assertQueued("เสร็จ")

    def test_finished_word_with_broken_text_is_not_closed(self) -> None:
        self.send(SWITCH_21)
        self.send(station("แจ้งซ่อมเสร็จ", "ประแจ 21", "หมายเหตุ ยังใช้งานไม่ได้"))
        self.assertEqual(self.items(), [(1, "open")])
        self.assertQueued("ยังใช้ไม่ได้")


class TestCloseTheRightItem(RepairCase):
    """เกณฑ์ 2: ชนิดและเลขอุปกรณ์ต้องตรง และใช้เลขข้อที่พิมพ์มา"""

    def test_other_equipment_is_never_closed(self) -> None:
        self.send(SWITCH_21)
        for other in ("สัญญาณ 3", "ประแจ 22", "ประแจตกราง 21", "ประแจ 21ก", "ประแจ 21/22"):
            with self.subTest(other):
                self.send(station("แจ้งใช้ได้", other))
                self.assertEqual(self.items(), [(1, "open")])
                self.assertIn("ไม่พบข้อรอซ่อม", self.queue()[-1]["payload"]["review_reason"])
        self.assertEqual(self.actions(), [("open", "#1")])

    def test_progress_of_other_equipment_is_not_recorded_on_it(self) -> None:
        self.send(SWITCH_21)
        self.send(station("ความคืบหน้า", "ประแจ 22", "สถานะ รออะไหล่"))
        self.assertEqual(self.actions(), [("open", "#1")])
        self.assertQueued("ประแจ 22")

    def test_letter_numbers_are_part_of_the_name(self) -> None:
        self.send(station("แจ้งซ่อม", "สัญญาณ S3", "อาการ ไฟแดงไม่ติด"))
        self.assertEqual(self.q("SELECT equipment FROM station_item")[0]["equipment"], "สัญญาณ S3")
        self.send(station("แจ้งใช้ได้", "สัญญาณ S5"))
        self.assertEqual(self.items(), [(1, "open")])
        self.send(station("แจ้งใช้ได้", "สัญญาณ s3"))
        self.assertEqual(self.items(), [(1, "closed")])

    def test_no_number_is_not_guessed(self) -> None:
        self.send(SWITCH_21)
        self.send(station("แจ้งใช้ได้", "ประแจ"))
        self.assertEqual(self.items(), [(1, "open")])
        self.assertQueued("ประแจ")

    def test_two_equipments_in_one_message(self) -> None:
        self.send(SWITCH_21)
        for text in (station("แจ้งใช้ได้", "ประแจ 21 และ 22"), station("แจ้งใช้ได้", "ประแจ 21\nประแจ 22")):
            self.send(text)
            self.assertEqual(self.items(), [(1, "open")])
            self.assertIn("หลายอุปกรณ์", self.queue()[-1]["payload"]["review_reason"])

    def test_typed_item_number_is_used(self) -> None:
        self.send(station("แจ้งซ่อม", "สัญญาณ 3", "อาการ ไฟแดงไม่ติด"))
        self.review(self.queue_second("สัญญาณ 3", "อาการ เสาเอียง"))
        for text, want in (
            (station("แจ้งใช้ได้", "สัญญาณ 3 #2"), [(1, "open"), (2, "closed")]),
            ("แจ้งใช้ได้ #1 แขวงอยุธยา สถานี บ้านม้า", [(1, "closed"), (2, "closed")]),
        ):
            self.send(text)
            self.assertEqual(self.items(), want)

    def queue_second(self, equipment: str, line: str) -> int:
        self.send(station("แจ้งซ่อม", equipment, line))
        return self.queue()[-1]["id"]

    def test_typed_number_of_other_equipment(self) -> None:
        self.send(SWITCH_21)
        self.send(station("แจ้งใช้ได้", "ประแจ 22 #1"))
        self.assertEqual(self.items(), [(1, "open")])
        self.assertQueued("#1", "ประแจ 21", "ประแจ 22")

    def test_gate_typed_number(self) -> None:
        for text in ("ไฟวาบดวงซ้ายไม่ติด", "ป้ายเตือนเอียง"):
            self.send(f"แจ้งซ่อม {GATE}\nรายการ {text}")
        self.send(f"แจ้งใช้ได้ {GATE}\nข้อ 2")
        self.assertEqual(self.items("repair_item"), [(1, "open"), (2, "closed")])
        self.send(f"แจ้งใช้ได้ {GATE} #7")
        self.assertEqual(self.items("repair_item"), [(1, "open"), (2, "closed")])
        self.assertQueued("#7")

    def test_gate_text_of_another_matter(self) -> None:
        self.send(f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบดวงซ้ายไม่ติด")
        self.send(f"แจ้งใช้ได้ {GATE}\nรายการ ป้ายเตือนเอียง")
        self.assertEqual(self.items("repair_item"), [(1, "open")])
        self.assertQueued("ป้ายเตือนเอียง")

    def test_gate_text_picks_the_item(self) -> None:
        for text in ("ไฟวาบดวงซ้ายไม่ติด", "ป้ายเตือนเอียง"):
            self.send(f"แจ้งซ่อม {GATE}\nรายการ {text}")
        self.send(f"แจ้งใช้ได้ {GATE}\nรายการ ป้ายเตือนเอียง")
        self.assertEqual(self.items("repair_item"), [(1, "open"), (2, "closed")])


class TestCloseTheRightItemByButton(RepairCase):
    can_ask = True

    def test_only_matching_items_are_offered(self) -> None:
        self.send(SWITCH_21)
        self.send(station("แจ้งซ่อม", "สัญญาณ 3", "อาการ ไฟแดงไม่ติด"))
        reply = self.send(station("แจ้งใช้ได้", "ประแจ"))
        self.assertEqual([i["action"]["label"] for i in reply[0]["quickReply"]["items"]], ["#1 ประแจ 21"])
        self.tap("close_target", 0)
        self.assertEqual(self.items(), [(1, "closed"), (2, "open")])


class TestFaultAndRepairItemOnOneGate(RepairCase):
    """เครื่องที่มีเหตุขัดข้องเปิดอยู่: ไม่แน่ใจว่าเรื่องไหน คนตรวจต้องเห็นและเลือกได้ทั้งเหตุและข้อรอซ่อม"""

    FAULT = f"แจ้งเสีย {GATE}\nอาการ คานหัก\nสาเหตุ รถชน\nสภาพ ใช้ไม่ได้\nสถานะ รออะไหล่"
    ITEM = f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบดวงซ้ายไม่ติด"
    DONE = f"แจ้งใช้ได้ {GATE}"

    def fault(self) -> dict:
        [f] = self.q("SELECT * FROM fault ORDER BY id DESC LIMIT 1")
        return dict(f)

    def assertBothOpen(self) -> None:
        self.assertIsNone(self.fault()["cancel_telegram"])
        self.assertEqual(self.items("repair_item"), [(1, "open")])

    def test_reason_names_every_open_matter(self) -> None:
        self.send(self.FAULT)
        self.send(self.ITEM)
        self.send(self.DONE)
        self.assertBothOpen()
        self.assertQueued("เหตุขัดข้อง", self.fault()["symptom"], "#1 ไฟวาบดวงซ้ายไม่ติด")

    def test_person_closes_the_fault_from_the_queue(self) -> None:
        self.send(self.FAULT)
        self.send(self.ITEM)
        self.send(f"{self.DONE}\nการซ่อม เปลี่ยนคาน")
        p = self.assertQueued("เหตุขัดข้อง")
        with self.assertRaises(srv._ApiError):
            self.review(p["id"])
        self.assertBothOpen()
        self.review(p["id"], item_no="fault")
        f = self.fault()
        self.assertEqual((f["cancel_telegram"], f["repair_status"], f["repair_detail"]), ("ไม่มีข้อมูล", "แก้ไขแล้ว", "เปลี่ยนคาน"))
        self.assertEqual(self.items("repair_item"), [(1, "open")])
        last = self.basket()[-1]
        self.assertEqual((last["action"], last["fault_id"], last["repair_item_id"]), ("close", f["id"], None))
        row = self.q("SELECT * FROM proposal WHERE id = ?", (p["id"],))[0]
        self.assertEqual((row["status"], row["proposal_kind"], row["fault_id"]), ("confirmed", "fault_progress", f["id"]))

    def test_person_closes_the_item_from_the_queue(self) -> None:
        self.send(self.FAULT)
        self.send(self.ITEM)
        self.send(self.DONE)
        self.review(self.queue()[0]["id"], item_no="1")
        self.assertEqual(self.items("repair_item"), [(1, "closed")])
        self.assertIsNone(self.fault()["cancel_telegram"])

    def test_symptom_of_the_fault_closes_the_fault_only(self) -> None:
        self.send(self.FAULT)
        self.send(self.ITEM)
        self.send(f"{self.DONE}\nอาการ คานหัก")
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.fault()["repair_status"], "แก้ไขแล้ว")
        self.assertEqual(self.items("repair_item"), [(1, "open")])

    def test_symptom_that_fits_an_item_too_is_not_guessed(self) -> None:
        self.send(self.FAULT)
        self.send(f"แจ้งซ่อม {GATE}\nรายการ คานหักสำรอง")
        self.send(f"{self.DONE}\nอาการ คานหัก")
        self.assertBothOpen()
        self.assertQueued("เหตุขัดข้อง", "คานหักสำรอง")

    def test_only_a_fault_and_the_text_is_the_fault(self) -> None:
        self.send(self.FAULT)
        self.send(f"{self.DONE}\nรายการ คานหัก")
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.fault()["repair_status"], "แก้ไขแล้ว")

    def test_only_a_fault_and_another_text(self) -> None:
        self.send(self.FAULT)
        self.send(f"{self.DONE}\nรายการ ป้ายเตือนเอียง\nโทรเลข อย.12 ลว.14 ธ.ค.69")
        self.assertIsNone(self.fault()["cancel_telegram"])
        p = self.assertQueued("เหตุขัดข้อง", "ป้ายเตือนเอียง")
        self.review(p["id"], item_no="fault", cancelled_at="2026-12-19")
        self.assertEqual(self.fault()["cancel_telegram"], "อย.12")

    def test_typed_number_that_is_not_open_still_offers_the_fault(self) -> None:
        self.send(self.FAULT)
        self.send(f"{self.DONE} #7")
        p = self.assertQueued("#7", "เหตุขัดข้อง")
        self.review(p["id"], item_no="fault")
        self.assertEqual(self.fault()["repair_status"], "แก้ไขแล้ว")

    def test_switch_off_then_person_picks_the_fault(self) -> None:
        self.send(self.FAULT)
        self.send(self.ITEM)
        self.switch(False)
        self.send(f"{self.DONE} #1")
        self.review(self.queue()[0]["id"], item_no="fault")
        self.assertEqual(self.fault()["repair_status"], "แก้ไขแล้ว")
        self.assertEqual(self.items("repair_item"), [(1, "open")])

    def test_fault_cannot_be_picked_where_there_is_none(self) -> None:
        self.send(f"แจ้งซ่อมเสร็จ {GATE}")
        p = self.assertQueued()
        with self.assertRaises(srv._ApiError) as err:
            self.review(p["id"], item_no="fault")
        self.assertIn("ไม่มีเหตุขัดข้องเปิดอยู่", err.exception.message)
        self.assertEqual(len(self.queue()), 1)

    def test_station_matter_cannot_close_a_fault(self) -> None:
        self.send(self.FAULT)
        self.send(station("แจ้งใช้ได้", "ประแจ 21"))
        with self.assertRaises(srv._ApiError):
            self.review(self.queue()[0]["id"], item_no="fault", gate_id=self.fault()["gate_id"])
        self.assertIsNone(self.fault()["cancel_telegram"])

    def test_impossible_date_must_be_picked_first(self) -> None:
        self.send(self.FAULT)
        self.send(f"{self.DONE}\nรายการ ป้ายเตือนเอียง\nโทรเลข อย.12 ลว.31 พ.ย.69")
        p = self.assertQueued()
        with self.assertRaises(srv._ApiError) as err:
            self.review(p["id"], item_no="fault")
        self.assertIn("เลือกวันที่", err.exception.message)
        self.assertIsNone(self.fault()["cancel_telegram"])
        self.review(p["id"], item_no="fault", cancelled_at="2026-12-19")
        self.assertTrue(str(self.fault()["cancelled_at"]).startswith("2026-12-19"))


class TestFaultAndRepairItemByButton(RepairCase):
    can_ask = True

    def test_both_are_offered_and_silence_goes_to_the_queue(self) -> None:
        self.can_ask = False
        self.send(TestFaultAndRepairItemOnOneGate.FAULT)
        self.send(TestFaultAndRepairItemOnOneGate.ITEM)
        self.can_ask = True
        reply = self.send(f"แจ้งใช้ได้ {GATE}\nรายการ ป้ายเตือนเอียง")
        labels = [i["action"]["label"] for i in reply[0]["quickReply"]["items"]]
        self.assertEqual(labels[0], "เหตุขัดข้อง")
        self.assertTrue(labels[1].startswith("#1"))
        conn = self.ctx.connect()
        with conn:
            srv.expire_line_asks(conn, "2026-12-19T08:00:00+07:00")
        conn.close()
        self.assertQueued("เหตุขัดข้อง", "#1")


class TestNothingToClose(RepairCase):
    """เกณฑ์ 3: แจ้งใช้ได้ที่ไม่มีข้อรอซ่อมค้างของจุดนั้น เข้าคิว"""

    def test_station(self) -> None:
        reply = self.send(station("แจ้งใช้ได้", "ประแจ 21"))
        self.assertIn("รอคนแขวงตรวจ", reply[0]["text"])
        self.assertNotIn("บันทึกแล้ว", reply[0]["text"])
        p = self.assertQueued("ไม่มีข้อรอซ่อมค้าง")
        self.assertFalse(self.basket())
        with self.assertRaises(srv._ApiError):
            self.review(p["id"])
        self.review(p["id"], "dismiss")
        self.assertFalse(self.basket())

    def test_expired_question_is_not_lost(self) -> None:
        self.can_ask = True
        self.send("แจ้งซ่อม แขวงอยุธยา\nประแจ 21\nสถานี บ้านม้า")
        self.assertEqual(self.queue(), [])
        conn = self.ctx.connect()
        with conn:
            srv.expire_line_asks(conn, "2026-12-19T08:00:00+07:00")
        conn.close()
        p = self.assertQueued("อาการ")
        with self.assertRaises(srv._ApiError):
            self.review(p["id"])
        self.review(p["id"], item_text="สั่งกลับไม่ได้")
        self.assertEqual(self.basket()[0]["text_body"], "ประแจ 21 สั่งกลับไม่ได้")


class TestStationNameIsNotGuessed(RepairCase):
    """เกณฑ์ 4: ชื่อสถานีต้องตรงทั้งชื่อ"""

    def test_part_of_one_name(self) -> None:
        self.send(station("แจ้งซ่อม", "ประแจ 7", "อาการ สั่งกลับไม่ได้", name="บพ"))
        self.assertFalse(self.basket())
        p = self.assertQueued("บพ")
        self.assertEqual([c["name"] for c in p["payload"]["station_candidates"]], ["มาบพระจันทร์"])
        sid = p["payload"]["station_candidates"][0]["id"]
        self.review(p["id"], station_ref=sid)
        self.assertEqual(self.basket()[0]["point_id"], "sg-ay-1")

    def test_card_says_the_station_is_not_matched(self) -> None:
        report = lp.parse_report(station("แจ้งซ่อม", "ประแจ 7", "อาการ สั่งกลับไม่ได้", name="บพ"), [AY])
        self.assertIn("สถานี | บพ (ยังจับคู่ไม่ได้)", lp.summary_message(report, {"khaeng": AY})["text"])

    def test_part_of_a_name_does_not_pick_the_khaeng(self) -> None:
        self.send("แจ้งซ่อม\nประแจ 7\nสถานี บพ\nอาการ สั่งกลับไม่ได้")
        self.assertFalse(self.basket())
        self.assertEqual(self.q("SELECT khaeng_status FROM line_message")[0]["khaeng_status"], "unknown")

    def test_button_offers_the_partial_match(self) -> None:
        self.can_ask = True
        reply = self.send(station("แจ้งซ่อม", "ประแจ 7", "อาการ สั่งกลับไม่ได้", name="บพ"))
        self.assertEqual([i["action"]["label"] for i in reply[0]["quickReply"]["items"]], ["มาบพระจันทร์"])
        self.assertFalse(self.basket())


class TestGateSignalOrStationSignal(RepairCase):
    """เกณฑ์ 5: สัญญาณของเครื่องกั้นกับสัญญาณของสถานี"""

    def read(self, text: str) -> tuple:
        r = lp.parse_report(text, [AY])
        a = r["asset"] or {}
        return a.get("equipment"), a.get("ref"), a.get("station_text"), r["raw_km"], r["fields"].get("symptom")

    def test_reading(self) -> None:
        for text, want in (
            (f"แจ้งเสีย {GATE}\nสัญญาณไฟวาบไม่ติด", (None, None, None, GATE_KM, "สัญญาณไฟวาบไม่ติด")),
            (f"แจ้งเสีย {GATE}\nสัญญาณเสียงไม่ดัง", (None, None, None, GATE_KM, "สัญญาณเสียงไม่ดัง")),
            (f"แจ้งเสีย {GATE}\nสัญญาณ 2 ดวงไม่ติด", (None, None, None, GATE_KM, "สัญญาณ 2 ดวงไม่ติด")),
            ("แจ้งเสีย แขวงอยุธยา\nสัญญาณไฟวาบไม่ติด", (None, None, None, None, "สัญญาณไฟวาบไม่ติด")),
            ("แจ้งเสีย แขวงอยุธยา\nสัญญาณ 3\nสถานี บ้านม้า\nอาการ ไฟแดงไม่ติด", ("สัญญาณ", "3", "บ้านม้า", None, "ไฟแดงไม่ติด")),
            ("แจ้งเสีย แขวงอยุธยา\nสัญญาณไฟเขียวไม่ติด\nตอน ลพบุรี", ("สัญญาณ", None, None, None, "ไฟเขียวไม่ติด")),
            ("แจ้งเสีย สัญญาณ 3 กม.74+692 สถานี บ้านม้า\nอาการ ไฟแดงไม่ติด", ("สัญญาณ", "3", "บ้านม้า", "74+692", "ไฟแดงไม่ติด")),
            ("แจ้งเสีย แขวงอยุธยา ประแจ 21 สถานี บ้านม้า\nอาการ สั่งกลับไม่ได้", ("ประแจ", "21", "บ้านม้า", None, "สั่งกลับไม่ได้")),
            ("แจ้งเสีย แขวงอยุธยา ประแจ 21 สถานี บ้านม้า อาการ สั่งกลับไม่ได้", ("ประแจ", "21", "บ้านม้า", None, "สั่งกลับไม่ได้")),
            ("แจ้งเสีย แขวงอยุธยา สถานี บ้านม้า ประแจ 21 สั่งกลับไม่ได้", ("ประแจ", "21", "บ้านม้า", None, "สั่งกลับไม่ได้")),
            (f"แจ้งเสีย {GATE} ระหว่างสถานี บ้านม้า - อยุธยา\nอาการ คานลงแล้วไม่ขึ้น", (None, None, None, GATE_KM, "คานลงแล้วไม่ขึ้น")),
        ):
            with self.subTest(text):
                self.assertEqual(self.read(text), want)

    def test_gate_signal_opens_a_fault_not_a_station_item(self) -> None:
        self.send(f"แจ้งเสีย {GATE}\nสัญญาณไฟวาบไม่ติด\nสภาพ ใช้ได้บางส่วน\nจัดคนเฝ้า จัดแล้ว\nโทรเลข อย.03 ลว.18 ธ.ค.69")
        self.assertEqual(self.items(), [])
        self.assertEqual(len(self.q("SELECT 1 FROM fault")), 1)

    def test_unclear_signal_goes_to_a_person(self) -> None:
        self.send(f"แจ้งเสีย {GATE}\nสัญญาณไม่ติด\nสถานี บ้านม้า\nสภาพ ใช้ได้บางส่วน\nจัดคนเฝ้า จัดแล้ว\nโทรเลข อย.03 ลว.18 ธ.ค.69")
        self.assertEqual((self.items(), self.q("SELECT 1 FROM fault"), self.basket()), ([], [], []))
        [p] = self.queue()
        self.assertIn("สัญญาณของเครื่องกั้นหรือของสถานี", p["payload"]["review_reason"])

    def test_gate_signal_named_with_a_station(self) -> None:
        self.send(station("แจ้งซ่อม", "สัญญาณไฟวาบไม่ติด"))
        self.assertEqual(self.items(), [])
        self.assertQueued("สัญญาณของเครื่องกั้นหรือของสถานี")


class TestSameMatterOnce(RepairCase):
    """เกณฑ์ 6: แจ้งซ่อมซ้ำเรื่องเดิมไม่ได้สองข้อ"""

    def test_gate(self) -> None:
        self.send(f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบดวงซ้ายไม่ติด")
        reply = self.send(f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบ ดวงซ้าย ไม่ติดครับ")
        self.assertIn("#1", reply[0]["text"])
        self.assertEqual((self.items("repair_item"), self.actions(), self.queue()), ([(1, "open")], [("open", "#1")], []))

    def test_station(self) -> None:
        self.send(SWITCH_21)
        self.send(SWITCH_21)
        self.assertEqual((self.items(), self.actions()), ([(1, "open")], [("open", "#1")]))

    def test_repeat_with_news_is_kept_on_the_same_item(self) -> None:
        self.send(SWITCH_21)
        self.send(SWITCH_21 + "\nโทรเลข บม.03 ลว.18 ธ.ค.69")
        self.assertEqual((self.items(), self.actions()), ([(1, "open")], [("open", "#1"), ("progress", "#1")]))
        self.assertEqual(self.basket()[-1]["tg1_no"], "03")

    def test_maybe_the_same_goes_to_a_person(self) -> None:
        self.send(f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบดวงซ้ายไม่ติด")
        self.send(f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบซ้ายไม่ติด")
        self.assertEqual(self.items("repair_item"), [(1, "open")])
        self.review(self.assertQueued("#1", "เรื่องเดิม")["id"])
        self.assertEqual(self.items("repair_item"), [(1, "open"), (2, "open")])

    def test_another_matter_still_opens(self) -> None:
        for side in ("ซ้าย", "ขวา"):
            self.send(f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบดวง{side}ไม่ติด")
        self.assertEqual(self.items("repair_item"), [(1, "open"), (2, "open")])

    def test_broken_again_after_closing_opens_a_new_one(self) -> None:
        self.send(SWITCH_21)
        self.send(station("แจ้งใช้ได้", "ประแจ 21"))
        self.send(SWITCH_21)
        self.assertEqual(self.items(), [(1, "closed"), (2, "open")])

    def test_first_sender_cancels_but_the_second_still_reports_it(self) -> None:
        self.send(SWITCH_21)
        first = self.sent_id()
        self.send(SWITCH_21)
        second = self.sent_id()
        self.unsend(first)
        self.assertEqual(self.items(), [(1, "open")])
        self.unsend(second)
        self.assertEqual(self.items(), [(1, "withdrawn")])

    def test_both_waiting_in_the_queue_make_one_item(self) -> None:
        self.switch(False)
        self.send(SWITCH_21)
        self.send(SWITCH_21)
        for p in self.queue():
            self.review(p["id"])
        self.assertEqual(self.items(), [(1, "open")])

    def test_dismissed_matter_does_not_open_by_itself(self) -> None:
        self.switch(False)
        self.send(SWITCH_21)
        self.review(self.queue()[0]["id"], "dismiss")
        self.switch(True)
        self.send(SWITCH_21)
        self.assertEqual(self.items(), [])
        self.assertQueued("ปัดตก")


class TestSwitch(RepairCase):
    """เกณฑ์ 7: สวิตช์ปิดบันทึกอัตโนมัติรายแขวง"""

    def test_open_close_and_progress_wait(self) -> None:
        self.send(SWITCH_21)
        self.send(f"แจ้งซ่อม {GATE}\nรายการ ไฟวาบดวงซ้ายไม่ติด")
        before = self.actions()
        self.switch(False)
        for text in (
            station("แจ้งซ่อม", "ประแจ 22", "อาการ สั่งกลับไม่ได้"),
            station("ความคืบหน้า", "ประแจ 21", "สถานะ รออะไหล่"),
            station("แจ้งใช้ได้", "ประแจ 21", "การซ่อม ปรับตั้งก้านประแจ"),
            f"แจ้งซ่อม {GATE}\nรายการ ป้ายเตือนเอียง",
            f"แจ้งใช้ได้ {GATE} #1",
        ):
            reply = self.send(text)
            self.assertIn("รอคนแขวงตรวจ", reply[0]["text"])
        self.assertEqual((self.items(), self.items("repair_item"), self.actions()), ([(1, "open")], [(1, "open")], before))
        waiting = self.queue()
        self.assertEqual(len(waiting), 5)
        for p in waiting:
            self.assertIn("ปิดบันทึกอัตโนมัติ", p["payload"]["review_reason"])
            self.assertEqual(self.review(p["id"])["status"], "confirmed")
        self.assertEqual(self.items(), [(1, "closed"), (2, "open")])
        self.assertEqual(self.items("repair_item"), [(1, "closed"), (2, "open")])
        close = next(b for b in self.basket() if b["action"] == "close" and b["point_kind"] == "station")
        self.assertEqual((close["repair_detail"], close["source_proposal_id"]), ("ปรับตั้งก้านประแจ", waiting[2]["id"]))

    def test_cancelled_message_leaves_the_queue_but_not_what_a_person_confirmed(self) -> None:
        self.switch(False)
        self.send(SWITCH_21)
        self.unsend(self.sent_id())
        self.assertEqual(self.queue(), [])
        self.send(SWITCH_21)
        mid = self.sent_id()
        self.review(self.queue()[0]["id"])
        self.unsend(mid)
        self.assertEqual(self.items(), [(1, "open")])


class TestUnsendProgress(RepairCase):
    """เกณฑ์ 8: ยกเลิกข้อความความคืบหน้าของอุปกรณ์สถานี"""

    def test_progress_is_withdrawn_and_item_stays_open(self) -> None:
        self.send(SWITCH_21)
        reply = self.send(station("ความคืบหน้า", "ประแจ 21", "สถานะ รออะไหล่"))
        self.assertNotIn("ปิดข้อรอซ่อม", reply[0]["text"])
        mid, row = self.sent_id(), self.basket()[-1]
        self.unsend(mid)
        last = self.basket()[-1]
        self.assertEqual((last["action"], last["item_ref"], last["point_id"]), ("withdraw", "#1", "sg-ay-2"))
        self.assertIn(row["basket_id"], last["note"])
        self.assertIn("ความคืบหน้า", last["note"])
        self.assertEqual(self.items(), [(1, "open")])
        self.unsend(mid)
        self.assertEqual(len(self.basket()), 3)

    def test_close_after_it_is_untouched(self) -> None:
        self.send(SWITCH_21)
        self.send(station("ความคืบหน้า", "ประแจ 21", "สถานะ รออะไหล่"))
        mid = self.sent_id()
        self.send(station("แจ้งใช้ได้", "ประแจ 21"))
        self.unsend(mid)
        self.assertEqual(self.items(), [(1, "closed")])
        self.assertEqual(self.actions()[-1], ("withdraw", "#1"))


class TestSwitchOnTheWeb(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name)
        seeded_test_db.copy_to(base / "w.db")
        self.ctx = srv.AppContext(root=ROOT, db_path=base / "w.db", images_dir=base / "img", channel_secret="x", internal_secret="y")
        conn = self.ctx.connect()
        with conn:
            for name in ("khonkaen", "hq", "superuser", "lamchi"):
                aid = conn.execute("SELECT id, role, khaeng FROM account WHERE username = ?", (name,)).fetchone()
                conn.execute(
                    "INSERT INTO user_session (token, account_id, username, role, khaeng, created_at, expires_at)"
                    " VALUES (?, ?, ?, ?, ?, '2026-01-01T00:00:00+07:00', '2099-01-01T00:00:00+07:00')",
                    (f"tok-{name}", aid["id"], name, aid["role"], aid["khaeng"]))
        conn.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(self.ctx))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(self, who: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            self.base + path, data=None if body is None else json.dumps(body).encode(),
            headers={"Cookie": f"{srv.SESSION_COOKIE_NAME}=tok-{who}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def setting(self, khaeng: str = "ขอนแก่น") -> dict:
        boot = self.call("hq", "/api/bootstrap")[1]
        return next(s for s in boot["khaeng_settings"] if s["khaeng_name"] == khaeng)

    def test_khaeng_turns_it_off_and_on(self) -> None:
        before = self.setting()
        self.assertTrue(before["auto_apply_enabled"])
        status, _ = self.call("khonkaen", "/api/khaeng-settings/auto-apply", {"enabled": False, "recorder_name": "สมมติ"})
        self.assertEqual(status, 200)
        s = self.setting()
        self.assertEqual((s["auto_apply_enabled"], s["auto_apply_changed_by"]), (False, "สมมติ"))
        self.assertTrue(s["auto_apply_changed_at"])
        self.assertEqual(s["initial_confirmed_at"], before["initial_confirmed_at"])
        self.call("superuser", "/api/khaeng-settings/auto-apply", {"enabled": True, "recorder_name": "สมมติ", "acting_khaeng": "ขอนแก่น"})
        self.assertTrue(self.setting()["auto_apply_enabled"])

    def test_who_may_not(self) -> None:
        url = "/api/khaeng-settings/auto-apply"
        self.assertEqual(self.call("hq", url, {"enabled": False, "recorder_name": "ก"})[0], 403)
        self.assertEqual(self.call("khonkaen", url, {"enabled": False, "recorder_name": "ก", "khaeng": "ลำชี"})[0], 403)
        self.assertEqual(self.call("khonkaen", url, {"enabled": "ปิด", "recorder_name": "ก"})[0], 400)
        self.assertEqual(self.call("khonkaen", url, {"enabled": False})[0], 400)
        self.assertTrue(self.setting()["auto_apply_enabled"])

    def test_khaeng_without_a_station_registry_goes_to_the_queue(self) -> None:
        srv._process_line_webhook_events(self.ctx, [{
            "type": "message", "webhookEventId": "w1", "timestamp": 1797555600000, "source": {"groupId": "Cfake", "userId": "Ufake"},
            "message": {"type": "text", "id": "w1", "text": "แจ้งซ่อม แขวงขอนแก่น\nประแจ 21\nสถานี สมมติ\nอาการ สั่งกลับไม่ได้"}}], force_can_ask=True)
        boot = self.call("khonkaen", "/api/bootstrap")[1]
        [p] = [p for p in boot["proposals"] if p["proposal_kind"] == "repair_item"]
        self.assertIn("ไม่มีทะเบียนสถานี", p["proposed_payload_json"])
        self.assertEqual(boot["stations"], [])
        self.assertEqual(boot["open_repair_items"], [])

    def test_confirm_through_the_api_with_picked_item(self) -> None:
        def line(n: int, text: str) -> None:
            srv._process_line_webhook_events(self.ctx, [{
                "type": "message", "webhookEventId": f"g{n}", "timestamp": 1797555600000 + n * 60000, "source": {"groupId": "Cfake", "userId": "Ufake"},
                "message": {"type": "text", "id": f"g{n}", "text": text}}], force_can_ask=False)
        for n, t in enumerate(("แจ้งซ่อม แขวงขอนแก่น กม.537+279.35\nรายการ ไฟวาบดวงซ้ายไม่ติด",
                               "แจ้งซ่อม แขวงขอนแก่น กม.537+279.35\nรายการ ป้ายเตือนเอียง",
                               "แจ้งใช้ได้ แขวงขอนแก่น กม.537+279.35")):
            line(n, t)
        boot = self.call("khonkaen", "/api/bootstrap")[1]
        self.assertEqual([i["item_no"] for i in boot["open_repair_items"]], [1, 2])
        [p] = [p for p in boot["proposals"] if p["proposal_kind"] == "repair_item"]
        url = f"/api/proposals/{p['id']}/review"
        self.assertEqual(self.call("khonkaen", url, {"action": "confirm", "recorder_name": "ก"})[0], 400)
        self.assertEqual(self.call("khonkaen", url, {"action": "confirm", "recorder_name": "ก", "edits": {"item_no": 2}})[0], 200)
        left = self.call("khonkaen", "/api/bootstrap")[1]["open_repair_items"]
        self.assertEqual([i["item_no"] for i in left], [1])


class TestOldDatabase(unittest.TestCase):
    def test_upgrade_keeps_data(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = pathlib.Path(tmp.name) / "old.db"
        seeded_test_db.copy_to(db)
        conn = sqlite3.connect(db)
        gid = conn.execute("SELECT id FROM gate LIMIT 1").fetchone()[0]
        conn.execute("INSERT INTO repair_item (gate_id, item_no, item_text, opened_at) VALUES (?, 1, 'สมมติ', '2026-12-01')", (gid,))
        conn.execute("UPDATE khaeng_setting SET auto_apply_enabled = 0")
        conn.execute("DROP TABLE IF EXISTS repair_repeat")
        for col in ("auto_apply_changed_by", "auto_apply_changed_at", "auto_apply_changed_account"):
            if col in {r[1] for r in conn.execute("PRAGMA table_info(khaeng_setting)")}:
                conn.execute(f"ALTER TABLE khaeng_setting DROP COLUMN {col}")
        conn.commit()
        settings = conn.execute("SELECT * FROM khaeng_setting").fetchall()
        for _ in range(2):
            init_db.migrate_db(conn)
        self.assertEqual([tuple(r)[:len(settings[0])] for r in conn.execute("SELECT * FROM khaeng_setting")], [tuple(r) for r in settings])
        self.assertIn("auto_apply_changed_by", {r[1] for r in conn.execute("PRAGMA table_info(khaeng_setting)")})
        self.assertEqual(conn.execute("SELECT item_text, status FROM repair_item").fetchall(), [("สมมติ", "open")])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM repair_repeat").fetchone()[0], 0)
        conn.close()


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""ทดสอบข้อความ LINE ของอุปกรณ์อื่นนอกจากเครื่องกั้น (ประแจ สัญญาณ แทร็ค) ที่ลงเป็นข้อรอซ่อมของสถานีในแอปแขวง

ข้อความทั้งหมดแต่งขึ้นเองตามแพทเทิร์น ไม่ได้คัดลอกข้อความจริง และใช้ userId/groupId ปลอม (ADR-0001)
ทะเบียนสถานีมาจาก data/registry_ayutthaya_stations.json (แผ่น Stations ของแอปแขวง)
"""

from __future__ import annotations

import datetime as dt
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import basket as bsk
import build_ayutthaya_proto as bap
import line_pattern as lp
import server as srv

GROUP = "Cfake-group-st01"
USER = "Ufake-user-st01"

OPEN_SWITCH = (
    "แจ้งเสีย แขวงอยุธยา\n"
    "ประแจ 21\n"
    "สถานี บ้านม้า\n"
    "อาการ สั่งกลับไม่ได้\n"
    "โทรเลข บม.03 ลว.18 ธ.ค.69 08.10 น."
)
CLOSE_SWITCH = (
    "แจ้งคืนดี ประแจ 21\n"
    "สถานี บ้านม้า\n"
    "การซ่อม ปรับตั้งก้านประแจ\n"
    "โทรเลข บม.04 ลว.18 ธ.ค.69 10.40 น."
)
SIGNAL_BY_TON = "แจ้งเสีย ตอนลพบุรี\nเสาสัญญาณ ไฟเขียวไม่ติด"
TRACK_UNKNOWN_ABBR = "แจ้งเสีย แขวงอยุธยา\nแทร็ค 12BT\nสถานี ซซ.\nอาการเสีย แทร็คแดง"


class TestEquipmentParse(unittest.TestCase):
    def test_equipment_line_with_station_line(self) -> None:
        r = lp.parse_report(OPEN_SWITCH, ["อยุธยา"])
        self.assertEqual(r["kind"], "open_fault")
        self.assertEqual(r["asset"], {"equipment": "ประแจ", "ref": "21", "station_text": "บ้านม้า", "ton_text": None})
        self.assertEqual(r["fields"]["symptom"], "สั่งกลับไม่ได้")
        self.assertEqual(r["unparsed"], [])

    def test_ref_with_station_abbreviation_is_split(self) -> None:
        r = lp.parse_report("แจ้งเสีย แขวงอยุธยา\nประแจ 101อย.\nอาการ สั่งกลับไม่ได้", ["อยุธยา"])
        self.assertEqual(r["asset"]["ref"], "101")
        self.assertEqual(r["asset"]["station_text"], "อย.")

    def test_equipment_on_first_line_and_close_synonym(self) -> None:
        r = lp.parse_report(CLOSE_SWITCH, [])
        self.assertEqual(r["kind"], "close")
        self.assertEqual(r["asset"]["equipment"], "ประแจ")
        self.assertEqual(r["asset"]["ref"], "21")
        self.assertEqual(r["fields"]["repair_detail"], "ปรับตั้งก้านประแจ")

    def test_signal_line_keeps_rest_as_symptom_and_reads_ton(self) -> None:
        r = lp.parse_report(SIGNAL_BY_TON, [])
        self.assertEqual(r["asset"], {"equipment": "สัญญาณ", "ref": None, "station_text": None, "ton_text": "ลพบุรี"})
        self.assertEqual(r["fields"]["symptom"], "ไฟเขียวไม่ติด")

    def test_symptom_label_variant_and_track(self) -> None:
        r = lp.parse_report(TRACK_UNKNOWN_ABBR, ["อยุธยา"])
        self.assertEqual(r["asset"]["equipment"], "แทร็ค")
        self.assertEqual(r["asset"]["ref"], "12BT")
        self.assertEqual(r["fields"]["symptom"], "แทร็คแดง")

    def test_gate_message_has_no_asset(self) -> None:
        r = lp.parse_report("แจ้งเสีย แขวงอยุธยา กม.70+578.25\nอาการ คานลงแล้วไม่ขึ้น", ["อยุธยา"])
        self.assertIsNone(r["asset"])

    def test_station_equipment_needs_no_gate_choices(self) -> None:
        r = lp.parse_report(OPEN_SWITCH, ["อยุธยา"])
        self.assertEqual(lp.missing_fields(r), [])


class StationCase(unittest.TestCase):
    """ฐานทดสอบอยุธยา (มีทะเบียนสถานี) กับตัวช่วยส่งข้อความ กดปุ่ม และยกเลิกข้อความ"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(self._tmp.name)
        bap.init_ayutthaya_proto_db(tmp / "proto.db")
        self.ctx = srv.AppContext(
            root=ROOT, data_dir=tmp, db_path=tmp / "proto.db", images_dir=tmp / "img", sql_path=None,
            channel_secret="st-secret", is_proto=True, basket_webhook_url="",
            line_sender=lambda rt, msgs, to: "captured",
        )
        self.n = 0
        self.t0 = dt.datetime(2026, 12, 18, 8, 0, tzinfo=dt.timezone(dt.timedelta(hours=7)))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _event(self, extra: dict) -> list[dict]:
        self.n += 1
        ts = int((self.t0 + dt.timedelta(minutes=self.n)).timestamp() * 1000)
        ev = {"webhookEventId": f"st-ev-{self.n}", "replyToken": f"rt-{self.n}", "timestamp": ts,
              "source": {"type": "group", "groupId": GROUP, "userId": USER}, **extra}
        res = srv._process_line_webhook_events(self.ctx, [ev], force_can_ask=True)
        return [m for _rt, msgs, _to in res["outbox"] for m in msgs]

    def send(self, text: str) -> list[dict]:
        return self._event({"type": "message", "message": {"type": "text", "id": f"st-m-{self.n + 1}", "text": text}})

    def tap(self, key: str, index: int) -> list[dict]:
        ask = self.q("SELECT id FROM line_ask WHERE status = 'asking' ORDER BY id DESC LIMIT 1")[0]
        return self._event({"type": "postback", "postback": {"data": lp.postback_data(ask["id"], key, index)}})

    def unsend(self, message_id: str) -> None:
        self._event({"type": "unsend", "unsend": {"messageId": message_id}})

    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        conn = self.ctx.connect()
        try:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]
        finally:
            conn.close()

    def basket(self) -> list[dict]:
        return self.q("SELECT * FROM app_basket ORDER BY id")


class TestStationItemsFlow(StationCase):
    def test_open_then_close_switch_reaches_basket_as_station_rows(self) -> None:
        reply = self.send(OPEN_SWITCH)
        self.assertIn("บ้านม้า", reply[0]["text"])
        rows = self.basket()
        self.assertEqual(len(rows), 1)
        b = rows[0]
        self.assertEqual((b["action"], b["level"], b["point_kind"], b["point_id"], b["item_ref"]),
                         ("open", "top", "station", "sg-ay-2", "#1"))
        self.assertEqual(b["text_body"], "ประแจ 21 สั่งกลับไม่ได้")
        self.assertEqual((b["tg1_from"], b["tg1_no"]), ("บม.", "03"))
        values = bsk.basket_row_to_sheet_values(b)
        self.assertEqual(values[4], "sg-ay-2")
        self.assertEqual(values[30], "station")

        self.send(CLOSE_SWITCH)
        item = self.q("SELECT * FROM station_item")[0]
        self.assertEqual((item["status"], item["repair_detail"]), ("closed", "ปรับตั้งก้านประแจ"))
        close = self.basket()[1]
        self.assertEqual((close["action"], close["point_id"], close["item_ref"]), ("close", "sg-ay-2", "#1"))
        self.assertEqual((close["tg2_from"], close["tg2_no"]), ("บม.", "04"))
        self.assertEqual(close["repair_detail"], "ปรับตั้งก้านประแจ")

    def test_ton_without_khaeng_asks_station_within_that_ton(self) -> None:
        reply = self.send(SIGNAL_BY_TON)
        quick = reply[0]["quickReply"]["items"]
        ton_count = len(self.q("SELECT 1 FROM station WHERE ton = 'ลพบุรี'"))
        self.assertEqual(len(quick), ton_count)
        self.assertFalse(self.basket())
        self.tap("station", 0)
        b = self.basket()[0]
        self.assertEqual(b["point_kind"], "station")
        self.assertEqual(b["khaeng"], "อยุธยา")
        picked = self.q("SELECT station_id FROM station WHERE name = ?", (quick[0]["action"]["label"],))
        self.assertEqual(b["point_id"], picked[0]["station_id"])
        self.assertEqual(b["text_body"], "สัญญาณ ไฟเขียวไม่ติด")

    def test_unknown_abbreviation_asks_ton_then_station(self) -> None:
        reply = self.send(TRACK_UNKNOWN_ABBR)
        labels = [i["action"]["label"] for i in reply[0]["quickReply"]["items"]]
        self.assertEqual(sorted(labels), sorted({r["ton"] for r in self.q("SELECT ton FROM station")}))
        reply = self.tap("ton", labels.index("อยุธยา"))
        self.assertEqual(len(reply[0]["quickReply"]["items"]), len(self.q("SELECT 1 FROM station WHERE ton = 'อยุธยา'")))
        self.tap("station", 0)
        b = self.basket()[0]
        self.assertTrue(b["point_id"].startswith("sg-ay-"))
        self.assertEqual(b["text_body"], "แทร็ค 12BT แทร็คแดง")

    def test_abbreviation_never_matches_part_of_a_name(self) -> None:
        # "บพ." อยู่กลางชื่อ "มาบพระจันทร์" แต่ตัวย่อต้องตรงช่อง abbr เท่านั้น ไม่อย่างนั้นต้องถาม
        reply = self.send("แจ้งเสีย แขวงอยุธยา\nประแจ 7บพ.\nอาการ สั่งกลับไม่ได้")
        self.assertIn("quickReply", reply[0])
        self.assertFalse(self.basket())

    def test_partial_name_offers_only_matching_stations(self) -> None:
        reply = self.send("แจ้งเสีย แขวงอยุธยา\nสัญญาณ 3\nสถานี ลพบุรี\nอาการ ไฟแดงไม่ติด")
        labels = sorted(i["action"]["label"] for i in reply[0]["quickReply"]["items"])
        self.assertEqual(labels, ["ลพบุรี 1", "ลพบุรี 2"])

    def test_seeding_again_keeps_items_and_adds_no_duplicates(self) -> None:
        self.send(OPEN_SWITCH)
        conn = self.ctx.connect()
        try:
            with conn:
                bap.seed_stations(conn)
        finally:
            conn.close()
        self.assertEqual(len(self.q("SELECT 1 FROM station")), 29)
        self.assertEqual(self.q("SELECT status FROM station_item")[0]["status"], "open")

    def test_unsend_withdraws_station_item(self) -> None:
        self.send(OPEN_SWITCH)
        self.unsend("st-m-1")
        self.assertEqual(self.q("SELECT status FROM station_item")[0]["status"], "withdrawn")
        last = self.basket()[-1]
        self.assertEqual((last["action"], last["point_kind"], last["point_id"]), ("withdraw", "station", "sg-ay-2"))


if __name__ == "__main__":
    unittest.main()

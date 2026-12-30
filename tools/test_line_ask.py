#!/usr/bin/env python3
"""ทดสอบการถามกลับพร้อมปุ่ม (Quick Reply + postback) ของข้อความ LINE แพทเทิร์นใหม่

ใช้ข้อมูลสมมติทั้งหมด (userId/groupId ปลอม) ตาม ADR-0001
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import line_pattern as lp
import seeded_test_db
import server as srv

TZ = dt.timezone(dt.timedelta(hours=7))
GROUP = "Cfake-group-0001"
USER = "Ufake-user-0001"
OTHER_USER = "Ufake-user-0002"
FULL = (
    "แจ้งเสีย แขวงขอนแก่น กม.537+279.35\n"
    "อาการ คานลงแล้วไม่ขึ้น\n"
    "สภาพ ใช้ไม่ได้\n"
    "จัดคนเฝ้า จัดแล้ว\n"
    "โทรเลข อง.95 ลว.14 ธ.ค.69 06.20 น."
)


class TestLinePatternParse(unittest.TestCase):
    def test_reads_prefix_km_khaeng_and_fields(self) -> None:
        r = lp.parse_report(FULL, ["ขอนแก่น"])
        self.assertEqual(r["kind"], "open_fault")
        self.assertEqual(r["khaeng_text"], "ขอนแก่น")
        self.assertEqual(r["raw_km"], "537+279.35")
        self.assertEqual(r["fields"]["usability"], "ใช้ไม่ได้")
        self.assertEqual(r["fields"]["watchkeeper"], "จัดแล้ว")
        self.assertEqual(lp.missing_fields(r), [])

    def test_choice_aliases_map_to_context_terms(self) -> None:
        self.assertEqual(lp.normalize_choice("usability", "ใช้ได้"), "ใช้งานได้ปกติ")
        self.assertEqual(lp.normalize_choice("usability", "ใช้ได้ บางส่วน"), "ใช้ได้บางส่วน")
        self.assertEqual(lp.normalize_choice("watchkeeper", "ยังไม่จัด"), "ยังไม่จัด")

    def test_theft_extras_are_not_required(self) -> None:
        r = lp.parse_report(
            "แจ้งใช้ได้ กม.537+279.35\nสาเหตุ โจรกรรม\nโทรเลข อง.97 ลว.14 ธ.ค.69 15.30 น.", ["ขอนแก่น"]
        )
        self.assertEqual(lp.missing_fields(r, {"has_open_fault": True}), [])

    def test_close_asks_which_item_only_when_ambiguous(self) -> None:
        r = lp.parse_report("แจ้งใช้ได้ กม.537+279.35", ["ขอนแก่น"])
        one = {"has_open_fault": False, "open_repair_items": [{"ref": 2, "text": "ไฟวาบ"}]}
        self.assertEqual(lp.close_target(r, one), 2)
        two = {"has_open_fault": True, "open_repair_items": [{"ref": 2, "text": "ไฟวาบ"}]}
        self.assertIsNone(lp.close_target(r, two))

    def test_followup_must_be_fully_readable(self) -> None:
        self.assertEqual(lp.parse_followup("จัดแล้ว", [])["fields"], {"watchkeeper": "จัดแล้ว"})
        self.assertIsNone(lp.parse_followup("ขอบคุณครับ", []))
        self.assertIsNone(lp.parse_followup(FULL, ["ขอนแก่น"]))


class TestLineAskWebhook(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(self._tmp.name)
        self.secret = "ask-channel-secret"
        self.sent: list[tuple[str | None, list[dict], str | None]] = []
        seeded_test_db.copy_to(tmp / "ask.db")
        self.ctx = srv.AppContext(
            root=ROOT,
            db_path=tmp / "ask.db",
            images_dir=tmp / "images",
            sql_path=None,
            channel_secret=self.secret,
            internal_secret="ask-internal",
            line_sender=lambda rt, msgs, to: self.sent.append((rt, msgs, to)) or "captured",
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(self.ctx))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.t0 = dt.datetime(2026, 12, 14, 6, 30, tzinfo=TZ)
        self.n = 0

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self._tmp.cleanup()

    # ---- ตัวช่วย ----
    def _post(self, events: list[dict]) -> dict:
        raw = json.dumps({"events": events}, ensure_ascii=False).encode("utf-8")
        sig = base64.b64encode(hmac.new(self.secret.encode(), raw, hashlib.sha256).digest()).decode()
        req = urllib.request.Request(
            f"{self.base}/webhook/line", data=raw, method="POST",
            headers={"Content-Type": "application/json", "X-Line-Signature": sig},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _event(self, kind: str, minutes: float, user: str = USER, ev_id: str | None = None, **extra) -> dict:
        self.n += 1
        ts = int((self.t0 + dt.timedelta(minutes=minutes)).timestamp() * 1000)
        ev = {
            "type": kind,
            "webhookEventId": ev_id or f"ev-{self.n}",
            "replyToken": f"rt-{self.n}",
            "timestamp": ts,
            "source": {"type": "group", "groupId": GROUP, "userId": user},
        }
        ev.update(extra)
        return ev

    def text(self, body: str, minutes: float = 0, user: str = USER) -> dict:
        return self._post([self._event("message", minutes, user, message={"type": "text", "id": f"m{self.n + 1}", "text": body})])

    def tap(self, label: str, minutes: float = 0, user: str = USER, ev_id: str | None = None) -> dict:
        """กดปุ่มตามชื่อในคำถามล่าสุดที่บอตส่ง"""
        items = self.sent[-1][1][0]["quickReply"]["items"]
        data = next(i["action"]["data"] for i in items if i["action"]["label"] == label)
        return self._post([self._event("postback", minutes, user, ev_id=ev_id, postback={"data": data})])

    def last_text(self) -> str:
        return self.sent[-1][1][0]["text"]

    def last_buttons(self) -> list[str]:
        return [i["action"]["label"] for i in self.sent[-1][1][0].get("quickReply", {}).get("items", [])]

    def proposals(self) -> list[dict]:
        conn = self.ctx.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM proposal WHERE line_message_id IN (SELECT id FROM line_message WHERE group_id = ?) ORDER BY id",
                (GROUP,),
            ).fetchall()
            return [{**dict(r), "payload": json.loads(r["proposed_payload_json"])} for r in rows]
        finally:
            conn.close()

    # ---- กรณี ----
    def test_complete_message_needs_no_question(self) -> None:
        self.text(FULL)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("บันทึกแล้ว", self.last_text())
        self.assertEqual(self.sent[-1][0], "rt-1")
        p = self.proposals()
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["status"], "auto_applied")
        self.assertEqual(p[0]["payload"]["watchkeeper_status"], "จัดแล้ว")

    def test_missing_watchkeeper_is_one_tap(self) -> None:
        self.text(FULL.replace("จัดคนเฝ้า จัดแล้ว\n", ""))
        self.assertEqual(self.last_buttons(), ["จัดแล้ว", "ยังไม่จัด", "จัดไม่ได้", "ไม่ต้องจัด"])
        self.assertEqual(self.proposals(), [])
        self.tap("ยังไม่จัด", minutes=1)
        self.assertIn("บันทึกแล้ว", self.last_text())
        self.assertEqual(self.proposals()[0]["payload"]["watchkeeper_status"], "ยังไม่จัด")

    def test_unknown_khaeng_offers_khaeng_near_km(self) -> None:
        self.text(FULL.replace("แจ้งเสีย แขวงขอนแก่น", "แจ้งเสีย"))
        self.assertEqual(self.last_buttons(), ["ขอนแก่น"])
        self.tap("ขอนแก่น", minutes=1)
        self.assertIn("บันทึกแล้ว", self.last_text())
        conn = self.ctx.connect()
        try:
            row = conn.execute("SELECT khaeng_name, khaeng_status FROM line_message WHERE group_id = ?", (GROUP,)).fetchone()
        finally:
            conn.close()
        self.assertEqual(tuple(row), ("ขอนแก่น", "resolved"))

    def test_typed_answer_fills_text_field(self) -> None:
        self.text(FULL.replace("อาการ คานลงแล้วไม่ขึ้น\n", ""))
        self.assertIn("ขาดอาการ", self.last_text())
        self.assertEqual(self.last_buttons(), [])
        self.text("อาการ คานลงแล้วไม่ขึ้น", minutes=2)
        self.assertIn("บันทึกแล้ว", self.last_text())
        self.assertEqual(self.proposals()[0]["payload"]["symptom"], "คานลงแล้วไม่ขึ้น")

    def test_chat_from_another_member_is_not_taken_as_answer(self) -> None:
        self.text(FULL.replace("อาการ คานลงแล้วไม่ขึ้น\n", ""))
        n = len(self.sent)
        self.text("อาการ คานลงแล้วไม่ขึ้น", minutes=1, user=OTHER_USER)
        self.assertEqual(len(self.sent), n)
        self.assertEqual(self.proposals(), [])

    def test_other_users_tap_and_replayed_tap_are_ignored(self) -> None:
        self.text(FULL.replace("จัดคนเฝ้า จัดแล้ว\n", ""))
        n = len(self.sent)
        self.tap("จัดแล้ว", minutes=1, user=OTHER_USER)
        self.assertEqual(len(self.sent), n)
        self.tap("จัดแล้ว", minutes=1, ev_id="tap-1")
        n = len(self.sent)
        self._post([self._event("postback", 1, ev_id="tap-1", postback={"data": "r=1&k=watchkeeper&i=0"})])
        self.assertEqual(len(self.sent), n)
        self.assertEqual(len(self.proposals()), 1)

    def test_unsend_cancels_pending_question(self) -> None:
        self.text(FULL.replace("จัดคนเฝ้า จัดแล้ว\n", ""))
        self._post([self._event("unsend", 1, unsend={"messageId": "m1"})])
        self.tap("จัดแล้ว", minutes=2)
        self.assertIn("หมดอายุ", self.last_text())
        self.assertEqual(self.proposals(), [])

    def test_unanswered_question_is_saved_with_the_missing_field_unknown(self) -> None:
        self.text(FULL.replace("จัดคนเฝ้า จัดแล้ว\n", ""))
        self.text("สวัสดีครับ", minutes=srv.ASK_TTL_MINUTES + 1)
        p = self.proposals()
        self.assertEqual(len(p), 1)
        # รู้เครื่องและชัดว่าเสีย ไม่ต้องรอคน ช่องที่ขาดเป็นยังไม่ระบุ (issue #61)
        self.assertEqual((p[0]["status"], json.loads(p[0]["proposed_payload_json"])["watchkeeper_status"]), ("auto_applied", "ยังไม่ระบุ"))


class TestLineAskWithoutToken(unittest.TestCase):
    """ยังไม่ใส่ LINE_CHANNEL_ACCESS_TOKEN: ทำแบบเดิม ข้อความไม่ครบเป็นข้อเสนอรอคนตรวจทันที ไม่ค้างรอคำตอบ"""

    def test_incomplete_message_is_saved_without_asking(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        saved = srv.os.environ.pop("LINE_CHANNEL_ACCESS_TOKEN", None)
        self.addCleanup(lambda: saved is not None and srv.os.environ.__setitem__("LINE_CHANNEL_ACCESS_TOKEN", saved))
        ctx = srv.AppContext(root=ROOT, db_path=pathlib.Path(tmp.name) / "t.db", images_dir=pathlib.Path(tmp.name) / "i",
                             sql_path=None, channel_secret="s", internal_secret="i")
        self.assertFalse(ctx.can_ask_back())
        conn = ctx.connect()
        try:
            cur = conn.execute(
                "INSERT INTO line_message (group_id, sender_user_id, message_kind, raw_text, received_at) VALUES (?, ?, 'incident', 'x', ?)",
                (GROUP, USER, "2026-12-14T06:30:00+07:00"),
            )
            report = lp.parse_report(FULL.replace("จัดคนเฝ้า จัดแล้ว\n", ""), ["ขอนแก่น"])
            res = srv._advance_ask(conn, ask_id=None, line_message_id=int(cur.lastrowid), report=report, group_id=GROUP,
                                   sender_user_id=USER, received_at="2026-12-14T06:30:00+07:00", can_ask=ctx.can_ask_back())
            self.assertIsNone(res["message"])
            self.assertEqual([p["status"] for p in res["created"]], ["auto_applied"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM line_ask").fetchone()[0], 0)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()

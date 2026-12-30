#!/usr/bin/env python3
"""วันที่ที่ไม่มีในปฏิทิน (เช่น 31 พ.ย.) ต้องรอคนตรวจ และไม่กระทบข้อความอื่น (issue #50)

ใช้ข้อความ ไอดีผู้ส่ง และไอดีกลุ่มจำลองทั้งหมด ตาม ADR-0001
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import pathlib
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.request
from typing import Any
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import build_ayutthaya_proto as bap
import line_pattern as lp
import parse_line_report as plr
import server as srv

TZ = dt.timezone(dt.timedelta(hours=7))
GROUP = "Cfake-group-date"
USER = "Ufake-user-date"
T0 = dt.datetime(2026, 12, 14, 6, 30, tzinfo=TZ)
KM = "537+279.35"
BAD = "31 พ.ย. 69"
FULL = (
    f"แจ้งเสีย แขวงขอนแก่น กม.{KM}\n"
    "อาการ คานลงแล้วไม่ขึ้น\n"
    "สภาพ ใช้ไม่ได้\n"
    "จัดคนเฝ้า จัดแล้ว\n"
    "โทรเลข อง.95 ลว.14 ธ.ค.69 06.20 น."
)
FULL_BAD = FULL.replace("14 ธ.ค.69", "31 พ.ย.69")
FULL_OTHER = FULL.replace(KM, "539+715.50").replace("อง.95", "อง.96")


class TestDateReaders(unittest.TestCase):
    def test_impossible_dates_are_unreadable_not_guessed(self) -> None:
        for raw in (BAD, "31พ.ย.69", "29 ก.พ. 2570", "2026-11-31", "2569-11-31", "0 พ.ย. 69"):
            with self.subTest(raw=raw):
                self.assertIsNone(srv.parse_date_to_iso(raw))
                self.assertIsNone(plr.date_to_iso(raw))
                self.assertTrue(plr.is_impossible_date(raw))
        self.assertIsNone(srv.parse_date_to_iso("31/11/2569"))
        self.assertTrue(plr.is_impossible_date("31/11/2569"))

    def test_real_dates_and_unknown_formats_are_not_flagged(self) -> None:
        self.assertEqual(srv.parse_date_to_iso("29 ก.พ. 71"), "2028-02-29")
        self.assertEqual(plr.date_to_iso("30 พ.ย. 69"), "2026-11-30")
        for raw in ("30 พ.ย. 69", "", None, "05/012558", "2558"):
            with self.subTest(raw=raw):
                self.assertFalse(plr.is_impossible_date(raw))


class DbCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._seed = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._seed.cleanup)
        cls.seed_db = pathlib.Path(cls._seed.name) / "seed.db"
        srv.AppContext(root=ROOT, db_path=cls.seed_db, images_dir=pathlib.Path(cls._seed.name) / "i")

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = pathlib.Path(tmp.name)
        self.db_path = self.data_dir / "khonkaen.db"
        shutil.copyfile(self.seed_db, self.db_path)
        self.ctx = self.open_ctx()
        self.n = 0

    def open_ctx(self) -> srv.AppContext:
        return srv.AppContext(
            root=ROOT, data_dir=self.data_dir, channel_secret="s", internal_secret="i", channel_access_token="",
            basket_webhook_url="", line_sender=lambda *_a: "captured",
        )

    def event(self, text: str, minutes: float = 0) -> dict[str, Any]:
        self.n += 1
        return {
            "type": "message", "webhookEventId": f"ev-{self.n}", "replyToken": f"rt-{self.n}",
            "timestamp": int((T0 + dt.timedelta(minutes=minutes)).timestamp() * 1000),
            "source": {"type": "group", "groupId": GROUP, "userId": USER},
            "message": {"type": "text", "id": f"m{self.n}", "text": text},
        }

    def send(self, *events: dict[str, Any], can_ask: bool = False) -> dict[str, Any]:
        return srv._process_line_webhook_events(self.ctx, list(events), force_can_ask=can_ask)

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        conn = self.ctx.connect()
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        conn = self.ctx.connect()
        try:
            cur = conn.execute(sql, params)
            conn.commit()
            return int(cur.lastrowid or 0)
        finally:
            conn.close()

    def proposals(self) -> list[dict[str, Any]]:
        rows = self.query(
            "SELECT p.*, m.raw_text FROM proposal p JOIN line_message m ON m.id = p.line_message_id"
            " WHERE m.group_id = ? OR m.sender_user_id = ? ORDER BY p.id", (GROUP, USER))
        return [{**r, "payload": json.loads(r["proposed_payload_json"])} for r in rows]

    def review(self, pid: int, edits: dict[str, Any] | None = None) -> dict[str, Any]:
        conn = self.ctx.connect()
        try:
            out = srv._apply_proposal_review(
                conn, pid, action="confirm", actor="ผู้ทดสอบ", account_username="khonkaen",
                session_khaeng="ขอนแก่น", edits=edits)
            conn.commit()
            return out
        finally:
            conn.close()

    def confirmations(self) -> list[dict[str, Any]]:
        return self.query("SELECT * FROM daily_confirmation WHERE khaeng = 'ขอนแก่น' AND line_message_id IS NOT NULL")


class TestIncomingText(DbCase):
    def test_bad_date_waits_with_reason_and_rest_of_batch_is_saved(self) -> None:
        res = self.send(self.event(FULL_BAD), self.event(FULL_OTHER))
        self.assertEqual(res["stored"], 2)
        bad, good = self.proposals()
        self.assertEqual(bad["status"], "pending")
        self.assertEqual(bad["raw_text"], FULL_BAD)
        self.assertEqual(bad["payload"]["reported_at"], BAD)
        self.assertIn("อ่านวันที่ไม่ได้", bad["payload"]["review_reason"])
        self.assertIn(BAD, bad["payload"]["review_reason"])
        self.assertEqual(good["status"], "auto_applied")
        self.assertNotIn("review_reason", good["payload"])

    def test_free_text_incident_with_bad_date_waits(self) -> None:
        text = f"แจ้งเหตุเครื่องกั้นชำรุด แขวงขอนแก่น กม.{KM} คานลงแล้วไม่ขึ้น โทรเลข อง.95 ลว.31 พ.ย. 69"
        self.assertEqual(srv.classify_line_text(text), "incident")
        self.send(self.event(text), self.event(FULL_OTHER))
        bad, good = self.proposals()
        self.assertEqual((bad["status"], good["status"]), ("pending", "auto_applied"))
        self.assertIn("อ่านวันที่ไม่ได้", bad["payload"]["review_reason"])

    def test_corrected_resend_is_not_blocked_by_waiting_one(self) -> None:
        self.send(self.event(FULL_BAD))
        self.send(self.event(FULL, 5))
        self.assertEqual([p["status"] for p in self.proposals()], ["pending", "auto_applied"])

    def test_bad_date_on_open_fault_is_kept_even_when_nothing_else_changed(self) -> None:
        self.send(self.event(FULL))
        self.send(self.event(f"รายงานเครื่องกั้นชำรุด แขวงขอนแก่น ประจำวันที่ 15 ธ.ค. 69\n1) กม.{KM} คานลงแล้วไม่ขึ้น โทรเลข อง.95 ลว.31 พ.ย. 69 รอดำเนินการ", 60))
        last = self.proposals()[-1]
        self.assertEqual((last["proposal_kind"], last["status"]), ("fault_progress", "pending"))
        self.assertIn("อ่านวันที่ไม่ได้", last["payload"]["review_reason"])

    def test_daily_report_with_bad_date_does_not_confirm_another_day(self) -> None:
        text = f"รายงานเครื่องกั้นชำรุด แขวงขอนแก่น ประจำวันที่ {BAD}\n1) กม.{KM} คานลงแล้วไม่ขึ้น โทรเลข อง.95 รอดำเนินการ"
        self.send(self.event(text), self.event(FULL_OTHER))
        bad, good = self.proposals()
        self.assertEqual((bad["status"], good["status"]), ("pending", "auto_applied"))
        self.assertEqual(self.confirmations(), [])
        note = self.query("SELECT khaeng_note FROM line_message WHERE line_message_id = 'm1'")[0]["khaeng_note"]
        self.assertIn("อ่านวันที่ไม่ได้", note)
        self.review(bad["id"], {"reported_at": "2026-11-30"})
        self.assertEqual(self.confirmations(), [])


    def test_pasted_daily_report_with_bad_date_gets_the_reason_too(self) -> None:
        conn = self.ctx.connect()
        try:
            text = f"รายงานเครื่องกั้นชำรุด แขวงขอนแก่น ประจำวันที่ {BAD}"
            mid = conn.execute(
                "INSERT INTO line_message (message_kind, raw_text, received_at, khaeng_name) VALUES ('daily_report', ?, ?, 'ขอนแก่น')",
                (text, T0.isoformat())).lastrowid
            srv.ingest_daily_report_into_db(conn, mid, text, khaeng_name="ขอนแก่น", received_at=T0.isoformat())
            note = conn.execute("SELECT khaeng_note FROM line_message WHERE id = ?", (mid,)).fetchone()[0]
        finally:
            conn.close()
        self.assertIn("อ่านวันที่ไม่ได้", note or "")


class TestReview(DbCase):
    def test_person_must_supply_the_date_before_confirming(self) -> None:
        self.send(self.event(FULL_BAD))
        pid = self.proposals()[0]["id"]
        with self.assertRaises(srv._ApiError) as err:
            self.review(pid)
        self.assertEqual(err.exception.status, 400)
        self.assertIn("อ่านวันที่ไม่ได้", err.exception.message)
        self.assertEqual(self.query("SELECT 1 FROM fault WHERE source_proposal_id = ?", (pid,)), [])
        self.review(pid, {"reported_at": "2026-11-30"})
        rows = self.query("SELECT reported_at FROM fault WHERE source_proposal_id = ?", (pid,))
        self.assertEqual(rows, [{"reported_at": "2026-11-30"}])

    def test_close_with_bad_date_waits_and_asks_only_for_cancel_date(self) -> None:
        self.send(self.event(FULL))
        self.send(self.event(f"แจ้งใช้ได้ แขวงขอนแก่น กม.{KM}\nการซ่อม เปลี่ยนมอเตอร์\nโทรเลข อง.97 ลว.31 พ.ย.69 15.30 น.", 60))
        close = self.proposals()[-1]
        self.assertEqual((close["proposal_kind"], close["status"]), ("fault_progress", "pending"))
        conn = self.ctx.connect()
        try:
            boot = srv.build_bootstrap_payload(conn)
        finally:
            conn.close()
        shown = next(p for p in boot["proposals"] if p["id"] == close["id"])
        self.assertEqual(shown["unreadable_dates"], {"cancelled_at": BAD})
        self.review(close["id"], {"cancelled_at": "2026-12-14"})
        self.assertEqual(self.query("SELECT cancelled_at FROM fault WHERE id = ?", (close["fault_id"],)), [{"cancelled_at": "2026-12-14"}])

    def test_registry_open_date_warning_survives_impossible_date(self) -> None:
        gate = self.query("SELECT * FROM gate WHERE km = ?", (KM,))[0]
        self.execute("UPDATE gate SET date_warning = 'อ่านไม่ออก' WHERE id = ?", (gate["id"],))
        conn = self.ctx.connect()
        try:
            row = conn.execute("SELECT * FROM gate WHERE id = ?", (gate["id"],)).fetchone()
            srv._apply_gate_field_update(
                conn, gate_row=row, field_name="open_date", new_val="31 พ.ย. 2569", change_kind="manual_edit",
                actor="ผู้ทดสอบ", account_username=None, ts=srv.now_iso(), source_date="2026-12-14", source_label="ทดสอบ", reason="ทดสอบ")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.query("SELECT date_warning FROM gate WHERE id = ?", (gate["id"],)), [{"date_warning": "อ่านไม่ออก"}])


class TestIncomingImage(DbCase):
    def ingest(self, ocr: dict[str, Any], key: str = "img-1") -> dict[str, Any]:
        conn = self.ctx.connect()
        try:
            out = srv.ingest_line_image_into_db(conn, self.ctx.images_dir, {
                "messageId": key, "webhookEventId": f"ev-{key}", "senderUserId": USER,
                "receivedAt": T0.isoformat(), "ocrStatus": "done", "ocrResult": ocr})
            conn.commit()
            return out
        finally:
            conn.close()

    def test_bad_fault_date_is_kept_for_review_and_other_item_is_applied(self) -> None:
        item = {"km": KM, "symptom": "คานลงแล้วไม่ขึ้น", "repair_status": "รอดำเนินการ", "telegram": "อง.95", "fault_date": BAD}
        res = self.ingest({
            "image_category": "daily_report", "khaeng_name": "ขอนแก่น", "report_date": "14 ธ.ค. 69",
            "open_fault_items": [item, {**item, "km": "539+715.50", "telegram": "อง.96", "fault_date": "14 ธ.ค. 69"}]})
        self.assertTrue(res["ok"])
        bad, good = self.proposals()
        self.assertEqual((bad["status"], good["status"]), ("pending", "auto_applied"))
        self.assertIn("อ่านวันที่ไม่ได้", bad["payload"]["review_reason"])
        self.assertEqual([c["confirm_date"] for c in self.confirmations()], ["2026-12-14"])

    def test_bad_report_date_keeps_image_and_does_not_confirm_received_day(self) -> None:
        res = self.ingest({"image_category": "daily_report", "khaeng_name": "ขอนแก่น", "report_date": "31/11/2569"})
        img = self.query("SELECT * FROM line_image WHERE id = ?", (res["line_image"]["id"],))[0]
        self.assertEqual(img["report_date"], "31/11/2569")
        self.assertIn("อ่านวันที่ไม่ได้", img["khaeng_note"])
        self.assertIn("อ่านวันที่ไม่ได้", res["line_image"]["khaeng_note"])
        self.assertEqual(self.confirmations(), [])

    def test_resolved_item_with_bad_close_date_is_kept_for_review(self) -> None:
        self.ingest({
            "image_category": "daily_report", "khaeng_name": "ขอนแก่น", "report_date": "14 ธ.ค. 69",
            "resolved_items": [{"km": KM, "symptom_or_cause": "คานลงแล้วไม่ขึ้น", "open_telegram": "อง.95", "open_date": "13 ธ.ค. 69",
                                "close_telegram": "อง.97", "close_date": BAD}]})
        prop = self.proposals()[0]
        self.assertEqual(prop["status"], "pending")
        self.assertIn("อ่านวันที่ไม่ได้", prop["payload"]["review_reason"])


class TestStuckAsks(DbCase):
    """แถวถามกลับที่ค้างอยู่ในฐานตั้งแต่ก่อนแก้"""

    def add_ask(self, report_json: str, text: str, khaeng: str | None = "ขอนแก่น") -> int:
        self.n += 1
        mid = self.execute(
            "INSERT INTO line_message (line_message_id, group_id, sender_user_id, message_kind, raw_text, received_at, khaeng_name, khaeng_status)"
            " VALUES (?, ?, ?, 'incident', ?, ?, ?, ?)",
            (f"old{self.n}", GROUP, USER, text, T0.isoformat(), khaeng, "resolved" if khaeng else "unknown"))
        return self.execute(
            "INSERT INTO line_ask (line_message_id, group_id, sender_user_id, report_json, status, created_at, updated_at, expires_at)"
            " VALUES (?, ?, ?, ?, 'asking', ?, ?, ?)",
            (mid, GROUP, USER, report_json, T0.isoformat(), T0.isoformat(), (T0 + dt.timedelta(minutes=15)).isoformat()))

    def add_text_ask(self, text: str) -> int:
        text = text.replace("จัดคนเฝ้า จัดแล้ว\n", "")
        return self.add_ask(json.dumps({**lp.parse_report(text, ["ขอนแก่น"]), "raw_text": text}, ensure_ascii=False), text)

    def statuses(self) -> list[str]:
        return [r["status"] for r in self.query("SELECT status FROM line_ask ORDER BY id")]

    def expire(self) -> str:
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            self.ctx._last_cleanup_ts = 0.0
            self.ctx.maybe_cleanup_expired_images()
        return log.getvalue()

    def test_bad_date_row_becomes_pending_with_reason(self) -> None:
        self.add_text_ask(FULL_BAD)
        self.add_text_ask(FULL_OTHER)
        self.expire()
        self.assertEqual(self.statuses(), ["expired", "expired"])
        bad, other = self.proposals()
        # หมดเวลาถามแล้ว: ข้อความที่ชัดบันทึกเลย (issue #61) ที่อ่านวันที่ไม่ได้ยังรอคน
        self.assertEqual((bad["status"], other["status"]), ("pending", "auto_applied"))
        self.assertIn("อ่านวันที่ไม่ได้", bad["payload"]["review_reason"])

    def test_broken_row_goes_to_review_and_does_not_block_others(self) -> None:
        self.add_ask("{เสีย", "ข้อความจำลอง ก")
        self.add_ask('{"kind": "open_fault", "fields": "ผิดชนิด", "khaeng_text": "ขอนแก่น", "raw_km": "537+279.35"}', "ข้อความจำลอง ข")
        self.add_text_ask(FULL_OTHER)
        log = self.expire()
        self.assertEqual(self.statuses(), ["failed", "failed", "expired"])
        self.assertIn("line_ask", log)
        self.assertNotIn("ข้อความจำลอง", log)
        a, b, ok = self.proposals()
        for p, text in ((a, "ข้อความจำลอง ก"), (b, "ข้อความจำลอง ข")):
            self.assertEqual((p["status"], p["raw_text"], p["khaeng_name"]), ("pending", text, "ขอนแก่น"))
            self.assertIn("บันทึกเองไม่สำเร็จ", p["payload"]["review_reason"])
        self.assertEqual(ok["status"], "auto_applied")
        self.expire()
        self.assertEqual(len(self.proposals()), 3)

    def test_broken_row_without_khaeng_is_noted_in_unknown_queue(self) -> None:
        self.add_ask("{เสีย", "ข้อความจำลอง ค", khaeng=None)
        self.expire()
        row = self.query("SELECT khaeng_status, khaeng_note FROM line_message WHERE group_id = ?", (GROUP,))[0]
        self.assertEqual(row["khaeng_status"], "unknown")
        self.assertIn("บันทึกเองไม่สำเร็จ", row["khaeng_note"])

    def test_row_is_retried_when_it_cannot_even_be_marked(self) -> None:
        self.add_ask("{เสีย", "ข้อความจำลอง ง")
        self.add_text_ask(FULL_OTHER)
        with mock.patch.object(srv, "_queue_failed_ask", side_effect=sqlite3.OperationalError("locked")):
            log = self.expire()
        self.assertEqual(self.statuses(), ["asking", "expired"])
        self.assertIn("line_ask", log)

    def test_new_message_is_saved_while_broken_row_is_waiting(self) -> None:
        self.add_ask("{เสีย", "ข้อความจำลอง จ")
        with contextlib.redirect_stderr(io.StringIO()):
            self.send(self.event(FULL_OTHER, 60))
        self.assertIn("auto_applied", [p["status"] for p in self.proposals()])

    def test_server_starts_with_stuck_rows(self) -> None:
        self.add_text_ask(FULL_BAD.replace(KM, "497+029.00"))  # เครื่องนี้มีเหตุเปิดค้างในข้อมูลตั้งต้น
        self.add_ask("{เสีย", "ข้อความจำลอง ฉ")
        started = threading.Event()
        servers: list[Any] = []

        class Recorder(srv.ThreadingHTTPServer):
            def __init__(self, *a: Any, **k: Any) -> None:
                super().__init__(*a, **k)
                servers.append(self)
                started.set()

        errors: list[BaseException] = []

        def run() -> None:
            try:
                srv.serve(port=0, data_dir=self.data_dir)
            except BaseException as exc:  # ส่งต่อให้เทสต์หลักรายงาน
                errors.append(exc)
                started.set()

        with mock.patch.object(srv, "ThreadingHTTPServer", Recorder), mock.patch.object(srv, "_load_runtime_env"), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            th = threading.Thread(target=run, daemon=True)
            th.start()
            self.assertTrue(started.wait(30))
            self.assertEqual(errors, [])
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{servers[0].server_address[1]}/api/health", timeout=10) as r:
                    self.assertEqual(r.status, 200)
            finally:
                servers[0].shutdown()
                th.join(10)
        self.assertEqual(self.statuses(), ["expired", "failed"])


class TestStation(unittest.TestCase):
    def test_bad_telegram_date_is_written_as_reason_in_basket(self) -> None:
        tel, date, reason = srv._telegram_parts("บม.03 ลว.31 พ.ย.69")
        self.assertEqual((tel, date), ("บม.03", None))
        self.assertIn(BAD, reason)
        self.assertEqual(srv._telegram_parts("บม.03 ลว.18 ธ.ค.69")[1:], ("2026-12-18", ""))

    def test_station_message_with_bad_date_is_saved_with_reason(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = pathlib.Path(tmp.name)
        bap.init_ayutthaya_proto_db(d / "p.db")
        ctx = srv.AppContext(root=ROOT, data_dir=d, db_path=d / "p.db", images_dir=d / "i", channel_secret="s",
                             is_proto=True, basket_webhook_url="", line_sender=lambda *_a: "captured")
        text = "แจ้งเสีย แขวงอยุธยา\nประแจ 21\nสถานี บ้านม้า\nอาการ สั่งกลับไม่ได้\nโทรเลข บม.03 ลว.31 พ.ย.69"
        res = srv._process_line_webhook_events(ctx, [{
            "type": "message", "webhookEventId": "st1", "timestamp": int(T0.timestamp() * 1000),
            "source": {"groupId": GROUP, "userId": USER}, "message": {"type": "text", "id": "st1", "text": text}}], force_can_ask=True)
        self.assertIn("อ่านวันที่ไม่ได้", res["outbox"][0][1][0]["text"])
        conn = ctx.connect()
        try:
            row = conn.execute("SELECT tg1_no, tg1_date, note FROM app_basket").fetchone()
        finally:
            conn.close()
        self.assertEqual((row["tg1_no"], row["tg1_date"]), ("03", None))
        self.assertIn(BAD, row["note"])


if __name__ == "__main__":
    unittest.main()

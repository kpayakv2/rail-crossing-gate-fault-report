#!/usr/bin/env python3
"""ชุดทดสอบโปรโตไทป์ สสญ.อย. (LINE ถามกลับ + การ์ด Flex + ฐานทดสอบอยุธยา + ตะกร้าส่งแอปแขวง + Webhook ชีต)"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http import HTTPStatus
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import basket as bsk
import build_ayutthaya_proto as bap
import line_pattern as lp
import seeded_test_db
import server as srv

TZ = dt.timezone(dt.timedelta(hours=7))
GROUP = "Cfake-proto-group"
USER = "Ufake-proto-user"


class TestBasketAndFlexHelpers(unittest.TestCase):
    def test_split_telegram_and_parse_damage(self) -> None:
        self.assertEqual(bsk.split_telegram("อง.91"), ("อง.", "91"))
        self.assertEqual(bsk.split_telegram("มสน.พท. 02"), ("มสน.พท.", "02"))
        self.assertEqual(bsk.split_telegram("อง.91 ลว.14 ธ.ค.69"), ("อง.", "91"))
        self.assertEqual(bsk.split_telegram("—"), ("", ""))
        self.assertEqual(bsk.split_telegram("แก้ไขแล้วในวันเดียว"), ("", ""))

        self.assertEqual(bsk.parse_damage("8,500 บาท"), ("มี", "8,500"))
        self.assertEqual(bsk.parse_damage("ไม่มีความเสียหาย"), ("ไม่มี", ""))
        self.assertEqual(bsk.parse_damage("ไม่มีข้อมูล"), ("", ""))
        self.assertEqual(bsk.parse_damage(""), ("", ""))

    def test_build_repair_text_orders_fields_and_stays_one_line(self) -> None:
        row = {
            "text_body": "คานลงแล้วไม่ขึ้น\nไฟวาบไม่ติด",
            "usability": "ใช้ไม่ได้",
            "watchkeeper": "จัดแล้ว",
            "repair_status": "รออะไหล่",
            "cause": "ระบบไฟฟ้า",
            "note": "รอฟิวส์ชุดควบคุม",
        }
        text = bsk.build_repair_text(row)
        self.assertEqual(
            text,
            "คานลงแล้วไม่ขึ้น ไฟวาบไม่ติด | สภาพการใช้งาน: ใช้ไม่ได้ | จัดคนเฝ้า: จัดแล้ว"
            " | สถานะงานซ่อม: รออะไหล่ | สาเหตุ: ระบบไฟฟ้า | หมายเหตุ: รอฟิวส์ชุดควบคุม",
        )
        self.assertNotIn("\n", text)
        self.assertEqual(bsk.build_repair_text({}), "")
        self.assertEqual(bsk.build_repair_text({"cause": "ระบบไฟฟ้า"}), "สาเหตุ: ระบบไฟฟ้า")

    def test_build_repair_text_cuts_at_field_boundary_with_ellipsis(self) -> None:
        row = {"text_body": "ก" * 250, "usability": "ใช้ไม่ได้", "note": "ข" * 100}
        text = bsk.build_repair_text(row)
        self.assertLessEqual(len(text), bsk.REPAIR_TEXT_MAX)
        self.assertTrue(text.endswith("…"))
        self.assertIn("สภาพการใช้งาน: ใช้ไม่ได้", text)
        self.assertNotIn("หมายเหตุ", text)
        # ข้อความหลักยาวเกินเอง ตัดที่ตัวอักษรสุดท้ายที่พอดี
        only = bsk.build_repair_text({"text_body": "ก" * 400})
        self.assertEqual(len(only), bsk.REPAIR_TEXT_MAX)
        self.assertTrue(only.endswith("…"))

    def test_basket_sheet_headers_end_with_repair_text_then_point_kind(self) -> None:
        self.assertEqual(len(bsk.BASKET_SHEET_HEADERS), 31)
        self.assertEqual(bsk.BASKET_SHEET_HEADERS[29:], ["RepairText", "PointKind"])
        values = bsk.basket_row_to_sheet_values({"text_body": "คานลงแล้วไม่ขึ้น", "usability": "ใช้ไม่ได้"})
        self.assertEqual(len(values), 31)
        self.assertEqual(values[29], "คานลงแล้วไม่ขึ้น | สภาพการใช้งาน: ใช้ไม่ได้")
        self.assertEqual(values[30], "barrier")

    def test_summary_flex_message_structure(self) -> None:
        report = lp.parse_report(
            "แจ้งเสีย แขวงอยุธยา กม.70+578.25\nอาการ คานลงแล้วไม่ขึ้น\nสภาพ ใช้ไม่ได้\nจัดคนเฝ้า จัดแล้ว",
            ["อยุธยา"],
        )
        msg = lp.summary_flex_message(
            report,
            {"khaeng": "อยุธยา", "gate_label": "ก.1 กม.070+578.25 บ้านโพ - อยุธยา"},
            applied=True,
            result="บันทึกแล้ว: เปิดเหตุขัดข้อง",
        )
        self.assertEqual(msg["type"], "flex")
        self.assertIn("บันทึกแล้ว", msg["altText"])
        bubble = msg["contents"]
        self.assertEqual(bubble["type"], "bubble")
        self.assertEqual(bubble["header"]["backgroundColor"], "#1B365D")
        self.assertTrue(len(bubble["body"]["contents"]) >= 3)
        # ไม่ส่ง URL มา = ไม่มีปุ่มดูในเว็บ (การ์ดแบบเดิม)
        self.assertNotIn("button", [c["type"] for c in bubble["footer"]["contents"]])

    def test_add_view_button_to_flex_summary(self) -> None:
        report = lp.parse_report("แจ้งซ่อม แขวงอยุธยา กม.70+578.25\nรายการ ไฟวาบดวงซ้ายไม่ติด", ["อยุธยา"])
        msg = lp.summary_flex_message(report, {"khaeng": "อยุธยา"}, result="บันทึกแล้ว: ข้อรอซ่อม #1")
        out = lp.add_view_button(msg, "https://gate.example/proto/m/7-abc")
        buttons = [c for c in out["contents"]["footer"]["contents"] if c["type"] == "button"]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0]["action"], {"type": "uri", "label": "ดูในเว็บ", "uri": "https://gate.example/proto/m/7-abc"})
        # ข้อความธรรมดา (ไม่ใช่การ์ด) ไม่ถูกแตะ
        text_msg = {"type": "text", "text": "ปุ่มนี้หมดอายุแล้ว"}
        self.assertEqual(lp.add_view_button(text_msg, "https://gate.example/x"), text_msg)

    def test_push_pending_basket_to_webhook_success_and_failure(self) -> None:
        received: list[dict] = []
        fail_mode = [False]

        class MockSheetHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length)
                if fail_mode[0]:
                    self.send_response(HTTPStatus.INTERNAL_SERVER_ERROR)
                    self.end_headers()
                    self.wfile.write(b'{"ok": false}')
                    return
                received.append(json.loads(raw.decode("utf-8")))
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok": true}')

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), MockSheetHandler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{httpd.server_address[1]}/exec"
            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = pathlib.Path(tmpdir) / "ay.db"
                bap.init_ayutthaya_proto_db(db_path)
                import sqlite3

                conn = sqlite3.connect(db_path)
                conn.row_factory = sqlite3.Row
                try:
                    gid = conn.execute("SELECT id FROM gate WHERE khaeng = 'อยุธยา' LIMIT 1").fetchone()[0]
                    row = bsk.enqueue_basket(
                        conn,
                        khaeng="อยุธยา",
                        action="open",
                        level="top",
                        gate_id=gid,
                        item_ref="F1",
                        text_body="คานลงแล้วไม่ขึ้น",
                        tg1_raw="อง.91",
                        tg1_date="2026-12-14",
                    )
                    self.assertEqual(len(bsk.basket_row_to_sheet_values(row)), 31)
                    conn.commit()

                    res_ok = bsk.push_pending_basket_to_webhook(conn, url, "sec-1")
                    self.assertEqual(res_ok, {"attempted": 1, "synced": 1, "failed": 0})
                    self.assertEqual(len(received), 1)
                    self.assertEqual(len(received[0]["headers"]), 31)
                    self.assertEqual(len(received[0]["rows"][0]), 31)
                    self.assertEqual(received[0]["rows"][0][29:], ["คานลงแล้วไม่ขึ้น", "barrier"])
                    self.assertEqual(received[0]["rows"][0][13], "อง.")
                    self.assertEqual(received[0]["rows"][0][14], "91")

                    fail_mode[0] = True
                    bsk.enqueue_basket(conn, khaeng="อยุธยา", action="progress", level="top", gate_id=gid, item_ref="F1")
                    conn.commit()
                    res_fail = bsk.push_pending_basket_to_webhook(conn, url, "sec-1")
                    self.assertEqual(res_fail, {"attempted": 1, "synced": 0, "failed": 1})
                    st = conn.execute("SELECT sheet_sync_status FROM app_basket ORDER BY id DESC LIMIT 1").fetchone()[0]
                    self.assertEqual(st, "failed")

                    # ชีตกลับมาใช้ได้ -> แถวที่พลาดต้องถูกส่งซ้ำ (ชีตกันซ้ำด้วย BasketID อยู่แล้ว)
                    fail_mode[0] = False
                    res_retry = bsk.push_pending_basket_to_webhook(conn, url, "sec-1")
                    self.assertEqual(res_retry, {"attempted": 1, "synced": 1, "failed": 0})
                    st = conn.execute("SELECT sheet_sync_status, error_text FROM app_basket ORDER BY id DESC LIMIT 1").fetchone()
                    self.assertEqual((st[0], st[1]), ("synced", None))
                finally:
                    conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            t.join(timeout=3)


class TestPrototypeEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(self._tmp.name)
        self.prod_secret = "prod-secret"
        self.proto_secret = "proto-secret"
        self.proto_sent: list[tuple[str | None, list[dict], str | None]] = []

        proto_db = tmp / "proto" / "ayutthaya_proto.db"
        bap.init_ayutthaya_proto_db(proto_db)
        self.proto_ctx = srv.AppContext(
            root=ROOT,
            data_dir=tmp / "proto",
            db_path=proto_db,
            images_dir=tmp / "proto" / "images",
            sql_path=None,
            channel_secret=self.proto_secret,
            internal_secret="internal-test",
            allow_reset=True,
            line_sender=lambda rt, msgs, to: self.proto_sent.append((rt, msgs, to)) or "captured",
            use_flex=True,
            is_proto=True,
        )
        (tmp / "prod").mkdir()
        seeded_test_db.copy_to(tmp / "prod" / "khonkaen.db")
        self.prod_ctx = srv.AppContext(
            root=ROOT,
            data_dir=tmp / "prod",
            db_path=tmp / "prod" / "khonkaen.db",
            images_dir=tmp / "prod" / "images",
            sql_path=None,
            channel_secret=self.prod_secret,
            internal_secret="internal-test",
            proto_ctx=self.proto_ctx,
        )
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(self.prod_ctx))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.t0 = dt.datetime(2026, 12, 16, 8, 0, tzinfo=TZ)
        self.n = 0

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self._tmp.cleanup()

    def _post_proto_webhook(self, events: list[dict]) -> dict:
        raw = json.dumps({"events": events}, ensure_ascii=False).encode("utf-8")
        sig = base64.b64encode(hmac.new(self.proto_secret.encode(), raw, hashlib.sha256).digest()).decode()
        req = urllib.request.Request(
            f"{self.base}/webhook/line-proto",
            data=raw,
            method="POST",
            headers={"Content-Type": "application/json", "X-Line-Signature": sig},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _ev(self, kind: str, minutes: float, **extra) -> dict:
        self.n += 1
        ts = int((self.t0 + dt.timedelta(minutes=minutes)).timestamp() * 1000)
        ev = {
            "type": kind,
            "webhookEventId": f"pev-{self.n}",
            "replyToken": f"prt-{self.n}",
            "timestamp": ts,
            "source": {"type": "group", "groupId": GROUP, "userId": USER},
        }
        ev.update(extra)
        return ev

    def _send_text(self, text: str, minutes: float = 0) -> tuple[str, dict]:
        mid = f"pm-{self.n + 1}"
        res = self._post_proto_webhook([self._ev("message", minutes, message={"type": "text", "id": mid, "text": text})])
        return mid, res

    def _tap(self, label: str, minutes: float = 0) -> dict:
        items = self.proto_sent[-1][1][0]["quickReply"]["items"]
        data = next(i["action"]["data"] for i in items if i["action"]["label"] == label)
        return self._post_proto_webhook([self._ev("postback", minutes, postback={"data": data})])

    def test_full_ayutthaya_proto_flow_isolated_from_prod(self) -> None:
        # ฐานผลิตเริ่มต้นมี 9 เหตุขัดข้อง (เปิด 6 + ปิด 3 ของขอนแก่น)
        conn_prod = self.prod_ctx.connect()
        try:
            prod_faults_before = conn_prod.execute("SELECT COUNT(*) FROM fault").fetchone()[0]
        finally:
            conn_prod.close()

        # 1) แจ้งเสีย กม.70+578.25 (ขาดจัดคนเฝ้า + ไม่มีโทรเลข) -> บอตถาม Quick Reply -> กดปุ่ม -> ตอบการ์ด Flex
        self._send_text("แจ้งเสีย แขวงอยุธยา กม.70+578.25\nอาการ คานลงแล้วไม่ขึ้น\nสภาพ ใช้ไม่ได้", minutes=0)
        self.assertEqual(self.proto_sent[-1][1][0]["type"], "text")
        self.assertIn("จัดแล้ว", [i["action"]["label"] for i in self.proto_sent[-1][1][0]["quickReply"]["items"]])

        self._tap("จัดแล้ว", minutes=1)
        flex_reply = self.proto_sent[-1][1][0]
        self.assertEqual(flex_reply["type"], "flex")
        self.assertEqual(flex_reply["contents"]["header"]["backgroundColor"], "#1B365D")

        # ข้อความยังไม่ครบโทรเลข -> รอคนตรวจบนเว็บ ยังไม่เข้าตะกร้า (เฉพาะยืนยันแล้วถึงเข้าตะกร้า)
        conn = self.proto_ctx.connect()
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM app_basket").fetchone()[0], 0)
            pending_prop = conn.execute("SELECT id FROM proposal WHERE status = 'pending'").fetchone()
            self.assertIsNotNone(pending_prop)
            # คนแขวงยืนยันข้อเสนอในโปรโตไทป์ -> เปิดเหตุขัดข้อง + เข้าตะกร้า 1 แถว
            srv._apply_proposal_review(
                conn,
                pending_prop["id"],
                action="confirm",
                actor="เจ้าหน้าที่อยุธยา",
                account_username="ayutthaya",
                session_khaeng="อยุธยา",
            )
            conn.commit()
            b1 = conn.execute("SELECT * FROM app_basket ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual((b1["action"], b1["level"], b1["point_id"]), ("open", "top", None),
                             "ทะเบียนร่างไม่มี PointID ต้องเว้นว่าง ห้ามใช้ กม. แทน")
        finally:
            conn.close()

        # 2) ความคืบหน้า + โทรเลขแจ้งขัดข้อง -> นำเข้าอัตโนมัติ -> ตะกร้า action=progress + โทรเลขแยกส่วน
        self._send_text("ความคืบหน้า แขวงอยุธยา กม.70+578.25\nโทรเลข อง.91 ลว.14 ธ.ค.69 06.40 น.\nสถานะ รออะไหล่", minutes=5)
        self.assertEqual(self.proto_sent[-1][1][0]["type"], "flex")

        # 3) แจ้งใช้ได้ + โทรเลขยกเลิก + การซ่อม + แก้ไขโดย + ความเสียหาย -> ปิดเหตุ + เก็บ fixed_by/damage_amount + ตะกร้า action=close
        self._send_text(
            "แจ้งใช้ได้ แขวงอยุธยา กม.70+578.25\nโทรเลข อง.95 ลว.14 ธ.ค.69 11.20 น.\nการซ่อม เปลี่ยนฟิวส์\nแก้ไขโดย นายสมชาย\nความเสียหาย 2,500 บาท",
            minutes=10,
        )
        self.assertEqual(self.proto_sent[-1][1][0]["type"], "flex")

        # 4) แจ้งซ่อม (#1) -> ปิด (#1) -> ยกเลิกข้อความ (#2)
        self._send_text("แจ้งซ่อม แขวงอยุธยา กม.70+578.25\nรายการ ไฟวาบดวงซ้ายไม่ติด", minutes=15)
        self.assertIn("#1", self.proto_sent[-1][1][0]["altText"])
        self._send_text("แจ้งใช้ได้ แขวงอยุธยา กม.70+578.25 #1\nการซ่อม เปลี่ยนหลอด", minutes=20)
        self.assertIn("#1", self.proto_sent[-1][1][0]["altText"])
        mid2, _ = self._send_text("แจ้งซ่อม แขวงอยุธยา กม.70+578.25\nรายการ ป้ายเตือนเอียง", minutes=25)
        self._post_proto_webhook([self._ev("unsend", 26, unsend={"messageId": mid2})])

        conn = self.proto_ctx.connect()
        try:
            f_row = conn.execute("SELECT * FROM fault ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual(f_row["report_telegram"], "อง.91")
            self.assertEqual(f_row["cancel_telegram"], "อง.95")
            self.assertEqual(f_row["fixed_by"], "นายสมชาย")
            self.assertEqual(f_row["has_damage"], "มี")
            self.assertEqual(f_row["damage_amount"], "2,500")

            baskets = [dict(r) for r in conn.execute("SELECT * FROM app_basket ORDER BY id").fetchall()]
            self.assertEqual(
                [(b["action"], b["level"], b["item_ref"]) for b in baskets],
                [
                    ("open", "top", "F1"),
                    ("progress", "top", "F1"),
                    ("close", "top", "F1"),
                    ("open", "n", "#1"),
                    ("close", "n", "#1"),
                    ("open", "n", "#2"),
                    ("withdraw", "n", "#2"),
                ],
            )
            self.assertEqual((baskets[2]["tg2_from"], baskets[2]["tg2_no"]), ("อง.", "95"))
        finally:
            conn.close()

        # ฐานผลิตขอนแก่นต้องไม่ถูกแตะเลยแม้แต่แถวเดียว
        conn_prod = self.prod_ctx.connect()
        try:
            self.assertEqual(conn_prod.execute("SELECT COUNT(*) FROM fault").fetchone()[0], prod_faults_before)
            self.assertEqual(conn_prod.execute("SELECT COUNT(*) FROM app_basket").fetchone()[0], 0)
        finally:
            conn_prod.close()

    def test_proto_query_param_route_dispatches_to_proto(self) -> None:
        raw = json.dumps({"events": []}, ensure_ascii=False).encode("utf-8")
        sig = base64.b64encode(hmac.new(self.proto_secret.encode(), raw, hashlib.sha256).digest()).decode()
        req = urllib.request.Request(
            f"{self.base}/webhook/line?proto=1",
            data=raw,
            method="POST",
            headers={"Content-Type": "application/json", "X-Line-Signature": sig},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(resp.status, 200)
            self.assertTrue(body["ok"])

    def _view_button_uri(self) -> str | None:
        footer = self.proto_sent[-1][1][0]["contents"]["footer"]["contents"]
        uris = [c["action"]["uri"] for c in footer if c["type"] == "button"]
        return uris[0] if uris else None

    def _get(self, path: str) -> tuple[int, str]:
        try:
            with urllib.request.urlopen(f"{self.base}{path}", timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def test_reply_does_not_wait_for_slow_sheet(self) -> None:
        sheet_done = threading.Event()
        release = threading.Event()

        class SlowSheet(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:
                pass

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                release.wait(10)
                body = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                sheet_done.set()

        sheet = ThreadingHTTPServer(("127.0.0.1", 0), SlowSheet)
        threading.Thread(target=sheet.serve_forever, daemon=True).start()
        self.addCleanup(sheet.server_close)
        self.addCleanup(sheet.shutdown)
        self.addCleanup(release.set)
        self.proto_ctx.basket_webhook_url = f"http://127.0.0.1:{sheet.server_address[1]}/"

        self._send_text("แจ้งซ่อม แขวงอยุธยา กม.70+578.25\nรายการ ไฟวาบดวงซ้ายไม่ติด", minutes=0)

        # ชีตยังค้างอยู่ แต่บอทตอบไปแล้ว และแถวยังรอส่ง
        self.assertEqual(len(self.proto_sent), 1)
        self.assertFalse(sheet_done.is_set())
        conn = self.proto_ctx.connect()
        try:
            self.assertEqual(
                [r[0] for r in conn.execute("SELECT sheet_sync_status FROM app_basket")], ["pending"]
            )
        finally:
            conn.close()

        release.set()
        self.assertTrue(sheet_done.wait(5))
        for _ in range(100):
            conn = self.proto_ctx.connect()
            try:
                status = [r[0] for r in conn.execute("SELECT sheet_sync_status FROM app_basket")]
            finally:
                conn.close()
            if status == ["synced"]:
                break
            threading.Event().wait(0.05)
        self.assertEqual(status, ["synced"])

    def test_complete_summary_card_links_to_per_message_page(self) -> None:
        self.proto_ctx.public_base_url = "https://gate.example/"
        self.proto_ctx.view_link_key = "view-key-test"
        self._send_text("แจ้งซ่อม แขวงอยุธยา กม.70+578.25\nรายการ ไฟวาบดวงซ้ายไม่ติด", minutes=0)
        uri = self._view_button_uri()
        self.assertIsNotNone(uri)
        self.assertTrue(uri.startswith("https://gate.example/proto/m/"), uri)
        path = uri[len("https://gate.example"):]

        # เปิดได้โดยไม่ต้องล็อกอิน แสดงเฉพาะข้อความนี้และผลของมัน ไม่เผย groupId/userId
        status, html = self._get(path)
        self.assertEqual(status, 200)
        self.assertIn("ไฟวาบดวงซ้ายไม่ติด", html)
        self.assertIn("ข้อรอซ่อม #1", html)
        self.assertNotIn(GROUP, html)
        self.assertNotIn(USER, html)

        # ข้อความอื่นไม่โผล่ในหน้านี้
        self._send_text("แจ้งซ่อม แขวงอยุธยา กม.70+578.25\nรายการ ป้ายเตือนเอียง", minutes=5)
        status, html = self._get(path)
        self.assertNotIn("ป้ายเตือนเอียง", html)

        # รหัสถูกแก้หรือเดาเลขข้อความ -> ไม่พบ
        msg_id = path.rsplit("/", 1)[1].split("-", 1)[0]
        self.assertEqual(self._get(path[:-2] + ("AA" if not path.endswith("AA") else "BB"))[0], 404)
        self.assertEqual(self._get(f"/proto/m/{msg_id}")[0], 404)
        self.assertEqual(self._get(f"/proto/m/{int(msg_id) + 1}-{path.rsplit('-', 1)[1]}")[0], 404)

    def test_no_view_button_without_public_base_url(self) -> None:
        with mock.patch.dict(os.environ, {"GATE_PUBLIC_BASE_URL": ""}):
            self.proto_ctx.public_base_url = None
            self._send_text("แจ้งซ่อม แขวงอยุธยา กม.70+578.25\nรายการ ไฟวาบดวงซ้ายไม่ติด", minutes=0)
            self.assertEqual(self.proto_sent[-1][1][0]["type"], "flex")
            self.assertIsNone(self._view_button_uri())

    def _post_json(self, path: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def _state(self) -> dict:
        return json.loads(self._get("/api/proto/state")[1])

    def _send_fault_without_telegram(self, km: str, minutes: float) -> None:
        self._send_text(
            f"แจ้งเสีย แขวงอยุธยา กม.{km}\nอาการ ไฟวาบไม่ติด\nสภาพการใช้งาน ใช้ได้\nจัดคนเฝ้า ยังไม่จัด",
            minutes=minutes,
        )

    def test_proto_state_lists_pending_proposals(self) -> None:
        self.assertEqual(self._state()["proposals"], [])
        self._send_fault_without_telegram("70+578.25", 0)
        props = self._state()["proposals"]
        self.assertEqual(len(props), 1)
        p = props[0]
        self.assertEqual((p["status"], p["proposal_kind"], p["khaeng_name"]), ("pending", "open_fault", "อยุธยา"))
        self.assertIsNone(p["point_id"])
        self.assertIn("ไฟวาบไม่ติด", p["raw_text"])
        # ต้องไม่เผย id กลุ่ม/ผู้ใช้ออกไปทางหน้านี้
        dumped = json.dumps(self._state(), ensure_ascii=False)
        self.assertNotIn(GROUP, dumped)
        self.assertNotIn(USER, dumped)

    def test_proto_confirm_proposal_opens_fault_and_queues_basket(self) -> None:
        self._send_fault_without_telegram("70+578.25", 0)
        pid = self._state()["proposals"][0]["id"]
        with mock.patch.object(self.proto_ctx, "schedule_basket_sync") as sched:
            status, body = self._post_json(f"/api/proto/proposals/{pid}/review", {"action": "confirm"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["proposal"]["status"], "confirmed")
        sched.assert_called_once()  # ยืนยันแล้วมีแถวตะกร้าใหม่ ต้องสั่งส่งเข้าชีต ไม่ต้องรอข้อความใหม่
        st = body["state"]
        self.assertEqual(len(st["app_basket"]), 1)
        self.assertEqual((st["app_basket"][0]["action"], st["app_basket"][0]["level"]), ("open", "top"))
        self.assertEqual(len([f for f in st["faults"] if f["cancel_telegram"] is None]), 1)
        # ยืนยันซ้ำ -> 409 ไม่เกิดเหตุซ้อน
        status, _ = self._post_json(f"/api/proto/proposals/{pid}/review", {"action": "confirm"})
        self.assertEqual(status, 409)
        self.assertEqual(len(self._state()["app_basket"]), 1)

    def test_proto_dismiss_proposal_creates_nothing(self) -> None:
        self._send_fault_without_telegram("70+578.25", 0)
        pid = self._state()["proposals"][0]["id"]
        status, body = self._post_json(
            f"/api/proto/proposals/{pid}/review", {"action": "dismiss", "review_note": "ข้อมูลทดสอบ"}
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["proposal"]["status"], "dismissed")
        self.assertEqual(body["state"]["app_basket"], [])
        self.assertEqual(body["state"]["faults"], [])

    def test_proto_review_rejects_bad_input_and_prod_proposals(self) -> None:
        self.assertEqual(self._post_json("/api/proto/proposals/999/review", {"action": "confirm"})[0], 404)
        self.assertEqual(self._post_json("/api/proto/proposals/1/review", {"action": "explode"})[0], 400)
        # ข้อเสนอของฐานจริงต้องไม่ถูกเรียกผ่านเส้นทางโปรโตไทป์ (และกลับกัน) -> แยกฐานกันชัด
        conn = self.prod_ctx.connect()
        try:
            prod_pending = conn.execute("SELECT COUNT(*) FROM proposal WHERE status = 'pending'").fetchone()[0]
        finally:
            conn.close()
        self._send_fault_without_telegram("70+578.25", 0)
        pid = self._state()["proposals"][0]["id"]
        self._post_json(f"/api/proto/proposals/{pid}/review", {"action": "confirm"})
        conn = self.prod_ctx.connect()
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM proposal WHERE status = 'pending'").fetchone()[0], prod_pending)
        finally:
            conn.close()

    def test_proto_basket_sync_endpoint_schedules_sync(self) -> None:
        with mock.patch.object(self.proto_ctx, "schedule_basket_sync") as sched:
            status, body = self._post_json("/api/proto/basket/sync", {})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        sched.assert_called_once()

    def test_proto_viewer_and_simulate_endpoints(self) -> None:
        with urllib.request.urlopen(f"{self.base}/proto", timeout=10) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("โปรโตไทป์ สสญ.อย.", html)

        with urllib.request.urlopen(f"{self.base}/api/proto/state", timeout=10) as resp:
            st = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(st["sheet_headers"]), 31)
            self.assertGreaterEqual(len(st["gates"]), 24)

        req = urllib.request.Request(
            f"{self.base}/api/proto/simulate",
            data=json.dumps({"kind": "text", "text": "แจ้งซ่อม แขวงอยุธยา กม.70+578.25\nรายการ ทดสอบหน้าเว็บ"}, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            sim = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(sim["ok"])
            self.assertEqual(sim["replies"][0]["type"], "flex")
            self.assertEqual(len(sim["state"]["app_basket"]), 1)

        req_reset = urllib.request.Request(f"{self.base}/api/proto/reset", data=b"{}", method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req_reset, timeout=10) as resp:
            rst = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(rst["ok"])
            self.assertEqual(rst["state"]["app_basket"], [])


if __name__ == "__main__":
    unittest.main()

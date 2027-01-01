#!/usr/bin/env python3
"""ชุดทดสอบสำหรับเซิร์ฟเวอร์ API และ LINE webhook (`tools/server.py`)"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import os
import pathlib
import re
import shutil
import subprocess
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

import import_khaengs as ik
import parse_line_report as plr
import server as srv


def sign_line(raw_bytes: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_bytes, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def _setup_test_passwords_and_login(
    ctx: srv.AppContext,
    base_url: str,
    usernames: tuple[str, ...] = ("khonkaen", "lamchi", "nakhonsawan", "lampang", "kaengkhoi", "hq", "superuser"),
    password: str = "TestPass!2026",
) -> dict[str, str]:
    conn = ctx.connect()
    try:
        for u in usernames:
            srv.set_account_password(conn, u, password)
        conn.commit()
    finally:
        conn.close()

    cookies: dict[str, str] = {}
    for u in usernames:
        req = urllib.request.Request(
            f"{base_url}/api/auth/login",
            data=json.dumps({"username": u, "password": password}).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            set_cookie = resp.headers.get("Set-Cookie", "")
            cookie_val = set_cookie.split(";", 1)[0].strip()
            cookies[u] = cookie_val
    return cookies


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmpdir.name)
        cls.db_path = tmp / "server_test.db"
        cls.images_dir = tmp / "images"
        cls.sql_path = tmp / "server_test.sql"
        cls.secret = "test-channel-secret-1234"
        cls.internal_secret = "test-internal-secret-5678"
        cls.ctx = srv.AppContext(
            root=ROOT,
            db_path=cls.db_path,
            images_dir=cls.images_dir,
            sql_path=cls.sql_path,
            channel_secret=cls.secret,
            internal_secret=cls.internal_secret,
            allow_reset=True,
        )
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(cls.ctx))
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookies = _setup_test_passwords_and_login(cls.ctx, cls.base_url)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)
        cls._tmpdir.cleanup()

    def refresh_auth(self) -> None:
        type(self).cookies = _setup_test_passwords_and_login(self.ctx, self.base_url)

    def reset_and_login(self) -> None:
        st, _ = self.request_json("POST", "/api/reset", {}, as_user="khonkaen")
        self.assertEqual(st, 200)
        self.refresh_auth()

    def request_json(
        self,
        method: str,
        path: str,
        body: dict | bytes | None = None,
        headers: dict[str, str] | None = None,
        as_user: str | None = "khonkaen",
    ) -> tuple[int, dict]:
        req_headers = dict(headers or {})
        if as_user and "Cookie" not in req_headers and not path.startswith("/webhook/") and not path.startswith("/api/internal/"):
            cookie = self.cookies.get(as_user)
            if cookie:
                req_headers["Cookie"] = cookie
        raw: bytes | None = None
        if isinstance(body, bytes):
            raw = body
        elif body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=raw,
            headers=req_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_01_static_index_and_bootstrap(self) -> None:
        with urllib.request.urlopen(f"{self.base_url}/", timeout=20) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("ระบบติดตามสถานะเครื่องกั้นถนน", html)

        st_unauth, _ = self.request_json("GET", "/api/bootstrap", as_user=None)
        self.assertEqual(st_unauth, 401)

        status, boot = self.request_json("GET", "/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertEqual(len(boot["units"]), 64)
        self.assertEqual(len(boot["gates"]), 180)
        self.assertEqual(len(boot["faults"]), 9)
        self.assertEqual(len(boot["proposals"]), 4)

        # กม.537+279.35 ต้องขึ้น flag เสียซ้ำ (3 ครั้งใน 23 วัน)
        gate_537 = next(g for g in boot["gates"] if g["km"] == "537+279.35")
        self.assertTrue(gate_537["is_repeat_fault"])
        self.assertEqual(gate_537["fault_count_in_30_days"], 3)

    def test_02_fault_lifecycle_open_conflict_progress_close(self) -> None:
        _, boot = self.request_json("GET", "/api/bootstrap")
        normal_gate = next(g for g in boot["gates"] if g["km"] == "537+279.35")

        # 1. เปิดเหตุขัดข้องใหม่
        st, res = self.request_json(
            "POST",
            "/api/faults",
            {
                "gate_id": normal_gate["id"],
                "report_telegram": "วป.99",
                "reported_at": "2026-11-20",
                "symptom": "คานลงช้า",
                "cause": "ระบบไฟฟ้า",
                "usability": "ใช้ได้บางส่วน",
                "watchkeeper_status": "ไม่ต้องจัด",
                "repair_status": "รอดำเนินการ",
                "recorder_name": "กาน (ทดสอบ)",
            },
        )
        self.assertEqual(st, 201)
        fid = res["fault"]["id"]

        # 2. เปิดซ้อนบนเครื่องเดิมต้องโดน 409
        st_dup, err_dup = self.request_json(
            "POST",
            "/api/faults",
            {
                "gate_id": normal_gate["id"],
                "report_telegram": "วป.100",
                "reported_at": "2026-11-21",
                "symptom": "ไฟวาบไม่ติด",
                "cause": "ระบบไฟฟ้า",
                "usability": "ใช้ได้บางส่วน",
                "watchkeeper_status": "ไม่ต้องจัด",
                "repair_status": "รอดำเนินการ",
                "recorder_name": "กาน (ทดสอบ)",
            },
        )
        self.assertEqual(st_dup, 409)
        self.assertIn("existing_fault_id", err_dup)

        # 3. บันทึกความคืบหน้า
        st_prog, res_prog = self.request_json(
            "POST",
            f"/api/faults/{fid}/progress",
            {"repair_status": "รออะไหล่", "note": "รอเปลี่ยนสายสัญญาณ", "recorder_name": "กาน (ทดสอบ)"},
        )
        self.assertEqual(st_prog, 200)
        self.assertEqual(res_prog["fault"]["repair_status"], "รออะไหล่")

        # 4. ปิดงานวันที่ก่อนวันแจ้งต้องถูกปฏิเสธ 400
        st_bad_close, _ = self.request_json(
            "POST",
            f"/api/faults/{fid}/close",
            {
                "cancel_telegram": "วป.101",
                "cancelled_at": "2026-11-19",
                "repair_detail": "แก้ไขแล้ว",
                "recorder_name": "กาน (ทดสอบ)",
            },
        )
        self.assertEqual(st_bad_close, 400)

        # 5. ปิดงานสำเร็จ -> สถานะเครื่องกลับเป็น ปกติ
        st_close, res_close = self.request_json(
            "POST",
            f"/api/faults/{fid}/close",
            {
                "cancel_telegram": "วป.101",
                "cancelled_at": "2026-11-22",
                "repair_detail": "เปลี่ยนสายสัญญาณเรียบร้อย",
                "recorder_name": "กาน (ทดสอบ)",
            },
        )
        self.assertEqual(st_close, 200)
        self.assertEqual(res_close["fault"]["spare_parts"], "ไม่มีข้อมูล")

        _, g_detail = self.request_json("GET", f"/api/gates/{normal_gate['id']}")
        self.assertEqual(g_detail["gate"]["gate_status"], "ปกติ")

    def test_03_confirm_registry_proposal_writes_history(self) -> None:
        _, props = self.request_json("GET", "/api/proposals?status=pending")
        p_status = next(p for p in props["proposals"] if p["registry_change_kind"] == "status_change")

        st, res = self.request_json(
            "POST",
            f"/api/proposals/{p_status['id']}/review",
            {"action": "confirm", "reviewed_by": "กาน"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(res["proposal"]["status"], "confirmed")

        _, g_detail = self.request_json("GET", f"/api/gates/{p_status['gate_id']}")
        self.assertEqual(g_detail["gate"]["gate_status"], "ไม่ได้ใช้งาน")
        self.assertEqual(len(g_detail["registry_history"]), 1)
        self.assertEqual(g_detail["registry_history"][0]["confirmed_by"], "กาน")

    def test_04_line_webhook_signature_and_unsend(self) -> None:
        payload = {
            "events": [
                {
                    "type": "message",
                    "webhookEventId": "ev-msg-001",
                    "timestamp": 1794225600000,
                    "source": {"type": "group", "groupId": "Ctest1", "userId": "Utest1"},
                    "message": {"id": "line-m-101", "type": "text", "text": "กม.539+715.50 คานลงช้า โทรเลข หพ.02"},
                },
                {
                    "type": "message",
                    "webhookEventId": "ev-msg-002",
                    "timestamp": 1794225605000,
                    "source": {"type": "group", "groupId": "Ctest1", "userId": "Utest1"},
                    "message": {"id": "line-m-102", "type": "text", "text": "สวัสดีครับ กินข้าวหรือยัง"},
                },
            ]
        }
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        # ลายเซ็นผิดต้องได้ 401
        st_bad, _ = self.request_json("POST", "/webhook/line", body=raw, headers={"X-Line-Signature": "wrong"})
        self.assertEqual(st_bad, 401)

        # ลายเซ็นถูกต้อง -> เก็บเฉพาะข้อความที่เกี่ยวกับเครื่องกั้น (1 ข้อความ, ไม่เก็บข้อความคุยเล่น)
        st_ok, res_ok = self.request_json(
            "POST",
            "/webhook/line",
            body=raw,
            headers={"X-Line-Signature": sign_line(raw, self.secret)},
        )
        self.assertEqual(st_ok, 200)
        self.assertEqual(res_ok["stored"], 1)

        # ทดสอบ Unsend -> ลบเนื้อหาข้อความเดิมออก
        unsend_payload = {
            "events": [
                {
                    "type": "unsend",
                    "webhookEventId": "ev-unsend-001",
                    "timestamp": 1794225610000,
                    "source": {"type": "group", "groupId": "Ctest1"},
                    "unsend": {"messageId": "line-m-101"},
                }
            ]
        }
        raw_unsend = json.dumps(unsend_payload, ensure_ascii=False).encode("utf-8")
        st_u, res_u = self.request_json(
            "POST",
            "/webhook/line",
            body=raw_unsend,
            headers={"X-Line-Signature": sign_line(raw_unsend, self.secret)},
        )
        self.assertEqual(st_u, 200)
        self.assertEqual(res_u["unsent"], 1)

        _, boot = self.request_json("GET", "/api/bootstrap")
        msg_101 = next(m for m in boot["line_messages"] if m["line_message_id"] == "line-m-101")
        self.assertEqual(msg_101["is_unsent"], 1)
        self.assertEqual(msg_101["raw_text"], "[ยกเลิกข้อความ]")

    def test_05_reset_endpoint_restores_seed_state(self) -> None:
        self.reset_and_login()

        _, boot = self.request_json("GET", "/api/bootstrap")
        self.assertEqual(len(boot["faults"]), 9)
        self.assertEqual(len(boot["registry_history"]), 0)
        self.assertEqual(len(boot["line_messages"]), 1)
        self.assertTrue(all(p["status"] == "pending" for p in boot["proposals"]))

    def test_06_external_construction_daily_confirmation_and_prototype_bindings(self) -> None:
        _, boot = self.request_json("GET", "/api/bootstrap")
        gate = next(g for g in boot["gates"] if g["km"] == "539+715.50")

        # 1. เปิดเหตุขัดข้องสาเหตุ งานก่อสร้างภายนอก + ผู้ก่อความเสียหาย
        st, res = self.request_json(
            "POST",
            "/api/faults",
            {
                "gate_id": gate["id"],
                "report_telegram": "หพ.99",
                "reported_at": "2026-11-09",
                "symptom": "คานลงช้า",
                "cause": "งานก่อสร้างภายนอก",
                "damage_party": "ผู้รับเหมางานถนน สัญญา ทล.12",
                "usability": "ใช้ได้บางส่วน",
                "watchkeeper_status": "ไม่ต้องจัด",
                "repair_status": "รอดำเนินการ",
                "recorder_name": "กาน (ทดสอบ)",
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(res["fault"]["damage_party"], "ผู้รับเหมางานถนน สัญญา ทล.12")
        fid = res["fault"]["id"]

        # 2. อัปเดตความคืบหน้าพร้อมโทรเลขที่เกี่ยวข้อง และทดสอบสถานะ แก้ไขแล้ว (ยังไม่ปิดงาน)
        st_p, res_p = self.request_json(
            "POST",
            f"/api/faults/{fid}/progress",
            {
                "repair_status": "รออะไหล่",
                "related_telegram": "หพ.100",
                "note": "ส่งเรื่องจัดซื้อจัดจ้าง",
                "recorder_name": "กาน (ทดสอบ)",
            },
        )
        self.assertEqual(st_p, 200)
        self.assertEqual(res_p["fault"]["repair_status"], "รออะไหล่")

        st_p2, res_p2 = self.request_json(
            "POST",
            f"/api/faults/{fid}/progress",
            {
                "repair_status": "แก้ไขแล้ว",
                "usability": "ใช้งานได้ปกติ",
                "watchkeeper_status": "ไม่ต้องจัด",
                "note": "แก้ไขหน้างานเสร็จแล้ว รอโทรเลขยกเลิกขัดข้อง",
                "recorder_name": "กาน (ทดสอบ)",
            },
        )
        self.assertEqual(st_p2, 200)
        self.assertEqual(res_p2["fault"]["repair_status"], "แก้ไขแล้ว")
        self.assertIsNone(res_p2["fault"]["cancel_telegram"])

        # 3. ยืนยันข้อมูลประจำวัน (วันนี้ไม่มีเหตุใหม่)
        st_c, res_c = self.request_json(
            "POST",
            "/api/daily-confirmations",
            {
                "khaeng": "ขอนแก่น",
                "confirm_date": "2026-11-09",
                "method": "no_new_fault",
                "confirmed_by": "กาน (สสญ.ขอ.)",
            },
        )
        self.assertEqual(st_c, 200)
        self.assertEqual(res_c["daily_confirmation"]["method"], "no_new_fault")

        # 4. ตรวจ /api/health (สาธารณะ) และตรวจหน้าเว็บที่เสิร์ฟผ่าน / ว่าเชื่อม API ล็อกอิน/บันทึกครบ และไม่มี /api/reset ในโหมด API จริง
        st_h, health = self.request_json("GET", "/api/health", as_user=None)
        self.assertEqual(st_h, 200)
        self.assertTrue(health["ok"])

        with urllib.request.urlopen(f"{self.base_url}/", timeout=20) as resp:
            html = resp.read().decode("utf-8")
        for endpoint in ("/api/auth/login", "/api/bootstrap", "/api/faults", "/api/daily-confirmations", "/api/line-images/", "/api/proposals/confirm-batch"):
            self.assertIn(endpoint, html)
        self.assertNotIn("/api/reset", html)
        self.assertIn("mark-report", html)
        self.assertIn("attach-fault", html)
        self.assertIn("['รอดำเนินการ','กำลังดำเนินการ','รออะไหล่','แก้ไขแล้ว']", html)

        # คืนค่าเริ่มต้นให้สะอาด
        self.reset_and_login()

    def test_07_ingest_daily_report_and_review_proposals_individually(self) -> None:
        self.reset_and_login()
        line_9_nov = (ROOT / "data" / "source" / "รายงานประจำวัน-LINE-2569-11-09.txt").read_text(encoding="utf-8")
        # เพิ่มเคส กม. ไม่ตรงทะเบียน (สทบ.468/11-22) เพื่อทดสอบให้คนเลือกเครื่องกั้นเอง
        sample_text = line_9_nov.rstrip() + "\n    8) สทบ.468/11-22 คานไม่ลง โทรเลข พอ.07 ลว.9 พ.ย.69 รอดำเนินการ\n"

        # 1. ส่งรายงานประจำวันเข้า POST /api/line-reports -> ต้องเก็บข้อความดิบและสร้างข้อเสนอโดยไม่แก้ fault/gate เอง
        st, res = self.request_json(
            "POST",
            "/api/line-reports",
            {"raw_text": sample_text, "recorder_name": "กาน (วางเอง)", "sender_display_name": "กาน (วางเอง)"},
        )
        self.assertEqual(st, 201)
        self.assertIn("line_message", res)
        self.assertEqual(res["line_message"]["message_kind"], "daily_report")

        _, boot_before = self.request_json("GET", "/api/bootstrap")
        # เหตุค้างใน DB ต้องยังเท่าเดิม (6 เหตุเปิด + 3 เหตุปิด = 9) จนกว่าคนจะกดยืนยัน
        self.assertEqual(len(boot_before["faults"]), 9)

        pending = [p for p in boot_before["proposals"] if p["status"] == "pending"]
        p_539 = next(p for p in pending if p["proposal_kind"] == "open_fault" and json.loads(p["proposed_payload_json"]).get("km") == "539+715.50")
        p_241 = next(p for p in pending if p["proposal_kind"] == "open_fault" and json.loads(p["proposed_payload_json"]).get("km") == "241+515.15")
        p_481 = next(p for p in pending if p["proposal_kind"] == "fault_progress" and json.loads(p["proposed_payload_json"]).get("km") == "481+724.00")
        p_468 = next(p for p in pending if p["proposal_kind"] == "open_fault" and p["raw_km"] == "สทบ.468/11-22")
        p_486 = next(p for p in pending if p["proposal_kind"] == "fault_progress" and json.loads(p["proposed_payload_json"]).get("km") == "486+254.50")

        # 2. ยืนยันเปิดเหตุใหม่ 539+715.50 พร้อมแก้สถานะเป็น รออะไหล่ -> เปิดเหตุใน DB และนับเป็น ยืนยันข้อมูลประจำวัน
        st_539, _ = self.request_json(
            "POST",
            f"/api/proposals/{p_539['id']}/review",
            {"action": "confirm", "reviewed_by": "กาน", "edits": {"repair_status": "รออะไหล่"}},
        )
        self.assertEqual(st_539, 200)

        # 3. ยืนยันเคส 241+515 -> 241+515.15 (แก้ไขแล้ววันนี้ ไม่มีโทรเลข ไม่มีเหตุเปิด) -> ประวัติของเครื่อง ไม่สร้างเหตุ เครื่องยังเป็น ปกติ
        st_241, _ = self.request_json("POST", f"/api/proposals/{p_241['id']}/review", {"action": "confirm", "reviewed_by": "กาน"})
        self.assertEqual(st_241, 200)

        # 4. ยืนยันความคืบหน้า 481+724.00 -> อัปเดตเหตุเดิมเป็น กำลังดำเนินการ (ไม่เปิดเหตุซ้อน)
        st_481, _ = self.request_json("POST", f"/api/proposals/{p_481['id']}/review", {"action": "confirm", "reviewed_by": "กาน"})
        self.assertEqual(st_481, 200)

        # 5. ข้อเสนอที่ กม. ไม่ตรงทะเบียน (สทบ.468/11-22): ถ้าไม่เลือก gate_id ต้องได้ 400, พอเลือก 468+932.50 ต้องเปิดเหตุได้
        st_bad468, _ = self.request_json("POST", f"/api/proposals/{p_468['id']}/review", {"action": "confirm", "reviewed_by": "กาน"})
        self.assertEqual(st_bad468, 400)
        gate_468 = next(g for g in boot_before["gates"] if g["km"] == "468+932.50")
        st_ok468, _ = self.request_json(
            "POST",
            f"/api/proposals/{p_468['id']}/review",
            {"action": "confirm", "reviewed_by": "กาน", "edits": {"gate_id": gate_468["id"]}},
        )
        self.assertEqual(st_ok468, 200)

        # 6. ปัดตกข้อเสนอความคืบหน้า 486+254.50
        st_dis, res_dis = self.request_json("POST", f"/api/proposals/{p_486['id']}/review", {"action": "dismiss", "reviewed_by": "กาน"})
        self.assertEqual(st_dis, 200)
        self.assertEqual(res_dis["proposal"]["status"], "dismissed")

        # ตรวจผลรวมในฐานข้อมูลหลังยืนยันทีละรายการ
        _, boot_after = self.request_json("GET", "/api/bootstrap")
        open_kms = {
            next(g["km"] for g in boot_after["gates"] if g["id"] == f["gate_id"])
            for f in boot_after["faults"]
            if f["cancel_telegram"] is None
        }
        self.assertEqual(len(open_kms), 8)  # เดิม 6 + 539+715.50 + 468+932.50
        self.assertIn("539+715.50", open_kms)
        self.assertIn("468+932.50", open_kms)

        gate_241 = next(g for g in boot_after["gates"] if g["km"] == "241+515.15")
        self.assertEqual(gate_241["gate_status"], "ปกติ")
        self.assertEqual([f for f in boot_after["faults"] if f["gate_id"] == gate_241["id"]], [])
        self.assertEqual([e["event_date"] for e in boot_after["gate_events"] if e["gate_id"] == gate_241["id"]], ["2026-11-09"])

        gate_481 = next(g for g in boot_after["gates"] if g["km"] == "481+724.00")
        f_481 = next(f for f in boot_after["faults"] if f["gate_id"] == gate_481["id"] and f["cancel_telegram"] is None)
        self.assertEqual(f_481["repair_status"], "กำลังดำเนินการ")

        # ต้องบันทึกยืนยันข้อมูลประจำวัน (line_import) ให้อัตโนมัติ
        self.assertTrue(any(c["method"] == "line_import" and c["confirm_date"] == "2026-11-09" for c in boot_after["daily_confirmations"]))

        # คืนค่าเริ่มต้น
        self.reset_and_login()

    def test_08_runtime_db_and_images_outside_repo_no_sql_export(self) -> None:
        # 1. ค่าเริ่มต้นของ default_data_dir() ต้องอยู่นอกโฟลเดอร์รีโป และรองรับ GATE_DATA_DIR
        prev_env = os.environ.get("GATE_DATA_DIR")
        try:
            os.environ.pop("GATE_DATA_DIR", None)
            default_dir = srv.default_data_dir().resolve()
            self.assertFalse(default_dir.is_relative_to(ROOT.resolve()))

            with tempfile.TemporaryDirectory() as tmp_env:
                os.environ["GATE_DATA_DIR"] = tmp_env
                self.assertEqual(srv.default_data_dir().resolve(), pathlib.Path(tmp_env).resolve())
        finally:
            if prev_env is None:
                os.environ.pop("GATE_DATA_DIR", None)
            else:
                os.environ["GATE_DATA_DIR"] = prev_env

        # 2. รัน AppContext ด้วย data_dir นอกรีโป (ไม่ส่ง sql_path) -> data/khonkaen.sql ในรีโปต้องไม่ถูกแก้เลย
        demo_sql_path = ROOT / "data" / "khonkaen.sql"
        sql_before = demo_sql_path.read_bytes()

        with tempfile.TemporaryDirectory() as tmp_dir_str:
            tmp_data_dir = pathlib.Path(tmp_dir_str)
            isolated_secret = "isolated-secret-9999"
            ctx = srv.AppContext(
                root=ROOT,
                data_dir=tmp_data_dir,
                channel_secret=isolated_secret,
            )
            self.assertIsNone(ctx.sql_path)
            self.assertEqual(ctx.db_path, tmp_data_dir / "khonkaen.db")
            self.assertEqual(ctx.images_dir, tmp_data_dir / "images")
            self.assertTrue(ctx.db_path.is_file())
            self.assertTrue(ctx.images_dir.is_dir())

            # ทดสอบรับ LINE webhook ที่มี groupId/userId จริงจำลอง + reset_db()
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(ctx))
            port = httpd.server_address[1]
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                payload = {
                    "events": [
                        {
                            "type": "message",
                            "webhookEventId": "ev-isolated-001",
                            "timestamp": 1794225600000,
                            "source": {"type": "group", "groupId": "Cisolated", "userId": "Uisolated"},
                            "message": {"id": "line-iso-1", "type": "text", "text": "กม.539+715.50 คานลงช้า โทรเลข หพ.09"},
                        }
                    ]
                }
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/webhook/line",
                    data=raw,
                    headers={
                        "Content-Type": "application/json; charset=utf-8",
                        "X-Line-Signature": sign_line(raw, isolated_secret),
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=20) as resp:
                    self.assertEqual(resp.status, 200)
                    res_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(res_json["stored"], 1)

                conn = ctx.connect()
                try:
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
                ctx.reset_db()
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=3)

        self.assertEqual(demo_sql_path.read_bytes(), sql_before)

    def test_09_internal_line_images_auth_storage_and_khonkaen_proposals(self) -> None:
        self.reset_and_login()
        sample_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        sample_b64 = base64.b64encode(sample_png).decode("ascii")
        ocr_payload = {
            "is_daily_report": True,
            "image_category": "daily_report",
            "khaeng_name": "สสญ.ขอ.",
            "report_date": "10 พ.ย. 69",
            "summary": {"total": 180, "normal": 173, "faulty": 7, "normal_rate_pct": 96.11},
            "open_fault_items": [
                {
                    "order": 1,
                    "scope": "ในทางคู่",
                    "gate_type": "ข.1",
                    "km": "539+715.50",
                    "symptom": "คานลงช้า",
                    "cause": "ระบบไฟฟ้า",
                    "repair_status": "รออะไหล่",
                    "usage_status": "ใช้ได้บางส่วน",
                    "guard_status": "ไม่ต้องจัด",
                    "telegram": "หพ.01",
                    "fault_date": "10 พ.ย. 69",
                    "note": "ตัวต้านทานชำรุด",
                }
            ],
            "notes_or_anomalies": [],
        }
        req_body = {
            "messageId": "mock-img-009",
            "webhookEventId": "ev-img-009",
            "inboxId": 99,
            "receivedAt": "2026-11-10T08:30:00+07:00",
            "imageSetId": "",
            "imageSetIndex": 0,
            "imageSetTotal": 0,
            "mimeType": "image/png",
            "byteSize": len(sample_png),
            "imageBase64": sample_b64,
            "ocrStatus": "done",
            "ocrEngine": "gemini-3.6-flash",
            "ocrResult": ocr_payload,
        }

        # 1. ไม่มี Bearer หรือใช้ secret ผิด (รวมทั้ง LINE_CHANNEL_SECRET) ต้องได้ 401
        st_noauth, _ = self.request_json("POST", "/api/internal/line-images", req_body)
        self.assertEqual(st_noauth, 401)
        st_line_sec, _ = self.request_json(
            "POST",
            "/api/internal/line-images",
            req_body,
            headers={"Authorization": f"Bearer {self.secret}"},
        )
        self.assertEqual(st_line_sec, 401)

        # 2. ส่งด้วย GATE_INTERNAL_SECRET ถูกต้อง -> สร้าง line_image, เซฟไฟล์นอกรีโป, สร้างข้อเสนอและนำเข้าอัตโนมัติระดับ 2
        st_ok, res_ok = self.request_json(
            "POST",
            "/api/internal/line-images",
            req_body,
            headers={"Authorization": f"Bearer {self.internal_secret}"},
        )
        self.assertEqual(st_ok, 201)
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["khaeng"], "ขอนแก่น")
        self.assertEqual(len(res_ok["created_proposals"]), 1)
        self.assertEqual(res_ok["auto_applied_count"], 1)
        img_id = res_ok["line_image"]["id"]
        prop_id = res_ok["created_proposals"][0]["id"]
        self.assertEqual(res_ok["created_proposals"][0]["line_image_id"], img_id)
        self.assertEqual(res_ok["created_proposals"][0]["status"], "auto_applied")

        # 3. ดึงไฟล์รูปผ่าน /api/line-images/<id>/file ต้องล็อกอินก่อน (ถ้าไม่ล็อกอินได้ 401)
        try:
            urllib.request.urlopen(f"{self.base_url}/api/line-images/{img_id}/file", timeout=20)
            self.fail("Expected 401 without session cookie")
        except urllib.error.HTTPError as err:
            self.assertEqual(err.code, 401)

        img_req = urllib.request.Request(
            f"{self.base_url}/api/line-images/{img_id}/file",
            headers={"Cookie": self.cookies["khonkaen"]},
        )
        with urllib.request.urlopen(img_req, timeout=20) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(), sample_png)

        # 4. ข้อเสนอความมั่นใจสูงถูกนำเข้าอัตโนมัติแล้ว (ยืนยันซ้ำไม่ได้) พร้อมผูก photo_path และยืนยันประจำวัน (line_auto)
        st_rev, _ = self.request_json(
            "POST",
            f"/api/proposals/{prop_id}/review",
            {"action": "confirm", "reviewed_by": "กาน"},
        )
        self.assertEqual(st_rev, 409)
        _, boot = self.request_json("GET", "/api/bootstrap")
        f_539 = next(f for f in boot["faults"] if f["source_proposal_id"] == prop_id)
        self.assertEqual(f_539["photo_path"], f"/api/line-images/{img_id}/file")
        self.assertEqual(f_539["auto_applied"], 1)
        self.assertTrue(
            any(
                c["confirm_date"] == "2026-11-10" and c["khaeng"] == "ขอนแก่น" and c["method"] == "line_auto"
                for c in boot["daily_confirmations"]
            )
        )

    def test_10_image_set_grouping_and_dynamic_khaeng_isolation(self) -> None:
        self.reset_and_login()
        sample_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        sample_b64 = base64.b64encode(sample_png).decode("ascii")
        auth_h = {"Authorization": f"Bearer {self.internal_secret}"}

        # 1. imageSet ส่ง 2 รูปสลับลำดับ (index 2 มาก่อน index 1) และมี กม. ซ้ำกันข้ามหน้า
        page2 = {
            "messageId": "mock-set-2",
            "webhookEventId": "ev-set-2",
            "receivedAt": "2026-11-11T08:05:00+07:00",
            "imageSetId": "set-kk-11",
            "imageSetIndex": 2,
            "imageSetTotal": 2,
            "mimeType": "image/png",
            "imageBase64": sample_b64,
            "ocrStatus": "done",
            "ocrEngine": "gemini-3.6-flash",
            "ocrResult": {
                "is_daily_report": True,
                "image_category": "daily_report",
                "khaeng_name": "ขอนแก่น",
                "report_date": "11 พ.ย. 69",
                "open_fault_items": [
                    {"km": "539+715.50", "symptom": "คานลงช้า", "cause": "ระบบไฟฟ้า", "repair_status": "รออะไหล่", "telegram": "หพ.01"},
                    {"km": "241+515", "symptom": "คานไม่ลง", "cause": "กลไกคาน", "repair_status": "รอดำเนินการ", "telegram": "กภ.20"},
                ],
            },
        }
        page1 = {
            "messageId": "mock-set-1",
            "webhookEventId": "ev-set-1",
            "receivedAt": "2026-11-11T08:05:01+07:00",
            "imageSetId": "set-kk-11",
            "imageSetIndex": 1,
            "imageSetTotal": 2,
            "mimeType": "image/png",
            "imageBase64": sample_b64,
            "ocrStatus": "done",
            "ocrEngine": "gemini-3.6-flash",
            "ocrResult": {
                "is_daily_report": True,
                "image_category": "daily_report",
                "khaeng_name": "สสญ.ขอ.",
                "report_date": "11 พ.ย. 69",
                "open_fault_items": [
                    {"km": "539+715.50", "symptom": "คานลงช้า", "cause": "ระบบไฟฟ้า", "repair_status": "รออะไหล่", "telegram": "หพ.01"},
                ],
            },
        }
        st2, r2 = self.request_json("POST", "/api/internal/line-images", page2, headers=auth_h)
        st1, r1 = self.request_json("POST", "/api/internal/line-images", page1, headers=auth_h)
        self.assertEqual(st2, 201)
        self.assertEqual(st1, 201)
        self.assertEqual(len(r2["created_proposals"]), 2)
        self.assertEqual(len(r1["created_proposals"]), 0)  # กันซ้ำในชุดเดียวกัน

        # 2. รายงานของแขวงอื่น (ลำปาง - ยังไม่มีทะเบียนใน DB) ต้องไม่ปนเข้าข้อเสนอขอนแก่น
        other_district = {
            "messageId": "mock-lp-1",
            "webhookEventId": "ev-lp-1",
            "receivedAt": "2026-11-11T09:00:00+07:00",
            "mimeType": "image/png",
            "imageBase64": sample_b64,
            "ocrStatus": "done",
            "ocrEngine": "gemini-3.6-flash",
            "ocrResult": {
                "is_daily_report": True,
                "image_category": "daily_report",
                "khaeng_name": "สสญ.ลป.",
                "report_date": "11 พ.ย. 69",
                "open_fault_items": [
                    {"km": "539+715.50", "symptom": "คานลงช้า", "cause": "ระบบไฟฟ้า", "telegram": "ลป.99"},
                ],
            },
        }
        st_lp, r_lp = self.request_json("POST", "/api/internal/line-images", other_district, headers=auth_h)
        self.assertEqual(st_lp, 201)
        self.assertFalse(r_lp["has_registry"])
        self.assertEqual(r_lp["khaeng"], "ลำปาง")
        self.assertEqual(r_lp["created_proposals"], [])
        self.assertEqual(r_lp["line_image"]["triage_status"], "other_district")

        _, boot = self.request_json("GET", "/api/bootstrap")
        set_imgs = [im for im in boot["line_images"] if im["image_set_id"] == "set-kk-11"]
        self.assertEqual(len(set_imgs), 2)
        self.assertEqual(sorted(im["image_set_index"] for im in set_imgs), [1, 2])
        self.assertFalse(any(p.get("khaeng_name") == "ลำปาง" for p in boot["proposals"]))

    def test_11_other_images_24h_triage_attach_fault_and_90d_retention(self) -> None:
        self.reset_and_login()
        sample_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        sample_b64 = base64.b64encode(sample_png).decode("ascii")
        auth_h = {"Authorization": f"Bearer {self.internal_secret}"}

        # 1. รูปที่ไม่ใช่รายงาน (field_photo) -> เข้า 'รูปอื่น' อายุ 24 ชม.
        st_f, r_f = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "mock-other-attach",
                "webhookEventId": "ev-other-attach",
                "receivedAt": "2026-11-10T10:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini-3.6-flash",
                "ocrResult": {"is_daily_report": False, "image_category": "field_photo", "khaeng_name": "ขอนแก่น"},
            },
            headers=auth_h,
        )
        self.assertEqual(st_f, 201)
        attach_img = r_f["line_image"]
        self.assertEqual(attach_img["triage_status"], "other_pending")
        self.assertIsNotNone(attach_img["expires_at"])

        # 2. รูปอื่นที่ไม่มีใครกด (other) -> จะโดนลบหลัง 24 ชม.
        st_o, r_o = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "mock-other-expire",
                "webhookEventId": "ev-other-expire",
                "receivedAt": "2026-11-10T10:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini-3.6-flash",
                "ocrResult": {"is_daily_report": False, "image_category": "other"},
            },
            headers=auth_h,
        )
        self.assertEqual(st_o, 201)
        expire_img = r_o["line_image"]
        expire_file = self.images_dir / expire_img["file_path"]
        self.assertTrue(expire_file.is_file())

        # 3. รูปหลงเข้า 'รูปอื่น' แล้วกด 'เป็นรายงาน' -> ย้ายออกและสร้างข้อเสนอจาก ocr_json
        st_m, r_m = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "mock-other-markrep",
                "webhookEventId": "ev-other-markrep",
                "receivedAt": "2026-11-10T10:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini-3.6-flash",
                "ocrResult": {
                    "is_daily_report": False,
                    "image_category": "other",
                    "khaeng_name": "ขอนแก่น",
                    "report_date": "10 พ.ย. 69",
                    "open_fault_items": [{"km": "539+715.50", "symptom": "คานลงช้า", "cause": "ระบบไฟฟ้า", "telegram": "หพ.05"}],
                },
            },
            headers=auth_h,
        )
        self.assertEqual(st_m, 201)
        mark_img_id = r_m["line_image"]["id"]
        st_promoted, res_promoted = self.request_json(
            "POST",
            f"/api/line-images/{mark_img_id}/mark-report",
            {"recorder_name": "กาน (ทดสอบ)"},
        )
        self.assertEqual(st_promoted, 200)
        self.assertEqual(res_promoted["line_image"]["triage_status"], "report_ready")
        self.assertIsNone(res_promoted["line_image"]["expires_at"])
        self.assertEqual(len(res_promoted["created_proposals"]), 1)

        # 4. ผูกกับเหตุขัดข้องที่ยังเปิดอยู่ (fault_id=1) -> เก็บตลอดจนปิดเหตุครบ 90 วัน
        st_att, res_att = self.request_json(
            "POST",
            f"/api/line-images/{attach_img['id']}/attach-fault",
            {"fault_id": 1, "actor": "กาน"},
        )
        self.assertEqual(st_att, 200)
        self.assertEqual(res_att["line_image"]["triage_status"], "attached_to_fault")
        self.assertIsNone(res_att["line_image"]["expires_at"])

        # รัน cleanup ที่ +25 ชม. -> ลบเฉพาะรูปที่ไม่มีใครกด, ส่วนรูปผูกเหตุและรูปรายงานต้องยังอยู่
        conn = self.ctx.connect()
        try:
            c1 = srv.run_image_retention_cleanup(
                conn,
                self.images_dir,
                now_dt=srv.parse_iso_datetime("2026-11-11T11:00:00+07:00"),
            )
            self.ctx.commit_and_export(conn)
        finally:
            conn.close()
        self.assertEqual(c1["deleted_other_24h"], 1)
        self.assertEqual(c1["deleted_expired_90d"], 0)
        self.assertFalse(expire_file.is_file())
        self.assertTrue((self.images_dir / attach_img["file_path"]).is_file())

        # รัน cleanup ที่ +100 วัน แต่ fault_id=1 ยังไม่ปิด -> รูปที่ผูกอยู่ต้องไม่ถูกลบ (ส่วนรูปรายงานไม่มีเหตุผูก ครบ 90 วันโดนลบ)
        conn = self.ctx.connect()
        try:
            c2 = srv.run_image_retention_cleanup(
                conn,
                self.images_dir,
                now_dt=srv.parse_iso_datetime("2027-02-20T12:00:00+07:00"),
            )
            self.ctx.commit_and_export(conn)
        finally:
            conn.close()
        self.assertTrue((self.images_dir / attach_img["file_path"]).is_file())
        self.assertEqual(c2["deleted_expired_90d"], 1)  # mark_img ไม่มี fault ผูกจึงครบ 90 วัน

        # ปิด fault_id=1 วันที่ 2026-12-01 -> วันที่ 89 (2027-02-28) ต้องยังอยู่, วันที่ 91 (2027-03-02) ต้องถูกลบ
        st_cl, _ = self.request_json(
            "POST",
            "/api/faults/1/close",
            {"cancel_telegram": "สง.99", "cancelled_at": "2026-12-01", "repair_detail": "เปลี่ยนหม้อแปลงแล้ว", "recorder_name": "กาน (ทดสอบ)"},
        )
        self.assertEqual(st_cl, 200)

        conn = self.ctx.connect()
        try:
            c89 = srv.run_image_retention_cleanup(
                conn,
                self.images_dir,
                now_dt=srv.parse_iso_datetime("2027-02-28T12:00:00+07:00"),
            )
            self.assertEqual(c89["deleted_expired_90d"], 0)
            self.assertTrue((self.images_dir / attach_img["file_path"]).is_file())

            c91 = srv.run_image_retention_cleanup(
                conn,
                self.images_dir,
                now_dt=srv.parse_iso_datetime("2027-03-02T12:00:00+07:00"),
            )
            self.ctx.commit_and_export(conn)
            self.assertEqual(c91["deleted_expired_90d"], 1)
            self.assertFalse((self.images_dir / attach_img["file_path"]).is_file())
        finally:
            conn.close()

    def test_12_image_unsend_withdraws_pending_keeps_confirmed_and_blocks_late_ocr(self) -> None:
        self.reset_and_login()
        sample_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        sample_b64 = base64.b64encode(sample_png).decode("ascii")
        auth_h = {"Authorization": f"Bearer {self.internal_secret}"}

        # 1. รูปมี 2 ข้อเสนอ: กดยืนยัน 1 ข้อเสนอ, อีก 1 ข้อเสนอค้าง pending -> unsend ต้องถอนเฉพาะ pending และคงข้อเสนอ/เหตุที่ยืนยันแล้วไว้
        st1, r1 = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "mock-unsend-partial",
                "webhookEventId": "ev-unsend-partial",
                "receivedAt": "2026-11-12T08:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini-3.6-flash",
                "ocrResult": {
                    "is_daily_report": True,
                    "image_category": "daily_report",
                    "khaeng_name": "ขอนแก่น",
                    "report_date": "12 พ.ย. 69",
                    "open_fault_items": [
                        {"km": "539+715.50", "symptom": "อาจจะคานลงช้า", "cause": "ระบบไฟฟ้า", "telegram": ""},
                        {"km": "241+515", "symptom": "น่าจะคานไม่ลง", "cause": "กลไกคาน", "telegram": ""},
                    ],
                },
            },
            headers=auth_h,
        )
        self.assertEqual(st1, 201)
        img1 = r1["line_image"]
        p_conf = next(p for p in r1["created_proposals"] if p["raw_km"] == "539+715.50")
        p_pend = next(p for p in r1["created_proposals"] if p["raw_km"] == "241+515")
        self.assertEqual(
            self.request_json("POST", f"/api/proposals/{p_conf['id']}/review", {"action": "confirm", "reviewed_by": "กาน"})[0],
            200,
        )

        st_u1, _ = self.request_json(
            "POST",
            "/api/internal/line-images/unsend",
            {"messageId": "mock-unsend-partial", "receivedAt": "2026-11-12T08:01:00+07:00"},
            headers=auth_h,
        )
        self.assertEqual(st_u1, 200)
        _, boot1 = self.request_json("GET", "/api/bootstrap")
        p_conf_after = next(p for p in boot1["proposals"] if p["id"] == p_conf["id"])
        p_pend_after = next(p for p in boot1["proposals"] if p["id"] == p_pend["id"])
        self.assertEqual(p_conf_after["status"], "confirmed")
        self.assertEqual(p_pend_after["status"], "withdrawn")
        self.assertTrue((self.images_dir / img1["file_path"]).is_file())  # คงรูปไว้เพราะมีเหตุที่ยืนยันแล้ว

        # 2. รูปที่ยังไม่มียืนยันเลย -> unsend ถอน pending และลบไฟล์
        st2, r2 = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "mock-unsend-all",
                "webhookEventId": "ev-unsend-all",
                "receivedAt": "2026-11-12T08:10:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini-3.6-flash",
                "ocrResult": {"is_daily_report": False, "image_category": "other"},
            },
            headers=auth_h,
        )
        self.assertEqual(st2, 201)
        file2 = self.images_dir / r2["line_image"]["file_path"]
        self.assertTrue(file2.is_file())
        st_u2, res_u2 = self.request_json(
            "POST",
            "/api/internal/line-images/unsend",
            {"messageId": "mock-unsend-all"},
            headers=auth_h,
        )
        self.assertEqual(st_u2, 200)
        self.assertEqual(res_u2["deleted_files"], 1)
        self.assertFalse(file2.is_file())

        # 3. กรณี unsend มาก่อน OCR เสร็จ -> tombstone กันผล OCR ที่มาทีหลัง
        self.request_json(
            "POST",
            "/api/internal/line-images/unsend",
            {"messageId": "mock-unsend-race"},
            headers=auth_h,
        )
        st_race, res_race = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "mock-unsend-race",
                "webhookEventId": "ev-unsend-race",
                "receivedAt": "2026-11-12T08:15:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini-3.6-flash",
                "ocrResult": {"is_daily_report": True, "image_category": "daily_report", "khaeng_name": "ขอนแก่น"},
            },
            headers=auth_h,
        )
        self.assertEqual(st_race, 200)
        self.assertTrue(res_race["ignored_unsent"])
        self.assertEqual(res_race["created_proposals"], [])

    def test_13_static_files_stay_inside_allowed_paths(self) -> None:
        """ไฟล์นิ่งเปิดได้เฉพาะที่หน้าเว็บใช้ และใช้ .. ไต่ออกไปอ่านไฟล์อื่นไม่ได้"""

        def get_status(raw_path: str) -> int:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
            try:
                conn.request("GET", raw_path)
                resp = conn.getresponse()
                resp.read()
                return resp.status
            finally:
                conn.close()

        for ok_path in ("/", "/data.js", "/prototype/index.html", "/design/assets/zones_map.jpg", "/docs/data-flow.html"):
            self.assertEqual(get_status(ok_path), 200, ok_path)
        for bad_path in (
            "/docs/../README.md",
            "/docs/%2e%2e/README.md",
            "/docs/..%2fREADME.md",
            "/docs/..%5cREADME.md",
            "/design/assets/../../README.md",
            "/design/assets/..%5c..%5cREADME.md",
            "/prototype/../tools/server.py",
            "/docs/plan.md",
            "/docs/handoff-line-n8n.md",
            "/design/claude-design/canvas.json",
            "/design/assets/C:/Windows/win.ini",
            "/design/assets/%00",
        ):
            self.assertEqual(get_status(bad_path), 404, bad_path)


class TestMultiKhaengServer(unittest.TestCase):
    """ชุดทดสอบมติ grill #1–14: สิทธิ์ 6 บัญชี, 5 แขวง, จับคู่รายแขวง, ไม่รู้แขวง/ผูกผู้ส่ง, live_since, นำเข้าคำตอบ, แก้ทะเบียน, และยกเลิกแล้ว"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmpdir.name)
        cls.db_path = tmp / "multi_test.db"
        cls.images_dir = tmp / "images"
        cls.secret = "multi-channel-secret-1234"
        cls.internal_secret = "multi-internal-secret-5678"
        # ใช้ allow_reset=False ตามค่าเริ่มต้นบนเว็บจริง
        cls.ctx = srv.AppContext(
            root=ROOT,
            db_path=cls.db_path,
            images_dir=cls.images_dir,
            sql_path=None,
            channel_secret=cls.secret,
            internal_secret=cls.internal_secret,
            allow_reset=False,
        )
        cls.live_since = "2026-12-03T00:00:00+07:00"
        ik.import_into_existing_db(cls.db_path, live_since=cls.live_since)

        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(cls.ctx))
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookies = _setup_test_passwords_and_login(cls.ctx, cls.base_url)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)
        cls._tmpdir.cleanup()

    def request_json(
        self,
        method: str,
        path: str,
        body: dict | bytes | None = None,
        headers: dict[str, str] | None = None,
        as_user: str | None = "khonkaen",
    ) -> tuple[int, dict]:
        req_headers = dict(headers or {})
        if as_user and "Cookie" not in req_headers and not path.startswith("/webhook/") and not path.startswith("/api/internal/"):
            cookie = self.cookies.get(as_user)
            if cookie:
                req_headers["Cookie"] = cookie
        raw: bytes | None = None
        if isinstance(body, bytes):
            raw = body
        elif body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(f"{self.base_url}{path}", data=raw, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_00_bootstrap_lists_match_what_page_iterates(self) -> None:
        """หน้าเว็บวนอ่านทุกช่องนี้แบบรายการ ถ้าส่งผิดแบบ หน้าจะสลับไปโหมดสาธิตทั้งที่ล็อกอินแล้ว"""
        st, boot = self.request_json("GET", "/api/bootstrap", as_user="lampang")
        self.assertEqual(st, 200)
        for key, value in boot.items():
            if key not in ("account", "server_today"):
                self.assertIsInstance(value, list, key)
        names = {s["khaeng_name"] for s in boot["khaeng_settings"]}
        self.assertEqual(names, {"ขอนแก่น", "ลำชี", "นครสวรรค์", "ลำปาง", "แก่งคอย"})

    def test_00_gate_code_source_and_confirmation(self) -> None:
        """รหัสและที่มาส่งถึงหน้าเว็บ แขวงเจ้าของยืนยันได้ และแก้รหัสผ่านหน้าเว็บไม่ได้"""
        _, boot = self.request_json("GET", "/api/bootstrap", as_user="lampang")
        everything = boot["gates"] + boot["retired_gates"]
        codes = [g["gate_code"] for g in everything]
        self.assertNotIn(None, codes)
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual({g["gate_status"] for g in boot["retired_gates"]}, {"ยกเลิกแล้ว"})
        mine = [g for g in boot["gates"] if g["khaeng"] == "ลำปาง"]
        gate = next(g for g in mine if not g["pending_confirm"])
        asked = next(g for g in mine if g["pending_confirm"])
        self.assertTrue(gate["source_file"] and gate["source_row"] and gate["road"])
        self.assertIsNone(gate["confirmed_at"])

        url = f"/api/gates/{gate['id']}/confirm"
        self.assertEqual(self.request_json("POST", url, {}, as_user="lampang")[0], 400)
        self.assertEqual(self.request_json("POST", url, {"recorder_name": "ก"}, as_user="lamchi")[0], 403)
        self.assertEqual(self.request_json("POST", url, {"recorder_name": "ก"}, as_user="hq")[0], 403)
        st, res = self.request_json("POST", f"/api/gates/{asked['id']}/confirm", {"recorder_name": "ก"}, as_user="lampang")
        self.assertEqual(st, 409)
        self.assertIn("คำถาม", res["error"])

        st, res = self.request_json("POST", url, {"recorder_name": "ช่างทดสอบ"}, as_user="lampang")
        self.assertEqual(st, 200, res)
        self.assertEqual(res["gate"]["confirmed_by"], "ช่างทดสอบ")
        self.assertTrue(res["gate"]["confirmed_at"])
        _, detail = self.request_json("GET", f"/api/gates/{gate['id']}", as_user="lampang")
        self.assertEqual(detail["gate"]["confirmed_by"], "ช่างทดสอบ")
        self.assertEqual(detail["registry_history"][0]["change_kind"], "gate_confirm")
        self.assertEqual(self.request_json("POST", url, {"recorder_name": "อีกคน"}, as_user="lampang")[0], 409)

        st, _ = self.request_json("POST", f"/api/gates/{gate['id']}/edit",
                                  {"changes": {"gate_code": "ลป-999"}, "reason": "x", "recorder_name": "ก"}, as_user="lampang")
        self.assertIn(st, (400, 403))

    def test_00_retiring_a_gate_sets_status(self) -> None:
        conn = self.ctx.connect()
        try:
            g = conn.execute("SELECT * FROM gate WHERE khaeng = 'ขอนแก่น' AND gate_status = 'ปกติ' LIMIT 1").fetchone()
            srv._apply_gate_field_update(conn, g, field_name="is_active", new_val=0, change_kind="retire_gate", source_date=None,
                                         source_label=None, reason="x", actor="x", account_username=None, ts="2026-12-24T00:00:00+07:00")
            row = conn.execute("SELECT is_active, gate_status, gate_code FROM gate WHERE id = ?", (g["id"],)).fetchone()
            self.assertEqual(tuple(row), (0, "ยกเลิกแล้ว", g["gate_code"]))
        finally:
            conn.rollback()
            conn.close()

    def test_00_frontend_loads_from_db_without_demo_fallback(self) -> None:
        # 1. ตรวจ HTTP headers สำหรับหน้าเว็บ (ต้องไม่ cache เพื่อไม่ให้ค้างไฟล์เก่า)
        with urllib.request.urlopen(f"{self.base_url}/", timeout=20) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Cache-Control"), "no-cache")
            html = resp.read().decode("utf-8")

        m_script = re.findall(r"<script>([\s\S]*?)</script>", html)
        self.assertTrue(m_script, "Expected inline script in prototype/index.html")
        app_js = m_script[-1]

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to verify frontend bootstrap logic")

        _, me_hq = self.request_json("GET", "/api/auth/me", as_user="hq")
        _, boot_hq = self.request_json("GET", "/api/bootstrap", as_user="hq")
        _, me_lp = self.request_json("GET", "/api/auth/me", as_user="lampang")
        _, boot_lp = self.request_json("GET", "/api/bootstrap", as_user="lampang")

        harness = r"""
const fs = require('fs');
const payload = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));

function runScenario(sc) {
  const staticIds = new Set(['app','mainNav','headerControls','brandSub','demoNotice','srStatus','srAlert','zoomDialog','btnCloseZoomModal','zoomTitle','zoomImg']);
  const elements = {};
  let navButtons = [];
  function makeEl(id) {
    if (id && elements[id]) return elements[id];
    const el = {
      id: id || '',
      _innerHTML: '',
      textContent: '',
      value: '',
      checked: false,
      disabled: false,
      tabIndex: 0,
      style: {},
      dataset: {},
      classList: { contains: () => false },
      addEventListener: () => {},
      setAttribute: () => {},
      removeAttribute: () => {},
      closest: () => null,
      matches: () => false,
      focus: () => {},
      showModal: () => {},
      close: () => {},
      querySelector: () => makeEl(''),
      querySelectorAll: () => [],
      get innerHTML() { return this._innerHTML; },
      set innerHTML(v) {
        this._innerHTML = String(v);
        if (this.id === 'mainNav') {
          navButtons = [];
          const re = /data-page="([^"]+)"/g;
          let m;
          while ((m = re.exec(this._innerHTML)) !== null) {
            navButtons.push(Object.assign(makeEl(''), { dataset: { page: m[1] } }));
          }
        }
      }
    };
    if (id) elements[id] = el;
    return el;
  }
  staticIds.forEach(makeEl);
  const skipEl = makeEl('_skip');
  const bodyEl = makeEl('body');

  global.window = {
    location: { protocol: 'http:' },
    APP_DATA: undefined,
    addEventListener: () => {},
    scrollTo: () => {},
    print: () => {}
  };
  global.localStorage = { getItem: () => null, setItem: () => {} };
  global.confirm = () => true;
  global.document = {
    title: '',
    body: bodyEl,
    activeElement: null,
    getElementById(id) {
      if (staticIds.has(id)) return elements[id];
      const appHtml = elements.app._innerHTML || '';
      if (appHtml.includes(`id="${id}"`)) return makeEl(id);
      return null;
    },
    querySelector(sel) {
      if (sel === '.skip') return skipEl;
      return null;
    },
    querySelectorAll(sel) {
      if (sel === '#mainNav .nav-btn') return navButtons;
      return [];
    }
  };
  global.fetch = async (url) => {
    const res = sc.routes[url];
    if (!res) throw new Error('Unexpected URL: ' + url);
    return {
      ok: res.status >= 200 && res.status < 300,
      status: res.status,
      json: async () => res.body
    };
  };

  eval(payload.appJs);

  return new Promise((resolve) => {
    setTimeout(() => {
      const out = {
        title: global.document.title,
        demoNotice: elements.demoNotice._innerHTML,
        brandSub: elements.brandSub.textContent,
        mainHtml: elements.app._innerHTML,
        navHtml: elements.mainNav._innerHTML,
        khaengHtml: '',
        gateHtml: '',
        archHtml: ''
      };
      const kBtn = navButtons.find(b => b.dataset.page === 'khaeng');
      if (kBtn && kBtn.onclick) { kBtn.onclick(); out.khaengHtml = elements.app._innerHTML; }
      const gBtn = navButtons.find(b => b.dataset.page === 'gate');
      if (gBtn && gBtn.onclick) { gBtn.onclick(); out.gateHtml = elements.app._innerHTML; }
      const aBtn = navButtons.find(b => b.dataset.page === 'arch');
      if (aBtn && aBtn.onclick) { aBtn.onclick(); out.archHtml = elements.app._innerHTML; }
      resolve(out);
    }, 30);
  });
}

(async () => {
  const results = {};
  for (const [name, sc] of Object.entries(payload.scenarios)) {
    results[name] = await runScenario(sc);
  }
  console.log(JSON.stringify(results));
})().catch(err => { console.error(err); process.exit(1); });
"""

        with tempfile.TemporaryDirectory() as td:
            td_path = pathlib.Path(td)
            data_file = td_path / "payload.json"
            runner_file = td_path / "runner.js"
            data_file.write_text(
                json.dumps(
                    {
                        "appJs": app_js,
                        "scenarios": {
                            "hq": {
                                "routes": {
                                    "/api/auth/me": {"status": 200, "body": me_hq},
                                    "/api/bootstrap": {"status": 200, "body": boot_hq},
                                }
                            },
                            "lampang": {
                                "routes": {
                                    "/api/auth/me": {"status": 200, "body": me_lp},
                                    "/api/bootstrap": {"status": 200, "body": boot_lp},
                                }
                            },
                            "db_error": {
                                "routes": {
                                    "/api/auth/me": {"status": 200, "body": me_hq},
                                    "/api/bootstrap": {"status": 500, "body": {"error": "SQLite database error"}},
                                }
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            runner_file.write_text(harness, encoding="utf-8")
            proc = subprocess.run(
                [node_bin, str(runner_file), str(data_file)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, f"Node harness failed: {proc.stderr}")
            res = json.loads(proc.stdout)

        hq_res = res["hq"]
        self.assertNotIn("โหมดสาธิต", hq_res["demoNotice"])
        self.assertIn("เชื่อมฐานข้อมูลจริง", hq_res["brandSub"])
        self.assertIn("1,247 เครื่อง", hq_res["mainHtml"])
        for k_name in ("ขอนแก่น", "ลำชี", "นครสวรรค์", "ลำปาง", "แก่งคอย"):
            self.assertIn(k_name, hq_res["mainHtml"])
        self.assertIn("มีข้อเสนอจาก 151.pdf 4 แห่งรอยืนยัน", hq_res["mainHtml"])
        self.assertIn("180", hq_res["mainHtml"])
        self.assertIn("124", hq_res["mainHtml"])
        self.assertIn("96", hq_res["mainHtml"])
        self.assertIn("110", hq_res["mainHtml"])
        self.assertIn("57", hq_res["mainHtml"])
        self.assertTrue(hq_res["gateHtml"])
        self.assertTrue(hq_res["archHtml"])

        lp_res = res["lampang"]
        self.assertNotIn("โหมดสาธิต", lp_res["demoNotice"])
        self.assertIn("แขวงลำปาง ยังไม่ได้ยืนยันรายการเหตุค้างชุดแรก", lp_res["khaengHtml"])
        self.assertIn("ลำปาง (110 เครื่อง · มีทะเบียน)", lp_res["khaengHtml"])

        err_res = res["db_error"]
        self.assertNotIn("โหมดสาธิต", err_res["demoNotice"])
        self.assertIn('id="dbErrorCard"', err_res["mainHtml"])
        self.assertIn('id="btnRetryApi"', err_res["mainHtml"])
        self.assertIn("SQLite database error", err_res["mainHtml"])

    def test_01_auth_cross_khaeng_rbac_and_line_redaction(self) -> None:
        # 1. ไม่ล็อกอินเข้าอ่าน API ภายในเว็บไม่ได้เลย (ยกเว้น /api/health และ /api/auth/me)
        for path in ("/api/bootstrap", "/api/gates", "/api/proposals", "/api/faults"):
            st, _ = self.request_json("GET", path, as_user=None)
            self.assertEqual(st, 401, path)
        st_f, _ = self.request_json("POST", "/api/faults", {"gate_id": 1}, as_user=None)
        self.assertEqual(st_f, 401)
        st_h, h_res = self.request_json("GET", "/api/health", as_user=None)
        self.assertEqual(st_h, 200)
        self.assertTrue(h_res["ok"])
        st_me, me_res = self.request_json("GET", "/api/auth/me", as_user=None)
        self.assertEqual(st_me, 200)
        self.assertFalse(me_res["authenticated"])

        # 2. allow_reset=False ต้องปฏิเสธ POST /api/reset ด้วย 403
        st_rst, _ = self.request_json("POST", "/api/reset", {}, as_user="khonkaen")
        self.assertEqual(st_rst, 403)

        # 3. ดึง bootstrap ดูยอดทะเบียน 5 แขวง (567 active + 17 retired) และตรวจการซ่อนข้อมูล LINE
        st_b, boot = self.request_json("GET", "/api/bootstrap", as_user="hq")
        self.assertEqual(st_b, 200)
        self.assertEqual(len(boot["gates"]), 567)
        self.assertEqual(len(boot["retired_gates"]), 17)
        for m in boot["line_messages"]:
            self.assertNotIn("group_id", m)
            self.assertNotIn("sender_user_id", m)
            self.assertNotIn("raw_webhook_json", m)
            self.assertIn("has_sender_id", m)

        # 4. ทดสอบทุกบัญชี: hq ห้ามบันทึกทุกแขวง, บัญชีแขวงห้ามบันทึกข้ามแขวง, และห้ามลืม recorder_name
        sample_gate_by_khaeng = {}
        for k in ("ขอนแก่น", "ลำชี", "นครสวรรค์", "ลำปาง", "แก่งคอย"):
            sample_gate_by_khaeng[k] = next(g for g in boot["gates"] if g["khaeng"] == k and g["gate_status"] == "ปกติ")

        # ขอนแก่นลืม recorder_name -> 400
        st_norec, _ = self.request_json(
            "POST",
            f"/api/gates/{sample_gate_by_khaeng['ขอนแก่น']['id']}/edit",
            {"changes": {"note": "ทดสอบ"}, "reason": "ทดสอบ"},
            as_user="khonkaen",
        )
        self.assertEqual(st_norec, 400)

        # hq พยายามแก้ทะเบียน/ยืนยันรายวัน/เปิดเหตุ -> 403 ทุกอัน
        st_hq_edit, _ = self.request_json(
            "POST",
            f"/api/gates/{sample_gate_by_khaeng['ขอนแก่น']['id']}/edit",
            {"changes": {"note": "hq"}, "reason": "x", "recorder_name": "ผอ."},
            as_user="hq",
        )
        self.assertEqual(st_hq_edit, 403)
        st_hq_init, _ = self.request_json("POST", "/api/initial-confirmations", {"recorder_name": "ผอ."}, as_user="hq")
        self.assertEqual(st_hq_init, 403)

        # ทุกบัญชีแขวงลองบันทึกข้ามไปยังแขวงอื่นต้องได้ 403
        user_khaeng_map = {
            "khonkaen": "ขอนแก่น",
            "lamchi": "ลำชี",
            "nakhonsawan": "นครสวรรค์",
            "lampang": "ลำปาง",
            "kaengkhoi": "แก่งคอย",
        }
        for uname, own_k in user_khaeng_map.items():
            other_k = next(k for k in user_khaeng_map.values() if k != own_k)
            other_gate = sample_gate_by_khaeng[other_k]
            st_cross_edit, _ = self.request_json(
                "POST",
                f"/api/gates/{other_gate['id']}/edit",
                {"changes": {"note": "ข้ามแขวง"}, "reason": "x", "recorder_name": "ผู้ทดสอบ"},
                as_user=uname,
            )
            self.assertEqual(st_cross_edit, 403, (uname, other_k))
            st_cross_fault, _ = self.request_json(
                "POST",
                "/api/faults",
                {
                    "gate_id": other_gate["id"],
                    "report_telegram": "ทส.01",
                    "reported_at": "2026-12-06",
                    "symptom": "คานลงช้า",
                    "cause": "ระบบไฟฟ้า",
                    "usability": "ใช้ได้บางส่วน",
                    "watchkeeper_status": "ไม่ต้องจัด",
                    "repair_status": "รอดำเนินการ",
                    "recorder_name": "ผู้ทดสอบ",
                },
                as_user=uname,
            )
            self.assertEqual(st_cross_fault, 403, (uname, other_k))

    def test_02_multi_khaeng_km_scoping_unknown_sender_binding_and_live_since(self) -> None:
        import datetime as dt

        conn = self.ctx.connect()
        try:
            # หา กม. ที่ซ้อนระยะ <= 50 ม. ระหว่างขอนแก่นกับแขวงอื่น (9 เครื่องขอนแก่นตามมติ ง)
            overlap = conn.execute(
                """
                SELECT a.id AS kk_id, a.km AS kk_km, b.id AS other_id, b.km AS other_km, b.khaeng AS other_khaeng
                FROM gate a
                JOIN gate b ON b.khaeng <> 'ขอนแก่น' AND b.is_active = 1
                WHERE a.khaeng = 'ขอนแก่น' AND a.is_active = 1
                  AND ABS(a.km_meters - b.km_meters) <= 50.0
                ORDER BY ABS(a.km_meters - b.km_meters)
                LIMIT 1
                """
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(overlap, "Expected overlapping KM within 50m between Khon Kaen and another khaeng")

        # 1. ส่งรายงานที่ระบุแขวงอื่น + กม. ที่ซ้อนกันกับขอนแก่น -> ต้องจับคู่เข้าเฉพาะแขวงนั้น ห้ามโดนขอนแก่น
        target_k = overlap["other_khaeng"]
        target_user = {"ลำชี": "lamchi", "นครสวรรค์": "nakhonsawan", "ลำปาง": "lampang", "แก่งคอย": "kaengkhoi"}[target_k]
        res_scoped_st, res_scoped = self.request_json(
            "POST",
            "/api/line-reports",
            {
                "raw_text": (
                    f"รายงานประจำวันที่ 6 ธ.ค. 69 แขวง{target_k}\n"
                    f"1) กม.{overlap['other_km']} คานลงช้า โทรเลข สค.01 ลว.6 ธ.ค.69 รอดำเนินการ\n"
                ),
                "recorder_name": "ทดสอบแยกแขวง",
            },
            as_user=target_user,
        )
        self.assertEqual(res_scoped_st, 201)
        self.assertEqual(len(res_scoped["created_proposals"]), 1)
        p_scoped = res_scoped["created_proposals"][0]
        self.assertEqual(p_scoped["khaeng_name"], target_k)
        self.assertEqual(p_scoped["gate_id"], overlap["other_id"])
        self.assertNotEqual(p_scoped["gate_id"], overlap["kk_id"])

        # 2. ข้อความจาก LINE webhook ที่ไม่ระบุแขวงและผู้ส่งยังไม่ผูก -> เก็บเป็น 'ไม่รู้แขวง' และไม่สร้างข้อเสนอ
        ts_after = int(dt.datetime(2026, 12, 6, 9, 0, tzinfo=dt.timezone(dt.timedelta(hours=7))).timestamp() * 1000)
        ts_before = int(dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.timezone(dt.timedelta(hours=7))).timestamp() * 1000)

        def send_webhook(payload_dict: dict) -> tuple[int, dict]:
            raw = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
            return self.request_json("POST", "/webhook/line", body=raw, headers={"X-Line-Signature": sign_line(raw, self.secret)}, as_user=None)

        st_unk, res_unk = send_webhook({
            "events": [{
                "type": "message",
                "webhookEventId": "ev-mk-unk-1",
                "timestamp": ts_after,
                "source": {"type": "group", "groupId": "Cmulti1", "userId": "U-sender-lc"},
                "message": {"id": "m-mk-unk-1", "type": "text", "text": "กม.240+100.00 คานลงช้า โทรเลข ลช.88"},
            }]
        })
        self.assertEqual(st_unk, 200)
        self.assertEqual(res_unk["stored"], 1)

        _, boot1 = self.request_json("GET", "/api/bootstrap", as_user="lamchi")
        unk_msg = next(m for m in boot1["line_messages"] if m["line_message_id"] == "m-mk-unk-1")
        self.assertEqual(unk_msg["khaeng_status"], "unknown")
        self.assertTrue(unk_msg["has_sender_id"])
        self.assertNotIn("sender_user_id", unk_msg)
        self.assertEqual([p for p in boot1["proposals"] if p["line_message_id"] == unk_msg["id"]], [])

        # 3. แขวงลำชีกดรับเข้าแขวง + bind_sender=True -> สร้างข้อเสนอ + ผูกผู้ส่งไว้ใช้ครั้งถัดไป
        st_asg, res_asg = self.request_json(
            "POST",
            f"/api/line-messages/{unk_msg['id']}/assign-khaeng",
            {"recorder_name": "เจ้าหน้าที่ลำชี", "bind_sender": True},
            as_user="lamchi",
        )
        self.assertEqual(st_asg, 200)
        self.assertEqual(res_asg["line_message"]["sender_bound_khaeng"], "ลำชี")
        self.assertEqual(len(res_asg["created_proposals"]), 1)
        self.assertEqual(res_asg["created_proposals"][0]["khaeng_name"], "ลำชี")

        # 4. ข้อความถัดไปจากผู้ส่งเดิมที่ไม่บอกแขวง -> ต้องจำจาก sender binding ว่าเป็น ลำชี
        st_bnd, res_bnd = send_webhook({
            "events": [{
                "type": "message",
                "webhookEventId": "ev-mk-bnd-2",
                "timestamp": ts_after + 60000,
                "source": {"type": "group", "groupId": "Cmulti1", "userId": "U-sender-lc"},
                "message": {"id": "m-mk-bnd-2", "type": "text", "text": "กม.245+200.00 คานไม่ลง โทรเลข ลช.89"},
            }]
        })
        self.assertEqual(st_bnd, 200)
        self.assertEqual(res_bnd["stored"], 1)
        _, boot_bnd = self.request_json("GET", "/api/bootstrap", as_user="lamchi")
        bnd_msg = next(m for m in boot_bnd["line_messages"] if m["line_message_id"] == "m-mk-bnd-2")
        self.assertEqual(bnd_msg["khaeng_name"], "ลำชี")
        self.assertEqual(len([p for p in boot_bnd["proposals"] if p["line_message_id"] == bnd_msg["id"]]), 1)

        # 5. ข้อความจากผู้ส่งที่ผูกกับ ลำชี แต่ในข้อความระบุแขวง ลำปาง (ขัดแย้ง) -> ไม่รู้แขวง และไม่สร้างข้อเสนอ
        st_conf, res_conf = send_webhook({
            "events": [{
                "type": "message",
                "webhookEventId": "ev-mk-conf-3",
                "timestamp": ts_after + 120000,
                "source": {"type": "group", "groupId": "Cmulti1", "userId": "U-sender-lc"},
                "message": {"id": "m-mk-conf-3", "type": "text", "text": "แขวงลำปาง กม.621+204.80 คานลงช้า โทรเลข ลป.77"},
            }]
        })
        self.assertEqual(st_conf, 200)
        self.assertEqual(res_conf["stored"], 1)
        _, boot2 = self.request_json("GET", "/api/bootstrap", as_user="hq")
        conf_msg = next(m for m in boot2["line_messages"] if m["line_message_id"] == "m-mk-conf-3")
        self.assertEqual(conf_msg["khaeng_status"], "conflict")
        self.assertEqual([p for p in boot2["proposals"] if p["line_message_id"] == conf_msg["id"]], [])

        # 6. ข้อความวันที่ก่อน live_since (2026-12-01 < 2026-12-03) ของแขวงใหม่ -> ห้ามสร้างข้อเสนอ
        st_old, res_old = send_webhook({
            "events": [{
                "type": "message",
                "webhookEventId": "ev-mk-old-4",
                "timestamp": ts_before,
                "source": {"type": "group", "groupId": "Cmulti1", "userId": "U-other"},
                "message": {"id": "m-mk-old-4", "type": "text", "text": "แขวงแก่งคอย กม.125+100.00 คานลงช้า โทรเลข กค.11"},
            }]
        })
        self.assertEqual(st_old, 200)
        self.assertEqual(res_old["stored"], 1)
        _, boot3 = self.request_json("GET", "/api/bootstrap", as_user="kaengkhoi")
        old_msg = next(m for m in boot3["line_messages"] if m["line_message_id"] == "m-mk-old-4")
        self.assertEqual([p for p in boot3["proposals"] if p["line_message_id"] == old_msg["id"]], [])

    def test_03_initial_confirm_answer_import_batch_edit_and_retire(self) -> None:
        # 1. ยืนยันรายวันของแขวงใหม่ก่อนยืนยันเหตุค้างชุดแรก -> 400
        st_pre, _ = self.request_json(
            "POST",
            "/api/daily-confirmations",
            {"confirm_date": "2026-12-06", "method": "no_new_fault", "recorder_name": "นส.ลำชี"},
            as_user="lamchi",
        )
        self.assertEqual(st_pre, 400)

        st_init, _ = self.request_json(
            "POST",
            "/api/initial-confirmations",
            {"recorder_name": "นส.ลำชี"},
            as_user="lamchi",
        )
        self.assertEqual(st_init, 200)

        st_daily, _ = self.request_json(
            "POST",
            "/api/daily-confirmations",
            {"confirm_date": "2026-12-06", "method": "no_new_fault", "recorder_name": "นส.ลำชี"},
            as_user="lamchi",
        )
        self.assertEqual(st_daily, 200)

        # 2. นำเข้าคำตอบของแขวงลำปางที่มี 2 ช่องบนเครื่องเดียวกัน + ข้อภาพรวม Q1 -> Q1 ข้าม, สร้าง 2 ข้อเสนอ
        _, boot = self.request_json("GET", "/api/bootstrap", as_user="lampang")
        editable_fields = ("ton", "between_stations", "gate_type", "open_date", "brand", "system_type", "caretaker", "warranty", "posts", "note")
        gate_with_flags = next(
            g for g in boot["gates"]
            if g["khaeng"] == "ลำปาง"
            and len([f for f in (g.get("pending_flags") or []) if f["field_name"] in editable_fields]) >= 2
        )
        editable_flags = [f for f in gate_with_flags["pending_flags"] if f["field_name"] in editable_fields]
        flag_a, flag_b = editable_flags[0], editable_flags[1]
        val_for = lambda fname, tag: ("ข.1" if fname == "gate_type" else ("10 พ.ย. 2560" if fname == "open_date" else f"ค่าที่ยืนยันแล้ว-{tag}"))

        st_imp, res_imp = self.request_json(
            "POST",
            "/api/registry-answers/import",
            {
                "recorder_name": "นส.ลำปาง",
                "source_label": "คำตอบลำปาง ชุดที่ 1",
                "items": [
                    {"question_code": "Q1", "topic": "จำนวนรวม", "answer": "ถูกต้อง"},
                    {
                        "question_code": flag_a["question_code"],
                        "gate_id": gate_with_flags["id"],
                        "km": gate_with_flags["km"],
                        "field_name": flag_a["field_name"],
                        "new_value": val_for(flag_a["field_name"], "A"),
                        "reason": "ยืนยันจากคำตอบ",
                    },
                    {
                        "question_code": flag_b["question_code"],
                        "gate_id": gate_with_flags["id"],
                        "km": gate_with_flags["km"],
                        "field_name": flag_b["field_name"],
                        "new_value": val_for(flag_b["field_name"], "B"),
                        "reason": "ยืนยันจากคำตอบ",
                    },
                ],
            },
            as_user="lampang",
        )
        self.assertEqual(st_imp, 201)
        self.assertEqual(res_imp["skipped_general"], 1)
        self.assertEqual(len(res_imp["created_proposals"]), 2)
        p_flag_a = res_imp["created_proposals"][0]

        # ยืนยันเฉพาะข้อแรกผ่าน confirm-batch -> ป้าย flag_a หาย, ป้าย flag_b บนเครื่องเดิมต้องยังอยู่!
        st_bat, res_bat = self.request_json(
            "POST",
            "/api/proposals/confirm-batch",
            {"proposal_ids": [p_flag_a["id"]], "recorder_name": "นส.ลำปาง"},
            as_user="lampang",
        )
        self.assertEqual(st_bat, 200)
        self.assertEqual(res_bat["confirmed_count"], 1)

        _, g_after = self.request_json("GET", f"/api/gates/{gate_with_flags['id']}", as_user="lampang")
        rem_codes = {f["question_code"] for f in g_after["pending_flags"]}
        self.assertNotIn(flag_a["question_code"], rem_codes)
        self.assertIn(flag_b["question_code"], rem_codes)
        self.assertTrue(any(h["field_name"] == flag_a["field_name"] and h["source_label"] == "คำตอบลำปาง ชุดที่ 1" for h in g_after["registry_history"]))

        # 3. แก้ทะเบียนด้วยมือ: แก้ brand ได้ + ลง history, แก้ km/is_active ต้อง 403
        st_ed_ok, _ = self.request_json(
            "POST",
            f"/api/gates/{gate_with_flags['id']}/edit",
            {"changes": {"brand": "ทดสอบยี่ห้อใหม่"}, "reason": "ตรวจหน้างาน", "recorder_name": "นส.ลำปาง"},
            as_user="lampang",
        )
        self.assertEqual(st_ed_ok, 200)
        st_ed_km, _ = self.request_json(
            "POST",
            f"/api/gates/{gate_with_flags['id']}/edit",
            {"changes": {"km": "999+000.00"}, "reason": "ลองแก้ กม.", "recorder_name": "นส.ลำปาง"},
            as_user="lampang",
        )
        self.assertEqual(st_ed_km, 403)
        st_ed_act, _ = self.request_json(
            "POST",
            f"/api/gates/{gate_with_flags['id']}/edit",
            {"changes": {"is_active": 0}, "reason": "ลองลบ", "recorder_name": "นส.ลำปาง"},
            as_user="lampang",
        )
        self.assertEqual(st_ed_act, 403)

        # 4. เครื่องกั้นยกเลิกแล้ว: เปิดเหตุขัดข้องตรงๆ ต้องไม่ได้ (400), แต่เสนอเปิดกลับแล้วยืนยัน -> กลับมา active
        retired_lc = next(g for g in boot["retired_gates"] if g["khaeng"] == "ลำชี")
        st_ret_flt, _ = self.request_json(
            "POST",
            "/api/faults",
            {
                "gate_id": retired_lc["id"],
                "report_telegram": "ลช.90",
                "reported_at": "2026-12-06",
                "symptom": "คานลงช้า",
                "cause": "ระบบไฟฟ้า",
                "usability": "ใช้ไม่ได้",
                "watchkeeper_status": "ยังไม่จัด",
                "repair_status": "รอดำเนินการ",
                "recorder_name": "นส.ลำชี",
            },
            as_user="lamchi",
        )
        self.assertEqual(st_ret_flt, 400)

        st_pr, res_pr = self.request_json(
            "POST",
            f"/api/gates/{retired_lc['id']}/propose-reactivate",
            {"reason": "ยังใช้งานจริง", "gate_status": "ปกติ", "recorder_name": "นส.ลำชี"},
            as_user="lamchi",
        )
        self.assertEqual(st_pr, 201)
        react_prop_id = res_pr["proposals"][0]["id"]

        st_rc, _ = self.request_json(
            "POST",
            "/api/proposals/confirm-batch",
            {"proposal_ids": [react_prop_id], "recorder_name": "นส.ลำชี"},
            as_user="lamchi",
        )
        self.assertEqual(st_rc, 200)
        _, g_react = self.request_json("GET", f"/api/gates/{retired_lc['id']}", as_user="lamchi")
        self.assertEqual(g_react["gate"]["is_active"], 1)
        self.assertEqual(g_react["gate"]["gate_status"], "ปกติ")

    def test_04_admin_account_writes_any_khaeng_and_must_pick_khaeng(self) -> None:
        """บัญชี superuser (สิทธิ์ admin) แก้ได้ทุกแขวง แต่ต้องมีชื่อผู้บันทึก และต้องบอกว่าทำแทนแขวงไหนเมื่อคำสั่งไม่ได้ชี้เครื่องกั้น"""
        st_me, me = self.request_json("GET", "/api/auth/me", as_user="superuser")
        self.assertEqual(st_me, 200)
        self.assertEqual(me["account"]["role"], "admin")
        self.assertIsNone(me["account"]["khaeng"])

        _, boot = self.request_json("GET", "/api/bootstrap", as_user="superuser")
        gate_by_khaeng = {}
        for g in boot["gates"]:
            gate_by_khaeng.setdefault(g["khaeng"], g)

        # แก้ทะเบียนได้ทุกแขวง ประวัติจดว่าเป็นบัญชี superuser แยกจาก "admin" ที่หมายถึงคำสั่งบนเครื่อง
        for k in ("ลำปาง", "ลำชี"):
            st, _ = self.request_json(
                "POST",
                f"/api/gates/{gate_by_khaeng[k]['id']}/edit",
                {"changes": {"note": f"admin แก้ {k}"}, "reason": "ทดสอบ admin", "recorder_name": "กาน"},
                as_user="superuser",
            )
            self.assertEqual(st, 200, k)
        _, boot2 = self.request_json("GET", "/api/bootstrap", as_user="superuser")
        admin_rows = [h for h in boot2["registry_history"] if h["account_username"] == "superuser"]
        self.assertEqual({h["gate_id"] for h in admin_rows}, {gate_by_khaeng["ลำปาง"]["id"], gate_by_khaeng["ลำชี"]["id"]})

        # ไม่มีชื่อผู้บันทึก -> 400
        st_norec, _ = self.request_json(
            "POST",
            f"/api/gates/{gate_by_khaeng['ลำปาง']['id']}/edit",
            {"changes": {"note": "x"}, "reason": "x"},
            as_user="superuser",
        )
        self.assertEqual(st_norec, 400)

        # คำสั่งที่ไม่ชี้เครื่องกั้น: ไม่บอกแขวง หรือบอกแขวงที่ไม่มีบัญชีแขวง -> 400
        st_nok, res_nok = self.request_json("POST", "/api/initial-confirmations", {"recorder_name": "กาน"}, as_user="superuser")
        self.assertEqual(st_nok, 400)
        self.assertIn("แขวง", res_nok["error"])
        st_bad, _ = self.request_json(
            "POST", "/api/initial-confirmations", {"recorder_name": "กาน", "acting_khaeng": "ทุ่งสง"}, as_user="superuser"
        )
        self.assertEqual(st_bad, 400)

        # บอกแขวงแล้วทำแทนได้ และจดบัญชี admin
        st_ok, _ = self.request_json(
            "POST", "/api/initial-confirmations", {"recorder_name": "กาน", "acting_khaeng": "แก่งคอย"}, as_user="superuser"
        )
        self.assertEqual(st_ok, 200)
        _, boot3 = self.request_json("GET", "/api/bootstrap", as_user="hq")
        ks = {s["khaeng_name"]: s for s in boot3["khaeng_settings"]}
        self.assertIsNotNone(ks["แก่งคอย"]["initial_confirmed_at"])
        self.assertEqual(ks["แก่งคอย"]["initial_confirmed_account"], "superuser")

        # บัญชีฝ่ายยังดูอย่างเดียว แม้ส่งชื่อแขวงมา
        st_hq, _ = self.request_json(
            "POST", "/api/initial-confirmations", {"recorder_name": "ผอ.", "acting_khaeng": "ลำปาง"}, as_user="hq"
        )
        self.assertEqual(st_hq, 403)

class TestLineIngestRealPatterns(unittest.TestCase):
    """ชุดทดสอบพฤติกรรมจากรูปแบบข้อมูลจริงของ LINE และ OCR (ไม่ใช้ข้อมูลจริงหรือ PII)"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmpdir.name)
        cls.db_path = tmp / "real_patterns.db"
        cls.images_dir = tmp / "images"
        cls.secret = "pattern-channel-secret"
        cls.internal_secret = "pattern-internal-secret"
        cls.ctx = srv.AppContext(
            root=ROOT,
            db_path=cls.db_path,
            images_dir=cls.images_dir,
            sql_path=None,
            channel_secret=cls.secret,
            internal_secret=cls.internal_secret,
            allow_reset=True,
        )
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(cls.ctx))
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookies = _setup_test_passwords_and_login(cls.ctx, cls.base_url)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)
        cls._tmpdir.cleanup()

    def request_json(
        self,
        method: str,
        path: str,
        body: dict | bytes | None = None,
        headers: dict[str, str] | None = None,
        as_user: str | None = "khonkaen",
    ) -> tuple[int, dict]:
        req_headers = dict(headers or {})
        if as_user and "Cookie" not in req_headers and not path.startswith("/webhook/") and not path.startswith("/api/internal/"):
            cookie = self.cookies.get(as_user)
            if cookie:
                req_headers["Cookie"] = cookie
        raw: bytes | None = None
        if isinstance(body, bytes):
            raw = body
        elif body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(f"{self.base_url}{path}", data=raw, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def reset_and_login(self) -> None:
        st, _ = self.request_json("POST", "/api/reset", {}, as_user="khonkaen")
        self.assertEqual(st, 200)
        type(self).cookies = _setup_test_passwords_and_login(self.ctx, self.base_url)

    def test_resolved_item_date_fallback_and_confirm_cancelled_at(self) -> None:
        self.reset_and_login()
        sample_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        sample_b64 = base64.b64encode(sample_png).decode("ascii")
        auth_h = {"Authorization": f"Bearer {self.internal_secret}"}

        st, res = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "mock-res-dates-1",
                "webhookEventId": "ev-res-dates-1",
                "receivedAt": "2026-12-11T08:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini-3.6-flash",
                "ocrResult": {
                    "is_daily_report": True,
                    "image_category": "daily_report",
                    "khaeng_name": "แขวงบำรุงรักษาอาณัติสัญญาณขอนแก่น (สสญ.ขอ.)",
                    "report_date": "11 ธันวาคม 2569",
                    "resolved_items": [
                        {
                            "km": "537+279.35",
                            "symptom_or_cause": "คานลงแล้วไม่ขึ้น / เฟืองภายในขัด",
                            "open_telegram": "",
                            "open_date": "",
                            "close_telegram": "ท.สม.01",
                            "close_date": "10 ธ.ค. 69",
                            "close_time": "20.30 น.",
                        },
                        {
                            "km": "539+715.50",
                            "symptom_or_cause": "คานลงช้า",
                            "open_telegram": "ท.สม.02",
                            "open_date": "6 ธ.ค. 69",
                            "close_telegram": "ท.สม.03",
                            "close_date": "7 ธ.ค. 69",
                            "close_time": "10.00 น.",
                        },
                    ],
                },
            },
            headers=auth_h,
        )
        self.assertEqual(st, 201)
        props = res["created_proposals"]
        self.assertEqual(len(props), 2)

        prop_a = next(p for p in props if p["raw_km"] == "537+279.35")
        # ไม่มีเหตุเปิด ไม่มีโทรเลขแจ้งและวันแจ้ง: เก็บเป็นประวัติของเครื่อง ไม่แต่งเหตุหรือวันแจ้งขึ้นมา (issue #61)
        self.assertEqual(prop_a["status"], "auto_applied")
        payload_a = json.loads(prop_a["proposed_payload_json"])
        self.assertEqual(payload_a["close_date"], "10 ธ.ค. 69")
        self.assertTrue(payload_a["history_only"])
        self.assertIn("ไม่ระบุวันแจ้งขัดข้อง", payload_a["note"])

        prop_b = next(p for p in props if p["raw_km"] == "539+715.50")
        self.assertEqual(prop_b["status"], "auto_applied")  # วันแจ้ง + วันปิด + โทรเลขครบ ถูกนำเข้าอัตโนมัติ

        st_cb, _ = self.request_json(
            "POST",
            f"/api/proposals/{prop_b['id']}/review",
            {"action": "confirm", "recorder_name": "ผู้ทดสอบ"},
        )
        self.assertEqual(st_cb, 409)

        _, boot = self.request_json("GET", "/api/bootstrap")
        self.assertFalse([f for f in boot["faults"] if f.get("source_proposal_id") == prop_a["id"]])
        e_a = next(e for e in boot["gate_events"] if e["proposal_id"] == prop_a["id"])
        f_b = next(f for f in boot["faults"] if f.get("source_proposal_id") == prop_b["id"])
        self.assertEqual((e_a["event_date"], e_a["cancel_telegram"]), ("2026-12-10", "ท.สม.01"))
        self.assertEqual(f_b["reported_at"], "2026-12-06")
        self.assertEqual(f_b["cancelled_at"], "2026-12-07")

    def test_parse_date_to_iso_weekday_prefix(self) -> None:
        self.assertEqual(srv.parse_date_to_iso("ประจำวันศุกร์ที่ 11 ธันวาคม 2569"), "2026-12-11")
        self.assertEqual(srv.parse_date_to_iso("พฤหัสบดี ที่ 3 ธันวาคม 2569"), "2026-12-03")
        self.assertEqual(plr.date_to_iso("ประจำวันศุกร์ที่ 11 ธันวาคม 2569"), "2026-12-11")

    def test_extract_cause_no_bare_kan_guess(self) -> None:
        self.assertEqual(plr.extract_cause("คานลงแล้วไม่ขึ้น / เครื่องนับเพลาล้อ DP2/4"), "ระบบควบคุม")
        self.assertEqual(plr.extract_cause("คานลงแล้วไม่ขึ้น"), "ไม่ทราบสาเหตุ")
        self.assertEqual(plr.extract_cause("คานต้น บี. ไม่ลง / เฟืองภายในขัด"), "กลไกคาน")
        self.assertEqual(plr.extract_cause("มอเตอร์เสีย"), "กลไกคาน")

    def test_khaeng_aliases_and_non_gate_filter_and_by_scope_suffix(self) -> None:
        self.assertEqual(plr.normalize_khaeng_name("แขวง สสญ.ฉท."), "ฉะเชิงเทรา")
        self.assertEqual(plr.normalize_khaeng_name("สสญ.ฉท."), "ฉะเชิงเทรา")
        self.assertEqual(plr.normalize_khaeng_name("แขวง สสญ.ศศ."), "ศรีราชา")

        conn = self.ctx.connect()
        try:
            gates = srv.rows_to_dicts(conn.execute("SELECT * FROM gate WHERE khaeng = 'ขอนแก่น' AND is_active = 1").fetchall())
        finally:
            conn.close()

        ocr_payload = {
            "is_daily_report": True,
            "image_category": "daily_report",
            "khaeng_name": "แขวงบำรุงรักษาอาณัติสัญญาณขอนแก่น (สสญ.ขอ.)",
            "report_date": "11 ธันวาคม 2569",
            "by_scope": [
                {
                    "scope": "นอกเขตโครงการทางคู่ ขอนแก่น – หนองคาย",
                    "total": 98,
                    "normal": 96,
                    "faulty": 2,
                    "by_type": [
                        {"gate_type": "ก.1", "total": 10, "normal": 10, "faulty": 0},
                        {"gate_type": "เซ็นเซอร์ไฟกระพริบ", "total": 4, "normal": 0, "faulty": 4},
                    ],
                },
                {
                    "scope": "ในเขตโครงการทางคู่ ขอนแก่น – หนองคาย",
                    "total": 82,
                    "normal": 80,
                    "faulty": 2,
                    "by_type": [
                        {"gate_type": "ก.1", "total": 6, "normal": 6, "faulty": 0},
                    ],
                },
            ],
            "open_fault_items": [
                {
                    "order": 1,
                    "gate_type": "เซ็นเซอร์ไฟกระพริบ",
                    "km": "",
                    "symptom": "ชำรุดทั้ง 4 แห่ง",
                    "note": "อุปกรณ์เสริมไม่ควรเข้าข้อเสนอ",
                },
                {
                    "order": 2,
                    "gate_type": "ข.1",
                    "km": "539+715.50",
                    "symptom": "คานลงช้า",
                    "repair_status": "กำลังดำเนินการ",
                },
            ],
            "resolved_items": [
                {
                    "gate_type": "ข.1",
                    "km": "539+715.50",
                    "symptom_or_cause": "คานลงช้า",
                    "close_telegram": "ท.สม.09",
                    "close_date": "11 ธ.ค. 69",
                },
            ],
        }
        res = plr.generate_proposals_from_ocr_payload(ocr_payload, gates, [])
        props = res["proposals"]
        item_props = [p for p in props if p["proposal_kind"] != "registry_change"]
        self.assertEqual(len(item_props), 1)
        self.assertTrue(item_props[0]["proposed_payload"]["is_closed_today"])

        mismatch_props = [p for p in props if p.get("registry_change_kind") == "type_count_mismatch"]
        mismatch_types = {p["proposed_payload"]["gate_type"] for p in mismatch_props}
        self.assertIn("ก.1", mismatch_types)
        self.assertNotIn("เซ็นเซอร์ไฟกระพริบ", mismatch_types)

    def test_text_telegram_formats_and_classify_line_text(self) -> None:
        tel1, dt1 = plr.extract_telegram_and_date(
            "กม.118+072 ตาม ท.นสน.นบ. เลขที่ 03 ลงวันที่ 08 พ.ย. 2569 สายเคเบิลชำรุด"
        )
        self.assertIn("นสน.นบ.", tel1)
        self.assertIn("03", tel1)
        self.assertEqual(dt1, "08 พ.ย. 2569")

        tel2, dt2 = plr.extract_telegram_and_date(
            "กม.632+196.00 ถูกโจรกรรม โทรเลข มท. 8  ลว.08 ส.ค. 67"
        )
        self.assertEqual(tel2, "มท. 8")
        self.assertEqual(dt2, "08 ส.ค. 67")

        self.assertEqual(srv.classify_line_text("ช่วยตรวจสอบยืนยันหน่อยว่าเครื่องกั้นถนนทำงานปกติไหม"), "other")
        self.assertEqual(srv.classify_line_text("ระบบเครื่องกั้นถนนที่ กม ดังกล่าวทำงานปกติครับ"), "other")
        self.assertEqual(srv.classify_line_text("กม.297+736.85 เครื่องกั้นยังไม่ลงและไฟวาบไม่ติด"), "incident")

    def test_ocr_failed_image_no_24h_delete_and_idempotent_ocr_update(self) -> None:
        self.reset_and_login()
        sample_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        sample_b64 = base64.b64encode(sample_png).decode("ascii")
        auth_h = {"Authorization": f"Bearer {self.internal_secret}"}

        st_fail, res_fail = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "mock-img-retry-1",
                "webhookEventId": "ev-img-retry-1",
                "receivedAt": "2026-12-14T09:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "failed",
                "ocrEngine": "gemini:models/gemini-3.6-flash",
                "ocrResult": None,
            },
            headers=auth_h,
        )
        self.assertEqual(st_fail, 201)
        li_fail = res_fail["line_image"]
        self.assertEqual(li_fail["image_category"], "unreadable")
        self.assertIsNone(li_fail["expires_at"])
        img_file = self.images_dir / li_fail["file_path"]
        self.assertTrue(img_file.is_file())

        conn = self.ctx.connect()
        try:
            cleanup_res = srv.run_image_retention_cleanup(
                conn,
                self.images_dir,
                now_dt=srv.parse_iso_datetime("2026-12-15T10:00:00+07:00"),
            )
            self.ctx.commit_and_export(conn)
        finally:
            conn.close()
        self.assertEqual(cleanup_res["deleted_other_24h"], 0)
        self.assertTrue(img_file.is_file())

        st_done, res_done = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "mock-img-retry-1",
                "webhookEventId": "ev-img-retry-1",
                "receivedAt": "2026-12-14T09:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini:models/gemini-3.6-flash",
                "ocrResult": {
                    "is_daily_report": True,
                    "image_category": "daily_report",
                    "khaeng_name": "ขอนแก่น",
                    "report_date": "14 ธ.ค. 69",
                    "open_fault_items": [
                        {
                            "km": "539+715.50",
                            "symptom": "คานลงช้า",
                            "cause": "ระบบไฟฟ้า",
                            "repair_status": "กำลังดำเนินการ",
                            "telegram": "ท.สม.14",
                            "fault_date": "14 ธ.ค. 69",
                        }
                    ],
                },
            },
            headers=auth_h,
        )
        self.assertEqual(st_done, 200)
        self.assertTrue(res_done.get("updated_from_ocr"))
        li_done = res_done["line_image"]
        self.assertEqual(li_done["ocr_status"], "done")
        self.assertEqual(li_done["khaeng_name"], "ขอนแก่น")
        self.assertEqual(li_done["triage_status"], "report_ready")
        self.assertEqual(len(res_done["created_proposals"]), 1)
        self.assertEqual(res_done["created_proposals"][0]["status"], "auto_applied")


class TestLevel2AutoApply(unittest.TestCase):
    """ทดสอบการลดงานกดระดับ 2: ตัดความคืบหน้าซ้ำ, ยืนยันประจำวันอัตโนมัติ, นำเข้า 3 แบบ, Undo, และจัดชุดรูป"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmpdir.name)
        cls.db_path = tmp / "level2_test.db"
        cls.images_dir = tmp / "images"
        cls.secret = "level2-channel-secret"
        cls.internal_secret = "level2-internal-secret"
        cls.live_since = "2026-12-03T00:00:00+07:00"
        cls.ctx = srv.AppContext(
            root=ROOT,
            db_path=cls.db_path,
            images_dir=cls.images_dir,
            sql_path=None,
            channel_secret=cls.secret,
            internal_secret=cls.internal_secret,
            allow_reset=True,
        )
        ik.import_into_existing_db(cls.db_path, live_since=cls.live_since)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(cls.ctx))
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookies = _setup_test_passwords_and_login(cls.ctx, cls.base_url)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)
        cls._tmpdir.cleanup()

    def request_json(
        self,
        method: str,
        path: str,
        body: dict | bytes | None = None,
        headers: dict[str, str] | None = None,
        as_user: str | None = "khonkaen",
    ) -> tuple[int, dict]:
        req_headers = dict(headers or {})
        if as_user and "Cookie" not in req_headers and not path.startswith("/webhook/") and not path.startswith("/api/internal/"):
            cookie = self.cookies.get(as_user)
            if cookie:
                req_headers["Cookie"] = cookie
        raw: bytes | None = None
        if isinstance(body, bytes):
            raw = body
        elif body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(f"{self.base_url}{path}", data=raw, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def reset_and_login(self) -> None:
        st, _ = self.request_json("POST", "/api/reset", {}, as_user="khonkaen")
        self.assertEqual(st, 200)
        ik.import_into_existing_db(self.db_path, live_since=self.live_since)
        type(self).cookies = _setup_test_passwords_and_login(self.ctx, self.base_url)

    def _sample_png_b64(self) -> str:
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        return base64.b64encode(png).decode("ascii")

    def test_01_noop_progress_skipped_zero_fault_daily_confirm_and_dismissed_type_mismatch(self) -> None:
        self.reset_and_login()
        auth_h = {"Authorization": f"Bearer {self.internal_secret}"}
        sample_b64 = self._sample_png_b64()

        # 1. ส่งรายงานประจำวันที่มี 497+029.00 (ตรงกับเหตุเปิดค้างเดิมทุกช่อง -> has_change=False)
        #    และยอด ชนิด ก.1 ไม่ตรงทะเบียน (สร้าง type_count_mismatch) -> 497+029.00 ต้องถูกข้ามไม่สร้างข้อเสนอซ้ำ
        st1, r1 = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "l2-img-noop-1",
                "webhookEventId": "ev-l2-noop-1",
                "receivedAt": "2026-12-15T07:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini:models/gemini-3.6-flash",
                "ocrResult": {
                    "is_daily_report": True,
                    "image_category": "daily_report",
                    "khaeng_name": "ขอนแก่น",
                    "report_date": "15 ธ.ค. 69",
                    "by_scope": [
                        {
                            "scope": "นอกทางคู่",
                            "by_type": [{"gate_type": "ก.2", "total": 99, "normal": 99, "faulty": 0}],
                        }
                    ],
                    "open_fault_items": [
                        {
                            "km": "497+029.00",
                            "symptom": "คานลงแล้วไม่ขึ้น",
                            "repair_status": "รอดำเนินการ",
                            "telegram": "สง.13",
                            "fault_date": "17 ส.ค. 69",
                        }
                    ],
                },
            },
            headers=auth_h,
        )
        self.assertEqual(st1, 201)
        self.assertEqual(r1["auto_applied_count"], 0)
        kinds = [p["proposal_kind"] for p in r1["created_proposals"]]
        self.assertNotIn("fault_progress", kinds)
        self.assertEqual(kinds, ["registry_change"])
        mismatch_prop = r1["created_proposals"][0]

        # ปัดตกข้อเสนอ type_count_mismatch แล้วส่งรายงานวันถัดไปด้วยเลขเดิม -> ต้องไม่เด้งซ้ำ
        st_dis, _ = self.request_json(
            "POST",
            f"/api/proposals/{mismatch_prop['id']}/review",
            {"action": "dismiss", "recorder_name": "กาน"},
        )
        self.assertEqual(st_dis, 200)

        st2, r2 = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "l2-img-noop-2",
                "webhookEventId": "ev-l2-noop-2",
                "receivedAt": "2026-12-16T07:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini:models/gemini-3.6-flash",
                "ocrResult": {
                    "is_daily_report": True,
                    "image_category": "daily_report",
                    "khaeng_name": "ขอนแก่น",
                    "report_date": "16 ธ.ค. 69",
                    "by_scope": [
                        {
                            "scope": "นอกทางคู่",
                            "by_type": [{"gate_type": "ก.2", "total": 99, "normal": 99, "faulty": 0}],
                        }
                    ],
                    "open_fault_items": [],
                },
            },
            headers=auth_h,
        )
        self.assertEqual(st2, 201)
        self.assertEqual(r2["created_proposals"], [])

        # ถ้าเลขในรายงานเปลี่ยน (99 -> 98) -> สร้างข้อเสนอปรับทะเบียนใหม่ได้ตามปกติ
        st3, r3 = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "l2-img-noop-3",
                "webhookEventId": "ev-l2-noop-3",
                "receivedAt": "2026-12-17T07:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini:models/gemini-3.6-flash",
                "ocrResult": {
                    "is_daily_report": True,
                    "image_category": "daily_report",
                    "khaeng_name": "ขอนแก่น",
                    "report_date": "17 ธ.ค. 69",
                    "by_scope": [
                        {
                            "scope": "นอกทางคู่",
                            "by_type": [{"gate_type": "ก.2", "total": 98, "normal": 98, "faulty": 0}],
                        }
                    ],
                    "open_fault_items": [],
                },
            },
            headers=auth_h,
        )
        self.assertEqual(st3, 201)
        self.assertEqual(len(r3["created_proposals"]), 1)

        # เช็กว่าทั้ง 15, 16, 17 ธ.ค. ถูกบันทึก daily_confirmation (line_auto) แม้วันที่ 16 ไม่มีเหตุใหม่
        _, boot = self.request_json("GET", "/api/bootstrap")
        auto_dates = {
            c["confirm_date"]
            for c in boot["daily_confirmations"]
            if c["khaeng"] == "ขอนแก่น" and c["method"] == "line_auto"
        }
        self.assertTrue({"2026-12-15", "2026-12-16", "2026-12-17"}.issubset(auto_dates))

    def test_02_auto_apply_open_progress_close_exceptions_and_undo(self) -> None:
        self.reset_and_login()
        auth_h = {"Authorization": f"Bearer {self.internal_secret}"}
        sample_b64 = self._sample_png_b64()

        # 1. ทดสอบเปิดเหตุใหม่ (539+715.50), อัปเดตความคืบหน้าที่มีค่าเปลี่ยน (481+724.00 -> รออะไหล่),
        #    และข้อยกเว้น (โทรเลขไม่มีเลขก็เปิดได้, กม. ไม่ตรงทะเบียนรอคนตรวจ)
        st1, r1 = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "l2-img-mix-1",
                "webhookEventId": "ev-l2-mix-1",
                "receivedAt": "2026-12-15T08:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini:models/gemini-3.6-flash",
                "ocrResult": {
                    "is_daily_report": True,
                    "image_category": "daily_report",
                    "khaeng_name": "ขอนแก่น",
                    "report_date": "15 ธ.ค. 69",
                    "open_fault_items": [
                        {
                            "km": "539+715.50",
                            "symptom": "คานลงช้า",
                            "cause": "ระบบไฟฟ้า",
                            "repair_status": "กำลังดำเนินการ",
                            "telegram": "ท.สม.55",
                            "fault_date": "15 ธ.ค. 69",
                        },
                        {
                            "km": "481+724.00",
                            "symptom": "คานลงแล้วไม่ขึ้น",
                            "repair_status": "รออะไหล่",
                            "telegram": "ท.สม.56",
                            "fault_date": "15 ธ.ค. 69",
                        },
                        {
                            "km": "241+515",
                            "symptom": "คานลงช้า",
                            "cause": "ระบบไฟฟ้า",
                            "telegram": "",
                            "fault_date": "15 ธ.ค. 69",
                        },
                        {
                            "km": "สทบ.468/11-22",
                            "symptom": "คานไม่ลง",
                            "telegram": "ท.สม.57",
                        },
                    ],
                },
            },
            headers=auth_h,
        )
        self.assertEqual(st1, 201)
        self.assertEqual(r1["auto_applied_count"], 3)
        p_by_km = {p["raw_km"]: p for p in r1["created_proposals"]}
        self.assertEqual(p_by_km["539+715.50"]["status"], "auto_applied")
        self.assertEqual(p_by_km["481+724.00"]["status"], "auto_applied")
        self.assertEqual(p_by_km["241+515"]["status"], "auto_applied")  # ไม่มีโทรเลขก็ถือว่าชำรุดทันที (issue #61)
        self.assertEqual(p_by_km["สทบ.468/11-22"]["status"], "pending")  # กม./เสา ไม่ตรงทะเบียน

        # 2. ส่งรายงานถัดไปที่ปิดงาน 539+715.50 (resolved_items มีทั้ง open_date และ close_date)
        st2, r2 = self.request_json(
            "POST",
            "/api/internal/line-images",
            {
                "messageId": "l2-img-close-1",
                "webhookEventId": "ev-l2-close-1",
                "receivedAt": "2026-12-15T14:00:00+07:00",
                "mimeType": "image/png",
                "imageBase64": sample_b64,
                "ocrStatus": "done",
                "ocrEngine": "gemini:models/gemini-3.6-flash",
                "ocrResult": {
                    "is_daily_report": True,
                    "image_category": "daily_report",
                    "khaeng_name": "ขอนแก่น",
                    "report_date": "15 ธ.ค. 69",
                    "resolved_items": [
                        {
                            "km": "539+715.50",
                            "symptom_or_cause": "คานลงช้า",
                            "open_telegram": "ท.สม.55",
                            "open_date": "15 ธ.ค. 69",
                            "close_telegram": "ท.สม.58",
                            "close_date": "15 ธ.ค. 69",
                            "close_time": "13.30 น.",
                        }
                    ],
                },
            },
            headers=auth_h,
        )
        self.assertEqual(st2, 201)
        self.assertEqual(r2["auto_applied_count"], 1)
        p_close = r2["created_proposals"][0]
        self.assertEqual(p_close["proposal_kind"], "fault_progress")
        self.assertEqual(p_close["status"], "auto_applied")

        _, boot1 = self.request_json("GET", "/api/bootstrap")
        g539 = next(g for g in boot1["gates"] if g["km"] == "539+715.50")
        self.assertEqual(g539["gate_status"], "ปกติ")
        f539 = next(f for f in boot1["faults"] if f["source_proposal_id"] == p_by_km["539+715.50"]["id"])
        self.assertEqual(f539["cancel_telegram"], "ท.สม.58")
        self.assertEqual(f539["cancelled_at"], "2026-12-15")

        # 3. ตรวจ RBAC ข้ามแขวงตอน Undo -> 403
        st_forb, _ = self.request_json(
            "POST",
            f"/api/proposals/{p_close['id']}/undo",
            {"recorder_name": "คนลำชี"},
            as_user="lamchi",
        )
        self.assertEqual(st_forb, 403)

        # 4. Undo การปิดงาน -> เหตุกลับมาเปิดค้าง และเครื่องกลับมา ชำรุด
        st_undo_close, res_uc = self.request_json(
            "POST",
            f"/api/proposals/{p_close['id']}/undo",
            {"recorder_name": "กาน"},
        )
        self.assertEqual(st_undo_close, 200)
        self.assertEqual(res_uc["proposal"]["status"], "pending")

        _, boot2 = self.request_json("GET", "/api/bootstrap")
        g539_after = next(g for g in boot2["gates"] if g["km"] == "539+715.50")
        self.assertEqual(g539_after["gate_status"], "ชำรุด")
        f539_after = next(f for f in boot2["faults"] if f["id"] == f539["id"])
        self.assertIsNone(f539_after["cancel_telegram"])

        # 5. Undo การเปิดเหตุใหม่ -> เหตุถูกลบ และเครื่องกลับมา ปกติ
        st_undo_open, _ = self.request_json(
            "POST",
            f"/api/proposals/{p_by_km['539+715.50']['id']}/undo",
            {"recorder_name": "กาน"},
        )
        self.assertEqual(st_undo_open, 200)
        _, boot3 = self.request_json("GET", "/api/bootstrap")
        self.assertEqual(next(g for g in boot3["gates"] if g["km"] == "539+715.50")["gate_status"], "ปกติ")
        self.assertFalse(any(f["id"] == f539["id"] for f in boot3["faults"]))

        # 6. ถ้าคนแก้เหตุไปแล้ว แล้วพยายาม Undo ตัว progress (481+724.00) -> ต้องติด 409 Conflict
        p481_id = p_by_km["481+724.00"]["id"]
        f481_id = p_by_km["481+724.00"]["fault_id"]
        st_prog, _ = self.request_json(
            "POST",
            f"/api/faults/{f481_id}/progress",
            {"repair_status": "กำลังดำเนินการ", "note": "คนแก้เพิ่ม", "recorder_name": "กาน"},
        )
        self.assertEqual(st_prog, 200)
        st_conf, _ = self.request_json(
            "POST",
            f"/api/proposals/{p481_id}/undo",
            {"recorder_name": "กาน"},
        )
        self.assertEqual(st_conf, 409)

        # 7. ปัดตกแบบกลุ่ม (dismiss-batch) สำหรับ 241+515 (ย้อนกลับมารอตรวจก่อน) และ สทบ.468/11-22
        st_u241, _ = self.request_json("POST", f"/api/proposals/{p_by_km['241+515']['id']}/undo", {"recorder_name": "กาน"})
        self.assertEqual(st_u241, 200)
        st_db, res_db = self.request_json(
            "POST",
            "/api/proposals/dismiss-batch",
            {"proposal_ids": [p_by_km["241+515"]["id"], p_by_km["สทบ.468/11-22"]["id"]], "recorder_name": "กาน"},
        )
        self.assertEqual(st_db, 200)
        self.assertEqual(res_db["dismissed_count"], 2)

    def test_03_auto_apply_before_initial_confirm_and_image_set_assign_and_unsend_revert(self) -> None:
        self.reset_and_login()
        auth_h = {"Authorization": f"Bearer {self.internal_secret}"}
        sample_b64 = self._sample_png_b64()

        # 1. แขวงที่ยังไม่ยืนยันชุดแรก (ลำชี) + ส่ง imageSet 2 รูปที่ยังไม่รู้แขวง -> กด assign-khaeng ทีเดียวได้ทั้งชุด
        _, boot_lc = self.request_json("GET", "/api/bootstrap", as_user="lamchi")
        lc_gate = next(g for g in boot_lc["gates"] if g["khaeng"] == "ลำชี" and g["is_active"] == 1)

        for idx, extra_item in (
            (1, []),
            (2, [{"km": lc_gate["km"], "symptom": "คานลงช้า", "cause": "ระบบไฟฟ้า", "telegram": "ลช.90", "fault_date": "15 ธ.ค. 69"}]),
        ):
            st_i, r_i = self.request_json(
                "POST",
                "/api/internal/line-images",
                {
                    "messageId": f"l2-set-msg-{idx}",
                    "webhookEventId": f"ev-l2-set-{idx}",
                    "receivedAt": "2026-12-15T09:00:00+07:00",
                    "imageSetId": "set-lc-multi-1",
                    "imageSetIndex": idx,
                    "imageSetTotal": 2,
                    "mimeType": "image/png",
                    "imageBase64": sample_b64,
                    "ocrStatus": "done",
                    "ocrEngine": "gemini:models/gemini-3.6-flash",
                    "ocrResult": {
                        "is_daily_report": True,
                        "image_category": "daily_report",
                        "khaeng_name": "",
                        "report_date": "15 ธ.ค. 69",
                        "open_fault_items": extra_item,
                    },
                },
                headers=auth_h,
            )
            self.assertEqual(st_i, 201)
            if idx == 1:
                first_img_id = r_i["line_image"]["id"]

        st_asg, res_asg = self.request_json(
            "POST",
            f"/api/line-images/{first_img_id}/assign-khaeng",
            {"recorder_name": "นส.ลำชี"},
            as_user="lamchi",
        )
        self.assertEqual(st_asg, 200)
        self.assertEqual(res_asg["assigned_count"], 2)
        self.assertEqual(len(res_asg["created_proposals"]), 1)
        # ตาม A4 เปิดทันทีแม้แขวงลำชียังไม่มี initial_confirmed_at
        self.assertEqual(res_asg["created_proposals"][0]["status"], "auto_applied")

        _, boot_after = self.request_json("GET", "/api/bootstrap", as_user="lamchi")
        self.assertTrue(
            any(f["gate_id"] == lc_gate["id"] and f["cancel_telegram"] is None and f["auto_applied"] == 1 for f in boot_after["faults"])
        )

        # 2. ถ้ารูปที่มี auto_applied ยังไม่ถูกคนแก้แล้วถูก unsend -> ต้องย้อนกลับเหตุขัดข้อง ถอนข้อเสนอ และลบไฟล์
        unsend_file = self.images_dir / res_asg["line_image"]["file_path"]
        self.assertTrue(unsend_file.is_file())
        st_uns, res_uns = self.request_json(
            "POST",
            "/api/internal/line-images/unsend",
            {"messageId": "l2-set-msg-2", "receivedAt": "2026-12-15T09:05:00+07:00"},
            headers=auth_h,
        )
        self.assertEqual(st_uns, 200)
        self.assertEqual(res_uns["deleted_files"], 1)
        _, boot_uns = self.request_json("GET", "/api/bootstrap", as_user="lamchi")
        self.assertFalse(any(f["gate_id"] == lc_gate["id"] and f["cancel_telegram"] is None for f in boot_uns["faults"]))
        self.assertEqual(
            next(p for p in boot_uns["proposals"] if p["id"] == res_asg["created_proposals"][0]["id"])["status"],
            "withdrawn",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

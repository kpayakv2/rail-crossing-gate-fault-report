#!/usr/bin/env python3
"""ชุดทดสอบสำหรับเซิร์ฟเวอร์ API และ LINE webhook (`tools/server.py`)"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import pathlib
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

import server as srv


def sign_line(raw_bytes: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_bytes, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmpdir.name)
        cls.db_path = tmp / "server_test.db"
        cls.sql_path = tmp / "server_test.sql"
        cls.secret = "test-channel-secret-1234"
        cls.ctx = srv.AppContext(
            root=ROOT,
            db_path=cls.db_path,
            sql_path=cls.sql_path,
            channel_secret=cls.secret,
        )
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(cls.ctx))
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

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
    ) -> tuple[int, dict]:
        req_headers = dict(headers or {})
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
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_01_static_index_and_bootstrap(self) -> None:
        with urllib.request.urlopen(f"{self.base_url}/", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("ระบบติดตามสถานะเครื่องกั้นถนน", html)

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
            },
        )
        self.assertEqual(st_dup, 409)
        self.assertIn("existing_fault_id", err_dup)

        # 3. บันทึกความคืบหน้า
        st_prog, res_prog = self.request_json(
            "POST",
            f"/api/faults/{fid}/progress",
            {"repair_status": "รออะไหล่", "note": "รอเปลี่ยนสายสัญญาณ"},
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
        st, res = self.request_json("POST", "/api/reset", {})
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])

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
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(res["fault"]["damage_party"], "ผู้รับเหมางานถนน สัญญา ทล.12")
        fid = res["fault"]["id"]

        # 2. อัปเดตความคืบหน้าพร้อมโทรเลขที่เกี่ยวข้อง
        st_p, res_p = self.request_json(
            "POST",
            f"/api/faults/{fid}/progress",
            {
                "repair_status": "รออะไหล่",
                "related_telegram": "หพ.100",
                "note": "ส่งเรื่องจัดซื้อจัดจ้าง",
            },
        )
        self.assertEqual(st_p, 200)
        self.assertEqual(res_p["fault"]["repair_status"], "รออะไหล่")

        # 3. ยืนยันข้อมูลประจำวัน (วันนี้ไม่มีเหตุใหม่)
        st_c, res_c = self.request_json(
            "POST",
            "/api/daily-confirmations",
            {
                "khaeng": "ขอนแก่น",
                "confirm_date": "2026-11-09",
                "method": "no_new_fault",
                "confirmed_by": "STLx07 (สสญ.ขอ.)",
            },
        )
        self.assertEqual(st_c, 200)
        self.assertEqual(res_c["daily_confirmation"]["method"], "no_new_fault")

        # 4. ตรวจหน้าเว็บที่เสิร์ฟผ่าน / มีการเชื่อม API ครบ
        with urllib.request.urlopen(f"{self.base_url}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
        for endpoint in ("/api/bootstrap", "/api/faults", "/api/daily-confirmations", "/api/reset"):
            self.assertIn(endpoint, html)

        # คืนค่าเริ่มต้นให้สะอาด
        self.request_json("POST", "/api/reset", {})


if __name__ == "__main__":
    unittest.main(verbosity=2)

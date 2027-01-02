#!/usr/bin/env python3
"""เซิร์ฟเวอร์ Python มาตรฐานสำหรับให้บริการหน้าเว็บเดโม API ฐานข้อมูล SQLite และ LINE webhook"""

from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as dt
import hashlib
import hmac
import html as htmlmod
import json
import mimetypes
import os
import pathlib
import re
import secrets
import sqlite3
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import init_db
import line_pattern as lp
import daily_report_lines as drl
import gate_match as gm
import parse_line_report as plr
import repeat_reports as rpt
import basket as bsk
import build_ayutthaya_proto as bap


def load_dotenv(env_path: pathlib.Path) -> None:
    """โหลดค่าตั้งค่าจากไฟล์ .env เข้า os.environ (ไม่ทับค่าที่ตั้งไว้แล้ว)"""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, val)


TZ_BKK = dt.timezone(dt.timedelta(hours=7))
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MIME_EXT_MAP = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def now_iso() -> str:
    return dt.datetime.now(TZ_BKK).isoformat(timespec="seconds")


def parse_iso_datetime(raw: str | None) -> dt.datetime | None:
    """แปลง ISO datetime หรือวันที่เป็น datetime (เขตเวลา +07:00)"""
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(s)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=TZ_BKK)
        return parsed.astimezone(TZ_BKK)
    except ValueError:
        iso_date = parse_date_to_iso(s)
        if iso_date:
            d = dt.date.fromisoformat(iso_date)
            return dt.datetime(d.year, d.month, d.day, tzinfo=TZ_BKK)
    return None


def add_hours_iso(raw_iso: str, hours: int) -> str:
    base = parse_iso_datetime(raw_iso) or dt.datetime.now(TZ_BKK)
    return (base + dt.timedelta(hours=hours)).isoformat(timespec="seconds")


def verify_bearer_token(auth_header: str | None, expected_secret: str) -> bool:
    """ตรวจ Authorization: Bearer <secret> ด้วย constant-time comparison"""
    if not expected_secret or not auth_header:
        return False
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    return hmac.compare_digest(parts[1].strip(), expected_secret)


SESSION_COOKIE_NAME = "gate_session"
SESSION_TTL_HOURS = 24 * 14
PBKDF2_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    """แฮชรหัสผ่านด้วย PBKDF2-HMAC-SHA256 พร้อม salt สุ่ม 16 ไบต์"""
    if not password:
        raise ValueError("รหัสผ่านต้องไม่ว่าง")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    """ตรวจสอบรหัสผ่านกับแฮชแบบ constant-time"""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iters = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return hmac.compare_digest(actual, expected)


def set_account_password(conn: sqlite3.Connection, username: str, password: str) -> dict[str, Any]:
    """ตั้งหรือเปลี่ยนรหัสผ่านของบัญชี และล้างเซสชันเดิมของบัญชีนั้น"""
    acc = conn.execute("SELECT id, username, role, khaeng, display_name FROM account WHERE username = ?", (username,)).fetchone()
    if not acc:
        raise ValueError(f"ไม่พบบัญชี {username}")
    pw_hash = hash_password(password)
    ts = now_iso()
    conn.execute(
        "UPDATE account SET password_hash = ?, updated_at = ? WHERE id = ?",
        (pw_hash, ts, acc["id"]),
    )
    conn.execute("DELETE FROM user_session WHERE account_id = ?", (acc["id"],))
    return dict(acc)


def list_public_accounts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT username, role, khaeng, display_name, CASE WHEN password_hash IS NOT NULL AND password_hash <> '' THEN 1 ELSE 0 END AS has_password FROM account ORDER BY id"
    ).fetchall()
    return [
        {
            "username": r["username"],
            "role": r["role"],
            "khaeng": r["khaeng"],
            "display_name": r["display_name"],
            "has_password": bool(r["has_password"]),
        }
        for r in rows
    ]


def parse_date_to_iso(raw: str | None) -> str | None:
    """แปลงวันที่รูปแบบ YYYY-MM-DD หรือวันที่ไทย (เช่น '10 พ.ย. 69', '10/11/2569') เป็น YYYY-MM-DD"""
    return plr.date_to_iso(raw, slash=True)


def parse_time_hhmm(raw: Any) -> str | None:
    """แปลงเวลาที่คนกรอก เช่น '9.05 น.' หรือ '๑๖:๓๐' เป็น HH:MM (ว่าง = None, อ่านไม่ออก = ValueError)"""
    s = plr.to_arabic(str(raw or "")).strip()
    if not s:
        return None
    m = re.fullmatch(r"([01]?[0-9]|2[0-3])[:.]([0-5][0-9])(?:\s*น\.?)?", s)
    if not m:
        raise ValueError("อ่านเวลาไม่ออก ให้กรอกแบบ 16:30")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _unreadable_dates(proposal_kind: str | None, payload: dict[str, Any]) -> dict[str, str]:
    """ช่องวันที่ของข้อเสนอที่ไม่มีในปฏิทิน {ช่องที่คนต้องแก้: ข้อความที่อ่านได้}"""
    if proposal_kind not in ("open_fault", "fault_progress"):
        return {}
    cancelled = payload.get("cancelled_at") or payload.get("close_date")
    reported = payload.get("reported_at") or payload.get("reported_at_line")
    if proposal_kind == "fault_progress" and payload.get("is_closed_today") and cancelled:
        reported = None  # ปิดเหตุเดิมใช้เฉพาะวันยกเลิก ไม่แตะวันแจ้งของเหตุนั้น
    return {
        field: str(value)
        for field, value in (("reported_at", reported), ("cancelled_at", cancelled))
        if plr.is_impossible_date(value)
    }


def _fault_choice_bad_dates(proposal_kind: str | None, payload: Any) -> dict[str, str]:
    """ช่องวันที่ที่คนตรวจต้องเลือกใหม่ ถ้าเลือกให้ข้อเสนอข้อรอซ่อมปิดเหตุขัดข้องแทน"""
    as_fault = payload.get("as_fault") if proposal_kind == "repair_item" and isinstance(payload, dict) else None
    return _unreadable_dates("fault_progress", as_fault) if as_fault else {}


def compute_repeat_faults(faults: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """คำนวณสถานะ 'เสียซ้ำ' (เหตุขัดข้อง >= 2 ครั้งในช่วง 30 วันติดกัน นับตามวันแจ้งขัดข้อง)"""
    by_gate: dict[int, list[dt.date]] = {}
    for f in faults:
        iso = parse_date_to_iso(f.get("reported_at"))
        if not iso:
            continue
        by_gate.setdefault(f["gate_id"], []).append(dt.date.fromisoformat(iso))

    result: dict[int, dict[str, Any]] = {}
    for gid, dates in by_gate.items():
        dates.sort()
        max_in_30 = 1
        for i in range(len(dates)):
            cnt = 1
            for j in range(i + 1, len(dates)):
                if (dates[j] - dates[i]).days <= 30:
                    cnt += 1
            if cnt > max_in_30:
                max_in_30 = cnt
        result[gid] = {
            "is_repeat_fault": max_in_30 >= 2,
            "count_in_30_days": max_in_30 if max_in_30 >= 2 else len(dates),
        }
    return result


def classify_line_text(text: str) -> str:
    """จำแนกชนิดข้อความ LINE: 'daily_report' | 'incident' | 'other'"""
    s = plr.to_arabic(text)
    if any(k in s for k in ("แจ้งสถานะเครื่องกั้น", "นอกทางโครงการทางคู่", "ในเขตโครงการทางคู่")):
        return "daily_report"
    if "ประจำวันที่" in s:
        if drl.looks_like_report(s):
            return "daily_report"
        if drl.is_roster(s):
            return "other"
    if (
        re.search(r"(?:กม\.?|สทบ\.?)\s*\d+(?:\+\d+(?:\.\d+)?|/\d+(?:-\d+)?)", s)
        or "โทรเลข" in s
        or re.search(r"ตาม\s+ท\.", s)
        or any(k in s for k in ("ขัดข้อง", "ชำรุด", "คานลง", "คานไม่", "ไฟวาบ", "โจรกรรม", "งัดตู้"))
        or drl.reports_gate_fault(s)  # เช่น "เครื่องกั้นคานหัก" ที่ไม่มี กม. ให้คนเลือกเครื่อง
    ):
        return "incident"
    return "other"


def verify_line_signature(raw_body: bytes, signature: str, channel_secret: str) -> bool:
    """ตรวจลายเซ็น X-Line-Signature ด้วย HMAC-SHA256 กับ body ดิบ"""
    if not channel_secret or not signature:
        return False
    digest = hmac.new(channel_secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature.strip())


def default_data_dir() -> pathlib.Path:
    """โฟลเดอร์เก็บฐานข้อมูลตอนรันจริงและรูปรายงานจริง (อยู่นอกรีโปและ Google Drive)"""
    env_dir = os.environ.get("GATE_DATA_DIR", "").strip()
    if env_dir:
        return pathlib.Path(env_dir).expanduser()
    if os.name == "nt":
        return pathlib.Path(r"C:\gate-data")
    return pathlib.Path.home() / "gate-data"


def migrate_db(conn: sqlite3.Connection) -> None:
    """อัปเดตสคีมาฐานข้อมูลเดิม (เช่น C:\\gate-data\\khonkaen.db) แบบปลอดภัยโดยไม่ล้างข้อมูลเก่า"""
    init_db.migrate_db(conn, now_str=now_iso())


class AppContext:
    def __init__(
        self,
        root: pathlib.Path = ROOT,
        data_dir: pathlib.Path | None = None,
        db_path: pathlib.Path | None = None,
        images_dir: pathlib.Path | None = None,
        sql_path: pathlib.Path | None = None,
        channel_secret: str | None = None,
        internal_secret: str | None = None,
        allow_reset: bool = False,
        line_sender: Any = None,
        use_flex: bool = False,
        channel_access_token: str | None = None,
        basket_webhook_url: str | None = None,
        basket_webhook_secret: str | None = None,
        is_proto: bool = False,
        proto_ctx: AppContext | None = None,
        public_base_url: str | None = None,
        view_link_key: str | None = None,
    ) -> None:
        self.root = root
        self.public_base_url = public_base_url
        self.view_link_key = view_link_key
        self.line_sender = line_sender or _default_line_sender
        self._custom_sender = line_sender is not None
        self.use_flex = bool(use_flex)
        self.channel_access_token = channel_access_token
        self.basket_webhook_url = basket_webhook_url
        self.basket_webhook_secret = basket_webhook_secret
        self.is_proto = bool(is_proto)
        self._proto_ctx = proto_ctx
        self.data_dir = pathlib.Path(data_dir) if data_dir is not None else default_data_dir()
        self.db_path = pathlib.Path(db_path) if db_path is not None else (self.data_dir / "khonkaen.db")
        self.images_dir = pathlib.Path(images_dir) if images_dir is not None else (self.data_dir / "images")
        # ฐานข้อมูลตอนรันจริงต้องไม่เขียนกลับลง data/khonkaen.sql (ใช้ส่งออกเฉพาะตอนทดสอบหรือระบุ sql_path ชัดเจน)
        self.sql_path = pathlib.Path(sql_path) if sql_path is not None else None
        self.channel_secret = channel_secret
        self.internal_secret = internal_secret
        self.allow_reset = bool(allow_reset)
        self.lock = threading.Lock()
        self._last_cleanup_ts = 0.0
        self._basket_sync_state = threading.Lock()
        self._basket_sync_running = False
        self._basket_sync_wanted = False
        self.ensure_db()

    def get_secret(self) -> str:
        if self.channel_secret is not None:
            return self.channel_secret
        return os.environ.get("LINE_CHANNEL_SECRET", "")

    def get_channel_access_token(self) -> str:
        if self.channel_access_token is not None:
            return self.channel_access_token.strip()
        return os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()

    def get_basket_webhook_url(self) -> str:
        if self.basket_webhook_url is not None:
            return self.basket_webhook_url.strip()
        if self.is_proto:
            return os.environ.get("PROTO_GSHEET_WEBHOOK_URL", "").strip()
        return ""

    def get_basket_webhook_secret(self) -> str:
        if self.basket_webhook_secret is not None:
            return self.basket_webhook_secret.strip()
        if self.is_proto:
            return os.environ.get("PROTO_GSHEET_WEBHOOK_SECRET", "").strip()
        return ""

    def get_public_base_url(self) -> str:
        """ที่อยู่เว็บที่คนนอกเปิดได้ (เช่น https://gate.smilesboo.com) ใช้ทำลิงก์ในการ์ด LINE ว่าง = ไม่ใส่ลิงก์"""
        raw = self.public_base_url if self.public_base_url is not None else os.environ.get("GATE_PUBLIC_BASE_URL", "")
        return raw.strip().rstrip("/")

    def get_view_link_key(self) -> bytes:
        """กุญแจลงนามลิงก์ดูผลรายข้อความ: ค่าที่ส่งมา > PROTO_VIEW_LINK_SECRET > ไฟล์สุ่มใน data_dir (สร้างครั้งแรก)"""
        if not self.view_link_key:
            env_key = os.environ.get("PROTO_VIEW_LINK_SECRET", "").strip()
            if env_key:
                self.view_link_key = env_key
            else:
                key_file = self.data_dir / "view_link.key"
                if not key_file.is_file():
                    key_file.parent.mkdir(parents=True, exist_ok=True)
                    key_file.write_text(secrets.token_hex(32), encoding="ascii")
                self.view_link_key = key_file.read_text(encoding="ascii").strip()
        return self.view_link_key.encode("utf-8")

    def _message_view_sig(self, row: sqlite3.Row) -> str:
        # ผูกกับเวลารับและไอดี event ด้วย ลิงก์เก่าจึงไม่ชี้ไปข้อความใหม่หลังล้างฐานทดสอบ
        payload = f"{row['id']}|{row['received_at']}|{row['webhook_event_id'] or ''}".encode("utf-8")
        digest = hmac.new(self.get_view_link_key(), payload, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest[:16]).decode("ascii").rstrip("=")

    def message_view_url(self, conn: sqlite3.Connection, line_message_id: int) -> str | None:
        """ลิงก์หน้าดูผลของข้อความเดียว (เฉพาะโปรโตไทป์ และเมื่อตั้งที่อยู่เว็บไว้)"""
        base = self.get_public_base_url()
        if not self.is_proto or not base:
            return None
        row = conn.execute(
            "SELECT id, received_at, webhook_event_id FROM line_message WHERE id = ?", (line_message_id,)
        ).fetchone()
        if row is None:
            return None
        return f"{base}/proto/m/{row['id']}-{self._message_view_sig(row)}"

    def resolve_message_view_token(self, conn: sqlite3.Connection, token: str) -> int | None:
        """ตรวจรหัสในลิงก์ คืนเลขข้อความถ้าถูกต้อง"""
        m = re.fullmatch(r"(\d{1,12})-([A-Za-z0-9_-]{16,64})", token or "")
        if not m:
            return None
        row = conn.execute(
            "SELECT id, received_at, webhook_event_id FROM line_message WHERE id = ?", (int(m.group(1)),)
        ).fetchone()
        if row is None or not hmac.compare_digest(self._message_view_sig(row), m.group(2)):
            return None
        return int(row["id"])

    def send_line(self, reply_token: str | None, messages: list[dict[str, Any]], push_to: str | None) -> str:
        if self._custom_sender:
            return self.line_sender(reply_token, messages, push_to)
        return _default_line_sender(reply_token, messages, push_to, token=self.get_channel_access_token())

    def get_proto_ctx(self, *, allow_without_secret: bool = False) -> AppContext | None:
        """คืน AppContext แยกต่างหากสำหรับโปรโตไทป์อยุธยา (ไม่ยุ่งกับฐานขอนแก่น)"""
        if self.is_proto:
            return self
        if self._proto_ctx is not None:
            return self._proto_ctx
        secret = os.environ.get("LINE_PROTO_CHANNEL_SECRET", "").strip()
        if not secret and not allow_without_secret:
            return None
        with self.lock:
            if self._proto_ctx is not None:
                return self._proto_ctx
            proto_dir = self.data_dir / "proto"
            proto_db = proto_dir / "ayutthaya_proto.db"
            if not proto_db.is_file():
                bap.init_ayutthaya_proto_db(proto_db)
            self._proto_ctx = AppContext(
                root=self.root,
                data_dir=proto_dir,
                db_path=proto_db,
                images_dir=proto_dir / "images",
                sql_path=None,
                channel_secret=secret or "proto-local-dev",
                internal_secret=self.get_internal_secret(),
                allow_reset=True,
                use_flex=True,
                channel_access_token=os.environ.get("LINE_PROTO_CHANNEL_ACCESS_TOKEN", "").strip(),
                basket_webhook_url=os.environ.get("PROTO_GSHEET_WEBHOOK_URL", "").strip(),
                basket_webhook_secret=os.environ.get("PROTO_GSHEET_WEBHOOK_SECRET", "").strip(),
                is_proto=True,
            )
            return self._proto_ctx

    def can_ask_back(self) -> bool:
        """ถามกลับได้เมื่อมีช่องทางตอบ LINE (ไม่มี token = ทำแบบเดิม: ข้อความไม่ครบเป็นข้อเสนอรอคนตรวจทันที)"""
        return self._custom_sender or bool(self.get_channel_access_token())

    def get_internal_secret(self) -> str:
        if self.internal_secret is not None:
            return self.internal_secret
        return os.environ.get("GATE_INTERNAL_SECRET", "")

    def ensure_db(self) -> None:
        self.images_dir.mkdir(parents=True, exist_ok=True)
        if not self.db_path.exists():
            init_db.init_database(
                root=self.root,
                db_path=self.db_path,
                sql_path=self.sql_path,
                export_sql_file=(self.sql_path is not None),
            )
        conn = self.connect()
        try:
            migrate_db(conn)
        finally:
            conn.close()

    def reset_db(self) -> dict[str, Any]:
        with self.lock:
            self.images_dir.mkdir(parents=True, exist_ok=True)
            return init_db.init_database(
                root=self.root,
                db_path=self.db_path,
                sql_path=self.sql_path,
                export_sql_file=(self.sql_path is not None),
            )

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def schedule_basket_sync(self) -> None:
        """ส่งตะกร้าเข้า Sheet ในเธรดพื้นหลัง ให้การตอบ LINE ไม่ต้องรอ Apps Script (ส่งได้ทีละเธรด)"""
        if not self.get_basket_webhook_url():
            return
        with self._basket_sync_state:
            self._basket_sync_wanted = True
            if self._basket_sync_running:
                return
            self._basket_sync_running = True
        threading.Thread(target=self._basket_sync_worker, name="basket-sync", daemon=True).start()

    def _basket_sync_worker(self) -> None:
        while True:
            with self._basket_sync_state:
                if not self._basket_sync_wanted:
                    self._basket_sync_running = False
                    return
                self._basket_sync_wanted = False
            try:
                conn = self.connect()
                try:
                    while True:
                        res = bsk.push_pending_basket_to_webhook(
                            conn, self.get_basket_webhook_url(), self.get_basket_webhook_secret()
                        )
                        if res["failed"] or res["attempted"] < 50:
                            break
                finally:
                    conn.close()
            except Exception as exc:  # เธรดพื้นหลังต้องไม่ล้มเงียบจนรอบถัดไปไม่ทำงาน
                sys.stderr.write(f"[basket-sync] {type(exc).__name__}: {exc}\n")

    def commit_and_export(self, conn: sqlite3.Connection) -> None:
        conn.commit()
        if self.sql_path is not None:
            init_db.export_sql(conn, self.sql_path)

    def maybe_cleanup_expired_images(self) -> None:
        now_ts = dt.datetime.now(TZ_BKK).timestamp()
        if now_ts - self._last_cleanup_ts < 900.0:
            return
        self._last_cleanup_ts = now_ts
        with self.lock:
            conn = self.connect()
            try:
                res = run_image_retention_cleanup(conn, self.images_dir)
                expired = expire_line_asks(conn, now_iso())
                if res["deleted_other_24h"] or res["deleted_expired_90d"] or expired:
                    self.commit_and_export(conn)
            finally:
                conn.close()


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


def _safe_json_loads(raw: str | None) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _parse_ocr_result(raw_ocr: Any) -> dict[str, Any] | None:
    if isinstance(raw_ocr, dict):
        return raw_ocr
    if isinstance(raw_ocr, str):
        txt = raw_ocr.strip()
        if not txt:
            return None
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt).strip()
        parsed = _safe_json_loads(txt)
        if isinstance(parsed, dict):
            return parsed
    return None


def _decode_and_save_image(
    images_dir: pathlib.Path,
    image_b64: str,
    mime_type: str,
    message_key: str,
    received_at: str,
) -> tuple[str, str, int, str]:
    """ถอดรหัส base64 แล้วเขียนไฟล์รูปลง images_dir นอกรีโป"""
    b64_clean = (image_b64 or "").strip()
    if b64_clean.startswith("data:") and ";base64," in b64_clean:
        header, b64_clean = b64_clean.split(";base64,", 1)
        if not mime_type:
            mime_type = header[5:]
    try:
        raw_bytes = base64.b64decode(b64_clean, validate=True)
    except Exception as exc:
        raise ValueError("ข้อมูล imageBase64 ไม่ถูกต้อง") from exc
    if not raw_bytes:
        raise ValueError("ไฟล์รูปว่างเปล่า")
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise ValueError("ไฟล์รูปมีขนาดใหญ่เกิน 20 MB")

    clean_mime = str(mime_type or "image/jpeg").split(";")[0].strip().lower()
    ext = MIME_EXT_MAP.get(clean_mime, ".jpg")
    month_part = (received_at or now_iso())[:7]
    if not re.fullmatch(r"\d{4}-\d{2}", month_part):
        month_part = now_iso()[:7]
    safe_key = re.sub(r"[^A-Za-z0-9_-]", "_", str(message_key or "img"))[:64] or "img"
    sha = hashlib.sha256(raw_bytes).hexdigest()
    rel_path = f"{month_part}/{safe_key}_{sha[:8]}{ext}"
    target = (images_dir / rel_path).resolve()
    if images_dir.resolve() not in target.parents:
        raise ValueError("พาธไฟล์รูปไม่ถูกต้อง")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw_bytes)
    return rel_path, sha, len(raw_bytes), clean_mime


def _safe_delete_image_file(images_dir: pathlib.Path, rel_path: str | None) -> None:
    if not rel_path:
        return
    root_resolved = images_dir.resolve()
    target = (root_resolved / rel_path).resolve()
    if root_resolved in target.parents and target.is_file():
        target.unlink(missing_ok=True)


def _known_khaengs(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT DISTINCT khaeng FROM unit_ton ORDER BY khaeng").fetchall()
    return [r[0] for r in rows if r[0]]


def _sender_bindings_map(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT sender_user_id, khaeng FROM line_sender_binding").fetchall()
    return {r["sender_user_id"]: r["khaeng"] for r in rows if r["sender_user_id"]}


def resolve_khaeng_for_incoming(
    conn: sqlite3.Connection,
    text_khaeng: str | None,
    sender_user_id: str | None,
) -> tuple[str | None, str, str | None]:
    """
    ระบุแขวงของข้อความหรือรูปที่เข้าจาก LINE ตามมติข้อ 3:
    - ถ้าบอกแขวงในข้อความและผู้ส่งผูกแขวงอื่นไว้ (ขัดกัน) -> (None, 'conflict', คำอธิบาย)
    - ถ้าบอกแขวงในข้อความ -> (text_khaeng, 'resolved', None)
    - ถ้าไม่บอกแต่ผู้ส่งผูกแขวงไว้ -> (bound_khaeng, 'resolved', 'ระบุแขวงจากผู้ส่งที่ผูกไว้')
    - ถ้าไม่รู้ทั้งคู่ -> (None, 'unknown', ...)
    """
    txt_k = (text_khaeng or "").strip() or None
    bound_k: str | None = None
    uid = (sender_user_id or "").strip()
    if uid:
        row = conn.execute("SELECT khaeng FROM line_sender_binding WHERE sender_user_id = ?", (uid,)).fetchone()
        if row:
            bound_k = row["khaeng"]

    if txt_k and bound_k and txt_k != bound_k:
        return None, "conflict", f"ข้อความระบุแขวง{txt_k} แต่ผู้ส่งผูกไว้กับแขวง{bound_k}"
    if txt_k:
        return txt_k, "resolved", None
    if bound_k:
        return bound_k, "resolved", "ระบุแขวงจากผู้ส่งที่ผูกไว้"
    return None, "unknown", "ไม่พบชื่อแขวงในข้อความและผู้ส่งยังไม่ผูกแขวง"


def is_before_live_since(conn: sqlite3.Connection, khaeng: str | None, received_at: str | None) -> bool:
    """ตรวจว่าข้อความ/รูปมาก่อนวันเริ่มขึ้นเว็บ (live_since) ของแขวงหรือไม่ (มติข้อ 12)"""
    if not khaeng:
        return False
    row = conn.execute("SELECT live_since FROM khaeng_setting WHERE khaeng = ?", (khaeng,)).fetchone()
    if not row or not row["live_since"]:
        return False
    live_dt = parse_iso_datetime(row["live_since"])
    recv_dt = parse_iso_datetime(received_at)
    if live_dt and recv_dt:
        return recv_dt < live_dt
    return False


def _refresh_gate_pending_confirm(conn: sqlite3.Connection, gate_id: int) -> str | None:
    rows = conn.execute(
        "SELECT question_code, topic, question_text FROM gate_pending_flag WHERE gate_id = ? AND status = 'pending' ORDER BY question_code",
        (gate_id,),
    ).fetchall()
    summary = " · ".join(f"{r['question_code']} {r['topic']}: {r['question_text']}" for r in rows) if rows else None
    conn.execute("UPDATE gate SET pending_confirm = ? WHERE id = ?", (summary, gate_id))
    return summary


# ความคืบหน้าของเหตุที่ลงเองหรือมีคนตรวจแล้ว ตัวอ่านใช้ดูว่าเรื่องในรายงานเคยรับรู้แล้วหรือไม่
_REVIEWED_PROGRESS_SQL = """(
    SELECT json_group_array(json(p.proposed_payload_json)) FROM proposal p
    WHERE p.fault_id = f.id AND p.proposal_kind = 'fault_progress' AND p.status IN ('confirmed', 'auto_applied', 'dismissed')
) AS reviewed_progress_json"""


def _registry_dismissed_key(
    rkind: str | None,
    gate_id: int | None,
    payload: dict[str, Any],
    khaeng_name: str | None,
) -> tuple[Any, ...]:
    if rkind == "type_count_mismatch":
        reg_bt = payload.get("registry_by_double_track") or {}
        line_bt = payload.get("line_by_double_track") or {}
        fp: tuple[Any, ...] = (
            payload.get("gate_type"),
            payload.get("registry_total"),
            reg_bt.get("นอกทางคู่"),
            reg_bt.get("ในทางคู่"),
            payload.get("line_total"),
            line_bt.get("นอกทางคู่"),
            line_bt.get("ในทางคู่"),
        )
    elif rkind == "status_change":
        fp = (payload.get("old_value"), payload.get("new_value"))
    else:
        fp = (payload.get("field"), payload.get("new_value"), payload.get("question_code"))
    return ("registry_change", rkind, gate_id, khaeng_name, fp)


def _settled_unread_keys(conn: sqlite3.Connection, khaeng_name: str | None) -> dict[tuple[str, bool], str]:
    """บรรทัดที่อ่านไม่ออกซึ่งคนของแขวงนี้ตัดสินไปแล้ว พร้อมเหตุผลที่ไม่ถามซ้ำ: ปัดตก หรือเปิดเหตุให้แล้วและเหตุนั้นยังเปิดอยู่"""
    rows = conn.execute(
        """
        SELECT p.status, p.proposed_payload_json FROM proposal p
        WHERE p.proposal_kind = 'open_fault' AND p.khaeng_name IS ? AND (
            p.status = 'dismissed'
            OR p.status = 'confirmed' AND EXISTS (
                SELECT 1 FROM fault f WHERE f.cancel_telegram IS NULL AND (f.source_proposal_id = p.id OR f.id = p.fault_id)
            )
        )
        """,
        (khaeng_name,),
    ).fetchall()
    out: dict[tuple[str, bool], str] = {}
    for r in rows:
        payload = _safe_json_loads(r["proposed_payload_json"]) or {}
        if payload.get("unread_line"):
            out[plr.unread_line_key(payload)] = (
                "คนแขวงปัดตกบรรทัดนี้ไปแล้ว" if r["status"] == "dismissed" else "คนแขวงเปิดเหตุจากบรรทัดนี้แล้ว และเหตุยังไม่ปิด"
            )
    return out


def _waiting_for(p_kind: str, payload: dict[str, Any]) -> tuple[bool, bool]:
    """(รอเพราะข้อมูลมีที่ผิดหรือไม่ชัด, เป็นการปิดเหตุ) ข้อเสนอที่รอเพราะข้อมูลผิดต้องไม่กันข้อความใหม่ที่ถูก
    และข้อเสนอที่รอปิดเหตุต้องไม่กันข่าวอื่นของเครื่องเดียวกัน"""
    doubtful = bool(_unreadable_dates(p_kind, payload) or payload.get("review_reason"))
    return doubtful, bool(payload.get("is_closed_today"))


def _dedup_and_insert_proposals(
    conn: sqlite3.Connection,
    line_message_id: int | None,
    proposals: list[dict[str, Any]],
    *,
    line_image_id: int | None = None,
    image_set_id: str | None = None,
    khaeng_name: str | None = None,
    source_kind: str = "line",
    source_label: str | None = None,
    account_username: str | None = None,
    auto_apply: bool = False,
) -> list[dict[str, Any]]:
    """บันทึกข้อเสนอใหม่ลงตาราง proposal โดยกันซ้ำ ข้ามความคืบหน้าที่ไม่มีอะไรเปลี่ยน และไม่สร้างปรับทะเบียนหรือบรรทัดที่อ่านไม่ออกเดิมที่ปัดตกแล้ว"""
    existing_pending = conn.execute(
        "SELECT proposal_kind, registry_change_kind, gate_id, raw_km, khaeng_name, proposed_payload_json FROM proposal WHERE status = 'pending'"
    ).fetchall()
    seen_keys: set[tuple[Any, ...]] = set()
    told: dict[tuple[Any, ...], list[dict[str, Any]]] = {}  # เรื่องที่รออยู่ของเครื่องเดียวกัน
    for row in existing_pending:
        p_kind = row["proposal_kind"]
        payload_obj = _safe_json_loads(row["proposed_payload_json"]) or {}
        if p_kind == "repair_item":
            continue
        if p_kind == "registry_change":
            seen_keys.add((
                p_kind,
                row["registry_change_kind"],
                row["gate_id"],
                payload_obj.get("field"),
                payload_obj.get("question_code"),
                payload_obj.get("gate_type"),
                row["khaeng_name"],
            ))
        elif payload_obj.get("unread_line"):
            seen_keys.add(("unread_line", row["khaeng_name"], plr.unread_line_key(payload_obj)))
        elif row["gate_id"] is None and not (row["raw_km"] or "").strip():
            seen_keys.add((p_kind, None, "", payload_obj.get("note", ""), row["khaeng_name"]))
        else:
            place = (p_kind, row["gate_id"], row["raw_km"], row["khaeng_name"], *_waiting_for(p_kind, payload_obj))
            told.setdefault(place, []).append(payload_obj)

    dismissed_registry_keys: set[tuple[Any, ...]] = set()
    for row in conn.execute(
        "SELECT registry_change_kind, gate_id, khaeng_name, proposed_payload_json FROM proposal WHERE proposal_kind = 'registry_change' AND status = 'dismissed'"
    ).fetchall():
        payload_obj = _safe_json_loads(row["proposed_payload_json"]) or {}
        dismissed_registry_keys.add(
            _registry_dismissed_key(row["registry_change_kind"], row["gate_id"], payload_obj, row["khaeng_name"])
        )

    settled_unread = _settled_unread_keys(conn, khaeng_name)
    created: list[dict[str, Any]] = []
    in_queue, told = told, {}
    for p in proposals:
        p_kind = p["proposal_kind"]
        p_payload = p["proposed_payload"]
        bad_dates = _unreadable_dates(p_kind, p_payload)
        if bad_dates:
            why = [plr.unreadable_date_reason(*bad_dates.values()), p_payload.get("review_reason")]
            p_payload = {**p_payload, "review_reason": " · ".join(w for w in why if w)}
        if (
            p_kind == "fault_progress"
            and not bad_dates
            and not p_payload.get("is_closed_today")
            and p_payload.get("has_change") is False
        ):
            continue
        if p_kind == "registry_change":
            d_key = _registry_dismissed_key(p.get("registry_change_kind"), p.get("gate_id"), p_payload, khaeng_name)
            if d_key in dismissed_registry_keys:
                continue
            key: tuple[Any, ...] = (
                p_kind,
                p["registry_change_kind"],
                p["gate_id"],
                p_payload.get("field"),
                p_payload.get("question_code"),
                p_payload.get("gate_type"),
                khaeng_name,
            )
        elif p_kind == "repair_item":
            key = ()  # แต่ละข้อความรอแยกกัน ยกเลิกข้อความหนึ่งแล้วอีกข้อความยังอยู่ ยืนยันซ้ำก็ไม่ได้ข้อใหม่
        elif p_payload.get("unread_line"):
            line_key = plr.unread_line_key(p_payload)
            if line_key in settled_unread:
                continue
            key = ("unread_line", khaeng_name, line_key)
        elif p.get("gate_id") is None and not str(p.get("raw_km") or "").strip():
            key = (p_kind, None, "", p_payload.get("note", ""), khaeng_name)
        else:
            place = (p_kind, p.get("gate_id"), p.get("raw_km"), khaeng_name, *_waiting_for(p_kind, p_payload))
            if any(rpt.same_story(p_kind, old, p_payload) for old in told.get(place, ())):
                continue
            if any(rpt.same_story(p_kind, old, p_payload) for old in in_queue.get(place, ())):
                # รายการเก่าที่ค้างในคิวไม่กันรายงานใหม่ที่ระบบนำเข้าเองได้ รายการเก่ายังรอคนตัดสิน
                as_new = {**p, "status": "pending", "source_kind": source_kind, "khaeng_name": khaeng_name,
                          "proposed_payload_json": json.dumps(p_payload, ensure_ascii=False)}
                if not (auto_apply and _is_proposal_auto_applicable(conn, as_new)):
                    continue
            told.setdefault(place, []).append(p_payload)
            key = ()
        if key and key in seen_keys:
            continue
        seen_keys.add(key)

        cur = conn.execute(
            """
            INSERT INTO proposal (
                line_message_id, line_image_id, image_set_id, khaeng_name,
                source_kind, source_label, proposal_kind, registry_change_kind,
                gate_id, fault_id, raw_km, km_match_status, km_diff_meters,
                proposed_payload_json, status, account_username
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                line_message_id,
                line_image_id,
                image_set_id or None,
                khaeng_name or None,
                source_kind,
                source_label,
                p_kind,
                p.get("registry_change_kind"),
                p.get("gate_id"),
                p.get("fault_id"),
                p.get("raw_km"),
                p.get("km_match_status"),
                p.get("km_diff_meters"),
                json.dumps(p_payload, ensure_ascii=False),
                account_username,
            ),
        )
        created.append(dict(conn.execute("SELECT * FROM proposal WHERE id = ?", (cur.lastrowid,)).fetchone()))
    return created


def _add_known_facts(conn: sqlite3.Connection, open_faults: list[dict[str, Any]]) -> None:
    """สิ่งที่รู้แล้วของเหตุที่เปิดค้าง: ข้อความที่เคยรับหรือปัดตก และค่าที่คนแขวงตั้งไว้ล่าสุด"""
    for f in open_faults:
        notes = conn.execute("SELECT note FROM fault_progress WHERE fault_id = ?", (f["id"],)).fetchall()
        reviewed = conn.execute(
            "SELECT proposed_payload_json FROM proposal WHERE (fault_id = ? OR id = ?) AND status IN ('confirmed', 'auto_applied', 'dismissed')",
            (f["id"], f["source_proposal_id"]),
        ).fetchall()
        payloads = [_safe_json_loads(r["proposed_payload_json"]) or {} for r in reviewed]
        f["seen_texts"] = [r["note"] for r in notes if r["note"]] + [str(p.get("raw_text") or "") for p in payloads]
        f["told_values"] = {k: {p.get(k) for p in payloads} for k in ("repair_status", "usability", "watchkeeper_status")}
        person = conn.execute(
            "SELECT repair_status, usability, watchkeeper_status FROM fault_progress"
            " WHERE fault_id = ? AND IFNULL(account_username, '') <> 'system' ORDER BY id DESC LIMIT 1",
            (f["id"],),
        ).fetchone()
        f["person_values"] = dict(person) if person else {}


def _hold_untrusted_report_date(proposals: list[dict[str, Any]], report_date: str | None, received_at: str | None) -> None:
    """รายการที่ต้องใช้วันของรายงาน แต่วันของรายงานเชื่อไม่ได้ ให้คนตรวจ"""
    problem = _report_date_problem(report_date, received_at)
    if not problem:
        return
    for p in proposals:
        payload = p["proposed_payload"]
        if not p.get("_facts"):
            continue
        source = payload.get("cancelled_at_from") if p["_facts"]["closed"] else (
            payload.get("reported_at_from") if p["proposal_kind"] == "open_fault" else None
        )
        if source == "report":
            payload["review_reason"] = " · ".join(x for x in (payload.get("review_reason"), problem) if x)


def _load_khaeng_scope_data(conn: sqlite3.Connection, khaeng_name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    gates = rows_to_dicts(
        conn.execute("SELECT * FROM gate WHERE khaeng = ? AND is_active = 1 ORDER BY seq, id", (khaeng_name,)).fetchall()
    )
    retired_gates = rows_to_dicts(
        conn.execute("SELECT * FROM gate WHERE khaeng = ? AND is_active = 0 ORDER BY seq, id", (khaeng_name,)).fetchall()
    )
    open_faults = rows_to_dicts(
        conn.execute(
            f"SELECT f.*, g.km, {_REVIEWED_PROGRESS_SQL} FROM fault f JOIN gate g ON g.id = f.gate_id WHERE g.khaeng = ? AND f.cancel_telegram IS NULL",
            (khaeng_name,),
        ).fetchall()
    )
    _add_known_facts(conn, open_faults)
    return gates, retired_gates, open_faults


def active_gate_aliases(conn: sqlite3.Connection, khaeng: str | None = None) -> list[dict[str, Any]]:
    """คำที่จำไว้และยังใช้อยู่ ของแขวงเดียว หรือทุกแขวงเมื่อไม่ระบุ"""
    sql = "SELECT * FROM gate_alias WHERE ended_at IS NULL"
    args: tuple[Any, ...] = ()
    if khaeng is not None:
        sql, args = sql + " AND khaeng = ?", (khaeng,)
    return rows_to_dicts(conn.execute(sql + " ORDER BY khaeng, term, id", args).fetchall())


def end_gate_alias(conn: sqlite3.Connection, alias_id: int, *, actor: str, account_username: str | None) -> None:
    conn.execute(
        "UPDATE gate_alias SET ended_at = ?, ended_by = ?, ended_account = ? WHERE id = ? AND ended_at IS NULL",
        (now_iso(), actor, account_username, alias_id),
    )


def remember_gate_alias(
    conn: sqlite3.Connection,
    khaeng: str,
    term: str,
    gate_id: int,
    *,
    actor: str,
    account_username: str | None,
    source_proposal_id: int | None = None,
) -> dict[str, Any]:
    """จำว่าคำนี้หมายถึงเครื่องไหนในแขวง คำเดิมที่ชี้เครื่องอื่นถูกแทนที่ (แถวเดิมเก็บไว้เป็นประวัติ)"""
    term = re.sub(r"\s+", " ", plr.to_arabic(term))
    problem = gm.term_problem(term)
    if problem:
        raise _ApiError(HTTPStatus.BAD_REQUEST, problem)
    gate = conn.execute("SELECT khaeng FROM gate WHERE id = ?", (gate_id,)).fetchone()
    if not gate:
        raise _ApiError(HTTPStatus.NOT_FOUND, "ไม่พบเครื่องกั้นที่ระบุ")
    if gate["khaeng"] != khaeng:
        raise _ApiError(HTTPStatus.FORBIDDEN, "เครื่องกั้นนี้ไม่ได้อยู่ในแขวงของคำที่ให้จำ")
    key = gm.term_key(term)
    old = conn.execute(
        "SELECT * FROM gate_alias WHERE khaeng = ? AND term_key = ? AND ended_at IS NULL", (khaeng, key)
    ).fetchone()
    if old and old["gate_id"] == gate_id:
        return dict(old)
    if old:
        end_gate_alias(conn, old["id"], actor=actor, account_username=account_username)
    cur = conn.execute(
        """INSERT INTO gate_alias (khaeng, term, term_key, gate_id, confirmed_by, confirmed_at, account_username, source_proposal_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (khaeng, term, key, gate_id, actor, now_iso(), account_username, source_proposal_id),
    )
    return dict(conn.execute("SELECT * FROM gate_alias WHERE id = ?", (cur.lastrowid,)).fetchone())


def _remember_reviewed_choice(
    conn: sqlite3.Connection,
    prop: sqlite3.Row,
    payload: dict[str, Any],
    edits: dict[str, Any],
    gate_id: int,
    *,
    actor: str,
    account_username: str | None,
) -> None:
    """คนเลือกเครื่องที่ระบบไม่ได้เลือกให้: จำ กม. หรือเสาที่พิมพ์ไว้ใช้ครั้งต่อไป ส่วนชื่อจำเมื่อคนส่ง remember_term มาเท่านั้น"""
    if prop["source_kind"] != "line":
        return
    raw_km = str(prop["raw_km"] or "")
    if "remember_term" in edits:
        term = str(edits["remember_term"] or "").strip()
        if not term:
            return
        problem = gm.term_problem(term)
        if problem:
            raise _ApiError(HTTPStatus.BAD_REQUEST, problem)
        if gm.term_key(term) != gm.term_key(raw_km):
            msg = conn.execute("SELECT raw_text FROM line_message WHERE id = ?", (prop["line_message_id"],)).fetchone()
            texts = (raw_km, payload.get("raw_text"), payload.get("note"), msg["raw_text"] if msg else "")
            if not any(gm.term_in_text(term, str(t)) for t in texts if t):
                raise _ApiError(HTTPStatus.BAD_REQUEST, "คำที่ให้จำต้องเป็นคำที่อยู่ในข้อความนี้")
    elif gate_id != prop["gate_id"] and gm.is_location_term(raw_km):
        term = raw_km
    else:
        return
    if gm.is_location_term(term):
        gates, retired, _ = _load_khaeng_scope_data(conn, prop["khaeng_name"])
        now_found = plr.match_km(term, gates)
        at = gm.km_to_meters(term)
        if (now_found["matched"] and now_found["matched_gate"]["id"] == gate_id) or any(
            at == g["km_meters"] for g in gates + retired
        ):
            return  # ระบบหาเครื่องนี้ได้เองอยู่แล้ว หรือ กม. ตรงทะเบียนซึ่งมาก่อนคำที่จำไว้เสมอ
    remember_gate_alias(
        conn, prop["khaeng_name"], term, gate_id,
        actor=actor, account_username=account_username, source_proposal_id=prop["id"],
    )


def ingest_daily_report_into_db(
    conn: sqlite3.Connection,
    line_message_id: int,
    raw_text: str,
    *,
    khaeng_name: str,
    received_at: str | None = None,
    source_kind: str = "line",
    source_label: str | None = None,
    auto_apply: bool = False,
) -> dict[str, Any]:
    """อ่านรายงานประจำวัน LINE เทียบกับฐานข้อมูลเฉพาะแขวงที่ระบุ แล้วบันทึกข้อเสนอ (และนำเข้าอัตโนมัติเมื่อเปิดใช้งาน)"""
    if not khaeng_name:
        return {"report_date": "", **dict.fromkeys(plr.REPORT_COUNT_KEYS, 0), "created_proposals": [], "auto_applied_count": 0, "has_registry": False}
    if is_before_live_since(conn, khaeng_name, received_at):
        return {"report_date": "", **dict.fromkeys(plr.REPORT_COUNT_KEYS, 0), "created_proposals": [], "auto_applied_count": 0, "skipped_before_live": True, "has_registry": True}

    gates, retired_gates, open_faults = _load_khaeng_scope_data(conn, khaeng_name)
    if not gates:
        return {"report_date": "", **dict.fromkeys(plr.REPORT_COUNT_KEYS, 0), "created_proposals": [], "auto_applied_count": 0, "has_registry": False}

    generated = plr.generate_proposals_from_daily_report(
        raw_text, gates, open_faults, retired_gates=retired_gates, aliases=active_gate_aliases(conn, khaeng_name),
        received_at=received_at,
    )
    settled_unread = _settled_unread_keys(conn, khaeng_name)
    generated["unread_count"] = sum(
        bool(p["proposed_payload"].get("unread_line")) and plr.unread_line_key(p["proposed_payload"]) not in settled_unread
        for p in generated["proposals"]
    )
    fresh, _repeated = rpt.sort_out(
        conn, khaeng_name, generated["proposals"], report_date=generated["report_date"], received_at=received_at
    )
    _hold_untrusted_report_date(fresh, generated["report_date"], received_at)
    created = _dedup_and_insert_proposals(
        conn,
        line_message_id,
        fresh,
        auto_apply=auto_apply,
        khaeng_name=khaeng_name,
        source_kind=source_kind,
        source_label=source_label,
    )
    _note_unreadable_report_date(conn, line_message_id, generated["report_date"], received_at)
    auto_applied_count = 0
    if auto_apply:
        created, auto_applied_count = _auto_apply_proposals(conn, created)
        _record_auto_daily_confirmation(
            conn,
            khaeng_name=khaeng_name,
            report_date=generated["report_date"],
            received_at=received_at,
            line_message_id=line_message_id,
            was_read=generated["was_read"],
        )
    return {
        "report_date": generated["report_date"],
        **{k: generated[k] for k in plr.REPORT_COUNT_KEYS},
        "created_proposals": created,
        "auto_applied_count": auto_applied_count,
        "has_registry": True,
    }


def latest_daily_report_reads(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """จำนวนที่อ่านได้และบรรทัดที่ข้าม จากรายงานประจำวันแบบข้อความฉบับล่าสุดของแต่ละแขวง (อ่านซ้ำจากข้อความที่เก็บไว้)"""
    rows = conn.execute(
        """
        SELECT id, khaeng_name, raw_text, received_at FROM line_message
        WHERE id IN (
            SELECT MAX(id) FROM line_message
            WHERE message_kind = 'daily_report' AND khaeng_status = 'resolved' AND is_unsent = 0
              AND khaeng_name IS NOT NULL AND raw_text NOT LIKE '[รูปรายงาน%'
            GROUP BY khaeng_name
        )
        """
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        if is_before_live_since(conn, r["khaeng_name"], r["received_at"]):
            continue
        parsed = plr.parse_daily_report(r["raw_text"], [], r["received_at"])
        settled_keys = _settled_unread_keys(conn, r["khaeng_name"])
        settled = [
            {"text": u["text"], "why": settled_keys[key]} for u in parsed["unread"]
            if (key := plr.unread_line_key(plr._unread_line_proposal(u, parsed["report_date"], [])["proposed_payload"])) in settled_keys
        ]
        parsed["unread_count"] -= len(settled)
        repeated: list[dict[str, str]] = []
        if parsed["items"]:
            # มองย้อนไปก่อนข้อความนี้ เพื่อบอกว่ารายการไหนเป็นเรื่องเดิมที่ปิดหรือปัดตกไปแล้ว
            gates, retired, opened = _load_khaeng_scope_data(conn, r["khaeng_name"])
            again = plr.generate_proposals_from_daily_report(
                r["raw_text"], gates, opened, retired_gates=retired, aliases=active_gate_aliases(conn, r["khaeng_name"]),
                received_at=r["received_at"],
            )
            _kept, repeated = rpt.sort_out(
                conn, r["khaeng_name"], again["proposals"], report_date=again["report_date"], received_at=r["received_at"],
                exclude_message_id=r["id"],
            )
        out.append({
            "khaeng_name": r["khaeng_name"],
            "received_at": r["received_at"],
            "report_date": parsed["report_date"],
            **{k: parsed[k] for k in plr.REPORT_COUNT_KEYS},
            "skipped": parsed["skipped"] + settled + repeated,
        })
    return out


def ingest_incident_text_into_db(
    conn: sqlite3.Connection,
    line_message_id: int,
    raw_text: str,
    *,
    khaeng_name: str,
    received_at: str | None = None,
    auto_apply: bool = True,
) -> dict[str, Any]:
    """สร้างข้อเสนอจากข้อความแจ้งเหตุระหว่างวันของแขวงที่ระบุ (รองรับทั้งแบบมีเลขข้อและแบบข้อความสั้น)"""
    if not khaeng_name:
        return {"created_proposals": [], "auto_applied_count": 0, "has_registry": False}
    if is_before_live_since(conn, khaeng_name, received_at):
        return {"created_proposals": [], "auto_applied_count": 0, "skipped_before_live": True, "has_registry": True}

    gates, retired_gates, open_faults = _load_khaeng_scope_data(conn, khaeng_name)
    if not gates:
        return {"created_proposals": [], "has_registry": False}

    if lp.is_pattern_message(raw_text):
        return _ingest_pattern_text(
            conn, line_message_id, raw_text, khaeng_name=khaeng_name, received_at=received_at, auto_apply=auto_apply
        )

    aliases = active_gate_aliases(conn, khaeng_name)
    sectioned = drl.is_sectioned(plr.to_arabic(raw_text))
    parsed = (plr.parse_sectioned_message if sectioned else plr.parse_line_message)(raw_text, gates, received_at)
    if parsed["items"] or sectioned and (parsed["unread"] or parsed["out_of_service"]):
        generated = plr.generate_proposals_from_daily_report(
            raw_text, gates, open_faults, retired_gates=retired_gates, parsed=parsed, aliases=aliases, received_at=received_at,
        )
        proposals = generated["proposals"]
    else:
        norm = plr.to_arabic(raw_text)
        raw_km = next(iter(drl.read_kms(norm)), "")
        if not raw_km:
            found = gm.match_gate("", gates, retired_gates=retired_gates, aliases=aliases, text=norm)
            named = found["reason_code"] != gm.NO_LOCATION and drl.says_fault(norm)
            if not named and not drl.reports_gate_fault(norm):
                return {"created_proposals": [], "has_registry": True}
        proposals = []
        for kms, own in drl.split_by_gate(norm) or [([""], norm)]:
            facts = plr.read_item_facts(own, received_at=received_at, max_age_days=plr.LIVE_MAX_AGE_DAYS)
            proposals += [
                plr._build_item_proposal(
                    km,
                    gates,
                    plr.index_open_faults(open_faults, gates),
                    symptom=facts["symptom"],
                    cause=facts["cause"],
                    work_status=facts["work_status"],
                    usability=facts["usability"],
                    watchkeeper_status=facts["watchkeeper"],
                    telegram=facts["telegram"],
                    fault_date=facts["date"],
                    is_closed_today=facts["is_closed_today"],
                    raw_text=own,
                    note_prefix="อ่านจากข้อความแจ้งเหตุ LINE",
                    extra_payload=facts["extra"],
                    retired_gates=retired_gates,
                    aliases=aliases,
                    open_date_known=facts["open_date_known"],
                    review_reasons=facts["reasons"],
                    date_from=facts["date_from"],
                    broken_doubt=drl.broken_doubt(own, whole=norm),
                    live=True,
                )
                for km in kms
            ]

    proposals, _repeated = rpt.sort_out(conn, khaeng_name, proposals, received_at=received_at, may_drop=False)
    created = _dedup_and_insert_proposals(
        conn,
        line_message_id,
        proposals,
        auto_apply=auto_apply,
        khaeng_name=khaeng_name,
        source_kind="line",
    )
    auto_applied_count = 0
    if auto_apply:
        created, auto_applied_count = _auto_apply_proposals(conn, created)
    return {"created_proposals": created, "auto_applied_count": auto_applied_count, "has_registry": True}


def _generate_and_store_ocr_proposals(
    conn: sqlite3.Connection,
    *,
    line_message_id: int,
    line_image_id: int,
    image_set_id: str | None,
    ocr_obj: dict[str, Any],
    khaeng_override: str | None = None,
    auto_apply: bool = True,
    received_at: str | None = None,
) -> dict[str, Any]:
    gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 1 ORDER BY seq, id").fetchall())
    retired_gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 0 ORDER BY seq, id").fetchall())
    open_faults = rows_to_dicts(
        conn.execute(
            f"SELECT f.*, g.km, {_REVIEWED_PROGRESS_SQL} FROM fault f JOIN gate g ON g.id = f.gate_id WHERE f.cancel_telegram IS NULL"
        ).fetchall()
    )
    _add_known_facts(conn, open_faults)
    aliases_by_khaeng: dict[str, list[dict[str, Any]]] = {}
    for a in active_gate_aliases(conn):
        aliases_by_khaeng.setdefault(a["khaeng"], []).append(a)
    generated = plr.generate_proposals_from_ocr_payload(
        ocr_obj,
        gates,
        open_faults,
        known_khaengs=_known_khaengs(conn),
        khaeng_override=khaeng_override,
        retired_gates=retired_gates,
        aliases_by_khaeng=aliases_by_khaeng,
        received_at=received_at,
    )
    created: list[dict[str, Any]] = []
    auto_applied_count = 0
    if generated["has_registry"] and generated["proposals"]:
        generated["proposals"], _repeated = rpt.sort_out(
            conn, generated["khaeng"], generated["proposals"], report_date=generated.get("report_date"), received_at=received_at,
            may_drop=generated.get("image_category") == "daily_report",
        )
        _hold_untrusted_report_date(generated["proposals"], generated.get("report_date"), received_at)
        created = _dedup_and_insert_proposals(
            conn,
            line_message_id,
            generated["proposals"],
            auto_apply=auto_apply,
            line_image_id=line_image_id,
            image_set_id=image_set_id,
            khaeng_name=generated["khaeng"] or None,
            source_kind="line",
        )
        if auto_apply:
            created, auto_applied_count = _auto_apply_proposals(conn, created)
    if (
        auto_apply
        and generated.get("has_registry")
        and generated.get("image_category") == "daily_report"
        and generated.get("khaeng")
    ):
        _record_auto_daily_confirmation(
            conn,
            khaeng_name=generated["khaeng"],
            report_date=generated.get("report_date"),
            received_at=received_at,
            line_message_id=line_message_id,
            was_read=plr.ocr_was_read(ocr_obj),
        )
    return {"generated": generated, "created_proposals": created, "auto_applied_count": auto_applied_count}


def _serialize_line_message(
    row: sqlite3.Row | dict[str, Any],
    bindings: dict[str, str] | None = None,
) -> dict[str, Any]:
    d = dict(row)
    uid = d.pop("sender_user_id", None)
    d.pop("group_id", None)
    d.pop("raw_webhook_json", None)
    d["has_sender_id"] = bool(uid)
    d["sender_bound_khaeng"] = (bindings or {}).get(uid) if uid else None
    return d


def _serialize_line_image(
    row: sqlite3.Row | dict[str, Any],
    bindings: dict[str, str] | None = None,
) -> dict[str, Any]:
    d = dict(row)
    uid = d.pop("sender_user_id", None)
    ocr_parsed = _parse_ocr_result(d.get("ocr_json"))
    d["file_url"] = None if d.get("deleted_at") or not d.get("file_path") else f"/api/line-images/{d['id']}/file"
    d["ocr_summary"] = ocr_parsed.get("summary") if isinstance(ocr_parsed, dict) else None
    d["notes_or_anomalies"] = ocr_parsed.get("notes_or_anomalies") if isinstance(ocr_parsed, dict) else []
    d["ocr_parsed"] = ocr_parsed
    d["has_sender_id"] = bool(uid)
    d["sender_bound_khaeng"] = (bindings or {}).get(uid) if uid else None
    return d


def _classify_ocr_image(
    conn: sqlite3.Connection,
    *,
    ocr_obj: dict[str, Any] | None,
    ocr_status: str,
    sender_user_id: str | None,
    received_at: str,
) -> dict[str, Any]:
    raw_cat = ""
    report_date = ""
    ocr_khaeng = ""
    if ocr_obj is not None:
        raw_cat = str(ocr_obj.get("image_category") or "").strip().lower()
        if not raw_cat and ocr_obj.get("is_daily_report"):
            raw_cat = "daily_report"
        report_date = plr.normalize_thai_date(str(ocr_obj.get("report_date") or ""))
        ocr_khaeng = plr.normalize_khaeng_name(ocr_obj.get("khaeng_name"), _known_khaengs(conn))

    if ocr_status != "done":
        image_category = "unreadable" if ocr_status == "failed" else "other"
    elif raw_cat in ("daily_report", "fault_notice", "field_photo", "other"):
        image_category = raw_cat
    else:
        image_category = "other"

    eff_khaeng, khaeng_status, khaeng_note = resolve_khaeng_for_incoming(conn, ocr_khaeng or None, sender_user_id)
    is_report_like = (ocr_status == "done" and image_category in ("daily_report", "fault_notice"))
    if is_report_like and khaeng_status == "resolved" and is_before_live_since(conn, eff_khaeng, received_at):
        before_live = True
        khaeng_note = "รับเข้าก่อนวันเริ่มขึ้นเว็บของแขวง (ไม่สร้างข้อเสนอ)"
    else:
        before_live = False

    msg_kind = "daily_report" if image_category == "daily_report" else ("incident" if image_category == "fault_notice" else "other")
    summary_txt = f"[รูปรายงาน {eff_khaeng or 'ไม่ระบุแขวง'} {report_date}]".strip()
    triage_status = "other_pending"
    expires_at: str | None = None if (is_report_like or ocr_status == "failed") else add_hours_iso(received_at, 24)
    if is_report_like:
        triage_status = "report_ready" if khaeng_status == "resolved" else "unknown_khaeng"

    return {
        "image_category": image_category,
        "report_date": report_date,
        "eff_khaeng": eff_khaeng,
        "khaeng_status": khaeng_status,
        "khaeng_note": khaeng_note,
        "is_report_like": is_report_like,
        "before_live": before_live,
        "msg_kind": msg_kind,
        "summary_txt": summary_txt,
        "triage_status": triage_status,
        "expires_at": expires_at,
    }


def ingest_line_image_into_db(
    conn: sqlite3.Connection,
    images_dir: pathlib.Path,
    data: dict[str, Any],
) -> dict[str, Any]:
    """รับรูปและผลอ่าน JSON จาก n8n บันทึกไฟล์ลงนอกรีโป แยกตามแขวง และสร้างข้อเสนอหรือพักไว้ใน 'รูปอื่น'/'ไม่รู้แขวง'"""
    msg_key = str(data.get("messageId") or "").strip()
    ev_id = str(data.get("webhookEventId") or "").strip() or (f"img-{msg_key}" if msg_key else "")
    if not msg_key and not ev_id:
        raise ValueError("ต้องระบุ messageId หรือ webhookEventId")

    if msg_key:
        tomb = conn.execute("SELECT 1 FROM line_unsent_tombstone WHERE line_message_key = ?", (msg_key,)).fetchone()
        unsent_existing = conn.execute(
            "SELECT 1 FROM line_image WHERE line_message_key = ? AND is_unsent = 1", (msg_key,)
        ).fetchone()
        if tomb or unsent_existing:
            return {"ok": True, "ignored_unsent": True, "created_proposals": []}

    received_at = str(data.get("receivedAt") or now_iso()).strip()
    sender_user_id = str(data.get("senderUserId") or "").strip() or None
    ocr_obj = _parse_ocr_result(data.get("ocrResult"))
    raw_ocr_status = str(data.get("ocrStatus") or "").strip().lower()
    ocr_engine = str(data.get("ocrEngine") or "").strip() or None
    if ocr_obj is not None and raw_ocr_status != "failed":
        ocr_status = "done"
    elif raw_ocr_status == "skipped":
        ocr_status = "skipped"
    else:
        ocr_status = "failed"

    bindings = _sender_bindings_map(conn)
    if ev_id:
        dup = conn.execute("SELECT * FROM line_image WHERE webhook_event_id = ?", (ev_id,)).fetchone()
        if dup:
            can_upgrade_ocr = (
                dup["ocr_status"] != "done"
                and ocr_status == "done"
                and dup["is_unsent"] == 0
                and dup["deleted_at"] is None
            )
            if can_upgrade_ocr:
                cls_info = _classify_ocr_image(
                    conn,
                    ocr_obj=ocr_obj,
                    ocr_status=ocr_status,
                    sender_user_id=sender_user_id or dup["sender_user_id"],
                    received_at=dup["received_at"] or received_at,
                )
                eff_khaeng = cls_info["eff_khaeng"]
                khaeng_status = cls_info["khaeng_status"]
                conn.execute(
                    """
                    UPDATE line_image
                    SET image_category = ?, khaeng_name = ?, report_date = ?,
                        ocr_engine = ?, ocr_status = ?, ocr_json = ?,
                        triage_status = ?, expires_at = ?, khaeng_status = ?, khaeng_note = ?
                    WHERE id = ?
                    """,
                    (
                        cls_info["image_category"],
                        eff_khaeng,
                        cls_info["report_date"] or None,
                        ocr_engine,
                        ocr_status,
                        json.dumps(ocr_obj, ensure_ascii=False) if ocr_obj is not None else None,
                        cls_info["triage_status"],
                        cls_info["expires_at"],
                        khaeng_status,
                        cls_info["khaeng_note"],
                        dup["id"],
                    ),
                )
                if dup["line_message_id"]:
                    conn.execute(
                        """
                        UPDATE line_message
                        SET message_kind = ?, raw_text = ?, khaeng_name = ?, khaeng_status = ?, khaeng_note = ?
                        WHERE id = ?
                        """,
                        (
                            cls_info["msg_kind"],
                            cls_info["summary_txt"],
                            eff_khaeng,
                            khaeng_status,
                            cls_info["khaeng_note"],
                            dup["line_message_id"],
                        ),
                    )
                created_proposals: list[dict[str, Any]] = []
                auto_applied_count = 0
                has_registry = False
                if cls_info["is_report_like"] and ocr_obj is not None and khaeng_status == "resolved":
                    if cls_info["before_live"]:
                        has_registry = bool(conn.execute("SELECT 1 FROM gate WHERE khaeng = ? LIMIT 1", (eff_khaeng,)).fetchone())
                    else:
                        res_prop = _generate_and_store_ocr_proposals(
                            conn,
                            line_message_id=dup["line_message_id"],
                            line_image_id=dup["id"],
                            image_set_id=dup["image_set_id"],
                            ocr_obj=ocr_obj,
                            khaeng_override=eff_khaeng,
                            received_at=dup["received_at"] or received_at,
                        )
                        created_proposals = res_prop["created_proposals"]
                        auto_applied_count = res_prop["auto_applied_count"]
                        has_registry = bool(res_prop["generated"]["has_registry"])
                        if not has_registry:
                            conn.execute("UPDATE line_image SET triage_status = 'other_district' WHERE id = ?", (dup["id"],))
                updated_row = conn.execute("SELECT * FROM line_image WHERE id = ?", (dup["id"],)).fetchone()
                return {
                    "ok": True,
                    "duplicate": False,
                    "updated_from_ocr": True,
                    "line_image": _serialize_line_image(updated_row, bindings),
                    "created_proposals": created_proposals,
                    "auto_applied_count": auto_applied_count,
                    "has_registry": has_registry,
                    "khaeng": eff_khaeng or "",
                    "khaeng_status": khaeng_status,
                }
            return {
                "ok": True,
                "duplicate": True,
                "line_image": _serialize_line_image(dup, bindings),
                "created_proposals": [],
                "khaeng": dup["khaeng_name"] or "",
            }

    image_set_id = str(data.get("imageSetId") or "").strip() or None
    image_set_index = int(data.get("imageSetIndex") or 0)
    image_set_total = int(data.get("imageSetTotal") or 0)
    inbox_id = data.get("inboxId")
    inbox_id_val = int(inbox_id) if isinstance(inbox_id, (int, float)) else None

    rel_path = ""
    sha = ""
    byte_size = int(data.get("byteSize") or 0)
    clean_mime = str(data.get("mimeType") or "image/jpeg").split(";")[0].strip().lower()
    image_b64 = str(data.get("imageBase64") or "").strip()
    if image_b64:
        rel_path, sha, byte_size, clean_mime = _decode_and_save_image(
            images_dir, image_b64, clean_mime, msg_key or ev_id, received_at
        )

    cls_info = _classify_ocr_image(
        conn,
        ocr_obj=ocr_obj,
        ocr_status=ocr_status,
        sender_user_id=sender_user_id,
        received_at=received_at,
    )
    eff_khaeng = cls_info["eff_khaeng"]
    khaeng_status = cls_info["khaeng_status"]
    khaeng_note = cls_info["khaeng_note"]
    image_category = cls_info["image_category"]
    report_date = cls_info["report_date"]
    is_report_like = cls_info["is_report_like"]
    before_live = cls_info["before_live"]
    msg_kind = cls_info["msg_kind"]
    summary_txt = cls_info["summary_txt"]
    triage_status = cls_info["triage_status"]
    expires_at = cls_info["expires_at"]

    msg_ev_id = f"imgmsg:{ev_id}" if ev_id else None
    cur_msg = conn.execute(
        """
        INSERT INTO line_message (
            webhook_event_id, line_message_id, group_id,
            sender_user_id, sender_display_name, message_kind,
            raw_text, received_at, is_edited, is_unsent, raw_webhook_json,
            khaeng_name, khaeng_status, khaeng_note
        ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, 0, 0, NULL, ?, ?, ?)
        """,
        (
            msg_ev_id,
            msg_key or None,
            sender_user_id,
            f"n8n ({ocr_engine or 'image'})",
            msg_kind,
            summary_txt,
            received_at,
            eff_khaeng,
            khaeng_status,
            khaeng_note,
        ),
    )
    line_msg_id = cur_msg.lastrowid

    cur_img = conn.execute(
        """
        INSERT INTO line_image (
            line_message_id, webhook_event_id, line_message_key, inbox_id,
            image_set_id, image_set_index, image_set_total,
            file_path, mime_type, byte_size, sha256,
            image_category, khaeng_name, report_date,
            ocr_engine, ocr_status, ocr_json,
            triage_status, attached_fault_id, received_at, expires_at, is_unsent, deleted_at,
            sender_user_id, khaeng_status, khaeng_note
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 0, NULL, ?, ?, ?)
        """,
        (
            line_msg_id,
            ev_id or None,
            msg_key or None,
            inbox_id_val,
            image_set_id,
            image_set_index,
            image_set_total,
            rel_path or None,
            clean_mime,
            byte_size,
            sha or None,
            image_category,
            eff_khaeng,
            report_date or None,
            ocr_engine,
            ocr_status,
            json.dumps(ocr_obj, ensure_ascii=False) if ocr_obj is not None else None,
            triage_status,
            received_at,
            expires_at,
            sender_user_id,
            khaeng_status,
            khaeng_note,
        ),
    )
    img_id = cur_img.lastrowid

    created_proposals: list[dict[str, Any]] = []
    auto_applied_count = 0
    has_registry = False
    if is_report_like and ocr_obj is not None and khaeng_status == "resolved":
        if before_live:
            has_registry = bool(conn.execute("SELECT 1 FROM gate WHERE khaeng = ? LIMIT 1", (eff_khaeng,)).fetchone())
        else:
            res_prop = _generate_and_store_ocr_proposals(
                conn,
                line_message_id=line_msg_id,
                line_image_id=img_id,
                image_set_id=image_set_id,
                ocr_obj=ocr_obj,
                khaeng_override=eff_khaeng,
                received_at=received_at,
            )
            created_proposals = res_prop["created_proposals"]
            auto_applied_count = res_prop["auto_applied_count"]
            has_registry = bool(res_prop["generated"]["has_registry"])
            if not has_registry:
                conn.execute("UPDATE line_image SET triage_status = 'other_district' WHERE id = ?", (img_id,))

    img_row = conn.execute("SELECT * FROM line_image WHERE id = ?", (img_id,)).fetchone()
    return {
        "ok": True,
        "line_image": _serialize_line_image(img_row, bindings),
        "created_proposals": created_proposals,
        "auto_applied_count": auto_applied_count,
        "has_registry": has_registry,
        "khaeng": eff_khaeng or "",
        "khaeng_status": khaeng_status,
    }


def apply_line_unsend(
    conn: sqlite3.Connection,
    images_dir: pathlib.Path,
    message_key: str,
    unsent_at: str | None = None,
) -> dict[str, Any]:
    """จัดการ unsend ทั้งข้อความและรูป: ย้อนกลับ auto_applied ที่คนยังไม่แก้, ถอน pending, คง confirmed/edited ไว้"""
    ts = unsent_at or now_iso()
    conn.execute(
        """
        INSERT INTO line_unsent_tombstone (line_message_key, unsent_at)
        VALUES (?, ?)
        ON CONFLICT(line_message_key) DO UPDATE SET unsent_at = excluded.unsent_at
        """,
        (message_key, ts),
    )

    def _try_revert_auto(where_sql: str, params: tuple[Any, ...]) -> None:
        auto_rows = conn.execute(
            f"SELECT id FROM proposal WHERE {where_sql} AND status = 'auto_applied' ORDER BY id DESC",
            params,
        ).fetchall()
        for ar in auto_rows:
            conn.execute("SAVEPOINT sp_unsend_undo")
            try:
                _undo_auto_applied_proposal(
                    conn,
                    ar["id"],
                    actor="ยกเลิกข้อความ LINE",
                    account_username="system",
                    session_khaeng=None,
                    after_status="withdrawn",
                )
                conn.execute("RELEASE sp_unsend_undo")
            except _ApiError:
                conn.execute("ROLLBACK TO sp_unsend_undo")
                conn.execute("RELEASE sp_unsend_undo")

    msg_rows = conn.execute("SELECT id FROM line_message WHERE line_message_id = ?", (message_key,)).fetchall()
    msg_ids = [r["id"] for r in msg_rows]
    if msg_ids:
        placeholders = ",".join("?" for _ in msg_ids)
        _try_revert_auto(f"line_message_id IN ({placeholders})", tuple(msg_ids))
        conn.execute(
            f"UPDATE line_message SET is_unsent = 1, raw_text = '[ยกเลิกข้อความ]', raw_webhook_json = NULL WHERE id IN ({placeholders})",
            msg_ids,
        )
        conn.execute(
            f"UPDATE proposal SET status = 'withdrawn' WHERE line_message_id IN ({placeholders}) AND status = 'pending'",
            msg_ids,
        )

    img_rows = conn.execute(
        "SELECT * FROM line_image WHERE line_message_key = ?",
        (message_key,),
    ).fetchall()
    withdrawn_imgs = 0
    deleted_files = 0
    for img in img_rows:
        _try_revert_auto("line_image_id = ?", (img["id"],))
        conn.execute(
            "UPDATE proposal SET status = 'withdrawn' WHERE line_image_id = ? AND status = 'pending'",
            (img["id"],),
        )
        has_kept = conn.execute(
            "SELECT 1 FROM proposal WHERE (line_image_id = ? OR line_message_id = ?) AND status IN ('confirmed', 'auto_applied') LIMIT 1",
            (img["id"], img["line_message_id"]),
        ).fetchone()
        has_fault = bool(img["attached_fault_id"])
        conn.execute("UPDATE line_image SET is_unsent = 1 WHERE id = ?", (img["id"],))
        if not has_kept and not has_fault:
            _safe_delete_image_file(images_dir, img["file_path"])
            conn.execute(
                "UPDATE line_image SET triage_status = 'unsent', deleted_at = COALESCE(deleted_at, ?) WHERE id = ?",
                (ts, img["id"]),
            )
            deleted_files += 1
        withdrawn_imgs += 1

    return {"ok": True, "messages_matched": len(msg_ids), "images_matched": withdrawn_imgs, "deleted_files": deleted_files}


def run_image_retention_cleanup(
    conn: sqlite3.Connection,
    images_dir: pathlib.Path,
    now_dt: dt.datetime | None = None,
) -> dict[str, int]:
    """ลบไฟล์รูปที่ครบอายุ: 'รูปอื่น' ครบ 24 ชม. และรูปรายงาน/รูปหน้างานหลังปิดเหตุครบ 90 วัน"""
    current = now_dt or dt.datetime.now(TZ_BKK)
    now_str = current.isoformat(timespec="seconds")
    deleted_other_24h = 0
    deleted_expired_90d = 0

    # 1. หมวด 'รูปอื่น' ที่ไม่มีใครกดภายใน 24 ชม.
    other_rows = conn.execute(
        "SELECT id, file_path, expires_at FROM line_image WHERE triage_status = 'other_pending' AND deleted_at IS NULL AND expires_at IS NOT NULL"
    ).fetchall()
    for r in other_rows:
        exp_dt = parse_iso_datetime(r["expires_at"])
        if exp_dt and current >= exp_dt:
            _safe_delete_image_file(images_dir, r["file_path"])
            conn.execute(
                "UPDATE line_image SET triage_status = 'expired_deleted', deleted_at = ? WHERE id = ?",
                (now_str, r["id"]),
            )
            deleted_other_24h += 1

    # 2. รูปรายงานและรูปที่ผูกกับเหตุขัดข้อง -> เก็บจนปิดเหตุครบ 90 วัน (ถ้าไม่มีเหตุผูก นับ 90 วันจากวันที่รายงาน/รับเข้า)
    keep_rows = conn.execute(
        """
        SELECT id, line_message_id, file_path, attached_fault_id, report_date, received_at
        FROM line_image
        WHERE deleted_at IS NULL AND triage_status IN ('report_ready', 'attached_to_fault', 'other_district')
        """
    ).fetchall()
    for img in keep_rows:
        fault_rows = conn.execute(
            """
            SELECT DISTINCT f.id, f.cancel_telegram, f.cancelled_at, f.updated_at
            FROM fault f
            WHERE f.id = ?
               OR f.source_proposal_id IN (
                   SELECT id FROM proposal WHERE line_image_id = ? OR line_message_id = ?
               )
               OR f.id IN (
                   SELECT fp.fault_id FROM fault_progress fp
                   JOIN proposal p ON p.id = fp.source_proposal_id
                   WHERE p.line_image_id = ? OR p.line_message_id = ?
               )
            """,
            (img["attached_fault_id"], img["id"], img["line_message_id"], img["id"], img["line_message_id"]),
        ).fetchall()

        if fault_rows:
            if any(fr["cancel_telegram"] is None for fr in fault_rows):
                continue
            close_dates = [
                parse_iso_datetime(fr["cancelled_at"] or fr["updated_at"])
                for fr in fault_rows
                if (fr["cancelled_at"] or fr["updated_at"])
            ]
            close_dates = [d for d in close_dates if d is not None]
            if not close_dates:
                continue
            expire_at = max(close_dates) + dt.timedelta(days=90)
        else:
            ref_dt = parse_iso_datetime(img["report_date"]) or parse_iso_datetime(img["received_at"])
            if not ref_dt:
                continue
            expire_at = ref_dt + dt.timedelta(days=90)

        if current >= expire_at:
            _safe_delete_image_file(images_dir, img["file_path"])
            conn.execute(
                "UPDATE line_image SET triage_status = 'expired_deleted', deleted_at = ? WHERE id = ?",
                (now_str, img["id"]),
            )
            deleted_expired_90d += 1

    return {"deleted_other_24h": deleted_other_24h, "deleted_expired_90d": deleted_expired_90d}


def _stations(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return rows_to_dicts(conn.execute("SELECT id, khaeng, name, ton FROM station ORDER BY khaeng, name").fetchall())


def _all_open_repair_items(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """ข้อรอซ่อมที่ค้างทั้งของเครื่องกั้นและของสถานี ให้คนตรวจเลือกว่าข้อความพูดถึงข้อไหน"""
    return rows_to_dicts(
        conn.execute(
            """SELECT 'barrier' AS point_kind, g.khaeng, i.gate_id, NULL AS station_ref, i.item_no, NULL AS equipment, i.item_text
               FROM repair_item i JOIN gate g ON g.id = i.gate_id WHERE i.status = 'open'
               UNION ALL
               SELECT 'station', s.khaeng, NULL, i.station_ref, i.item_no, i.equipment, i.item_text
               FROM station_item i JOIN station s ON s.id = i.station_ref WHERE i.status = 'open'
               ORDER BY 1, 3, 4, 5"""
        ).fetchall()
    )


def _set_auto_apply(conn: sqlite3.Connection, khaeng: str, enabled: Any, *, actor: str, account_username: str | None) -> None:
    """เปิดหรือปิดบันทึกอัตโนมัติของแขวง ข้อเสนอที่รออยู่ไม่ถูกบันทึกตาม ต้องมีคนตรวจ"""
    if not isinstance(enabled, bool):
        raise _ApiError(HTTPStatus.BAD_REQUEST, "enabled ต้องเป็น true หรือ false")
    cur = conn.execute(
        """UPDATE khaeng_setting SET auto_apply_enabled = ?, auto_apply_changed_by = ?, auto_apply_changed_at = ?,
               auto_apply_changed_account = ? WHERE khaeng = ?""",
        (int(enabled), actor, now_iso(), account_username, khaeng),
    )
    if not cur.rowcount:
        raise _ApiError(HTTPStatus.CONFLICT, "แขวงนี้ยังไม่ได้ตั้งค่าเริ่มใช้เว็บ ให้ยืนยันเหตุค้างชุดแรกก่อน")


def build_bootstrap_payload(conn: sqlite3.Connection, account: dict[str, Any] | None = None) -> dict[str, Any]:
    units = rows_to_dicts(conn.execute("SELECT * FROM unit_ton ORDER BY id").fetchall())
    gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 1 ORDER BY seq, id").fetchall())
    retired_gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 0 ORDER BY seq, id").fetchall())
    faults = rows_to_dicts(conn.execute("SELECT * FROM fault ORDER BY id").fetchall())
    progress = rows_to_dicts(conn.execute("SELECT * FROM fault_progress ORDER BY id").fetchall())
    proposals = rows_to_dicts(conn.execute("SELECT * FROM proposal ORDER BY id").fetchall())
    for p in proposals:
        if p["status"] == "pending":
            p["unreadable_dates"] = _unreadable_dates(
                p["proposal_kind"], _safe_json_loads(p["proposed_payload_json"]) or {}
            )
            p["fault_unreadable_dates"] = _fault_choice_bad_dates(p["proposal_kind"], _safe_json_loads(p["proposed_payload_json"]))
    registry_history = rows_to_dicts(conn.execute("SELECT * FROM registry_history ORDER BY id DESC").fetchall())
    gate_events = rows_to_dicts(conn.execute(
        "SELECT id, gate_id, event_kind, event_date, date_from, detail, cancel_telegram, proposal_id, recorded_by, recorded_at"
        " FROM gate_event ORDER BY event_date DESC, id DESC"
    ).fetchall())
    daily_confirmations = rows_to_dicts(conn.execute("SELECT * FROM daily_confirmation ORDER BY confirm_date DESC, id DESC").fetchall())
    bindings = _sender_bindings_map(conn)
    line_messages = [
        _serialize_line_message(r, bindings)
        for r in conn.execute(
            """
            SELECT id, webhook_event_id, line_message_id, sender_user_id, sender_display_name,
                   message_kind, raw_text, received_at, is_edited, is_unsent,
                   khaeng_name, khaeng_status, khaeng_note
            FROM line_message
            ORDER BY id DESC
            """
        ).fetchall()
    ]
    line_images = [
        _serialize_line_image(r, bindings)
        for r in conn.execute(
            """
            SELECT id, line_message_id, webhook_event_id, line_message_key, inbox_id,
                   image_set_id, image_set_index, image_set_total, file_path, mime_type, byte_size,
                   image_category, khaeng_name, report_date, ocr_engine, ocr_status, ocr_json,
                   triage_status, attached_fault_id, received_at, expires_at, is_unsent, deleted_at,
                   sender_user_id, khaeng_status, khaeng_note
            FROM line_image
            ORDER BY received_at DESC, id DESC
            """
        ).fetchall()
    ]

    pending_by_gate: dict[int, list[dict[str, Any]]] = {}
    for row in conn.execute(
        "SELECT id, gate_id, question_code, field_name, topic, current_note, question_text, status FROM gate_pending_flag WHERE status = 'pending' ORDER BY question_code, id"
    ).fetchall():
        pending_by_gate.setdefault(row["gate_id"], []).append(dict(row))

    khaeng_settings = [
        {
            "khaeng_name": r["khaeng"],
            "live_since": r["live_since"],
            "initial_confirmed_at": r["initial_confirmed_at"],
            "initial_confirmed_by": r["initial_confirmed_by"],
            "initial_confirmed_account": r["initial_confirmed_account"],
            "auto_apply_enabled": bool(r["auto_apply_enabled"]),
            "auto_apply_changed_by": r["auto_apply_changed_by"],
            "auto_apply_changed_at": r["auto_apply_changed_at"],
        }
        for r in conn.execute("SELECT * FROM khaeng_setting").fetchall()
    ]

    repeat_map = compute_repeat_faults(faults)
    for g in gates:
        rep = repeat_map.get(g["id"], {"is_repeat_fault": False, "count_in_30_days": 0})
        g["is_repeat_fault"] = rep["is_repeat_fault"]
        g["fault_count_in_30_days"] = rep["count_in_30_days"]
        g["pending_flags"] = pending_by_gate.get(g["id"], [])
    for g in retired_gates:
        g["is_repeat_fault"] = False
        g["fault_count_in_30_days"] = 0
        g["pending_flags"] = pending_by_gate.get(g["id"], [])

    out: dict[str, Any] = {
        "units": units,
        "gates": gates,
        "retired_gates": retired_gates,
        "faults": faults,
        "fault_progress": progress,
        "gate_events": gate_events,
        "proposals": proposals,
        "registry_history": registry_history,
        "gate_aliases": active_gate_aliases(conn),
        "daily_confirmations": daily_confirmations,
        "khaeng_settings": khaeng_settings,
        "stations": _stations(conn),
        "open_repair_items": _all_open_repair_items(conn),
        "line_messages": line_messages,
        "daily_report_reads": latest_daily_report_reads(conn),
        "line_images": line_images,
        "server_today": dt.datetime.now(TZ_BKK).date().isoformat(),
    }
    if account is not None:
        out["account"] = account
    return out


class _ApiError(Exception):
    def __init__(self, status: int, message: str, extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = int(status)
        self.message = message
        self.extra = dict(extra or {})


CODE_TO_KHAENG = {"ลช": "ลำชี", "นว": "นครสวรรค์", "ลป": "ลำปาง", "กค": "แก่งคอย"}
ANSWER_FIELD_MAP = {
    "system": "system_type",
    "system_type": "system_type",
    "brand": "brand",
    "installer": "installer",
    "double_track": "double_track",
    "open_date": "open_date",
    "owner": "caretaker",
    "caretaker": "caretaker",
    "warranty": "warranty",
    "lat": "lat",
    "note": "note",
    "posts": "posts",
    "ton": "ton",
    "between": "between_stations",
    "between_stations": "between_stations",
    "type": "gate_type",
    "gate_type": "gate_type",
    "gate_status": "gate_status",
}
ALLOWED_GATE_EDIT_FIELDS = {
    "ton", "between_stations", "gate_type", "system_type", "brand", "installer",
    "double_track", "open_date", "caretaker", "warranty", "gate_status",
    "lat", "lng", "posts", "note",
}
ALLOWED_PROPOSAL_GATE_FIELDS = ALLOWED_GATE_EDIT_FIELDS | {"is_active"}
FORBIDDEN_GATE_EDIT_FIELDS = {"id", "seq", "km", "km_meters", "khaeng", "center", "is_active"}


def _parse_lat_lng_pair(raw: Any) -> tuple[float, float] | None:
    if isinstance(raw, (int, float)):
        return None
    s = str(raw or "").strip()
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)", s)
    if not m:
        return None
    return float(m.group(1)), float(m.group(2))


def _resolve_pending_flags_for_field(
    conn: sqlite3.Connection,
    gate_id: int,
    field_name: str,
    *,
    question_code: str | None = None,
    resolved_by: str,
    resolved_at: str,
    proposal_id: int | None = None,
) -> None:
    if question_code:
        conn.execute(
            """
            UPDATE gate_pending_flag
            SET status = 'resolved', resolved_by = ?, resolved_at = ?, resolved_proposal_id = ?
            WHERE gate_id = ? AND question_code = ? AND status = 'pending'
            """,
            (resolved_by, resolved_at, proposal_id, gate_id, question_code),
        )
    else:
        conn.execute(
            """
            UPDATE gate_pending_flag
            SET status = 'resolved', resolved_by = ?, resolved_at = ?, resolved_proposal_id = ?
            WHERE gate_id = ? AND field_name = ? AND status = 'pending'
            """,
            (resolved_by, resolved_at, proposal_id, gate_id, field_name),
        )
    _refresh_gate_pending_confirm(conn, gate_id)


def _apply_gate_field_update(
    conn: sqlite3.Connection,
    gate_row: sqlite3.Row,
    *,
    field_name: str,
    new_val: Any,
    change_kind: str,
    source_date: str | None,
    source_label: str | None,
    reason: str | None,
    actor: str,
    account_username: str | None,
    ts: str,
    proposal_id: int | None = None,
    line_message_id: int | None = None,
    question_code: str | None = None,
) -> None:
    gid = gate_row["id"]
    if field_name == "lat":
        pair = _parse_lat_lng_pair(new_val)
        if pair is not None:
            new_lat, new_lng = pair
            old_lat, old_lng = gate_row["lat"], gate_row["lng"]
            conn.execute("UPDATE gate SET lat = ?, lng = ?, updated_at = ? WHERE id = ?", (new_lat, new_lng, ts, gid))
            conn.execute(
                """
                INSERT INTO registry_history (
                    gate_id, proposal_id, line_message_id, change_kind,
                    field_name, old_value, new_value, source_date, source_label,
                    reason, confirmed_by, confirmed_at, account_username
                ) VALUES (?, ?, ?, ?, 'lat', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (gid, proposal_id, line_message_id, change_kind, str(old_lat), str(new_lat), source_date, source_label, reason, actor, ts, account_username),
            )
            if old_lng != new_lng:
                conn.execute(
                    """
                    INSERT INTO registry_history (
                        gate_id, proposal_id, line_message_id, change_kind,
                        field_name, old_value, new_value, source_date, source_label,
                        reason, confirmed_by, confirmed_at, account_username
                    ) VALUES (?, ?, ?, ?, 'lng', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (gid, proposal_id, line_message_id, change_kind, str(old_lng), str(new_lng), source_date, source_label, reason, actor, ts, account_username),
                )
            _resolve_pending_flags_for_field(
                conn, gid, "lat", question_code=question_code, resolved_by=actor, resolved_at=ts, proposal_id=proposal_id
            )
            return

    old_val = gate_row[field_name]
    db_val = int(new_val) if field_name == "is_active" else new_val
    if field_name == "is_active" and db_val == 0:
        conn.execute("UPDATE gate SET gate_status = 'ยกเลิกแล้ว' WHERE id = ?", (gid,))
    if field_name == "open_date":
        iso_chk = parse_date_to_iso(str(new_val or ""))
        if iso_chk or (re.search(r"\b2[45]\d{2}\b", str(new_val or "")) and not plr.is_impossible_date(new_val)):
            conn.execute("UPDATE gate SET open_date = ?, date_warning = NULL, updated_at = ? WHERE id = ?", (db_val, ts, gid))
        else:
            conn.execute("UPDATE gate SET open_date = ?, updated_at = ? WHERE id = ?", (db_val, ts, gid))
    else:
        conn.execute(f"UPDATE gate SET {field_name} = ?, updated_at = ? WHERE id = ?", (db_val, ts, gid))

    conn.execute(
        """
        INSERT INTO registry_history (
            gate_id, proposal_id, line_message_id, change_kind,
            field_name, old_value, new_value, source_date, source_label,
            reason, confirmed_by, confirmed_at, account_username
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            gid,
            proposal_id,
            line_message_id,
            change_kind,
            field_name,
            "" if old_val is None else str(old_val),
            "" if db_val is None else str(db_val),
            source_date,
            source_label,
            reason,
            actor,
            ts,
            account_username,
        ),
    )
    _resolve_pending_flags_for_field(
        conn, gid, field_name, question_code=question_code, resolved_by=actor, resolved_at=ts, proposal_id=proposal_id
    )


def _is_auto_apply_enabled(conn: sqlite3.Connection, khaeng_name: str | None) -> bool:
    if not khaeng_name:
        return False
    row = conn.execute("SELECT auto_apply_enabled FROM khaeng_setting WHERE khaeng = ?", (khaeng_name,)).fetchone()
    if not row:
        return True
    val = row["auto_apply_enabled"]
    return True if val is None else bool(val)


def _report_date_problem(
    report_date: str | None, received_at: str | None, max_age_days: int = plr.REPORT_DATE_MAX_AGE_DAYS
) -> str:
    """เหตุผลที่เชื่อวันที่ของรายงานไม่ได้: ไม่มีในปฏิทิน อ่านไม่ออก หรือห่างจากวันที่ส่งมาก ("" = ใช้ได้)"""
    if plr.is_impossible_date(report_date):
        return plr.unreadable_date_reason(str(report_date))
    return plr.far_date_reason(report_date, received_at, max_age_days, "วันที่ของรายงาน")


def _note_unreadable_report_date(
    conn: sqlite3.Connection, line_message_id: int | None, report_date: str | None, received_at: str | None
) -> bool:
    """รายงานที่เชื่อวันที่ไม่ได้: จดเหตุผลที่ข้อความและรูป คืน True ถ้าวันที่มีปัญหา"""
    problem = _report_date_problem(report_date, received_at)
    if not problem:
        return False
    note = f"{problem} ยังไม่ยืนยันข้อมูลประจำวัน ให้คนแขวงตรวจ"
    conn.execute("UPDATE line_message SET khaeng_note = ? WHERE id = ?", (note, line_message_id))
    conn.execute("UPDATE line_image SET khaeng_note = ? WHERE line_message_id = ?", (note, line_message_id))
    return True


def _record_auto_daily_confirmation(
    conn: sqlite3.Connection,
    *,
    khaeng_name: str,
    report_date: str | None,
    received_at: str | None,
    line_message_id: int | None,
    was_read: bool,
) -> None:
    """นับว่าวันนั้นมีรายงาน เฉพาะเมื่ออ่านเนื้อหาได้จริงและแขวงเปิดนำเข้าอัตโนมัติ"""
    if not khaeng_name:
        return
    if _note_unreadable_report_date(conn, line_message_id, report_date, received_at):
        return  # ไม่รู้ว่าเป็นรายงานของวันไหน จึงไม่ยืนยันวันที่รับข้อความแทน
    if not was_read or not _is_auto_apply_enabled(conn, khaeng_name):
        return
    confirm_date = (
        parse_date_to_iso(report_date)
        or (received_at[:10] if received_at and len(received_at) >= 10 else None)
        or now_iso()[:10]
    )
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO daily_confirmation (khaeng, confirm_date, method, line_message_id, confirmed_by, confirmed_at, account_username)
        VALUES (?, ?, 'line_auto', ?, 'ระบบอัตโนมัติ (LINE)', ?, 'system')
        ON CONFLICT(khaeng, confirm_date) DO NOTHING
        """,
        (khaeng_name, confirm_date, line_message_id, ts),
    )


def _is_proposal_auto_applicable(conn: sqlite3.Connection, prop: dict[str, Any]) -> bool:
    if prop.get("status") != "pending" or prop.get("source_kind") != "line":
        return False
    pkind = prop.get("proposal_kind")
    if pkind not in ("open_fault", "fault_progress"):
        return False
    khaeng = prop.get("khaeng_name") or ""
    if not _is_auto_apply_enabled(conn, khaeng):
        return False
    gid = prop.get("gate_id")
    if not gid or prop.get("km_match_status") != "จับคู่ได้":
        return False
    diff_m = prop.get("km_diff_meters")
    if diff_m is None or float(diff_m) > 50.0:
        return False
    g_row = conn.execute("SELECT * FROM gate WHERE id = ?", (gid,)).fetchone()
    if not g_row or g_row["is_active"] == 0 or g_row["khaeng"] != khaeng or g_row["gate_status"] == "ยกเลิกแล้ว":
        return False

    payload = _safe_json_loads(prop.get("proposed_payload_json")) or {}
    # คำที่จำไว้และเสาโทรเลขเติมเครื่องให้เท่านั้น ต้องมีคนกดยืนยัน
    if (payload.get("match") or {}).get("method") not in gm.AUTO_APPLY_METHODS:
        return False
    if payload.get("open_date_missing") or payload.get("review_reason") or _unreadable_dates(pkind, payload):
        return False

    is_closed_today = bool(payload.get("is_closed_today"))
    if pkind == "open_fault":
        if is_closed_today:
            has_tel = plr.is_telegram_number(payload.get("cancel_telegram") or payload.get("close_telegram"))
            close_iso = parse_date_to_iso(payload.get("cancelled_at") or payload.get("close_date"))
            if payload.get("history_only"):
                return bool(close_iso)
            if not (has_tel or close_iso):
                return False
            rep_iso = parse_date_to_iso(payload.get("reported_at"))
            if rep_iso and close_iso and close_iso < rep_iso:
                return False
            return True
        if not parse_date_to_iso(payload.get("reported_at")):
            return False
        existing = conn.execute("SELECT 1 FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (gid,)).fetchone()
        return existing is None

    fid = prop.get("fault_id")
    if not fid:
        return False
    f_row = conn.execute("SELECT * FROM fault WHERE id = ?", (fid,)).fetchone()
    if not f_row or f_row["cancel_telegram"] is not None:
        return False
    if is_closed_today:
        has_tel = plr.is_telegram_number(payload.get("cancel_telegram") or payload.get("close_telegram"))
        close_iso = parse_date_to_iso(payload.get("cancelled_at") or payload.get("close_date"))
        if not (has_tel or close_iso):
            return False
        rep_iso = parse_date_to_iso(f_row["reported_at"])
        if rep_iso and close_iso and close_iso < rep_iso:
            return False
        return True
    if payload.get("has_change") is not True or payload.get("detail_only"):
        return False
    # ไม่มีโทรเลข: วันแจ้งที่ไม่ตรงกับเว็บให้คนดู
    return plr.is_telegram_number(payload.get("related_telegram")) or "วันที่ไม่ตรง" not in str(payload.get("diff_summary"))


def _apply_line_extras(conn: sqlite3.Connection, fault_id: int, merged: dict[str, Any]) -> None:
    """เลขที่แจ้งความ คู่กรณี ผู้แก้ไข และความเสียหายที่ส่งมาใน LINE ลงช่องของเหตุขัดข้อง (ไม่ทับค่าที่คนแขวงกรอกไว้แล้ว)"""
    police = (merged.get("police_report_no") or "").strip() or None
    party = (merged.get("damage_party") or "").strip() or None
    fixed_by = (merged.get("fixed_by") or "").strip() or None
    hd_raw, da_raw = bsk.parse_damage(merged.get("damage"))
    has_dmg = hd_raw or None
    dmg_amt = da_raw or None
    if merged.get("spare_parts"):
        conn.execute(
            "UPDATE fault SET spare_parts = ? WHERE id = ? AND IFNULL(spare_parts, '') IN ('', '—', 'ไม่มีข้อมูล')",
            (merged["spare_parts"], fault_id),
        )
    if police or party or fixed_by or has_dmg or dmg_amt:
        conn.execute(
            """
            UPDATE fault
            SET police_report_no = COALESCE(police_report_no, ?),
                damage_party = COALESCE(damage_party, ?),
                fixed_by = COALESCE(fixed_by, ?),
                has_damage = COALESCE(has_damage, ?),
                damage_amount = COALESCE(damage_amount, ?)
            WHERE id = ?
            """,
            (police, party, fixed_by, has_dmg, dmg_amt, fault_id),
        )


def _auto_apply_proposals(
    conn: sqlite3.Connection,
    created: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    out: list[dict[str, Any]] = []
    applied_count = 0
    for prop in created:
        if not _is_proposal_auto_applicable(conn, prop):
            out.append(prop)
            continue
        conn.execute("SAVEPOINT sp_auto_apply")
        try:
            updated = _apply_proposal_review(
                conn,
                prop["id"],
                action="confirm",
                actor="ระบบอัตโนมัติ (LINE)",
                account_username="system",
                session_khaeng=prop["khaeng_name"] or "",
                review_note="นำเข้าอัตโนมัติจาก LINE (ความมั่นใจสูง)",
                auto_apply=True,
            )
            conn.execute("RELEASE sp_auto_apply")
            out.append(updated)
            applied_count += 1
        except _ApiError:
            conn.execute("ROLLBACK TO sp_auto_apply")
            conn.execute("RELEASE sp_auto_apply")
            out.append(prop)
    return out, applied_count


def _enqueue_fault_basket(
    conn: sqlite3.Connection,
    *,
    action: str,
    fault_id: int,
    khaeng: str,
    gate_id: int,
    source_line_message_id: int | None = None,
    source_proposal_id: int | None = None,
    created_at: str | None = None,
    note_override: str | None = None,
    tg_override: str | None = None,
    tg_date_override: str | None = None,
    damage_raw: str | None = None,
) -> dict[str, Any]:
    """ใส่รายการเหตุขัดข้องที่ยืนยันแล้วลงตะกร้าส่งแอปแขวง (level='top')"""
    f_row = conn.execute("SELECT * FROM fault WHERE id = ?", (fault_id,)).fetchone()
    if not f_row:
        return {}
    hd = f_row["has_damage"]
    da = f_row["damage_amount"]
    if (not hd and not da) and damage_raw:
        hd, da = bsk.parse_damage(damage_raw)
    tg1_raw = f_row["report_telegram"]
    tg1_date = f_row["reported_at"]
    if action == "progress" and tg_override:
        tg1_raw = tg_override
        tg1_date = tg_date_override or tg1_date
    if not plr.is_telegram_number(tg1_raw):
        tg1_raw = tg1_date = None  # วันแจ้งของเหตุที่ยังไม่มีเลข ไม่ใช่วันที่ของโทรเลข
    return bsk.enqueue_basket(
        conn,
        khaeng=khaeng,
        action=action,
        level="top",
        gate_id=gate_id,
        fault_id=fault_id,
        source_line_message_id=source_line_message_id,
        source_proposal_id=source_proposal_id,
        item_ref=f"F{fault_id}",
        text_body=f_row["symptom_detail"] or f_row["symptom"],
        cause=f_row["cause"],
        usability=f_row["usability"],
        watchkeeper=f_row["watchkeeper_status"],
        repair_status=f_row["repair_status"],
        note=note_override,
        notified_at=f_row["notified_at"] or f_row["created_at"],
        tg1_raw=tg1_raw,
        tg1_date=tg1_date,
        tg2_raw=f_row["cancel_telegram"],
        tg2_date=f_row["cancelled_at"],
        repair_detail=f_row["repair_detail"],
        spare_parts=f_row["spare_parts"],
        police_report_no=f_row["police_report_no"],
        counterparty=f_row["damage_party"],
        has_damage=hd,
        damage_amount=da,
        photo_urls=f_row["photo_path"],
        created_at=created_at,
    )


def _undo_auto_applied_proposal(
    conn: sqlite3.Connection,
    proposal_id: int,
    *,
    actor: str,
    account_username: str | None,
    session_khaeng: str | None,
    after_status: str = "pending",
) -> dict[str, Any]:
    if after_status not in ("pending", "dismissed", "withdrawn"):
        raise _ApiError(HTTPStatus.BAD_REQUEST, "after_status ไม่ถูกต้อง")
    ts = now_iso()
    prop = conn.execute("SELECT * FROM proposal WHERE id = ?", (proposal_id,)).fetchone()
    if not prop:
        raise _ApiError(HTTPStatus.NOT_FOUND, "ไม่พบข้อเสนอที่ระบุ")
    if session_khaeng is not None and (prop["khaeng_name"] or "") != session_khaeng:
        raise _ApiError(HTTPStatus.FORBIDDEN, "ไม่มีสิทธิ์จัดการข้อเสนอของแขวงอื่น")
    if prop["status"] != "auto_applied" or not prop["auto_applied"]:
        raise _ApiError(HTTPStatus.CONFLICT, "ข้อเสนอนี้ไม่ได้อยู่ในสถานะนำเข้าอัตโนมัติ")
    snap = _safe_json_loads(prop["undo_snapshot_json"])
    if not isinstance(snap, dict) or not snap.get("action"):
        raise _ApiError(HTTPStatus.CONFLICT, "ไม่พบข้อมูลสภาพเดิมสำหรับย้อนกลับ")

    action_kind = snap["action"]
    if action_kind == "open_fault":
        fid = snap.get("created_fault_id")
        f_row = conn.execute("SELECT * FROM fault WHERE id = ?", (fid,)).fetchone()
        if not f_row:
            raise _ApiError(HTTPStatus.NOT_FOUND, "ไม่พบเหตุขัดข้องที่ระบบนำเข้าไว้")
        if f_row["auto_applied"] == 0 or f_row["updated_at"] != snap.get("applied_at"):
            raise _ApiError(HTTPStatus.CONFLICT, "เหตุขัดข้องนี้ถูกแก้ไขโดยเจ้าหน้าที่แล้ว กรุณาแก้ไขจากหน้าเหตุขัดข้อง")
        extra_prog = conn.execute(
            "SELECT 1 FROM fault_progress WHERE fault_id = ? AND (source_proposal_id IS NULL OR source_proposal_id != ?) LIMIT 1",
            (fid, proposal_id),
        ).fetchone()
        if extra_prog:
            raise _ApiError(HTTPStatus.CONFLICT, "เหตุขัดข้องนี้มีความคืบหน้าเพิ่มเติมจากเจ้าหน้าที่แล้ว กรุณาแก้ไขจากหน้าเหตุขัดข้อง")
        conn.execute("UPDATE line_image SET attached_fault_id = NULL WHERE attached_fault_id = ?", (fid,))
        conn.execute("UPDATE proposal SET fault_id = NULL WHERE fault_id = ?", (fid,))
        conn.execute("UPDATE app_basket SET fault_id = NULL WHERE fault_id = ?", (fid,))
        conn.execute("DELETE FROM fault_progress WHERE fault_id = ?", (fid,))
        conn.execute("DELETE FROM fault WHERE id = ?", (fid,))
        bsk.enqueue_basket(
            conn,
            khaeng=prop["khaeng_name"] or "",
            action="withdraw",
            level="top",
            gate_id=snap.get("gate_id"),
            fault_id=None,
            source_line_message_id=prop["line_message_id"],
            source_proposal_id=proposal_id,
            item_ref=f"F{fid}",
            note=f"ถอนรายการ ({actor})",
            created_at=ts,
        )
        if not snap.get("is_closed_today") and snap.get("gate_id") and snap.get("prev_gate_status"):
            has_other_open = conn.execute(
                "SELECT 1 FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL LIMIT 1",
                (snap["gate_id"],),
            ).fetchone()
            if not has_other_open:
                conn.execute(
                    "UPDATE gate SET gate_status = ?, updated_at = ? WHERE id = ?",
                    (snap["prev_gate_status"], ts, snap["gate_id"]),
                )

    elif action_kind in ("fault_progress", "fault_progress_close"):
        fid = snap.get("fault_id")
        f_row = conn.execute("SELECT * FROM fault WHERE id = ?", (fid,)).fetchone()
        if not f_row:
            raise _ApiError(HTTPStatus.NOT_FOUND, "ไม่พบเหตุขัดข้องเดิม")
        if f_row["auto_applied"] == 0 or f_row["updated_at"] != snap.get("applied_at"):
            raise _ApiError(HTTPStatus.CONFLICT, "เหตุขัดข้องนี้ถูกแก้ไขโดยเจ้าหน้าที่แล้ว กรุณาแก้ไขจากหน้าเหตุขัดข้อง")
        prog_id = snap.get("created_progress_id")
        newer_prog = conn.execute(
            "SELECT 1 FROM fault_progress WHERE fault_id = ? AND id > ? LIMIT 1",
            (fid, prog_id or 0),
        ).fetchone()
        if newer_prog:
            raise _ApiError(HTTPStatus.CONFLICT, "มีบันทึกความคืบหน้าใหม่กว่าแล้ว ไม่สามารถย้อนกลับอัตโนมัติได้")
        if action_kind == "fault_progress_close":
            other_open = conn.execute(
                "SELECT 1 FROM fault WHERE gate_id = ? AND id != ? AND cancel_telegram IS NULL LIMIT 1",
                (f_row["gate_id"], fid),
            ).fetchone()
            if other_open:
                raise _ApiError(HTTPStatus.CONFLICT, "เครื่องกั้นนี้มีเหตุขัดข้องใหม่เปิดอยู่แล้ว จึงย้อนกลับสถานะเดิมไม่ได้")
        if prog_id:
            conn.execute("DELETE FROM fault_progress WHERE id = ?", (prog_id,))
        pf = snap.get("prev_fault") or {}
        for col in ("report_telegram", "reported_at", "reported_time", "reported_at_from", "symptom"):
            if col in pf:  # สภาพเดิมที่เก็บไว้ก่อนมีช่องเหล่านี้จะไม่มีค่า
                conn.execute(f"UPDATE fault SET {col} = ? WHERE id = ?", (pf[col], fid))
        conn.execute(
            """
            UPDATE fault
            SET repair_status = ?, cause = COALESCE(?, cause), usability = ?, watchkeeper_status = ?,
                cancel_telegram = ?, cancelled_at = ?, repair_detail = ?, spare_parts = ?,
                police_report_no = ?, damage_party = ?, fixed_by = ?, has_damage = ?, damage_amount = ?,
                updated_by = ?, updated_at = ?, account_username = ?, auto_applied = ?
            WHERE id = ?
            """,
            (
                pf.get("repair_status"),
                pf.get("cause"),
                pf.get("usability"),
                pf.get("watchkeeper_status"),
                pf.get("cancel_telegram"),
                pf.get("cancelled_at"),
                pf.get("repair_detail"),
                pf.get("spare_parts"),
                pf.get("police_report_no"),
                pf.get("damage_party"),
                pf.get("fixed_by"),
                pf.get("has_damage"),
                pf.get("damage_amount"),
                pf.get("updated_by"),
                pf.get("updated_at"),
                pf.get("account_username"),
                int(pf.get("auto_applied") or 0),
                fid,
            ),
        )
        bsk.enqueue_basket(
            conn,
            khaeng=prop["khaeng_name"] or "",
            action="withdraw",
            level="top",
            gate_id=f_row["gate_id"],
            fault_id=fid,
            source_line_message_id=prop["line_message_id"],
            source_proposal_id=proposal_id,
            item_ref=f"F{fid}",
            note=f"ถอนความคืบหน้า/ปิดงาน ({actor})",
            created_at=ts,
        )
        if action_kind == "fault_progress_close" and snap.get("gate_id") and snap.get("prev_gate_status"):
            conn.execute(
                "UPDATE gate SET gate_status = ?, updated_at = ? WHERE id = ?",
                (snap["prev_gate_status"], ts, snap["gate_id"]),
            )
    elif action_kind == "gate_event":
        if snap.get("created_event_id"):
            conn.execute("DELETE FROM gate_event WHERE id = ?", (snap["created_event_id"],))
    else:
        raise _ApiError(HTTPStatus.CONFLICT, f"ไม่รองรับการย้อนกลับชนิด {action_kind}")

    note_txt = f"ย้อนกลับโดย {actor}" if after_status != "withdrawn" else f"ถอนและย้อนกลับโดย {actor}"
    conn.execute(
        """
        UPDATE proposal
        SET status = ?, auto_applied = 0, undo_snapshot_json = NULL,
            reviewed_by = ?, reviewed_at = ?, review_note = ?, account_username = ?
        WHERE id = ?
        """,
        (after_status, actor, ts, note_txt, account_username, proposal_id),
    )
    return dict(conn.execute("SELECT * FROM proposal WHERE id = ?", (proposal_id,)).fetchone())


def _record_gate_event(
    conn: sqlite3.Connection,
    prop: sqlite3.Row,
    gate_id: int,
    merged: dict[str, Any],
    *,
    event_date: str,
    date_from: str | None,
    actor: str,
    account_username: str | None,
    ts: str,
) -> int | None:
    """แจ้งว่าใช้ได้แล้วโดยไม่มีเหตุเปิดค้าง เก็บเป็นประวัติของเครื่อง คืนเลขแถวใหม่ (None = เคยเก็บข้อความนี้ของวันนั้นแล้ว)"""
    detail = str(merged.get("raw_text") or merged.get("note") or "แจ้งว่าแก้ไขแล้ว").strip()
    key = drl.line_key(detail)
    same = conn.execute(
        "SELECT 1 FROM gate_event WHERE gate_id = ? AND event_date = ? AND text_key = ?", (gate_id, event_date, key)
    ).fetchone()
    if same:
        return None
    return conn.execute(
        """
        INSERT INTO gate_event (
            gate_id, event_kind, event_date, date_from, detail, text_key, cancel_telegram,
            line_message_id, proposal_id, recorded_by, recorded_at, account_username
        ) VALUES (?, 'usable', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            gate_id, event_date, date_from, detail, key,
            plr.telegram_or_none(merged.get("cancel_telegram") or merged.get("close_telegram")),
            prop["line_message_id"], prop["id"], actor, ts, account_username,
        ),
    ).lastrowid


def _refuse_if_already_ended(conn: sqlite3.Connection, prop: sqlite3.Row, gate_id: int, rep_iso: str, sent_at: str | None) -> None:
    """รายการเก่าในคิว ซึ่งเหตุของเครื่องเดียวกันถูกเปิดทีหลังแล้วปิดไปแล้ว ต้องไม่เปิดเหตุซ้ำ"""
    day = parse_date_to_iso(rep_iso)
    for f in conn.execute(
        "SELECT * FROM fault WHERE gate_id = ? AND cancel_telegram IS NOT NULL ORDER BY id DESC", (gate_id,)
    ).fetchall():
        ended = parse_date_to_iso(f["cancelled_at"])
        opened_at, sent = parse_iso_datetime(f["created_at"]), parse_iso_datetime(sent_at)
        opened_later = (
            f["source_proposal_id"] > prop["id"] if f["source_proposal_id"] else bool(opened_at and sent and opened_at > sent)
        )
        if day and ended and ended >= day and opened_later:
            raise _ApiError(
                HTTPStatus.CONFLICT,
                f"เหตุของเครื่องนี้ที่แจ้งทีหลังปิดไปแล้วเมื่อ {plr.iso_to_thai_short(ended)} ถ้าเป็นเรื่องเดิมให้ปัดตก ถ้าเสียใหม่ให้แจ้งจากหน้าแจ้งเหตุขัดข้อง",
            )


def _reported_at_from(payload: dict[str, Any], edits: dict[str, Any], report_tel: str | None) -> str:
    """ที่มาของวันแจ้ง: คนแก้เอง (web) หรือที่ตัวอ่านบอกไว้"""
    typed = parse_date_to_iso(edits.get("reported_at"))
    if typed and typed != parse_date_to_iso(payload.get("reported_at") or payload.get("reported_at_line")):
        return "telegram" if report_tel else "web"
    known = payload.get("reported_at_from")
    if known:
        return str(known)
    if not payload.get("reported_at"):
        return "sent"
    return "telegram" if report_tel else "report"


_UNKNOWN_VALUES = ("", "—", "-", "ยังไม่ระบุ", "ไม่มีข้อมูล", "ไม่ทราบสาเหตุ")


def _move_reported_day(conn: sqlite3.Connection, fault_id: int, day: str, date_from: str) -> None:
    """เปลี่ยนวันแจ้ง เวลาที่กรอกไว้เป็นของวันเดิม ถ้าวันเปลี่ยนจึงใช้ต่อไม่ได้"""
    conn.execute(
        "UPDATE fault SET reported_time = CASE WHEN reported_at = ? THEN reported_time END, reported_at = ?, reported_at_from = ? WHERE id = ?",
        (day, day, date_from, fault_id),
    )


def _join_open_fault(
    conn: sqlite3.Connection,
    prop: sqlite3.Row,
    fault: sqlite3.Row,
    merged: dict[str, Any],
    *,
    report_tel: str | None,
    rep_iso: str,
    date_from: str,
    actor: str,
    account_username: str | None,
    ts: str,
) -> None:
    """รายการที่ค้างในคิวของเครื่องที่มีเหตุเปิดอยู่แล้ว รวมเข้าเหตุนั้น เติมเฉพาะช่องที่ยังไม่รู้ ไม่ทับค่าปัจจุบัน"""
    fid = fault["id"]
    fills_tel = report_tel if not plr.is_telegram_number(fault["report_telegram"]) else None
    conn.execute(
        """
        INSERT INTO fault_progress (
            fault_id, repair_status, usability, watchkeeper_status,
            related_telegram, note, source_channel, source_proposal_id, recorded_by, recorded_at, account_username
        ) VALUES (?, ?, ?, ?, ?, ?, 'line', ?, ?, ?, ?)
        """,
        (
            fid, fault["repair_status"], fault["usability"], fault["watchkeeper_status"], report_tel,
            f"รวมจากรายการที่รอตรวจ: {merged.get('note') or merged.get('raw_text') or ''}".strip(), prop["id"], actor, ts, account_username,
        ),
    )
    for col in ("symptom", "cause"):
        if merged.get(col) not in (None, *_UNKNOWN_VALUES) and fault[col] in _UNKNOWN_VALUES:
            conn.execute(f"UPDATE fault SET {col} = ? WHERE id = ?", (merged[col], fid))
    old_day, new_day = parse_date_to_iso(fault["reported_at"]), parse_date_to_iso(rep_iso)
    guessed_day = fault["reported_at_from"] in ("report", "sent")
    if fills_tel:
        conn.execute("UPDATE fault SET report_telegram = ? WHERE id = ?", (fills_tel, fid))
    if new_day and (fills_tel and date_from == "telegram" or guessed_day and old_day and new_day < old_day):
        _move_reported_day(conn, fid, new_day, date_from)
    conn.execute(
        "UPDATE fault SET updated_by = ?, updated_at = ?, account_username = ?, auto_applied = 0 WHERE id = ?",
        (actor, ts, account_username, fid),
    )
    _apply_line_extras(conn, fid, merged)
    conn.execute("UPDATE proposal SET fault_id = ? WHERE id = ?", (fid, prop["id"]))
    _enqueue_fault_basket(
        conn, action="progress", fault_id=fid, khaeng=prop["khaeng_name"], gate_id=fault["gate_id"],
        source_line_message_id=prop["line_message_id"], source_proposal_id=prop["id"], created_at=ts,
        note_override=merged.get("note"), damage_raw=merged.get("damage"),
    )


def _apply_proposal_review(
    conn: sqlite3.Connection,
    proposal_id: int,
    *,
    action: str,
    actor: str,
    account_username: str | None,
    session_khaeng: str,
    review_note: str | None = None,
    edits: dict[str, Any] | None = None,
    choice: str = "",
    auto_apply: bool = False,
) -> dict[str, Any]:
    edits = dict(edits or {})
    ts = now_iso()
    prop = conn.execute("SELECT * FROM proposal WHERE id = ?", (proposal_id,)).fetchone()
    if not prop:
        raise _ApiError(HTTPStatus.NOT_FOUND, "ไม่พบข้อเสนอที่ระบุ")
    if prop["status"] != "pending":
        raise _ApiError(HTTPStatus.CONFLICT, f"ข้อเสนอนี้ถูกดำเนินการแล้ว ({prop['status']})")
    prop_khaeng = prop["khaeng_name"] or ""
    if not prop_khaeng or prop_khaeng != session_khaeng:
        raise _ApiError(HTTPStatus.FORBIDDEN, "ไม่มีสิทธิ์จัดการข้อเสนอของแขวงอื่น")

    if action == "dismiss":
        conn.execute(
            "UPDATE proposal SET status = 'dismissed', reviewed_by = ?, reviewed_at = ?, review_note = ?, account_username = ? WHERE id = ?",
            (actor, ts, review_note, account_username, proposal_id),
        )
        return dict(conn.execute("SELECT * FROM proposal WHERE id = ?", (proposal_id,)).fetchone())

    if prop["proposal_kind"] == "repair_item" and edits.get("item_no") == "fault":
        prop, edits = _repair_item_to_fault_close(conn, prop, edits, session_khaeng)
    payload = json.loads(prop["proposed_payload_json"])
    pkind = prop["proposal_kind"]
    msg_row = (
        conn.execute(
            "SELECT received_at, message_kind, raw_text FROM line_message WHERE id = ?",
            (prop["line_message_id"],),
        ).fetchone()
        if prop["line_message_id"]
        else None
    )
    img_row = (
        conn.execute(
            "SELECT id, report_date, khaeng_name FROM line_image WHERE id = ?",
            (prop["line_image_id"],),
        ).fetchone()
        if prop["line_image_id"]
        else None
    )
    img_photo_url = f"/api/line-images/{prop['line_image_id']}/file" if prop["line_image_id"] else None
    source_date = str(payload.get("source_date") or (msg_row["received_at"][:10] if msg_row else ts[:10]))
    source_label = payload.get("source_label") or prop["source_label"]
    raw_report_date = None
    if img_row and img_row["report_date"]:
        raw_report_date = img_row["report_date"]
    elif msg_row and msg_row["message_kind"] == "daily_report":
        raw_report_date = plr.read_report_date(msg_row["raw_text"], msg_row["received_at"]) or None
    sent_at = msg_row["received_at"] if msg_row else None
    # คนกดยืนยันเองแล้ว รายงานย้อนหลังที่วางเองจึงนับเป็นวันของรายงานได้ เหลือกันแค่วันที่ผิดหรือวันในอนาคต
    date_problem = _report_date_problem(raw_report_date, sent_at, plr.DAILY_MAX_AGE_DAYS)
    confirm_date = None if date_problem else (parse_date_to_iso(raw_report_date) or source_date)

    bad_dates = _unreadable_dates(pkind, {**payload, **edits})
    if bad_dates:
        raise _ApiError(
            HTTPStatus.BAD_REQUEST,
            f"{plr.unreadable_date_reason(*bad_dates.values())} เลือกวันที่ที่ถูกก่อนยืนยัน",
        )

    def _require_same_khaeng_gate(gid: int) -> sqlite3.Row:
        g_row = conn.execute("SELECT * FROM gate WHERE id = ?", (gid,)).fetchone()
        if not g_row:
            raise _ApiError(HTTPStatus.NOT_FOUND, "ไม่พบเครื่องกั้นที่ระบุ")
        if g_row["khaeng"] != session_khaeng:
            raise _ApiError(HTTPStatus.FORBIDDEN, "ไม่มีสิทธิ์จัดการเครื่องกั้นของแขวงอื่น")
        return g_row

    undo_snapshot: dict[str, Any] | None = None
    chosen_gate_id: int | None = None

    if pkind == "repair_item":
        matter = _edited_repair_matter(conn, payload, edits, session_khaeng, _require_same_khaeng_gate)
        _apply_repair_matter(
            conn, session_khaeng, matter, line_message_id=prop["line_message_id"], proposal_id=proposal_id
        )
        conn.execute("UPDATE proposal SET gate_id = ? WHERE id = ?", (matter.get("gate_id"), proposal_id))
    elif pkind == "registry_change":
        rkind = prop["registry_change_kind"]
        target_gate_id = edits.get("gate_id") or prop["gate_id"]
        if rkind == "status_change" and target_gate_id:
            chosen_gate_id = int(target_gate_id)
        if rkind == "reactivate_gate" and target_gate_id:
            g_row = _require_same_khaeng_gate(int(target_gate_id))
            new_status = str(edits.get("new_gate_status") or payload.get("new_gate_status") or "ปกติ").strip()
            if new_status not in ("ปกติ", "ไม่ได้ใช้งาน", "ไม่มีข้อมูล"):
                new_status = "ปกติ"
            qcode = payload.get("question_code")
            reason_txt = payload.get("reason") or review_note or "เปิดกลับเครื่องกั้นที่เคยระบุว่ายกเลิกแล้ว"
            if g_row["is_active"] == 0:
                _apply_gate_field_update(
                    conn, g_row, field_name="is_active", new_val=1, change_kind="reactivate_gate",
                    source_date=source_date, source_label=source_label, reason=reason_txt,
                    actor=actor, account_username=account_username, ts=ts,
                    proposal_id=proposal_id, line_message_id=prop["line_message_id"], question_code=qcode,
                )
            g_row2 = conn.execute("SELECT * FROM gate WHERE id = ?", (g_row["id"],)).fetchone()
            if g_row2["gate_status"] != new_status:
                _apply_gate_field_update(
                    conn, g_row2, field_name="gate_status", new_val=new_status, change_kind="reactivate_gate",
                    source_date=source_date, source_label=source_label, reason=reason_txt,
                    actor=actor, account_username=account_username, ts=ts,
                    proposal_id=proposal_id, line_message_id=prop["line_message_id"], question_code=qcode,
                )
        elif rkind == "status_change" and target_gate_id:
            g_row = _require_same_khaeng_gate(int(target_gate_id))
            if choice == "open_fault":
                if g_row["is_active"] == 0:
                    raise _ApiError(HTTPStatus.BAD_REQUEST, "เครื่องกั้นนี้มีสถานะ 'ยกเลิกแล้ว' แจ้งเหตุขัดข้องไม่ได้")
                existing = conn.execute("SELECT id FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (g_row["id"],)).fetchone()
                if existing:
                    raise _ApiError(HTTPStatus.CONFLICT, "เครื่องกั้นนี้มีเหตุขัดข้องเปิดค้างอยู่แล้ว")
                cur_f = conn.execute(
                    """
                    INSERT INTO fault (
                        gate_id, report_telegram, reported_at, symptom, cause,
                        usability, watchkeeper_status, repair_status, photo_path,
                        source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at, account_username,
                        reported_at_from
                    ) VALUES (?, ?, ?, ?, ?, 'ใช้ไม่ได้', 'ไม่ต้องจัด', 'รออะไหล่', ?, 'line', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        g_row["id"],
                        plr.telegram_or_none(edits.get("report_telegram")),
                        edits.get("reported_at") or source_date,
                        edits.get("symptom") or "อื่นๆ",
                        edits.get("cause") or "โจรกรรม/ทำลายทรัพย์สิน",
                        edits.get("photo_path") or img_photo_url,
                        proposal_id,
                        actor,
                        ts,
                        actor,
                        ts,
                        account_username,
                        _reported_at_from({"reported_at": source_date, "reported_at_from": "report"}, edits, plr.telegram_or_none(edits.get("report_telegram"))),
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO fault_progress (
                        fault_id, repair_status, usability, watchkeeper_status,
                        note, source_channel, source_proposal_id, recorded_by, recorded_at, account_username
                    ) VALUES (?, 'รออะไหล่', 'ใช้ไม่ได้', 'ไม่ต้องจัด', ?, 'line', ?, ?, ?, ?)
                    """,
                    (cur_f.lastrowid, review_note or "ส่งเรื่องจัดซื้อจัดจ้างทดแทน", proposal_id, actor, ts, account_username),
                )
                conn.execute("UPDATE gate SET gate_status = 'ชำรุด', updated_at = ? WHERE id = ?", (ts, g_row["id"]))
            else:
                new_val = edits.get("new_value") or payload.get("new_value") or "ไม่ได้ใช้งาน"
                _apply_gate_field_update(
                    conn, g_row, field_name="gate_status", new_val=new_val, change_kind="status_change",
                    source_date=source_date, source_label=source_label,
                    reason=payload.get("reason") or review_note,
                    actor=actor, account_username=account_username, ts=ts,
                    proposal_id=proposal_id, line_message_id=prop["line_message_id"],
                    question_code=payload.get("question_code"),
                )
        elif rkind in ("update_field", "retire_gate") and target_gate_id:
            g_row = _require_same_khaeng_gate(int(target_gate_id))
            field_name = edits.get("field") or payload.get("field") or ("is_active" if rkind == "retire_gate" else "note")
            if field_name not in ALLOWED_PROPOSAL_GATE_FIELDS:
                raise _ApiError(HTTPStatus.BAD_REQUEST, f"ไม่อนุญาตให้แก้ไขช่อง {field_name}")
            new_val = edits.get("new_value", payload.get("new_value", 0 if rkind == "retire_gate" else ""))
            _apply_gate_field_update(
                conn, g_row, field_name=field_name, new_val=new_val, change_kind=rkind,
                source_date=source_date, source_label=source_label,
                reason=payload.get("reason") or review_note,
                actor=actor, account_username=account_username, ts=ts,
                proposal_id=proposal_id, line_message_id=prop["line_message_id"],
                question_code=payload.get("question_code"),
            )

    merged = {**payload, **edits}
    joined_fault: sqlite3.Row | None = None
    if pkind == "open_fault":
        # เหตุอาจถูกเปิดหลังรายการนี้เข้าคิว: รวมเข้าเหตุนั้นแทนการเปิดซ้ำ
        gid = edits.get("gate_id") or prop["gate_id"]
        report_tel = plr.telegram_or_none(merged.get("report_telegram"))
        opened = conn.execute("SELECT * FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (gid,)).fetchone() if gid else None
        if opened and not auto_apply:
            both = report_tel and plr.is_telegram_number(opened["report_telegram"])
            if not both or plr.same_telegram(report_tel, opened["report_telegram"]):
                joined_fault = opened
        if joined_fault is not None and merged.get("is_closed_today"):
            ended = parse_date_to_iso(merged.get("cancelled_at") or merged.get("close_date") or merged.get("reported_at") or source_date)
            began = parse_date_to_iso(joined_fault["reported_at"])
            if ended and began and ended >= began:
                _require_same_khaeng_gate(int(gid))
                chosen_gate_id = int(gid)
                pkind = "fault_progress"
                conn.execute("UPDATE proposal SET fault_id = ? WHERE id = ?", (joined_fault["id"], proposal_id))
            else:
                joined_fault = None

    if pkind == "open_fault":
        target_gate_id = edits.get("gate_id") or prop["gate_id"]
        if not target_gate_id:
            raise _ApiError(HTTPStatus.BAD_REQUEST, "ต้องระบุ gate_id ที่คนแขวงเลือกก่อนยืนยัน")
        chosen_gate_id = int(target_gate_id)
        g_row = _require_same_khaeng_gate(int(target_gate_id))
        if g_row["is_active"] == 0:
            raise _ApiError(HTTPStatus.BAD_REQUEST, "เครื่องกั้นนี้มีสถานะ 'ยกเลิกแล้ว' แจ้งเหตุขัดข้องไม่ได้")
        is_closed_today = bool(merged.get("is_closed_today"))
        rep_iso = parse_date_to_iso(merged.get("reported_at")) or merged.get("reported_at") or source_date
        date_from = _reported_at_from(payload, edits, report_tel)
        if opened and joined_fault is None and not is_closed_today:
            raise _ApiError(
                HTTPStatus.CONFLICT,
                f"เครื่องกั้นนี้มีเหตุขัดข้องเปิดค้างอยู่แล้ว (โทรเลข {plr.telegram_or_none(opened['report_telegram']) or 'ยังไม่มีเลข'})",
            )
        if not opened and not is_closed_today and not report_tel and not auto_apply:
            _refuse_if_already_ended(conn, prop, g_row["id"], rep_iso, sent_at)
        dates_known = date_from == "web" or not (payload.get("history_only") or payload.get("open_date_missing"))
        cancel_known = plr.is_telegram_number(merged.get("cancel_telegram") or merged.get("close_telegram"))
        history_only = is_closed_today and not report_tel and not (date_from == "web" or dates_known and cancel_known)
        source_ch = "web" if prop["source_kind"] == "report_151" else "line"
        prev_gate_status = g_row["gate_status"]
        if joined_fault is not None:
            _join_open_fault(
                conn, prop, joined_fault, merged, report_tel=report_tel, rep_iso=rep_iso, date_from=date_from,
                actor=actor, account_username=account_username, ts=ts,
            )
        elif history_only:
            event_date = parse_date_to_iso(merged.get("cancelled_at") or merged.get("close_date")) or parse_date_to_iso(rep_iso) or source_date
            event_id = _record_gate_event(
                conn, prop, g_row["id"], merged, event_date=event_date, date_from=payload.get("cancelled_at_from"),
                actor=actor, account_username=account_username, ts=ts,
            )
            undo_snapshot = {"action": "gate_event", "created_event_id": event_id, "gate_id": g_row["id"], "applied_at": ts}
        elif is_closed_today:
            cancel_tel = plr.telegram_or_none(merged.get("cancel_telegram") or merged.get("close_telegram")) or "ไม่มีข้อมูล"
            cancel_iso = (
                parse_date_to_iso(merged.get("cancelled_at") or merged.get("close_date"))
                or merged.get("cancelled_at")
                or merged.get("close_date")
                or rep_iso
            )
            cur_f = conn.execute(
                """
                INSERT INTO fault (
                    gate_id, report_telegram, reported_at, symptom, cause,
                    usability, watchkeeper_status, repair_status, photo_path,
                    cancel_telegram, cancelled_at, repair_detail, spare_parts,
                    source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at, account_username, auto_applied,
                    reported_at_from
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'แก้ไขแล้ว', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    g_row["id"],
                    report_tel,
                    rep_iso,
                    merged.get("symptom") or "ยังไม่ระบุ",
                    merged.get("cause") or "ไม่ทราบสาเหตุ",
                    merged.get("usability") or "ใช้งานได้ปกติ",
                    merged.get("watchkeeper_status") or "ไม่ต้องจัด",
                    merged.get("photo_path") or img_photo_url,
                    cancel_tel,
                    cancel_iso,
                    merged.get("repair_detail") or merged.get("note") or "แก้ไขแล้วภายในวัน",
                    merged.get("spare_parts") or "ไม่มีข้อมูล",
                    source_ch,
                    proposal_id,
                    actor,
                    ts,
                    actor,
                    ts,
                    account_username,
                    1 if auto_apply else 0,
                    date_from,
                ),
            )
            _apply_line_extras(conn, int(cur_f.lastrowid), merged)
            notified_ts = (msg_row["received_at"] if msg_row else None) or ts
            conn.execute("UPDATE fault SET notified_at = COALESCE(notified_at, ?) WHERE id = ?", (notified_ts, cur_f.lastrowid))
            _enqueue_fault_basket(
                conn,
                action="open",
                fault_id=int(cur_f.lastrowid),
                khaeng=prop_khaeng,
                gate_id=g_row["id"],
                source_line_message_id=prop["line_message_id"],
                source_proposal_id=proposal_id,
                created_at=ts,
                note_override=merged.get("note"),
                damage_raw=merged.get("damage"),
            )
            _enqueue_fault_basket(
                conn,
                action="close",
                fault_id=int(cur_f.lastrowid),
                khaeng=prop_khaeng,
                gate_id=g_row["id"],
                source_line_message_id=prop["line_message_id"],
                source_proposal_id=proposal_id,
                created_at=ts,
                note_override=merged.get("note"),
                damage_raw=merged.get("damage"),
            )
            undo_snapshot = {
                "action": "open_fault",
                "created_fault_id": cur_f.lastrowid,
                "gate_id": g_row["id"],
                "prev_gate_status": prev_gate_status,
                "is_closed_today": True,
                "applied_at": ts,
            }
        else:
            cur_f = conn.execute(
                """
                INSERT INTO fault (
                    gate_id, report_telegram, reported_at, symptom, cause,
                    usability, watchkeeper_status, repair_status, photo_path,
                    notified_at, source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at, account_username, auto_applied,
                    reported_at_from
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    g_row["id"],
                    report_tel,
                    rep_iso,
                    merged.get("symptom") or "ยังไม่ระบุ",
                    merged.get("cause") or "ไม่ทราบสาเหตุ",
                    merged.get("usability") or "ใช้ไม่ได้",
                    merged.get("watchkeeper_status") or "ยังไม่ระบุ",
                    merged.get("repair_status") or "รอดำเนินการ",
                    merged.get("photo_path") or img_photo_url,
                    (msg_row["received_at"] if msg_row else None) or ts,
                    source_ch,
                    proposal_id,
                    actor,
                    ts,
                    actor,
                    ts,
                    account_username,
                    1 if auto_apply else 0,
                    date_from,
                ),
            )
            _apply_line_extras(conn, int(cur_f.lastrowid), merged)
            conn.execute(
                """
                INSERT INTO fault_progress (
                    fault_id, repair_status, usability, watchkeeper_status,
                    related_telegram, note, source_channel, source_proposal_id, recorded_by, recorded_at, account_username
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cur_f.lastrowid,
                    merged.get("repair_status") or "รอดำเนินการ",
                    merged.get("usability") or "ใช้ไม่ได้",
                    merged.get("watchkeeper_status") or "ยังไม่ระบุ",
                    report_tel,
                    merged.get("note") or "ยืนยันจากข้อเสนอ",
                    source_ch,
                    proposal_id,
                    actor,
                    ts,
                    account_username,
                ),
            )
            conn.execute("UPDATE gate SET gate_status = 'ชำรุด', updated_at = ? WHERE id = ?", (ts, g_row["id"]))
            _enqueue_fault_basket(
                conn,
                action="open",
                fault_id=int(cur_f.lastrowid),
                khaeng=prop_khaeng,
                gate_id=g_row["id"],
                source_line_message_id=prop["line_message_id"],
                source_proposal_id=proposal_id,
                created_at=ts,
                note_override=merged.get("note"),
                damage_raw=merged.get("damage"),
            )
            undo_snapshot = {
                "action": "open_fault",
                "created_fault_id": cur_f.lastrowid,
                "gate_id": g_row["id"],
                "prev_gate_status": prev_gate_status,
                "is_closed_today": False,
                "applied_at": ts,
            }

    elif pkind == "fault_progress":
        fid = joined_fault["id"] if joined_fault is not None else edits.get("fault_id") or prop["fault_id"]
        if not fid:
            raise _ApiError(HTTPStatus.BAD_REQUEST, "ไม่พบ fault_id ของความคืบหน้า")
        f_row = conn.execute(
            "SELECT f.*, g.khaeng AS gate_khaeng, g.gate_status AS gate_status FROM fault f JOIN gate g ON g.id = f.gate_id WHERE f.id = ?",
            (fid,),
        ).fetchone()
        if not f_row:
            raise _ApiError(HTTPStatus.NOT_FOUND, "ไม่พบเหตุขัดข้องเดิม")
        if f_row["gate_khaeng"] != session_khaeng:
            raise _ApiError(HTTPStatus.FORBIDDEN, "ไม่มีสิทธิ์อัปเดตเหตุขัดข้องของแขวงอื่น")
        if f_row["cancel_telegram"] is not None:
            raise _ApiError(HTTPStatus.CONFLICT, "เหตุขัดข้องนี้ปิดงานไปแล้ว")
        prev_fault = {
            "report_telegram": f_row["report_telegram"],
            "reported_at": f_row["reported_at"],
            "reported_time": f_row["reported_time"],
            "reported_at_from": f_row["reported_at_from"],
            "symptom": f_row["symptom"],
            "repair_status": f_row["repair_status"],
            "cause": f_row["cause"],
            "usability": f_row["usability"],
            "watchkeeper_status": f_row["watchkeeper_status"],
            "cancel_telegram": f_row["cancel_telegram"],
            "cancelled_at": f_row["cancelled_at"],
            "repair_detail": f_row["repair_detail"],
            "spare_parts": f_row["spare_parts"],
            "police_report_no": f_row["police_report_no"],
            "damage_party": f_row["damage_party"],
            "fixed_by": f_row["fixed_by"],
            "has_damage": f_row["has_damage"],
            "damage_amount": f_row["damage_amount"],
            "updated_by": f_row["updated_by"],
            "updated_at": f_row["updated_at"],
            "account_username": f_row["account_username"],
            "auto_applied": f_row["auto_applied"],
        }
        prev_gate_status = f_row["gate_status"]
        if bool(merged.get("is_closed_today")):
            # ช่องโทรเลขที่คนแก้ตอนยืนยันมาก่อนเลขที่ระบบอ่าน ไม่มีเลขก็บอกว่าไม่มี ไม่ยืมโทรเลขแจ้งมาปิดเหตุ
            cancel_tel = next(filter(None, map(plr.telegram_or_none, (
                edits.get("cancel_telegram"), edits.get("related_telegram"), merged.get("cancel_telegram"), merged.get("close_telegram"),
            ))), "ไม่มีข้อมูล")
            cancel_iso = (
                parse_date_to_iso(merged.get("cancelled_at") or merged.get("close_date"))
                or merged.get("cancelled_at")
                or merged.get("close_date")
                or source_date
            )
            rep_chk = parse_date_to_iso(f_row["reported_at"])
            can_chk = parse_date_to_iso(cancel_iso)
            if rep_chk and can_chk and can_chk < rep_chk:
                raise _ApiError(HTTPStatus.BAD_REQUEST, "วันที่ยกเลิกขัดข้องต้องไม่ก่อนวันที่แจ้งขัดข้อง")
            repair_detail = merged.get("repair_detail") or merged.get("note") or "แก้ไขแล้วตามรายงาน LINE"
            spare_parts = merged.get("spare_parts") or f_row["spare_parts"] or "ไม่มีข้อมูล"
            cur_p = conn.execute(
                """
                INSERT INTO fault_progress (
                    fault_id, repair_status, usability, watchkeeper_status,
                    related_telegram, note, source_channel, source_proposal_id, recorded_by, recorded_at, account_username
                ) VALUES (?, 'แก้ไขแล้ว', 'ใช้งานได้ปกติ', 'ไม่ต้องจัด', ?, ?, 'line', ?, ?, ?, ?)
                """,
                (fid, plr.telegram_or_none(cancel_tel), repair_detail, proposal_id, actor, ts, account_username),
            )
            conn.execute(
                """
                UPDATE fault
                SET cancel_telegram = ?, cancelled_at = ?, repair_detail = ?, spare_parts = ?,
                    repair_status = 'แก้ไขแล้ว', usability = 'ใช้งานได้ปกติ', watchkeeper_status = 'ไม่ต้องจัด',
                    updated_by = ?, updated_at = ?, account_username = ?, auto_applied = ?
                WHERE id = ?
                """,
                (cancel_tel, cancel_iso, repair_detail, spare_parts, actor, ts, account_username, 1 if auto_apply else 0, fid),
            )
            conn.execute("UPDATE gate SET gate_status = 'ปกติ', updated_at = ? WHERE id = ?", (ts, f_row["gate_id"]))
            _apply_line_extras(conn, fid, merged)
            _enqueue_fault_basket(
                conn,
                action="close",
                fault_id=fid,
                khaeng=prop_khaeng,
                gate_id=f_row["gate_id"],
                source_line_message_id=prop["line_message_id"],
                source_proposal_id=proposal_id,
                created_at=ts,
                note_override=merged.get("note"),
                damage_raw=merged.get("damage"),
            )
            undo_snapshot = {
                "action": "fault_progress_close",
                "fault_id": fid,
                "created_progress_id": cur_p.lastrowid,
                "gate_id": f_row["gate_id"],
                "prev_gate_status": prev_gate_status,
                "prev_fault": prev_fault,
                "applied_at": ts,
            }
        else:
            r_stat = merged.get("repair_status") or f_row["repair_status"]
            u_stat = merged.get("usability") or f_row["usability"]
            w_stat = merged.get("watchkeeper_status") or f_row["watchkeeper_status"]
            rel_tg = plr.telegram_or_none(merged.get("related_telegram"))
            cur_p = conn.execute(
                """
                INSERT INTO fault_progress (
                    fault_id, repair_status, usability, watchkeeper_status,
                    related_telegram, note, source_channel, source_proposal_id, recorded_by, recorded_at, account_username
                ) VALUES (?, ?, ?, ?, ?, ?, 'line', ?, ?, ?, ?)
                """,
                (fid, r_stat, u_stat, w_stat, rel_tg, merged.get("note"), proposal_id, actor, ts, account_username),
            )
            if merged.get("cause"):
                conn.execute(
                    "UPDATE fault SET cause = ? WHERE id = ? AND cause IN ('', '—', 'ยังไม่ระบุ', 'ไม่มีข้อมูล', 'ไม่ทราบสาเหตุ')",
                    (merged["cause"], fid),
                )
            if merged.get("symptom") not in (None, *_UNKNOWN_VALUES) and f_row["symptom"] in _UNKNOWN_VALUES:
                conn.execute("UPDATE fault SET symptom = ? WHERE id = ?", (merged["symptom"], fid))
            # วันแจ้งเปลี่ยนตามโทรเลขเฉพาะเมื่อโทรเลขลงวันที่ไว้จริง ไม่ใช่วันของรายงาน (ข้อเสนอก่อน #61 ไม่ได้บอกที่มา ใช้แบบเดิม)
            tg_line_date = None
            if rel_tg and (payload.get("reported_at_from") or "telegram") == "telegram" or edits.get("reported_at"):
                tg_line_date = parse_date_to_iso(merged.get("reported_at") or merged.get("reported_at_line"))
            if rel_tg and not plr.is_telegram_number(f_row["report_telegram"]):
                conn.execute("UPDATE fault SET report_telegram = ? WHERE id = ?", (rel_tg, fid))
                if tg_line_date:
                    _move_reported_day(conn, fid, tg_line_date, "telegram")
            conn.execute(
                "UPDATE fault SET repair_status = ?, usability = ?, watchkeeper_status = ?, updated_by = ?, updated_at = ?, account_username = ?, auto_applied = ? WHERE id = ?",
                (r_stat, u_stat, w_stat, actor, ts, account_username, 1 if auto_apply else 0, fid),
            )
            _apply_line_extras(conn, fid, merged)
            _enqueue_fault_basket(
                conn,
                action="progress",
                fault_id=fid,
                khaeng=prop_khaeng,
                gate_id=f_row["gate_id"],
                source_line_message_id=prop["line_message_id"],
                source_proposal_id=proposal_id,
                created_at=ts,
                note_override=merged.get("note"),
                tg_override=rel_tg,
                tg_date_override=tg_line_date,
                damage_raw=merged.get("damage"),
            )
            undo_snapshot = {
                "action": "fault_progress",
                "fault_id": fid,
                "created_progress_id": cur_p.lastrowid,
                "gate_id": f_row["gate_id"],
                "prev_gate_status": prev_gate_status,
                "prev_fault": prev_fault,
                "applied_at": ts,
            }

    if chosen_gate_id is not None and not auto_apply:
        _remember_reviewed_choice(
            conn, prop, payload, edits, chosen_gate_id, actor=actor, account_username=account_username
        )

    target_status = "auto_applied" if auto_apply else "confirmed"
    snap_json = json.dumps(undo_snapshot, ensure_ascii=False) if (auto_apply and undo_snapshot) else None
    conn.execute(
        """
        UPDATE proposal
        SET status = ?, auto_applied = ?, undo_snapshot_json = ?,
            reviewed_by = ?, reviewed_at = ?, review_note = ?, account_username = ?
        WHERE id = ?
        """,
        (target_status, 1 if auto_apply else 0, snap_json, actor, ts, review_note, account_username, proposal_id),
    )
    if not auto_apply and confirm_date and msg_row and msg_row["message_kind"] == "daily_report":
        confirm_khaeng = prop_khaeng
        ks_row = conn.execute("SELECT initial_confirmed_at FROM khaeng_setting WHERE khaeng = ?", (confirm_khaeng,)).fetchone()
        if not ks_row or ks_row["initial_confirmed_at"] is not None:
            conn.execute(
                """
                INSERT INTO daily_confirmation (khaeng, confirm_date, method, line_message_id, confirmed_by, confirmed_at, account_username)
                VALUES (?, ?, 'line_import', ?, ?, ?, ?)
                ON CONFLICT(khaeng, confirm_date) DO UPDATE SET
                    method = excluded.method,
                    line_message_id = excluded.line_message_id,
                    confirmed_by = excluded.confirmed_by,
                    confirmed_at = excluded.confirmed_at,
                    account_username = excluded.account_username
                """,
                (confirm_khaeng, confirm_date, prop["line_message_id"], actor, ts, account_username),
            )
    return dict(conn.execute("SELECT * FROM proposal WHERE id = ?", (proposal_id,)).fetchone())


def _parse_seq_ranges(spec: str) -> list[int]:
    out: list[int] = []
    for part in str(spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d{1,4})(?:-(\d{1,4}))?", part)
        if not m:
            raise ValueError(f"ช่วงลำดับเครื่องไม่ถูกต้อง: {spec}")
        a = int(m.group(1))
        b = int(m.group(2) or a)
        if b < a:
            raise ValueError(f"ช่วงลำดับเครื่องไม่ถูกต้อง: {spec}")
        out.extend(range(a, b + 1))
    return out


def _map_answer_status_value(raw_val: str) -> tuple[str, str]:
    """แปลงคำตอบจากแบบตอบคำถามเป็น (registry_change_kind, ค่าปลายทาง)"""
    v = raw_val.strip()
    if v in ("ใช้งานแล้ว", "นับ", "นับแล้ว", "ใช้งานได้"):
        return "status_change", "ปกติ"
    if v in ("ยังไม่ใช้งาน", "ไม่นับ", "ยังไม่นับ", "ใช้งานไม่ได้"):
        return "status_change", "ไม่ได้ใช้งาน"
    if v == "เครื่องนี้ยกเลิกแล้ว":
        return "retire_gate", "0"
    return "status_change", v


def _build_answer_proposals(
    conn: sqlite3.Connection,
    *,
    khaeng: str,
    answer_text: str | None,
    items: list[dict[str, Any]] | None,
    source_label: str,
    source_date: str,
) -> tuple[list[dict[str, Any]], int]:
    """แปลงข้อความคำตอบหรือรายการ items เป็นข้อเสนอปรับทะเบียน (ยังไม่แก้ gate)"""
    proposals: list[dict[str, Any]] = []
    skipped_general = 0
    gates_by_id = {
        r["id"]: r
        for r in conn.execute("SELECT * FROM gate WHERE khaeng = ?", (khaeng,)).fetchall()
    }
    gates_by_km = {r["km"]: r for r in gates_by_id.values()}
    gates_by_seq = {r["seq"]: r for r in gates_by_id.values() if r["seq"] is not None}

    if answer_text and answer_text.strip():
        cur_code: str | None = None
        for raw_ln in answer_text.splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            if ln.startswith("แบบตอบทะเบียนเครื่องกั้น"):
                toks = ln[len("แบบตอบทะเบียนเครื่องกั้น"):].strip().split()
                if toks:
                    cur_code = toks[0]
                    mapped_k = CODE_TO_KHAENG.get(cur_code)
                    if mapped_k and mapped_k != khaeng:
                        raise ValueError(f"คำตอบนี้เป็นของแขวง{mapped_k} ไม่ตรงกับบัญชีแขวง{khaeng}")
                continue
            if not ln.startswith("["):
                continue
            try:
                arr = json.loads(ln)
            except json.JSONDecodeError as exc:
                raise ValueError(f"บรรทัดคำตอบอ่านไม่ได้: {ln[:60]}") from exc
            if not isinstance(arr, list) or len(arr) < 2:
                continue
            head = str(arr[0] or "").strip()
            val = str(arr[1] or "").strip()
            extra = str(arr[2] or "").strip() if len(arr) > 2 else ""

            if head == "ผู้ตอบ":
                continue
            if not val or val == "ไม่ทราบ":
                continue

            m_qc = re.fullmatch(r"(ลช|นว|ลป|กค)-\d{2}", head)
            if m_qc:
                mapped_k = CODE_TO_KHAENG.get(m_qc.group(1))
                if mapped_k != khaeng:
                    raise ValueError(f"ข้อ {head} เป็นของแขวง{mapped_k} ไม่ตรงกับบัญชีแขวง{khaeng}")
                flag = conn.execute(
                    """
                    SELECT f.*, g.km AS gate_km, g.gate_type AS gate_type_cur, g.is_active AS gate_is_active
                    FROM gate_pending_flag f
                    JOIN gate g ON g.id = f.gate_id
                    WHERE g.khaeng = ? AND f.question_code = ?
                    """,
                    (khaeng, head),
                ).fetchone()
                if not flag:
                    skipped_general += 1
                    continue
                g_row = gates_by_id[flag["gate_id"]]
                field_name = flag["field_name"]
                if field_name not in ALLOWED_PROPOSAL_GATE_FIELDS:
                    continue
                rkind = "update_field"
                new_val: Any = val
                extra_payload: dict[str, Any] = {}
                if field_name == "is_active":
                    if val == "ใช่":
                        rkind, new_val = "update_field", 0
                    elif val == "ไม่ใช่":
                        rkind, new_val = "reactivate_gate", 1
                        extra_payload["new_gate_status"] = "ปกติ"
                elif field_name == "gate_status":
                    rkind, mapped_val = _map_answer_status_value(val)
                    if rkind == "retire_gate":
                        field_name = "is_active"
                        new_val = 0
                    else:
                        new_val = mapped_val
                elif field_name == "gate_type" and val in ("ใช่", "ไม่ใช่"):
                    if val == "ใช่":
                        new_val = g_row["gate_type"]
                old_val = g_row[field_name]
                reason_txt = f"จากคำตอบ {head}" + (f" ({extra})" if extra else "")
                proposals.append({
                    "proposal_kind": "registry_change",
                    "registry_change_kind": rkind,
                    "gate_id": g_row["id"],
                    "fault_id": None,
                    "raw_km": g_row["km"],
                    "km_match_status": "จับคู่ได้",
                    "km_diff_meters": 0.0,
                    "proposed_payload": {
                        "field": field_name,
                        "old_value": "" if old_val is None else str(old_val),
                        "new_value": new_val,
                        "km": g_row["km"],
                        "question_code": head,
                        "source_label": source_label,
                        "source_date": source_date,
                        "reason": reason_txt,
                        **extra_payload,
                    },
                })
                continue

            if head in ANSWER_FIELD_MAP and extra:
                field_name = ANSWER_FIELD_MAP[head]
                if field_name not in ALLOWED_PROPOSAL_GATE_FIELDS:
                    continue
                for seq_num in _parse_seq_ranges(extra):
                    g_row = gates_by_seq.get(seq_num)
                    if not g_row:
                        continue
                    old_val = g_row[field_name]
                    proposals.append({
                        "proposal_kind": "registry_change",
                        "registry_change_kind": "update_field",
                        "gate_id": g_row["id"],
                        "fault_id": None,
                        "raw_km": g_row["km"],
                        "km_match_status": "จับคู่ได้",
                        "km_diff_meters": 0.0,
                        "proposed_payload": {
                            "field": field_name,
                            "old_value": "" if old_val is None else str(old_val),
                            "new_value": val,
                            "km": g_row["km"],
                            "source_label": source_label,
                            "source_date": source_date,
                            "reason": f"เติมข้อมูลจาก {source_label}",
                        },
                    })

    for it in (items or []):
        if not isinstance(it, dict):
            continue
        raw_field = str(it.get("field") or it.get("field_name") or "").strip()
        if not raw_field and it.get("gate_id") is None and not it.get("km"):
            skipped_general += 1
            continue
        field_name = ANSWER_FIELD_MAP.get(raw_field, raw_field)
        if field_name not in ALLOWED_PROPOSAL_GATE_FIELDS:
            raise ValueError(f"ไม่อนุญาตให้ปรับช่อง {raw_field} ผ่านคำตอบของแขวง")
        g_row = None
        if it.get("gate_id") is not None:
            g_row = gates_by_id.get(int(it["gate_id"]))
        elif it.get("km"):
            g_row = gates_by_km.get(str(it["km"]).strip())
        if not g_row:
            raise ValueError(f"ไม่พบเครื่องกั้นของแขวง{khaeng} สำหรับรายการ {it.get('km') or it.get('gate_id')}")
        new_val = it.get("new_value")
        if new_val is None or str(new_val).strip() == "":
            continue
        qcode = str(it.get("question_code") or "").strip() or None
        rkind = "status_change" if field_name == "gate_status" else ("reactivate_gate" if (field_name == "is_active" and str(new_val) == "1") else "update_field")
        old_val = g_row[field_name]
        proposals.append({
            "proposal_kind": "registry_change",
            "registry_change_kind": rkind,
            "gate_id": g_row["id"],
            "fault_id": None,
            "raw_km": g_row["km"],
            "km_match_status": "จับคู่ได้",
            "km_diff_meters": 0.0,
            "proposed_payload": {
                "field": field_name,
                "old_value": "" if old_val is None else str(old_val),
                "new_value": new_val,
                "km": g_row["km"],
                "question_code": qcode,
                "source_label": source_label,
                "source_date": source_date,
                "reason": str(it.get("reason") or f"จาก{source_label}").strip(),
            },
        })

    return proposals, skipped_general


ASK_TTL_MINUTES = 15


def _ask_now(received_at: str | None) -> dt.datetime:
    return parse_iso_datetime(received_at) or dt.datetime.now(TZ_BKK)


def _station_key(text: str | None) -> str:
    """ชื่อสถานีหรือตอนสำหรับเทียบ: ตัดคำนำหน้า (สถานี ชท. ป้ายหยุด) ช่องว่าง และจุดท้าย"""
    t = re.sub(r"\s+", "", str(text or ""))
    for head in ("สถานี", "ชท.", "ชุมทาง", "ป้ายหยุดรถ", "ป้ายหยุด"):
        if t.startswith(head):
            t = t[len(head):]
    return t.rstrip(".")


def _station_km_order(row: Any) -> float:
    m = re.match(r"\s*(\d+)\s*\+\s*(\d+(?:\.\d+)?)", str(row["km"] or ""))
    return int(m.group(1)) * 1000 + float(m.group(2)) if m else float("inf")


def _match_stations(rows: list[Any], asset: dict[str, Any]) -> tuple[list[Any], list[Any], list[Any]]:
    """คืน (สถานีที่ชื่อหรือตัวย่อตรงทั้งคำ, สถานีที่ชื่อมีคำที่พิมพ์อยู่, สถานีในตอนที่พิมพ์) จากทะเบียนสถานี

    ชื่อที่ตรงแค่บางส่วนใช้เป็นตัวเลือกให้คนกดเท่านั้น ระบบไม่เลือกเอง
    """
    raw = re.sub(r"\s+", "", str(asset.get("station_text") or ""))
    st = _station_key(raw)
    hits: list[Any] = []
    near: list[Any] = []
    if st:
        hits = [r for r in rows if _station_key(r["name"]) == st or (r["abbr"] and _station_key(r["abbr"]) == st)]
        # ตัวย่อ (ลงท้ายด้วยจุด เช่น บพ.) ต้องตรงช่อง abbr เท่านั้น ห้ามเดาจากส่วนหนึ่งของชื่อ
        if not hits and not raw.endswith("."):
            near = [r for r in rows if st in _station_key(r["name"])]
    ton = _station_key(asset.get("ton_text"))
    in_ton = [r for r in rows if ton and _station_key(r["ton"]) == ton] if ton else []
    if in_ton:
        hits = [r for r in hits if r in in_ton] or hits
        near = [r for r in near if r in in_ton] or near
    return hits, near, in_ton


def _station_ask_context(conn: sqlite3.Connection, report: dict[str, Any], out: dict[str, Any]) -> dict[str, Any]:
    """เติมบริบทสถานีของอุปกรณ์อื่น: แขวง (เดาจากสถานี/ตอนถ้ายังไม่รู้) สถานี ตัวเลือก และข้อที่ค้าง"""
    asset = report.get("asset") or {}
    out.update({"station": None, "station_candidates": [], "station_near": [], "ton_candidates": [], "open_station_items": []})
    all_rows = conn.execute("SELECT * FROM station").fetchall()
    khaeng = out.get("khaeng")
    if not khaeng:
        hits, _near, in_ton = _match_stations(all_rows, asset)
        found = {r["khaeng"] for r in (hits or in_ton)}
        if len(found) == 1:
            khaeng = out["khaeng"] = found.pop()
            out["khaeng_conflict"] = None
        else:
            return out
    rows = [r for r in all_rows if r["khaeng"] == khaeng]
    out["has_stations"] = bool(rows)
    station = None
    if report.get("station_ref"):
        station = next((r for r in rows if r["id"] == int(report["station_ref"])), None)
    hits, near, in_ton = _match_stations(rows, asset)
    if station is None and len(hits) == 1:
        station = hits[0]
    likely = hits if len(hits) > 1 else near
    pool = likely or in_ton or rows
    out["station_near"] = [{"id": r["id"], "name": r["name"]} for r in likely]
    out["station_candidates"] = [{"id": r["id"], "name": r["name"]} for r in sorted(pool, key=_station_km_order)]
    out["ton_candidates"] = sorted({r["ton"] for r in rows if r["ton"]})
    if station is None:
        return out
    out["station"] = {"id": station["id"], "station_id": station["station_id"], "name": station["name"]}
    out["open_station_items"] = [
        {"ref": r["item_no"], "equipment": r["equipment"], "text": r["item_text"]}
        for r in conn.execute(
            "SELECT item_no, equipment, item_text FROM station_item WHERE station_ref = ? AND status = 'open' ORDER BY item_no",
            (station["id"],),
        ).fetchall()
    ]
    return out


def _ask_context(
    conn: sqlite3.Connection,
    report: dict[str, Any],
    sender_user_id: str | None,
) -> dict[str, Any]:
    """บริบทที่ line_pattern ใช้ตัดสินคำถามถัดไป: แขวง เครื่องกั้น เหตุที่เปิดอยู่"""
    out: dict[str, Any] = {"khaeng": None, "khaeng_candidates": [], "khaeng_conflict": None,
                           "gate_id": None, "gate_label": None, "gate_candidates": [],
                           "has_open_fault": False, "open_fault": None, "open_repair_items": []}
    khaeng = report.get("khaeng_answer")
    if not khaeng:
        khaeng, k_status, _note = resolve_khaeng_for_incoming(conn, report.get("khaeng_text"), sender_user_id)
        if k_status == "conflict":
            bound = conn.execute(
                "SELECT khaeng FROM line_sender_binding WHERE sender_user_id = ?", ((sender_user_id or "").strip(),)
            ).fetchone()
            out["khaeng_conflict"] = [k for k in (report.get("khaeng_text"), bound["khaeng"] if bound else None) if k]
    if report.get("asset"):
        out["khaeng"] = khaeng
        return _station_ask_context(conn, report, out)
    raw_km = report.get("raw_km")
    if not khaeng:
        if raw_km and not out["khaeng_conflict"]:
            # เสนอเฉพาะแขวงที่มีเครื่องกั้นอยู่ใกล้ กม. นี้ ไม่ต้องให้คนเลื่อนหาจากทุกแขวง
            all_gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 1").fetchall())
            seen: list[str] = []
            for g in gm.gates_near(raw_km, all_gates):
                if g["khaeng"] not in seen:
                    seen.append(g["khaeng"])
            out["khaeng_candidates"] = seen
        return out
    out["khaeng"] = khaeng

    gates, retired_gates, _ = _load_khaeng_scope_data(conn, khaeng)
    match = gm.match_gate(
        raw_km or "", gates, retired_gates=retired_gates,
        aliases=active_gate_aliases(conn, khaeng), text=report.get("gate_text") or "",
    )
    gate_row = None
    if report.get("gate_id"):
        gate_row = conn.execute("SELECT * FROM gate WHERE id = ? AND khaeng = ?", (report["gate_id"], khaeng)).fetchone()
        if gate_row and (match["matched_gate"] or {}).get("id") != gate_row["id"]:
            at = gm.km_to_meters(raw_km)
            match = {
                **match, "status": gm.MATCHED, "matched": True, "method": gm.SENDER_CHOICE, "retired_gate": None,
                "matched_gate": gm.gate_info(dict(gate_row)), "candidates": [],
                "diff_m": None if at is None else round(abs(gate_row["km_meters"] - at), 2),
                "reason": f"คนส่งเลือกเครื่องเอง ({match['reason']})",
            }
    elif match["matched"]:
        gate_row = conn.execute("SELECT * FROM gate WHERE id = ?", (match["matched_gate"]["id"],)).fetchone()
    elif match["reason_code"] == gm.MULTIPLE:
        out["gate_candidates"] = [
            {"gate_id": c["gate_id"], "km": c["km"], "type": c.get("type", "")}
            for c in match["candidates"] if not c.get("retired") and (c.get("diff_m") or 0) <= gm.MAX_NEAR_M
        ]
    elif match["reason_code"] in (gm.CONFLICT, gm.RETIRED_GATE):
        # ถามคนส่งซ้ำไม่ช่วย ให้คนแขวงตรวจ
        out["gate_needs_review"] = True
    if match["reason_code"] in (gm.BAD_FORMAT, gm.POST_NOT_FOUND, gm.CONFLICT, gm.RETIRED_GATE):
        out["gate_reason"] = match["reason"]
    out["match"] = match
    if gate_row is None:
        return out
    out["gate_id"] = gate_row["id"]
    out["gate_label"] = f"{gate_row['gate_type']} กม.{gate_row['km']} {gate_row['between_stations']}".strip()
    f_row = conn.execute(
        "SELECT * FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (gate_row["id"],)
    ).fetchone()
    if f_row:
        out["has_open_fault"] = True
        out["open_fault"] = dict(f_row)
    out["open_repair_items"] = [
        {"ref": r["item_no"], "text": r["item_text"]}
        for r in conn.execute(
            "SELECT item_no, item_text FROM repair_item WHERE gate_id = ? AND status = 'open' ORDER BY item_no",
            (gate_row["id"],),
        ).fetchall()
    ]
    return out


def _not_really_fixed(report: dict[str, Any]) -> list[str]:
    """เหตุผลที่ยังปิดเรื่องไม่ได้ เพราะเนื้อความของข้อความแจ้งใช้ได้ขัดกับหัวข้อความ"""
    body = "\n".join(str(report.get("raw_text") or "").splitlines()[1:])
    reasons = []
    if (
        plr.extract_usability(body)
        or report.get("fields", {}).get("usability") in ("ใช้ไม่ได้", "ใช้ได้บางส่วน")
        or plr.tgr.on_trial(body)
    ):
        reasons.append("แจ้งใช้ได้ แต่เนื้อความบอกว่ายังใช้ไม่ได้ ใช้ได้บางส่วน หรือยังทดลองใช้")
    if plr.tgr.says_waiting(body):
        reasons.append(plr.BOTH_WAITING_AND_FIXED)
    return reasons


def _pattern_report_to_proposal(
    conn: sqlite3.Connection,
    report: dict[str, Any],
    ctx: dict[str, Any],
    received_at: str | None,
) -> dict[str, Any]:
    """แปลงข้อความแพทเทิร์นที่ครบแล้วเป็นข้อเสนอแบบเดียวกับที่ตัวอ่านข้อความเดิมสร้าง"""
    fields = report.get("fields", {})
    kind = report.get("kind")
    sent = (received_at or now_iso())[:10]
    today = plr.iso_to_thai_short(sent)
    tel_raw = (fields.get("telegram") or "").strip()
    typed_tel = plr.read_telegrams(f"โทรเลข {tel_raw}" if tel_raw else "", sent)
    reasons = [*(report.get("unsure") or []), *(report.get("doubts") or []), *typed_tel.doubts]
    if tel_raw and not (typed_tel.report or typed_tel.cancel) and re.search(r"\d", plr.to_arabic(tel_raw)):
        reasons.append(f"ช่องโทรเลขยังไม่มีเลข ({tel_raw})")
    if kind == "close":
        # หัวข้อโทรเลขของข้อความแจ้งใช้ได้คือโทรเลขยกเลิก เว้นแต่พิมพ์มาทั้งสองฉบับ
        named = plr.read_telegrams(f"โทรเลข {fields['telegram_report']}", sent) if fields.get("telegram_report") else None
        both = bool(typed_tel.cancel and typed_tel.report)
        cancel = typed_tel.cancel or typed_tel.report
        cancel_date = (typed_tel.cancel_date if typed_tel.cancel else typed_tel.report_date) or today
        opened = typed_tel if both else named
        tel, tel_date = (opened.report, opened.report_date) if opened else ("", "")
        reasons.append(plr.far_date_reason(cancel_date, sent, plr.LIVE_MAX_AGE_DAYS, "วันที่ยกเลิก"))
        fault_date = tel_date or cancel_date
    else:
        cancel = cancel_date = ""
        tel, tel_date = typed_tel.report, typed_tel.report_date
        if typed_tel.cancel or fields.get("telegram_cancel"):
            reasons.append("มีโทรเลขยกเลิกในข้อความที่ไม่ใช่แจ้งใช้ได้")
        reasons.append(plr.far_date_reason(tel_date, sent, plr.LIVE_MAX_AGE_DAYS, "วันที่แจ้ง"))
        fault_date = tel_date or today
    is_close = kind == "close"
    if is_close:
        # หัวข้อความบอกว่าใช้ได้ แต่เนื้อความบอกว่ายังใช้ไม่ได้ ต้องไม่ปิดเหตุ
        reasons += _not_really_fixed(report)
    extra: dict[str, Any] = {"source": "line_pattern", "line_prefix": report.get("prefix")}
    for key, out_key in (
        ("note", "note_text"), ("repair_detail", "repair_detail"), ("spare_parts", "spare_parts"),
        ("fixed_by", "fixed_by"), ("police_report_no", "police_report_no"),
        ("counterparty", "damage_party"), ("damage", "damage"),
    ):
        if fields.get(key):
            extra[out_key] = fields[key]
    if is_close:
        extra["cancel_telegram"] = cancel or None
        extra["cancelled_at"] = cancel_date
        extra["cancel_unknown"] = not cancel
        extra["cancelled_at_from"] = "message" if typed_tel.cancel_date or typed_tel.report_date else "sent"
    work = fields.get("repair_status") or "—"
    if not ctx.get("gate_id") and kind != "open_fault":
        extra["update_without_gate"] = True
        reasons.append("ข้อความนี้เป็นความคืบหน้าหรือแจ้งใช้ได้ แต่ยังไม่รู้ว่าเครื่องไหน ให้อัปเดตเหตุเดิมในเมนูงานค้าง แล้วปัดตกข้อเสนอนี้")
    return plr._build_item_proposal(
        report.get("raw_km") or "",
        [],
        {ctx["gate_id"]: ctx["open_fault"]} if ctx.get("open_fault") else {},
        symptom=plr._normalize_symptom(fields.get("symptom")) if fields.get("symptom") else "",
        cause=plr._normalize_cause(fields.get("cause")) if fields.get("cause") else "ไม่ทราบสาเหตุ",
        work_status=work,
        usability=fields.get("usability") or ("ยังไม่ระบุ" if kind == "open_fault" else ""),
        watchkeeper_status=fields.get("watchkeeper") or "",
        telegram=tel or "—",
        fault_date=fault_date,
        is_closed_today=is_close,
        raw_text=report.get("raw_text") or "",
        note_prefix=f"อ่านจากข้อความ {report.get('prefix') or 'LINE'}",
        extra_payload=extra,
        match=ctx["match"],
        open_date_known=bool(tel_date),
        date_from="telegram" if tel and tel_date else "message" if tel_date else "sent",
        review_reasons=[r for r in reasons if r],
        typed={k: fields.get(k) or "" for k in ("cause", "spare_parts", "repair_detail", "note")},
    )


def _telegram_parts(raw: str | None, received_at: str | None = None) -> tuple[str | None, str | None, str]:
    """โทรเลขที่พิมพ์ -> (เลขโทรเลข เช่น บม.03, วันที่ ISO, เหตุผลถ้าอ่านเลขหรือวันที่ไม่ได้)"""
    tel_raw = (raw or "").strip()
    if not tel_raw:
        return None, None, ""
    t = plr.read_telegrams(f"โทรเลข {tel_raw}", received_at)
    tel, tel_date = (t.cancel, t.cancel_date) if t.cancel else (t.report, t.report_date)
    if not tel:
        return None, None, f"ช่องโทรเลขยังไม่มีเลข ({tel_raw})"
    reason = plr.unreadable_date_reason(tel_date) if plr.is_impossible_date(tel_date) else ""
    return tel, parse_date_to_iso(tel_date), reason


_REPAIR_FIELDS = (
    "cause", "usability", "repair_status", "telegram", "note", "repair_detail", "spare_parts", "fixed_by",
    "police_report_no", "counterparty", "damage",
)


def _is_repair_matter(report: dict[str, Any], ctx: dict[str, Any]) -> bool:
    """ข้อความนี้เป็นเรื่องของข้อรอซ่อมหรืออุปกรณ์สถานี (ไม่ใช่เหตุขัดข้องของเครื่องกั้น)"""
    kind = report.get("kind")
    if report.get("asset") or kind == "open_repair" or report.get("item_ref") is not None:
        return True
    return kind == "close" and bool(ctx.get("gate_id")) and lp.close_target(report, ctx) != "fault"


def _repair_matter(
    conn: sqlite3.Connection, report: dict[str, Any], ctx: dict[str, Any], line_message_id: int, received_at: str | None
) -> dict[str, Any]:
    """สิ่งที่อ่านได้จากข้อความของข้อรอซ่อม เก็บเป็นเนื้อข้อเสนอได้ทั้งก้อน"""
    fields, asset, kind = report.get("fields", {}), report.get("asset"), report.get("kind")
    station = ctx.get("station") or {}
    return {
        "source": "line_pattern",
        "action": {"close": "close", "progress": "progress"}.get(kind or "", "open"),
        "point_kind": "station" if asset else "barrier",
        "level": "top" if kind == "open_fault" else "n",
        "gate_id": None if asset else ctx.get("gate_id"),
        "gate_label": None if asset else ctx.get("gate_label"),
        "station_ref": station.get("id"),
        "station_name": station.get("name"),
        "station_text": (asset or {}).get("station_text"),
        "station_candidates": ctx.get("station_near") or [],
        "equipment": lp.equipment_label(asset) if asset else None,
        "item_text": (fields.get("symptom") or fields.get("item_text") or "") if asset else fields.get("item_text") or "",
        "item_no": lp.find_item(report, ctx)[0] if kind in ("close", "progress") else None,
        "fields": {k: fields[k] for k in _REPAIR_FIELDS if fields.get(k)},
        "doubts": report.get("doubts") or [],
        "reported_at": received_at or now_iso(),
        "raw_text": report.get("raw_text") or "",
        "note": f"ข้อความ LINE #{line_message_id}: {report.get('raw_text') or ''}",
        "as_fault": _as_fault_close(conn, report, ctx, received_at),
    }


def _as_fault_close(
    conn: sqlite3.Connection, report: dict[str, Any], ctx: dict[str, Any], received_at: str | None
) -> dict[str, Any] | None:
    """เนื้อข้อความแจ้งใช้ได้ของเครื่องกั้นในแบบปิดเหตุขัดข้อง ไว้ใช้เมื่อคนตรวจบอกว่าเป็นเรื่องของเหตุ"""
    if report.get("asset") or report.get("kind") != "close" or not ctx.get("match"):
        return None
    payload = _pattern_report_to_proposal(conn, report, ctx, received_at)["proposed_payload"]
    return {k: v for k, v in payload.items() if k not in ("update_without_gate", "review_reason")}


def _repair_item_to_fault_close(
    conn: sqlite3.Connection, prop: sqlite3.Row, edits: dict[str, Any], khaeng: str
) -> tuple[sqlite3.Row, dict[str, Any]]:
    """คนตรวจเลือกว่าเป็นเรื่องของเหตุขัดข้อง: เปลี่ยนข้อเสนอเป็นปิดเหตุ แล้วใช้ทางยืนยันเดียวกับข้อเสนอปิดเหตุอื่น"""
    payload = json.loads(prop["proposed_payload_json"])
    if not payload.get("as_fault"):
        raise _ApiError(HTTPStatus.BAD_REQUEST, "ข้อเสนอนี้ใช้ปิดเหตุขัดข้องไม่ได้")
    try:
        gate_id = int(edits.get("gate_id") or payload.get("gate_id") or 0)
    except (TypeError, ValueError):
        raise _ApiError(HTTPStatus.BAD_REQUEST, "gate_id ต้องเป็นตัวเลข") from None
    if not gate_id:
        raise _ApiError(HTTPStatus.BAD_REQUEST, "เลือกเครื่องกั้นก่อนยืนยัน")
    fault = conn.execute(
        """SELECT f.id FROM fault f JOIN gate g ON g.id = f.gate_id
           WHERE f.gate_id = ? AND g.khaeng = ? AND f.cancel_telegram IS NULL""",
        (gate_id, khaeng),
    ).fetchone()
    if not fault:
        raise _ApiError(HTTPStatus.BAD_REQUEST, "เครื่องกั้นนี้ไม่มีเหตุขัดข้องเปิดอยู่ เลือกเรื่องอื่นหรือปัดตก")
    as_fault = {**payload["as_fault"], "review_reason": payload.get("review_reason")}
    conn.execute(
        "UPDATE proposal SET proposal_kind = 'fault_progress', fault_id = ?, gate_id = ?, proposed_payload_json = ? WHERE id = ?",
        (fault["id"], gate_id, json.dumps(as_fault, ensure_ascii=False), prop["id"]),
    )
    rest = {k: v for k, v in edits.items() if k not in ("item_no", "item_text", "gate_id", "station_ref", "fault_id")}
    return conn.execute("SELECT * FROM proposal WHERE id = ?", (prop["id"],)).fetchone(), rest


def _repair_hold_reasons(
    conn: sqlite3.Connection, report: dict[str, Any], ctx: dict[str, Any], matter: dict[str, Any]
) -> list[str]:
    """เหตุผลที่ระบบบันทึกข้อรอซ่อมเองไม่ได้ ต้องให้คนแขวงตรวจ (ว่าง = บันทึกได้)"""
    why: list[str] = list(report.get("unsure") or [])
    if not _is_auto_apply_enabled(conn, ctx["khaeng"]):
        why.append("แขวงปิดบันทึกอัตโนมัติไว้")
    station = matter["point_kind"] == "station"
    place = matter["station_ref"] if station else matter["gate_id"]
    if station and not place:
        typed = matter["station_text"]
        if ctx.get("has_stations") is False:
            why.append("แขวงนี้ยังไม่มีทะเบียนสถานีในระบบ")
        elif typed:
            why.append(f'ไม่มีสถานีชื่อ "{typed}" ตรงทั้งชื่อเพียงแห่งเดียวในทะเบียน')
        else:
            why.append("ไม่ได้บอกสถานี")
    elif not place:
        why.append(ctx.get("gate_reason") or "ยังไม่รู้ว่าเครื่องกั้นไหน")
    if matter["action"] == "open":
        text = matter["item_text"]
        if not text:
            why.append("ขาดอาการ" if station else "ขาดรายการที่ต้องซ่อม")
        elif plr.tgr.says_fixed(text):
            why.append("แจ้งซ่อม แต่เนื้อความบอกว่าซ่อมเสร็จแล้ว")
        if place and text:
            why += _maybe_known_matter(conn, ctx["khaeng"], matter)
        return why
    if matter["action"] == "close":
        why += _not_really_fixed(report)
    if place and matter["item_no"] is None:
        why.append(lp.find_item(report, ctx)[2])
        all_open = lp.open_matters_text(ctx)
        if matter["action"] == "close" and ctx.get("has_open_fault") and all_open not in why[-1]:
            why.append(f"เรื่องที่ค้างของเครื่องนี้: {all_open}")
    if matter["action"] == "progress" and not any(report.get("fields", {}).get(k) for k in lp.PROGRESS_ANY):
        why.append("ไม่ได้บอกว่ามีอะไรเปลี่ยน")
    return why


def _repair_place(matter: dict[str, Any]) -> tuple[str, str, int | None]:
    """ตาราง คอลัมน์ที่ชี้จุด และจุดของข้อรอซ่อม"""
    if matter["point_kind"] == "station":
        return "station_item", "station_ref", matter.get("station_ref")
    return "repair_item", "gate_id", matter.get("gate_id")


def _open_items_here(conn: sqlite3.Connection, matter: dict[str, Any]) -> list[dict[str, Any]]:
    table, col, place = _repair_place(matter)
    return rows_to_dicts(
        conn.execute(f"SELECT * FROM {table} WHERE {col} = ? AND status = 'open' ORDER BY item_no", (place,)).fetchall()
    )


def _is_same_matter(item: dict[str, Any], matter: dict[str, Any]) -> bool:
    return lp.text_key(item["item_text"]) == lp.text_key(matter["item_text"]) and lp.split_label(
        item.get("equipment")
    ) == lp.split_label(matter.get("equipment"))


def _maybe_known_matter(conn: sqlite3.Connection, khaeng: str, matter: dict[str, Any]) -> list[str]:
    """เรื่องที่จะเปิดอาจซ้ำกับข้อที่ค้าง หรือเป็นเรื่องที่คนแขวงปัดตกไปแล้ว"""
    items = _open_items_here(conn, matter)
    if any(_is_same_matter(it, matter) for it in items):
        return []  # เรื่องเดียวกันแน่ ตอนบันทึกจะต่อเข้าข้อเดิม
    why = []
    kind, ref = lp.split_label(matter.get("equipment"))
    for it in items:
        if matter["point_kind"] == "station":
            its_kind, its_ref = lp.split_label(it["equipment"])
            alike = kind == its_kind and (ref == its_ref or not ref or not its_ref)
        else:
            alike = lp.maybe_same_text(it["item_text"], matter["item_text"])
        if alike:
            about = f"{it.get('equipment') or ''} {it['item_text']}".strip()
            why.append(f"อาจเป็นเรื่องเดิมที่ค้างอยู่ #{it['item_no']} ({about})")
    table, col, place = _repair_place(matter)
    for row in conn.execute(
        "SELECT reviewed_at, proposed_payload_json FROM proposal"
        " WHERE proposal_kind = 'repair_item' AND status = 'dismissed' AND khaeng_name = ?",
        (khaeng,),
    ).fetchall():
        old = _safe_json_loads(row["proposed_payload_json"]) or {}
        if old.get("action") != "open" or _repair_place(old)[2] != place or old["point_kind"] != matter["point_kind"]:
            continue
        if not _is_same_matter(old, matter):
            continue
        later = conn.execute(f"SELECT * FROM {table} WHERE {col} = ? AND opened_at > ?", (place, row["reviewed_at"])).fetchall()
        if not any(_is_same_matter(dict(r), matter) for r in later):
            why.append("คนแขวงปัดตกเรื่องนี้ไปแล้ว")
            break
    return why


def _edited_repair_matter(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    edits: dict[str, Any],
    khaeng: str,
    require_gate: Callable[[int], sqlite3.Row],
) -> dict[str, Any]:
    """เนื้อข้อเสนอข้อรอซ่อมหลังคนตรวจเลือกเครื่อง สถานี ข้อ หรือแก้ข้อความ"""
    matter = {**payload}

    def picked(key: str) -> int | None:
        value = edits.get(key)
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            raise _ApiError(HTTPStatus.BAD_REQUEST, f"{key} ต้องเป็นตัวเลข") from None

    _table, col, before = _repair_place(matter)
    place = picked(col) or before
    if not place:
        what = "สถานี" if matter["point_kind"] == "station" else "เครื่องกั้น"
        raise _ApiError(HTTPStatus.BAD_REQUEST, f"เลือก{what}ก่อนยืนยัน")
    if matter["point_kind"] == "station":
        row = conn.execute("SELECT * FROM station WHERE id = ?", (place,)).fetchone()
        if not row or row["khaeng"] != khaeng:
            raise _ApiError(HTTPStatus.FORBIDDEN, "ไม่พบสถานีนี้ในแขวงของคุณ")
        matter["station_name"] = row["name"]
    elif require_gate(place)["is_active"] == 0:
        raise _ApiError(HTTPStatus.BAD_REQUEST, "เครื่องกั้นนี้มีสถานะ 'ยกเลิกแล้ว'")
    if place != before:
        matter["item_no"] = None  # เลขข้อที่อ่านไว้เป็นของจุดเดิม
    matter[col] = place
    matter["item_no"] = picked("item_no") or matter.get("item_no")
    if str(edits.get("item_text") or "").strip():
        matter["item_text"] = str(edits["item_text"]).strip()
    return matter


def _apply_repair_matter(
    conn: sqlite3.Connection,
    khaeng: str,
    matter: dict[str, Any],
    *,
    line_message_id: int | None,
    proposal_id: int | None = None,
) -> str:
    """เปิด ปิด หรือบันทึกความคืบหน้าของข้อรอซ่อม แล้วลงตะกร้า คืนข้อความผล (ใช้ทั้งตอนบันทึกเองและตอนคนยืนยัน)"""
    table, col, place = _repair_place(matter)
    station = matter["point_kind"] == "station"
    fields, action = matter.get("fields") or {}, matter["action"]
    ts = matter.get("reported_at") or now_iso()
    tel, tel_date, date_reason = _telegram_parts(fields.get("telegram"), ts)
    where = f" สถานี{matter['station_name']}" if station else ""
    tail = f" · {date_reason} ให้คนแขวงตรวจ" if date_reason else ""
    items = _open_items_here(conn, matter)
    told = {
        "cause": fields.get("cause"), "usability": fields.get("usability"), "repair_status": fields.get("repair_status"),
        "spare_parts": fields.get("spare_parts"),
        "note": " · ".join(x for x in (date_reason, fields.get("note"), *(matter.get("doubts") or [])) if x) or None,
    }

    def to_basket(act: str, item: dict[str, Any], **extra: Any) -> None:
        bsk.enqueue_basket(
            conn, khaeng=khaeng, action=act, level=item.get("level") or "n",
            gate_id=None if station else place,
            **{"station_item_id" if station else "repair_item_id": int(item["id"])},
            source_line_message_id=line_message_id, source_proposal_id=proposal_id, item_ref=f"#{item['item_no']}",
            text_body=f"{item.get('equipment') or ''} {item['item_text']}".strip(),
            notified_at=ts, created_at=ts, **{**told, **extra},
        )

    if action == "open":
        if not matter.get("item_text"):
            raise _ApiError(HTTPStatus.BAD_REQUEST, "กรอกอาการหรือรายการที่ต้องซ่อมก่อนยืนยัน")
        same = next((it for it in items if _is_same_matter(it, matter)), None)
        if same is None:
            n = conn.execute(f"SELECT COALESCE(MAX(item_no), 0) + 1 FROM {table} WHERE {col} = ?", (place,)).fetchone()[0]
            values = {
                col: place, "item_no": n, "item_text": matter["item_text"], "status": "open",
                "opened_at": ts, "opened_line_message_id": line_message_id,
            }
            if station:
                values |= {"equipment": matter.get("equipment") or "", "level": matter["level"]}
            cur = conn.execute(
                f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", tuple(values.values())
            )
            to_basket("open", {**values, "id": cur.lastrowid}, tg1_raw=tel, tg1_date=tel_date)
            return f"บันทึกแล้ว: ข้อรอซ่อม #{n}{where}{tail}"
        item_col = "station_item_id" if station else "repair_item_id"
        if line_message_id is not None and same["opened_line_message_id"] != line_message_id:
            conn.execute(
                f"INSERT OR IGNORE INTO repair_repeat (line_message_id, {item_col}) VALUES (?, ?)", (line_message_id, same["id"])
            )
        known = conn.execute(
            f"SELECT * FROM app_basket WHERE {item_col} = ? AND action IN ('open', 'progress')", (same["id"],)
        ).fetchall()
        news = {k: v for k, v in told.items() if v and all(b[k] != v for b in known)}
        new_tel = bool(tel) and all((b["tg1_from"] or "", b["tg1_no"]) != bsk.split_telegram(tel) for b in known)
        if news or new_tel:
            to_basket("progress", same, tg1_raw=tel, tg1_date=tel_date)
        return (
            f"บันทึกแล้ว: เรื่องเดิม ข้อรอซ่อม #{same['item_no']}{where} ยังค้างอยู่ ไม่เปิดข้อใหม่"
            f"{' · เพิ่มข้อมูลใหม่ให้แล้ว' if news or new_tel else ''}{tail}"
        )
    item = next((it for it in items if it["item_no"] == matter.get("item_no")), None)
    if item is None:
        if matter.get("item_no"):
            raise _ApiError(HTTPStatus.BAD_REQUEST, f"ข้อรอซ่อม #{matter['item_no']} ของจุดนี้ไม่ได้ค้างอยู่ เลือกข้ออื่นหรือปัดตก")
        raise _ApiError(
            HTTPStatus.BAD_REQUEST,
            "เลือกข้อรอซ่อมก่อนยืนยัน" if items else "จุดนี้ไม่มีข้อรอซ่อมค้าง ยืนยันไม่ได้ ให้ปัดตกข้อเสนอนี้",
        )
    if action == "close":
        conn.execute(
            f"""UPDATE {table} SET status = 'closed', closed_at = ?, repair_detail = ?, fixed_by = ?, closed_line_message_id = ?
                WHERE id = ?""",
            (ts, fields.get("repair_detail"), fields.get("fixed_by"), line_message_id, item["id"]),
        )
        hd, da = bsk.parse_damage(fields.get("damage"))
        to_basket(
            "close", item, tg2_raw=tel, tg2_date=tel_date, repair_detail=fields.get("repair_detail"),
            police_report_no=fields.get("police_report_no"), counterparty=fields.get("counterparty"),
            has_damage=hd or None, damage_amount=da or None,
        )
        return f"บันทึกแล้ว: ปิดข้อรอซ่อม #{item['item_no']}{where}{tail}"
    to_basket("progress", item, tg1_raw=tel, tg1_date=tel_date)
    return f"บันทึกแล้ว: ความคืบหน้าข้อ #{item['item_no']}{where}{tail}"


def _finalize_repair_report(
    conn: sqlite3.Connection,
    line_message_id: int,
    report: dict[str, Any],
    ctx: dict[str, Any],
    received_at: str | None,
    *,
    auto_apply: bool,
) -> dict[str, Any]:
    """ข้อรอซ่อมและอุปกรณ์สถานี: มั่นใจแล้วบันทึกเลย นอกนั้นเข้าคิวให้คนแขวงตรวจพร้อมเหตุผล"""
    matter = _repair_matter(conn, report, ctx, line_message_id, received_at)
    reasons = _repair_hold_reasons(conn, report, ctx, matter)
    if not auto_apply and not reasons:
        reasons = ["ระบบไม่ได้บันทึกเอง ให้คนแขวงยืนยัน"]
    if not reasons:
        return {"created": [], "result": _apply_repair_matter(conn, ctx["khaeng"], matter, line_message_id=line_message_id)}
    reason = " · ".join(dict.fromkeys(reasons))
    created = _dedup_and_insert_proposals(
        conn,
        line_message_id,
        [{
            "proposal_kind": "repair_item",
            "gate_id": matter["gate_id"],
            "raw_km": report.get("raw_km"),
            "proposed_payload": {**matter, "review_reason": reason},
        }],
        khaeng_name=ctx["khaeng"],
        source_kind="line",
    )
    return {"created": created, "result": f"รอคนแขวงตรวจ: {reason}"}


def _finalize_pattern_report(
    conn: sqlite3.Connection,
    line_message_id: int,
    report: dict[str, Any],
    ctx: dict[str, Any],
    received_at: str | None,
    *,
    auto_apply: bool = True,
) -> dict[str, Any]:
    """บันทึกข้อความที่ครบแล้ว คืน {"created": ข้อเสนอ, "result": ข้อความผลสำหรับการ์ด}"""
    if not ctx.get("khaeng"):
        return {"created": [], "result": "รอคนแขวงตรวจ"}
    if is_before_live_since(conn, ctx["khaeng"], received_at):
        return {"created": [], "result": "รับไว้ก่อนวันเริ่มใช้เว็บของแขวง"}
    if _is_repair_matter(report, ctx):
        return _finalize_repair_report(conn, line_message_id, report, ctx, received_at, auto_apply=auto_apply)
    prop = _pattern_report_to_proposal(conn, report, ctx, received_at)
    [prop], _repeated = rpt.sort_out(conn, ctx["khaeng"], [prop], received_at=received_at, may_drop=False)
    created = _dedup_and_insert_proposals(conn, line_message_id, [prop], khaeng_name=ctx["khaeng"], source_kind="line", auto_apply=auto_apply)
    if auto_apply:
        created, _n = _auto_apply_proposals(conn, created)
    what = {"open_fault": "เปิดเหตุขัดข้อง", "progress": "ความคืบหน้า", "close": "แจ้งใช้ได้"}.get(report.get("kind") or "", "")
    applied = any(p.get("status") == "auto_applied" for p in created)
    return {"created": created, "result": f"{'บันทึกแล้ว' if applied else 'รอคนแขวงตรวจ'}: {what}".rstrip(": ")}


def _finalize_incomplete_report(
    conn: sqlite3.Connection, line_message_id: int, report: dict[str, Any], ctx: dict[str, Any], received_at: str | None,
    *, auto_apply: bool = True,
) -> list[dict[str, Any]]:
    """ข้อความที่ข้อมูลไม่ครบและถามกลับไม่ได้: รู้เครื่องและชัดแล้วบันทึกเลย นอกนั้นบันทึกเท่าที่ได้ให้คนตรวจ"""
    return _finalize_pattern_report(
        conn, line_message_id, report, ctx, received_at, auto_apply=auto_apply and lp.clear_without_asking(report, ctx)
    )["created"]


def _read_pattern_parts(text: str, known_khaengs: list[str]) -> list[dict[str, Any]]:
    """อ่านทุกเรื่องในข้อความแพทเทิร์นหนึ่งข้อความ เรื่องที่ไม่ได้พิมพ์แขวงใช้แขวงของเรื่องก่อนหน้า"""
    reports: list[dict[str, Any]] = []
    for part in lp.split_messages(text):
        report = {**lp.parse_report(part, known_khaengs), "raw_text": part}
        if not report["khaeng_text"] and reports:
            report["khaeng_text"] = reports[-1]["khaeng_text"]
        reports.append(report)
    return reports


def _ingest_pattern_text(
    conn: sqlite3.Connection,
    line_message_id: int,
    raw_text: str,
    *,
    khaeng_name: str,
    received_at: str | None,
    auto_apply: bool,
) -> dict[str, Any]:
    """ข้อความแพทเทิร์นที่เพิ่งรู้แขวงทีหลัง อ่านด้วยตัวอ่านแพทเทิร์นเหมือนตอนรับเข้า แต่ถามกลับใน LINE ไม่ได้แล้ว"""
    created: list[dict[str, Any]] = []
    for report in _read_pattern_parts(raw_text, _known_khaengs(conn)):
        report["khaeng_answer"] = khaeng_name
        ctx = _ask_context(conn, report, None)
        if lp.next_question(report, ctx) is None:
            created += _finalize_pattern_report(conn, line_message_id, report, ctx, received_at, auto_apply=auto_apply)["created"]
        else:
            created += _finalize_incomplete_report(conn, line_message_id, report, ctx, received_at, auto_apply=auto_apply)
    applied = sum(p.get("status") == "auto_applied" for p in created)
    return {"created_proposals": created, "auto_applied_count": applied, "has_registry": True}


def _set_message_khaeng(conn: sqlite3.Connection, line_message_id: int, khaeng: str | None, note: str) -> None:
    if khaeng:
        conn.execute(
            "UPDATE line_message SET khaeng_name = ?, khaeng_status = 'resolved', khaeng_note = ? WHERE id = ?",
            (khaeng, note, line_message_id),
        )


def _advance_ask(
    conn: sqlite3.Connection,
    *,
    ask_id: int | None,
    line_message_id: int,
    report: dict[str, Any],
    group_id: str | None,
    sender_user_id: str | None,
    received_at: str,
    can_ask: bool = True,
    use_flex: bool = False,
) -> dict[str, Any]:
    """ถามข้อถัดไป หรือบันทึกเมื่อครบ คืนข้อความ LINE ที่ต้องตอบกลับ (None = ไม่ต้องตอบ)"""
    ctx = _ask_context(conn, report, sender_user_id)
    if ctx.get("khaeng"):
        _set_message_khaeng(conn, line_message_id, ctx["khaeng"], "ระบุแขวงจากการถามกลับ" if report.get("khaeng_answer") else None)
    question = lp.next_question(report, ctx)
    if question is not None and not can_ask:
        created = _finalize_incomplete_report(conn, line_message_id, report, ctx, received_at)
        return {"done": False, "ask_id": None, "created": created, "message": None}
    ts = received_at
    expires = (_ask_now(received_at) + dt.timedelta(minutes=ASK_TTL_MINUTES)).isoformat(timespec="seconds")
    if question is not None:
        if ask_id is None:
            conn.execute(
                "UPDATE line_ask SET status = 'superseded', updated_at = ? WHERE status = 'asking' AND IFNULL(group_id,'') = IFNULL(?,'') AND IFNULL(sender_user_id,'') = IFNULL(?,'')",
                (ts, group_id, sender_user_id),
            )
            cur = conn.execute(
                """INSERT INTO line_ask (line_message_id, group_id, sender_user_id, report_json, question_json,
                       status, created_at, updated_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, 'asking', ?, ?, ?)""",
                (line_message_id, group_id, sender_user_id, json.dumps(report, ensure_ascii=False),
                 json.dumps(question, ensure_ascii=False), ts, ts, expires),
            )
            ask_id = int(cur.lastrowid)
        else:
            conn.execute(
                "UPDATE line_ask SET report_json = ?, question_json = ?, updated_at = ?, expires_at = ? WHERE id = ?",
                (json.dumps(report, ensure_ascii=False), json.dumps(question, ensure_ascii=False), ts, expires, ask_id),
            )
        return {"done": False, "ask_id": ask_id, "message": lp.question_message(question, ask_id)}
    fin = _finalize_pattern_report(conn, line_message_id, report, ctx, received_at)
    if ask_id is not None:
        conn.execute(
            "UPDATE line_ask SET report_json = ?, question_json = NULL, status = 'done', updated_at = ? WHERE id = ?",
            (json.dumps(report, ensure_ascii=False), ts, ask_id),
        )
    msg_fn = lp.summary_flex_message if use_flex else lp.summary_message
    return {"done": True, "ask_id": ask_id, "created": fin["created"], "line_message_id": line_message_id,
            "message": msg_fn(report, ctx, result=fin["result"])}


def withdraw_line_repair_items(conn: sqlite3.Connection, message_key: str) -> None:
    """ยกเลิกข้อความ LINE: ถอนเฉพาะสิ่งที่ข้อความนั้นทำให้เกิด และระบบบันทึกเอง (คนยืนยันแล้วคงไว้)

    ข้อที่เปิดถูกถอน (เลขข้อไม่ใช้ซ้ำ) เว้นแต่มีข้อความอื่นแจ้งเรื่องเดียวกันอยู่ ข้อที่ปิดกลับมาค้าง
    ความคืบหน้าถูกถอนเฉพาะแถวนั้น สถานะของข้อไม่เปลี่ยน
    """
    mids = [r["id"] for r in conn.execute("SELECT id FROM line_message WHERE line_message_id = ?", (message_key,)).fetchall()]
    for mid in mids:
        conn.execute("DELETE FROM repair_repeat WHERE line_message_id = ?", (mid,))
        for table, item_col, place in (
            ("repair_item", "repair_item_id", "JOIN gate p ON p.id = i.gate_id"),
            ("station_item", "station_item_id", "JOIN station p ON p.id = i.station_ref"),
        ):
            def rows(where: str, *params: Any, source: str = "", cols: str = "i.*, p.khaeng") -> list[dict[str, Any]]:
                return rows_to_dicts(
                    conn.execute(f"SELECT {cols} FROM {table} i {place} {source} WHERE {where}", params).fetchall()
                )

            def withdraw(item: dict[str, Any], note: str) -> None:
                bsk.enqueue_basket(
                    conn, khaeng=item["khaeng"], action="withdraw", level=item.get("level") or "n",
                    gate_id=item.get("gate_id"), **{item_col: item["id"]}, item_ref=f"#{item['item_no']}",
                    text_body=f"{item.get('equipment') or ''} {item['item_text']}".strip(), note=note,
                )

            by_system = f"""NOT EXISTS (SELECT 1 FROM app_basket b WHERE b.{item_col} = i.id AND b.action = '{{}}'
                            AND b.source_line_message_id = ? AND b.source_proposal_id IS NOT NULL)"""
            for it in rows(f"i.status = 'open' AND i.opened_line_message_id = ? AND {by_system.format('open')}", mid, mid):
                other = conn.execute(
                    f"SELECT id, line_message_id FROM repair_repeat WHERE {item_col} = ? ORDER BY id LIMIT 1", (it["id"],)
                ).fetchone()
                if other:  # ยังมีข้อความอื่นแจ้งเรื่องนี้อยู่ ให้ข้อความนั้นเป็นต้นเรื่องแทน
                    conn.execute(f"UPDATE {table} SET opened_line_message_id = ? WHERE id = ?", (other["line_message_id"], it["id"]))
                    conn.execute("DELETE FROM repair_repeat WHERE id = ?", (other["id"],))
                    continue
                conn.execute(f"UPDATE {table} SET status = 'withdrawn' WHERE id = ?", (it["id"],))
                withdraw(it, "ยกเลิกข้อความ LINE")
            for it in rows(f"i.status = 'closed' AND i.closed_line_message_id = ? AND {by_system.format('close')}", mid, mid):
                conn.execute(
                    f"""UPDATE {table} SET status = 'open', closed_at = NULL, repair_detail = NULL, fixed_by = NULL,
                        closed_line_message_id = NULL WHERE id = ?""",
                    (it["id"],),
                )
                withdraw(it, "ยกเลิกข้อความแจ้งใช้ได้ LINE (เปิดข้อรอซ่อมคืน)")
            for it in rows(
                f"""b.action = 'progress' AND b.source_line_message_id = ? AND b.source_proposal_id IS NULL AND i.status != 'withdrawn'
                    AND NOT EXISTS (SELECT 1 FROM app_basket w WHERE w.{item_col} = i.id AND w.action = 'withdraw'
                                    AND instr(w.note, b.basket_id || ' ') > 0)""",
                mid, source=f"JOIN app_basket b ON b.{item_col} = i.id", cols="i.*, p.khaeng, b.basket_id",
            ):
                withdraw(it, f"ยกเลิกข้อความความคืบหน้า LINE ถอนเฉพาะรายการ {it['basket_id']} สถานะของข้อรอซ่อมไม่เปลี่ยน")


def _active_ask(
    conn: sqlite3.Connection, group_id: str | None, sender_user_id: str | None, received_at: str
) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT * FROM line_ask WHERE status = 'asking' AND expires_at > ?
             AND IFNULL(group_id,'') = IFNULL(?,'') AND IFNULL(sender_user_id,'') = IFNULL(?,'')
           ORDER BY id DESC LIMIT 1""",
        (received_at, group_id, sender_user_id),
    ).fetchone()


@contextlib.contextmanager
def _savepoint(conn: sqlite3.Connection, name: str) -> Iterator[None]:
    """ทำงานเป็นก้อนเดียว ถ้าผิดพลาดให้ย้อนเฉพาะก้อนนี้แล้วส่งข้อผิดพลาดต่อ"""
    conn.execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        conn.execute(f"ROLLBACK TO {name}")
        conn.execute(f"RELEASE {name}")
        raise
    conn.execute(f"RELEASE {name}")


def _queue_failed_ask(conn: sqlite3.Connection, row: sqlite3.Row, now_at: str) -> None:
    """คำถามที่ระบบปิดเองไม่ได้: ส่งข้อความต้นฉบับเข้าคิวคนตรวจ แล้วเลิกลองซ้ำ"""
    reason = "ระบบบันทึกเองไม่สำเร็จ ให้คนแขวงอ่านข้อความต้นฉบับแล้วแจ้งเหตุในเว็บเอง จากนั้นปัดตกข้อเสนอนี้"
    msg = conn.execute("SELECT * FROM line_message WHERE id = ?", (row["line_message_id"],)).fetchone()
    if msg and msg["khaeng_name"]:
        _dedup_and_insert_proposals(
            conn,
            msg["id"],
            [{
                "proposal_kind": "open_fault",
                "proposed_payload": {
                    "review_reason": reason,
                    "note": f"ข้อความ LINE #{msg['id']}: {msg['raw_text']}",
                    "raw_text": msg["raw_text"],
                },
            }],
            khaeng_name=msg["khaeng_name"],
            source_kind="line",
        )
    elif msg:
        conn.execute("UPDATE line_message SET khaeng_note = ? WHERE id = ?", (reason, msg["id"]))
    conn.execute("UPDATE line_ask SET status = 'failed', updated_at = ? WHERE id = ?", (now_at, row["id"]))


def expire_line_asks(conn: sqlite3.Connection, now_at: str) -> int:
    """คำถามที่หมดเวลา: รู้เครื่องและชัดแล้วบันทึกเลย นอกนั้นบันทึกเท่าที่ได้เป็นข้อเสนอรอคนตรวจ แถวที่เสียไม่กระทบแถวอื่น"""
    rows = conn.execute("SELECT * FROM line_ask WHERE status = 'asking' AND expires_at <= ?", (now_at,)).fetchall()
    handled = 0
    for row in rows:
        try:
            with _savepoint(conn, "sp_expire_ask"):
                report = json.loads(row["report_json"])
                ctx = _ask_context(conn, report, row["sender_user_id"])
                _finalize_pattern_report(conn, row["line_message_id"], report, ctx, row["created_at"], auto_apply=lp.clear_without_asking(report, ctx))
                conn.execute("UPDATE line_ask SET status = 'expired', updated_at = ? WHERE id = ?", (now_at, row["id"]))
        except Exception as exc:  # ไม่พิมพ์เนื้อข้อความลง log
            sys.stderr.write(f"[line_ask] ปิดคำถาม #{row['id']} ไม่สำเร็จ ส่งให้คนตรวจ: {type(exc).__name__}\n")
            try:
                with _savepoint(conn, "sp_failed_ask"):
                    _queue_failed_ask(conn, row, now_at)
            except Exception as exc2:  # ยังเป็น 'asking' รอบหน้าลองใหม่
                sys.stderr.write(f"[line_ask] ส่งคำถาม #{row['id']} ให้คนตรวจไม่สำเร็จ จะลองใหม่: {type(exc2).__name__}\n")
                continue
        handled += 1
    return handled


def handle_line_postback(
    conn: sqlite3.Connection, data: str, sender_user_id: str | None, received_at: str, *, use_flex: bool = False
) -> dict[str, Any] | None:
    """คนกดปุ่มตอบคำถาม คืนข้อความตอบกลับ หรือ None ถ้าปุ่มนั้นใช้ไม่ได้แล้ว"""
    parsed = lp.parse_postback(data)
    if not parsed:
        return None
    ask_id, key, idx = parsed
    row = conn.execute("SELECT * FROM line_ask WHERE id = ?", (ask_id,)).fetchone()
    if not row or row["status"] != "asking" or row["expires_at"] <= received_at:
        return {"done": False, "message": {"type": "text", "text": "ปุ่มนี้หมดอายุแล้ว ส่งข้อความใหม่ได้เลย"}}
    if row["sender_user_id"] and sender_user_id and row["sender_user_id"] != sender_user_id:
        return None
    question = _safe_json_loads(row["question_json"]) or {}
    options = question.get("options") or []
    if question.get("key") != key or not (0 <= idx < len(options)):
        return None
    report = lp.apply_answer(_safe_json_loads(row["report_json"]) or {}, key, options[idx]["value"])
    return _advance_ask(
        conn, ask_id=row["id"], line_message_id=row["line_message_id"], report=report,
        group_id=row["group_id"], sender_user_id=row["sender_user_id"], received_at=received_at,
        use_flex=use_flex,
    )


def _default_line_sender(
    reply_token: str | None, messages: list[dict[str, Any]], push_to: str | None, *, token: str | None = None
) -> str:
    """ส่งข้อความตอบกลับด้วย LINE Messaging API (reply ก่อน ถ้า token หมดอายุค่อย push)"""
    tok = (token if token is not None else os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "")).strip()
    if not tok or not messages:
        return "skipped"

    def _post(url: str, body: dict[str, Any]) -> bool:
        req = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return 200 <= resp.status < 300
        except (urllib.error.URLError, TimeoutError):
            return False

    if reply_token and _post("https://api.line.me/v2/bot/message/reply", {"replyToken": reply_token, "messages": messages[:5]}):
        return "replied"
    if push_to and _post("https://api.line.me/v2/bot/message/push", {"to": push_to, "messages": messages[:5]}):
        return "pushed"
    return "failed"


def _build_proto_state(proto_ctx: AppContext) -> dict[str, Any]:
    """สถานะทั้งหมดของฐานทดสอบอยุธยา (สำหรับหน้าดูโปรโตไทป์)"""
    with proto_ctx.lock:
        conn = proto_ctx.connect()
        try:
            gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE khaeng = 'อยุธยา' AND is_active = 1 ORDER BY seq, id").fetchall())
            faults = rows_to_dicts(
                conn.execute(
                    """SELECT f.*, g.km, g.point_id, g.gate_type, g.between_stations
                       FROM fault f JOIN gate g ON g.id = f.gate_id
                       ORDER BY f.id DESC"""
                ).fetchall()
            )
            repair_items = rows_to_dicts(
                conn.execute(
                    """SELECT ri.*, g.km, g.point_id, g.gate_type, g.between_stations
                       FROM repair_item ri JOIN gate g ON g.id = ri.gate_id
                       ORDER BY ri.id DESC"""
                ).fetchall()
            )
            basket_rows = rows_to_dicts(conn.execute("SELECT * FROM app_basket ORDER BY id DESC").fetchall())
            line_messages = rows_to_dicts(
                conn.execute("SELECT id, line_message_id, message_kind, raw_text, received_at, is_unsent, khaeng_name FROM line_message ORDER BY id DESC LIMIT 30").fetchall()
            )
            pending_asks = rows_to_dicts(
                conn.execute("SELECT id, status, question_json, expires_at FROM line_ask WHERE status = 'asking' ORDER BY id DESC").fetchall()
            )
            # ข้อเสนอ (รอคนแขวงยืนยัน) พร้อมข้อความต้นทาง เพื่อให้กดยืนยัน/ปัดตกจากหน้า /proto ได้
            proposals = rows_to_dicts(
                conn.execute(
                    """SELECT p.id, p.proposal_kind, p.registry_change_kind, p.status, p.khaeng_name,
                              p.raw_km, p.km_match_status, p.km_diff_meters, p.proposed_payload_json,
                              p.reviewed_by, p.reviewed_at, p.review_note, p.auto_applied, p.line_message_id,
                              g.point_id, g.km, lm.raw_text, lm.received_at
                       FROM proposal p
                       LEFT JOIN gate g ON g.id = p.gate_id
                       LEFT JOIN line_message lm ON lm.id = p.line_message_id
                       ORDER BY p.id DESC LIMIT 50"""
                ).fetchall()
            )
            for p in proposals:
                try:
                    p["payload"] = json.loads(p.pop("proposed_payload_json") or "{}")
                except ValueError:
                    p["payload"] = {}
                p["fault_unreadable_dates"] = _fault_choice_bad_dates(p["proposal_kind"], p["payload"])
            stations = _stations(conn)
            open_repair_items = _all_open_repair_items(conn)
            auto_apply_enabled = _is_auto_apply_enabled(conn, "อยุธยา")
        finally:
            conn.close()
    return {
        "proposals": proposals,
        "stations": stations,
        "open_repair_items": open_repair_items,
        "auto_apply_enabled": auto_apply_enabled,
        "gates": gates,
        "faults": faults,
        "repair_items": repair_items,
        "app_basket": basket_rows,
        "line_messages": line_messages,
        "pending_asks": pending_asks,
        "sheet_headers": bsk.BASKET_SHEET_HEADERS,
        "webhook_configured": bool(proto_ctx.get_basket_webhook_url()),
    }


_VIEW_KIND = {"incident": "รายงานเหตุขัดข้อง", "daily_report": "รายงานประจำวัน"}
_VIEW_ASK = {
    "asking": "รอตอบคำถามของบอท",
    "done": "ตอบครบแล้ว",
    "cancelled": "ยกเลิก (ผู้ส่งยกเลิกข้อความ)",
    "expired": "หมดเวลาตอบ",
    "failed": "ระบบบันทึกเองไม่สำเร็จ รอคนแขวงตรวจ",
    "superseded": "มีข้อความใหม่แทน",
}
_VIEW_PROPOSAL = {
    "pending": "รอคนแขวงตรวจ",
    "confirmed": "คนแขวงยืนยันแล้ว",
    "auto_applied": "บันทึกแล้ว (อัตโนมัติ)",
    "dismissed": "คนแขวงไม่รับ",
    "withdrawn": "ถอนออก (ผู้ส่งยกเลิกข้อความ)",
}
_VIEW_PROPOSAL_KIND = {"open_fault": "เปิดเหตุขัดข้อง", "fault_progress": "อัปเดตเหตุขัดข้อง", "registry_change": "แก้ทะเบียนเครื่องกั้น", "repair_item": "ข้อรอซ่อม"}
_VIEW_REPAIR = {"open": "ค้างซ่อม", "closed": "ซ่อมแล้ว", "withdrawn": "ถอนออก"}
_VIEW_SHEET = {"pending": "รอส่ง Google Sheet", "synced": "ส่ง Google Sheet แล้ว", "failed": "ส่ง Google Sheet ไม่สำเร็จ"}
_VIEW_ACTION = {"open": "เปิด", "progress": "ความคืบหน้า", "close": "ปิด", "withdraw": "ถอน"}


def _render_message_view(proto_ctx: AppContext, token: str) -> str | None:
    """หน้าดูผลของข้อความ LINE ข้อความเดียว (เปิดจากปุ่มในการ์ด ไม่ต้องล็อกอิน) คืน None ถ้ารหัสไม่ถูกต้อง
    แสดงเฉพาะข้อความนั้นและผลของมัน ไม่แสดง groupId/userId"""
    with proto_ctx.lock:
        conn = proto_ctx.connect()
        try:
            msg_id = proto_ctx.resolve_message_view_token(conn, token)
            if msg_id is None:
                return None
            m = conn.execute(
                "SELECT raw_text, received_at, message_kind, khaeng_name, is_unsent FROM line_message WHERE id = ?",
                (msg_id,),
            ).fetchone()
            ask = conn.execute(
                "SELECT status FROM line_ask WHERE line_message_id = ? ORDER BY id DESC LIMIT 1", (msg_id,)
            ).fetchone()
            props = conn.execute(
                """SELECT p.id, p.proposal_kind, p.status, g.km, g.between_stations
                   FROM proposal p LEFT JOIN gate g ON g.id = p.gate_id
                   WHERE p.line_message_id = ? ORDER BY p.id""",
                (msg_id,),
            ).fetchall()
            repairs = conn.execute(
                """SELECT ri.item_no, ri.item_text, ri.status, g.km, g.between_stations,
                          CASE WHEN ri.closed_line_message_id = ? THEN 'close' ELSE 'open' END AS role
                   FROM repair_item ri JOIN gate g ON g.id = ri.gate_id
                   WHERE ri.opened_line_message_id = ? OR ri.closed_line_message_id = ? ORDER BY ri.id""",
                (msg_id, msg_id, msg_id),
            ).fetchall()
            prop_ids = [int(p["id"]) for p in props]
            ph = ",".join("?" * len(prop_ids)) or "NULL"
            baskets = conn.execute(
                f"""SELECT action, item_ref, point_id, sheet_sync_status FROM app_basket
                    WHERE source_line_message_id = ? OR source_proposal_id IN ({ph}) ORDER BY id""",
                (msg_id, *prop_ids),
            ).fetchall()
        finally:
            conn.close()

    e = htmlmod.escape

    def section(title: str, items: list[str], empty: str) -> str:
        body = "".join(f"<li>{i}</li>" for i in items) if items else f'<li class="muted">{e(empty)}</li>'
        return f"<h2>{e(title)}</h2><ul>{body}</ul>"

    def gate_label(r: sqlite3.Row) -> str:
        parts = [f"กม.{r['km']}" if r["km"] else "", r["between_stations"] or ""]
        return " ".join(p for p in parts if p)

    head_items = [
        f"รับเมื่อ: {e(str(m['received_at'] or '—'))}",
        f"ชนิด: {e(_VIEW_KIND.get(m['message_kind'] or '', m['message_kind'] or '—'))}",
        f"แขวง: {e(m['khaeng_name'] or 'ยังไม่ระบุ')}",
    ]
    if m["is_unsent"]:
        head_items.append("<strong>ผู้ส่งยกเลิกข้อความนี้แล้ว</strong>")
    if ask:
        head_items.append(f"การถามกลับ: {e(_VIEW_ASK.get(ask['status'], ask['status']))}")
    prop_items = [
        f"{e(_VIEW_PROPOSAL_KIND.get(p['proposal_kind'] or '', p['proposal_kind'] or 'ข้อเสนอ'))}"
        f" {e(gate_label(p))} — <strong>{e(_VIEW_PROPOSAL.get(p['status'], p['status']))}</strong>"
        for p in props
    ]
    repair_items = [
        f"{'ปิด' if r['role'] == 'close' else 'เปิด'}ข้อรอซ่อม #{r['item_no']}: {e(r['item_text'] or '')}"
        f" {e(gate_label(r))} — <strong>{e(_VIEW_REPAIR.get(r['status'], r['status']))}</strong>"
        for r in repairs
    ]
    basket_items = [
        f"{e(_VIEW_ACTION.get(b['action'], b['action']))} {e(b['item_ref'] or '')} {e(b['point_id'] or '')}"
        f" — <strong>{e(_VIEW_SHEET.get(b['sheet_sync_status'], b['sheet_sync_status'] or '—'))}</strong>"
        for b in baskets
    ]
    return f"""<!DOCTYPE html>
<html lang="th"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>ผลการรับข้อความ — โปรโตไทป์ สสญ.อย.</title>
<style>
body{{font-family:system-ui,"Sarabun","Noto Sans Thai",sans-serif;margin:0;background:#F8FAFC;color:#102A43;line-height:1.6}}
header{{background:#1B365D;color:#fff;padding:14px 16px}} header h1{{font-size:1.1rem;margin:0}}
main{{max-width:640px;margin:0 auto;padding:16px}}
pre{{white-space:pre-wrap;word-break:break-word;background:#fff;border:1px solid #CBD5E1;border-radius:6px;padding:12px;font-family:inherit;margin:0}}
h2{{font-size:1rem;margin:20px 0 6px}} ul{{margin:0;padding-left:20px}} .muted{{color:#52606D}}
footer{{color:#52606D;font-size:.85rem;margin-top:24px}}
</style></head>
<body><header><h1>ผลการรับข้อความ</h1></header>
<main>
<h2>ข้อความที่ส่ง</h2><pre>{e(m['raw_text'] or '')}</pre>
<ul>{''.join(f'<li>{i}</li>' for i in head_items)}</ul>
{section('ข้อเสนอเหตุขัดข้อง', prop_items, 'ไม่มีข้อเสนอจากข้อความนี้')}
{section('ข้อรอซ่อม', repair_items, 'ไม่มีข้อรอซ่อมจากข้อความนี้')}
{section('ตะกร้าส่งแอปแขวง', basket_items, 'ยังไม่มีรายการเข้าตะกร้า')}
<footer>โปรโตไทป์ สสญ.อย. — หน้านี้แสดงเฉพาะข้อความนี้</footer>
</main></body></html>"""


def _process_line_webhook_events(
    target_ctx: AppContext,
    events: list[dict[str, Any]],
    *,
    force_can_ask: bool | None = None,
) -> dict[str, Any]:
    """ประมวลผล events จาก LINE webhook (ใช้ร่วมกันทั้งเว็บจริง โปรโตไทป์ และตัวจำลอง)"""
    stored = 0
    unsent = 0
    outbox: list[tuple[str | None, list[dict[str, Any]], str | None]] = []
    use_flex = target_ctx.use_flex or os.environ.get("LINE_USE_FLEX_SUMMARY", "").strip() == "1"
    can_ask = target_ctx.can_ask_back() if force_can_ask is None else force_can_ask
    with target_ctx.lock:
        conn = target_ctx.connect()
        try:
            known_k = _known_khaengs(conn)
            for ev in events:
                ev_type = ev.get("type")
                ev_id = ev.get("webhookEventId")
                src = ev.get("source") or {}
                group_id = src.get("groupId")
                user_id = src.get("userId")
                ts_ms = ev.get("timestamp")
                if isinstance(ts_ms, (int, float)):
                    recv_iso = dt.datetime.fromtimestamp(ts_ms / 1000.0, tz=TZ_BKK).isoformat(timespec="seconds")
                else:
                    recv_iso = now_iso()

                expire_line_asks(conn, recv_iso)
                reply_token = ev.get("replyToken")
                push_to = group_id or user_id

                def _reply_of(res: dict[str, Any]) -> dict[str, Any]:
                    """การ์ดสรุปตอนครบ: เติมปุ่มลิงก์ไปหน้าดูผลของข้อความนั้น (ถ้าตั้งที่อยู่เว็บไว้)"""
                    if res.get("done") and res.get("line_message_id"):
                        url = target_ctx.message_view_url(conn, int(res["line_message_id"]))
                        if url:
                            return lp.add_view_button(res["message"], url)
                    return res["message"]

                def _seen_before(event_id: str | None) -> bool:
                    if not event_id:
                        return False
                    if conn.execute("SELECT 1 FROM line_event_seen WHERE webhook_event_id = ?", (event_id,)).fetchone():
                        return True
                    conn.execute("INSERT INTO line_event_seen (webhook_event_id, seen_at) VALUES (?, ?)", (event_id, recv_iso))
                    return False

                if ev_type == "postback":
                    if _seen_before(ev_id):
                        continue
                    pb = handle_line_postback(
                        conn, str((ev.get("postback") or {}).get("data") or ""), user_id, recv_iso, use_flex=use_flex
                    )
                    if pb:
                        outbox.append((reply_token, [_reply_of(pb)], push_to))
                    continue

                if ev_type == "message":
                    msg = ev.get("message") or {}
                    if msg.get("type") != "text":
                        continue
                    text = str(msg.get("text") or "")

                    if lp.is_pattern_message(text):
                        if ev_id and conn.execute("SELECT 1 FROM line_message WHERE webhook_event_id = ?", (ev_id,)).fetchone():
                            continue
                        reports = _read_pattern_parts(text, known_k)
                        report = reports[0]
                        eff_k, k_status, k_note = resolve_khaeng_for_incoming(conn, report.get("khaeng_text"), user_id)
                        before_live = (k_status == "resolved") and is_before_live_since(conn, eff_k, recv_iso)
                        if before_live:
                            k_note = "รับเข้าก่อนวันเริ่มขึ้นเว็บของแขวง (ไม่สร้างข้อเสนอ)"
                        cur_pat = conn.execute(
                            """
                            INSERT INTO line_message (
                                webhook_event_id, line_message_id, group_id,
                                sender_user_id, sender_display_name, message_kind,
                                raw_text, received_at, is_edited, is_unsent, raw_webhook_json,
                                khaeng_name, khaeng_status, khaeng_note
                            ) VALUES (?, ?, ?, ?, NULL, 'incident', ?, ?, 0, 0, ?, ?, ?, ?)
                            """,
                            (ev_id, msg.get("id"), group_id, user_id, text, recv_iso,
                             json.dumps(ev, ensure_ascii=False), eff_k, k_status, k_note),
                        )
                        stored += 1
                        if not before_live:
                            # หลายเรื่องในข้อความเดียว ถามกลับทีละเรื่องไม่ได้ เรื่องที่ไม่ครบจึงให้คนแขวงตรวจ
                            replies = []
                            for i, part in enumerate(reports, start=1):
                                res = _advance_ask(
                                    conn, ask_id=None, line_message_id=int(cur_pat.lastrowid), report=part,
                                    group_id=group_id, sender_user_id=user_id, received_at=recv_iso,
                                    can_ask=can_ask and len(reports) == 1, use_flex=use_flex,
                                )
                                if res["message"]:
                                    replies.append(_reply_of(res))
                                elif can_ask:
                                    replies.append({"type": "text", "text": f"เรื่องที่ {i} ในข้อความนี้ข้อมูลไม่ครบ ส่งให้คนแขวงตรวจแล้ว"})
                            if len(replies) > 5:
                                replies = [*replies[:4], {"type": "text", "text": f"และอีก {len(replies) - 4} เรื่อง ดูผลในเว็บ"}]
                            if replies:
                                outbox.append((reply_token, replies, push_to))
                        continue

                    ask_row = _active_ask(conn, group_id, user_id, recv_iso)
                    followup = lp.parse_followup(text, known_k) if ask_row else None
                    if ask_row and followup:
                        if _seen_before(ev_id):
                            continue
                        res = _advance_ask(
                            conn, ask_id=int(ask_row["id"]), line_message_id=int(ask_row["line_message_id"]),
                            report=lp.merge_followup(_safe_json_loads(ask_row["report_json"]) or {}, followup),
                            group_id=group_id, sender_user_id=user_id, received_at=recv_iso,
                            use_flex=use_flex,
                        )
                        outbox.append((reply_token, [_reply_of(res)], push_to))
                        continue

                    kind = classify_line_text(text)
                    if kind == "other":
                        continue
                    if ev_id and conn.execute("SELECT 1 FROM line_message WHERE webhook_event_id = ?", (ev_id,)).fetchone():
                        continue
                    detected_k, _found_k = plr.detect_khaeng_in_text(text, known_k)
                    eff_k, k_status, k_note = resolve_khaeng_for_incoming(conn, detected_k, user_id)
                    before_live = (k_status == "resolved") and is_before_live_since(conn, eff_k, recv_iso)
                    if before_live:
                        k_note = "รับเข้าก่อนวันเริ่มขึ้นเว็บของแขวง (ไม่สร้างข้อเสนอ)"

                    cur_msg = conn.execute(
                        """
                        INSERT INTO line_message (
                            webhook_event_id, line_message_id, group_id,
                            sender_user_id, sender_display_name, message_kind,
                            raw_text, received_at, is_edited, is_unsent, raw_webhook_json,
                            khaeng_name, khaeng_status, khaeng_note
                        ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, 0, 0, ?, ?, ?, ?)
                        """,
                        (
                            ev_id, msg.get("id"), group_id, user_id, kind, text, recv_iso,
                            json.dumps(ev, ensure_ascii=False), eff_k, k_status, k_note,
                        ),
                    )
                    if k_status == "resolved" and eff_k and not before_live:
                        if kind == "daily_report":
                            ingest_daily_report_into_db(
                                conn, cur_msg.lastrowid, text, khaeng_name=eff_k, received_at=recv_iso, auto_apply=True
                            )
                        elif kind == "incident":
                            ingest_incident_text_into_db(
                                conn, cur_msg.lastrowid, text, khaeng_name=eff_k, received_at=recv_iso
                            )
                    stored += 1

                elif ev_type == "unsend":
                    unsend_obj = ev.get("unsend") or {}
                    mid = unsend_obj.get("messageId")
                    if mid:
                        conn.execute(
                            "UPDATE line_ask SET status = 'cancelled', updated_at = ? WHERE status = 'asking' AND line_message_id IN (SELECT id FROM line_message WHERE line_message_id = ?)",
                            (recv_iso, str(mid)),
                        )
                        withdraw_line_repair_items(conn, str(mid))
                        u_res = apply_line_unsend(conn, target_ctx.images_dir, str(mid), recv_iso)
                        if u_res["messages_matched"] or u_res["images_matched"]:
                            unsent += 1
            target_ctx.commit_and_export(conn)
        finally:
            conn.close()

    return {"stored": stored, "unsent": unsent, "outbox": outbox}


def make_handler(ctx: AppContext) -> type[BaseHTTPRequestHandler]:
    class DemoHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # ป้องกัน log พังบน Windows console ถ้ามีข้อความภาษาไทย
            sys.stderr.write(f"[HTTP] {self.address_string()} - {format % args}\n")

        def send_json(self, status: int, payload: Any, extra_headers: list[tuple[str, str]] | None = None) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra_headers or []):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def send_file(self, file_path: pathlib.Path) -> None:
            if not file_path.is_file():
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบไฟล์ที่ร้องขอ"})
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            if file_path.suffix == ".html":
                mime = "text/html; charset=utf-8"
            elif file_path.suffix == ".js":
                mime = "application/javascript; charset=utf-8"
            elif file_path.suffix == ".json":
                mime = "application/json; charset=utf-8"
            elif not mime:
                mime = "application/octet-stream"
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            if file_path.suffix in (".html", ".js"):
                self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def read_raw_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or "0")
            return self.rfile.read(length) if length > 0 else b""

        def read_json_body(self) -> tuple[dict[str, Any] | None, bytes]:
            raw = self.read_raw_body()
            if not raw:
                return {}, raw
            try:
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else None, raw
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None, raw

        def _session_token(self) -> str | None:
            raw_cookie = self.headers.get("Cookie", "")
            if not raw_cookie:
                return None
            jar = SimpleCookie()
            try:
                jar.load(raw_cookie)
            except Exception:
                return None
            morsel = jar.get(SESSION_COOKIE_NAME)
            return morsel.value.strip() if morsel and morsel.value else None

        def _current_session(self, conn: sqlite3.Connection) -> dict[str, Any] | None:
            token = self._session_token()
            if not token:
                return None
            row = conn.execute(
                """
                SELECT s.token, s.account_id, s.expires_at,
                       a.username, a.role, a.khaeng, a.display_name
                FROM user_session s
                JOIN account a ON a.id = s.account_id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
            if not row:
                return None
            exp = parse_iso_datetime(row["expires_at"])
            if exp and dt.datetime.now(TZ_BKK) >= exp:
                conn.execute("DELETE FROM user_session WHERE token = ?", (token,))
                conn.commit()
                return None
            return {
                "token": row["token"],
                "account_id": row["account_id"],
                "username": row["username"],
                "role": row["role"],
                "khaeng": row["khaeng"],
                "display_name": row["display_name"],
            }

        def _require_auth(self, conn: sqlite3.Connection) -> dict[str, Any] | None:
            sess = self._current_session(conn)
            if not sess:
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "กรุณาเข้าสู่ระบบก่อนใช้งาน"})
                return None
            return sess

        def _extract_recorder(
            self,
            data: dict[str, Any],
            keys: tuple[str, ...] = ("recorder_name", "actor", "reviewed_by", "confirmed_by"),
        ) -> str:
            for k in keys:
                val = str(data.get(k) or "").strip()
                if val:
                    return val
            return ""

        def _require_khaeng_writer(
            self,
            conn: sqlite3.Connection,
            data: dict[str, Any],
            *,
            target_khaeng: str | None = None,
            recorder_keys: tuple[str, ...] = ("recorder_name", "actor", "reviewed_by", "confirmed_by"),
        ) -> tuple[dict[str, Any], str] | None:
            sess = self._require_auth(conn)
            if not sess:
                return None
            if sess["role"] == "admin":
                # บัญชีผู้ดูแลระบบแก้ได้ทุกแขวง: ใช้แขวงของสิ่งที่แก้ ถ้าคำสั่งไม่ชี้เครื่องกั้นต้องบอก acting_khaeng
                acting = target_khaeng or str(data.get("acting_khaeng") or "").strip()
                writable = {
                    r[0]
                    for r in conn.execute("SELECT khaeng FROM account WHERE role = 'khaeng' AND khaeng IS NOT NULL").fetchall()
                }
                if acting not in writable:
                    self.send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "บัญชีผู้ดูแลระบบต้องเลือกแขวงที่จะทำแทนก่อนบันทึก (acting_khaeng)"},
                    )
                    return None
                sess = {**sess, "khaeng": acting}
            elif sess["role"] != "khaeng" or not sess["khaeng"]:
                self.send_json(HTTPStatus.FORBIDDEN, {"error": "บัญชีฝ่าย สส. ดูอย่างเดียว ไม่สามารถบันทึกข้อมูลได้"})
                return None
            recorder = self._extract_recorder(data, keys=recorder_keys)
            if not recorder:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาระบุชื่อผู้บันทึกก่อนบันทึก"})
                return None
            if target_khaeng is not None and target_khaeng != sess["khaeng"]:
                self.send_json(HTTPStatus.FORBIDDEN, {"error": "ไม่มีสิทธิ์แก้ไขข้อมูลของแขวงอื่น"})
                return None
            return sess, recorder

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/api/health":
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        counts = {
                            "unit_ton": conn.execute("SELECT COUNT(*) FROM unit_ton").fetchone()[0],
                            "gate": conn.execute("SELECT COUNT(*) FROM gate WHERE is_active = 1").fetchone()[0],
                            "open_faults": conn.execute("SELECT COUNT(*) FROM fault WHERE cancel_telegram IS NULL").fetchone()[0],
                            "pending_proposals": conn.execute("SELECT COUNT(*) FROM proposal WHERE status = 'pending'").fetchone()[0],
                        }
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.OK, {"ok": True, "counts": counts})
                return

            if path == "/api/auth/me":
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        sess = self._current_session(conn)
                        accounts = list_public_accounts(conn)
                    finally:
                        conn.close()
                if not sess:
                    self.send_json(HTTPStatus.OK, {"authenticated": False, "accounts": accounts})
                    return
                pub = {k: sess[k] for k in ("username", "role", "khaeng", "display_name")}
                self.send_json(HTTPStatus.OK, {"authenticated": True, "account": pub, "accounts": accounts})
                return

            if path == "/api/bootstrap":
                ctx.maybe_cleanup_expired_images()
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        sess = self._require_auth(conn)
                        if not sess:
                            return
                        pub_acc = {k: sess[k] for k in ("username", "role", "khaeng", "display_name")}
                        payload = build_bootstrap_payload(conn, account=pub_acc)
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.OK, payload)
                return

            m_img_file = re.fullmatch(r"/api/line-images/(\d+)/file", path)
            if m_img_file:
                self._handle_get_line_image_file(int(m_img_file.group(1)))
                return

            if path == "/api/gates":
                include_retired = qs.get("include_retired", ["0"])[0] == "1"
                q_khaeng = (qs.get("khaeng", [""])[0] or "").strip()
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        if not self._require_auth(conn):
                            return
                        sql = "SELECT * FROM gate"
                        conds: list[str] = []
                        params: list[Any] = []
                        if not include_retired:
                            conds.append("is_active = 1")
                        if q_khaeng:
                            conds.append("khaeng = ?")
                            params.append(q_khaeng)
                        if conds:
                            sql += " WHERE " + " AND ".join(conds)
                        sql += " ORDER BY khaeng, seq, id"
                        gates = rows_to_dicts(conn.execute(sql, params).fetchall())
                        faults = rows_to_dicts(conn.execute("SELECT * FROM fault ORDER BY id").fetchall())
                    finally:
                        conn.close()
                repeat_map = compute_repeat_faults(faults)
                q_text = (qs.get("q", [""])[0] or "").strip()
                q_status = (qs.get("status", [""])[0] or "").strip()
                out = []
                for g in gates:
                    if q_status and g["gate_status"] != q_status:
                        continue
                    if q_text and q_text not in g["km"] and q_text not in g["between_stations"] and q_text not in g["ton"]:
                        continue
                    rep = repeat_map.get(g["id"], {"is_repeat_fault": False, "count_in_30_days": 0})
                    g["is_repeat_fault"] = rep["is_repeat_fault"]
                    g["fault_count_in_30_days"] = rep["count_in_30_days"]
                    out.append(g)
                self.send_json(HTTPStatus.OK, {"gates": out})
                return

            m_gate = re.fullmatch(r"/api/gates/(\d+)", path)
            if m_gate:
                gid = int(m_gate.group(1))
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        if not self._require_auth(conn):
                            return
                        g_row = conn.execute("SELECT * FROM gate WHERE id = ?", (gid,)).fetchone()
                        if not g_row:
                            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเครื่องกั้นที่ระบุ"})
                            return
                        faults = rows_to_dicts(conn.execute("SELECT * FROM fault WHERE gate_id = ? ORDER BY reported_at DESC, id DESC", (gid,)).fetchall())
                        for f in faults:
                            f["progress"] = rows_to_dicts(conn.execute("SELECT * FROM fault_progress WHERE fault_id = ? ORDER BY id", (f["id"],)).fetchall())
                        history = rows_to_dicts(conn.execute("SELECT * FROM registry_history WHERE gate_id = ? ORDER BY id DESC", (gid,)).fetchall())
                        pending_flags = rows_to_dicts(
                            conn.execute("SELECT * FROM gate_pending_flag WHERE gate_id = ? AND status = 'pending' ORDER BY question_code, id", (gid,)).fetchall()
                        )
                    finally:
                        conn.close()
                rep = compute_repeat_faults(faults).get(gid, {"is_repeat_fault": False, "count_in_30_days": 0})
                gate_dict = dict(g_row)
                gate_dict["is_repeat_fault"] = rep["is_repeat_fault"]
                gate_dict["fault_count_in_30_days"] = rep["count_in_30_days"]
                gate_dict["pending_flags"] = pending_flags
                self.send_json(HTTPStatus.OK, {"gate": gate_dict, "faults": faults, "registry_history": history, "pending_flags": pending_flags})
                return

            if path == "/api/faults":
                open_only = qs.get("open_only", ["0"])[0] == "1"
                sql = "SELECT f.*, g.km, g.khaeng, g.between_stations, g.ton, g.gate_type, g.double_track FROM fault f JOIN gate g ON g.id = f.gate_id"
                if open_only:
                    sql += " WHERE f.cancel_telegram IS NULL"
                sql += " ORDER BY f.reported_at ASC, f.id ASC"
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        if not self._require_auth(conn):
                            return
                        faults = rows_to_dicts(conn.execute(sql).fetchall())
                        for f in faults:
                            f["progress"] = rows_to_dicts(conn.execute("SELECT * FROM fault_progress WHERE fault_id = ? ORDER BY id", (f["id"],)).fetchall())
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.OK, {"faults": faults})
                return

            if path == "/api/proposals":
                status_filter = (qs.get("status", [""])[0] or "").strip()
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        if not self._require_auth(conn):
                            return
                        if status_filter:
                            rows = rows_to_dicts(conn.execute("SELECT * FROM proposal WHERE status = ? ORDER BY id", (status_filter,)).fetchall())
                        else:
                            rows = rows_to_dicts(conn.execute("SELECT * FROM proposal ORDER BY id").fetchall())
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.OK, {"proposals": rows})
                return

            # ไฟล์นิ่ง: เปิดเฉพาะที่หน้าเว็บใช้จริง และต้องไม่หลุดออกนอกโฟลเดอร์ที่อนุญาต (กัน ..)
            if path in ("/", "/index.html"):
                self.send_file(ctx.root / "prototype" / "index.html")
                return
            if path == "/data.js":
                self.send_file(ctx.root / "prototype" / "data.js")
                return
            if path == "/docs/data-flow.html":
                self.send_file(ctx.root / "docs" / "data-flow.html")
                return
            if path.startswith("/proto/m/"):
                # หน้าดูผลรายข้อความจากปุ่มในการ์ด LINE: ไม่ต้องล็อกอิน แต่ต้องมีรหัสลงนามที่ถูกต้อง
                page = _render_message_view(ctx.get_proto_ctx(allow_without_secret=True), path[len("/proto/m/"):])
                body = (page or "<!DOCTYPE html><meta charset=utf-8><title>ไม่พบ</title><p>ไม่พบข้อความ หรือลิงก์ไม่ถูกต้อง</p>").encode("utf-8")
                self.send_response(HTTPStatus.OK if page else HTTPStatus.NOT_FOUND)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Robots-Tag", "noindex, nofollow")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/proto":
                if not self._require_local_or_auth():
                    return
                self.send_file(ctx.root / "docs" / "merge-scope" / "proto-viewer.html")
                return
            if path == "/api/proto/state":
                if not self._require_local_or_auth():
                    return
                p_ctx = ctx.get_proto_ctx(allow_without_secret=True)
                self.send_json(HTTPStatus.OK, _build_proto_state(p_ctx))
                return
            for prefix in ("prototype", "design/assets"):
                if path.startswith(f"/{prefix}/") and chr(0) not in path:
                    base = (ctx.root / prefix).resolve()
                    target = (base / path[len(prefix) + 2 :]).resolve()
                    if base in target.parents:
                        self.send_file(target)
                        return

            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเส้นทางที่ร้องขอ"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/webhook/line":
                if qs.get("proto") == ["1"]:
                    p_ctx = ctx.get_proto_ctx()
                    if p_ctx is None:
                        self.send_json(
                            HTTPStatus.SERVICE_UNAVAILABLE,
                            {"error": "ยังไม่ได้ตั้งค่า LINE_PROTO_CHANNEL_SECRET สำหรับโปรโตไทป์"},
                        )
                        return
                    self._handle_line_webhook_for(p_ctx)
                    return
                self._handle_line_webhook_for(ctx)
                return

            if path == "/webhook/line-proto":
                p_ctx = ctx.get_proto_ctx()
                if p_ctx is None:
                    self.send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": "ยังไม่ได้ตั้งค่า LINE_PROTO_CHANNEL_SECRET สำหรับโปรโตไทป์"},
                    )
                    return
                self._handle_line_webhook_for(p_ctx)
                return

            data, _ = self.read_json_body()
            if data is None:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "รูปแบบ JSON ไม่ถูกต้อง"})
                return

            if path == "/api/proto/simulate":
                if not self._require_local_or_auth():
                    return
                self._handle_proto_simulate(data)
                return

            m_proto_rev = re.fullmatch(r"/api/proto/proposals/(\d+)/review", path)
            if m_proto_rev:
                if not self._require_local_or_auth():
                    return
                self._handle_proto_review(int(m_proto_rev.group(1)), data)
                return

            if path == "/api/proto/auto-apply":
                if not self._require_local_or_auth():
                    return
                p_ctx = ctx.get_proto_ctx(allow_without_secret=True)
                with p_ctx.lock:
                    conn = p_ctx.connect()
                    try:
                        _set_auto_apply(conn, "อยุธยา", data.get("enabled"), actor="ผู้ทดสอบโปรโตไทป์", account_username="proto-viewer")
                        p_ctx.commit_and_export(conn)
                    except _ApiError as exc:
                        self.send_json(exc.status, {"error": exc.message})
                        return
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.OK, {"ok": True, "state": _build_proto_state(p_ctx)})
                return

            if path == "/api/proto/basket/sync":
                if not self._require_local_or_auth():
                    return
                p_ctx = ctx.get_proto_ctx(allow_without_secret=True)
                p_ctx.schedule_basket_sync()
                self.send_json(
                    HTTPStatus.OK,
                    {"ok": True, "webhook_configured": bool(p_ctx.get_basket_webhook_url())},
                )
                return

            if path == "/api/proto/reset":
                if not self._require_local_or_auth():
                    return
                p_ctx = ctx.get_proto_ctx(allow_without_secret=True)
                with p_ctx.lock:
                    summary = bap.init_ayutthaya_proto_db(p_ctx.db_path)
                self.send_json(HTTPStatus.OK, {"ok": True, "summary": summary, "state": _build_proto_state(p_ctx)})
                return

            if path == "/api/auth/login":
                self._handle_login(data)
                return

            if path == "/api/auth/logout":
                self._handle_logout()
                return

            if path == "/api/reset":
                if not ctx.allow_reset:
                    self.send_json(HTTPStatus.FORBIDDEN, {"error": "ปิดคำสั่งรีเซ็ตฐานข้อมูลบนเว็บจริงแล้ว"})
                    return
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        if not self._require_auth(conn):
                            return
                    finally:
                        conn.close()
                summary = ctx.reset_db()
                self.send_json(HTTPStatus.OK, {"ok": True, "summary": {k: v for k, v in summary.items() if k != "proposals"}})
                return

            if path == "/api/faults":
                self._handle_create_fault(data)
                return

            m_prog = re.fullmatch(r"/api/faults/(\d+)/progress", path)
            if m_prog:
                self._handle_add_progress(int(m_prog.group(1)), data)
                return

            m_close = re.fullmatch(r"/api/faults/(\d+)/close", path)
            if m_close:
                self._handle_close_fault(int(m_close.group(1)), data)
                return

            if path == "/api/proposals/confirm-batch":
                self._handle_confirm_proposals_batch(data)
                return

            if path == "/api/proposals/dismiss-batch":
                self._handle_dismiss_proposals_batch(data)
                return

            m_rev = re.fullmatch(r"/api/proposals/(\d+)/review", path)
            if m_rev:
                self._handle_review_proposal(int(m_rev.group(1)), data)
                return

            m_undo = re.fullmatch(r"/api/proposals/(\d+)/undo", path)
            if m_undo:
                self._handle_undo_proposal(int(m_undo.group(1)), data)
                return

            if path == "/api/khaeng-settings/auto-apply":
                self._handle_set_auto_apply(data)
                return

            if path == "/api/initial-confirmations":
                self._handle_initial_confirmation(data)
                return

            if path == "/api/daily-confirmations":
                self._handle_daily_confirmation(data)
                return

            if path == "/api/line-reports":
                self._handle_ingest_line_report(data)
                return

            m_msg_assign = re.fullmatch(r"/api/line-messages/(\d+)/assign-khaeng", path)
            if m_msg_assign:
                self._handle_assign_line_message_khaeng(int(m_msg_assign.group(1)), data)
                return

            m_gate_edit = re.fullmatch(r"/api/gates/(\d+)/edit", path)
            if m_gate_edit:
                self._handle_edit_gate(int(m_gate_edit.group(1)), data)
                return

            m_gate_confirm = re.fullmatch(r"/api/gates/(\d+)/confirm", path)
            if m_gate_confirm:
                self._handle_confirm_gate(int(m_gate_confirm.group(1)), data)
                return

            m_alias = re.fullmatch(r"/api/gate-aliases/(\d+)/(edit|delete)", path)
            if m_alias:
                self._handle_change_gate_alias(int(m_alias.group(1)), m_alias.group(2), data)
                return

            m_gate_react = re.fullmatch(r"/api/gates/(\d+)/propose-reactivate", path)
            if m_gate_react:
                self._handle_propose_reactivate_gate(int(m_gate_react.group(1)), data)
                return

            if path == "/api/registry-answers/import":
                self._handle_import_registry_answers(data)
                return

            if path == "/api/internal/line-images":
                self._handle_internal_ingest_image(data)
                return

            if path == "/api/internal/line-images/unsend":
                self._handle_internal_unsend_image(data)
                return

            m_img_assign = re.fullmatch(r"/api/line-images/(\d+)/assign-khaeng", path)
            if m_img_assign:
                self._handle_assign_line_image_khaeng(int(m_img_assign.group(1)), data)
                return

            m_mark_rep = re.fullmatch(r"/api/line-images/(\d+)/mark-report", path)
            if m_mark_rep:
                self._handle_mark_image_as_report(int(m_mark_rep.group(1)), data)
                return

            m_manual_prop = re.fullmatch(r"/api/line-images/(\d+)/manual-proposal", path)
            if m_manual_prop:
                self._handle_manual_proposal_from_image(int(m_manual_prop.group(1)), data)
                return

            m_attach_fault = re.fullmatch(r"/api/line-images/(\d+)/attach-fault", path)
            if m_attach_fault:
                self._handle_attach_image_to_fault(int(m_attach_fault.group(1)), data)
                return

            if path == "/api/maintenance/cleanup":
                self._handle_maintenance_cleanup()
                return

            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเส้นทางที่ร้องขอ"})

        def _handle_login(self, data: dict[str, Any]) -> None:
            username = str(data.get("username") or "").strip()
            password = str(data.get("password") or "")
            if not username or not password:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาระบุชื่อบัญชีและรหัสผ่าน"})
                return
            ts = now_iso()
            exp = add_hours_iso(ts, SESSION_TTL_HOURS)
            with ctx.lock:
                conn = ctx.connect()
                try:
                    acc = conn.execute("SELECT * FROM account WHERE username = ?", (username,)).fetchone()
                    if not acc:
                        self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "ชื่อบัญชีหรือรหัสผ่านไม่ถูกต้อง"})
                        return
                    if not acc["password_hash"]:
                        self.send_json(HTTPStatus.FORBIDDEN, {"error": "บัญชีนี้ยังไม่ได้ตั้งรหัสผ่าน กรุณาติดต่อผู้ดูแลระบบ"})
                        return
                    if not verify_password(password, acc["password_hash"]):
                        self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "ชื่อบัญชีหรือรหัสผ่านไม่ถูกต้อง"})
                        return
                    token = secrets.token_urlsafe(32)
                    conn.execute(
                        """
                        INSERT INTO user_session (token, account_id, username, role, khaeng, created_at, expires_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (token, acc["id"], acc["username"], acc["role"], acc["khaeng"], ts, exp),
                    )
                    conn.commit()
                    pub = {
                        "username": acc["username"],
                        "role": acc["role"],
                        "khaeng": acc["khaeng"],
                        "display_name": acc["display_name"],
                    }
                finally:
                    conn.close()
            cookie_val = f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_TTL_HOURS * 3600}"
            self.send_json(HTTPStatus.OK, {"ok": True, "account": pub}, extra_headers=[("Set-Cookie", cookie_val)])

        def _handle_logout(self) -> None:
            token = self._session_token()
            if token:
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        conn.execute("DELETE FROM user_session WHERE token = ?", (token,))
                        conn.commit()
                    finally:
                        conn.close()
            cookie_val = f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
            self.send_json(HTTPStatus.OK, {"ok": True}, extra_headers=[("Set-Cookie", cookie_val)])

        def _handle_get_line_image_file(self, image_id: int) -> None:
            with ctx.lock:
                conn = ctx.connect()
                try:
                    if not self._require_auth(conn):
                        return
                    row = conn.execute(
                        "SELECT file_path, mime_type, deleted_at FROM line_image WHERE id = ?",
                        (image_id,),
                    ).fetchone()
                finally:
                    conn.close()
            if not row or row["deleted_at"] or not row["file_path"]:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบรูปภาพที่ร้องขอ"})
                return
            root_resolved = ctx.images_dir.resolve()
            target = (root_resolved / row["file_path"]).resolve()
            if root_resolved not in target.parents or not target.is_file():
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบไฟล์รูปภาพในพื้นที่จัดเก็บ"})
                return
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", row["mime_type"] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=300")
            self.end_headers()
            self.wfile.write(data)

        def _handle_internal_ingest_image(self, data: dict[str, Any]) -> None:
            if not verify_bearer_token(self.headers.get("Authorization"), ctx.get_internal_secret()):
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "สิทธิ์ Bearer ไม่ถูกต้อง"})
                return
            try:
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        res = ingest_line_image_into_db(conn, ctx.images_dir, data)
                        ctx.commit_and_export(conn)
                    finally:
                        conn.close()
            except ValueError as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            status = HTTPStatus.OK if (res.get("duplicate") or res.get("ignored_unsent") or res.get("updated_from_ocr")) else HTTPStatus.CREATED
            self.send_json(status, res)

        def _handle_internal_unsend_image(self, data: dict[str, Any]) -> None:
            if not verify_bearer_token(self.headers.get("Authorization"), ctx.get_internal_secret()):
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "สิทธิ์ Bearer ไม่ถูกต้อง"})
                return
            msg_key = str(data.get("messageId") or "").strip()
            if not msg_key:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาระบุ messageId"})
                return
            with ctx.lock:
                conn = ctx.connect()
                try:
                    res = apply_line_unsend(conn, ctx.images_dir, msg_key, str(data.get("receivedAt") or "").strip() or None)
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, res)

        def _handle_assign_line_message_khaeng(self, msg_id: int, data: dict[str, Any]) -> None:
            bind_sender = bool(data.get("bind_sender"))
            ts = now_iso()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, recorder = auth
                    target_khaeng = sess["khaeng"]
                    msg = conn.execute("SELECT * FROM line_message WHERE id = ?", (msg_id,)).fetchone()
                    if not msg:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบข้อความที่ระบุ"})
                        return
                    if msg["khaeng_status"] == "resolved" and msg["khaeng_name"] and msg["khaeng_name"] != target_khaeng:
                        self.send_json(HTTPStatus.FORBIDDEN, {"error": "ข้อความนี้ถูกระบุเป็นของแขวงอื่นแล้ว"})
                        return
                    conn.execute(
                        "UPDATE line_message SET khaeng_name = ?, khaeng_status = 'resolved', khaeng_note = ? WHERE id = ?",
                        (target_khaeng, f"เลือกแขวงโดย {recorder}", msg_id),
                    )
                    if bind_sender and msg["sender_user_id"]:
                        conn.execute(
                            """
                            INSERT INTO line_sender_binding (sender_user_id, khaeng, bound_by, bound_account, bound_at)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(sender_user_id) DO UPDATE SET
                                khaeng = excluded.khaeng,
                                bound_by = excluded.bound_by,
                                bound_account = excluded.bound_account,
                                bound_at = excluded.bound_at
                            """,
                            (msg["sender_user_id"], target_khaeng, recorder, sess["username"], ts),
                        )
                    created_proposals: list[dict[str, Any]] = []
                    if msg["message_kind"] == "daily_report":
                        res_in = ingest_daily_report_into_db(
                            conn, msg_id, msg["raw_text"], khaeng_name=target_khaeng, received_at=msg["received_at"], auto_apply=True
                        )
                        created_proposals = res_in["created_proposals"]
                    elif msg["message_kind"] == "incident":
                        res_in = ingest_incident_text_into_db(
                            conn, msg_id, msg["raw_text"], khaeng_name=target_khaeng, received_at=msg["received_at"]
                        )
                        created_proposals = res_in["created_proposals"]
                    ctx.commit_and_export(conn)
                    bindings = _sender_bindings_map(conn)
                    updated_msg = _serialize_line_message(
                        conn.execute("SELECT * FROM line_message WHERE id = ?", (msg_id,)).fetchone(),
                        bindings,
                    )
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "line_message": updated_msg, "created_proposals": created_proposals})

        def _handle_assign_line_image_khaeng(self, image_id: int, data: dict[str, Any]) -> None:
            bind_sender = bool(data.get("bind_sender"))
            ts = now_iso()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, recorder = auth
                    target_khaeng = sess["khaeng"]
                    img = conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone()
                    if not img or img["deleted_at"]:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบรูปภาพที่ระบุ"})
                        return
                    if img["khaeng_status"] == "resolved" and img["khaeng_name"] and img["khaeng_name"] != target_khaeng:
                        self.send_json(HTTPStatus.FORBIDDEN, {"error": "รูปภาพนี้ถูกระบุเป็นของแขวงอื่นแล้ว"})
                        return
                    set_id = (img["image_set_id"] or "").strip()
                    if set_id:
                        target_imgs = conn.execute(
                            """
                            SELECT * FROM line_image
                            WHERE image_set_id = ? AND deleted_at IS NULL
                              AND (id = ? OR khaeng_status != 'resolved' OR khaeng_name IS NULL)
                            ORDER BY image_set_index ASC, id ASC
                            """,
                            (set_id, image_id),
                        ).fetchall()
                    else:
                        target_imgs = [img]

                    created_proposals: list[dict[str, Any]] = []
                    assigned_count = 0
                    for ti in target_imgs:
                        if ti["khaeng_status"] == "resolved" and ti["khaeng_name"] and ti["khaeng_name"] != target_khaeng:
                            continue
                        conn.execute(
                            "UPDATE line_image SET khaeng_name = ?, khaeng_status = 'resolved', khaeng_note = ?, triage_status = 'report_ready', expires_at = NULL WHERE id = ?",
                            (target_khaeng, f"เลือกแขวงโดย {recorder}", ti["id"]),
                        )
                        if ti["line_message_id"]:
                            conn.execute(
                                "UPDATE line_message SET khaeng_name = ?, khaeng_status = 'resolved', khaeng_note = ? WHERE id = ?",
                                (target_khaeng, f"เลือกแขวงโดย {recorder}", ti["line_message_id"]),
                            )
                        if bind_sender and ti["sender_user_id"]:
                            conn.execute(
                                """
                                INSERT INTO line_sender_binding (sender_user_id, khaeng, bound_by, bound_account, bound_at)
                                VALUES (?, ?, ?, ?, ?)
                                ON CONFLICT(sender_user_id) DO UPDATE SET
                                    khaeng = excluded.khaeng,
                                    bound_by = excluded.bound_by,
                                    bound_account = excluded.bound_account,
                                    bound_at = excluded.bound_at
                                """,
                                (ti["sender_user_id"], target_khaeng, recorder, sess["username"], ts),
                            )
                        ocr_obj = _parse_ocr_result(ti["ocr_json"])
                        if ocr_obj is not None and not is_before_live_since(conn, target_khaeng, ti["received_at"]):
                            res_prop = _generate_and_store_ocr_proposals(
                                conn,
                                line_message_id=ti["line_message_id"],
                                line_image_id=ti["id"],
                                image_set_id=ti["image_set_id"],
                                ocr_obj=ocr_obj,
                                khaeng_override=target_khaeng,
                                received_at=ti["received_at"],
                            )
                            created_proposals.extend(res_prop["created_proposals"])
                        assigned_count += 1
                    ctx.commit_and_export(conn)
                    bindings = _sender_bindings_map(conn)
                    updated_img = _serialize_line_image(
                        conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone(),
                        bindings,
                    )
                finally:
                    conn.close()
            self.send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "line_image": updated_img,
                    "created_proposals": created_proposals,
                    "assigned_count": assigned_count,
                },
            )

        def _handle_mark_image_as_report(self, image_id: int, data: dict[str, Any]) -> None:
            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, recorder = auth
                    img = conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone()
                    if not img or img["deleted_at"]:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบรูปภาพที่ระบุ"})
                        return
                    if img["khaeng_name"] and img["khaeng_name"] != sess["khaeng"]:
                        self.send_json(HTTPStatus.FORBIDDEN, {"error": "ไม่มีสิทธิ์จัดการรูปของแขวงอื่น"})
                        return
                    target_khaeng = sess["khaeng"]
                    conn.execute(
                        "UPDATE line_image SET image_category = 'daily_report', khaeng_name = ?, khaeng_status = 'resolved', expires_at = NULL WHERE id = ?",
                        (target_khaeng, image_id),
                    )
                    if img["line_message_id"]:
                        conn.execute(
                            "UPDATE line_message SET message_kind = 'daily_report', khaeng_name = ?, khaeng_status = 'resolved' WHERE id = ?",
                            (target_khaeng, img["line_message_id"]),
                        )
                    created_proposals: list[dict[str, Any]] = []
                    has_registry = bool(conn.execute("SELECT 1 FROM gate WHERE khaeng = ? LIMIT 1", (target_khaeng,)).fetchone())
                    ocr_obj = _parse_ocr_result(img["ocr_json"])
                    if ocr_obj is not None and not is_before_live_since(conn, target_khaeng, img["received_at"]):
                        res_prop = _generate_and_store_ocr_proposals(
                            conn,
                            line_message_id=img["line_message_id"],
                            line_image_id=image_id,
                            image_set_id=img["image_set_id"],
                            ocr_obj=ocr_obj,
                            khaeng_override=target_khaeng,
                            auto_apply=bool(data.get("auto_apply", False)),
                            received_at=img["received_at"],
                        )
                        created_proposals = res_prop["created_proposals"]
                        has_registry = bool(res_prop["generated"]["has_registry"])
                    new_triage = "report_ready" if has_registry else "other_district"
                    conn.execute("UPDATE line_image SET triage_status = ? WHERE id = ?", (new_triage, image_id))
                    ctx.commit_and_export(conn)
                    bindings = _sender_bindings_map(conn)
                    updated_img = _serialize_line_image(conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone(), bindings)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "line_image": updated_img, "created_proposals": created_proposals, "has_registry": has_registry})

        def _handle_manual_proposal_from_image(self, image_id: int, data: dict[str, Any]) -> None:
            gate_id = data.get("gate_id")
            if gate_id is not None and not isinstance(gate_id, int):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "gate_id ต้องเป็นตัวเลข"})
                return
            ts = now_iso()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, recorder = auth
                    img = conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone()
                    if not img or img["deleted_at"]:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบรูปภาพที่ระบุ"})
                        return
                    if img["khaeng_name"] and img["khaeng_name"] != sess["khaeng"]:
                        self.send_json(HTTPStatus.FORBIDDEN, {"error": "ไม่มีสิทธิ์จัดการรูปของแขวงอื่น"})
                        return
                    gate_row = conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone() if gate_id else None
                    if gate_id and not gate_row:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเครื่องกั้นที่ระบุ"})
                        return
                    if gate_row and gate_row["khaeng"] != sess["khaeng"]:
                        self.send_json(HTTPStatus.FORBIDDEN, {"error": "ไม่มีสิทธิ์เลือกเครื่องกั้นของแขวงอื่น"})
                        return
                    if gate_row and gate_row["is_active"] == 0:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"error": "เครื่องกั้นนี้มีสถานะ 'ยกเลิกแล้ว' แจ้งเหตุขัดข้องไม่ได้"})
                        return
                    open_fault = (
                        conn.execute("SELECT * FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (gate_id,)).fetchone()
                        if gate_id
                        else None
                    )
                    khaeng = sess["khaeng"]
                    p_kind = "fault_progress" if open_fault else "open_fault"
                    payload: dict[str, Any] = {
                        "km": gate_row["km"] if gate_row else None,
                        "raw_km": str(data.get("raw_km") or (gate_row["km"] if gate_row else "")),
                        "between": gate_row["between_stations"] if gate_row else "",
                        "symptom": str(data.get("symptom") or "ยังไม่ระบุ").strip(),
                        "cause": str(data.get("cause") or "ไม่ทราบสาเหตุ").strip(),
                        "usability": str(data.get("usability") or "ใช้ไม่ได้").strip(),
                        "watchkeeper_status": str(data.get("watchkeeper_status") or "ยังไม่ระบุ").strip(),
                        "repair_status": str(data.get("repair_status") or "รอดำเนินการ").strip(),
                        "report_telegram": plr.telegram_or_none(data.get("report_telegram")) or "—",
                        "related_telegram": plr.telegram_or_none(data.get("report_telegram")),
                        "reported_at": str(data.get("reported_at") or img["report_date"] or img["received_at"][:10]).strip(),
                        "note": str(data.get("note") or "สกัดเพิ่มจากรูปภาพโดยเจ้าหน้าที่").strip(),
                    }
                    line_msg_id = img["line_message_id"]
                    if not line_msg_id:
                        cur_m = conn.execute(
                            """
                            INSERT INTO line_message (
                                webhook_event_id, line_message_id, group_id, sender_user_id,
                                sender_display_name, message_kind, raw_text, received_at, is_edited, is_unsent, raw_webhook_json,
                                khaeng_name, khaeng_status
                            ) VALUES (NULL, ?, NULL, NULL, ?, 'daily_report', '[รูปภาพ]', ?, 0, 0, NULL, ?, 'resolved')
                            """,
                            (img["line_message_key"], recorder, ts, khaeng),
                        )
                        line_msg_id = cur_m.lastrowid
                    cur_p = conn.execute(
                        """
                        INSERT INTO proposal (
                            line_message_id, line_image_id, image_set_id, khaeng_name,
                            source_kind, proposal_kind, registry_change_kind, gate_id, fault_id, raw_km,
                            km_match_status, km_diff_meters, proposed_payload_json, status, account_username
                        ) VALUES (?, ?, ?, ?, 'line', ?, NULL, ?, ?, ?, ?, 0, ?, 'pending', ?)
                        """,
                        (
                            line_msg_id,
                            image_id,
                            img["image_set_id"],
                            khaeng,
                            p_kind,
                            gate_id,
                            open_fault["id"] if open_fault else None,
                            payload["raw_km"],
                            "จับคู่ได้" if gate_id else "กม. ไม่ตรงทะเบียน",
                            json.dumps(payload, ensure_ascii=False),
                            sess["username"],
                        ),
                    )
                    conn.execute(
                        "UPDATE line_image SET image_category = 'daily_report', khaeng_name = ?, khaeng_status = 'resolved', triage_status = 'report_ready', expires_at = NULL, line_message_id = ? WHERE id = ?",
                        (khaeng, line_msg_id, image_id),
                    )
                    ctx.commit_and_export(conn)
                    prop_row = dict(conn.execute("SELECT * FROM proposal WHERE id = ?", (cur_p.lastrowid,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.CREATED, {"ok": True, "proposal": prop_row})

        def _handle_attach_image_to_fault(self, image_id: int, data: dict[str, Any]) -> None:
            fault_id = data.get("fault_id")
            if not isinstance(fault_id, int):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาระบุ fault_id ที่ต้องการผูก"})
                return
            ts = now_iso()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, actor = auth
                    img = conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone()
                    if not img or img["deleted_at"]:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบรูปภาพที่ระบุ"})
                        return
                    f_row = conn.execute(
                        "SELECT f.*, g.khaeng AS gate_khaeng FROM fault f JOIN gate g ON g.id = f.gate_id WHERE f.id = ?",
                        (fault_id,),
                    ).fetchone()
                    if not f_row:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเหตุขัดข้องที่ระบุ"})
                        return
                    if f_row["gate_khaeng"] != sess["khaeng"]:
                        self.send_json(HTTPStatus.FORBIDDEN, {"error": "ไม่มีสิทธิ์ผูกรูปกับเหตุขัดข้องของแขวงอื่น"})
                        return
                    file_url = f"/api/line-images/{image_id}/file"
                    conn.execute(
                        "UPDATE line_image SET attached_fault_id = ?, triage_status = 'attached_to_fault', expires_at = NULL WHERE id = ?",
                        (fault_id, image_id),
                    )
                    if not f_row["photo_path"]:
                        conn.execute(
                            "UPDATE fault SET photo_path = ?, updated_by = ?, updated_at = ?, account_username = ? WHERE id = ?",
                            (file_url, actor, ts, sess["username"], fault_id),
                        )
                    ctx.commit_and_export(conn)
                    bindings = _sender_bindings_map(conn)
                    updated_img = _serialize_line_image(conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone(), bindings)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "line_image": updated_img})

        def _handle_maintenance_cleanup(self) -> None:
            with ctx.lock:
                conn = ctx.connect()
                try:
                    if not self._require_auth(conn):
                        return
                    res = run_image_retention_cleanup(conn, ctx.images_dir)
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, **res})

        def _handle_create_fault(self, data: dict[str, Any]) -> None:
            gate_id = data.get("gate_id")
            if not isinstance(gate_id, int):
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        if not self._require_khaeng_writer(conn, data):
                            return
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาเลือกเครื่องกั้นจากทะเบียน (gate_id)"})
                return
            # ไม่มีเลขโทรเลขก็แจ้งได้ แต่คนต้องบอกเองว่ายังไม่มี ไม่ใช่ลืมกรอก
            pending_tel = data.get("telegram_pending") is True
            report_tel = None if pending_tel else plr.telegram_or_none(data.get("report_telegram"))
            required = ("reported_at", "symptom", "cause", "usability", "watchkeeper_status", "repair_status")
            missing = [k for k in required if not str(data.get(k) or "").strip()]
            if not report_tel and not pending_tel:
                missing.insert(0, "report_telegram (ถ้ายังไม่มีเลข ให้เลือก \"ยังไม่มีเลขโทรเลข\")")
            if missing:
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        if not self._require_khaeng_writer(conn, data):
                            return
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": f"กรุณากรอกข้อมูลให้ครบ: {', '.join(missing)}"})
                return

            reported_iso = parse_date_to_iso(data["reported_at"]) or str(data["reported_at"]).strip()
            try:
                reported_time = parse_time_hhmm(data.get("reported_time"))
            except ValueError as e:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return
            ts = now_iso()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    gate = conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone()
                    if not gate:
                        auth_chk = self._require_khaeng_writer(conn, data)
                        if auth_chk:
                            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเครื่องกั้นในทะเบียน"})
                        return
                    auth = self._require_khaeng_writer(conn, data, target_khaeng=gate["khaeng"])
                    if not auth:
                        return
                    sess, actor = auth
                    if gate["is_active"] == 0:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"error": "เครื่องกั้นนี้มีสถานะ 'ยกเลิกแล้ว' แจ้งเหตุขัดข้องไม่ได้"})
                        return
                    existing = conn.execute("SELECT id, report_telegram FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (gate_id,)).fetchone()
                    if existing:
                        self.send_json(
                            HTTPStatus.CONFLICT,
                            {
                                "error": f"เครื่องกั้น กม.{gate['km']} มีเหตุขัดข้องเปิดค้างอยู่แล้ว ({plr.telegram_or_none(existing['report_telegram']) or 'รอโทรเลข'}) กรุณาบันทึกเป็นความคืบหน้าของเหตุเดิม",
                                "existing_fault_id": existing["id"],
                            },
                        )
                        return
                    cur = conn.execute(
                        """
                        INSERT INTO fault (
                            gate_id, report_telegram, reported_at, reported_time, symptom, symptom_detail,
                            cause, usability, watchkeeper_status, repair_status,
                            photo_path, police_report_no, damage_party,
                            source_channel, created_by, created_at, updated_by, updated_at, account_username, reported_at_from
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'web', ?, ?, ?, ?, ?, 'web')
                        """,
                        (
                            gate_id,
                            report_tel,
                            reported_iso,
                            reported_time,
                            str(data["symptom"]).strip(),
                            data.get("symptom_detail"),
                            str(data["cause"]).strip(),
                            str(data["usability"]).strip(),
                            str(data["watchkeeper_status"]).strip(),
                            str(data["repair_status"]).strip(),
                            data.get("photo_path"),
                            data.get("police_report_no"),
                            data.get("damage_party"),
                            actor,
                            ts,
                            actor,
                            ts,
                            sess["username"],
                        ),
                    )
                    fid = cur.lastrowid
                    conn.execute(
                        """
                        INSERT INTO fault_progress (
                            fault_id, repair_status, usability, watchkeeper_status,
                            related_telegram, note, source_channel, recorded_by, recorded_at, account_username
                        ) VALUES (?, ?, ?, ?, ?, ?, 'web', ?, ?, ?)
                        """,
                        (
                            fid,
                            str(data["repair_status"]).strip(),
                            str(data["usability"]).strip(),
                            str(data["watchkeeper_status"]).strip(),
                            report_tel,
                            data.get("note") or "เปิดเหตุขัดข้องจากหน้าเว็บ",
                            actor,
                            ts,
                            sess["username"],
                        ),
                    )
                    conn.execute("UPDATE gate SET gate_status = 'ชำรุด', updated_at = ? WHERE id = ?", (ts, gate_id))
                    _enqueue_fault_basket(
                        conn,
                        action="open",
                        fault_id=int(fid),
                        khaeng=gate["khaeng"],
                        gate_id=gate_id,
                        created_at=ts,
                        note_override=data.get("note"),
                    )
                    ctx.commit_and_export(conn)
                    fault = dict(conn.execute("SELECT * FROM fault WHERE id = ?", (fid,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.CREATED, {"fault": fault})

        def _handle_add_progress(self, fault_id: int, data: dict[str, Any]) -> None:
            ts = now_iso()
            # เลขโทรเลขแจ้งที่ตามมาทีหลัง เติมได้เฉพาะเหตุที่ยังไม่มีเลข
            typed_tel, typed_date = (str(data.get(k) or "").strip() for k in ("report_telegram", "report_telegram_date"))
            report_tel, tel_date = plr.telegram_or_none(typed_tel), parse_date_to_iso(typed_date)
            bad = (
                "เลขโทรเลขแจ้งขัดข้องต้องเป็นเลขจริง ถ้ายังไม่มีให้เว้นว่าง" if typed_tel and not report_tel
                else "อ่านวันที่ในโทรเลขไม่ออก" if typed_date and not tel_date else ""
            )
            related_tel = plr.telegram_or_none(data.get("related_telegram")) or report_tel
            with ctx.lock:
                conn = ctx.connect()
                try:
                    f = conn.execute(
                        "SELECT f.*, g.khaeng AS gate_khaeng FROM fault f JOIN gate g ON g.id = f.gate_id WHERE f.id = ?",
                        (fault_id,),
                    ).fetchone()
                    if not f:
                        auth_chk = self._require_khaeng_writer(conn, data)
                        if auth_chk:
                            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเหตุขัดข้องที่ระบุ"})
                        return
                    auth = self._require_khaeng_writer(conn, data, target_khaeng=f["gate_khaeng"])
                    if not auth:
                        return
                    sess, actor = auth
                    if f["cancel_telegram"] is not None:
                        self.send_json(HTTPStatus.CONFLICT, {"error": "เหตุขัดข้องนี้ปิดงานแล้ว"})
                        return
                    if bad:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"error": bad})
                        return
                    if report_tel and plr.is_telegram_number(f["report_telegram"]):
                        self.send_json(HTTPStatus.CONFLICT, {"error": f"เหตุนี้มีโทรเลขแจ้งขัดข้องแล้ว ({f['report_telegram']})"})
                        return
                    repair_status = str(data.get("repair_status") or f["repair_status"]).strip()
                    usability = str(data.get("usability") or f["usability"]).strip()
                    watchkeeper = str(data.get("watchkeeper_status") or f["watchkeeper_status"]).strip()
                    police_no = data.get("police_report_no", f["police_report_no"])
                    damage_party = data.get("damage_party", f["damage_party"])

                    conn.execute(
                        """
                        INSERT INTO fault_progress (
                            fault_id, repair_status, usability, watchkeeper_status,
                            related_telegram, note, source_channel, recorded_by, recorded_at, account_username
                        ) VALUES (?, ?, ?, ?, ?, ?, 'web', ?, ?, ?)
                        """,
                        (
                            fault_id,
                            repair_status,
                            usability,
                            watchkeeper,
                            related_tel,
                            data.get("note"),
                            actor,
                            ts,
                            sess["username"],
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE fault
                        SET repair_status = ?, usability = ?, watchkeeper_status = ?,
                            police_report_no = ?, damage_party = ?, updated_by = ?, updated_at = ?, account_username = ?, auto_applied = 0
                        WHERE id = ?
                        """,
                        (repair_status, usability, watchkeeper, police_no, damage_party, actor, ts, sess["username"], fault_id),
                    )
                    if report_tel:
                        conn.execute("UPDATE fault SET report_telegram = ? WHERE id = ?", (report_tel, fault_id))
                        if tel_date:
                            _move_reported_day(conn, fault_id, tel_date, "telegram")
                    _enqueue_fault_basket(
                        conn,
                        action="progress",
                        fault_id=fault_id,
                        khaeng=f["gate_khaeng"],
                        gate_id=f["gate_id"],
                        created_at=ts,
                        note_override=data.get("note"),
                        tg_override=related_tel,
                    )
                    ctx.commit_and_export(conn)
                    updated = dict(conn.execute("SELECT * FROM fault WHERE id = ?", (fault_id,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"fault": updated})

        def _handle_close_fault(self, fault_id: int, data: dict[str, Any]) -> None:
            # ปิดได้แม้ข้อมูลไม่ครบ เมื่อคนเห็นแล้วว่าขาดอะไรและเลือกปิดต่อ วันที่ใช้ได้ยังต้องมีเสมอ
            cancel_tel = plr.telegram_or_none(data.get("cancel_telegram"))
            repair_detail = str(data.get("repair_detail") or "").strip()
            missing = [k for k, v in (
                ("cancel_telegram", cancel_tel), ("cancelled_at", str(data.get("cancelled_at") or "").strip()), ("repair_detail", repair_detail),
            ) if not v]
            if missing and (data.get("allow_incomplete") is not True or "cancelled_at" in missing):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": f"กรุณากรอกข้อมูลปิดงานให้ครบ: {', '.join(missing)}"})
                return
            cancelled_iso = parse_date_to_iso(data["cancelled_at"]) or str(data["cancelled_at"]).strip()
            try:
                cancelled_time = parse_time_hhmm(data.get("cancelled_time"))
            except ValueError as e:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
                return
            ts = now_iso()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    f = conn.execute(
                        "SELECT f.*, g.khaeng AS gate_khaeng FROM fault f JOIN gate g ON g.id = f.gate_id WHERE f.id = ?",
                        (fault_id,),
                    ).fetchone()
                    if not f:
                        auth_chk = self._require_khaeng_writer(conn, data)
                        if auth_chk:
                            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเหตุขัดข้องที่ระบุ"})
                        return
                    auth = self._require_khaeng_writer(conn, data, target_khaeng=f["gate_khaeng"])
                    if not auth:
                        return
                    sess, actor = auth
                    if f["cancel_telegram"] is not None:
                        self.send_json(HTTPStatus.CONFLICT, {"error": "เหตุขัดข้องนี้ปิดงานไปแล้ว"})
                        return
                    rep_iso = parse_date_to_iso(f["reported_at"])
                    can_iso_chk = parse_date_to_iso(cancelled_iso)
                    if rep_iso and can_iso_chk and can_iso_chk < rep_iso:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"error": "วันที่ยกเลิกขัดข้องต้องไม่ก่อนวันที่แจ้งขัดข้อง"})
                        return
                    if rep_iso and rep_iso == can_iso_chk and cancelled_time and f["reported_time"] and cancelled_time < f["reported_time"]:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"error": f"เวลาที่ใช้การได้ปกติต้องไม่ก่อนเวลาที่ชำรุด ({f['reported_time']} น. วันเดียวกัน)"})
                        return

                    spare_parts = str(data.get("spare_parts") or "").strip() or "ไม่มีข้อมูล"
                    conn.execute(
                        """
                        UPDATE fault
                        SET cancel_telegram = ?, cancelled_at = ?, cancelled_time = ?, repair_detail = ?,
                            spare_parts = ?, repair_status = 'แก้ไขแล้ว', updated_by = ?, updated_at = ?, account_username = ?, auto_applied = 0
                        WHERE id = ?
                        """,
                        (
                            cancel_tel or "ไม่มีข้อมูล",
                            cancelled_iso,
                            cancelled_time,
                            repair_detail or "ไม่มีข้อมูล",
                            spare_parts,
                            actor,
                            ts,
                            sess["username"],
                            fault_id,
                        ),
                    )
                    conn.execute("UPDATE gate SET gate_status = 'ปกติ', updated_at = ? WHERE id = ?", (ts, f["gate_id"]))
                    _enqueue_fault_basket(
                        conn,
                        action="close",
                        fault_id=fault_id,
                        khaeng=f["gate_khaeng"],
                        gate_id=f["gate_id"],
                        created_at=ts,
                        note_override=data.get("note"),
                    )
                    ctx.commit_and_export(conn)
                    closed = dict(conn.execute("SELECT * FROM fault WHERE id = ?", (fault_id,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"fault": closed})

        def _handle_review_proposal(self, proposal_id: int, data: dict[str, Any]) -> None:
            action = str(data.get("action") or "").strip()
            if action not in ("confirm", "dismiss"):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "action ต้องเป็น 'confirm' หรือ 'dismiss'"})
                return
            review_note = data.get("review_note")
            edits = data.get("edits") if isinstance(data.get("edits"), dict) else {}
            choice = str(data.get("choice") or "").strip()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, actor = auth
                    try:
                        updated = _apply_proposal_review(
                            conn,
                            proposal_id,
                            action=action,
                            actor=actor,
                            account_username=sess["username"],
                            session_khaeng=sess["khaeng"],
                            review_note=review_note,
                            edits=edits,
                            choice=choice,
                        )
                    except _ApiError as exc:
                        conn.rollback()
                        self.send_json(exc.status, {"error": exc.message, **exc.extra})
                        return
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"proposal": updated})

        def _handle_proposals_batch(self, data: dict[str, Any], *, action: str) -> None:
            raw_ids = data.get("proposal_ids")
            if not isinstance(raw_ids, list) or not raw_ids:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาระบุ proposal_ids อย่างน้อย 1 รายการ"})
                return
            try:
                proposal_ids = [int(x) for x in raw_ids]
            except (TypeError, ValueError):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "proposal_ids ต้องเป็นตัวเลข"})
                return
            edits_by_id = data.get("edits_by_id") if isinstance(data.get("edits_by_id"), dict) else {}
            review_note = data.get("review_note")

            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, actor = auth
                    results: list[dict[str, Any]] = []
                    try:
                        for pid in proposal_ids:
                            p_edits = edits_by_id.get(str(pid)) or edits_by_id.get(pid) or {}
                            updated = _apply_proposal_review(
                                conn,
                                pid,
                                action=action,
                                actor=actor,
                                account_username=sess["username"],
                                session_khaeng=sess["khaeng"],
                                review_note=review_note,
                                edits=p_edits if (action == "confirm" and isinstance(p_edits, dict)) else {},
                            )
                            results.append(updated)
                    except _ApiError as exc:
                        conn.rollback()
                        self.send_json(exc.status, {"error": exc.message, **exc.extra})
                        return
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            count_key = "confirmed_count" if action == "confirm" else "dismissed_count"
            self.send_json(HTTPStatus.OK, {"ok": True, "proposals": results, count_key: len(results)})

        def _handle_confirm_proposals_batch(self, data: dict[str, Any]) -> None:
            self._handle_proposals_batch(data, action="confirm")

        def _handle_dismiss_proposals_batch(self, data: dict[str, Any]) -> None:
            self._handle_proposals_batch(data, action="dismiss")

        def _handle_undo_proposal(self, proposal_id: int, data: dict[str, Any]) -> None:
            after_status = str(data.get("after_status") or "pending").strip() or "pending"
            if after_status not in ("pending", "dismissed"):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "after_status ต้องเป็น 'pending' หรือ 'dismissed'"})
                return
            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, actor = auth
                    try:
                        updated = _undo_auto_applied_proposal(
                            conn,
                            proposal_id,
                            actor=actor,
                            account_username=sess["username"],
                            session_khaeng=sess["khaeng"],
                            after_status=after_status,
                        )
                    except _ApiError as exc:
                        conn.rollback()
                        self.send_json(exc.status, {"error": exc.message, **exc.extra})
                        return
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "proposal": updated})

        def _handle_edit_gate(self, gate_id: int, data: dict[str, Any]) -> None:
            changes = data.get("changes")
            if not isinstance(changes, dict) or not changes:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาระบุข้อมูลที่จะแก้ไข (changes)"})
                return
            reason = str(data.get("reason") or "").strip()
            if not reason:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาระบุเหตุผลในการแก้ไขทะเบียน"})
                return
            forbidden = [k for k in changes if k in FORBIDDEN_GATE_EDIT_FIELDS]
            if forbidden:
                self.send_json(HTTPStatus.FORBIDDEN, {"error": "การแก้ กม. หรือลบ/ยกเลิกเครื่องกั้นต้องแจ้งกาน"})
                return
            unknown = [k for k in changes if k not in ALLOWED_GATE_EDIT_FIELDS]
            if unknown:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": f"ไม่อนุญาตให้แก้ไขช่อง: {', '.join(unknown)}"})
                return

            ts = now_iso()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    gate = conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone()
                    if not gate:
                        auth_chk = self._require_khaeng_writer(conn, data)
                        if auth_chk:
                            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเครื่องกั้นที่ระบุ"})
                        return
                    auth = self._require_khaeng_writer(conn, data, target_khaeng=gate["khaeng"])
                    if not auth:
                        return
                    sess, actor = auth
                    if gate["is_active"] == 0:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"error": "เครื่องกั้นนี้ยกเลิกแล้ว ต้องเสนอเปิดกลับก่อนจึงจะแก้ไขได้"})
                        return
                    if "gate_status" in changes:
                        new_st = str(changes["gate_status"] or "").strip()
                        if new_st not in ("ปกติ", "ไม่ได้ใช้งาน", "ไม่มีข้อมูล"):
                            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "สถานะเครื่องกั้นต้องเป็น ปกติ / ไม่ได้ใช้งาน / ไม่มีข้อมูล"})
                            return
                        open_f = conn.execute("SELECT 1 FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (gate_id,)).fetchone()
                        if open_f:
                            self.send_json(HTTPStatus.CONFLICT, {"error": "เครื่องกั้นนี้มีเหตุขัดข้องเปิดค้างอยู่ แก้ไขสถานะเครื่องกั้นไม่ได้"})
                            return

                    changed_fields: list[str] = []
                    for field_name, raw_new in changes.items():
                        cur_gate = conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone()
                        if field_name in ("lat", "lng"):
                            if field_name == "lat" and _parse_lat_lng_pair(raw_new) is not None:
                                new_val: Any = raw_new
                            elif raw_new in ("", None):
                                new_val = None
                            else:
                                try:
                                    new_val = float(raw_new)
                                except (TypeError, ValueError):
                                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": f"ค่า {field_name} ต้องเป็นตัวเลข"})
                                    return
                        else:
                            new_val = str(raw_new).strip() if raw_new is not None else None
                            if field_name not in ("note", "posts", "date_warning") and not new_val:
                                new_val = "ไม่มีข้อมูล"
                        if field_name == "lat" and _parse_lat_lng_pair(raw_new) is not None:
                            _apply_gate_field_update(
                                conn, cur_gate, field_name="lat", new_val=new_val, change_kind="manual_edit",
                                source_date=ts[:10], source_label="แก้ไขทะเบียนบนเว็บ", reason=reason,
                                actor=actor, account_username=sess["username"], ts=ts,
                            )
                            changed_fields.append("lat")
                            continue
                        if cur_gate[field_name] == new_val:
                            continue
                        _apply_gate_field_update(
                            conn, cur_gate, field_name=field_name, new_val=new_val, change_kind="manual_edit",
                            source_date=ts[:10], source_label="แก้ไขทะเบียนบนเว็บ", reason=reason,
                            actor=actor, account_username=sess["username"], ts=ts,
                        )
                        changed_fields.append(field_name)

                    ctx.commit_and_export(conn)
                    updated_gate = dict(conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone())
                    updated_gate["pending_flags"] = rows_to_dicts(
                        conn.execute("SELECT * FROM gate_pending_flag WHERE gate_id = ? AND status = 'pending' ORDER BY question_code, id", (gate_id,)).fetchall()
                    )
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "gate": updated_gate, "changed_fields": changed_fields})

        def _handle_confirm_gate(self, gate_id: int, data: dict[str, Any]) -> None:
            """แขวงยืนยันว่าข้อมูลเครื่องนี้ถูกต้อง ป้าย "รอแขวงยืนยัน" จึงหายไป"""
            ts = now_iso()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    gate = conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone()
                    auth = self._require_khaeng_writer(conn, data, target_khaeng=gate["khaeng"] if gate else None)
                    if not auth:
                        return
                    sess, actor = auth
                    if not gate:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเครื่องกั้นที่ระบุ"})
                        return
                    if gate["confirmed_at"]:
                        self.send_json(HTTPStatus.CONFLICT, {"error": f"{gate['confirmed_by']} ยืนยันเครื่องกั้นนี้แล้ว"})
                        return
                    if conn.execute("SELECT 1 FROM gate_pending_flag WHERE gate_id = ? AND status = 'pending'", (gate_id,)).fetchone():
                        self.send_json(HTTPStatus.CONFLICT, {"error": "เครื่องกั้นนี้ยังมีคำถามที่รอคำตอบ ตอบให้ครบก่อนยืนยันทั้งเครื่อง"})
                        return
                    conn.execute(
                        "UPDATE gate SET confirmed_by = ?, confirmed_at = ?, pending_confirm = NULL, updated_at = ? WHERE id = ?",
                        (actor, ts, ts, gate_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO registry_history (
                            gate_id, change_kind, field_name, old_value, new_value, source_date, source_label,
                            reason, confirmed_by, confirmed_at, account_username
                        ) VALUES (?, 'gate_confirm', 'confirmed_at', 'รอแขวงยืนยัน', 'ยืนยันแล้ว', ?, 'ยืนยันบนเว็บ', 'แขวงยืนยันข้อมูลเครื่องกั้น', ?, ?, ?)
                        """,
                        (gate_id, ts[:10], actor, ts, sess["username"]),
                    )
                    ctx.commit_and_export(conn)
                    updated = dict(conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "gate": updated})

        def _handle_change_gate_alias(self, alias_id: int, action: str, data: dict[str, Any]) -> None:
            """แก้หรือลบคำที่จำไว้ ทำได้เฉพาะแขวงเจ้าของคำ"""
            alias: dict[str, Any] | None = None
            with ctx.lock:
                conn = ctx.connect()
                try:
                    old = conn.execute("SELECT * FROM gate_alias WHERE id = ? AND ended_at IS NULL", (alias_id,)).fetchone()
                    auth = self._require_khaeng_writer(conn, data, target_khaeng=old["khaeng"] if old else None)
                    if not auth:
                        return
                    sess, actor = auth
                    if not old:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบคำที่จำไว้นี้ อาจถูกแก้หรือลบไปแล้ว"})
                        return
                    try:
                        end_gate_alias(conn, alias_id, actor=actor, account_username=sess["username"])
                        if action == "edit":
                            term = str(data.get("term") or old["term"])
                            taken = conn.execute(
                                "SELECT 1 FROM gate_alias WHERE khaeng = ? AND term_key = ? AND ended_at IS NULL",
                                (old["khaeng"], gm.term_key(term)),
                            ).fetchone()
                            if taken:
                                raise _ApiError(HTTPStatus.CONFLICT, "แขวงนี้จำคำนี้ไว้แล้ว ให้แก้ที่รายการเดิม")
                            try:
                                gate_id = int(data.get("gate_id") or old["gate_id"])
                            except (TypeError, ValueError):
                                raise _ApiError(HTTPStatus.BAD_REQUEST, "gate_id ต้องเป็นตัวเลข") from None
                            alias = remember_gate_alias(
                                conn, old["khaeng"], term, gate_id, actor=actor,
                                account_username=sess["username"], source_proposal_id=old["source_proposal_id"],
                            )
                    except _ApiError as exc:
                        conn.rollback()
                        self.send_json(exc.status, {"error": exc.message, **exc.extra})
                        return
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "alias": alias})

        def _handle_propose_reactivate_gate(self, gate_id: int, data: dict[str, Any]) -> None:
            reason = str(data.get("reason") or "").strip()
            if not reason:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาระบุเหตุผลที่ขอเปิดกลับเครื่องกั้น"})
                return
            new_status = str(data.get("gate_status") or "ปกติ").strip()
            if new_status not in ("ปกติ", "ไม่ได้ใช้งาน", "ไม่มีข้อมูล"):
                new_status = "ปกติ"
            ts = now_iso()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    gate = conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone()
                    if not gate:
                        auth_chk = self._require_khaeng_writer(conn, data)
                        if auth_chk:
                            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเครื่องกั้นที่ระบุ"})
                        return
                    auth = self._require_khaeng_writer(conn, data, target_khaeng=gate["khaeng"])
                    if not auth:
                        return
                    sess, recorder = auth
                    if gate["is_active"] == 1:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"error": "เครื่องกั้นนี้อยู่ในทะเบียนใช้งานอยู่แล้ว"})
                        return
                    created = _dedup_and_insert_proposals(
                        conn,
                        None,
                        [
                            {
                                "proposal_kind": "registry_change",
                                "registry_change_kind": "reactivate_gate",
                                "gate_id": gate_id,
                                "fault_id": None,
                                "raw_km": gate["km"],
                                "km_match_status": "จับคู่ได้",
                                "km_diff_meters": 0.0,
                                "proposed_payload": {
                                    "field": "is_active",
                                    "old_value": "0",
                                    "new_value": 1,
                                    "new_gate_status": new_status,
                                    "km": gate["km"],
                                    "source_label": f"ขอเปิดกลับโดย {recorder}",
                                    "source_date": ts[:10],
                                    "reason": reason,
                                },
                            }
                        ],
                        khaeng_name=gate["khaeng"],
                        source_kind="web_request",
                        source_label="ขอเปิดกลับเครื่องยกเลิกบนเว็บ",
                        account_username=sess["username"],
                    )
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.CREATED, {"ok": True, "proposals": created})

        def _handle_import_registry_answers(self, data: dict[str, Any]) -> None:
            answer_text = data.get("answer_text")
            items = data.get("items")
            if not (isinstance(answer_text, str) and answer_text.strip()) and not (isinstance(items, list) and items):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาระบุข้อความคำตอบหรือรายการคำตอบที่ต้องการนำเข้า"})
                return
            ts = now_iso()
            source_label = str(data.get("source_label") or "คำตอบของแขวง").strip()
            source_date = parse_date_to_iso(data.get("source_date")) or str(data.get("source_date") or ts[:10]).strip()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, recorder = auth
                    try:
                        proposals, skipped_general = _build_answer_proposals(
                            conn,
                            khaeng=sess["khaeng"],
                            answer_text=answer_text if isinstance(answer_text, str) else None,
                            items=items if isinstance(items, list) else None,
                            source_label=source_label,
                            source_date=source_date,
                        )
                    except ValueError as exc:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return
                    created = _dedup_and_insert_proposals(
                        conn,
                        None,
                        proposals,
                        khaeng_name=sess["khaeng"],
                        source_kind="answer_import",
                        source_label=source_label,
                        account_username=sess["username"],
                    )
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(
                HTTPStatus.CREATED,
                {
                    "ok": True,
                    "created_proposals": created,
                    "skipped_general": skipped_general,
                },
            )

        def _handle_ingest_line_report(self, data: dict[str, Any]) -> None:
            raw_text = str(data.get("raw_text") or "").strip()
            if not raw_text:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาวางข้อความรายงานประจำวัน"})
                return
            ts = now_iso()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(
                        conn,
                        data,
                        recorder_keys=("recorder_name", "sender_display_name", "actor", "reviewed_by", "confirmed_by"),
                    )
                    if not auth:
                        return
                    sess, recorder = auth
                    target_khaeng = sess["khaeng"]
                    detected, found = plr.detect_khaeng_in_text(raw_text, _known_khaengs(conn))
                    other_found = [k for k in found if k != target_khaeng]
                    if other_found:
                        self.send_json(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "error": f"ข้อความนี้ระบุแขวงอื่น ({', '.join(other_found)}) ไม่ตรงกับบัญชีแขวง{target_khaeng} จึงไม่นำเข้า"
                            },
                        )
                        return

                    cur_msg = conn.execute(
                        """
                        INSERT INTO line_message (
                            webhook_event_id, line_message_id, group_id,
                            sender_user_id, sender_display_name, message_kind,
                            raw_text, received_at, is_edited, is_unsent, raw_webhook_json,
                            khaeng_name, khaeng_status, khaeng_note
                        ) VALUES (NULL, NULL, NULL, NULL, ?, 'daily_report', ?, ?, 0, 0, NULL, ?, 'resolved', NULL)
                        """,
                        (recorder, raw_text, ts, target_khaeng),
                    )
                    msg_id = cur_msg.lastrowid
                    ingest_res = ingest_daily_report_into_db(
                        conn,
                        msg_id,
                        raw_text,
                        khaeng_name=target_khaeng,
                        received_at=ts,
                        auto_apply=bool(data.get("auto_apply", False)),
                    )
                    ctx.commit_and_export(conn)
                    bindings = _sender_bindings_map(conn)
                    msg_row = _serialize_line_message(
                        conn.execute("SELECT * FROM line_message WHERE id = ?", (msg_id,)).fetchone(),
                        bindings,
                    )
                finally:
                    conn.close()

            self.send_json(
                HTTPStatus.CREATED,
                {
                    "line_message": msg_row,
                    "report_date": ingest_res["report_date"],
                    **{k: ingest_res[k] for k in plr.REPORT_COUNT_KEYS},
                    "proposals": ingest_res["created_proposals"],
                    "created_proposals": ingest_res["created_proposals"],
                },
            )

        def _handle_set_auto_apply(self, data: dict[str, Any]) -> None:
            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data, target_khaeng=str(data.get("khaeng") or "").strip() or None)
                    if not auth:
                        return
                    sess, actor = auth
                    try:
                        _set_auto_apply(conn, sess["khaeng"], data.get("enabled"), actor=actor, account_username=sess["username"])
                    except _ApiError as exc:
                        conn.rollback()
                        self.send_json(exc.status, {"error": exc.message, **exc.extra})
                        return
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "khaeng": sess["khaeng"], "auto_apply_enabled": data["enabled"]})

        def _handle_initial_confirmation(self, data: dict[str, Any]) -> None:
            ts = now_iso()
            today_iso = dt.datetime.now(TZ_BKK).date().isoformat()
            confirm_date = parse_date_to_iso(data.get("confirm_date")) or today_iso
            with ctx.lock:
                conn = ctx.connect()
                try:
                    auth = self._require_khaeng_writer(conn, data)
                    if not auth:
                        return
                    sess, actor = auth
                    khaeng = sess["khaeng"]
                    req_k = str(data.get("khaeng") or "").strip()
                    if req_k and req_k != khaeng:
                        self.send_json(HTTPStatus.FORBIDDEN, {"error": "ไม่มีสิทธิ์ยืนยันเหตุค้างชุดแรกของแขวงอื่น"})
                        return
                    conn.execute(
                        """
                        INSERT INTO khaeng_setting (khaeng, live_since, initial_confirmed_at, initial_confirmed_by, initial_confirmed_account)
                        VALUES (?, NULL, ?, ?, ?)
                        ON CONFLICT(khaeng) DO UPDATE SET
                            initial_confirmed_at = excluded.initial_confirmed_at,
                            initial_confirmed_by = excluded.initial_confirmed_by,
                            initial_confirmed_account = excluded.initial_confirmed_account
                        """,
                        (khaeng, ts, actor, sess["username"]),
                    )
                    conn.execute(
                        """
                        INSERT INTO daily_confirmation (khaeng, confirm_date, method, line_message_id, confirmed_by, confirmed_at, account_username)
                        VALUES (?, ?, 'initial_confirm', NULL, ?, ?, ?)
                        ON CONFLICT(khaeng, confirm_date) DO UPDATE SET
                            method = excluded.method,
                            confirmed_by = excluded.confirmed_by,
                            confirmed_at = excluded.confirmed_at,
                            account_username = excluded.account_username
                        """,
                        (khaeng, confirm_date, actor, ts, sess["username"]),
                    )
                    ctx.commit_and_export(conn)
                    ks_row = dict(conn.execute("SELECT * FROM khaeng_setting WHERE khaeng = ?", (khaeng,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "khaeng_setting": ks_row})

        def _handle_daily_confirmation(self, data: dict[str, Any]) -> None:
            if plr.is_impossible_date(data.get("confirm_date")):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": plr.unreadable_date_reason(str(data["confirm_date"]))})
                return
            confirm_date = parse_date_to_iso(data.get("confirm_date")) or str(data.get("confirm_date") or dt.datetime.now(TZ_BKK).date().isoformat()).strip()
            method = str(data.get("method") or "").strip()
            if method not in ("line_import", "no_new_fault"):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "method ต้องเป็น 'line_import' หรือ 'no_new_fault'"})
                return
            line_msg_id = data.get("line_message_id")
            ts = now_iso()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    req_k = str(data.get("khaeng") or "").strip()
                    auth = self._require_khaeng_writer(conn, data, target_khaeng=(req_k or None))
                    if not auth:
                        return
                    sess, actor = auth
                    khaeng = sess["khaeng"]
                    ks = conn.execute("SELECT initial_confirmed_at FROM khaeng_setting WHERE khaeng = ?", (khaeng,)).fetchone()
                    if ks and ks["initial_confirmed_at"] is None:
                        self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณายืนยันเหตุค้างชุดแรกก่อนเริ่มยืนยันข้อมูลประจำวัน"})
                        return
                    conn.execute(
                        """
                        INSERT INTO daily_confirmation (khaeng, confirm_date, method, line_message_id, confirmed_by, confirmed_at, account_username)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(khaeng, confirm_date) DO UPDATE SET
                            method = excluded.method,
                            line_message_id = excluded.line_message_id,
                            confirmed_by = excluded.confirmed_by,
                            confirmed_at = excluded.confirmed_at,
                            account_username = excluded.account_username
                        """,
                        (khaeng, confirm_date, method, line_msg_id, actor, ts, sess["username"]),
                    )
                    ctx.commit_and_export(conn)
                    row = dict(
                        conn.execute(
                            "SELECT * FROM daily_confirmation WHERE khaeng = ? AND confirm_date = ?",
                            (khaeng, confirm_date),
                        ).fetchone()
                    )
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"daily_confirmation": row})

        def _is_direct_local(self) -> bool:
            ip = self.client_address[0] if self.client_address else ""
            if ip not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                return False
            if self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For"):
                return False
            return True

        def _require_local_or_auth(self) -> bool:
            if self._is_direct_local():
                return True
            with ctx.lock:
                conn = ctx.connect()
                try:
                    return self._require_auth(conn) is not None
                finally:
                    conn.close()

        def _handle_proto_review(self, proposal_id: int, data: dict[str, Any]) -> None:
            """ยืนยัน/ปัดตกข้อเสนอของฐานทดสอบอยุธยา (ใช้ตรรกะเดียวกับเว็บจริง แต่ทำบนฐานโปรโตไทป์เท่านั้น)"""
            action = str(data.get("action") or "").strip()
            if action not in ("confirm", "dismiss"):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "action ต้องเป็น 'confirm' หรือ 'dismiss'"})
                return
            p_ctx = ctx.get_proto_ctx(allow_without_secret=True)
            with p_ctx.lock:
                conn = p_ctx.connect()
                try:
                    try:
                        updated = _apply_proposal_review(
                            conn,
                            proposal_id,
                            action=action,
                            actor="เจ้าหน้าที่แขวงอยุธยา (โปรโตไทป์)",
                            account_username="proto-viewer",
                            session_khaeng="อยุธยา",
                            review_note=data.get("review_note"),
                            edits=data.get("edits") if isinstance(data.get("edits"), dict) else {},
                            choice=str(data.get("choice") or "").strip(),
                        )
                    except _ApiError as exc:
                        conn.rollback()
                        self.send_json(exc.status, {"error": exc.message, **exc.extra})
                        return
                    p_ctx.commit_and_export(conn)
                finally:
                    conn.close()
            p_ctx.schedule_basket_sync()  # ยืนยันแล้วอาจมีแถวตะกร้าใหม่ ส่งเข้าชีตเลย ไม่ต้องรอข้อความถัดไป
            self.send_json(HTTPStatus.OK, {"proposal": updated, "state": _build_proto_state(p_ctx)})

        def _handle_proto_simulate(self, data: dict[str, Any]) -> None:
            p_ctx = ctx.get_proto_ctx(allow_without_secret=True)
            kind = str(data.get("kind") or "text").strip()
            user_id = str(data.get("user_id") or "Uproto-tester-01").strip()
            group_id = str(data.get("group_id") or "Cproto-group-01").strip()
            ts_ms = int(dt.datetime.now(TZ_BKK).timestamp() * 1000)
            ev_id = f"sim-{secrets.token_hex(6)}"
            msg_id = str(data.get("message_id") or f"m-{secrets.token_hex(6)}")
            if kind == "postback":
                ev = {
                    "type": "postback",
                    "webhookEventId": ev_id,
                    "replyToken": f"rt-{ev_id}",
                    "timestamp": ts_ms,
                    "source": {"type": "group", "groupId": group_id, "userId": user_id},
                    "postback": {"data": str(data.get("data") or "")},
                }
            elif kind == "unsend":
                ev = {
                    "type": "unsend",
                    "webhookEventId": ev_id,
                    "timestamp": ts_ms,
                    "source": {"type": "group", "groupId": group_id, "userId": user_id},
                    "unsend": {"messageId": msg_id},
                }
            else:
                ev = {
                    "type": "message",
                    "webhookEventId": ev_id,
                    "replyToken": f"rt-{ev_id}",
                    "timestamp": ts_ms,
                    "source": {"type": "group", "groupId": group_id, "userId": user_id},
                    "message": {"type": "text", "id": msg_id, "text": str(data.get("text") or "")},
                }
            res = _process_line_webhook_events(p_ctx, [ev], force_can_ask=True)
            replies = [m for _rt, msgs, _to in res["outbox"] for m in msgs]
            self.send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "message_id": msg_id,
                    "replies": replies,
                    "state": _build_proto_state(p_ctx),
                },
            )
            p_ctx.schedule_basket_sync()

        def _handle_line_webhook_for(self, target_ctx: AppContext) -> None:
            raw_body = self.read_raw_body()
            sig = self.headers.get("X-Line-Signature", "")
            if not verify_line_signature(raw_body, sig, target_ctx.get_secret()):
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "ลายเซ็น X-Line-Signature ไม่ถูกต้อง"})
                return

            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON webhook ไม่ถูกต้อง"})
                return

            events = body.get("events", [])
            res = _process_line_webhook_events(target_ctx, events)
            sent: list[str] = []
            for rt, msgs, to in res["outbox"]:
                try:
                    sent.append(target_ctx.send_line(rt, msgs, to))
                except Exception as exc:  # การตอบกลับล้มเหลวต้องไม่ทำให้ webhook ล้ม ข้อมูลบันทึกแล้ว
                    sent.append(f"error: {type(exc).__name__}")
            self.send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "stored": res["stored"],
                    "unsent": res["unsent"],
                    "replies": sent,
                },
            )
            target_ctx.schedule_basket_sync()

    return DemoHandler


def _load_runtime_env(data_dir: pathlib.Path | None = None) -> None:
    effective_dir = pathlib.Path(data_dir) if data_dir is not None else default_data_dir()
    load_dotenv(effective_dir / "secrets" / ".env")
    load_dotenv(ROOT / ".env")


def serve(
    port: int = 8000,
    host: str = "127.0.0.1",
    data_dir: pathlib.Path | None = None,
    allow_reset: bool = False,
) -> None:
    _load_runtime_env(data_dir)
    ctx = AppContext(root=ROOT, data_dir=data_dir, allow_reset=allow_reset)
    ctx.maybe_cleanup_expired_images()
    server = ThreadingHTTPServer((host, port), make_handler(ctx))
    print(f"[OK] เปิดเซิร์ฟเวอร์เดโมที่ http://{host}:{port}")
    print(f"     ฐานข้อมูล SQLite: {ctx.db_path}")
    print(f"     โฟลเดอร์รูปรายงาน: {ctx.images_dir}")
    print("     ไฟล์ SQL เดโม: ไม่เขียนทับ (data/khonkaen.sql ใช้เป็นข้อมูลตั้งต้นเท่านั้น)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[STOP] ปิดเซิร์ฟเวอร์แล้ว")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="เซิร์ฟเวอร์เดโมหน้าเว็บรายงานเครื่องกั้นถนนชำรุด")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")), help="พอร์ตของเว็บเซิร์ฟเวอร์ (ค่าเริ่มต้น 8000)")
    parser.add_argument("--host", default="127.0.0.1", help="host ที่จะเปิดรับ (ค่าเริ่มต้น 127.0.0.1)")
    parser.add_argument("--data-dir", default=None, help="โฟลเดอร์เก็บฐานข้อมูลและรูปรายงานจริง (ค่าเริ่มต้น GATE_DATA_DIR หรือ C:\\gate-data)")
    parser.add_argument("--reset", action="store_true", help="ล้างฐานข้อมูลกลับเป็นข้อมูลตัวอย่างเริ่มต้น แล้วออก")
    parser.add_argument("--allow-reset", action="store_true", help="เปิดใช้งาน endpoint POST /api/reset (ใช้เฉพาะโหมดซ้อม/ทดสอบ)")
    args = parser.parse_args()

    data_dir = pathlib.Path(args.data_dir) if args.data_dir else None

    if args.reset:
        _load_runtime_env(data_dir)
        ctx = AppContext(root=ROOT, data_dir=data_dir, allow_reset=True)
        summary = ctx.reset_db()
        print(f"[OK] เริ่มใหม่เรียบร้อย: {summary['khonkaen_gates']} เครื่อง, {summary['initial_proposals_count']} ข้อเสนอ")
        print(f"     ฐานข้อมูล SQLite: {ctx.db_path}")
        print(f"     โฟลเดอร์รูปรายงาน: {ctx.images_dir}")
        return

    serve(port=args.port, host=args.host, data_dir=data_dir, allow_reset=args.allow_reset)


if __name__ == "__main__":
    main()

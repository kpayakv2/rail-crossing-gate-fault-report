#!/usr/bin/env python3
"""เซิร์ฟเวอร์ Python มาตรฐานสำหรับให้บริการหน้าเว็บเดโม API ฐานข้อมูล SQLite และ LINE webhook"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import hmac
import json
import mimetypes
import os
import pathlib
import re
import secrets
import sqlite3
import sys
import threading
import urllib.parse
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
import normalize_registry as nr
import parse_line_report as plr

THAI_MONTH_MAP = nr.THAI_MONTHS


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
    if not raw:
        return None
    s = plr.normalize_thai_date(str(raw))
    if not s:
        return None
    m_iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m_iso:
        year = int(m_iso.group(1))
        if year >= 2400:
            year -= 543
        return dt.date(year, int(m_iso.group(2)), int(m_iso.group(3))).isoformat()

    m_slash = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})", s)
    if m_slash:
        d, m, y = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        if y < 100:
            y = 2500 + y - 543
        elif y >= 2400:
            y -= 543
        return dt.date(y, m, d).isoformat()

    m_th = re.fullmatch(r"(\d{1,2})\s*([^\d\s]+)\s*(\d{2,4})", s)
    if m_th:
        d = int(m_th.group(1))
        mon_txt = m_th.group(2)
        y = int(m_th.group(3))
        if mon_txt in THAI_MONTH_MAP:
            if y < 100:
                y = 2500 + y - 543
            elif y >= 2400:
                y -= 543
            return dt.date(y, THAI_MONTH_MAP[mon_txt], d).isoformat()
    return None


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
    if any(k in s for k in ("แจ้งสถานะเครื่องกั้น", "ประจำวันที่", "นอกทางโครงการทางคู่", "ในเขตโครงการทางคู่")):
        return "daily_report"
    if any(k in s for k in ("กม.", "กม ", "สทบ.", "โทรเลข", "ขัดข้อง", "เครื่องกั้น", "คานลง", "ไฟวาบ")):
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
    ) -> None:
        self.root = root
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
        self.ensure_db()

    def get_secret(self) -> str:
        if self.channel_secret is not None:
            return self.channel_secret
        return os.environ.get("LINE_CHANNEL_SECRET", "")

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
                if res["deleted_other_24h"] or res["deleted_expired_90d"]:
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
) -> list[dict[str, Any]]:
    """บันทึกข้อเสนอใหม่ลงตาราง proposal โดยกันซ้ำกับข้อเสนอสถานะ pending เดิม"""
    existing_pending = conn.execute(
        "SELECT proposal_kind, registry_change_kind, gate_id, raw_km, khaeng_name, proposed_payload_json FROM proposal WHERE status = 'pending'"
    ).fetchall()
    seen_keys: set[tuple[Any, ...]] = set()
    for row in existing_pending:
        p_kind = row["proposal_kind"]
        payload_obj = _safe_json_loads(row["proposed_payload_json"]) or {}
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
        elif row["gate_id"] is None and not (row["raw_km"] or "").strip():
            seen_keys.add((p_kind, None, "", payload_obj.get("note", ""), row["khaeng_name"]))
        else:
            seen_keys.add((p_kind, row["gate_id"], row["raw_km"], row["khaeng_name"]))

    created: list[dict[str, Any]] = []
    for p in proposals:
        p_kind = p["proposal_kind"]
        p_payload = p["proposed_payload"]
        if p_kind == "registry_change":
            key: tuple[Any, ...] = (
                p_kind,
                p["registry_change_kind"],
                p["gate_id"],
                p_payload.get("field"),
                p_payload.get("question_code"),
                p_payload.get("gate_type"),
                khaeng_name,
            )
        elif p.get("gate_id") is None and not str(p.get("raw_km") or "").strip():
            key = (p_kind, None, "", p_payload.get("note", ""), khaeng_name)
        else:
            key = (p_kind, p.get("gate_id"), p.get("raw_km"), khaeng_name)
        if key in seen_keys:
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


def _load_khaeng_scope_data(conn: sqlite3.Connection, khaeng_name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    gates = rows_to_dicts(
        conn.execute("SELECT * FROM gate WHERE khaeng = ? AND is_active = 1 ORDER BY seq, id", (khaeng_name,)).fetchall()
    )
    retired_gates = rows_to_dicts(
        conn.execute("SELECT * FROM gate WHERE khaeng = ? AND is_active = 0 ORDER BY seq, id", (khaeng_name,)).fetchall()
    )
    open_faults = rows_to_dicts(
        conn.execute(
            "SELECT f.*, g.km FROM fault f JOIN gate g ON g.id = f.gate_id WHERE g.khaeng = ? AND f.cancel_telegram IS NULL",
            (khaeng_name,),
        ).fetchall()
    )
    return gates, retired_gates, open_faults


def ingest_daily_report_into_db(
    conn: sqlite3.Connection,
    line_message_id: int,
    raw_text: str,
    *,
    khaeng_name: str,
    received_at: str | None = None,
    source_kind: str = "line",
    source_label: str | None = None,
) -> dict[str, Any]:
    """อ่านรายงานประจำวัน LINE เทียบกับฐานข้อมูลเฉพาะแขวงที่ระบุ แล้วบันทึกข้อเสนอรอคนยืนยัน (ไม่แก้ fault/gate เอง)"""
    if not khaeng_name:
        return {"report_date": "", "items_count": 0, "created_proposals": [], "has_registry": False}
    if is_before_live_since(conn, khaeng_name, received_at):
        return {"report_date": "", "items_count": 0, "created_proposals": [], "skipped_before_live": True, "has_registry": True}

    gates, retired_gates, open_faults = _load_khaeng_scope_data(conn, khaeng_name)
    if not gates:
        return {"report_date": "", "items_count": 0, "created_proposals": [], "has_registry": False}

    generated = plr.generate_proposals_from_daily_report(raw_text, gates, open_faults, retired_gates=retired_gates)
    created = _dedup_and_insert_proposals(
        conn,
        line_message_id,
        generated["proposals"],
        khaeng_name=khaeng_name,
        source_kind=source_kind,
        source_label=source_label,
    )
    return {
        "report_date": generated["report_date"],
        "items_count": generated["items_count"],
        "created_proposals": created,
        "has_registry": True,
    }


def ingest_incident_text_into_db(
    conn: sqlite3.Connection,
    line_message_id: int,
    raw_text: str,
    *,
    khaeng_name: str,
    received_at: str | None = None,
) -> dict[str, Any]:
    """สร้างข้อเสนอจากข้อความแจ้งเหตุระหว่างวันของแขวงที่ระบุ (รองรับทั้งแบบมีเลขข้อและแบบข้อความสั้น)"""
    if not khaeng_name:
        return {"created_proposals": [], "has_registry": False}
    if is_before_live_since(conn, khaeng_name, received_at):
        return {"created_proposals": [], "skipped_before_live": True, "has_registry": True}

    gates, retired_gates, open_faults = _load_khaeng_scope_data(conn, khaeng_name)
    if not gates:
        return {"created_proposals": [], "has_registry": False}

    parsed = plr.parse_line_message(raw_text, gates)
    if parsed["items"]:
        generated = plr.generate_proposals_from_daily_report(raw_text, gates, open_faults, retired_gates=retired_gates)
        proposals = generated["proposals"]
    else:
        norm = plr.to_arabic(raw_text)
        m_km = re.search(r"(?:กม\.?\s*)?((?:สทบ\.?\s*)?\d+(?:\+\d+(?:\.\d+)?|/\d+(?:-\d+)?))", norm)
        raw_km = m_km.group(1).strip() if m_km else ""
        if not raw_km:
            return {"created_proposals": [], "has_registry": True}
        gate_id_by_km = {g["km"]: g.get("id") for g in gates}
        open_by_km = {f["km"]: f for f in open_faults if f.get("km")}
        tel, fault_date = plr.extract_telegram_and_date(norm)
        work_status = plr.extract_work_status(norm)
        symptom = plr.extract_symptom(norm)
        cause = plr.extract_cause(norm)
        if not fault_date and received_at:
            fault_date = plr.iso_to_thai_short(received_at[:10])
        proposals = [
            plr._build_item_proposal(
                raw_km,
                gates,
                open_by_km,
                gate_id_by_km,
                symptom=symptom or "ยังไม่ระบุ",
                cause=cause,
                work_status=work_status or "—",
                usability="ใช้ได้บางส่วน" if symptom == "คานลงช้า" else "ใช้ไม่ได้",
                watchkeeper_status="ยังไม่ระบุ",
                telegram=tel or "—",
                fault_date=fault_date,
                is_closed_today=(work_status == "แก้ไขแล้ว"),
                raw_text=norm,
                note_prefix="อ่านจากข้อความแจ้งเหตุ LINE",
                retired_gates=retired_gates,
            )
        ]

    created = _dedup_and_insert_proposals(
        conn,
        line_message_id,
        proposals,
        khaeng_name=khaeng_name,
        source_kind="line",
    )
    return {"created_proposals": created, "has_registry": True}


def _generate_and_store_ocr_proposals(
    conn: sqlite3.Connection,
    *,
    line_message_id: int,
    line_image_id: int,
    image_set_id: str | None,
    ocr_obj: dict[str, Any],
    khaeng_override: str | None = None,
) -> dict[str, Any]:
    gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 1 ORDER BY seq, id").fetchall())
    retired_gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 0 ORDER BY seq, id").fetchall())
    open_faults = rows_to_dicts(
        conn.execute(
            "SELECT f.*, g.km FROM fault f JOIN gate g ON g.id = f.gate_id WHERE f.cancel_telegram IS NULL"
        ).fetchall()
    )
    generated = plr.generate_proposals_from_ocr_payload(
        ocr_obj,
        gates,
        open_faults,
        known_khaengs=_known_khaengs(conn),
        khaeng_override=khaeng_override,
        retired_gates=retired_gates,
    )
    created: list[dict[str, Any]] = []
    if generated["has_registry"] and generated["proposals"]:
        created = _dedup_and_insert_proposals(
            conn,
            line_message_id,
            generated["proposals"],
            line_image_id=line_image_id,
            image_set_id=image_set_id,
            khaeng_name=generated["khaeng"] or None,
            source_kind="line",
        )
    return {"generated": generated, "created_proposals": created}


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

    bindings = _sender_bindings_map(conn)
    if ev_id:
        dup = conn.execute("SELECT * FROM line_image WHERE webhook_event_id = ?", (ev_id,)).fetchone()
        if dup:
            return {
                "ok": True,
                "duplicate": True,
                "line_image": _serialize_line_image(dup, bindings),
                "created_proposals": [],
                "khaeng": dup["khaeng_name"] or "",
            }

    received_at = str(data.get("receivedAt") or now_iso()).strip()
    image_set_id = str(data.get("imageSetId") or "").strip() or None
    image_set_index = int(data.get("imageSetIndex") or 0)
    image_set_total = int(data.get("imageSetTotal") or 0)
    inbox_id = data.get("inboxId")
    inbox_id_val = int(inbox_id) if isinstance(inbox_id, (int, float)) else None
    sender_user_id = str(data.get("senderUserId") or "").strip() or None

    rel_path = ""
    sha = ""
    byte_size = int(data.get("byteSize") or 0)
    clean_mime = str(data.get("mimeType") or "image/jpeg").split(";")[0].strip().lower()
    image_b64 = str(data.get("imageBase64") or "").strip()
    if image_b64:
        rel_path, sha, byte_size, clean_mime = _decode_and_save_image(
            images_dir, image_b64, clean_mime, msg_key or ev_id, received_at
        )

    ocr_obj = _parse_ocr_result(data.get("ocrResult"))
    raw_ocr_status = str(data.get("ocrStatus") or "").strip().lower()
    ocr_engine = str(data.get("ocrEngine") or "").strip() or None
    if ocr_obj is not None and raw_ocr_status != "failed":
        ocr_status = "done"
    elif raw_ocr_status == "skipped":
        ocr_status = "skipped"
    else:
        ocr_status = "failed"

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

    triage_status = "other_pending"
    expires_at: str | None = add_hours_iso(received_at, 24)
    if is_report_like:
        expires_at = None
        triage_status = "report_ready" if khaeng_status == "resolved" else "unknown_khaeng"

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
            )
            created_proposals = res_prop["created_proposals"]
            has_registry = bool(res_prop["generated"]["has_registry"])
            if not has_registry:
                conn.execute("UPDATE line_image SET triage_status = 'other_district' WHERE id = ?", (img_id,))

    img_row = conn.execute("SELECT * FROM line_image WHERE id = ?", (img_id,)).fetchone()
    return {
        "ok": True,
        "line_image": _serialize_line_image(img_row, bindings),
        "created_proposals": created_proposals,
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
    """จัดการ unsend ทั้งข้อความและรูป: ถอนเฉพาะข้อเสนอ pending, คง confirmed ไว้, และเก็บบันทึกกัน OCR ที่มาช้า"""
    ts = unsent_at or now_iso()
    conn.execute(
        """
        INSERT INTO line_unsent_tombstone (line_message_key, unsent_at)
        VALUES (?, ?)
        ON CONFLICT(line_message_key) DO UPDATE SET unsent_at = excluded.unsent_at
        """,
        (message_key, ts),
    )

    msg_rows = conn.execute("SELECT id FROM line_message WHERE line_message_id = ?", (message_key,)).fetchall()
    msg_ids = [r["id"] for r in msg_rows]
    if msg_ids:
        placeholders = ",".join("?" for _ in msg_ids)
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
        conn.execute(
            "UPDATE proposal SET status = 'withdrawn' WHERE line_image_id = ? AND status = 'pending'",
            (img["id"],),
        )
        has_confirmed = conn.execute(
            "SELECT 1 FROM proposal WHERE (line_image_id = ? OR line_message_id = ?) AND status = 'confirmed' LIMIT 1",
            (img["id"], img["line_message_id"]),
        ).fetchone()
        has_fault = bool(img["attached_fault_id"])
        conn.execute("UPDATE line_image SET is_unsent = 1 WHERE id = ?", (img["id"],))
        if not has_confirmed and not has_fault:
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


def build_bootstrap_payload(conn: sqlite3.Connection, account: dict[str, Any] | None = None) -> dict[str, Any]:
    units = rows_to_dicts(conn.execute("SELECT * FROM unit_ton ORDER BY id").fetchall())
    gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 1 ORDER BY seq, id").fetchall())
    retired_gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 0 ORDER BY seq, id").fetchall())
    faults = rows_to_dicts(conn.execute("SELECT * FROM fault ORDER BY id").fetchall())
    progress = rows_to_dicts(conn.execute("SELECT * FROM fault_progress ORDER BY id").fetchall())
    proposals = rows_to_dicts(conn.execute("SELECT * FROM proposal ORDER BY id").fetchall())
    registry_history = rows_to_dicts(conn.execute("SELECT * FROM registry_history ORDER BY id DESC").fetchall())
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
        "proposals": proposals,
        "registry_history": registry_history,
        "daily_confirmations": daily_confirmations,
        "khaeng_settings": khaeng_settings,
        "line_messages": line_messages,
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
    if field_name == "open_date":
        iso_chk = parse_date_to_iso(str(new_val or ""))
        if iso_chk or re.search(r"\b2[45]\d{2}\b", str(new_val or "")):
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
    confirm_date = source_date
    if img_row and img_row["report_date"]:
        confirm_date = parse_date_to_iso(img_row["report_date"]) or source_date
    elif msg_row and msg_row["message_kind"] == "daily_report":
        m_rd = re.search(r"ประจำวันที่\s*(\d{1,2}\s*[^\d\s]+\s*\d{2,4})", plr.to_arabic(msg_row["raw_text"]))
        if m_rd:
            confirm_date = parse_date_to_iso(m_rd.group(1)) or source_date

    def _require_same_khaeng_gate(gid: int) -> sqlite3.Row:
        g_row = conn.execute("SELECT * FROM gate WHERE id = ?", (gid,)).fetchone()
        if not g_row:
            raise _ApiError(HTTPStatus.NOT_FOUND, "ไม่พบเครื่องกั้นที่ระบุ")
        if g_row["khaeng"] != session_khaeng:
            raise _ApiError(HTTPStatus.FORBIDDEN, "ไม่มีสิทธิ์จัดการเครื่องกั้นของแขวงอื่น")
        return g_row

    if pkind == "registry_change":
        rkind = prop["registry_change_kind"]
        target_gate_id = edits.get("gate_id") or prop["gate_id"]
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
                        source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at, account_username
                    ) VALUES (?, ?, ?, ?, ?, 'ใช้ไม่ได้', 'ไม่ต้องจัด', 'รออะไหล่', ?, 'line', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        g_row["id"],
                        edits.get("report_telegram") or "จากรายงาน LINE",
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

    elif pkind == "open_fault":
        target_gate_id = edits.get("gate_id") or prop["gate_id"]
        if not target_gate_id:
            raise _ApiError(HTTPStatus.BAD_REQUEST, "ต้องระบุ gate_id ที่คนแขวงเลือกก่อนยืนยัน")
        g_row = _require_same_khaeng_gate(int(target_gate_id))
        if g_row["is_active"] == 0:
            raise _ApiError(HTTPStatus.BAD_REQUEST, "เครื่องกั้นนี้มีสถานะ 'ยกเลิกแล้ว' แจ้งเหตุขัดข้องไม่ได้")
        merged = {**payload, **edits}
        is_closed_today = bool(merged.get("is_closed_today"))
        existing = conn.execute("SELECT id FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (g_row["id"],)).fetchone()
        if existing and not is_closed_today:
            raise _ApiError(HTTPStatus.CONFLICT, "เครื่องกั้นนี้มีเหตุขัดข้องเปิดค้างอยู่แล้ว")
        rep_iso = parse_date_to_iso(merged.get("reported_at")) or merged.get("reported_at") or source_date
        source_ch = "web" if prop["source_kind"] == "report_151" else "line"
        if is_closed_today:
            cancel_tel = merged.get("cancel_telegram") or merged.get("report_telegram") or "แก้ไขแล้วในวันเดียว"
            conn.execute(
                """
                INSERT INTO fault (
                    gate_id, report_telegram, reported_at, symptom, cause,
                    usability, watchkeeper_status, repair_status, photo_path,
                    cancel_telegram, cancelled_at, repair_detail, spare_parts,
                    source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at, account_username
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'แก้ไขแล้ว', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    g_row["id"],
                    merged.get("report_telegram") or "—",
                    rep_iso,
                    merged.get("symptom") or "ยังไม่ระบุ",
                    merged.get("cause") or "ไม่ทราบสาเหตุ",
                    merged.get("usability") or "ใช้ไม่ได้",
                    merged.get("watchkeeper_status") or "ไม่ต้องจัด",
                    merged.get("photo_path") or img_photo_url,
                    cancel_tel,
                    rep_iso,
                    merged.get("repair_detail") or merged.get("note") or "แก้ไขแล้วภายในวัน",
                    merged.get("spare_parts") or "ไม่มีข้อมูล",
                    source_ch,
                    proposal_id,
                    actor,
                    ts,
                    actor,
                    ts,
                    account_username,
                ),
            )
        else:
            cur_f = conn.execute(
                """
                INSERT INTO fault (
                    gate_id, report_telegram, reported_at, symptom, cause,
                    usability, watchkeeper_status, repair_status, photo_path,
                    source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at, account_username
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    g_row["id"],
                    merged.get("report_telegram") or "—",
                    rep_iso,
                    merged.get("symptom") or "ยังไม่ระบุ",
                    merged.get("cause") or "ไม่ทราบสาเหตุ",
                    merged.get("usability") or "ใช้ไม่ได้",
                    merged.get("watchkeeper_status") or "ยังไม่ระบุ",
                    merged.get("repair_status") or "รอดำเนินการ",
                    merged.get("photo_path") or img_photo_url,
                    source_ch,
                    proposal_id,
                    actor,
                    ts,
                    actor,
                    ts,
                    account_username,
                ),
            )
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
                    merged.get("report_telegram"),
                    merged.get("note") or "ยืนยันจากข้อเสนอ",
                    source_ch,
                    proposal_id,
                    actor,
                    ts,
                    account_username,
                ),
            )
            conn.execute("UPDATE gate SET gate_status = 'ชำรุด', updated_at = ? WHERE id = ?", (ts, g_row["id"]))

    elif pkind == "fault_progress":
        fid = edits.get("fault_id") or prop["fault_id"]
        if not fid:
            raise _ApiError(HTTPStatus.BAD_REQUEST, "ไม่พบ fault_id ของความคืบหน้า")
        f_row = conn.execute(
            "SELECT f.*, g.khaeng AS gate_khaeng FROM fault f JOIN gate g ON g.id = f.gate_id WHERE f.id = ?",
            (fid,),
        ).fetchone()
        if not f_row:
            raise _ApiError(HTTPStatus.NOT_FOUND, "ไม่พบเหตุขัดข้องเดิม")
        if f_row["gate_khaeng"] != session_khaeng:
            raise _ApiError(HTTPStatus.FORBIDDEN, "ไม่มีสิทธิ์อัปเดตเหตุขัดข้องของแขวงอื่น")
        merged = {**payload, **edits}
        r_stat = merged.get("repair_status") or f_row["repair_status"]
        u_stat = merged.get("usability") or f_row["usability"]
        w_stat = merged.get("watchkeeper_status") or f_row["watchkeeper_status"]
        conn.execute(
            """
            INSERT INTO fault_progress (
                fault_id, repair_status, usability, watchkeeper_status,
                related_telegram, note, source_channel, source_proposal_id, recorded_by, recorded_at, account_username
            ) VALUES (?, ?, ?, ?, ?, ?, 'line', ?, ?, ?, ?)
            """,
            (fid, r_stat, u_stat, w_stat, merged.get("related_telegram"), merged.get("note"), proposal_id, actor, ts, account_username),
        )
        conn.execute(
            "UPDATE fault SET repair_status = ?, usability = ?, watchkeeper_status = ?, updated_by = ?, updated_at = ?, account_username = ? WHERE id = ?",
            (r_stat, u_stat, w_stat, actor, ts, account_username, fid),
        )

    conn.execute(
        "UPDATE proposal SET status = 'confirmed', reviewed_by = ?, reviewed_at = ?, review_note = ?, account_username = ? WHERE id = ?",
        (actor, ts, review_note, account_username, proposal_id),
    )
    if msg_row and msg_row["message_kind"] == "daily_report":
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

            if path == "/webhook/line":
                self._handle_line_webhook()
                return

            data, _ = self.read_json_body()
            if data is None:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "รูปแบบ JSON ไม่ถูกต้อง"})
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

            m_rev = re.fullmatch(r"/api/proposals/(\d+)/review", path)
            if m_rev:
                self._handle_review_proposal(int(m_rev.group(1)), data)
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
            status = HTTPStatus.OK if (res.get("duplicate") or res.get("ignored_unsent")) else HTTPStatus.CREATED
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
                            conn, msg_id, msg["raw_text"], khaeng_name=target_khaeng, received_at=msg["received_at"]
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
                    conn.execute(
                        "UPDATE line_image SET khaeng_name = ?, khaeng_status = 'resolved', khaeng_note = ?, triage_status = 'report_ready', expires_at = NULL WHERE id = ?",
                        (target_khaeng, f"เลือกแขวงโดย {recorder}", image_id),
                    )
                    if img["line_message_id"]:
                        conn.execute(
                            "UPDATE line_message SET khaeng_name = ?, khaeng_status = 'resolved', khaeng_note = ? WHERE id = ?",
                            (target_khaeng, f"เลือกแขวงโดย {recorder}", img["line_message_id"]),
                        )
                    if bind_sender and img["sender_user_id"]:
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
                            (img["sender_user_id"], target_khaeng, recorder, sess["username"], ts),
                        )
                    created_proposals: list[dict[str, Any]] = []
                    ocr_obj = _parse_ocr_result(img["ocr_json"])
                    if ocr_obj is not None and not is_before_live_since(conn, target_khaeng, img["received_at"]):
                        res_prop = _generate_and_store_ocr_proposals(
                            conn,
                            line_message_id=img["line_message_id"],
                            line_image_id=image_id,
                            image_set_id=img["image_set_id"],
                            ocr_obj=ocr_obj,
                            khaeng_override=target_khaeng,
                        )
                        created_proposals = res_prop["created_proposals"]
                    ctx.commit_and_export(conn)
                    bindings = _sender_bindings_map(conn)
                    updated_img = _serialize_line_image(
                        conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone(),
                        bindings,
                    )
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "line_image": updated_img, "created_proposals": created_proposals})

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
                        "report_telegram": str(data.get("report_telegram") or "—").strip(),
                        "related_telegram": str(data.get("report_telegram") or "").strip() or None,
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
            required = ("report_telegram", "reported_at", "symptom", "cause", "usability", "watchkeeper_status", "repair_status")
            missing = [k for k in required if not str(data.get(k) or "").strip()]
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
                                "error": f"เครื่องกั้น กม.{gate['km']} มีเหตุขัดข้องเปิดค้างอยู่แล้ว ({existing['report_telegram']}) กรุณาบันทึกเป็นความคืบหน้าของเหตุเดิม",
                                "existing_fault_id": existing["id"],
                            },
                        )
                        return
                    cur = conn.execute(
                        """
                        INSERT INTO fault (
                            gate_id, report_telegram, reported_at, symptom, symptom_detail,
                            cause, usability, watchkeeper_status, repair_status,
                            photo_path, police_report_no, damage_party,
                            source_channel, created_by, created_at, updated_by, updated_at, account_username
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'web', ?, ?, ?, ?, ?)
                        """,
                        (
                            gate_id,
                            str(data["report_telegram"]).strip(),
                            reported_iso,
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
                            str(data["report_telegram"]).strip(),
                            data.get("note") or "เปิดเหตุขัดข้องจากหน้าเว็บ",
                            actor,
                            ts,
                            sess["username"],
                        ),
                    )
                    conn.execute("UPDATE gate SET gate_status = 'ชำรุด', updated_at = ? WHERE id = ?", (ts, gate_id))
                    ctx.commit_and_export(conn)
                    fault = dict(conn.execute("SELECT * FROM fault WHERE id = ?", (fid,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.CREATED, {"fault": fault})

        def _handle_add_progress(self, fault_id: int, data: dict[str, Any]) -> None:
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
                        self.send_json(HTTPStatus.CONFLICT, {"error": "เหตุขัดข้องนี้ปิดงานแล้ว"})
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
                            data.get("related_telegram"),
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
                            police_report_no = ?, damage_party = ?, updated_by = ?, updated_at = ?, account_username = ?
                        WHERE id = ?
                        """,
                        (repair_status, usability, watchkeeper, police_no, damage_party, actor, ts, sess["username"], fault_id),
                    )
                    ctx.commit_and_export(conn)
                    updated = dict(conn.execute("SELECT * FROM fault WHERE id = ?", (fault_id,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"fault": updated})

        def _handle_close_fault(self, fault_id: int, data: dict[str, Any]) -> None:
            required = ("cancel_telegram", "cancelled_at", "repair_detail")
            missing = [k for k in required if not str(data.get(k) or "").strip()]
            if missing:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": f"กรุณากรอกข้อมูลปิดงานให้ครบ: {', '.join(missing)}"})
                return
            cancelled_iso = parse_date_to_iso(data["cancelled_at"]) or str(data["cancelled_at"]).strip()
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

                    spare_parts = str(data.get("spare_parts") or "").strip() or "ไม่มีข้อมูล"
                    conn.execute(
                        """
                        UPDATE fault
                        SET cancel_telegram = ?, cancelled_at = ?, repair_detail = ?,
                            spare_parts = ?, repair_status = 'แก้ไขแล้ว', updated_by = ?, updated_at = ?, account_username = ?
                        WHERE id = ?
                        """,
                        (
                            str(data["cancel_telegram"]).strip(),
                            cancelled_iso,
                            str(data["repair_detail"]).strip(),
                            spare_parts,
                            actor,
                            ts,
                            sess["username"],
                            fault_id,
                        ),
                    )
                    conn.execute("UPDATE gate SET gate_status = 'ปกติ', updated_at = ? WHERE id = ?", (ts, f["gate_id"]))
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

        def _handle_confirm_proposals_batch(self, data: dict[str, Any]) -> None:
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
                    confirmed: list[dict[str, Any]] = []
                    try:
                        for pid in proposal_ids:
                            p_edits = edits_by_id.get(str(pid)) or edits_by_id.get(pid) or {}
                            updated = _apply_proposal_review(
                                conn,
                                pid,
                                action="confirm",
                                actor=actor,
                                account_username=sess["username"],
                                session_khaeng=sess["khaeng"],
                                review_note=review_note,
                                edits=p_edits if isinstance(p_edits, dict) else {},
                            )
                            confirmed.append(updated)
                    except _ApiError as exc:
                        conn.rollback()
                        self.send_json(exc.status, {"error": exc.message, **exc.extra})
                        return
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "proposals": confirmed, "confirmed_count": len(confirmed)})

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
                        conn, msg_id, raw_text, khaeng_name=target_khaeng, received_at=ts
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
                    "items_count": ingest_res["items_count"],
                    "proposals": ingest_res["created_proposals"],
                    "created_proposals": ingest_res["created_proposals"],
                },
            )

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

        def _handle_line_webhook(self) -> None:
            raw_body = self.read_raw_body()
            sig = self.headers.get("X-Line-Signature", "")
            if not verify_line_signature(raw_body, sig, ctx.get_secret()):
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "ลายเซ็น X-Line-Signature ไม่ถูกต้อง"})
                return

            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON webhook ไม่ถูกต้อง"})
                return

            events = body.get("events", [])
            stored = 0
            unsent = 0
            with ctx.lock:
                conn = ctx.connect()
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
                            tz = dt.timezone(dt.timedelta(hours=7))
                            recv_iso = dt.datetime.fromtimestamp(ts_ms / 1000.0, tz=tz).isoformat(timespec="seconds")
                        else:
                            recv_iso = now_iso()

                        if ev_type == "message":
                            msg = ev.get("message") or {}
                            if msg.get("type") != "text":
                                continue
                            text = str(msg.get("text") or "")
                            kind = classify_line_text(text)
                            if kind == "other":
                                # ตามมติ #5: ไม่เก็บข้อความคุยเล่นหรือข้อความที่ไม่เกี่ยวกับเครื่องกั้น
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
                                    ev_id,
                                    msg.get("id"),
                                    group_id,
                                    user_id,
                                    kind,
                                    text,
                                    recv_iso,
                                    json.dumps(ev, ensure_ascii=False),
                                    eff_k,
                                    k_status,
                                    k_note,
                                ),
                            )
                            if k_status == "resolved" and eff_k and not before_live:
                                if kind == "daily_report":
                                    ingest_daily_report_into_db(
                                        conn, cur_msg.lastrowid, text, khaeng_name=eff_k, received_at=recv_iso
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
                                u_res = apply_line_unsend(conn, ctx.images_dir, str(mid), recv_iso)
                                if u_res["messages_matched"] or u_res["images_matched"]:
                                    unsent += 1
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()

            self.send_json(HTTPStatus.OK, {"ok": True, "stored": stored, "unsent": unsent})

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

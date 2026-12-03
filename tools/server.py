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
import sqlite3
import sys
import threading
import urllib.parse
from http import HTTPStatus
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
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS line_image (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            line_message_id INTEGER REFERENCES line_message(id),
            webhook_event_id TEXT UNIQUE,
            line_message_key TEXT,
            inbox_id INTEGER,
            image_set_id TEXT,
            image_set_index INTEGER DEFAULT 0,
            image_set_total INTEGER DEFAULT 0,
            file_path TEXT,
            mime_type TEXT,
            byte_size INTEGER DEFAULT 0,
            sha256 TEXT,
            image_category TEXT NOT NULL DEFAULT 'other',
            khaeng_name TEXT,
            report_date TEXT,
            ocr_engine TEXT,
            ocr_status TEXT NOT NULL DEFAULT 'pending',
            ocr_json TEXT,
            triage_status TEXT NOT NULL DEFAULT 'other_pending',
            attached_fault_id INTEGER REFERENCES fault(id),
            received_at TEXT NOT NULL,
            expires_at TEXT,
            is_unsent INTEGER NOT NULL DEFAULT 0,
            deleted_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_line_image_msg_key ON line_image(line_message_key);
        CREATE INDEX IF NOT EXISTS idx_line_image_set_id ON line_image(image_set_id);

        CREATE TABLE IF NOT EXISTS line_unsent_tombstone (
            line_message_key TEXT PRIMARY KEY,
            unsent_at TEXT NOT NULL
        );
        """
    )
    prop_cols = {r[1] for r in conn.execute("PRAGMA table_info(proposal)").fetchall()}
    if "line_image_id" not in prop_cols:
        conn.execute("ALTER TABLE proposal ADD COLUMN line_image_id INTEGER REFERENCES line_image(id)")
    if "image_set_id" not in prop_cols:
        conn.execute("ALTER TABLE proposal ADD COLUMN image_set_id TEXT")
    if "khaeng_name" not in prop_cols:
        conn.execute("ALTER TABLE proposal ADD COLUMN khaeng_name TEXT")
    conn.commit()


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
    ) -> None:
        self.root = root
        self.data_dir = pathlib.Path(data_dir) if data_dir is not None else default_data_dir()
        self.db_path = pathlib.Path(db_path) if db_path is not None else (self.data_dir / "khonkaen.db")
        self.images_dir = pathlib.Path(images_dir) if images_dir is not None else (self.data_dir / "images")
        # ฐานข้อมูลตอนรันจริงต้องไม่เขียนกลับลง data/khonkaen.sql (ใช้ส่งออกเฉพาะตอนทดสอบหรือระบุ sql_path ชัดเจน)
        self.sql_path = pathlib.Path(sql_path) if sql_path is not None else None
        self.channel_secret = channel_secret
        self.internal_secret = internal_secret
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


def _dedup_and_insert_proposals(
    conn: sqlite3.Connection,
    line_message_id: int,
    proposals: list[dict[str, Any]],
    *,
    line_image_id: int | None = None,
    image_set_id: str | None = None,
    khaeng_name: str | None = None,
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
            seen_keys.add((p_kind, row["registry_change_kind"], row["gate_id"], payload_obj.get("gate_type"), row["khaeng_name"]))
        elif row["gate_id"] is None and not (row["raw_km"] or "").strip():
            seen_keys.add((p_kind, None, "", payload_obj.get("note", ""), row["khaeng_name"]))
        else:
            seen_keys.add((p_kind, row["gate_id"], row["raw_km"], row["khaeng_name"]))

    created: list[dict[str, Any]] = []
    for p in proposals:
        p_kind = p["proposal_kind"]
        p_payload = p["proposed_payload"]
        if p_kind == "registry_change":
            key: tuple[Any, ...] = (p_kind, p["registry_change_kind"], p["gate_id"], p_payload.get("gate_type"), khaeng_name)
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
                proposal_kind, registry_change_kind,
                gate_id, fault_id, raw_km, km_match_status, km_diff_meters,
                proposed_payload_json, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
            """,
            (
                line_message_id,
                line_image_id,
                image_set_id or None,
                khaeng_name or None,
                p_kind,
                p.get("registry_change_kind"),
                p.get("gate_id"),
                p.get("fault_id"),
                p.get("raw_km"),
                p.get("km_match_status"),
                p.get("km_diff_meters"),
                json.dumps(p_payload, ensure_ascii=False),
            ),
        )
        created.append(dict(conn.execute("SELECT * FROM proposal WHERE id = ?", (cur.lastrowid,)).fetchone()))
    return created


def ingest_daily_report_into_db(
    conn: sqlite3.Connection,
    line_message_id: int,
    raw_text: str,
) -> dict[str, Any]:
    """อ่านรายงานประจำวัน LINE เทียบกับฐานข้อมูล แล้วบันทึกข้อเสนอรอคนยืนยัน (ไม่แก้ fault/gate เอง)"""
    gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 1 ORDER BY seq, id").fetchall())
    open_faults = rows_to_dicts(
        conn.execute(
            "SELECT f.*, g.km FROM fault f JOIN gate g ON g.id = f.gate_id WHERE f.cancel_telegram IS NULL"
        ).fetchall()
    )
    generated = plr.generate_proposals_from_daily_report(raw_text, gates, open_faults)
    created = _dedup_and_insert_proposals(
        conn,
        line_message_id,
        generated["proposals"],
        khaeng_name="ขอนแก่น",
    )
    return {
        "report_date": generated["report_date"],
        "items_count": generated["items_count"],
        "created_proposals": created,
    }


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
        )
    return {"generated": generated, "created_proposals": created}


def _serialize_line_image(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    ocr_parsed = _parse_ocr_result(d.get("ocr_json"))
    d["file_url"] = None if d.get("deleted_at") or not d.get("file_path") else f"/api/line-images/{d['id']}/file"
    d["ocr_summary"] = ocr_parsed.get("summary") if isinstance(ocr_parsed, dict) else None
    d["notes_or_anomalies"] = ocr_parsed.get("notes_or_anomalies") if isinstance(ocr_parsed, dict) else []
    d["ocr_parsed"] = ocr_parsed
    return d


def ingest_line_image_into_db(
    conn: sqlite3.Connection,
    images_dir: pathlib.Path,
    data: dict[str, Any],
) -> dict[str, Any]:
    """รับรูปและผลอ่าน JSON จาก n8n บันทึกไฟล์ลงนอกรีโป แยกตามแขวง และสร้างข้อเสนอหรือพักไว้ใน 'รูปอื่น'"""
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

    if ev_id:
        dup = conn.execute("SELECT * FROM line_image WHERE webhook_event_id = ?", (ev_id,)).fetchone()
        if dup:
            return {
                "ok": True,
                "duplicate": True,
                "line_image": _serialize_line_image(dup),
                "created_proposals": [],
                "khaeng": dup["khaeng_name"] or "",
            }

    received_at = str(data.get("receivedAt") or now_iso()).strip()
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
    khaeng_norm = ""
    if ocr_obj is not None:
        raw_cat = str(ocr_obj.get("image_category") or "").strip().lower()
        if not raw_cat and ocr_obj.get("is_daily_report"):
            raw_cat = "daily_report"
        report_date = plr.normalize_thai_date(str(ocr_obj.get("report_date") or ""))
        khaeng_norm = plr.normalize_khaeng_name(ocr_obj.get("khaeng_name"), _known_khaengs(conn))

    if ocr_status != "done":
        image_category = "unreadable" if ocr_status == "failed" else "other"
    elif raw_cat in ("daily_report", "fault_notice", "field_photo", "other"):
        image_category = raw_cat
    else:
        image_category = "other"

    msg_kind = "daily_report" if image_category == "daily_report" else ("incident" if image_category == "fault_notice" else "other")
    summary_txt = f"[รูปรายงาน {khaeng_norm or 'ไม่ระบุแขวง'} {report_date}]".strip()
    msg_ev_id = f"imgmsg:{ev_id}" if ev_id else None
    cur_msg = conn.execute(
        """
        INSERT INTO line_message (
            webhook_event_id, line_message_id, group_id,
            sender_user_id, sender_display_name, message_kind,
            raw_text, received_at, is_edited, is_unsent, raw_webhook_json
        ) VALUES (?, ?, NULL, NULL, ?, ?, ?, ?, 0, 0, NULL)
        """,
        (msg_ev_id, msg_key or None, f"n8n ({ocr_engine or 'image'})", msg_kind, summary_txt, received_at),
    )
    line_msg_id = cur_msg.lastrowid

    is_report_like = (ocr_status == "done" and image_category in ("daily_report", "fault_notice"))
    triage_status = "other_pending"
    expires_at: str | None = add_hours_iso(received_at, 24)
    if is_report_like:
        expires_at = None
        triage_status = "report_ready"

    cur_img = conn.execute(
        """
        INSERT INTO line_image (
            line_message_id, webhook_event_id, line_message_key, inbox_id,
            image_set_id, image_set_index, image_set_total,
            file_path, mime_type, byte_size, sha256,
            image_category, khaeng_name, report_date,
            ocr_engine, ocr_status, ocr_json,
            triage_status, attached_fault_id, received_at, expires_at, is_unsent, deleted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 0, NULL)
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
            khaeng_norm or None,
            report_date or None,
            ocr_engine,
            ocr_status,
            json.dumps(ocr_obj, ensure_ascii=False) if ocr_obj is not None else None,
            triage_status,
            received_at,
            expires_at,
        ),
    )
    img_id = cur_img.lastrowid

    created_proposals: list[dict[str, Any]] = []
    has_registry = False
    if is_report_like and ocr_obj is not None:
        res_prop = _generate_and_store_ocr_proposals(
            conn,
            line_message_id=line_msg_id,
            line_image_id=img_id,
            image_set_id=image_set_id,
            ocr_obj=ocr_obj,
        )
        created_proposals = res_prop["created_proposals"]
        has_registry = bool(res_prop["generated"]["has_registry"])
        if not has_registry:
            conn.execute("UPDATE line_image SET triage_status = 'other_district' WHERE id = ?", (img_id,))

    img_row = conn.execute("SELECT * FROM line_image WHERE id = ?", (img_id,)).fetchone()
    return {
        "ok": True,
        "line_image": _serialize_line_image(img_row),
        "created_proposals": created_proposals,
        "has_registry": has_registry,
        "khaeng": khaeng_norm,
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


def build_bootstrap_payload(conn: sqlite3.Connection) -> dict[str, Any]:
    units = rows_to_dicts(conn.execute("SELECT * FROM unit_ton ORDER BY id").fetchall())
    gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 1 ORDER BY seq, id").fetchall())
    faults = rows_to_dicts(conn.execute("SELECT * FROM fault ORDER BY id").fetchall())
    progress = rows_to_dicts(conn.execute("SELECT * FROM fault_progress ORDER BY id").fetchall())
    proposals = rows_to_dicts(conn.execute("SELECT * FROM proposal ORDER BY id").fetchall())
    registry_history = rows_to_dicts(conn.execute("SELECT * FROM registry_history ORDER BY id DESC").fetchall())
    daily_confirmations = rows_to_dicts(conn.execute("SELECT * FROM daily_confirmation ORDER BY confirm_date DESC, id DESC").fetchall())
    line_messages = rows_to_dicts(conn.execute("SELECT id, webhook_event_id, line_message_id, group_id, sender_user_id, sender_display_name, message_kind, raw_text, received_at, is_edited, is_unsent FROM line_message ORDER BY id DESC").fetchall())
    line_images = [
        _serialize_line_image(r)
        for r in conn.execute(
            """
            SELECT id, line_message_id, webhook_event_id, line_message_key, inbox_id,
                   image_set_id, image_set_index, image_set_total, file_path, mime_type, byte_size,
                   image_category, khaeng_name, report_date, ocr_engine, ocr_status, ocr_json,
                   triage_status, attached_fault_id, received_at, expires_at, is_unsent, deleted_at
            FROM line_image
            ORDER BY received_at DESC, id DESC
            """
        ).fetchall()
    ]

    repeat_map = compute_repeat_faults(faults)
    for g in gates:
        rep = repeat_map.get(g["id"], {"is_repeat_fault": False, "count_in_30_days": 0})
        g["is_repeat_fault"] = rep["is_repeat_fault"]
        g["fault_count_in_30_days"] = rep["count_in_30_days"]

    return {
        "units": units,
        "gates": gates,
        "faults": faults,
        "fault_progress": progress,
        "proposals": proposals,
        "registry_history": registry_history,
        "daily_confirmations": daily_confirmations,
        "line_messages": line_messages,
        "line_images": line_images,
    }


def make_handler(ctx: AppContext) -> type[BaseHTTPRequestHandler]:
    class DemoHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # ป้องกัน log พังบน Windows console ถ้ามีข้อความภาษาไทย
            sys.stderr.write(f"[HTTP] {self.address_string()} - {format % args}\n")

        def send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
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

            if path == "/api/bootstrap":
                ctx.maybe_cleanup_expired_images()
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        payload = build_bootstrap_payload(conn)
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.OK, payload)
                return

            m_img_file = re.fullmatch(r"/api/line-images/(\d+)/file", path)
            if m_img_file:
                self._handle_get_line_image_file(int(m_img_file.group(1)))
                return

            if path == "/api/gates":
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 1 ORDER BY seq, id").fetchall())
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
                        g_row = conn.execute("SELECT * FROM gate WHERE id = ?", (gid,)).fetchone()
                        if not g_row:
                            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเครื่องกั้นที่ระบุ"})
                            return
                        faults = rows_to_dicts(conn.execute("SELECT * FROM fault WHERE gate_id = ? ORDER BY reported_at DESC, id DESC", (gid,)).fetchall())
                        for f in faults:
                            f["progress"] = rows_to_dicts(conn.execute("SELECT * FROM fault_progress WHERE fault_id = ? ORDER BY id", (f["id"],)).fetchall())
                        history = rows_to_dicts(conn.execute("SELECT * FROM registry_history WHERE gate_id = ? ORDER BY id DESC", (gid,)).fetchall())
                    finally:
                        conn.close()
                rep = compute_repeat_faults(faults).get(gid, {"is_repeat_fault": False, "count_in_30_days": 0})
                gate_dict = dict(g_row)
                gate_dict["is_repeat_fault"] = rep["is_repeat_fault"]
                gate_dict["fault_count_in_30_days"] = rep["count_in_30_days"]
                self.send_json(HTTPStatus.OK, {"gate": gate_dict, "faults": faults, "registry_history": history})
                return

            if path == "/api/faults":
                open_only = qs.get("open_only", ["0"])[0] == "1"
                sql = "SELECT f.*, g.km, g.between_stations, g.ton, g.gate_type, g.double_track FROM fault f JOIN gate g ON g.id = f.gate_id"
                if open_only:
                    sql += " WHERE f.cancel_telegram IS NULL"
                sql += " ORDER BY f.reported_at ASC, f.id ASC"
                with ctx.lock:
                    conn = ctx.connect()
                    try:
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
                        if status_filter:
                            rows = rows_to_dicts(conn.execute("SELECT * FROM proposal WHERE status = ? ORDER BY id", (status_filter,)).fetchall())
                        else:
                            rows = rows_to_dicts(conn.execute("SELECT * FROM proposal ORDER BY id").fetchall())
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.OK, {"proposals": rows})
                return

            # Static files: prototype/ at root plus allowlisted subdirs
            if path in ("/", "/index.html"):
                self.send_file(ctx.root / "prototype" / "index.html")
                return
            if path == "/data.js":
                self.send_file(ctx.root / "prototype" / "data.js")
                return

            rel = path.lstrip("/")
            first_seg = rel.split("/", 1)[0]
            if first_seg in ("prototype", "design", "docs"):
                target = (ctx.root / rel).resolve()
                if ctx.root.resolve() in target.parents or target == ctx.root.resolve():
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

            if path == "/api/reset":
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

            m_rev = re.fullmatch(r"/api/proposals/(\d+)/review", path)
            if m_rev:
                self._handle_review_proposal(int(m_rev.group(1)), data)
                return

            if path == "/api/daily-confirmations":
                self._handle_daily_confirmation(data)
                return

            if path == "/api/line-reports":
                self._handle_ingest_line_report(data)
                return

            if path == "/api/internal/line-images":
                self._handle_internal_ingest_image(data)
                return

            if path == "/api/internal/line-images/unsend":
                self._handle_internal_unsend_image(data)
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

        def _handle_get_line_image_file(self, image_id: int) -> None:
            with ctx.lock:
                conn = ctx.connect()
                try:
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

        def _handle_mark_image_as_report(self, image_id: int, data: dict[str, Any]) -> None:
            khaeng_override = str(data.get("khaeng_name") or "").strip() or None
            with ctx.lock:
                conn = ctx.connect()
                try:
                    img = conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone()
                    if not img or img["deleted_at"]:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบรูปภาพที่ระบุ"})
                        return
                    conn.execute(
                        "UPDATE line_image SET image_category = 'daily_report', expires_at = NULL WHERE id = ?",
                        (image_id,),
                    )
                    if img["line_message_id"]:
                        conn.execute(
                            "UPDATE line_message SET message_kind = 'daily_report' WHERE id = ?",
                            (img["line_message_id"],),
                        )
                    created_proposals: list[dict[str, Any]] = []
                    has_registry = False
                    ocr_obj = _parse_ocr_result(img["ocr_json"])
                    if ocr_obj is not None:
                        res_prop = _generate_and_store_ocr_proposals(
                            conn,
                            line_message_id=img["line_message_id"],
                            line_image_id=image_id,
                            image_set_id=img["image_set_id"],
                            ocr_obj=ocr_obj,
                            khaeng_override=khaeng_override,
                        )
                        created_proposals = res_prop["created_proposals"]
                        has_registry = bool(res_prop["generated"]["has_registry"])
                        eff_khaeng = res_prop["generated"]["khaeng"]
                        new_triage = "report_ready" if (has_registry or not eff_khaeng) else "other_district"
                        if eff_khaeng:
                            conn.execute(
                                "UPDATE line_image SET khaeng_name = ?, triage_status = ? WHERE id = ?",
                                (eff_khaeng, new_triage, image_id),
                            )
                        else:
                            conn.execute("UPDATE line_image SET triage_status = ? WHERE id = ?", (new_triage, image_id))
                    else:
                        if khaeng_override:
                            eff_khaeng = plr.normalize_khaeng_name(khaeng_override, _known_khaengs(conn))
                            conn.execute(
                                "UPDATE line_image SET khaeng_name = ?, triage_status = 'report_ready' WHERE id = ?",
                                (eff_khaeng, image_id),
                            )
                        else:
                            conn.execute("UPDATE line_image SET triage_status = 'report_ready' WHERE id = ?", (image_id,))
                    ctx.commit_and_export(conn)
                    updated_img = _serialize_line_image(conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone())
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
                    img = conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone()
                    if not img or img["deleted_at"]:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบรูปภาพที่ระบุ"})
                        return
                    gate_row = conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone() if gate_id else None
                    if gate_id and not gate_row:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเครื่องกั้นที่ระบุ"})
                        return
                    open_fault = (
                        conn.execute("SELECT * FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (gate_id,)).fetchone()
                        if gate_id
                        else None
                    )
                    khaeng = (
                        (gate_row["khaeng"] if gate_row else None)
                        or plr.normalize_khaeng_name(data.get("khaeng_name") or img["khaeng_name"], _known_khaengs(conn))
                        or "ขอนแก่น"
                    )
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
                                sender_display_name, message_kind, raw_text, received_at, is_edited, is_unsent, raw_webhook_json
                            ) VALUES (NULL, ?, NULL, NULL, 'สร้างข้อเสนอจากรูป', 'daily_report', '[รูปภาพ]', ?, 0, 0, NULL)
                            """,
                            (img["line_message_key"], ts),
                        )
                        line_msg_id = cur_m.lastrowid
                    cur_p = conn.execute(
                        """
                        INSERT INTO proposal (
                            line_message_id, line_image_id, image_set_id, khaeng_name,
                            proposal_kind, registry_change_kind, gate_id, fault_id, raw_km,
                            km_match_status, km_diff_meters, proposed_payload_json, status
                        ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, 0, ?, 'pending')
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
                        ),
                    )
                    conn.execute(
                        "UPDATE line_image SET image_category = 'daily_report', triage_status = 'report_ready', expires_at = NULL, line_message_id = ? WHERE id = ?",
                        (line_msg_id, image_id),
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
            actor = str(data.get("actor") or "สสญ.ขอ.").strip()
            ts = now_iso()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    img = conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone()
                    if not img or img["deleted_at"]:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบรูปภาพที่ระบุ"})
                        return
                    f_row = conn.execute("SELECT * FROM fault WHERE id = ?", (fault_id,)).fetchone()
                    if not f_row:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเหตุขัดข้องที่ระบุ"})
                        return
                    file_url = f"/api/line-images/{image_id}/file"
                    conn.execute(
                        "UPDATE line_image SET attached_fault_id = ?, triage_status = 'attached_to_fault', expires_at = NULL WHERE id = ?",
                        (fault_id, image_id),
                    )
                    if not f_row["photo_path"]:
                        conn.execute(
                            "UPDATE fault SET photo_path = ?, updated_by = ?, updated_at = ? WHERE id = ?",
                            (file_url, actor, ts, fault_id),
                        )
                    ctx.commit_and_export(conn)
                    updated_img = _serialize_line_image(conn.execute("SELECT * FROM line_image WHERE id = ?", (image_id,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, "line_image": updated_img})

        def _handle_maintenance_cleanup(self) -> None:
            with ctx.lock:
                conn = ctx.connect()
                try:
                    res = run_image_retention_cleanup(conn, ctx.images_dir)
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"ok": True, **res})

        def _handle_create_fault(self, data: dict[str, Any]) -> None:
            gate_id = data.get("gate_id")
            if not isinstance(gate_id, int):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาเลือกเครื่องกั้นจากทะเบียน (gate_id)"})
                return
            required = ("report_telegram", "reported_at", "symptom", "cause", "usability", "watchkeeper_status", "repair_status")
            missing = [k for k in required if not str(data.get(k) or "").strip()]
            if missing:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": f"กรุณากรอกข้อมูลให้ครบ: {', '.join(missing)}"})
                return

            reported_iso = parse_date_to_iso(data["reported_at"]) or str(data["reported_at"]).strip()
            actor = str(data.get("actor") or "สสญ.ขอ.").strip()
            ts = now_iso()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    gate = conn.execute("SELECT * FROM gate WHERE id = ?", (gate_id,)).fetchone()
                    if not gate:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเครื่องกั้นในทะเบียน"})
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
                            source_channel, created_by, created_at, updated_by, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'web', ?, ?, ?, ?)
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
                        ),
                    )
                    fid = cur.lastrowid
                    conn.execute(
                        """
                        INSERT INTO fault_progress (
                            fault_id, repair_status, usability, watchkeeper_status,
                            related_telegram, note, source_channel, recorded_by, recorded_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'web', ?, ?)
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
                        ),
                    )
                    conn.execute("UPDATE gate SET gate_status = 'ชำรุด', updated_at = ? WHERE id = ?", (ts, gate_id))
                    ctx.commit_and_export(conn)
                    fault = dict(conn.execute("SELECT * FROM fault WHERE id = ?", (fid,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.CREATED, {"fault": fault})

        def _handle_add_progress(self, fault_id: int, data: dict[str, Any]) -> None:
            actor = str(data.get("actor") or "สสญ.ขอ.").strip()
            ts = now_iso()
            with ctx.lock:
                conn = ctx.connect()
                try:
                    f = conn.execute("SELECT * FROM fault WHERE id = ?", (fault_id,)).fetchone()
                    if not f:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเหตุขัดข้องที่ระบุ"})
                        return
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
                            related_telegram, note, source_channel, recorded_by, recorded_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'web', ?, ?)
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
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE fault
                        SET repair_status = ?, usability = ?, watchkeeper_status = ?,
                            police_report_no = ?, damage_party = ?, updated_by = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (repair_status, usability, watchkeeper, police_no, damage_party, actor, ts, fault_id),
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
            actor = str(data.get("actor") or "สสญ.ขอ.").strip()
            ts = now_iso()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    f = conn.execute("SELECT * FROM fault WHERE id = ?", (fault_id,)).fetchone()
                    if not f:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเหตุขัดข้องที่ระบุ"})
                        return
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
                            spare_parts = ?, repair_status = 'แก้ไขแล้ว', updated_by = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            str(data["cancel_telegram"]).strip(),
                            cancelled_iso,
                            str(data["repair_detail"]).strip(),
                            spare_parts,
                            actor,
                            ts,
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
            actor = str(data.get("reviewed_by") or "สสญ.ขอ.").strip()
            review_note = data.get("review_note")
            edits = data.get("edits") if isinstance(data.get("edits"), dict) else {}
            choice = str(data.get("choice") or "").strip()
            ts = now_iso()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    prop = conn.execute("SELECT * FROM proposal WHERE id = ?", (proposal_id,)).fetchone()
                    if not prop:
                        self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบข้อเสนอที่ระบุ"})
                        return
                    if prop["status"] != "pending":
                        self.send_json(HTTPStatus.CONFLICT, {"error": f"ข้อเสนอนี้ถูกดำเนินการแล้ว ({prop['status']})"})
                        return

                    if action == "dismiss":
                        conn.execute(
                            "UPDATE proposal SET status = 'dismissed', reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
                            (actor, ts, review_note, proposal_id),
                        )
                        ctx.commit_and_export(conn)
                        updated = dict(conn.execute("SELECT * FROM proposal WHERE id = ?", (proposal_id,)).fetchone())
                        self.send_json(HTTPStatus.OK, {"proposal": updated})
                        return

                    payload = json.loads(prop["proposed_payload_json"])
                    pkind = prop["proposal_kind"]
                    msg_row = conn.execute(
                        "SELECT received_at, message_kind, raw_text FROM line_message WHERE id = ?",
                        (prop["line_message_id"],),
                    ).fetchone()
                    img_row = (
                        conn.execute(
                            "SELECT id, report_date, khaeng_name FROM line_image WHERE id = ?",
                            (prop["line_image_id"],),
                        ).fetchone()
                        if prop["line_image_id"]
                        else None
                    )
                    img_photo_url = f"/api/line-images/{prop['line_image_id']}/file" if prop["line_image_id"] else None
                    source_date = msg_row["received_at"][:10] if msg_row else ts[:10]
                    confirm_date = source_date
                    if img_row and img_row["report_date"]:
                        confirm_date = parse_date_to_iso(img_row["report_date"]) or source_date
                    elif msg_row and msg_row["message_kind"] == "daily_report":
                        m_rd = re.search(r"ประจำวันที่\s*(\d{1,2}\s*[^\d\s]+\s*\d{2,4})", plr.to_arabic(msg_row["raw_text"]))
                        if m_rd:
                            confirm_date = parse_date_to_iso(m_rd.group(1)) or source_date

                    if pkind == "registry_change":
                        rkind = prop["registry_change_kind"]
                        target_gate_id = edits.get("gate_id") or prop["gate_id"]
                        if rkind == "status_change" and target_gate_id:
                            if choice == "open_fault":
                                # กรณี "รอจัดซื้อจัดจ้างทดแทน" -> เปิดเหตุขัดข้อง (รออะไหล่) แทนการตั้ง gate_status = 'ไม่ได้ใช้งาน'
                                existing = conn.execute("SELECT id FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (target_gate_id,)).fetchone()
                                if existing:
                                    self.send_json(HTTPStatus.CONFLICT, {"error": "เครื่องกั้นนี้มีเหตุขัดข้องเปิดค้างอยู่แล้ว"})
                                    return
                                cur_f = conn.execute(
                                    """
                                    INSERT INTO fault (
                                        gate_id, report_telegram, reported_at, symptom, cause,
                                        usability, watchkeeper_status, repair_status, photo_path,
                                        source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at
                                    ) VALUES (?, ?, ?, ?, ?, 'ใช้ไม่ได้', 'ไม่ต้องจัด', 'รออะไหล่', ?, 'line', ?, ?, ?, ?, ?)
                                    """,
                                    (
                                        target_gate_id,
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
                                    ),
                                )
                                conn.execute(
                                    """
                                    INSERT INTO fault_progress (
                                        fault_id, repair_status, usability, watchkeeper_status,
                                        note, source_channel, source_proposal_id, recorded_by, recorded_at
                                    ) VALUES (?, 'รออะไหล่', 'ใช้ไม่ได้', 'ไม่ต้องจัด', ?, 'line', ?, ?, ?)
                                    """,
                                    (cur_f.lastrowid, review_note or "ส่งเรื่องจัดซื้อจัดจ้างทดแทน", proposal_id, actor, ts),
                                )
                                conn.execute("UPDATE gate SET gate_status = 'ชำรุด', updated_at = ? WHERE id = ?", (ts, target_gate_id))
                            else:
                                g_row = conn.execute("SELECT gate_status FROM gate WHERE id = ?", (target_gate_id,)).fetchone()
                                new_val = edits.get("new_value") or payload.get("new_value") or "ไม่ได้ใช้งาน"
                                old_val = g_row["gate_status"] if g_row else payload.get("old_value")
                                conn.execute("UPDATE gate SET gate_status = ?, updated_at = ? WHERE id = ?", (new_val, ts, target_gate_id))
                                conn.execute(
                                    """
                                    INSERT INTO registry_history (
                                        gate_id, proposal_id, line_message_id, change_kind,
                                        field_name, old_value, new_value, source_date, confirmed_by, confirmed_at
                                    ) VALUES (?, ?, ?, 'status_change', 'gate_status', ?, ?, ?, ?, ?)
                                    """,
                                    (target_gate_id, proposal_id, prop["line_message_id"], old_val, new_val, source_date, actor, ts),
                                )
                        elif rkind in ("update_field", "retire_gate") and target_gate_id:
                            field_name = edits.get("field") or payload.get("field") or ("is_active" if rkind == "retire_gate" else "note")
                            allowed_fields = {"km", "ton", "between_stations", "gate_type", "double_track", "caretaker", "warranty", "gate_status", "is_active", "note"}
                            if field_name not in allowed_fields:
                                self.send_json(HTTPStatus.BAD_REQUEST, {"error": f"ไม่อนุญาตให้แก้ไขช่อง {field_name}"})
                                return
                            g_row = conn.execute(f"SELECT {field_name} FROM gate WHERE id = ?", (target_gate_id,)).fetchone()
                            old_val = str(g_row[0]) if g_row else ""
                            new_val = edits.get("new_value", payload.get("new_value", 0 if rkind == "retire_gate" else ""))
                            conn.execute(f"UPDATE gate SET {field_name} = ?, updated_at = ? WHERE id = ?", (new_val, ts, target_gate_id))
                            conn.execute(
                                """
                                INSERT INTO registry_history (
                                    gate_id, proposal_id, line_message_id, change_kind,
                                    field_name, old_value, new_value, source_date, confirmed_by, confirmed_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (target_gate_id, proposal_id, prop["line_message_id"], rkind, field_name, old_val, str(new_val), source_date, actor, ts),
                            )

                    elif pkind == "open_fault":
                        target_gate_id = edits.get("gate_id") or prop["gate_id"]
                        if not target_gate_id:
                            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "ต้องระบุ gate_id ที่คนแขวงเลือกก่อนยืนยัน"})
                            return
                        merged = {**payload, **edits}
                        is_closed_today = bool(merged.get("is_closed_today"))
                        existing = conn.execute("SELECT id FROM fault WHERE gate_id = ? AND cancel_telegram IS NULL", (target_gate_id,)).fetchone()
                        if existing and not is_closed_today:
                            self.send_json(HTTPStatus.CONFLICT, {"error": "เครื่องกั้นนี้มีเหตุขัดข้องเปิดค้างอยู่แล้ว"})
                            return
                        rep_iso = parse_date_to_iso(merged.get("reported_at")) or merged.get("reported_at") or source_date
                        if is_closed_today:
                            cancel_tel = merged.get("cancel_telegram") or merged.get("report_telegram") or "แก้ไขแล้วในวันเดียว"
                            cur_f = conn.execute(
                                """
                                INSERT INTO fault (
                                    gate_id, report_telegram, reported_at, symptom, cause,
                                    usability, watchkeeper_status, repair_status, photo_path,
                                    cancel_telegram, cancelled_at, repair_detail, spare_parts,
                                    source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'แก้ไขแล้ว', ?, ?, ?, ?, ?, 'line', ?, ?, ?, ?, ?)
                                """,
                                (
                                    target_gate_id,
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
                                    proposal_id,
                                    actor,
                                    ts,
                                    actor,
                                    ts,
                                ),
                            )
                        else:
                            cur_f = conn.execute(
                                """
                                INSERT INTO fault (
                                    gate_id, report_telegram, reported_at, symptom, cause,
                                    usability, watchkeeper_status, repair_status, photo_path,
                                    source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'line', ?, ?, ?, ?, ?)
                                """,
                                (
                                    target_gate_id,
                                    merged.get("report_telegram") or "—",
                                    rep_iso,
                                    merged.get("symptom") or "ยังไม่ระบุ",
                                    merged.get("cause") or "ไม่ทราบสาเหตุ",
                                    merged.get("usability") or "ใช้ไม่ได้",
                                    merged.get("watchkeeper_status") or "ยังไม่ระบุ",
                                    merged.get("repair_status") or "รอดำเนินการ",
                                    merged.get("photo_path") or img_photo_url,
                                    proposal_id,
                                    actor,
                                    ts,
                                    actor,
                                    ts,
                                ),
                            )
                            conn.execute(
                                """
                                INSERT INTO fault_progress (
                                    fault_id, repair_status, usability, watchkeeper_status,
                                    related_telegram, note, source_channel, source_proposal_id, recorded_by, recorded_at
                                ) VALUES (?, ?, ?, ?, ?, ?, 'line', ?, ?, ?)
                                """,
                                (
                                    cur_f.lastrowid,
                                    merged.get("repair_status") or "รอดำเนินการ",
                                    merged.get("usability") or "ใช้ไม่ได้",
                                    merged.get("watchkeeper_status") or "ยังไม่ระบุ",
                                    merged.get("report_telegram"),
                                    merged.get("note") or "ยืนยันจากข้อเสนอ LINE",
                                    proposal_id,
                                    actor,
                                    ts,
                                ),
                            )
                            conn.execute("UPDATE gate SET gate_status = 'ชำรุด', updated_at = ? WHERE id = ?", (ts, target_gate_id))

                    elif pkind == "fault_progress":
                        fid = edits.get("fault_id") or prop["fault_id"]
                        if not fid:
                            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "ไม่พบ fault_id ของความคืบหน้า"})
                            return
                        f_row = conn.execute("SELECT * FROM fault WHERE id = ?", (fid,)).fetchone()
                        if not f_row:
                            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเหตุขัดข้องเดิม"})
                            return
                        merged = {**payload, **edits}
                        r_stat = merged.get("repair_status") or f_row["repair_status"]
                        u_stat = merged.get("usability") or f_row["usability"]
                        w_stat = merged.get("watchkeeper_status") or f_row["watchkeeper_status"]
                        conn.execute(
                            """
                            INSERT INTO fault_progress (
                                fault_id, repair_status, usability, watchkeeper_status,
                                related_telegram, note, source_channel, source_proposal_id, recorded_by, recorded_at
                            ) VALUES (?, ?, ?, ?, ?, ?, 'line', ?, ?, ?)
                            """,
                            (fid, r_stat, u_stat, w_stat, merged.get("related_telegram"), merged.get("note"), proposal_id, actor, ts),
                        )
                        conn.execute(
                            "UPDATE fault SET repair_status = ?, usability = ?, watchkeeper_status = ?, updated_by = ?, updated_at = ? WHERE id = ?",
                            (r_stat, u_stat, w_stat, actor, ts, fid),
                        )

                    conn.execute(
                        "UPDATE proposal SET status = 'confirmed', reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
                        (actor, ts, review_note, proposal_id),
                    )
                    if msg_row and msg_row["message_kind"] == "daily_report":
                        confirm_khaeng = prop["khaeng_name"] or (img_row["khaeng_name"] if img_row else None) or "ขอนแก่น"
                        conn.execute(
                            """
                            INSERT INTO daily_confirmation (khaeng, confirm_date, method, line_message_id, confirmed_by, confirmed_at)
                            VALUES (?, ?, 'line_import', ?, ?, ?)
                            ON CONFLICT(khaeng, confirm_date) DO UPDATE SET
                                method = excluded.method,
                                line_message_id = excluded.line_message_id,
                                confirmed_by = excluded.confirmed_by,
                                confirmed_at = excluded.confirmed_at
                            """,
                            (confirm_khaeng, confirm_date, prop["line_message_id"], actor, ts),
                        )
                    ctx.commit_and_export(conn)
                    updated = dict(conn.execute("SELECT * FROM proposal WHERE id = ?", (proposal_id,)).fetchone())
                finally:
                    conn.close()
            self.send_json(HTTPStatus.OK, {"proposal": updated})

        def _handle_ingest_line_report(self, data: dict[str, Any]) -> None:
            raw_text = str(data.get("raw_text") or "").strip()
            if not raw_text:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "กรุณาวางข้อความรายงานประจำวัน"})
                return
            sender = str(data.get("sender_display_name") or "วางข้อความในเว็บ").strip()
            ts = now_iso()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    cur_msg = conn.execute(
                        """
                        INSERT INTO line_message (
                            webhook_event_id, line_message_id, group_id,
                            sender_user_id, sender_display_name, message_kind,
                            raw_text, received_at, is_edited, is_unsent, raw_webhook_json
                        ) VALUES (NULL, NULL, NULL, NULL, ?, 'daily_report', ?, ?, 0, 0, NULL)
                        """,
                        (sender, raw_text, ts),
                    )
                    msg_id = cur_msg.lastrowid
                    ingest_res = ingest_daily_report_into_db(conn, msg_id, raw_text)
                    ctx.commit_and_export(conn)
                    msg_row = dict(conn.execute("SELECT * FROM line_message WHERE id = ?", (msg_id,)).fetchone())
                finally:
                    conn.close()

            self.send_json(
                HTTPStatus.CREATED,
                {
                    "line_message": msg_row,
                    "report_date": ingest_res["report_date"],
                    "items_count": ingest_res["items_count"],
                    "proposals": ingest_res["created_proposals"],
                },
            )

        def _handle_daily_confirmation(self, data: dict[str, Any]) -> None:
            khaeng = str(data.get("khaeng") or "ขอนแก่น").strip()
            confirm_date = parse_date_to_iso(data.get("confirm_date")) or str(data.get("confirm_date") or dt.date.today().isoformat()).strip()
            method = str(data.get("method") or "").strip()
            if method not in ("line_import", "no_new_fault"):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "method ต้องเป็น 'line_import' หรือ 'no_new_fault'"})
                return
            actor = str(data.get("confirmed_by") or "สสญ.ขอ.").strip()
            line_msg_id = data.get("line_message_id")
            ts = now_iso()

            with ctx.lock:
                conn = ctx.connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO daily_confirmation (khaeng, confirm_date, method, line_message_id, confirmed_by, confirmed_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(khaeng, confirm_date) DO UPDATE SET
                            method = excluded.method,
                            line_message_id = excluded.line_message_id,
                            confirmed_by = excluded.confirmed_by,
                            confirmed_at = excluded.confirmed_at
                        """,
                        (khaeng, confirm_date, method, line_msg_id, actor, ts),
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
                            cur_msg = conn.execute(
                                """
                                INSERT INTO line_message (
                                    webhook_event_id, line_message_id, group_id,
                                    sender_user_id, sender_display_name, message_kind,
                                    raw_text, received_at, is_edited, is_unsent, raw_webhook_json
                                ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, 0, 0, ?)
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
                                ),
                            )
                            if kind == "daily_report":
                                ingest_daily_report_into_db(conn, cur_msg.lastrowid, text)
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


def serve(port: int = 8000, host: str = "127.0.0.1", data_dir: pathlib.Path | None = None) -> None:
    _load_runtime_env(data_dir)
    ctx = AppContext(root=ROOT, data_dir=data_dir)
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
    args = parser.parse_args()

    data_dir = pathlib.Path(args.data_dir) if args.data_dir else None

    if args.reset:
        _load_runtime_env(data_dir)
        ctx = AppContext(root=ROOT, data_dir=data_dir)
        summary = ctx.reset_db()
        print(f"[OK] เริ่มใหม่เรียบร้อย: {summary['khonkaen_gates']} เครื่อง, {summary['initial_proposals_count']} ข้อเสนอ")
        print(f"     ฐานข้อมูล SQLite: {ctx.db_path}")
        print(f"     โฟลเดอร์รูปรายงาน: {ctx.images_dir}")
        return

    serve(port=args.port, host=args.host, data_dir=data_dir)


if __name__ == "__main__":
    main()

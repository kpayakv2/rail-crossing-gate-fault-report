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
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, val)


def now_iso() -> str:
    tz = dt.timezone(dt.timedelta(hours=7))
    return dt.datetime.now(tz).isoformat(timespec="seconds")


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


class AppContext:
    def __init__(
        self,
        root: pathlib.Path = ROOT,
        data_dir: pathlib.Path | None = None,
        db_path: pathlib.Path | None = None,
        images_dir: pathlib.Path | None = None,
        sql_path: pathlib.Path | None = None,
        channel_secret: str | None = None,
    ) -> None:
        self.root = root
        self.data_dir = pathlib.Path(data_dir) if data_dir is not None else default_data_dir()
        self.db_path = pathlib.Path(db_path) if db_path is not None else (self.data_dir / "khonkaen.db")
        self.images_dir = pathlib.Path(images_dir) if images_dir is not None else (self.data_dir / "images")
        # ฐานข้อมูลตอนรันจริงต้องไม่เขียนกลับลง data/khonkaen.sql (ใช้ส่งออกเฉพาะตอนทดสอบหรือระบุ sql_path ชัดเจน)
        self.sql_path = pathlib.Path(sql_path) if sql_path is not None else None
        self.channel_secret = channel_secret
        self.lock = threading.Lock()
        self.ensure_db()

    def get_secret(self) -> str:
        if self.channel_secret is not None:
            return self.channel_secret
        return os.environ.get("LINE_CHANNEL_SECRET", "")

    def ensure_db(self) -> None:
        self.images_dir.mkdir(parents=True, exist_ok=True)
        if not self.db_path.exists():
            init_db.init_database(
                root=self.root,
                db_path=self.db_path,
                sql_path=self.sql_path,
                export_sql_file=(self.sql_path is not None),
            )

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


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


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

    existing_pending = conn.execute(
        "SELECT proposal_kind, registry_change_kind, gate_id, raw_km, proposed_payload_json FROM proposal WHERE status = 'pending'"
    ).fetchall()
    seen_keys: set[tuple[Any, ...]] = set()
    for row in existing_pending:
        p_kind = row["proposal_kind"]
        if p_kind == "registry_change":
            payload_obj = json.loads(row["proposed_payload_json"])
            seen_keys.add((p_kind, row["registry_change_kind"], row["gate_id"], payload_obj.get("gate_type")))
        else:
            seen_keys.add((p_kind, row["gate_id"], row["raw_km"]))

    created: list[dict[str, Any]] = []
    for p in generated["proposals"]:
        p_kind = p["proposal_kind"]
        if p_kind == "registry_change":
            key: tuple[Any, ...] = (p_kind, p["registry_change_kind"], p["gate_id"], p["proposed_payload"].get("gate_type"))
        else:
            key = (p_kind, p["gate_id"], p["raw_km"])
        if key in seen_keys:
            continue
        seen_keys.add(key)

        cur = conn.execute(
            """
            INSERT INTO proposal (
                line_message_id, proposal_kind, registry_change_kind,
                gate_id, fault_id, raw_km, km_match_status, km_diff_meters,
                proposed_payload_json, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
            """,
            (
                line_message_id,
                p_kind,
                p.get("registry_change_kind"),
                p.get("gate_id"),
                p.get("fault_id"),
                p.get("raw_km"),
                p.get("km_match_status"),
                p.get("km_diff_meters"),
                json.dumps(p["proposed_payload"], ensure_ascii=False),
            ),
        )
        created.append(dict(conn.execute("SELECT * FROM proposal WHERE id = ?", (cur.lastrowid,)).fetchone()))

    return {
        "report_date": generated["report_date"],
        "items_count": generated["items_count"],
        "created_proposals": created,
    }


def build_bootstrap_payload(conn: sqlite3.Connection) -> dict[str, Any]:
    units = rows_to_dicts(conn.execute("SELECT * FROM unit_ton ORDER BY id").fetchall())
    gates = rows_to_dicts(conn.execute("SELECT * FROM gate WHERE is_active = 1 ORDER BY seq, id").fetchall())
    faults = rows_to_dicts(conn.execute("SELECT * FROM fault ORDER BY id").fetchall())
    progress = rows_to_dicts(conn.execute("SELECT * FROM fault_progress ORDER BY id").fetchall())
    proposals = rows_to_dicts(conn.execute("SELECT * FROM proposal ORDER BY id").fetchall())
    registry_history = rows_to_dicts(conn.execute("SELECT * FROM registry_history ORDER BY id DESC").fetchall())
    daily_confirmations = rows_to_dicts(conn.execute("SELECT * FROM daily_confirmation ORDER BY confirm_date DESC, id DESC").fetchall())
    line_messages = rows_to_dicts(conn.execute("SELECT id, webhook_event_id, line_message_id, group_id, sender_user_id, sender_display_name, message_kind, raw_text, received_at, is_edited, is_unsent FROM line_message ORDER BY id DESC").fetchall())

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
                with ctx.lock:
                    conn = ctx.connect()
                    try:
                        payload = build_bootstrap_payload(conn)
                    finally:
                        conn.close()
                self.send_json(HTTPStatus.OK, payload)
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

            self.send_json(HTTPStatus.NOT_FOUND, {"error": "ไม่พบเส้นทางที่ร้องขอ"})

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
                    source_date = msg_row["received_at"][:10] if msg_row else ts[:10]
                    confirm_date = source_date
                    if msg_row and msg_row["message_kind"] == "daily_report":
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
                                        usability, watchkeeper_status, repair_status,
                                        source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at
                                    ) VALUES (?, ?, ?, ?, ?, 'ใช้ไม่ได้', 'ไม่ต้องจัด', 'รออะไหล่', 'line', ?, ?, ?, ?, ?)
                                    """,
                                    (
                                        target_gate_id,
                                        edits.get("report_telegram") or "จากรายงาน LINE",
                                        edits.get("reported_at") or source_date,
                                        edits.get("symptom") or "อื่นๆ",
                                        edits.get("cause") or "โจรกรรม/ทำลายทรัพย์สิน",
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
                                    usability, watchkeeper_status, repair_status,
                                    cancel_telegram, cancelled_at, repair_detail, spare_parts,
                                    source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'แก้ไขแล้ว', ?, ?, ?, ?, 'line', ?, ?, ?, ?, ?)
                                """,
                                (
                                    target_gate_id,
                                    merged.get("report_telegram") or "—",
                                    rep_iso,
                                    merged.get("symptom") or "ยังไม่ระบุ",
                                    merged.get("cause") or "ไม่ทราบสาเหตุ",
                                    merged.get("usability") or "ใช้ไม่ได้",
                                    merged.get("watchkeeper_status") or "ไม่ต้องจัด",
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
                                    usability, watchkeeper_status, repair_status,
                                    source_channel, source_proposal_id, created_by, created_at, updated_by, updated_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'line', ?, ?, ?, ?, ?)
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
                        conn.execute(
                            """
                            INSERT INTO daily_confirmation (khaeng, confirm_date, method, line_message_id, confirmed_by, confirmed_at)
                            VALUES ('ขอนแก่น', ?, 'line_import', ?, ?, ?)
                            ON CONFLICT(khaeng, confirm_date) DO UPDATE SET
                                method = excluded.method,
                                line_message_id = excluded.line_message_id,
                                confirmed_by = excluded.confirmed_by,
                                confirmed_at = excluded.confirmed_at
                            """,
                            (confirm_date, prop["line_message_id"], actor, ts),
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
                                row = conn.execute("SELECT id FROM line_message WHERE line_message_id = ?", (mid,)).fetchone()
                                if row:
                                    conn.execute(
                                        "UPDATE line_message SET is_unsent = 1, raw_text = '[ยกเลิกข้อความ]', raw_webhook_json = NULL WHERE id = ?",
                                        (row["id"],),
                                    )
                                    conn.execute(
                                        "UPDATE proposal SET status = 'withdrawn' WHERE line_message_id = ? AND status = 'pending'",
                                        (row["id"],),
                                    )
                                    unsent += 1
                    ctx.commit_and_export(conn)
                finally:
                    conn.close()

            self.send_json(HTTPStatus.OK, {"ok": True, "stored": stored, "unsent": unsent})

    return DemoHandler


def serve(port: int = 8000, host: str = "127.0.0.1", data_dir: pathlib.Path | None = None) -> None:
    load_dotenv(ROOT / ".env")
    ctx = AppContext(root=ROOT, data_dir=data_dir)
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
        load_dotenv(ROOT / ".env")
        ctx = AppContext(root=ROOT, data_dir=data_dir)
        summary = ctx.reset_db()
        print(f"[OK] เริ่มใหม่เรียบร้อย: {summary['khonkaen_gates']} เครื่อง, {summary['initial_proposals_count']} ข้อเสนอ")
        print(f"     ฐานข้อมูล SQLite: {ctx.db_path}")
        print(f"     โฟลเดอร์รูปรายงาน: {ctx.images_dir}")
        return

    serve(port=args.port, host=args.host, data_dir=data_dir)


if __name__ == "__main__":
    main()

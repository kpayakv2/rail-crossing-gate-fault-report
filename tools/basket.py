#!/usr/bin/env python3
"""ตะกร้าส่งแอปแขวง: คิวทางเดียวจาก SQLite (ฐานหลัก) ไปยัง Google Sheet ของแอปแขวง"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import urllib.error
import urllib.request
from typing import Any

from telegram_reader import is_telegram_number

TZ_BKK = dt.timezone(dt.timedelta(hours=7))

BASKET_SHEET_HEADERS: list[str] = [
    "BasketID",
    "CreatedAt",
    "Action",
    "Level",
    "PointID",
    "ItemRef",
    "Text",
    "Cause",
    "Usability",
    "Watchkeeper",
    "RepairStatus",
    "Note",
    "NotifiedAt",
    "Tg1From",
    "Tg1No",
    "Tg1Date",
    "Tg2From",
    "Tg2No",
    "Tg2Date",
    "RepairDetail",
    "SpareParts",
    "PoliceReportNo",
    "Counterparty",
    "HasDamage",
    "DamageAmount",
    "PhotoUrls",
    "Status",
    "ProcessedAt",
    "Error",
    "RepairText",  # คอลัมน์ที่ 30 ต่อท้ายคอลัมน์เดิม เพื่อไม่ให้ดัชนีของช่องอื่นเลื่อน
    "PointKind",  # คอลัมน์ที่ 31: barrier = แถว BarrierPoints, station = แถว Stations (งานสัญญาณ) ของแอปแขวง
]

# `RepairItems[].text` ของแอปแขวง (โปรเจกต์ B) เป็นบรรทัดเดียว ≤ 300 ตัวอักษร และตัดเงียบเมื่อเกิน
# (`REPAIR_TEXT_MAX_` ใน InfraCode) เราประกอบข้อความให้ครบในตะกร้า แอปแขวงจึงแค่คัดลอกไปใช้
REPAIR_TEXT_MAX = 300
_REPAIR_TEXT_SEP = " | "
# ลำดับความสำคัญ: ช่องท้ายสุดถูกตัดก่อนเมื่อข้อความยาวเกิน (ข้อความหลัก = อาการ/รายการซ่อม ไม่มีป้ายนำหน้า)
_REPAIR_TEXT_FIELDS: tuple[tuple[str, str], ...] = (
    ("usability", "สภาพการใช้งาน"),
    ("watchkeeper", "จัดคนเฝ้า"),
    ("repair_status", "สถานะงานซ่อม"),
    ("cause", "สาเหตุ"),
    ("note", "หมายเหตุ"),
)

_THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
_PLACEHOLDER_TG = ("—", "-", "ไม่มี", "ไม่มีข้อมูล", "แก้ไขแล้ว", "จากรายงาน")


def _now_iso() -> str:
    return dt.datetime.now(TZ_BKK).isoformat(timespec="seconds")


def split_telegram(raw: str | None) -> tuple[str, str]:
    """แยกเลขโทรเลขเป็น (ต้นทาง, เลขที่) เช่น 'อง.91' -> ('อง.', '91'), 'มสน.พท. 02' -> ('มสน.พท.', '02')"""
    s = (raw or "").translate(_THAI_DIGITS).strip()
    if not is_telegram_number(s) or any(s.startswith(p) for p in _PLACEHOLDER_TG):
        return "", ""
    s = re.sub(r"^(?:โทรเลข)?\s*(?:เลข)?ที่\s*", "", s)
    if m := re.match(r"^(\d+(?:/\d+)?)(?:\s|$|ลว)", s):
        return "", m.group(1)
    m = re.match(r"^([ก-ฮะ-์A-Za-z.]+(?:\s+[ก-ฮะ-์A-Za-z.]+)*?)\s*(?:เลขที่|ที่)?\s*(\d+(?:/\d+)?)(?:\s|$|ลว)", s)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", ""


def parse_damage(raw: str | None) -> tuple[str, str]:
    """แยกข้อความความเสียหายเป็น (มี/ไม่มี, มูลค่า) เช่น '8,500 บาท' -> ('มี', '8,500')"""
    s = (raw or "").translate(_THAI_DIGITS).strip()
    if not s or s == "ไม่มีข้อมูล":
        return "", ""
    if s.startswith("ไม่มี") or s.startswith("ไม่เสียหาย"):
        return "ไม่มี", ""
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)", s)
    if m:
        return "มี", m.group(1)
    if s == "มี":
        return "มี", ""
    return "มี", s


def _next_basket_id(conn: sqlite3.Connection, created_at: str) -> str:
    ymd = created_at[:10].replace("-", "")
    if len(ymd) != 8 or not ymd.isdigit():
        ymd = dt.datetime.now(TZ_BKK).strftime("%Y%m%d")
    prefix = f"BSK-{ymd}-"
    row = conn.execute(
        "SELECT basket_id FROM app_basket WHERE basket_id LIKE ? ORDER BY id DESC LIMIT 1",
        (prefix + "%",),
    ).fetchone()
    seq = 1
    if row:
        tail = str(row[0]).rsplit("-", 1)[-1]
        if tail.isdigit():
            seq = int(tail) + 1
    while conn.execute("SELECT 1 FROM app_basket WHERE basket_id = ?", (f"{prefix}{seq:04d}",)).fetchone():
        seq += 1
    return f"{prefix}{seq:04d}"


def enqueue_basket(
    conn: sqlite3.Connection,
    *,
    khaeng: str,
    action: str,
    level: str,
    gate_id: int | None = None,
    fault_id: int | None = None,
    repair_item_id: int | None = None,
    station_item_id: int | None = None,
    source_line_message_id: int | None = None,
    source_proposal_id: int | None = None,
    item_ref: str | None = None,
    text_body: str | None = None,
    cause: str | None = None,
    usability: str | None = None,
    watchkeeper: str | None = None,
    repair_status: str | None = None,
    note: str | None = None,
    notified_at: str | None = None,
    tg1_raw: str | None = None,
    tg1_date: str | None = None,
    tg2_raw: str | None = None,
    tg2_date: str | None = None,
    repair_detail: str | None = None,
    spare_parts: str | None = None,
    police_report_no: str | None = None,
    counterparty: str | None = None,
    has_damage: str | None = None,
    damage_amount: str | None = None,
    photo_urls: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """เพิ่มรายการที่ยืนยันแล้วลงตะกร้าส่งแอปแขวง (status='รอหยิบ', sheet_sync_status='pending')"""
    ts = created_at or _now_iso()
    point_id: str | None = None
    point_kind = "barrier"
    if station_item_id is not None:
        st = conn.execute(
            "SELECT s.station_id FROM station_item si JOIN station s ON s.id = si.station_ref WHERE si.id = ?",
            (station_item_id,),
        ).fetchone()
        point_id = st["station_id"] if st else None
        point_kind = "station"
    elif gate_id is not None:
        g = conn.execute("SELECT point_id FROM gate WHERE id = ?", (gate_id,)).fetchone()
        if g:
            # ไม่มี PointID ให้เว้นว่าง ห้ามใช้ กม. แทน
            point_id = (g["point_id"] or "").strip() or None
    tg1_from, tg1_no = split_telegram(tg1_raw)
    tg2_from, tg2_no = split_telegram(tg2_raw)
    basket_id = _next_basket_id(conn, ts)

    cur = conn.execute(
        """
        INSERT INTO app_basket (
            basket_id, created_at, khaeng, gate_id, fault_id, repair_item_id, station_item_id, point_kind,
            source_line_message_id, source_proposal_id, action, level,
            point_id, item_ref, text_body, cause, usability, watchkeeper,
            repair_status, note, notified_at,
            tg1_from, tg1_no, tg1_date, tg2_from, tg2_no, tg2_date,
            repair_detail, spare_parts, police_report_no, counterparty,
            has_damage, damage_amount, photo_urls, status, sheet_sync_status
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?,
            ?, ?, ?,
            ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, 'รอหยิบ', 'pending'
        )
        """,
        (
            basket_id,
            ts,
            khaeng,
            gate_id,
            fault_id,
            repair_item_id,
            station_item_id,
            point_kind,
            source_line_message_id,
            source_proposal_id,
            action,
            level,
            point_id,
            item_ref,
            text_body,
            cause,
            usability,
            watchkeeper,
            repair_status,
            note,
            notified_at,
            tg1_from or None,
            tg1_no or None,
            tg1_date,
            tg2_from or None,
            tg2_no or None,
            tg2_date,
            repair_detail,
            spare_parts,
            police_report_no,
            counterparty,
            has_damage,
            damage_amount,
            photo_urls,
        ),
    )
    row = conn.execute("SELECT * FROM app_basket WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def _one_line(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def build_repair_text(row: dict[str, Any]) -> str:
    """ประกอบข้อความบรรทัดเดียว ≤ REPAIR_TEXT_MAX สำหรับ `RepairItems[].text` ของแอปแขวง

    ข้อความหลัก (อาการ/รายการซ่อม) มาก่อน ตามด้วย "ป้าย: ค่า" ตามลำดับใน _REPAIR_TEXT_FIELDS
    ถ้าเกินจะตัดทั้งช่องจากท้าย (ไม่ตัดกลางช่อง) แล้วใส่ "…" ท้ายข้อความ
    ข้อความหลักยาวเกินเองจะตัดที่ตัวอักษรสุดท้ายที่พอดี
    """
    segments: list[str] = []
    main = _one_line(row.get("text_body"))
    if main:
        segments.append(main)
    for key, label in _REPAIR_TEXT_FIELDS:
        value = _one_line(row.get(key))
        if value:
            segments.append(f"{label}: {value}")
    if not segments:
        return ""
    if len(segments[0]) > REPAIR_TEXT_MAX:
        return segments[0][: REPAIR_TEXT_MAX - 1] + "…"

    kept = [segments[0]]
    for seg in segments[1:]:
        if len(_REPAIR_TEXT_SEP.join([*kept, seg])) > REPAIR_TEXT_MAX:
            break
        kept.append(seg)
    else:
        return _REPAIR_TEXT_SEP.join(kept)

    while len(kept) > 1 and len(_REPAIR_TEXT_SEP.join(kept)) + 1 > REPAIR_TEXT_MAX:
        kept.pop()
    out = _REPAIR_TEXT_SEP.join(kept)
    return out[: REPAIR_TEXT_MAX - 1] + "…" if len(out) + 1 > REPAIR_TEXT_MAX else out + "…"


def basket_row_to_sheet_values(row: dict[str, Any]) -> list[str]:
    """แปลงแถว app_basket เป็นลิสต์ 31 ช่องตรงตาม BASKET_SHEET_HEADERS (RepairText แล้ว PointKind)"""
    keys = [
        "basket_id",
        "created_at",
        "action",
        "level",
        "point_id",
        "item_ref",
        "text_body",
        "cause",
        "usability",
        "watchkeeper",
        "repair_status",
        "note",
        "notified_at",
        "tg1_from",
        "tg1_no",
        "tg1_date",
        "tg2_from",
        "tg2_no",
        "tg2_date",
        "repair_detail",
        "spare_parts",
        "police_report_no",
        "counterparty",
        "has_damage",
        "damage_amount",
        "photo_urls",
        "status",
        "processed_at",
        "error_text",
    ]
    return [*(str(row.get(k) or "") for k in keys), build_repair_text(row), row.get("point_kind") or "barrier"]


def push_pending_basket_to_webhook(
    conn: sqlite3.Connection,
    webhook_url: str,
    webhook_secret: str = "",
    timeout: float = 10.0,
) -> dict[str, int]:
    """ส่งแถวที่ยังไม่ซิงก์ไปยัง Google Apps Script Web App ของชีตทดสอบ (ไม่โยน error ถ้าเครือข่ายขัดข้อง)

    แถวที่เคยพลาด (failed) ถูกส่งซ้ำในรอบถัดไปด้วย ข้อมูลจึงไม่ตกหล่นเมื่อชีตล่มชั่วคราว
    ส่งซ้ำได้ปลอดภัย เพราะ Apps Script กันซ้ำด้วย BasketID อยู่แล้ว (proto-basket-receiver.gs)
    """
    url = (webhook_url or "").strip()
    if not url:
        return {"attempted": 0, "synced": 0, "failed": 0}
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM app_basket WHERE sheet_sync_status IN ('pending', 'failed') ORDER BY id ASC LIMIT 50"
        ).fetchall()
    ]
    if not rows:
        return {"attempted": 0, "synced": 0, "failed": 0}

    payload = {
        "secret": webhook_secret,
        "headers": BASKET_SHEET_HEADERS,
        "rows": [basket_row_to_sheet_values(r) for r in rows],
    }
    ids = [int(r["id"]) for r in rows]
    placeholders = ",".join("?" for _ in ids)
    ts = _now_iso()

    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            raw_body = resp.read().decode("utf-8", errors="replace")
        if not (200 <= status < 300):
            raise RuntimeError(f"HTTP {status}")
        parsed = json.loads(raw_body) if raw_body else {}
        if not isinstance(parsed, dict) or not parsed.get("ok"):
            raise RuntimeError(f"Apps Script error: {raw_body[:200]}")
    except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as exc:
        conn.execute(
            f"UPDATE app_basket SET sheet_sync_status = 'failed', error_text = ? WHERE id IN ({placeholders})",
            (str(exc)[:300], *ids),
        )
        conn.commit()
        return {"attempted": len(rows), "synced": 0, "failed": len(rows)}

    conn.execute(
        f"UPDATE app_basket SET sheet_sync_status = 'synced', sheet_synced_at = ?, error_text = NULL WHERE id IN ({placeholders})",
        (ts, *ids),
    )
    conn.commit()
    return {"attempted": len(rows), "synced": len(rows), "failed": 0}

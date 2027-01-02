#!/usr/bin/env python3
"""สร้างฐานข้อมูล SQLite และไฟล์ SQL ข้อความ (`data/khonkaen.sql`) จากไฟล์ทะเบียน xlsx และรายงาน LINE 9 พ.ย. 2569"""

from __future__ import annotations

import json
import pathlib
import re
import sqlite3
import sys
from collections import Counter
from typing import Any

import openpyxl

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import gate_codes
import normalize_registry as nr
import parse_line_report as plr

SEED_TIMESTAMP = "2026-11-27T00:00:00+07:00"
LINE_REPORT_TIMESTAMP = "2026-11-09T20:00:00+07:00"

# ตัวอย่างเหตุขัดข้องของแขวงขอนแก่น ณ 9 พ.ย. 2569 (จาก prototype/index.html)
SEED_OPEN_FAULTS = [
    {
        "km": "486+254.50",
        "report_telegram": None,
        "reported_at": "2026-08-07",
        "symptom": "คานลงแล้วไม่ขึ้น",
        "cause": "โจรกรรม/ทำลายทรัพย์สิน",
        "usability": "ใช้ไม่ได้",
        "watchkeeper_status": "ยังไม่ระบุ",
        "repair_status": "รอดำเนินการ",
        "note": "หม้อแปลง 30 kVA (แจ้งขัดข้องจากเว็บเดิม)",
    },
    {
        "km": "497+029.00",
        "report_telegram": "สง.13",
        "reported_at": "2026-08-17",
        "symptom": "คานลงแล้วไม่ขึ้น",
        "cause": "โจรกรรม/ทำลายทรัพย์สิน",
        "usability": "ใช้ไม่ได้",
        "watchkeeper_status": "ยังไม่ระบุ",
        "repair_status": "รอดำเนินการ",
        "note": "หม้อแปลงไฟฟ้า",
    },
    {
        "km": "613+116.30",
        "report_telegram": "ยน.12",
        "reported_at": "2026-08-21",
        "symptom": "ยังไม่ระบุ",
        "cause": "โจรกรรม/ทำลายทรัพย์สิน",
        "usability": "ใช้ไม่ได้",
        "watchkeeper_status": "จัดแล้ว",
        "repair_status": "รอดำเนินการ",
        "note": "โดนขโมยสายไฟและอุปกรณ์ในตู้",
    },
    {
        "km": "614+558.92",
        "report_telegram": "ยน.13",
        "reported_at": "2026-08-21",
        "symptom": "ยังไม่ระบุ",
        "cause": "โจรกรรม/ทำลายทรัพย์สิน",
        "usability": "ใช้ไม่ได้",
        "watchkeeper_status": "จัดไม่ได้",
        "repair_status": "รอดำเนินการ",
        "note": "โดนขโมยสายไฟและอุปกรณ์ในตู้ · จัดคนเฝ้าไม่ได้",
    },
    {
        "km": "481+724.00",
        "report_telegram": "อง.20",
        "reported_at": "2026-09-21",
        "symptom": "คานลงแล้วไม่ขึ้น",
        "cause": "โจรกรรม/ทำลายทรัพย์สิน",
        "usability": "ใช้ไม่ได้",
        "watchkeeper_status": "ยังไม่ระบุ",
        "repair_status": "รอดำเนินการ",
        "note": "สายวงจร",
    },
    {
        "km": "504+642.00",
        "report_telegram": "สง.5",
        "reported_at": "2026-10-06",
        "symptom": "คานลงแล้วไม่ขึ้น",
        "cause": "โจรกรรม/ทำลายทรัพย์สิน",
        "usability": "ใช้ไม่ได้",
        "watchkeeper_status": "ยังไม่ระบุ",
        "repair_status": "รอดำเนินการ",
        "note": "หม้อแปลง",
    },
]

# ประวัติเหตุขัดข้องที่ปิดแล้วของ กม.537+279.35 (เสียซ้ำ 3 ครั้งในช่วง 23 วัน)
SEED_CLOSED_FAULTS = [
    {
        "km": "537+279.35",
        "report_telegram": "วป.06",
        "reported_at": "2026-10-13",
        "cancel_telegram": "วป.07",
        "cancelled_at": "2026-10-13",
        "symptom": "คานลงแล้วไม่ขึ้น",
        "cause": "ระบบควบคุม",
        "repair_detail": "ปรับตั้งค่าหัวนับเพลาล้อหัวที่ 1 รีเซ็ตระบบ",
        "spare_parts": "ไม่มีข้อมูล",
    },
    {
        "km": "537+279.35",
        "report_telegram": "วป.08",
        "reported_at": "2026-10-14",
        "cancel_telegram": "วป.09",
        "cancelled_at": "2026-10-15",
        "symptom": "คานลงแล้วไม่ขึ้น",
        "cause": "ระบบควบคุม",
        "repair_detail": "ปรับตั้งค่าหัวนับเพลาล้อหัวที่ 1 รีเซ็ตระบบ",
        "spare_parts": "ไม่มีข้อมูล",
    },
    {
        "km": "537+279.35",
        "report_telegram": "วป.02",
        "reported_at": "2026-11-05",
        "cancel_telegram": "วป.03",
        "cancelled_at": "2026-11-06",
        "symptom": "คานลงแล้วไม่ขึ้น",
        "cause": "ระบบควบคุม",
        "repair_detail": "ปรับตั้งค่าหัวนับเพลาล้อหัวที่ 1 รีเซ็ตระบบ",
        "spare_parts": "ไม่มีข้อมูล",
    },
]

SCHEMA_SQL = """-- โครงสร้างฐานข้อมูลเดโมหน้าเว็บรายงานเครื่องกั้นถนนชำรุด (แขวง สสญ.ขอ.)
-- คำศัพท์และชื่อช่องอ้างอิงตาม CONTEXT.md (มติใน GitHub issue #3)
PRAGMA foreign_keys = ON;

-- 1. แขวงและตอน (ยอดเครื่องกั้น 14 หน่วยตามไฟล์เขตพื้นที่รับผิดชอบ)
CREATE TABLE unit_ton (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    center TEXT NOT NULL,                -- ศูนย์ (ส่วนกลาง / ส่วนภูมิภาค)
    division TEXT,                       -- กอง (รอรายชื่อกอง)
    khaeng TEXT NOT NULL,                -- แขวง
    khaeng_full_name TEXT NOT NULL,      -- ชื่อเต็มแขวง
    ton TEXT NOT NULL,                   -- ตอน
    area TEXT,                           -- ช่วงสถานี
    total_gates INTEGER NOT NULL,        -- จำนวนเครื่องกั้นรวมในตอน
    count_g0 INTEGER NOT NULL DEFAULT 0, -- ชนิด ก.0
    count_g1 INTEGER NOT NULL DEFAULT 0, -- ชนิด ก.1
    count_g2 INTEGER NOT NULL DEFAULT 0, -- ชนิด ก.2
    count_g3 INTEGER NOT NULL DEFAULT 0, -- ชนิด ก.3
    count_g4 INTEGER NOT NULL DEFAULT 0, -- ชนิด ก.4
    count_k1 INTEGER NOT NULL DEFAULT 0, -- ชนิด ข.1
    count_k2 INTEGER NOT NULL DEFAULT 0, -- ชนิด ข.2
    note TEXT                            -- หมายเหตุ
);

-- 2. เครื่องกั้น (ทะเบียนเครื่องกั้นของแขวงขอนแก่น)
CREATE TABLE gate (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seq INTEGER,                         -- ลำดับในทะเบียน Excel
    km TEXT NOT NULL,                    -- กม. รูปแบบมาตรฐาน xxx+yyy.yy เลขอารบิก
    km_meters REAL NOT NULL,             -- ระยะ กม. แปลงเป็นเมตรสำหรับเทียบ <= 50 ม.
    center TEXT NOT NULL,                -- ศูนย์
    division TEXT,                       -- กอง
    khaeng TEXT NOT NULL,                -- แขวง
    ton TEXT NOT NULL,                   -- ตอน
    between_stations TEXT NOT NULL,      -- ระหว่างสถานี
    gate_type TEXT NOT NULL,             -- ชนิด (ก.0..ข.2)
    system_type TEXT NOT NULL,           -- ระบบ (นับล้อ / วงจรไฟตอน)
    brand TEXT NOT NULL,                 -- ยี่ห้อ
    installer TEXT NOT NULL,             -- ผู้ติดตั้ง
    double_track TEXT NOT NULL,          -- ในทางคู่ / นอกทางคู่
    open_date TEXT NOT NULL,             -- วันเปิดใช้ (ไม่มีข้อมูล แสดง 'ไม่มีข้อมูล')
    date_warning TEXT,                   -- คำเตือนกรณีวันที่อ่านไม่ออกหรือไม่ครบ (ไม่เดาค่า)
    caretaker TEXT NOT NULL,             -- ผู้ดูแล (การรถไฟฯ / ผู้รับจ้าง (สัญญา ...) / ไม่มีข้อมูล)
    warranty TEXT NOT NULL,              -- ประกันอุปกรณ์
    gate_status TEXT NOT NULL DEFAULT 'ปกติ', -- สถานะเครื่องกั้น (ปกติ / ชำรุด / ไม่ได้ใช้งาน / ไม่มีข้อมูล / ยกเลิกแล้ว)
    lat REAL,                            -- พิกัดละติจูด
    lng REAL,                            -- พิกัดลองจิจูด
    is_active INTEGER NOT NULL DEFAULT 1,-- 1 = อยู่ในทะเบียนใช้งาน, 0 = ยกเลิก/จำหน่ายแล้ว (ไม่ลบแถว)
    posts TEXT,                          -- เสาโทรเลข (เช่น 382/14-15)
    point_id TEXT,                       -- รหัสจุดในแอปแขวง (เช่น BP-AY-001)
    pending_confirm TEXT,                -- สรุปคำถามที่รอแขวงยืนยัน
    note TEXT,                           -- หมายเหตุ
    updated_at TEXT NOT NULL,
    gate_code TEXT,                      -- รหัสถาวร (เช่น ขอ-001) จาก data/gate_codes.json ไม่มี กม. และไม่เปลี่ยน
    line TEXT,                           -- สาย (NULL = ต้นทางไม่มี)
    road TEXT,                           -- ชื่อถนน (NULL = ต้นทางไม่มี)
    source_file TEXT,                    -- ไฟล์ต้นทาง
    source_sheet TEXT,                   -- ชีตหรือตารางในไฟล์ต้นทาง
    source_row INTEGER,                  -- แถวในชีต (ไฟล์ PDF ใช้เลขลำดับในตาราง)
    confirmed_by TEXT,                   -- คนของแขวงที่ยืนยันเครื่องนี้ (NULL = รอแขวงยืนยัน)
    confirmed_at TEXT                    -- เวลาที่ยืนยัน
);
CREATE UNIQUE INDEX idx_gate_code ON gate(gate_code);

-- 3. เหตุขัดข้อง
CREATE TABLE fault (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gate_id INTEGER NOT NULL REFERENCES gate(id), -- เครื่องกั้น
    report_telegram TEXT,                -- โทรเลขแจ้งขัดข้อง (เช่น อง.20, พอ.30) NULL = ยังไม่มีเลข ฐานเดิมอาจมี "—"
    reported_at TEXT NOT NULL,           -- วันแจ้งขัดข้อง (ใช้นับเสียซ้ำ 30 วัน)
    reported_time TEXT,                  -- เวลาที่ชำรุด HH:MM (NULL = ไม่ได้กรอก)
    symptom TEXT NOT NULL,               -- อาการ
    symptom_detail TEXT,                 -- ระบุอาการเพิ่มเติมกรณีเลือก "อื่นๆ"
    cause TEXT NOT NULL,                 -- สาเหตุ
    usability TEXT NOT NULL,             -- สภาพการใช้งาน (ใช้งานได้ปกติ / ใช้ได้บางส่วน / ใช้ไม่ได้)
    watchkeeper_status TEXT NOT NULL,    -- จัดคนเฝ้า (จัดแล้ว / ยังไม่จัด / จัดไม่ได้ / ไม่ต้องจัด)
    repair_status TEXT NOT NULL,         -- สถานะงานซ่อม (รอดำเนินการ / กำลังดำเนินการ / รออะไหล่ / แก้ไขแล้ว)
    photo_path TEXT,                     -- รูปภาพประกอบ
    police_report_no TEXT,               -- เลขที่แจ้งความ (กรณีสาเหตุโจรกรรม)
    damage_party TEXT,                   -- ผู้ก่อความเสียหาย (กรณีงานก่อสร้างภายนอก)
    cancel_telegram TEXT,                -- โทรเลขยกเลิกขัดข้อง (NULL = เหตุยังเปิดค้างอยู่)
    cancelled_at TEXT,                   -- วันที่ยกเลิกขัดข้อง
    cancelled_time TEXT,                 -- เวลาที่ใช้การได้ปกติ HH:MM (NULL = ไม่ได้กรอก)
    repair_detail TEXT,                  -- รายละเอียดการซ่อมเมื่อปิดงาน
    spare_parts TEXT,                    -- อะไหล่ที่ใช้ (ไม่มีข้อมูล แสดง 'ไม่มีข้อมูล')
    fixed_by TEXT,                       -- ผู้แก้ไข (คนที่ซ่อมจนใช้การได้)
    has_damage TEXT,                     -- ความเสียหาย ('มี' / 'ไม่มี')
    damage_amount TEXT,                  -- มูลค่าความเสียหาย (บาท)
    notified_at TEXT,                    -- วันเวลาที่แจ้งเสียครั้งแรก (ใช้เทียบเมื่อโทรเลขมาทีหลัง)
    source_channel TEXT NOT NULL,        -- ที่มาตอนเปิดเหตุ ('web' / 'line')
    source_proposal_id INTEGER,          -- อ้างอิงข้อเสนอจาก LINE (ถ้ามี)
    created_by TEXT NOT NULL,            -- ผู้บันทึกเปิดเหตุ
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,            -- ผู้แก้ไขล่าสุด
    updated_at TEXT NOT NULL,
    account_username TEXT,               -- บัญชีแขวงที่บันทึก
    auto_applied INTEGER NOT NULL DEFAULT 0, -- 1 = ระบบอัตโนมัตินำเข้าจาก LINE
    reported_at_from TEXT                -- ที่มาของวันแจ้ง: telegram / message (ข้อความบอก) / report (วันของรายงาน) / sent (วันที่ส่ง) / web (คนกรอก) NULL = ก่อนมีช่องนี้
);

-- ล็อกกติกา: เครื่องกั้นหนึ่งเครื่องเปิดเหตุขัดข้องค้างได้ทีละหนึ่งเหตุ
CREATE UNIQUE INDEX idx_fault_one_open_per_gate
ON fault(gate_id)
WHERE cancel_telegram IS NULL;

-- 4. ความคืบหน้า (ระหว่างที่เหตุขัดข้องยังไม่ยกเลิก)
CREATE TABLE fault_progress (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fault_id INTEGER NOT NULL REFERENCES fault(id), -- เหตุขัดข้อง
    repair_status TEXT NOT NULL,         -- สถานะงานซ่อม
    usability TEXT NOT NULL,             -- สภาพการใช้งาน
    watchkeeper_status TEXT NOT NULL,    -- จัดคนเฝ้า
    related_telegram TEXT,               -- โทรเลขที่เกี่ยวข้อง (ถ้ามี)
    note TEXT,                           -- หมายเหตุความคืบหน้า
    source_channel TEXT NOT NULL,        -- ที่มา ('web' / 'line')
    source_proposal_id INTEGER,          -- อ้างอิงข้อเสนอจาก LINE (ถ้ามี)
    recorded_by TEXT NOT NULL,           -- ผู้บันทึก
    recorded_at TEXT NOT NULL,
    account_username TEXT                -- บัญชีแขวงที่บันทึก
);

-- 5. ข้อความ LINE ดิบ
CREATE TABLE line_message (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    webhook_event_id TEXT UNIQUE,        -- รหัส event จาก LINE (กันบันทึกซ้ำเมื่อส่งซ้ำ)
    line_message_id TEXT,                -- message.id จาก LINE (รองรับ edit / unsend)
    group_id TEXT,                       -- รหัสกลุ่ม LINE
    sender_user_id TEXT,                 -- userId ผู้ส่ง (อาจเป็น NULL ถ้าไม่ยินยอม/ใช้ PC)
    sender_display_name TEXT,            -- ชื่อที่แสดงในกลุ่ม
    message_kind TEXT NOT NULL,          -- ชนิดข้อความ: 'daily_report' (รายงานประจำวัน) / 'incident' (ข้อความแจ้งเหตุ) / 'other'
    raw_text TEXT NOT NULL,              -- ข้อความดิบ
    received_at TEXT NOT NULL,           -- วันเวลาที่รับ (timestamp จาก webhook หรือเวลานำเข้า)
    is_edited INTEGER NOT NULL DEFAULT 0,-- ถูกแก้ไขภายหลังหรือไม่
    is_unsent INTEGER NOT NULL DEFAULT 0,-- ถูกยกเลิกข้อความหรือไม่ (ถอนข้อเสนอที่ค้าง)
    raw_webhook_json TEXT,               -- JSON ดิบจาก webhook
    khaeng_name TEXT,                    -- แขวงที่ระบุได้
    khaeng_status TEXT NOT NULL DEFAULT 'unknown', -- 'resolved' | 'unknown' | 'conflict'
    khaeng_note TEXT                     -- คำอธิบายกรณีไม่รู้แขวงหรือแขวงขัดกัน
);

-- 5.1 รูปภาพจาก LINE (เก็บเมตาและ path ไฟล์นอกรีโป/Google Drive)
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
    deleted_at TEXT,
    sender_user_id TEXT,
    khaeng_status TEXT NOT NULL DEFAULT 'unknown',
    khaeng_note TEXT
);

CREATE INDEX IF NOT EXISTS idx_line_image_msg_key ON line_image(line_message_key);
CREATE INDEX IF NOT EXISTS idx_line_image_set_id ON line_image(image_set_id);

-- 5.2 บันทึกการยกเลิกข้อความ (ป้องกันกรณี OCR ส่งตามมาหลัง unsend)
CREATE TABLE IF NOT EXISTS line_unsent_tombstone (
    line_message_key TEXT PRIMARY KEY,
    unsent_at TEXT NOT NULL
);

-- 6. ข้อเสนอ (รอคนแขวงยืนยัน / แก้ / ปัดตก)
CREATE TABLE proposal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    line_message_id INTEGER REFERENCES line_message(id), -- ข้อความ LINE ที่มา (NULL ถ้ามาจาก 151.pdf / คำตอบ / เว็บ)
    line_image_id INTEGER REFERENCES line_image(id),      -- รูปภาพ LINE ที่มา (ถ้ามี)
    image_set_id TEXT,                                    -- ชุดหลายรูป (ถ้ามี)
    khaeng_name TEXT,                                     -- แขวงเจ้าของรายงาน
    source_kind TEXT NOT NULL DEFAULT 'line',             -- 'line' | 'report_151' | 'answer_import' | 'web_request'
    source_label TEXT,                                    -- ชื่อแหล่งที่มา (เช่น 151.pdf, ชื่อไฟล์คำตอบ)
    proposal_kind TEXT NOT NULL,         -- ชนิดข้อเสนอ: 'open_fault' / 'fault_progress' / 'registry_change' / 'repair_item'
    registry_change_kind TEXT,           -- กรณีปรับทะเบียน: 'status_change' / 'update_field' / 'add_gate' / 'retire_gate' / 'reactivate_gate' / 'type_count_mismatch'
    gate_id INTEGER REFERENCES gate(id), -- เครื่องกั้นที่จับคู่ได้ (NULL ถ้า กม. ไม่ตรงทะเบียน หรือเพิ่มเครื่องใหม่)
    fault_id INTEGER REFERENCES fault(id), -- เหตุขัดข้องเดิม (กรณีความคืบหน้า)
    raw_km TEXT,                         -- กม. ที่อ่านได้จากข้อความ
    km_match_status TEXT,                -- 'จับคู่ได้' / 'กม. ไม่ตรงทะเบียน' / 'ยกเลิกแล้ว'
    km_diff_meters REAL,                 -- ระยะห่างจากทะเบียน (เมตร)
    proposed_payload_json TEXT NOT NULL, -- ข้อมูลที่ระบบสกัดได้
    status TEXT NOT NULL DEFAULT 'pending', -- สถานะข้อเสนอ: 'pending' / 'confirmed' / 'dismissed' / 'withdrawn'
    reviewed_by TEXT,                    -- ผู้ยืนยันหรือปัดตก
    reviewed_at TEXT,                    -- วันเวลาที่ยืนยันหรือปัดตก
    review_note TEXT,                    -- หมายเหตุการแก้ไขก่อนยืนยัน
    account_username TEXT,               -- บัญชีแขวงที่ดำเนินการ
    auto_applied INTEGER NOT NULL DEFAULT 0, -- 1 = ระบบอัตโนมัติยืนยันจาก LINE
    undo_snapshot_json TEXT              -- สภาพเดิมก่อนนำเข้าอัตโนมัติสำหรับกดย้อนกลับ
);

-- 7. ประวัติทะเบียน (จดทุกครั้งที่ทะเบียนเปลี่ยนหลังคนยืนยันข้อเสนอปรับทะเบียน หรือแก้เอง)
CREATE TABLE registry_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gate_id INTEGER NOT NULL REFERENCES gate(id), -- เครื่องกั้นที่เปลี่ยน
    proposal_id INTEGER REFERENCES proposal(id),  -- ข้อเสนอปรับทะเบียนที่มา (ถ้ามี)
    line_message_id INTEGER REFERENCES line_message(id), -- ข้อความต้นทาง
    change_kind TEXT NOT NULL,           -- ชนิดการปรับ: 'status_change' / 'update_field' / 'add_gate' / 'retire_gate' / 'reactivate_gate' / 'manual_edit' / 'initial_fix'
    field_name TEXT NOT NULL,            -- ชื่อช่องที่เปลี่ยน
    old_value TEXT,                      -- ค่าเดิม
    new_value TEXT,                      -- ค่าใหม่
    source_date TEXT,                    -- วันที่ของข้อความ/เอกสารที่มา
    source_label TEXT,                   -- ชื่อข้อความ/ไฟล์ที่มา
    reason TEXT,                         -- เหตุผลการแก้ไข
    confirmed_by TEXT NOT NULL,          -- ผู้ยืนยัน / ผู้บันทึก
    confirmed_at TEXT NOT NULL,          -- วันเวลาที่ยืนยัน
    account_username TEXT                -- บัญชีแขวงที่ดำเนินการ
);

-- 8. ยืนยันข้อมูลประจำวัน
CREATE TABLE daily_confirmation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    khaeng TEXT NOT NULL,                -- แขวง
    confirm_date TEXT NOT NULL,          -- วันที่ยืนยันข้อมูลประจำวัน (YYYY-MM-DD)
    method TEXT NOT NULL,                -- วิธี: 'line_import' / 'no_new_fault' / 'initial_confirm'
    line_message_id INTEGER REFERENCES line_message(id), -- ข้อความรายงานประจำวัน (ถ้ามี)
    confirmed_by TEXT NOT NULL,          -- ผู้ยืนยัน
    confirmed_at TEXT NOT NULL,          -- วันเวลาที่ยืนยัน
    account_username TEXT,               -- บัญชีแขวงที่ยืนยัน
    UNIQUE (khaeng, confirm_date)
);

-- 9. บัญชีผู้ใช้ (5 แขวง + 1 ฝ่าย สส.)
CREATE TABLE IF NOT EXISTS account (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL,                  -- 'khaeng' | 'hq' | 'admin'
    khaeng TEXT,                         -- NULL สำหรับ hq และ admin
    display_name TEXT NOT NULL,
    password_hash TEXT,                  -- NULL จนกว่าผู้ดูแลระบบจะตั้งรหัสผ่าน
    updated_at TEXT NOT NULL
);

-- 10. เซสชันผู้ใช้
CREATE TABLE IF NOT EXISTS user_session (
    token TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    username TEXT NOT NULL,
    role TEXT NOT NULL,
    khaeng TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

-- 11. ตั้งค่าวันขึ้นเว็บและสถานะยืนยันเหตุค้างชุดแรกของแต่ละแขวง
CREATE TABLE IF NOT EXISTS khaeng_setting (
    khaeng TEXT PRIMARY KEY,
    live_since TEXT,
    initial_confirmed_at TEXT,
    initial_confirmed_by TEXT,
    initial_confirmed_account TEXT,
    auto_apply_enabled INTEGER NOT NULL DEFAULT 1, -- 0 = ข้อความเข้าคิวให้คนตรวจทั้งหมด
    auto_apply_changed_by TEXT,
    auto_apply_changed_at TEXT,
    auto_apply_changed_account TEXT
);

-- 12. ป้าย "รอแขวงยืนยัน" รายช่องของเครื่องกั้น
CREATE TABLE IF NOT EXISTS gate_pending_flag (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gate_id INTEGER NOT NULL REFERENCES gate(id),
    question_code TEXT NOT NULL,
    field_name TEXT NOT NULL,
    topic TEXT NOT NULL,
    current_note TEXT,
    question_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'resolved'
    resolved_by TEXT,
    resolved_at TEXT,
    resolved_proposal_id INTEGER REFERENCES proposal(id),
    UNIQUE (gate_id, question_code)
);

-- 13. ผูกผู้ส่งข้อความ LINE (userId) กับแขวง
CREATE TABLE IF NOT EXISTS line_sender_binding (
    sender_user_id TEXT PRIMARY KEY,
    khaeng TEXT NOT NULL,
    bound_by TEXT NOT NULL,
    bound_account TEXT,
    bound_at TEXT NOT NULL
);

-- 14. ข้อความ LINE ที่บอตกำลังถามกลับ (ขาดหัวข้อ ไม่รู้แขวง เลือกเครื่องกั้น) ไม่ส่งออกเป็น .sql
CREATE TABLE IF NOT EXISTS line_ask (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    line_message_id INTEGER REFERENCES line_message(id),
    group_id TEXT,
    sender_user_id TEXT,
    report_json TEXT NOT NULL,           -- ข้อความที่อ่านได้ + คำตอบที่ได้แล้ว
    question_json TEXT,                  -- คำถามที่ส่งไปล่าสุด (คีย์ ตัวเลือก)
    status TEXT NOT NULL DEFAULT 'asking', -- asking / done / expired / superseded / cancelled
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

-- 15. event LINE ที่ใช้ตอบคำถามไปแล้ว (กันกดปุ่มซ้ำหรือ n8n ส่งซ้ำ)
CREATE TABLE IF NOT EXISTS line_event_seen (
    webhook_event_id TEXT PRIMARY KEY,
    seen_at TEXT NOT NULL
);

-- 16. ข้อรอซ่อมระดับปกติ (แจ้งซ่อม) เลขข้อเรียงต่อกันในแต่ละเครื่องกั้น ไม่ใช้เลขซ้ำ
CREATE TABLE IF NOT EXISTS repair_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gate_id INTEGER NOT NULL REFERENCES gate(id),
    item_no INTEGER NOT NULL,            -- เลขข้อของเครื่องนั้น (#1, #2)
    item_text TEXT NOT NULL,             -- รายการซ่อม
    status TEXT NOT NULL DEFAULT 'open', -- open / closed / withdrawn (ยกเลิกข้อความ LINE)
    opened_at TEXT NOT NULL,
    opened_line_message_id INTEGER REFERENCES line_message(id),
    closed_at TEXT,
    repair_detail TEXT,                  -- รายละเอียดการซ่อมตอนแจ้งใช้ได้
    fixed_by TEXT,                       -- ผู้แก้ไข
    closed_line_message_id INTEGER REFERENCES line_message(id),
    UNIQUE (gate_id, item_no)
);

-- 17. ตะกร้าส่งแอปแขวง (รายการที่ยืนยันแล้ว รอส่งต่อให้แอปแขวงทางเดียว) ไม่ส่งออกเป็น .sql
CREATE TABLE IF NOT EXISTS app_basket (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    basket_id TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    khaeng TEXT NOT NULL,
    gate_id INTEGER REFERENCES gate(id),
    fault_id INTEGER REFERENCES fault(id),
    repair_item_id INTEGER REFERENCES repair_item(id),
    station_item_id INTEGER,             -- ข้อรอซ่อมของสถานี (อุปกรณ์อื่น)
    point_kind TEXT,                     -- barrier | station (แผ่นที่แอปแขวงต้องลง)
    source_line_message_id INTEGER REFERENCES line_message(id),
    source_proposal_id INTEGER REFERENCES proposal(id),
    action TEXT NOT NULL,                -- 'open' | 'progress' | 'close' | 'withdraw'
    level TEXT NOT NULL,                 -- 'top' | 'n'
    point_id TEXT,
    item_ref TEXT,
    text_body TEXT,
    cause TEXT,
    usability TEXT,
    watchkeeper TEXT,
    repair_status TEXT,
    note TEXT,
    notified_at TEXT,
    tg1_from TEXT,
    tg1_no TEXT,
    tg1_date TEXT,
    tg2_from TEXT,
    tg2_no TEXT,
    tg2_date TEXT,
    repair_detail TEXT,
    spare_parts TEXT,
    police_report_no TEXT,
    counterparty TEXT,
    has_damage TEXT,
    damage_amount TEXT,
    photo_urls TEXT,
    status TEXT NOT NULL DEFAULT 'รอหยิบ',
    sheet_sync_status TEXT NOT NULL DEFAULT 'pending',
    sheet_synced_at TEXT,
    processed_at TEXT,
    error_text TEXT
);
CREATE INDEX IF NOT EXISTS idx_app_basket_sync ON app_basket(sheet_sync_status, id);

-- 18. ทะเบียนสถานี (งานสัญญาณของแอปแขวง แผ่น Stations) ใช้ระบุที่ตั้งของอุปกรณ์อื่นนอกจากเครื่องกั้น
CREATE TABLE IF NOT EXISTS station (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    khaeng TEXT NOT NULL,
    station_id TEXT NOT NULL UNIQUE,     -- StationID ของแอปแขวง เช่น sg-ay-3
    name TEXT NOT NULL,
    km TEXT,
    ton TEXT,
    station_type TEXT,
    status TEXT,
    abbr TEXT                            -- ตัวย่อสถานี เช่น อย. (แขวงเติมเอง)
);

-- 19. ข้อรอซ่อมของอุปกรณ์อื่นที่สถานี (ประแจ สัญญาณ แทร็ค) เลขข้อเรียงต่อกันในแต่ละสถานี
CREATE TABLE IF NOT EXISTS station_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_ref INTEGER NOT NULL REFERENCES station(id),
    item_no INTEGER NOT NULL,
    equipment TEXT NOT NULL,             -- อุปกรณ์ เช่น ประแจ 21
    item_text TEXT NOT NULL,             -- อาการหรือรายการซ่อม
    level TEXT NOT NULL,                 -- 'top' (มากับแจ้งเสีย) | 'n' (แจ้งซ่อม)
    status TEXT NOT NULL DEFAULT 'open', -- open / closed / withdrawn
    opened_at TEXT NOT NULL,
    opened_line_message_id INTEGER REFERENCES line_message(id),
    closed_at TEXT,
    repair_detail TEXT,
    fixed_by TEXT,
    closed_line_message_id INTEGER REFERENCES line_message(id),
    UNIQUE (station_ref, item_no)
);
"""

# คำที่คนของแขวงยืนยันแล้วว่าหมายถึงเครื่องไหน ใช้เฉพาะในแขวงนั้น (issue #56)
# แก้หรือลบคือปิดแถวเดิม (ended_at) แล้วเพิ่มแถวใหม่ จึงย้อนดูได้ว่าใครเคยยืนยันอะไร
GATE_ALIAS_SQL = """
CREATE TABLE IF NOT EXISTS gate_alias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    khaeng TEXT NOT NULL,
    term TEXT NOT NULL,                  -- คำตามที่คนพิมพ์ (ชื่อ กม. หรือเสา)
    term_key TEXT NOT NULL,              -- รูปที่ใช้เทียบ (gate_match.term_key)
    gate_id INTEGER NOT NULL REFERENCES gate(id),
    confirmed_by TEXT NOT NULL,
    confirmed_at TEXT NOT NULL,
    account_username TEXT,
    source_proposal_id INTEGER REFERENCES proposal(id),
    ended_at TEXT,                       -- NULL = ยังใช้อยู่
    ended_by TEXT,
    ended_account TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_gate_alias_active ON gate_alias(khaeng, term_key) WHERE ended_at IS NULL;
"""
SCHEMA_SQL += GATE_ALIAS_SQL

# ข้อความที่แจ้งซ่อมเรื่องเดิมซ้ำ (issue #64) ถ้าข้อความแรกถูกยกเลิก ข้อรอซ่อมยังค้างเพราะข้อความนี้ยังแจ้งอยู่
REPAIR_REPEAT_SQL = """
CREATE TABLE IF NOT EXISTS repair_repeat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    line_message_id INTEGER NOT NULL REFERENCES line_message(id),
    repair_item_id INTEGER REFERENCES repair_item(id),
    station_item_id INTEGER REFERENCES station_item(id),
    UNIQUE (line_message_id, repair_item_id),
    UNIQUE (line_message_id, station_item_id)
);
"""
SCHEMA_SQL += REPAIR_REPEAT_SQL

# แจ้งว่าแก้ไขแล้วทั้งที่ไม่มีเหตุเปิดค้าง เก็บเป็นประวัติของเครื่อง ไม่ใช่เหตุขัดข้องและไม่นับเสียซ้ำ (issue #61)
GATE_EVENT_SQL = """
CREATE TABLE IF NOT EXISTS gate_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gate_id INTEGER NOT NULL REFERENCES gate(id),
    event_kind TEXT NOT NULL DEFAULT 'usable',        -- 'usable' = แจ้งว่าใช้ได้แล้ว
    event_date TEXT NOT NULL,                         -- วันที่ใช้ได้ (YYYY-MM-DD)
    date_from TEXT,                                   -- ที่มาของวัน: message / report / sent / web
    detail TEXT NOT NULL,                             -- ข้อความที่แจ้ง
    text_key TEXT,                                    -- ข้อความแบบไม่สนช่องว่าง ใช้กันบันทึกซ้ำ
    cancel_telegram TEXT,                             -- โทรเลขยกเลิก (NULL = ไม่มีเลข)
    line_message_id INTEGER REFERENCES line_message(id),
    proposal_id INTEGER REFERENCES proposal(id),
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    account_username TEXT
);
CREATE INDEX IF NOT EXISTS idx_gate_event_gate ON gate_event(gate_id, event_date);
"""
SCHEMA_SQL += GATE_EVENT_SQL

TABLE_EXPORT_ORDER = [
    "unit_ton",
    "gate",
    "fault",
    "fault_progress",
    "line_message",
    "line_image",
    "line_unsent_tombstone",
    "proposal",
    "registry_history",
    "daily_confirmation",
    "khaeng_setting",
    "gate_pending_flag",
    "line_sender_binding",
    "repair_item",
    "station",
    "station_item",
    "repair_repeat",
    "gate_alias",
    "gate_event",
]

DEFAULT_ACCOUNTS = (
    ("khonkaen", "khaeng", "ขอนแก่น", "สสญ.ขอ. (ขอนแก่น)"),
    ("lamchi", "khaeng", "ลำชี", "สสญ.ลช. (ลำชี)"),
    ("nakhonsawan", "khaeng", "นครสวรรค์", "สสญ.นว. (นครสวรรค์)"),
    ("lampang", "khaeng", "ลำปาง", "สสญ.ลป. (ลำปาง)"),
    ("kaengkhoi", "khaeng", "แก่งคอย", "สสญ.กค. (แก่งคอย)"),
    ("hq", "hq", None, "ฝ่าย สส. (ดูอย่างเดียว)"),
    ("superuser", "admin", None, "ผู้ดูแลระบบ (แก้ได้ทุกแขวง)"),
)


def ensure_default_accounts(conn: sqlite3.Connection, updated_at: str = SEED_TIMESTAMP) -> None:
    """เพิ่มบัญชีมาตรฐาน 6 บัญชีถ้ายังไม่มี โดยไม่เขียนทับ password_hash เดิม"""
    for username, role, khaeng, display_name in DEFAULT_ACCOUNTS:
        conn.execute(
            """
            INSERT OR IGNORE INTO account (username, role, khaeng, display_name, password_hash, updated_at)
            VALUES (?, ?, ?, ?, NULL, ?)
            """,
            (username, role, khaeng, display_name, updated_at),
        )


# ช่องของรหัสถาวร ที่มา และการยืนยันระดับเครื่อง (issue #55)
GATE_IDENTITY_COLUMNS: dict[str, str] = {
    "gate_code": "TEXT", "line": "TEXT", "road": "TEXT", "source_file": "TEXT", "source_sheet": "TEXT",
    "source_row": "INTEGER", "confirmed_by": "TEXT", "confirmed_at": "TEXT",
}


def _add_column_if_missing(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def _let_fault_have_no_telegram(conn: sqlite3.Connection) -> None:
    """ตาราง fault เดิมบังคับมีโทรเลขแจ้ง สร้างใหม่ให้เว้นว่างได้โดยไม่เปลี่ยนข้อมูลในแถวใด รันซ้ำได้"""
    info = {r[1]: r[3] for r in conn.execute("PRAGMA table_info(fault)").fetchall()}
    if not info.get("report_telegram"):
        return
    ddl = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'fault'").fetchone()[0]
    new_ddl, named = re.subn(r"^(\s*CREATE\s+TABLE\s+)[\"'`\[]?fault[\"'`\]]?(?=\s*\()", r"\1fault_new", ddl, count=1, flags=re.IGNORECASE)
    new_ddl, freed = re.subn(r"(\breport_telegram[\"'`\]]?\s+TEXT)\s+NOT\s+NULL", r"\1", new_ddl, count=1, flags=re.IGNORECASE)
    if not (named and freed):
        raise RuntimeError("ไม่รู้จักโครงสร้างตาราง fault จึงไม่ไมเกรต")
    others = [r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name = 'fault' AND type IN ('index', 'trigger') AND sql IS NOT NULL"
    ).fetchall()]
    cols = ", ".join(info)
    conn.commit()
    fk_prev = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    fk_before = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        count = conn.execute("SELECT COUNT(*) FROM fault").fetchone()[0]
        last_id = conn.execute("SELECT MAX(seq) FROM sqlite_sequence WHERE name = 'fault'").fetchone()[0]
        conn.execute(new_ddl)
        conn.execute(f"INSERT INTO fault_new ({cols}) SELECT {cols} FROM fault")
        if conn.execute("SELECT COUNT(*) FROM fault_new").fetchone()[0] != count:
            raise RuntimeError("จำนวนเหตุขัดข้องหลังไมเกรตไม่เท่าเดิม")
        conn.execute("DROP TABLE fault")
        conn.execute("ALTER TABLE fault_new RENAME TO fault")
        for sql in others:
            conn.execute(sql)
        if last_id is not None:  # เลขของเหตุที่ลบไปแล้วต้องไม่ถูกใช้ซ้ำ
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'fault'")
            conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('fault', ?)", (last_id,))
        if len(conn.execute("PRAGMA foreign_key_check").fetchall()) > fk_before:
            raise RuntimeError("พบข้อมูล foreign key ไม่ตรงหลังไมเกรต fault")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if fk_prev:
            conn.execute("PRAGMA foreign_keys = ON")


def migrate_db(conn: sqlite3.Connection, now_str: str | None = None) -> None:
    """อัปเดตสคีมาฐานข้อมูลเดิม (เช่น C:\\gate-data\\khonkaen.db) แบบปลอดภัยโดยไม่ล้างข้อมูลเก่า"""
    import datetime as dt

    ts = now_str or dt.datetime.now(dt.timezone(dt.timedelta(hours=7))).isoformat(timespec="seconds")
    conn.executescript(GATE_ALIAS_SQL)
    conn.executescript(GATE_EVENT_SQL)
    conn.executescript(REPAIR_REPEAT_SQL)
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
            deleted_at TEXT,
            sender_user_id TEXT,
            khaeng_status TEXT NOT NULL DEFAULT 'unknown',
            khaeng_note TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_line_image_msg_key ON line_image(line_message_key);
        CREATE INDEX IF NOT EXISTS idx_line_image_set_id ON line_image(image_set_id);

        CREATE TABLE IF NOT EXISTS line_unsent_tombstone (
            line_message_key TEXT PRIMARY KEY,
            unsent_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS account (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL,
            khaeng TEXT,
            display_name TEXT NOT NULL,
            password_hash TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_session (
            token TEXT PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
            username TEXT NOT NULL,
            role TEXT NOT NULL,
            khaeng TEXT,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS khaeng_setting (
            khaeng TEXT PRIMARY KEY,
            live_since TEXT,
            initial_confirmed_at TEXT,
            initial_confirmed_by TEXT,
            initial_confirmed_account TEXT,
            auto_apply_enabled INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS gate_pending_flag (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gate_id INTEGER NOT NULL REFERENCES gate(id),
            question_code TEXT NOT NULL,
            field_name TEXT NOT NULL,
            topic TEXT NOT NULL,
            current_note TEXT,
            question_text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            resolved_by TEXT,
            resolved_at TEXT,
            resolved_proposal_id INTEGER REFERENCES proposal(id),
            UNIQUE (gate_id, question_code)
        );

        CREATE TABLE IF NOT EXISTS line_sender_binding (
            sender_user_id TEXT PRIMARY KEY,
            khaeng TEXT NOT NULL,
            bound_by TEXT NOT NULL,
            bound_account TEXT,
            bound_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS line_ask (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            line_message_id INTEGER REFERENCES line_message(id),
            group_id TEXT,
            sender_user_id TEXT,
            report_json TEXT NOT NULL,
            question_json TEXT,
            status TEXT NOT NULL DEFAULT 'asking',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS line_event_seen (
            webhook_event_id TEXT PRIMARY KEY,
            seen_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS repair_item (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gate_id INTEGER NOT NULL REFERENCES gate(id),
            item_no INTEGER NOT NULL,
            item_text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            opened_at TEXT NOT NULL,
            opened_line_message_id INTEGER REFERENCES line_message(id),
            closed_at TEXT,
            repair_detail TEXT,
            fixed_by TEXT,
            closed_line_message_id INTEGER REFERENCES line_message(id),
            UNIQUE (gate_id, item_no)
        );

        CREATE TABLE IF NOT EXISTS app_basket (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            basket_id TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            khaeng TEXT NOT NULL,
            gate_id INTEGER REFERENCES gate(id),
            fault_id INTEGER REFERENCES fault(id),
            repair_item_id INTEGER REFERENCES repair_item(id),
            station_item_id INTEGER,
            point_kind TEXT,
            source_line_message_id INTEGER REFERENCES line_message(id),
            source_proposal_id INTEGER REFERENCES proposal(id),
            action TEXT NOT NULL,
            level TEXT NOT NULL,
            point_id TEXT,
            item_ref TEXT,
            text_body TEXT,
            cause TEXT,
            usability TEXT,
            watchkeeper TEXT,
            repair_status TEXT,
            note TEXT,
            notified_at TEXT,
            tg1_from TEXT,
            tg1_no TEXT,
            tg1_date TEXT,
            tg2_from TEXT,
            tg2_no TEXT,
            tg2_date TEXT,
            repair_detail TEXT,
            spare_parts TEXT,
            police_report_no TEXT,
            counterparty TEXT,
            has_damage TEXT,
            damage_amount TEXT,
            photo_urls TEXT,
            status TEXT NOT NULL DEFAULT 'รอหยิบ',
            sheet_sync_status TEXT NOT NULL DEFAULT 'pending',
            sheet_synced_at TEXT,
            processed_at TEXT,
            error_text TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_app_basket_sync ON app_basket(sheet_sync_status, id);

        CREATE TABLE IF NOT EXISTS station (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            khaeng TEXT NOT NULL,
            station_id TEXT NOT NULL UNIQUE,     -- StationID ของแอปแขวง เช่น sg-ay-3
            name TEXT NOT NULL,
            km TEXT,
            ton TEXT,
            station_type TEXT,
            status TEXT,
            abbr TEXT                            -- ตัวย่อสถานี เช่น อย. (แขวงเติมเอง)
        );

        CREATE TABLE IF NOT EXISTS station_item (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            station_ref INTEGER NOT NULL REFERENCES station(id),
            item_no INTEGER NOT NULL,
            equipment TEXT NOT NULL,             -- อุปกรณ์ เช่น ประแจ 21
            item_text TEXT NOT NULL,             -- อาการหรือรายการซ่อม
            level TEXT NOT NULL,                 -- 'top' (มากับแจ้งเสีย) | 'n' (แจ้งซ่อม)
            status TEXT NOT NULL DEFAULT 'open', -- open / closed / withdrawn
            opened_at TEXT NOT NULL,
            opened_line_message_id INTEGER REFERENCES line_message(id),
            closed_at TEXT,
            repair_detail TEXT,
            fixed_by TEXT,
            closed_line_message_id INTEGER REFERENCES line_message(id),
            UNIQUE (station_ref, item_no)
        );
        """
    )

    _add_column_if_missing(conn, "gate", "posts", "posts TEXT")
    _add_column_if_missing(conn, "app_basket", "point_kind", "point_kind TEXT")
    _add_column_if_missing(conn, "app_basket", "station_item_id", "station_item_id INTEGER")
    _add_column_if_missing(conn, "gate", "point_id", "point_id TEXT")
    _add_column_if_missing(conn, "gate", "pending_confirm", "pending_confirm TEXT")
    for col, col_type in GATE_IDENTITY_COLUMNS.items():
        _add_column_if_missing(conn, "gate", col, f"{col} {col_type}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_gate_code ON gate(gate_code)")
    conn.execute("UPDATE gate SET gate_status = 'ยกเลิกแล้ว' WHERE is_active = 0 AND gate_status <> 'ยกเลิกแล้ว'")
    _add_column_if_missing(conn, "fault", "fixed_by", "fixed_by TEXT")
    _add_column_if_missing(conn, "fault", "has_damage", "has_damage TEXT")
    _add_column_if_missing(conn, "fault", "damage_amount", "damage_amount TEXT")
    _add_column_if_missing(conn, "fault", "notified_at", "notified_at TEXT")
    _add_column_if_missing(conn, "fault", "reported_time", "reported_time TEXT")
    _add_column_if_missing(conn, "fault", "cancelled_time", "cancelled_time TEXT")
    _add_column_if_missing(conn, "fault", "account_username", "account_username TEXT")
    _add_column_if_missing(conn, "fault", "auto_applied", "auto_applied INTEGER NOT NULL DEFAULT 0")
    _let_fault_have_no_telegram(conn)
    _add_column_if_missing(conn, "fault", "reported_at_from", "reported_at_from TEXT")
    _add_column_if_missing(conn, "fault_progress", "account_username", "account_username TEXT")
    _add_column_if_missing(conn, "khaeng_setting", "auto_apply_enabled", "auto_apply_enabled INTEGER NOT NULL DEFAULT 1")
    for col in ("auto_apply_changed_by", "auto_apply_changed_at", "auto_apply_changed_account"):
        _add_column_if_missing(conn, "khaeng_setting", col, f"{col} TEXT")
    _add_column_if_missing(conn, "line_message", "khaeng_name", "khaeng_name TEXT")
    _add_column_if_missing(conn, "line_message", "khaeng_status", "khaeng_status TEXT NOT NULL DEFAULT 'unknown'")
    _add_column_if_missing(conn, "line_message", "khaeng_note", "khaeng_note TEXT")
    _add_column_if_missing(conn, "line_image", "sender_user_id", "sender_user_id TEXT")
    _add_column_if_missing(conn, "line_image", "khaeng_status", "khaeng_status TEXT NOT NULL DEFAULT 'unknown'")
    _add_column_if_missing(conn, "line_image", "khaeng_note", "khaeng_note TEXT")
    _add_column_if_missing(conn, "registry_history", "source_label", "source_label TEXT")
    _add_column_if_missing(conn, "registry_history", "reason", "reason TEXT")
    _add_column_if_missing(conn, "registry_history", "account_username", "account_username TEXT")
    _add_column_if_missing(conn, "daily_confirmation", "account_username", "account_username TEXT")

    prop_info = conn.execute("PRAGMA table_info(proposal)").fetchall()
    prop_cols = [r[1] for r in prop_info]
    line_msg_col = next((r for r in prop_info if r[1] == "line_message_id"), None)
    if line_msg_col and line_msg_col[3] == 1:
        conn.commit()
        fk_prev = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute("BEGIN")
            conn.execute(
                """
                CREATE TABLE proposal_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    line_message_id INTEGER REFERENCES line_message(id),
                    line_image_id INTEGER REFERENCES line_image(id),
                    image_set_id TEXT,
                    khaeng_name TEXT,
                    source_kind TEXT NOT NULL DEFAULT 'line',
                    source_label TEXT,
                    proposal_kind TEXT NOT NULL,
                    registry_change_kind TEXT,
                    gate_id INTEGER REFERENCES gate(id),
                    fault_id INTEGER REFERENCES fault(id),
                    raw_km TEXT,
                    km_match_status TEXT,
                    km_diff_meters REAL,
                    proposed_payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    reviewed_by TEXT,
                    reviewed_at TEXT,
                    review_note TEXT,
                    account_username TEXT,
                    auto_applied INTEGER NOT NULL DEFAULT 0,
                    undo_snapshot_json TEXT
                )
                """
            )
            new_cols = {
                "id", "line_message_id", "line_image_id", "image_set_id", "khaeng_name",
                "source_kind", "source_label", "proposal_kind", "registry_change_kind",
                "gate_id", "fault_id", "raw_km", "km_match_status", "km_diff_meters",
                "proposed_payload_json", "status", "reviewed_by", "reviewed_at",
                "review_note", "account_username", "auto_applied", "undo_snapshot_json",
            }
            copy_cols = [c for c in prop_cols if c in new_cols]
            cols_sql = ", ".join(copy_cols)
            conn.execute(f"INSERT INTO proposal_new ({cols_sql}) SELECT {cols_sql} FROM proposal")
            conn.execute("DROP TABLE proposal")
            conn.execute("ALTER TABLE proposal_new RENAME TO proposal")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            if fk_prev:
                conn.execute("PRAGMA foreign_keys = ON")
        fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_errors:
            raise RuntimeError(f"พบข้อมูล foreign key ไม่ตรงหลังไมเกรต proposal: {fk_errors}")
    else:
        _add_column_if_missing(conn, "proposal", "line_image_id", "line_image_id INTEGER REFERENCES line_image(id)")
        _add_column_if_missing(conn, "proposal", "image_set_id", "image_set_id TEXT")
        _add_column_if_missing(conn, "proposal", "khaeng_name", "khaeng_name TEXT")
        _add_column_if_missing(conn, "proposal", "source_kind", "source_kind TEXT NOT NULL DEFAULT 'line'")
        _add_column_if_missing(conn, "proposal", "source_label", "source_label TEXT")
        _add_column_if_missing(conn, "proposal", "account_username", "account_username TEXT")
        _add_column_if_missing(conn, "proposal", "auto_applied", "auto_applied INTEGER NOT NULL DEFAULT 0")
        _add_column_if_missing(conn, "proposal", "undo_snapshot_json", "undo_snapshot_json TEXT")

    conn.execute(
        """
        UPDATE line_message
        SET khaeng_name = 'ขอนแก่น', khaeng_status = 'resolved'
        WHERE webhook_event_id = 'seed-line-report-2569-11-09' AND khaeng_name IS NULL
        """
    )
    conn.execute(
        """
        UPDATE proposal
        SET khaeng_name = 'ขอนแก่น'
        WHERE khaeng_name IS NULL
          AND (
              gate_id IN (SELECT id FROM gate WHERE khaeng = 'ขอนแก่น')
              OR line_message_id IN (SELECT id FROM line_message WHERE webhook_event_id = 'seed-line-report-2569-11-09')
          )
        """
    )
    gate_codes.backfill(conn)
    # ฐานเก่าสร้างบัญชีหาดใหญ่ด้วยตัวย่อผิด เปลี่ยนเฉพาะชื่อที่แสดง ไม่แตะรหัสผ่าน
    conn.execute(
        "UPDATE account SET display_name = 'สสญ.หใ. (หาดใหญ่)' WHERE username = 'hatyai' AND display_name = 'สสญ.หด. (หาดใหญ่)'"
    )
    ensure_default_accounts(conn, updated_at=ts)
    has_kk = conn.execute("SELECT 1 FROM gate WHERE khaeng = 'ขอนแก่น' LIMIT 1").fetchone()
    if has_kk:
        conn.execute(
            """
            INSERT OR IGNORE INTO khaeng_setting (khaeng, live_since, initial_confirmed_at, initial_confirmed_by)
            VALUES ('ขอนแก่น', NULL, ?, 'ข้อมูลเดิมก่อนขึ้น 4 แขวง')
            """,
            (ts,),
        )
    conn.commit()


def load_bn_open_dates(xlsx_path: pathlib.Path) -> dict[str, tuple[str, str | None]]:
    """ดึงวันเปิดใช้งานจากชีต 'เครื่องกั้นถนน บัวใหญ่-หนองคาย' (คอลัมน์ 13) เพื่อใช้เสริมกรณีชีตหลักว่าง"""
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    ws_bn = wb["เครื่องกั้นถนน บัวใหญ่-หนองคาย"]
    out: dict[str, tuple[str, str | None]] = {}
    for r in range(4, ws_bn.max_row + 1):
        seq = ws_bn.cell(r, 1).value
        if not isinstance(seq, (int, float)):
            continue
        km_norm, _, _ = nr.normalize_km(ws_bn.cell(r, 3).value)
        open_date, date_warn = nr.validate_open_date(ws_bn.cell(r, 13).value)
        if open_date != "ไม่มีข้อมูล":
            out[km_norm] = (open_date, date_warn)
    return out


def parse_line_type_counts(text: str) -> dict[tuple[str, str], int]:
    """อ่านจำนวนเครื่องกั้นแยก (ในทางคู่/นอกทางคู่, ชนิด) จากรายงานประจำวัน LINE"""
    return plr.parse_line_type_counts(text)


def build_initial_registry_proposals(
    gates: list[dict[str, Any]],
    gate_id_by_km: dict[str, int],
    line_text: str,
) -> list[dict[str, Any]]:
    """เปรียบเทียบทะเบียนจาก xlsx กับรายงานประจำวัน 9 พ.ย. แล้วสร้างข้อเสนอปรับทะเบียนชุดแรก (ไม่แก้ทะเบียนเอง)"""
    proposals: list[dict[str, Any]] = []
    parsed = plr.parse_line_message(line_text, gates)

    # 1) รายการที่ระบุว่า "ไม่ได้ใช้งาน" ในรายงานประจำวัน -> ข้อเสนอเปลี่ยน gate_status
    for oos in parsed["out_of_service"]:
        km_res = oos["match"]
        matched_gate = km_res.get("matched_gate")
        gate_km = matched_gate["km"] if matched_gate else oos["raw_km"]
        gate_id = gate_id_by_km.get(gate_km) if matched_gate else None
        proposals.append({
            "proposal_kind": "registry_change",
            "registry_change_kind": "status_change",
            "gate_id": gate_id,
            "raw_km": oos["raw_km"],
            "km_match_status": km_res.get("status", "กม. ไม่ตรงทะเบียน"),
            "km_diff_meters": km_res.get("diff_m"),
            "proposed_payload": {
                "field": "gate_status",
                "old_value": "ปกติ",
                "new_value": "ไม่ได้ใช้งาน",
                "km": gate_km,
                "reason": "รายงานประจำวัน 9 พ.ย. 69 ระบุว่าไม่ได้ใช้งาน",
                "source_line": oos["note"],
            },
        })

    # 2) เทียบยอดจำนวนเครื่องกั้นแยกตาม (ในทางคู่/นอกทางคู่, ชนิด)
    reg_counts = Counter((g["double_track"], g["type"]) for g in gates)
    line_counts = parse_line_type_counts(line_text)
    all_types = sorted({t for _, t in reg_counts} | {t for _, t in line_counts})

    for gate_type in all_types:
        reg_out = reg_counts.get(("นอกทางคู่", gate_type), 0)
        reg_in = reg_counts.get(("ในทางคู่", gate_type), 0)
        line_out = line_counts.get(("นอกทางคู่", gate_type), 0)
        line_in = line_counts.get(("ในทางคู่", gate_type), 0)
        if (reg_out, reg_in) != (line_out, line_in):
            proposals.append({
                "proposal_kind": "registry_change",
                "registry_change_kind": "type_count_mismatch",
                "gate_id": None,
                "raw_km": None,
                "km_match_status": None,
                "km_diff_meters": None,
                "proposed_payload": {
                    "gate_type": gate_type,
                    "registry_total": reg_out + reg_in,
                    "registry_by_double_track": {"นอกทางคู่": reg_out, "ในทางคู่": reg_in},
                    "line_total": line_out + line_in,
                    "line_by_double_track": {"นอกทางคู่": line_out, "ในทางคู่": line_in},
                    "reason": (
                        f"ชนิด {gate_type} ยอดรวมตรงกัน ({reg_out + reg_in} แห่ง) "
                        f"แต่แยกในทางคู่/นอกทางคู่ไม่ตรง: ทะเบียน Excel ({reg_out}/{reg_in}) "
                        f"ต่างจากรายงาน LINE 9 พ.ย. ({line_out}/{line_in})"
                    ),
                },
            })

    return proposals


def sql_literal(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "1" if val else "0"
    if isinstance(val, (int, float)):
        return str(val)
    text = str(val).replace("'", "''")
    return f"'{text}'"


def export_sql(conn: sqlite3.Connection, out_sql_path: pathlib.Path) -> None:
    """ส่งออกฐานข้อมูลเป็นไฟล์ข้อความ .sql ที่มีคอมเมนต์ไทยและ INSERT เรียงตามตาราง"""
    lines = [SCHEMA_SQL.strip(), "", "BEGIN TRANSACTION;"]
    for table in TABLE_EXPORT_ORDER:
        cols_info = conn.execute(f"PRAGMA table_info({table})").fetchall()
        col_names = [row[1] for row in cols_info]
        order_col = "id" if "id" in col_names else "rowid"
        rows = conn.execute(f"SELECT {', '.join(col_names)} FROM {table} ORDER BY {order_col}").fetchall()
        if not rows:
            continue
        lines.append("")
        lines.append(f"-- ข้อมูลตาราง {table} ({len(rows)} แถว)")
        col_list = ", ".join(col_names)
        for r in rows:
            vals = ", ".join(sql_literal(v) for v in r)
            lines.append(f"INSERT INTO {table} ({col_list}) VALUES ({vals});")
    lines.append("")
    lines.append("COMMIT;")
    out_sql_path.parent.mkdir(parents=True, exist_ok=True)
    out_sql_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def init_database(
    root: pathlib.Path = ROOT,
    db_path: pathlib.Path | None = None,
    sql_path: pathlib.Path | None = None,
    export_sql_file: bool = True,
) -> dict[str, Any]:
    """สร้างฐานข้อมูล SQLite และ (ถ้าเปิด export_sql_file) ส่งออกไฟล์ SQL จากข้อมูลตั้งต้นของเดโม"""
    kk_xlsx = root / "data" / "source" / "ข้อมูลเครื่องกั้นถนน-สสญ.ขอ.xlsx"
    area_xlsx = root / "data" / "source" / "เขตพื้นที่รับผิดชอบ-สส.xlsx"
    line_txt_path = root / "data" / "source" / "รายงานประจำวัน-LINE-2569-11-09.txt"
    seed_path = root / "data" / "seed.json"

    if db_path is None:
        db_path = root / "data" / "runtime" / "khonkaen.db"
    if export_sql_file and sql_path is None:
        sql_path = root / "data" / "khonkaen.sql"

    units_data = nr.build_all_units_and_tons(area_xlsx)
    reg = nr.build_khonkaen_registry(kk_xlsx)
    bn_open_dates = load_bn_open_dates(kk_xlsx)
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    line_text = line_txt_path.read_text(encoding="utf-8")

    # จับคู่พิกัดจาก seed.json เฉพาะรายการที่จับคู่ กม. กับทะเบียนได้ตรงแน่นอน (<= 50 ม.)
    coord_by_km: dict[str, tuple[float, float]] = {}
    for entry in seed.get("open_gates_khonkaen", []):
        m_res = plr.match_km(entry["km"], reg["gates"])
        if m_res.get("matched"):
            coord_by_km[m_res["matched_gate"]["km"]] = (entry["lat"], entry["lng"])

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)

        # 1. นำเข้า unit_ton (14 แขวง, 66 ตอน, 1,234 เครื่อง)
        for u in units_data["units"]:
            for t in u["tons"]:
                bt = t["by_type"]
                conn.execute(
                    """
                    INSERT INTO unit_ton (
                        center, division, khaeng, khaeng_full_name, ton, area,
                        total_gates, count_g0, count_g1, count_g2, count_g3, count_g4, count_k1, count_k2, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        u["center"],
                        None,
                        u["name"],
                        u["full_name"],
                        t["short_name"],
                        t["area"],
                        t["total"],
                        bt["ก.0"],
                        bt["ก.1"],
                        bt["ก.2"],
                        bt["ก.3"],
                        bt["ก.4"],
                        bt["ข.1"],
                        bt["ข.2"],
                        t["note"] or None,
                    ),
                )

        # 2. นำเข้า gate (ทะเบียนเครื่องกั้นขอนแก่น 180 เครื่อง)
        gate_id_by_km: dict[str, int] = {}
        date_warnings_count = 0
        for g in reg["gates"]:
            open_date = g["open_date"]
            date_warning = g["date_warning"]
            if open_date == "ไม่มีข้อมูล" and g["km"] in bn_open_dates:
                open_date, date_warning = bn_open_dates[g["km"]]
            if date_warning:
                date_warnings_count += 1
            lat, lng = coord_by_km.get(g["km"], (None, None))
            cur = conn.execute(
                """
                INSERT INTO gate (
                    seq, km, km_meters, center, division, khaeng, ton,
                    between_stations, gate_type, system_type, brand, installer,
                    double_track, open_date, date_warning, caretaker, warranty,
                    gate_status, lat, lng, is_active, note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    g["seq"],
                    g["km"],
                    g["km_meters"],
                    "ส่วนภูมิภาค",
                    None,
                    g["khaeng"],
                    g["ton"],
                    g["between"],
                    g["type"],
                    g["system"],
                    g["brand"],
                    g["installer"],
                    g["double_track"],
                    open_date,
                    date_warning,
                    g["owner"],
                    g["warranty"],
                    "ปกติ",
                    lat,
                    lng,
                    1,
                    g["note"] if g["note"] != "ไม่มีข้อมูล" else None,
                    SEED_TIMESTAMP,
                ),
            )
            gate_id_by_km[g["km"]] = cur.lastrowid

        gate_codes.backfill(conn)

        # 3. นำเข้าเหตุขัดข้องตัวอย่างของแขวงขอนแก่น (เปิดค้าง 6 + ประวัติปิดแล้ว 3 ของ กม.537+279.35)
        for sf in SEED_OPEN_FAULTS:
            gid = gate_id_by_km[sf["km"]]
            cur_f = conn.execute(
                """
                INSERT INTO fault (
                    gate_id, report_telegram, reported_at, symptom, cause,
                    usability, watchkeeper_status, repair_status,
                    source_channel, created_by, created_at, updated_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'web', 'สสญ.ขอ.', ?, 'สสญ.ขอ.', ?)
                """,
                (
                    gid,
                    sf["report_telegram"],
                    sf["reported_at"],
                    sf["symptom"],
                    sf["cause"],
                    sf["usability"],
                    sf["watchkeeper_status"],
                    sf["repair_status"],
                    SEED_TIMESTAMP,
                    SEED_TIMESTAMP,
                ),
            )
            conn.execute(
                """
                INSERT INTO fault_progress (
                    fault_id, repair_status, usability, watchkeeper_status,
                    related_telegram, note, source_channel, recorded_by, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'web', 'สสญ.ขอ.', ?)
                """,
                (
                    cur_f.lastrowid,
                    sf["repair_status"],
                    sf["usability"],
                    sf["watchkeeper_status"],
                    sf["report_telegram"],
                    sf["note"],
                    sf["reported_at"],
                ),
            )
            conn.execute(
                "UPDATE gate SET gate_status = 'ชำรุด', updated_at = ? WHERE id = ?",
                (SEED_TIMESTAMP, gid),
            )

        for cf in SEED_CLOSED_FAULTS:
            gid = gate_id_by_km[cf["km"]]
            conn.execute(
                """
                INSERT INTO fault (
                    gate_id, report_telegram, reported_at, symptom, cause,
                    usability, watchkeeper_status, repair_status,
                    cancel_telegram, cancelled_at, repair_detail, spare_parts,
                    source_channel, created_by, created_at, updated_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'ใช้ไม่ได้', 'ไม่ต้องจัด', 'แก้ไขแล้ว', ?, ?, ?, ?, 'web', 'สสญ.ขอ.', ?, 'สสญ.ขอ.', ?)
                """,
                (
                    gid,
                    cf["report_telegram"],
                    cf["reported_at"],
                    cf["symptom"],
                    cf["cause"],
                    cf["cancel_telegram"],
                    cf["cancelled_at"],
                    cf["repair_detail"],
                    cf["spare_parts"],
                    SEED_TIMESTAMP,
                    SEED_TIMESTAMP,
                ),
            )

        # 4. บันทึกข้อความรายงานประจำวัน 9 พ.ย. 2569 และข้อเสนอปรับทะเบียนชุดแรก
        cur_msg = conn.execute(
            """
            INSERT INTO line_message (
                webhook_event_id, line_message_id, group_id,
                sender_user_id, sender_display_name, message_kind,
                raw_text, received_at, is_edited, is_unsent, raw_webhook_json,
                khaeng_name, khaeng_status, khaeng_note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, NULL, 'ขอนแก่น', 'resolved', NULL)
            """,
            (
                "seed-line-report-2569-11-09",
                None,
                None,
                None,
                "รายงานประจำวัน 9 พ.ย. 69 (seed)",
                "daily_report",
                line_text,
                LINE_REPORT_TIMESTAMP,
            ),
        )
        msg_id = cur_msg.lastrowid

        proposals = build_initial_registry_proposals(reg["gates"], gate_id_by_km, line_text)
        for p in proposals:
            conn.execute(
                """
                INSERT INTO proposal (
                    line_message_id, khaeng_name, source_kind, source_label,
                    proposal_kind, registry_change_kind,
                    gate_id, fault_id, raw_km, km_match_status, km_diff_meters,
                    proposed_payload_json, status
                ) VALUES (?, 'ขอนแก่น', 'line', 'รายงานประจำวัน 9 พ.ย. 69 (seed)', ?, ?, ?, NULL, ?, ?, ?, ?, 'pending')
                """,
                (
                    msg_id,
                    p["proposal_kind"],
                    p["registry_change_kind"],
                    p["gate_id"],
                    p["raw_km"],
                    p["km_match_status"],
                    p["km_diff_meters"],
                    json.dumps(p["proposed_payload"], ensure_ascii=False),
                ),
            )

        ensure_default_accounts(conn, updated_at=SEED_TIMESTAMP)
        conn.execute(
            """
            INSERT OR IGNORE INTO khaeng_setting (khaeng, live_since, initial_confirmed_at, initial_confirmed_by)
            VALUES ('ขอนแก่น', NULL, ?, 'ระบบเริ่มต้น')
            """,
            (SEED_TIMESTAMP,),
        )

        conn.commit()
        if export_sql_file and sql_path is not None:
            export_sql(conn, sql_path)
    finally:
        conn.close()

    return {
        "db_path": str(db_path),
        "sql_path": str(sql_path) if (export_sql_file and sql_path is not None) else None,
        "unit_ton_rows": sum(len(u["tons"]) for u in units_data["units"]),
        "units_total_gates": units_data["grand_total"],
        "khonkaen_gates": reg["total"],
        "date_warnings_count": date_warnings_count,
        "initial_proposals_count": len(proposals),
        "proposals": proposals,
    }


def main() -> None:
    res = init_database()
    print(f"[OK] สร้างฐานข้อมูล: {res['db_path']}")
    print(f"[OK] ส่งออกไฟล์ SQL: {res['sql_path']}")
    print(f"     unit_ton: {res['unit_ton_rows']} ตอน, รวม {res['units_total_gates']} เครื่อง")
    print(f"     gate (ขอนแก่น): {res['khonkaen_gates']} เครื่อง, คำเตือนวันที่ {res['date_warnings_count']} รายการ")
    print(f"     ข้อเสนอปรับทะเบียนชุดแรก: {res['initial_proposals_count']} รายการ (รอดำเนินการยืนยัน)")
    for p in res["proposals"]:
        print(f"     - [{p['registry_change_kind']}] {p['proposed_payload']['reason']}")


if __name__ == "__main__":
    main()

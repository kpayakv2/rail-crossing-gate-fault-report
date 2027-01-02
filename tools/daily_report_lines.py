#!/usr/bin/env python3
"""แตกข้อความรายงานประจำวันเป็นรายการ โดยไม่ทิ้งบรรทัดใดไปเงียบ ๆ

โมดูลนี้ดูข้อความอย่างเดียว ไม่รู้จักทะเบียนหรือฐานข้อมูล ทุกบรรทัดจะลงเอยเป็นอย่างใดอย่างหนึ่ง:
รายการ (Entry) ส่วนต่อของรายการก่อนหน้า หรือบรรทัดที่ข้าม (SKIPPED) พร้อมเหตุผลให้คนดูย้อนได้
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from gate_match import to_arabic
from telegram_reader import on_trial, read_section_date, read_telegrams, same_telegram, says_fixed

# ชนิดรายการ
FAULT = "fault"            # เครื่องกั้นชำรุด (หรือแก้ไขแล้วในวันนั้น)
NOT_IN_USE = "not_in_use"  # "ไม่ได้ใช้งาน" → ข้อเสนอปรับทะเบียน
INACTIVE = "inactive"      # ยกเลิก ปิดระบบ หรือกำลังก่อสร้าง
NORMAL = "normal"
STATION = "station"        # อาณัติสัญญาณที่สถานี
UNREAD = "unread"
SKIPPED = "skipped"        # หัวรายงาน ข้อความประจำ หรือบรรทัดสรุป

# บริบทจากหัวข้อเท่านั้น: รายการข้างใต้แก้ไขเสร็จแล้ว / หัวข้อรวมทั้งเครื่องชำรุดและเครื่องที่ยกเลิก
_FIXED = "fixed"
_MIXED = "mixed"


@dataclass
class Entry:
    kind: str
    text: str
    kms: list[str] = field(default_factory=list)
    scope: str = ""
    reason: str = ""
    numbered: bool = False
    # เหตุการณ์เพิ่มเติมที่เขียนต่อใต้รายการ แยกจาก text เพื่อไม่ให้โทรเลขหรือวันที่ในนี้ไปแทนของรายการ
    details: list[str] = field(default_factory=list)
    headed: bool = False  # อยู่ใต้หัวข้อที่บอกว่าเครื่องกั้นชำรุด
    day: str = ""  # วันที่ของส่วนที่รายการอยู่ ("ณ วันที่ ...") ว่าง = วันของรายงาน


# "กม." เว้นได้เมื่อมีเครื่องหมาย + ส่วนแบบ กม./เสา ต้องมีคำนำหน้า ไม่อย่างนั้นจะปนกับวันที่และเลขโทรเลข
_KM_RE = re.compile(
    r"(?:กม[.\s]*)?(?P<plus>(?:สทบ[.\s]*)?(?<![\d+/])\d+\s*\+\s*\d+(?:\.\d+)?)"
    r"|กม[.\s]*(?P<pole>(?:สทบ[.\s]*)?\d+/\d+(?:\s*-\s*\d+(?:/\d+)?)?(?![\d/]))"
    r"|(?P<stb>(?:สทบ|เสา(?:โทรเลข)?(?:\s*ที่)?)[.\s]*\d+/\d+(?:\s*-\s*\d+(?:/\d+)?)?(?![\d/]))"
)
_BARE_POLE_RE = re.compile(r"^\d+/\d+(?:-\d+(?:/\d+)?)?(?![\d/])")
_NUMBER_RE = re.compile(
    r"^(?:\(?\d{1,2}(?:\.\d{1,2})*\s*[).]|\d{1,2}(?:\.\d{1,2})+)(?![\d+/])(?!\s*(?:น\.|kva|kw|a\b|v\b|โวลต์|แอมป์|เมตร|ม\.))\s*",
    re.IGNORECASE,
)
_BULLET_RE = re.compile(r"^[-–—•*▪]+\s*")
_CONNECTOR_RE = re.compile(r"^(?:[\s,.;:/&()]|และ|กับ|หรือ|-)*$")
_MORE_KM_RE = re.compile(r"(?:และ|กับ|,)\s*$")  # "กม.… และ" แล้ว กม. ถัดไปอยู่บรรทัดใหม่
_REFERENCE_RE = re.compile(r"(?:จาก|ยืม|ย้ายไป|ถึง|ใกล้|แทน|เหมือน|เช่นเดียวกับ)\s*$")

_TYPE_RE = re.compile(r"^(?:ชนิด\s*)?[กข]\s*\.\s*\d")
_SCOPE_RE = re.compile(r"(?P<out>นอกทางโครงการทางคู่)|(?P<in>ในเขตโครงการทางคู่)")
_COUNT_RE = re.compile(r"(?:\d+|-|–|ไม่มี)\s*(?:แห่ง|เครื่อง|รายการ|จุด|สถานี)")
_TITLE_RE = re.compile(
    r"ประจำ\s*วัน|^(?:แจ้ง|รายงาน)\s*(?:สถานะ|สถานการณ์|เครื่องกั้น|แขวง|สสญ)|^(?:แขวง|สสญ)"
)
# ขึ้นส่วนใหม่ของรายงาน ไม่ใช่ส่วนต่อของรายการข้างบน
_SECTION_RE = re.compile(r"^ใน\s*ส่วน(?:ของ)?\s*(?:ระบบ|งาน|อุปกรณ์|เครื่องกั้น|อาณัติ)|^ณ\s*วันที่|รายละเอียด\s*(?:มี\s*)?(?:ดังนี้|ดังต่อไปนี้)\s*:?$")
# หัวข้อที่บอกจำนวนเครื่องหรือแห่ง เช่น "ข.1 จำนวน 96 แห่ง" "เครื่องกั้นถนนฯ ขัดข้องได้รับการแก้ไขแล้วมีจำนวน 1 เครื่อง"
_COUNT_LINE_RE = re.compile(r"^(?:[กข]\s*\.\s*\d|เครื่องกั้น|ระบบอาณัติ|อาณัติ).*จำนวน\s*\d+\s*(?:แห่ง|เครื่อง)")
# วันที่หรือเวลาลอย ๆ: ถ้าอยู่ใต้รายการถือเป็นส่วนต่อของรายการนั้น
_WHEN_RE = re.compile(r"^(?:วันที่\s*)?\d{1,2}\s*[ก-ฮเ][ก-๙]*\.?(?:[ก-ฮ]\.)?\s*\d{2,4}$|^(?:เวลา\s*)?\d{1,2}[.:]\d{2}\s*น\.?$")
_CLOSING_RE = re.compile(r"^(?:เรื่อง|เรียน|จึงเรียน|ขอบคุณ|ขอบพระคุณ|ผู้รายงาน|ลงชื่อ|สวัสดี|(?:นะ)?(?:ครับ|ค่ะ)$)")

_NO_FAULT_RE = re.compile(
    r"ไม่(?:มี|พบ)\S*\s*(?:เสีย|ชำรุด|ขัดข้อง|เหตุ)\S*|ไม่(?:มี|พบ)\S*(?:เสีย|ชำรุด|ขัดข้อง|เหตุ)\S*"
    r"|(?:เสีย|ชำรุด|ขัดข้อง)\s*[=:]*\s*(?:0(?!\d)|ไม่มี|[-–](?=\s*(?:แห่ง|เครื่อง|ปกติ|[,/)]|$)))"
)
_ZERO_INACTIVE_RE = re.compile(
    r"(?:ยกเลิก|ไม่ได้ใช้งาน|ปิดระบบ|ก่อสร้าง|แก้ไขแล้ว(?:เสร็จ)?)\s*[=:]*\s*(?:0(?!\d)|ไม่มี|[-–](?=\s*(?:แห่ง|เครื่อง|[,/)]|$)))"
)
_COUNT_HEAD_RE = re.compile(
    r"^(?:เสีย|ชำรุด|ขัดข้อง|ปกติ|ยกเลิก|ไม่ได้ใช้งาน|แก้ไข|รวม|ทั้งหมด|คงเหลือ|อยู่ระหว่าง|กำลังก่อสร้าง|ใช้งาน|ปิดระบบ|เครื่องกั้น)"
)
_GATE_HEAD_RE = re.compile(r"^(?:รายการ)?เครื่องกั้น(?:ถนน)?\s*(?:ที่)?(?:ยัง)?\s*(?:ชำรุด|เสีย|ขัดข้อง|ยกเลิก|ไม่ได้ใช้งาน|แก้ไข)")
# "ค้าง" เป็นอาการเฉพาะเมื่อเครื่องกั้นเองค้าง ไม่ใช่งานค้าง ค้างซ่อม ชำรุดค้างจากเดือนก่อน หรือยอดค้างกี่แห่ง
_STUCK = (
    r"กั้น(?:ถนน)?\s?\S*?\s?(?<!งาน)(?<!เหตุ)(?<!ที่)(?<!คง)(?<!ตก)(?<!ชำรุด)(?<!เสีย)(?<!ขัดข้อง)(?<!ยกเลิก)(?<!ยกเลิก\s)ค้าง"
    r"(?=$|\s|[,.()]|ครับ|คับ|ค่ะ|คะ|นะ|อยู่|แล้ว|ไม่|กลาง|ตั้งแต่|นาน|มา(?!จาก)|\d)"
    r"(?!\s*(?:อยู่\s*)?(?:กี่|\d+\s*(?:แห่ง|เครื่อง|เหตุ|รายการ|จุด|งาน)))"
)
_SYMPTOM_RE = re.compile(
    _STUCK + r"|คาน\S*(?:ไม่|ช้า|หัก|ค้าง|ชำรุด|ขัดข้อง)|ไม่(?:ลง|ขึ้น|ติด|ทำงาน|กลับ|ดัง)|ลงช้า|ขโมย|งัดตู้|ลัก(?:ขโมย|ตัด|ลอบ|ทรัพย์|สาย)|(?:ถูก|โดน|ร้าย)ลัก|(?<!ชุม)(?<!เ)ชน(?!ิด|บท|แดน|ะ)|หัก|สายขาด|ผิดปกติ|ไม่ปกติ"
)
_FAULT_RE = re.compile(
    _SYMPTOM_RE.pattern + r"|ชำรุด|เสีย(?![มว])|ขัดข้อง|ใช้(?:งาน|การ)?ไม่ได้|งดใช้|เข็นแผง|รออะไหล่|รอดำเนินการ|กำลังดำเนินการ|กำลังตรวจ|กำลังแก้|แก้ไข"
)
_NORMAL_RE = re.compile(r"(?<!ไม่)(?<!ผิด)ปกติ")
_NOT_IN_USE_RE = re.compile(r"ไม่ได้ใช้งาน")
_CANCELLED_RE = re.compile(r"(?<!โทรเลข)(?<!โทรเลข )(?<!ท\.)(?<!ท\. )ยกเลิก(?!\s*(?:เหตุ)?(?:ขัดข้อง|โทรเลข|ท\.|เลขที่|(?:ตาม\s*)?(?:ที่\s*)?(?!กม|สทบ)[ก-ฮเ-ไาะ][ก-ฮะ-์]{1,6}\.\s*(?:[ก-ฮเ-ไาะ][ก-ฮะ-์]{0,6}\.\s*)*\d))|เลิกใช้|ปิดระบบ|ปิดการใช้งาน")
_CONSTRUCTION_RE = re.compile(r"(?:กำลัง|ระหว่าง(?:การ)?)\s*ก่อสร้าง")

_GATE_WORD_RE = re.compile(r"คาน|(?:เครื่อง|ไม้|แผง)กั้น|ไฟวาบ|(?<![ก-ฮ])[กข]\.\s*\d")
_SIGNAL_RE = re.compile(
    r"ประแจ|แทร็?ค|วงจรทาง|เครื่องตกราง|เครื่องทางสะดวก|(?:เสา|โคม|ไฟ)สัญญาณ(?!จราจร|เตือน)|สัญญาณ(?:เข้าเขต|ออก|ประจำที่|เตือนใน|ไฟสี)"
)
_STATION_HEAD_RE = re.compile(r"^(?:งาน|ระบบ|เหตุ|รายงาน|ด้าน|อุปกรณ์)*\s*อาณัติสัญญาณ")

# ---------- ข้อความประจำ: ตัดสินจากหน้าที่ของทั้งบรรทัด ไม่ใช่คำใดคำหนึ่ง ไม่แน่ใจให้คงไว้ในคิว ----------
_KM_WORD_RE = re.compile(r"(?<!\d)(?<!\d\s)กม[.\s]*\d")
_PART_KM_RE = re.compile(r"^กม[.\s]*\d")
_THEFT_RE = re.compile(r"(?:(?:ถูก|โดน)\s*)?(?:คนร้าย\s*)?(?:โจรกรรม|ลัก(?:ขโมย|ตัด|ลอบ|ทรัพย์|สาย)|ขโมย|งัดตู้)")
_PLACE_RE = re.compile(r"บ้าน|สถานี|ชุมชน|ทางผ่าน|(?<!กั้น)ถนน|(?<![ก-ฮ])ถ\.|ระหว่าง(?!\s*(?:การ|รอ|ดำเนินการ|ซ่อม|จัด))")
_COUNTED_FAULT_RE = re.compile(
    r"(?:ชำรุด|เสีย|ขัดข้อง)\s*[=:(]*\s*(?:จำนวน\s*)?\d+\s*(?:แห่ง|เครื่อง|จุด|สถานี)"
    r"|\d+\s*(?:แห่ง|เครื่อง|จุด|สถานี)\s*(?:ที่\s*)?(?:ชำรุด|เสีย|ขัดข้อง)"
)
_AREA_RE = re.compile(
    r"^พื้นที่(?:ใน)?(?:ความ)?รับผิดชอบ(?:ของ)?\s*(?:แขวง|สสญ)"
    r"|^นายตรวจสาย.*\d\s*สถานี"
    r"|^(?:จึง)?(?:เรียน)?(?:มา)?เพื่อ(?:โปรด)?ทราบ"
)
_STATION_SCOPE_RE = re.compile(r"^มีสถานีที่(?:อยู่ใน)?(?:ความ)?รับผิดชอบ\s*(?:จำนวน\s*)?\d+\s*(?:แห่ง|สถานี)")
_CLOSED_LINE_NOTE_RE = re.compile(
    r"^หมายเหตุ\s*[:.–-]?\s*อีก\s*\d+\s*แห่ง\s*(?:ที่\s*)?(?:ชำรุด|เสีย|ขัดข้อง).*(?:ปิดทาง|ไม่มีการเดิน)"
)
# "อีก 1 แห่ง" ที่บอกแค่ช่วงสถานี ชี้เครื่องไม่ได้ ต้องให้คนเลือก
_ONE_MORE_GATE_RE = re.compile(
    r"^หมายเหตุ.*(?:อีก\s*(?:จำนวน\s*)?1\s*(?:แห่ง|เครื่อง|จุด).*(?:ชำรุด|เสีย(?![มว])|ขัดข้อง)"
    r"|(?:ชำรุด|เสีย|ขัดข้อง)\s*อีก\s*(?:จำนวน\s*)?1\s*(?:แห่ง|เครื่อง|จุด))"
)
_TYPE_SUMMARY_RE = re.compile(r"^ประเภท\s*[กข]\s*\.\s*\d.*\d\s*แห่ง")
_FAULT_PART_RE = re.compile(r"^(?:ใน)?ส่วนที่\s*(?:ขัดข้อง|ชำรุด|เสีย)\s*[กข]\s*\.\s*\d.*\d\s*แห่ง")
_REMOVAL_RE = re.compile(r"^รอ\s*(?:การ\s*)?อนุมัติ\s*(?:ให้\s*)?(?:การ\s*)?รื้อถอน$")

# บรรทัดที่มีแต่คำว่าแก้ไขแล้ว: มีคำนำแบบ "รายการที่" เป็นหัวข้อแน่ ถ้าไม่มีต้องดูบรรทัดรอบข้าง
_FIXED_LINE_RE = re.compile(
    r"^(?P<lead>(?:รายการ|เครื่อง(?:กั้น(?:ถนน)?)?|งาน|เหตุ|ส่วน)\s*(?:ที่)?\s*)?(?:ได้)?แก้ไข\s*(?:แล้ว|เสร็จ|เรียบร้อย|\s)+(?:ใน)?(?:วันนี้)?$"
)
_NOTHING_RE = re.compile(r"^[-–\s]*(?:ไม่มี(?:รายการ)?|0\s*(?:แห่ง|เครื่อง|รายการ)?|[-–]+)$")
_WAITING_RE = re.compile(r"รอ\s*(?:การ)?\s*(?:แก้ไข|ดำเนินการ|อะไหล่|ซ่อม)|กำลัง|ยังไม่")
_NOT_THEFT_RE = re.compile(r"(?:ไม่(?:มี|พบ|ได้)?(?:การ|ถูก)?|เคย(?:ถูก)?|ป้องกัน(?:การ|ถูก)?|กัน)\s*(?:ถูก|โดน|คนร้าย|การ)*\s*$")

_SIDE = r"ด้าน\s*(?:ทิศ\s*)?(?:เหนือ|ใต้|ตะวันออก|ตะวันตก)"
_PAIR = r"(?:สถานี\s*)?[ก-๙.]+\s*[-–]\s*(?:สถานี\s*)?[ก-๙.]+"
_STATION_LIST_RE = re.compile(
    rf"^(?:สถานี\s*[ก-๙.]+\s+)?(?:{_SIDE}\s*)?ระหว่าง\s*{_PAIR}(?:\s*{_SIDE})?$|^สถานี\s*[ก-๙.]+\s*{_SIDE}$"
)
_STATION_LIST_PLAIN_RE = re.compile(rf"^{_PAIR}(?:\s*{_SIDE})?$|^สถานี\s*[ก-๙.]+$")
# คำเหล่านี้อาจเป็นอาการที่ต่อท้ายชื่อสถานี ถ้าไปตรงกับชื่อจริงบรรทัดนั้นแค่เข้าคิวตามเดิม
_TROUBLE_RE = re.compile(
    _FAULT_RE.pattern + r"|โจรกรรม|คาน|ดับ|พัง|ขาด|ค้าง|หลุด|ล้ม|ไม่|งด|ไหม้|รั่ว|ช็อต|เอียง|งอ|หาย|แตก|ท่วม"
)

# เหตุการณ์ถูกงัดหรือขโมยที่เขียนต่อใต้รายการ ขึ้นต้นด้วยวันที่หรือคำเชื่อม ไม่ใช่ชื่อสถานที่
_DETAIL_RE = re.compile(
    r"^(?:(?:รอ|กำลัง)ดำเนินการ|รออะไหล่|หมายเหตุ|และ|ต่อมา|เมื่อ|เนื่องจาก|เพราะ|สาเหตุ|[\s:])*"
    r"(?:วันที่|\d{1,2}\s*[ก-ฮเ][ก-๙]*\.|ถูก|โดน|มีคนร้าย|คนร้าย|โจรกรรม)"
)
_ELSEWHERE_RE = re.compile(
    _PLACE_RE.pattern + r"|เครื่องกั้น(?!ถนน(?:\s|$)|\s|$|และ|รอ)|(?<!วัน)(?<!เลข)(?<!หน้า)(?<!พื้น)ที่(?!\s*(?:ตู้|อุปกรณ์))"
)
_HAS_REFERENCE_RE = re.compile(r"โทรเลข|ท\.|ลว\.?\s*\d|วันที่\s*\d")
_DETAIL_CLOSES_RE = re.compile(
    r"แก้ไข\S{0,4}ล้ว|(?:แก้ไข|ซ่อม)\S{0,6}(?:เสร็จ|เรียบร้อย)|(?<!ไม่)(?<!ผิด)ปกติ|ยกเลิก|เลิกใช้|ใช้(?:งาน|การ)?ได้|ไม่ได้ใช้งาน|ปิดระบบ|คืนดี"
)

WHY_NO_KM = "อ่านไม่ออก: มีอาการชำรุดแต่ไม่พบเลข กม."
_WHY_UNKNOWN = "อ่านไม่ออก: ไม่ตรงกับรูปแบบรายงานที่รู้จัก"
_WHY_NO_STATUS = "พบ กม. แต่ไม่บอกว่าชำรุดหรือปกติ"
_WHY_CONFLICT = "ข้อความขัดกัน: มีทั้งอาการชำรุดและคำว่ายกเลิกหรือปิดระบบ"
_WHY_IN_INACTIVE = "อยู่ใต้หัวข้อยกเลิกหรือกำลังก่อสร้าง แต่รายการบอกว่าชำรุด"
_WHY_IN_FIXED = "อยู่ใต้หัวข้อแก้ไขแล้วเสร็จ แต่รายการไม่บอกว่าแก้ไขแล้ว"
_WHY_DETAIL = "รายละเอียดใต้รายการนี้บอกว่าแก้ไขแล้ว ปกติ หรือเลิกใช้ ต้องให้คนตรวจ"
_WHY_MAYBE_HEADING = 'มีบรรทัด "แก้ไขแล้ว" ต่อจากรายการนี้ แยกไม่ออกว่าเครื่องนี้แก้ไขแล้ว หรือเป็นหัวข้อของรายการถัดไป'
_SKIP_TITLE = "หัวรายงานหรือคำลงท้าย"
_SKIP_HEADING = "หัวข้อหรือบรรทัดสรุป"
_SKIP_ROUTINE = "ข้อความประจำของรายงาน"
_WHY_SIGNAL = "มี กม. และชื่ออุปกรณ์อาณัติสัญญาณ แยกไม่ออกว่าเป็นเครื่องกั้นหรือของสถานี"


def _find_kms(text: str, numbered: bool = False) -> list[tuple[int, int, str]]:
    """ตำแหน่งและค่าของ กม. ทุกตัว (เริ่ม, จบ, กม.)"""
    out = []
    for m in _KM_RE.finditer(text):
        raw = m.group("plus") or m.group("pole") or m.group("stb")
        out.append((m.start(), m.end(), re.sub(r"\s*\+\s*", "+", raw).strip()))
    if not out and numbered:
        # รูปแบบเดิม "1) 486/5-6 ..." ที่ไม่มีคำว่า กม.
        # ต้องอยู่ต้นรายการ ไม่อย่างนั้นวันที่หรือเลขโทรเลขจะถูกอ่านเป็นเสา
        m2 = _BARE_POLE_RE.search(text)
        if m2:
            out.append((m2.start(), m2.end(), m2.group(0)))
    return out


def _without_posts_of(kms: list[str]) -> list[str]:
    """กม. ตัวเดียวที่เขียนเสากำกับไว้คือเครื่องเดียว เสายังอยู่ในข้อความให้ตัวจับคู่ใช้ตรวจ"""
    plus = [k for k in kms if "+" in k]
    return plus if len(plus) == 1 else kms


def read_kms(text: str) -> list[str]:
    """กม. หรือเสาทุกตัวในข้อความหนึ่งรายการ ตามลำดับ เก็บตัวเลขครบทุกหลัก"""
    found = _find_kms(text, numbered=True)
    if not found:
        return []
    return [k for ks, _ in _split_items(text, found)[1] for k in ks]


def split_by_gate(text: str) -> list[tuple[list[str], str]]:
    """ข้อความเดียวที่พูดถึงหลายเครื่อง แยกเป็น (กม. ของเครื่อง, ข้อความของเครื่องนั้น) กม. ที่ใช้คำอธิบายร่วมกันอยู่กลุ่มเดียว"""
    found = _find_kms(text, numbered=True)
    if not found:
        return []
    lead, parts = _split_items(text, found)
    if len(parts) == 1:
        return [(parts[0][0], text)]
    return [(kms, f"{lead} {own}".strip() if _status(lead) else own) for kms, own in parts]


def says_fault(text: str) -> bool:
    return _status(text) == FAULT


def says_theft(text: str) -> bool:
    return any(not _NOT_THEFT_RE.search(text[max(0, m.start() - 24):m.start()]) for m in _THEFT_RE.finditer(text))


def symptom_words(text: str) -> set[str]:
    """คำบอกอาการทุกคำในข้อความ ใช้เทียบว่าเล่าอาการเดียวกันหรือไม่"""
    return {re.sub(r"\s+", "", m.group(0)) for m in _SYMPTOM_RE.finditer(to_arabic(text))}


_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("คานลงแล้วไม่ขึ้น", re.compile(r"(?:คาน\S*?|ลง\S*?)ไม่(?:ยก)?ขึ้น")),
    ("คานไม่ลง", re.compile(r"คาน\S*?ไม่(?:ยอม)?ลง")),
    ("คานลงช้า", re.compile(r"ลงช้า")),
    ("คานหัก", re.compile(r"(?<!ไม่)หัก")),
    ("คานค้าง", re.compile(r"คาน\S*?ค้าง|" + _STUCK)),
    ("ไฟวาบไม่ติด", re.compile(r"ไฟ\S*?ไม่ติด")),
    ("เสียงไม่ดัง", re.compile(r"ไม่ดัง")),
    ("สายขาด", re.compile(r"สาย\S*?ขาด")),
    ("ถูกชน", re.compile(r"(?<!ชุม)(?<!เ)ชน(?!ิด|บท|แดน|วน|ะ|ก)|อุบัติเหตุ")),
)


def symptom_kinds(text: str) -> list[str]:
    """อาการที่ข้อความบอก เป็นชื่อเดียวกันแม้เขียนต่างกัน ใช้ดูว่ามีอาการใหม่หรือไม่"""
    s = to_arabic(text)
    return [name for name, rx in _KINDS if rx.search(s)] + (["ถูกโจรกรรม"] if says_theft(s) else [])


_BROKEN_RE = re.compile(_SYMPTOM_RE.pattern + r"|ชำรุด|เสีย(?![มวง])|ขัดข้อง|ใช้(?:งาน|การ)?\s*ไม่ได้|งดใช้")
_NOT_BROKEN_RE = re.compile(r"ไม่(?:ได้)?\s*(?:ชำรุด|เสีย|ขัดข้อง)")
_ASKING_RE = re.compile(r"หรือไม่|หรือ(?:เปล่า|ยัง)|รึ(?:เปล่า|ยัง)|ไหม(?!้)|มั้ย|มั๊ย|[?？]|ไม่แน่ใจ")
_TELLS_TO_DO_RE = re.compile(r"ขอให้|^(?!.*แล้ว).*(?:ตรวจ|ดูแล|แก้ไข|ซ่อม|ทำ)\S*ให้")  # สั่งให้ทำ ไม่ใช่รายงานว่าปกติ
_GUESS_RE = re.compile(r"(?:น่าจะ|คาดว่า|อาจ(?!ารย์)|สงสัย|ถ้า|หาก|กรณี|ป้องกัน|ซ้อม).*|เคย(?:ถูก|มี)?\S*", re.DOTALL)

_USABLE_RE = re.compile(r"ใช้(?:งาน|การ)?ได้(?!บางส่วน|\s*บางส่วน)|ปกติ")

NOT_CLEARLY_BROKEN = "ข้อความไม่บอกชัดว่าเสีย"


def broken_doubt(text: str, *, headed: bool = False, whole: str | None = None) -> str:
    """เหตุผลที่ยังเปิดเหตุจากข้อความนี้เองไม่ได้ ("" = บอกชัดว่าเครื่องกั้นเสีย)

    headed = อยู่ใต้หัวข้อเครื่องกั้นชำรุด · whole = ข้อความทั้งฉบับของข้อความระหว่างวัน ซึ่งต้องพูดถึงเครื่องกั้น
    """
    s = to_arabic(text)
    if whole is not None:
        other = _SIGNAL_RE.search(s) and not _GATE_WORD_RE.search(s)
        if other or not _GATE_WORD_RE.search(to_arabic(whole)):
            return "ข้อความไม่บอกว่าเป็นเครื่องกั้น อาจเป็นอุปกรณ์อื่นที่ กม. เดียวกัน"

    def broken(t: str) -> bool:
        t = _NOT_BROKEN_RE.sub(" ", _NO_FAULT_RE.sub(" ", t))
        return bool(_BROKEN_RE.search(t)) or says_theft(t)

    if _ASKING_RE.search(s):
        return "ข้อความเป็นคำถามหรือไม่แน่ใจว่าเสีย"
    if broken(_GUESS_RE.sub(" ", s)):
        return ""
    if broken(s):
        return "ข้อความไม่แน่ใจว่าเสีย หรือพูดถึงเรื่องที่เคยเกิดหรือสมมติ"
    denied = _NOT_BROKEN_RE.search(s) or _NO_FAULT_RE.search(s) or _USABLE_RE.search(s)
    return "" if headed and not denied else NOT_CLEARLY_BROKEN


def reports_gate_fault(text: str) -> bool:
    """ข้อความบอกอาการชำรุดของเครื่องกั้น (ไม่ใช่อุปกรณ์สัญญาณ)"""
    return says_fault(text) and bool(_GATE_WORD_RE.search(text))


def line_key(text: str) -> str:
    """ข้อความหนึ่งบรรทัดแบบไม่สนช่องว่างและเลขลำดับข้อ ใช้เทียบว่าเป็นบรรทัดเดิม ตัวเลขทุกตัวยังมีผล"""
    s = _BULLET_RE.sub("", to_arabic(text).strip())
    s = re.sub(r"^\d{1,2}[.)]\s*(?=\d+\s*\+\s*\d)", "", _NUMBER_RE.sub("", s))
    s = re.sub(r"(?<=\d)\s+(?=\d)", "\0", s)
    return re.sub(r"\s+", "", s).replace("\0", " ")


def _routine_kind(body: str, *, in_item: bool) -> str | None:
    """บรรทัดที่ไม่มี กม. เป็นข้อความประจำหรือไม่ คืน SKIPPED หรือ STATION (None = ไม่ใช่หรือไม่แน่ใจ)"""
    if _KM_WORD_RE.search(body):
        return None
    # ตัวเลขตั้งแต่สามหลักอาจเป็น กม. ที่พิมพ์เครื่องหมาย + ผิด จึงคงไว้ในคิว
    lone_number = re.fullmatch(r"[\d\s.,]+", body) and not re.search(r"\d{3}", body)
    if not in_item and (lone_number or _REMOVAL_RE.search(body)):
        return SKIPPED
    if _STATION_SCOPE_RE.search(body):
        rest = _STATION_SCOPE_RE.sub("", body)
        return None if _GATE_WORD_RE.search(rest) or re.search(r"บ้าน|ชุมชน|ทางผ่าน|ถนน", rest) else STATION
    rest = _COUNTED_FAULT_RE.sub(" ", _NO_FAULT_RE.sub(" ", body))
    theft = _THEFT_RE.search(rest)
    if _ONE_MORE_GATE_RE.search(body):
        return None
    if _AREA_RE.search(body):
        return None if theft or _FAULT_RE.search(rest) else SKIPPED
    if _CLOSED_LINE_NOTE_RE.search(body):
        return None if theft or _SYMPTOM_RE.search(rest) else SKIPPED
    if _TYPE_SUMMARY_RE.search(body) and _NORMAL_RE.search(body):
        return None if theft or _SYMPTOM_RE.search(rest) or _PLACE_RE.search(body) else SKIPPED
    if _FAULT_PART_RE.search(body):
        rest = _THEFT_RE.sub(" ", rest)
        return None if _SYMPTOM_RE.search(rest) or _PLACE_RE.search(body) else SKIPPED
    return None


def _is_station_list(body: str, in_list: bool) -> bool:
    """ชื่อสถานีหรือช่วงสถานีล้วน ๆ แบบไม่มีคำว่า "ระหว่าง" หรือ "ด้าน" นับเฉพาะเมื่ออยู่ใต้บรรทัดสถานีที่รับผิดชอบ"""
    if _TROUBLE_RE.search(body) or _KM_WORD_RE.search(body):
        return False
    return bool(_STATION_LIST_RE.search(body) or in_list and _STATION_LIST_PLAIN_RE.search(body))


def _status(text: str) -> str | None:
    """ข้อความช่วงนี้บอกสถานะอะไร คืน None ถ้าไม่บอก และ UNREAD ถ้าขัดกันเอง"""
    clean = _NO_FAULT_RE.sub(" ปกติ ", text)
    symptom = bool(_SYMPTOM_RE.search(clean))
    if _NOT_IN_USE_RE.search(clean):
        return NOT_IN_USE
    if _CANCELLED_RE.search(clean):
        return UNREAD if symptom else INACTIVE
    if _CONSTRUCTION_RE.search(clean) and not symptom:
        return INACTIVE
    if _FAULT_RE.search(clean):
        return FAULT
    if _GATE_WORD_RE.search(clean) and says_theft(clean):
        return FAULT
    if _NORMAL_RE.search(clean):
        return NORMAL
    return None


def _heading_context(body: str) -> str | None:
    """หัวข้อที่ไม่มี กม. เปลี่ยนบริบทของรายการข้างใต้เป็นอะไร"""
    if _STATION_HEAD_RE.search(body):
        return STATION
    body = _NO_FAULT_RE.sub(" ปกติ ", _ZERO_INACTIVE_RE.sub(" ", body))
    inactive = _NOT_IN_USE_RE.search(body) or _CANCELLED_RE.search(body) or _CONSTRUCTION_RE.search(body)
    if inactive and re.search(r"(?:เสีย|ชำรุด|ขัดข้อง)\s*[=:]*\s*\d", body):
        return _MIXED
    if _NOT_IN_USE_RE.search(body):
        return NOT_IN_USE
    if _CANCELLED_RE.search(body) or _CONSTRUCTION_RE.search(body):
        return INACTIVE
    if says_fixed(body):
        return _FIXED
    status = _status(body)
    return status if status in (FAULT, NORMAL) else None


def _is_heading(line: str, body: str, *, numbered: bool, in_item: bool) -> bool:
    """บรรทัดที่ไม่มี กม. เป็นหัวข้อหรือบรรทัดสรุป ไม่ใช่เหตุขัดข้องหนึ่งรายการ"""
    if _STATION_HEAD_RE.search(body):
        return True
    if _SYMPTOM_RE.search(_NO_FAULT_RE.sub(" ", body)):
        return False
    if _TYPE_RE.search(body) or _SCOPE_RE.search(body) or body.endswith(":"):
        return True
    if _COUNT_RE.search(body) and (_COUNT_HEAD_RE.search(body) or not in_item and not _FAULT_RE.search(body)):
        return True
    if re.match(r"^[-–]\s*แก้ไข", line) or _GATE_HEAD_RE.search(body):
        return True
    says_fault = bool(_FAULT_RE.search(_NO_FAULT_RE.sub(" ", body)))
    if "เครื่องกั้น" in body and not says_fault and not _THEFT_RE.search(body):
        return True
    if in_item and not numbered:
        return False
    return bool(_COUNT_HEAD_RE.search(body)) and "เครื่องกั้น" not in body or _heading_context(body) == NORMAL


def _split_items(text: str, kms: list[tuple[int, int, str]]) -> tuple[str, list[tuple[list[str], str]]]:
    """แยก กม. หลายตัวเป็นกลุ่ม กม. ที่เขียนติดกันใช้คำอธิบายร่วมกัน คืน (ข้อความนำ, [(กม., ข้อความของกลุ่ม)])"""
    groups: list[list[tuple[int, int, str]]] = []
    for km in kms:
        gap = text[groups[-1][-1][1]:km[0]] if groups else ""
        if groups and _CONNECTOR_RE.match(gap):
            groups[-1].append(km)
        elif groups and _REFERENCE_RE.search(gap):
            continue
        else:
            groups.append([km])
    starts = [g[0][0] for g in groups] + [len(text)]
    parts = [
        (_without_posts_of(list(dict.fromkeys(k[2] for k in g))), text[starts[i]:starts[i + 1]].strip())
        for i, g in enumerate(groups)
    ]
    return text[: starts[0]].strip(), parts


def _resolve(status: str | None, text: str, context: str | None, numbered: bool) -> tuple[str, str]:
    """รวมสถานะในข้อความกับหัวข้อที่ครอบอยู่ คืน (ชนิด, เหตุผลถ้าต้องให้คนตรวจ)"""
    if status == UNREAD:
        return UNREAD, _WHY_CONFLICT
    if context == STATION:
        if _GATE_WORD_RE.search(text):
            context = None
        elif _SIGNAL_RE.search(text):
            return STATION, ""
        else:
            return UNREAD, _WHY_SIGNAL
    elif _SIGNAL_RE.search(text) and not _GATE_WORD_RE.search(text):
        return UNREAD, _WHY_SIGNAL
    if status == FAULT:
        if context in (INACTIVE, NOT_IN_USE):
            return UNREAD, _WHY_IN_INACTIVE
        # "แก้ไขแล้วทดลองใช้งาน ยังไม่คืนดี" บอกเองชัดว่าเหตุยังไม่จบ แม้อยู่ใต้หัวข้อแก้ไขแล้ว
        if context == _FIXED and not says_fixed(text) and not on_trial(text):
            return UNREAD, _WHY_IN_FIXED
        return FAULT, ""
    if status:
        return status, ""
    if context in (INACTIVE, NOT_IN_USE, NORMAL, FAULT):
        return context, ""
    if context == _FIXED:
        return UNREAD, _WHY_IN_FIXED
    if numbered and context != _MIXED:
        return FAULT, ""
    return UNREAD, _WHY_NO_STATUS


@dataclass
class _Block:
    line: str       # ข้อความพร้อมส่วนต่อ (ตัดเลขข้อแล้ว)
    numbered: bool  # เลขข้อแบบเดิม "1)" ซึ่งนับเป็นเหตุแม้ไม่บอกอาการ
    context: str | None
    scope: str
    in_list: bool = False  # อยู่ใต้บรรทัดสถานีที่รับผิดชอบ
    day: str = ""
    unclear: str = ""      # เหตุที่ต้องให้คนตรวจแม้อ่านรายการได้
    details: list[str] = field(default_factory=list)


def _takes_detail(block: _Block, body: str) -> bool:
    """บรรทัดนี้เล่าเหตุการณ์ต่อจากรายการที่บอกอาการไว้แล้ว โดยไม่เอ่ยถึงที่อื่น"""
    if not (_DETAIL_RE.search(body) and _THEFT_RE.search(body)) or _ELSEWHERE_RE.search(body):
        return False
    if _SIGNAL_RE.search(body) and not _GATE_WORD_RE.search(body):
        return False
    kms = _find_kms(block.line, block.numbered)
    if not kms or len(_split_items(block.line, kms)[1]) != 1:
        return False
    # รายการที่ยังไม่บอกอาการ ให้บรรทัดนี้เป็นคำอธิบายของรายการ เว้นแต่มีโทรเลขหรือวันที่อีกชุดที่จะไปทับของเดิม
    told = (
        _SYMPTOM_RE.search(block.line)
        or _THEFT_RE.search(block.line)
        or _HAS_REFERENCE_RE.search(block.line) and _HAS_REFERENCE_RE.search(body)
    )
    return bool(told) and _status(block.line) in (FAULT, None)


def _entries_of(block: _Block) -> list[Entry]:
    out = _entries_of_line(block)
    for e in out:
        e.headed, e.day = block.context == FAULT, block.day
    if block.unclear:
        for e in out:
            if e.kind == FAULT:
                e.kind, e.reason = UNREAD, block.unclear
    if not block.details:
        return out
    text = " ".join(block.details)
    if out[0].kind in (FAULT, UNREAD) and not _DETAIL_CLOSES_RE.search(text):
        out[0].details = list(block.details)
        return out
    return [*out, Entry(UNREAD, text, scope=block.scope, reason=f"{_WHY_DETAIL} (กม.{', '.join(out[0].kms)})")]


def _entries_of_line(block: _Block) -> list[Entry]:
    text, ctx, scope = block.line, block.context, block.scope
    kms = _find_kms(text, block.numbered)
    if not kms:
        if _is_station_list(text, block.in_list):
            return [Entry(STATION, text, scope=scope)]
        if not _GATE_WORD_RE.search(text) and (ctx == STATION or _SIGNAL_RE.search(text)):
            return [Entry(STATION, text, scope=scope)]
        if _status(text) == NORMAL:
            return [Entry(NORMAL, text, scope=scope)]
        why = WHY_NO_KM if _status(text) == FAULT else _WHY_UNKNOWN
        return [Entry(UNREAD, text, scope=scope, reason=why)]

    lead, parts = _split_items(text, kms)
    if len(parts) == 1:
        kind, why = _resolve(_status(text), text, ctx, block.numbered)
        return [Entry(kind, text, parts[0][0], scope, why, block.numbered)]

    all_kms = [k for ks, _ in parts for k in ks]
    lead_status = _status(lead)
    statuses = [_status(t) for _, t in parts]
    if _NOT_IN_USE_RE.search(text) and not any(s == NOT_IN_USE for s in statuses[:-1]):
        return [Entry(NOT_IN_USE, text, all_kms, scope)]
    if lead_status and any(s and s != lead_status for s in statuses):
        # บอกไม่ได้ว่าคำบอกสถานะเป็นของ กม. ตัวหน้าหรือตัวหลัง
        return [Entry(UNREAD, text, all_kms, scope, "หลาย กม. ในบรรทัดเดียวแต่บอกสถานะต่างกัน")]
    out = []
    for (group, own), status in zip(parts, statuses):
        full = f"{lead} {own}".strip() if lead_status else own
        kind, why = _resolve(status or lead_status, full, ctx, False)
        out.append(Entry(kind, full, group, scope, why, block.numbered))
    return out


def _drop_repeats(entries: list[Entry]) -> list[Entry]:
    """เครื่องเดียวกันที่อยู่ทั้งในบรรทัดสรุปและรายการแจกแจง ให้เหลือรายการที่ละเอียดกว่า"""
    def rank(e: Entry) -> tuple[bool, int]:
        return e.numbered, len(e.text)

    # แก้ไขแล้วกับยังเสียที่โทรเลขแจ้งต่างกัน เป็นคนละเหตุของเครื่องเดียวกัน ไม่ใช่การเขียนซ้ำ
    faults = [e for e in entries if e.kind == FAULT]
    told = [(says_fixed(e.text), read_telegrams(e.text).report) for e in faults]
    for i, a in enumerate(faults):
        for j, b in enumerate(faults[:i]):
            if set(a.kms) & set(b.kms) and told[i][0] != told[j][0] and told[i][1] and told[j][1]:
                if not same_telegram(told[i][1], told[j][1]):
                    a.numbered = b.numbered = True

    best: dict[str, Entry] = {}
    for e in entries:
        if e.kind == FAULT:
            for km in e.kms:
                if km not in best or (not (e.numbered and best[km].numbered) and rank(e) > rank(best[km])):
                    best[km] = e
    def hand_over(e: Entry) -> None:
        for km in e.kms:
            if best[km] is not e:
                best[km].details += [d for d in e.details if d not in best[km].details]

    out = []
    for e in entries:
        if e.kind == FAULT:
            hand_over(e)
            e.kms = [km for km in e.kms if best[km] is e or (e.numbered and best[km].numbered)]
            if not e.kms:
                continue
        elif e.kind == UNREAD and e.kms and e.reason == _WHY_NO_STATUS and all(km in best for km in e.kms):
            hand_over(e)
            continue
        out.append(e)
    return out


_HEADING, _PART_OF_ITEM, _UNCLEAR = "heading", "part", "unclear"


def _item_number(line: str) -> int | None:
    m = _NUMBER_RE.match(line)
    return int(re.search(r"\d+", m.group(0)).group(0)) if m else None


def _read_fixed_line(m: re.Match[str], item: _Block, item_line: str, rest: list[str]) -> str:
    """บรรทัด "แก้ไขแล้ว" ที่ต่อจากรายการ เป็นหัวข้อของส่วนถัดไป หรือบอกว่ารายการนั้นแก้ไขแล้ว"""
    if m.group("lead"):
        return _HEADING
    after = next((ln for ln in rest if ln.strip()), "")
    if _NOTHING_RE.search(after):
        return _HEADING
    mine, following = _item_number(item_line), _item_number(after)
    if mine is not None and following is not None:
        return _PART_OF_ITEM if following > mine else _HEADING
    waiting = bool(_WAITING_RE.search(item.line))
    if _find_kms(after) or following is not None:  # ไม่มีเลขข้อให้เทียบ
        return _UNCLEAR if waiting or item.context == FAULT else _PART_OF_ITEM
    return _PART_OF_ITEM


def is_sectioned(text: str) -> bool:
    """ข้อความที่แบ่งเป็นส่วน มีหัวข้อบอกจำนวนหรือขึ้นส่วนใหม่ ต้องอ่านทีละส่วน ไม่ใช่ตัดตาม กม. อย่างเดียว"""
    lines = [_BULLET_RE.sub("", ln.strip()) for ln in text.splitlines() if ln.strip()]
    return len(lines) > 1 and any(
        (_SECTION_RE.search(ln) or _COUNT_LINE_RE.search(ln)) and not _find_kms(ln) for ln in lines
    )


def read_entries(text: str, near: str | None = None) -> list[Entry]:
    """อ่านรายงานประจำวัน (เลขอารบิกแล้ว) คืนทุกรายการตามลำดับในข้อความ (near = วันส่ง ใช้เติมปีที่ไม่ได้พิมพ์)"""
    blocks: list[_Block | Entry] = []
    current: _Block | None = None
    context: str | None = None
    scope = ""
    in_list = False
    day = ""

    def skip(body: str, why: str, kind: str = SKIPPED) -> None:
        blocks.append(Entry(kind, body, scope=scope, reason=why))

    lines = [ln.strip() for ln in text.splitlines()]
    item_line = ""  # บรรทัดแรกของรายการปัจจุบัน พร้อมเลขข้อ
    for at, line in enumerate(lines):
        if not re.search(r"[0-9A-Za-zก-๙]", line):
            continue
        m_scope = _SCOPE_RE.search(line)
        if m_scope:
            scope = "นอกทางคู่" if m_scope.group("out") else "ในทางคู่"

        m_no = _NUMBER_RE.match(line)
        old_number = bool(re.match(r"^\d+\)", line))
        bullet = _BULLET_RE.match(line)
        body = line[(m_no or bullet).end():].strip() if (m_no or bullet) else line
        if not body:
            skip(line, _SKIP_ROUTINE)
            continue
        has_km = bool(_find_kms(body, old_number))

        if not has_km:
            if _SECTION_RE.search(body) and not m_no:
                day = read_section_date(body, near) or day
                skip(body, _SKIP_HEADING)
                current, in_list, context = None, False, None
                continue
            if current is None and _WHEN_RE.search(body):
                day = read_section_date(body, near) or day
                skip(body, _SKIP_TITLE)
                continue
            fixed_line = _FIXED_LINE_RE.search(body) if current and not m_no else None
            if fixed_line:
                meaning = _read_fixed_line(fixed_line, current, item_line, lines[at + 1:])
                if meaning != _PART_OF_ITEM:
                    current.unclear = _WHY_MAYBE_HEADING if meaning == _UNCLEAR else current.unclear
                    skip(body, _SKIP_HEADING)
                    current, in_list, context = None, False, _FIXED
                    continue
            routine = _routine_kind(body, in_item=current is not None)
            if routine:
                if _TYPE_SUMMARY_RE.search(body) or _FAULT_PART_RE.search(body):
                    context = None  # เป็นยอดรวม ไม่ใช้ตัดสินสถานะของรายการข้างใต้
                skip(body, _SKIP_ROUTINE, routine)
                current, in_list = None, routine == STATION
                continue
            if _TITLE_RE.search(body) or (_CLOSING_RE.search(body) and not _FAULT_RE.search(body)):
                skip(body, _SKIP_TITLE)
                current, in_list = None, False
                continue
            if current and not m_no and _takes_detail(current, body):
                current.details.append(body)
                continue
            if _is_heading(line, body, numbered=bool(m_no), in_item=current is not None):
                found = _heading_context(body)
                # หัวข้อย่อยที่ไม่บอกสถานะ เช่น ชื่อสาย ยังอยู่ใต้หัวข้อเดิม
                if found or _GATE_WORD_RE.search(body) or _SCOPE_RE.search(body):
                    context = found
                skip(body, _SKIP_HEADING)
                current, in_list = None, False
                continue
            signal = _SIGNAL_RE.search(body) and not _GATE_WORD_RE.search(body)
            # อาการใหม่ใต้รายการที่บอกอาการหรือสถานะจบแล้ว เป็นอีกเรื่องหนึ่ง ไม่ใช่ส่วนต่อ
            another = current and (_SYMPTOM_RE.search(body) or _THEFT_RE.search(body)) and (
                _SYMPTOM_RE.search(current.line) or _status(current.line) in (INACTIVE, NOT_IN_USE, NORMAL)
            )
            # "กม." ที่ตามด้วยเลขไม่ครบรูปแบบ เป็นเครื่องอื่นที่อ่าน กม. ไม่ออก ไม่ใช่ส่วนต่อ
            other_km = _PART_KM_RE.search(body)
            next_station = current and _is_station_list(body, in_list) and _is_station_list(current.line, current.in_list)
            one_more = _ONE_MORE_GATE_RE.search(body)
            if current and not (m_no or signal or another or other_km or next_station or one_more):
                if current.details:
                    current.details[-1] += " " + body
                else:
                    current.line += " " + body
                continue
        elif current and not m_no and _MORE_KM_RE.search(current.line) and _find_kms(current.line, current.numbered):
            current.line += " " + body
            continue
        elif current and not m_no and not bullet and not _find_kms(current.line, current.numbered):
            # คำอธิบายมาก่อน กม. อยู่บรรทัดถัดไป
            of_station = current.context == STATION or _SIGNAL_RE.search(current.line)
            if not (_TYPE_RE.search(body) or of_station or _PART_KM_RE.search(current.line)):
                current.line += " " + body
                continue

        if _TYPE_RE.search(body):
            context = None
        in_list = in_list and not has_km and _is_station_list(body, True)
        current, item_line = _Block(body, old_number, context, scope, in_list, day=day), line
        blocks.append(current)

    return _drop_repeats([e for b in blocks for e in ([b] if isinstance(b, Entry) else _entries_of(b))])


def says_gate_totals_or_normal(text: str) -> bool:
    """มียอดรวมเครื่องกั้น หรือบอกว่าเครื่องกั้นปกติ คือรายงานที่อ่านได้จริงแม้ไม่มีรายการเสีย"""
    lines = [_BULLET_RE.sub("", ln.strip()) for ln in text.splitlines()]
    return any(
        _TYPE_RE.search(ln) and (_COUNT_RE.search(ln) or _status(ln)) or "เครื่องกั้น" in ln and _status(ln) == NORMAL
        for ln in lines if not _ASKING_RE.search(ln) and not _TELLS_TO_DO_RE.search(ln)
    )


def is_roster(text: str) -> bool:
    """ตารางเวรหรือประกาศอื่นที่ระบุ "ประจำวันที่" ไม่ใช่รายงานเครื่องกั้น"""
    head = next((ln for ln in text.splitlines() if ln.strip()), "")
    return bool(re.search(r"เวร|ประชุม|อบรม|ลงเวลา|ใบลา|เมนู", head))


def is_work_plan(text: str) -> bool:
    """แผนงานของวัน บอกงานที่จะทำ ไม่ใช่สถานะเครื่องกั้นของวันนั้น"""
    head = next((ln for ln in text.splitlines() if ln.strip()), "")
    return bool(re.search(r"แผน(?:งาน|การ|ปฏิบัติ)", head))


def looks_like_report(text: str) -> bool:
    """ข้อความที่มี "ประจำวันที่" เป็นรายงานเครื่องกั้นจริงหรือไม่ ดูจากเนื้อหาที่บอกสถานะเครื่องกั้น"""
    lines = [_BULLET_RE.sub("", ln.strip()) for ln in text.splitlines()]
    if any(_TYPE_RE.search(ln) and (_COUNT_RE.search(ln) or _status(ln)) for ln in lines):
        return True
    if is_roster(text) or is_work_plan(text):
        return False
    if any(re.search(r"(?:รายงาน|แจ้ง|สถานะ|สภาพ).*เครื่องกั้น", ln) or ("เครื่องกั้น" in ln and _status(ln)) for ln in lines):
        return True
    return any(e.kind != UNREAD and e.kms for e in read_entries(text))

#!/usr/bin/env python3
"""ฟอร์มบนหน้าเว็บต้องไม่บันทึกผิดเครื่องหรือผิดชื่อ: ทดสอบหน้าเว็บจริงกับเซิร์ฟเวอร์จริงบนฐานชั่วคราว (ผ่าน tools/fake_page.js)"""

from __future__ import annotations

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
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import import_khaengs as ik
import parse_line_report as plr
import server as srv
import telegram_reader as tgr

PASSWORD = "TestPass!2026"
PAGE = pathlib.Path(os.environ.get("GATE_TEST_PAGE") or ROOT / "prototype" / "index.html")

# กรอกฟอร์มให้ครบ ใช้ซ้ำในหลายข้อ
JS_HELPERS = """
const fillClose = (p, tel, fix) => { p.type('inpCloseDate', '27 ธ.ค. 69'); p.type('inpCloseTime', '10:00'); p.type('inpCloseTel', tel); p.type('inpCloseFix', fix); };
const closeForm = p => ['inpCloseDate', 'inpCloseTime', 'inpCloseTel', 'inpCloseFix', 'inpClosePart', 'inpCloseQty', 'inpCloseNote', 'inpCloseTel2'].map(p.value).join('');
const fillReport = async (p, gate, tel) => {
  p.type('selRepGate', String(gate)); p.type('inpRepDate', '27 ธ.ค. 69'); p.type('inpRepTel', tel); p.type('inpRepDetail', 'ทดสอบ');
  await p.click('.rep-sym', { val: 'คานไม่ลง' }); await p.click('.rep-use', { val: 'ใช้ไม่ได้' }); await p.click('.rep-guard', { val: 'จัดแล้ว' });
  p.type('selRepCause', 'ระบบไฟฟ้า'); p.type('selRepWork', 'รออะไหล่');
};
const faultPosts = p => p.posts.filter(x => x.url === '/api/faults');
"""


class WebFormCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.node = shutil.which("node")
        if not cls.node:
            raise AssertionError("ต้องมี Node.js")
        cls._template = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._template.name)
        cls.template_db = tmp / "t.db"
        ctx = cls._context(cls.template_db, tmp)
        ik.import_into_existing_db(cls.template_db, live_since="2026-12-03T00:00:00+07:00")
        conn = ctx.connect()
        try:
            for name in ("khonkaen", "lamchi", "hq", "superuser"):
                srv.set_account_password(conn, name, PASSWORD)
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._template.cleanup()

    @staticmethod
    def _context(db: pathlib.Path, tmp: pathlib.Path) -> srv.AppContext:
        return srv.AppContext(root=ROOT, db_path=db, images_dir=tmp / "images", sql_path=None, channel_secret="x", internal_secret="y", allow_reset=False)

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = pathlib.Path(self._tmp.name)
        shutil.copy(self.template_db, self.tmp / "w.db")
        self.ctx = self._context(self.tmp / "w.db", self.tmp)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.make_handler(self.ctx))
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.base_url = f"http://127.0.0.1:{httpd.server_address[1]}"
        self.open_ids = [r["id"] for r in self.sql("SELECT f.id FROM fault f JOIN gate g ON g.id = f.gate_id WHERE g.khaeng = 'ขอนแก่น' AND f.cancel_telegram IS NULL ORDER BY f.id")]
        self.free_gates = [r["id"] for r in self.sql(
            "SELECT id FROM gate WHERE khaeng = 'ขอนแก่น' AND is_active = 1 AND id NOT IN (SELECT gate_id FROM fault WHERE cancel_telegram IS NULL) ORDER BY id LIMIT 4")]

    def sql(self, query: str, args: tuple = ()) -> list[dict]:
        conn = self.ctx.connect()
        try:
            rows = [dict(r) for r in conn.execute(query, args).fetchall()]
            conn.commit()
            return rows
        finally:
            conn.close()

    def drive(self, body: str, user: str | None = "khonkaen", **args: object) -> dict:
        """เปิดหน้าเว็บ ล็อกอิน แล้วทำตามขั้นใน body ซึ่งคืนค่าที่จะตรวจ (user=None คือเปิดเป็นไฟล์เพื่อสาธิต)"""
        script = f"""
const {{ openPage }} = require({json.dumps(str(ROOT / "tools" / "fake_page.js"))});
const args = {json.dumps(args, ensure_ascii=False)};
{JS_HELPERS}
(async () => {{
  const p = await openPage({json.dumps(self.base_url if user else "")}, {json.dumps(str(PAGE))});
  const login = u => p.login(u, {json.dumps(PASSWORD)});
  if ({json.dumps(bool(user))}) await login({json.dumps(user)});
  if (p.has('#inpRecorderName')) p.type('inpRecorderName', 'คนแรก');
  const out = await (async () => {{ {body} }})();
  console.log(JSON.stringify(out));
}})().catch(e => {{ console.error(e); process.exit(1); }});"""
        f = self.tmp / "run.js"
        f.write_text(script, encoding="utf-8")
        proc = subprocess.run([self.node, str(f)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)


class TestCloseFormFollowsFault(WebFormCase):
    def test_every_way_of_changing_fault_starts_blank(self) -> None:
        a, b = self.open_ids[:2]
        out = self.drive(
            """
            const r = {};
            await p.go('khaeng'); await p.click('.btn-go-close', { id: args.a }); fillClose(p, 'ทด.1', 'ของเหตุแรก');
            await p.go('khaeng'); await p.click('.btn-go-close', { id: args.b }); r.khaeng = closeForm(p);
            await p.click('#btnCloseJob');
            r.posts = p.posts.filter(x => /close/.test(x.url)).length;
            fillClose(p, 'ทด.2', 'ของเหตุที่สอง'); await p.click('.cl-use', { val: 'ใช้งานได้ปกติ' });
            await p.click('.btn-pick-close', { id: args.a }); r.list = closeForm(p) + p.chips().includes('ใช้งานได้ปกติ');
            fillClose(p, 'ทด.3', 'ของเหตุแรก');
            await p.go('report'); p.type('selRepGate', String(args.gateB)); await p.click('#btnGoCloseExisting'); r.report = closeForm(p);
            return r;
            """,
            a=a, b=b, gateB=self.sql("SELECT gate_id FROM fault WHERE id = ?", (b,))[0]["gate_id"],
        )
        self.assertEqual(out, {"khaeng": "", "posts": 0, "list": "false", "report": ""})

    def test_next_fault_after_closing_keeps_its_own_values(self) -> None:
        first = self.open_ids[0]
        out = self.drive(
            """
            await p.go('close'); await p.click('.btn-pick-close', { id: args.first });
            await p.click('.cl-work', { val: 'แก้ไขแล้ว' }); await p.click('.cl-use', { val: 'ใช้งานได้ปกติ' });
            p.type('inpCloseNote', 'หมายเหตุเดิม'); fillClose(p, 'ทด.9', 'ซ่อมแล้ว');
            await p.click('#btnCloseJob');
            const r = { form: closeForm(p), flash: p.has('#closeFlash') };
            await p.click('#btnSaveProgress');
            r.next = p.posts.at(-1);
            return r;
            """,
            first=first,
        )
        self.assertEqual((out["form"], out["flash"]), ("", True))
        nxt = int(out["next"]["url"].split("/")[3])
        self.assertNotEqual(nxt, first)
        prog = self.sql("SELECT repair_status, usability, note FROM fault_progress WHERE fault_id = ? ORDER BY id DESC LIMIT 1", (nxt,))[0]
        self.assertEqual(prog, {"repair_status": "รอดำเนินการ", "usability": "ใช้ไม่ได้", "note": None})

    def test_refresh_keeps_typing_unless_the_fault_is_gone(self) -> None:
        a = self.open_ids[0]
        out = self.drive(
            """
            const r = {};
            await p.go('close'); await p.click('.btn-pick-close', { id: args.a }); fillClose(p, 'ทด.1', 'กำลังพิมพ์');
            p.type('inpCloseNote', 'ความคืบหน้า'); await p.click('#btnSaveProgress');  // บันทึกแล้วโหลดข้อมูลใหม่
            r.same = [p.value('inpCloseTel'), p.value('inpCloseFix'), p.value('inpCloseNote')];
            await p.go('khaeng'); await p.click('.btn-go-close', { id: args.a }); r.back = p.value('inpCloseFix');
            // อีกคนปิดเหตุนี้ไปแล้ว ข้อมูลที่โหลดใหม่จึงไม่มีเหตุนี้
            await fetch(args.base + '/api/faults/' + args.a + '/close', { method: 'POST', headers: { Cookie: p.cookie, 'Content-Type': 'application/json' },
              body: JSON.stringify({ cancel_telegram: 'ทด.8', cancelled_at: '27 ธ.ค. 69', repair_detail: 'อีกคนปิด', recorder_name: 'อีกคน' }) });
            await p.go('report'); await fillReport(p, args.gate, 'ทด.50'); await p.click('#btnSaveNewIncident');
            await p.go('close'); r.gone = closeForm(p);
            return r;
            """,
            a=a, gate=self.free_gates[0], base=self.base_url,
        )
        self.assertEqual(out, {"same": ["ทด.1", "กำลังพิมพ์", ""], "back": "กำลังพิมพ์", "gone": ""})


class TestReportFormStartsBlank(WebFormCase):
    def test_saving_untouched_form_opens_nothing_and_names_missing_fields(self) -> None:
        out = self.drive("await p.go('report'); await p.click('#btnSaveNewIncident'); return { posts: faultPosts(p).length, html: p.html() };")
        self.assertIn('<span id="repCount">180</span>', out["html"])  # ยังไม่ค้นหา ต้องเห็นครบทั้งแขวง
        self.assertEqual(out["posts"], 0)
        for word in ("ยังไม่ได้เลือกเครื่องกั้น", "ยังไม่ได้กรอกวันที่ชำรุด", "ยังไม่ได้กรอกเลขที่โทรเลขแจ้งขัดข้อง", "ยังไม่ได้เลือกอาการ", "ยังไม่ได้เลือกสภาพการใช้งาน",
                     "ยังไม่ได้เลือกการจัดคนเฝ้า", "ยังไม่ได้เลือกสาเหตุ", "ยังไม่ได้เลือกสถานะงานซ่อม", "ยังไม่ได้กรอกรายละเอียดสาเหตุ"):
            with self.subTest(word):
                self.assertIn(word, out["html"])

    def test_form_is_blank_after_saving(self) -> None:
        out = self.drive(
            """
            await p.go('report'); await fillReport(p, args.gate, 'ทด.51'); await p.click('#btnSaveNewIncident');
            return { posts: faultPosts(p).map(x => x.status), flash: p.has('#repFlash'), chips: p.chips(),
              form: ['inpRepSearch', 'selRepGate', 'inpRepDate', 'inpRepTime', 'inpRepTel', 'selRepCause', 'selRepWork', 'inpRepDetail'].map(p.value).join('') };
            """,
            gate=self.free_gates[0],
        )
        self.assertEqual(out, {"posts": [201], "flash": True, "chips": [], "form": ""})

    def test_draft_does_not_follow_to_another_gate_from_gate_page(self) -> None:
        out = self.drive(
            """
            await p.go('report'); await fillReport(p, args.a, 'ทด.52');
            await p.go('gate'); p.type('selGateKm', String(args.b)); await p.settle(); await p.click('#btnGateToReport');
            return { gate: p.value('selRepGate'), tel: p.value('inpRepTel'), chips: p.chips() };
            """,
            a=self.free_gates[0], b=self.free_gates[1],
        )
        self.assertEqual(out, {"gate": str(self.free_gates[1]), "tel": "", "chips": []})

    def test_same_telegram_number_warns_and_person_decides(self) -> None:
        self.sql("UPDATE fault SET report_telegram = 'ทด.07' WHERE id = ?", (self.open_ids[0],))
        out = self.drive(
            """
            await p.go('report'); await fillReport(p, args.gate, 'ทด. 7');
            const r = { shown: p.document.getElementById('repTelWarn').textContent };
            p.answer = false; await p.click('#btnSaveNewIncident'); r.refused = faultPosts(p).length; r.kept = p.value('inpRepTel');
            p.answer = true; await p.click('#btnSaveNewIncident'); r.accepted = faultPosts(p).map(x => x.status); r.asks = p.asks.length;
            await fillReport(p, args.other, 'ทด.77'); await p.click('#btnSaveNewIncident'); r.asksAfterNew = p.asks.length;
            return r;
            """,
            gate=self.free_gates[0], other=self.free_gates[1],
        )
        self.assertIn("ทด.07", out.pop("shown"))
        self.assertEqual(out, {"refused": 0, "kept": "ทด. 7", "accepted": [201], "asks": 2, "asksAfterNew": 2})

    def test_other_khaeng_telegram_does_not_warn(self) -> None:
        self.sql("UPDATE fault SET report_telegram = 'ทด.07' WHERE id = ?", (self.open_ids[0],))
        out = self.drive("await p.go('report'); p.type('inpRepTel', 'ทด.07'); return { hidden: p.document.getElementById('repTelWarn').hidden };", user="lamchi")
        self.assertTrue(out["hidden"])


    def test_demo_file_keeps_sample_then_blank(self) -> None:
        out = self.drive(
            """
            await p.go('report'); const r = { sample: p.value('inpRepTel') };
            await p.click('#btnSaveNewIncident'); r.saved = p.has('#repFlash'); r.after = p.value('inpRepTel');
            await p.go('close'); await p.click('.btn-pick-close', { id: 1 }); fillClose(p, 'ทด.1', 'x'); await p.click('#btnCloseJob');
            r.closed = p.has('#closeFlash'); r.form = closeForm(p); r.posts = p.posts.length;
            return r;
            """,
            user=None,
        )
        self.assertEqual(out, {"sample": "หพ.01", "saved": True, "after": "", "closed": True, "form": "", "posts": 0})


class TestUsabilityShownAsRecorded(WebFormCase):
    def test_suspended_counts_as_down_and_unknown_is_not_guessed(self) -> None:
        a, b, c = self.open_ids[:3]
        self.sql("UPDATE fault SET usability = 'งดใช้งาน', cause = 'ระบบไฟฟ้า' WHERE id = ?", (a,))
        self.sql("UPDATE fault SET usability = 'คำที่ไม่รู้จัก' WHERE id = ?", (b,))
        self.sql("UPDATE fault SET usability = '' WHERE id = ?", (c,))
        n = len(self.open_ids)
        out = self.drive(
            """
            const r = { main: p.html() };
            await p.go('khaeng'); r.khaeng = p.html();
            await p.go('close'); await p.click('.btn-pick-close', { id: args.a }); r.chips = p.chips();
            await p.click('#btnSaveProgress');
            return r;
            """,
            a=a,
        )
        self.assertRegex(out["main"], rf'>{n - 2} <span[^>]*>เครื่อง</span></div>\s*<div[^>]*>ใช้ได้บางส่วน 0 · ไม่รู้สภาพ 2 ·')
        self.assertRegex(out["main"], r'<strong>ระบบไฟฟ้า</strong></th><td[^>]*>1</td><td[^>]*>0</td>')
        self.assertIn(f"ใช้ไม่ได้ {n - 2} · บางส่วน 0 · ไม่รู้สภาพ 2 ·", out["khaeng"])
        self.assertIn('<span class="pill pill-gray">คำที่ไม่รู้จัก</span>', out["khaeng"])
        self.assertIn('<span class="pill pill-gray">ไม่มีข้อมูล</span>', out["khaeng"])
        self.assertNotIn("งดใช้งาน", out["khaeng"])
        self.assertNotIn('pill-amber">ใช้ได้บางส่วน', out["khaeng"])
        self.assertIn("ใช้ไม่ได้", out["chips"])
        # คนไม่ได้เลือกสภาพใหม่ ค่าเดิมในฐานต้องไม่ถูกแก้
        self.assertEqual(self.sql("SELECT usability FROM fault WHERE id = ?", (a,))[0]["usability"], "งดใช้งาน")

    def test_page_reads_words_like_line_and_telegram_readers(self) -> None:
        page = PAGE.read_text(encoding="utf-8")
        start = page.index("  function readUse(")
        source = page[start:page.index("  function normalizeThaiDate(", start)]
        words = ["งดใช้งาน", "งดใช้เครื่องกั้น", "งด ใช้งาน", "ใช้ไม่ได้", "ใช้งานไม่ได้", "ใช้การไม่ได้", "ไม่สามารถใช้งานได้", "ใช้ได้บางส่วน", "ใช้งานได้เพียงบางส่วน", "คำอื่น"]
        pairs = [["ทด.07", "ทด. 7"], ["ทด.7", "7"], ["ท.นสน.ทด. เลขที่ 07", "ทด.7"], ["ทด.๗", "ทด.7"], ["ทด.7", "ทด.17"], ["ทด.7", "ลอ.7"], ["—", "—"], ["ทด.7", ""], ["ทด.100", "ทด.1"]]
        script = f"""
const toArabic = s => String(s || '').replace(/[๐-๙]/g, d => '๐๑๒๓๔๕๖๗๘๙'.indexOf(d)).trim();
{source}
console.log(JSON.stringify([{json.dumps(words, ensure_ascii=False)}.map(readUse), {json.dumps(pairs, ensure_ascii=False)}.map(x => sameTelegram(x[0], x[1]))]));"""
        f = self.tmp / "w.js"
        f.write_text(script, encoding="utf-8")
        proc = subprocess.run([self.node, str(f)], capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        uses, same = json.loads(proc.stdout)
        self.assertEqual(uses, [plr.extract_usability(w) or w for w in words])
        self.assertEqual(same, [tgr.same_telegram(*x) for x in pairs])


class TestNothingLeftForNextAccount(WebFormCase):
    LEFT = """
      const left = async () => {
        const r = { recorder: p.value('inpRecorderName'), stored: Object.keys(p.storage) };
        await p.go('khaeng'); r.line = p.value('lineTextarea'); r.lineFlash = p.has('#lineErr') || p.has('#lineFlash');
        await p.go('report'); r.rep = p.value('inpRepTel') + p.value('inpRepDetail') + p.chips().join(''); r.repFlash = p.has('#repErr') || p.has('#repFlash');
        await p.go('close'); r.close = p.has('#inpCloseFix') ? closeForm(p) : ''; r.closeFlash = p.has('#closeErr') || p.has('#closeFlash');
        return r;
      };
      const mess = async () => {
        await p.go('khaeng'); p.type('lineTextarea', 'ข้อความของคนแรก');
        await p.go('close'); p.type('inpCloseFix', 'ของคนแรก'); await p.click('#btnCloseJob');
        await p.go('report'); await fillReport(p, args.gate, 'ทด.60'); p.type('inpRepDate', 'xx'); await p.click('#btnSaveNewIncident');
      };
    """
    CLEAN = {"recorder": "", "stored": [], "line": "", "lineFlash": False, "rep": "", "repFlash": False, "close": "", "closeFlash": False}

    def test_logout_clears_everything(self) -> None:
        for nxt in ("lamchi", "khonkaen", "superuser"):
            with self.subTest(nxt):
                out = self.drive(self.LEFT + "await mess(); await p.click('#btnLogout'); const stored = Object.keys(p.storage); await login(args.next); return { stored, left: await left() };",
                                 gate=self.free_gates[0], next=nxt)
                self.assertEqual(out, {"stored": [], "left": self.CLEAN})

    def test_expired_session_clears_everything_and_says_why(self) -> None:
        out = self.drive(
            self.LEFT + """
            await mess();
            p.cookie = 'gate_session=expired';
            p.type('inpRepDate', '27 ธ.ค. 69'); await p.click('#btnSaveNewIncident');
            const r = { login: p.has('#loginForm'), why: p.html().includes('หมดเวลาเข้าใช้แล้ว'), stored: Object.keys(p.storage) };
            await login('lamchi'); r.left = await left();
            return r;
            """,
            gate=self.free_gates[0],
        )
        self.assertEqual(out, {"login": True, "why": True, "stored": [], "left": self.CLEAN})

    def test_other_account_signed_in_from_another_tab(self) -> None:
        out = self.drive(
            self.LEFT + """
            await mess();
            const resp = await fetch(args.base + '/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: 'lamchi', password: args.pw }) });
            p.cookie = resp.headers.get('set-cookie').split(';')[0];
            await p.comeBack();
            return await left();
            """,
            gate=self.free_gates[0], base=self.base_url, pw=PASSWORD,
        )
        self.assertEqual(out, self.CLEAN)

    def test_same_account_coming_back_keeps_typing(self) -> None:
        out = self.drive("await p.go('khaeng'); p.type('lineTextarea', 'ร่าง'); await p.comeBack(); return [p.value('lineTextarea'), p.value('inpRecorderName')];")
        self.assertEqual(out, ["ร่าง", "คนแรก"])


class TestTimeIsSavedAndShown(WebFormCase):
    def fault(self, tel: str) -> dict:
        return self.sql("SELECT reported_at, reported_time, cancelled_at, cancelled_time FROM fault WHERE report_telegram = ?", (tel,))[0]

    def test_typed_times_reach_the_database_and_the_pages(self) -> None:
        gate = self.free_gates[0]
        out = self.drive(
            """
            const r = {};
            await p.go('report'); await fillReport(p, args.gate, 'ทด.61'); p.type('inpRepTime', '9.05 น.'); await p.click('#btnSaveNewIncident');
            await p.go('khaeng'); r.khaeng = p.html();
            const id = (await (await fetch(args.base + '/api/faults', { headers: { Cookie: p.cookie } })).json()).faults.find(f => f.report_telegram === 'ทด.61').id;
            await p.click('.btn-go-close', { id }); r.close = p.html();
            fillClose(p, 'ทด.62', 'ซ่อมแล้ว'); p.type('inpCloseTime', '08:00'); await p.click('#btnCloseJob');
            r.early = [p.posts.at(-1).status, p.html(), p.value('inpCloseTime')];
            p.type('inpCloseTime', '๑๖:๓๐'); await p.click('#btnCloseJob'); r.closed = p.posts.at(-1).status;
            await p.go('gate'); p.type('selGateKm', String(args.gate)); await p.settle(); r.gate = p.html();
            return r;
            """,
            gate=gate, base=self.base_url,
        )
        self.assertIn("27 ธ.ค. 69 09:05 น.", out["khaeng"])
        self.assertIn("ทด.61 27 ธ.ค. 69 09:05 น.", out["close"])
        self.assertEqual((out["early"][0], out["early"][2]), (400, "08:00"))
        self.assertIn("เวลาที่ใช้การได้ปกติต้องไม่ก่อนเวลาที่ชำรุด (09:05 น. วันเดียวกัน)", out["early"][1])
        self.assertEqual(out["closed"], 200)
        self.assertEqual(self.fault("ทด.61"), {"reported_at": "2026-12-27", "reported_time": "09:05", "cancelled_at": "2026-12-27", "cancelled_time": "16:30"})
        self.assertIn("27 ธ.ค. 2569 09:05 น.", out["gate"])
        self.assertIn("ทด.62 (27 ธ.ค. 69 16:30 น.)", out["gate"])

    def test_blank_report_time_stays_unknown(self) -> None:
        out = self.drive("await p.go('report'); await fillReport(p, args.gate, 'ทด.63'); await p.click('#btnSaveNewIncident'); await p.go('khaeng'); return p.html();", gate=self.free_gates[0])
        self.assertIsNone(self.fault("ทด.63")["reported_time"])
        self.assertIn('27 ธ.ค. 69</div>', out)

    def test_server_refuses_time_it_cannot_read(self) -> None:
        out = self.drive(
            """
            const send = (url, body) => fetch(args.base + url, { method: 'POST', headers: { Cookie: p.cookie, 'Content-Type': 'application/json' }, body: JSON.stringify({ recorder_name: 'ก', ...body }) }).then(r => r.status);
            return [await send('/api/faults', { gate_id: args.gate, report_telegram: 'ทด.64', reported_at: '27 ธ.ค. 69', reported_time: '25:00', symptom: 'คานไม่ลง', cause: 'ระบบไฟฟ้า', usability: 'ใช้ไม่ได้', watchkeeper_status: 'จัดแล้ว', repair_status: 'รออะไหล่' }),
              await send('/api/faults/' + args.open + '/close', { cancel_telegram: 'ทด.65', cancelled_at: '27 ธ.ค. 69', cancelled_time: 'เช้า', repair_detail: 'ซ่อม' })];
            """,
            gate=self.free_gates[0], open=self.open_ids[0], base=self.base_url,
        )
        self.assertEqual(out, [400, 400])
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM fault WHERE report_telegram = 'ทด.64' OR cancel_telegram = 'ทด.65'")[0]["n"], 0)

    def test_old_database_gains_time_columns_without_touching_rows(self) -> None:
        before = self.sql("SELECT id, reported_at, cancelled_at, updated_at FROM fault ORDER BY id")
        for col in ("reported_time", "cancelled_time"):
            self.sql(f"ALTER TABLE fault DROP COLUMN {col}")
        self._context(self.tmp / "w.db", self.tmp)  # เปิดเซิร์ฟเวอร์รุ่นใหม่บนฐานเดิม
        self.assertEqual(self.sql("SELECT id, reported_at, cancelled_at, updated_at FROM fault ORDER BY id"), before)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM fault WHERE reported_time IS NOT NULL OR cancelled_time IS NOT NULL")[0]["n"], 0)

    def test_fault_without_a_telegram_keeps_its_time(self) -> None:
        out = self.drive(
            """
            const r = {};
            await p.go('report'); await fillReport(p, args.gate, ''); await p.click('#chkRepNoTel');
            p.type('inpRepTime', '09:05'); await p.click('#btnSaveNewIncident'); r.opened = faultPosts(p).at(-1).status;
            await p.go('khaeng'); r.khaeng = p.html();
            await p.click('.btn-go-close', { id: String(args.next) });
            p.type('inpAddTel', 'ทด.71'); p.type('inpAddTelDate', '27 ธ.ค. 69'); await p.click('#btnAddTel'); r.close = p.html();
            p.type('inpCloseDate', '27 ธ.ค. 69'); p.type('inpCloseTime', '08:00'); await p.click('#btnCloseJob');
            r.asked = p.has('#btnCloseIncomplete');
            await p.click('#btnCloseIncomplete'); r.early = [p.posts.at(-1).status, p.html()];
            p.type('inpCloseTime', ''); await p.click('#btnCloseJob'); await p.click('#btnCloseIncomplete'); r.closed = p.posts.at(-1).status;
            await p.go('gate'); p.type('selGateKm', String(args.gate)); await p.settle(); r.gate = p.html();
            return r;
            """,
            gate=self.free_gates[0], next=self.sql("SELECT seq + 1 AS n FROM sqlite_sequence WHERE name = 'fault'")[0]["n"],
        )
        self.assertEqual((out["opened"], out["asked"], out["early"][0], out["closed"]), (201, True, 400, 200))
        self.assertRegex(out["khaeng"], r"รอโทรเลข</span><div[^>]*>27 ธ.ค. 69 09:05 น.</div>")
        self.assertIn("ทด.71 27 ธ.ค. 69 09:05 น.", out["close"])
        self.assertIn("เวลาที่ใช้การได้ปกติต้องไม่ก่อนเวลาที่ชำรุด", out["early"][1])
        self.assertEqual(self.fault("ทด.71"), {"reported_at": "2026-12-27", "reported_time": "09:05", "cancelled_at": "2026-12-27", "cancelled_time": None})
        self.assertIn("27 ธ.ค. 2569 09:05 น.", out["gate"])
        self.assertIn("ไม่มีเลขโทรเลข (27 ธ.ค. 69)", out["gate"])

    def test_telegram_of_another_day_clears_the_time(self) -> None:
        fid = self.open_ids[0]
        self.sql("UPDATE fault SET report_telegram = NULL, reported_at = '2026-12-20', reported_time = '09:05', reported_at_from = 'web' WHERE id = ?", (fid,))
        out = self.drive(
            """
            await p.go('close'); await p.click('.btn-pick-close', { id: args.fid }); const warned = p.html().includes('เวลาที่ชำรุดจะถูกล้าง');
            p.type('inpAddTel', 'ทด.72'); p.type('inpAddTelDate', '19 ธ.ค. 69'); await p.click('#btnAddTel');
            return [warned, p.html().includes('09:05')];
            """,
            fid=str(fid),
        )
        self.assertEqual(out, [True, False])
        self.assertEqual((self.fault("ทด.72")["reported_at"], self.fault("ทด.72")["reported_time"]), ("2026-12-19", None))


class TestCauseTableCountsEveryOpenFault(WebFormCase):
    def test_every_cause_and_condition_adds_up(self) -> None:
        a, b, c, d = self.open_ids[:4]
        self.sql("UPDATE fault SET cause = 'ระบบไฟฟ้า', usability = 'ใช้ไม่ได้' WHERE cancel_telegram IS NULL")
        for fid, cause, use in ((a, "ไม่ทราบสาเหตุ", "ใช้ไม่ได้"), (b, "ยังไม่ระบุ", "ใช้ได้บางส่วน"), (c, "อุบัติเหตุ", "ใช้งานได้ปกติ"), (d, "อุทกภัย", "")):
            self.sql("UPDATE fault SET cause = ?, usability = ? WHERE id = ?", (cause, use, fid))
        out = self.drive("return p.html();", user="superuser")
        table = out[out.index('aria-label="สาเหตุคู่กับสภาพการใช้งาน"'):]
        table = table[:table.index("</table>")]
        rows = {m[0]: [int(n) for n in re.findall(r'<td class="num"[^>]*>(\d+)</td>', m[1])] for m in re.findall(r'<th scope="row"><strong>(.*?)</strong></th>(.*?)</tr>', table)}
        n = self.sql("SELECT COUNT(*) n FROM fault WHERE cancel_telegram IS NULL")[0]["n"]
        self.assertEqual(rows["ไม่ทราบสาเหตุ"], [1, 0, 0, 0, 1])
        self.assertEqual(rows["ยังไม่ระบุ / นอกรายการ"], [0, 1, 0, 0, 1])
        self.assertEqual(rows["กลไกคาน / อุบัติเหตุ"], [0, 0, 1, 0, 1])
        self.assertEqual(rows["อุทกภัย"], [0, 0, 0, 1, 1])
        self.assertEqual(rows["ระบบไฟฟ้า"], [n - 4, 0, 0, 0, n - 4])
        total = rows.pop("รวมเหตุค้าง")
        self.assertEqual(total, [n - 3, 1, 1, 1, n])
        self.assertEqual(total, [sum(col) for col in zip(*rows.values())])

    def test_fault_opened_from_line_without_details_is_counted(self) -> None:
        self.sql("UPDATE fault SET cause = 'ระบบไฟฟ้า', usability = 'ใช้ไม่ได้' WHERE cancel_telegram IS NULL")
        km = self.sql("SELECT km FROM gate WHERE id = ?", (self.free_gates[0],))[0]["km"]
        n = self.sql("SELECT COUNT(*) n FROM fault WHERE cancel_telegram IS NULL")[0]["n"]
        conn = self.ctx.connect()
        try:
            text = f"แจ้งเสีย แขวงขอนแก่น กม.{km}\nอาการ คานไม่ลง"
            mid = conn.execute(
                "INSERT INTO line_message (message_kind, raw_text, received_at, khaeng_name, khaeng_status)"
                " VALUES ('incident', ?, '2026-12-27T08:00:00+07:00', 'ขอนแก่น', 'resolved')", (text,)).lastrowid
            srv.ingest_incident_text_into_db(conn, mid, text, khaeng_name="ขอนแก่น", received_at="2026-12-27T08:00:00+07:00")
            conn.commit()
        finally:
            conn.close()
        [f] = self.sql("SELECT * FROM fault WHERE gate_id = ?", (self.free_gates[0],))
        self.assertEqual((f["report_telegram"], f["source_channel"], f["reported_time"]), (None, "line", None))
        out = self.drive("return p.html();", user="superuser")
        table = out[out.index('aria-label="สาเหตุคู่กับสภาพการใช้งาน"'):]
        table = table[:table.index("</table>")]
        rows = {m[0]: [int(x) for x in re.findall(r'<td class="num"[^>]*>(\d+)</td>', m[1])] for m in re.findall(r'<th scope="row"><strong>(.*?)</strong></th>(.*?)</tr>', table)}
        self.assertEqual(rows["ไม่ทราบสาเหตุ"], [0, 0, 0, 1, 1])
        self.assertEqual(rows["รวมเหตุค้าง"], [n, 0, 0, 1, n + 1])


class TestFormsWithoutTelegram(WebFormCase):
    """issue #61: แจ้ง เติมเลขทีหลัง และปิดได้ แม้ยังไม่มีเลขโทรเลข"""

    def fault(self, fid: int) -> dict:
        return self.sql("SELECT * FROM fault WHERE id = ?", (fid,))[0]

    def newest(self) -> dict:
        return self.sql("SELECT * FROM fault ORDER BY id DESC LIMIT 1")[0]

    def test_report_without_a_number(self) -> None:
        out = self.drive(
            """
            await p.go('report');
            const r = { start: p.has('#chkRepNoTel') };
            await fillReport(p, args.gate, '');
            await p.click('#btnSaveNewIncident');
            r.refused = [faultPosts(p).length, p.html().includes('ยังไม่มีเลขโทรเลข')];
            await p.click('#chkRepNoTel');
            r.date = p.value('inpRepDate');
            await p.click('#btnSaveNewIncident');
            r.post = faultPosts(p).at(-1);
            r.ticked = /id="chkRepNoTel"[^>]*checked/.test(p.html());
            await p.go('khaeng'); r.list = p.html().includes('รอโทรเลข');
            await p.go('close'); await p.click('.btn-pick-close', { id: String(args.next) }); r.close = p.html().includes('รอโทรเลข');
            r.bad = /แจ้งขัดข้อง (null|undefined|—)|แจ้ง (null|undefined)/.test(p.html());
            return r;
            """,
            gate=self.free_gates[0], next=self.sql("SELECT seq + 1 AS n FROM sqlite_sequence WHERE name = 'fault'")[0]["n"],
        )
        self.assertEqual((out["start"], out["refused"], out["date"]), (True, [0, True], "27 ธ.ค. 69"))
        self.assertEqual((out["post"]["status"], out["post"]["body"]["telegram_pending"]), (201, True))
        self.assertEqual((out["ticked"], out["list"], out["close"], out["bad"]), (False, True, True, False))
        f = self.newest()
        self.assertEqual((f["report_telegram"], f["reported_at"], f["reported_at_from"]), (None, "2026-12-27", "web"))
        self.assertEqual(self.sql("SELECT related_telegram FROM fault_progress WHERE fault_id = ?", (f["id"],)), [{"related_telegram": None}])
        self.assertEqual(self.sql("SELECT tg1_no, tg1_date FROM app_basket ORDER BY id DESC LIMIT 1"), [{"tg1_no": None, "tg1_date": None}])

    def test_ticking_drops_a_half_typed_number(self) -> None:
        out = self.drive(
            """
            await p.go('report'); await fillReport(p, args.gate, 'ทด');
            await p.click('#chkRepNoTel'); await p.click('#btnSaveNewIncident');
            return faultPosts(p).at(-1).status;
            """, gate=self.free_gates[0])
        self.assertEqual((out, self.newest()["report_telegram"]), (201, None))

    def test_words_are_not_a_number(self) -> None:
        out = self.drive(
            """
            await p.go('report'); await fillReport(p, args.gate, 'รอเลข'); await p.click('#btnSaveNewIncident');
            return [faultPosts(p).map(x => x.status), p.has('#repErr'), p.value('inpRepDetail')];
            """, gate=self.free_gates[0])
        self.assertEqual(out, [[], True, "ทดสอบ"])

    def test_add_the_number_later(self) -> None:
        fid, other = self.open_ids[:2]
        self.sql("UPDATE fault SET report_telegram = NULL, reported_at = '2026-12-20', reported_at_from = 'report' WHERE id = ?", (fid,))
        self.sql("UPDATE fault SET report_telegram = 'ทด.55' WHERE id = ?", (other,))
        before = self.fault(fid)
        out = self.drive(
            """
            await p.go('close'); await p.click('.btn-pick-close', { id: args.fid });
            const r = { from: p.html().includes('วันจากรายงาน') };
            p.type('inpAddTel', 'รอ'); await p.click('#btnAddTel'); r.words = p.posts.filter(x => /progress/.test(x.url)).length;
            p.type('inpAddTel', 'ทด.55'); p.answer = false; await p.click('#btnAddTel'); r.asks = p.asks.length; r.kept = p.value('inpAddTel'); p.answer = true;
            p.type('inpAddTel', 'ทด.77'); p.type('inpAddTelDate', '19 ธ.ค. 69'); await p.click('#btnAddTel');
            r.status = p.posts.at(-1).status; r.gone = !p.has('#inpAddTel'); r.shown = p.html().includes('ทด.77');
            await p.click('.btn-pick-close', { id: args.other }); r.otherHas = p.has('#inpAddTel');
            return r;
            """, fid=fid, other=other)
        self.assertEqual(out, {"from": True, "words": 0, "asks": 1, "kept": "ทด.55", "status": 200, "gone": True, "shown": True, "otherHas": False})
        after = self.fault(fid)
        self.assertEqual((after["report_telegram"], after["reported_at"], after["reported_at_from"]), ("ทด.77", "2026-12-19", "telegram"))
        for col in ("repair_status", "usability", "watchkeeper_status", "symptom"):
            self.assertEqual(after[col], before[col])

    def test_close_says_what_is_missing_then_lets_go(self) -> None:
        fid = self.open_ids[0]
        out = self.drive(
            """
            await p.go('close'); await p.click('.btn-pick-close', { id: args.fid });
            const closes = () => p.posts.filter(x => /close$/.test(x.url));
            await p.click('#btnCloseJob');
            const r = { noDate: [p.has('#btnCloseIncomplete'), closes().length] };
            p.type('inpCloseDate', '27 ธ.ค. 69'); await p.click('#btnCloseJob');
            const banner = p.html().split('id="closeMissing"')[1] || '';
            r.missing = ['เลขที่โทรเลขยกเลิกขัดข้อง', 'รายละเอียดการซ่อม'].map(w => banner.includes(w)); r.held = closes().length;
            await p.click('#btnCloseIncomplete');
            r.post = closes().at(-1); r.form = closeForm(p);
            await p.go('gate');
            return r;
            """, fid=fid)
        self.assertEqual((out["noDate"], out["missing"], out["held"], out["post"]["status"], out["form"]), ([False, 0], [True, True], 0, 200, ""))
        f = self.fault(fid)
        self.assertEqual((f["cancel_telegram"], f["repair_detail"], f["cancelled_at"]), ("ไม่มีข้อมูล", "ไม่มีข้อมูล", "2026-12-27"))

    def test_history_and_missing_facts_on_gate_page(self) -> None:
        gid = self.free_gates[0]
        self.sql("INSERT INTO gate_event (gate_id, event_date, date_from, detail, recorded_by, recorded_at) VALUES (?, '2026-12-20', 'report', 'ทดสอบ <b>ใช้ได้แล้ว', 'system', '2026-12-20')", (gid,))
        self.sql("INSERT INTO fault (gate_id, report_telegram, reported_at, symptom, cause, usability, watchkeeper_status, repair_status, cancel_telegram, cancelled_at,"
                 " repair_detail, source_channel, created_by, created_at, updated_by, updated_at) VALUES (?, NULL, '2026-12-01', 'คานไม่ลง', 'ไม่ทราบสาเหตุ', 'ใช้ไม่ได้',"
                 " 'จัดแล้ว', 'แก้ไขแล้ว', 'ไม่มีข้อมูล', '2026-12-02', 'ไม่มีข้อมูล', 'web', 'x', '2026-12-01', 'x', '2026-12-02')", (gid,))
        km = self.sql("SELECT km FROM gate WHERE id = ?", (gid,))[0]["km"]
        out = self.drive(
            """
            await p.go('report'); await p.go('gate'); p.type('inpGateSearch', args.km); p.type('selGateKm', String(args.gid)); await p.settle();
            const h = p.html();
            return [h.includes('ทดสอบ &lt;b&gt;ใช้ได้แล้ว'), h.includes('ไม่มีเลขโทรเลข'), /ยังขาด[^<]*โทรเลขแจ้ง[^<]*โทรเลขยกเลิก[^<]*รายละเอียดการซ่อม/.test(h), /แจ้ง (null|undefined|—)/.test(h)];
            """, gid=gid, km=km)
        self.assertEqual(out, [True, True, True, False])


class TestApiWithoutTelegram(WebFormCase):
    def post(self, url: str, body: dict) -> dict:
        return self.drive(
            """
            const login = await fetch(args.base + args.url, { method: 'POST', headers: { 'Content-Type': 'application/json', Cookie: p.cookie }, body: JSON.stringify(args.data) });
            return { status: login.status, ...(await login.json()) };
            """, base=self.base_url, url=url, data={"recorder_name": "ทดสอบ", **body})

    def report(self, **kw: object) -> dict:
        return self.post("/api/faults", {
            "gate_id": self.free_gates[0], "reported_at": "27 ธ.ค. 69", "symptom": "คานไม่ลง", "cause": "ระบบไฟฟ้า", "usability": "ใช้ไม่ได้",
            "watchkeeper_status": "จัดแล้ว", "repair_status": "รออะไหล่", **kw})

    def test_create(self) -> None:
        self.assertEqual(self.report()["status"], 400)
        self.assertEqual(self.report(report_telegram="รอเลข")["status"], 400)
        self.assertEqual(self.report(report_telegram="—", telegram_pending=True)["status"], 201)
        again = self.report(report_telegram="ทด.8")
        self.assertEqual(again["status"], 409)
        self.assertNotIn("None", again["error"])

    def test_number_already_there_is_not_replaced(self) -> None:
        fid = self.open_ids[0]
        self.sql("UPDATE fault SET report_telegram = 'ทด.1' WHERE id = ?", (fid,))
        self.assertEqual(self.post(f"/api/faults/{fid}/progress", {"report_telegram": "ทด.2"})["status"], 409)
        self.assertEqual(self.post(f"/api/faults/{fid}/progress", {"related_telegram": "—"})["status"], 200)
        self.assertEqual(self.sql("SELECT report_telegram FROM fault WHERE id = ?", (fid,)), [{"report_telegram": "ทด.1"}])
        self.assertEqual(self.sql("SELECT related_telegram FROM fault_progress ORDER BY id DESC LIMIT 1"), [{"related_telegram": None}])

    def test_number_fills_an_old_dash(self) -> None:
        fid = self.open_ids[0]
        self.sql("UPDATE fault SET report_telegram = '—', reported_at = '2026-12-20' WHERE id = ?", (fid,))
        self.assertEqual(self.post(f"/api/faults/{fid}/progress", {"report_telegram": "รอ"})["status"], 400)
        self.assertEqual(self.post(f"/api/faults/{fid}/progress", {"report_telegram": "ทด.2", "report_telegram_date": "31 พ.ย. 69"})["status"], 400)
        r = self.post(f"/api/faults/{fid}/progress", {"report_telegram": "ทด.2"})
        self.assertEqual((r["status"], r["fault"]["report_telegram"], r["fault"]["reported_at"]), (200, "ทด.2", "2026-12-20"))

    def test_close(self) -> None:
        fid = self.open_ids[0]
        url = f"/api/faults/{fid}/close"
        self.assertEqual(self.post(url, {"cancelled_at": "28 ธ.ค. 69"})["status"], 400)
        self.assertEqual(self.post(url, {"allow_incomplete": True})["status"], 400)
        self.assertEqual(self.post(url, {"cancelled_at": "28 ธ.ค. 69", "cancel_telegram": "รอเลข", "repair_detail": "x"})["status"], 400)
        r = self.post(url, {"cancelled_at": "28 ธ.ค. 69", "cancel_telegram": "รอเลข", "repair_detail": "เปลี่ยนฟิวส์", "allow_incomplete": True})
        self.assertEqual((r["status"], r["fault"]["cancel_telegram"], r["fault"]["repair_detail"]), (200, "ไม่มีข้อมูล", "เปลี่ยนฟิวส์"))


class TestAccessibleFlow(WebFormCase):
    """กติกาใน docs/requirements.md หัวข้อการเข้าถึงและการไปมาระหว่างหน้า"""

    def test_missing_recorder_name_is_told_at_the_field(self) -> None:
        out = self.drive(
            """
            p.type('inpRecorderName', ''); await p.go('khaeng');
            const r = { required: p.attr('inpRecorderName', 'aria-required'), before: p.has('#inpRecorderNameErr') };
            await p.click('#btnAutoApply');
            r.err = p.has('#inpRecorderNameErr'); r.invalid = p.attr('inpRecorderName', 'aria-invalid'); r.tied = p.attr('inpRecorderName', 'aria-describedby');
            r.focus = p.focused(); r.farError = p.has('#lineErr'); r.posts = p.posts.filter(x => /auto-apply/.test(x.url)).length;
            return r;
            """)
        self.assertEqual(out, {"required": "true", "before": False, "err": True, "invalid": "true", "tied": "inpRecorderNameErr",
                               "focus": "inpRecorderName", "farError": False, "posts": 0})

    def test_empty_answer_and_edit_reason_are_told_at_the_field(self) -> None:
        out = self.drive(
            """
            const r = {};
            await p.go('khaeng'); await p.click('#btnImportAnswers');
            r.answer = [p.attr('txtAnswerImport', 'aria-invalid'), p.attr('txtAnswerImport', 'aria-describedby'), p.focused()];
            await p.go('gate'); await p.click('#btnToggleGateEdit'); await p.click('#btnSaveGateEdit');
            r.reason = [p.attr('inpGateEditReason', 'aria-invalid'), p.attr('inpGateEditReason', 'aria-describedby'), p.focused()];
            return r;
            """)
        self.assertEqual(out, {"answer": ["true", "txtAnswerImportErr", "txtAnswerImport"],
                               "reason": ["true", "inpGateEditReasonErr", "inpGateEditReason"]})

    def test_second_press_while_saving_is_stopped(self) -> None:
        out = self.drive(
            """
            await p.go('close'); await p.click('.btn-pick-close', { id: args.id });
            const r = { before: p.clickBlocked() };
            const saving = p.click('#btnSaveProgress'); r.during = p.clickBlocked(); await saving; r.after = p.clickBlocked();
            return r;
            """, id=self.open_ids[0])
        self.assertEqual(out, {"before": False, "during": True, "after": False})

    def test_open_fault_goes_from_gate_page_to_that_fault_and_back(self) -> None:
        fid = self.open_ids[-1]
        gate = self.sql("SELECT gate_id FROM fault WHERE id = ?", (fid,))[0]["gate_id"]
        out = self.drive(
            """
            const r = {};
            await p.go('khaeng'); await p.click('.btn-open-gate', { id: args.gate });
            r.report = p.has('#btnGateToReport');
            await p.click('#btnGateBack'); r.back = p.document.activeElement.dataset.id;
            await p.click('.btn-open-gate', { id: args.gate }); await p.click('#btnGateToClose');
            r.current = p.document.querySelectorAll('.btn-pick-close').find(e => e.attrs['aria-current']).dataset.id; r.focus = p.focused();
            return r;
            """, gate=gate)
        self.assertEqual(out, {"report": False, "back": str(gate), "current": str(fid), "focus": "closeTitle"})

    def test_new_fault_has_a_way_to_open_it(self) -> None:
        out = self.drive(
            """
            await p.go('report'); await fillReport(p, args.gate, 'ทด.91'); await p.click('#btnSaveNewIncident'); await p.click('#btnRepToClose');
            return Number(p.document.querySelectorAll('.btn-pick-close').find(e => e.attrs['aria-current']).dataset.id);
            """, gate=self.free_gates[0])
        self.assertEqual(out, self.sql("SELECT id FROM fault WHERE report_telegram = 'ทด.91'")[0]["id"])

    def test_browser_back_stays_inside_and_respects_the_account(self) -> None:
        out = self.drive(
            """
            const r = {}; const page = () => p.document.querySelectorAll('.nav-btn').find(e => e.attrs['aria-current']).dataset.page;
            await p.go('khaeng'); await p.go('close'); await p.back(); r.back = page();
            await p.go('close'); await p.click('#btnLogout'); await login('hq'); r.hq = page();
            await p.back(); r.hqBack = page(); await p.back(); r.hqBack2 = page();
            return r;
            """)
        self.assertEqual(out, {"back": "khaeng", "hq": "main", "hqBack": "khaeng", "hqBack2": "main"})

    def test_back_after_account_change_does_not_pick_others_fault(self) -> None:
        out = self.drive(
            """
            await p.go('close'); await p.click('.btn-pick-close', { id: args.id }); await p.go('khaeng');
            await p.click('#btnLogout'); await login('lamchi'); await p.back(); const empty = p.has('#closeTitle') || p.has('#btnCloseJob');
            return { page: p.document.querySelectorAll('.nav-btn').find(e => e.attrs['aria-current']).dataset.page, rows: p.document.querySelectorAll('.btn-pick-close').length, form: empty };
            """, id=self.open_ids[1])
        self.assertEqual(out, {"page": "close", "rows": 0, "form": False})

    def test_back_to_another_page_keeps_half_filled_close_form(self) -> None:
        out = self.drive(
            """
            await p.go('close'); await p.click('.btn-pick-close', { id: args.a }); await p.go('khaeng');
            await p.go('close'); await p.click('.btn-pick-close', { id: args.b }); p.type('inpCloseFix', 'เปลี่ยนฟิวส์');
            await p.back(); await p.go('close');
            return { id: p.document.querySelectorAll('.btn-pick-close').find(e => e.attrs['aria-current']).dataset.id, fix: p.value('inpCloseFix') };
            """, a=self.open_ids[0], b=self.open_ids[1])
        self.assertEqual(out, {"id": str(self.open_ids[1]), "fix": "เปลี่ยนฟิวส์"})

    def test_back_does_not_carry_registry_edit_to_another_gate(self) -> None:
        out = self.drive(
            """
            const r = {};
            await p.go('gate'); p.type('selGateKm', String(args.a)); await p.settle(); await p.go('khaeng');
            await p.go('gate'); p.type('selGateKm', String(args.b)); await p.settle();
            await p.click('#btnToggleGateEdit'); p.type('geCaretaker', 'ของเครื่องที่สอง');
            await p.back(); await p.go('gate'); r.same = [p.value('selGateKm'), p.value('geCaretaker')];
            await p.back(); await p.back(); r.other = [p.value('selGateKm'), p.has('#geCaretaker')];
            return r;
            """, a=self.free_gates[0], b=self.free_gates[1])
        self.assertEqual(out, {"same": [str(self.free_gates[1]), "ของเครื่องที่สอง"], "other": [str(self.free_gates[0]), False]})

    def test_lost_reply_says_unsure_and_keeps_the_form(self) -> None:
        out = self.drive(
            """
            const r = [];
            for (const how of ['cut', 502]) {
              await p.go('close'); p.type('inpCloseNote', 'รออะไหล่');
              p.lostReply = how; await p.click('#btnSaveProgress'); p.lostReply = null;
              r.push([p.html().includes('ยังไม่รู้ว่าบันทึกแล้วหรือไม่'), p.value('inpCloseNote')]);
            }
            return r;
            """)
        self.assertEqual(out, [[True, "รออะไหล่"]] * 2)
        self.assertEqual(self.sql("SELECT COUNT(*) AS n FROM fault_progress WHERE note = 'รออะไหล่'"), [{"n": 2}])

    def test_words_follow_context_md(self) -> None:
        out = self.drive(
            """
            const r = []; for (const g of ['main', 'khaeng', 'gate', 'close', 'report']) { await p.go(g); r.push(p.html()); }
            p.type('selRepCause', 'งานก่อสร้างภายนอก'); await p.settle(); r.push(p.html());
            return r;
            """)
        text = "".join(out)
        self.assertIn("คู่กรณี", out[-1])
        for bad in ("ผู้ก่อความเสียหาย", "นำเข้าอัตโนมัติ", "ลงฐานข้อมูลแล้ว", "Undo", "gate_status:", "กม.ชนิด"):
            self.assertNotIn(bad, text)


if __name__ == "__main__":
    unittest.main()

'use strict';
// เบราว์เซอร์จำลองขนาดเล็กสำหรับทดสอบ prototype/index.html กับเซิร์ฟเวอร์จริง โดยไม่ใช้ไลบรารีเพิ่ม
// อ่านแท็กที่หน้าเว็บวาด แล้วกดปุ่มและกรอกช่องผ่านตัวรับเหตุการณ์จริงของหน้า
const fs = require('fs');
const path = require('path');

const unescapeHtml = s => String(s).replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');

class El {
  constructor(tag, attrs, page) {
    Object.assign(this, { tag, attrs, page, dataset: {}, style: {}, children: [], _html: '', textContent: '', tabIndex: 0 });
    for (const [k, v] of Object.entries(attrs)) if (k.startsWith('data-')) this.dataset[k.slice(5)] = v;
    this.id = attrs.id || '';
    this.value = attrs.value || '';
    this.disabled = 'disabled' in attrs;
    this.hidden = 'hidden' in attrs;
    this.classes = (attrs.class || '').split(/\s+/).filter(Boolean);
    this.classList = Object.assign([...this.classes], { contains: c => this.classes.includes(c) });
  }
  get innerHTML() { return this._html; }
  set innerHTML(html) {
    this._html = String(html);
    this.children = [];
    const re = /<([a-z][a-z0-9]*)((?:\s+[a-z-]+(?:="[^"]*")?)*)\s*\/?>([^<]*)/g;
    let m, select = null;
    while ((m = re.exec(this._html)) !== null) {
      const attrs = {};
      for (const a of m[2].matchAll(/([a-z-]+)(?:="([^"]*)")?/g)) attrs[a[1]] = unescapeHtml(a[2] || '');
      const text = unescapeHtml(m[3]);
      const el = new El(m[1], attrs, this.page);
      el.textContent = text;
      if (m[1] === 'textarea') el.value = text;
      if (m[1] === 'select') select = el;
      if (m[1] === 'option' && select && ('selected' in attrs || !select.seen)) { select.value = 'value' in attrs ? attrs.value : text; select.seen = true; }
      this.children.push(el);
    }
  }
  matches() { return true; }
  closest() { return null; }
  focus() { this.page.document.activeElement = this; }
  setAttribute() {} removeAttribute() {} scrollIntoView() {} addEventListener() {} close() {} showModal() {}
  querySelector(sel) { return this.children.find(e => matches(e, sel)) || null; }
  querySelectorAll(sel) { return this.children.filter(e => matches(e, sel)); }
}

function matches(el, selector) {
  return selector.split(',').some(one => {
    const last = one.trim().split(/\s+/).pop();
    const parts = last.match(/^([a-z0-9]+)?((?:[#.][\w-]+)*)((?:\[[\w-]+="[^"]*"\])*)$/i);
    if (!parts) return false;
    if (parts[1] && el.tag !== parts[1]) return false;
    if ([...parts[3].matchAll(/\[([\w-]+)="([^"]*)"\]/g)].some(a => el.attrs[a[1]] !== a[2])) return false;
    return (parts[2].match(/[#.][\w-]+/g) || []).every(p => (p[0] === '#' ? el.id === p.slice(1) : el.classes.includes(p.slice(1))));
  });
}

// baseUrl ว่าง = เปิดหน้าเป็นไฟล์ (โหมดสาธิต) · page.asks = คำถามยืนยันที่หน้าเว็บถาม · page.answer = คำตอบ
async function openPage(baseUrl, file) {
  const page = { asks: [], answer: true, posts: [], cookie: '', storage: {} };
  const roots = ['app', 'mainNav', 'headerControls', 'brandSub', 'demoNotice', 'srStatus', 'srAlert', 'zoomDialog', 'btnCloseZoomModal', 'zoomTitle', 'zoomImg']
    .map(id => new El('div', { id }, page)).concat(new El('a', { class: 'skip' }, page));
  const all = () => roots.concat(...roots.map(r => r.children));
  page.document = {
    title: '', hidden: false, body: new El('body', {}, page), activeElement: null,
    getElementById: id => all().find(e => e.id === id) || null,
    querySelector: sel => all().find(e => matches(e, sel)) || null,
    querySelectorAll: sel => all().filter(e => matches(e, sel))
  };
  page.document.activeElement = page.document.body;
  const listeners = {};
  // ประวัติของเบราว์เซอร์: แต่ละช่องคือค่าที่หน้าเว็บฝากไว้
  const past = { at: 0, list: [null] };
  const history = {
    get state() { return past.list[past.at]; },
    pushState(v) { past.list = past.list.slice(0, ++past.at).concat([v]); },
    replaceState(v) { past.list[past.at] = v; }
  };
  const win = { history, location: { protocol: baseUrl ? 'http:' : 'file:' }, APP_DATA: undefined, scrollTo() {}, addEventListener: (n, f) => { listeners[n] = f; } };
  // ที่เก็บในเบราว์เซอร์: เมธอดต้องไม่ติดไปกับรายชื่อคีย์
  const local = Object.create({
    getItem: k => (k in page.storage ? page.storage[k] : null),
    setItem: (k, v) => { page.storage[k] = String(v); },
    removeItem: k => { delete page.storage[k]; }
  });
  const localStorage = new Proxy(local, { ownKeys: () => Object.keys(page.storage), getOwnPropertyDescriptor: (_, k) => (k in page.storage ? { enumerable: true, configurable: true, value: page.storage[k] } : undefined) });
  let pending = 0;
  const pageFetch = async (url, opts) => {
    pending++;
    try {
      const resp = await fetch(baseUrl + url, { ...opts, headers: { ...opts.headers, Cookie: page.cookie } });
      const set = resp.headers.get('set-cookie');
      if (set) page.cookie = set.split(';')[0];
      const body = await resp.text();
      // เซิร์ฟเวอร์ทำงานเสร็จแล้ว แต่คำตอบมาไม่ถึง: 'cut' คือสายหลุด ตัวเลขคือรหัสที่ตัวกลางตอบแทน
      if (opts.method === 'POST' && page.lostReply) {
        if (page.lostReply === 'cut') throw new TypeError('Failed to fetch');
        return { ok: false, status: page.lostReply, json: async () => { throw new SyntaxError('ไม่ใช่ JSON'); } };
      }
      if (opts.method === 'POST') page.posts.push({ url, status: resp.status, body: JSON.parse(opts.body) });
      return { ok: resp.ok, status: resp.status, json: async () => JSON.parse(body) };
    } finally { pending--; }
  };
  page.settle = async () => {
    for (let quiet = 0; quiet < 3;) { await new Promise(r => setTimeout(r, 5)); quiet = pending ? 0 : quiet + 1; }
  };
  const html = fs.readFileSync(file, 'utf8');
  if (!baseUrl) new Function('window', fs.readFileSync(path.join(path.dirname(file), 'data.js'), 'utf8'))(win);
  const js = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].pop()[1];
  new Function('window', 'document', 'localStorage', 'fetch', 'confirm', js)(
    win, page.document, localStorage, pageFetch, q => { page.asks.push(q); return page.answer; });
  await page.settle();

  const need = (sel, data) => {
    const el = page.document.querySelectorAll(sel).find(e => Object.entries(data || {}).every(([k, v]) => e.dataset[k] === String(v)));
    if (!el) throw new Error(`ไม่พบ ${sel} ${JSON.stringify(data || {})}`);
    return el;
  };
  page.has = sel => Boolean(page.document.querySelector(sel));
  page.value = id => need('#' + id).value;
  page.html = () => page.document.getElementById('app').innerHTML;
  page.click = async (sel, data) => {
    const el = need(sel, data);
    if (el.disabled) throw new Error('ปุ่มกดไม่ได้ ' + sel);
    if (el.onclick) await el.onclick({ preventDefault() {}, target: el });
    await page.settle();
  };
  page.type = (id, value) => {
    const el = need('#' + id);
    el.value = value;
    const h = el.oninput || el.onchange;
    if (!h) throw new Error('ช่องไม่รับค่า ' + id);
    h({ target: el });
  };
  page.go = name => page.click('.nav-btn', { page: name });
  page.chips = () => page.document.querySelectorAll('.chip').filter(e => e.classes.includes('on')).map(e => e.dataset.val);
  page.login = async (username, password) => {
    page.type('inpLoginUser', username);
    page.type('inpLoginPass', password);
    await need('#loginForm').onsubmit({ preventDefault() {} });
    await page.settle();
  };
  page.back = async () => { past.at--; listeners.popstate({ state: history.state }); await page.settle(); };
  // กดปุ่มอื่นซ้อนระหว่างที่หน้าเว็บยังทำงานค้าง คืนว่าถูกกันไว้หรือไม่
  page.clickBlocked = () => {
    let blocked = false;
    listeners.click({ target: { closest: () => true }, preventDefault() { blocked = true; }, stopPropagation() {} });
    return blocked;
  };
  page.attr = (id, name) => need('#' + id).attrs[name];
  page.focused = () => page.document.activeElement.id;
  page.comeBack = async () => { await listeners.visibilitychange(); await page.settle(); };
  return page;
}

module.exports = { openPage };

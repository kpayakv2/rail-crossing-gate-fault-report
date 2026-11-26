'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const assert = require('assert');

class DCLogic {
  constructor(props) {
    this.props = props || {};
    this.state = {};
  }
  setState(s) {
    const patch = typeof s === 'function' ? s(this.state) : s;
    this.state = Object.assign({}, this.state, patch);
  }
}

function loadComponent(filePath) {
  const html = fs.readFileSync(filePath, 'utf8');
  const sha256 = crypto.createHash('sha256').update(html, 'utf8').digest('hex');
  const marker = '<script type="text/x-dc"';
  const startTagIdx = html.indexOf(marker);
  if (startTagIdx === -1) throw new Error('ไม่พบ <script type="text/x-dc"> ใน ' + filePath);
  const bodyStart = html.indexOf('>', startTagIdx) + 1;
  const endTagIdx = html.lastIndexOf('</script>');
  if (endTagIdx === -1 || endTagIdx <= bodyStart) throw new Error('ไม่พบ </script> ปิดท้ายใน ' + filePath);
  const code = html.slice(bodyStart, endTagIdx);
  const Component = new Function('DCLogic', code + '\nreturn Component;')(DCLogic);
  return { Component, sha256 };
}

function runTests() {
  const dir = path.resolve(__dirname, '..', 'design', 'claude-design');
  const files = ['Main.dc.html', 'Khaeng.dc.html', 'Gate.dc.html', 'Report.dc.html', 'Close.dc.html'];
  const hashes = {};

  // 1. Main.dc.html
  {
    const { Component, sha256 } = loadComponent(path.join(dir, 'Main.dc.html'));
    hashes['Main.dc.html'] = sha256;
    const comp = new Component();
    let v = comp.renderVals();
    assert.strictEqual(v.c1.x, 24);
    assert.strictEqual(v.urgent.n, 1);

    v.on.c('กลาง');
    v = comp.renderVals();
    assert.strictEqual(v.c1.x, '—');

    v.on.c('ภูมิภาค');
    v = comp.renderVals();
    assert.strictEqual(v.c1.x, 24);

    v.on.k('ขอนแก่น');
    v = comp.renderVals();
    assert.strictEqual(v.c1.x, 7);
    assert.strictEqual(v.map.isKk, true);

    v.on.t('หนองคาย');
    v = comp.renderVals();
    assert.strictEqual(v.c1.x, 2);

    v.on.reset();
    v = comp.renderVals();
    assert.strictEqual(v.c1.x, 24);

    v.on.ty('ก.1');
    v = comp.renderVals();
    assert.strictEqual(v.c1.x, 2);

    v.on.ty('all');
    v.on.k('ขอนแก่น');
    v.on.tr('out');
    v = comp.renderVals();
    assert.strictEqual(v.c1.x, 0);
    assert.strictEqual(v.c2.x, 0);

    v.on.reset();
    v.on.o('srt');
    v = comp.renderVals();
    assert.strictEqual(v.c1.x, '—');

    v.on.reset();
    v = comp.renderVals();
    v.zoomIn();
    v = comp.renderVals();
    assert.strictEqual(v.map.isKk, true);
    v.zoomIn();
    v = comp.renderVals();
    assert.strictEqual(v.map.g0, true);
  }

  // 2. Khaeng.dc.html
  {
    const { Component, sha256 } = loadComponent(path.join(dir, 'Khaeng.dc.html'));
    hashes['Khaeng.dc.html'] = sha256;
    const comp = new Component();
    let v = comp.renderVals();
    assert.strictEqual(v.openCount, 6);
    assert.strictEqual(v.parsed, false);

    v.confirmNoNew();
    v = comp.renderVals();
    assert.ok(v.confirm.text.includes('ไม่มีเหตุใหม่'));

    v.parse();
    v = comp.renderVals();
    assert.strictEqual(v.parsed, true);
    assert.strictEqual(v.changeCount, 4);

    v.doImport();
    v = comp.renderVals();
    assert.strictEqual(v.imported, true);
    assert.strictEqual(v.openCount, 7);
  }

  // 3. Gate.dc.html
  {
    const { Component, sha256 } = loadComponent(path.join(dir, 'Gate.dc.html'));
    hashes['Gate.dc.html'] = sha256;
    const comp = new Component();
    const v = comp.renderVals();
    assert.strictEqual(v.history.length, 3);
  }

  // 4. Report.dc.html
  {
    const { Component, sha256 } = loadComponent(path.join(dir, 'Report.dc.html'));
    hashes['Report.dc.html'] = sha256;
    const comp = new Component();
    let v = comp.renderVals();
    assert.strictEqual(v.gate.hasOpen, false);
    assert.strictEqual(v.isOther, false);

    v.togglePick();
    v = comp.renderVals();
    assert.strictEqual(v.gate.hasOpen, true);

    const otherBtn = v.groups[0].opts.find((o) => o.label === 'อื่นๆ');
    otherBtn.pick();
    v = comp.renderVals();
    assert.strictEqual(v.isOther, true);
  }

  // 5. Close.dc.html
  {
    const { Component, sha256 } = loadComponent(path.join(dir, 'Close.dc.html'));
    hashes['Close.dc.html'] = sha256;
    const comp = new Component();
    let v = comp.renderVals();
    assert.strictEqual(v.openCount, 7);

    v.setNote({ target: { value: 'ส่งหนังสือขออะไหล่แล้ว' } });
    v = comp.renderVals();
    v.saveProgress();
    v = comp.renderVals();
    assert.ok(v.flash.show);

    v.closeJob();
    v = comp.renderVals();
    assert.strictEqual(v.err.show, true);
    assert.strictEqual(v.openCount, 7);

    v.setCf.date('10 พ.ย. 69');
    v = comp.renderVals();
    v.setCf.time('15:00');
    v = comp.renderVals();
    v.setCf.tel('สง.99');
    v = comp.renderVals();
    v.setCf.fix('เปลี่ยนหม้อแปลง 30 kVA');
    v = comp.renderVals();
    v.closeJob();
    v = comp.renderVals();
    assert.strictEqual(v.err.show, false);
    assert.strictEqual(v.openCount, 6);
  }

  console.log('ALL 5 .dc.html PAGES PASSED!');
  for (const fn of files) {
    console.log(`  ${fn}: sha256=${hashes[fn]}`);
  }
}

runTests();

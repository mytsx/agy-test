const { test } = require('node:test');
const assert = require('node:assert/strict');
const { mkdtempSync, readFileSync, rmSync, existsSync } = require('node:fs');
const { join } = require('node:path');
const { withBrowser, buttonState, capturePng } = require('./agy-browser.cjs');

delete process.env.AGY_TEST_JOB_ID;

test('button visibility and enabled state are independent', async () => {
  const button = { waitFor: async () => { throw new DOMException('absent', 'TimeoutError'); } };
  assert.deepEqual(await buttonState(button), { visible: false, enabled: false });
  button.waitFor = async opts => assert.equal(opts.state, 'visible');
  button.isEnabled = async () => false;
  assert.deepEqual(await buttonState(button), { visible: true, enabled: false });
  button.waitFor = async () => { throw new Error('page closed'); };
  await assert.rejects(buttonState(button), /page closed/);
});

test('PNG dimensions must match the viewport before writing', async t => {
  const dir = mkdtempSync(join(__dirname, '../tmp-agy-png-'));
  t.after(() => rmSync(dir, { recursive: true }));
  const file = join(dir, 'invalid.png');
  const page = {
    viewportSize: () => ({ width: 100, height: 100 }),
    screenshot: async () => Buffer.from('89504e470d0a1a0a0000000d494844520000000100000001', 'hex'),
  };
  await assert.rejects(capturePng(page, file), /png_size/);
  assert.equal(existsSync(file), false);
});

test('Chromium waits for delayed controls and writes masked PNGs without overwriting', async t => {
  const dir = mkdtempSync(join(__dirname, '../tmp-agy-png-'));
  t.after(() => rmSync(dir, { recursive: true }));
  for (const viewport of [undefined, { width: 1440, height: 900 }]) {
    let opened;
    const result = await withBrowser(async page => {
      opened = page;
      await page.setContent('<span>Mask me</span><button hidden id="ok:1">Test</button>');
      const pending = buttonState(page.getByRole('button', { name: 'Test' }));
      await page.evaluate(() => setTimeout(() => {
        document.querySelector('#' + CSS.escape('ok:1')).hidden = false;
      }, 100));
      assert.deepEqual(await pending, { visible: true, enabled: true });
      const file = join(dir, page.viewportSize().width + '.png');
      const size = await capturePng(page, file, [page.locator('span')]);
      const buffer = readFileSync(file);
      assert.deepEqual([buffer.readUInt32BE(16), buffer.readUInt32BE(20)], [size.width, size.height]);
      assert.notDeepEqual(buffer, await page.screenshot());
      await assert.rejects(capturePng(page, file), { code: 'EEXIST' });
      return size;
    }, { viewport });
    assert.deepEqual(result, viewport ?? { width: 2880, height: 1800 });
    assert.ok(opened.isClosed());
  }
});

test('a caught browser failure is recorded only on its own job', async t => {
  const { DatabaseSync } = require('node:sqlite');
  const { copyFileSync, mkdirSync } = require('node:fs');
  const dir = mkdtempSync(join(__dirname, '../tmp-agy-step-'));
  t.after(() => {
    delete process.env.AGY_TEST_JOB_ID;
    rmSync(dir, { recursive: true });
  });
  mkdirSync(join(dir, '.agy-test'));
  mkdirSync(join(dir, 'tools'));
  const helper = join(dir, 'tools/agy-browser.cjs');
  copyFileSync(join(__dirname, 'agy-browser.cjs'), helper);
  const db = new DatabaseSync(join(dir, '.agy-test/jobs.sqlite3'));
  try {
    db.exec(`CREATE TABLE jobs(job_id, status);
      INSERT INTO jobs VALUES ('a','running'), ('b','running');
      CREATE TABLE steps(job_id, seq, detail, issue);`);
    process.env.AGY_TEST_JOB_ID = 'b';
    await assert.rejects(require(helper).withBrowser(async () => {
      throw new Error('private value');
    }), /private value/);
    t.mock.method(require('playwright').chromium, 'launch', async () => {
      throw new Error('launch failed');
    });
    await assert.rejects(require(helper).withBrowser(async () => {}), /launch failed/);
    const rows = db.prepare('SELECT * FROM steps ORDER BY seq').all();
    const failed = [['b', null], ['b', 'browser_error']];
    assert.deepEqual(rows.map(r => [r.job_id, r.issue]), [...failed, ...failed]);
    assert.ok(!JSON.stringify(rows).includes('private value'));
  } finally {
    db.close();
  }
});

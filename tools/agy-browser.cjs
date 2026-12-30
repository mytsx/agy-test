const { writeFileSync } = require('node:fs');
const { join } = require('node:path');

function reportStep(action, state) {
  const job = process.env.AGY_TEST_JOB_ID;
  if (!job) return;
  const { DatabaseSync } = require('node:sqlite');
  const db = new DatabaseSync(join(__dirname, '../.agy-test/jobs.sqlite3'), { timeout: 5000 });
  try {
    db.prepare(`INSERT INTO steps(job_id, seq, detail, issue)
      SELECT job_id, (SELECT coalesce(max(seq),0)+1 FROM steps WHERE job_id=?), ?, ?
      FROM jobs WHERE job_id=? AND status='running'`).run(
      job, JSON.stringify({ type: 'browser', action, state }), state === 'ERROR' ? 'browser_error' : null, job);
  } finally {
    db.close();
  }
}

async function withBrowser(scenario, { viewport = { width: 2880, height: 1800 } } = {}) {
  let browser;
  try {
    reportStep('scenario', 'ACTIVE');
    browser = await require('playwright').chromium.launch();
    const page = await browser.newPage({ viewport });
    const result = await scenario(page);
    reportStep('scenario', 'DONE');
    return result;
  } catch (error) {
    reportStep('scenario', 'ERROR');
    throw error;
  } finally {
    await browser?.close();
  }
}

async function buttonState(locator, timeoutMs = 5000) {
  try {
    await locator.waitFor({ state: 'visible', timeout: timeoutMs });
  } catch (error) {
    if (error.name === 'TimeoutError') return { visible: false, enabled: false };
    throw error;
  }
  return { visible: true, enabled: await locator.isEnabled() };
}

async function capturePng(page, file, mask = []) {
  const size = page.viewportSize();
  const png = await page.screenshot({ type: 'png', fullPage: false, scale: 'css', mask });
  if (png.toString('hex', 0, 8) !== '89504e470d0a1a0a' ||
      png.readUInt32BE(16) !== size.width || png.readUInt32BE(20) !== size.height) {
    throw new Error('png_size');
  }
  writeFileSync(file, png, { mode: 0o600, flag: 'wx' });
  reportStep('screenshot', 'DONE');
  return size;
}

module.exports = { withBrowser, buttonState, capturePng };

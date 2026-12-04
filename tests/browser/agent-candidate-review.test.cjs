const assert = require('node:assert/strict');
const { readFileSync, writeFileSync } = require('node:fs');
const { createHash } = require('node:crypto');
const path = require('node:path');
const { test } = require('node:test');
const { chromium } = require('playwright');

// Explicit opt-in: this test writes only to the isolated review fixture server.
// Start .private/reviews/20261203_recognition_repair/browser/serve.py first.
const base = process.env.SLOPEKG_REVIEW_TEST_URL;
const fixtureFile = process.env.SLOPEKG_REVIEW_FIXTURE;
const blocked = 'agent-20261110-122449-e31a2e85';
const success = 'agent-synthetic-review-success';
const sha = file => createHash('sha256').update(readFileSync(file)).digest('hex');

test('normal recognition UI reviews ownership, retains versions, and hands off without a model',
  { skip: !base || !fixtureFile, timeout: 180000 }, async t => {
    assert.equal(new URL(base).hostname, '127.0.0.1');
    const fixture = JSON.parse(readFileSync(fixtureFile, 'utf8'));
    assert.equal(fixture.test_only, true);
    const report = { test_only: true, original_run_rewritten: false, new_model_requests: 0, checks: [] };
    const check = (name, details = {}) => report.checks.push({ name, passed: true, ...details });
    const browser = await chromium.launch({ headless: true,
      channel: process.env.SLOPEKG_BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined) });
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const scriptErrors = [], posts = [];
    page.on('pageerror', error => scriptErrors.push(error.message));
    page.on('request', request => {
      if (request.method() === 'POST') posts.push(new URL(request.url()).pathname);
    });
    t.after(async () => {
      await browser.close();
      report.script_errors = scriptErrors;
      report.post_endpoints = posts;
      writeFileSync(path.join(path.dirname(fixtureFile), 'browser-review.json'), JSON.stringify(report, null, 2));
    });
    const state = async run => {
      const response = await page.request.get(`${base}/api/agent-recognition/corrections?run=${run}`);
      assert.equal(response.status(), 200);
      return response.json();
    };
    const probe = await page.request.get(`${base}/__review_fixture__`);
    assert.equal(probe.status(), 200, 'refuse writes to a server without the isolated-fixture identity');
    assert.deepEqual(await probe.json(), { test_only: true,
      sandbox: path.join(path.dirname(fixtureFile), 'sandbox'), model_launch_enabled: false });
    assert.equal((await state(blocked)).revision, 0, 'use a fresh isolated review fixture');
    await page.goto(`${base}/web/pdf-ingestion.html?run=${blocked}&tab=assessment`);
    await page.getByRole('heading', { name: '未评估：3 条候选的资料归属有冲突' }).waitFor();
    assert.match(await page.locator('#feed').innerText(), /已保存 51 条候选/);
    for (const id of ['F-A25', 'F-A26', 'F-A29'])
      assert.equal(await page.locator(`.assessment-handoff [data-review-fact="${id}"]`).count(), 1);
    check('原任务通过正常入口显示51条候选和3条历史归属冲突');

    const sourceButtons = page.locator('.assessment-handoff button[data-source]');
    const sources = [];
    for (let i = 0; i < await sourceButtons.count(); i++) {
      const button = sourceButtons.nth(i);
      const source = await button.getAttribute('data-source'), quote = await button.getAttribute('data-quote');
      await button.click();
      assert.equal(await page.locator('#pageSelect').inputValue(), source);
      assert.equal(await page.locator('#sourceQuote').innerText(), quote);
      await page.waitForFunction(() => {
        const image = document.querySelector('#imageBox img');
        return image && image.complete && image.naturalWidth > 0;
      });
      sources.push(source);
    }
    assert.equal(sources.length, 4);
    assert.equal(new Set(sources).size, 2);
    check('四处原文引句分别定位两份原件，包括双源候选');

    let revision = 0;
    for (const [id, action] of [['F-A25', 'assign'], ['F-A26', 'assign'],
      ['F-A29', 'defer'], ['F-A27', 'defer'], ['F-A28', 'defer']]) {
      await page.locator(`[data-review-fact="${id}"]`).first().click();
      const form = page.locator('#candidateReviewForm');
      await form.waitFor();
      await form.locator('[name=action]').selectOption(action);
      if (action === 'assign') await form.locator('[name="object-0"]').selectOption('obj-ql17');
      await form.locator('[name=reviewer]').fill('隔离浏览器验收');
      await form.locator('[name=reason]').fill(action === 'assign'
        ? '核对原页文字属于本份QL-17资料，保持原文并更正对象。'
        : '该条跨两份资料，本轮仅核对流程，暂不采用；原文引句完整保留。');
      await form.getByRole('button', { name: '保存更正并校验' }).click();
      revision++;
      await page.getByText(`已保存核对版本 ${revision}。`, { exact: false }).waitFor();
      await page.getByRole('button', { name: '返回候选列表' }).click();
      await page.reload();
      await page.getByRole('heading', { name: `候选归属核对 · 版本 ${revision}` }).waitFor();
      const saved = await state(blocked);
      assert.equal(saved.revision, revision);
      assert.equal(saved.history.at(-1).changes[0].fact_id, id);
      check(`${id}通过表单保存、核验及刷新回读`, { action, revision });
    }
    const reviewed = await state(blocked);
    assert.equal(reviewed.validation.valid, true, reviewed.validation.errors.join('\n'));
    assert.equal(reviewed.validation.deferred, 3);
    assert.equal(reviewed.handoff_ready, true);
    const handoff = page.waitForResponse(response => response.request().method() === 'POST'
      && new URL(response.url()).pathname === '/api/agent-recognition/assessment');
    await page.locator('[data-intake]').first().click();
    const response = await handoff;
    assert.equal(response.status(), 200, await response.text());
    const receipt = await response.json();
    assert.equal(receipt.candidate_revision, 5);
    assert.equal(receipt.new_model_requests, 0);
    const stored = await (await page.request.get(`${base}/api/agent-recognition?run=${blocked}`)).json();
    assert.equal(stored.slope_library.status, 'stored');
    assert.equal(stored.slope_library.snapshots.length, 2);
    if (receipt.status === 'failed') {
      assert.match(receipt.error, /更正|评估输入/);
      assert.doesNotMatch(receipt.error, /尚未提交assessment\.json/);
    }
    check('更正版本5保存两份资料快照；评估不能沿用旧引用时明确提示', { receipt });
    await page.reload();
    await page.getByRole('heading', { name: '候选归属核对 · 版本 5' }).waitFor();
    assert.equal((await state(blocked)).original_status, 'partial');
    check('交接后旧识别仍为partial，核对历史可刷新回读');

    await page.goto(`${base}/web/pdf-ingestion.html?run=${success}&tab=library`);
    const successPayload = await (await page.request.get(`${base}/api/agent-recognition?run=${success}`)).json();
    assert.equal(successPayload.slope_library.status, 'stored');
    const libraryLink = page.getByRole('link', { name: '查看已入库资料 / 核对归属' }).first();
    await libraryLink.waitFor();
    await libraryLink.click();
    await page.waitForURL(url => url.pathname.endsWith('/slope-library.html'));
    assert.equal(new URL(page.url()).searchParams.get('run'), success);
    check('独立合成成功用例由正常入口打开已入库资料，不冒充真实识别');

    assert.deepEqual(scriptErrors, []);
    assert.ok(posts.every(url => ['/api/agent-recognition/corrections', '/api/agent-recognition/assessment'].includes(url)));
    for (const original of fixture.originals) assert.equal(sha(original.path), original.sha256, original.path);
    const localRun = path.join(path.dirname(fixtureFile), 'sandbox/output/demo/agent-recognition/runs', blocked, 'run.json');
    assert.equal(sha(localRun), fixture.replay_run_sha256);
    check('原件、原任务、生产数据库及隔离原run指纹不变；无模型启动请求');
    report.passed = true;
  });

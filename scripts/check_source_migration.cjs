// Read-only acceptance on the ordinary local application, with no mocked APIs.
const {chromium} = require('playwright');
const fs = require('node:fs/promises');
const path = require('node:path');
const assert = require('node:assert/strict');

(async () => {
  const root = path.resolve(__dirname, '..');
  const out = path.join(root, '.private/migrations/20261124_sources');
  const browser = await chromium.launch({headless:true, channel:'msedge'});
  const page = await browser.newPage({viewport:{width:1440,height:1000}});
  const errors = [], writes = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/api/**', async route => {
    if (!['GET','HEAD'].includes(route.request().method())) {
      writes.push(route.request().url());
      return route.abort();
    }
    return route.continue();
  });
  const base = 'http://127.0.0.1:8766';
  const result = {};
  try {
    await page.goto(base + '/web/pdf-ingestion.html');
    const catalog = await (await page.request.get(base+'/api/recognition/documents')).json();
    assert.equal(catalog.documents.length, 42);
    assert.ok(catalog.documents.every(d => d.source_ref.startsWith('src_') && d.path.startsWith('data/rawPDF/')));
    result.pdf_catalog = catalog.documents.length;
    const old = 'data/rawPDF/01_青岚QL-17_变形巡查与发育判定.pdf';
    const pdf = await page.request.get(base + '/' + old.split('/').map(encodeURIComponent).join('/'));
    assert.equal(pdf.status(), 200);
    assert.equal((await pdf.body()).subarray(0,4).toString(), '%PDF');
    result.old_pdf_url = 200;
    await page.goto(base+'/web/pdf-ingestion.html?run=agent-20261110-122449-e31a2e85&tab=results&stage=errors');
    await page.locator('#taskTitle').filter({hasText:'青岚'}).waitFor();
    await page.waitForFunction(() => document.body.innerText.includes('Fact/object document mismatch: F-A25'));
    result.ql17_errors_preserved = true;
    await page.screenshot({path:path.join(out,'ql17-errors-after.png'),fullPage:true});
    await page.locator('#resultStage').selectOption('facts');
    await page.waitForFunction(() => document.querySelectorAll('[data-source]').length > 0);
    await page.locator('[data-source]').first().click();
    await page.waitForFunction(() => {
      const image = document.querySelector('#imageBox img');
      return image && image.complete && image.naturalWidth > 0;
    });
    result.ql17_original_page = true;
    result.ql17_text = (await page.locator('body').innerText()).slice(0,4500);
    await page.screenshot({path:path.join(out,'ql17-after.png'),fullPage:true});
    await page.goto(base+'/web/slope-assessment.html');
    await page.locator('body').waitFor();
    await page.screenshot({path:path.join(out,'assessment-after.png'),fullPage:true});
    result.assessment_page_status = 200;
    await page.goto(base+'/web/pdf-ingestion.html');
    await page.locator('#newTask').click();
    await page.locator('#files input').first().waitFor();
    const choices = await page.locator('#files input').evaluateAll(items => items.map(x=>x.value));
    assert.equal(choices.length, 42);
    assert.ok(choices.every(x=>/^src_[a-f0-9]+@[a-f0-9]{64}$/.test(x)));
    await page.locator('#files input').first().check();
    await page.locator('#confirmFiles').click();
    result.source_selection_uses_id_and_version = true;
    result.errors = errors; result.write_requests = writes;
    assert.deepEqual(errors, []); assert.deepEqual(writes, []);
    await fs.writeFile(path.join(out,'browser.json'), JSON.stringify(result,null,2));
    console.log(JSON.stringify({...result,ql17_text:undefined}));
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});

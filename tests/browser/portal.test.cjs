const assert = require('node:assert/strict');
const { readFile } = require('node:fs/promises');
const path = require('node:path');
const { before, after, test } = require('node:test');
const { chromium } = require('playwright');
let browser;
before(async () => { browser = await chromium.launch({ headless: true, channel: process.platform === 'win32' ? 'msedge' : undefined }); });
after(async () => { await browser?.close(); });

async function portalPage(t, payloads) {
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors, []); });
  await page.context().route('**/*', async route => {
    const pathname = new URL(route.request().url()).pathname;
    const payload = payloads[pathname];
    if (payload) return route.fulfill({ json: typeof payload === 'function' ? payload(route.request()) : payload });
    if (pathname.startsWith('/web/')) {
      const file = path.basename(pathname);
      return route.fulfill({ contentType: file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html',
        body: await readFile(path.join(__dirname, '../../web', file)) });
    }
    return route.fulfill({ status: 404, body: 'Not found' });
  });
  return page;
}

test('旧报告的两种网址都定位同一份报告，查规则再选用不会启动新任务',async t=>{
  const stored={slope_id:'s2',slope_name:'二号坡',id:'saved',status:'complete',summary:'保留的报告',
    findings:[{method:'movement',title:'坡体变形',body:'已有变形。'}]};
  const page=await portalPage(t,{
    '/api/professional/rules':{rules:[{method:'movement',title:'坡体变形',route:'变形',source:'条文',tools:[],related:[],criteria:[]}]},
    '/api/attribute-dictionary':{compiled_contract:{fields:[]}},
    '/api/professional/slopes':{slopes:[{id:'s1',name:'一号坡'},{id:'s2',name:'二号坡'}]},
    '/api/professional/analyses':{items:[{...stored,id:'latest'},stored]},
    '/api/professional/analysis':request=>({...stored,id:new URL(request.url()).searchParams.get('id')})
  });
  page.setDefaultTimeout(5000);
  const writes=[];
  page.on('request',req=>{if(req.method()==='POST')writes.push(req.url());});
  for(const link of ['?slope_id=s2&id=saved#analysis','#analysis?slope_id=s2&id=saved']){
    if(link.startsWith('#')){
      await page.goto('http://slopekg.test/web/rules.html#movement');
      await page.locator('[data-choose-method=movement]').waitFor();
    }
    await page.goto('http://slopekg.test/web/rules.html'+link);
    await page.locator('.ra-summary').waitFor();
    assert.equal(page.url(),'http://slopekg.test/web/analysis.html?slope_id=s2&id=saved');
    assert.equal(await page.locator('#ra-history').inputValue(),'saved');
  }
  for(const width of [921,761,390]){
    await page.setViewportSize({width,height:840});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'width '+width);
  }
  await page.getByRole('link',{name:'查看规则'}).click();
  await page.locator('[data-choose-method=movement]').click();
  await page.locator('#ra-setup:not([hidden])').waitFor();
  await page.locator('.ra-summary').waitFor();
  assert.equal(await page.locator('#ra-method').inputValue(),'movement');
  assert.equal(await page.locator('#ra-history').inputValue(),'saved');
  assert.deepEqual(writes,[]);
});

test('an old archive bookmark opens the current dossier directly without a second editor',async t=>{
  const identity={slope_id:'s1',name:'G344 梅子沟',revision:1,attributes:{route_code:'G344'},history:[]};
  const slope={id:'s1',name:identity.name,identity};
  const page=await portalPage(t,{
    '/api/slope-library':request=>new URL(request.url()).searchParams.has('slope_id')?
      {slope,identity,sources:[]}:{slopes:[slope],snapshots:[]},
    '/api/attribute-dictionary':{compiled_contract:{fields:[{code:'slope_height_m',label:'坡高',unit:'m',data_type:'number'}]}},
    '/api/slope-library/attributes':{slope_id:'s1',version:'one',records:[],adopted_records:[],sources:[]}
  });
  await page.goto('http://slopekg.test/web/slopes.html?slope_id=s1#attributes');
  await page.locator('#attributes [data-fill-field="slope_height_m"]').waitFor();
  const target=new URL(page.url());
  assert.equal(target.pathname,'/web/slope-library.html');
  assert.equal(target.searchParams.get('slope_id'),'s1');
  assert.equal(target.hash,'#attributes');
  assert.equal(await page.getByRole('heading',{name:'G344 梅子沟'}).count(),1);
  assert.equal(await page.locator('#attributes').count(),1);
});

test('overview and data page show Basic parsing metrics', async t => {
  const page = await portalPage(t, {
    '/api/slope-library': { slopes: [] },
    '/api/status': { parsed: { documents: 63, pages: 1451 } },
    '/api/monitoring/catalog': { series: [] },
    '/api/interfaces': { interfaces: Array.from({ length: 4 }, (_, i) => ({ path: '/api/pending-' + i, status: 'reserved_not_connected' })) },
    '/api/evaluation': {},
  });
  await page.goto('http://slopekg.test/web/index.html');
  await page.waitForURL('**/field.html');
  await page.getByRole('heading', {name:'查边坡'}).waitFor();
  await page.getByText('专业工作台', {exact:true}).click();
  await page.getByRole('link', {name:'项目总览'}).click();
  const overview = page.locator('#dashboardMetrics');
  await overview.getByText('基读文档').waitFor();
  assert.deepEqual(await overview.locator('.metric-card span').allTextContents(), ['基读文档', '解析页数']);
  assert.deepEqual(await overview.locator('.metric-card strong').allTextContents(), ['63', '1451']);

  await page.locator('.app-more summary').click();
  assert.equal(await page.locator('.app-more a[href*="pdf-ingestion"]').count(), 0);
  await page.locator('.app-more').getByRole('link', { name: '数据与接口' }).click();
  const detail = page.locator('#statusMetrics');
  await detail.getByText('解析页数').waitFor();
  assert.match(await detail.textContent(), /1451解析页数/);
  assert.match(await detail.textContent(), /4待接入\/待确认接口/);
});

test('Feishu links and old bookmarks send no referrer, task data or fragment', async t => {
  const page = await portalPage(t, {'/api/slope-library': {slopes:[]}});
  const context = page.context();
  context.setDefaultTimeout(5000);
  const form = 'https://u1qsgit8o46.feishu.cn/share/base/form/shrcnCyL1jmcMrj8AF1hn1Q6OBg';
  const requests = [];
  // Intercept the new tab's very first request as well as legacy in-tab redirects.
  await context.route('**/*', async route => {
    const request = route.request();
    if (new URL(request.url()).hostname === 'slopekg.test') return route.fallback();
    if (!request.isNavigationRequest()) return route.abort();
    requests.push([request.url(), await request.headerValue('referer')]);
    return route.fulfill({contentType:'text/html', body:'<title>Mock form</title>'});
  });
  const query = '?from=field&slope_id=private&return_to=https://other.test/#secret';
  for (const origin of ['http://slopekg.test', 'https://slopekg.test']) {
    const source = origin + '/web/field.html' + query;
    await page.goto(source);
    const [popup] = await Promise.all([
      context.waitForEvent('page'), page.getByRole('link', {name:'提反馈'}).click(),
    ]);
    await popup.waitForLoadState();
    assert.equal(page.url(), source);
    assert.equal(popup.url(), form);
    assert.equal(await popup.evaluate(() => window.opener === null && !document.referrer), true);
    await popup.close();

    await page.goto(origin + '/web/feedback.html' + query, {waitUntil:'commit'});
    await page.waitForURL(form);
    assert.equal(await page.evaluate(() => document.referrer), '');
    assert.deepEqual(requests.splice(0), [[form, null], [form, null]]);
  }
});

test('field and workbench navigation keep feedback, settings and recognition reachable at all widths', async t => {
  const page = await portalPage(t, {
    '/api/slope-library': {slopes:[]},
    '/api/pipeline/jobs/latest': {status:'none'},
    '/api/agent-recognition/runs': {runs:[]}
  });
  page.setDefaultTimeout(4500);
  await page.setViewportSize({width:390,height:800});
  await page.goto('http://slopekg.test/web/field.html');
  const checkHeader = async selector => {
    const header = page.locator(selector);
    const tools = header.locator('.app-tools');
    const feedback = tools.getByRole('link', {name:'提反馈'});
    assert.equal(await feedback.isVisible(), true);
    assert.equal(await feedback.getAttribute('target'), '_blank');
    assert.equal(await feedback.getAttribute('rel'), 'noopener noreferrer');
    assert.match(await feedback.getAttribute('title'), /飞书/);
    assert.equal(await tools.getByRole('link', {name:'设置'}).isVisible(), true);
    for (const width of [320, 390, 650, 760, 761, 800, 920, 921, 1280]) {
      await page.setViewportSize({width,height:800});
      const layout = await header.evaluate(el => {
        const items = [...el.querySelectorAll('a,button,summary')].filter(a=>a.checkVisibility());
        return items.filter(item=>{
          const rect = item.getBoundingClientRect();
          return rect.x < 0 || rect.right > innerWidth + .5 || rect.bottom > el.getBoundingClientRect().bottom + .5;
        }).map(item=>[item.className,item.innerText,item.getBoundingClientRect().toJSON()]);
      });
      assert.deepEqual(layout,[],'header fits at '+width+' '+selector);
    }
  };
  await checkHeader('.mast');
  await page.locator('#tools summary').click();
  await page.getByRole('link',{name:'识别任务',exact:true}).click();
  await page.waitForURL('**/pdf-ingestion.html');
  await checkHeader('.app-header');
  await page.setViewportSize({width:390,height:844});
  await page.goto('http://slopekg.test/web/pdf-ingestion.html?return_to=%2Fweb%2Fslope-library.html&evidence=1');
  const aligned = async selector => {
    const workspace = await page.locator('.workspace').boundingBox();
    const box = await page.locator(selector).boundingBox();
    assert.ok(box && Math.abs(box.y-workspace.y)<1 && Math.abs(box.y+box.height-844)<1, JSON.stringify({selector,box,workspace}));
  };
  await aligned('.evidence');
  await page.locator('#closeEvidence').click();
  await page.locator('#toggleTasks').click();
  await aligned('.sidebar');
  const toggle = page.locator('.app-menu-toggle');
  await toggle.click();
  const tasks = page.locator('.app-nav').getByRole('link',{name:'识别任务',exact:true});
  assert.equal(await tasks.isVisible(),true);
  assert.equal(await tasks.getAttribute('aria-current'),'page');
  await page.keyboard.press('Escape');
  assert.equal(await toggle.getAttribute('aria-expanded'),'false');
  assert.equal(await tasks.isVisible(),false);
});

test('the three active recognition methods share names, selection and the agent task return', async t => {
  const page = await portalPage(t, {
    '/api/status': {},
    '/api/documents': { rows: [] },
    '/api/pipeline/jobs/latest': { status: 'none' },
    '/api/recognition/documents': { documents: [] },
    '/api/recognition/profiles': { profiles: [] },
    '/api/document-recognition': { rows: [] },
    '/api/agent-recognition/runs': { latest_id: 'other-task', runs: [
      {run_id:'other-task',title:'最新任务',processing_status:'completed'},
      {run_id:'saved-task',title:'指定任务',processing_status:'completed'}
    ] },
    '/api/agent-recognition': request => {
      const run_id = new URL(request.url()).searchParams.get('run');
      return {run_id, processing_status:'completed', documents:[{name:run_id==='saved-task'?'已保存资料.pdf':'最新资料.pdf'}], rows:[]};
    },
    '/api/agent-recognition/workspace': {},
  });
  page.setDefaultTimeout(5500);
  await page.goto('http://slopekg.test/web/overview.html');
  assert.deepEqual(await page.locator('.app-nav > a').allTextContents(),
    ['查边坡', '识别任务', '边坡资料库', '规则库', '专业分析']);
  await page.locator('.app-nav').getByRole('link', { name: '识别任务', exact: true }).click();
  await page.getByRole('heading',{name:'最新资料'}).waitFor();
  await page.locator('#history [data-run="saved-task"]').click();
  await page.getByRole('heading',{name:'已保存资料'}).waitFor();
  const names = ['基读 Basic', '整读 Document', '智能识别'];
  const methods = page.locator('.method-nav');
  const method = name => methods.getByRole('link', { name: names.find(label => label.startsWith(name)), exact: true });
  await method('基读 Basic').click();
  assert.equal(await method('基读 Basic').getAttribute('aria-current'), 'page');
  for (const name of ['整读 Document', '智能识别']) {
    await method(name).click();
    await method(name).waitFor();
    assert.deepEqual(await methods.locator('a').allTextContents(), names);
    assert.equal(await method(name).getAttribute('aria-current'), 'page');
  }
  await page.getByRole('heading', { name: '已保存资料' }).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('run'), 'saved-task');
  assert.equal(await page.locator('.app-nav a[href="./pdf-ingestion.html"]').getAttribute('aria-current'), 'page');
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);

  await method('整读 Document').click();
  assert.equal(await method('整读 Document').getAttribute('aria-current'), 'page');
  assert.equal(new URL(page.url()).pathname, '/web/document-recognition.html');
  const returnTo = new URL(new URL(page.url()).searchParams.get('return_to'), page.url());
  assert.equal(returnTo.searchParams.get('run'), 'saved-task');
  await method('智能识别').click();
  await page.getByRole('heading', { name: '已保存资料' }).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('run'), 'saved-task');
});

for (const [name, counts, label, unfinished] of [
  ['completed queue', { done: 410, failed: 0, pending: 0 }, '已完成', 0],
  ['pending queue', { done: 2, failed: 0, pending: 3 }, '待处理', 3],
  ['failed queue', { done: 2, failed: 1, pending: 0 }, '有失败任务', 0],
  ['missing engine', { done: 0, engine_missing: 2 }, '待处理', 2],
  ['no OCR tasks', {}, '无OCR任务', 0],
]) {
  test('OCR execution status accurately describes ' + name, async t => {
    const page = await portalPage(t, {
      '/api/status': { parsed: { ocr_status_counts: counts } },
      '/api/interfaces': { interfaces: [] },
      '/api/evaluation': {},
    });
    await page.goto('http://slopekg.test/web/data-status.html');
    const row = page.locator('#parserStrategyRows .detail-row').last();
    await row.waitFor();
    assert.equal(await row.locator('.badge').textContent(), label);
    assert.match(await row.textContent(), new RegExp('待执行 ' + unfinished));
    assert.doesNotMatch(await row.textContent(), /待审核/);
  });
}

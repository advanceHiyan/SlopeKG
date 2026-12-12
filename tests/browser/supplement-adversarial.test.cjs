const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { setTimeout: sleep } = require('node:timers/promises');
const { test } = require('node:test');
const { JSDOM, VirtualConsole } = require('jsdom');

const web = join(__dirname, '../../web');
const read = file => readFileSync(join(web, file), 'utf8');
const source = { path: 'data/rawPDF/source.pdf', resolved_path: 'data/rawPDF/source.pdf', pages: [2], quote: '原文不得覆盖', standard: '模拟规范', sha256: 'sourcehash', status: 'current' };
const rule = { id: 'r1', revision: 1, latest_revision: 1, title: '裂缝迹象', kind: 'qualitative', mode: 'context', branch: 'macro', condition_text: '有裂缝记录', output_text: '研判发展迹象', output_kind: 'observation', sources: [source], source_status: 'current', limitations: [], history: [{ revision: 1, mode: 'context', actor: '初始维护', reason: '整理' }] };
const method = { id: 'stability_gb', title: '稳定系数列', source: '模拟规范', input_schema: { type: 'object', required: ['fs'], properties: { fs: { type: 'number', title: '稳定系数', unit: '1' }, fst: { type: 'number', title: '稳定安全系数', unit: '1' } } }, example: { fs: 1, fst: 1.2 } };
const calcRule = { ...rule, id: 'r2', title: '稳定系数判据', kind: 'deterministic', mode: 'trial', method_id: method.id, method_parameters: { fst: 1.2 }, executable: true, branch: 'calculation' };
const blockedRule = { ...rule, id: 'r3', title: '来源缺失规则', source_status: 'unavailable' };
const evidence = { evidence_id: 'e1', source_hash: 'hash1', binding_id: 'b1', identity_ready: true, admissible: true, label: '调查表 A', document: 'A.pdf', field: '裂缝', value: '后缘有裂缝', quote: '后缘可见裂缝 <img src=x onerror=evil()>', page: 2, unit: '', pdf_url: '/api/slope-library/source/hash1', image_url: '/api/slope-library/page/hash1/2', issues: [] };
const blockedEvidence = { ...evidence, evidence_id: 'e2', admissible: false, identity_ready: false, label: '归属未确认', issues: ['对象归属待核对'] };
const slope = { id: 's1', name: '模拟边坡' };
const sources = { slope, sources: [evidence], evidence: [evidence, blockedEvidence], selection_version: 'v1' };
const otherSlope = { id: 's2', name: '另一边坡' };
const otherEvidence = { ...evidence, evidence_id: 'ev-B', label: 'B 独立调查', document: 'B.pdf' };
const otherSources = { slope: otherSlope, sources: [otherEvidence], evidence: [otherEvidence], selection_version: 'v-B' };
function caseData(overrides = {}) {
  return { case: { case_id: 'c1', slope_id: 's1', slope_name: slope.name, created_at: '2026-11-25', actor: '核对员', reason: '原页已核', packet: { scope: { time: { start: '2026-11-01', end: '2026-11-02' }, scenario: { code: 'natural' } }, evidence: [evidence], rules: [rule], calculation_requests: [] } }, results: [], reviews: [], stale_reasons: [], ...overrides };
}
function completed() {
  return { result_id: 'result1', status: 'completed', created_at: '2026-11-25', assessment: { summary: '存在发展迹象 <script>evil()</script>', judgments: [{ rule_id: 'r1', revision: 1, label: '待核查迹象', reason: '有后缘裂缝记录' }], support: [{ evidence_id: 'e1', quote: evidence.quote, reason: '直接记录' }], counterevidence: [], missing: ['缺少前后对照'] }, calculations: [] };
}
async function waitFor(fn) { for (let i = 0; i < 200; i++) { if (fn()) return; await sleep(8); } throw new Error('未观察到预期页面状态'); }

function setup(t, page, suffix = '', custom = () => undefined, storage = {}) {
  const faults = [], requests = [], console = new VirtualConsole();
  console.on('jsdomError', error => faults.push(error.message));
  const dom = new JSDOM(read(page), { runScripts: 'outside-only', url: `http://slopekg.test/web/${page}${suffix}`, virtualConsole: console });
  const { window } = dom, { document } = window;
  for (const [key, value] of Object.entries(storage)) window.sessionStorage.setItem(key, value);
  window.HTMLElement.prototype.scrollIntoView = () => {};
  window.fetch = async (url, options = {}) => {
    const target = new URL(url, window.location.href);
    const req = { method: options.method || 'GET', path: target.pathname, operation: target.pathname.split('/').at(-1), query: Object.fromEntries(target.searchParams), body: options.body && JSON.parse(options.body) };
    requests.push(req);
    let response = await custom(req);
    if (response === undefined) {
      if (req.path === '/api/slope-library') response = { slopes: [slope] };
      else if (req.operation === 'entries') response = { entries: [rule, calcRule, blockedRule], stats: {} };
      else if (req.operation === 'entry') response = { ...rule };
      else if (req.operation === 'methods') response = { methods: [method] };
      else if (req.operation === 'library-sources') response = sources;
      else if (req.operation === 'hybrid-history') response = { cases: [] };
      else if (req.operation === 'hybrid-case') response = caseData();
      else throw new Error(`未预期的请求 ${req.method} ${req.path}`);
    }
    return { ok: (response.statusCode || 200) < 400, status: response.statusCode || 200, json: async () => structuredClone(response.payload ?? response) };
  };
  window.eval(read('api.js'));
  window.SlopeKGNav={methodLabels:{},withReturn:x=>x};
  window.eval(read('slope-assessment.js'));
  window.eval(read('rule-reading.js'));
  window.eval(read('evidence-scope.js'));
  window.eval(read(page === 'rules.html' ? 'assessment-rules.js' : 'assessment-hybrid.js'));
  const find = selector => document.querySelector(selector);
  const set = (selector, value) => { const el = find(selector); assert.ok(el, selector); if (el.type === 'checkbox') el.checked = value; else el.value = value; el.dispatchEvent(new window.Event('change', { bubbles: true })); };
  const click = selector => { assert.ok(find(selector), selector); find(selector).click(); };
  const submit = selector => { assert.ok(find(selector), selector); find(selector).dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true })); };
  t.after(() => { window.close(); assert.deepEqual(faults, []); });
  return { find, set, click, submit, requests, window, document };
}
function fillScope(ui) {
  ui.set('#haCreateForm [name=start]', '2026-11-01'); ui.set('#haCreateForm [name=end]', '2026-11-02'); ui.set('#haCreateForm [name=scenario]', 'natural');
  ui.set('#haCreateForm [name=actor]', '模拟核对员'); ui.set('#haCreateForm [name=reason]', '核对边坡对象与原页时段'); ui.set('#haCreateForm [name=reviewed]', true);
}


for (const entry of ['case-only', 'switch-during-legacy-load', 'switch-from-explicit-legacy']) test(`legacy completion preserves hybrid selection: ${entry}`, async t => {
  let release;
  const ui=setup(t,'slope-assessment.html',entry==='case-only'?'?hybrid_case=c1&editing=1':'?slope_id=s1'+(entry==='switch-from-explicit-legacy'?'&legacy=1':''),req=>{
    if(req.operation==='catalog')return new Promise(resolve=>{release=()=>resolve({slopes:[],source_cases:[]});});
    if(req.operation==='slope')return {slope:{id:req.query.slope_id,label:'旧工作台边坡'},sources:[],cases:[]};
    if(req.path==='/api/slope-library')return {slopes:[slope,otherSlope]};
    if(req.operation==='library-sources'&&req.query.slope_id==='s2')return otherSources;
  });
  await waitFor(()=>ui.find('#haCreateForm')&&!ui.find('#haSlope').disabled);
  if(entry==='switch-during-legacy-load'||entry==='switch-from-explicit-legacy'){
    ui.set('#haSlope','s2');
    await waitFor(()=>ui.find('#haCreateForm')?.dataset.slopeId==='s2'&&!ui.find('#haSlope').disabled);
  }
  const expected=ui.find('#haSlope').value;
  assert.equal(new URL(ui.window.location.href).searchParams.get('slope_id'),expected);
  release();await sleep(25);
  t.diagnostic(JSON.stringify({selected:ui.find('#haSlope').value,urlSlope:new URL(ui.window.location.href).searchParams.get('slope_id'),formSlope:ui.find('#haCreateForm').dataset.slopeId}));
  assert.equal(new URL(ui.window.location.href).searchParams.get('slope_id'),expected,'旧工作台迟到响应不能覆盖当前智能评价的边坡地址');
});



for(const entry of ['legacy=1','legacy=true','source_case=src1','history_case=old1','case_id=old1']) test(`explicit legacy entry preserves its address: ${entry}`,async t=>{
 const ui=setup(t,'slope-assessment.html','?slope_id=s1&'+entry,req=>{
  if(req.operation==='catalog')return {slopes:[{id:'s1',label:'旧边坡'}],source_cases:[]};
  if(req.operation==='slope')return {slope:{id:'s1',label:'旧边坡'},sources:[],cases:entry==='history_case=old1'?[{case_id:'old1',workspace:'main'}]:[]};
  if(req.operation==='case')return {case:{case_id:'old1',workspace_slope_id:'s1',scope:{},resolution_version:1},results:[],facts:[],reviews:[]};
 });
 await waitFor(()=>ui.find('#haCreateForm')&&!ui.find('#haSlope').disabled);
 await sleep(20);
 assert.equal(ui.find('#wsNotice').textContent,'');
 assert.equal(new URL(ui.window.location.href).searchParams.get('slope_id'),'s1');
 assert.equal(new URL(ui.window.location.href).searchParams.get(entry.split('=')[0]),entry.split('=')[1]);
});

test('legacy slope selection updates address after an initially hybrid entry',async t=>{
 const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>{
  if(req.operation==='catalog')return {slopes:[{id:'s1',label:'旧边坡1'},{id:'s2',label:'旧边坡2'}],source_cases:[]};
  if(req.operation==='slope')return {slope:{id:req.query.slope_id,label:'旧边坡'},sources:[],cases:[]};
 });
 await waitFor(()=>ui.find('#haCreateForm')&&!ui.find('#haSlope').disabled);
 ui.set('#wsSlopeSelect','s2');
 await waitFor(()=>new URL(ui.window.location.href).searchParams.get('slope_id')==='s2');
 assert.equal(ui.find('#wsSlopeSelect').value,'s2');
});

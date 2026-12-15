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
const calcRule = { ...rule, id: 'r2', title: '稳定系数判据', kind: 'deterministic', mode: 'trial', method_id: method.id, method_parameters: { fst: 1.2 }, archive_guide:{parameters:['fs','fst']}, executable: true, branch: 'calculation' };
const blockedRule = { ...rule, id: 'r3', title: '来源缺失规则', source_status: 'unavailable' };
const evidence = { evidence_id: 'e1', source_hash: 'hash1', binding_id: 'b1', identity_ready: true, admissible: true, label: '调查表 A', document: 'A.pdf', field: '裂缝', value: '后缘有裂缝', quote: '后缘可见裂缝 <img src=x onerror=evil()>', page: 2, unit: '', pdf_url: '/api/slope-library/source/hash1', image_url: '/api/slope-library/page/hash1/2', issues: [], attribute_record_id:'attr1', source_kind:'document_excerpt', review_status:'archive_adopted', fact_scope:{scenario:{code:'natural'},subject:{part_raw:'坡顶'}}, scope_hint:'坡顶 · 现状 · 天然' };
const fsEvidence = {...evidence,field:'计算系数',field_code:'stability.factor',value:1.15,quote:'Fs=1.15',parameter:{name:'fs',value:1.15,unit:'1'}};
const blockedEvidence = { ...evidence, evidence_id: 'e2', admissible: false, identity_ready: false, label: '归属未确认', issues: ['对象归属待核对'] };
const slope = { id: 's1', name: '模拟边坡' };
const sources = { slope, sources: [evidence], evidence: [evidence, blockedEvidence], selection_version: 'v1' };
const fsSources = {...sources,evidence:[fsEvidence,blockedEvidence]};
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

test('deleted assessment link recovers without showing internal IDs or restoring a job', async t => {
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1&hybrid_job=job1&editing=1&slope_id=s1', req =>
    req.operation === 'hybrid-case' ? {statusCode:404,payload:{error:"'c1'"}} : undefined);
  await waitFor(() => ui.find('#haNotice')?.textContent.includes('已删除或不存在'));
  const params = new URL(ui.window.location.href).searchParams;
  for (const key of ['hybrid_case','hybrid_job','editing']) assert.equal(params.has(key), false);
  assert.equal(params.get('slope_id'), 's1');
  assert.equal(ui.find('#haSlope').disabled, false);
  assert.equal(ui.requests.some(req => req.operation === 'hybrid-job'), false);
});

test('deleting the current assessment resets in place and permits a new selection', async t => {
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1');
  await waitFor(() => ui.find('#haCase')?.textContent.includes('原页已核') && !ui.find('#haSlope').disabled);
  const event = new ui.window.CustomEvent('record-deleted', {detail:{kind:'assessment',id:'c1'},cancelable:true});
  ui.document.dispatchEvent(event);
  assert.equal(event.defaultPrevented, true);
  assert.equal(ui.find('#haCase').textContent, '');
  assert.match(ui.find('#haNotice').textContent, /评估已删除/);
  assert.equal(new URL(ui.window.location.href).searchParams.has('hybrid_case'), false);
  ui.set('#haSlope', 's1');
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haSlope').disabled);
});

test('late assessment response cannot restore a deleted assessment', async t => {
  let finish;
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1', req =>
    req.operation === 'hybrid-case' ? new Promise(resolve => {finish=resolve;}) : undefined);
  await waitFor(() => !!finish);
  ui.document.dispatchEvent(new ui.window.CustomEvent('record-deleted', {detail:{kind:'assessment',id:'c1'},cancelable:true}));
  finish(caseData());
  await sleep(20);
  assert.equal(ui.find('#haCase').textContent, '');
  assert.equal(new URL(ui.window.location.href).searchParams.has('hybrid_case'), false);
  assert.equal(ui.find('#haSlope').disabled, false);
});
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

for (const precision of ['month','unknown']) test('保留评价时间精度与测试标记 '+precision, async t => {
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if(req.operation==='hybrid-create')return caseData();
  });
  await waitFor(() => ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]',true);ui.set('[name=haRule][value=r1]',true);
  fillScope(ui);ui.set('[name=periodPrecision]',precision);
  assert.equal(ui.find('[name=reviewed]').checked,false);
  if(precision==='month'){
    ui.set('[name=start]','2021-05'); ui.set('[name=end]','2021-09');
  }else assert.equal(ui.find('[name=start]').disabled,true);
  ui.set('[name=testRun]',true); ui.set('[name=reviewed]',true);ui.click('[data-action=create-only]');
  await waitFor(()=>ui.find('#haCase h2') && !ui.find('#haSlope').disabled);
  const body=ui.requests.find(r=>r.operation==='hybrid-create').body;
  assert.equal(body.test_run,true);
  assert.deepEqual(body.time,precision==='month'?{precision,start:'2021-05',end:'2021-09'}:{precision});
});

test('最近一次日常评估跳过测试记录，可主动查看测试记录',async t=>{
  const ui=setup(t,'slope-assessment.html','?slope_id=s1&history=latest',req=>{
    if(req.operation==='hybrid-history')return {cases:[{case_id:'trial',test_run:true},{case_id:'c1'}]};
  });
  await waitFor(()=>ui.find('#haHistorySelect')?.value==='c1');
  assert.equal(ui.find('#haHistorySelect option[value=trial]'),null);
  ui.set('#haTestHistory',true);
  assert.match(ui.find('#haHistorySelect option[value=trial]').textContent,/测试评估/);
  ui.document.dispatchEvent(new ui.window.CustomEvent('record-deleted', {detail:{kind:'assessment',id:'trial'},cancelable:true}));
  assert.equal(ui.find('#haHistorySelect option[value=trial]'),null);
  assert.equal(ui.find('#haTestHistory'),null);
  assert.equal(ui.find('#haHistorySelect').value,'c1');
});

for (const wrong of ['offline','wrong-id','wrong-slope']) test('切换历史失败回到原记录，选空回本坡草稿 ' + wrong, async t => {
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1&history=latest', req => {
    if (req.operation === 'hybrid-history') return {cases:[{case_id:'c1'}, {case_id:'c2'}]};
    if (req.operation === 'hybrid-case' && req.query.case_id === 'c2') {
      if (wrong === 'offline') return {statusCode:503, payload:{error:'断开连接'}};
      const data = caseData();
      if (wrong === 'wrong-slope') Object.assign(data.case, {case_id:'c2', slope_id:'s2'});
      return data;
    }
  }, {'slopekg.assessment.draft.v2:s1:new': JSON.stringify({fields:{reason:'未提交的草稿'},version:'v1'})});
  await waitFor(() => ui.find('#haHistorySelect')?.value === 'c1' && !ui.find('#haSlope').disabled);
  ui.set('#haHistorySelect','c2');
  await waitFor(() => ui.find('#haNotice').textContent.includes('仍显示原评价'));
  assert.equal(ui.find('#haHistorySelect').value, 'c1');
  assert.equal(new URL(ui.window.location.href).searchParams.get('hybrid_case'),'c1');
  ui.set('#haHistorySelect','');
  await waitFor(() => ui.find('#haCreateForm [name=reason]')?.value === '未提交的草稿');
  assert.equal(ui.find('#haCase').textContent,'');
  assert.equal(ui.requests.some(r => r.method === 'POST'),false);
});

test('建案成功、列表刷新失败，保留回执且只启动一次', async t => {
  let reads = 0;
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if (req.operation === 'hybrid-history' && ++reads > 1) return {statusCode:503,payload:{error:'列表异常'}};
    if (req.operation === 'hybrid-create') return caseData();
    if (req.operation === 'hybrid-run') return {job_id:'j1'};
    if (req.operation === 'hybrid-job') return {status:'completed',case_id:'c1'};
    if (req.operation === 'hybrid-case') return caseData({results:[completed()]});
  });
  await waitFor(() => ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]', true); ui.set('[name=haRule][value=r1]', true); fillScope(ui);
  ui.submit('#haCreateForm');
  await waitFor(() => ui.find('#haResults .ha-judgment'));
  assert.match(ui.find('#haHistory').textContent,/暂未更新/);
  assert.equal(ui.find('#haHistorySelect').value,'c1');
  assert.deepEqual(ui.requests.filter(r => r.method === 'POST').map(r=>r.operation),['hybrid-create','hybrid-run']);
});

test('采用值只列一次，多个引文可查，不允许在研判中改原值和范围', async t => {
  const entry={...evidence,references:[{quote:evidence.quote,page:2},{quote:'第二处原文',page:4,pdf_url:evidence.pdf_url}]};
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>{
    if (req.operation==='library-sources') return {...sources,evidence:[entry]};
    if (req.operation==='hybrid-create') return caseData();
  });
  await waitFor(()=>ui.find('#haCreateForm'));
  assert.equal(ui.document.querySelectorAll('[name=haEvidence]').length,1);
  assert.match(ui.find('#haEvidenceList').textContent,/第二处原文/);
  assert.equal(ui.find('[data-range-evidence]'),null);
  ui.set('[name=haEvidence]',true);ui.set('[name=haRule][value=r1]',true);
  fillScope(ui);ui.click('[data-action=create-only]');
  await waitFor(()=>ui.find('#haCase h2')&&!ui.find('#haSlope').disabled);
  const body=ui.requests.find(r=>r.operation==='hybrid-create').body;
  assert.deepEqual(body.evidence_ids,['e1']);assert.equal(body.evidence_annotations,undefined);
});

test('现场线索和研判选项都显示中文是非，原文保持不变',async t=>{
  const items=[{...evidence,field:'有无裂缝',value:false,quote:'其余路面未开裂'},
    {...evidence,evidence_id:'e2',field:'有无设施损毁',value:true,quote:'护栏已损坏'},
    {...evidence,evidence_id:'e3',field:'现有设施',value:['截水沟','护栏']}];
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>req.operation==='library-sources'?
    {...sources,evidence:items,suggestions:{evidence_ids:[],rule_ids:[],gaps:[],reasons:[],
      leads:[{evidence_id:'e1',part:'路面',references:['R12'],reason:'缺资料阶段'}]}}:undefined);
  await waitFor(()=>ui.find('.ha-suggestions'));
  assert.match(ui.find('.ha-suggestions').textContent,/路面 · 有无裂缝 · 否/);
  const list=ui.find('#haEvidenceList').textContent;
  assert.match(list,/有无裂缝：否/);
  assert.match(list,/有无设施损毁：是/);
  assert.match(list,/现有设施：截水沟、护栏/);
  assert.match(list,/其余路面未开裂/);
});
test('现场线索保留具体出处和缺阶段提示，不自动选为整坡依据',async t=>{
  const datum={...evidence,subject_id:'wall1',field:'损毁程度',value:'护栏下沉',page:23};
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>req.operation==='library-sources'?
    {...sources,evidence:[datum],suggestions:{evidence_ids:[],rule_ids:[],gaps:[],reasons:[],
      leads:[{evidence_id:'e1',part:'挡墙',references:['R09','R11'],reason:'缺资料阶段'}]}}:undefined);
  await waitFor(()=>ui.find('.ha-suggestions'));
  const text=ui.find('.ha-suggestions').textContent;
  assert.match(text,/可查原文 1 条 · 缺资料阶段/);
  assert.match(text,/挡墙 · 损毁程度 · 护栏下沉/);
  assert.match(text,/R09、R11/);
  assert.match(text,/第 23 页/);
  assert.equal(ui.find('[name=haEvidence]:checked'),null);
});
test('同名局部对象按编号选择，静态40度不补天然工况，拟建内容不勾选', async t => {
  const score = {...calcRule, method_id:'interval_score', archive_guide:{parameters:['x']}, method_parameters:{unit:'deg',bands:[]}};
  const angle = {...evidence, field_code:'slope_gradient', field:'坡度', value:40, unit:'°', part_raw:'下部', subject_id:'unit1',
    fact_scope:{scenario:{code:'',status:'not_applicable'},subject:{part_raw:'下部'}}};
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if (req.operation==='methods') return {methods:[{id:'interval_score'}]};
    if (req.operation==='entries') return {entries:[score]};
    if (req.operation==='library-sources') return {...sources,evidence:[angle,
      {...angle,evidence_id:'e2',subject_id:'unit2'},
      {...angle,evidence_id:'e3',admissible:false,excluded_reason:'拟设计内容仅供查阅'}],
      parts:['unit1','unit2'].map(subject_id=>({subject_id,part_raw:'下部',parameters:{e1:{name:'x',value:40}}}))};
    if (req.operation==='hybrid-create') return caseData();
  });
  await waitFor(()=>ui.find('#haTargetPart'));
  ui.set('#haTargetPart','unit1');
  assert.equal(ui.find('[name=haEvidence][value=e2]'),null);
  assert.equal(ui.find('[name=haEvidence][value=e3]').disabled,true);
  assert.match(ui.find('#haEvidenceList').textContent,/拟设计内容仅供查阅/);
  ui.set('[name=haEvidence][value=e1]',true);ui.set('[name=haRule]',true);ui.set('#haCalcRule','r2');
  ui.click('[data-action=add-calculation]');
  await waitFor(()=>!ui.find('#haSlope').disabled);
  assert.equal(ui.find('[name=scenario]').value,'not_applicable');
  ui.set('[name=actor]','复核员');ui.set('[name=reason]','核实坡面');
  ui.set('[name=periodPrecision]','unknown');ui.set('[name=reviewed]',true);ui.click('[data-action=create-only]');
  await waitFor(()=>ui.find('#haCase h2')&&!ui.find('#haSlope').disabled);
  const body=ui.requests.find(r=>r.operation==='hybrid-create').body;
  assert.equal(body.subject_id,'unit1');assert.equal(body.scenario,'not_applicable');
  assert.equal(body.calculation_requests[0].inputs.x,40);
});

test('Bishop专项条分采用档案黏聚力，保留剖面、滑面及本次人工依据', async t => {
  const m={id:'bishop_d30',title:'Bishop法',input_schema:{properties:{scenario:{enum:['normal','natural']},
    slices:{maxItems:100,items:{properties:{c_kpa:{title:'黏聚力',unit:'kPa'},w_kn:{title:'重力',unit:'kN'}}}}}}};
  const r={...calcRule,method_id:m.id,archive_guide:{special:true,parameters:[]},method_parameters:{}};
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>{
    if(req.operation==='methods')return {methods:[m]};
    if(req.operation==='entries')return {entries:[r]};
    if(req.operation==='library-sources')return {...sources,evidence:[{...evidence,field:'黏聚力',value:12,
      field_code:'material.cohesion',unit:'kPa',material_input:{name:'c_kpa',value:12}}]};
    if(req.operation==='hybrid-create')return caseData();
  });
  await waitFor(()=>ui.find('#haCreateForm'));
  ui.set('[name=haEvidence]',true);ui.set('[name=haRule]',true);ui.set('#haCalcRule','r2');
  ui.set('[data-section]','剖面一');ui.set('[data-surface]','滑弧A');ui.set('#haParameterBasis','原表第6页');
  ui.set('#haCalcInputs [data-input=scenario]','natural');
  ui.set('[data-material=c_kpa]','e1');
  assert.equal(ui.find('[data-slice-field=c_kpa]').value,'12');
  assert.ok(ui.find('[data-slice-field=c_kpa]').readOnly);
  ui.set('[data-slice-field=w_kn]','25');
  ui.click('[data-action=add-calculation]');
  await waitFor(()=>!ui.find('#haSlope').disabled);
  assert.match(ui.find('#haCalcQueue').textContent,/剖面一/);
  fillScope(ui);ui.click('[data-action=create-only]');
  await waitFor(()=>ui.find('#haCase h2')&&!ui.find('#haSlope').disabled);
  const request = ui.requests.find(r=>r.operation==='hybrid-create').body.calculation_requests[0];
  assert.deepEqual(request.special,{section:'剖面一',surface:'滑弧A',links:{'slices[0].c_kpa':'e1'}});
  assert.deepEqual(request.inputs.slices,[{c_kpa:12,w_kn:25}]);
  assert.equal(request.parameter_basis,'原表第6页');
});

test('专项复用只带入人工值，保留零值，缺材料、缺条重、工况不符均在入队前说明', async t => {
  const m={id:'bishop_d30',title:'Bishop法',input_schema:{properties:{scenario:{enum:['normal','natural']},
    slices:{maxItems:100,items:{required:['c_kpa','w_kn','q_kn'],properties:{
      c_kpa:{title:'黏聚力',unit:'kPa'},w_kn:{title:'条重',unit:'kN'},q_kn:{title:'附加力',unit:'kN'}}}}}}};
  const r={...calcRule,method_id:m.id,archive_guide:{special:true,parameters:[]},method_parameters:{}};
  const doc={...evidence,field:'黏聚力',field_code:'material.cohesion',value:9,unit:'kPa',material_input:{name:'c_kpa',value:9}};
  const saved=caseData();
  Object.assign(saved.case.packet,{evidence:[{...doc,value:12}],rules:[r],calculation_requests:[{
    request_id:'calc_1',method_id:m.id,rule_id:r.id,rule_revision:1,parameter_basis:'旧参数表第8页',
    special:{section:'剖面2',surface:'滑弧D',links:{'slices[0].c_kpa':'e1'}},
    inputs:{scenario:'natural',slices:[{w_kn:45,q_kn:0,c_kpa:12}]},evidence_ids:['e1'],
    input_provenance:{'scenario':{source:'case_input'},'slices[0].w_kn':{source:'case_input'},
      'slices[0].q_kn':{source:'case_input'},'slices[0].c_kpa':{source:'archive',evidence_id:'e1'}}}]});
  const ui=setup(t,'slope-assessment.html','?hybrid_case=c1',req=>{
    if(req.operation==='methods') return {methods:[m]};
    if(req.operation==='entries') return {entries:[r]};
    if(req.operation==='hybrid-case') return saved;
    if(req.operation==='library-sources') return {...sources,evidence:[doc]};
  });
  await waitFor(()=>ui.find('[data-action=new-version]')&&!ui.find('#haSlope').disabled);
  assert.match(ui.find('#haCase').textContent,/专项计算书 · 剖面2 · 滑弧D/);
  assert.match(ui.find('#haCase').textContent,/档案实值.*黏聚力 12/);
  assert.match(ui.find('#haCase').textContent,/本次给定/);
  ui.click('[data-action=new-version]');
  await waitFor(()=>ui.find('#haCreateForm')&&!ui.find('#haCreateForm').closest('section').hidden&&!ui.find('#haSlope').disabled);
  ui.set('#haCalcRule','r2');
  ui.click('[data-action=copy-sheet]');
  await waitFor(()=>!ui.find('#haSlope').disabled);
  assert.equal(ui.find('[data-slice-field=c_kpa]').value,'');
  assert.equal(ui.find('[data-slice-field=w_kn]').value,'45');
  assert.equal(ui.find('[data-slice-field=q_kn]').value,'0');
  assert.equal(ui.find('#haParameterBasis').value,'');
  ui.set('#haParameterBasis','新材料表和上次几何');
  ui.click('[data-action=add-calculation]');
  await waitFor(()=>!ui.find('#haSlope').disabled);
  assert.match(ui.find('#haNotice').textContent,/档案依据/);
  ui.set('[data-material=c_kpa]','e1');
  assert.equal(ui.find('[data-slice-field=c_kpa]').value,'9');
  ui.set('[data-slice-field=w_kn]','');
  ui.click('[data-action=add-calculation]');
  await waitFor(()=>!ui.find('#haSlope').disabled);
  assert.match(ui.find('#haNotice').textContent,/第 1 个条块专项计算缺少条重/);
  ui.set('[data-slice-field=w_kn]','45');
  ui.set('#haCalcInputs [data-input=scenario]','normal');
  ui.click('[data-action=add-calculation]');
  await waitFor(()=>!ui.find('#haSlope').disabled);
  assert.match(ui.find('#haNotice').textContent,/工况不一致/);
  ui.set('#haCalcInputs [data-input=scenario]','natural');
  ui.click('[data-action=add-calculation]');
  await waitFor(()=>!ui.find('#haSlope').disabled);
  assert.match(ui.find('#haCalcQueue').textContent,/剖面2/);
  assert.equal(ui.find('[name=reviewed]').checked,false);
  assert.equal(ui.requests.some(r=>r.method==='POST'),false);
});

test('坡度入队校验，确认页显示实参，禁止重复添加和提交未加入的修改', async t => {
  const scores = {...calcRule, title:'坡度表',method_id:'interval_score',archive_guide:{parameters:['x']},method_parameters:{unit:'deg',bands:[{lower:0,upper:90,score:15}]}};
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if (req.operation==='methods') return {methods:[{id:'interval_score'}]};
    if (req.operation==='entries') return {entries:[scores]};
    if (req.operation==='library-sources') return {...sources,suggestions:{},evidence:[{...evidence,parameter:{name:"x",value:32},value:32,unit:"°"},otherEvidence,
      {...evidence,evidence_id:'f',source_kind:'field_observation',page:null,observer:'张三',observed_at:'2026-11-01',attribute_record_id:'r'}]};
  });
  await waitFor(() => ui.find('#haCreateForm'));
  for (const id of ['e1','ev-B','f']) ui.set('[name=haEvidence][value="'+id+'"]',true);
  ui.set('[name=haRule]',true);ui.set('#haCalcRule','r2');
  assert.equal(ui.find('[data-parameter=x]').value,'e1');
  assert.doesNotMatch(ui.find('#haCalcInputs').textContent,/B.pdf|张三/);
  const setValue=()=>{ui.set('#haCalcRule','r2');ui.set('[data-parameter=x]','e1');ui.set('#haParameterBasis','原页');};
  setValue();ui.click('[data-action=add-calculation]');
  await waitFor(()=>!ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haParameterBasis').value,'');
  assert.equal(ui.find('[data-parameter=x]'),null);
  setValue();ui.click('[data-action=add-calculation]');
  await waitFor(()=>ui.find('#haNotice').textContent.includes('已经加入'));
  setValue();ui.click('[data-step="2"]');fillScope(ui);
  assert.match(ui.find('.ha-review-summary').textContent,/坡度表.*32°.*未加入/s);
  ui.click('[data-action=create-only]');
  await waitFor(()=>ui.find('#haNotice').textContent.includes('未加入'));
  assert.equal(ui.find('#haCalculations').open,true);
  assert.equal(ui.requests.some(r=>r.method==='POST'),false);
});

test('历史回执直接显示重叠区间的多个分值，不选一个当结果',async t=>{
  const data=caseData();
  data.case.packet.rules=[{...calcRule,method_id:'interval_score',title:'坡度区间'}];
  data.results=[{status:'calculated',result_id:'r',review_items:[],calculations:[{
    rule_id:'r2',receipt_id:'rc',method_id:'interval_score',inputs:{x:40},evidence_ids:['e1'],
    result:{status:'unresolved_rule',message:'数值落在重叠区间',intermediates:{x:40,input_unit:'deg',
      matches:[{label:'低档',score:25},{label:'高档',score:55}]}}
  }]}];
  const ui=setup(t,'slope-assessment.html','?hybrid_case=c1',q=>q.operation==='hybrid-case'?data:undefined);
  await waitFor(()=>ui.find('#haResults'));
  assert.match(ui.find('#haResults').textContent,/40°.*重叠边界.*25 分.*55 分/s);
});

test('过期资料仍可查看每项复核意见和原计算的规则、数值、依据，不能重跑', async t => {
  const data = caseData({stale_reasons:['坡高已有修订'],evidence_changes:[{field:'坡高',previous_value:10,current_value:11}]});
  data.case.packet.rules = [calcRule];
  data.results = [{status:'calculated',result_id:'r',calculations:[{rule_id:'r2',receipt_id:'rc',method_id:method.id,inputs:{fs:1.15},evidence_ids:['e1'],result:{value:'状态',status:'ok'}}],
    review_items:[{kind:'calculation',receipt_id:'rc',item_id:'c',title:'回执'}]}];
  data.reviews = [{result_id:'r',decision:'agree',actor:'软件验证',reason:'总评',items:[{item_id:'c',decision:'accept',reason:'原页逐项核对'}]}];
  const ui = setup(t,'slope-assessment.html','?hybrid_case=c1',req=>req.operation==='hybrid-case'? data : undefined);
  await waitFor(()=>ui.find('#haResults'));
  assert.match(ui.find('.ha-case-overview').textContent,/依据已变化/);
  assert.match(ui.find('#haCase').textContent,/坡高.*10.*11/s);
  assert.match(ui.find('#haResults').textContent,/稳定系数判据.*1\.15.*A.pdf.*认可计算回执.*原页逐项核对/s);
  assert.equal(ui.find('.ha-review-form'), null);
  assert.equal(ui.find('[data-action=run]').disabled,true);
});

for (const entry of ['create-only', 'submit']) test(`切换边坡读取失败时${entry}不能提交旧边坡证据`, async t => {
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if (req.path === '/api/slope-library') return { slopes: [slope, { id: 's2', name: '另一边坡' }] };
    if (req.operation === 'library-sources' && req.query.slope_id === 's2') return { statusCode: 503, payload: { error: '模拟资料读取失败' } };
    if (req.operation === 'hybrid-create') return caseData();
  });
  await waitFor(() => ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]', true); ui.set('[name=haRule][value=r1]', true); fillScope(ui);
  ui.set('#haSlope', 's2');
  await waitFor(() => ui.find('#haNotice').textContent.includes('模拟资料读取失败') && !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haSlope').value, 's2');
  assert.equal(new URL(ui.window.location.href).searchParams.get('slope_id'), 's2');
  // Exercise both original save entries if a stale form survived the failed switch.
  if (ui.find('#haCreateForm')) {
    if (entry === 'submit') ui.submit('#haCreateForm'); else ui.click('[data-action=create-only]');
  }
  await sleep(30);
  const posted = ui.requests.filter(r => r.operation === 'hybrid-create');
  t.diagnostic(JSON.stringify({ entry, posted: posted.map(r => ({ slope_id: r.body.slope_id, selection_version: r.body.selection_version, evidence_ids: r.body.evidence_ids })) }));
  assert.equal(posted.length, 0, '读取 B 失败后不得保存 A 的证据');
  assert.equal(ui.find('#haCreateForm'), null, '不得继续展示旧边坡的可编辑表单');
  assert.ok(ui.find('[data-action=retry-sources]'), '失败后提供当前边坡资料的重试入口');
  const draft = JSON.parse(ui.window.sessionStorage.getItem('slopekg.assessment.draft.v2:s1:new'));
  assert.deepEqual(draft.evidence, ['e1']);
  assert.equal(draft.fields.reason, '核对边坡对象与原页时段');
});

test('切换失败后重试 B 只保存 B 的证据，切回 A 恢复原草稿和计算参数', async t => {
  let reads = 0, finishRead;
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if (req.path === '/api/slope-library') return { slopes: [slope, otherSlope] };
    if(req.operation==='library-sources' && req.query.slope_id==='s1')return fsSources;
    if (req.operation === 'library-sources' && req.query.slope_id === 's2') {
      if (++reads === 1) return { statusCode: 503, payload: { error: '模拟资料读取失败' } };
      return new Promise(resolve => { finishRead = () => resolve(otherSources); });
    }
    if (req.operation === 'hybrid-create') {
      const data = caseData(); data.case = { ...data.case, case_id: 'c-B', slope_id: 's2', slope_name: otherSlope.name, packet: { ...data.case.packet, evidence: [otherEvidence] } }; return data;
    }
  });
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haSlope').disabled);
  ui.set('[name=haEvidence][value=e1]', true); ui.set('[name=haRule][value=r2]', true); fillScope(ui);
  ui.set('#haCalcRule', 'r2');ui.set('#haParameterBasis', 'A 原页参数');
  ui.click('[data-action=add-calculation]');
  await waitFor(() => !ui.find('#haSlope').disabled);
  ui.set('#haCreateForm [name=reason]', 'A 草稿说明');
  ui.set('#haSlope', 's2');
  await waitFor(() => ui.find('[data-action=retry-sources]') && !ui.find('#haSlope').disabled);
  ui.click('[data-action=retry-sources]');
  await waitFor(() => finishRead);
  assert.equal(ui.find('#haCreateForm'), null);
  assert.equal(ui.find('#haSlope').disabled, true);
  assert.match(ui.find('#haSelection').textContent, /正在读取所选边坡/);
  finishRead();
  await waitFor(() => ui.find('[name=haEvidence][value=ev-B]') && !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haCreateForm').dataset.slopeId, 's2');
  assert.equal(ui.find('[name=haEvidence][value=e1]'), null);
  assert.equal(ui.find('#haCreateForm [name=reason]').value, '');
  assert.equal(ui.find('#haCalcQueue').textContent, '');
  assert.equal(new URL(ui.find('#haLibraryLink').href).searchParams.get('slope_id'), 's2');
  ui.set('[name=haEvidence][value=ev-B]', true); ui.set('[name=haRule][value=r1]', true); fillScope(ui);
  ui.click('[data-action=create-only]');
  await waitFor(() => ui.find('[data-action=run]') && !ui.find('#haSlope').disabled);
  const posted = ui.requests.find(r => r.operation === 'hybrid-create').body;
  assert.equal(posted.slope_id, 's2'); assert.equal(posted.selection_version, 'v-B'); assert.deepEqual(posted.evidence_ids, ['ev-B']);
  assert.equal(posted.previous_case_id, undefined);
  assert.equal(ui.window.sessionStorage.getItem('slopekg.assessment.draft.v2:s2:new'), null);
  ui.set('#haSlope', 's1');
  await waitFor(() => ui.find('[name=haEvidence][value=e1]') && !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haCreateForm [name=reason]').value, 'A 草稿说明');
  assert.equal(ui.find('[name=haEvidence][value=e1]').checked, true);
  assert.equal(ui.find('[name=haRule][value=r2]').checked, true);
  assert.equal(ui.find('#haCreateForm [name=reviewed]').checked, false);
  assert.match(ui.find('#haCalcQueue').textContent, /A 原页参数/);
  assert.match(ui.find('#haCalcQueue').textContent, /1\.15/);
  assert.equal(ui.find('[data-parameter=fs]'),null);
});

test('正常切换与清空边坡选择不串用草稿、历史或证据', async t => {
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if (req.path === '/api/slope-library') return { slopes: [slope, otherSlope] };
    if (req.operation === 'library-sources' && req.query.slope_id === 's2') return otherSources;
    if (req.operation === 'hybrid-history') return { cases: [{ case_id: 'history-' + req.query.slope_id, reason: req.query.slope_id, created_at: '2026-11-01' }] };
  });
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haSlope').disabled);
  ui.set('#haCreateForm [name=reason]', 'A 草稿'); ui.set('#haSlope', 's2');
  assert.equal(ui.find('#haCreateForm'), null);
  assert.equal(ui.find('#haHistorySelect'), null);
  await waitFor(() => ui.find('[name=haEvidence][value=ev-B]') && !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haHistorySelect option[value=history-s1]'), null);
  assert.ok(ui.find('#haHistorySelect option[value=history-s2]'));
  assert.equal(ui.find('#haCreateForm [name=reason]').value, '');
  ui.set('#haCreateForm [name=reason]', 'B 草稿'); ui.set('#haSlope', '');
  await waitFor(() => !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haCreateForm'), null); assert.equal(ui.find('#haHistorySelect'), null);
  assert.equal(new URL(ui.window.location.href).searchParams.get('slope_id'), null);
  ui.set('#haSlope', 's2');
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haCreateForm [name=reason]').value, 'B 草稿');
  assert.equal(ui.requests.some(r => r.method === 'POST'), false);
});

for (const mismatch of ['selector', 'url', 'form']) test(`保存函数拒绝${mismatch}对象不一致的两个入口`, async t => {
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => req.path === '/api/slope-library' ? { slopes: [slope, otherSlope] } : undefined);
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haSlope').disabled);
  ui.set('[name=haEvidence][value=e1]', true); ui.set('[name=haRule][value=r1]', true); fillScope(ui);
  if (mismatch === 'selector') ui.find('#haSlope').value = 's2';
  else if (mismatch === 'url') ui.window.history.replaceState(null, '', '?slope_id=s2');
  else ui.find('#haCreateForm').dataset.slopeId = 's2';
  for (const entry of ['create-only', 'submit']) {
    if (entry === 'submit') ui.submit('#haCreateForm');
    else { ui.find('[data-action=create-only]').disabled = false; ui.click('[data-action=create-only]'); }
    await waitFor(() => ui.find('#haNotice').textContent.includes('不一致') && !ui.find('#haSlope').disabled);
    assert.equal(ui.find('[data-action=create-only]').disabled, true);
    assert.equal(ui.find('#haCreateForm button[type=submit]').disabled, true);
    assert.equal(ui.requests.some(r => r.method === 'POST'), false);
  }
});

for (const failure of ['wrong-slope', 'history']) test(`切换时${failure}失败不启用保存，重试才恢复当前边坡`, async t => {
  let failed = false;
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if (req.path === '/api/slope-library') return { slopes: [slope, otherSlope] };
    if (req.operation === 'library-sources' && req.query.slope_id === 's2') {
      if (failure === 'wrong-slope' && !failed) { failed = true; return sources; }
      return otherSources;
    }
    if (req.operation === 'hybrid-history' && req.query.slope_id === 's2' && failure === 'history' && !failed) {
      failed = true; return { statusCode: 503, payload: { error: '模拟历史读取失败' } };
    }
  });
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haSlope').disabled);
  ui.set('#haSlope', 's2');
  await waitFor(() => ui.find('[data-action=retry-sources]') && !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haCreateForm'), null); assert.equal(ui.find('#haHistorySelect'), null);
  ui.click('[data-action=retry-sources]');
  await waitFor(() => ui.find('[name=haEvidence][value=ev-B]') && !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haCreateForm button[type=submit]').disabled, false);
  assert.equal(ui.find('[data-action=create-only]').disabled, false);
  assert.equal(ui.requests.some(r => r.method === 'POST'), false);
});

test('历史案例首次读取资料失败后重试保留原结果和编辑草稿', async t => {
  let reads = 0;
  const storage = { 'slopekg.assessment.draft.v2:s1:c1': JSON.stringify({ fields: { reason: '历史版本编辑草稿' }, evidence: ['e1'], rules: ['r1'], version: 'v1', ruleVersions: { r1: 1 } }) };
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1&editing=1', req => {
    if (req.operation === 'library-sources' && ++reads === 1) return { statusCode: 503, payload: { error: '模拟首次读取失败' } };
    if (req.operation === 'hybrid-case') return caseData({ results: [completed()] });
  }, storage);
  await waitFor(() => ui.find('[data-action=retry-sources]') && !ui.find('#haSlope').disabled);
  assert.equal(new URL(ui.window.location.href).searchParams.get('hybrid_case'), 'c1');
  assert.equal(new URL(ui.window.location.href).searchParams.get('slope_id'), 's1');
  ui.click('[data-action=retry-sources]');
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haCreateForm').closest('section').hidden && !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haCreateForm [name=reason]').value, '历史版本编辑草稿');
  assert.equal(ui.find('#haCreateForm [name=reviewed]').checked, false);
  assert.equal(new URL(ui.window.location.href).searchParams.get('editing'), '1');
  ui.click('[data-action=cancel-version]');
  await waitFor(() => !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haCase').hidden, false); assert.match(ui.find('.ha-result-summary').textContent, /存在发展迹象/);
  assert.equal(ui.requests.some(r => r.method === 'POST'), false);
});

test('初始化读取期间锁定对象选择，失败重试后继续查询原任务', async t => {
  let finishRead, caseReads = 0;
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1&hybrid_job=job1', req => {
    if (req.operation === 'library-sources' && !finishRead) return new Promise(resolve => { finishRead = () => resolve({ statusCode: 503, payload: { error: '模拟首次读取失败' } }); });
    if (req.operation === 'hybrid-case') return ++caseReads === 1 ? caseData() : caseData({ results: [completed()] });
    if (req.operation === 'hybrid-job') return { status: 'completed', case_id: 'c1', result_id: 'result1' };
  });
  await waitFor(() => finishRead);
  assert.equal(ui.find('#haSlope').disabled, true);
  assert.equal(ui.find('#haCreateForm'), null);
  finishRead();
  await waitFor(() => ui.find('[data-action=retry-sources]') && !ui.find('#haSlope').disabled);
  assert.equal(new URL(ui.window.location.href).searchParams.get('hybrid_job'), 'job1');
  ui.click('[data-action=retry-sources]');
  await waitFor(() => ui.find('.ha-result') && !ui.find('#haSlope').disabled);
  assert.equal(new URL(ui.window.location.href).searchParams.get('hybrid_job'), null);
  assert.equal(ui.requests.filter(r => r.operation === 'hybrid-job').length, 1);
  assert.equal(ui.requests.some(r => r.method === 'POST'), false);
});

test('历史重新核对读取到其他边坡时保留原结果且不建立编辑草稿', async t => {
  let reads = 0;
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1', req => {
    if (req.operation === 'library-sources') return ++reads === 1 ? sources : otherSources;
    if (req.operation === 'hybrid-case') return caseData({ results: [completed()] });
  });
  await waitFor(() => ui.find('[data-action=new-version]') && !ui.find('#haSlope').disabled);
  ui.click('[data-action=new-version]');
  await waitFor(() => ui.find('#haNotice').textContent.includes('不一致') && !ui.find('#haSlope').disabled);
  assert.equal(ui.find('#haCase').hidden, false);
  assert.equal(ui.find('#haCreateForm').closest('section').hidden, true);
  assert.equal(new URL(ui.window.location.href).searchParams.get('editing'), null);
  assert.equal(ui.window.sessionStorage.getItem('slopekg.assessment.draft.v2:s1:c1'), null);
  assert.equal(ui.requests.some(r => r.method === 'POST'), false);
});

test('证据与规则需逐条选择，归属未核或来源缺失不能进入评价', async t => {
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1');
  await waitFor(() => ui.find('#haCreateForm'));
  assert.equal(ui.find('[name=haEvidence]:checked'), null);
  assert.equal(ui.find('[name=haRule]:checked'), null);
  assert.equal(ui.find('[name=haEvidence][value=e2]').disabled, true);
  assert.equal(ui.find('[name=haRule][value=r3]').disabled, true);
  const repairLink = ui.find('[name=haEvidence][value=e2]').closest('article').querySelector('a[href^="./slope-library.html"]');
  assert.ok(repairLink);
  assert.equal(new URL(repairLink.href).searchParams.get('slope_id'), 's1');
  assert.equal(repairLink.closest('[aria-disabled=true]'), null);
  let clicked = false;
  repairLink.addEventListener('click', event => { event.preventDefault(); clicked = true; });
  repairLink.click(); assert.equal(clicked, true);
  assert.equal(ui.find('#haSelection blockquote img'), null);
  ui.click('[data-action=create-only]'); await sleep(30);
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-create'), false);
  fillScope(ui); ui.click('[data-action=create-only]');
  await waitFor(() => ui.find('#haNotice').textContent.includes('至少选择'));
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-create'), false);
});

test('独立试算主文显示中文状态和缺参说明，原始字段保留在回执详情', async t => {
  const ui = setup(t, 'slope-assessment.html', '', req => {
    if (req.operation === 'calculate') return req.body.inputs.fs === 1
      ? { method_id: 'stability_gb', status: 'ok', value: '不稳定', unit: 'state', message: '计算完成', missing: [] }
      : { method_id: 'stability_gb', status: 'missing_input', value: null, unit: null, message: '缺少输入：fst', missing: ['fst'] };
  });
  await waitFor(() => ui.find('#haTrialMethod'));
  ui.set('#haTrialMethod', 'stability_gb'); ui.set('[data-prefix=trial][data-input=fs]', '1'); ui.click('[data-action=trial]');
  await waitFor(() => ui.find('#haTrialResult article > p'));
  assert.match(ui.find('#haTrialResult article > p').textContent, /不稳定/);
  assert.doesNotMatch(ui.find('#haTrialResult article > p').textContent, /state/);
  ui.set('[data-prefix=trial][data-input=fs]', '1.01'); ui.click('[data-action=trial]');
  await waitFor(() => ui.find('#haTrialResult .ha-notes li'));
  assert.match(ui.find('#haTrialResult .ha-notes li').textContent, /稳定安全系数/);
  assert.doesNotMatch(ui.find('#haTrialResult article > p').textContent, /fst|null/);
  assert.match(ui.find('#haTrialResult details pre').textContent, /fst/);
});

test('资料记载的其他工况在案例主文显示中文', async t => {
  const data = caseData(); data.case.packet.scope.scenario.code = 'other';
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1', req => req.operation === 'hybrid-case' ? data : undefined);
  await waitFor(() => ui.find('#haCase .ha-muted'));
  assert.match(ui.find('#haCase .ha-muted').textContent, /资料记载的其他工况/);
  assert.doesNotMatch(ui.find('#haCase .ha-muted').textContent, /other/);
  assert.equal(ui.find('#haCase [data-action=run]').disabled, true);
});

test('选定证据与规则冻结后运行，显示引用并将追问绑定到具体结果', async t => {
  let saved = caseData(), polls = 0, runs = 0;
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if (req.operation === 'hybrid-create') { saved.case.packet.evidence = [evidence]; return saved; }
    if (req.operation === 'hybrid-run') { runs++; return { job_id: 'job1', case_id: 'c1', status: 'running' }; }
    if (req.operation === 'hybrid-job') { polls++; saved.results = [completed()]; return { status: 'completed', case_id: 'c1', result_id: 'result1' }; }
    if (req.operation === 'hybrid-case') return saved;
  });
  await waitFor(() => ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]', true); ui.set('[name=haRule][value=r1]', true); fillScope(ui);
  ui.submit('#haCreateForm'); ui.submit('#haCreateForm');
  await waitFor(() => ui.find('.ha-result'));
  const payload = ui.requests.find(r => r.operation === 'hybrid-create').body;
  assert.deepEqual(payload.evidence_ids, ['e1']); assert.deepEqual(payload.rule_refs, [{ id: 'r1', revision: 1 }]);
  assert.equal(payload.selection_version, 'v1'); assert.equal(payload.evidence_reviewed, true);
  assert.equal(runs, 1); assert.equal(polls, 1);
  assert.equal(ui.find('#haResults script'), null);
  assert.match(ui.find('.ha-result-summary').textContent, /<script>/);
  assert.equal(ui.find('.ha-judgment > strong').textContent, '待核查迹象 · 模型候选，待核对');
  assert.equal(ui.find('.ha-judgment > details').open, false);
  assert.match(ui.find('.ha-judgment > details').textContent, /有后缘裂缝记录/);
  assert.equal(ui.find('.ha-support').open, false);
  assert.equal(ui.find('.ha-support > summary').textContent, '判断依据 · 1 条');
  assert.equal(new URL(ui.window.location.href).searchParams.get('hybrid_case'), 'c1');
  assert.equal(new URL(ui.window.location.href).searchParams.get('case_id'), null);
  ui.set('.ha-question textarea', '哪条证据支持？'); ui.submit('.ha-question');
  await waitFor(() => ui.requests.filter(r => r.operation === 'hybrid-run').length === 2);
  assert.equal(ui.requests.filter(r => r.operation === 'hybrid-run')[1].body.result_id, 'result1');
});

test('默认整坡只展示局部观察作补充，单体试算和草稿仅随所选对象恢复', async t => {
  const part = '分区甲 / 断面 1', other = '分区甲 / 断面 10';
  const scoped = (row, id, target, observed = false) => ({
    ...row,evidence_id:id,attribute_record_id:'rec-'+id,part_raw:target,scope_hint:target,
    fact_scope:{...row.fact_scope,subject:{part_raw:target}},local_observation:observed,parameter:null
  });
  const whole = scoped(evidence,'whole',''), local = scoped(evidence,'obs',part,true);
  const coeff = scoped(fsEvidence,'fs',part), second = scoped(fsEvidence,'fs2',other);
  const data = {...sources,evidence:[whole,local,coeff,second],
    suggestions:{evidence_ids:['whole'],rule_ids:['r1']},
    parts:[{part_raw:part,parameters:{fs:fsEvidence.parameter},suggestions:{evidence_ids:['fs'],rule_ids:['r2']}},
           {part_raw:other,parameters:{fs2:fsEvidence.parameter},suggestions:{}}]};
  const ui = setup(t,'slope-assessment.html','?slope_id=s1',req=>{
    if(req.operation==='library-sources')return data;
    if(req.operation==='hybrid-create'){
      const saved=caseData();
      saved.case.packet.scope.subject={part_raw:req.body.part_raw};
      saved.case.packet.evidence=[coeff];
      return saved;
    }
  });
  await waitFor(()=>ui.find('#haTargetPart'));
  const shown = () => [...ui.document.querySelectorAll('[name=haEvidence]')].map(el=>el.value);
  assert.equal(ui.find('#haTargetPart').value,'');
  assert.deepEqual(shown(),['whole','obs']);
  assert.match(ui.find('#haEvidenceList').textContent,/局部观察/);
  assert.equal(ui.find('[value=obs]').checked,false);
  ui.set('[value=obs]',true);
  fillScope(ui);
  ui.set('#haTargetPart',part);
  assert.deepEqual(shown().sort(),['fs','obs']);
  assert.doesNotMatch(ui.find('#haEvidenceList').textContent,/局部观察/);
  assert.equal(ui.find('[value=obs]').checked,false);
  assert.equal(ui.find('[value=fs]').checked,true);
  assert.equal(ui.find('[name=reviewed]').checked,false);
  ui.set('#haCalcRule','r2');
  assert.equal(ui.find('[data-parameter=fs]').value,'fs');
  ui.click('[data-action=add-calculation]');
  await waitFor(()=>ui.find('#haCalcQueue').textContent.includes('稳定系数判据'));
  ui.set('#haTargetPart',other);
  assert.deepEqual(shown(),['fs2']);
  assert.equal(ui.find('#haCalcQueue').textContent,'');
  ui.set('#haTargetPart','');
  assert.equal(ui.find('[value=obs]').checked,true);
  assert.equal(ui.find('[name=reviewed]').checked,false);
  assert.equal(ui.find('#haCalcQueue').textContent,'');
  ui.set('#haTargetPart',part);
  assert.match(ui.find('#haCalcQueue').textContent,/稳定系数判据/);
  assert.equal(JSON.parse(ui.window.sessionStorage.getItem('slopekg.assessment.draft.v2:s1:new')).part_raw,part);
  ui.click('[data-step="2"]');
  assert.match(ui.find('#haScopeStep').textContent,/分区甲/);
  fillScope(ui); ui.click('[data-action=create-only]');
  await waitFor(()=>ui.requests.some(r=>r.operation==='hybrid-create')&&!ui.find('#haSlope').disabled);
  const body=ui.requests.find(r=>r.operation==='hybrid-create').body;
  assert.equal(body.part_raw,part);
  assert.deepEqual(body.evidence_ids,['fs']);
  assert.deepEqual(body.calculation_requests[0].parameter_evidence,{fs:'fs'});
  assert.match(ui.find('#haCase').textContent,/分区甲/);
});

test('原对象已不可用时清空草稿选择，并提示当前对象', async t => {
  const draft={part_raw:'已移除的局部',fields:{reason:'局部说明'},evidence:['e1'],rules:['r1'],version:'v1'};
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>{
    if(req.operation==='library-sources')return {...sources,parts:[],suggestions:{evidence_ids:['e1'],rule_ids:['r1']}};
  },{'slopekg.assessment.draft.v2:s1:new':JSON.stringify(draft)});
  await waitFor(()=>ui.find('#haCreateForm'));
  assert.match(ui.find('#haSelection').textContent,/原研判对象.*整坡/);
  assert.equal(ui.find('[value=e1]').checked,false);
  assert.equal(ui.find('[name=reason]').value,'');
});

test('剖面系数省略无量纲单位，保留数值、原文和有量纲字段', async t => {
  const rows = [
    {...fsEvidence, value:1.04, unit:'1', quote:'A-A′ 暴雨 1.04 1', scope_hint:'A-A′ · 暴雨'},
    {...fsEvidence, evidence_id:'e2', value:'1.14', unit:'1', quote:'A-A′ 天然 1.14', scope_hint:'A-A′ · 天然'},
    {...fsEvidence, evidence_id:'e3', value:1, unit:'1'},
    {...evidence, evidence_id:'e4', field:'坡高', value:'约28', unit:'m'},
    {...evidence, evidence_id:'e5', field:'坡度', value:'32°', unit:'°'}
  ];
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req =>
    req.operation === 'library-sources' ? {...sources, evidence:rows} : undefined);
  await waitFor(() => ui.find('#haEvidenceList'));
  assert.deepEqual([...ui.document.querySelectorAll('#haEvidenceList label strong')].map(el => el.textContent),
    ['计算系数：1.04', '计算系数：1.14', '计算系数：1', '坡高：约28 m', '坡度：32°']);
  assert.equal(ui.find('#haEvidenceList blockquote').textContent, rows[0].quote);
});

test('计算只取档案参数，锁定规则固定值，其他字段不能充当 Fs', async t => {
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>{
    if(req.operation==='library-sources')return {...sources,evidence:[evidence,{...fsEvidence,evidence_id:'fs',unit:'1'}]};
    if(req.operation==='hybrid-create')return caseData();
  });
  await waitFor(()=>ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]',true);ui.set('[name=haRule][value=r2]',true);ui.set('#haCalcRule','r2');
  assert.equal(ui.find('[data-parameter=fs]').value,'');
  assert.equal(ui.find('[data-parameter=fst]'),null);
  assert.match(ui.find('#haCalcInputs').textContent,/规则固定值 1.2/);
  ui.click('[data-action=add-calculation]');
  await waitFor(()=>ui.find('#haNotice').textContent.includes('档案依据'));
  assert.equal(ui.find('#haCalcQueue').textContent,'');
  ui.set('[name=haEvidence][value=fs]',true);ui.click('[data-action=add-calculation]');
  await waitFor(()=>ui.find('#haCalcQueue').textContent.includes('稳定系数判据'));
  assert.doesNotMatch(ui.find('#haCalcQueue').textContent, /1\.(?:15|2) 1\b/);
  fillScope(ui);ui.click('[data-action=create-only]');
  await waitFor(()=>ui.requests.some(r=>r.operation==='hybrid-create')&&!ui.find('#haSlope').disabled);
  const calculation=ui.requests.find(r=>r.operation==='hybrid-create').body.calculation_requests[0];
  assert.deepEqual(calculation.inputs,{fst:1.2,fs:1.15});
  assert.deepEqual(calculation.parameter_evidence,{fs:'fs'});
  assert.deepEqual(calculation.evidence_ids,['fs']);
});

test('刷新恢复冻结结果，来源过期阻止重跑；模型错误不冒充缺资料', async t => {
  const result = { result_id: 'failed1', status: 'failed', agent: { errors: ['invalid evidence reference: e99'] }, calculations: [] };
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1', req => req.operation === 'hybrid-case' ? caseData({ results: [result], stale_reasons: ['来源版本发生变化'] }) : undefined);
  await waitFor(() => ui.find('.ha-result'));
  assert.equal(ui.find('[data-action=run]').disabled, true);
  assert.match(ui.find('#haResults').textContent, /模型调用或结果校验失败/);
  const errors = ui.find('#haResults .ha-technical-errors');
  assert.match(errors.textContent, /invalid evidence reference: e99/);
  assert.equal(errors.open, false);
  const publicMessage = ui.find('#haResults .ha-error').cloneNode(true);
  publicMessage.querySelector('details').remove();
  assert.doesNotMatch(publicMessage.textContent, /invalid evidence reference/);
  assert.doesNotMatch(ui.find('#haResults').textContent, /本次还缺什么/);
  assert.equal(ui.find('.ha-question'), null);
  ui.click('[data-action=run]'); await sleep(20);
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-run'), false);
});

test('Agent 暂不判断显示真实状态，复核措辞不冒充已形成候选判断', async t => {
  const result = completed(); result.assessment.decision = 'abstain'; result.assessment.summary = '当前资料无法支持确定判断'; result.assessment.judgments = [];
  result.assessment.counterevidence = [{ evidence_id: 'e1', quote: evidence.quote, reason: '记录不足以说明发展方向' }];
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1', req => req.operation === 'hybrid-case' ? caseData({ results: [result] }) : undefined);
  await waitFor(() => ui.find('.ha-result h2'));
  assert.equal(ui.find('.ha-result h2').textContent, '未提出候选判断');
  assert.doesNotMatch(ui.find('.ha-result > .ha-muted').textContent, /以上为.*候选判断/);
  assert.equal(ui.find('.ha-review-form [name=decision] option[value=agree]').textContent, '同意暂不判断');
  assert.equal(ui.find('.ha-counter-evidence').open, false);
  assert.equal(ui.find('.ha-counter-evidence > summary').textContent, '相反或冲突证据 · 1 条');
  const missing = [...ui.document.querySelectorAll('.ha-result > h3')].find(el => el.textContent === '本次还缺什么');
  assert.ok(missing);
  assert.match(missing.nextElementSibling.textContent, /缺少前后对照/);
  assert.equal(missing.closest('details'), null);
});

test('单一研判入口只从档案读取，不再加载第二套边坡工作台', async t=>{
  const ui=setup(t,'slope-assessment.html','?slope_id=s1');
  await waitFor(()=>ui.find('#haCreateForm'));
  assert.equal(ui.find('#wsLegacy'),null);
  assert.equal(ui.requests.some(r=>r.operation==='catalog'||r.operation==='slopes'),false);
});
test('计算与评价工况须一致，冲突时保留表单和参数且不提交', async t => {
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>{
    if(req.operation==='library-sources')return {...sources,evidence:[{...fsEvidence,fact_scope:{scenario:{code:'normal'}}}]};
  });
  await waitFor(()=>ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]',true);ui.set('[name=haRule][value=r2]',true);ui.set('#haCalcRule','r2');
  ui.set('#haParameterBasis','模拟参数核对');ui.click('[data-action=add-calculation]');
  await waitFor(()=>ui.find('#haCalcQueue').textContent.includes('模拟参数核对'));
  fillScope(ui); ui.click('[data-action=create-only]');
  await waitFor(() => ui.find('#haNotice').textContent.includes('计算工况与本次评价工况不一致'));
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-create'), false);
  assert.equal(ui.find('#haCreateForm [name=scenario]').value, 'natural');
  assert.match(ui.find('#haCalcQueue').textContent,/模拟参数核对/);
});

for (const status of ['completed', 'failed']) test(`任务终态补写成功保留 ${status} 并展示持久化警告`, async t => {
  const warning = '任务状态首次保存失败：synthetic write failure <img src=x onerror=evil()>';
  const result = status === 'completed' ? completed() : { result_id: 'result1', status: 'failed', agent: { errors: ['synthetic runner failed'] }, calculations: [] };
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1&hybrid_job=job1', req => {
    if (req.operation === 'hybrid-job') return { status, case_id: 'c1', result_id: result.result_id, persistence_warning: warning };
    if (req.operation === 'hybrid-case') return caseData({ results: [result] });
  });
  await waitFor(() => ui.find('.ha-result') && !ui.find('[data-action=run]').disabled);
  const notice = ui.find('#haNotice');
  assert.match(notice.textContent, status === 'completed' ? /结果已保存/ : /本次任务失败/);
  assert.doesNotMatch(notice.textContent, /已中断|最终状态未能确认/);
  const details = notice.querySelector('.ha-technical-errors');
  assert.ok(details, '首次写入异常保留在技术详情');
  assert.equal(details.open, false);
  assert.match(details.textContent, /synthetic write failure/);
  assert.equal(details.querySelector('img'), null);
  assert.equal(ui.find('.ha-result').dataset.resultId, result.result_id);
  assert.equal(new URL(ui.window.location.href).searchParams.get('hybrid_job'), null);
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-run'), false);
});

for (const hasResult of [true, false]) test(`任务终态未确认时先核对已有结果（已有结果：${hasResult}）`, async t => {
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1&hybrid_job=job1', req => {
    if (req.operation === 'hybrid-job') return { status: 'interrupted', case_id: 'c1', error: '最终状态未能保存，请先核对已有结果' };
    if (req.operation === 'hybrid-case') return caseData({ results: hasResult ? [completed()] : [] });
  });
  await waitFor(() => ui.find('[data-action=run]') && !ui.find('[data-action=run]').disabled && !new URL(ui.window.location.href).searchParams.has('hybrid_job'));
  const message = ui.find('#haNotice').textContent;
  assert.match(message, /最终状态未能确认/);
  assert.match(message, /可能已有结果保存/);
  assert.match(message, /先核对.*再决定是否重试/);
  assert.doesNotMatch(message, /没有生成.*研判|服务已重启/);
  assert.equal(Boolean(ui.find('[data-result-id=result1]')), hasResult);
  assert.equal(ui.find('#haJobProgress').hidden, true);
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-run'), false);
});

test('刷新后恢复原长任务轮询，运行期间不重复发起', async t => {
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1&hybrid_job=job1', req => req.operation === 'hybrid-job' ? { status: 'running', case_id: 'c1' } : undefined);
  await waitFor(() => ui.requests.some(r => r.operation === 'hybrid-job'));
  assert.equal(ui.find('[data-action=run]').disabled, true);
  ui.click('[data-action=run]'); await sleep(20);
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-run'), false);
  assert.equal(new URL(ui.window.location.href).searchParams.get('hybrid_job'), 'job1');
  assert.equal(ui.find('#haJobProgress').hidden, false);
  assert.match(ui.find('#haJobProgress').textContent, /正在|研判/);
  assert.equal(ui.find('#haEmptyResult').hidden, true);
  assert.match(ui.find('.ha-case-overview h3').textContent, /正在研判/);
});

test('补证跳入原档案，保留评价返回位置',async t=>{
  const ui=setup(t,'slope-assessment.html','?hybrid_case=c1');
  await waitFor(()=>ui.find('#haCase .ha-next-actions a'));
  const url=new URL(ui.find('#haCase .ha-next-actions a').href);
  assert.equal(url.pathname,'/web/slope-library.html');
  assert.equal(url.searchParams.get('hybrid_case'),'c1');
  assert.equal(url.searchParams.get('slope_id'),'s1');
  assert.equal(ui.requests.some(r=>r.method==='POST'),false);
});

test('规则编辑提交预期版本且不覆盖原文，版本冲突保留编辑内容', async t => {
  const ui = setup(t, 'rules.html', '?rule_id=r1', req => req.operation === 'entries' && req.method === 'POST' ? { statusCode: 409, payload: { error: '规则已被修改，请刷新后再保存' } } : undefined);
  await waitFor(() => ui.find('[data-action=edit]'));
  ui.click('[data-action=edit]'); await waitFor(() => ui.find('#arForm'));
  ui.set('#arForm [name=condition_text]', '修订后的适用条件'); ui.set('#arForm [name=actor]', '维护员'); ui.set('#arForm [name=reason]', '完善范围'); ui.submit('#arForm');
  await waitFor(() => ui.find('#arNotice').textContent.includes('规则已被修改'));
  const body = ui.requests.find(r => r.method === 'POST').body;
  assert.equal(body.expected_revision, 1); assert.equal(body.id, 'r1');
  assert.equal(body.entry.condition_text, '修订后的适用条件');
  assert.equal(Object.hasOwn(body.entry, 'sources'), false); assert.equal(Object.hasOwn(body.entry, 'source_status'), false);
  assert.equal(ui.find('#arForm [name=condition_text]').value, '修订后的适用条件');
  assert.match(ui.find('#arDetail').textContent, /原文不得覆盖/);
});

test('规则版本入口可查看历史，历史版本不提供直接编辑', async t => {
  const ui = setup(t, 'rules.html', '?rule_id=r1&revision=1', req => req.operation === 'entry' ? { ...rule, latest_revision: 2 } : undefined);
  await waitFor(() => ui.find('[data-action=latest]'));
  assert.equal(ui.find('[data-action=edit]'), null); assert.equal(ui.find('[data-action=disable]'), null);
  assert.equal(ui.requests.find(r => r.operation === 'entry').query.revision, '1');
});

test('规则页不把裸编号或通用复核要求显示成未解决问题', async t => {
  const ui = setup(t, 'rules.html', '?rule_id=r1', req => req.operation === 'entry' ? { ...rule, review_issues: ['RV-077'] } : undefined);
  await waitFor(() => ui.find('[data-action=edit]'));
  assert.equal(ui.find('.ha-source-problem'), null);
  assert.doesNotMatch(ui.find('#arDetail').textContent, /RV-077|还有哪些问题未确认|由规则维护人补充/);
});

test('规则页明确展示原文问题并保留原件入口', async t => {
  const issue = '86分没有归属 <script>bad()</script>';
  const ui = setup(t, 'rules.html', '?rule_id=r1', req => req.operation === 'entry' ? { ...rule, review_issues: [issue] } : undefined);
  await waitFor(() => ui.find('.ha-source-problem'));
  assert.match(ui.find('.ha-source-problem').textContent, /86分没有归属/);
  assert.equal(ui.find('.ha-source-problem script'), null);
  assert.ok(ui.find('.ha-rule-sources a'));
});

test('流程节点默认离开规则清单，仍可展开查阅', async t => {
  const placeholder = { ...rule, id: 'flow', title: '非常稳定分类节点', kind: 'incomplete', mode: 'candidate' };
  const ui = setup(t, 'rules.html', '', req => req.operation === 'entries' ? { entries: [rule, placeholder] } : undefined);
  await waitFor(() => ui.find('#arShowOther'));
  assert.doesNotMatch(ui.find('#arList').textContent, /非常稳定/);
  ui.set('#arShowOther', true);
  assert.match(ui.find('#arList').textContent, /非常稳定/);
});

test('计算链接打开对应方法的实际输入表单', async t => {
  const ui = setup(t, 'slope-assessment.html', '?method=stability_gb');
  await waitFor(() => ui.find('#haTrialInputs [data-input=fs]'));
  assert.equal(ui.find('#haStandalone').open, true);
  assert.equal(ui.find('#haTrialMethod').value, 'stability_gb');
  assert.equal(ui.find('#haTrialInputs [data-input=fs]').value, '');
});

test('新增规则登记原始来源和版本0，不允许定性规则伪装计算', async t => {
  let created;
  const ui = setup(t, 'rules.html', '', req => {
    if (req.operation === 'entries' && req.method === 'POST') { created = req.body; return { ...rule, id: 'new1' }; }
    if (req.operation === 'entry' && req.query.id === 'new1') return { ...rule, id: 'new1' };
  });
  await waitFor(() => ui.find('[data-action=new]'));
  ui.click('[data-action=new]'); await waitFor(() => ui.find('#arForm'));
  ui.set('#arForm [name=title]', '新增观察规则'); ui.set('#arForm [name=source_path]', 'data/rawPDF/source.pdf'); ui.set('#arForm [name=source_pages]', '2,3');
  ui.set('#arForm [name=source_quote]', '原文摘录'); ui.set('#arForm [name=actor]', '维护员'); ui.set('#arForm [name=reason]', '新资料入库');
  ui.set('#arForm [name=method_id]', 'stability_gb'); ui.submit('#arForm');
  await waitFor(() => ui.find('#arNotice').textContent.includes('仅确定计算类'));
  assert.equal(created, undefined);
  ui.set('#arForm [name=method_id]', ''); ui.submit('#arForm');
  await waitFor(() => created);
  assert.equal(created.expected_revision, 0); assert.equal(Object.hasOwn(created, 'id'), false); assert.deepEqual(created.entry.sources[0].pages, [2, 3]);
});

test('条分表格支持增删与逐格填写，空动水压力不会默认为零', async t => {
  const fields = Object.fromEntries(['g_kn_m', 'gb_kn_m', 'pw_kn_m', 'c_kpa', 'phi_deg', 'l_m', 'base_angle_deg'].map(k => [k, { type: 'number', title: k, unit: k.endsWith('kn_m') ? 'kN/m' : '1' }]));
  const circle = { id: 'circular_project_20261127', title: '来件圆弧', input_schema: { required: ['scenario', 'slices'], properties: { scenario: { enum: ['normal', 'natural'] }, slices: { type: 'array', ui_hint: 'slice_table', maxItems: 10000, items: { properties: fields } } } } };
  const ui = setup(t, 'slope-assessment.html', '', req => {
    if (req.operation === 'methods') return { methods: [circle] };
    if (req.operation === 'calculate') return { method_id: circle.id, status: 'missing_input', missing: ['slices[0].pw_kn_m'], value: null };
  });
  await waitFor(() => ui.find('#haTrialMethod')); ui.set('#haTrialMethod', circle.id);
  assert.equal(ui.find('#haTrialInputs textarea'), null);
  assert.ok([...ui.document.querySelectorAll('[data-slice-field]')].every(e => e.value === ''));
  ui.click('[data-action=add-slice]'); await waitFor(() => ui.document.querySelectorAll('.ha-slice-editor tbody tr').length === 2);
  ui.set('.ha-slice-editor tbody tr:nth-child(2) [data-slice-field=g_kn_m]', '200');
  ui.click('.ha-slice-editor tbody tr:first-child [data-action=remove-slice]');
  await waitFor(() => ui.document.querySelectorAll('.ha-slice-editor tbody tr').length === 1);
  assert.equal(ui.find('[data-slice-field=g_kn_m]').getAttribute('aria-label'), '第 1 条 · g_kn_m (kN/m)');
  ui.set('[data-prefix=trial][data-input=scenario]', 'normal'); ui.set('[data-slice-field=gb_kn_m]', '0'); ui.click('[data-action=trial]');
  await waitFor(() => ui.requests.some(r => r.operation === 'calculate'));
  const body = ui.requests.find(r => r.operation === 'calculate').body;
  assert.deepEqual(body.inputs, { scenario: 'normal', slices: [{ g_kn_m: 200, gb_kn_m: 0 }] });
  await waitFor(() => ui.find('#haTrialResult .ha-notes'));
  assert.match(ui.find('#haTrialResult .ha-notes').textContent, /第 1 项.*pw_kn_m.*kN\/m/);
});

test('新计算回执直接展示条块和合计受力', async t => {
  const ui = setup(t, 'slope-assessment.html', '', req => req.operation === 'calculate' ? { method_id: 'circular_project_20261127', status: 'ok', value: 1.2, unit: '1', intermediates: { slices: [{ n_kn_m: 100, t_kn_m: 50, r_kn_m: 60 }], totals: { n_kn_m: 100, t_kn_m: 50, r_kn_m: 60 } } } : undefined);
  await waitFor(() => ui.find('#haTrialMethod')); ui.set('#haTrialMethod', method.id); ui.set('[data-input=fs]', '1'); ui.click('[data-action=trial]');
  await waitFor(() => ui.find('#haTrialResult table'));
  assert.match(ui.find('#haTrialResult table').textContent, /法向力 N.*下滑力 T.*抗滑力 R/s);
  assert.match(ui.find('#haTrialResult table').textContent, /合计/);
  assert.equal(ui.find('#haTrialResult tbody').rows.length, 2);
});

test('旧条分算法不误显示PPT受力单位和空表', async t => {
  const ui = setup(t, 'slope-assessment.html', '', req => req.operation === 'calculate' ? { method_id: 'bishop_d30', status: 'ok', value: 1.23456, unit: '1', intermediates: { slices: [{ m_alpha: 1.1, resistance_term_kn: 60 }] } } : undefined);
  await waitFor(() => ui.find('#haTrialMethod')); ui.set('#haTrialMethod', method.id); ui.set('[data-input=fs]', '1'); ui.click('[data-action=trial]');
  await waitFor(() => ui.find('#haTrialResult article'));
  assert.equal(ui.find('#haTrialResult table'), null);
  assert.match(ui.find('#haTrialResult details pre').textContent, /resistance_term_kn/);
});

test('来源换版保留其他来源，提交新文件及依据并以幻灯片标注PPT', async t => {
  const slide = { ...source, path: 'data/rawPDF/计算.pptx', resolved_path: 'data/rawPDF/计算.pptx', source_kind: 'slides', pages: [1] };
  const ui = setup(t, 'rules.html', '?rule_id=r1', req => {
    if (req.operation === 'entry') return { ...rule, sources: [slide, source] };
    if (req.operation === 'entries' && req.method === 'POST') return { statusCode: 409, payload: { error: '测试保留表单' } };
  });
  await waitFor(() => ui.find('[data-action=source]'));
  assert.match(ui.find('#arDetail article').textContent, /幻灯片 1/);
  assert.doesNotMatch(ui.find('#arDetail article a').href, /#page/);
  ui.click('[data-action=source]'); await waitFor(() => ui.find('#arForm'));
  ui.set('[name=source_path]', 'data/rawPDF/新版.pptx'); ui.set('[name=source_pages]', '2'); ui.set('[name=source_quote]', '新版摘录');
  ui.set('[name=source_change_reason]', '已核来件第二页'); ui.set('[name=actor]', '维护员'); ui.set('[name=reason]', '新来件换版'); ui.submit('#arForm');
  await waitFor(() => ui.requests.some(r => r.method === 'POST'));
  const body = ui.requests.find(r => r.method === 'POST').body;
  assert.equal(body.expected_revision, 1); assert.equal(body.source_change_reason, '已核来件第二页');
  assert.equal(body.entry.sources[0].path, 'data/rawPDF/新版.pptx'); assert.deepEqual(body.entry.sources[0].pages, [2]);
  assert.equal(body.entry.sources[0].sha256, undefined); assert.equal(body.entry.sources[1].sha256, 'sourcehash');
  assert.equal(body.entry.sources[1].resolved_path, undefined); assert.equal(body.entry.sources[1].status, undefined);
});

test('逐条件未命中显示证据和正确复核用语，不虚构缺项或安全结论', async t => {
  const result = completed(); result.assessment = { decision: 'no_match', summary: '所选蠕变条件未命中', judgments: [], missing: [], rule_checks: [{ rule_id: 'r1', revision: 1, outcome: 'no_match', conditions: [{ title: '形变范围', status: 'not_met', reason: '原页记录反例', support: [{ evidence_id: 'e1', quote: evidence.quote, reason: '可回看原页' }] }] }] };
  const data = caseData({ results: [result] }); data.case.packet.rules = [{ ...rule, auto_included: true }];
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1', req => req.operation === 'hybrid-case' ? data : undefined);
  await waitFor(() => ui.find('.ha-condition-checks'));
  assert.equal(ui.find('.ha-result h2').textContent, '所核条件未命中');
  assert.equal(ui.find('.ha-review-form [name=decision] option[value=agree]').textContent, '同意本次未命中');
  assert.match(ui.find('.ha-condition-checks').textContent, /形变范围 · 模型建议：不满足/);
  assert.match(ui.find('.ha-condition-checks').textContent, /可回看原页/);
  assert.equal(ui.find('.ha-condition-checks blockquote img'), null);
  assert.doesNotMatch(ui.find('.ha-result').textContent, /本次还缺什么/);
  assert.match(ui.find('.ha-result > .ha-muted').textContent, /不等于边坡安全/);
  assert.match(ui.find('#haCase').textContent, /自动加入/);
});

test('重新核对带入原证据规则与时段，但不代替用户再次确认', async t => {
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1');
  await waitFor(() => ui.find('[data-action=new-version]'));
  ui.click('[data-action=new-version]');
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haCreateForm').closest('section').hidden);
  assert.equal(ui.find('[name=haEvidence][value=e1]').checked, true);
  assert.equal(ui.find('[name=haRule][value=r1]').checked, true);
  assert.equal(ui.find('#haCreateForm [name=start]').value, '2026-11-01');
  assert.equal(ui.find('#haCreateForm [name=end]').value, '2026-11-02');
  assert.equal(ui.find('#haCreateForm [name=scenario]').value, 'natural');
  assert.equal(ui.find('#haCreateForm [name=reason]').value, '原页已核');
  assert.equal(ui.find('#haCreateForm [name=reviewed]').checked, false);
  assert.equal(ui.requests.some(r => r.method === 'POST'), false);
});

test('增减其他规则不清空参数依据，取消上游证据后不保留失效依据', async t => {
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>req.operation==='library-sources'?fsSources:undefined);
  await waitFor(() => ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]', true); ui.set('[name=haRule][value=r2]', true);
  ui.set('#haCalcRule','r2');ui.set('[name=haRule][value=r1]',true);
  assert.equal(ui.find('[data-parameter=fs]').value,'e1');
  ui.set('[name=haEvidence][value=e1]',false);
  assert.equal(ui.find('[data-parameter=fs]').value,'');
  assert.equal(ui.find('[data-parameter=fs] option[value=e1]'),null);
  ui.set('[name=haEvidence][value=e1]',true);
  assert.equal(ui.find('[data-parameter=fs]').value,'e1');
});

test('搜索和类别筛选不改变已有选择，清空筛选后仍能看到勾选', async t => {
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1');
  await waitFor(() => ui.find('#haEvidenceSearch'));
  const type = (selector, value) => { ui.find(selector).value = value; ui.find(selector).dispatchEvent(new ui.window.Event('input', { bubbles: true })); };
  ui.set('[name=haEvidence][value=e1]', true); ui.set('[name=haRule][value=r1]', true);
  type('#haEvidenceSearch', '不存在的记录'); type('#haRuleSearch', '不存在的规则');
  assert.equal(ui.find('[name=haEvidence][value=e1]').closest('article').hidden, true);
  assert.equal(ui.find('[name=haRule][value=r1]').closest('article').hidden, true);
  assert.equal(ui.find('[name=haEvidence][value=e1]').checked, true);
  assert.equal(ui.find('[name=haRule][value=r1]').checked, true);
  type('#haEvidenceSearch', ''); type('#haRuleSearch', ''); ui.set('#haBranch', 'calculation');
  assert.equal(ui.find('[name=haRule][value=r1]').checked, true);
  ui.set('#haBranch', '');
  assert.equal(ui.find('[name=haRule][value=r1]').closest('article').hidden, false);
  assert.match(ui.find('#haSelectionCount').textContent, /已选 1.*1 条规则/);
});

test('刷新恢复当前边坡草稿，失效资料不沿用计算且核对确认需重做', async t => {
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>req.operation==='library-sources'?fsSources:undefined);
  await waitFor(() => ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]', true); ui.set('[name=haRule][value=r2]', true); fillScope(ui);
  ui.set('#haCalcRule', 'r2'); ui.set('#haParameterBasis', '原页计算参数');
  ui.click('[data-action=add-calculation]');
  await waitFor(() => ui.find('#haCalcQueue').textContent.includes('原页计算参数'));
  ui.set('#haCreateForm [name=reason]', '保存尚未提交的核对说明');
  const storage = Object.fromEntries(Object.keys(ui.window.sessionStorage).map(key => [key, ui.window.sessionStorage.getItem(key)]));
  const restored = setup(t, 'slope-assessment.html', '?slope_id=s1', req=>req.operation==='library-sources'?fsSources:undefined, storage);
  await waitFor(() => restored.find('#haCreateForm'));
  assert.equal(restored.find('[name=haEvidence][value=e1]').checked, true);
  assert.equal(restored.find('[name=haRule][value=r2]').checked, true);
  assert.equal(restored.find('#haCreateForm [name=reason]').value, '保存尚未提交的核对说明');
  assert.equal(restored.find('#haCreateForm [name=reviewed]').checked, false);
  assert.match(restored.find('#haCalcQueue').textContent, /原页计算参数/);
  assert.match(restored.find('#haCalcQueue').textContent, /1\.15/);
  assert.equal(restored.find('[data-parameter=fs]'),null);
  const changed = setup(t, 'slope-assessment.html', '?slope_id=s1', req => req.operation === 'library-sources' ? { ...sources, selection_version: 'v2', evidence: [blockedEvidence] } : undefined, storage);
  await waitFor(() => changed.find('#haCreateForm'));
  assert.equal(changed.find('[name=haEvidence]:checked'), null);
  assert.equal(changed.find('#haCalcQueue').textContent, '');
  assert.match(changed.find('.ha-restore-warning').textContent, /不可用.*版本已变化/);
  const other = setup(t, 'slope-assessment.html', '?slope_id=s2', req => {
    if (req.path === '/api/slope-library') return { slopes: [{ id: 's2', name: '另一边坡' }] };
    if (req.operation === 'library-sources') return { ...sources, slope: { id: 's2', name: '另一边坡' } };
  }, storage);
  await waitFor(() => other.find('#haCreateForm'));
  assert.equal(other.find('[name=haEvidence]:checked'), null);
  assert.equal(other.find('#haCreateForm [name=reason]').value, '');
});

test('刷新继续编辑原评价的草稿，其他评价版本不串用草稿', async t => {
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1');
  await waitFor(() => ui.find('[data-action=new-version]'));
  ui.click('[data-action=new-version]');
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haCreateForm').closest('section').hidden);
  ui.set('#haCreateForm [name=reason]', '本次只补核后缘变化');
  ui.set('[name=haRule][value=r2]', true);
  const storage = Object.fromEntries(Object.keys(ui.window.sessionStorage).map(key => [key, ui.window.sessionStorage.getItem(key)]));
  const restored = setup(t, 'slope-assessment.html', '?hybrid_case=c1&editing=1', () => undefined, storage);
  await waitFor(() => restored.find('#haCreateForm') && !restored.find('#haCreateForm').closest('section').hidden);
  assert.equal(restored.find('#haCreateForm [name=reason]').value, '本次只补核后缘变化');
  assert.equal(restored.find('[name=haRule][value=r2]').checked, true);
  assert.equal(restored.find('#haCreateForm [name=reviewed]').checked, false);
  const otherData = caseData(); otherData.case.case_id = 'c2';
  const other = setup(t, 'slope-assessment.html', '?hybrid_case=c2&editing=1', req => req.operation === 'hybrid-case' ? otherData : undefined, storage);
  await waitFor(() => other.find('#haCreateForm') && !other.find('#haCreateForm').closest('section').hidden);
  assert.equal(other.find('#haCreateForm [name=reason]').value, '原页已核');
  assert.equal(other.find('[name=haRule][value=r2]').checked, false);
  assert.equal(other.requests.some(r => r.method === 'POST'), false);
});

test('规则按来源结构展示表格与编号条件，禁止做法不显示为操作指引', async t => {
  const ui = setup(t, 'rules.html', '?rule_id=r1', req => req.operation === 'entry' ? {
    ...rule, condition_text: '强发育｜多个部位有变形\n弱发育｜无新变形\n另有综合分级条件',
    context: { raw_table: { title: '发育程度', columns: ['程度', '特征'], rows: [['强发育', '多个部位有变形'], ['弱发育', '无新变形']] } },
    limitations: ['直接把单个特征、坡度或阶段等同于整体发育等级']
  } : undefined);
  await waitFor(() => ui.find('#arDetail table'));
  assert.equal(ui.find('#arDetail table tbody').rows.length, 2);
  assert.equal(ui.find('#arDetail table thead').rows[0].cells[0].textContent, '程度');
  assert.equal((ui.find('#arDetail').textContent.match(/多个部位有变形/g) || []).length, 1);
  assert.match(ui.find('.ha-rule-explanation').textContent, /另有综合分级条件/);
  assert.match(ui.find('#arDetail').textContent, /不得直接把单个特征/);
  const clauses = setup(t, 'rules.html', '?rule_id=r1', req => req.operation === 'entry' ? { ...rule, condition_text: '适用条件\n（1）后缘裂缝\n（2）前缘变形\n后续复核' } : undefined);
  await waitFor(() => clauses.find('#arDetail .ha-rule-clauses'));
  assert.equal(clauses.document.querySelectorAll('#arDetail .ha-rule-clauses li').length, 2);
});

test('结果先展示候选判断，完整说明可展开，缺项可直接进入补证', async t => {
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1', req => req.operation === 'hybrid-case' ? caseData({ results: [completed()] }) : undefined);
  await waitFor(() => ui.find('.ha-judgment'));
  assert.ok(ui.find('.ha-judgment').compareDocumentPosition(ui.find('.ha-result-summary')) & ui.window.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.equal(ui.find('.ha-summary-detail').open, false);
  assert.equal(ui.find('.ha-review-form [name=decision]').value, '');
  assert.match(ui.find('.ha-case-overview').textContent, /已有候选判断.*待人工复核/);
  assert.match(ui.find('[data-action=open-archive]').href,/slope-library.html.*#attributes$/);
  assert.equal(ui.requests.some(r => r.method === 'POST'), false);
});

test('任务完成后读取结果短暂失败仍保留任务号，重试成功后恢复完成状态', async t => {
  let caseReads = 0, retry;
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1&hybrid_job=job1', req => {
    if (req.operation === 'hybrid-job') return { status: 'completed', case_id: 'c1', result_id: 'result1' };
    if (req.operation === 'hybrid-case') {
      caseReads++;
      if (caseReads === 2) return { statusCode: 503, payload: { error: '结果暂时读取失败' } };
      return caseReads > 2 ? caseData({ results: [completed()] }) : caseData();
    }
  });
  const schedule = ui.window.setTimeout.bind(ui.window);
  ui.window.setTimeout = (callback, delay, ...args) => {
    if (delay === 5000) { retry = () => callback(...args); return 999; }
    return schedule(callback, delay, ...args);
  };
  await waitFor(() => retry);
  assert.equal(new URL(ui.window.location.href).searchParams.get('hybrid_job'), 'job1');
  assert.equal(ui.find('[data-action=run]').disabled, true);
  assert.equal(ui.find('#haJobProgress').hidden, false);
  assert.match(ui.find('#haNotice').textContent, /正在重试同一任务/);
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-run'), false);
  await retry();
  await waitFor(() => ui.find('.ha-result') && !ui.find('[data-action=run]').disabled);
  assert.equal(new URL(ui.window.location.href).searchParams.get('hybrid_job'), null);
  assert.equal(ui.find('#haJobProgress').hidden, true);
  assert.match(ui.find('.ha-case-overview h3').textContent, /已有候选判断/);
  assert.doesNotMatch(ui.find('.ha-case-overview h3').textContent, /正在/);
  assert.equal(ui.requests.filter(r => r.operation === 'hybrid-job').length, 2);
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-run'), false);
});

test('最新研判与追问显示在前，追问不替代原候选的当前状态', async t => {
  const old = { ...completed(), result_id: 'old', created_at: '2026-11-01T10:00:00+08:00' };
  const latest = { ...completed(), result_id: 'latest', created_at: '2026-11-02T10:00:00+08:00' };
  const question = { ...completed(), result_id: 'question', created_at: '2026-11-02T10:05:00+08:00', question: '说明依据' };
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1', req => req.operation === 'hybrid-case' ? caseData({ results: [old, latest, question] }) : undefined);
  await waitFor(() => ui.document.querySelectorAll('#haResults [data-result-id]').length === 3);
  assert.deepEqual([...ui.document.querySelectorAll('#haResults [data-result-id]')].map(el => el.dataset.resultId), ['question', 'latest', 'old']);
  assert.match(ui.find('.ha-case-overview h3').textContent, /已有候选判断/);
  assert.equal(ui.find('#haResults .ha-result h2').textContent, '本次结果的追问');
});

test('人工填写不会显示成现场观察或 PDF 证据',async t=>{
  const manual={...evidence,source_kind:'manual',recorded_by:'核对员',basis:'人工填写依据',quote:'录入说明'};
  for (const k of ['page','image_url','pdf_url','source_hash'])delete manual[k];
  const data=caseData();data.case.packet.evidence=[manual];
  const ui=setup(t,'slope-assessment.html','?hybrid_case=c1',req=>req.operation==='hybrid-case'?data:undefined);
  await waitFor(()=>ui.find('#haCase .ha-item'));
  const text=ui.find('#haCase .ha-item').textContent;
  assert.match(text,/人工填写.*核对员.*人工填写依据/);
  assert.doesNotMatch(text,/第 .* 页|人工现场记录|undefined/);
});

test('编辑中的规则阅读链接保留当前边坡、评价和返回编辑状态', async t => {
  const ui = setup(t, 'slope-assessment.html', '?hybrid_case=c1');
  await waitFor(() => ui.find('[data-action=new-version]'));
  ui.click('[data-action=new-version]');
  await waitFor(() => ui.find('#haCreateForm') && !ui.find('#haCreateForm').closest('section').hidden);
  const link = new URL(ui.find('#haRuleList a').href);
  assert.equal(link.searchParams.get('slope_id'), 's1');
  assert.equal(link.searchParams.get('hybrid_case'), 'c1');
  assert.equal(link.searchParams.get('editing'), '1');
  const rulePage = setup(t, 'rules.html', link.search);
  await waitFor(() => rulePage.find('#arDetail h2'));
  const back = new URL(rulePage.find('#assessmentRules > .ha-toolbar a').href);
  assert.equal(back.pathname, '/web/slope-assessment.html');
  assert.equal(back.searchParams.get('slope_id'), 's1');
  assert.equal(back.searchParams.get('hybrid_case'), 'c1');
  assert.equal(back.searchParams.get('editing'), '1');
});


test('v2 原文范围按月保留，评价日期不能替代观测日期，刷新草稿需重新核对', async t => {
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>req.operation==='hybrid-create'?caseData():undefined);
  await waitFor(()=>ui.find('#haCreateForm'));fillScope(ui);
  ui.set('[name=haEvidence][value=e1]',true);ui.set('[name=haRule][value=r1]',true);
  assert.equal(ui.find('[data-range-evidence]'),null);
  ui.set('#haCreateForm [name=reviewed]',true);
  ui.click('[data-action=create-only]');await waitFor(()=>ui.requests.some(r=>r.operation==='hybrid-create')&&!ui.find('#haSlope').disabled);
  const body=ui.requests.find(r=>r.operation==='hybrid-create').body;
  assert.equal(body.evidence_annotations,undefined);
  assert.equal(body.time.start,'2026-11-01');
});

test('v2 现场证据显示真实来源，不渲染伪造 PDF 页，采用范围需回档案修改', async t => {
  const e={...evidence,evidence_id:'field1',source_kind:'field_observation',attribute_record_id:'ar1',attribute_revision:2,
    source:{kind:'field_observation',observer:'现场员',observed_at:'2026-11-20',recorded_by:'录入员'},
    quote:'模拟现场原始描述',fact_scope:{subject:{part_raw:'坡脚'},observation_time:{raw:'2026-11-20',start:'2026-11-20',precision:'day'}}};
  for(const k of ['source_hash','page','pdf_url','image_url','document','label'])delete e[k];
  const ui=setup(t,'slope-assessment.html','?slope_id=s1',req=>req.operation==='library-sources'?{...sources,evidence:[e]}:undefined);
  await waitFor(()=>ui.find('#haCreateForm'));
  const card=ui.find('[data-evidence-index="0"]');
  assert.match(card.textContent,/人工现场记录/);assert.match(card.textContent,/现场员/);assert.match(card.textContent,/录入员/);
  assert.doesNotMatch(card.textContent,/第 .* 页|undefined/);assert.equal(card.querySelector('[data-range-evidence]'),null);
  assert.ok(card.querySelector('a[href$="#attributes"]'));
});

test('v2 逐项复核提交独立意见，缺项只表述本次证据范围', async t => {
  const result=completed();result.assessment.judgments[0].basis_kind='interpretation';
  result.assessment.missing=[{rule_id:'r1',item:'多期观测日期',reason:'当前选证不足'}];
  result.review_items=[{item_id:'judgment:0',kind:'judgment',title:'待核查迹象',basis_kind:'interpretation',reason:'待核对',support:result.assessment.support},
    {item_id:'missing:0',kind:'missing',title:'本次选定证据未提供：多期观测日期'}];
  const data=caseData({results:[result]});data.case.packet.protocol_version='slopekg.hybrid-evidence/2';
  const ui=setup(t,'slope-assessment.html','?hybrid_case=c1',req=>req.operation==='hybrid-case'?data:req.operation==='hybrid-review'?{saved:true}:undefined);
  await waitFor(()=>ui.find('[data-review-item="judgment:0"]'));
  assert.match(ui.find('#haResults').textContent,/本次选定证据未提供：多期观测日期/);
  assert.doesNotMatch(ui.find('#haResults').textContent,/\{"rule_id"/);
  ui.set('.ha-review-form [name=decision]','disagree');ui.set('.ha-review-form [name=actor]','核对员');ui.set('.ha-review-form [name=reason]','逐项核对');
  ui.set('[data-review-item="judgment:0"] [data-item-decision]','reject');ui.set('[data-review-item="judgment:0"] [data-item-reason]','原文不足以支持解释');
  ui.submit('.ha-review-form');await waitFor(()=>ui.requests.some(r=>r.operation==='hybrid-review')&&!ui.find('#haSlope').disabled);
  assert.deepEqual(ui.requests.find(r=>r.operation==='hybrid-review').body.items,[{item_id:'judgment:0',decision:'reject',reason:'原文不足以支持解释'}]);
  assert.ok(ui.find('a[href$="#attributes"]'));
});

test('历史协议只读不冒充来源变化，保留原结果且可重新选证', async t => {
  const data=caseData({results:[completed()],read_only:true,read_only_reason:'历史证据协议，原结果保留'});
  const ui=setup(t,'slope-assessment.html','?hybrid_case=c1',req=>req.operation==='hybrid-case'?data:undefined);
  await waitFor(()=>ui.find('[data-action=run]'));
  assert.equal(ui.find('[data-action=run]').disabled,true);assert.equal(ui.find('.ha-review-form'),null);
  assert.match(ui.find('#haCase').textContent,/历史评价只读/);
  assert.doesNotMatch(ui.find('#haCase').textContent,/本次快照已有变化/);
  ui.click('[data-action=new-version]');await waitFor(()=>ui.find('#haCreateForm')&&!ui.find('#haCreateForm').closest('section').hidden);
  assert.equal(ui.requests.some(r=>r.operation==='hybrid-run'),false);
});


test('unknown scenario can be saved without inventing a condition or calling the model', async t => {
  const ui = setup(t, 'slope-assessment.html', '?slope_id=s1', req => {
    if (req.operation === 'hybrid-create') { const data=caseData();data.case.packet.scope.scenario.code=req.body.scenario;return data; }
  });
  await waitFor(() => ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]', true); ui.set('[name=haRule][value=r1]', true); fillScope(ui);
  let refreshed=0; ui.document.addEventListener('records-changed',()=>refreshed++);
  ui.set('#haCreateForm [name=scenario]', 'unknown'); ui.set('#haCreateForm [name=reviewed]', true);
  ui.click('[data-action=create-only]');
  await waitFor(() => ui.find('#haNotice').textContent.includes('本次证据与规则版本已保存'));
  assert.equal(ui.requests.find(r => r.operation === 'hybrid-create').body.scenario, 'unknown');
  assert.equal(refreshed,1);
  assert.equal(ui.requests.some(r => r.operation === 'hybrid-run'), false);
});


test('starting unknown-scenario evidence preserves the draft without creating a case or job', async t => {
  const ui=setup(t,'slope-assessment.html','?slope_id=s1');
  await waitFor(()=>ui.find('#haCreateForm'));
  ui.set('[name=haEvidence][value=e1]',true);ui.set('[name=haRule][value=r1]',true);fillScope(ui);
  ui.set('#haCreateForm [name=scenario]','unknown');ui.set('#haCreateForm [name=reviewed]',true);
  ui.submit('#haCreateForm');
  await waitFor(()=>ui.find('#haNotice').textContent.includes('工况待核对'));
  assert.equal(ui.requests.some(r=>r.operation==='hybrid-create'||r.operation==='hybrid-run'),false);
  assert.equal(ui.find('#haCreateForm [name=scenario]').value,'unknown');
  assert.equal(ui.find('[name=haEvidence][value=e1]').checked,true);
});

test('规则库与研判页共用可核对的档案字段和编辑后的说明', async t => {
  const guided = {...calcRule,archive_guide:{parameters:['fs','fst'],slots:[{slot:'fs',name:'计算结果 Fs',codes:['stability.factor']}],
    fields:{'stability.factor':{label:'稳定性 / 计算系数',description:'不要混用要求值 <img src=x>'}}}};
  const serve = req => req.operation === 'entry' ? guided : req.operation === 'entries' ? {entries:[guided]} : undefined;
  const reading = setup(t, 'rules.html', '?rule_id=r2', serve);
  const choose = setup(t, 'slope-assessment.html', '?slope_id=s1', serve);
  for (const ui of [reading,choose]) {
    await waitFor(() => ui.find('.ha-archive-guide'));
    const panel = ui.find('.ha-archive-guide');
    assert.match(panel.textContent,/计算结果 Fs.*稳定性 \/ 计算系数/);
    assert.match(panel.textContent,/不要混用要求值/);
    assert.equal(panel.querySelector('img'),null);
  }
});

test('未绑定档案参数的通用表只支持独立试算，不用角度单位猜测为坡度', async t => {
  const generic = {...calcRule,method_id:'interval_score',title:'角度表',method_parameters:{unit:'deg'},
    archive_guide:{standalone_only:true,parameters:[],slots:[],fields:{}}};
  const serve = req => req.operation === 'entry' ? generic : req.operation === 'entries' ? {entries:[generic]} : undefined;
  const reading = setup(t,'rules.html','?rule_id=r2',serve);
  await waitFor(() => reading.find('#arDetail a[href*="interval_score"]'));
  assert.match(reading.find('#arDetail').textContent,/仅可独立试算/);
  assert.doesNotMatch(reading.find('#arDetail').textContent,/输入坡度试算/);
  const choose = setup(t,'slope-assessment.html','?slope_id=s1',serve);
  await waitFor(() => choose.find('[name=haRule]'));
  assert.equal(choose.find('[name=haRule]').disabled,true);
  assert.match(choose.find('#haRuleList').textContent,/仅可独立试算/);
});

test('多页引文和同值补证可从一个档案值打开，不额外勾选投票', async t => {
  const row = {...evidence,references:[{quote:evidence.quote,page:2},{quote:'同一来源第 3 页',page:3,pdf_url:evidence.pdf_url}],
    supporting_sources:[{source_hash:'newsource',document:'补充资料',references:[{physical_page:7,quote:'同值补证原话'}]}]};
  const ui = setup(t,'slope-assessment.html','?slope_id=s1',req =>
    req.operation === 'library-sources' ? {...sources,evidence:[row]} : undefined);
  await waitFor(() => ui.find('[name=haEvidence]'));
  assert.equal(ui.document.querySelectorAll('[name=haEvidence]').length,1);
  assert.match(ui.find('#haEvidenceList').textContent,/同一来源第 3 页/);
  assert.match(ui.find('#haEvidenceList').textContent,/同值补证原话/);
  assert.ok(ui.find('#haEvidenceList a[href*="newsource#page=7"]'));
  ui.set('#haEvidencePage','7');
  assert.equal(ui.find('#haEvidencePage').value,'7');
  ui.set('#haEvidenceSearch','同值补证原话');
  assert.equal(ui.find('#haEvidenceList article').hidden,false);
});

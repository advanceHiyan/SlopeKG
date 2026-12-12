const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {setTimeout: sleep} = require('node:timers/promises');
const {test} = require('node:test');
const {JSDOM, VirtualConsole} = require('jsdom');
const web = path.resolve(__dirname, '../../web');
const read = name => readFileSync(path.join(web, name), 'utf8');
const slope = {id:'usability-slope',name:'易用性合成边坡'};
const evidence = {evidence_id:'e1',source_hash:'hash',binding_id:'b1',identity_ready:true,admissible:true,
  label:'合成调查',document:'synthetic.pdf',field:'裂缝',value:'有',quote:'合成记录：可见裂缝',page:1,unit:'',issues:[]};
const sources = {slope,sources:[],evidence:[evidence],selection_version:'v1'};
const rule = {id:'r1',revision:1,title:'合成规则',kind:'qualitative',mode:'context',branch:'macro',
  source_status:'current',sources:[],limitations:[],condition_text:'合成条件',output_text:'合成输出'};
function caseData(results=[]) {
  return {case:{case_id:'usability-case',slope_id:slope.id,slope_name:slope.name,actor:'测试',reason:'合成测试',
    created_at:'2026-12-10T00:00:00Z',packet:{protocol_version:'slopekg.hybrid-evidence/2',
      scope:{time:{start:'2026-12-01',end:'2026-12-02'},scenario:{code:'natural'}},evidence:[evidence],rules:[rule],calculation_requests:[]}},
    results,reviews:[],stale_reasons:[]};
}
async function waitFor(fn) {
  for(let i=0;i<150;i++){if(fn())return;await sleep(10);}
  throw Error('未观察到所需界面状态');
}
function setup(t,{query='',slopes=[slope],results=[],job}={}) {
  const errors=[],requests=[],console=new VirtualConsole();
  console.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM(read('slope-assessment.html'),{url:'http://slopekg.test/web/slope-assessment.html'+query,runScripts:'outside-only',virtualConsole:console});
  const w=dom.window,d=w.document;
  w.HTMLElement.prototype.scrollIntoView=()=>{};
  w.fetch=async url=>{
    const u=new URL(url,w.location.href);requests.push(u.pathname);
    const data=u.pathname==='/api/slope-library'?{slopes}:
      u.pathname==='/api/rules/entries'?{entries:[rule]}:
      u.pathname.endsWith('/methods')?{methods:[]}:
      u.pathname.endsWith('/library-sources')?sources:
      u.pathname.endsWith('/hybrid-history')?{cases:[]}:
      u.pathname.endsWith('/hybrid-case')?caseData(results):
      u.pathname.endsWith('/hybrid-job')?job:null;
    if(data===null)throw Error('Unexpected request: '+u.pathname);
    return {ok:true,status:200,json:async()=>structuredClone(data)};
  };
  for(const name of ['api.js','rule-reading.js','evidence-scope.js','assessment-hybrid.js'])w.eval(read(name));
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  return {w,d,requests};
}

test('empty library shows a direct upload action beside the assessment selection',async t=>{
  const {d}=setup(t,{slopes:[]});
  await waitFor(()=>d.querySelector('#haSlope'));
  const area=d.querySelector('#hybridAssessment');
  const entry=[...area.querySelectorAll('a')].find(a=>a.getAttribute('href').includes('pdf-ingestion.html'));
  assert.ok(entry,'首次进入时应在主操作区给出上传识别入口');
  assert.match(area.textContent,/先上传|上传.*识别/);
});

test('save and start controls explain whether they call a model at the action location',async t=>{
  const {d}=setup(t,{query:'?slope_id='+slope.id});
  await waitFor(()=>d.querySelector('#haCreateForm'));
  const footer=d.querySelector('.ha-selection-footer');
  assert.match(footer.textContent,/调用模型/);
  assert.match(footer.textContent,/稍后|不调用模型/);
});

test('missing-evidence display translates program identifiers without changing the original explanation',async t=>{
  const original='Original observation_time and scenario explanation';
  const result={result_id:'r',status:'completed',created_at:'2026-12-10T00:00:00Z',calculations:[],
    assessment:{summary:original,judgments:[],support:[],counterevidence:[],missing:[{item:'评价时点与工况 (observation_time, scenario)'}]}};
  const {d}=setup(t,{query:'?hybrid_case=usability-case',results:[result]});
  await waitFor(()=>d.querySelector('#haResults .ha-notes'));
  const missing=d.querySelector('#haResults .ha-notes').textContent;
  assert.match(missing,/观测时间/);assert.match(missing,/评价工况/);
  assert.doesNotMatch(missing,/observation_time|scenario/);
  assert.ok(d.querySelector('.ha-result-summary').textContent.includes(original));
});

test('restoring a running task displays elapsed time from its server timestamp',async t=>{
  const job={job_id:'job1',case_id:'usability-case',status:'running',started_at:new Date(Date.now()-125000).toISOString()};
  const {d,requests}=setup(t,{query:'?hybrid_case=usability-case&hybrid_job=job1',job});
  await waitFor(()=>requests.some(p=>p.endsWith('/hybrid-job')));
  await sleep(20);
  const text=d.querySelector('#haJobProgress').textContent;
  assert.match(text,/已等待|已用时|已运行/);
  assert.match(text,/2\s*分|125\s*秒|02:05/);
  assert.doesNotMatch(text,/正在读取证据|正在核对规则|正在校验结果/,'后端未报告阶段时不能编造阶段');
});

test('the assessment header library entry preserves the same return context as supplement actions',async t=>{
  const {d}=setup(t,{query:'?hybrid_case=usability-case'});
  await waitFor(()=>d.querySelector('#haCase h2'));
  const target=new URL(d.querySelector('#haLibraryLink').href);
  assert.equal(target.searchParams.get('slope_id'),slope.id);
  assert.equal(target.searchParams.get('hybrid_case'),'usability-case',
    '通过主操作区的核对资料入口进入资料库也应保留原评价');
});

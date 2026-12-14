const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {setTimeout: sleep} = require('node:timers/promises');
const {test} = require('node:test');
const {JSDOM, VirtualConsole} = require('jsdom');
const read = name => readFileSync(path.resolve(__dirname, '../../web', name), 'utf8');
const slope = {id:'adversarial-slope',name:'合成边坡'};
const evidence = {evidence_id:'e1',source_hash:'hash',binding_id:'b1',identity_ready:true,admissible:true,
  label:'合成调查',document:'synthetic.pdf',field:'裂缝',value:'有',quote:'合成记录',page:1,issues:[]};
const rule = {id:'r1',revision:1,title:'合成规则',kind:'qualitative',mode:'context',branch:'macro',
  source_status:'current',sources:[],limitations:[],condition_text:'合成条件',output_text:'合成输出'};
const result = {result_id:'result1',status:'completed',created_at:'2026-12-10T00:00:00Z',calculations:[],
  assessment:{decision:'abstain',summary:'合成：证据不足',judgments:[],support:[],counterevidence:[],missing:[]}};
async function until(fn) {for(let i=0;i<200;i++){if(fn())return;await sleep(10);}throw Error('页面未达到预期状态');}
function setup(t,{scenario='natural',results=[],calculations=[],jobStatus='completed'}={}) {
  let finished=false;
  const calls=[],errors=[],vc=new VirtualConsole();vc.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM(read('slope-assessment.html'),{url:'http://test/web/slope-assessment.html?hybrid_case=case1',runScripts:'outside-only',virtualConsole:vc});
  const w=dom.window,d=w.document;w.HTMLElement.prototype.scrollIntoView=()=>{};
  w.fetch=async (url,opts={})=>{
    const u=new URL(url,w.location.href);const body=opts.body?JSON.parse(opts.body):null;calls.push({path:u.pathname,body});
    let data;
    if(u.pathname==='/api/slope-library')data={slopes:[slope]};
    else if(u.pathname==='/api/rules/entries')data={entries:[rule]};
    else if(u.pathname.endsWith('/methods'))data={methods:[]};
    else if(u.pathname.endsWith('/library-sources'))data={slope,sources:[],evidence:[evidence],selection_version:'v1'};
    else if(u.pathname.endsWith('/hybrid-history'))data={cases:[]};
    else if(u.pathname.endsWith('/hybrid-case'))data={case:{case_id:'case1',slope_id:slope.id,slope_name:slope.name,actor:'测试',reason:'合成测试',created_at:'2026-12-10T00:00:00Z',packet:{protocol_version:'slopekg.hybrid-evidence/2',scope:{time:{start:'2026-12-01',end:'2026-12-02'},scenario:{code:scenario}},evidence:[evidence],rules:[rule],calculation_requests:calculations}},results:finished?[result]:results,reviews:[],stale_reasons:[]};
    else if(u.pathname.endsWith('/hybrid-run'))data={job_id:'job1',case_id:'case1',status:'running'};
    else if(u.pathname.endsWith('/hybrid-job')){finished=true;data={job_id:'job1',case_id:'case1',status:jobStatus};}
    else if(u.pathname==='/api/deletions/catalog')data={pending:[],items:[{target:{kind:'assessment',id:'case1'},label:'合成边坡',url:'?hybrid_case=case1',category:'business',status:finished?jobStatus:'saved',result_summary:finished?'合成：证据不足':'尚无研判结果'}]};
    else throw Error('Unexpected request '+u.pathname);
    return {ok:true,status:200,json:async()=>structuredClone(data)};
  };
  for(const file of ['api.js','rule-reading.js','evidence-scope.js','record-actions.js','assessment-hybrid.js'])w.eval(read(file));
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  return {w,d,calls};
}
test('unknown saved scope rejects run and calculate-only without sending a job request',async t=>{
  const {d,calls}=setup(t,{scenario:'unknown',calculations:[{parameter_basis:'合成参数'}]});
  await until(()=>d.querySelector('[data-action="run"]'));
  for(const action of ['run','calculate-only']){
    d.querySelector(`[data-action="${action}"]`).click();await sleep(20);
    assert.equal(calls.filter(c=>c.path.endsWith('/hybrid-run')).length,0);
    assert.match(d.querySelector('#haCase').textContent,/工况待核对/);
    assert.equal(d.querySelector('[data-action="'+action+'"]').disabled,true);
  }
});
test('calculate-only sends its explicit mode and the frozen case identifier',async t=>{
  const {d,calls}=setup(t,{calculations:[{parameter_basis:'合成参数'}]});
  await until(()=>d.querySelector('[data-action="calculate-only"]'));
  d.querySelector('[data-action="calculate-only"]').click();
  await until(()=>calls.some(c=>c.path.endsWith('/hybrid-run')));
  assert.deepEqual(calls.find(c=>c.path.endsWith('/hybrid-run')).body,{case_id:'case1',calculate_only:true});
});
test('question sends the selected result and does not request calculation-only',async t=>{
  const {w,d,calls}=setup(t,{results:[result]});
  await until(()=>d.querySelector('.ha-question'));
  const form=d.querySelector('.ha-question');form.elements.question.value='缺少什么证据？';
  form.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
  await until(()=>calls.some(c=>c.path.endsWith('/hybrid-run')));
  assert.deepEqual(calls.find(c=>c.path.endsWith('/hybrid-run')).body,{case_id:'case1',result_id:'result1',question:'缺少什么证据？'});
});
for(const [jobStatus,label] of [['completed','已完成'],['failed','失败']])test(`an open assessment record list refreshes after ${jobStatus} without clearing selection`,async t=>{
  const {w,d,calls}=setup(t,{jobStatus});
  await until(()=>d.querySelector('[data-action="run"]')&&d.querySelector('.record-status'));
  assert.equal(d.querySelector('.record-status').textContent,'已保存');
  const search=d.querySelector('[data-record-search]');search.value='合成';search.dispatchEvent(new w.Event('input'));
  const initialCalls=calls.filter(c=>c.path==='/api/deletions/catalog').length;
  d.querySelector('[data-action="run"]').click();
  await until(()=>d.querySelector('.ha-result-summary'));
  await sleep(30);
  assert.equal(d.querySelector('.record-status').textContent,label,'主结果已完成时，同页已有记录不能仍显示已保存和无结果');
  assert.match(d.querySelector('[data-record-list]').textContent,/合成：证据不足/);
  assert.equal(d.querySelector('[data-record-search]').value,'合成');
  assert.equal(new URL(w.location.href).searchParams.get('hybrid_case'),'case1');
  assert.equal(new URL(w.location.href).searchParams.has('hybrid_job'),false);
  assert.equal(calls.filter(c=>c.path==='/api/deletions/catalog').length-initialCalls,2,'只在启动和终止各刷新一次');
});

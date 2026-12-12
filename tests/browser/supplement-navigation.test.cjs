const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const {JSDOM, VirtualConsole} = require('jsdom');
const web = path.resolve(__dirname, '../../web');
const tick = () => new Promise(resolve => setImmediate(resolve));
function setup(t, page, query, api) {
  const errors = [], console = new VirtualConsole();
  console.on('jsdomError', e => errors.push(e.message));
  const dom = new JSDOM(readFileSync(path.join(web,page),'utf8'), {url:'http://slopekg.test/web/'+page+query,runScripts:'outside-only',virtualConsole:console});
  const w=dom.window;
  w.HTMLElement.prototype.scrollIntoView=function(){};
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  w.eval(readFileSync(path.join(web,'api.js'),'utf8'));
  Object.assign(w.SlopeKGApi,api);
  w.SlopeKGNav={withReturn:x=>x};
  t.after(()=>dom.window.close());
  return {w,doc:w.document,errors,load:name=>w.eval(readFileSync(path.join(web,name),'utf8'))};
}
test('hybrid supplement clicks do not enter the legacy workbench while legacy dialogs remain usable',async t=>{
  const ui=setup(t,'slope-assessment.html','',{requestJson:async()=>({slopes:[]})});
  ui.load('slope-assessment.js');await tick();
  ui.doc.querySelector('#hybridAssessment').innerHTML='<button data-action="supplement">补充原文或现场证据</button>';
  ui.doc.querySelector('#hybridAssessment button').click();
  assert.deepEqual(ui.errors,[]);
  assert.equal(ui.doc.querySelector('#wsDialog').open,false);
  ui.doc.querySelector('#wsNewSlope').click();
  assert.equal(ui.doc.querySelector('#wsDialog').open,true);
  ui.doc.querySelector('#wsDialog [data-action="close-dialog"]').click();
  assert.equal(ui.doc.querySelector('#wsDialog').open,false);
});
async function library(t,caseResponse={case:{case_id:'c1',slope_id:'s1'}},query='?slope_id=s1&hybrid_case=c1') {
  const slopes=[{id:'s1',name:'原评价边坡'},{id:'s2',name:'其他边坡'}];
  const ui=setup(t,'slope-library.html',query,{getJson:async url=>{
    const u=new URL(url,'http://slopekg.test');
    if(u.pathname.endsWith('/hybrid-case')) {if(caseResponse instanceof Error)throw caseResponse;return caseResponse;}
    const id=u.searchParams.get('slope_id');
    if(u.pathname.endsWith('/attribute-dictionary'))return {compiled_contract:{fields:[]}};
    if(u.pathname.endsWith('/attributes'))return {slope_id:id,sources:[{binding_id:'b1'}],records:[],adopted_records:[],legacy:[]};
    return id?{slope:slopes.find(s=>s.id===id),sources:[],identity:{attributes:{},history:[]}}:{slopes,snapshots:[],unassigned:[]};
  }});
  ui.load('slope-attributes.js');
  ui.load('slope-library.js');await tick();await tick();return ui;
}
test('supplement library offers original assessment and a separate new-version route, including after refresh',async t=>{
  const ui=await library(t);
  const original=ui.doc.querySelector('[data-return-assessment]'), next=ui.doc.querySelector('[data-revise-assessment]');
  assert.ok(original);assert.ok(next);
  assert.equal(new URL(original.href).searchParams.get('hybrid_case'),'c1');
  assert.equal(new URL(original.href).searchParams.has('editing'),false);
  assert.equal(new URL(next.href).searchParams.get('editing'),'1');
  ui.doc.querySelector('[data-id="s2"]').click();await tick();
  assert.equal(new URL(ui.w.location.href).searchParams.has('hybrid_case'),false);
  assert.equal(new URL(ui.doc.querySelector('#assessmentContinuation a').href).searchParams.get('history'),'latest');
  for(const a of ui.doc.querySelectorAll('[data-batch-view]'))assert.equal(new URL(a.href).searchParams.has('hybrid_case'),false);
  assert.equal(ui.doc.querySelector('[data-return-assessment]'),null);
  assert.equal(ui.doc.querySelector('[data-revise-assessment]'),null);
  ui.doc.querySelector('[data-id="s1"]').click();await tick();
  assert.ok(ui.doc.querySelector('[data-return-assessment]'));
  assert.equal(new URL(ui.w.location.href).searchParams.get('hybrid_case'),'c1');
  const reopened=await library(t,undefined,new URL(ui.w.location.href).search);
  assert.equal(new URL(reopened.doc.querySelector('[data-return-assessment]').href).searchParams.get('hybrid_case'),'c1');
  assert.deepEqual(ui.errors,[]);
});
test('a missing or different-slope original case never creates misleading return links',async t=>{
  for(const response of [new Error('已删除'),{case:{case_id:'c1',slope_id:'s2'}},{case:{case_id:'different-case',slope_id:'s1'}}]){
    const ui=await library(t,response);
    assert.equal(ui.doc.querySelector('[data-return-assessment]'),null);
    assert.equal(ui.doc.querySelector('[data-revise-assessment]'),null);
    for(const a of ui.doc.querySelectorAll('[data-batch-view]'))assert.equal(new URL(a.href).searchParams.has('hybrid_case'),false);
    assert.match(ui.doc.querySelector('#detail').textContent,/原评价边坡/);
    assert.deepEqual(ui.errors,[]);
  }
});
test('a slow source assessment neither blocks the library nor restores an older slope or clears edits',async t=>{
  let finish;
  const pending=new Promise(resolve=>{finish=resolve;});
  const ui=await library(t,pending);
  assert.match(ui.doc.querySelector('#detail').textContent,/原评价边坡/);
  ui.doc.querySelector('[data-id="s2"]').click();await tick();
  const attributes=ui.doc.querySelector('#attributes');
  attributes.innerHTML='<textarea aria-label="未保存属性说明"></textarea>';
  const draft=attributes.querySelector('textarea');draft.value='刚写的未保存说明';
  finish({case:{case_id:'c1',slope_id:'s1'}});await tick();await tick();
  assert.match(ui.doc.querySelector('.library-detail-heading').textContent,/其他边坡/);
  assert.equal(new URL(ui.w.location.href).searchParams.get('slope_id'),'s2');
  assert.equal(ui.doc.querySelector('#attributes'),attributes);
  assert.equal(draft.value,'刚写的未保存说明');
  assert.equal(ui.doc.querySelector('[data-return-assessment]'),null);
  ui.doc.querySelector('[data-id="s1"]').click();await tick();
  assert.ok(ui.doc.querySelector('[data-return-assessment]'));
  assert.deepEqual(ui.errors,[]);
});
test('source navigation can finish on the current slope without remounting its attribute editor',async t=>{
  let finish;
  const ui=await library(t,new Promise(resolve=>{finish=resolve;}));
  const attributes=ui.doc.querySelector('#attributes');
  attributes.innerHTML='<input value="未保存内容">';
  const input=attributes.querySelector('input');input.value='正在核对';
  finish({case:{case_id:'c1',slope_id:'s1'}});await tick();
  assert.ok(ui.doc.querySelector('[data-return-assessment]'));
  assert.equal(ui.doc.querySelector('#attributes input'),input);
  assert.equal(input.value,'正在核对');
});
test('supplement and whole-table editing return to the verified original assessment without changing the batch API scope',async t=>{
  let finish;
  const ui=await library(t,new Promise(resolve=>{finish=resolve;}));
  const links=[...ui.doc.querySelectorAll('[data-batch-view]')];
  assert.equal(links.length,2);
  assert.match(ui.doc.querySelector('#assessmentContinuation').textContent,/正在核对来源评价/);
  for(const a of links)assert.equal(a.hasAttribute('href'),false);
  finish({case:{case_id:'c1',slope_id:'s1'}});await tick();
  for(const a of links){
    const search=new URL(a.href).search;
    assert.equal(new URL(a.href).searchParams.get('hybrid_case'),'c1');
    const calls=[];
    const batch=setup(t,'library-batch.html',search,{requestJson:async (url,opts)=>{
      calls.push([url,opts.method||'GET']);return {rows:[],name:'测试资料'};
    }});
    batch.load('library-batch.js');await tick();
    assert.deepEqual(calls,[['/api/slope-library/batch?slope_id=s1','GET']]);
    const back=new URL(batch.doc.querySelector('#return').href);
    assert.deepEqual(Object.fromEntries(back.searchParams),{slope_id:'s1',hybrid_case:'c1'});
    const reopened=await library(t,undefined,back.search);
    assert.equal(new URL(reopened.doc.querySelector('[data-return-assessment]').href).searchParams.get('hybrid_case'),'c1');
    assert.equal(new URL(reopened.doc.querySelector('[data-revise-assessment]').href).searchParams.get('editing'),'1');
    assert.deepEqual(batch.errors,[]);
  }
});
test('document batches never forward a slope-specific assessment',async t=>{
  const ui=setup(t,'library-batch.html','?snapshot_id=d1&slope_id=s1&hybrid_case=c1',
    {requestJson:async()=>({rows:[],name:'空表'})});
  ui.load('library-batch.js');await tick();
  assert.deepEqual(Object.fromEntries(new URL(ui.doc.querySelector('#return').href).searchParams),{snapshot_id:'d1'});
});

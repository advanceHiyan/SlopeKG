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
async function library(t,query='?slope_id=s1') {
  const slopes=[{id:'s1',name:'目标边坡'},{id:'s2',name:'其他边坡'}];
  const ui=setup(t,'slope-library.html',query,{getJson:async url=>{
    const u=new URL(url,'http://slopekg.test');
    const id=u.searchParams.get('slope_id');
    if(u.pathname.endsWith('/attribute-dictionary'))return {compiled_contract:{fields:[]}};
    if(u.pathname.endsWith('/attributes'))return {slope_id:id,sources:[{binding_id:'b1'}],records:[],adopted_records:[]};
    return id?{slope:slopes.find(s=>s.id===id),sources:[],identity:{attributes:{},history:[]}}:{slopes,snapshots:[],unassigned:[]};
  }});
  ui.load('slope-attributes.js');
  ui.load('slope-library.js');await tick();await tick();return ui;
}
test('切换边坡后，补资料只带入当前档案，刷新仍保留所选边坡',async t=>{
  const ui=await library(t);
  for(const id of ['s2','s1']){
    ui.doc.querySelector('[data-id="'+id+'"]').click();await tick();await tick();
    const target=new URL(ui.doc.querySelector('[data-supplement]').href);
    assert.equal(target.pathname,'/web/pdf-ingestion.html');
    assert.deepEqual(Object.fromEntries(target.searchParams),{new:'1',slope_id:id});
    const current=new URL(ui.w.location.href);
    assert.deepEqual(Object.fromEntries(current.searchParams),{slope_id:id});
    const reopened=await library(t,current.search);
    assert.equal(reopened.doc.querySelector('[data-supplement]').href,target.href);
    assert.deepEqual(reopened.errors,[]);
  }
  assert.deepEqual(ui.errors,[]);
});

test('supplement carries the selected slope through review and back to its archive',async t=>{
  const libraryUI=await library(t);
  const supplement=libraryUI.doc.querySelector('[data-supplement]');
  assert.ok(supplement);
  assert.deepEqual(Object.fromEntries(new URL(supplement.href).searchParams),{new:'1',slope_id:'s1'});
  const calls=[];
  const review=setup(t,'slope-review.html','?run=r1&slope_id=s1',{requestJson:async(url,opts)=>{
    calls.push([url,JSON.parse(JSON.stringify(opts.body))]);
    return {version:'fresh',documents:[{id:'d1',name:'现场'}],groups:[]};
  }});
  review.load('slope-review.js');await tick();
  assert.deepEqual(calls,[['/api/slope-library/form',{operation:'preview',run_id:'r1',route:'agent',slope_id:'s1'}]]);
  const back=new URL(review.doc.querySelector('#return').href);
  assert.deepEqual(Object.fromEntries(back.searchParams),{slope_id:'s1'});
  assert.equal(back.hash,'#attributes');
  const reopened=await library(t,back.search);
  assert.equal(reopened.doc.querySelector('[data-supplement]').href,supplement.href);
  assert.deepEqual(review.errors,[]);
});

test('review without a dossier returns to its source',async t=>{
  const ui=setup(t,'slope-review.html','?snapshot_id=d1',
    {requestJson:async()=>({version:'v',documents:[],groups:[]})});
  ui.load('slope-review.js');await tick();
  assert.deepEqual(Object.fromEntries(new URL(ui.doc.querySelector('#return').href).searchParams),{snapshot_id:'d1'});
});

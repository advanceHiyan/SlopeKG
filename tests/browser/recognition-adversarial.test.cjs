const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const path=require('node:path');
const {test}=require('node:test');
const {JSDOM,VirtualConsole}=require('jsdom');
const web=path.resolve(__dirname,'../../web');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function setup(t,html,query,read){
 const faults=[],vc=new VirtualConsole();vc.on('jsdomError',e=>faults.push(e.message));
 const dom=new JSDOM(readFileSync(path.join(web,html),'utf8'),{url:'http://slopekg.test/web/'+html+query,runScripts:'outside-only',virtualConsole:vc});
 const w=dom.window;
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
 w.HTMLDialogElement.prototype.close=function(){this.open=false;};
 w.eval(readFileSync(path.join(web,'api.js'),'utf8'));
 w.SlopeKGApi.getJson=read;w.SlopeKGNav={currentMethod:'basic',withReturn:x=>x};
 t.after(()=>{w.close();assert.deepEqual(faults,[]);});
 return {w,doc:w.document,load:name=>w.eval(readFileSync(path.join(web,name),'utf8'))};
}
test('missing execution job must not hide a persisted agent run or the actual occupying task',async t=>{
 const reads=[];
 const ui=setup(t,'pdf-ingestion.html','?run=kept&job=removed-job&tab=library',async url=>{
  reads.push(url);
  if(url.endsWith('/runs'))return {runs:[{run_id:'kept',title:'仍保留的任务',processing_status:'failed'}],latest_id:'kept'};
  if(url.endsWith('/latest'))return {id:'occupying',status:'running',stage:'parsing',options:{recognizer:'basic',input_pdfs:['new.pdf']}};
  if(url.endsWith('/removed-job'))throw Object.assign(Error('job missing'),{status:404});
  if(url.endsWith('/profiles'))return {profiles:[]};
  if(url.endsWith('/documents'))return {documents:[]};
  if(url.includes('/workspace?'))return {rows:[],pages:[],files:[],errors:[]};
  if(url.startsWith('/api/agent-recognition?'))return {run_id:'kept',processing_status:'failed',summary:{facts:0},documents:[{id:'d',name:'仍保留的原件.pdf'}],rows:[],count:0,errors:[],can_resume:true};
  throw Error('Unexpected '+url);
 });
 ui.load('agent-recognition.js');await tick();await tick();
 assert.equal(reads.some(x=>x.startsWith('/api/agent-recognition?')),true,'persisted run is still readable even when its job receipt is gone');
 assert.match(ui.doc.querySelector('#composerBusy').textContent,/new.pdf/);
 assert.match(ui.doc.querySelector('#feed').textContent,/0 条识别值/);
 assert.equal(new URL(ui.w.location.href).searchParams.get('run'),'kept');
 assert.equal(new URL(ui.w.location.href).searchParams.has('job'),false);
 assert.match(ui.doc.querySelector('#error').textContent,/执行记录已不可用/);
});
test('agent updates global occupancy before a pinned-job network failure and preserves the pin for retry',async t=>{
 const ui=setup(t,'pdf-ingestion.html','?run=kept&job=temporarily-unreadable',async url=>{
  if(url.endsWith('/runs'))return {runs:[{run_id:'kept',title:'保留任务',processing_status:'completed'}],latest_id:'kept'};
  if(url.endsWith('/latest'))return {id:'occupying',status:'running',stage:'parsing',options:{recognizer:'basic',input_pdfs:['占用资料.pdf']}};
  if(url.endsWith('/temporarily-unreadable'))throw Error('网络暂时中断');
  if(url.endsWith('/profiles'))return {profiles:[]};
  if(url.endsWith('/documents'))return {documents:[]};
  throw Error('Unexpected '+url);
 });
 ui.load('agent-recognition.js');await tick();await tick();
 const hint=ui.doc.querySelector('#composerBusy');
 assert.equal(hint.hidden,false);
 assert.match(hint.textContent,/占用资料.pdf.*逐页解析/);
 assert.equal(ui.doc.querySelector('#instruction').disabled,true);
 assert.equal(new URL(ui.w.location.href).searchParams.get('job'),'temporarily-unreadable');
 assert.equal(new URL(ui.w.location.href).searchParams.get('run'),'kept');
 assert.match(ui.doc.querySelector('#error').textContent,/网络暂时中断/);
});
test('missing job without a run never falls back to an unrelated latest run',async t=>{
 const reads=[];
 const ui=setup(t,'pdf-ingestion.html','?job=missing',async url=>{
  reads.push(url);
  if(url.endsWith('/runs'))return {runs:[{run_id:'unrelated',title:'其他任务',processing_status:'completed'}],latest_id:'unrelated'};
  if(url.endsWith('/latest'))return {status:'none'};
  if(url.endsWith('/missing'))throw Object.assign(Error('not found'),{status:404});
  if(url.endsWith('/profiles'))return {profiles:[]};
  if(url.endsWith('/documents'))return {documents:[]};
  throw Error('Unexpected '+url);
 });
 ui.load('agent-recognition.js');await tick();await tick();
 assert.equal(reads.some(x=>x.startsWith('/api/agent-recognition?')),false);
 assert.equal(new URL(ui.w.location.href).searchParams.has('run'),false);
 assert.match(ui.doc.querySelector('#error').textContent,/执行记录已不可用.*历史列表/);
 ui.doc.querySelector('#refresh').click();await tick();await tick();
 assert.equal(reads.some(x=>x.startsWith('/api/agent-recognition?')),false);
});
test('mismatched pinned route still reports the live global occupancy to action controls',async t=>{
 const busy=[];
 const ui=setup(t,'basic-recognition.html','?job=agent-job',async url=>{
  if(url.endsWith('/latest')||url.endsWith('/agent-job'))return {id:'agent-job',status:'running',stage:'agent_reading',options:{recognizer:'agent'}};
  throw Error('Unexpected '+url);
 });
 ui.w.addEventListener('pipeline:busy',e=>busy.push(e.detail));
 ui.load('recognition-job.js');ui.load('basic-recognition.js');await tick();await tick();
 assert.match(ui.doc.querySelector('#jobMessage').textContent,/不是本识别路线/);
 assert.equal(busy.at(-1),true);
 assert.equal(ui.doc.querySelector('#rerunBtn').disabled,true);
});

const assert = require('node:assert/strict');
const {readFileSync, existsSync, readdirSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const {JSDOM, VirtualConsole} = require('jsdom');
const web = path.resolve(__dirname, '../../web');
const tick = () => new Promise(resolve => setImmediate(resolve));
function page(t, file, api, query = '') {
  const errors = [], console = new VirtualConsole(); console.on('jsdomError', e => errors.push(e.message));
  const dom = new JSDOM(readFileSync(path.join(web, file), 'utf8'), {url:'http://slopekg.test/web/' + file + query, runScripts:'outside-only', virtualConsole:console});
  const w = dom.window;
  w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event('close')); };
  w.HTMLElement.prototype.scrollIntoView = function () {};
  w.eval(readFileSync(path.join(web,'api.js'),'utf8'));
  Object.assign(w.SlopeKGApi, api);
  t.after(() => {dom.window.close(); assert.deepEqual(errors, []);});
  return {w, doc:w.document, load:name=>w.eval(readFileSync(path.join(web,name),'utf8'))};
}

test('new task paints immediately and task history does not wait for the job request', async t => {
  const never=new Promise(()=>{});
  const p=page(t,'pdf-ingestion.html',{getJson:url=>url.endsWith('/runs')?
    Promise.resolve({runs:[{run_id:'kept',title:'保留资料.pdf',processing_status:'completed'}]}):never},'?new=1');
  p.w.SlopeKGNav={withReturn:x=>x};p.load('agent-recognition.js');
  assert.match(p.doc.querySelector('#feed').textContent,/选择资料，开始识别/);
  await tick();
  assert.match(p.doc.querySelector('#history').textContent,/保留资料.pdf/);
});

test('shared reads time out through body parsing; writes are not retried',async t=>{
  const p=page(t,'basic-recognition.html',{});let calls=0;
  p.w.fetch=async(_url,{signal})=>{calls++;return {ok:true,json:()=>new Promise((resolve,reject)=>signal.addEventListener('abort',()=>reject(new p.w.DOMException('aborted','AbortError'))))};};
  await assert.rejects(p.w.SlopeKGApi.requestJson('/api/test',{timeoutMs:5}),/读取超时/);
  assert.equal(calls,1);
  const controller=new p.w.AbortController();
  const request=p.w.SlopeKGApi.requestJson('/api/test',{method:'POST',body:{},signal:controller.signal});
  await tick();controller.abort();await assert.rejects(request,/aborted/);
  assert.equal(calls,2);
});

test('late progress cannot replace a newly started task',async t=>{
  let finish;
  const p=page(t,'basic-recognition.html',{getJson:()=>new Promise(resolve=>finish=resolve)});
  p.w.SlopeKGNav={currentMethod:'basic'};p.load('recognition-job.js');
  p.w.dispatchEvent(new p.w.CustomEvent('pipeline:job',{detail:{id:'new',status:'running',message:'新任务正在处理',options:{recognizer:'basic'}}}));
  finish({id:'old',status:'completed',message:'旧任务已完成',options:{recognizer:'basic'}});await tick();
  assert.equal(p.doc.querySelector('#jobMessage').textContent,'新任务正在处理');
  assert.match(p.doc.querySelector('#jobDetails').textContent,/new/);
  p.w.SlopeKGJob.render({status:'none'});
  assert.equal(p.doc.querySelector('#jobStatus').textContent,'暂无任务');
  assert.equal(p.doc.querySelector('#jobDetails').textContent,'');
});

test('other recognition routes refresh after deletion without navigating away',async t=>{
  const target={kind:'task',route:'basic',id:'basic-test'};let refreshes=0;
  const p=page(t,'basic-recognition.html',{getJson:async()=>({items:[{target,label:'基读样例',status:'completed'}],pending:[]})},'?record_kind=task&record_route=basic&record_id=basic-test');
  p.doc.querySelector('#refreshBtn').addEventListener('click',()=>refreshes++);
  p.load('record-actions.js');await tick();
  const event=new p.w.CustomEvent('record-deleted',{detail:target,cancelable:true});p.doc.dispatchEvent(event);
  assert.equal(event.defaultPrevented,true);assert.equal(refreshes,1);
  assert.equal(new URL(p.w.location.href).searchParams.has('record_id'),false);
  assert.equal(p.doc.querySelector('[data-delete-index]'),null);
});

test('document polling coalesces refreshes and labels another route correctly',async t=>{
  const pending=[];let reads=0;
  const p=page(t,'document-recognition.html',{getJson:async url=>{
    if(url.endsWith('/latest')){reads++;return new Promise(resolve=>pending.push(resolve));}
    if(url.endsWith('/profiles'))return {profiles:[]};
    if(url.endsWith('/documents'))return {documents:[]};
    return {documents:[],rows:[],count:0,summary:{}};
  }});
  p.load('document-recognition.js');await tick();
  p.doc.querySelector('#refresh').click();p.doc.querySelector('#refresh').click();
  assert.equal(reads,1);
  pending.shift()({status:'running',options:{recognizer:'agent'},message:'智能识别步骤'});await tick();
  assert.equal(reads,2);
  pending.shift()({status:'running',options:{recognizer:'agent'},message:'智能识别步骤'});await tick();
  assert.equal(p.doc.querySelector('#job').textContent,'其他识别任务正在运行');
  assert.doesNotMatch(p.doc.querySelector('#job').textContent,/智能识别步骤/);
});

test('library deletion clears late detail responses and preserves the search and filter',async t=>{
  let detail,stalled=false;
  const source={id:'snap',name:'样例资料.pdf',stage:'draft',facts:1,label:'草稿'};
  const p=page(t,'slope-library.html',{getJson:url=>{
    if(url.includes('snapshot_id='))return new Promise(resolve=>detail=resolve);
    if(stalled)return new Promise(()=>{});
    return Promise.resolve({slopes:[],snapshots:[source],unassigned:[],receipts:[]});
  }},'?snapshot_id=snap');
  p.w.SlopeKGNav={withReturn:x=>x};p.load('slope-library.js');await tick();
  p.doc.querySelector('#search').value='样例';stalled=true;
  const event=new p.w.CustomEvent('record-deleted',{detail:{kind:'source',id:'snap'},cancelable:true});
  p.doc.dispatchEvent(event);
  assert.equal(event.defaultPrevented,true);
  assert.equal(p.doc.querySelector('#search').value,'样例');
  assert.equal(p.doc.querySelector('#filter').value,'documents');
  assert.equal(p.doc.querySelector('[data-id="snap"]'),null);
  detail({document:source,sources:[],legacy_fields:[]});await tick();
  assert.match(p.doc.querySelector('#detail').textContent,/已删除/);
  assert.equal(new URL(p.w.location.href).searchParams.has('snapshot_id'),false);
});

test('bulk slope deletion freezes the filtered selection and refreshes in place',async t=>{
  let slopes=[{id:'a',name:'G209 A'},{id:'b',name:'G209 B'},{id:'c',name:'G351 C'}],submitted;
  const p=page(t,'slope-library.html',{
    getJson:async url=>url.includes('slope_id=')?{slope:slopes[0],sources:[],legacy_fields:[]}:{slopes,unassigned:[],snapshots:[],receipts:[]},
    requestJson:async (url,options)=>{
      if(url.endsWith('/preview'))return {label:'所选 2 处边坡',message:'范围',blockers:[],paths:[],effects:[],allowed:true,revision:'r',selection:slopes.slice(0,2)};
      submitted=options.body.target;slopes=slopes.filter(s=>!JSON.parse(submitted.id).includes(s.id));return {status:'complete'};
    }
  });
  p.load('deletion.js');p.load('slope-library.js');await tick();await tick();
  const search=p.doc.querySelector('#search');search.value='G209';search.dispatchEvent(new p.w.Event('input'));
  p.doc.querySelector('#deleteVisibleSlopes').click();await tick();
  assert.match(p.doc.querySelector('dialog.record-dialog').textContent,/边坡范围（2 处）/);
  p.doc.querySelector('[data-confirm]').click();await tick();await tick();
  assert.equal(submitted.kind,'slope_batch');assert.deepEqual(JSON.parse(submitted.id),['a','b']);
  assert.equal(p.doc.querySelector('dialog.record-dialog').open,false);assert.equal(search.value,'G209');
  assert.equal(p.doc.querySelector('#deleteVisibleSlopes').disabled,true);
  assert.match(p.doc.querySelector('#detail').textContent,/已删除/);
  assert.equal(new URL(p.w.location.href).searchParams.has('slope_id'),false);
  search.value='';search.dispatchEvent(new p.w.Event('input'));
  assert.match(p.doc.querySelector('#rows').textContent,/G351 C/);
});

test('deleted assessment stays absent when an older catalog request returns',async t=>{
  let finish,second=false;
  const target={kind:'assessment',id:'remove-me',route:'assessment-debug/assessment.sqlite|assessment_case'};
  const item={target,label:'样例评估',category:'debug',url:'#',status:'已完成'};
  const p=page(t,'slope-assessment.html',{getJson:()=>second?new Promise(resolve=>finish=resolve):Promise.resolve({items:[item],pending:[]})});
  p.load('record-actions.js');await tick();
  const select=p.doc.querySelector('[data-record-filter]');select.value='debug';select.dispatchEvent(new p.w.Event('change'));
  const search=p.doc.querySelector('[data-record-search]');search.value='样例';search.dispatchEvent(new p.w.Event('input'));
  second=true;p.doc.dispatchEvent(new p.w.CustomEvent('records-changed'));
  const event=new p.w.CustomEvent('record-deleted',{detail:target,cancelable:true});p.doc.dispatchEvent(event);
  assert.equal(event.defaultPrevented,true);
  finish({items:[item],pending:[]});await tick();
  assert.equal(p.doc.querySelector('[data-delete-index]'),null);
  assert.equal(search.value,'样例');assert.equal(select.value,'debug');
});

for(const entry of ['#nextLibrary','[data-store]'])test('agent library entry submits once and exposes retry: '+entry,async t=>{
  let rejectWrite;const requests=[];
  const p=page(t,'pdf-ingestion.html',{
    getJson:async url=>{
      if(url.endsWith('/runs'))return {runs:[],latest_id:'current'};
      if(url.endsWith('/latest'))return {status:'none'};
      if(url.includes('/profiles'))return {profiles:[]};
      if(url.includes('/documents'))return {documents:[]};
      if(url.includes('/workspace?'))return {rows:[],pages:[],files:[]};
      return {run_id:'current',processing_status:'completed',documents:[{id:'doc',name:'current.pdf'}],summary:{facts:1},rows:[],count:0};
    },
    requestJson:(url,options)=>{requests.push({url,...options});return new Promise((_resolve,reject)=>rejectWrite=reject);}
  },'?run=current&tab=library');
  p.w.SlopeKGNav={withReturn:x=>x};p.load('agent-recognition.js');await tick();await tick();
  p.doc.querySelector(entry).click();
  assert.equal(requests.length,1);
  assert.deepEqual(JSON.parse(JSON.stringify(requests[0].body)),{operation:'ingest',route:'agent',run:'current'});
  for(const b of p.doc.querySelectorAll('[data-store],#nextLibrary')){
    assert.equal(b.disabled,true);assert.match(b.textContent,/正在添加/);b.click();
  }
  assert.equal(requests.length,1);
  rejectWrite(Error('文件占用'));await tick();
  assert.equal(p.doc.querySelector('#error').hidden,false);
  assert.match(p.doc.querySelector('#error').textContent,/文件占用.*重试/);
  for(const b of p.doc.querySelectorAll('[data-store],#nextLibrary')){
    assert.equal(b.disabled,false);assert.match(b.textContent,/添加到资料库核对/);
  }
  p.doc.querySelector(entry).click();assert.equal(requests.length,2);
  rejectWrite(Error('仍被占用'));await tick();
});

for(const deleted of ['current','other'])test('agent deletion updates in place: '+deleted,async t=>{
  let stalled=false;
  const rows=['current','other'].map(run_id=>({run_id,title:run_id+'.pdf',processing_status:'completed'}));
  const p=page(t,'pdf-ingestion.html',{
    getJson:async url=>{
      if(stalled)return new Promise(()=>{});
      if(url.endsWith('/runs'))return {runs:rows,latest_id:'current'};
      if(url.endsWith('/latest'))return {status:'none'};
      if(url.includes('/profiles'))return {profiles:[]};
      if(url.includes('/documents'))return {documents:[]};
      if(url.includes('/workspace?'))return {rows:[],pages:[],files:[]};
      return {run_id:'current',processing_status:'completed',documents:[{id:'doc',name:'current.pdf'}],summary:{facts:1},rows:[],count:0};
    },
    requestJson:async url=>url.endsWith('/preview')?
      {label:'删除样例',message:'范围',blockers:[],paths:[],effects:[],allowed:true,revision:'v'}:{status:'complete'}
  },'?run=current&tab=library');
  p.w.SlopeKGNav={withReturn:x=>x};p.load('deletion.js');p.load('agent-recognition.js');
  await tick();await tick();
  assert.match(p.doc.querySelector('#taskTitle').textContent,/current/);
  stalled=true;
  await p.w.SlopeKGDeletion.open({kind:'task',route:'agent',id:deleted});
  p.doc.querySelector('[data-confirm]').click();await tick();
  assert.equal(p.doc.querySelector('[data-run="'+deleted+'"]'),null);
  assert.equal(p.doc.querySelector('dialog').open,false);
  if(deleted==='current'){
    assert.equal(p.w.location.search,'?new=1');
    assert.match(p.doc.querySelector('#feed').textContent,/选择资料，开始识别/);
  }else{
    assert.equal(new URL(p.w.location.href).searchParams.get('run'),'current');
    assert.match(p.doc.querySelector('#taskTitle').textContent,/current/);
  }
});

test('library lists recognized files together, shows partial execution separately, and links to attribute review', async t => {
  const draft={id:'snap',name:'partial.pdf',stage:'draft',label:'识别草稿 · 未核对',facts:2,recognition_status:'partial'};
  const requests=[];
  const p=page(t,'slope-library.html',{getJson:async url=>{
    requests.push(url);
    if(url.includes('snapshot_id='))return {slope:null,document:draft,sources:[{id:'b',label:'测试边坡',slope_id:'s1',identity_ready:true,versions:[],history:[]}],legacy_fields:[]};
    return {slopes:[],snapshots:[draft],unassigned:[],receipts:[]};
  }},'?review_binding=previous-object');
  p.w.SlopeKGNav={withReturn:x=>x};p.load('slope-library.js');await tick();await tick();
  assert.match(p.doc.querySelector('#counts').textContent,/1份识别资料/);
  assert.doesNotMatch(p.doc.querySelector('#counts').textContent,/入库/);
  assert.ok(requests.some(u=>u.includes('snapshot_id=snap')));
  assert.equal(new URL(p.w.location.href).searchParams.has('review_binding'),false);
  assert.match(p.doc.querySelector('#detail').textContent,/识别执行：部分完成/);
  const next=[...p.doc.querySelectorAll('#detail a')].find(a=>a.textContent.includes('核对属性'));
  assert.match(next.href,/slope_id=s1&review_binding=b/);
  assert.ok(p.doc.querySelector('#rows [data-delete-source="snap"]'));
});

for (const kind of ['source','slope']) test(kind+' deletion confirms only the selected record', async t => {
  const calls=[];
  const p=page(t,'basic-recognition.html',{requestJson:async (url,options)=>{
    calls.push({url,body:options.body});
    return url.endsWith('/preview') ? {label:'样例',paths:[],blockers:[],allowed:true,revision:'v',effects:['来源任务保留']} : {status:'complete'};
  }});
  p.load('deletion.js');await p.w.SlopeKGDeletion.open({kind,id:'selected'},()=>{});
  assert.deepEqual([...p.doc.querySelectorAll('dialog button')].map(b=>b.textContent),['取消','确认永久删除']);
  p.doc.querySelector('[data-confirm]').click();await tick();
  assert.equal(calls.length,2);
  assert.equal(calls[1].url,'/api/deletions');
  assert.equal(calls[1].body.target.kind,kind);
  assert.equal(calls[1].body.target.id,'selected');
});

test('every recognition route exposes its task list directly', () => {
  for(const route of ['basic','document','knowledge','visual']){
    const dom=new JSDOM(readFileSync(path.join(web,route+'-recognition.html'),'utf8'));
    const list=dom.window.document.querySelector('[data-record-route="'+route+'"]');
    assert.ok(list.open,route+' task list must be visible');dom.window.close();
  }
});

test('deleting an origin task from the library clears its remembered task page', async t => {
  let done=false;
  const p=page(t,'slope-library.html',{requestJson:async url=>url.endsWith('/preview')?
    {label:'task',paths:[],effects:[],blockers:[],allowed:true,revision:'v'}:{status:'complete'}});
  p.w.sessionStorage.setItem('slopekg-agent-context',JSON.stringify({url:'/web/pdf-ingestion.html?run=task1'}));
  p.w.sessionStorage.setItem('slopekg-agent-scroll:task1:results','100');
  p.load('deletion.js');await p.w.SlopeKGDeletion.open({kind:'task',route:'agent',id:'task1'},()=>{done=true;});
  p.doc.querySelector('[data-confirm]').click();await tick();
  assert.equal(done,true);assert.equal(p.w.sessionStorage.getItem('slopekg-agent-context'),null);
  assert.equal(p.w.sessionStorage.getItem('slopekg-agent-scroll:task1:results'),null);
});

test('confirmed attributes display the adopted version while edits remain separate', async t => {
  const source={kind:'field_observation',observer:'test',observed_at:'2026-12-07',original_description:'height 10 m'};
  const adopted={record_id:'r',revision:1,status:'adopted',field_code:'height',raw_value:10,unit:'m',source,issues:[]};
  const pending={...adopted,revision:2,status:'pending',raw_value:12,effective_revision:1,effective_record:adopted};
  const p=page(t,'slope-library.html',{getJson:async url=>url.includes('attribute-dictionary')?{compiled_contract:{fields:[{code:'height',label:'坡高'}]}}:{records:[pending],adopted_records:[adopted],sources:[],candidates:[],legacy:[]}});
  p.w.SlopeKGEvidenceScope={summary:()=>''};p.load('slope-attributes.js');
  const host=p.doc.querySelector('#detail');await p.w.SlopeKGAttributes.mount(host,{id:'s',name:'坡'});
  assert.equal(host.querySelector('[data-attribute-group="adopted"]').hidden,false);
  assert.match(host.querySelector('[data-attribute-group="adopted"]').textContent,/10 m/);
  assert.equal(host.querySelector('[data-attribute-group="records"]').hidden,true);
  host.querySelector('[data-latest-record]').click();
  assert.equal(host.querySelector('[data-attribute-group="records"]').hidden,false);
  assert.match(host.querySelector('[data-attribute-group="records"]').textContent,/12 m/);
  assert.match(host.querySelector('[data-attribute-group="records"]').textContent,/尚未替代已采用版本/);
});
test('candidate pagination preserves the chosen candidate and an unfinished edit', async t => {
  const candidates=Array.from({length:25},(_,i)=>({candidate_id:'c'+i,field_code:'height',field_label:'坡高 '+i,raw_value:i,unit:'m',identity_ready:true,source:{kind:'document_excerpt',binding_id:'b',physical_page:1,quote:'原文 '+i}}));
  const p=page(t,'slope-library.html',{getJson:async url=>url.includes('attribute-dictionary')?{compiled_contract:{fields:[{code:'height',label:'坡高',selectable:true}]}}:{records:[],sources:[{binding_id:'b',document:'sample.pdf',pdf_url:'/sample.pdf'}],candidates,legacy:[]}});
  p.w.SlopeKGEvidenceScope={summary:()=>'',editor:()=>''};p.load('slope-attributes.js');
  const host=p.doc.querySelector('#detail');await p.w.SlopeKGAttributes.mount(host,{id:'s',name:'坡'});
  host.querySelector('[data-attribute-tab="candidates"]').click();
  assert.equal(host.querySelectorAll('[data-use-candidate]').length,12);
  host.querySelector('[data-candidate-page="1"]').click();
  host.querySelector('[data-use-candidate="12"]').click();
  const draft=host.querySelector('[data-attribute-form]');
  assert.equal(draft.elements.raw_value.value,'12');draft.elements.reason.value='尚未提交的核对依据';
  host.querySelector('[data-candidate-page="2"]').click();
  assert.equal(host.querySelectorAll('[data-use-candidate]').length,1);
  assert.equal(host.querySelector('[data-attribute-form]'),draft);
  assert.equal(draft.elements.reason.value,'尚未提交的核对依据');
});

test('static page links and resources point to existing files', () => {
  for (const name of readdirSync(web).filter(n=>n.endsWith('.html') && !n.includes('.template.'))) {
    const html=readFileSync(path.join(web,name),'utf8');
    for (const match of html.matchAll(/(?:src|href)=["']\.\/([^"'#?]+)(?:[^"']*)["']/g))
      assert.ok(existsSync(path.join(web,match[1])), name + ' -> ' + match[1]);
  }
});

test('basic progress does not display another route and releases interrupted jobs', async t => {
  const p=page(t,'basic-recognition.html',{getJson:async url => url.includes('/jobs/')
    ? {id:'agent-job',options:{recognizer:'agent'},status:'failed',error:'另一任务错误'} : {}});
  p.load('navigation.js');p.load('recognition-job.js');p.load('basic-recognition.js');await tick();
  assert.equal(p.doc.querySelector('#jobStatus').textContent,'暂无任务');
  assert.equal(p.doc.querySelector('#jobError').hidden,true);
  p.w.dispatchEvent(new p.w.CustomEvent('pipeline:job',{detail:{id:'basic-job',status:'running',options:{recognizer:'basic'}}}));
  assert.equal(p.doc.querySelector('#rerunBtn').disabled,true);
  p.w.dispatchEvent(new p.w.CustomEvent('pipeline:job',{detail:{id:'basic-job',status:'interrupted',options:{recognizer:'basic'},error:'服务已退出'}}));
  assert.equal(p.doc.querySelector('#jobStatus').textContent,'已中断');
  assert.equal(p.doc.querySelector('#jobError').textContent,'服务已退出');
  assert.equal(p.doc.querySelector('#rerunBtn').disabled,false);
});
test('help floats outside page flow, supports keyboard and cleans removed dynamic content', async t => {
  const p=page(t,'basic-recognition.html',{}); p.load('navigation.js');
  assert.ok(p.doc.querySelector('h1 .context-help-trigger svg'));
  const section=p.doc.createElement('section');
  section.innerHTML='<h2>边坡属性</h2><p data-help="核对与采用">核对后可采用。</p><p role="alert">错误原因</p>';
  p.doc.querySelector('main').append(section); await tick();
  const button=section.querySelector('.context-help-trigger');
  const panel=p.doc.getElementById(button.getAttribute('aria-describedby'));
  assert.equal(button.getAttribute('aria-label'),'核对与采用');
  assert.equal(button.parentElement.parentElement.tagName,'H2');
  assert.equal(panel.parentElement,p.doc.body); assert.equal(panel.hidden,true);
  assert.equal(section.querySelector('[role=alert]').closest('.context-help'),null);
  button.click(); assert.equal(panel.hidden,false); assert.equal(button.getAttribute('aria-expanded'),'true');
  p.doc.dispatchEvent(new p.w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
  assert.equal(panel.hidden,true);assert.equal(button.getAttribute('aria-expanded'),'false');
  button.focus(); assert.equal(panel.hidden,false);
  p.doc.body.dispatchEvent(new p.w.Event('pointerdown',{bubbles:true})); assert.equal(panel.hidden,true);
  button.click(); section.remove(); await tick(); assert.equal(panel.isConnected,false);
});

test('help inside a modal stays in its accessible tree and closes with it', async t => {
  const p=page(t,'slope-library.html',{});p.load('navigation.js');
  const dialog=p.doc.createElement('dialog');dialog.innerHTML='<h2>编号</h2><p data-help="编号说明">填写编号所属单位。</p>';
  p.doc.body.append(dialog);dialog.showModal();await tick();
  const button=dialog.querySelector('.context-help-trigger');button.click();
  const panel=p.doc.getElementById(button.getAttribute('aria-describedby'));
  assert.equal(panel.parentElement,dialog);assert.equal(panel.hidden,false);
  dialog.close();assert.equal(panel.hidden,true);
});

test('task lists stay with their route and persisted cleanup can be retried there', async t => {
  const target={kind:'task',id:'failed-doc',route:'document'};let retried;
  const p=page(t,'document-recognition.html',{
    getJson:async()=>({items:[{target,label:'文档任务',status:'failed'},{target:{...target,route:'agent'},label:'其他任务',status:'completed'}],pending:[{id:'op-1',target,error:'文件被占用'}]}),
    requestJson:async (url,options)=>{retried=options.body;return {status:'complete'};}
  });
  p.load('deletion.js');p.load('record-actions.js');await tick();
  const list=p.doc.querySelector('[data-record-list]');
  assert.match(list.textContent,/文档任务/);assert.doesNotMatch(list.textContent,/其他任务/);
  list.querySelector('[data-retry-index]').click();
  assert.match(p.doc.querySelector('dialog').textContent,/文件被占用/);
  // Avoid navigation in the unit fixture; exercise the same resume operation.
  p.w.SlopeKGDeletion.resume({id:'op-1',target,error:'文件被占用'},()=>{});
  p.doc.querySelector('[data-retry]').click();await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(retried)),{operation_id:'op-1'});
});
test('blocked deletion exposes the owning page and never a destructive confirmation', async t => {
  const target={kind:'task',id:'stored',route:'agent'};
  const p=page(t,'pdf-ingestion.html',{requestJson:async()=>({label:'已入库任务',message:'有关联资料',blockers:[{label:'资料 A',url:'/web/slope-library.html?snapshot=s1'}],paths:[],effects:[],allowed:false})});
  p.load('deletion.js');await p.w.SlopeKGDeletion.open(target,()=>{});
  assert.equal(p.doc.querySelector('dialog [data-confirm]'),null);
  assert.equal(p.doc.querySelector('dialog a').getAttribute('href'),'/web/slope-library.html?snapshot=s1');
});
test('partial cleanup shows its actual error and retries by operation id', async t => {
  let count=0,done=false; const sent=[];
  const p=page(t,'pdf-ingestion.html',{requestJson:async(url,options)=>{
    sent.push(options.body);
    if(url.endsWith('/preview'))return {label:'测试任务',message:'清理范围',blockers:[],paths:['task/workspace'],effects:[],allowed:true,row_count:1,revision:'v1'};
    return ++count===1?{status:'pending',id:'op-2',message:'清理未完成',error:'文件被占用'}:{status:'complete'};
  }});
  p.load('deletion.js');await p.w.SlopeKGDeletion.open({kind:'task',id:'t',route:'agent'},()=>{done=true;});
  p.doc.querySelector('[data-confirm]').click();await tick();
  assert.match(p.doc.querySelector('[data-status]').textContent,/文件被占用/);assert.equal(done,false);
  p.doc.querySelector('[data-status] button').click();await tick();
  assert.equal(done,true);assert.deepEqual(JSON.parse(JSON.stringify(sent.at(-1))),{operation_id:'op-2'});
});

test('blocked reads offer named cleanup recovery without navigating to a removed page', async t => {
  const p=page(t,'slope-library.html',{});
  p.load('deletion.js');
  const operation={id:'op-recover',target:{kind:'task',id:'test-task',route:'agent'},label:'测试报告.pdf',
    reason:'任务文件无法删除，请重试。',error:'[WinError 5] C:\\private\\attachment',url:'/web/pdf-ingestion.html?run=test-task'};
  p.w.fetch=async()=>({ok:false,status:409,json:async()=>({error:'删除尚未完成',error_type:'cleanup_pending',pending_cleanup:[operation]})});
  await assert.rejects(p.w.SlopeKGApi.getJson('/api/slope-library'),/删除尚未完成/);
  const notice=p.doc.querySelector('#cleanupRecovery');
  assert.match(notice.textContent,/测试报告.pdf/);
  assert.equal(notice.querySelector('details').open,false);
  assert.match(notice.querySelector('details').textContent,/WinError 5/);
  assert.equal(notice.querySelector('a').getAttribute('href'),operation.url);
  notice.querySelector('[data-cleanup]').click();
  assert.match(p.doc.querySelector('.record-dialog').textContent,/测试报告.pdf/);
  let sent;
  p.w.SlopeKGApi.requestJson=async(url,options)=>{sent=options.body;return {status:'pending',...operation};};
  p.doc.querySelector('[data-retry]').click();await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(sent)),{operation_id:operation.id});
});

test('cancelled preview cannot overwrite a later deletion dialog', async t => {
  const pending=[];
  const p=page(t,'pdf-ingestion.html',{requestJson:(url,options)=>new Promise(resolve=>pending.push({resolve,options}))});
  p.load('deletion.js');
  const first=p.w.SlopeKGDeletion.open({kind:'task',id:'old',route:'agent'},()=>{});
  p.doc.querySelector('[data-cancel]').click();
  assert.equal(pending[0].options.signal.aborted,true);
  const next=p.w.SlopeKGDeletion.open({kind:'task',id:'new',route:'agent'},()=>{});
  const plan=label=>({label,message:'删除范围',blockers:[],paths:[],effects:[],allowed:true,revision:label});
  pending[1].resolve(plan('新任务'));await next;
  pending[0].resolve(plan('旧任务'));await first;
  assert.match(p.doc.querySelector('.record-dialog').textContent,/新任务/);
  assert.doesNotMatch(p.doc.querySelector('.record-dialog').textContent,/旧任务/);
});

test('record refreshes coalesce while loading and refresh again after data changes', async t => {
  const pending=[];
  const p=page(t,'document-recognition.html',{getJson:()=>new Promise(resolve=>pending.push(resolve))});
  p.load('record-actions.js');
  p.doc.querySelector('#refresh').click();p.doc.querySelector('#refresh').click();
  assert.equal(pending.length,1);
  p.doc.dispatchEvent(new p.w.Event('records-changed'));
  pending[0]({items:[],pending:[]});await tick();
  assert.equal(pending.length,2);
  pending[1]({items:[],pending:[]});await tick();
});

test('assessment records separate debug history and keep actions tied to filtered rows', async t => {
  let deleted;
  const items=[{target:{kind:'assessment',id:'real'},label:'实际边坡',category:'business',status:'尚未评估',url:'/real'},
    ...Array.from({length:12},(_,i)=>({target:{kind:'assessment',id:'debug'+i},label:'调试边坡 '+i,category:'debug',status:'缺少依据，尚未定级',period:'2026-11-03',created_at:'2026-11-07T05:35:28Z',source_names:['巡查.pdf'],url:'/case'+i}))];
  const p=page(t,'slope-assessment.html',{getJson:async()=>({items,pending:[]})});
  p.w.SlopeKGDeletion={open:t=>deleted=t};p.load('record-actions.js');await tick();
  const list=p.doc.querySelector('[data-record-list]'),filter=p.doc.querySelector('[data-record-filter]');
  assert.match(list.textContent,/实际边坡/);assert.doesNotMatch(list.textContent,/调试边坡/);
  filter.value='debug';filter.dispatchEvent(new p.w.Event('change'));
  assert.equal(list.querySelectorAll('article').length,10);
  list.querySelector('[data-record-page="1"]').click();assert.equal(list.querySelectorAll('article').length,2);
  list.querySelector('[data-delete-index="0"]').click();assert.equal(deleted.id,'debug10');
  const search=p.doc.querySelector('[data-record-search]');search.value='调试边坡 3';search.dispatchEvent(new p.w.Event('input'));
  assert.equal(list.querySelectorAll('article').length,1);assert.match(list.textContent,/资料时期：2026-11-03/);
  assert.equal(list.querySelector('.record-buttons a').getAttribute('href'),'/case3');
});

test('a located source is never mislabeled as a historical adopted record', async t => {
  const p=page(t,'slope-library.html',{getJson:async()=>({items:[{target:{kind:'source',id:'s'},label:'报告.pdf',status:'已关联边坡'}],pending:[]})},'?record_kind=source&record_id=s');
  p.load('record-actions.js');await tick();
  const host=p.doc.querySelector('[data-record-kinds]');
  assert.equal(host.hidden,true);assert.doesNotMatch(host.textContent,/报告.pdf/);
});

test('a deep-linked older assessment opens its category and page', async t => {
  const items=Array.from({length:21},(_,i)=>({target:{kind:'assessment',id:'d'+i},label:'边坡 '+i,category:'debug',status:'尚未评估',url:'/case'+i}));
  const p=page(t,'slope-assessment.html',{getJson:async()=>({items,pending:[]})},'?record_kind=assessment&record_id=d20');
  p.load('record-actions.js');await tick();
  assert.equal(p.doc.querySelector('[data-record-filter]').value,'debug');
  assert.match(p.doc.querySelector('.record-selected').textContent,/边坡 20/);
});


test('source navigation keeps all slopes visible after saving one and restores the chosen slope', async t=>{
  let linked=false;
  const cases=Array.from({length:8},(_,i)=>({id:'b'+i,label:'边坡 '+(i+1),member_ids:['b'+i],adopted_fields:0}));
  const source=()=>({id:'snap',name:'eight.pdf',facts:8,slope_groups:cases.map((c,i)=>({...c,slope_id:i===0&&linked?'s1':null}))});
  const sources=()=>cases.map((c,i)=>({id:c.id,label:c.label,slope_id:i===0&&linked?'s1':null,identity_ready:linked&&i===0,versions:[],history:[]}));
  const p=page(t,'slope-library.html',{getJson:async url=>{
    if(url.includes('/identity?'))return {binding:{revision:0},source:{attributes:{route_code:'G347'},conflicts:[]},candidates:[],related:[]};
    if(url.includes('snapshot_id='))return {document:source(),sources:sources(),legacy_fields:[]};
    return {slopes:linked?[{id:'s1',name:'边坡 1'}]:[],snapshots:[source()],unassigned:[],receipts:[]};
  },requestJson:async()=>{linked=true;return {slope:{id:'s1'}};}},'?snapshot_id=snap&case=b0');
  p.w.SlopeKGNav={withReturn:x=>x};p.load('slope-library.js');await tick();await tick();
  assert.equal(p.doc.querySelector('#caseSelect').options.length,8);
  assert.match(p.doc.querySelector('.document-progress').textContent,/待建档 8 处/);
  p.doc.querySelector('[data-bind="0"]').click();await tick();
  p.doc.querySelector('#bindTarget').value='__new';p.doc.querySelector('#bindTarget').dispatchEvent(new p.w.Event('change'));await tick();
  p.doc.querySelector('#bindForm').dispatchEvent(new p.w.Event('submit',{cancelable:true}));await tick();await tick();
  assert.equal(new URL(p.w.location.href).searchParams.get('snapshot_id'),'snap');
  assert.match(p.doc.querySelector('.document-progress').textContent,/已建档 1 处 · 待建档 7 处/);
  assert.match(p.doc.querySelector('.case-status').textContent,/已建档 · 属性待核对/);
  p.doc.querySelector('[data-case="b1"]').click();
  assert.equal(p.doc.querySelector('#caseSelect').value,'b1');
  assert.equal(new URL(p.w.location.href).searchParams.get('case'),'b1');
  assert.match(p.doc.querySelector('.case-status').textContent,/待建档/);
  p.doc.querySelector('#caseSelect').value='b7';p.doc.querySelector('#caseSelect').dispatchEvent(new p.w.Event('change',{bubbles:true}));
  assert.match(p.doc.querySelector('.case-navigation').textContent,/第 8 \/ 8 处/);
  assert.equal([...p.doc.querySelectorAll('[data-case]')].at(-1).disabled,true);
});

test('attribute names retain their hierarchy and selectable fields are grouped',async t=>{
  const fields=[{code:'slope.height.value',label:'数值',label_path:'坡体 / 坡高 / 数值',section_label:'坡体',selectable:true},{code:'rock.height.value',label:'数值',label_path:'危岩 / 高度 / 数值',section_label:'危岩',selectable:true}];
  const candidates=fields.map((f,i)=>({field_code:f.code,candidate_id:'c'+i,raw_value:10+i,unit:'m',identity_ready:true,source:{binding_id:'b',physical_page:1,quote:'原文'}}));
  const p=page(t,'slope-library.html',{getJson:async url=>url.includes('attribute-dictionary')?{compiled_contract:{fields}}:{records:[],adopted_records:[],sources:[{binding_id:'b'}],candidates,legacy:[]}},'?review_binding=b');
  p.w.SlopeKGEvidenceScope={summary:()=>'',editor:()=>''};p.load('slope-attributes.js');
  const host=p.doc.querySelector('#detail');await p.w.SlopeKGAttributes.mount(host,{id:'s'});
  assert.deepEqual([...host.querySelectorAll('.attribute-section>h4')].map(n=>n.textContent),['坡体 （1 项）','危岩 （1 项）']);
  assert.match(host.textContent,/坡体 \/ 坡高 \/ 数值/);assert.match(host.textContent,/危岩 \/ 高度 \/ 数值/);
  host.querySelector('[data-use-candidate="1"]').click();
  assert.equal(host.querySelector('[name=field_code]').value,'rock.height.value');
  assert.equal(host.querySelectorAll('[name=field_code] optgroup').length,2);
});

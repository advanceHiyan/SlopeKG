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

function agentReviewPage(t,query,requests,receipt){
  const runs=['current','other'].map(run_id=>({run_id,title:run_id+'.pdf',processing_status:'completed'}));
  return page(t,'pdf-ingestion.html',{
    getJson:async url=>{
      if(url.endsWith('/runs'))return {runs,latest_id:'other'};
      if(url.endsWith('/latest'))return {status:'none'};
      if(url.includes('/profiles'))return {profiles:[]};
      if(url.includes('/documents'))return {documents:[]};
      if(url.includes('/workspace?'))return {rows:[],pages:[],files:[]};
      const run_id=new URL(url,'http://slopekg.test').searchParams.get('run');
      return {run_id,processing_status:'completed',documents:[{id:'doc',name:run_id+'.pdf'}],
        summary:{facts:1,filled:1},rows:[],count:0,slope_library:run_id==='current'?receipt:null};
    },
    requestJson:(url,options)=>{requests.push({url,...options});throw Error('识别页不能另发入库请求');}
  },query);
}

for(const tab of ['results','library'])test('agent opens one review and retries preview without adopting: '+tab,async t=>{
  const requests=[],query='?run=current&tab='+tab+'&document=doc&slope_id=s1';
  const p=agentReviewPage(t,tab==='results'?query:'',requests);
  if(tab==='library')p.w.sessionStorage.setItem('slopekg-agent-context',JSON.stringify({url:'/web/pdf-ingestion.html'+query}));
  p.load('navigation.js');
  const withReturn=p.w.SlopeKGNav.withReturn;
  let target;
  // jsdom cannot leave the page. Intercept only the button's navigation, after the real return URL is built.
  if(tab==='results')p.w.SlopeKGNav.withReturn=(url,from)=>{
    const href=withReturn(url,from);
    if(!href.startsWith('/web/slope-review.html?'))return href;
    target=href;return '#review';
  };
  p.load('agent-recognition.js');await tick();await tick();
  const entries=p.doc.querySelectorAll('#nextLibrary:not([hidden]),#feed a[href*="slope-review.html"]');
  assert.equal(entries.length,1);
  assert.match(entries[0].textContent,/对照/);
  assert.equal(p.doc.querySelector('[data-store]'),null);
  if(tab==='results'){
    target=null;entries[0].click();assert.equal(p.w.location.hash,'#review');
  }else{
    entries[0].addEventListener('click',e=>{e.preventDefault();target=e.currentTarget.href;},{once:true});
    entries[0].click();
  }
  assert.deepEqual(requests,[]);
  const url=new URL(target,p.w.location.href),back=new URL(url.searchParams.get('return_to'),url);
  assert.equal(url.pathname,'/web/slope-review.html');
  assert.equal(back.pathname,'/web/pdf-ingestion.html');
  for(const [key,v] of new URLSearchParams(query))assert.equal(back.searchParams.get(key),v);
  const pending=[];
  const review=page(t,'slope-review.html',{requestJson:(path,options)=>{
    requests.push({path,method:options.method,body:JSON.parse(JSON.stringify(options.body))});
    return new Promise((resolve,reject)=>pending.push({resolve,reject}));
  }},url.search);
  review.load('navigation.js');review.load('slope-review.js');await tick();
  const preview={path:'/api/slope-library/form',method:'POST',body:{operation:'preview',route:'agent',run_id:'current',document_id:'doc',slope_id:'s1'}};
  assert.deepEqual(requests,[preview]);
  assert.equal(review.doc.querySelector('#return').href,back.href);
  const retry=review.doc.querySelector('#retry');
  assert.equal(retry.hidden,true);
  assert.equal(review.doc.querySelector('#workspace').hidden,true);
  pending.shift().reject(Error('文件占用'));await tick();
  assert.match(review.doc.querySelector('#status').textContent,/文件占用/);
  assert.equal(retry.hidden,false);
  retry.click();retry.click();
  assert.deepEqual(requests,[preview,preview]);
  pending.shift().resolve({version:'v',documents:[{id:'snap',name:'current.pdf'}],groups:[{id:'g',name:'当前边坡',slope_id:'s1',
    rows:[{id:'r',field_code:'slope_height_m',label:'坡高',value:'约28m',state:'new'}]}]});
  await tick();
  assert.equal(review.doc.querySelector('#workspace').hidden,false);
  assert.match(review.doc.querySelector('#impact').textContent,/新增 1 项/);
  review.doc.querySelector('#review').click();
  assert.equal(review.doc.querySelector('#confirm').open,true);
  assert.equal(requests.length,2,'确认前不写入正式档案');
});

test('a restored result uses only its own saved source and switching runs drops the old dossier',async t=>{
  const writes=[],p=agentReviewPage(t,'',writes,{snapshots:[
    {id:'wrong',document_id:'unrelated',recognized_slopes:2},{id:'right',document_id:'doc',recognized_slopes:1,adopted_fields:2}
  ]});
  p.w.sessionStorage.setItem('slopekg-agent-context',JSON.stringify({url:'/web/pdf-ingestion.html?run=current&tab=library&document=doc&slope_id=s1'}));
  p.load('navigation.js');p.load('agent-recognition.js');await tick();await tick();
  const entry=()=>new URL(p.doc.querySelector('#feed a[href*="slope-review.html"]').href);
  assert.equal(entry().searchParams.get('snapshot_id'),'right');
  assert.equal(entry().searchParams.get('slope_id'),'s1');
  assert.equal(entry().searchParams.has('run'),false);
  assert.equal(p.doc.querySelector('#feed a[href*="snapshot_id=wrong"]'),null);
  p.doc.querySelector('[data-run="other"]').click();await tick();await tick();
  assert.equal(entry().searchParams.get('run'),'other');
  const back=new URL(entry().searchParams.get('return_to'),entry());
  assert.equal(back.searchParams.get('run'),'other');
  assert.equal(back.searchParams.get('document') || '','','返回任务不再筛选先前的资料');
  assert.equal(entry().searchParams.has('document'),false);
  for(const u of [entry(),back]) for(const key of ['snapshot_id','document_id','slope_id'])assert.equal(u.searchParams.has(key),false,key);
  assert.deepEqual(writes,[]);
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

test('停用的资料仍可查看原件，不再提供核对入口',async t=>{
  const source={id:'snap',name:'evidence.pdf',route:'agent',source_hash:'test',can_review:false};
  const p=page(t,'slope-library.html',{getJson:async url=>url.includes('snapshot_id=')?
    {document:source,sources:[]}:{slopes:[],snapshots:[source]}},'?snapshot_id=snap');
  p.load('navigation.js');p.load('slope-library.js');await tick();await tick();
  assert.match(p.doc.querySelector('#detail').textContent,/重新识别/);
  assert.ok(p.doc.querySelector('#detail [data-pdf]'));
  assert.equal(p.doc.querySelector('#detail [data-review]'),null);
});

test('partial recognition and adopted fields remain distinct, with one review and one dossier link',async t=>{
  const draft={id:'snap',name:'partial.pdf',route:'agent',run_id:'kept',recognition_status:'partial',facts:2,
    slopes:[{id:'s1',name:'测试边坡'}],adopted_fields:0,slope_groups:[{id:'b',label:'测试边坡',slope_id:'s1',adopted_fields:0}]};
  const requests=[];
  const p=page(t,'slope-library.html',{getJson:async url=>{
    requests.push(url);
    if(url.includes('snapshot_id='))return {document:draft,sources:[{id:'b',snapshot:null}]};
    return {slopes:[],snapshots:[draft]};
  }},'?review_binding=previous-object');
  p.load('navigation.js');p.load('slope-library.js');await tick();await tick();
  assert.match(p.doc.querySelector('#counts').textContent,/1 份资料/);
  assert.doesNotMatch(p.doc.querySelector('#counts').textContent,/入库/);
  assert.ok(requests.some(u=>u.includes('snapshot_id=snap')));
  assert.equal(new URL(p.w.location.href).searchParams.has('review_binding'),false);
  assert.match(p.doc.querySelector('#detail').textContent,/识别部分完成.*0 项已采用/);
  assert.match(p.doc.querySelector('#rows').textContent,/识别部分完成/);
  const review=p.doc.querySelectorAll('#detail [data-review]');
  assert.equal(review.length,1);
  assert.equal(new URL(review[0].href).pathname,'/web/slope-review.html');
  assert.equal(new URL(review[0].href).searchParams.get('snapshot_id'),'snap');
  assert.equal(p.doc.querySelectorAll('#detail [data-dossier]').length,1);
  const dossier=new URL(p.doc.querySelector('#detail [data-dossier]').href);
  assert.equal(dossier.pathname,'/web/slope-library.html');
  assert.equal(dossier.searchParams.get('slope_id'),'s1');
  assert.equal(dossier.searchParams.has('review_binding'),false);
  assert.ok(p.doc.querySelector('#detail [data-remove-kind="source"][data-remove-id="snap"]'));
  assert.ok(p.doc.querySelector('#detail a[href*="pdf-ingestion.html?run=kept"]'));
  assert.equal(p.doc.querySelector('[data-bind],#bindForm'),null);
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

test('basic and document keep their own task list', () => {
  for(const route of ['basic','document']){
    const dom=new JSDOM(readFileSync(path.join(web,route+'-recognition.html'),'utf8'));
    const list=dom.window.document.querySelector('[data-record-route="'+route+'"]');
    assert.ok(list.open,route+' task list must be visible');dom.window.close();
  }
});

test('retired tasks keep exact evidence links and route-scoped deletion even with matching IDs',async t=>{
  const rows=['knowledge','visual','agent'].map(route=>({
    target:{kind:'task',id:'job-same',route},label:route,status:route==='visual'?'failed':'completed',
    source_names:route==='visual'?[]:['资料.pdf'],url:'./pdf-ingestion.html'
  }));
  const calls=[];
  const p=page(t,'pdf-ingestion.html',{getJson:async()=>({items:rows}), requestJson:async (url,{body})=>{
    calls.push({url,body});
    return url.endsWith('/preview')?{label:'旧记录',paths:[],effects:['保留原件'],blockers:[],allowed:true,revision:'v'}:{status:'complete'};
  }},'?record_kind=task&record_route=knowledge&record_id=job-same');
  p.load('navigation.js');p.load('deletion.js');p.load('record-actions.js');await tick();
  const archived=p.doc.querySelector('[data-archived]');
  assert.ok(archived.open&&!archived.hidden);
  assert.ok(archived.closest('.workspace').classList.contains('show-tasks'));
  assert.equal(archived.querySelectorAll('.record-row').length,2);
  assert.equal(archived.querySelectorAll('a').length,1);
  const link=new URL(archived.querySelector('.record-selected a').href);
  assert.equal(link.pathname,'/web/recognition-debug.html');
  assert.equal(link.searchParams.get('route'),'knowledge');
  assert.equal(link.searchParams.get('run'),'job-same');
  assert.equal(link.searchParams.get('stage'),'facts');
  assert.equal(link.searchParams.get('return_to'),p.w.location.pathname+p.w.location.search);
  assert.match(archived.querySelector('.record-row:not(.record-selected)').textContent,/未生成识别资料/);
  assert.equal(p.doc.querySelectorAll('[data-record-route=agent] .record-selected').length,0);
  archived.querySelector('.record-selected [data-delete-index]').click();await tick();
  assert.equal(calls[0].url,'/api/deletions/preview');
  assert.equal(calls[0].body.target.route,'knowledge');
  assert.match(p.doc.querySelector('dialog[open]').textContent,/保留原件/);
  p.doc.querySelector('[data-confirm]').click();await tick();
  assert.equal(calls[1].url,'/api/deletions');assert.equal(calls[1].body.target.route,'knowledge');
  assert.equal(p.w.location.search,'');
  assert.equal(archived.querySelectorAll('.record-row').length,1);
  assert.equal(p.doc.querySelectorAll('[data-record-route=agent] .record-row').length,1);
});

test('retired intake bookmarks open their exact archived document, never submit a form preview',async t=>{
  for(const [file,script] of [['slope-library.html','slope-library.js'],['slope-review.html','slope-review.js']]){
    const posts=[];
    const p=page(t,file,{getJson:async()=>({slopes:[],snapshots:[]}),requestJson:async(url,opts)=>{posts.push({url,opts});}},
      '?route=visual&run=job-archived&document_id=doc-old');
    p.load('navigation.js');p.load(script);await tick();
    const a=p.doc.querySelector('#documents a,#fromRun a');
    assert.equal(a.textContent,'查看历史记录 →');
    const target=new URL(a.href);
    assert.equal(target.pathname,'/web/recognition-debug.html');
    assert.equal(target.searchParams.get('route'),'visual');
    assert.equal(target.searchParams.get('run'),'job-archived');
    assert.equal(target.searchParams.get('document'),'doc-old');
    assert.match((p.doc.querySelector('#detail')||p.doc.querySelector('#status')).textContent,/该识别方法已停用/);
    assert.equal(p.doc.querySelector('a[href*="slope-review.html?"]'),null);
    assert.deepEqual(posts,[]);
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

test('the archive shows its current value and the previous value only inside the change log', async t => {
  const source={kind:'field_observation',observer:'test',observed_at:'2026-12-07',original_description:'height 10 m'};
  const adopted={record_id:'r',revision:2,status:'adopted',field_code:'height',raw_value:10,unit:'m',source,issues:[],
    changes:[{unit:'m',actor:'复查人',changes:{raw_value:{before:12,after:10}}}]};
  const p=page(t,'slope-library.html',{getJson:async url=>url.includes('attribute-dictionary')?{compiled_contract:{fields:[{code:'height',label:'坡高'}]}}:{records:[adopted],adopted_records:[adopted],sources:[]}});
  p.w.SlopeKGEvidenceScope={summary:()=>''};p.load('slope-attributes.js');
  const host=p.doc.querySelector('#detail');await p.w.SlopeKGAttributes.mount(host,{id:'s',name:'坡'});
  assert.equal(host.querySelector('[data-attribute-group="adopted"]').hidden,false);
  assert.match(host.querySelector('[data-attribute-group="adopted"]').textContent,/10 m/);
  assert.equal(host.querySelector('[data-archive]'),null);
  assert.equal(host.querySelector('.attribute-log').open,false);
  assert.match(host.querySelector('.attribute-log').textContent,/12 m → 10 m/);
  assert.equal(host.querySelector('.attribute-value').textContent,'10 m');
  assert.ok(host.querySelector('[data-attribute-group="adopted"] [data-edit-record]'));
});
test('a completed dossier never offers a second verification queue, even via an old link', async t=>{
  const candidates=Array.from({length:50},(_,i)=>({candidate_id:'c'+i,field_code:'height',raw_value:i,unit:'m',identity_ready:true}));
  const p=page(t,'slope-library.html',{getJson:async url=>url.includes('attribute-dictionary')?{compiled_contract:{fields:[]}}:{records:[],adopted_records:[],sources:[{binding_id:'b'}],candidates,legacy:[]}},'?review_binding=b');
  p.w.SlopeKGEvidenceScope={};p.load('slope-attributes.js');
  const host=p.doc.querySelector('#detail');await p.w.SlopeKGAttributes.mount(host,{id:'s',name:'坡'});
  assert.equal(host.querySelector('[data-use-candidate],[data-attribute-tab],[data-archive]'),null);
  assert.doesNotMatch(host.textContent,/核对这项属性|修改记录|待核对|识别值/);
  assert.match(host.querySelector('a').href,/pdf-ingestion.html\?new=1&slope_id=s/);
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

test('monitoring history keeps search, paging and deletion scoped to the displayed batch',async t=>{
  let chosen;
  const items=Array.from({length:12},(_,i)=>({target:{kind:'monitoring',id:'batch-'+i},
    label:'监测批次 '+i,period:'2026-11-03',source_names:['原表'+i+'.xlsx'],url:'/web/monitoring.html?batch='+i,
    result_summary:'1 份原表 · 8 条观测'}));
  const p=page(t,'monitoring.html',{getJson:async()=>({items,pending:[]})},
    '?record_kind=monitoring&record_id=batch-11');
  p.w.SlopeKGDeletion={open:target=>{chosen=target;}};
  p.load('record-actions.js');await tick();
  const list=p.doc.querySelector('[data-record-list]');
  assert.equal(list.querySelectorAll('article').length,2);
  assert.match(list.querySelector('.record-selected').textContent,/监测批次 11/);
  const search=p.doc.querySelector('[data-record-search]');
  search.value='原表3.xlsx';search.dispatchEvent(new p.w.Event('input'));
  assert.equal(list.querySelectorAll('article').length,1);
  assert.match(list.textContent,/2026-11-03/);
  assert.match(list.textContent,/8 条观测/);
  assert.equal(list.querySelector('.record-buttons a').getAttribute('href'),items[3].url);
  list.querySelector('[data-delete-index]').click();
  assert.equal(chosen.id,'batch-3');
  p.doc.dispatchEvent(new p.w.Event('records-changed'));
  p.doc.dispatchEvent(new p.w.CustomEvent('record-deleted',{detail:chosen,cancelable:true}));
  await tick();
  assert.equal(search.value,'原表3.xlsx');
  assert.equal(list.querySelector('[data-delete-index]'),null);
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

for(const suffix of ['','&snapshot=s'])test('source management link opens the exact source without another record queue: '+suffix,async t=>{
  const source={id:'s',name:'报告.pdf',stage:'linked',slopes:[{id:'s2',name:'对应边坡'}],adopted_fields:0,
    slope_groups:[{id:'item',label:'测试',slope_id:'s2',adopted_fields:0}]};
  const reads=[];
  const p=page(t,'slope-library.html',{getJson:async url=>{
    reads.push(url);
    if(url.includes('snapshot_id=s'))return {document:source,sources:[]};
    return {slopes:[{id:'s1',name:'另一边坡'}],snapshots:[{id:'other',name:'另一资料.pdf'},source]};
  }},'?record_kind=source&record_id=s'+suffix);
  p.load('slope-library.js');await tick();
  assert.deepEqual(reads,['/api/slope-library','/api/slope-library?snapshot_id=s']);
  assert.equal(p.doc.querySelector('#filter').value,'documents');
  assert.equal(p.doc.querySelector('#detail h2').textContent,'报告.pdf');
  assert.match(p.doc.querySelector('#detail').textContent,/0 项已采用/);
  assert.equal(p.doc.querySelector('[data-record-kinds]'),null);
  assert.equal(new URL(p.w.location.href).searchParams.get('snapshot_id'),'s');
  assert.equal(new URL(p.doc.querySelector('[data-dossier]').href).searchParams.get('slope_id'),'s2');
});

test('source navigation restores the chosen site and scopes the dossier and original pages after one adoption',async t=>{
  const cases=Array.from({length:8},(_,i)=>({id:'b'+i,label:'边坡 '+(i+1),member_ids:['b'+i],slope_id:i===0?'s1':null,adopted_fields:i===0?2:0}));
  const source={id:'snap',name:'eight.pdf',facts:8,adopted_fields:2,slope_groups:cases,slopes:[{id:'s1',name:'边坡 1'}]};
  const sources=cases.map((c,i)=>({id:c.id,snapshot:{pdf_url:'/api/slope-library/source?source=doc',
    object:{facts:[{evidence:[{physical_page:i+1,image_url:'/api/slope-library/page?source=doc&page='+(i+1)}]}]}}}));
  const writes=[];
  function openSource(query){
    const p=page(t,'slope-library.html',{getJson:async url=>url.includes('snapshot_id=')?
      {document:source,sources}:{slopes:source.slopes,snapshots:[source]},requestJson:async url=>writes.push(url)},query);
    p.load('navigation.js');p.load('slope-library.js');return p;
  }
  const p=openSource('?snapshot_id=snap&case=removed');await tick();
  const selected=u=>new URL(u,p.w.location.href).searchParams.get('case');
  assert.equal(p.doc.querySelector('#caseSelect').options.length,8);
  assert.equal(selected(p.w.location.href),'b0');
  assert.match(p.doc.querySelector('#detail').textContent,/8 处边坡 · 2 项已采用/);
  assert.equal(new URL(p.doc.querySelector('[data-dossier]').href).searchParams.get('slope_id'),'s1');
  assert.equal(p.doc.querySelector('[data-page]').dataset.page,'1');
  p.doc.querySelector('[data-case="b1"]').click();
  assert.equal(p.doc.querySelector('#caseSelect').value,'b1');
  assert.equal(selected(p.w.location.href),'b1');
  assert.equal(p.doc.querySelector('[data-dossier]'),null);
  assert.match(p.doc.querySelector('.source-site').textContent,/尚无对应的边坡档案/);
  const select=p.doc.querySelector('#caseSelect');select.value='b7';select.dispatchEvent(new p.w.Event('change',{bubbles:true}));
  assert.equal(p.doc.querySelector('#caseSelect').value,'b7');
  assert.equal(p.doc.querySelector('.site-select button:last-child').disabled,true);
  const target=new URL(p.doc.querySelector('[data-review]').href);
  assert.equal(target.searchParams.get('snapshot_id'),'snap');
  assert.equal(selected(target.searchParams.get('return_to')),'b7');
  const restored=openSource(new URL(target.searchParams.get('return_to'),target).search);await tick();
  assert.equal(restored.doc.querySelector('#caseSelect').value,'b7');
  assert.equal(restored.doc.querySelector('[data-dossier]'),null);
  assert.deepEqual([...restored.doc.querySelectorAll('[data-page]')].map(b=>b.dataset.page),['8']);
  restored.doc.querySelector('[data-page]').click();
  assert.equal(new URL(restored.doc.querySelector('#fullEvidence').href).hash,'#page=8');
  assert.deepEqual(writes,[]);
});

for(const param of ['document','document_id'])test('run handoff keeps the selected file and only one review link: '+param,async t=>{
  const other={id:'other',name:'不相关的原件.pdf'},reads=[];
  const p=page(t,'slope-library.html',{getJson:async url=>{
    reads.push(url);
    return url.includes('snapshot_id=')?{document:other,sources:[]}:{slopes:[],snapshots:[other]};
  }},
    '?run=chosen&route=agent&'+param+'=doc%2B2');
  p.load('navigation.js');p.load('slope-library.js');await tick();
  const link=new URL(p.doc.querySelector('#fromRun a').href);
  assert.equal(link.pathname,'/web/slope-review.html');
  assert.equal(link.searchParams.get('document_id'),'doc+2');
  assert.equal(link.searchParams.get('run'),'chosen');
  assert.equal(link.searchParams.get('route'),'agent');
  assert.equal(p.doc.querySelectorAll('a[href*="slope-review.html"]').length,1);
  assert.deepEqual(reads,['/api/slope-library']);
  const filter=p.doc.querySelector('#filter');filter.value='documents';filter.dispatchEvent(new p.w.Event('change'));
  p.doc.querySelector('[data-id="other"]').click();await tick();
  assert.equal(p.doc.querySelector('#fromRun').hidden,true);
  assert.equal(new URL(p.doc.querySelector('[data-review]').href).searchParams.get('snapshot_id'),'other');
  assert.equal(new URL(p.w.location.href).searchParams.has('run'),false);
});

test('attribute names retain their hierarchy and editing is bound to the selected row',async t=>{
  const fields=[{code:'slope.height.value',label:'数值',label_path:'坡体 / 坡高 / 数值',section_label:'坡体',selectable:true},{code:'rock.height.value',label:'数值',label_path:'危岩 / 高度 / 数值',section_label:'危岩',selectable:true}];
  const candidates=fields.map((f,i)=>({field_code:f.code,candidate_id:'c'+i,raw_value:10+i,unit:'m',identity_ready:true,source:{binding_id:'b',physical_page:1,quote:'原文'}}));
  const records=candidates.map((x,i)=>({...x,record_id:'r'+i,revision:1,status:'adopted'}));
  const p=page(t,'slope-library.html',{getJson:async url=>url.includes('attribute-dictionary')?{compiled_contract:{fields}}:{records,adopted_records:records,sources:[{binding_id:'b'}],candidates,legacy:[]}});
  p.w.SlopeKGEvidenceScope={summary:()=>'',editor:()=>''};p.load('slope-attributes.js');
  const host=p.doc.querySelector('#detail');await p.w.SlopeKGAttributes.mount(host,{id:'s'});
  assert.deepEqual([...host.querySelectorAll('.attribute-section>h4')].map(n=>n.textContent),['坡体 （1 项）','危岩 （1 项）']);
  assert.match(host.textContent,/坡体 \/ 坡高 \/ 数值/);assert.match(host.textContent,/危岩 \/ 高度 \/ 数值/);
  host.querySelector('[data-edit-record="r1"]').click();
  assert.match(host.querySelector('[data-attribute-form] h4').textContent,/危岩 \/ 高度 \/ 数值/);
  assert.equal(host.querySelector('[name=field_code]'),null);
});

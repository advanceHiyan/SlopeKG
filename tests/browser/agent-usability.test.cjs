const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const {JSDOM, VirtualConsole} = require('jsdom');
const web = path.resolve(__dirname, '../../web');
const tick = () => new Promise(resolve => setImmediate(resolve));
async function page(t, {facts=0, summary={}, latest={status:'none'}, query='?run=failed&tab=library', viewedJob, resumeIssue='',run={}}={}) {
  const errors=[], requests=[];
  const console=new VirtualConsole();console.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM(readFileSync(path.join(web,'pdf-ingestion.html'),'utf8'), {url:'http://slopekg.test/web/pdf-ingestion.html'+query,runScripts:'outside-only',virtualConsole:console});
  const w=dom.window,doc=w.document;
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  w.eval(readFileSync(path.join(web,'api.js'),'utf8'));
  w.SlopeKGNav={withReturn:x=>x};
  const fixture={latest,run};
  w.SlopeKGApi.getJson=async url=>{
    if(url.endsWith('/runs'))return {runs:[{run_id:'failed',title:'核对报告.pdf',processing_status:'failed'}],latest_id:'failed'};
    if(url.endsWith('/latest'))return fixture.latest;
    if(url.includes('/pipeline/jobs/'))return viewedJob||fixture.latest;
    if(url.endsWith('/profiles'))return {profiles:[{id:'test-model',model:'deepseek-flash',endpoint:'https://api.deepseek.com'}]};
    if(url.endsWith('/documents'))return {documents:fixture.files||[{path:'report.pdf',name:'报告.pdf'}]};
    if(url.includes('/workspace?'))return {rows:[],pages:[],files:[],errors:['Missing deliverable: D:/private/run/facts.json']};
    return {run_id:'failed',processing_status:'failed',can_resume:!resumeIssue,resume_issue:resumeIssue,summary:{facts,pages:32,...summary},documents:[{id:'doc',name:'核对报告.pdf'}],rows:[],count:0,errors:['ConnectionAbortedError: remote disconnected','识别会话未正常完成；已有候选已保留，需继续核对后才能标为完成。'],...fixture.run};
  };
  w.SlopeKGApi.requestJson=async(url,options)=>{requests.push({url,...options});throw Error('synthetic retry rejection');};
  w.confirm=()=>false;
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  w.eval(readFileSync(path.join(web,'agent-recognition.js'),'utf8'));
  await tick();await tick();
  return {w,doc,fixture,requests};
}

test('打开原页与交付分开显示，运行中不展示尚未统计的零项',async t=>{
  const p=await page(t,{summary:{read_pages:6,model_pages:6,checkpoint_pages:2,filled:0},
    run:{processing_status:'running',can_resume:false,errors:[]}});
  const summary=p.doc.querySelector('.run-summary').textContent;
  assert.match(summary,/6本轮已打开/);
  assert.match(summary,/2已核验页/);
  assert.match(summary,/尚未交付/);
  assert.doesNotMatch(summary,/0对应属性|0原文记录/);
});

test('完成页单列有差异的记录，不让用户靠减法猜剩余记录的去向',async t=>{
  const p=await page(t,{facts:488,summary:{filled:266,source_notes:216,field_gaps:0},
    run:{processing_status:'completed',field_conflicts:6,errors:[]}});
  const summary=p.doc.querySelector('.run-summary').textContent;
  assert.match(summary,/有差异的填表记录 6 条/);
  assert.match(summary,/背景资料 216 条/);
});

test('识别结果展示剖面、组合成员、模式和工况，区分保存来源和采用',async t=>{
  const p=await page(t,{facts:1,query:'?run=failed&tab=results&stage=facts',run:{
    processing_status:'completed',errors:[],count:1,rows:[{document_id:'doc',record:{
      id:'f1',object_name:'局部危岩',field:'稳定系数',value:'1.23',mode:'模式二',condition:'暴雨',
      calculation_unit:'北侧断面',related_names:['L1','L2'],status:'ok',attribute_code:'stability.factor'
    }}]}});
  assert.match(p.doc.querySelector('.record-card').textContent,/计算单元 北侧断面 · 组合成员 L1、L2 · 模式二 · 暴雨/);
  assert.match(p.doc.querySelector('#finishedActions').textContent,/保存来源，确认采用后才写入档案/);
  assert.equal(p.requests.length,0);
});

test('sheet archiving is optional per new task and never disables reading by accident on opt-out',async t=>{
  const p=await page(t,{query:'?new=1&file=report.pdf'});
  const checkbox=p.doc.querySelector('#archiveSheets');
  assert.equal(checkbox.checked,true);
  checkbox.click();
  p.doc.querySelector('#prepare').click();
  await tick();
  assert.equal(p.requests.length,1);
  assert.equal(p.requests[0].body.agent_settings.archive_sheets,false);
  assert.equal(p.requests[0].body.prepare_only,true);
  p.doc.querySelector('#newTask').click();
  await tick();
  assert.equal(checkbox.checked,true);
});

test('failed zero-result task puts truthful recovery before collapsed technical details',async t=>{
  const p=await page(t),panel=p.doc.querySelector('[data-task-recovery]');
  assert.ok(panel);
  assert.match(panel.textContent,/0 条.*识别|没有.*识别/);
  const details=panel.querySelector('details');assert.ok(details);assert.equal(details.open,false);
  const visible=panel.cloneNode(true);visible.querySelector('details').remove();
  assert.doesNotMatch(visible.textContent,/已有候选已保留|Missing deliverable|D:\/private|ConnectionAbortedError/);
  assert.match(visible.textContent,/识别未完成.*技术详情/s);
  assert.match(details.textContent,/ConnectionAbortedError/);
  const retry=panel.querySelector('[data-resume]');assert.ok(retry);
  assert.match(visible.textContent,/再次调用模型/);
  assert.equal(retry.compareDocumentPosition(details)&p.w.Node.DOCUMENT_POSITION_FOLLOWING,p.w.Node.DOCUMENT_POSITION_FOLLOWING);
  retry.click();await tick();assert.equal(p.requests.length,0);
});

test('failed task reports retained content without offering unverified values',async t=>{
  const p=await page(t,{facts:7});
  assert.match(p.doc.querySelector('[data-task-recovery]').textContent,/7 条.*完整性.*核对/);
  assert.equal(p.doc.querySelector('#nextLibrary').hidden,true);
  assert.match(p.doc.querySelector('[data-task-recovery]').textContent,/重新读取全部/);
});

test('开放包缺少 PDF 绑定时显示原因，不提供无法执行的重试按钮',async t=>{
  const p=await page(t,{resumeIssue:'请从原资料包接续。'});
  assert.match(p.doc.querySelector('[data-task-recovery]').textContent,/原资料包/);
  assert.equal(p.doc.querySelector('[data-resume]'),null);
  assert.equal(p.requests.length,0);
});
for(const [status,tab] of [['completed','library'],['partial','results'],['failed','chat']]){
  test(`旧版任务仅查阅原记录，不接续或转入核对（${status} / ${tab}）`,async t=>{
    const issue='旧任务只供查阅，请用原 PDF 重新识别后核对入库。';
    const p=await page(t,{facts:1,resumeIssue:issue,query:'?run=failed&slope_id=example&tab='+tab,
      run:{processing_status:status,read_only:true,rows:[{document_id:'doc',record:{
        field:'坡高',value:'约28',unit:'m',attribute_code:'slope_height_m',status:'ok',evidence:{quote:'高约28米'}
      }}],count:1,slope_library:{snapshots:[{id:'old',slopes:[{id:'example'}]}]}}});
    const find=s=>p.doc.querySelector(s);
    assert.equal(find('[data-read-only] p').textContent,issue);
    assert.equal(find('[data-resume]'),null);
    assert.equal(find('#nextLibrary').hidden,true);
    assert.equal(find('[data-tab="library"]').hidden,true);
    assert.equal(find('#feed a[href*="slope-"]'),null);
    assert.doesNotMatch(find('#feed').textContent,/打开核对表|已对应 ·|可核对采用/);
    if(tab!=='chat')assert.equal(find('.fact-quote').textContent,'高约28米');
    find('#nextLibrary').click();
    find('[data-read-only] [data-new-task]').click();
    await tick();await tick();
    assert.equal(find('[data-read-only]'),null);
    assert.equal(find('#taskComposer').hidden,false);
    assert.equal(p.requests.length,0);
  });
}
test('resume distinguishes checked pages from drafts and discloses a new session',async t=>{
  const p=await page(t,{facts:7,summary:{checkpoint_pages:8,read_pages:21,model_pages:25}});
  assert.match(p.doc.querySelector('[data-task-recovery]').textContent,/8 页.*重新读取/);
  let message;
  p.w.confirm=value=>{message=value;return false;};
  p.doc.querySelector('[data-resume]').click();
  assert.match(message,/新建.*记录/);
  assert.match(message,/8 页/);
  assert.equal(p.requests.length,0);
});

test('busy explanation follows actual occupying job while old task remains selected',async t=>{
  const p=await page(t,{query:'?run=failed&job=old&tab=library',viewedJob:{id:'old',status:'failed',run_id:'failed'},latest:{id:'parse',status:'running',stage:'parsing',options:{recognizer:'basic',input_pdfs:['D:/资料/新报告.pdf']}}});
  const hint=p.doc.querySelector('#composerBusy');assert.ok(hint);assert.equal(hint.hidden,false);
  assert.match(hint.textContent,/新报告.pdf/);assert.match(hint.textContent,/逐页解析/);
  assert.match(hint.querySelector('a').href,/basic-recognition.html/);
  assert.equal(p.doc.querySelector('[data-resume]').disabled,true);
});

test('new task shows waiting state and unlocks without losing draft when background parsing ends',async t=>{
  const p=await page(t,{query:'?new=1&file=report.pdf',latest:{id:'parse',status:'running',stage:'parsing',options:{recognizer:'basic',input_pdfs:['new.pdf']}}});
  assert.match(p.doc.querySelector('#feed').textContent,/等待.*任务/);
  assert.equal(p.doc.querySelector('[data-choose]').disabled,true);
  p.doc.querySelector('#instruction').value='保留我的识别要求';
  p.fixture.latest={id:'parse',status:'completed'};p.doc.querySelector('#refresh').click();await tick();await tick();
  assert.equal(p.doc.querySelector('#composerBusy').hidden,true);
  assert.equal(p.doc.querySelector('#instruction').disabled,false);
  assert.equal(p.doc.querySelector('#instruction').value,'保留我的识别要求');
  assert.equal(p.doc.querySelector('#run').disabled,false);
});

for(const [html,script,route] of [['basic-recognition.html','recognition-job.js','basic'],['document-recognition.html','document-recognition.js','document']]){
  for(const missing of [false,true])test(`${route} job link stays pinned when latest differs; missing=${missing}`,async t=>{
    const faults=[],reads=[],busyEvents=[];
    const console=new VirtualConsole();console.on('jsdomError',e=>faults.push(e.message));
    const dom=new JSDOM(readFileSync(path.join(web,html),'utf8'),{url:'http://slopekg.test/web/'+html+'?job=old',runScripts:'outside-only',virtualConsole:console});
    const w=dom.window,doc=w.document;
    w.eval(readFileSync(path.join(web,'api.js'),'utf8'));w.SlopeKGNav={currentMethod:route};
    w.addEventListener('pipeline:busy',e=>busyEvents.push(e.detail));
    w.SlopeKGApi.getJson=async url=>{
      reads.push(url);
      if(url.endsWith('/latest'))return {id:'new',options:{recognizer:'agent'},status:'running',message:'NEW MUST NOT BE DISPLAYED'};
      if(url.endsWith('/old')){if(missing)throw Object.assign(Error('not found'),{status:404});return {id:'old',options:{recognizer:route},status:'completed',message:'旧任务精确结果'};}
      if(url.endsWith('/profiles'))return {profiles:[]};
      if(url.endsWith('/documents'))return {documents:[]};
      throw Error('Unexpected request '+url);
    };
    t.after(()=>{w.close();assert.deepEqual(faults,[]);});
    w.eval(readFileSync(path.join(web,script),'utf8'));if(route==='basic')w.eval(readFileSync(path.join(web,'basic-recognition.js'),'utf8'));await tick();await tick();
    const content=doc.querySelector(route==='basic'?'#jobMessage':'#job').textContent;
    assert.match(content,missing?/指定任务已不存在/:/旧任务精确结果/);
    assert.doesNotMatch(content,/NEW MUST/);
    if(route==='basic'){assert.equal(busyEvents.at(-1),true);assert.match(doc.querySelector('#documentRows').textContent,/指定任务/);assert.equal(reads.includes('/api/status'),false);doc.querySelector('#refreshBtn').click();}
    else{assert.equal(doc.querySelector('#maxCalls').disabled,true);assert.match(doc.querySelector('#note').textContent,/指定任务/);doc.querySelector('#refresh').click();}
    await tick();await tick();
    assert.equal(reads.filter(x=>x.endsWith('/old')).length,2);
    assert.equal(reads.some(x=>x.startsWith('/api/document-recognition')),false);
  });
}

test('busy card uses actual smart-recognition phase',async t=>{
 const p=await page(t,{query:'?new=1',latest:{id:'active',status:'running',stage:'agent_repair',run_id:'a',options:{recognizer:'agent',input_pdfs:['report.pdf']}}});
 assert.match(p.doc.querySelector('#composerBusy').textContent,/核对与修复识别结果/);
 assert.match(p.doc.querySelector('#composerBusy a').href,/run=a.*job=active/);
});

test('document pinned running job keeps polling even when latest is complete',async t=>{
 const dom=new JSDOM(readFileSync(path.join(web,'document-recognition.html'),'utf8'),{url:'http://slopekg.test/web/document-recognition.html?job=old',runScripts:'outside-only'});
 const w=dom.window; t.after(()=>w.close());
 w.eval(readFileSync(path.join(web,'api.js'),'utf8'));
 const scheduled=[];w.setTimeout=(fn,ms)=>{scheduled.push(ms);return 1;};w.clearTimeout=()=>{};
 w.SlopeKGApi.getJson=async url=>{
  if(url.endsWith('/latest'))return {id:'new',status:'completed'};
  if(url.endsWith('/old'))return {id:'old',status:'running',message:'原任务仍在处理',options:{recognizer:'document'}};
  if(url.endsWith('/profiles'))return {profiles:[]};
  if(url.endsWith('/documents'))return {documents:[]};
  throw Error('Unexpected '+url);
 };
 w.eval(readFileSync(path.join(web,'document-recognition.js'),'utf8'));await tick();await tick();
 assert.match(w.document.querySelector('#job').textContent,/原任务仍在处理/);
 assert.ok(scheduled.includes(1500));assert.equal(w.document.querySelector('#maxCalls').disabled,true);
});

test('同名 PDF 逐份比较全文哈希并按各自文件身份展开登记和上传回执',async t=>{
  const {w,doc,fixture}=await page(t);
  const hash='a'.repeat(64);
  const file=(id,dir,name,digest,pages)=>({path:dir+'/'+name,name,pages,source_document_id:id,
    source_sha256:digest,source_ref:id+'@'+digest});
  fixture.files=[file('a','原件','347.pdf',hash,1),file('b','调查','347.pdf',hash,1),
    file('c','原件','347_1.pdf',hash.slice(0,-1)+'b',2)];
  doc.querySelector('#newTask').click();
  await tick();
  const input=doc.querySelector('#uploadInput');
  Object.defineProperty(input,'files',{value:[new w.File(['pdf'],'347.pdf')]});
  w.fetch=async()=>({ok:true,json:async()=>({files:[{...fixture.files[2],original_name:'347.pdf'}],message:'已登记'})});
  await input.onchange();
  const rows=[...doc.querySelectorAll('#files .pick-file')];
  assert.equal(rows.length,3);
  assert.match(rows[1].textContent,/调查 · 1 页.*内容相同.*内容不同/s);
  assert.match(rows[2].textContent,/原件 · 2 页.*内容不同.*本浏览器上传 · 347.pdf/s);
  assert.doesNotMatch(rows[0].textContent,/本浏览器上传 ·/);
  assert.equal(rows[2].querySelector('input').checked,true);
  assert.equal(rows[0].querySelector('input').checked,false);
  assert.equal(new Set(rows.map(r=>r.querySelector('input').value)).size,3);
});

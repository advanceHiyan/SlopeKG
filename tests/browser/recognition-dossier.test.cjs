const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const {JSDOM,VirtualConsole} = require('jsdom');
const web = file => readFileSync(path.resolve(__dirname,'../../web',file),'utf8');
const tick = () => new Promise(resolve=>setImmediate(resolve));
const base='http://example.test/web/';
const mixed={
  route:'agent',run_id:'r',status:'stored',errors:[],
  snapshots:[
    {id:'snap1',document_id:'d1',name:'勘察.pdf',recognized_slopes:2,linked_slopes:1,adopted_fields:1,
      slopes:[{id:'s1',name:'边坡 A'}]},
    {id:'snap2',document_id:'d2',name:'设计.pdf',recognized_slopes:3,linked_slopes:3,adopted_fields:7,
      slopes:[{id:'s1',name:'边坡 A'},{id:'s2',name:'边坡 B'},{id:'s3',name:'边坡 C'}]},
    {id:'snap3',document_id:'d3',name:'工程图.pdf',recognized_slopes:0,linked_slopes:0,adopted_fields:0,slopes:[]}
  ],
  counts:{recognized_slopes:5,linked_slopes:4,adopted_fields:8}
};
const docs=mixed.snapshots.map(({document_id:id,name})=>({id,name}));
const summary={facts:15,filled:10,source_notes:3,field_gaps:2,objects:8,pages:22,archived_sheet_pages:1};
const review='#feed a[href*="slope-review.html"]';
const source='#feed a[href*="slope-library.html?snapshot_id="]';
const dossier='#feed a[href*="slope-library.html?slope_id="]';
const params=link=>new URL(link.href).searchParams;
const bodyOf=request=>JSON.parse(JSON.stringify(request));

async function page(t,href,{read,reply,setup}={}){
  const errors=[],vc=new VirtualConsole(),reads=[],writes=[];
  vc.on('jsdomError',err=>errors.push(err.message));
  const url=new URL(href,base),file=path.basename(url.pathname,'.html');
  const dom=new JSDOM(web(file+'.html'),{url:url.href,runScripts:'outside-only',virtualConsole:vc});
  const w=dom.window,$=selector=>w.document.querySelector(selector),all=selector=>[...w.document.querySelectorAll(selector)];
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};
  w.HTMLElement.prototype.scrollIntoView=function(){};
  setup?.(w);
  w.eval(web('api.js'));w.eval(web('navigation.js'));
  w.SlopeKGApi.getJson=async url=>{
    const target=new URL(url,w.location.href);reads.push(target);
    return read(target);
  };
  w.SlopeKGApi.requestJson=async (url,{method,body})=>{
    writes.push({url,method,body:bodyOf(body)});
    if(!reply)throw Error('意外提交');
    return reply(bodyOf(body),writes.length);
  };
  if(file==='slope-library')w.eval(web('slope-attributes.js'));
  w.eval(web(file==='pdf-ingestion'?'agent-recognition.js':file+'.js'));
  await tick();await tick();
  return {w,$,all,writes,reads};
}
async function recognition(t,query,{receipt=mixed,run={},workspace={},onRead,reply,setup}={}){
  const read=async u=>{
    const run_id=u.searchParams.get('run'),url=u.pathname;
    const override=onRead?.(u);
    if(override!==undefined)return override;
    if(url.endsWith('/runs'))return {runs:['r','other'].map(run_id=>({run_id,title:run_id+'.pdf',processing_status:'completed'})),latest_id:'other'};
    if(url.endsWith('/latest'))return {status:'none'};
    if(url.endsWith('/profiles'))return {profiles:[]};
    if(url.endsWith('/documents'))return {documents:[]};
    if(url.endsWith('/workspace'))return {run_id,pages:[],rows:[],files:[],...workspace};
    if(url==='/api/agent-recognition')return {run_id,processing_status:'completed',summary,rows:[],count:0,
      documents:docs,slope_library:run_id==='r'?receipt:null,...run};
    throw Error('意外读取 '+url);
  };
  const params=new URLSearchParams(query);
  if(!params.has('new'))params.set('run','r');
  return page(t,'pdf-ingestion.html?'+params,{read,reply,setup});
}

test('one saved PDF opens its own table and counts, even when other files remain unfiled',async t=>{
  const {$,all,writes}=await recognition(t,'document=d2&tab=library');
  assert.equal(all(review).length,1);
  assert.equal($('#nextLibrary').hidden,true);
  assert.equal(params($(review)).get('snapshot_id'),'snap2');
  assert.equal(params($(review)).has('run'),false);
  assert.equal(params($(source)).get('snapshot_id'),'snap2');
  assert.equal(all(source).length,1);
  assert.match($(review).textContent,/查看采用情况与差异/);
  assert.match($('#feed').textContent,/设计\.pdf.*识别到 3 处候选边坡 · 已关联 3 处 · 已采用 7 项/s);
  assert.doesNotMatch($('#feed').textContent,/勘察\.pdf|工程图\.pdf/);
  assert.equal(all(dossier).length,3);
  assert.deepEqual(writes,[]);
});

test('whole run counts all sources, deduplicates dossier links and distinguishes gaps from properties',async t=>{
  const {$,all}=await recognition(t,'tab=library');
  assert.equal(params($(review)).get('run'),'r');
  assert.equal(params($(review)).get('route'),'agent');
  assert.equal(params($(review)).has('snapshot_id'),false);
  assert.deepEqual(all(source).map(a=>params(a).get('snapshot_id')),['snap1','snap2','snap3']);
  assert.deepEqual(all(dossier).map(a=>params(a).get('slope_id')),['s1','s2','s3']);
  assert.match($('#feed').textContent,/识别到 5 处候选边坡 · 已关联 4 处 · 已采用 8 项/);
  assert.match($('.stats').textContent,/22资料页15原文记录10对应属性/);
  assert.match($('.summary-context').textContent,/背景资料 3 条 · 表中缺项 2 条/);
  assert.equal(all(review).length,1);
});

test('同名任务分别显示识别与关联数，未保存来源时也有候选数，不拿对象总数充当边坡数',async t=>{
  const runs=[
    {run_id:'r',summary:{objects:9,recognized_slopes:1},library_counts:null},
    {run_id:'other',library_counts:{recognized_slopes:3,linked_slopes:2}},
    {run_id:'empty',summary:{objects:4,recognized_slopes:0}},
    {run_id:'unknown',summary:{objects:8}}
  ].map(row=>({title:'设计.pdf',processing_status:'completed',...row}));
  const {$}=await recognition(t,'',{receipt:null,onRead:u=>u.pathname.endsWith('/runs')?{runs,latest_id:'r'}:undefined});
  const row=id=>$('#history [data-run="'+id+'"]').textContent;
  assert.match(row('r'),/识别 1 处 · 已关联 0 处/);
  assert.match(row('other'),/识别 3 处 · 已关联 2 处/);
  assert.match(row('empty'),/识别 0 处 · 已关联 0 处/);
  assert.doesNotMatch(row('unknown'),/已关联/);
});

test('supplement opens its verified source, previews once and links each adopted slope to its dossier',async t=>{
  const p=await recognition(t,'tab=library&document=d2&slope_id=s2');
  const link=p.$(review),q=params(link);
  assert.equal(q.get('slope_id'),'s2');
  const group={id:'g',name:'边坡 B',slope_id:'s2',rows:[{id:'height',field_code:'slope_height_m',label:'坡高',state:'new',value:'最大约28m'}]};
  const result={slopes:['s2','s3'].map(id=>({id,name:'边坡 '+id,added:1,supported:0,kept:0,replaced:0}))};
  const ui=await page(t,link.href,{reply:body=>body.operation==='preview'?
    {version:'v',documents:[{id:'snap2',name:'设计.pdf'}],groups:[group,{...group,id:'g2',name:'边坡 C',slope_id:'s3',
      rows:[{...group.rows[0],id:'height2'}]}]}:result});
  assert.deepEqual(ui.writes,[{url:'/api/slope-library/form',method:'POST',body:{operation:'preview',snapshot_id:'snap2',slope_id:'s2'}}]);
  const back=new URL(ui.$('#return').href);
  for(const [k,v] of Object.entries({run:'r',document:'d2',tab:'library',slope_id:'s2'}))assert.equal(back.searchParams.get(k),v);
  assert.match(ui.$('#impact').textContent,/暂无要写入/);
  assert.equal(ui.$('[data-row]:checked'),null);
  assert.equal(ui.$('#review').disabled,true);
  ui.$('#includeAll').click();
  assert.match(ui.$('#impact').textContent,/2 处 · 新增 2 项/);
  ui.$('#review').click();
  assert.equal(ui.$('#confirm').open,true);assert.equal(ui.writes.length,1);
  ui.$('#actor').value='测试';ui.$('#save').click();await tick();
  assert.match(ui.$('#receipt').textContent,/本次采用 2 项、跳过 0 项/);
  assert.equal(ui.writes.length,2);
  const adopted=ui.writes[1].body;
  assert.equal(adopted.operation,'adopt');assert.equal(adopted.confirmed,true);
  assert.deepEqual(adopted.groups,[{id:'g',accept:['height']},{id:'g2',accept:['height2']}]);
  assert.equal(adopted.snapshot_id,'snap2');assert.equal(adopted.slope_id,'s2');
  const links=ui.all('#receipt a');
  assert.deepEqual(links.map(a=>a.getAttribute('href')),[
    './slope-library.html?slope_id=s2#attributes','./slope-library.html?slope_id=s3#attributes']);
});

test('a transport interruption with no valid row is described as an unverified draft',async t=>{
  const p=await recognition(t,'tab=library',{run:{processing_status:'partial',can_resume:true,
    summary:{facts:30,valid_facts:0,quarantined_facts:30},usage:{incomplete_requests:1},errors:['SDK/Gateway error']}});
  const notice=p.$('[data-task-recovery]').textContent;
  assert.match(notice,/未取得完整回执.*保留 30 条未通过校验的草稿.*暂无可采用/s);
  assert.doesNotMatch(notice,/保存 30 条原文记录|沿用已有草稿/);
  assert.equal(p.$(review),null);
});

test('partial recognition discloses retained records, withholds adoption and offers one explicit model retry',async t=>{
  const p=await recognition(t,'tab=library',{run:{processing_status:'partial',can_resume:true,errors:['network error']}});
  assert.match(p.$('[data-task-recovery]').textContent,/已保存 15 条原文记录.*完整性检查/);
  assert.match(p.$('[data-task-recovery]').textContent,/再次调用模型/);
  assert.equal(p.all('[data-resume]').length,1);assert.equal(p.$('#nextLibrary').hidden,true);
  assert.equal(p.$(review),null);assert.equal(p.$(dossier),null);
  p.w.confirm=()=>false;p.$('[data-resume]').click();await tick();
  assert.deepEqual(p.writes,[]);
});

test('saving failed for one file keeps the others accessible and retries only through preview',async t=>{
  const receipt={...mixed,status:'partial',errors:[{document_id:'d2',document:'设计.pdf',reason:'文件被占用'}],snapshots:[mixed.snapshots[0]]};
  const p=await recognition(t,'tab=library',{receipt});
  assert.match(p.$('#feed [role=alert]').textContent,/设计\.pdf.*文件被占用/);
  assert.equal(params(p.$(source)).get('snapshot_id'),'snap1');
  assert.match(p.$(review).textContent,/重试保存来源/);
  assert.equal(params(p.$(review)).get('run'),'r');
  assert.equal(params(p.$(review)).has('snapshot_id'),false);
  assert.deepEqual(p.writes,[]);
  const ok=await recognition(t,'document=d1&tab=library',{receipt});
  assert.equal(params(ok.$(review)).get('snapshot_id'),'snap1');
  assert.doesNotMatch(ok.$(review).textContent,/重试/);
  const retained=await recognition(t,'document=d2&tab=library',{receipt:{...receipt,snapshots:mixed.snapshots}});
  assert.match(retained.$(review).textContent,/重试/);
  assert.equal(params(retained.$(review)).get('document_id'),'d2');
  assert.equal(params(retained.$(review)).has('snapshot_id'),false);
  const failed=await recognition(t,'document=d2&tab=library',{receipt});
  assert.equal(failed.$(source),null);
  const ui=await page(t,failed.$(review).href,{reply:()=>{throw Error('所选文件未保存');}});
  assert.deepEqual(ui.writes[0].body,{operation:'preview',run_id:'r',route:'agent',document_id:'d2'});
  assert.equal(ui.$('#retry').hidden,false);
  assert.equal(ui.$('#workspace').hidden,true);
  assert.equal(ui.$('#receipt').hidden,true);
});

test('image-only or source-only material never offers an empty adoption table',async t=>{
  const single=await recognition(t,'document=d3&tab=library');
  assert.equal(single.$(review),null);
  assert.equal(single.all(source).length,1);
  assert.equal(params(single.$(source)).get('snapshot_id'),'snap3');
  assert.match(single.$(source).textContent,/查看资料与图片/);
  const receipt={snapshots:[mixed.snapshots[2],{...mixed.snapshots[2],id:'guide',document_id:'guide',name:'指南.pdf'}],
    counts:{recognized_slopes:0,adopted_fields:0}};
  const many=await recognition(t,'tab=results',{receipt});
  many.$('#nextLibrary').click();await tick();
  assert.equal(many.$(review),null);
  assert.deepEqual(many.all(source).map(a=>params(a).get('snapshot_id')),['snap3','guide']);
  const unsaved=await recognition(t,'tab=library',{receipt:null,run:{summary:{facts:3,filled:0,objects:0,source_notes:3,field_gaps:0}}});
  assert.match(unsaved.$(review).textContent,/保存并查看来源/);
  const ui=await page(t,unsaved.$(review).href,{reply:()=>({version:'v',documents:[{id:'guide',name:'指南.pdf'}],groups:[],source_count:3})});
  assert.equal(ui.writes.length,1);assert.equal(ui.writes[0].body.operation,'preview');
  assert.equal(ui.$('#workspace').hidden,true);
  assert.equal(params(ui.$('#notices a')).get('snapshot_id'),'guide');
});

test('selected file d1 never restores d10 at the same page and archived drawings stay accessible',async t=>{
  const pages=['d10','d1'].map(id=>({document_id:id,name:id+'.pdf',page:3,path:'archive/'+id+'/p3.png',archived_sheet:true}));
  const p=await recognition(t,'document_id=d1&tab=library&page=3&source=archive/d10/p3.png',{receipt:null,
    run:{summary:{pages:2,facts:0,filled:0,objects:0,archived_sheet_pages:2}},workspace:{pages}});
  assert.equal(p.$('#pageSelect').value,pages[1].path);
  assert.equal(p.$('#pageSelect').options.length,1);
  const open=p.$('.summary-context [data-source]');
  assert.equal(open.dataset.source,pages[1].path);
  open.click();
  assert.equal(params(p.$('#fullImage')).get('document'),'d1');
  assert.equal(params(p.$('#fullImage')).get('page'),'3');
  assert.equal(params(p.$('#fullImage')).get('run'),'r');
  assert.match(p.$(review).textContent,/查看来源/);
  assert.equal(params(p.$(review)).get('document_id'),'d1');
  assert.deepEqual(p.writes,[]);
});

test('a missing selected file is not replaced by a different snapshot, even after a failed request',async t=>{
  const p=await recognition(t,'document=missing&tab=library');
  assert.match(p.$('#feed').textContent,/没有找到所选资料/);
  assert.equal(p.$(review),null);assert.equal(p.$(source),null);
  p.$('[data-all-documents]').click();await tick();
  assert.equal(params(p.$(review)).get('run'),'r');
  assert.equal(params(p.$(review)).has('document_id'),false);
  const failed=await recognition(t,'document=gone&tab=library',{onRead:u=>{
    if(u.pathname==='/api/agent-recognition' && u.searchParams.get('document')==='gone')
      throw Object.assign(Error('文档不存在'),{status:400});
  }});
  assert.match(failed.$('#error').textContent,/文档不存在/);
  assert.equal(failed.$(review),null);assert.equal(failed.$(source),null);
  failed.$('#error button').click();await tick();
  assert.equal(failed.$('#error').hidden,true);
  assert.equal(params(failed.$(review)).get('run'),'r');
  assert.equal(failed.writes.length,0);
});

test('a delayed response from a different file or task cannot restore its evidence or target',async t=>{
  let finish;
  const p=await recognition(t,'tab=results&document=d1&slope_id=s1',{onRead:u=>{
    if(u.pathname==='/api/agent-recognition' && u.searchParams.get('document')==='d2')
      return new Promise(resolve=>{finish=resolve;});
  }});
  p.$('#sourceQuote').hidden=false;
  const select=p.$('#resultDocument');select.value='d2';select.dispatchEvent(new p.w.Event('change',{bubbles:true}));await tick();
  assert.ok(finish);assert.equal(p.$('#sourceQuote').hidden,true);
  assert.equal(p.$('#finishedActions').hidden,true);
  p.$('[data-run="other"]').click();await tick();
  finish({run_id:'r',documents:docs,processing_status:'completed',summary,slope_library:mixed});await tick();
  const q=params(p.$(review));
  assert.equal(q.get('run'),'other');
  for(const k of ['document_id','slope_id','snapshot_id'])assert.equal(q.has(k),false);
  assert.equal(p.$(source),null);assert.equal(p.$(dossier),null);
  assert.deepEqual(p.writes,[]);
});

test('a resume that returns after switching tasks never replaces the newly selected run',async t=>{
  let finish;
  const p=await recognition(t,'tab=library&slope_id=s1',{
    onRead:u=>{
      if(u.pathname==='/api/agent-recognition' && u.searchParams.get('run')==='r')
        return {run_id:'r',processing_status:'partial',documents:docs,summary,can_resume:true};
    },reply:()=>new Promise(resolve=>{finish=resolve;})
  });
  p.w.confirm=()=>true;p.$('[data-resume]').click();await tick();
  assert.equal(p.writes.length,1);assert.equal(p.writes[0].body.resume_run,'r');
  p.$('[data-run="other"]').click();await tick();
  finish({id:'new-job',run_id:'resumed'});await tick();
  assert.equal(params(p.$(review)).get('run'),'other');
  assert.equal(new URL(p.w.location.href).searchParams.get('run'),'other');
});

test('an older engine without URLSearchParams.size still gives explicit task links priority over session history',async t=>{
  const p=await recognition(t,'tab=library&document=d1',{setup:w=>{
    delete w.URLSearchParams.prototype.size;
    w.sessionStorage.setItem('slopekg-agent-context',JSON.stringify({url:'?run=other&document=d2&slope_id=s2'}));
  }});
  assert.equal(params(p.$(review)).get('snapshot_id'),'snap1');
  assert.equal(params(p.$(review)).has('slope_id'),false);
});

test('an outstanding new job cannot take over a different task even if the prepare button was clicked twice',async t=>{
  let finish;
  const p=await recognition(t,'new=1&file=a.pdf&slope_id=s1',{
    onRead:u=>{
      if(u.pathname.endsWith('/profiles'))return {profiles:[{id:'p',model:'m',tasks:['agent']}]};
      if(u.pathname.endsWith('/documents'))return {documents:[{name:'a.pdf',path:'a.pdf'}]};
    },reply:()=>new Promise(resolve=>{finish=resolve;})
  });
  p.$('#prepare').click();p.$('#prepare').click();await tick();
  assert.equal(p.writes.length,1);assert.equal(p.writes[0].body.allow_external,false);
  assert.deepEqual(p.writes[0].body.input_pdfs,['a.pdf']);
  p.$('[data-run="other"]').click();await tick();
  finish({id:'new-job',run_id:'prepared'});await tick();
  assert.equal(params(p.$(review)).get('run'),'other');
  assert.equal(new URL(p.w.location.href).searchParams.get('run'),'other');
});

test('a mismatched receipt or workspace cannot show an unrelated review target',async t=>{
  const mismatch=await recognition(t,'tab=library',{receipt:{...mixed,run_id:'elsewhere'}});
  assert.match(mismatch.$('#feed').textContent,/本任务不一致/);
  assert.equal(mismatch.$(review),null);assert.equal(mismatch.$(source),null);
  const wrong=await recognition(t,'tab=library',{workspace:{run_id:'elsewhere'}});
  assert.match(wrong.$('#error').textContent,/任务编号不一致/);
  assert.equal(wrong.$(review),null);assert.equal(wrong.$(source),null);
});

test('a source shared by related objects links to one table and one dossier',async t=>{
  const snapshot={id:'snap',name:'工程资料.pdf',facts:4,recognized_slopes:1,linked_slopes:1,adopted_fields:3,
    slope_groups:[{id:'a',label:'边坡 A',member_ids:['a','wall'],slope_id:'s1',adopted_fields:3}]};
  const p=await page(t,'slope-library.html?snapshot_id=snap',{read:u=>{
    if(u.searchParams.get('snapshot_id'))return {document:snapshot,
      sources:['a','wall'].map((id,i)=>({id,slope_id:'s1',snapshot:{object:{facts:[{evidence:[{physical_page:i+2,image_url:'/page/'+(i+2)}]}]}}}))};
    return {slopes:[{id:'s1',name:'边坡 A'}],snapshots:[snapshot]};
  }});
  assert.equal(p.all('#detail [data-dossier]').length,1);
  assert.equal(p.all('#detail [data-review]').length,1);
  assert.deepEqual(p.all('#detail [data-page]').map(button=>button.dataset.page),['2','3']);
  assert.equal(params(p.$('[data-dossier]')).get('slope_id'),'s1');
  assert.equal(params(p.$('[data-review]')).get('snapshot_id'),'snap');
  assert.equal(p.$('#bindForm,[data-bind]'),null);
  assert.deepEqual(p.writes,[]);
});

test('saved dossier supports manual attributes, supplement and field view',async t=>{
  const p=await page(t,'slope-library.html?slope_id=s2',{read:u=>{
    const slope={id:'s2',name:'测试边坡'};
    if(u.pathname.endsWith('/attribute-dictionary'))return {compiled_contract:{fields:[{code:'slope_height_m',label:'坡高',data_type:'number',unit:'m'}]}};
    if(u.pathname.endsWith('/attributes'))return {slope_id:slope.id,records:[],adopted_records:[],sources:[]};
    if(u.searchParams.get('slope_id'))return {slope,sources:[],identity:{attributes:{},history:[]}};
    return {slopes:[slope],snapshots:[]};
  }});
  assert.equal(p.$('[data-field-slope]').getAttribute('href'),'./field.html?slope_id=s2');
  assert.equal(p.$('[data-supplement]').getAttribute('href'),'./pdf-ingestion.html?new=1&slope_id=s2');
  assert.ok(p.$('#attributes [data-fill-field="slope_height_m"]'));
  assert.deepEqual(p.writes,[]);
});

test('primary review link has readable contrast and archived pages are not hidden by the mobile toolbar',async t=>{
  const p=await recognition(t,'tab=library',{workspace:{pages:[{document_id:'d3',name:'工程图.pdf',page:1,path:'archive/d3/p1.png',archived_sheet:true}]}});
  const css=web('agent-workspace.css');
  const themes=p.w.document.createElement('style');
  themes.textContent=web('theme.css');
  p.w.document.head.append(themes);
  function luminance(rgb){
    const channels=rgb.match(/[\d.]+/g).map(Number);
    assert.equal(channels[3]??1,1);
    return channels.slice(0,3).reduce((sum,c,i)=>{
      const x=c/255;
      return sum+[.2126,.7152,.0722][i]*(x<=.04045?x/12.92:((x+.055)/1.055)**2.4);
    },0);
  }
  // JSDOM does not resolve custom properties in the rendered button.
  const palettes=[...themes.sheet.cssRules].filter(rule=>rule.style?.getPropertyValue('--theme-name'));
  assert.ok(palettes.length>=4);
  for (const rule of palettes) {
    const style=p.w.document.createElement('style');
    style.textContent=css.replace(/var\((--[\w-]+)\)/g,(value,key)=>rule.style.getPropertyValue(key)||value);
    p.w.document.head.append(style);
    const s=p.w.getComputedStyle(p.$(review));
    const a=luminance(s.color),b=luminance(s.backgroundColor);
    assert.ok((Math.max(a,b)+.05)/(Math.min(a,b)+.05)>=4.5,rule.selectorText);
    style.remove();
  }
  assert.equal(p.$('.summary-context [data-source]').classList.contains('text-button'),false);
});

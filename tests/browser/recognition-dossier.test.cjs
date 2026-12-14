const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const {JSDOM,VirtualConsole} = require('jsdom');
const web = file => readFileSync(path.resolve(__dirname,'../../web',file),'utf8');
const tick = () => new Promise(resolve=>setImmediate(resolve));
const snapshots = [{id:'snap1',document_id:'d1'},{id:'snap2',document_id:'d2'}];

async function page(t,file,query,getJson,requestJson){
  const errors=[],vc=new VirtualConsole();
  vc.on('jsdomError',err=>errors.push(err.message));
  const dom=new JSDOM(web(file+'.html'),{url:'http://example.test/web/'+file+'.html'+query,runScripts:'outside-only',virtualConsole:vc});
  const w=dom.window;
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  w.eval(web('api.js'));w.SlopeKGNav={withReturn:x=>x};
  w.SlopeKGApi.getJson=url=>getJson(new URL(url,w.location.href));
  w.SlopeKGApi.requestJson=requestJson;
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  w.eval(web(file==='pdf-ingestion'?'agent-recognition.js':'slope-library.js'));
  await tick();await tick();
  return {w,$:selector=>w.document.querySelector(selector)};
}

function recognition(t,query,receipt){
  return page(t,'pdf-ingestion','?run=r&'+query,async u=>{
    if(u.pathname.endsWith('/runs'))return {runs:[],latest_id:'r'};
    if(u.pathname.endsWith('/latest'))return {status:'none'};
    if(u.pathname.endsWith('/profiles'))return {profiles:[]};
    if(u.pathname.endsWith('/documents'))return {documents:[]};
    if(u.pathname.endsWith('/workspace'))return {pages:[],rows:[],files:[]};
    return {run_id:'r',processing_status:'completed',summary:{facts:3},rows:[],documents:[],
      slope_library:receipt};
  });
}

test('stored recognition link carries the selected PDF and snapshot rather than the first one',async t=>{
  const {$}=await recognition(t,'document=d2&tab=library',{snapshots,counts:{recognized_slopes:2,linked_slopes:1}});
  const link=$('#feed a[href*="slope-library"]');
  assert.equal(new URL(link.href).searchParams.get('snapshot_id'),'snap2');
  assert.equal(new URL(link.href).searchParams.get('run'),'r');
  assert.equal(new URL($('#feed a[href*="library-batch"]').href).searchParams.get('snapshot_id'),'snap2');
  assert.match($('#nextLibrary').textContent,/整表核对/);
});

const mixedReceipt={
  snapshots:[
    {...snapshots[0],name:'待入库.pdf',recognized_slopes:2,linked_slopes:1},
    {...snapshots[1],name:'已入库.pdf',recognized_slopes:3,linked_slopes:3,adopted_fields:7},
    {id:'snap3',document_id:'d3',name:'工程图.pdf',recognized_slopes:0,linked_slopes:0}
  ],
  counts:{recognized_slopes:5,linked_slopes:4}
};

test('a filed report opens for editing even when the run still contains other pending reports',async t=>{
  const {$}=await recognition(t,'document=d2&tab=library',mixedReceipt);
  assert.match($('[data-tab="library"]').textContent,/入库与档案/);
  assert.equal($('#nextLibrary').hidden,true);
  assert.match($('#feed a[href*="library-batch"]').textContent,/整表修改/);
  assert.match($('#feed a[href*="slope-library"]').textContent,/查看档案/);
  assert.match($('#feed').textContent,/已入库 7 项属性/);
  assert.doesNotMatch($('#feed').textContent,/核对属性|逐处核对|尚需人工核对|整表核对并入库/);
});

test('the report picker lists each file and opens images without offering an empty batch',async t=>{
  const {w,$}=await recognition(t,'tab=results',mixedReceipt);
  assert.equal($('#nextLibrary').hidden,false);
  assert.match($('#nextLibrary').textContent,/选择资料/);
  $('#nextLibrary').click();await tick();await tick();
  assert.match($('#feed').textContent,/待入库\.pdf.*已入库\.pdf.*工程图\.pdf/s);
  const buttons=Array.from(w.document.querySelectorAll('#feed a.button:not(.secondary)'));
  assert.deepEqual(buttons.map(a=>new URL(a.href).searchParams.get('snapshot_id')),['snap1','snap2','snap3']);
  assert.match(buttons[0].textContent,/整表核对并入库/);
  assert.match(buttons[1].textContent,/整表修改/);
  assert.match(buttons[2].textContent,/查看资料与图片/);
  assert.match(buttons[2].href,/slope-library\.html/);
});

test('a missing selected report never links to a different report for editing',async t=>{
  const {$}=await recognition(t,'document=missing&tab=library',mixedReceipt);
  assert.equal($('#feed a[href*="library-batch"]'),null);
  const url=new URL($('#feed a[href*="slope-library"]').href);
  assert.equal(url.searchParams.get('document'),'missing');
  assert.equal(url.searchParams.has('snapshot_id'),false);
});

test('a partial save leaves the successful report accessible and explains how to retry the failed one',async t=>{
  const {$}=await recognition(t,'tab=library',{snapshots:[mixedReceipt.snapshots[0]],errors:[{document:'遗漏.pdf',reason:'文件被占用'}]});
  assert.match($('#feed [role=alert]').textContent,/遗漏\.pdf.*文件被占用/);
  assert.match($('#feed a[href*="slope-library"]').textContent,/重试/);
  assert.equal(new URL($('#feed a[href*="library-batch"]').href).searchParams.get('snapshot_id'),'snap1');
});

async function library(t,{query='?run=r&route=agent&document=d2',preview,related=[]}={}){
  const posts=[],reads=[];
  let linked=false;
  const getJson=async u=>{
    reads.push(u);
    const id=u.searchParams.get('binding_id');
    if(u.pathname.endsWith('/identity')){
      if(preview)return preview(id);
      return {binding:{id,revision:0},related:[{id,revision:0},...related],
        source:{attributes:{route_code:'G347',start_station_m:1200,end_station_m:1300},conflicts:[]},candidates:[]};
    }
    if(u.searchParams.has('snapshot_id')){
      const cases=['a','b','c'].map(id=>({id,label:'边坡 '+id,member_ids:[id],slope_id:id==='a'?'s1':id==='b'&&linked?'s2':null}));
      return {document:{id:u.searchParams.get('snapshot_id'),name:'第二份.pdf',slope_groups:cases,facts:3},
        sources:cases.map(c=>({...c,identity_ready:!!c.slope_id,history:[],versions:[]}))};
    }
    return {slopes:[{id:'s1',name:'边坡 a'}],snapshots,receipts:[{status:'stored',snapshots}]};
  };
  const p=await page(t,'slope-library',query,getJson,async(url,{body})=>{
    posts.push(body);linked=true;return {slope:{id:'s2',name:'边坡 b'}};
  });
  return {...p,posts,reads};
}

test('library batch menu retains readable button colors when collapsed and expanded',async t=>{
  const {w,$}=await page(t,'slope-library','',async()=>({
    slopes:[],snapshots:[{id:'doc',name:'report.pdf',recognized_slopes:2}]
  }));
  const css=Array.from(w.document.querySelectorAll('link[rel=stylesheet]'),
    link=>web(path.basename(new URL(link.href).pathname))).join('\n');
  // jsdom does not resolve custom properties in background declarations.
  const palette=new Map(Array.from(css.matchAll(/(--[\w-]+):\s*(#[\da-f]+)\b/gi),m=>[m[1],m[2]]));
  const style=w.document.createElement('style');
  style.textContent=css.replace(/var\((--[\w-]+)\)/g,(value,key)=>palette.get(key)||value);
  w.document.head.append(style);
  function luminance(rgb){
    const channels=rgb.match(/[\d.]+/g).map(Number);
    assert.equal(channels[3]??1,1,'expected an opaque button');
    return channels.slice(0,3).reduce((sum,c,i)=>{
      const x=c/255;
      return sum+[.2126,.7152,.0722][i]*(x<=.04045?x/12.92:((x+.055)/1.055)**2.4);
    },0);
  }
  const menu=$('.batch-choose');
  for(const open of [false,true]){
    menu.open=open;
    for(const button of [menu.querySelector('summary'),$('#counts button'),$('#deleteVisibleSlopes')]){
      const s=w.getComputedStyle(button);
      const a=luminance(s.color),b=luminance(s.backgroundColor);
      assert.equal(Number(s.opacity||1),1);
      assert.ok((Math.max(a,b)+.05)/(Math.min(a,b)+.05)>=4.5,button.textContent);
    }
  }
});

test('old document links open the first pending slope, require confirmation and stay on the saved slope',async t=>{
  const {w,$,posts}=await library(t,{related:[{id:'c',revision:0}]});
  assert.equal(new URL(w.location.href).searchParams.get('snapshot_id'),'snap2');
  assert.equal($('#caseSelect').value,'b');
  assert.match($('#detail a[href*="library-batch"]').textContent,/整表核对并入库/);
  assert.equal($('#caseIdentity details').open,true);
  assert.match($('#caseIdentity').textContent,/K1\+200/);
  assert.match($('#caseIdentity').textContent,/原文待核对：左右侧/);
  $('[data-choice="__new"]').click();await tick();
  assert.equal($('#newName').value,'边坡 b');
  assert.equal($('#new-side').value,'');
  assert.equal($('#includeRelated').disabled,true);
  assert.equal($('#confirm').checked,false);
  $('#actor').value='测试人';$('#reason').value='原文核对';
  $('#saveBinding').click();await tick();assert.equal(posts.length,0);
  $('#confirm').click();$('#saveBinding').click();await tick();await tick();
  assert.equal(posts.length,1);
  assert.equal(posts[0].binding_id,'b');assert.equal(posts[0].include_related,false);
  assert.equal($('#caseSelect').value,'b');
  assert.equal($('.case-status [data-field-slope]').getAttribute('href'),'./field.html?slope_id=s2');
  const dossier=new URL($('.case-status [data-dossier]').href);
  assert.equal(dossier.searchParams.get('slope_id'),'s2');
  assert.equal(dossier.searchParams.get('snapshot'),'snap2');
  assert.equal(dossier.searchParams.get('case'),'b');
  assert.equal(dossier.searchParams.has('review_binding'),false);
  $('[data-case="c"]').click();await tick();
  assert.equal($('.case-status [data-field-slope]'),null);
  assert.equal(new URL(w.location.href).searchParams.get('case'),'c');
});

test('missing requested document never silently falls back to another PDF',async t=>{
  const {$,reads}=await library(t,{query:'?run=r&document=gone'});
  assert.match($('#detail').textContent,/找不到这份识别资料/);
  assert.equal(reads.some(u=>u.searchParams.has('snapshot_id')),false);
});

test('a filed slope with several related objects has one dossier and one report table',async t=>{
  const snapshot={id:'snap',name:'工程资料.pdf',facts:4,recognized_slopes:1,linked_slopes:1,
    slope_groups:[{id:'a',label:'边坡 A',member_ids:['a','wall'],slope_id:'s1',adopted_fields:3}]};
  const {w,$}=await page(t,'slope-library','?snapshot_id=snap&hybrid_case=study',async u=>{
    if(u.pathname.endsWith('/hybrid-case'))return {case:{case_id:'study',slope_id:'s1'}};
    if(u.searchParams.get('snapshot_id'))return {document:snapshot,
      sources:['a','wall'].map(id=>({id,label:id,slope_id:'s1',identity_ready:true,history:[],versions:[]}))};
    return {slopes:[{id:'s1',name:'边坡 A'}],snapshots:[snapshot]};
  });
  assert.equal(w.document.querySelectorAll('#detail .library-source').length,2);
  assert.equal(w.document.querySelectorAll('#detail [data-dossier]').length,1);
  assert.equal(w.document.querySelectorAll('#detail a[href*="library-batch"]').length,1);
  assert.equal(new URL($('[data-dossier]').href).searchParams.get('hybrid_case'),'study');
  assert.match($('#detail a[href*="library-batch"]').textContent,/整表修改/);
  assert.match($('.batch-choose a').textContent,/整表修改/);
  assert.doesNotMatch($('#detail').textContent,/核对属性|待核对|核对并入库/);
});

test('delayed identity suggestions cannot replace another slope or confirm a match',async t=>{
  let resolve;
  const pending=new Promise(r=>{resolve=r;});
  const position={route_code:'G351',side:'右侧',start_station_m:5010,end_station_m:5090};
  const {w,$,posts}=await library(t,{preview:id=>id==='b'?pending:{
    binding:{id,revision:1},related:[],source:{attributes:position,conflicts:[]},
    candidates:[{slope_id:'s1',name:'边坡 a',position_status:'位置一致',
      reasons:['路线一致','左右侧一致','桩号范围一致'],conflicts:[],attributes:position}]
  }});
  $('[data-case="c"]').click();await tick();
  resolve({source:{attributes:{route_code:'G347'},conflicts:[]},candidates:[]});await tick();
  assert.match($('#caseIdentity').textContent,/G351/);
  assert.doesNotMatch($('#caseIdentity').textContent,/G347/);
  $('[data-choice="s1"]').click();await tick();
  assert.equal($('#bindTarget').value,'s1');
  assert.equal($('#confirm').checked,false);assert.equal(posts.length,0);
  $('#confirm').click();$('#bindTarget').value='__new';
  $('#bindTarget').dispatchEvent(new w.Event('change'));
  await tick();assert.equal($('#confirm').checked,false);
});

test('the saved dossier provides both a field view and professional assessment history',async t=>{
  const {$}=await page(t,'slope-library','?slope_id=s2',async u=>{
    const slope={id:'s2',name:'测试边坡',identity_status:'confirmed'};
    if(u.searchParams.get('slope_id'))return {slope,sources:[],identity:{attributes:{},history:[]}};
    return {slopes:[slope],unassigned:[],snapshots:[]};
  });
  assert.equal($('[data-field-slope]').getAttribute('href'),'./field.html?slope_id=s2');
  assert.match($('#detail a[href*="library-batch"]').textContent,/整表修改属性/);
  assert.equal(new URL($('#detail a[href*="library-batch"]').href).searchParams.get('slope_id'),'s2');
  assert.ok($('#attributes[data-attribute-panel]'));
  assert.equal($('#assessmentContinuation a').getAttribute('href'),'./slope-assessment.html?slope_id=s2&suggest=1&history=latest');
});

test('a legacy dossier awaiting identity confirmation does not point to an unavailable field record',async t=>{
  const {$}=await page(t,'slope-library','?slope_id=old',async u=>{
    const slope={id:'old',name:'旧档案',identity_status:'pending'};
    if(u.searchParams.get('slope_id'))return {slope,sources:[],identity:{attributes:{},history:[]}};
    return {slopes:[slope],unassigned:[],snapshots:[]};
  });
  assert.equal($('[data-field-slope]'),null);
  assert.match($('.identity-title').textContent,/核对边坡信息后/);
  assert.ok($('#editIdentity'));
});

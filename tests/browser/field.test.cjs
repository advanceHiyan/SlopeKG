const assert = require('node:assert/strict');
const {test} = require('node:test');
const {JSDOM} = require('jsdom');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {locationOf, matches, answer, excerpts} = require('../../web/field-lookup');
const read = file => readFileSync(path.resolve(__dirname,'../../web',file),'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));

const slope = {id:'s1',name:'左侧边坡',identity:{revision:2,attributes:{
  route_code:'G209',start_station_m:2388976,end_station_m:2389036,side:'左侧'}}};
const row = {source_hash:'abc',page:7,quote:'雨季期间有崩塌',field:'变形破坏现象',label:'边坡',
  source_kind:'document_excerpt',identity_ready:true,admissible:true};

test('matches the entire chainage interval across kilometres; side and route must agree', () => {
  const p = locationOf(slope);
  assert.equal(p.range, 'K2388+976 – K2389+036');
  for (const q of ['G209','g209 k2389+010 左侧','K2388+976','２３８９＋０３６','2389010',
                    '2389公里10米','G209 2389+010','G209 K2388+976-K2389+036 左侧边坡']) {
    assert.ok(matches(p,q),q);
  }
  for (const q of ['G209 K2389+010 右侧','G209 K2389+037','K2388+975','G20 K2389+010','G347','K2389+1000']) {
    assert.ok(!matches(p,q),q);
  }
  assert.ok(matches(locationOf({name:'G209 右侧'}),'右侧'));
  assert.ok(matches(locationOf({name:'左家沟',identity:{attributes:{side:'右侧'}}}),'左家沟'));
});

test('rejects unresolved, unadopted or conflicting excerpts and deduplicates the same page', () => {
  assert.deepEqual(excerpts([row,row,{...row,page:-1},{...row,identity_ready:false},
    {...row,issues:['冲突']},{...row,admissible:false},{...row,source_kind:'field_observation'}]),[row]);
  const wrong = {field:'裂缝 / 宽度',quote:'宽度约1-2m',label:'危岩体W2'};
  assert.deepEqual(answer([wrong],'裂缝').rows,[wrong]);
  assert.deepEqual(answer([row],'以前下雨时什么情况').rows,[]);
  const exact={...row,field_code:'stability.factor',quote:'雨季安全系数，另见裂缝观测表'};
  for(const word of ['安全系数','雨季','裂缝']) assert.deepEqual(answer([row,exact],word).rows.filter(r=>r===exact),[exact]);
  assert.deepEqual(answer([row,exact],'','stability').rows,[exact]);
  assert.deepEqual(answer([row,exact],'stability').rows,[]);
  assert.deepEqual(answer([row,exact],'','cracks').rows,[]);
});

async function page(t, query, request, options={}) {
  const dom = new JSDOM(read('field.html'),{url:'http://slopekg.test/web/field.html'+query,runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window;
  options.prepare?.(w);
  w.HTMLElement.prototype.scrollIntoView=()=>{};
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  w.eval(read('navigation.js'));
  w.eval(read('api.js'));
  w.SlopeKGApi.requestJson=async (u, opts) => {
    if (u==='/api/slope-library') return {slopes:options.slopes || [slope,{id:'s2',name:'无桩号边坡'}]};
    return request(u,opts);
  };
  w.eval(read('field-lookup.js')); w.eval(read('field.js'));
  await tick();
  return id=>w.document.getElementById(id);
}

test('field header keeps feedback and settings available outside the professional workspace',async t=>{
  const $=await page(t,'?q=G209');
  const menu=$('tools'), header=menu.closest('.mast');
  assert.equal(menu.open,false);
  assert.equal(menu.querySelector('summary').getAttribute('aria-label'),'专业工作台');
  assert.equal(menu.querySelector('nav > a').getAttribute('href'),'./pdf-ingestion.html');
  assert.equal($('analysisLink').getAttribute('href'),'./analysis.html');
  assert.equal(header.ownerDocument.querySelector('.app-header, .app-nav, .app-context'),null);
  assert.equal(menu.querySelector('a[href*="settings.html"],.app-feedback'),null);
  assert.equal(header.querySelector('.app-tools .app-feedback[aria-label="提反馈"]').textContent,'反馈');
  assert.ok(header.querySelector('.app-tools .app-settings[aria-label="设置"][title="设置"][href="./settings.html"] svg[aria-hidden=true]'));
});

test('home lists unlocated archives, preserves the query and refuses stale deep links',async t=>{
  const home=await page(t,'');
  assert.equal(home('count').textContent,'2 处');
  assert.match(home('places').textContent,/无桩号边坡/);
  const $=await page(t,'?q=G209');
  assert.equal($('count').textContent,'1 处');
  assert.match($('places').querySelector('a').href,/q=G209&slope_id=s1/);
  const old=await page(t,'?slope_id=deleted');
  assert.match(old('lookup').textContent,/找不到/);
  assert.ok(old('detail').hidden);
});

test('field reports stay scoped to the chosen slope and do not accept late responses',async t=>{
  const pending=[];
  const $=await page(t,'?slope_id=s1',u=>{
    if (u.includes('field-notes')) return {slope_id:'s1',identity_revision:2,records:[],version:'v'};
    return new Promise(resolve=>pending.push(resolve));
  });
  $('refresh').click();
  pending[1]({slope_id:'s1',identity_revision:2,evidence:[{...row,quote:'雨季 <script>无脚本</script>'}]});
  await tick();
  pending[0]({slope_id:'s1',identity_revision:2,evidence:[row]});
  await tick();
  assert.equal($('history').querySelector('script'),null);
  assert.match($('history').textContent,/无脚本/);
  assert.equal($('report').disabled,false);
  assert.equal(new URL($('toLibrary').href).search,'?slope_id=s1');
  $('refresh').click();
  pending[2]({slope_id:'s1',identity_revision:3,evidence:[row]});
  await tick();
  assert.match($('history').textContent,/有变化/);
  assert.ok($('questions').hidden);
});

test('site note submits only once and clearly indicates it has not been sent',async t=>{
  const calls=[];
  const $=await page(t,'?slope_id=s1',(url,opts)=>{
    const data={slope_id:'s1',identity_revision:2,records:[],version:'1'};
    if(url.includes('field-notes')){
      if(opts){ calls.push({url,opts}); data.records.push({...opts.body,status:'pending'}); }
      return data;
    }
    return {...data,evidence:[]};
  });
  $('report').click();
  $('phenomena').querySelector('button').click();
  $('entry').elements.part.value='坡底';
  $('entry').elements.observer.value='验收';
  $('save').click();$('save').click();
  await tick();
  assert.equal(calls.length,1);
  assert.equal(calls[0].url,'/api/slope-library/field-notes?slope_id=s1');
  assert.equal(calls[0].opts.body.version,'1');
  assert.match($('notes').textContent,/未对外发送.*已上报，待处理.*路上有落石/);
  assert.ok(!$('latest').hidden);
});

test('查边坡只请求当前档案的现场记录和报告摘录',async t=>{
  const seen=[];
  const $=await page(t,'?slope_id=s1',url=>{
    seen.push(url);
    return {slope_id:'s1',identity_revision:2,version:'1',records:[],evidence:[]};
  });
  assert.deepEqual(seen.sort(),['/api/professional/field?slope_id=s1','/api/slope-library/field-notes?slope_id=s1']);
  assert.equal($('analysisLink').getAttribute('href'),'./analysis.html?slope_id=s1');
  for(const name of ['toLibrary','libraryLink']){
    const target=new URL($(name).href);
    assert.equal(target.pathname,'/web/slope-library.html');
    assert.equal(target.search+target.hash,'?slope_id=s1#attributes');
  }
});

function fillNote($){
  $('report').click();
  const fields=$('entry').elements;
  fields.part.value='坡脚';
  fields.description.value='路面有小石块';
  fields.observer.value='测试观察人';
  fields.observed_at.value='2025-10-01';
}
test('a field conflict keeps every input, reloads without posting and needs an explicit retry',async t=>{
  const writes=[];
  const $=await page(t,'?slope_id=s1',(url,opts)=>{
    const data={slope_id:'s1',identity_revision:2,records:[],version:writes.length?'new':'old'};
    if(opts){
      writes.push(opts.body);
      if(writes.length===1)throw Object.assign(Error('changed'),{status:409});
      data.records.push({...opts.body,status:'pending'});
    }
    return data;
  });
  fillNote($);
  $('save').click();await tick();
  assert.equal($('save').disabled,true);
  assert.equal($('refreshNotes').hidden,false);
  $('refreshNotes').click();await tick();
  assert.equal($('observation').open,false);
  assert.equal(writes.length,1);
  assert.match($('report').textContent,/继续填写/);
  $('report').click();
  for(const key of ['part','description','observed_at','observer']){
    assert.equal($('entry').elements[key].value,writes[0][key]);
  }
  assert.equal($('refreshNotes').hidden,true);
  $('save').click();await tick();
  assert.equal(writes.length,2);
  assert.deepEqual({...writes[1]},{...writes[0],version:'new'});
  $('report').click();
  assert.equal($('entry').elements.description.value,'');
});

test('unknown receipt warns on a matching note and never replays the write on refresh',async t=>{
  const writes=[];
  const $=await page(t,'?slope_id=s1',(url,opts)=>{
    if(opts){writes.push(opts.body);throw Error('timeout');}
    return {slope_id:'s1',identity_revision:2,records:writes,version:'new'};
  });
  fillNote($);$('save').click();await tick();
  $('observation').querySelector('[data-close]').click();
  $('refresh').click();await tick();
  assert.match($('notes').textContent,/避免重复保存/);
  $('report').click();assert.equal($('entry').elements.description.value,'路面有小石块');
  assert.equal(writes.length,1);
});

test('a changed identity blocks resubmission of a previous field draft',async t=>{
  let writes=0;
  const $=await page(t,'?slope_id=s1',(url,opts)=>{
    if(opts){writes++;throw Object.assign(Error('changed'),{status:409});}
    return {slope_id:'s1',identity_revision:writes?3:2,records:[],version:'v'};
  });
  fillNote($);$('entry').elements.description.value='坡脚 <img src=x> 渗水';$('save').click();await tick();
  $('refreshNotes').click();await tick();
  assert.equal($('report').disabled,true);
  assert.match($('notes').textContent,/信息有变化/);
  assert.match($('notes').textContent,/坡脚 <img src=x> 渗水/);
  assert.equal($('notes').querySelector('img'),null);
  assert.equal(writes,1);
});

test('a failed conflict refresh retries only reads in place and keeps the same draft',async t=>{
  let writes=0,offline=true;
  const $=await page(t,'?slope_id=s1',(url,opts)=>{
    if(opts){writes++;throw Object.assign(Error('changed'),{status:409});}
    if(writes && offline && url.includes('field-notes'))throw Error('offline');
    return {slope_id:'s1',identity_revision:2,records:[],version:'v'};
  });
  fillNote($);$('save').click();await tick();
  $('refreshNotes').click();await tick();
  assert.equal($('report').disabled,true);
  offline=false;$('notes').querySelector('[data-refresh-records]').click();await tick();
  $('report').click();
  assert.equal($('entry').elements.description.value,'路面有小石块');
  assert.equal(writes,1);
});

async function draftPage(t,{id='s1',revision=2,version='v',session,local,records=[],blocked=false,fail=false}={}){
  const writes=[];
  let w;
  const $=await page(t,'?slope_id='+id,async(url,options)=>{
    if(options){
      writes.push(options.body);
      if(fail)throw Error('unknown receipt');
    }
    return {slope_id:id,identity_revision:revision,records,version,evidence:[]};
  },{slopes:[{...slope,id,identity:{...slope.identity,revision}}],prepare(win){
    w=win;
    Object.defineProperty(w,'crypto',{value:require('node:crypto').webcrypto});
    Object.assign(w,{TextEncoder,TextDecoder});
    if(blocked)for(const key of ['sessionStorage','localStorage']){
      Object.defineProperty(w,key,{get(){throw Error('blocked');}});
    }
    if(session)Object.defineProperty(w,'sessionStorage',{value:session});
    if(local)Object.defineProperty(w,'localStorage',{value:local});
  }});
  $('report').click();
  const fields=$('entry').elements;
  function type(name,value){
    const el=fields[name];el.value=value;
    for(const event of ['input','change'])el.dispatchEvent(new w.Event(event,{bubbles:true}));
  }
  function fill(){
    type('part','坡脚');type('description','模拟碎石 <img>');type('observed_at','2025-01-10');
  }
  const protect=async(action='protectDraft',secret='test-key-1234')=>{
    $('draftOptions').open=true;
    $('draftSecret').value=secret;
    await $(action).onclick();
  };
  return {w,$,type,fields,fill,protect,writes};
}
const privateKeys=storage=>Object.keys(storage).filter(k=>k.startsWith('slopekg.field.private.'));
const tabKeys=storage=>Object.keys(storage).filter(k=>k.startsWith('slopekg.field.tab.'));
async function settled(condition){
  for(let i=0;i<250;i++){
    if(condition())return;
    await new Promise(resolve=>setTimeout(resolve,10));
  }
  assert.fail('draft state did not settle');
}

test('refresh offers a tab draft only after entering the same observer for the same slope',async t=>{
  const a=await draftPage(t);
  a.type('observer','核对甲');a.fill();
  a.$('phenomena').querySelector('button').click();
  const session=a.w.sessionStorage,local=a.w.localStorage;
  assert.equal(tabKeys(session).length,1);assert.equal(local.length,0);
  a.w.dispatchEvent(new a.w.Event('pagehide'));
  assert.equal(a.fields.observer.value,'');assert.equal(a.fields.description.value,'');
  for(const other of [{id:'s2',session},{session:undefined}]){
    const page=await draftPage(t,{...other,local});
    page.type('observer','核对甲');
    assert.equal(page.$('restoreDraft').hidden,true);
  }
  const b=await draftPage(t,{session,local});
  assert.equal(b.fields.observer.value,'');
  b.type('observer','核对乙');assert.equal(b.$('restoreDraft').hidden,true);
  b.type('observer','核对甲');assert.equal(b.$('restoreDraft').hidden,false);
  assert.equal(b.fields.description.value,'');assert.equal(b.writes.length,0);
  b.$('restoreDraft').click();
  assert.equal(b.fields.part.value,'坡脚');
  assert.equal(b.fields.description.value,'模拟碎石 <img>，路上有落石');
  assert.equal(b.fields.observed_at.value,'2025-01-10');
  assert.equal(b.fields.observer.readOnly,true);
  assert.equal(b.$('entry').querySelector('img'),null);
  b.$('discardDraft').click();b.$('keepDraft').click();assert.equal(tabKeys(session).length,1);
  b.$('discardDraft').click();b.$('discardDraft').click();
  assert.equal(tabKeys(session).length,0);assert.equal(b.fields.description.value,'');
  assert.equal(b.writes.length,0);
});

test('unclaimed drafts cannot be overwritten or silently posted and public feedback never gets a slope ID',async t=>{
  const a=await draftPage(t);a.type('observer','甲');a.fill();
  const session=a.w.sessionStorage,original=session.getItem(tabKeys(session)[0]);
  const b=await draftPage(t,{session});
  b.type('observer','甲');b.type('description','另一记录');b.type('part','坡顶');
  b.$('save').click();await tick();
  assert.equal(b.writes.length,0);assert.equal(session.getItem(tabKeys(session)[0]),original);
  const link=b.w.document.querySelector('.mast .app-tools .app-feedback');
  assert.equal(link.protocol,'https:');
  assert.equal(link.search+link.hash,'');
  assert.match(link.title,/飞书/);
  assert.equal(link.target,'_blank');assert.equal(link.rel,'noopener noreferrer');
});

test('changed position is copy-only, changed versions require review and success clears the submitted draft',async t=>{
  const a=await draftPage(t);a.type('observer','甲');a.fill();
  const session=a.w.sessionStorage;
  const moved=await draftPage(t,{session,revision:3});
  moved.type('observer','甲');moved.$('restoreDraft').click();
  assert.match(moved.$('draftStatus').textContent,/位置已变更/);
  assert.equal(moved.$('save').disabled,true);
  moved.$('save').click();assert.equal(moved.writes.length,0);
  const updated=await draftPage(t,{session,version:'v2'});
  updated.type('observer','甲');updated.$('restoreDraft').click();
  assert.equal(updated.$('draftCheck').hidden,false);
  updated.$('save').click();await tick();assert.equal(updated.writes.length,0);
  updated.$('draftChecked').click();updated.$('save').click();await tick();
  assert.equal(updated.writes.length,1);assert.equal(updated.writes[0].version,'v2');
  assert.equal(tabKeys(session).length,0);
});

test('unknown receipts survive refresh and require a new review, without automatic resubmission',async t=>{
  const a=await draftPage(t,{fail:true});a.type('observer','甲');a.fill();
  a.$('save').click();await tick();
  assert.equal(a.writes.length,1);
  const b=await draftPage(t,{session:a.w.sessionStorage});
  b.type('observer','甲');b.$('restoreDraft').click();
  assert.equal(b.$('draftCheck').hidden,false);
  b.$('save').click();await tick();assert.equal(b.writes.length,0);
  assert.equal(b.$('draftChecked').checked,false);
});

test('blocked storage leaves ordinary reporting available and signals failed auto-save',async t=>{
  const a=await draftPage(t,{blocked:true});
  a.type('observer','甲');a.fill();
  assert.match(a.$('draftStatus').textContent,/未允许暂存/);
  a.$('save').click();await tick();assert.equal(a.writes.length,1);
});

test('optional local encryption survives tab closure and binds to slope, name and secret',async t=>{
  const a=await draftPage(t);a.type('observer','合成甲');a.fill();
  const local=a.w.localStorage;
  await a.protect();
  assert.equal(tabKeys(a.w.sessionStorage).length,0);
  assert.equal(privateKeys(local).length,1);
  assert.equal(a.$('draftSecret').value,'');
  a.type('description','更新中的现场值');a.type('description','末次现场值');
  await settled(()=>a.$('draftStatus').textContent.includes('已加密暂存'));
  assert.doesNotMatch(JSON.stringify(local),/合成甲|坡脚|现场值|2025-01-10|test-key-1234/);
  a.$('observation').querySelector('[data-close]').click();
  assert.equal(a.fields.description.value,'');assert.equal(a.fields.observer.value,'');
  for(const [id,name,secret] of [['s2','合成甲'],['s1','合成乙'],['s1','合成甲','wrong-key']]){
    const b=await draftPage(t,{id,local});
    b.type('observer',name);await b.protect('unlockDraft',secret);
    assert.match(b.$('draftStatus').textContent,/未找到匹配/);
    assert.equal(b.fields.description.value,'');assert.equal(b.writes.length,0);
  }
  const b=await draftPage(t,{local});
  b.type('observer','合成甲');await b.protect('unlockDraft');
  assert.equal(b.fields.description.value,'末次现场值');
  assert.equal(b.writes.length,0);
  b.$('save').click();await settled(()=>!b.$('observation').open);
  assert.equal(privateKeys(local).length,0);
  assert.deepEqual({...b.writes[0]}, {observer:'合成甲',description:'末次现场值',observed_at:'2025-01-10',part:'坡脚',version:'v'});
});

test('parallel tabs cannot overwrite or delete an updated encrypted draft',async t=>{
  const a=await draftPage(t);a.type('observer','合成甲');await a.protect();a.fill();
  await settled(()=>a.$('draftStatus').textContent.includes('已加密暂存'));
  const local=a.w.localStorage, b=await draftPage(t,{local});
  b.type('observer','合成甲');await b.protect('unlockDraft');
  b.type('part','坡顶');await settled(()=>b.$('draftStatus').textContent.includes('已加密暂存'));
  const newer=local.getItem(privateKeys(local)[0]);
  a.type('description','旧表修改');await settled(()=>a.$('save').disabled);
  a.$('discardDraft').click();a.$('discardDraft').click();
  assert.equal(local.getItem(privateKeys(local)[0]),newer);
  b.$('discardDraft').click();b.$('discardDraft').click();
  assert.equal(privateKeys(local).length,0);
  assert.equal(a.writes.length+b.writes.length,0);
});

test('expiry cleanup only touches managed drafts',async t=>{
  const a=await draftPage(t);a.type('observer','合成甲');a.fill();
  const session=a.w.sessionStorage,local=a.w.localStorage;
  session.setItem(tabKeys(session)[0],JSON.stringify({expires:0}));
  local.setItem('slopekg.field.private.v1:old',JSON.stringify({expires:1}));
  local.setItem('unrelated','keep');session.setItem('unrelated','keep');
  const b=await draftPage(t,{session,local});
  b.type('observer','合成甲');
  assert.equal(b.$('restoreDraft').hidden,true);
  assert.equal(privateKeys(local).length,0);assert.equal(tabKeys(session).length,0);
  assert.equal(local.getItem('unrelated'),'keep');assert.equal(session.getItem('unrelated'),'keep');
});

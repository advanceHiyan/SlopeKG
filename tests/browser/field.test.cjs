const assert = require('node:assert/strict');
const {test} = require('node:test');
const {JSDOM} = require('jsdom');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {locationOf, matches, answer, excerpts, reviewState} = require('../../web/field-lookup');
const read = file => readFileSync(path.resolve(__dirname,'../../web',file),'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));

const slope = {id:'s1',name:'左侧边坡',identity_status:'confirmed',identity:{revision:2,attributes:{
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
  assert.ok(!matches(locationOf({name:'G209 右侧'}),'右侧'));
});

test('rejects unresolved, unadopted or conflicting excerpts and deduplicates the same page', () => {
  assert.deepEqual(excerpts([row,row,{...row,page:-1},{...row,identity_ready:false},
    {...row,issues:['冲突']},{...row,admissible:false},{...row,source_kind:'field_observation'}]),[row]);
  const wrong = {field:'裂缝 / 宽度',quote:'宽度约1-2m',label:'危岩体W2'};
  assert.deepEqual(answer([wrong],'裂缝').rows,[]);
  assert.deepEqual(answer([row],'今天下雨能过吗').rows,[]);
  assert.deepEqual(answer([row],'以前下雨时什么情况').rows,[row]);
  assert.deepEqual(answer([row],'公路照明').rows,[]);
  const rock = {...row,label:'危岩体',quote:'暴雨工况 1.09 欠稳定'};
  assert.match(answer([rock],'rain').text,/只针对危岩/);
  assert.doesNotMatch(answer([{...rock,label:'其他'}],'rain').text,/评为/);
  assert.match(answer([{...row,field:'防治建议',quote:'建议挂网'}],'protection').text,/验收/);
});

test('outdated assessments, follow-ups, failed runs and reviews remain distinct', () => {
  const data = {results:[{result_id:'1',status:'completed'},{question:'追问',status:'failed'}],reviews:[]};
  assert.match(reviewState(data),/待复核/);
  data.reviews.push({result_id:'1',decision:'needs_evidence'});
  assert.match(reviewState(data),/补充/);
  data.reviews.push({result_id:'1',decision:'agree'});
  assert.match(reviewState(data),/历史研判已复核/);
  data.results.push({result_id:'2',status:'failed'});
  assert.match(reviewState(data),/未成功/);
  assert.match(reviewState({...data,stale_reasons:['规则变化']}),/重新核对/);
});

async function page(t, query, request, cases=[]) {
  const dom = new JSDOM(read('field.html'),{url:'http://slopekg.test/web/field.html'+query,runScripts:'outside-only'});
  t.after(()=>dom.window.close());
  const w=dom.window;
  w.HTMLElement.prototype.scrollIntoView=()=>{};
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  w.eval(read('api.js'));
  w.SlopeKGApi.requestJson=async (u, opts) => {
    if (u==='/api/slope-library') return {slopes:[slope,{id:'s2',name:'未确认',identity_status:'pending'}]};
    if (u.includes('hybrid-history')) return {cases};
    return request(u,opts);
  };
  w.eval(read('field-lookup.js')); w.eval(read('field.js'));
  await tick();
  return id=>w.document.getElementById(id);
}

test('home lists only confirmed slopes, preserves the query and refuses stale deep links',async t=>{
  const $=await page(t,'?q=G209');
  assert.equal($('count').textContent,'1 处');
  assert.match($('places').querySelector('a').href,/q=G209&slope_id=s1/);
  const old=await page(t,'?slope_id=s2');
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
  assert.match($('toReview').href,/slope_id=s1&suggest=1&history=latest/);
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

test('field review links resume the last case for this slope and ignore a mismatched response',async t=>{
  for(const resultSlope of ['s1','s2']){
    const $=await page(t,'?slope_id=s1',url=>url.includes('hybrid-case') ?
      {case:{case_id:'c1',slope_id:resultSlope},results:[{status:'calculated'}]} :
      {slope_id:'s1',identity_revision:2,version:'1',records:[],evidence:[]},[{case_id:'c1'}]);
    for(const name of ['toReview','reviewLink']){
      assert.deepEqual(Object.fromEntries(new URL($(name).href).searchParams),
        {slope_id:'s1',suggest:'1',history:'latest'});
    }
    if(resultSlope==='s1'){
      assert.match($('reviewState').textContent,/试算结果/);
      assert.match($('toReview').textContent,/最近一次/);
    } else assert.match($('reviewState').textContent,/读不到/);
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

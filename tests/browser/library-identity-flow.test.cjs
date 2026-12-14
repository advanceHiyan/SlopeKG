const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const path=require('node:path');
const {JSDOM,VirtualConsole}=require('jsdom');
const web=name=>readFileSync(path.resolve(__dirname,'../../web',name),'utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));

function fact(page,quote,field='左右侧'){
  return {raw:{field,value:'原值'},issues:[],evidence:[{physical_page:page,quote}]};
}
function source(id,label,kind,facts=[]){
  return {id,label,revision:1,history:[],versions:[{id:'a',errors:[],figures:[],route:'agent',
    document:'模拟资料',pdf_url:'/source',object:{kind,facts}}]};
}
function documentData(id,groups,sources){
  const cases=groups.map(([first,...others])=>({id:first,label:first,member_ids:[first,...others]}));
  return {document:{id,name:id,slope_groups:cases,recognized_slopes:cases.length,facts:sources.reduce((n,s)=>n+s.versions[0].object.facts.length,0)},sources};
}
async function page(t,documents,{query='?snapshot_id=a',session,related=[],conflicts=[],side_evidence=[],position={},candidates}={}){
  const faults=[],posts=[],vc=new VirtualConsole();
  vc.on('jsdomError',err=>faults.push(err.message));
  const dom=new JSDOM(web('slope-library.html'),{url:'http://slopekg.test/web/slope-library.html'+query,
    runScripts:'outside-only',virtualConsole:vc});
  const w=dom.window,$=sel=>w.document.querySelector(sel);
  if(session)Object.defineProperty(w,'sessionStorage',{value:session});
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  w.HTMLElement.prototype.scrollIntoView=function(){};
  w.eval(web('api.js'));w.SlopeKGNav={withReturn:x=>x};
  w.SlopeKGApi.requestJson=async(url,opts)=>{
    if(opts.body.operation==='preview'){
      const record={field:'坡高',object:'坡顶',value:10,unit:'m',references:[{page:1,quote:'<img>原页'}],source_hash:'a'.repeat(64)};
      if(opts.body.create)return {version:'draft',create:true,name:opts.body.name,identity:opts.body.identity,members:1,
        rows:[{id:'draft1',after:record,field_label:'坡高',choices:['keep','add'],default:'keep'},
          {id:'draft2',after:{...record,field:'控制点'},choices:['keep'],blocker:'未对应字典字段',default:'keep'}]};
      return {version:'v',name:'合成档案',members:1,assessments:[{kind:'hybrid_case',id:'c1',at:'2025-01-01',records:['r']}],
        rows:[{id:'x',status:'conflict',before:[{...record,adopted:true}],after:{...record,value:12},record_id:'r',choices:['keep','replace','separate'],default:'keep'},
              {id:'y',status:'new',before:[],after:record,choices:['keep','add'],default:'add'},
              {status:'old',before:[record],after:null}]};
    }
    posts.push(opts.body);return {slope:{id:'s1',name:'合成档案'}};
  };
  w.SlopeKGApi.getJson=async url=>{
    const u=new URL(url,w.location.href),id=u.searchParams.get('binding_id');
    if(id)return {binding:{id,revision:1},related:[id,...related].map(id=>({id,revision:1})),
      source:{attributes:{route_code:'G112',start_station_m:8100,end_station_m:8300,...position},conflicts,side_conflict:!!side_evidence.length,side_evidence},
      candidates:candidates??[{slope_id:'s1',name:'合成档案',attributes:{side:'左侧'},revision:1,reasons:['桩号一致'],conflicts:[]}]};
    if(u.searchParams.has('snapshot_id'))return documents[u.searchParams.get('snapshot_id')];
    return {snapshots:Object.values(documents).map(d=>d.document),
      slopes:candidates?.map(c=>({id:c.slope_id,name:c.name}))??[{id:'s1',name:'合成档案'}],unassigned:[]};
  };
  t.after(()=>{dom.window.close();assert.deepEqual(faults,[]);});
  w.eval(web('library-merge.js'));w.eval(web('slope-library.js'));await tick();await tick();
  return {w,$,posts};
}

function locationMatch(id,status,extra={}){
  return {slope_id:id,name:'档案 '+id,attributes:{route_code:'G112',start_station_m:8100,end_station_m:8300,side:'左侧'},
    position_status:status,revision:1,reasons:['路线一致','桩号范围一致','左右侧一致'],conflicts:[],...extra};
}

test('one matching position still requires a deliberate choice and manual confirmation',async t=>{
  const {$,posts}=await page(t,{a:documentData('a',[['one']],[source('one','工点甲','slope')])},
    {position:{side:'左侧'},candidates:[locationMatch('m','位置一致')]});
  assert.match($('#caseIdentity .position-counts').textContent,/位置一致 1 处/);
  assert.match($('#caseIdentity').textContent,/位置一致仍需核对/);
  assert.match($('#caseIdentity .position-summary').textContent,/G112 K8\+100～K8\+300 左侧.*桩号范围一致/);
  assert.equal($('#bindDialog').open,false);
  $('#caseIdentity [data-bind]:not([data-choice])').click();await tick();
  assert.match($('#identityMatches .position-counts').textContent,/位置一致 1 处/);
  assert.equal($('#bindTarget').value,'');
  assert.equal($('#saveBinding').disabled,true);
  $('#identityMatches [data-target="m"]').click();await tick();
  assert.equal($('#bindTarget').value,'m');
  assert.equal($('#bindTarget').selectedOptions[0].textContent,'档案 m');
  assert.match($('#identityDifferences').textContent,/位置一致.*档案 m/);
  assert.equal($('#confirm').checked,false);assert.equal(posts.length,0);
});

test('a shortcut no longer suggests a location after a concurrent update',async t=>{
  const candidates=[locationMatch('a','位置一致',{name:'同名边坡'}),locationMatch('b','待核对',{name:'同名边坡'})];
  const {$,posts}=await page(t,{a:documentData('a',[['one']],[source('one','工点甲','slope')])},
    {position:{side:'左侧'},candidates});
  candidates[1].position_status='位置一致';
  $('#caseIdentity [data-choice="a"]').click();await tick();
  assert.match($('#identityMatches').textContent,/位置一致 2 处/);
  assert.match($('#identityMatches').textContent,/重新选择/);
  assert.equal($('#bindTarget').value,'');
  assert.notEqual($('#bindTarget option[value=a]').textContent,$('#bindTarget option[value=b]').textContent);
  assert.equal($('#saveBinding').disabled,true);
  $('#cancel').click();
  candidates[0].position_status='待核对';
  $('#caseIdentity [data-choice="a"]').click();await tick();
  assert.equal($('#bindTarget').value,'');
  assert.equal($('#saveBinding').disabled,true);
  assert.equal(posts.length,0);
});

test('a disjoint range is distinct from a matching location in both views',async t=>{
  const mismatch=locationMatch('other','有冲突',{name:'同路 <img>',reasons:['名称相近，仅供核对'],
    attributes:{route_code:'G112',side:'左侧',start_station_m:9100,end_station_m:9300},conflicts:['桩号范围不重合']});
  const {$,posts}=await page(t,{a:documentData('a',[['one']],[source('one','工点乙','slope')])},
    {position:{side:'左侧'},candidates:[mismatch,locationMatch('same','位置一致')]});
  assert.equal($('#caseIdentity [data-choice="other"]'),null);
  $('#caseIdentity [data-choice="same"]').click();await tick();
  for(const host of ['#caseIdentity','#identityMatches']){
    assert.match($(host+' .position-counts').textContent,/位置一致 1 处.*有冲突 1 处/);
    assert.match($(host+' .position-list').textContent,/档案 same.*同路 <img>.*K9\+100～K9\+300.*桩号范围不重合/);
    assert.equal($(host+' img'),null);
  }
  assert.equal($('#bindTarget').value,'same');assert.equal($('#confirm').checked,false);
  assert.equal($('#identityMatches [aria-current="true"]').dataset.target,'same');
  $('#confirm').click();$('#identityMatches [data-target="other"]').click();await tick();
  assert.equal($('#identityMatches [aria-current="true"]').dataset.target,'other');
  assert.equal($('#confirm').checked,false);assert.equal($('#conflictControls').hidden,false);
  assert.match($('#identityDifferences').textContent,/有冲突.*桩号范围不重合/);
  assert.equal(posts.length,0);
});

test('a partial position remains pending and a long candidate list can be fully inspected',async t=>{
  const candidates=Array.from({length:11},(_,i)=>locationMatch('p'+i,'待核对',
    {reasons:['缺少可对照的左右侧'],attributes:{route_code:'G112'}}));
  const {$,posts}=await page(t,{a:documentData('a',[['one']],[source('one','工点丙','slope')])},{candidates});
  assert.match($('#caseIdentity .position-counts').textContent,/待核对 11 处/);
  assert.match($('#caseIdentity .position-summary').textContent,/缺少可对照的左右侧/);
  $('#caseIdentity [data-bind]:not([data-choice])').click();await tick();
  assert.equal($('#bindTarget').value,'');
  assert.equal($('#identityMatches').querySelectorAll('[data-target]').length,11);
  $('#identityMatches details summary').click();
  $('#identityMatches [data-target="p10"]').click();await tick();
  assert.equal($('#bindTarget').value,'p10');
  assert.match($('#identityDifferences').textContent,/待核对/);
  assert.equal(posts.length,0);
});

test('contradictory source wording overrides a previously suggested match and leaves no default',async t=>{
  const {$,posts}=await page(t,{a:documentData('a',[['one']],[source('one','工点丁','slope')])},
    {conflicts:['原文左右侧有矛盾'],candidates:[locationMatch('same','位置一致')]});
  assert.equal($('#caseIdentity [data-choice="same"]'),null);
  $('#caseIdentity [data-bind]:not([data-choice])').click();await tick();
  for(const host of ['#caseIdentity','#identityMatches']){
    assert.match($(host+' .position-counts').textContent,/有冲突 1 处/);
    assert.doesNotMatch($(host+' .position-counts').textContent,/位置一致/);
    assert.match($(host+' .position-list').textContent,/原文左右侧有矛盾/);
  }
  assert.equal($('#bindTarget').value,'');assert.equal($('#saveBinding').disabled,true);
  assert.equal(posts.length,0);
});

test('binding lists the related objects, their own fact counts and the effect of opting out',async t=>{
  const main=source('one','本工点','slope',[fact(1,'坡高','高度'),fact(2,'坡长','长度')]);
  const rock=source('rock','岩体 R1','rock_mass',[fact(3,'一条记录')]);
  const point=source('point','控制点 <GPS>','control_point',[fact(4,'坐标'),fact(5,'备注')]);
  const {$,posts}=await page(t,{a:documentData('a',[['one','rock','point']],[main,rock,point])},
    {related:['rock','point'],position:{side:'左侧'},candidates:[locationMatch('s1','位置一致')]});
  assert.doesNotMatch($('#detail').textContent,/rock_mass|control_point/);
  $('[data-choice="s1"]').click();await tick();
  assert.match($('#bindSource').textContent,/本工点 · 2 条识别值/);
  assert.match($('#relatedLabel').textContent,/2 个相关对象.*3 条识别值/);
  assert.equal($('#relatedDetails').hidden,false);
  assert.match($('#relatedItems').textContent,/岩体 R1 · 1 条识别值.*控制点 <GPS> · 2 条识别值/);
  assert.equal($('#relatedItems gps'),null);
  assert.match($('#relatedImpact').textContent,/3 个对象.*5 条识别值.*取消勾选.*不会自动写入/);
  $('#confirm').click();$('#includeRelated').click();
  assert.equal($('#confirm').checked,false);
  assert.match($('#relatedImpact').textContent,/1 个对象.*2 条识别值.*其余对象维持原归属/);
  assert.equal(posts.length,0);
  $('#saveBinding').click();await tick();
  assert.equal(posts.length,0);
  assert.equal($('#mergePanel img'),null);
  assert.equal($('#mergePanel [data-decision]').value,'keep');
  assert.equal($('#mergePanel [data-decision="1"]').value,'add');
  $('#mergePanel [data-filter=conflict]').click();
  assert.equal($('#mergePanel .merge-row').dataset.category,'conflict');
  const select=$('#mergePanel [data-decision]');
  select.value='replace';select.dispatchEvent(new select.ownerDocument.defaultView.Event('change',{bubbles:true}));
  $('#saveBinding').click();await tick();
  assert.match($('#mergePanel').textContent,/直接引用本次修改属性的有 1 条/);
  $('#mergeBack').click();assert.equal($('#mergePanel [data-decision]').value,'replace');
  $('#saveBinding').click();await tick();
  assert.equal(posts.length,0);
  $('#confirm').click();$('#actor').value='测试人员';$('#reason').value='测试依据';
  $('#saveBinding').click();await tick();
  assert.equal(posts.length,1);assert.equal(posts[0].include_related,false);
  assert.equal(posts[0].decisions.x.action,'replace');
  assert.equal(posts[0].operation,'merge');
});

test('an object outside the current worksite is never offered for a combined operation',async t=>{
  const {$}=await page(t,{a:documentData('a',[['one'],['two']],[source('one','甲','slope'),source('two','乙','slope')])},
    {related:['two'],position:{side:'左侧'},candidates:[locationMatch('s1','位置一致')]});
  $('[data-choice="s1"]').click();await tick();
  assert.equal($('#includeRelated').disabled,true);
  assert.equal($('#includeRelated').checked,false);assert.equal($('#relatedDetails').hidden,true);
});

test('with no worksites, distinguish common-only information, ungrouped objects and a bare attachment',async t=>{
  for(const [kind,pattern] of [['route_segment',/仅有.*公共信息/],['survey_point',/暂未分到具体工点/],['document',/已保存原件/]]){
    const row=source('one','模拟对象',kind);
    if(kind==='document')row.versions[0].object.key='__document__';
    const {$}=await page(t,{a:documentData('a',[],[row])});
    assert.match($('[data-no-worksites]').textContent,pattern);
    assert.doesNotMatch($('#detail').textContent,/0 个识别项/);
    assert.equal($('#detail a[href*=library-batch]'),null);
  }
});

test('document choice and independent scroll positions survive switching, a round trip and explicit deep links',async t=>{
  const docs={};
  for(const id of ['a','b']){
    const keys=['first','second'].map(n=>id+n);
    docs[id]=documentData(id,keys.map(k=>[k]),keys.map(k=>source(k,k,'slope')));
  }
  const {w,$}=await page(t,docs);
  $('[data-case=asecond]').click();await tick();
  for(const link of [$('#detail a[href*=library-batch]'),$('[data-batch-document=a]')]){
    assert.deepEqual(Object.fromEntries(new URL(link.href).searchParams),{snapshot_id:'a',case:'asecond'});
  }
  w.document.documentElement.scrollTop=780;
  $('[data-id=b]').click();await tick();
  assert.equal($('#caseSelect').value,'bfirst');
  assert.equal(new URL($('#detail a[href*=library-batch]').href).searchParams.get('case'),'bfirst');
  assert.equal(new URL($('[data-batch-document=a]').href).searchParams.get('case'),'asecond');
  w.document.documentElement.scrollTop=180;
  $('[data-id=a]').click();await tick();
  assert.equal($('#caseSelect').value,'asecond');assert.equal(w.document.documentElement.scrollTop,780);
  $('[data-id=b]').click();await tick();
  assert.equal($('#caseSelect').value,'bfirst');assert.equal(w.document.documentElement.scrollTop,180);
  const reopened=await page(t,docs,{session:w.sessionStorage});
  assert.equal(reopened.$('#caseSelect').value,'asecond');
  assert.equal(reopened.w.document.documentElement.scrollTop,780);
  const explicit=await page(t,docs,{session:w.sessionStorage,query:'?snapshot_id=a&case=afirst'});
  assert.equal(explicit.$('#caseSelect').value,'afirst');
  assert.equal(explicit.w.document.documentElement.scrollTop,0);
});

test('contradictory excerpts show both original pages and require explicit handling without choosing a side',async t=>{
  const direct=source('one','测试边坡','slope',[fact(2,'右侧'),fact(8,'K8+100～K8+300 左侧 <img>','工程范围')]);
  const {$,posts,w}=await page(t,{a:documentData('a',[['one']],[direct])},{conflicts:['左右侧在原文中有矛盾'],
    side_evidence:[{page:2,side:'右侧',quote:'右侧'},{page:8,side:'左侧',quote:'K8+100～K8+300 左侧 <img>'}]});
  assert.match($('#caseIdentity').textContent,/原文矛盾/);
  assert.match($('#caseIdentity [data-side-evidence]').textContent,/右侧.*第 2 页.*左侧.*第 8 页/);
  assert.equal($('#caseIdentity [data-side-evidence] img'),null);
  assert.equal($('#caseIdentity [data-choice="s1"]'),null);
  $('#caseIdentity [data-choice="__new"]').click();await tick();
  assert.equal($('#new-side').value,'');assert.equal($('#conflictControls').hidden,false);
  assert.match($('#identitySource').textContent,/原文矛盾/);
  assert.ok($('#identitySource a[href$="#page=8"]'));
  $('#bindTarget').value='s1';$('#bindTarget').dispatchEvent(new w.Event('change'));await tick();
  assert.equal($('#conflictControls').hidden,false);assert.equal($('#conflictConfirmed').checked,false);
  $('#bindForm').dispatchEvent(new w.Event('submit',{cancelable:true}));await tick();
  assert.equal(posts.length,0);assert.match($('#bindError').textContent,/冲突处理依据/);
  $('#conflictConfirmed').click();$('#conflictReason').value='已对照原页';
  $('#saveBinding').click();await tick();
  $('#mergePanel [data-keep]').click();
  $('#saveBinding').click();await tick();
  $('#actor').value='测试人';$('#reason').value='测试依据';$('#confirm').click();
  $('#saveBinding').click();await tick();
  assert.equal(posts.length,1);assert.equal(posts[0].conflict_reason,'已对照原页');
  assert.equal(posts[0].decisions.y.action,'keep');
  assert.equal(posts[0].identity.side,undefined);
});

test('unrelated worksites, child objects and references to both sides do not create a conflict',async t=>{
  const primary=source('one','测试边坡','slope',[fact(1,'右侧'),fact(2,'K9+100～K9+300 左侧'),
    fact(3,'左右侧均有防护'),fact(4,'左侧防护栏','附属设施'),fact(5,'G345 K8+100～K8+300 左侧')]);
  const other=source('other','子对象','control_point',[fact(8,'左侧')]);
  const {$}=await page(t,{a:documentData('a',[['one','other']],[primary,other])});
  assert.equal($('#caseIdentity [data-side-evidence]'),null);
  assert.match($('#caseIdentity').textContent,/原文待核对：左右侧/);
  assert.match($('#caseIdentity .position-counts').textContent,/待核对 1 处/);
  assert.equal($('#caseIdentity [data-choice="s1"]'),null);
  $('#caseIdentity [data-bind]:not([data-choice])').click();await tick();
  assert.equal($('#bindTarget').value,'');
});

test('single new slope previews, keeps edits on back and commits selected values only',async t=>{
  const {w,$,posts}=await page(t,{a:documentData('a',[['one']],[source('one','新工点','slope',[fact(1,'记录')])])},{candidates:[]});
  $('[data-choice="__new"]').click();await tick();
  assert.match($('#bindTitle').textContent,/1 .*核对新边坡位置/);
  $('#saveBinding').click();await tick();
  assert.match($('#bindTitle').textContent,/2 .*核对属性/);
  assert.match($('#mergePanel').textContent,/采用 0 项.*仅关联原文/);
  assert.equal($('#mergePanel img'),null);
  assert.equal($('#mergePanel [data-index="1"] input'),null);
  $('#mergePanel [data-all]').click();
  assert.match($('#mergePanel').textContent,/采用 1 项/);
  $('#mergePanel [data-keep]').click();
  $('#saveBinding').click();await tick();
  assert.match($('#saveBinding').textContent,/只建档并关联原文/);
  $('#mergeBack').click();
  const edit=$('[data-edit=raw_value]');
  edit.value='';edit.dispatchEvent(new w.Event('input',{bubbles:true}));
  $('#saveBinding').click();await tick();
  assert.match($('#bindError').textContent,/不能为空/);
  edit.value='12';edit.dispatchEvent(new w.Event('input',{bubbles:true}));
  assert.equal($('[data-pick]').checked,true);
  $('#saveBinding').click();await tick();
  assert.match($('#mergePanel').textContent,/G112.*采用 1 项.*10.*12.*已修改/);
  $('#confirm').click();$('#mergeBack').click();$('#mergeBack').click();
  $('#saveBinding').click();await tick();
  assert.equal($('[data-edit=raw_value]').value,'12');
  $('#saveBinding').click();await tick();
  assert.equal($('#confirm').checked,false);assert.equal(posts.length,0);
  $('#actor').value='测试';$('#reason').value='原文核对';$('#confirm').click();
  $('#saveBinding').click();await tick();
  assert.equal(posts.length,1);
  assert.equal(posts[0].create,true);
  assert.equal(posts[0].decisions.draft1.raw_value,'12');
  assert.equal(posts[0].decisions.draft2.action,'keep');
  assert.equal(posts[0].identity_only,false);
});

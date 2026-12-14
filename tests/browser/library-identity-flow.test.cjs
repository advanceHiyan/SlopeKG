const assert=require('node:assert/strict');
const path=require('node:path');
const {readFileSync}=require('node:fs');
const {test}=require('node:test');
const {JSDOM,VirtualConsole}=require('jsdom');
const read=file=>readFileSync(path.join(__dirname,'../../web',file),'utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const site={id:'s1',name:'已有边坡',identity:{attributes:{route_code:'G347',side:'右侧',start_station_m:'1356123.500',end_station_m:'1356420'}}};
const doc={id:'d',name:'材料.pdf',route:'agent',run_id:'run1',slopes:[site],adopted_fields:1,
  selected_pages:[2],slope_groups:[{id:'g1',member_ids:['b1'],slope_id:'s1',label:'工点1',adopted_fields:1},
    {id:'g2',member_ids:['b2'],slope_id:'',label:'工点2',adopted_fields:0}]};
const file={id:'d',document:'材料.pdf',pdf_url:'/api/slope-library/source?source=xyz',figures:[],
  object:{facts:[{evidence:[{physical_page:2,image_url:'/api/slope-library/page?source=xyz&page=2'}]}]}};
const sources=[{id:'b1',snapshot:file},{id:'b3',snapshot:file}];
async function setup(t,{search='?slope_id=s1',onRead,onWrite,empty=false}={}) {
  const errors=[],console=new VirtualConsole();
  console.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM(read('slope-library.html'),{runScripts:'outside-only',url:'http://local.test/web/slope-library.html'+search,virtualConsole:console});
  const w=dom.window,$=selector=>w.document.querySelector(selector);
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  w.HTMLElement.prototype.scrollIntoView=function(){};
  const posts=[],reads=[],catalog={slopes:empty?[]:[site,{id:'s2',name:'另一边坡'}],snapshots:empty?[]:[doc]};
  w.eval(read('api.js'));
  w.SlopeKGApi.getJson=async url=>{
    reads.push(url);
    const parsed=new URL(url,w.location.href);
    const query=parsed.searchParams;
    if (parsed.pathname==='/api/attribute-dictionary') return {compiled_contract:{fields:[{code:'height',label:'坡高',data_type:'number',unit:'m'}]}};
    if (parsed.pathname==='/api/slope-library/attributes') return {slope_id:query.get('slope_id'),records:[],adopted_records:[],sources:[]};
    assert.equal(parsed.pathname,'/api/slope-library');
    const override=onRead?.(query,catalog);if (override) return override;
    if(query.has('snapshot_id'))return {document:doc,sources};
    const slope=catalog.slopes.find(s=>s.id===query.get('slope_id'));
    if (slope) return {slope,identity:{slope_id:slope.id,revision:3,name:slope.name,attributes:slope.identity?.attributes || {},
      history:[{changes:{name:{before:'旧名',after:slope.name}},at:'2026-12-14',actor:'甲',reason:'修正档案名称'}]},sources};
    return catalog;
  };
  w.SlopeKGApi.requestJson=async(url,options)=>{
    posts.push({url,body:structuredClone(options.body)});
    return onWrite?.(options.body,posts,catalog) || {slope_id:'s1'};
  };
  for (const script of ['evidence-scope.js','slope-attributes.js','slope-library.js']) w.eval(read(script));
  await tick();await tick();
  const click=selector=>{assert.ok($(selector),selector);$(selector).click();};
  const fill=(selector,value)=>{$(selector).value=value;$(selector).dispatchEvent(new w.Event('input',{bubbles:true}));};
  const filter=value=>{$('#filter').value=value;$('#filter').dispatchEvent(new w.Event('change',{bubbles:true}));};
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  return {$,click,fill,w,filter,posts,reads};
}

test('open archive uses one attributes panel and direct entry points for sources, map and assessment',async t=>{
  const {$,reads,posts}=await setup(t);
  assert.match($('#identity').textContent,/K1356\+123\.500/);
  assert.match($('.identity-history').textContent,/边坡名称\s+旧名 → 已有边坡/);
  assert.doesNotMatch($('.identity-history').textContent,/起点桩号|终点桩号|左右侧/);
  assert.equal($('#attributes [data-fill-field]').dataset.fillField,'height');
  assert.equal(new URL($('[data-supplement]').href).searchParams.get('slope_id'),'s1');
  assert.equal(new URL($('[data-field-slope]').href).searchParams.get('slope_id'),'s1');
  assert.equal(new URL($('#assessmentContinuation a').href).searchParams.get('slope_id'),'s1');
  assert.match($('.library-originals').textContent,/1 份/);
  assert.equal(new URL($('.library-originals a').href).searchParams.get('snapshot_id'),'d');
  assert.equal(posts.length,0);
  assert.deepEqual(reads,['/api/slope-library','/api/slope-library?slope_id=s1','/api/slope-library/attributes?slope_id=s1','/api/attribute-dictionary']);
});

test('source browsing changes the original-page selection locally and only links to the common review',async t=>{
  const {$,click,filter,posts,w}=await setup(t,{search:'?snapshot_id=d'});
  assert.equal($('#filter').value,'documents');
  assert.match($('[data-review]').href,/slope-review\.html\?snapshot_id=d/);
  assert.equal(new URL($('[data-dossier]').href).searchParams.get('slope_id'),'s1');
  assert.equal($('[data-remove-kind=source]').dataset.removeId,'d');
  click('[data-page="2"]');
  assert.match($('#evidenceImage').src,/page=2/);
  assert.equal($('#fullEvidence').hash,'#page=2');
  click('#closeEvidence');
  click('[data-case=g2]');
  assert.equal($('#caseSelect').value,'g2');
  assert.equal($('[data-page]'),null);
  assert.equal($('[data-dossier]'),null);
  assert.equal(new URL(w.location).searchParams.get('case'),'g2');
  filter('all');click('[data-id=s1]');await tick();
  filter('documents');click('[data-id=d]');await tick();
  assert.equal($('#caseSelect').value,'g2');
  assert.equal(posts.length,0);
});

test('an empty library can be filled by hand without a file, conflict control or a synthetic source',async t=>{
  const ui=await setup(t,{search:'',empty:true,onWrite:(_body,_posts,catalog)=>{catalog.slopes.push(site);return {slope_id:'s1'};}});
  assert.match(ui.$('#detail').textContent,/还没有边坡档案/);
  ui.click('#createSlope');ui.fill('#identityName','已有边坡');ui.fill('#identityActor','甲');ui.fill('#identityReason','巡查登记');
  assert.equal(ui.$('#createIdentityDistinct').hidden,true);
  ui.click('#identityForm [type=submit]');await tick();
  assert.deepEqual(ui.posts,[{url:'/api/slope-library/identity',body:{operation:'create',name:'已有边坡',
    actor:'甲',reason:'巡查登记',attributes:{},confirmed:true}}]);
  assert.equal(ui.$('#identityDialog').open,false);
  assert.equal(new URL(ui.w.location).searchParams.get('slope_id'),'s1');
  assert.ok(ui.$('#attributes'));
});

test('only an explicit duplicate warning allows a new distinct archive with a written reason',async t=>{
  const ui=await setup(t,{onWrite:(_,posts)=>{
    if(posts.length===1)throw Object.assign(Error('可能已有同一边坡，请填写区分依据'),{status:409});
  }});
  ui.click('#createSlope');ui.fill('#identityName','A');ui.fill('#identityActor','甲');ui.fill('#identityReason','新工点');
  ui.click('#identityForm [type=submit]');await tick();
  assert.ok(ui.$('#identityDialog').open);
  assert.equal(ui.$('#createIdentityDistinct').hidden,false);
  ui.click('#identityForm [type=submit]');await tick();
  assert.equal(ui.posts.length,1);
  ui.fill('#createDistinctReason','位于不同方向');
  ui.click('#identityForm [type=submit]');await tick();
  assert.equal(ui.posts[1].body.distinct_confirmed,true);
  assert.equal(ui.posts[1].body.distinct_reason,'位于不同方向');
});

test('identity edits retain precision and revision, status 409 keeps drafts without creating another slope',async t=>{
  const ui=await setup(t,{onWrite:()=>{throw Object.assign(Error('已变化'),{status:409});}});
  ui.click('#editIdentity');ui.fill('#identityName','新名称');ui.fill('#identityActor','乙');ui.fill('#identityReason','补充名称');
  ui.fill('#master-end_station_m','K1356+421.350');
  ui.click('#identityForm [type=submit]');await tick();
  const submitted=ui.posts[0].body;
  assert.equal(submitted.slope_id,'s1');assert.equal(submitted.revision,3);assert.equal(submitted.operation,undefined);
  assert.equal(submitted.attributes.start_station_m,'1356123.500');assert.equal(submitted.attributes.end_station_m,'1356421.350');
  assert.ok(ui.$('#createIdentityDistinct').hidden);assert.equal(ui.$('#identityName').value,'新名称');
  assert.match(ui.$('#identityError').textContent,/已变化/);
});

test('a recognition run deep link offers review only and never saves or binds from the archive',async t=>{
  const ui=await setup(t,{search:'?run=task2&route=agent&slope_id=s1'});
  const review=new URL(ui.$('#fromRun a').href);
  assert.equal(review.pathname,'/web/slope-review.html');
  assert.equal(review.searchParams.get('slope_id'),'s1');assert.equal(review.searchParams.get('run'),'task2');
  assert.equal(ui.posts.length,0);
});

test('late reads do not switch the current slope or clear the open attribute form',async t=>{
  let release;
  const ui=await setup(t,{onRead:q=>{
    if(q.get('slope_id')==='s1')return new Promise(resolve=>{release=resolve;});
  }});
  ui.click('[data-id=s2]');await tick();
  ui.click('[data-fill-field]');ui.fill('[name=raw_value]','约35.20');
  release({slope:site,identity:{attributes:{}},sources:[]});await tick();
  assert.match(ui.$('.library-detail-heading').textContent,/另一边坡/);
  assert.equal(ui.$('[name=raw_value]').value,'约35.20');
  assert.equal(new URL(ui.w.location).searchParams.get('slope_id'),'s2');
});

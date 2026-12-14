// DOM integration over the real page scripts. No browser install or model calls.
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const {JSDOM, VirtualConsole} = require('jsdom');

const clone = x => JSON.parse(JSON.stringify(x));
const compiled = {version:'slope-attributes/1',fields:[
  {code:'geometry.height',label:'坡高',data_type:'number',selectable:true,repeat_path:'',normalization_status:'defined'},
  {code:'survey.items',label:'调查项目',data_type:'array<string>',selectable:true,repeat_path:'',normalization_status:'defined'},
  {code:'survey.observed',label:'是否观测',data_type:'boolean',selectable:true,repeat_path:'',normalization_status:'defined'},
  {code:'components.items.kind',label:'部件原称',data_type:'string',selectable:true,repeat_path:'components.items',normalization_status:'pending_definition'},
  {code:'photos',label:'附件照片',data_type:'array<file_ref>',selectable:false,collection_kind:'attachment'},
  {code:'external_links',label:'外部资料链接',data_type:'array<uri>',selectable:false,collection_kind:'external_reference'},
]};
const factScope = (part='坡脚') => ({subject:{canonical_object_id:'s1',part_raw:part},
  observation_time:{raw:'现场记录',start:'2026-11-20',end:'2026-11-20',precision:'day'},
  report_time:{raw:'',start:null,end:null,precision:'unknown'},scenario:{raw:'未记载',status:'unknown',code:''}});
const fieldSource = () => ({kind:'field_observation',observer:'观察甲',observed_at:'2026-11-20',
  original_description:'现场原始描述',recorded_by:'录入乙'});
const pdfSource = () => ({kind:'document_excerpt',binding_id:'b1',source_hash:'a'.repeat(64),snapshot_id:'snap1',
  physical_page:2,quote:'原文高度 10 m',references:[{physical_page:2,quote:'原文高度 10 m'}, {physical_page:3,quote:'续表表头：坡高（m）'}]});
const record = extra => ({record_id:'r1',revision:1,status:'pending',field_code:'geometry.height',raw_value:10,
  unit:'m',item_key:'',fact_scope:factScope(),source:fieldSource(),recorded_by:'录入乙',reason:'现场笔记',
  issues:[],changes:[],reviews:[],review_revision:0,effective_revision:null,...extra});
const baseView = () => ({slope_id:'s1',version:'version-1',records:[],adopted_records:[],legacy:[],candidates:[],
  sources:[{binding_id:'b1',source_hash:'a'.repeat(64),snapshot_id:'snap1',document:'原文调查.pdf',label:'坡脚',
    identity_ready:true,pdf_url:'/api/slope-library/source?source='+ 'a'.repeat(64)}],
  summary:{records:0,pending:0,adopted:0,blocked:0}});

async function until(check, message='DOM did not settle') {
  const end=Date.now()+2500;
  while(!check()) {if(Date.now()>end)throw new Error(message);await new Promise(resolve=>setTimeout(resolve,5));}
}
async function setup(t, initial={}) {
  const errors=[], virtualConsole=new VirtualConsole();
  virtualConsole.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM('<main><div id="host"></div></main>',{url:'http://slopekg.test/web/slope-library.html',runScripts:'outside-only',virtualConsole});
  const w=dom.window,state={view:{...baseView(),...initial},requests:[],failNext:null,hold:null};
  w.HTMLElement.prototype.scrollIntoView=function(){};
  w.fetch=async(url,options={})=>{
    const u=new URL(url,w.location.href);
    if(u.pathname==='/api/attribute-dictionary')return {ok:true,status:200,json:async()=>({compiled_contract:clone(compiled)})};
    assert.equal(u.pathname,'/api/slope-library/attributes');
    if(options.method==='POST') {
      const body=JSON.parse(options.body);state.requests.push(body);
      if(state.hold)await new Promise(resolve=>{state.release=resolve;});
      if(state.failNext){const error=state.failNext;state.failNext=null;return {ok:false,status:error.status||409,json:async()=>({error:error.message})};}
      state.view.version='version-'+(state.requests.length+1);
      return {ok:true,status:200,json:async()=>clone(state.view)};
    }
    return {ok:true,status:200,json:async()=>clone(state.view)};
  };
  for(const file of ['api.js','evidence-scope.js','slope-attributes.js'])w.eval(readFileSync(path.join(__dirname,'../../web',file),'utf8'));
  const host=w.document.querySelector('#host');
  await w.SlopeKGAttributes.mount(host,{id:'s1',name:'合成测试边坡'});
  t.after(()=>{dom.window.close();assert.deepEqual(errors,[]);});
  const click=selector=>{const element=host.querySelector(selector);assert.ok(element,selector);element.click();return element;};
  const fill=(name,value)=>{const el=host.querySelector(`[name="${name}"]`);assert.ok(el,name);el.value=value;el.dispatchEvent(new w.Event('change',{bubbles:true}));return el;};
  const submit=async(selector='[data-attribute-form]')=>{
    const form=host.querySelector(selector);assert.ok(form,selector);
    form.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
    await until(()=>!form.isConnected||form.querySelector('[data-form-error]').textContent||!form.querySelector('[type=submit]').disabled);
  };
  return {w,host,state,click,fill,submit};
}
function sharedEntry(ui, code='geometry.height', raw='10') {
  ui.fill('field_code',code);ui.fill('raw_value',raw);ui.fill('actor','录入人');ui.fill('reason','按原始记录录入');
  ui.fill('attribute_scope.part_raw','坡脚');
}
function enterField(ui) {
  ui.fill('source_kind','field_observation');ui.fill('observer','现场观察人');
  ui.fill('observed_at','2026-11-20');ui.fill('original_description','原始现场记录：高度约十米');
}

test('PDF entry posts the source identity, physical page, literal quote and original scope',async t=>{
  const ui=await setup(t);ui.click('[data-add-attribute]');sharedEntry(ui);
  ui.fill('value_format','number');ui.fill('binding_id','b1');ui.fill('physical_page','2');ui.fill('quote','原文高度 10 m');
  ui.fill('attribute_scope.report_time.precision','month');ui.fill('attribute_scope.report_time.start','2026-11');
  await ui.submit();const body=ui.state.requests[0];
  assert.equal(body.raw_value,10);assert.equal(body.source.kind,'document_excerpt');assert.equal(body.source.physical_page,2);
  assert.equal(body.source.source_hash,'a'.repeat(64));assert.equal(body.fact_scope.observation_time.precision,'unknown');
  assert.equal(body.fact_scope.report_time.start,'2026-11');assert.equal(body.fact_scope.report_time.precision,'month');
  assert.equal(body.operation,'save_adopted');assert.equal(body.confirmed,true);
  assert.match(ui.host.textContent,/已保存到档案/);
  assert.doesNotMatch(ui.host.textContent,/保存待核对|核对这项属性/);
});

test('field entry has real observer metadata and never posts a fabricated PDF identity',async t=>{
  const ui=await setup(t,{sources:[]});ui.click('[data-add-attribute]');sharedEntry(ui);enterField(ui);
  await ui.submit();const body=ui.state.requests[0];
  assert.deepEqual(body.source,{kind:'field_observation',observer:'现场观察人',observed_at:'2026-11-20',original_description:'原始现场记录：高度约十米'});
  for(const key of ['source_hash','binding_id','snapshot_id','physical_page','page'])assert.equal(key in body.source,false);
  assert.equal(body.fact_scope.subject.part_raw,'坡脚');
});

test('editing one adopted record keeps all PDF sources and never opens an adoption step',async t=>{
  const source=pdfSource();
  const current=record({field_code:'components.items.kind',status:'adopted',
    raw_value:'旧式护罩',unit:'',item_key:'坡脚设施 A',source});
  const ui=await setup(t,{records:[current],adopted_records:[current]});
  assert.equal(ui.host.querySelector('[data-handle-report]'),null);
  ui.click('[data-edit-record]');ui.fill('actor','录入人');ui.fill('reason','核对原页');await ui.submit();
  const body=ui.state.requests[0];assert.equal(body.operation,'save_adopted');assert.equal(body.item_key,'坡脚设施 A');
  assert.deepEqual(body.source.references,source.references);assert.equal(body.raw_value,'旧式护罩');
  assert.equal(body.field_code,'components.items.kind');
});

test('generic list input and unknown boolean wording are not converted into invented categories',async t=>{
  const ui=await setup(t,{sources:[]});ui.click('[data-add-attribute]');sharedEntry(ui,'survey.items','裂缝\n排水');enterField(ui);
  ui.fill('value_format','list');await ui.submit();assert.deepEqual(ui.state.requests[0].raw_value,['裂缝','排水']);
  ui.click('[data-add-attribute]');sharedEntry(ui,'survey.observed','未核查');enterField(ui);await ui.submit();
  assert.equal(ui.state.requests[1].raw_value,'未核查');
});

test('editing an existing boolean false preserves its type without turning unknown into false',async t=>{
  const ui=await setup(t,{records:[record({field_code:'survey.observed',raw_value:false})]});
  ui.click('[data-edit-record]');ui.fill('actor','修改人');ui.fill('reason','更正说明而非原值');await ui.submit();
  assert.equal(ui.state.requests[0].raw_value,false);
});

test('pending revision shows the effective older adopted value and sends an explicit revision operation',async t=>{
  const old=record({status:'adopted',raw_value:10,review_revision:1});
  const newest=record({revision:2,raw_value:12,effective_revision:1,effective_record:old});
  const ui=await setup(t,{records:[newest],summary:{records:1,pending:1,adopted:1,blocked:0}});
  assert.match(ui.host.textContent,/当前采用 · 10/);
  ui.click('[data-edit-record]');ui.fill('actor','修订人');ui.fill('reason','更正录入');await ui.submit();
  assert.equal(ui.state.requests[0].record_id,'r1');assert.equal(ui.state.requests[0].record_revision,2);
});

test('change log shows only changed fields, original units and escaped reviewer text',async t=>{
  const current=record({status:'adopted',revision:2,raw_value:12,effective_revision:2,changes:[
    {actor:'核对人',reason:'量测 <img>',field:'坡高',unit:'m',changes:{raw_value:{before:1000,after:12},unit:{before:'cm',after:'m'}}}
  ]});
  const ui=await setup(t,{records:[current],adopted_records:[current]});
  const log=ui.host.querySelector('.attr-change');
  assert.match(log.textContent,/原值 · 1000 cm → 12 m/);
  assert.match(log.textContent,/核对人 · 量测 <img>/);
  assert.equal(log.querySelector('img'),null);
});

test('only an actual field report offers handling with an explicit confirmation',async t=>{
  const ui=await setup(t,{records:[record({is_field_report:true})]});ui.click('[data-handle-report]');
  ui.fill('decision','adopt');ui.fill('actor','核对甲');ui.fill('reason','已核对现场描述');
  ui.host.querySelector('[name=confirmed]').checked=true;await ui.submit('[data-report-form]');
  const body=ui.state.requests[0];assert.equal(body.operation,'handle_report');assert.equal(body.record_id,'r1');
  assert.equal(body.record_revision,1);assert.equal(body.confirmed,true);assert.equal(body.decision,'adopt');
});

function fillReport(ui,id){
  ui.click('[data-handle-report="'+id+'"]');
  const form=ui.host.querySelector('[data-report-form="'+id+'"]');
  form.elements.decision.value='adopt';
  form.elements.actor.value='核对人'+id;
  form.elements.reason.value='现场核对'+id;
  form.elements.confirmed.checked=true;
  return form;
}
test('saving one report keeps the other report and a manual attribute draft on screen',async t=>{
  const ui=await setup(t,{sources:[],records:['r1','r2'].map(record_id=>record({record_id,is_field_report:true}))});
  ui.click('[data-add-attribute]');sharedEntry(ui);enterField(ui);
  const first=fillReport(ui,'r1'),second=fillReport(ui,'r2');
  ui.click('[data-handle-report="r2"]');
  assert.equal(second.isConnected,true);
  await ui.submit('[data-report-form="r1"]');
  assert.equal(first.isConnected,false);
  assert.equal(second.isConnected,true);
  assert.equal(second.closest('[data-reports]').open,true);
  assert.equal(second.elements.reason.value,'现场核对r2');
  assert.equal(ui.host.querySelector('[name=raw_value]').value,'10');
  await ui.submit();
  assert.ok(!ui.host.querySelector('[data-attribute-form]'));
  assert.equal(second.isConnected,true);
  assert.equal(second.elements.actor.value,'核对人r2');
  await ui.submit('[data-report-form="r2"]');
  assert.deepEqual(ui.state.requests.map(r=>r.record_id||r.operation),['r1','save_adopted','r2']);
  assert.equal(ui.state.requests[2].version,'version-3');
});
test('changed and already handled reports keep a non-submittable draft on conflict refresh',async t=>{
  for(const change of [{review_revision:1},{revision:2},{status:'adopted'}]){
    const ui=await setup(t,{records:[record({is_field_report:true})]});
    const form=fillReport(ui,'r1');
    ui.state.failNext={status:409,message:'资料已更新'};
    await ui.submit('[data-report-form]');
    Object.assign(ui.state.view.records[0],change);
    ui.click('[data-reload-attributes]');
    await until(()=>form.querySelector('[type=submit]').disabled);
    assert.equal(form.isConnected,true);
    assert.equal(form.elements.reason.value,'现场核对r1');
    assert.equal(form.elements.confirmed.checked,false);
    assert.match(form.querySelector('[data-form-error]').textContent,/仅供复制/);
    form.elements.confirmed.checked=true;
    await ui.submit('[data-report-form]');
    assert.equal(ui.state.requests.length,1);
    ui.click('[data-cancel-report]');assert.equal(form.isConnected,false);
  }
});

test('version conflict retains the draft through refreshing data and allows resubmission with the new version',async t=>{
  const ui=await setup(t,{sources:[]});ui.click('[data-add-attribute]');sharedEntry(ui,'survey.observed','未核查，需复访');enterField(ui);
  ui.state.failNext={status:409,message:'资料已经更新，请刷新后核对'};await ui.submit();
  assert.equal(ui.host.querySelector('[name=raw_value]').value,'未核查，需复访');
  ui.state.view.version='version-external-update';ui.click('[data-reload-attributes]');
  await new Promise(resolve=>setTimeout(resolve,20));
  assert.ok(ui.host.querySelector('[data-attribute-form]'),'refresh must keep an unsaved draft');
  assert.equal(ui.host.querySelector('[name=raw_value]').value,'未核查，需复访');
  await ui.submit();assert.equal(ui.state.requests[1].version,'version-external-update');
});

test('untrusted raw values, sources and reviewers render as text, including the actual recorder',async t=>{
  const malicious='<img src=x onerror="alert(1)">';
  const ui=await setup(t,{records:[record({raw_value:malicious,reason:malicious,
    source:{...fieldSource(),original_description:malicious,recorded_by:'真实录入人'},
    reviews:[{actor:malicious,decision:'adopt',reason:malicious}]})]});
  assert.equal(ui.host.querySelectorAll('img,script').length,0);assert.match(ui.host.textContent,/真实录入人/);
  assert.ok(ui.host.textContent.includes(malicious));
  assert.equal(ui.host.querySelectorAll('option[value="photos"]').length,0);
});

test('duplicate submit is disabled and a server validation error keeps the repeated-item input',async t=>{
  const ui=await setup(t,{sources:[]});ui.click('[data-add-attribute]');sharedEntry(ui,'components.items.kind','待核对原称');enterField(ui);
  ui.fill('item_key','坡脚设施 X');ui.state.hold=true;ui.state.failNext={status:400,message:'请补足原始记录'};
  const form=ui.host.querySelector('[data-attribute-form]');
  form.dispatchEvent(new ui.w.Event('submit',{bubbles:true,cancelable:true}));await until(()=>ui.state.release);
  form.dispatchEvent(new ui.w.Event('submit',{bubbles:true,cancelable:true}));assert.equal(ui.state.requests.length,1);
  ui.state.release();await until(()=>form.querySelector('[data-form-error]').textContent);
  assert.equal(form.elements.item_key.value,'坡脚设施 X');assert.equal(form.querySelector('[type=submit]').disabled,false);
});

test('external references use truthful registration metadata and disable fake PDF or field sources',async t=>{
  const ui=await setup(t,{sources:[]});ui.click('[data-add-attribute]');
  sharedEntry(ui,'external_links','https://example.test/a\nhttp://example.test/b');
  const form=ui.host.querySelector('[data-attribute-form]');
  assert.equal(form.elements.source_kind.value,'reference_registration');
  assert.equal([...form.elements.source_kind.options].find(o=>o.value==='field_observation').disabled,true);
  assert.equal([...form.elements.source_kind.options].find(o=>o.value==='document_excerpt').disabled,true);
  ui.fill('registrant','引用登记人');ui.fill('registered_at','2026-12-03');ui.fill('reference_basis','已有资料地址');
  await ui.submit();const body=ui.state.requests[0];
  assert.deepEqual(body.raw_value,['https://example.test/a','http://example.test/b']);
  assert.deepEqual(body.source,{kind:'reference_registration',registrant:'引用登记人',registered_at:'2026-12-03',basis:'已有资料地址'});
  assert.deepEqual(body.fact_scope,{});assert.equal('physical_page' in body.source,false);assert.equal('observer' in body.source,false);
});

test('attachment references only select existing archived figures and never offer upload inputs',async t=>{
  const figures=[{binding_id:'b1',snapshot_id:'snap1',index:0,page:2,caption:'既有图题',document:'原文.pdf',identity_ready:true},
    {binding_id:'b2',snapshot_id:'snap2',index:1,page:3,caption:'待归属图件',document:'另一原文.pdf',identity_ready:false}];
  const ui=await setup(t,{reference_options:{archived_figures:figures}});ui.click('[data-add-attribute]');
  sharedEntry(ui,'photos','');const form=ui.host.querySelector('[data-attribute-form]');
  assert.equal(form.elements.raw_value.disabled,true);assert.equal(ui.host.querySelectorAll('input[type=file]').length,0);
  assert.equal(form.elements.figure_refs.options[1].disabled,true);form.elements.figure_refs.options[0].selected=true;
  ui.fill('registrant','登记人');ui.fill('registered_at','2026-12-03');ui.fill('reference_basis','引用已归档图题');
  await ui.submit();assert.deepEqual(ui.state.requests[0].raw_value,[{binding_id:'b1',snapshot_id:'snap1',index:0}]);
  assert.equal(ui.state.requests[0].source.kind,'reference_registration');
});

test('an adopted reference is labelled as a registration rather than engineering evidence',async t=>{
  const row=record({status:'adopted',field_code:'external_links',collection_kind:'external_reference',
    raw_value:['https://example.test/monitoring'],assessment_eligible:false,
    source:{kind:'reference_registration',registrant:'登记人',registered_at:'2026-12-03',basis:'已有监测平台网址',recorded_by:'录入乙'}});
  const ui=await setup(t,{records:[row],adopted_records:[row],summary:{records:1,pending:0,adopted:1,adopted_attributes:0,adopted_references:1,blocked:0}});
  assert.match(ui.host.textContent,/资料引用，不进入工程研判/);assert.match(ui.host.textContent,/人工引用登记 · 非工程事实/);
  assert.doesNotMatch(ui.host.textContent,/观察人：登记人/);
});

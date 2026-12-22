// DOM integration over the real page scripts. No browser install or model calls.
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const {JSDOM, VirtualConsole} = require('jsdom');

const clone = x => JSON.parse(JSON.stringify(x));
const compiled = {version:'slope-attributes/1',fields:[
  {code:'geometry.height',label:'坡高',description:'只填本坡高度',unit:'m',data_type:'number',selectable:true,repeat_path:'',normalization_status:'defined'},
  {code:'survey.items',label:'调查项目',data_type:'array<string>',selectable:true,repeat_path:'',normalization_status:'defined'},
  {code:'survey.observed',label:'是否观测',data_type:'boolean',selectable:true,repeat_path:'',normalization_status:'defined'},
  {code:'components.items.kind',label:'部件原称',data_type:'string',selectable:true,repeat_path:'components.items',normalization_status:'pending_definition'},
  {code:'components.items.width',label:'部件宽度',unit:'mm',data_type:'number',repeat_path:'components.items',condition_label:'存在部件时填写'},
  {code:'identity.side',label:'侧别',data_type:'string'},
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
  issues:[],changes:[],review:null,...extra});
const baseView = () => ({slope_id:'s1',version:'version-1',records:[],adopted_records:[],identity_values:{'identity.side':''},
  sources:[{binding_id:'b1',source_hash:'a'.repeat(64),snapshot_id:'snap1',document:'原文调查.pdf',label:'坡脚',
    identity_ready:true,pdf_url:'/api/slope-library/source?source='+ 'a'.repeat(64)}],
  summary:{records:0,pending:0,adopted:0,blocked:0}});

async function until(check, message='DOM did not settle') {
  const end=Date.now()+2500;
  while(!check()) {if(Date.now()>end)throw new Error(message);await new Promise(resolve=>setTimeout(resolve,5));}
}
async function setup(t, initial={}, contract=compiled) {
  const errors=[], virtualConsole=new VirtualConsole();
  virtualConsole.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM('<main><div id="host"></div></main>',{url:'http://slopekg.test/web/slope-library.html',runScripts:'outside-only',virtualConsole});
  const w=dom.window,state={view:{...baseView(),...initial},requests:[],failNext:null,hold:null};
  w.HTMLElement.prototype.scrollIntoView=function(){};
  w.fetch=async(url,options={})=>{
    const u=new URL(url,w.location.href);
    if(state.view.failFirst){state.view.failFirst=false;return {ok:false,status:503,json:async()=>({error:'读取暂时失败'})};}
    if(u.pathname==='/api/attribute-dictionary')return {ok:true,status:200,json:async()=>({compiled_contract:clone(contract)})};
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
  ui.click('[data-fill-field="'+code+'"]');if(raw)ui.fill('raw_value',raw);ui.fill('actor','录入人');ui.fill('reason','按原始记录录入');
  if(ui.host.querySelector('[name="attribute_scope.part_raw"]'))ui.fill('attribute_scope.part_raw','坡脚');
}
function enterField(ui) {
  ui.fill('source_kind','field_observation');ui.fill('observer','现场观察人');
  ui.fill('observed_at','2026-11-20');ui.fill('original_description','原始现场记录：高度约十米');
}

test('现场录入按显式整坡、工况编码和限定提交，部位原词可空',async t=>{
  const ui=await setup(t,{subjects:[{id:'s-a',label:'L1'}]});
  sharedEntry(ui);enterField(ui);
  const extent=ui.fill('attribute_scope.scope_kind','whole');
  ui.fill('subject_id','s-a');
  assert.equal(extent.value,'local');assert.ok(extent.disabled);
  ui.fill('subject_id','');
  assert.equal(extent.value,'whole');assert.equal(extent.disabled,false);
  ui.fill('attribute_scope.part_raw','');
  assert.equal(ui.host.querySelector('[data-condition]').hidden,true);
  ui.fill('attribute_scope.scenario.status','known');
  assert.equal(ui.host.querySelector('[data-condition]').hidden,false);
  ui.fill('attribute_scope.scenario.code','storm');
  ui.fill('attribute_scope.scenario.raw','暴雨持续24h');
  ui.fill('attribute_scope.scenario.key','24h');
  await ui.submit();
  const scope=ui.state.requests[0].fact_scope;
  assert.equal(scope.scope_kind,'whole');assert.equal(scope.subject.part_raw,'');
  assert.deepEqual(scope.scenario,{status:'known',raw:'暴雨持续24h',code:'storm',key:'24h'});
});

test('改成不适用时清空工况编码、限定和原词',async t=>{
  const old=record({status:'adopted',fact_scope:{...factScope(''),scope_kind:'whole',
    scenario:{status:'known',code:'storm',raw:'降雨过程',key:'72h'}}});
  const ui=await setup(t,{adopted_records:[old],records:[old]});
  assert.match(ui.host.querySelector('[data-record=r1]').textContent,/整坡.*72h/);
  ui.click('[data-edit-record]');ui.fill('actor','复核人');ui.fill('reason','修订工况');
  assert.equal(ui.host.querySelector('[name="attribute_scope.scenario.key"]').value,'72h');
  ui.fill('attribute_scope.scenario.status','not_applicable');
  assert.ok(ui.host.querySelector('[data-condition]').hidden);
  await ui.submit();
  assert.deepEqual(ui.state.requests[0].fact_scope.scenario,{raw:'',status:'not_applicable'});
});

test('计算单元与组合成员可选，孤立成员不提交，按正式对象标识保存',async t=>{
  const subjects=[{id:'s-a',label:'L1'},{id:'s-b',label:'L2'}];
  const ui=await setup(t,{subjects});
  sharedEntry(ui);enterField(ui);
  ui.fill('original_description','A-A 剖面 L1 和 L2 组合，坡高 10 m');
  ui.fill('calculation_unit','A-A');
  ui.click('[name=related_subjects][value=s-a]');
  await ui.submit();
  assert.equal(ui.state.requests.length,0);
  assert.match(ui.host.querySelector('[data-form-error]').textContent,/至少需要两个/);
  ui.click('[name=related_subjects][value=s-b]');
  await ui.submit();
  assert.equal(ui.state.requests[0].fact_scope.calculation_unit,'A-A');
  assert.deepEqual(ui.state.requests[0].fact_scope.related_subjects,['s-a','s-b']);
});

test('修改已采用组合时保留来源、显示对象路径，可整组取消',async t=>{
  const subjects=[{id:'s-a',label:'L1',display_path:'W1 / L1'},{id:'s-b',label:'L2',display_path:'W1 / L2'}];
  const old=record({status:'adopted',source:pdfSource(),
    fact_scope:{...factScope(),calculation_unit:'A-A',related_subjects:['s-a','s-b']}});
  const ui=await setup(t,{subjects,records:[old],adopted_records:[old]});
  assert.match(ui.host.querySelector('[data-record=r1]').textContent,/计算单元 A-A.*组合成员 W1 \/ L1、W1 \/ L2/);
  ui.click('[data-edit-record=r1]');
  assert.equal(ui.host.querySelector('[name=source_kind]').value,'document_excerpt');
  assert.equal(ui.host.querySelectorAll('[name=related_subjects]:checked').length,2);
  ui.click('[name=related_subjects][value=s-a]');ui.click('[name=related_subjects][value=s-b]');
  ui.fill('calculation_unit','');ui.fill('actor','修订人');ui.fill('reason','纠正范围');
  await ui.submit();
  assert.equal('related_subjects' in ui.state.requests[0].fact_scope,false);
  assert.equal('calculation_unit' in ui.state.requests[0].fact_scope,false);
});

test('按部位、工况、值和简写查找，可切到全部字段找未填写项，清空恢复原表',async t=>{
  const rows=[record({raw_value:'约30-40',normalized_value:{range:[30,40],about:true,unit:'m'},
    fact_scope:{subject:{part_raw:'坡面P'},scenario:{status:'not_applicable'}}}),
    record({record_id:'r2',field_code:'factor',raw_value:'1.04',unit:'1',fact_scope:{scenario:{status:'known',raw:'暴雨'}}})];
  const ui=await setup(t,{adopted_records:rows},{...compiled,fields:[...compiled.fields,{code:'factor',label:'稳定性 / 计算系数'}]});
  const search=ui.host.querySelector('[data-attribute-search]');
  const find=q=>{search.value=q;search.dispatchEvent(new ui.w.Event('input'));return [...ui.host.querySelectorAll('[data-record]')].map(a=>a.dataset.record);};
  assert.deepEqual(find('坡面p'),['r1']);
  assert.doesNotMatch(ui.host.textContent,/工况不适用|统一值/);
  for (const q of ['暴雨','1.04','稳定系数']) assert.deepEqual(find(q),['r2']);
  assert.match(ui.host.querySelector('.attribute-source summary').textContent,/暴雨 1\.04 依据/);
  assert.deepEqual(find('104'),[]);
  assert.match(ui.host.textContent,/没有匹配项/);
  assert.deepEqual(find('部件宽度'),[]);
  assert.match(ui.host.textContent,/切换到“全部字段”/);
  ui.click('[data-view-mode=all]');
  assert.equal(ui.host.querySelectorAll('[data-field]').length,1);
  assert.equal(ui.host.querySelector('[data-field]').dataset.field,'components.items.width');
  ui.click('[data-fill-field="components.items.width"]');
  ui.fill('raw_value','9');
  assert.deepEqual(find(''),['r1','r2']);
  assert.equal(ui.host.querySelectorAll('[data-field]').length,compiled.fields.length+1);
  assert.equal(ui.host.querySelector('[name="raw_value"]').value,'9');
  assert.equal(ui.state.requests.length,0);
});

test('PDF entry posts the source identity, physical page, literal quote and original scope',async t=>{
  const ui=await setup(t);sharedEntry(ui);
  ui.fill('source_kind','document_excerpt');ui.fill('binding_id','b1');ui.fill('physical_page','2');ui.fill('quote','原文高度 10 m');
  ui.fill('attribute_scope.report_time.precision','month');ui.fill('attribute_scope.report_time.start','2026-11');
  await ui.submit();const body=ui.state.requests[0];
  assert.equal(body.raw_value,'10');assert.equal(body.source.kind,'document_excerpt');assert.equal(body.source.physical_page,2);
  assert.equal(body.source.source_hash,'a'.repeat(64));assert.equal(body.fact_scope.observation_time.precision,'unknown');
  assert.equal(body.fact_scope.report_time.start,'2026-11');assert.equal(body.fact_scope.report_time.precision,'month');
  assert.equal(body.operation,'save_adopted');assert.equal(body.confirmed,true);
  assert.match(ui.host.textContent,/已保存到档案/);
  assert.doesNotMatch(ui.host.textContent,/保存待核对|核对这项属性/);
});

test('field entry has real observer metadata and never posts a fabricated PDF identity',async t=>{
  const ui=await setup(t,{sources:[]});sharedEntry(ui);enterField(ui);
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
  ui.click('[data-edit-record]');ui.fill('source_kind','document_excerpt');ui.fill('actor','录入人');ui.fill('reason','核对原页');await ui.submit();
  const body=ui.state.requests[0];assert.equal(body.operation,'save_adopted');assert.equal(body.item_key,'坡脚设施 A');
  assert.deepEqual(body.source.references,source.references);assert.equal(body.raw_value,'旧式护罩');
  assert.equal(body.field_code,'components.items.kind');
});

test('generic list input and unknown boolean wording are not converted into invented categories',async t=>{
  const ui=await setup(t,{sources:[]});sharedEntry(ui,'survey.items','裂缝\n排水');enterField(ui);
  await ui.submit();assert.deepEqual(ui.state.requests[0].raw_value,['裂缝','排水']);
  sharedEntry(ui,'survey.observed','未核查');enterField(ui);await ui.submit();
  assert.equal(ui.state.requests[1].raw_value,'未核查');
});

test('editing an existing boolean false preserves its type without turning unknown into false',async t=>{
  const ui=await setup(t,{adopted_records:[record({field_code:'survey.observed',raw_value:false})]});
  ui.click('[data-edit-record]');ui.fill('actor','修改人');ui.fill('reason','更正说明而非原值');await ui.submit();
  assert.equal(ui.state.requests[0].raw_value,false);
});

test('manual correction records its own basis and addresses the current revision only',async t=>{
  const old=record({status:'adopted',source:pdfSource(),raw_value:10,revision:2});
  const ui=await setup(t,{adopted_records:[old],records:[old]});
  ui.click('[data-edit-record]');ui.fill('actor','修订人');ui.fill('raw_value','最大约28.500');ui.fill('reason','按实地复查改正');
  await ui.submit();
  const [body]=ui.state.requests;
  assert.deepEqual(body.source,{kind:'manual',basis:'按实地复查改正'});
  assert.equal(body.record_id,'r1');assert.equal(body.record_revision,2);
  assert.equal(body.raw_value,'最大约28.500');assert.equal(body.unit,'m');
  assert.deepEqual(body.fact_scope,old.fact_scope);
  assert.equal('candidate_id' in body,false);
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

test('现场同位置有现值时必须核实新旧依据并明确替换，拒绝不附替换指令',async t=>{
  for(const decision of ['adopt','reject']){
    const current=record({record_id:'old',status:'adopted',revision:4,raw_value:'17',source:{kind:'manual',basis:'手工核过'}});
    const report=record({is_field_report:true,current_record_id:'old',raw_value:'18'});
    const ui=await setup(t,{records:[current,report],adopted_records:[current]});
    const form=fillReport(ui,'r1');form.elements.decision.value=decision;
    const text=form.closest('article').textContent;
    assert.match(text,/当前档案.*17 m.*手工核过.*本次上报.*18 m/s);
    assert.match(form.elements.decision.textContent,/用本次上报替换当前值及依据/);
    await ui.submit('[data-report-form]');
    const command=ui.state.requests[0];
    assert.equal(command.decision,decision);
    assert.equal(command.replace_record_id,decision==='adopt'?'old':undefined);
    assert.equal(command.replace_revision,decision==='adopt'?4:undefined);
  }
});
test('现场上报本身未变，但已有档案值发生更正，旧替换决定不能自动沿用',async t=>{
  const current=record({record_id:'old',status:'adopted',revision:4});
  const ui=await setup(t,{records:[current,record({is_field_report:true,current_record_id:'old'})],adopted_records:[current]});
  const form=fillReport(ui,'r1');
  ui.state.failNext={status:409,message:'旧版本'};await ui.submit('[data-report-form]');
  current.revision++;
  ui.click('[data-reload-attributes]');
  await until(()=>form.querySelector('[type=submit]').disabled);
  assert.equal(form.elements.confirmed.checked,false);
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
  sharedEntry(ui);enterField(ui);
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
  for(const change of [{revision:2},{status:'adopted'}]){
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
  const ui=await setup(t,{sources:[]});sharedEntry(ui,'survey.observed','未核查，需复访');enterField(ui);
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
  const ui=await setup(t,{adopted_records:[record({raw_value:malicious,reason:malicious,
    source:{...fieldSource(),original_description:malicious,recorded_by:'真实录入人'},
    reviews:[{actor:malicious,decision:'adopt',reason:malicious}]})]});
  assert.equal(ui.host.querySelectorAll('img,script').length,0);assert.match(ui.host.textContent,/真实录入人/);
  assert.ok(ui.host.textContent.includes(malicious));
  assert.equal(ui.host.querySelectorAll('option[value="photos"]').length,0);
});

test('duplicate submit is disabled and a server validation error keeps the repeated-item input',async t=>{
  const ui=await setup(t,{sources:[]});sharedEntry(ui,'components.items.kind','待核对原称');enterField(ui);
  ui.fill('item_key','坡脚设施 X');ui.state.hold=true;ui.state.failNext={status:400,message:'请补足原始记录'};
  const form=ui.host.querySelector('[data-attribute-form]');
  form.dispatchEvent(new ui.w.Event('submit',{bubbles:true,cancelable:true}));await until(()=>ui.state.release);
  form.dispatchEvent(new ui.w.Event('submit',{bubbles:true,cancelable:true}));assert.equal(ui.state.requests.length,1);
  ui.state.release();await until(()=>form.querySelector('[data-form-error]').textContent);
  assert.equal(form.elements.item_key.value,'坡脚设施 X');assert.equal(form.querySelector('[type=submit]').disabled,false);
});

test('external references use truthful registration metadata and disable fake PDF or field sources',async t=>{
  const ui=await setup(t,{sources:[]});
  sharedEntry(ui,'external_links','https://example.test/a\nhttp://example.test/b');
  const form=ui.host.querySelector('[data-attribute-form]');
  assert.equal(form.elements.source_kind,undefined);
  ui.fill('registrant','引用登记人');ui.fill('registered_at','2026-12-03');ui.fill('reference_basis','已有资料地址');
  await ui.submit();const body=ui.state.requests[0];
  assert.deepEqual(body.raw_value,['https://example.test/a','http://example.test/b']);
  assert.deepEqual(body.source,{kind:'reference_registration',registrant:'引用登记人',registered_at:'2026-12-03',basis:'已有资料地址'});
  assert.deepEqual(body.fact_scope,{});assert.equal('physical_page' in body.source,false);assert.equal('observer' in body.source,false);
});

test('attachment references only select existing archived figures and never offer upload inputs',async t=>{
  const figures=[{binding_id:'b1',snapshot_id:'snap1',index:0,page:2,caption:'既有图题',document:'原文.pdf',identity_ready:true},
    {binding_id:'b2',snapshot_id:'snap2',index:1,page:3,caption:'待归属图件',document:'另一原文.pdf',identity_ready:false}];
  const ui=await setup(t,{reference_options:{archived_figures:figures}});
  sharedEntry(ui,'photos','');const form=ui.host.querySelector('[data-attribute-form]');
  assert.equal(form.elements.raw_value,undefined);assert.equal(ui.host.querySelectorAll('input[type=file]').length,0);
  assert.equal(form.elements.figure_refs.options[1].disabled,true);form.elements.figure_refs.options[0].selected=true;
  ui.fill('registrant','登记人');ui.fill('registered_at','2026-12-03');ui.fill('reference_basis','引用已归档图题');
  await ui.submit();assert.deepEqual(ui.state.requests[0].raw_value,[{binding_id:'b1',snapshot_id:'snap1',index:0}]);
  assert.equal(ui.state.requests[0].source.kind,'reference_registration');
});

test('an adopted reference is labelled as a registration rather than engineering evidence',async t=>{
  const row=record({status:'adopted',field_code:'external_links',collection_kind:'external_reference',
    raw_value:['https://example.test/monitoring'],
    source:{kind:'reference_registration',registrant:'登记人',registered_at:'2026-12-03',basis:'已有监测平台网址',recorded_by:'录入乙'}});
  const ui=await setup(t,{records:[row],adopted_records:[row],summary:{records:1,pending:0,adopted:1,adopted_attributes:0,adopted_references:1,blocked:0}});
  assert.match(ui.host.textContent,/仅作资料引用/);assert.match(ui.host.textContent,/人工引用登记/);
  assert.doesNotMatch(ui.host.textContent,/观察人：登记人/);
});

test('empty archives display every dictionary field including the children of empty groups',async t=>{
  const ui=await setup(t);
  const names=()=>[...ui.host.querySelectorAll('[data-field]')].map(n=>n.dataset.field);
  const order=compiled.fields.map(f=>f.code);
  assert.equal(ui.host.querySelector('[aria-pressed=true]').dataset.viewMode,'all');
  assert.deepEqual(names(),order);
  assert.match(ui.host.textContent,/存在部件时填写/);
  assert.equal(ui.host.querySelector('[data-field="identity.side"] a').hash,'#identity');
  assert.equal(ui.host.querySelector('[data-field="identity.side"] [data-entry]'),null);
  assert.equal(ui.host.querySelector('[data-use-candidate],[name=field_code],[name=value_format]'),null);
  ui.click('[data-view-mode=filled]');
  assert.deepEqual(names(),[]);
  ui.click('[data-view-mode=blank]');
  assert.deepEqual(names(),order);
  ui.click('[data-field="geometry.height"] [data-show-help]');
  assert.match(ui.host.querySelector('.attribute-help').textContent,/只填本坡高度/);
  assert.match(ui.host.querySelector('.attribute-help a').href,/settings\.html\?field=geometry.height#attribute-descriptions/);
  ui.click('[data-field="geometry.height"] [data-show-help]');
  assert.equal(ui.host.querySelector('.attribute-help').hidden,true);
});

test('default view keeps zero, false and identity, and holes are detected per repeated object',async t=>{
  const adopted_records=[
    record({record_id:'a',field_code:'components.items.kind',item_key:'西侧',raw_value:'钢构件',unit:''}),
    record({record_id:'b',field_code:'components.items.width',item_key:'东侧',raw_value:'5～20',unit:'cm',
      normalized_value:{range:['50','200'],unit:'mm'}}),
    record({record_id:'c',field_code:'survey.observed',raw_value:false,unit:''}),
    record({record_id:'d',raw_value:'0',unit:'m'})
  ];
  const ui=await setup(t,{adopted_records,identity_values:{'identity.side':'右侧'}});
  assert.equal(ui.host.querySelector('[aria-pressed=true]').dataset.viewMode,'filled');
  assert.deepEqual([...ui.host.querySelectorAll('.attribute-value')].map(v=>v.textContent),['0 m','否','钢构件','5～20 cm','右侧']);
  assert.match(ui.host.textContent,/统一值 50～200 mm/);
  ui.click('[data-view-mode=blank]');
  assert.equal(ui.host.querySelector('[data-field="components.items.width"] .attribute-object').textContent,'西侧');
  assert.equal(ui.host.querySelector('[data-field="components.items.kind"] .attribute-object').textContent,'东侧');
  ui.click('[data-fill-field="components.items.width"]');
  ui.fill('raw_value','约5.050～20.08');ui.fill('unit','cm');ui.fill('actor','甲');ui.fill('reason','现场记录');
  ui.click('[data-view-mode=all]');
  await ui.submit();
  const body=ui.state.requests[0];
  assert.equal(body.item_key,'西侧');
  assert.equal(body.raw_value,'约5.050～20.08');assert.equal(body.unit,'cm');
});

test('the ordered project dictionary is visible on an empty and a populated dossier with field-specific help',async t=>{
  const dictionary=JSON.parse(readFileSync(path.join(__dirname,'../../config/slope-fields.json'),'utf8'));
  const fields=dictionary.sections.flatMap(section=>section.fields.map(f=>({...f,label_path:f.label_zh,section_label:section.label_zh})));
  assert.equal(fields.length,140);
  for(const code of ['slide_direction_deg','cracks.items.strike_deg','stability.residual_thrust_kn_m']){
    assert.ok(fields.some(f=>f.code===code),code);
  }
  for (const adopted_records of [[],[record({field_code:'slope_height_m',status:'adopted'})]]) {
    const ui=await setup(t,{adopted_records},{fields});
    assert.equal(ui.host.querySelector('[aria-pressed=true]').dataset.viewMode,adopted_records.length?'filled':'all');
    assert.equal(ui.host.querySelector('[data-view-mode=filled]').textContent,'已有值');
    ui.click('[data-view-mode=filled]');
    assert.deepEqual([...ui.host.querySelectorAll('[data-field]')].map(r=>r.dataset.field),adopted_records.map(r=>r.field_code));
    ui.click('[data-view-mode=all]');
    const rows=[...ui.host.querySelectorAll('article[data-field]')];
    assert.deepEqual(rows.map(r=>r.dataset.field),fields.map(f=>f.code));
    assert.equal(ui.host.querySelector('[data-field="cracks.items.strike_deg"] .attribute-empty').textContent,'暂无明细');
    assert.equal(ui.host.querySelector('[data-field="slide_direction_deg"] .attribute-empty').textContent,'未填');
    for (const [i,row] of rows.entries()) {
      row.querySelector('[data-show-help]').click();
      const help=row.querySelector('.attribute-help');
      assert.equal(help.hidden,false);
      assert.ok(help.textContent.includes(fields[i].description),fields[i].code);
      assert.equal(new URL(help.querySelector('a').href).searchParams.get('field'),fields[i].code);
    }
    assert.deepEqual(ui.state.requests,[]);
  }
});

test('明确的整坡前提可显示不适用，未填、局部否定和明细缺项不外推',async t=>{
  const fields=[
    {code:'has',label:'存在部件',data_type:'boolean'},
    {code:'items.width',label:'宽度',repeat_path:'items',conditions:[{field:'has',in:[true]}],condition_label:'存在部件为是'}
  ];
  const parent=record({field_code:'has',raw_value:false,normalized_value:false,unit:'',fact_scope:{scope_kind:'whole'}});
  for(const [adopted_records,expected] of [
    [[], '暂无明细'], [[parent],'当前不适用'],
    [[{...parent,fact_scope:{scope_kind:'local'}}],'暂无明细'],
    [[{...parent,raw_value:true,normalized_value:true}],'暂无明细']
  ]){
    const ui=await setup(t,{adopted_records},{fields});
    ui.click('[data-view-mode=all]');
    assert.equal(ui.host.querySelector('[data-field="items.width"] .attribute-empty').textContent,expected);
    assert.match(ui.host.textContent,/适用条件.*存在部件为是/);
  }
});

test('same source name in separate segments shows current ownership on values, missing siblings and edit forms',async t=>{
  const fields=['length_m','height_m'].map((key,i)=>({code:'body.'+key,label:['长度','高度'][i],unit:'m',data_type:'number',repeat_path:'body'}));
  const subjects=[{id:'a',label:'W1',display_path:'北段 / W1'},{id:'b',label:'W2',display_path:'南段 / W2'}];
  const adopted_records=subjects.map((s,i)=>record({record_id:'r'+i,subject_id:s.id,field_code:fields[0].code,
    status:'adopted',raw_value:i+6,item_key:'W1',fact_scope:factScope('W1')}));
  const ui=await setup(t,{subjects,adopted_records},{fields});
  ui.click('[data-view-mode=all]');
  const owners=[...ui.host.querySelectorAll('.attribute-object')].map(el=>el.textContent);
  assert.deepEqual(owners,['北段 / W1','南段 / W2','北段 / W1','南段 / W2']);
  assert.match(ui.host.querySelector('[data-record="r1"] .attr-evidence').textContent,/原记录 W1/);
  ui.click('[data-edit-record="r1"]');
  assert.match(ui.host.querySelector('[data-attribute-form] h4').textContent,/南段 \/ W2/);
  assert.equal(ui.host.querySelector('[name=item_key]').value,'W1');
  ui.fill('actor','甲');ui.fill('reason','核对资料');await ui.submit();
  assert.equal(ui.state.requests[0].subject_id,'b');
  assert.equal(ui.state.requests[0].item_key,'W1');
});

test('same plane name in two segments leaves independent holes and prefills only the selected position',async t=>{
  const fields=['direction_deg','dip_deg'].map((key,i)=>({code:'plane.'+key,label:['倾向','倾角'][i],unit:'°',data_type:'number',repeat_path:'plane'}));
  const segment=(part,i)=>record({record_id:'yc'+i,field_code:fields[i].code,item_key:'YC',raw_value:['283','42'][i],unit:'°',
    fact_scope:{...factScope(part),stage:'current',role:'observed',mode:'测线',symbol:'α',note:'单项附注',
      report_time:{raw:'报告发布',start:null,end:null,precision:'unknown'},scenario:{raw:'天然',status:'known',code:'natural'}}});
  const adopted_records=[segment('上段',0),segment('下段',1)];
  const ui=await setup(t,{adopted_records},{fields});
  const rows=()=>[...ui.host.querySelectorAll('.attribute-record')];
  assert.equal(rows().length,2);
  assert.match(rows()[0].textContent,/上段/);assert.match(rows()[1].textContent,/下段/);
  ui.click('[data-view-mode=all]');
  assert.equal(rows().length,4);
  ui.click('[data-view-mode=blank]');
  assert.deepEqual(rows().map(r=>r.dataset.field),['plane.direction_deg','plane.dip_deg']);
  assert.match(rows()[0].textContent,/下段 · 现状 · 天然/);assert.match(rows()[1].textContent,/上段 · 现状 · 天然/);
  ui.click('[data-fill-field="plane.direction_deg"]');
  assert.match(ui.host.querySelector('[data-attribute-form] h4').textContent,/YC · 下段/);
  ui.fill('raw_value','295');ui.fill('actor','甲');ui.fill('reason','补充现场调查');
  await ui.submit();
  const entry=ui.state.requests[0], scope=entry.fact_scope;
  assert.equal(entry.record_id,undefined);assert.equal(entry.item_key,'YC');
  assert.equal(scope.subject.part_raw,'下段');assert.equal(scope.stage,'current');
  assert.deepEqual(scope.scenario,adopted_records[1].fact_scope.scenario);
  assert.deepEqual(scope.observation_time,adopted_records[1].fact_scope.observation_time);
  assert.equal(entry.source.kind,'manual');assert.equal(scope.report_time.raw,'');
  assert.ok(!scope.mode && !scope.symbol && !scope.note && scope.role!=='observed');
});

test('server position joins only equivalent rows and keeps the original spelling for an edit',async t=>{
  const fields=compiled.fields.filter(f=>f.repeat_path==='components.items');
  const component=(code,i,key,part,position_key)=>record({record_id:'p'+i,field_code:code,item_key:key,
    fact_scope:factScope(part),position_key});
  const ui=await setup(t,{adopted_records:[
    component(fields[0].code,1,'YC','上段','upper'),
    component(fields[1].code,2,'ＹＣ','上 段','upper'),
    component(fields[1].code,3,'YC','下段','lower')
  ]},{fields});
  ui.click('[data-view-mode=all]');
  assert.equal(ui.host.querySelectorAll('.attribute-record').length,4);
  assert.match(ui.host.querySelector('.attribute-record:not([data-record])').textContent,/下段/);
  ui.click('[data-edit-record=p2]');
  assert.equal(ui.host.querySelector('[name=item_key]').value,'ＹＣ');
  assert.equal(ui.host.querySelector('[name="attribute_scope.part_raw"]').value,'上 段');
});

test('manual stability rows never infer whole-slope context and distinguish judgements',async t=>{
  const fields=['factor','requirement','conclusion'].map((code,i)=>({code:'stability.'+code,label:['计算系数','校核要求','结论'][i],
    data_type:i===2?'string':'number',unit:i===2?'':'1',repeat_path:'stability'}));
  const ui=await setup(t,{},{fields});
  for (const [i,field] of fields.entries()) {
    ui.click('[data-fill-field="'+field.code+'"]');
    const part=ui.host.querySelector('[name="attribute_scope.part_raw"]');
    assert.match(part.closest('label').textContent,/适用部位/);
    assert.equal(part.value,'');
    ui.fill('attribute_scope.part_raw',i===1?'W6':'整坡');
    ui.fill('item_key','天然');ui.fill('raw_value',['1.13','≥1.15','不满足'][i]);
    ui.fill('actor','甲');ui.fill('reason','勘察表');await ui.submit();
    const scope=ui.state.requests[i].fact_scope;
    assert.equal(scope.subject.part_raw,i===1?'W6':'整坡');
    assert.equal(scope.role,['computed','requirement','judgement'][i]);
  }
});

test('a reading keeps its measurement basis and switches off the scenario without retaining a stale label',async t=>{
  const fields=[{code:'monitoring.measurement',label:'监测读数',unit:'mm',data_type:'number',repeat_path:'monitoring'}];
  const ui=await setup(t,{},{fields});
  sharedEntry(ui,fields[0].code,'7');
  ui.fill('item_key','测点 A');
  const details={metric:'位移',type:'累计',direction:'横向',datum:'0',start:'2025-01-01',basis:'首次测量'};
  for (const [key,v] of Object.entries(details)) ui.fill('measurement.'+key,v);
  const raw=ui.fill('attribute_scope.scenario.raw','天然');
  ui.fill('attribute_scope.scenario.status','not_applicable');
  assert.equal(raw.value,'');assert.equal(raw.disabled,true);
  ui.fill('attribute_scope.scenario.status','known');assert.equal(raw.value,'天然');
  ui.fill('attribute_scope.scenario.status','not_applicable');
  await ui.submit();
  const scope=ui.state.requests[0].fact_scope;
  assert.deepEqual(scope.measurement,details);
  assert.deepEqual(scope.scenario,{status:'not_applicable',raw:''});
  assert.match(ui.w.SlopeKGEvidenceScope.summary(scope),/不适用/);
});

test('repeated natural condition keeps the object visible once on edits and changed object in the journal',async t=>{
  const fields=[{code:'stability.factor',label:'稳定性系数',unit:'1',data_type:'number',repeat_path:'stability'}];
  const make=(part,id)=>record({record_id:id,revision:3,item_key:'天然',field_code:fields[0].code,unit:'1',raw_value:'1.158',
    fact_scope:{...factScope(part),stage:'current',role:'computed',mode:'滑移',symbol:'Fs',note:'剖面 A',
      scenario:{raw:'天然',status:'known',code:'natural'}},
    changes:[{actor:'乙',reason:'核对原表',part:'W4',scenario:'降雨',unit:'1',changes:{raw_value:{before:'1.2',after:'1.3'}}}]});
  const adopted_records=[make('W5','first'),make('W6','second')], ui=await setup(t,{adopted_records},{fields});
  const row=ui.host.querySelector('[data-record=second]');
  assert.equal(row.textContent.match(/天然/g).length,1);assert.match(row.textContent,/W6/);
  assert.match(row.querySelector('.attr-change').textContent,/W4 · 降雨/);
  ui.click('[data-edit-record=second]');
  assert.match(ui.host.querySelector('[data-attribute-form] h4').textContent,/天然 · W6/);
  ui.fill('raw_value','1.151');ui.fill('actor','乙');ui.fill('reason','以原表为准');
  await ui.submit();
  const body=ui.state.requests[0];
  assert.equal(body.record_id,'second');assert.equal(body.record_revision,3);
  assert.equal(body.item_key,'天然');assert.deepEqual(body.fact_scope,adopted_records[1].fact_scope);
});

test('alternate units and repeated measurements preserve exact input and scope through editing',async t=>{
  const field={code:'gradient',data_type:'number',label:'坡度',units:['°','坡比','%'],
    unit_constraints:{'°':{minimum:0,maximum:90},'%':{minimum:0}}};
  const scope={...factScope('上边坡'),role:'computed',stage:'design',symbol:'坡率',mode:'断面测量'};
  const item=record({field_code:'gradient',raw_value:'1:0.8000',unit:'坡比',fact_scope:scope,
    normalized_value:{ratio:['1','0.8'],unit:'坡比'}});
  const ui=await setup(t,{adopted_records:[item]}, {fields:[field]});
  assert.match(ui.host.textContent,/上边坡 · 设计 · 计算 · 断面测量 · 坡率/);
  assert.match(ui.host.textContent,/统一值 1∶0.8/);
  ui.click('[data-show-help]');
  assert.match(ui.host.querySelector('.attribute-help').textContent,/°　最小值 0 · 最大值 90 · %　最小值 0/);
  ui.click('[data-edit-record]');
  assert.equal(ui.host.querySelector('select[name=unit]').value,'坡比');
  ui.fill('actor','甲');ui.fill('reason','重新量测');
  await ui.submit();
  const first=ui.state.requests[0];
  assert.equal(first.raw_value,'1:0.8000');assert.equal(first.unit,'坡比');
  assert.equal(first.fact_scope.stage,'design');assert.equal(first.fact_scope.mode,'断面测量');
  assert.equal(first.fact_scope.role,'computed');assert.equal(first.fact_scope.symbol,'坡率');
  ui.click('[data-add-row]');
  ui.fill('unit','°');ui.fill('raw_value','约76.100～85');ui.fill('actor','乙');ui.fill('reason','另一部位');
  ui.fill('attribute_scope.part_raw','下边坡');
  await ui.submit();
  assert.equal(ui.state.requests[1].record_id,undefined);
  assert.equal(ui.state.requests[1].unit,'°');
  assert.equal(ui.state.requests[1].raw_value,'约76.100～85');
});

test('boundaries, dimensionless factors and source pages remain distinct and do not lose decimals',async t=>{
  const contract={fields:[...compiled.fields,{code:'factor',label:'稳定系数',unit:'1',data_type:'number'}]};
  const ui=await setup(t,{adopted_records:[
    record({raw_value:'最大约28',normalized_value:{stat:'最大',about:true,value:'28.000',unit:'m'},source:pdfSource()}),
    record({record_id:'r2',field_code:'factor',unit:'1',raw_value:'大于1.15',normalized_value:{op:'>',value:'1.1500',unit:'1'}})
  ]},contract);
  assert.match(ui.host.textContent,/统一值 最大约28\.000 m/);
  assert.match(ui.host.textContent,/统一值 >1\.1500/);
  assert.doesNotMatch(ui.host.textContent,/大于1\.15 1/);
  assert.deepEqual([...ui.host.querySelectorAll('[data-record=r1] .attribute-source a')].map(a=>a.hash),['#page=2','#page=3']);
  ui.click('[data-edit-record=r2]');
  assert.equal(ui.host.querySelector('[name=unit]'),null);
  ui.fill('raw_value','1.237');ui.fill('actor','复核人');ui.fill('reason','计算表');
  await ui.submit();
  assert.equal(ui.state.requests[0].unit,'1');
});

test('refresh keeps edits but never overwrites a record that has been changed elsewhere',async t=>{
  const ui=await setup(t,{adopted_records:[record({status:'adopted'})]});
  ui.click('[data-edit-record]');ui.fill('actor','甲');ui.fill('reason','更正');ui.fill('raw_value','约10.50');
  ui.state.failNext={status:409,message:'已发生变更'};
  await ui.submit();
  ui.state.view.adopted_records[0].revision++;
  ui.click('[data-form-error] [data-reload-attributes]');
  await until(()=>ui.host.querySelector('[type=submit]').disabled);
  assert.equal(ui.host.querySelector('[name=raw_value]').value,'约10.50');
  assert.match(ui.host.querySelector('[data-form-error]').textContent,/仅供复制/);
  await ui.submit();
  assert.equal(ui.state.requests.length,1);
});

test('initial archive read failure offers a retry with no write',async t=>{
  const ui=await setup(t,{failFirst:true});
  assert.match(ui.host.textContent,/读取暂时失败/);
  ui.click('[data-reload-attributes]');
  await until(()=>ui.host.querySelector('[data-fill-field]'));
  assert.equal(ui.state.requests.length,0);
});

test('hover opens help without focus and Escape dismisses it from anywhere',async t=>{
  const {w,host}=await setup(t);
  const button=host.querySelector('[data-show-help]');
  const hover=new w.Event('pointerover',{bubbles:true});
  Object.assign(hover,{pointerType:'mouse'});
  button.dispatchEvent(hover);
  assert.equal(button.getAttribute('aria-expanded'),'true');
  w.document.body.dispatchEvent(new w.KeyboardEvent('keydown',{bubbles:true,key:'Escape'}));
  assert.equal(button.getAttribute('aria-expanded'),'false');
  button.click();
  button.click();
  assert.equal(button.getAttribute('aria-expanded'),'false');
});

test('keep source terms and precision without guessing between different spellings',async t=>{
  const {w}=await setup(t);
  const {cellWording,compactScope}=w.SlopeKGApi;
  assert.equal(cellWording(1.3,'现状工况',[{quote:'现在工况'},{quote:'1.30'}]),
    '原词 现在工况　规范工况 现状工况 · 原数 1.30　规范值 1.3');
  assert.equal(cellWording(1.3,'',[{quote:'1.30 与 1.300'}]),'');
  assert.equal(cellWording(1.3,'',[{quote:'-1.30'}]),'');
  assert.equal(compactScope(['甲 / A-A′剖面','A-A’剖面|天然工况|天然工况','计算单元 A-A′剖面']),'甲 / A-A′剖面 · 天然工况');
});

test('mode and condition in a composite item key are shown once with the original kept in evidence',async t=>{
  const adopted_records=[record({status:'adopted',item_key:'滑移式-现在工况',raw_value:1.3,
    fact_scope:{...factScope(''),mode:'滑移式',scenario:{raw:'现在工况',status:'known'}},
    source:{...pdfSource(),references:[{physical_page:1,quote:'现在工况'},{physical_page:1,quote:'1.30'}]}})];
  const {host}=await setup(t,{adopted_records});
  const row=host.querySelector('[data-record=r1]');
  assert.equal(row.querySelector('.attribute-object').textContent,'滑移式');
  assert.equal(row.querySelector('.attr-condition').textContent,'现在工况');
  assert.match(row.querySelector('.attr-evidence').textContent,/原记录 滑移式-现在工况.*原数 1.30/);
});

test('an assigned subject whose official name contains the condition retains the full name just once',async t=>{
  const key='滑移式-现在工况';
  const subjects=[{id:'m',label:key,display_path:'东段 / '+key}];
  const adopted_records=[record({status:'adopted',subject_id:'m',item_key:key,
    fact_scope:{...factScope('A-A′剖面'),mode:'滑移式',scenario:{raw:'现在工况',status:'known'}}})];
  const {host}=await setup(t,{subjects,adopted_records});
  const row=host.querySelector('[data-record=r1]');
  assert.equal(row.querySelector('.attribute-object').textContent,'东段 / '+key);
  row.querySelector('.attr-evidence').remove();
  assert.equal(row.textContent.match(/现在工况/g).length,1);
  assert.equal(row.textContent.match(/滑移式/g).length,1);
  assert.match(row.textContent,/A-A′剖面/);
});

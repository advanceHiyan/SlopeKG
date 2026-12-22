const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {execFileSync} = require('node:child_process');
const {join} = require('node:path');
const {setTimeout: pause} = require('node:timers/promises');
const {JSDOM, VirtualConsole} = require('jsdom');

const root = join(__dirname, '../..');
const read = file => readFileSync(join(root, 'web', file), 'utf8');
// Build the real contract in memory, without opening a database, model or server.
const fixture = JSON.parse(execFileSync(process.env.PYTHON || 'python', ['-B','-X','utf8','-c',`
import sys, json
sys.path[:0]=['src','tests']
from slopekg.assessment.professional_rules import catalog, trial
from slopekg.library.attribute_contract import compile_dictionary
from calculation_examples import example
rules=catalog()
fields=compile_dictionary(json.loads(open('config/slope-fields.json',encoding='utf8').read()))['fields']
cases={r['method']:example(r['method']) for r in rules if 'input_schema' in r}
cases['debris']={'choices':['A']*15}
print(json.dumps(dict(rules=rules,fields=fields,cases=cases,results={k:trial(k,v) for k,v in cases.items()}),ensure_ascii=False))
`], {cwd:root, encoding:'utf8', maxBuffer:2e6, windowsHide:true}));

async function open(t, route, handler, {failCatalog=false}={}) {
  const errors=[], calls=[];
  const vc = new VirtualConsole().on('jsdomError', e => errors.push(e.message));
  const url=new URL(route.includes('.html') ? route : 'rules.html#'+route,'http://local.test/web/');
  const {window:w}=new JSDOM(read(url.pathname.split('/').pop()), {runScripts:'outside-only',virtualConsole:vc,url:url.href});
  t.after(()=>{ w.close(); assert.deepEqual(errors,[]); });
  w.fetch=async (path,opts)=>{
    let data;
    if (path==='/api/professional/rules' && failCatalog) {failCatalog=false;throw Error('目录暂不可用');}
    if (path==='/api/professional/rules') data={rules:fixture.rules,changes:[{date:'今日',author:'专家',summary:'补充依据'}]};
    else if (path==='/api/attribute-dictionary') data={compiled_contract:{fields:fixture.fields}};
    else if (path==='/api/professional/trial') {
      const body=JSON.parse(opts.body);
      calls.push(body);
      data=fixture.results[body.method];
    } else if (handler) {
      const body=opts.body ? JSON.parse(opts.body) : undefined;
      calls.push({path,body});
      data=await handler(path.replace('/api/professional/',''),body);
    } else throw Error(path);
    return {ok:true,json:async()=>data};
  };
  for (const script of w.document.scripts) w.eval(read(new URL(script.src).pathname.split('/').pop()));
  await pause(0);
  const $=selector=>w.document.querySelector(selector);
  const all=selector=>[...w.document.querySelectorAll(selector)];
  const choose=id=>$('[href="#'+id+'"]').click();
  const fill=(el,value)=>{el.value=value;el.dispatchEvent(new w.Event('input',{bubbles:true}));};
  return {w,$,all,choose,fill,calls};
}

test('规则按导图可找，锚点、字段和变更记录可读',async t=>{
  const {$,all,choose,fill,w}=await open(t,'annex10');
  assert.equal(fixture.rules.length,24);
  assert.equal($('#analysis'),null);
  assert.equal($('#pr-import-info').hidden,true);
  $('#pr-import').click();
  assert.equal($('#pr-import-info').hidden,false);
  assert.match($('#pr-import-info').textContent,/规则资料导入功能正在建设中/);
  $('#pr-import').click();
  assert.equal($('#pr-import-info').hidden,true);
  for (const id of ['stable','numerical','gb14','gb_hazard','synthesis']) {
    choose(id);
    const rule=fixture.rules.find(r=>r.method===id);
    assert.ok($('#pr-content').textContent.includes(rule.source));
    assert.ok($('.pr-route').textContent.includes(rule.route));
    assert.deepEqual(all('.pr-route a').map(a=>a.hash.slice(1)),rule.related);
  }
  choose('annex10');
  assert.equal(all('#pr-list a').length,fixture.rules.length);
  assert.match($('#pr-content h2').textContent,/附表十/);
  assert.match($('.pr-fields').textContent,/日降雨量/);
  assert.match($('#pr-content').textContent,/90.*65.*25.*55.*85/);
  assert.match($('.pr-changes').textContent,/专家.*补充依据/);
  fill($('#pr-search'),'后缘拉张');
  choose('movement');
  assert.equal(w.location.hash,'#movement');
  assert.match($('#pr-content').textContent,/无多部位联动/);
  assert.match($('#pr-content').textContent,/后缘拉张单独发育.*未形成贯通整体变形体系/);
  fill($('#pr-search'),'并不存在的词');
  assert.equal(all('#pr-list a').length,0);
  assert.match($('#pr-list').textContent,/未找到/);
  fill($('#pr-search'),'');
  const displayNames={
    stable:'“非常稳定、不会变形”依据核查',
    stability_gb:'滑坡稳定系数分档',stability_3334:'滑坡正常工况稳定状态',
    bishop_d30:'简化毕肖普法（Bishop）',thrust_3334:'滑坡支挡设计推力与工况试算',
    circular_project_20261127:'圆弧滑动法',planar_project_20261127:'平面滑动法',
  };
  assert.doesNotMatch($('#pr-list').textContent,/3334|1127|来件|GB表/);
  for(const r of fixture.rules) {
    choose(r.method);
    assert.equal($('#pr-content h2').textContent,displayNames[r.method]||r.title);
    assert.equal($('#pr-list [aria-current] span').textContent,$('#pr-content h2').textContent);
    assert.ok($('.pr-source').textContent.includes(r.source));
    assert.doesNotMatch($('#pr-content').textContent,/\w+_\w+_\w+|method_version|Python|AI 核查条件|专业研判/);
    assert.ok(r.criteria.every(item=>!('checks' in item)));
  }
});

test('每个公式按真实输入结构提交，条块和缺项不填零，改值撤下旧结果',async t=>{
  const {all,$,choose,calls,fill}=await open(t,'debris');
  for(const [id,values] of Object.entries(fixture.cases)) {
    choose(id);
    const expected={...values};
    if($('.pr-solver')) expected.solver={};
    for(const [k,v] of Object.entries(values)){
      if(k==='slices'){
        for(let i=1;i<v.length;i++) $('[data-add]').click();
        v.forEach((row,i)=>Object.entries(row).forEach(([key,val])=>
          fill(all('.pr-slices fieldset')[i].querySelector('[name="'+key+'"]'),val)));
      } else if(k==='bracket') v.forEach((x,i)=>fill($('[name=limit'+i+']'),x));
      else if(k==='choices') v.forEach((x,i)=>fill(all('[name=choice]')[i],x));
      else fill($('[name="'+k+'"]'),v);
    }
    $('[type=submit]').click(); await pause(0);
    assert.deepEqual(calls.at(-1),{method:id,inputs:expected});
    assert.ok($('.pr-receipt').textContent.includes(String(fixture.results[id].value)),id);
    fill($('.pr-trial input, .pr-trial select'),'');
    assert.equal($('.pr-receipt').textContent,'');
  }
  assert.equal(all('[name=choice]').length,15);
  $('[type=submit]').click();
  assert.equal(calls.at(-1).inputs.choices[0],'');
  choose('movement');choose('debris');
  assert.equal(all('[name=choice]')[1].value,'A');
});

test('评分表和触发条文供查阅，八项自动计算均标明可试算并说明取参方式',async t=>{
  const {$,all,fill,choose}=await open(t,'annex9');
  assert.match($('.pr-lead').textContent,/0\.985.*合成方法未明/);
  assert.match($('.pr-lead').textContent,/0～30高、30～70中等、70～100低/);
  choose('annex10');assert.match($('.pr-lead').textContent,/同一滑坡调查单元.*1\.000/);
  choose('monitor');assert.match($('#pr-content').textContent,/Δx\/Δt/);
  choose('collapse');assert.match($('.pr-route').textContent,/交线/);
  choose('stability');assert.match($('.pr-route').textContent,/抗剪参数/);
  choose('external');assert.match($('#pr-content').textContent,/人类扰动/);
  fill($('#pr-search'),'条文研判');
  assert.equal(all('#pr-list a').length,fixture.rules.filter(r=>!r.tools.length).length);
  for(const id of all('#pr-list a').map(link=>link.hash.slice(1))) {
    choose(id);
    assert.equal($('#pr-content h2').textContent,$('#pr-list [aria-current] span').textContent);
    assert.equal($('.pr-trial'),null);
  }
  fill($('#pr-search'),'分析计算');
  assert.equal(all('#pr-list a').length,fixture.rules.filter(r=>r.tools.length&&!fixture.cases[r.method]).length);
  choose('monitor');
  assert.match($('.pr-route').textContent,/预警/);
  fill($('#pr-search'),'自动计算 · 可试算');
  assert.equal(all('#pr-list a').length,8);
  for (const id of Object.keys(fixture.cases)) {
    choose(id);
    assert.equal($('#pr-list [aria-current] small').textContent,'自动计算 · 可试算');
    assert.ok($('.pr-lead').textContent.includes('专业分析会自动取参调用此公式；下方表单供人工单独输入参数试算（不读取档案、不保存结果）。'));
  }
  choose('stability_3334');
  assert.equal(all('[name=scenario] option').length,2);
  assert.match($('[name=grade]').textContent,/临时工程/);
  assert.match($('#pr-content').textContent,/临时工程按注4可取 1.05/);
  fill($('#pr-search'),'');
  choose('planar_project_20261127');
  assert.match($('[name=scenario]').textContent,/降雨.*饱和.*其他水作用/);
  for (const id of ['imbalance_d30','thrust_3334']) {
    choose(id);
    assert.match($('[name=scenario]').textContent,/降雨.*暴雨.*饱和/);
    assert.match($('[name=parameter_basis]').textContent,/已按饱和条件折减/);
    assert.equal($('[name=target_slice]').min,'1');
    assert.equal($('[name^=extra_kn]').required,false);
  }
});

test('八种示例实际提交可计算的参数，保留手填值，清空后不留示例结果',async t=>{
  const {$,calls,choose,fill}=await open(t,'stability_gb');
  fill($('[name=fs]'),1.2);
  $('[data-example]').click();await pause(0);
  assert.equal(calls.length,0);
  assert.equal($('[name=fs]').value,'1.2');
  $('[type=reset]').click();
  for(const id of Object.keys(fixture.cases)){
    choose(id);
    $('[data-example]').click();await pause(0);
    assert.equal(calls.at(-1)?.method,id,id);
    assert.match($('.pr-receipt').textContent,/演示数据试算/);
    assert.equal($('.pr-demo').hidden,false);
    assert.equal($('[data-example]').disabled,true);
    $('[type=reset]').click();
    assert.equal($('.pr-demo').hidden,true);
    assert.equal($('.pr-receipt').textContent,'');
    assert.equal($('[data-example]').disabled,false);
  }
  assert.equal(calls.length,8);
  const results=JSON.parse(execFileSync(process.env.PYTHON||'python',['-B','-X','utf8','-c',`
import sys,json
sys.path.insert(0,'src')
from slopekg.assessment.professional_rules import trial
requests=json.load(sys.stdin)
print(json.dumps({r['method']:trial(**r) for r in requests},ensure_ascii=False))`],
    {input:JSON.stringify(calls),cwd:root,encoding:'utf8',windowsHide:true}));
  for(const [key,r] of Object.entries(results)) assert.equal(r.status,'ok',key);
  assert.equal(results.stability_3334.value,'欠稳定');
  assert.equal(results.stability_gb.value,'不稳定');
  assert.equal(results.debris.message,'原表86分空档');
  assert.ok(Math.abs(results.planar_project_20261127.value-Math.tan(Math.PI/6)/Math.tan(Math.PI/9))<1e-10);
});

const slopes=[{id:'A',name:'一号坡'},{id:'B',name:'二号坡'}];
function report(extra={}) {
  return {
    id:'one',status:'complete',slope_id:'A',slope_name:'一号坡',method:'',created:'2026-12-16T07:28:00+08:00',
    summary:'**失稳模式应分开判断** [D1:9] [A1]',
    findings:[
      {method:'stability',title:'工况对照',body:'原文 [D1:10]，原判见 [A1]，差值 [C1]。',refs:['D1:10','A1','C1']},
      {method:'other',title:'原文矛盾',body:'依据 [N1:3] [N2:1] <img src="x">',refs:['F1']},
    ],
    sources:{D1:{id:'doc',label:'调查.pdf',url:'/api/slope-library/source?source=doc',pages:16},
      N1:{label:'规范.pdf',url:'/api/professional/original?sha=n1',pages:50},
      N2:{label:'说明.docx',url:'/api/professional/original?sha=n2',pages:1}},
    references:{A1:{label:'系数',subject:'岩体',document:'D1',quote:'正常工况 1.20',page:10,value:1.2},
      F1:{label:'水位',document:'D1',quote:'附图定水位',page:9}},
    receipts:[{id:'C1',method:'stability',refs:['A1'],title:'系数差值',inputs:{before:1.2,after:0.98},
      result:{value:-0.22,status:'ok',message:'差值为 -0.22',intermediates:{mode:'滑移'}}}],
    notes:[],issues:[],...extra,
  };
}
const payload=items=>({items,model:'demo-model'});
async function readReport(t, extra) {
  const saved=report(extra);
  return open(t,'analysis.html?slope_id=A&id=one',path=>{
    if (path==='slopes') return {slopes};
    if (path==='analyses?slope_id=A') return payload([saved]);
    if (path==='analysis?id=one') return saved;
    throw Error(path);
  });
}
test('按原报告顺序展示全部正文，不按措辞折叠、重写或调整顺序',async t=>{
  const {$,all,calls}=await readReport(t,{summary:'',notes:[{text:'原报告几何时期不明。'}],findings:[
    {method:'other',title:'结论先行',body:'- **模式二矛盾**：原算有异议 [D1:9-10]。\n- **现状判断**：仍有落石。需复查。'},
    {method:'annex9',title:'附表九',body:'资料不足，已确定分项小计4.4分，不能给总分。'},
    {method:'stable',title:'非常稳定',body:'不支持。反证为边沟堵塞。'},
    {method:'numerical',title:'模拟',body:'没有稳定性数值模型。'},
    {method:'slide',title:'滑坡',body:'**不适用。** 未见滑坡。'},
    {method:'other',title:'不适用/不能成立的方法',body:'**stability_3334**：无输入。\n\n---\n\n**反证**\n尚无爆后重算。'}
  ]});
  assert.equal($('.ra-summary'),null);
  assert.equal(all('#ra-block-0 a').length,2);
  assert.equal($('.ra-body').firstElementChild.className,'ra-correction');
  assert.equal(all('.ra-body article').length,6);
  assert.match($('.ra-body').textContent,/模式二矛盾.*现状判断.*4\.4.*堵塞.*数值模型.*不适用.*stability_3334.*爆后重算/s);
  assert.equal($('#ra-limited'),null);
  assert.equal($('#ra-setup').hidden,true);
  $('#ra-new').click();
  assert.equal($('#ra-setup').hidden,false);
  assert.equal(calls.filter(c=>c.body).length,0);
});
test('首屏显示调查时间与事实，并列计算显示对象、条件和对应分支',async t=>{
  const {$,all}=await readReport(t,{summary:'# 结论摘要\n\n1. **2019年11月现场调查时有变形**，前缘隆起 [C1][C2]。\n2. **危险性** 见 [C3][C4]。',
    receipts:[
      ...['坡脚','整坡'].map((part,i)=>({id:'C'+(i+1),method:'annex9',title:part+' · 附表九斜坡危险性评价表',
        inputs:{values:{slope_gradient:{range:[25,45],unit:'°'}}},result:{value:null}})),
      ...['强','中等'].map((development,i)=>({id:'C'+(i+3),method:'gb_hazard',title:'条件比较',
        inputs:{development,harm:'中等'},result:{value:'中等'}}))
    ]});
  assert.match($('.ra-summary').textContent,/2019年11月现场调查.*前缘隆起/);
  assert.equal(new Set(all('.ra-summary .ra-calc').map(b=>b.textContent)).size,4);
  assert.match($('[data-cite="C1"]').textContent,/附表九.*坡脚.*坡度25～45°/);
  assert.match($('[data-cite="C3"]').textContent,/表17.*强发育.*危害中等/);
  for (const el of all('.ra-picker select')) assert.equal(el.nextElementSibling.textContent,el.selectedOptions[0].textContent);
});
test('勘察与成文时点按原文呈现，不自动推断资料时点',async t=>{
  for (const date of ['2019年外业、2020-07报告','2019外业、2020成文','按2021年8月勘察时点']) {
    const {$}=await readReport(t,{summary:'',findings:[{method:'other',title:'结论先行',body:'监测日2015-02-08。报告时点（'+date+'）。'}]});
    assert.ok($('#ra-block-0').textContent.includes(date));
    assert.equal($('.ra-period'),null);
  }
});
test('已采用属性的识别备注和补充页在依据中按引用保留',async t=>{
  const {$,all}=await readReport(t,{references:{A1:{label:'坡高',document:'D1',value:12,
    recognition:[{key:'F1',uncertainty:'限前段，<未测>不等于零'}],references:[{physical_page:1,quote:'前段12m'}],
    supporting_sources:[{document:'D1',references:[{physical_page:2,quote:'剖面复核'}]}]}}});
  $('[data-area="sources"]').click();
  const item=$('[data-ref="A1"]');
  assert.match(item.textContent,/识别备注.*限前段，<未测>不等于零.*前段12m.*剖面复核/s);
  assert.deepEqual(all('[data-ref="A1"] [data-physical]').map(a=>a.dataset.physical),['1','2']);
});
test('混凝土标号与普通编号保留原文，只有明确引用生成链接',async t=>{
  const {$,all}=await readReport(t,{summary:'高50cm，C10混凝土。D1:9 [C10][C10-C11][D1:9-10] [C11-C10]',
    findings:[{method:'other',title:'范围引用',body:'见 [C10-C11]',refs:['C10','C11','A1']}],
    receipts:['C10','C11'].map(id=>({id,method:'monitor',title:'测点',inputs:{},result:{}}))});
  assert.match($('.ra-summary').textContent,/C10混凝土。D1:9/);
  assert.equal(all('.ra-summary [data-cite="C10"]').length,2);
  assert.equal(all('.ra-summary [data-cite="C11"]').length,1);
  assert.deepEqual(all('#ra-block-0 [data-cite]').map(el=>el.dataset.cite),['C10','C11','A1']);
  assert.equal(all('.ra-summary a').length,2);
});
test('引用跟随当前报告，计算弹窗和列表均有中文名称、读数表和可追溯精度',async t=>{
  const {$,all}=await readReport(t,{summary:'[D1:9][N1:3][A1][C1]，D1:10的C18kPa。',
    receipts:[{id:'C1',title:'裂缝监测一号点',method:'monitor',refs:['D1:9','A1'],inputs:{unit:'mm',
      samples:[{time:'2025-01-01T00:00:00',value:2},{time:'2025-01-04T08:00:00',value:3}]},
      result:{value:0.33333333333,unit:'mm/d',message:'平均 0.33333333333 mm/d',
        intermediates:{分段:[{start:'2025-01-01T00:00:00',end:'2025-01-04T08:00:00',start_value:2,
          end_value:3,rate_unit:'mm/d',intervals:1,rate:0.33333333333}]}}}]});
  assert.match($('.ra-summary').textContent,/原报告 P.9.*条文·规范.*档案·岩体·系数.*计算·裂缝监测一号点 · 2 次.*D1:10.*C18kPa/);
  assert.match($('.ra-summary a').title,/调查.pdf.*第 9 页/);
  assert.match($('[data-cite="C1"]').title,/裂缝监测一号点.*调查.pdf/);
  const dialog=$('#ra-evidence');
  dialog.showModal=()=>dialog.open=true;
  $('[data-cite="C1"]').click();
  const verify=el=>{
    assert.doesNotMatch(el.textContent,/samples|time|start_value|end_value|intervals|rate_unit|T00:00|333333/);
    assert.match(el.textContent,/0\.333.*观测日期.*读数.*2025-01-04 08:00.*起始值.*结束值/s);
    assert.equal(el.querySelector('span[title]').title,'原值 0.33333333333');
  };
  verify(dialog);
  assert.equal(all('#ra-evidence tbody tr').length,3);
  assert.equal(all('#ra-evidence td.ra-date').length,4);
  dialog.open=false;
  $('[data-area=receipts]').click();
  verify($('.ra-body'));
});
test('链接定位报告，原页、计算、摘录、备注、单项重算及保留旧报告',async t=>{
  const tasks=[report()];
  const {w,$,all,calls}=await open(t,'analysis.html?slope_id=A&id=one',(path,body)=>{
    if (path==='slopes') return {slopes};
    if (path==='analyses?slope_id=A') return payload(tasks.slice());
    if (path==='analysis?id=one') return tasks[0];
    if (path==='note') {
      tasks[0]=report({notes:[{method:body.method,text:body.text}]});
      return tasks[0];
    }
    if (path==='analyze') return report({method:body.method,id:'two',parent_id:body.parent_id});
    if (path==='remove') return {removed:true};
    throw Error(path);
  });
  assert.equal($('#assessmentRules'),null);
  assert.equal($('#ra-model').textContent,'demo-model');
  assert.match($('.ra-fee').textContent,/关联原件.*按量计费/);
  assert.equal($('.ra-summary strong').textContent,'失稳模式应分开判断');
  assert.match($('.ra-summary a').href,/source=doc#page=9$/);
  assert.equal($('.ra-body img'),null);
  const preview=$('#ra-page');
  preview.showModal=()=>preview.open=true;
  $('.ra-summary a').click();
  assert.ok(preview.open);
  assert.equal(preview.querySelector('strong').textContent,'PDF 文件第 9 / 16 页');
  assert.match(preview.querySelector('img').src,/page\?source=doc&page=9$/);
  preview.querySelector('[data-page-step="1"]').click();
  assert.equal(preview.querySelector('strong').textContent,'PDF 文件第 10 / 16 页');
  assert.match(preview.querySelector('img').src,/page=10$/);
  preview.open=false;
  preview.onclose();
  assert.equal(preview.querySelector('img').getAttribute('src'),null);
  assert.equal(all('[data-run]').length,1);
  assert.match($('#ra-block-1 a.ra-source').href,/sha=n1#page=3$/);
  assert.match(all('#ra-block-1 a.ra-source')[1].href,/sha=n2$/);
  const dialog=$('#ra-evidence');
  dialog.showModal=()=>dialog.open=true;
  dialog.close=()=>dialog.open=false;
  $('[data-cite="A1"]').click();
  assert.match(dialog.textContent,/正常工况 1\.20/);
  assert.match(dialog.querySelector('a').href,/source=doc#page=10$/);
  dialog.close();
  $('[data-cite="C1"]').click();
  assert.match(dialog.textContent,/差值.*-0\.22/s);
  dialog.close();
  $('[data-area=receipts]').click();
  assert.match($('.ra-body').textContent,/原工况系数.*1.2.*对照工况系数.*0.98/s);
  $('[data-area=sources]').click();
  assert.equal(all('#ra-quotes article').length,2);
  $('[data-area=notes]').click();
  $('#ra-note select').value='stability';
  $('#ra-note textarea').value='核对剖面与计算工况';
  $('#ra-note button').click();
  await pause(0);
  assert.deepEqual(calls.at(-1).body,{id:'one',method:'stability',text:'核对剖面与计算工况'});
  assert.match($('.ra-text').textContent,/核对剖面/);
  $('[data-area=findings]').click();
  assert.match($('.ra-correction').textContent,/核对剖面/);
  let prompt;
  w.confirm=s=>{prompt=s;return false;};
  $('[data-run]').click();
  assert.match(prompt,/按量计费/);
  assert.equal(calls.filter(c=>c.path.endsWith('/analyze')).length,0);
  w.confirm=()=>true;
  $('[data-run]').click();
  await pause(0);
  assert.deepEqual(calls.at(-1).body,{method:'stability',slope_id:'A',parent_id:'one'});
  assert.equal($('#ra-history').value,'two');
  assert.equal(all('#ra-history option').length,2);
  $('#ra-history').value='one'; $('#ra-history').dispatchEvent(new w.Event('change'));
  await pause(0);
  w.confirm=s=>{prompt=s;return false;};
  $('[data-post=remove]').click();
  assert.match(prompt,/一号坡.*1 条备注.*原件、档案和其他报告均保留/s);
  assert.equal(calls.filter(c=>c.path.endsWith('/remove')).length,0);
  w.confirm=()=>true;
  tasks.length=0;
  $('[data-post=remove]').click();
  await pause(0);
  assert.deepEqual(calls.filter(c=>c.path.endsWith('/remove')).map(c=>c.body),[{id:'one'}]);
  assert.equal($('#ra-report').textContent,'');
  assert.ok(!w.location.search.includes('id=one'));
});
test('整坡提交只发一次，轮询到结果，回看规则再选用方法时保留边坡和报告',async t=>{
  let refresh;
  const {w,$,calls}=await open(t,'analysis.html',path=>{
    if (path==='slopes') return {slopes};
    if (path==='analyses?slope_id=A') return payload([]);
    if (path==='analyze') return report({status:'queued',progress:'等待模型',findings:[],summary:''});
    if (path==='analysis?id=one') return report();
    throw Error(path);
  });
  const timeout=w.setTimeout;
  w.setTimeout=(fn,ms)=>ms===2500 ? (refresh=fn, 0) : timeout(fn,ms);
  $('#ra-start').click(); $('#ra-start').click();
  await pause(0);
  assert.deepEqual(calls.filter(c=>c.path.endsWith('/analyze')).map(c=>c.body),[{slope_id:'A'}]);
  assert.match($('#ra-report').textContent,/等待模型/);
  assert.ok($('#ra-start').disabled);
  await refresh();
  assert.equal($('#ra-start').disabled,false);
  assert.equal($('.ra-summary strong').textContent,'失稳模式应分开判断');
  const link=$('#ra-block-0 a[href*="rules.html"]');
  assert.equal(link.hash,'#stability');
  const rules=await open(t,link.href);
  assert.equal(rules.$('.context-back').href,w.location.href);
  const chosen=rules.$('[data-choose-method]');
  assert.equal(chosen.dataset.chooseMethod,'stability');
  const next=await open(t,chosen.href,path=>{
    if (path==='slopes') return {slopes};
    if (path==='analyses?slope_id=A') return payload([report(),report({id:'recent'})]);
    if (path==='analysis?id=one') return report();
    throw Error(path);
  });
  assert.equal(next.$('#ra-method').value,'stability');
  assert.equal(next.$('#ra-setup').hidden,false);
  assert.equal(next.$('#ra-history').value,'one');
  assert.equal(next.calls.filter(c=>c.body).length,0);
});
test('目录暂不可用仍能读报告，恢复后不把失效的方法改为整坡提交',async t=>{
  const {$,calls,w}=await open(t,'analysis.html?slope_id=A&id=one&method=removed',path=>{
    if(path==='slopes')return {slopes};
    if(path==='analyses?slope_id=A')return payload([report()]);
    if(path==='analysis?id=one')return report();
    throw Error(path);
  },{failCatalog:true});
  assert.ok($('.ra-summary'));
  assert.equal($('#ra-catalog-error').hidden,false);
  assert.ok($('#ra-start').disabled);
  $('#ra-catalog-error button').click();await pause(0);
  assert.equal($('#ra-catalog-error').hidden,true);
  assert.match($('#ra-method').selectedOptions[0].textContent,/重新选择/);
  assert.ok($('#ra-start').disabled);
  $('#ra-method').value='movement';
  $('#ra-method').dispatchEvent(new w.Event('change'));
  assert.equal($('#ra-start').disabled,false);
  assert.equal(calls.filter(c=>c.body).length,0);
});
test('跨坡慢请求不覆盖新选择，单项可取消，不把错误报告显示为本坡',async t=>{
  let finish;
  const {w,$,calls}=await open(t,'analysis.html',path=>{
    if (path==='slopes') return {slopes};
    if (path==='analyses?slope_id=A') return new Promise(resolve=>finish=resolve);
    if (path==='analyses?slope_id=B') return payload([report()]);
    if (path==='analyze' || path==='cancel') return report({slope_id:'B',slope_name:'二号坡',method:'movement',
      status:path==='analyze'?'running':'cancelled',findings:[],summary:''});
    throw Error(path);
  });
  $('#ra-slope').value='B'; $('#ra-slope').dispatchEvent(new w.Event('change')); await pause(0);
  finish(payload([report()]));
  await pause(0);
  assert.equal($('#ra-report').textContent,'');
  assert.equal($('#ra-slope').value,'B');
  $('#ra-method').value='movement';
  $('#ra-start').click();
  await pause(0);
  assert.deepEqual(calls.at(-1).body,{slope_id:'B',method:'movement'});
  $('[data-post=cancel]').click();await pause(0);
  assert.deepEqual(calls.at(-1).body,{id:'one'});
  assert.match($('#ra-report').textContent,/二号坡.*已取消/s);
});

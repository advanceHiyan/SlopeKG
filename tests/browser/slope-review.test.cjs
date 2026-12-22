const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const path=require('node:path');
const {JSDOM,VirtualConsole}=require('jsdom');
const read=file=>readFileSync(path.join(__dirname,'../../web',file),'utf8');
const source=(page,quote)=>({page,quote,document:'施工图.pdf',
  pdf_url:'/api/slope-library/source?source=abc',image_url:'/api/slope-library/page?source=abc&page='+page});
function group(id='g1',data={}) {
  return {id,name:'K20 右侧边坡',route_code:'G123',location:'K20+100',side:'右侧',slope_id:'s1',slope_name:'已有档案',
    scope:'坡体中部',identity_source:[source(1,'第一个工点')],gaps:[],source_count:1,rows:[
      {id:'a',field_code:'height',state:'new',label:'坡高',old:'',value:'最大约28 m',section:'基本情况',source:[source(16,'最大坡高约28m')]},
      {id:'b',field_code:'angle',state:'same',label:'坡度',part:'上边坡',old:'约76～85°',value:'约76～85°',old_source:[source(2,'原文')],source:[source(3,'另一个来源')]},
      {id:'c',field_code:'road',state:'kept',label:'公路等级',old:'二级',old_source:[source(4,'道路等级二级')]},
      {id:'d',field_code:'factor',state:'conflict',label:'稳定性系数',old:'1.04',value:'1.14',stage:'current',
        scenario:'天然',part:'上部',scope:'A-A′',reason:'数值有差异',old_source:[source(5,'旧值记录')],source:[source(6,'现状剖面')]},
      {id:'e',field_code:'dip',state:'conflict',label:'节理倾向',old:'',choices:[
        {id:'choice1',value:'269°',source:[source(35,'正文269°')]},
        {id:'choice2',value:'296°',source:[source(37,'图中296°')]}
      ]}
    ],...data};
}
const snapshot=(groups=[group()])=>({version:'v1',documents:[{id:'doc',name:'工程资料.pdf'}],groups,errors:[]});
const receipt={message:'已写入档案',slopes:[{id:'s1',name:'一号边坡',added:1,supported:1,replaced:0,kept:1}]};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function until(test) {
  const end=Date.now()+2500;
  while(!test()) {
    if (Date.now()>end) throw Error('UI pending');
    await tick();
  }
}
async function setup(t,{query='?snapshot_id=doc',initial=snapshot(),reply}={}) {
  const console=new VirtualConsole(),errors=[];
  console.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM(read('slope-review.html'),{url:'http://slope.test/web/slope-review.html'+query,
    runScripts:'outside-only',virtualConsole:console});
  const w=dom.window,requests=[],doc=w.document,$=s=>doc.querySelector(s);
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'));};
  w.HTMLElement.prototype.scrollIntoView=function(){};
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  w.fetch=async(url,options)=>{
    assert.equal(url,'/api/slope-library/form');assert.equal(options.method,'POST');
    const body=JSON.parse(options.body);requests.push(body);
    const value=await reply?.(body,requests) || (body.operation==='preview'?initial:receipt);
    return {ok:!value.status,status:value.status || 200,json:async()=>structuredClone(value)};
  };
  w.eval(read('api.js'));
  w.eval(read('slope-review.js'));
  await tick();
  const click=s=>{assert.ok($(s),s);$(s).click();};
  const change=(selector,value)=>{
    assert.ok($(selector),selector);
    $(selector).value=value;
    $(selector).dispatchEvent(new w.Event('change',{bubbles:true}));
  };
  const confirm=()=>{
    click('#review');
    assert.equal($('#confirm').open,true);
    $('#actor').value='核对人';
    click('#save');
  };
  return {w,$,doc,requests,click,change,confirm};
}
test('预览、确认、回执逐项对清未选、差异和未填原因，不把未提及或已采用算作跳过',async t=>{
  const g=group();
  g.rows[0].scope='北部剖面 · 组合：L1、L2';
  g.rows.push({id:'f',state:'attached',label:'已采用的岩性',value:'灰岩'});
  g.gaps=[{label:'未明坡段',reason:'未指出作用对象'}];
  const initial=snapshot([g]);
  initial.gaps=[{label:'公共指标',reason:'未明确工点'}];
  const {$,click,requests}=await setup(t,{initial,reply:body=>body.operation==='adopt'?
    {slopes:[{id:'s1',name:'已有档案',added:1,supported:0,replaced:0,kept:4}]}:null});
  assert.match($('#status').textContent,/预览.*尚未写入/);
  click('[data-row="1"]');
  assert.match($('#excluded').textContent,/未勾选 1 项 · 2 项差异不采用 · 2 项未填成/);
  click('#review');
  assert.match($('#summary').textContent,/本次采用 1 项、跳过 3 项/);
  assert.match($('#summary').textContent,/北部剖面 · 组合：L1、L2/);
  const skipped=$('#omissions').textContent;
  assert.match(skipped,/未补依据 · 坡度/);
  assert.match(skipped,/269° \/ 296°/);
  assert.match(skipped,/未指出作用对象.*公共指标.*未明确工点/s);
  assert.doesNotMatch(skipped,/公路等级|已采用的岩性/);
  click('#back');assert.equal($('[data-row="1"]').checked,false);
  click('#review');$('#actor').value='测试';click('#save');await tick();
  assert.deepEqual(requests[1].groups,[{id:'g1',accept:['a']}]);
  assert.equal($('#receipt .skipped-items').textContent,skipped);
  assert.match($('#receipt').textContent,/本次采用 1 项、跳过 3 项/);
  assert.match($('#receipt a').href,/slope_id=s1#attributes/);
});

test('重开部分已采用的档案，只把尚可补充的行算入选择',async t=>{
  const rows=[{id:'f',state:'attached',label:'岩性',value:'灰岩',old:'灰岩'},...group().rows.slice(0,3)];
  const {$,click,requests}=await setup(t,{initial:snapshot([group('a',{rows})])});
  assert.match($('.group-body > summary').textContent,/已采用 1 · 尚可补充 2 项/);
  assert.match($('.group-head a').href,/slope_id=s1#attributes/);
  click('#review');
  assert.match($('#summary').textContent,/本次采用 2 项、跳过 0 项/);
  $('#actor').value='测试';click('#save');await tick();
  assert.deepEqual(requests[1].groups,[{id:'a',accept:['a','b']}]);
  assert.match($('#receipt').textContent,/本次采用 2 项、跳过 0 项/);
});

test('再次打开已采用的档案无重复提交，仍可直达对应档案',async t=>{
  const rows=[{id:'f',state:'attached',label:'岩性',value:'灰岩',old:'灰岩'},group().rows[2]];
  const {$,requests}=await setup(t,{initial:snapshot([group('a',{rows})])});
  assert.match($('#status').textContent,/已全部写入.*无需重复保存/);
  assert.equal($('#review').disabled,true);
  assert.match($('.group-head a').href,/slope_id=s1#attributes/);
  assert.equal(requests.length,1);
});

test('资料层的缺项保留原页入口，不能直接当作可采用的属性',async t=>{
  const initial=snapshot();
  initial.gaps=[{label:'区域地震设防',source:[source(7,'本项目区域按六度设防')],reason:'无具体工点'}];
  const {$,click}=await setup(t,{initial});
  assert.equal($('#notices [data-row]'),null);
  click('#notices [data-evidence]');
  assert.match($('#evidenceTitle').textContent,/区域地震设防/);
});
test('同一行有同值与异值选项，操作名称、影响合计和最终确认对应每个取值',async t=>{
  const rows=[{id:'h',field_code:'height',state:'conflict',label:'坡高',old:'约28 m',
    choices:[{id:'keep',value:'约28 m',same:true},{id:'replace',value:'约29 m',same:false}]}];
  const {$,change,click,requests,confirm}=await setup(t,{initial:snapshot([group('g',{rows})])});
  assert.match($('[data-row="0"]').options[1].textContent,/只补依据 约28/);
  assert.match($('[data-row="0"]').options[2].textContent,/替换为 约29/);
  change('[data-row="0"]','1');click('#review');
  assert.match($('#summary').textContent,/补依据 0 项 · 替换 1 项/);
  assert.match($('#summary').textContent,/约28 m → 约29 m/);click('#back');
  change('[data-row="0"]','0');
  assert.match($('#impact').textContent,/新增 0 项 · 补依据 1 项 · 替换 0 项/);
  click('#review');assert.doesNotMatch($('#summary').textContent,/→/);click('#back');
  confirm();await tick();
  assert.deepEqual(requests[1].groups,[{id:'g',accept:['keep']}]);
});
test('同一原件多个工点位置相同分别保留，不阻塞无关工点',async t=>{
  const blocked={slope_id:'',slope_name:'',problem:'同一份资料中多个工点位置相同',targets:[{id:'@new',name:'新建档案'}]};
  const ui=await setup(t,{initial:snapshot([group('x',blocked),group('y',blocked),group('z')])});
  assert.equal(ui.doc.querySelectorAll('form[data-target]').length,2);
  assert.equal(ui.doc.querySelectorAll('[data-include]').length,1);
  ui.click('#includeAll');ui.confirm();await tick();
  assert.deepEqual(ui.requests[1].groups,[{id:'z',accept:['a','b']}]);
});
test('two like-named source parts keep their parent and confirmed archive path through saving',async t=>{
  const rows=['北段','南段'].map((p,i)=>({id:'r'+i,label:'长度',field_code:'body.length_m',state:'conflict',
    part:'W1',subject_label:p+' / W1',old:'7 m',value:'9 m',source:[source(3,'实测')]}));
  const subject_matches=[{id:'binding',name:'W1',display_path:'南段 / W1',choices:[{id:'s1',label:'W2',display_path:'南段 / W2'}]}];
  const {doc,$,click,change}=await setup(t,{initial:snapshot([group('g',{rows,subject_matches})])});
  assert.match($('.local-match .resolve summary').textContent,/南段 \/ W1/);
  assert.match($('.local-match [name=subject_id]').textContent,/南段 \/ W2/);
  assert.match(doc.querySelectorAll('.state-conflict th small')[0].textContent,/北段 \/ W1/);
  change('[data-row="1"]','0');click('#review');
  assert.match($('#summary').textContent,/南段 \/ W1/);assert.doesNotMatch($('#summary').textContent,/北段/);
});

test('equal conditions on different objects stay distinct from the comparison through evidence and confirmation',async t=>{
  const rows=['W5','W6'].map(id=>({id,label:'稳定性系数',field_code:'stability.factor',state:'conflict',stage:'current',
    part:'天然 · '+id,scenario:'天然',scope:'计算 · Fs',old:'1.19',value:'1.15',old_source:[source(5,id+' 旧')],source:[source(6,id+' 新')]}));
  const {doc,$,click,change,requests}=await setup(t,{initial:snapshot([group('g',{rows})])});
  const labels=[...doc.querySelectorAll('.state-conflict th small')].map(e=>e.textContent);
  assert.deepEqual(labels,['天然 · W5 · 现状 · 计算 · Fs','天然 · W6 · 现状 · 计算 · Fs']);
  click('.state-conflict [data-column="当前值"] button');
  assert.match($('#evidenceTitle').textContent,/天然 · W5/);click('#closeEvidence');
  doc.querySelectorAll('.state-conflict [data-column="本次资料"] button')[1].click();
  assert.match($('#evidenceTitle').textContent,/天然 · W6/);assert.match($('#quotes').textContent,/W6 新/);
  click('#closeEvidence');change('[data-row="1"]','0');click('#review');
  assert.match($('#summary').textContent,/天然 · W6 · 现状 · 计算 · Fs/);assert.doesNotMatch($('#summary').textContent,/W5/);
  $('#actor').value='校对';click('#save');await tick();
  assert.deepEqual(requests[1].groups,[{id:'g',accept:['W6']}]);
});

test('run preview has no write, changed rows come first and evidence links return to each original page',async t=>{
  const ui=await setup(t,{query:'?route=agent&run=task1&slope_id=s1'});
  const {$,click,requests}=ui;
  assert.deepEqual(requests,[{operation:'preview',route:'agent',run_id:'task1',slope_id:'s1'}]);
  assert.equal($('.group-body').open,true);
  assert.equal($('.unchanged').open,false);
  assert.ok($('#groups').textContent.includes('上部 · 现状 · 天然 · A-A′'));
  assert.equal($('.state-kept [data-row]'),null);
  assert.equal($('#groups [name=field_code]'),null);
  click('.group-head .source-link');
  assert.match($('#quotes').textContent,/第一个工点/);
  click('#closeEvidence');
  click('.state-conflict [data-column="当前值"] button');
  assert.equal($('#quotes a').hash,'#page=5');
  click('#closeEvidence');
  click('.state-new .source-link');
  assert.equal($('#evidence').open,true);
  assert.match($('#quotes').textContent,/最大坡高约28m/);
  assert.equal($('#quotes a').hash,'#page=16');
  assert.match($('#quotes img').src,/page=16/);
  click('#closeEvidence');
  assert.equal($('#quotes').innerHTML,'');
  click('#review');
  assert.match($('#summary').textContent,/新增 1 项 · 补依据 1 项 · 替换 0 项/);
  click('#back');
  assert.equal(requests.length,1);
  ui.confirm();await until(()=>!$('#receipt').hidden);
  const body=requests[1];
  assert.ok(body.operation_id);delete body.operation_id;
  assert.deepEqual(body,{operation:'adopt',route:'agent',run_id:'task1',slope_id:'s1',actor:'核对人',
    version:'v1',confirmed:true,groups:[{id:'g1',accept:['a','b']}]});
  assert.equal($('#workspace').hidden,true);
  assert.match($('#receipt').textContent,/一号边坡/);
  assert.match($('#receipt a').href,/slope-library\.html\?slope_id=s1#attributes/);
});
test('resolve selected conflicts, exclude a row and a group, and transmit only selected IDs',async t=>{
  const ui=await setup(t,{initial:snapshot([group(),group('g2',{name:'新边坡',slope_id:'',slope_name:''})])});
  const {$,change,click,requests}=ui;
  assert.match($('#groups').textContent,/新建档案/);
  assert.equal($('#review').disabled,true);
  click('#includeAll');
  change('#groupJump','1');assert.ok($('[data-group="1"] .group-body').open);
  click('[data-group="1"] [data-include]');
  assert.equal($('[data-group="1"] [data-row]:checked'),null);
  assert.equal($('[data-group="1"] [data-row="0"]').disabled,false);
  click('[data-group="0"] [data-row="0"]');
  change('[data-group="0"] [data-row="3"]','0');
  change('[data-group="0"] [data-row="4"]','1');
  assert.match($('#impact').textContent,/1 处 · 新增 1 项 · 补依据 1 项 · 替换 1 项/);
  click('#review');
  assert.match($('#summary').textContent,/1\.04 → 1\.14/);
  assert.doesNotMatch($('#summary').textContent,/新边坡/);
  $('#actor').value='乙';click('#save');await until(()=>!$('#receipt').hidden);
  assert.equal(requests[1].snapshot_id,'doc');
  assert.deepEqual(requests[1].groups,[{id:'g1',accept:['b','d','choice2']}]);
});
test('从 47 项清空后只选 6 项，确认框逐项显示范围和值，回执隐藏所有批量操作',async t=>{
  const rows=Array.from({length:47},(_,i)=>({id:'r'+i,state:'new',label:'高度',part:'危岩体 W'+i,
    stage:'current',value:i+' m'}));
  const ui=await setup(t,{initial:snapshot([group('g1',{rows}),group('g2')])});
  const {$,doc,requests,click}=ui;
  assert.equal(doc.compatMode,'CSS1Compat');
  assert.ok($('#workspace #batch'));
  assert.equal($('[data-row]:checked'),null);
  click('[data-group="0"] [data-row="4"]');
  assert.match($('#impact').textContent,/1 处 · 新增 1 项/);
  assert.equal($('[data-group="0"] [data-include]').indeterminate,true);
  click('[data-group="0"] [data-include]');
  assert.match($('[data-selected-count]').textContent,/47 项/);
  click('[data-group="0"] [data-pick="clear"]');
  assert.equal($('#review').disabled,true);
  assert.equal($('[data-group="0"] [data-row]:checked'),null);
  assert.equal($('[data-group="0"] [data-include]').checked,false);
  assert.equal($('[data-group="0"] [data-row]:disabled'),null);
  for (let i=0;i<6;i++) click(`[data-group="0"] [data-row="${i}"]`);
  assert.match($('[data-selected-count]').textContent,/6 项/);
  click('#review');
  assert.equal($('#summary details'),null);
  const items=[...doc.querySelectorAll('#summary li')];
  assert.equal(items.length,6);
  items.forEach((item,i)=>{
    assert.equal(item.querySelector('span').textContent,'新增 · 高度 · 危岩体 W'+i+' · 现状');
    assert.equal(item.querySelector('strong').textContent,i+' m');
  });
  $('#actor').value='核对员';click('#save');await until(()=>!$('#receipt').hidden);
  assert.deepEqual(requests[1].groups,[{id:'g1',accept:['r0','r1','r2','r3','r4','r5']}]);
  assert.ok($('#batch').hidden && $('#workspace').hidden && $('#jumpBox').hidden);
});
test('仅选可新增项清除此处的差异和补依据，不动另一处的选择',async t=>{
  const ui=await setup(t,{initial:snapshot([group(),group('g2')])});
  const {$,change,click,requests}=ui;
  click('#includeAll');
  change('[data-group="0"] [data-row="3"]','0');
  change('[data-group="0"] [data-row="4"]','1');
  click('[data-group="0"] [data-pick="new"]');
  assert.equal($('[data-group="0"] [data-row="3"]').value,'');
  assert.equal($('[data-group="0"] [data-row="4"]').value,'');
  assert.equal($('[data-group="0"] [data-row="1"]').checked,false);
  assert.equal($('[data-group="1"] [data-row="1"]').checked,true);
  assert.match($('#impact').textContent,/新增 2 项 · 补依据 1 项 · 替换 0 项/);
  click('#review');
  assert.match($('#summary').textContent,/补依据 · 坡度 · 上边坡约76～85°/);
  assert.doesNotMatch($('#summary').textContent,/296°|1\.14/);
  $('#actor').value='核对员';click('#save');await until(()=>!$('#receipt').hidden);
  assert.deepEqual(requests[1].groups,[{id:'g1',accept:['a']},{id:'g2',accept:['a','b']}]);
});
test('从空表直接选一项差异，全选新增和补依据不会动手选差异，全部取消才清空',async t=>{
  const {$,click,change}=await setup(t,{initial:snapshot([group(),group('other')])});
  change('[data-group="0"] [data-row="3"]','0');
  assert.equal($('[data-group="0"] [data-include]').checked,false);
  assert.match($('[data-selected-count]').textContent,/已选 1 项/);
  click('#includeAll');
  click('[data-group="0"] [data-include]');
  assert.equal($('[data-group="0"] [data-row="3"]').value,'0');
  assert.match($('[data-selected-count]').textContent,/已选 1 项/);
  click('#clearAll');
  assert.equal($('[data-group="0"] [data-row="3"]').value,'');
  assert.equal($('#review').disabled,true);
});
test('大量新增和补依据可展开，手选的替换始终显示在折叠区外',async t=>{
  const rows=[...group().rows,...Array.from({length:10},(_,i)=>({id:'r'+i,state:'new',label:'坡长',value:'<实测 '+i+'>'}))];
  const {$,doc,click,change}=await setup(t,{initial:snapshot([group('g',{rows})])});
  change('[data-row="3"]','0');click('#review');
  assert.equal($('#summary details').open,false);
  assert.equal($('#summary .replace').closest('details'),null);
  assert.match($('#summary .replace').textContent,/1\.04 → 1\.14/);
  click('#summary details summary');
  assert.equal(doc.querySelectorAll('#summary details li').length,12);
  assert.match($('#summary details').textContent,/<实测 9>/);
});
test('multiple sites are accepted together, with conflict-only and blocked sites omitted',async t=>{
  const ui=await setup(t,{initial:snapshot([
    group('g1'),group('g2',{slope_id:'',slope_name:''}),group('g3',{problem:'位置不明'}),
    group('g4',{rows:group().rows.slice(-2)})
  ])});
  assert.match(ui.$('#groups').textContent,/归属资料不全/);
  assert.equal(ui.$('[data-group="2"] [data-include]'),null);
  assert.equal(ui.$('#review').disabled,true);
  ui.click('#includeAll');
  ui.click('#clearAll');
  assert.equal(ui.$('#review').disabled,true);
  ui.click('#includeAll');
  ui.confirm();await until(()=>!ui.$('#receipt').hidden);
  assert.deepEqual(ui.requests[1].groups,[{id:'g1',accept:['a','b']},{id:'g2',accept:['a','b']}]);
});
test('a disputed target requires a reason, resubmits a preview and retains unaffected decisions',async t=>{
  const unresolved=group('g2',{problem:'侧别冲突',targets:[{id:'s2',name:'二号边坡'}],slope_id:''});
  const ui=await setup(t,{initial:snapshot([group(),unresolved]),reply:body=>{
    if (body.operation==='preview' && body.targets) return {...snapshot([group(),group('g2',{slope_id:'s2'})]),version:'resolved'};
  }});
  const {$,click,change,requests}=ui;
  assert.ok($('[data-group="1"] [data-row="0"]').disabled);
  click('[data-group="0"] [data-include]');
  click('[data-group="0"] [data-row="1"]');
  change('[name=slope_id]','s2');
  change('[name=reason]','   ');
  click('[data-target] button');assert.equal(requests.length,1);
  change('[name=reason]','按里程和现场位置确认');
  click('[data-target] button');await until(()=>!$('[data-target]'));
  const targets={g2:{slope_id:'s2',reason:'按里程和现场位置确认'}};
  assert.deepEqual(requests[1],{operation:'preview',snapshot_id:'doc',targets});
  assert.equal($('[data-group="0"] [data-row="1"]').checked,false);
  ui.confirm();await until(()=>!$('#receipt').hidden);
  assert.deepEqual(requests[2].targets,targets);assert.equal(requests[2].version,'resolved');
  assert.deepEqual(requests[2].groups,[{id:'g1',accept:['a']},{id:'g2',accept:['a','b']}]);
});
test('跨资料显式合建可撤销，合建和拆开都不沿用原来的勾选',async t=>{
  const site=(id,name)=>({id,name,document:id+'.pdf'});
  const a=site('a','上方工点'), b=site('b','下方工点');
  const entry=(site,other,row)=>group(site.id,{name:site.name,slope_id:'',slope_name:'',
    worksites:[site],rows:[row],targets:[{id:'@new',name:'单独新建档案'},
      {id:'@source:'+other.id,name:'合建 · '+other.document}]});
  const g=entry(a,b,group().rows[0]), h=entry(b,a,{...group().rows[0],id:'new',label:'坡长'});
  const merged=group('a',{slope_id:'',slope_name:'',name:a.name,worksites:[a,b],
    rows:g.rows.concat(h.rows),targets:[]});
  const {doc,$,requests,click,change}=await setup(t,{initial:snapshot([g,h]),reply:body=>
    body.operation==='preview' && body.targets ? snapshot([merged]) : null});
  click('#includeAll');
  change('[data-group="1"] [name=slope_id]','@source:a');
  change('[data-group="1"] [name=reason]','核对两份原件');
  click('[data-group="1"] [data-target] button');
  await until(()=>$('[data-clear-target]'));
  assert.deepEqual(requests[1].targets,{b:{slope_id:'@source:a',reason:'核对两份原件'}});
  assert.equal(doc.querySelectorAll('.review-group').length,1);
  assert.equal($('#review').disabled,true);
  assert.match($('#groups').textContent,/下方工点.*合建/s);
  click('[data-clear-target]');
  await until(()=>doc.querySelectorAll('.review-group').length===2);
  assert.equal(requests[2].targets,undefined);
  assert.equal($('#review').disabled,true);
  click('#includeAll');click('#review');
  assert.match($('#save').textContent,/确认新建 2 处/);
  assert.match($('#summary').textContent,/上方工点.*下方工点/s);
});

test('合建后只保留后一份资料的值，弹窗只列相应档案名称与来源',async t=>{
  const worksites=[{id:'a',name:'甲档案',document:'甲文档',snapshot_id:'doc-a'},
                   {id:'b',name:'乙档案',document:'乙文档',snapshot_id:'doc-b'}];
  const rows=group().rows.slice(0,2).map((r,i)=>({...r,state:'new',snapshot_ids:[worksites[i].snapshot_id]}));
  const merged=group('a',{slope_id:'',name:'甲档案',worksites,rows});
  const {click,$}=await setup(t,{initial:snapshot([merged])});
  click('[data-row="0"]');click('#review');
  assert.match($('#summary').textContent,/乙档案.*乙文档.*不会新增关联/s);
  assert.doesNotMatch($('#summary').textContent,/甲档案|甲文档/);
});
test('duplicate clicks and a lost response reuse the exact same adoption command',async t=>{
  let release,first=true;
  const ui=await setup(t,{reply:async body=>{
    if (body.operation==='adopt' && first) {
      first=false;await new Promise(r=>{release=r;});throw Error('连接中断');
    }
  }});
  const {$,click,requests}=ui;
  ui.confirm();
  await until(()=>release);
  click('#save');click('#back');
  assert.equal(requests.length,2);
  release();
  await until(()=>!$('#save').disabled);
  assert.match($('#saveStatus').textContent,/尚未确认保存结果/);
  click('#save');
  await until(()=>!$('#receipt').hidden);
  assert.deepEqual(requests[1],requests[2]);
});
test('conflicting version forces a fresh preview and changed conflicts return to the safe default',async t=>{
  const ui=await setup(t,{reply:(body,requests)=>{
    if (requests.length===2) return {status:409,error:'资料已有改动'};
    if (requests.length===3) {
      const next=group();next.rows[3].old='1.00';
      return {...snapshot([next]),version:'v2'};
    }
  }});
  const {$,click,change}=ui;
  change('[data-row="3"]','0');
  ui.confirm();await until(()=>!$('#retry').hidden);
  assert.ok($('#review').disabled);
  click('#retry');await until(()=>!$('#review').disabled);
  assert.equal($('[data-row="3"]').value,'');
  ui.confirm();await until(()=>!$('#receipt').hidden);
  assert.equal(ui.requests[3].version,'v2');
  assert.deepEqual(ui.requests[3].groups[0].accept,['a','b']);
});
test('empty, broken and incomplete sources never generate an automatic write or unsafe HTML',async t=>{
  const missing=await setup(t,{query:'?slope_id=s1'});
  assert.match(missing.$('#status').textContent,/没有指定/);
  assert.equal(missing.requests.length,0);
  const empty=await setup(t,{initial:snapshot([])});
  assert.match(empty.$('#status').textContent,/未找到/);
  const bad='<img src=x onerror=alert(1)>';
  const g=group('g',{name:bad,rows:[],gaps:[{label:bad,reason:'上部工况未明确',source:[
    {page:1,quote:bad,image_url:'https://bad.example/a',pdf_url:'javascript:alert(1)'}
  ]}]});
  const ui=await setup(t,{initial:{...snapshot([g]),errors:['未读取原页']},
    reply:(_,requests)=>requests.length===1?{status:503,error:'服务繁忙'}:null});
  assert.equal(ui.$('#retry').hidden,false);
  ui.click('#retry');await until(()=>ui.$('.gaps'));
  assert.ok(ui.$('#review').disabled);
  assert.match(ui.$('#notices').textContent,/未读取原页/);
  assert.match(ui.$('#groups').textContent,/上部工况未明确/);
  ui.click('.gaps .source-link');
  assert.equal(ui.$('#quotes a,#quotes img,#groups img'),null);
  assert.ok(ui.$('#quotes').textContent.includes(bad));
  assert.equal(ui.requests.every(r=>r.operation==='preview'),true);
});

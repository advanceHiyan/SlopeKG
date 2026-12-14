const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const path=require('node:path');
const {test}=require('node:test');
const {JSDOM,VirtualConsole}=require('jsdom');
const read=name=>readFileSync(path.resolve(__dirname,'../../web',name),'utf8');

async function until(check) {
  for (let i=0;i<200;i++) {
    if (check()) return;
    await new Promise(r=>setTimeout(r,5));
  }
  throw Error('Waiting for settings UI timed out');
}

async function setup(t,{fail=false}={}) {
  const errors=[], console=new VirtualConsole();
  console.on('jsdomError',e=>errors.push(e.message));
  const dom=new JSDOM(read('settings.html'),{url:'http://slope.test/web/settings.html?field=width#attribute-descriptions',
    runScripts:'outside-only',virtualConsole:console});
  const w=dom.window,$=id=>w.document.getElementById(id);
  const state={requests:[],fail,fields:[
    {code:'id',label:'标识',section_label:'位置',description:'沿用原始标识',description_revision:0,data_type:'string'},
    {code:'width',label:'宽度',label_path:'裂缝 / 宽度',section_label:'病害',description:'保留区间',description_revision:4,
      constraints:{minimum:0},unit:'mm',data_type:'number',condition_label:'有裂缝时填写'}
  ],description_changes:[]};
  w.fetch=async(url,options)=>{
    const result=(value,status=200)=>({ok:status===200,status,json:async()=>structuredClone(value)});
    if (url==='/api/settings/models') return result({tasks:[],models:[]});
    if (url==='/api/attribute-dictionary') {
      if (state.fail) { state.fail=false;return result({error:'读取失败，请重试'},500); }
    } else {
      assert.equal(url,'/api/settings/attribute-descriptions');
      assert.equal(options.method,'POST');
      const body=JSON.parse(options.body);
      state.requests.push(body);
      const field=state.fields.find(f=>f.code===body.field_code);
      if (body.revision!==field.description_revision) return result({error:'其他人已修改'},409);
      state.description_changes.push({field_code:body.field_code,actor:body.actor,at:'2026-12-14T12:00:00+08:00',
        before:field.description,after:body.description});
      field.description_revision++;field.description=body.description;
    }
    return result({compiled_contract:{fields:state.fields,description_changes:state.description_changes}});
  };
  for(const file of ['api.js','slope-attributes.js','settings.js'])w.eval(read(file));
  await until(()=>!$('descriptionEditor').hidden || !$('descriptionRetry').hidden);
  t.after(()=>{dom.window.close();assert.deepEqual(errors,[]);});
  const fill=(id,v)=>{
    $(id).value=v;
    $(id).dispatchEvent(new w.Event($(id).tagName==='SELECT'?'change':'input',{bubbles:true}));
  };
  return {$,fill,state};
}

test('linked field uses the same description for the archive and new tasks without altering validation',async t=>{
  const {$,fill,state}=await setup(t);
  assert.ok($('attribute-descriptions').open);
  assert.equal($('descriptionField').value,'width');
  assert.match($('descriptionHuman').textContent,/最小值 0/);
  assert.match($('descriptionHuman').textContent,/有裂缝时填写/);
  assert.equal($('descriptionModel').textContent,'保留区间');
  const text='按 <img src=x> 原文填，允许 5～20 cm';
  fill('descriptionText',text);fill('descriptionActor','复核员');
  assert.equal($('descriptionHuman').querySelector('img'),null);
  assert.equal($('descriptionHuman').querySelector('.attribute-description').textContent,text);
  assert.equal($('descriptionModel').textContent,text);
  assert.equal(state.requests.length,0);
  $('descriptionSave').click();$('descriptionSave').click();
  await until(()=>$('descriptionStatus').textContent.startsWith('说明已保存'));
  assert.deepEqual(state.requests,[{field_code:'width',actor:'复核员',description:text,revision:4}]);
  assert.equal(state.fields[1].constraints.minimum,0);
  assert.equal(state.fields[1].unit,'mm');
  assert.equal($('descriptionLog').hidden,false);
  assert.match($('descriptionChanges').textContent,/修改前　保留区间/);
  assert.equal($('descriptionChanges').querySelector('img'),null);
});

test('searching, switching fields and reverting a draft stay local to each field',async t=>{
  const {$,fill,state}=await setup(t);
  fill('descriptionText','尚未保存的说明');
  fill('descriptionSearch','位置');
  assert.equal($('descriptionField').value,'id');
  assert.equal($('descriptionText').value,'沿用原始标识');
  fill('descriptionSearch','找不到该字段');
  assert.equal($('descriptionForm').hidden,true);
  fill('descriptionSearch','裂缝');
  assert.equal($('descriptionText').value,'尚未保存的说明');
  $('descriptionReset').click();
  assert.equal($('descriptionText').value,'保留区间');
  assert.equal(state.requests.length,0);
});

test('conflicts require refresh, retain the draft and expose the concurrent text',async t=>{
  const {$,fill,state}=await setup(t,{fail:true});
  assert.equal($('descriptionRetry').hidden,false);
  $('descriptionRetry').click();
  await until(()=>!$('descriptionEditor').hidden);
  fill('descriptionText','待保存的说明');fill('descriptionActor','甲');
  state.fields[1].description_revision++;state.fields[1].description='别人改过的说明';
  $('descriptionSave').click();
  await until(()=>!$('descriptionRetry').hidden);
  assert.ok($('descriptionSave').disabled);
  $('descriptionRetry').click();
  await until(()=>!$('descriptionSave').disabled);
  assert.equal($('descriptionText').value,'待保存的说明');
  assert.match($('descriptionCurrent').textContent,/别人改过的说明/);
  assert.equal(state.requests.length,1);
  $('descriptionSave').click();
  await until(()=>$('descriptionStatus').textContent.startsWith('说明已保存'));
  assert.equal(state.requests[1].revision,5);
});

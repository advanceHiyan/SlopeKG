const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {JSDOM} = require('jsdom');
const read = file => readFileSync(path.resolve(__dirname,'../../web',file),'utf8');
const tick = () => new Promise(r => setImmediate(r));
async function screen(t,single=false,fail=false,archived=false,context=''){
  const dom = new JSDOM(read('library-batch.html'),{runScripts:'outside-only',
    url:'http://slopekg.test/web/library-batch.html?'+(single?'slope_id=old':'snapshot_id=snap')+context});
  t.after(()=>dom.window.close());
  const w=dom.window,$=id=>w.document.getElementById(id),find=q=>w.document.querySelector(q);
  w.HTMLElement.prototype.scrollTo=w.scrollTo=()=>{};
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  function source(i,old=false){
    const one = {candidate_id:'cand'+i,field_code:'height',original:'记录高度',label:'坡高',unit:'m',value:10,
      references:[{quote:'高约10米 <script>x</script>',physical_page:3}],source_hash:'aaa',blocked:'',object:'坡面'};
    const items=[one,{...one,field_code:'',candidate_id:'raw'+i,blocked:'仅留原文',can_classify:i===1}];
    if(old)items.push({...one,candidate_id:undefined,record_id:'record',record_revision:3});
    return {id:'row'+i,slope_id:old?'old':'',identity:{route_code:'G111',start_station_m:1000*i,end_station_m:1000*i+200,side:'左侧'},
      items,source_hash:'aaa',parts:['工点'+i],extra:i===2?['路肩墙']:[],source_labels:['主坡'],issues:[],name:old?'已有档案':''};
  }
  const posts=[];
  w.eval(read('api.js'));
  w.SlopeKGApi.requestJson=async(u,opts)=>{
    if(opts.method!=='POST')return {name:'报告',version:'V',fields:[
      {code:'route_name',label:'路线名称',section:'位置',shared:!single},
      {code:'height',label:'坡高',section:'基本信息'}],
      rows:context.includes('blocked')?[1,2].map(i=>({...source(i),issues:['已有相似档案'],matches:[
        {name:'甲',position_status:'位置一致',reasons:['桩号范围一致'],conflicts:[]},
        {name:'乙<img>',position_status:'有冲突',reasons:['名称相近'],conflicts:['桩号范围不重合']}
      ]})):single||archived?[source(3,true)]:[source(1),source(2),source(3,true)]};
    posts.push(opts.body);
    if(fail)throw Object.assign(Error('stale'),{status:409,payload:{error:'资料有变更'}});
    return {rows:opts.body.rows.map(r=>({id:r.id,slope_id:'new'})),created:0,adopted_count:1};
  };
  w.eval(read('library-batch.js'));await tick();
  const change=(el,v,type='input')=>{el.value=v;el.dispatchEvent(new w.Event(type,{bubbles:true}));};
  const submit=async()=>{
    change($('actor'),'真实整理人');change($('reason'),'测试依据');$('confirm').click();$('next').click();await tick();
  };
  return {find,$,w,posts,change,submit};
}

test('all rows awaiting identity go to the selected worksite instead of a dead bulk action',async t=>{
  const {find,$,posts}=await screen(t,false,false,false,'&blocked=1&case=row2');
  assert.match($('return').href,/case=row2/);
  assert.equal(find('[aria-current=true]').dataset.row,'1');
  assert.equal(find('[data-all-rows]'),null);
  assert.match($('next').textContent,/归属/);
  assert.match($('grid').textContent,/位置一致 · 甲.*桩号范围一致.*有冲突 · 乙<img>.*桩号范围不重合/);
  assert.equal(find('#grid img'),null);
  find('[data-view=values]').click();
  assert.equal(find('[data-select=yes]').disabled,true);
  assert.match($('grid').textContent,/已有相似档案/);
  assert.doesNotMatch($('grid').textContent,/未选该工点/);
  assert.equal(posts.length,0);
});

test('edit the visible field as a set, preserve raw quotes and save once across multiple locations',async t=>{
  const {find,$,posts,change,submit}=await screen(t);
  find('[data-part]').click();
  find('[data-row="2"] [data-choose-row]').click();
  $('next').click();
  assert.equal(find('#grid script'),null);
  find('[data-select=yes]').click();
  change($('unified'),'9');
  $('applyValue').click();
  assert.match($('counts').textContent,/采用 2 项/);
  find('[data-scan]').click();
  assert.deepEqual(Object.fromEntries(new URL($('scan').src).searchParams),{page:'3',source:'aaa'});
  $('closeScan').click();
  find('[data-view=raw]').click();
  assert.equal(find('[data-pick]'),null);
  find('[data-view=summary]').click();
  assert.equal($('next').disabled,true);
  await submit();
  assert.equal(posts.length,1);
  assert.deepEqual(posts[0].rows.map(r=>r.items[0].raw_value).join(','),'9,9');
  assert.equal(posts[0].rows[1].confirm_parts,true);
  assert.equal(posts[0].rows.length,2);
  assert.equal(posts[0].version,'V');
  assert.match($('done').textContent,/已保存 2 处/);
});
test('an archived document opens saved values first and clearly separates optional additions',async t=>{
  const {find,$,posts}=await screen(t,false,false,true);
  assert.match($('grid').textContent,/已建档 · 已采用 1 项/);
  assert.match(find('[data-view=values]').textContent,/^补充资料$/);
  assert.equal($('next').textContent,'查看档案属性 →');
  $('next').click();
  assert.equal(find('[data-view=adopted]').getAttribute('aria-pressed'),'true');
  assert.match($('counts').textContent,/修改 0 项/);
  assert.equal(posts.length,0);
});
test('sensitive grouping cannot be confirmed just by selecting all locations',async t=>{
  const {find,$,posts,submit}=await screen(t);
  find('[data-view=summary]').click();
  await submit();
  assert.equal(posts.length,0);
  assert.match($('notice').textContent,/确认关联部位/);
});
test('shared information only applies to selected sites, with the same quote visible on return',async t=>{
  const {find,$,posts,change,submit}=await screen(t);
  find('[data-row="1"] [data-choose-row]').click();
  find('[data-view=shared]').click();
  change(find('[data-prop=raw_value]'),'东路');
  change(find('[data-prop=physical_page]'),'3');
  change(find('[data-prop=quote]'),'本段属于东路');
  assert.match($('counts').textContent,/采用 2 项/);
  $('next').click();$('prev').click();
  assert.equal(find('[data-prop=quote]').value,'本段属于东路');
  $('next').click();await submit();
  assert.deepEqual([...posts[0].rows.map(r=>r.id)],['row1','row3']);
  assert.equal(posts[0].rows[1].shared[0].physical_page,3);
  assert.equal(posts[0].rows[1].shared[0].quote,'本段属于东路');
});
test('only explicitly classified source excerpts enter the editable queue with a part and original ID',async t=>{
  const {find,$,posts,change,submit}=await screen(t);
  find('[data-row="1"] [data-choose-row]').click();
  find('[data-view=raw]').click();find('[data-select=yes]').click();
  assert.match($('counts').textContent,/采用 0 项/);
  change($('classifyField'),'height','change');change($('partNote'),'局部');
  $('classify').click();
  assert.match($('counts').textContent,/采用 1 项/);
  $('next').click();assert.match($('grid').textContent,/局部/);
  await submit();
  const item=posts[0].rows[0].items[0];
  assert.equal(item.candidate_id,'raw1');assert.equal(item.field_code,'height');
  assert.equal(item.part_note,'局部');
});
test('edit an adopted value without reposting original candidates and retain edits on conflict',async t=>{
  const {find,$,posts,change,submit}=await screen(t,true,true);
  change(find('[data-edit=edit]'),'约10');
  assert.match($('counts').textContent,/修改 1 项/);
  $('next').click();await submit();
  const body=posts[0];
  assert.equal(body.slope_id,'old');
  assert.equal(body.rows[0].items.length,1);
  assert.equal(body.rows[0].items[0].record_id,'record');
  assert.equal(body.rows[0].items[0].record_revision,3);
  assert.match($('notice').textContent,/变更/);
  $('prev').click();assert.equal(find('[data-edit=edit]').value,'约10');
});
test('both returns from a successful supplement preserve the original case but not in the write payload',async t=>{
  const {find,$,posts,change,submit}=await screen(t,true,false,false,'&hybrid_case=c1');
  change(find('[data-edit=edit]'),'约10');
  $('next').click();await submit();
  assert.equal(posts.length,1);
  assert.equal(posts[0].slope_id,'old');
  assert.equal(Object.hasOwn(posts[0],'hybrid_case'),false);
  for(const a of [$('return'),find('#done a.button')]){
    assert.deepEqual(Object.fromEntries(new URL(a.href).searchParams),{slope_id:'old',hybrid_case:'c1'});
  }
});
test('selection and bulk fill affect only filtered records, even after changing tabs',async t=>{
  const {find,$,change,w}=await screen(t);
  $('next').click();
  change($('group'),'0','change');
  find('[data-select=yes]').click();
  change($('unified'),'12');$('applyValue').click();
  find('[data-clear]').click();
  assert.equal(w.document.querySelectorAll('[data-pick]:checked').length,1);
  assert.equal(find('[data-index="0"] [data-edit=edit]').value,'12');
  assert.equal(find('[data-index="2"] [data-edit=edit]').value,'10');
});

test('the review explicitly identifies new dossiers with no adopted attributes',async t=>{
  const {find,$,posts}=await screen(t);
  find('[data-view=summary]').click();
  assert.match($('next').textContent,/只建档并关联原文/);
  assert.match($('tools').textContent,/未选属性/);
  assert.match($('grid').textContent,/0 项属性 · 仅关联原文/);
  find('[data-view=values]').click();
  find('[data-pick]').click();
  find('[data-view=summary]').click();
  assert.equal($('next').textContent,'确认保存');
  assert.match($('tools').textContent,/未选属性/);
  assert.equal(posts.length,0);
});

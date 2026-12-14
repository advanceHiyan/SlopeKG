// Read-only until the final signed submission. All decisions are checked again on the server.
(function(){
  'use strict';
  const {escapeHtml:h,requestJson}=window.SlopeKGApi;
  const $=id=>document.getElementById(id);
  const names={all:'本次',conflict:'有差异',review:'待核对',new:'新增',same:'一致',old:'仅原有'};
  const actions={keep:'仅保留资料',support:'追加依据',replace:'改用新值',add:'新增属性',separate:'分别保留'};
  const panel=$('mergePanel'), dialog=$('bindDialog'), submit=$('saveBinding');
  let step=1,plan,decisions,filter,scope,loading=false,serial=0;
  const text=v=>typeof v==='object'?JSON.stringify(v):String(v??'');
  const optionText=(r,k)=>k==='keep'&&r.record_id?'保留档案值':actions[k];
  function reset(){
    serial++;step=1;plan=null;decisions={};filter='all';loading=false;scope=null;
    panel.replaceChildren();layout(false);
  }
  function layout(enabled,create=plan?.create){
    dialog.classList.toggle('merging',step>1);
    $('bindPosition').hidden=step>1;panel.hidden=step===1;
    $('bindSignature').hidden=$('bindSignature').disabled=enabled&&step!==3;
    $('mergeBack').hidden=step===1;
    $('bindTitle').textContent=enabled?['','1 / 3　核对所属边坡','2 / 3　对照属性','3 / 3　确认合并'][step]:'选择所属边坡';
    $('reasonLabel').textContent=enabled?'归属及属性处理依据':'归属依据';
    $('bindAgreement').textContent=enabled?'已对照原文，确认归属和清单中选定的属性处理方式。':'已对照原文，确认资料属于所选边坡。';
    if(enabled&&create){
      const only=step===3&&!chosen().length;
      $('bindTitle').textContent=['','1 / 3　核对新边坡位置','2 / 3　核对属性','3 / 3　确认入库'][step];
      $('reasonLabel').textContent='核对或修改依据';
      $('bindAgreement').textContent=only?'确认只建档并关联原文，本次不采用属性。':'已核对位置、原文和选定的属性，同意保存以上清单。';
      submit.textContent=['','下一步 · 核对属性','下一步 · 核对清单',only?'只建档并关联原文':'确认入库'][step];
      return;
    }
    submit.textContent=enabled?['','下一步 · 对照属性','下一步 · 核对清单','确认合并'][step]:'确认关联';
  }
  function value(v){
    if(!v)return '<div class="merge-empty">本次未找到对应识别值</div>';
    const note=[v.part,v.condition,v.time?'观测 '+v.time:v.time_hint?'时间线索 '+v.time_hint:''].filter(Boolean).map(text).join(' · ');
    const refs=v.references.map(e=>{
      const label=Number.isInteger(e.page)&&e.page>0&&/^[a-f0-9]{64}$/.test(v.source_hash)?
        '<a href="/api/slope-library/source?source='+v.source_hash+'#page='+e.page+'" rel="noopener" target="_blank">第 '+e.page+' 页 ↗</a>':'原始记录';
      return '<p>'+label+'　'+h(e.quote||'未附引文')+'</p>';
    }).join('');
    return '<div><small>'+h(v.identity?'档案位置':v.adopted?'档案已采用':'资料识别')+' · '+h(v.field)+'</small><b>'+h(text(v.value))+' '+h(v.unit||'')+'</b>'+
      (note?'<small>'+h(note)+'</small>':'')+(v.identity?'':'<details><summary>原文依据'+(v.references[0]?.page?' · 第 '+h(v.references[0].page)+' 页':'')+'</summary>'+
      '<small>'+h(v.document||'现场记录')+' · '+h(v.object)+'</small>'+refs+'</details>')+'</div>';
  }
  function row(r,i,final){
    const d=decisions[r.id],v=r.after||r.before[0];
    const heading=h(v.field)+' · '+h(v.object||v.part||plan.name);
    let action='保留原记录';
    if(d){
      action=final||r.choices.length===1?h(optionText(r,d.action)):'<select aria-label="处理 '+h(v.field)+' '+(i+1)+'" data-decision="'+i+'">'+
        r.choices.map(k=>'<option value="'+k+'" '+(k===d.action?'selected':'')+'>'+optionText(r,k)+'</option>').join('')+'</select>';
      if(!final&&r.choices.includes('separate'))action+='<label '+(d.action==='separate'?'':'hidden')+'>独立部位或观测标识<input data-part="'+i+'" maxlength="300" value="'+h(d.part||'')+'"></label>';
      if(final&&d.action==='separate')action+=' · '+h(d.part);
    }
    return '<article class="merge-row" data-category="'+r.status+'"><header><strong>'+names[r.status]+'</strong> '+heading+'</header>'+
      '<section><small>已有</small>'+(r.before.map(value).join('')||'<div class="merge-empty">未找到对应项</div>')+'</section>'+
      '<section><small>本次</small>'+value(r.after)+'</section><section><small>处理方式</small>'+action+
      '<small>'+h(r.reason)+'</small>'+(r.blocker?'<small class="merge-warn">'+h(r.blocker)+'</small>':'')+'</section></article>';
  }
  function summary(){
    const counts=Object.values(decisions).reduce((all,x)=>{all[x.action]++;return all;},{keep:0,add:0,support:0,replace:0,separate:0});
    return Object.keys(counts).filter(k=>counts[k]).map(k=>(k==='keep'?'不改属性':actions[k])+' '+counts[k]+' 项').join('　')||'只关联资料';
  }
  function impact(){
    const changed=plan.rows.filter(r=>['replace','support'].includes(decisions[r.id]?.action)).map(r=>r.record_id);
    if(!plan.assessments.length)return '<p>本边坡暂无日常工作区评估记录。</p>';
    const direct=plan.assessments.filter(c=>c.records.some(id=>changed.includes(id)));
    return '<details '+(direct.length?'open':'')+'><summary>日常工作区有 '+plan.assessments.length+' 条历史评估，直接引用本次修改属性的有 '+direct.length+' 条</summary>'+
      '<p>旧评估保留当时证据。直接引用的属性变化后需重新核对。其他识别证据的影响以评估页核查为准。</p>'+
      plan.assessments.map(c=>'<p>'+(direct.includes(c)?'需复核 · ':'')+'<a target="_blank" rel="noopener" href="./slope-assessment.html?'+
        (c.kind==='hybrid_case'?'hybrid_case':'case_id')+'='+encodeURIComponent(c.id)+'">'+h(c.at.slice(0,10))+' '+h(c.reason||'查看评估')+' ↗</a></p>').join('')+'</details>';
  }
  const chosen=()=>plan.rows.filter(r=>decisions[r.id]?.action==='add');
  function counts(){
    const n=chosen().length;
    return '新建 1 处 · 采用 '+n+' 项属性'+(n?'':' · 仅关联原文')+' · 未采用 '+(plan.rows.length-n)+' 项';
  }
  function createRow(r,i,final){
    const v=r.after,d=decisions[r.id],selected=d.action==='add';
    if(final&&!selected)return '';
    const original=text(v.value),unit=v.unit||'',edit=(d.raw_value??original).trim(),editedUnit=(d.unit??unit).trim();
    const title=h(r.field_label||v.field)+' · '+h(v.object||plan.name);
    const checkbox='<input type="checkbox" data-pick="'+i+'" '+(selected?'checked':'')+'>';
    const control=final?'<b>'+h(edit)+' '+h(editedUnit)+'</b>'+((edit!==original||editedUnit!==unit)?'<small>已修改</small>':''):
      '<div class="create-edit"><label>属性值<input data-edit="raw_value" aria-label="属性值 '+(i+1)+'" value="'+h(edit)+'"></label>'+
      '<label>单位<input data-edit="unit" aria-label="单位 '+(i+1)+'" value="'+h(editedUnit)+'"></label></div>';
    return '<article class="merge-row create-row" data-index="'+i+'"><header>'+
      (final||r.blocker?title:'<label>'+checkbox+title+'</label>')+'</header><section><small>原文与识别值</small>'+value(v)+'</section>'+
      '<section><small>'+(r.blocker?'仅保留原文':final?'入库值':'核对后采用')+'</small>'+
      (r.blocker?'<span class="merge-warn">'+h(r.blocker)+'</span>':control)+'</section></article>';
  }
  function createView(final){
    const available=plan.rows.filter(r=>r.choices.includes('add')).length;
    const controls='<p>勾选要入库的属性，改值或单位会自动勾选。未选的识别值随原文保留。</p>'+
      (available?'<nav><button type="button" data-all>选中可采用项 '+available+'</button><button type="button" data-keep>清空选择</button></nav>':'');
    const rows=plan.rows.map((r,i)=>createRow(r,i,final)).join('');
    panel.innerHTML='<strong>'+h(plan.name)+'</strong><p>关联 '+plan.members+' 个对象 · '+plan.rows.length+' 条识别值'+(available<plan.rows.length?' · '+(plan.rows.length-available)+' 条暂不能直接采用':'')+'</p>'+
      (final?locationSummary(plan.identity):controls)+'<div class="merge-count" role="status">'+counts()+'</div>'+
      '<div class="merge-list">'+(rows||(final?'本次不写入属性，建档后可从原文补充。':'尚无识别值，可仅建档并关联原文。'))+'</div>';
    dialog.scrollTop=0;
  }
  let locationSummary;
  function draw(){
    layout(true);$('bindError').textContent='';$('confirm').checked=false;
    if(step===1){panel.replaceChildren();dialog.scrollTop=0;return;}
    if(plan.create)return createView(step===3);
    const final=step===3, rows=plan.rows, selected=rows.filter(r=>r.after);
    const tabs=Object.entries(names).map(([k,label])=>{
      const count=k==='all'?selected.length:rows.filter(r=>r.status===k).length;
      return '<button type="button" data-filter="'+k+'" aria-pressed="'+(filter===k)+'">'+label+' '+count+'</button>';
    }).join('');
    panel.innerHTML='<strong>'+h(plan.name)+'</strong><p>关联 '+plan.members+' 个对象 · 本次 '+selected.length+' 条识别值 · 仅原有 '+(rows.length-selected.length)+' 项</p>'+
      '<div class="merge-count" role="status">'+summary()+'</div>'+
      (final?impact()+'<p>未选用的识别值保留在资料中。仅原有的记录不会删除。</p>':
        '<p>“一致”指取值一致，仍须核对部位和工况。“仅原有”表示本次没对上，不代表原件没写。</p><nav aria-label="筛选对照项">'+tabs+'</nav>'+
        '<button type="button" class="merge-link" data-keep>本次只关联资料，不改属性</button>')+
      '<div class="merge-list">'+rows.map((r,i)=>(final?decisions[r.id]&&decisions[r.id].action!=="keep":filter==="all"?r.after:r.status===filter)?row(r,i,final):'').join('')+'</div>';
    if(!panel.querySelector('article'))panel.querySelector('.merge-list').textContent=final?'本次不新增、不修改档案属性。':'该分类暂无记录。';
    dialog.scrollTop=0;
  }
  panel.onclick=e=>{
    if(e.target.dataset.filter){filter=e.target.dataset.filter;draw();}
    if(e.target.hasAttribute('data-all')){for(const r of plan.rows)if(r.choices.includes('add'))decisions[r.id].action='add';draw();}
    if(e.target.hasAttribute('data-keep')){for(const d of Object.values(decisions))d.action='keep';draw();}
  };
  panel.onchange=e=>{
    if(e.target.hasAttribute('data-pick')){
      decisions[plan.rows[e.target.dataset.pick].id].action=e.target.checked?'add':'keep';
      panel.querySelector('.merge-count').textContent=counts();return;
    }
    if(!e.target.hasAttribute('data-decision'))return;
    const r=plan.rows[e.target.dataset.decision],d=decisions[r.id];d.action=e.target.value;
    const part=e.target.nextElementSibling;
    if(part?.matches('label'))part.hidden=d.action!=='separate';
    panel.querySelector('.merge-count').textContent=summary();
  };
  panel.oninput=e=>{
    const el=e.target;
    if(el.hasAttribute('data-part'))decisions[plan.rows[el.dataset.part].id].part=el.value;
    if(el.dataset.edit){
      const row=el.closest('article'), d=decisions[plan.rows[row.dataset.index].id];
      d[el.dataset.edit]=el.value;d.action='add';row.querySelector('[data-pick]').checked=true;
      panel.querySelector('.merge-count').textContent=counts();
    }
  };
  $('mergeBack').onclick=()=>{if(step>1&&!loading){step--;draw();}};
  function scopeKey(body){
    const {binding_id,slope_id,snapshot_id,revision,target_revision,include_related,related_revisions}=body;
    const {create,name,identity,distinct_confirmed,distinct_reason,conflict_confirmed,conflict_reason}=body;
    const details=create?{create,name,identity,distinct_confirmed,distinct_reason,conflict_confirmed,conflict_reason}:{};
    return JSON.stringify({...details,binding_id,slope_id,snapshot_id,revision,target_revision,include_related,related_revisions});
  }
  async function advance(body,renderLocation){
    locationSummary=renderLocation;
    if(loading)return;
    if(step===2){
      if(plan.create){
        const invalid=chosen().find(r=>!String(decisions[r.id].raw_value??text(r.after.value)).trim());
        if(invalid){
          $('bindError').textContent='已选属性的值不能为空，请补全或取消勾选。';
          panel.querySelector('[data-index="'+plan.rows.indexOf(invalid)+'"] [data-edit]').focus();return;
        }
      }
      const missing=plan.rows.find(r=>decisions[r.id]?.action==='separate'&&!decisions[r.id].part?.trim());
      if(missing){filter=missing.status;draw();const input=panel.querySelector('[data-part="'+plan.rows.indexOf(missing)+'"]');input.focus();input.setCustomValidity('请填写独立部位或观测标识');input.reportValidity();input.setCustomValidity('');return;}
      step=3;draw();return;
    }
    const key=scopeKey(body), n=++serial;
    if(scope===key&&plan){step=2;draw();return;}
    loading=true;submit.disabled=true;$('bindPosition').inert=true;$('bindError').textContent=body.create?'正在读取属性和原文…':'正在对照原文和档案…';
    try{
      const result=await requestJson('/api/slope-library/merge',{method:'POST',timeoutMs:30000,body:{...JSON.parse(key),operation:'preview'}});
      if(n!==serial||!dialog.open)return;
      if(!Array.isArray(result.rows)||!result.version||!!body.create!==!!result.create)throw Error('未能读取对照清单，请重试。');
      plan=result;scope=key;step=2;filter='all';decisions={};
      for(const r of plan.rows)if(r.after)decisions[r.id]={action:r.default};
      draw();
    }catch(err){
      if(n===serial){
        $('bindError').textContent=err.message;
        if(body.create&&err.message.includes('相似边坡'))$('distinctFields').open=true;
      }
    }
    finally{if(n===serial){loading=false;submit.disabled=false;$('bindPosition').inert=false;}}
  }
  function payload(body){
    if(step!==3||scope!==scopeKey(body)||!$('confirm').checked)throw Error('请重新核对清单并确认。');
    const selected=plan.create?Object.fromEntries(plan.rows.map(r=>{
      const d=decisions[r.id],item={action:d.action};
      if(d.action==='add'){
        if(d.raw_value!==undefined&&d.raw_value.trim()!==text(r.after.value))item.raw_value=d.raw_value.trim();
        if(d.unit!==undefined&&d.unit.trim()!==(r.after.unit||''))item.unit=d.unit.trim();
      }
      return [r.id,item];
    })):decisions;
    return {...body,operation:'merge',merge_confirmed:true,identity_only:!!plan.create&&!chosen().length,decisions:selected,version:plan.version};
  }
  window.SlopeMerge={reset,layout,advance,payload,get step(){return step;}};
})();

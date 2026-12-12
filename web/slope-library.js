(function(){
  'use strict';
  const {getJson,requestJson,escapeHtml:esc}=window.SlopeKGApi,$=id=>document.getElementById(id),q=new URLSearchParams(location.search);
  const routeNames={basic:'基读',knowledge:'知联（归档）',visual:'视读（归档）',document:'整读',agent:'智能识别'};
  const statusNames={pending:'边坡信息待确认',confirmed:'已建档',legacy:'旧提取档案 · 待核对'};
  const fields={namespace:'编号所属单位 / 项目',external_id:'外部边坡编号',route_code:'路线编号',side:'左右侧',start_station_m:'起点桩号',end_station_m:'终点桩号'};
  let catalog={slopes:[],unassigned:[],snapshots:[]},allSlopes=[],current=null,selection='',binding=null,generation=0,evidence=[],identityPreview=null,masterIdentity=null,previewGeneration=0;
  let catalogGeneration=0,selectionKind='slope',activeCase=q.get('case')||'';
  let sourceAssessment=null,sourceAssessmentUnavailable=false;
  const value=v=>typeof v==='object'?JSON.stringify(v,null,2):String(v??'');
  const date=v=>v?new Date(v).toLocaleString('zh-CN',{hour12:false}):'未记录';
  document.addEventListener('click',e=>{const b=e.target.closest('[data-delete-slope],[data-delete-source]');if(b)window.SlopeKGDeletion.open({kind:b.dataset.deleteSlope?'slope':'source',id:b.dataset.deleteSlope||b.dataset.deleteSource});});
  document.addEventListener('record-deleted',async e=>{
    const target=e.detail;if(!['slope','slope_batch','source','task'].includes(target.kind))return;
    const removedSlopes=new Set(target.kind==='slope_batch'?JSON.parse(target.id):target.kind==='slope'?[target.id]:[]);
    e.preventDefault();generation++;catalogGeneration++;
    catalog.slopes=catalog.slopes.filter(s=>!removedSlopes.has(s.id));
    catalog.snapshots=catalog.snapshots.filter(s=>target.kind!=='source'||s.id!==target.id);
    const clear=selection===target.id||removedSlopes.has(selection)||target.kind==='task';
    if(clear){
      selection='';current=null;binding=null;previewGeneration++;
      $('detail').innerHTML='<p>已删除，请选择其他记录。</p>';
      const url=new URL(location.href);
      for(const key of ['slope_id','binding_id','snapshot_id','snapshot','review_binding']){q.delete(key);url.searchParams.delete(key);}
      if(target.kind==='task'&&q.get('run')===target.id){q.delete('run');q.delete('route');url.searchParams.delete('run');url.searchParams.delete('route');$('intake').hidden=true;}
      history.replaceState(null,'',url.pathname+url.search);
    }
    renderList();note('已删除。');
    const selected=selection,kind=selectionKind,seq=generation;
    try{
      await refresh();
      if(seq===generation&&selected)await select(selected,kind==='binding',kind==='source');
    }catch(err){note('删除已完成，列表更新失败：'+err.message);}
  });
  function note(text){$('message').textContent=text;}
  async function loadSourceAssessment(){
    const id=q.get('hybrid_case');if(!id)return;
    try{
      const data=await getJson('/api/slope-assessment/hybrid-case?'+new URLSearchParams({case_id:id}));
      if(data.case?.case_id!==id||!data.case.slope_id)throw Error('评价来源不匹配');
      sourceAssessment=data.case;
    }catch(_){sourceAssessmentUnavailable=true;}
  }
  function assessmentLinks(slope){
    const params=new URLSearchParams({slope_id:slope.id});
    if(sourceAssessment?.slope_id===slope.id){
      params.set('hybrid_case',sourceAssessment.case_id);
      const original='./slope-assessment.html?'+params;
      params.set('editing','1');
      return `<nav class="action-row" aria-label="补证后继续评价"><a class="button secondary" data-return-assessment href="${esc(original)}">返回原评价</a><a class="button" data-revise-assessment href="./slope-assessment.html?${esc(params)}">用新增证据建立新评价</a></nav><p class="small muted">核对并采用新增属性后，可重新选择证据；原评价和结果保留。</p>`;
    }
    return `${sourceAssessmentUnavailable?'<p class="library-warning">来源评价暂不可用，可从本边坡的研判历史重新查找。</p>':''}<p><a href="./slope-assessment.html?${esc(params)}">查看本边坡的研判与历史</a></p>`;
  }
  function refreshAssessmentLinks(){
    const host=$('assessmentContinuation'),slope=current?.slope;
    // Only update the navigation: remounting the detail would discard attribute edits.
    if(host&&slope&&host.dataset.slopeId===slope.id)host.innerHTML=assessmentLinks(slope);
  }
  function station(v){if(v===undefined||v===null||v==='')return '';const n=Number(v),text=String(v);if(!Number.isFinite(n)||n<0||text.includes('e'))return text;const whole=Math.trunc(n),fraction=text.includes('.')?'.'+text.split('.')[1]:'';return `K${Math.floor(whole/1000)}+${String(whole%1000).padStart(3,'0')}${fraction}`;}
  function stationMeters(v){const match=/^K(\d+)\+(\d{1,3}(?:\.\d+)?)$/i.exec(v);return match?String(Number(match[1])*1000+Number(match[2])):v;}
  function attributesHTML(attrs={}){return '<dl class="identity-attributes">'+Object.entries(fields).map(([k,label])=>`<div><dt>${esc(label)}</dt><dd>${esc(k.endsWith('_m')?(station(attrs[k])||'未提供'):(attrs[k]??'未提供'))}</dd></div>`).join('')+'</dl>';}
  function identityInputs(host,prefix,attrs={}){
    $(host).innerHTML=Object.entries(fields).map(([k,label])=>`<label>${esc(label)}${k==='side'?`<select id="${prefix}-${k}"><option value="">未提供</option><option>左侧</option><option>右侧</option></select>`:`<input id="${prefix}-${k}" maxlength="200" ${k.endsWith('_m')?'placeholder="如 K2402+458，也可填米数"':''}>`}</label>`).join('');
    for(const key of Object.keys(fields))$(prefix+'-'+key).value=key.endsWith('_m')?station(attrs[key]):(attrs[key]??'');
  }
  function readAttributes(prefix){return Object.fromEntries(Object.keys(fields).map(k=>[k,k.endsWith('_m')?stationMeters($(prefix+'-'+k).value.trim()):$(prefix+'-'+k).value.trim()]).filter(([,v])=>v!==''));}
  function slopeSummary(row){
    const sources=catalog.snapshots.filter(s=>(s.slopes||[]).some(x=>x.id===row.id)).length;
    if(sources)return `${sources} 份关联资料`;
    return row.legacy_fields?'旧提取字段 · 待核对':'未关联识别资料';
  }
  function renderList(){
    const text=$('search').value.trim().toLowerCase(),filter=$('filter').value;
    let rows=filter==='documents'?catalog.snapshots.map(r=>({...r,document:true})):catalog.slopes.filter(r=>filter!=='pending'||r.identity_status==='pending');
    rows=rows.filter(r=>[r.name,r.id,...Object.values(r.identity?.attributes||{})].join(' ').toLowerCase().includes(text));
    const bulk=$('deleteVisibleSlopes');
    bulk.hidden=filter==='documents';bulk.disabled=!rows.length;
    bulk.textContent=`删除列表中的边坡（${rows.length}）…`;
    bulk.onclick=()=>window.SlopeKGDeletion.open({kind:'slope_batch',id:JSON.stringify(rows.map(r=>r.id).sort())});
    $('rows').innerHTML=rows.map(r=>`<div class="library-list-item"><button class="library-row ${selection===r.id?'selected':''}" data-id="${esc(r.id)}" data-document="${!!r.document}"><strong>${esc(r.name)}</strong><small>${r.document?`${esc(r.label)} · ${r.facts} 条识别值`:slopeSummary(r)}</small></button>${r.document?`<button class="library-text-action" data-delete-source="${esc(r.id)}" aria-label="删除资料 ${esc(r.name)}">删除…</button>`:''}</div>`).join('')||'<p class="library-empty">当前没有符合条件的记录。</p>';
    $('counts').innerHTML=[['all','处已建档边坡',catalog.slopes.length],['documents','份识别资料',catalog.snapshots.length]].map(([v,label,n])=>`<button class="button secondary ${filter===v?'selected':''}" data-filter="${v}" aria-pressed="${filter===v}"><b>${n}</b>${label}</button>`).join('');
    $('counts').onclick=e=>{const b=e.target.closest('[data-filter]');if(b){$('filter').value=b.dataset.filter;renderList();}};
    $('libraryState').textContent=!catalog.snapshots.length?(q.get('run')?'本任务尚未添加到资料库；识别结果仍保存在任务中。':(catalog.slopes.some(s=>s.legacy_fields)?'当前没有新增识别资料。旧提取字段仍可查看，尚未按现行流程核对。':'暂无识别资料，可从识别任务添加。')):'';
  }
  async function refresh(){
    const seq=++catalogGeneration;
    const params=new URLSearchParams();for(const key of ['snapshot','run','route'])if(q.get(key))params.set(key,q.get(key));
    const data=await getJson('/api/slope-library?'+params);if(seq!==catalogGeneration)return;
    catalog=data;renderList();
    const all=params.size?await getJson('/api/slope-library'):data;if(seq!==catalogGeneration)return;
    allSlopes=all.slopes;
  }
  function factsHTML(facts,grouped=true){
    if(!facts.length)return '<p class="muted">没有识别到可展示的属性。</p>';
    if(grouped){
      const sections=new Map();
      for(const f of facts){const field=String(f.raw.field||'');const name=f.section_label||(/桩号|编号|名称|位置|路基形式|路线|日期/.test(field)?'基本信息':/稳定|安全系数|破坏|趋势|成因|投影/.test(field)?'稳定性与灾害':/处治|防治|防护|治理|监测|养护/.test(field)?'防护与处治':/坡|岩|土|地层|风化|节理|裂隙|产状/.test(field)?'坡体与地质':'其他原文信息');if(!sections.has(name))sections.set(name,[]);sections.get(name).push(f);}
      return [...sections].map(([name,rows])=>`<section class="field-section"><h4>${name} <small>${rows.length} 项</small></h4>${factsHTML(rows,false)}</section>`).join('');
    }
    return '<div class="table-wrap"><table class="library-facts"><thead><tr><th>原文属性</th><th>识别值</th><th>识别检查</th><th>原文证据</th></tr></thead><tbody>'+facts.map(f=>{
      const raw=f.raw,links=f.evidence.map(e=>{if(!e.image_url)return '<small>原页定位待核对</small>';const i=evidence.push(e)-1;return `<button data-evidence="${i}">第 ${Number(e.physical_page||e.page)} 页 ↗</button>`;}).join('');
      return `<tr><td>${esc(f.field_label||raw.field||raw.property||'未标属性')}<details><summary>记录详情</summary><small>${esc(raw.id||'')} · ${esc(raw.role||'')} · ${esc(raw.model_status||raw.status||'')}</small></details></td><td>${esc(value(raw.value))} ${esc(raw.unit||'')}</td><td><span class="library-badge ${f.issues.length?'pending':''}">${f.issues.length?'存在问题':'原始识别值'}</span><small>${esc([raw.condition,raw.qualifier,raw.scope,raw.time].filter(Boolean).map(value).join('；'))}</small>${f.issues.map(i=>`<small>${esc(i)}</small>`).join('')}</td><td>${links}<small>${esc(f.evidence.map(e=>e.quote||'').join('；'))}</small></td></tr>`;
    }).join('')+'</tbody></table></div>';
  }
  function versionHTML(v){
    const pages={basic:'basic-recognition',visual:'visual-recognition',knowledge:'knowledge-recognition',document:'document-recognition'};
    const sourceLink=v.route==='agent'?'./pdf-ingestion.html?'+new URLSearchParams({run:v.run_id,tab:'results',stage:'facts',document:v.document_id}):'./'+(pages[v.route]||'pdf-ingestion')+'.html?'+new URLSearchParams({record_kind:'task',record_route:v.route,record_id:v.run_id});
    return `<div class="library-file"><a target="_blank" rel="noopener" href="${esc(v.pdf_url)}">查看原文 ↗</a> · <a href="${esc(window.SlopeKGNav.withReturn(sourceLink))}">查看识别任务</a><details class="library-file-meta"><summary>资料信息</summary><p>${esc(v.document)} · ${esc(routeNames[v.route]||v.route)}<br>识别时间：${esc(date(v.recognized_at))}</p></details></div>${v.errors.length?`<details class="library-warning"><summary>识别未全部完成 · 查看 ${v.errors.length} 项问题</summary>${v.errors.map(e=>`<p class="small">${esc(value(e))}</p>`).join('')}</details>`:''}${factsHTML(v.object.facts)}`;
  }
  function caseState(c){
    const source=current.sources.find(s=>s.id===c.id);
    if(!c.slope_id)return '待建档';
    if(source&&!source.identity_ready)return '已建档 · 归属需复核';
    return c.adopted_fields?`已建档 · 已采用 ${c.adopted_fields} 项属性`:'已建档 · 属性待核对';
  }
  function sourceHTML(s){
    const i=current.sources.indexOf(s);
    return `<section class="library-source"><header><div><h3>${esc(s.label)}</h3><span class="small muted">${s.slope_id?'已关联：'+esc(allSlopes.find(x=>x.id===s.slope_id)?.name||s.label):'尚未关联边坡'}</span></div><div class="action-row"><button class="button secondary" data-bind="${i}">${s.slope_id?(s.identity_ready?'更换所属边坡':'重新核对所属边坡'):'选择边坡 / 新建档案'}</button>${s.identity_ready?`<a class="button" href="?${new URLSearchParams({slope_id:s.slope_id,review_binding:s.id,...(q.get('hybrid_case')?{hybrid_case:q.get('hybrid_case')}:{}),...(current.document?{snapshot:current.document.id,case:activeCase}:{})})}#attributes">核对属性 →</a>`:''}</div></header>${s.identity_issues?.length?`<p class="library-warning">${esc(s.identity_issues.join('；'))}</p>`:''}${s.versions.length?versionHTML(s.versions[0]):''}${s.versions.length>1?`<details><summary>其他识别版本（${s.versions.length-1}）</summary>${s.versions.slice(1).map(versionHTML).join('')}</details>`:''}<details><summary>关联记录（${s.history.length}）</summary>${s.history.map(h=>`<p>${esc(date(h.at))} · ${esc(h.actor)}：${esc(h.reason)}</p>`).join('')||'<p>尚无关联记录。</p>'}</details></section>`;
  }
  function documentHTML(doc){
    const cases=doc.slope_groups||[];
    if(!cases.some(c=>c.id===activeCase))activeCase=cases[0]?.id||'';
    const c=cases.find(c=>c.id===activeCase),position=cases.indexOf(c);
    const members=c?current.sources.filter(s=>c.member_ids.includes(s.id)):[];
    const allMembers=new Set(cases.flatMap(c=>c.member_ids));
    const common=current.sources.filter(s=>!allMembers.has(s.id));
    const linked=cases.filter(c=>c.slope_id).length;
    let html=`<div class="document-progress"><strong>识别到 ${cases.length} 处边坡</strong><span>已建档 ${linked} 处 · 待建档 ${cases.length-linked} 处 · 已采用 ${doc.adopted_fields||0} 项属性</span><button data-delete-source="${esc(doc.id)}" class="library-text-action">删除这份资料…</button></div>`;
    if(c){
      html+=`<nav class="case-navigation" aria-label="逐处查看边坡"><button data-case="${esc(cases[position-1]?.id||'')}" ${position===0?'disabled':''}>← 上一处</button><label>第 ${position+1} / ${cases.length} 处<select aria-label="选择识别到的边坡" id="caseSelect">${cases.map((item,i)=>`<option value="${esc(item.id)}" ${item.id===c.id?'selected':''}>${i+1}. ${esc(item.label)} · ${esc(caseState(item))}</option>`).join('')}</select></label><button data-case="${esc(cases[position+1]?.id||'')}" ${position===cases.length-1?'disabled':''}>下一处 →</button></nav><p class="case-status">${esc(caseState(c))}${c.slope_id?` · <a href="?${new URLSearchParams({slope_id:c.slope_id,snapshot:doc.id,case:c.id,...(q.get('hybrid_case')?{hybrid_case:q.get('hybrid_case')}: {})})}#attributes">查看边坡档案与属性 →</a>`:''}</p>`;
      const primary=members.find(s=>s.id===c.id);if(primary)html+=sourceHTML(primary);
      const related=new Map();
      for(const s of members.filter(s=>s.id!==c.id)){const kind=s.versions[0]?.object?.kind||'关联内容';if(!related.has(kind))related.set(kind,[]);related.get(kind).push(s);}
      html+=[...related].map(([kind,items])=>`<details class="related-objects"><summary>${esc(kind)}（${items.length}）</summary>${items.map(sourceHTML).join('')}</details>`).join('');
    }else html+='<p>尚未识别到明确边坡，可展开下方原文内容查看。</p>';
    if(common.length)html+=`<details class="document-common"><summary>报告公共信息及其他对象（${common.length}）</summary>${common.map(s=>`<details><summary>${esc(s.label)}</summary>${sourceHTML(s)}</details>`).join('')}</details>`;
    const v=current.sources.find(s=>s.versions.length)?.versions[0];
    if(v?.figures?.length)html+=`<details><summary>全文图片目录（${v.figures.length} 处，尚未逐一确认所属边坡）</summary><div class="figure-links">${v.figures.map(f=>`<a target="_blank" rel="noopener" href="${esc(f.image_url)}">第 ${esc(f.page)} 页 · ${esc(f.caption||'图片')}</a>`).join('')}</div></details>`;
    return html;
  }
  function renderDetail(){
    evidence=[];const slope=current.slope,identity=current.identity;
    const doc=current.document;const recognitionStates={partial:'部分完成',completed:'已完成',failed:'失败',interrupted:'已中断',cancelled:'已停止'};
    let html=`<header class="library-detail-heading"><h2>${esc(slope?.name||doc?.name||current.sources[0]?.label||'识别资料')}</h2><span class="library-badge">${esc(slope?(statusNames[slope.identity_status]||'边坡信息待确认'):'识别资料')}</span></header>`;
    if(doc)html+=`<p class="small">识别执行：${esc(recognitionStates[doc.recognition_status]||doc.recognition_status||'未记录')} · ${doc.facts} 条识别值${doc.facts?'':'（仅保存原件，没有可核对的属性）'}</p>`;
    if(slope)html+=`<section class="identity-box"><div class="identity-title"><strong>边坡信息</strong><div><button id="editIdentity" class="button secondary">编辑边坡信息</button> <button data-delete-slope="${esc(slope.id)}" class="button secondary">删除边坡…</button></div></div>${attributesHTML(identity?.attributes)}<details><summary>修改记录</summary><p class="small muted">系统编号：<code>${esc(slope.id)}</code></p>${(identity?.history||[]).map(h=>`<p>${esc(date(h.at))} · ${esc(h.actor)}：${esc(h.reason)}</p>`).join('')||'<p>暂无修改记录。</p>'}</details></section>`;
    if(slope)html+=`${q.get('snapshot')?`<p><a href="?${new URLSearchParams({snapshot_id:q.get('snapshot'),case:activeCase,...(q.get('hybrid_case')?{hybrid_case:q.get('hybrid_case')}:{})})}">← 返回资料，继续下一处边坡</a></p>`:''}<div id="assessmentContinuation" data-slope-id="${esc(slope.id)}">${assessmentLinks(slope)}</div><section id="attributes" data-attribute-panel></section>`;
    if(current.legacy_fields?.length)html+=`<p class="small"><a href="./slopes.html?slope_id=${encodeURIComponent(slope.id)}">查看旧档案及来源详情 ↗</a> · <a href="./graph.html?slope_id=${encodeURIComponent(slope.id)}">查看关系图谱</a></p>`;
    if(!current.sources.length)html+='<p class="library-warning">还没有关联资料。可先识别 PDF，再将资料关联到此边坡。</p>';
    if(slope&&current.sources.length)html+=`<details class="library-originals"><summary>来源资料与识别原文（${current.sources.length} 处对象）</summary>`;
    html+=doc?documentHTML(doc):current.sources.map(sourceHTML).join('');
    if(slope&&current.sources.length)html+='</details>';
    $('detail').innerHTML=html;
    if(slope&&window.SlopeKGAttributes)window.SlopeKGAttributes.mount($('detail').querySelector('[data-attribute-panel]'),slope).then(()=>{if(location.hash==='#attributes')$('attributes')?.scrollIntoView({block:'start'});});
  }
  async function select(id,isBinding=false,isDocument=false,reviewBinding=''){
    const n=++generation;selection=id;selectionKind=isDocument?'source':isBinding?'binding':'slope';renderList();$('detail').innerHTML='<p>正在读取档案…</p>';
    try{const key=isDocument?'snapshot_id':isBinding?'binding_id':'slope_id',d=await getJson('/api/slope-library?'+new URLSearchParams({[key]:id}));if(n!==generation)return;current=d;const p=new URLSearchParams(q);p.delete('slope_id');p.delete('binding_id');p.delete('snapshot_id');p.delete('review_binding');if(reviewBinding)p.set('review_binding',reviewBinding);p.set(key,id);if(isDocument&&activeCase)p.set('case',activeCase);history.replaceState(null,'','?'+p+location.hash);renderDetail();}catch(e){if(n===generation)$('detail').textContent=e.message;}
  }
  function targetSummary(){
    const target=$('bindTarget').value,newIdentity=target==='__new',release=target==='__unassigned';
    $('newIdentityFields').hidden=!newIdentity;$('conflictControls').hidden=true;$('identityDifferences').innerHTML='';
    const candidate=identityPreview?.candidates.find(c=>c.slope_id===target);
    if(candidate){
      const conflicts=[...identityPreview.source.conflicts,...candidate.conflicts];
      $('identityDifferences').innerHTML=`<div class="identity-box"><strong>目标：${esc(candidate.name)}</strong><small class="block">${esc(candidate.slope_id)}</small>${attributesHTML(candidate.attributes)}<p>${esc(candidate.reasons.join('；')||'没有足够的自动匹配依据，请对照原页核对。')}</p>${conflicts.length?`<p class="library-warning">${esc(conflicts.join('；'))}</p>`:''}</div>`;
      $('conflictControls').hidden=!conflicts.length;
    }else if(newIdentity){
      const attrs=readAttributes('new'),source=identityPreview?.source,conflicts=[...(source?.conflicts||[])];
      for(const k of ['namespace','route_code','side'])if(attrs[k]&&source?.attributes[k]&&attrs[k].replace(/\s/g,'').toUpperCase()!==String(source.attributes[k]).replace(/\s/g,'').toUpperCase())conflicts.push(fields[k]+'与来源不同');
      if(attrs.start_station_m!==undefined&&attrs.end_station_m!==undefined&&source?.attributes.start_station_m!==undefined&&source?.attributes.end_station_m!==undefined&&Math.max(Number(attrs.start_station_m),Number(source.attributes.start_station_m))>Math.min(Number(attrs.end_station_m),Number(source.attributes.end_station_m)))conflicts.push('桩号范围与来源不重合');
      $('conflictControls').hidden=!conflicts.length;
      if(conflicts.length)$('identityDifferences').innerHTML=`<p class="library-warning">${esc(conflicts.join('；'))}</p>`;
    }else if(release)$('identityDifferences').textContent='本处将标为待建档，识别内容仍保留。';
    $('saveBinding').disabled=!identityPreview||!target;
  }
  async function loadPreview(){
    const n=++previewGeneration;$('saveBinding').disabled=true;
    try{
      const target=$('bindTarget').value,params=new URLSearchParams({binding_id:binding.id});if(target&&!target.startsWith('__'))params.set('slope_id',target);
      const result=await getJson('/api/slope-library/identity?'+params);if(n!==previewGeneration)return;
      identityPreview=result;targetSummary();
    }catch(e){$('bindError').textContent=e.message;}
  }
  async function openBinding(index){
    binding=current.sources[index];identityPreview=null;$('bindSource').textContent='来源对象：'+binding.label;
    $('bindTarget').innerHTML='<option value="">请选择已有边坡或确认新建</option>'+allSlopes.map(s=>`<option value="${esc(s.id)}">${esc(s.name)} · ${esc(s.identity?.attributes?.external_id||s.id)}</option>`).join('')+'<option value="__new">新建边坡</option>'+(binding.slope_id?'<option value="__unassigned">取消关联</option>':'');
    $('bindTarget').value=binding.slope_id||'';$('newName').value=binding.label;$('confirm').checked=false;$('includeRelated').checked=true;$('reason').value='';$('bindError').textContent='';$('conflictConfirmed').checked=false;$('conflictReason').value='';$('distinctConfirmed').checked=false;$('distinctReason').value='';$('identitySource').textContent='正在查找对应边坡…';$('identityMatches').innerHTML='';identityInputs('newIdentityInputs','new');targetSummary();$('bindDialog').showModal();
    await loadPreview();if(!identityPreview)return;
    const source=identityPreview.source;identityInputs('newIdentityInputs','new',source.attributes);
    const original=binding.versions[0];
    $('identitySource').innerHTML=`<strong>从资料中提取的边坡信息</strong>${attributesHTML(source.attributes)}${source.alternatives?.length?`<p class="small">其他桩号（保留原文，不混填）：${source.alternatives.map(a=>esc(a.label+'：'+a.value)).join('；')}</p>`:''}<details><summary>自动填充依据</summary>${(source.evidence||[]).map(e=>`<p>${esc(fields[e.field]||e.field)}：${esc(e.value)} ${(e.evidence||[]).map(p=>esc(p.physical_page?'第 '+p.physical_page+' 页：'+(p.quote||''):p.quote||'对象名称')).join('；')}</p>`).join('')||'<p>没有可自动填充的明确依据。</p>'}</details>${source.conflicts.length?`<p class="library-warning">${esc(source.conflicts.join('；'))}</p>`:''}${original?`<a target="_blank" rel="noopener" href="${esc(original.pdf_url)}">打开来源原件 ↗</a>`:''}<p class="small">请对照原文选择对应边坡。</p>`;
    $('identityMatches').innerHTML='<h3>可能对应的已有边坡</h3>'+identityPreview.candidates.slice(0,8).map(c=>`<button type="button" class="identity-match" data-target="${esc(c.slope_id)}"><strong>${esc(c.name)}</strong><small>${esc(c.reasons.join('；'))}</small>${c.conflicts.length?`<small class="identity-conflict">${esc(c.conflicts.join('；'))}</small>`:''}</button>`).join('')+(identityPreview.candidates.length?'':'<p class="muted">未找到相似边坡，请从列表选择或新建。</p>');
  }
  $('rows').onclick=e=>{const b=e.target.closest('[data-id]');if(b)select(b.dataset.id,false,b.dataset.document==='true');};
  document.addEventListener('attributes-changed',()=>refresh().catch(e=>note(e.message)));
  $('search').oninput=renderList;$('filter').onchange=renderList;
  $('detail').onclick=async e=>{
    const next=e.target.closest('[data-case]');if(next&&!next.disabled){activeCase=next.dataset.case;const url=new URL(location.href);url.searchParams.set('case',activeCase);history.replaceState(null,'',url);renderDetail();return;}
    const b=e.target.closest('[data-bind]'),p=e.target.closest('[data-evidence]');
    if(p){const item=evidence[Number(p.dataset.evidence)];$('evidenceImage').src=item.image_url;$('fullEvidence').href=item.image_url;$('evidenceQuote').textContent=item.quote||'';$('evidenceDialog').showModal();}
    if(b)await openBinding(Number(b.dataset.bind));
    if(e.target.closest('#editIdentity')){
      try{masterIdentity=await getJson('/api/slope-library/identity?'+new URLSearchParams({slope_id:current.slope.id}));$('createIdentityDistinct').hidden=true;$('identityId').textContent='修改会保留历史记录。';$('identityName').value=masterIdentity.name;identityInputs('masterIdentityInputs','master',masterIdentity.attributes);$('identityConfirmed').checked=false;$('identityReason').value='';$('identityError').textContent='';$('identityDialog').showModal();}catch(err){note(err.message);}
    }
  };
  $('detail').onchange=e=>{if(e.target.id==='caseSelect'){activeCase=e.target.value;const url=new URL(location.href);url.searchParams.set('case',activeCase);history.replaceState(null,'',url);renderDetail();}};
  $('identityMatches').onclick=e=>{const b=e.target.closest('[data-target]');if(b){$('bindTarget').value=b.dataset.target;loadPreview();}};
  $('bindTarget').onchange=()=>{targetSummary();loadPreview();};
  $('newIdentityFields').oninput=targetSummary;
  $('closeEvidence').onclick=()=>$('evidenceDialog').close();$('cancel').onclick=()=>{++previewGeneration;$('bindDialog').close();};$('cancelIdentity').onclick=()=>$('identityDialog').close();
  $('bindForm').onsubmit=async e=>{
    e.preventDefault();if(!identityPreview||$('saveBinding').disabled)return;const submit=$('saveBinding');submit.disabled=true;
    try{
      const sourceDocument=current.document,target=$('bindTarget').value,candidate=identityPreview.candidates.find(c=>c.slope_id===target);
      const result=await requestJson('/api/slope-library',{method:'POST',body:{operation:'bind',binding_id:binding.id,revision:identityPreview.binding.revision,slope_id:target.startsWith('__')?'':target,release:target==='__unassigned',target_revision:candidate?.revision,name:$('newName').value,identity:readAttributes('new'),actor:$('actor').value,reason:$('reason').value,confirmed:$('confirm').checked,include_related:$('includeRelated').checked,related_revisions:Object.fromEntries(identityPreview.related.map(s=>[s.id,s.revision])),conflict_confirmed:$('conflictConfirmed').checked,conflict_reason:$('conflictReason').value,distinct_confirmed:$('distinctConfirmed').checked,distinct_reason:$('distinctReason').value}});
      const document=sourceDocument;await refresh();if(document){$('filter').value='documents';await select(document.id,false,true);}else if(result.slope){$('filter').value='all';await select(result.slope.id,false,false,binding.id);$('attributes')?.scrollIntoView({block:'start'});}else{$('filter').value='documents';await select(binding.id,true);}$('bindDialog').close();note(result.slope?'本处已关联边坡。可核对属性，或继续下一处。':'已取消关联，识别资料仍保留。');
    }catch(err){$('bindError').textContent=err.message;}finally{submit.disabled=false;}
  };
  $('createSlope').onclick=()=>{masterIdentity=null;$('createIdentityDistinct').hidden=false;$('createDistinctConfirmed').checked=false;$('createDistinctReason').value='';$('identityId').textContent='先填写名称，其他信息可稍后补充。';$('identityName').value='';identityInputs('masterIdentityInputs','master');$('identityConfirmed').checked=false;$('identityReason').value='';$('identityError').textContent='';$('identityDialog').showModal();};
  $('identityForm').onsubmit=async e=>{
    e.preventDefault();const submit=e.submitter||$('identityForm').querySelector('[type=submit]');if(submit.disabled)return;submit.disabled=true;
    try{const result=await requestJson('/api/slope-library/identity',{method:'POST',body:{...(masterIdentity?{slope_id:masterIdentity.slope_id,revision:masterIdentity.revision}:{operation:'create',distinct_confirmed:$('createDistinctConfirmed').checked,distinct_reason:$('createDistinctReason').value}),name:$('identityName').value,attributes:readAttributes('master'),actor:$('identityActor').value,reason:$('identityReason').value,confirmed:$('identityConfirmed').checked}});const id=masterIdentity?.slope_id||result.slope_id||result.slope?.id;await refresh();await select(id);$('identityDialog').close();note(masterIdentity?'边坡信息已更新。':'边坡已创建，可添加属性或关联资料。');}catch(err){$('identityError').textContent=err.message;}finally{submit.disabled=false;}
  };
  async function intake(){
    const host=$('intake');host.hidden=false;host.innerHTML='<strong>仅显示本任务资料</strong> <a href="./slope-library.html">查看全库</a> <button class="button secondary" id="saveRun">添加到资料库核对</button><span id="intakeResult" role="status"></span>';
    if(catalog.receipts?.length){const r=catalog.receipts[0];$('saveRun').hidden=r.status==='stored'&&!!catalog.snapshots.length;$('intakeResult').textContent=(catalog.snapshots.length?'已添加 '+catalog.snapshots.length+' 份资料，可查看属性核对状态。':'本任务尚未添加识别资料。')+(r.errors?.length?'；'+r.errors.map(e=>e.document+'：'+e.reason).join('；'):'');}
    $('saveRun').onclick=async()=>{$('saveRun').disabled=true;try{const result=await requestJson('/api/slope-library',{method:'POST',body:{operation:'ingest',route:q.get('route')||'agent',run:q.get('run')||'live'}});$('saveRun').hidden=result.status==='stored'&&!!result.snapshots?.length;$('intakeResult').textContent=result.message+(result.errors?.length?'；'+result.errors.map(e=>e.document+'：'+e.reason).join('；'):'');await refresh();if(catalog.snapshots.length){$('filter').value='documents';await select(catalog.snapshots[0].id,false,true);}}catch(e){$('intakeResult').textContent=e.message;}finally{$('saveRun').disabled=false;}};
  }
  (async()=>{try{
    loadSourceAssessment().then(refreshAssessmentLinks);
    await refresh();if(q.get('run')||q.get('route'))intake();
    if(q.get('slope_id'))await select(q.get('slope_id'),false,false,q.get('review_binding'));
    else if(q.get('binding_id'))await select(q.get('binding_id'),true);
    else if(q.get('snapshot_id')||q.get('snapshot')||q.get('run')&&catalog.snapshots.length){
      const id=q.get('snapshot_id')||q.get('snapshot')||catalog.snapshots[0].id;
      $('filter').value='documents';await select(id,false,true);
    }else if(catalog.slopes.length)await select(catalog.slopes[0].id);
    else if(catalog.snapshots.length){$('filter').value='documents';await select(catalog.snapshots[0].id,false,true);}
  }catch(e){if(e.payload?.error_type==='cleanup_pending'){note('');$('rows').textContent='请先完成页面上方的清理，再查看资料。';}else{note('资料库读取失败：'+e.message);$('rows').textContent='资料读取失败，请刷新重试。';}}finally{$('search').disabled=$('filter').disabled=false;}})();
})();

(function(){
  'use strict';
  const {getJson,requestJson,escapeHtml:esc}=window.SlopeKGApi,$=id=>document.getElementById(id);
  const contextKeys=new Set(['slope_id','binding_id','snapshot_id','snapshot','case','document','route','run','hybrid_case','return_to']);
  const q=new URLSearchParams([...new URLSearchParams(location.search)].filter(([key])=>contextKeys.has(key)));
  const routeNames={basic:'基读',knowledge:'知联（归档）',visual:'视读（归档）',document:'整读',agent:'智能识别'};
  const statusNames={pending:'边坡信息待确认',confirmed:'已建档',legacy:'历史档案'};
  const fields={namespace:'编号所属单位 / 项目',external_id:'外部边坡编号',route_code:'路线编号',side:'左右侧',start_station_m:'起点桩号',end_station_m:'终点桩号'};
  let catalog={slopes:[],unassigned:[],snapshots:[]},allSlopes=[],current=null,selection='',binding=null,generation=0,evidence=[],identityPreview=null,masterIdentity=null,previewGeneration=0;
  let catalogGeneration=0,selectionKind='slope',activeCase=q.get('case')||'';
  let sourceAssessment=null,sourceAssessmentUnavailable=false,bindingSaving=false;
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
      for(const key of ['slope_id','binding_id','snapshot_id','snapshot']){q.delete(key);url.searchParams.delete(key);}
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
  function fieldLink(id){
    const slope=current?.slope?.id===id?current.slope:allSlopes.find(s=>s.id===id);
    if(slope?.identity_status&&slope.identity_status!=='confirmed')return '<small>核对边坡信息后，可在「查边坡」中查看。</small>';
    return `<a class="button secondary" data-field-slope href="./field.html?${esc(new URLSearchParams({slope_id:id}).toString())}">查边坡 →</a>`;
  }
  async function loadSourceAssessment(){
    const id=q.get('hybrid_case');if(!id)return;
    try{
      const data=await getJson('/api/slope-assessment/hybrid-case?'+new URLSearchParams({case_id:id}));
      if(data.case?.case_id!==id||!data.case.slope_id||
          (q.get('slope_id')&&data.case.slope_id!==q.get('slope_id')))throw Error('评价来源不匹配');
      sourceAssessment=data.case;
    }catch(_){sourceAssessmentUnavailable=true;}
  }
  function checkingSource(slopeId){
    return q.get('hybrid_case')&&q.get('slope_id')===slopeId&&!sourceAssessment&&!sourceAssessmentUnavailable;
  }
  function batchLink(slopeId,view){
    if(checkingSource(slopeId))return '';
    const params=new URLSearchParams({slope_id:slopeId});
    if(view==='add')params.set('view','add');
    if(sourceAssessment?.slope_id===slopeId)params.set('hybrid_case',sourceAssessment.case_id);
    return './library-batch.html?'+params;
  }
  function assessmentLinks(slope){
    if(checkingSource(slope.id))return '<p role="status">正在核对来源评价，稍后可打开整表或返回原评价。</p>';
    const params=new URLSearchParams({slope_id:slope.id});
    if(sourceAssessment?.slope_id===slope.id){
      params.set('hybrid_case',sourceAssessment.case_id);
      const original='./slope-assessment.html?'+params;
      params.set('editing','1');
      return `<nav class="action-row" aria-label="补证后继续评价"><a class="button secondary" data-return-assessment href="${esc(original)}">返回原评价</a><a class="button" data-revise-assessment href="./slope-assessment.html?${esc(params)}">用新增证据建立新评价</a></nav><p class="small muted">补充档案后可重新选择证据。原评价和结果保留。</p>`;
    }
    if (slope.identity_status === 'confirmed') params.set('suggest','1');
    params.set('history','latest');
    return `${sourceAssessmentUnavailable?'<p class="library-warning">来源评价暂不可用，可从本边坡的研判历史重新查找。</p>':''}<p><a href="./slope-assessment.html?${esc(params)}">查看本边坡的研判与历史</a></p>`;
  }
  function refreshAssessmentLinks(){
    const host=$('assessmentContinuation'),slope=current?.slope;
    // Only update the navigation: remounting the detail would discard attribute edits.
    if(sourceAssessment)for(const link of $('detail').querySelectorAll('[data-dossier]')){
      const url=new URL(link.href);
      if(url.searchParams.get('slope_id')!==sourceAssessment.slope_id)continue;
      url.searchParams.set('hybrid_case',sourceAssessment.case_id);
      link.href=url.href;
    }
    if(!host||!slope||host.dataset.slopeId!==slope.id)return;
    host.innerHTML=assessmentLinks(slope);
    for(const link of $('detail').querySelectorAll('[data-batch-view]')){
      link.href=batchLink(slope.id,link.dataset.batchView);
      link.removeAttribute('aria-disabled');
    }
  }
  function station(v){if(v===undefined||v===null||v==='')return '';const n=Number(v),text=String(v);if(!Number.isFinite(n)||n<0||text.includes('e'))return text;const whole=Math.trunc(n),fraction=text.includes('.')?'.'+text.split('.')[1]:'';return `K${Math.floor(whole/1000)}+${String(whole%1000).padStart(3,'0')}${fraction}`;}
  function stationMeters(v){const match=/^K(\d+)\+(\d{1,3}(?:\.\d+)?)$/i.exec(v);return match?String(Number(match[1])*1000+Number(match[2])):v;}
  function attributesHTML(attrs={},compact=false){return '<dl class="identity-attributes">'+Object.entries(fields).filter(([k])=>!compact || !['namespace','external_id'].includes(k) || attrs[k]).map(([k,label])=>`<div><dt>${esc(label)}</dt><dd>${esc(k.endsWith('_m')?(station(attrs[k])||'未提供'):(attrs[k]??'未提供'))}</dd></div>`).join('')+'</dl>';}
  function identityInputs(host,prefix,attrs={}){
    $(host).innerHTML=Object.entries(fields).map(([k,label])=>`<label>${esc(label)}${k==='side'?`<select id="${prefix}-${k}"><option value="">未提供</option><option>左侧</option><option>右侧</option></select>`:`<input id="${prefix}-${k}" maxlength="200" ${k.endsWith('_m')?'placeholder="如 K2402+458，也可填米数"':''}>`}</label>`).join('');
    for(const key of Object.keys(fields))$(prefix+'-'+key).value=key.endsWith('_m')?station(attrs[key]):(attrs[key]??'');
  }
  function readAttributes(prefix){return Object.fromEntries(Object.keys(fields).map(k=>[k,k.endsWith('_m')?stationMeters($(prefix+'-'+k).value.trim()):$(prefix+'-'+k).value.trim()]).filter(([,v])=>v!==''));}
  function slopeSummary(row){
    const sources=catalog.snapshots.filter(s=>(s.slopes||[]).some(x=>x.id===row.id)).length;
    if(sources)return `${sources} 份关联资料`;
    return row.legacy_fields?'历史资料':'未关联识别资料';
  }
  function sheetAction(total,linked){
    return total>0&&total===linked?'整表修改':'整表核对并入库';
  }
  function dossierLink(id,documentId,caseId){
    const params=new URLSearchParams({slope_id:id});
    if(documentId&&caseId){params.set('snapshot',documentId);params.set('case',caseId);}
    if(sourceAssessment?.slope_id===id)params.set('hybrid_case',sourceAssessment.case_id);
    return `<a class="button" data-dossier href="?${esc(params.toString())}">查看档案 →</a>`;
  }
  function renderList(){
    const text=$('search').value.trim().toLowerCase(),filter=$('filter').value;
    let rows=filter==='documents'?catalog.snapshots.map(r=>({...r,document:true})):catalog.slopes.filter(r=>filter!=='pending'||r.identity_status==='pending');
    rows=rows.filter(r=>[r.name,r.id,...Object.values(r.identity?.attributes||{})].join(' ').toLowerCase().includes(text));
    const oldFilter=$('filter').querySelector('option[value="pending"]');
    if(oldFilter)oldFilter.hidden=!catalog.slopes.some(r=>r.identity_status==='pending');
    const bulk=$('deleteVisibleSlopes');
    bulk.closest('details').hidden=filter==='documents';bulk.disabled=!rows.length;
    bulk.textContent=`删除列表中的边坡（${rows.length}）…`;
    bulk.onclick=()=>window.SlopeKGDeletion.open({kind:'slope_batch',id:JSON.stringify(rows.map(r=>r.id).sort())});
    $('rows').innerHTML=rows.map(r=>`<div class="library-list-item"><button class="library-row ${selection===r.id?'selected':''}" data-id="${esc(r.id)}" data-document="${!!r.document}"><strong>${esc(r.name)}</strong><small>${r.document?`${esc(r.label)} · ${r.facts} 条识别值`:slopeSummary(r)}</small></button>${r.document?`<button class="library-text-action" data-delete-source="${esc(r.id)}" aria-label="删除资料 ${esc(r.name)}">删除…</button>`:''}</div>`).join('')||'<p class="library-empty">当前没有符合条件的记录。</p>';
    $('counts').innerHTML=[['all','处已建档边坡',catalog.slopes.length],['documents','份识别资料',catalog.snapshots.length]].map(([v,label,n])=>`<button class="button secondary ${filter===v?'selected':''}" data-filter="${v}" aria-pressed="${filter===v}"><b>${n}</b>${label}</button>`).join('');
    const tables=catalog.snapshots.filter(s=>s.recognized_slopes);
    if(tables.length)$('counts').insertAdjacentHTML('beforeend', '<details class="batch-choose"><summary class="button">按资料打开整表</summary><div>'+
      tables.map(s=>'<a href="./library-batch.html?snapshot_id='+encodeURIComponent(s.id)+'">'+esc(s.name)+' · '+sheetAction(s.recognized_slopes,s.linked_slopes)+'</a>').join('')+'</div></details>');
    $('counts').onclick=e=>{const b=e.target.closest('[data-filter]');if(b){$('filter').value=b.dataset.filter;renderList();}};
    $('libraryState').textContent=!catalog.snapshots.length?(q.get('run')?'本任务尚未添加到资料库；识别结果仍保存在任务中。':(catalog.slopes.some(s=>s.legacy_fields)?'当前没有新增识别资料。历史资料可供查阅。':'暂无识别资料，可从识别任务添加。')):'';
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
    if(!c.slope_id)return '待核对归属';
    if(source&&!source.identity_ready)return '已建档 · 归属需复核';
    return c.adopted_fields?`已建档 · 已入库 ${c.adopted_fields} 项属性`:'已建档 · 仅关联原文';
  }
  async function previewCase(primary){
    const host=$('caseIdentity');
    if(!host||!primary)return;
    try{
      const preview=await getJson('/api/slope-library/identity?'+new URLSearchParams({binding_id:primary.id}));
      if(!host.isConnected)return;
      const {attributes:attrs,conflicts}=preview.source;
      const keys=['route_code','start_station_m','end_station_m','side'];
      const missing=keys.filter(key=>attrs[key]===undefined||attrs[key]===null||attrs[key]==='');
      const warnings=[...conflicts];
      if(missing.length)warnings.push('原文待核对：'+missing.map(key=>fields[key]).join('、'));
      const index=current.sources.indexOf(primary);
      const suggested=preview.candidates.filter(c=>!c.conflicts.length);
      const pdf=primary.versions[0]?.pdf_url;
      const pages=[...new Set((preview.source.evidence||[]).flatMap(e=>e.evidence||[])
        .map(e=>e?.physical_page).filter(page=>Number.isInteger(page)&&page>0))].sort((a,b)=>a-b);
      const choices=preview.candidates.length?
        `发现 ${preview.candidates.length} 处相似档案，请先核对是否为同一处。`:'请对照原件确认路线、桩号和左右侧。';
      host.innerHTML=`<details ${warnings.length||preview.candidates.length?'open':''}><summary>单独处理这处边坡的归属</summary>
        <div class="case-identity-heading"><strong>核对位置</strong><span class="small">${esc(choices)}</span></div>
        <dl class="case-position">${keys.map(key=>`<div><dt>${esc(fields[key])}</dt><dd>${missing.includes(key)?'待核对':esc(key.endsWith('_m')?station(attrs[key]):attrs[key])}</dd></div>`).join('')}</dl>
        ${warnings.map(w=>`<p class="identity-conflict">${esc(w)}</p>`).join('')}
        ${pdf&&pages.length?`<p class="case-pages">位置依据 ${pages.map(page=>`<a target="_blank" rel="noopener" href="${esc(pdf)}#page=${page}">第 ${page} 页 ↗</a>`).join(' ')}</p>`:''}
        <div class="action-row">
          ${suggested.length===1&&!conflicts.length?`<button class="button" data-bind="${index}" data-choice="${esc(suggested[0].slope_id)}">核对已有档案 · ${esc(suggested[0].name)}</button>`:''}
          <button class="button secondary" data-bind="${index}" data-choice="__new">新建这处边坡</button>
          ${allSlopes.length?`<button class="button secondary" data-bind="${index}">选择已有边坡</button>`:''}
        </div></details>`;
    }catch(err){
      if(host.isConnected)host.innerHTML=`<p class="library-warning">暂时无法读取位置建议。${esc(err.message)}</p><button class="button secondary" data-bind="${current.sources.indexOf(primary)}">重新核对所属边坡</button>`;
    }
  }
  function sourceHTML(s,primary=false){
    const i=current.sources.indexOf(s);
    return `<section class="library-source"><header><div><h3>${esc(s.label)}</h3><span class="small muted">${s.slope_id?'已关联：'+esc(allSlopes.find(x=>x.id===s.slope_id)?.name||s.label):'尚未关联边坡'}</span></div>${primary&&!s.slope_id?'':`<div class="action-row"><button class="button secondary" data-bind="${i}">${s.slope_id?(s.identity_ready?'更换所属边坡':'重新核对所属边坡'):'选择边坡 / 新建档案'}</button></div>`}</header>${s.identity_issues?.length?`<p class="library-warning">${esc(s.identity_issues.join('；'))}</p>`:''}${s.versions.length?versionHTML(s.versions[0]):''}${s.versions.length>1?`<details><summary>其他识别版本（${s.versions.length-1}）</summary>${s.versions.slice(1).map(versionHTML).join('')}</details>`:''}<details><summary>关联记录（${s.history.length}）</summary>${s.history.map(h=>`<p>${esc(date(h.at))} · ${esc(h.actor)}：${esc(h.reason)}</p>`).join('')||'<p>尚无关联记录。</p>'}</details></section>`;
  }
  function figureDirectory(version,selected){
    const figures=version?.figures||[];
    if(!figures.length)return '';
    const unclassified=f=>f.kind==='embedded_visual_unclassified'&&(!f.slope_binding||f.slope_binding==='unconfirmed');
    const named=figures.filter(f=>!unclassified(f)),others=figures.filter(unclassified);
    const suggested=(selected?.figure_indices||[]).map(index=>figures[index]).filter(f=>
      f?.caption&&!unclassified(f)&&(!f.slope_binding||f.slope_binding==='unconfirmed'));
    function links(rows){
      return '<div class="figure-links">'+rows.map(f=>{
        const title=f.caption||(f.bookmark?'PDF 书签「'+f.bookmark+'」':f.kind==='drawing'?'图纸':'图片');
        const original=version.pdf_url&&Number.isInteger(f.page)&&f.page>0?
          ` · <a target="_blank" rel="noopener" href="${esc(version.pdf_url)}#page=${f.page}">查看原页 ↗</a>`:'';
        return `<div><a target="_blank" rel="noopener" href="${esc(f.image_url)}">第 ${esc(f.page)} 页 · ${esc(title)}</a>${original}</div>`;
      }).join('')+'</div>';
    }
    const candidates=suggested.length?`<details class="related-objects" data-case-figures><summary>图题与本处桩号相符（${suggested.length} 项，归属待核对）</summary>${links(suggested)}</details>`:'';
    const extra=others.length?`<details data-embedded-figures><summary>未分类的内嵌区域（${others.length} 项，可能含重复或碎片）</summary>${links(others)}</details>`:'';
    const count=named.length?`${named.length} 项`:'仅有未分类区域';
    return candidates+`<details class="document-common" data-figure-catalog><summary>全文图片目录（${count}）</summary>${links(named)}${extra}</details>`;
  }
  function documentHTML(doc){
    const cases=doc.slope_groups||[];
    if(!cases.some(c=>c.id===activeCase)){
      const pending=q.has('run')&&cases.find(c=>!c.slope_id);
      activeCase=pending?.id||cases[0]?.id||'';
    }
    const c=cases.find(c=>c.id===activeCase),position=cases.indexOf(c);
    const members=c?current.sources.filter(s=>c.member_ids.includes(s.id)):[];
    const allMembers=new Set(cases.flatMap(c=>c.member_ids));
    const common=current.sources.filter(s=>!allMembers.has(s.id));
    const linked=cases.filter(c=>c.slope_id).length;
    const version=current.sources.flatMap(s=>s.versions).find(v=>v.id===doc.id);
    const dossiers=new Set(cases.map(c=>c.slope_id).filter(Boolean)).size;
    let html=`<div class="document-progress"><strong>${cases.length} 个识别项</strong><span>已关联 ${dossiers} 处档案${linked<cases.length?' · 待关联 '+(cases.length-linked)+' 项':''} · 已入库 ${doc.adopted_fields||0} 项属性</span><button data-delete-source="${esc(doc.id)}" class="library-text-action">删除这份资料…</button></div>`;
    if(cases.length)html+=`<div class="action-row"><a class="button" href="./library-batch.html?snapshot_id=${encodeURIComponent(doc.id)}">${sheetAction(cases.length,linked)}</a></div>`;
    if(c){
      html+=`<nav class="case-navigation" aria-label="逐项查看识别结果"><button data-case="${esc(cases[position-1]?.id||'')}" ${position===0?'disabled':''}>← 上一项</button><label>第 ${position+1} / ${cases.length} 项<select aria-label="选择识别到的边坡" id="caseSelect">${cases.map((item,i)=>`<option value="${esc(item.id)}" ${item.id===c.id?'selected':''}>${i+1}. ${esc(item.label)} · ${esc(caseState(item))}</option>`).join('')}</select></label><button data-case="${esc(cases[position+1]?.id||'')}" ${position===cases.length-1?'disabled':''}>下一项 →</button></nav><div class="case-status"><span>${esc(caseState(c))}</span>${c.slope_id?`${dossierLink(c.slope_id,doc.id,c.id)}${fieldLink(c.slope_id)}`:''}</div>`;
      const primary=members.find(s=>s.id===c.id);
      if(primary&&!primary.slope_id)html+='<section id="caseIdentity" class="case-identity"><p>正在核对位置和相似档案…</p></section>';
      html+=figureDirectory(version,c);
      if(primary)html+=sourceHTML(primary,true);
      const related=new Map();
      for(const s of members.filter(s=>s.id!==c.id)){const kind=s.versions[0]?.object?.kind||'关联内容';if(!related.has(kind))related.set(kind,[]);related.get(kind).push(s);}
      html+=[...related].map(([kind,items])=>`<details class="related-objects"><summary>${esc(kind)}（${items.length}）</summary>${items.map(s=>sourceHTML(s)).join('')}</details>`).join('');
    }else html+='<p>尚未识别到明确边坡，可展开下方原文内容查看。</p>'+figureDirectory(version);
    if(common.length)html+=`<details class="document-common"><summary>报告公共信息及其他对象（${common.length}）</summary>${common.map(s=>`<details><summary>${esc(s.label)}</summary>${sourceHTML(s)}</details>`).join('')}</details>`;
    return html;
  }
  function renderDetail(){
    evidence=[];const slope=current.slope,identity=current.identity;
    const doc=current.document;const recognitionStates={partial:'部分完成',completed:'已完成',failed:'失败',interrupted:'已中断',cancelled:'已停止'};
    let html=`<header class="library-detail-heading"><h2>${esc(slope?.name||doc?.name||current.sources[0]?.label||'识别资料')}</h2><span class="library-badge">${esc(slope?(statusNames[slope.identity_status]||'边坡信息待确认'):'识别资料')}</span></header>`;
    if(doc)html+=`<p class="small">识别执行：${esc(recognitionStates[doc.recognition_status]||doc.recognition_status||'未记录')} · ${doc.facts} 条识别值${doc.facts?'':'（仅保存原件，没有可核对的属性）'}</p>`;
    if(slope)html+=`<section class="identity-box archive-id"><div class="identity-title"><strong>位置</strong><div class="action-row">${fieldLink(slope.id)}<button id="editIdentity" class="button secondary">编辑边坡信息</button></div></div>${attributesHTML(identity?.attributes,true)}<details><summary>位置记录与管理</summary><button data-delete-slope="${esc(slope.id)}" class="library-text-action">删除边坡…</button><p class="small muted">系统编号：<code>${esc(slope.id)}</code></p>${(identity?.history||[]).map(h=>`<p>${esc(date(h.at))} · ${esc(h.actor)}：${esc(h.reason)}</p>`).join('')||'<p>暂无修改记录。</p>'}</details></section>`;
    if(slope){
      if(q.get('snapshot')){
        const back=new URLSearchParams({snapshot_id:q.get('snapshot'),case:activeCase});
        if(sourceAssessment?.slope_id===slope.id)back.set('hybrid_case',sourceAssessment.case_id);
        html+=`<p><a href="?${esc(back)}">← 返回识别资料</a></p>`;
      }
      const edit=batchLink(slope.id);
      html+=`<div class="action-row"><a class="button" data-batch-view="edit" ${edit?`href="${esc(edit)}"`:'aria-disabled="true"'}>整表修改属性</a>
        <div id="assessmentContinuation" data-slope-id="${esc(slope.id)}">${assessmentLinks(slope)}</div></div><section id="attributes" data-attribute-panel></section>`;
    }
    if(current.legacy_fields?.length)html+=`<p class="small"><a href="./slopes.html?slope_id=${encodeURIComponent(slope.id)}">查看旧档案及来源详情 ↗</a> · <a href="./graph.html?slope_id=${encodeURIComponent(slope.id)}">查看关系图谱</a></p>`;
    if(!current.sources.length)html+='<p class="library-warning">还没有关联资料。可先识别 PDF，再将资料关联到此边坡。</p>';
    if(!slope&&!doc?.slope_groups?.length){
      const owners=[...new Set(current.sources.filter(s=>s.slope_id&&s.identity_ready).map(s=>s.slope_id))];
      if(owners.length===1)html+='<div class="action-row">'+dossierLink(owners[0])+'</div>';
    }
    if(slope&&current.sources.length)html+=`<details class="library-originals"><summary>原始资料（${current.sources.length} 个关联对象）</summary>`;
    html+=doc?documentHTML(doc):current.sources.map(s=>sourceHTML(s)).join('');
    if(slope&&current.sources.length)html+='</details>';
    $('detail').innerHTML=html;
    if(doc&&$('caseIdentity'))previewCase(current.sources.find(s=>s.id===activeCase));
    if(slope&&window.SlopeKGAttributes)window.SlopeKGAttributes.mount($('detail').querySelector('[data-attribute-panel]'),slope,batchLink).then(()=>{if(location.hash==='#attributes'&&current?.slope?.id===slope.id)$('attributes')?.scrollIntoView({block:'start'});});
  }
  async function select(id,isBinding=false,isDocument=false){
    const n=++generation;
    selection=id;
    selectionKind=isDocument?'source':isBinding?'binding':'slope';
    renderList();$('detail').innerHTML='<p>正在读取档案…</p>';
    try{
      const key=isDocument?'snapshot_id':isBinding?'binding_id':'slope_id';
      const d=await getJson('/api/slope-library?'+new URLSearchParams({[key]:id}));
      if(n!==generation)return;
      current=d;
      const p=new URLSearchParams(q);
      for(const param of ['slope_id','binding_id','snapshot_id'])p.delete(param);
      if(key==='slope_id'&&id!==q.get('slope_id')&&id!==sourceAssessment?.slope_id)p.delete('hybrid_case');
      p.set(key,id);
      renderDetail();
      if(isDocument){
        if(activeCase)p.set('case',activeCase);else p.delete('case');
        if(id!==q.get('snapshot_id'))p.delete('document');
      }
      history.replaceState(null,'','?'+p+location.hash);
    }catch(e){if(n===generation)$('detail').textContent=e.message;}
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
    $('saveBinding').disabled=bindingSaving||!identityPreview||!target||(!newIdentity&&!release&&!candidate);
  }
  function configureRelated(result,initial=false){
    const control=$('includeRelated'),label=control.closest('label');
    const others=result.related.filter(s=>s.id!==binding.id);
    const group=current.document?.slope_groups?.find(c=>c.member_ids.includes(binding.id));
    const outside=current.document&&others.some(s=>!group?.member_ids.includes(s.id));
    const allowed=others.length>0&&!outside;
    control.checked=allowed&&(initial||control.checked);control.disabled=!allowed;
    label.hidden=!others.length;
    $('relatedLabel').textContent=outside?'同组还有其他边坡或未确认归属的记录，本次只处理当前对象。':
      `一并处理此处的 ${others.length} 条相关记录（危岩体、设施等）。`;
  }
  async function loadPreview(initial=false){
    const n=++previewGeneration;identityPreview=null;$('saveBinding').disabled=true;
    try{
      const target=$('bindTarget').value,params=new URLSearchParams({binding_id:binding.id});if(target&&!target.startsWith('__'))params.set('slope_id',target);
      const result=await getJson('/api/slope-library/identity?'+params);if(n!==previewGeneration)return;
      if(result.binding.id&&result.binding.id!==binding.id)throw Error('读取的资料与当前边坡不一致，请关闭后重试。');
      if(binding.revision!==undefined&&result.binding.revision!==binding.revision)throw Error('这份资料的归属已变化，请刷新后重新核对。');
      configureRelated(result,initial);
      identityPreview=result;$('bindError').textContent='';targetSummary();
      return result;
    }catch(e){if(n===previewGeneration)$('bindError').textContent=e.message;}
  }
  async function openBinding(index,choice){
    binding=current.sources[index];identityPreview=null;$('bindSource').textContent='来源对象：'+binding.label;
    $('bindTarget').innerHTML='<option value="">请选择已有边坡或确认新建</option>'+allSlopes.map(s=>`<option value="${esc(s.id)}">${esc(s.name)} · ${esc(s.identity?.attributes?.external_id||s.id)}</option>`).join('')+'<option value="__new">新建边坡</option>'+(binding.slope_id?'<option value="__unassigned">取消关联</option>':'');
    $('bindTarget').value=binding.slope_id||'';$('newName').value=binding.label;$('confirm').checked=false;$('includeRelated').checked=false;$('reason').value='';$('bindError').textContent='';$('conflictConfirmed').checked=false;$('conflictReason').value='';$('distinctConfirmed').checked=false;$('distinctReason').value='';$('identitySource').textContent='正在查找对应边坡…';$('identityMatches').innerHTML='';identityInputs('newIdentityInputs','new');targetSummary();$('bindDialog').showModal();
    if(choice)$('bindTarget').value=choice;
    $('bindTarget').disabled=true;$('includeRelated').closest('label').hidden=true;
    const result=await loadPreview(true);
    if(!result||!$('bindDialog').open)return;
    $('bindTarget').disabled=false;
    const source=identityPreview.source;identityInputs('newIdentityInputs','new',source.attributes);
    targetSummary();
    const original=binding.versions[0];
    $('identitySource').innerHTML=`<strong>从资料中提取的边坡信息</strong>${attributesHTML(source.attributes)}${source.alternatives?.length?`<p class="small">其他桩号（保留原文，不混填）：${source.alternatives.map(a=>esc(a.label+'：'+a.value)).join('；')}</p>`:''}<details><summary>自动填充依据</summary>${(source.evidence||[]).map(e=>`<p>${esc(fields[e.field]||e.field)}：${esc(e.value)} ${(e.evidence||[]).map(p=>esc(p.physical_page?'第 '+p.physical_page+' 页：'+(p.quote||''):p.quote||'对象名称')).join('；')}</p>`).join('')||'<p>没有可自动填充的明确依据。</p>'}</details>${source.conflicts.length?`<p class="library-warning">${esc(source.conflicts.join('；'))}</p>`:''}${original?`<a target="_blank" rel="noopener" href="${esc(original.pdf_url)}">打开来源原件 ↗</a>`:''}<p class="small">请对照原文选择对应边坡。</p>`;
    $('identityMatches').hidden=!identityPreview.candidates.length;
    $('identityMatches').innerHTML='<h3>可能对应的已有边坡</h3>'+identityPreview.candidates.slice(0,8).map(c=>`<button type="button" class="identity-match" data-target="${esc(c.slope_id)}"><strong>${esc(c.name)}</strong><small>${esc(c.reasons.join('；'))}</small>${c.conflicts.length?`<small class="identity-conflict">${esc(c.conflicts.join('；'))}</small>`:''}</button>`).join('')+(identityPreview.candidates.length?'':'<p class="muted">未找到相似边坡，请从列表选择或新建。</p>');
  }
  $('rows').onclick=e=>{const b=e.target.closest('[data-id]');if(b)select(b.dataset.id,false,b.dataset.document==='true');};
  document.addEventListener('attributes-changed',()=>refresh().catch(e=>note(e.message)));
  $('search').oninput=renderList;$('filter').onchange=renderList;
  $('detail').onclick=async e=>{
    const next=e.target.closest('[data-case]');if(next&&!next.disabled){changeCase(next.dataset.case);return;}
    const b=e.target.closest('[data-bind]'),p=e.target.closest('[data-evidence]');
    if(p){const item=evidence[Number(p.dataset.evidence)];$('evidenceImage').src=item.image_url;$('fullEvidence').href=item.image_url;$('evidenceQuote').textContent=item.quote||'';$('evidenceDialog').showModal();}
    if(b)await openBinding(Number(b.dataset.bind),b.dataset.choice);
    if(e.target.closest('#editIdentity')){
      try{masterIdentity=await getJson('/api/slope-library/identity?'+new URLSearchParams({slope_id:current.slope.id}));$('createIdentityDistinct').hidden=true;$('identityId').textContent='修改会保留历史记录。';$('identityName').value=masterIdentity.name;identityInputs('masterIdentityInputs','master',masterIdentity.attributes);$('identityConfirmed').checked=false;$('identityReason').value='';$('identityError').textContent='';$('identityDialog').showModal();}catch(err){note(err.message);}
    }
  };
  function changeCase(id){
    activeCase=id;note('');
    const url=new URL(location.href);url.searchParams.set('case',activeCase);
    history.replaceState(null,'',url);renderDetail();
    $('detail').querySelector('.case-status')?.scrollIntoView?.({block:'nearest'});
  }
  $('detail').onchange=e=>{if(e.target.id==='caseSelect')changeCase(e.target.value);};
  function changeTarget(){
    $('confirm').checked=false;$('conflictConfirmed').checked=false;$('conflictReason').value='';
    $('distinctConfirmed').checked=false;$('distinctReason').value='';
    targetSummary();loadPreview();
  }
  $('identityMatches').onclick=e=>{const b=e.target.closest('[data-target]');if(b&&!bindingSaving){$('bindTarget').value=b.dataset.target;changeTarget();}};
  $('bindTarget').onchange=changeTarget;
  $('newIdentityFields').oninput=targetSummary;
  $('closeEvidence').onclick=()=>$('evidenceDialog').close();$('cancel').onclick=()=>{++previewGeneration;$('bindDialog').close();};$('cancelIdentity').onclick=()=>$('identityDialog').close();
  $('bindDialog').oncancel=e=>{if(bindingSaving)e.preventDefault();else ++previewGeneration;};
  $('bindForm').onsubmit=async e=>{
    e.preventDefault();if(!identityPreview||$('saveBinding').disabled)return;
    bindingSaving=true;$('saveBinding').disabled=true;$('cancel').disabled=true;$('bindTarget').disabled=true;
    try{
      const sourceDocument=current.document,target=$('bindTarget').value,candidate=identityPreview.candidates.find(c=>c.slope_id===target);
      const result=await requestJson('/api/slope-library',{method:'POST',body:{operation:'bind',binding_id:binding.id,revision:identityPreview.binding.revision,slope_id:target.startsWith('__')?'':target,release:target==='__unassigned',target_revision:candidate?.revision,name:$('newName').value,identity:readAttributes('new'),actor:$('actor').value,reason:$('reason').value,confirmed:$('confirm').checked,include_related:!$('includeRelated').disabled&&$('includeRelated').checked,related_revisions:Object.fromEntries(identityPreview.related.map(s=>[s.id,s.revision])),conflict_confirmed:$('conflictConfirmed').checked,conflict_reason:$('conflictReason').value,distinct_confirmed:$('distinctConfirmed').checked,distinct_reason:$('distinctReason').value}});
      const targetId=result.slope?.id;
      $('bindDialog').close();
      try{
        await refresh();
        if(sourceDocument){$('filter').value='documents';await select(sourceDocument.id,false,true);}
        else if(targetId){$('filter').value='all';await select(targetId);}
        else{$('filter').value='documents';await select(binding.id,true);}
        note(targetId?'已关联到'+(result.slope.name||'边坡档案')+'。':'已取消关联，识别资料仍保留。');
        $('detail').querySelector('.case-status,.identity-title')?.scrollIntoView?.({block:'nearest'});
      }catch(err){note('已保存，列表刷新失败，请刷新后查看。'+err.message);}
    }catch(err){$('bindError').textContent=err.message;}
    finally{bindingSaving=false;$('cancel').disabled=false;$('bindTarget').disabled=false;targetSummary();}
  };
  $('createSlope').onclick=()=>{masterIdentity=null;$('createIdentityDistinct').hidden=false;$('createDistinctConfirmed').checked=false;$('createDistinctReason').value='';$('identityId').textContent='先填写名称，其他信息可稍后补充。';$('identityName').value='';identityInputs('masterIdentityInputs','master');$('identityConfirmed').checked=false;$('identityReason').value='';$('identityError').textContent='';$('identityDialog').showModal();};
  $('identityForm').onsubmit=async e=>{
    e.preventDefault();const submit=e.submitter||$('identityForm').querySelector('[type=submit]');if(submit.disabled)return;submit.disabled=true;
    try{const result=await requestJson('/api/slope-library/identity',{method:'POST',body:{...(masterIdentity?{slope_id:masterIdentity.slope_id,revision:masterIdentity.revision}:{operation:'create',distinct_confirmed:$('createDistinctConfirmed').checked,distinct_reason:$('createDistinctReason').value}),name:$('identityName').value,attributes:readAttributes('master'),actor:$('identityActor').value,reason:$('identityReason').value,confirmed:$('identityConfirmed').checked}});const id=masterIdentity?.slope_id||result.slope_id||result.slope?.id;await refresh();await select(id);$('identityDialog').close();note(masterIdentity?'边坡信息已更新。':'边坡已创建，可添加属性或关联资料。');}catch(err){$('identityError').textContent=err.message;}finally{submit.disabled=false;}
  };
  async function openTaskDocument(id){
    const requested=q.get('document');
    const latest=catalog.receipts?.[0]?.snapshots||[];
    if(!id&&requested)id=latest.find(s=>s.document_id===requested)?.id;
    if(!id&&!requested)id=catalog.snapshots[0]?.id;
    if(!id&&!requested)return;
    $('filter').value='documents';renderList();
    if(!id||(q.get('run')&&!catalog.snapshots.some(s=>s.id===id))){
      $('detail').innerHTML='<p class="library-warning">本任务中找不到这份识别资料，请查看添加结果或选择其他文件。</p>';
      return;
    }
    await select(id,false,true);
  }
  async function intake(){
    const host=$('intake');host.hidden=false;host.innerHTML='<strong>仅显示本任务资料</strong> <a href="./slope-library.html">查看全库</a> <button class="button secondary" id="saveRun">保存识别资料</button><span id="intakeResult" role="status"></span>';
    if(catalog.receipts?.length){const r=catalog.receipts[0];$('saveRun').hidden=r.status==='stored'&&!!catalog.snapshots.length;$('intakeResult').textContent=(catalog.snapshots.length?'已保存 '+catalog.snapshots.length+' 份识别资料。':'本任务尚未添加识别资料。')+(r.errors?.length?'；'+r.errors.map(e=>e.document+'：'+e.reason).join('；'):'');}
    $('saveRun').onclick=async()=>{$('saveRun').disabled=true;try{const result=await requestJson('/api/slope-library',{method:'POST',body:{operation:'ingest',route:q.get('route')||'agent',run:q.get('run')||'live'}});$('saveRun').hidden=result.status==='stored'&&!!result.snapshots?.length;$('intakeResult').textContent='已保存 '+(result.snapshots?.length||0)+' 份识别资料。'+(result.errors?.length?'；'+result.errors.map(e=>e.document+'：'+e.reason).join('；'):'');await refresh();await openTaskDocument();}catch(e){$('intakeResult').textContent=e.message;}finally{$('saveRun').disabled=false;}};
  }
  (async()=>{try{
    loadSourceAssessment().then(refreshAssessmentLinks);
    await refresh();if(q.get('run')||q.get('route'))intake();
    if(q.get('slope_id'))await select(q.get('slope_id'));
    else if(q.get('binding_id'))await select(q.get('binding_id'),true);
    else if(q.get('snapshot_id')||q.get('snapshot')||q.get('run')&&catalog.snapshots.length){
      await openTaskDocument(q.get('snapshot_id')||q.get('snapshot'));
    }else if(catalog.slopes.length)await select(catalog.slopes[0].id);
    else await openTaskDocument();
  }catch(e){if(e.payload?.error_type==='cleanup_pending'){note('');$('rows').textContent='请先完成页面上方的清理，再查看资料。';}else{note('资料库读取失败：'+e.message);$('rows').textContent='资料读取失败，请刷新重试。';}}finally{$('search').disabled=$('filter').disabled=false;}})();
})();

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
  function documentBatchLink(snapshotId,caseId){
    const params=new URLSearchParams({snapshot_id:snapshotId});
    if(caseId)params.set('case',caseId);
    return './library-batch.html?'+params;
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
      tables.map(s=>'<a data-batch-document="'+esc(s.id)+'" href="'+esc(documentBatchLink(s.id,current?.document?.id===s.id?activeCase:views.get(s.id)?.item))+'">'+esc(s.name)+' · '+sheetAction(s.recognized_slopes,s.linked_slopes)+'</a>').join('')+'</div></details>');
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
  function sideEvidenceHTML(source,pdf){
    const groups=new Map();
    for(const {page,side,quote} of source.side_evidence||[]){
      if(!Number.isInteger(page)||page<1||!['左侧','右侧'].includes(side))continue;
      if(!groups.has(side))groups.set(side,new Map());
      const pages=groups.get(side);
      if(!pages.has(page))pages.set(page,quote);
    }
    const warning=source.side_evidence_error?'<p>'+esc(source.side_evidence_error)+'</p>':'';
    if(!groups.size&&!warning)return '';
    return '<div class="library-warning" data-side-evidence>'+[...groups].map(([side,pages])=>{
      const links=[...pages].map(([page,quote])=>{
        const label='第 '+page+' 页';
        return pdf?`<a target="_blank" rel="noopener" title="${esc(quote)}" href="${esc(pdf)}#page=${page}">${label} ↗</a>`:label;
      });
      return `<p><strong>${side}</strong> · ${links.join(' ')}</p>`;
    }).join('')+warning+'</div>';
  }
  function comparePosition(source,candidate){
    const conflicts=[...new Set([...(source.conflicts||[]),...(candidate.conflicts||[])])];
    if(!conflicts.length&&source.side_conflict)conflicts.push('原文左右侧矛盾，请核对原件');
    if(!conflicts.length&&candidate.position_status==='有冲突')conflicts.push('资料与档案位置有冲突，请核对原件');
    // A name match or an older response without a status never establishes location.
    const status=conflicts.length?'有冲突':candidate.position_status==='位置一致'?'位置一致':'待核对';
    return {candidate,status,conflicts};
  }
  function positionMatches(preview){
    return preview.candidates.map(c=>comparePosition(preview.source,c));
  }
  function suggestedPosition(matches){
    const exact=matches.filter(m=>m.status==='位置一致');
    return exact.length===1?exact[0].candidate:null;
  }
  function positionList(matches,interactive=false){
    if(!matches.length)return '';
    const groups=['位置一致','待核对','有冲突'].map(status=>({
      status,rows:matches.filter(m=>m.status===status)
    })).filter(group=>group.rows.length);
    const counts=groups.map(({status,rows})=>'<span data-position="'+status+'">'+status+' '+rows.length+' 处</span>').join(' ');
    const guidance=groups[0].status==='位置一致'?'位置一致仍需核对是否为同一处边坡。':
      groups[0].status==='有冲突'?'请先核对原文差异，再判断是否为同一处边坡。':'请对照原文核对位置，名称相近不能确定归属。';
    function entry({candidate:c,status,conflicts}){
      const a=c.attributes||{};
      const range=[station(a.start_station_m),station(a.end_station_m)];
      const position=[a.route_code,range.every(Boolean)?range.join('～'):'',a.side].filter(Boolean).join(' ');
      const reasons=(c.reasons||[]).join('；');
      const content='<strong><span data-position="'+status+'">'+status+'</span> · '+esc(c.name)+'</strong>'+
        (position?'<small>'+esc(position)+'</small>':'')+
        (conflicts.length?'<small class="identity-conflict">'+esc(conflicts.join('；'))+'</small>':'')+
        (reasons?'<small>'+esc(reasons)+'</small>':'');
      return interactive?'<button type="button" class="identity-match" data-target="'+esc(c.slope_id)+'">'+content+'</button>':
        '<div class="position-summary">'+content+'</div>';
    }
    const cards=groups.map(({status,rows})=>{
      const first=rows.slice(0,2).map(entry).join('');
      if(rows.length<=2)return first;
      return first+'<details><summary>查看其余 '+(rows.length-2)+' 处'+status+'的档案</summary>'+
        rows.slice(2).map(entry).join('')+'</details>';
    }).join('');
    return '<div class="position-list"><div class="position-counts"><strong>相似档案</strong> '+counts+'</div>'+
      '<p class="small">'+guidance+'</p>'+cards+'</div>';
  }
  async function previewCase(primary){
    const host=$('caseIdentity');
    if(!host||!primary)return;
    try{
      const preview=await getJson('/api/slope-library/identity?'+new URLSearchParams({binding_id:primary.id}));
      if(!host.isConnected)return;
      const source=preview.source,{attributes:attrs,conflicts}=source;
      const keys=['route_code','start_station_m','end_station_m','side'];
      const missing=keys.filter(key=>!(key==='side'&&source.side_conflict)&&(attrs[key]===undefined||attrs[key]===null||attrs[key]===''));
      const warnings=[...conflicts];
      if(missing.length)warnings.push('原文待核对：'+missing.map(key=>fields[key]).join('、'));
      const index=current.sources.indexOf(primary);
      const matches=positionMatches(preview);
      const suggested=suggestedPosition(matches);
      const pdf=primary.versions[0]?.pdf_url;
      const pages=[...new Set((source.evidence||[]).flatMap(e=>e.evidence||[])
        .map(e=>e?.physical_page||e?.page).filter(page=>Number.isInteger(page)&&page>0))].sort((a,b)=>a-b);
      const choices=matches.length?'':'请对照原件确认路线、桩号和左右侧。';
      host.innerHTML=`<details open><summary>单独核对这处边坡并入库</summary>
        <div class="case-identity-heading"><strong>核对位置</strong><span class="small">${esc(choices)}</span></div>
        <dl class="case-position">${keys.map(key=>`<div><dt>${esc(fields[key])}</dt><dd>${key==='side'&&source.side_conflict?'原文矛盾':missing.includes(key)?'待核对':esc(key.endsWith('_m')?station(attrs[key]):attrs[key])}</dd></div>`).join('')}</dl>
        ${warnings.map(w=>`<p class="identity-conflict">${esc(w)}</p>`).join('')}
        ${sideEvidenceHTML(source,pdf)}
        ${pdf&&pages.length?`<p class="case-pages">位置依据 ${pages.map(page=>`<a target="_blank" rel="noopener" href="${esc(pdf)}#page=${page}">第 ${page} 页 ↗</a>`).join(' ')}</p>`:''}
        ${positionList(matches)}
        <div class="action-row">
          ${suggested?`<button class="button" data-bind="${index}" data-choice="${esc(suggested.slope_id)}">核对已有档案 · ${esc(suggested.name)}</button>`:''}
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
  const sharedKinds=new Set(['document','report','project','project_info','route','route_segment','road_segment','common','document_info','项目','报告','报告公共信息','路段','路线','文档']);
  const kindNames={rock_mass:'岩体',dangerous_rock:'危岩体',unstable_rock:'危岩体',hazard_rock:'危岩体',rock_block:'岩块',
    structural_plane:'结构面',discontinuity:'结构面',joint:'节理',joint_plane:'节理面',bedding_plane:'岩层面',
    survey_point:'测量点',control_point:'控制点',survey_control_point:'测量控制点',monitoring_point:'监测点',
    slope_part:'边坡部位',facility:'设施',retaining_wall:'挡墙',protection:'防护工程',geological_layer:'地层'};
  const objectKind=s=>String(s?.versions?.[0]?.object?.kind||'').trim().toLowerCase().replace(/[\s-]+/g,'_');
  function kindTitle(s){
    const kind=objectKind(s);
    return Object.hasOwn(kindNames,kind)?kindNames[kind]:/[\u4e00-\u9fff]/.test(kind)?kind:'其他关联对象';
  }
  function noWorksites(sources){
    const objects=sources.filter(s=>s.versions[0]?.object?.key!=='__document__');
    if(!objects.length)return '已保存原件，暂无可按工点核对的识别对象。可查看原件或识别任务。';
    const other=objects.filter(s=>!sharedKinds.has(objectKind(s))).length;
    if(!other)return `仅有 ${objects.length} 个报告或路段公共信息对象，没有单独列出的边坡工点。可展开下方公共信息核对原文。`;
    return `有 ${other} 个对象暂未分到具体工点。请展开下方对象核对原文和归属，确认后再关联档案。`;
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
    const progress=cases.length?`<strong>${cases.length} 个识别项</strong><span>已关联 ${dossiers} 处档案${linked<cases.length?' · 待关联 '+(cases.length-linked)+' 项':''} · 已入库 ${doc.adopted_fields||0} 项属性</span>`:'<strong>暂无独立工点</strong>';
    let html=`<div class="document-progress">${progress}<button data-delete-source="${esc(doc.id)}" class="library-text-action">删除这份资料…</button></div>`;
    if(cases.length)html+=`<div class="action-row"><a class="button" href="${esc(documentBatchLink(doc.id,c.id))}">${sheetAction(cases.length,linked)}</a></div>`;
    if(c){
      html+=`<nav class="case-navigation" aria-label="逐项查看识别结果"><button data-case="${esc(cases[position-1]?.id||'')}" ${position===0?'disabled':''}>← 上一项</button><label>第 ${position+1} / ${cases.length} 项<select aria-label="选择识别到的边坡" id="caseSelect">${cases.map((item,i)=>`<option value="${esc(item.id)}" ${item.id===c.id?'selected':''}>${i+1}. ${esc(item.label)} · ${esc(caseState(item))}</option>`).join('')}</select></label><button data-case="${esc(cases[position+1]?.id||'')}" ${position===cases.length-1?'disabled':''}>下一项 →</button></nav><div class="case-status"><span>${esc(caseState(c))}</span>${c.slope_id?`${dossierLink(c.slope_id,doc.id,c.id)}${fieldLink(c.slope_id)}`:''}</div>`;
      const primary=members.find(s=>s.id===c.id);
      if(primary&&!primary.slope_id)html+='<section id="caseIdentity" class="case-identity"><p>正在核对位置和相似档案…</p></section>';
      html+=figureDirectory(version,c);
      if(primary)html+=sourceHTML(primary,true);
      const related=new Map();
      for(const s of members.filter(s=>s.id!==c.id)){const kind=kindTitle(s);if(!related.has(kind))related.set(kind,[]);related.get(kind).push(s);}
      html+=[...related].map(([kind,items])=>`<details class="related-objects"><summary>${esc(kind)}（${items.length}）</summary>${items.map(s=>sourceHTML(s)).join('')}</details>`).join('');
    }else html+='<p class="library-warning" data-no-worksites>'+noWorksites(common)+'</p>'+figureDirectory(version);
    if(common.length)html+=`<details class="document-common"><summary>报告公共信息及其他对象（${common.length}）</summary>${common.map(s=>`<details><summary>${esc(s.label)}</summary>${sourceHTML(s)}</details>`).join('')}</details>`;
    return html;
  }
  function renderDetail(){
    evidence=[];const slope=current.slope,identity=current.identity;
    const doc=current.document;const recognitionStates={partial:'部分完成',completed:'已完成',failed:'失败',interrupted:'已中断',cancelled:'已停止'};
    let html=`<header class="library-detail-heading"><h2>${esc(slope?.name||doc?.name||current.sources[0]?.label||'识别资料')}</h2><span class="library-badge">${esc(slope?(statusNames[slope.identity_status]||'边坡信息待确认'):'识别资料')}</span></header>`;
    if(doc)html+=`<p class="small">识别执行：${esc(recognitionStates[doc.recognition_status]||doc.recognition_status||'未记录')} · ${doc.facts} 条识别值</p>`;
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
    if(doc)for(const link of $('counts').querySelectorAll('[data-batch-document]')){
      if(link.dataset.batchDocument===doc.id)link.href=documentBatchLink(doc.id,activeCase);
    }
    if(doc&&$('caseIdentity'))previewCase(current.sources.find(s=>s.id===activeCase));
    if(slope&&window.SlopeKGAttributes)window.SlopeKGAttributes.mount($('detail').querySelector('[data-attribute-panel]'),slope,batchLink).then(()=>{if(location.hash==='#attributes'&&current?.slope?.id===slope.id)$('attributes')?.scrollIntoView({block:'start'});});
  }
  const viewsKey='slopekg.library.documents.v1';
  const views=new Map();
  try{
    const saved=JSON.parse(sessionStorage.getItem(viewsKey)||'[]');
    if(Array.isArray(saved))for(const row of saved.slice(-24)){
      if(typeof row?.id==='string'&&typeof row.item==='string')views.set(row.id,row);
    }
  }catch(_){/* Switching in this page still works when storage is disabled. */}
  function rememberDocument(){
    const id=current?.document?.id;
    if(!id||id!==selection||!activeCase||!$('caseSelect'))return;
    const panel=$('detail'),scroll=document.scrollingElement||document.documentElement;
    const open=[...panel.querySelectorAll('details.related-objects,details.document-common')].flatMap((el,i)=>el.open?[i]:[]);
    views.delete(id);
    views.set(id,{id,item:activeCase,y:scroll.scrollTop,list:document.querySelector('.library-list').scrollTop,open});
    if(views.size>24)views.delete(views.keys().next().value);
    try{sessionStorage.setItem(viewsKey,JSON.stringify([...views.values()]));}catch(_){}
  }
  function restoreDocument(row){
    if(!row||row.item!==activeCase)return;
    const sections=$('detail').querySelectorAll('details.related-objects,details.document-common');
    if(Array.isArray(row.open))for(const i of row.open)if(Number.isInteger(i)&&sections[i])sections[i].open=true;
    if(Number.isFinite(row.list))document.querySelector('.library-list').scrollTop=row.list;
    if(Number.isFinite(row.y))(document.scrollingElement||document.documentElement).scrollTop=row.y;
  }
  window.addEventListener('pagehide',rememberDocument);
  async function select(id,isBinding=false,isDocument=false){
    rememberDocument();
    const saved=isDocument&&views.get(id);
    const requested=isDocument&&!selection&&q.get('case');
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
      if(isDocument)activeCase=requested||saved?.item||'';
      renderDetail();
      if(isDocument){
        restoreDocument(saved);
        if(activeCase)p.set('case',activeCase);else p.delete('case');
        if(id!==q.get('snapshot_id'))p.delete('document');
      }else if(!q.get('snapshot'))p.delete('case');
      history.replaceState(null,'','?'+p+location.hash);
    }catch(e){if(n===generation)$('detail').textContent=e.message;}
  }
  function creating(){
    return Boolean(binding&&!binding.slope_id&&binding.versions[0]?.id&&$('bindTarget').value==='__new');
  }
  function merging(){
    const target=$('bindTarget').value;
    return Boolean(binding&&!binding.slope_id&&target&&!target.startsWith('__'));
  }
  function targetSummary(){
    const target=$('bindTarget').value,newIdentity=target==='__new',release=target==='__unassigned';
    $('identityMatches').querySelectorAll('[data-target]').forEach(b=>b.setAttribute('aria-current',String(b.dataset.target===target)));
    $('newIdentityFields').hidden=!newIdentity;$('conflictControls').hidden=true;$('identityDifferences').innerHTML='';
    const candidate=identityPreview?.candidates.find(c=>c.slope_id===target);
    if(candidate){
      const {status,conflicts}=comparePosition(identityPreview.source,candidate);
      $('identityDifferences').innerHTML=`<div class="identity-box"><strong><span data-position="${status}">${status}</span> · ${esc(candidate.name)}</strong>${attributesHTML(candidate.attributes,true)}${$('identityMatches').querySelector('[aria-current="true"]')?'':`<p>${esc(candidate.reasons.join('；')||'没有足够的自动匹配依据，请对照原页核对。')}</p>`}${conflicts.length?`<p class="library-warning">${esc(conflicts.join('；'))}</p>`:''}<details><summary>档案内部编号</summary>${esc(candidate.slope_id)}</details></div>`;
      $('conflictControls').hidden=!conflicts.length;
    }else if(newIdentity){
      const attrs=readAttributes('new'),source=identityPreview?.source,conflicts=[...(source?.conflicts||[])];
      for(const k of ['namespace','route_code','side'])if(attrs[k]&&source?.attributes[k]&&attrs[k].replace(/\s/g,'').toUpperCase()!==String(source.attributes[k]).replace(/\s/g,'').toUpperCase())conflicts.push(fields[k]+'与来源不同');
      if(attrs.start_station_m!==undefined&&attrs.end_station_m!==undefined&&source?.attributes.start_station_m!==undefined&&source?.attributes.end_station_m!==undefined&&Math.max(Number(attrs.start_station_m),Number(source.attributes.start_station_m))>Math.min(Number(attrs.end_station_m),Number(source.attributes.end_station_m)))conflicts.push('桩号范围与来源不重合');
      $('conflictControls').hidden=!conflicts.length;
      if(conflicts.length)$('identityDifferences').innerHTML=`<p class="library-warning">${esc(conflicts.join('；'))}</p>`;
    }else if(release)$('identityDifferences').textContent='本处将标为待建档，识别内容仍保留。';
    window.SlopeMerge?.layout(merging()||creating(),creating());
    $('saveBinding').disabled=bindingSaving||!identityPreview||!target||(!newIdentity&&!release&&!candidate);
  }
  function configureRelated(result,initial=false){
    const control=$('includeRelated'),label=control.closest('label');
    const others=result.related.filter(s=>s.id!==binding.id).map(row=>current.sources.find(s=>s.id===row.id));
    const group=current.document?.slope_groups?.find(c=>c.member_ids.includes(binding.id));
    const outside=others.some(s=>!s || (current.document&&!group?.member_ids.includes(s.id)));
    const allowed=others.length>0&&!outside;
    control.checked=allowed&&(initial||control.checked);control.disabled=!allowed;
    label.hidden=!others.length;
    const count=items=>{
      const facts=items.map(item=>item?.versions?.[0]?.object?.facts);
      return facts.every(Array.isArray)?facts.reduce((n,rows)=>n+rows.length,0)+' 条识别值':'识别值数量待核对';
    };
    $('bindSource').textContent=`当前对象 · ${binding.label} · ${count([binding])}`;
    $('relatedLabel').textContent=outside?'同组还有其他边坡或归属未核实的对象，本次只处理当前对象。':
      `一并处理 ${others.length} 个相关对象（共 ${count(others)}）`;
    $('relatedDetails').hidden=!allowed;
    $('relatedItems').innerHTML=allowed?others.map(s=>`<li>${esc(s.label)} · ${count([s])}</li>`).join(''):'';
    function impact(){
      const rows=control.checked?[binding,...others]:[binding];
      const action=$('bindTarget').value==='__unassigned'?'取消关联':'核对归属';
      const scope=allowed?(control.checked?'取消勾选后只处理当前对象。':'其余对象维持原归属。'):'';
      $('relatedImpact').textContent=`本次${action}涉及 ${rows.length} 个对象，合计 ${count(rows)}。${scope}识别值不会自动写入档案属性。${creating()?'下一步核对属性，确认后一次保存。':merging()?'下一步对照，确认合并后才写入选中的属性。':''}`;
    }
    control.onchange=()=>{$('confirm').checked=false;impact();};
    impact();
  }
  async function loadPreview(initial=false){
    const n=++previewGeneration;identityPreview=null;$('saveBinding').disabled=true;
    try{
      const target=$('bindTarget').value,params=new URLSearchParams({binding_id:binding.id});if(target&&!target.startsWith('__'))params.set('slope_id',target);
      const result=await getJson('/api/slope-library/identity?'+params);if(n!==previewGeneration)return;
      if(result.binding.id&&result.binding.id!==binding.id)throw Error('读取的资料与当前边坡不一致，请关闭后重试。');
      if(binding.revision!==undefined&&result.binding.revision!==binding.revision)throw Error('这份资料的归属已变化，请刷新后重新核对。');
      const selected=result.candidates.find(c=>c.slope_id===target);
      if(initial&&selected&&comparePosition(result.source,selected).status==='有冲突')$('bindTarget').value='';
      $('distinctFields').open=result.candidates.some(c=>c.rank>=70&&!c.conflicts?.length);
      configureRelated(result,initial);
      identityPreview=result;$('bindError').textContent='';targetSummary();
      return result;
    }catch(e){if(n===previewGeneration)$('bindError').textContent=e.message;}
  }
  function slopeOptions(){
    const counts=new Map();
    const labels=allSlopes.map(s=>{
      const label=[s.name,s.identity?.attributes?.external_id].filter(Boolean).join(' · ');
      counts.set(label,(counts.get(label)||0)+1);
      return label;
    });
    return allSlopes.map(({id},i)=>{
      const label=labels[i];
      const text=!label?id:counts.get(label)>1?label+' · '+id:label;
      return `<option value="${esc(id)}">${esc(text)}</option>`;
    }).join('');
  }
  async function openBinding(index,choice){
    window.SlopeMerge?.reset();$('bindPosition').inert=false;
    binding=current.sources[index];identityPreview=null;$('bindSource').textContent='来源对象：'+binding.label;
    $('bindTarget').innerHTML='<option value="">请选择已有边坡或确认新建</option>'+slopeOptions()+'<option value="__new">新建边坡</option>'+(binding.slope_id?'<option value="__unassigned">取消关联</option>':'');
    $('bindTarget').value=binding.slope_id||'';$('newName').value=binding.label;$('confirm').checked=false;$('includeRelated').checked=false;$('reason').value='';$('bindError').textContent='';$('conflictConfirmed').checked=false;$('conflictReason').value='';$('distinctConfirmed').checked=false;$('distinctReason').value='';$('identitySource').textContent='正在查找对应边坡…';$('identityMatches').innerHTML='';identityInputs('newIdentityInputs','new');targetSummary();$('bindDialog').showModal();
    if(choice==='__new')$('bindTarget').value=choice;
    $('bindTarget').disabled=true;$('includeRelated').closest('label').hidden=true;
    $('relatedDetails').hidden=true;$('relatedDetails').open=false;$('relatedImpact').textContent='';
    const result=await loadPreview(true);
    if(!result||!$('bindDialog').open)return;
    $('bindTarget').disabled=false;
    const source=identityPreview.source;identityInputs('newIdentityInputs','new',source.attributes);
    const original=binding.versions[0];
    const display=source.side_conflict?{...source.attributes,side:'原文矛盾，待核对'}:source.attributes;
    $('identitySource').innerHTML=`<strong>从资料中提取的边坡信息</strong>${attributesHTML(display,true)}${sideEvidenceHTML(source,original?.pdf_url)}${source.alternatives?.length?`<p class="small">其他桩号（保留原文，不混填）：${source.alternatives.map(a=>esc(a.label+'：'+a.value)).join('；')}</p>`:''}<details><summary>自动填充依据</summary>${(source.evidence||[]).map(e=>`<p>${esc(fields[e.field]||e.field)}：${esc(e.value)} ${(e.evidence||[]).map(p=>esc(p.physical_page?'第 '+p.physical_page+' 页：'+(p.quote||''):p.quote||'对象名称')).join('；')}</p>`).join('')||'<p>没有可自动填充的明确依据。</p>'}</details>${source.conflicts.length?`<p class="library-warning">${esc(source.conflicts.join('；'))}</p>`:''}${original?`<a target="_blank" rel="noopener" href="${esc(original.pdf_url)}">打开来源原件 ↗</a>`:''}<p class="small">请对照原文选择对应边坡。</p>`;
    const matches=positionMatches(result);
    let notice='';
    if(choice&&choice!=='__new'){
      // The list may have changed since the shortcut was rendered.
      $('bindTarget').value=suggestedPosition(matches)?.slope_id===choice?choice:'';
      if($('bindTarget').value!==choice){
        notice='<p class="library-warning" role="status">档案匹配结果已变化，请核对后重新选择。</p>';
      }
    }
    $('identityMatches').hidden=!matches.length&&!notice;
    $('identityMatches').innerHTML=notice+positionList(matches,true);
    targetSummary();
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
    if(!$('conflictControls').hidden&&(!$('conflictConfirmed').checked||!$('conflictReason').value.trim())){
      $('bindError').textContent='请核对原页差异，勾选确认并填写冲突处理依据。';return;
    }
    const sourceDocument=current.document,target=$('bindTarget').value,candidate=identityPreview.candidates.find(c=>c.slope_id===target);
    const body={operation:'bind',snapshot_id:binding.versions[0]?.id,binding_id:binding.id,revision:identityPreview.binding.revision,slope_id:target.startsWith('__')?'':target,release:target==='__unassigned',target_revision:candidate?.revision,name:$('newName').value,identity:readAttributes('new'),actor:$('actor').value,reason:$('reason').value,confirmed:$('confirm').checked,include_related:!$('includeRelated').disabled&&$('includeRelated').checked,related_revisions:Object.fromEntries(identityPreview.related.map(s=>[s.id,s.revision])),conflict_confirmed:$('conflictConfirmed').checked,conflict_reason:$('conflictReason').value,distinct_confirmed:$('distinctConfirmed').checked,distinct_reason:$('distinctReason').value};
    const merge=merging()||creating();
    if(creating())body.create=true;
    if(merge&&!window.SlopeMerge){$('bindError').textContent='属性核对组件未加载，请刷新后重试。';return;}
    if(merge&&window.SlopeMerge.step!==3)return window.SlopeMerge.advance(body,attrs=>attributesHTML(attrs,true));
    bindingSaving=true;$('saveBinding').disabled=true;$('cancel').disabled=true;$('bindTarget').disabled=true;$('mergeBack').disabled=true;
    try{
      const result=await requestJson(merge?'/api/slope-library/merge':'/api/slope-library',{method:'POST',body:merge?window.SlopeMerge.payload(body):body});
      const targetId=result.slope?.id;
      $('bindDialog').close();
      try{
        await refresh();
        if(sourceDocument){$('filter').value='documents';await select(sourceDocument.id,false,true);}
        else if(targetId){$('filter').value='all';await select(targetId);}
        else{$('filter').value='documents';await select(binding.id,true);}
        const counts=result.counts;
        note(result.created?'已新建'+result.slope.name+'，'+(counts.add?'采用 '+counts.add+' 项属性。':'仅关联原文，未采用属性。'):counts?'已关联到'+result.slope.name+'。新增 '+(counts.add||0)+' 项，追加依据 '+(counts.support||0)+' 项，改用新值 '+(counts.replace||0)+' 项，分别保留 '+(counts.separate||0)+' 项。':targetId?'已关联到'+(result.slope.name||'边坡档案')+'。':'已取消关联，识别资料仍保留。');
        $('detail').querySelector('.case-status,.identity-title')?.scrollIntoView?.({block:'nearest'});
      }catch(err){note('已保存，列表刷新失败，请刷新后查看。'+err.message);}
    }catch(err){$('bindError').textContent=err.message+(merge&&/重新对照|已变化|已有更新/.test(err.message)?' 请关闭弹窗后重新打开核对。':'');}
    finally{bindingSaving=false;$('mergeBack').disabled=false;$('cancel').disabled=false;$('bindTarget').disabled=false;targetSummary();}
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

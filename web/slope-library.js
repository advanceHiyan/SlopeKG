(function () {
  'use strict';
  const {getJson,requestJson,escapeHtml:esc}=window.SlopeKGApi;
  const $=id=>document.getElementById(id);
  const api='/api/slope-library';
  const params=values=>new URLSearchParams(values).toString();
  const query=new URLSearchParams(location.search);
  let graphOpen=false;
  const originalSlope=query.get('slope_id');
  const sourceId=query.get('snapshot_id') || query.get('snapshot') ||
    (query.get('record_kind')==='source' && query.get('record_id'));
  const runId=!sourceId && query.get('run');
  const documentId=query.get('document_id') || query.get('document');
  const archivedRun=window.SlopeKGNav?.archivedResult?.(query.get('route'),runId,documentId);
  const recognitionLabels={partial:'识别部分完成',interrupted:'识别已中断',failed:'识别失败',cancelled:'识别已停止'};
  const fields={route_code:'路线编号',side:'左右侧',start_station_m:'起点桩号',end_station_m:'终点桩号',
    station_system:'里程体系',namespace:'编号所属单位或项目',external_id:'边坡编号'};
  const join=values=>values.filter(Boolean).join(' · ');
  const views=new Map();
  let catalog={slopes:[],snapshots:[]},current,selected,profile;
  let listRequest=0,detailRequest=0,identityBusy=false;
  function message(text='',failed=false) {
    $('message').textContent=text;$('message').classList.toggle('library-warning',failed);
  }
  function station(value) {
    if (value==null || value==='') return '';
    const m=/^(\d+)(\.\d+)?$/.exec(String(value));
    if (!m) return String(value);
    const digits=m[1].padStart(4,'0');
    return `K${digits.slice(0,-3).replace(/^0+(?=\d)/,'')}+${digits.slice(-3)}${m[2] || ''}`;
  }
  function meters(text) {
    const m=/^K(\d+)\+(\d{1,3})(\.\d+)?$/i.exec(text);
    return m ? (m[1]+m[2].padStart(3,'0')).replace(/^0+(?=\d)/,'')+(m[3] || '') : text;
  }
  const locationText=attrs=>join([attrs.route_code,[station(attrs.start_station_m),station(attrs.end_station_m)].filter(Boolean).join('～'),attrs.side]);
  function local(value) {
    if (!value) return '';
    try {if (new URL(value,location.href).origin===location.origin) return value;} catch {}
    return '';
  }
  function link(page,values) {return './'+page+'.html?'+params(values);}
  function dossierURL(id) {
    return link('slope-library',{slope_id:id});
  }
  function supplementURL(id) {
    return link('pdf-ingestion',{new:'1',slope_id:id});
  }
  function reviewURL(values) {
    const url=link('slope-review',values);
    const withReturn=window.SlopeKGNav?.withReturn?.(url);
    return withReturn && withReturn!=='#' ? withReturn : url;
  }
  function setAddress(kind,id,hash='') {
    const q=new URLSearchParams();
    if (kind==='slope' && id) {
      q.set('slope_id',id);
      if(id===originalSlope && hash==='#attributes' && query.get('record'))q.set('record',query.get('record'));
      if (runId && !$('fromRun').hidden && id===originalSlope) {
        q.set('run',runId);
        q.set('route',query.get('route') || 'agent');
        if (documentId) q.set('document_id',documentId);
      }
    }
    if (kind==='document' && id) {
      q.set('snapshot_id',id);
      if (views.has(id)) q.set('case',views.get(id));
    }
    if (window.SlopeKGNav?.returnTo) q.set('return_to',window.SlopeKGNav.returnTo);
    history.replaceState(null,'',location.pathname+(q.size?'?'+q:'')+hash);
  }
  function renderList() {
    const docs=$('filter').value==='documents';
    $('search').placeholder=docs?'搜索文件名或边坡':'搜索边坡、路线或桩号';
    const term=$('search').value.trim().toLowerCase();
    $('counts').textContent=`${catalog.slopes.length} 处边坡 · ${catalog.snapshots.length} 份资料`;
    const all=docs?catalog.snapshots:catalog.slopes;
    const rows=all.filter(row=>{
      const attrs=row.identity?.attributes || {};
      const labels=docs?(row.slopes || []).map(s=>s.name):[locationText(attrs),attrs.external_id,attrs.namespace];
      return [row.name,...labels].join(' ').toLowerCase().includes(term);
    });
    $('rows').innerHTML=rows.map(row=>{
      const subtitle=docs ? join([recognitionLabels[row.recognition_status],`${row.slopes?.length || 0} 处档案`,`${row.adopted_fields || 0} 项采用`]) :
        locationText(row.identity?.attributes || {}) || '位置未填';
      return `<button type="button" class="library-row" data-id="${esc(row.id)}" data-kind="${docs?'document':'slope'}"
        aria-current="${row.id===selected?.id}"><strong>${esc(row.name)}</strong><small>${esc(subtitle)}</small></button>`;
    }).join('') || `<p class="muted">${term?'暂无匹配结果。':docs?'暂无归档资料。':'暂无边坡档案。'}</p>`;
    const remove=$('deleteVisibleSlopes');
    remove.closest('details').hidden=docs || !rows.length;
    remove.disabled=docs || !rows.length;
    remove.textContent=`批量删除当前列表中的 ${rows.length} 处边坡…`;
    remove.onclick=()=>window.SlopeKGDeletion.open({kind:'slope_batch',id:JSON.stringify(rows.map(r=>r.id).sort())});
  }
  async function refresh() {
    const seq=++listRequest;
    const view=await getJson(api);
    if (seq!==listRequest) return false;
    catalog=view;
    $('filter').disabled=$('search').disabled=false;
    renderList();
    return true;
  }
  const display=(attrs,code)=>code.endsWith('_m') ? (attrs[code.slice(0,-1)+'raw'] || station(attrs[code])) : attrs[code];
  function identityHTML(identity) {
    if (!identity) return '<p class="library-warning">无法读取身份信息，请重新打开这处档案。</p>';
    const attrs=identity.attributes || {};
    const history=(identity.history || []).map(event=>{
      const changes=Object.entries(event.changes).map(([code,change])=>{
        const title=code==='name'?'边坡名称':fields[code]||({label:'局部对象',parent_id:'上级对象',
          start_station_raw:'起点原文',end_station_raw:'终点原文'})[code]||'身份记录';
        const value=v=>v==null?'未填':display({[code]:v},code);
        return `${title}　${value(change.before)} → ${value(change.after)}`;
      });
      return `<article><strong>${esc(event.actor)}</strong> · ${esc(new Date(event.at).toLocaleString('zh-CN'))}
        <p>${esc(join([event.subject_label,event.reason]))}</p>${changes.map(c=>`<p>${esc(c)}</p>`).join('')}</article>`;
    }).join('');
    return `<dl class="identity-grid">${Object.entries(fields).map(([code,title])=>
      `<div><dt>${title}</dt><dd>${esc(display(attrs,code) || '未填')}</dd></div>`).join('')}</dl>
      ${history?`<details class="identity-history"><summary>身份修改记录</summary>${history}</details>`:''}`;
  }
  function dossier(data) {
    const {slope,identity,sources}=data;
    const files=new Map();
    for (const source of sources) {
      const file=source.snapshot;
      if (file) files.set(file.id,file);
    }
    return `<header class="library-detail-heading"><h2>${esc(slope.name)}</h2></header>
      <section id="identity" class="identity-box">
        <div class="library-actions"><strong>边坡信息</strong><div class="action-row">
          <button type="button" class="button secondary" id="toggleGraph" aria-controls="dossierGraph" aria-expanded="${graphOpen}">${graphOpen?'收起关系图谱':'关系图谱'}</button>
          <a class="button secondary" data-field-slope href="${esc(link('field',{slope_id:slope.id}))}">查边坡</a>
          <button type="button" class="button secondary" id="editIdentity"${identity?'':' disabled'}>编辑边坡信息</button></div>
        </div>${identityHTML(identity)}
      </section>
      <section class="kg-host" id="dossierGraph" aria-label="单坡关系图谱" hidden></section>
      ${files.size?`<details class="library-originals"><summary>原始资料（${files.size} 份）</summary>
        ${[...files].map(([id,file])=>`<p><a href="${esc(link('slope-library',{snapshot_id:id}))}">${esc(file.document)}</a>
          <a target="_blank" rel="noopener" href="${esc(local(file.pdf_url))}">打开原件 ↗</a></p>`).join('')}</details>`:''}
      <section id="attributes" data-attribute-panel></section>
      <details class="library-manage" id="archiveCorrection"><summary>纠正归属或撤回采用</summary>
        <p role="status"></p></details>
      <details class="library-manage"><summary>档案管理</summary><p>系统编号　${esc(slope.id)}</p>
        <button type="button" class="library-danger" data-remove-kind="slope" data-remove-id="${esc(slope.id)}">删除边坡…</button>
      </details>`;
  }
  function figures(file,active) {
    const list=file?.figures || [];
    if (!list.length) return '';
    const unclassified=f=>f.kind==='embedded_visual_unclassified' && (!f.slope_binding || f.slope_binding==='unconfirmed');
    const named=list.filter(f=>!unclassified(f)), others=list.filter(unclassified);
    const related=(active?.figure_indices || []).map(i=>list[i]).filter(f=>
      f?.caption && !unclassified(f) && (!f.slope_binding || f.slope_binding==='unconfirmed'));
    function links(rows) {
      return '<div class="figure-links">'+rows.map(f=>{
        const title=f.caption || (f.bookmark?'PDF 书签「'+f.bookmark+'」':f.kind==='drawing'?'图纸':'图片');
        const original=local(file.pdf_url) && Number.isInteger(f.page) && f.page>0 ?
          ` · <a target="_blank" rel="noopener" href="${esc(file.pdf_url)}#page=${f.page}">查看原页 ↗</a>`:'';
        return `<div><a target="_blank" rel="noopener" href="${esc(local(f.image_url))}">第 ${esc(f.page)} 页 · ${esc(title)}</a>${original}</div>`;
      }).join('')+'</div>';
    }
    const associated=related.length?`<details data-case-figures><summary>图题与本处桩号相符（${related.length} 项，归属待核对）</summary>${links(related)}</details>`:'';
    const extra=others.length?`<details data-embedded-figures><summary>未分类的内嵌区域（${others.length} 项，可能含重复或碎片）</summary>${links(others)}</details>`:'';
    return associated+`<details data-figure-catalog><summary>全文图片目录（${named.length?named.length+' 项':'仅有未分类区域'}）</summary>${links(named)}${extra}</details>`;
  }
  function originalValues(rows, title) {
    if (!rows.length) return '';
    const format=value=>Array.isArray(value)?value.map(format).join('、'):
      typeof value==='boolean'?(value?'是':'否'):value && typeof value==='object'?JSON.stringify(value):String(value??'');
    return `<details class="source-values"${rows.length<10?' open':''}>
      <summary>${title}（${rows.length} 条）</summary>
      <p class="small">以下为这份资料的原始记录，打开「核对入库」可查看拟填值、差异和未填原因。</p>
      <dl>${rows.map(({owner,fact})=>{
        const raw=fact.raw || {};
        const label=fact.field_label || raw.field || '原文';
        const body=format(raw.value);
        const refs=Array.from(new Set((fact.evidence || []).map(ref=>ref.physical_page || ref.page)));
        const note=window.SlopeKGApi.compactScope([owner,raw.scope,raw.mode,raw.condition,raw.time,raw.item_key],[],raw.condition);
        const spelling=window.SlopeKGApi.cellWording(raw.value,raw.condition,fact.evidence);
        return `<div><dt>${esc(label)}${note?`<small>${esc(note)}</small>`:''}</dt><dd>${esc(body || '原文未给值')}${body && raw.unit && !body.endsWith(raw.unit)?' '+esc(raw.unit):''}
          ${spelling?`<small>${esc(spelling)}</small>`:''}
          ${refs.map(p=>{
            const ref=fact.evidence.find(e=>(e.physical_page || e.page)===p);
            const url=local(ref.image_url);
            return Number.isInteger(p) && p>0 && url?`<button type="button" class="text-link" data-page="${p}" data-image="${esc(url)}">原页 ${p}</button>`:'';
          }).join(' ')}</dd></div>`;
      }).join('')}</dl></details>`;
  }
  function sourceHTML(data) {
    const {document:doc,sources}=data;
    const file=sources[0]?.snapshot;
    const pdf=local(file?.pdf_url) || (doc.source_hash?api+'/source?'+params({source:doc.source_hash}):'');
    const sites=doc.slope_groups || [];
    const active=sites.find(c=>c.id===views.get(doc.id)) || sites[0];
    const activeIndex=sites.indexOf(active);
    const members=new Set(active?.member_ids || []);
    const pages=new Map(), values=[], common=[];
    const assigned=new Set(sites.flatMap(s=>[s.id,...(s.member_ids || [])]));
    for (const source of sources) {
      const rows=(source.snapshot?.object?.facts || []).filter(f=>f.raw).map(fact=>({owner:source.label===active?.label?'':source.label,fact}));
      if (active && !assigned.has(source.id)) common.push(...rows);
      if (active && active.id!==source.id && !members.has(source.id)) continue;
      values.push(...rows);
      for (const fact of source.snapshot?.object?.facts || []) {
        for (const ref of fact.evidence || []) {
          const p=ref.physical_page || ref.page;
          if (Number.isInteger(p) && p>0 && local(ref.image_url)) pages.set(p,ref.image_url);
        }
      }
    }
    const task=doc.task_available!==false && doc.route==='agent' && doc.run_id ? link('pdf-ingestion',{run:doc.run_id,tab:'results',stage:'facts'}) : '';
    const detail=[recognitionLabels[doc.recognition_status],doc.selected_pages?.length && `已选 ${doc.selected_pages.length} 页`,
      sites.length && `${sites.length} 处边坡`, `${doc.adopted_fields || 0} 项已采用`].filter(Boolean).join(' · ');
    const go=(index,title)=>sites[index] ? `<button type="button" data-case="${esc(sites[index].id)}" class="button secondary">${title}</button>` :
      `<button type="button" class="button secondary" disabled>${title}</button>`;
    const visit=active?.slope_id?`<a class="button secondary" data-dossier href="${esc(dossierURL(active.slope_id))}">打开边坡档案</a>`:'';
    return `<header class="library-detail-heading">
      <h2>${esc(doc.name)}</h2>
      ${doc.can_review===false ? '<span>请用原 PDF 重新识别后核对入库</span>' :
        `<a class="button" data-review href="${esc(reviewURL({snapshot_id:doc.id}))}">核对入库 →</a>`}
      </header><p class="muted">${esc(detail)}</p>
      <div class="action-row">
        ${pdf?`<a class="button secondary" target="_blank" rel="noopener" data-pdf href="${esc(pdf)}">打开原件 ↗</a>`:''}
        ${task?`<a href="${esc(task)}" target="_blank" rel="noopener">查看识别任务 ↗</a>`:''}
      </div>
      ${active?`<section class="source-site">
        <div class="library-actions"><strong>资料里的边坡</strong>${visit}</div>
        <div class="site-select">${go(activeIndex-1,'上一处')}<select id="caseSelect" aria-label="查看资料中的边坡">
          ${sites.map((site,i)=>`<option value="${esc(site.id)}"${site.id===active.id?' selected':''}>${i+1} · ${esc(site.label)}</option>`).join('')}
        </select>${go(activeIndex+1,'下一处')}</div>
        ${active.slope_id?`<p class="small">采用 ${esc(active.adopted_fields || 0)} 项</p>`:'<p class="small">尚无对应的边坡档案。</p>'}
      </section>`:''}
      <section class="source-pages">
        ${originalValues(values,active?'本处原始识别值':'原始识别值')}
        ${originalValues(common,'公共及未归属资料')}
        ${pages.size?`<details><summary>${active?'本处':'资料'}原页（${pages.size} 页）</summary>
          <div class="page-links">${[...pages].sort(([a],[b])=>a-b).map(([p,url])=>
            `<button class="button secondary" data-page="${p}" data-image="${esc(url)}" type="button">第 ${p} 页</button>`).join('')}</div>
        </details>`:''}
        ${figures(file,active)}
      </section>
      <details class="library-manage"><summary>资料管理</summary>
        <button type="button" class="library-danger" data-remove-kind="source" data-remove-id="${esc(doc.id)}">删除这份资料…</button>
      </details>`;
  }
  async function corrections(data) {
    const box=$('archiveCorrection'), status=box.querySelector('[role=status]');
    if (box.dataset.ready) return;
    box.dataset.ready='loading';
    status.textContent='正在核对档案值和来源…';
    const id=data.slope.id;
    let view;
    try {
      view=await getJson(api+'/attributes?'+params({slope_id:id}));
    } catch (error) {
      delete box.dataset.ready;
      status.textContent=error.message+' 收起后重新打开可重试。';
      return;
    }
    if (!box.isConnected || current!==data || view.slope_id!==id) return;
    box.dataset.ready='yes';
    const subjects=view.subjects||[], values=view.adopted_records||[];
    const subjectName=entry=>subjects.find(s=>s.id===entry)?.label||'直接属于边坡';
    const sourceName=s=>s.document||s.basis||s.original_description||'现场记录';
    const namedSubject=s=>join([s.parent_id&&subjectName(s.parent_id),s.label]);
    const valueText=r=>{
      const scope=r.fact_scope||{}, condition=scope.scenario?.raw;
      const subject=subjects.find(s=>s.id===r.subject_id);
      const context=window.SlopeKGApi.compactScope([subject?.display_path||subject?.label||r.item_key,
        scope.topic,scope.mode,scope.calculation_unit,condition,scope.observation_time?.raw],[],condition);
      const value=Array.isArray(r.raw_value)?r.raw_value.map((item,i)=>item?.filename ||
        r.source?.verified_assets?.[i]?.caption || (typeof item==='object'?'图件 '+(i+1):item)).join('、'):String(r.raw_value);
      return join([r.field_label,context,value+(r.unit||'')]);
    };
    const roots=data.sources.filter(s=>s.id===s.group_id);
    const withdrawn=(view.records||[]).filter(r=>r.status==='withdrawn');
    const panel=document.createElement('div');
    box.append(panel);
    const actions=[
      ['update_subject','更正局部对象',subjects,namedSubject],
      ['withdraw','撤回一项采用值',values,valueText],
      ['release','解除资料工点关联',roots,s=>join([s.snapshot.document,s.label])]
    ].filter(a=>a[2].length);
    status.textContent=actions.length?'':'暂无可更正的对象、属性或资料。';
    panel.innerHTML=(withdrawn.length?`<details><summary>已撤回（${withdrawn.length}）</summary>
      ${withdrawn.map(r=>`<p>${esc(valueText(r))}<br>${esc(join([r.recorded_by,r.reason,sourceName(r.source)]))}</p>`).join('')}</details>`:'')+
      (actions.length?`<form>
       <div class="identity-grid"><label>操作<select name="operation">${actions.map(a=>`<option value="${a[0]}">${a[1]}</option>`).join('')}</select></label>
       <label>更正对象<select name="entry" required></select></label></div>
       <div data-editor></div><div data-impact></div>
       <div class="identity-grid"><label>核对人<input name="actor" required maxlength="100"></label>
       <label>更正依据<input name="reason" required maxlength="4000"></label></div>
       <label><input name="accepted" type="checkbox" required> 我已核对目标和影响，确认更正</label>
       <button class="button secondary" type="submit">保存更正</button></form>`:'');
    if (!actions.length) return;
    const form=panel.querySelector('form');
    const control=name=>form.elements.namedItem(name);
    const action=()=>actions.find(a=>a[0]===control('operation').value);
    const entry=()=>action()[2][control('entry').value];
    const editor=form.querySelector('[data-editor]'), impact=form.querySelector('[data-impact]');
    function showTarget(){
      const item=entry(), op=action()[0];
      control('accepted').checked=false;
      editor.replaceChildren();
      impact.textContent='';
      if (!item) return;
      if (op==='update_subject'){
        const bound=data.sources.some(s=>s.subject_id===item.id);
        const ids=new Set([item.id]);
        for(let i=0;i<subjects.length;i++)
          for(const s of subjects) if(ids.has(s.parent_id)) ids.add(s.id);
        editor.innerHTML=`<div class="identity-grid"><label>名称<input name="label" required maxlength="500" value="${esc(item.label)}"></label>
          <label>上级对象<select name="parent_id" ${bound?'disabled':''}><option value="">直接属于边坡</option>
          ${subjects.filter(s=>!ids.has(s.id)).map(s=>`<option value="${esc(s.id)}">${esc(namedSubject(s))}</option>`).join('')}
          </select></label></div>`;
        control('parent_id').value=item.parent_id||'';
        const refs=values.filter(r=>ids.has(r.subject_id));
        const sources=[...new Set(refs.map(r=>sourceName(r.source)))];
        impact.textContent=join([refs.length+' 项关联值',sources.join('、'),bound?'已连到原件，如需改归属请先解除错误关联。':
          '改变上级后，请核对相关属性的归属。']);
      }else if(op==='withdraw'){
        impact.textContent=join([valueText(item),sourceName(item.source),
          '撤回后不再作为档案当前值，原值、依据和修改记录保留。']);
      }else{
        const ids=new Set(data.sources.filter(s=>s.group_id===item.id).map(s=>s.id));
        const affected=values.filter(r=>[r.source,...(r.supporting_sources||[]),...(r.source.verified_assets||[])].some(s=>ids.has(s.binding_id)));
        impact.innerHTML=`<p>${esc(item.snapshot.document)} · ${esc(item.label)}，共 ${ids.size} 个来源对象，涉及 ${affected.length} 项。无其他有效依据的值将撤回，其他来源仍保留。原件和识别资料保留，可重新核对入库。</p>
        ${affected.map(r=>`<div>${esc(valueText(r))}</div>`).join('')}`;
      }
    }
    control('operation').onchange=()=>{
      const [, ,list,label]=action();
      control('entry').innerHTML='<option value="">请选择具体目标</option>'+
        list.map((item,i)=>`<option value="${i}">${esc(label(item))}</option>`).join('');
      showTarget();
    };
    control('operation').onchange();
    control('entry').onchange=showTarget;
    editor.oninput=()=>{control('accepted').checked=false;};
    form.onsubmit=async event=>{
      event.preventDefault();
      const item=entry();
      if(!item || form.inert || !form.reportValidity() || current!==data) return;
      const body={operation:action()[0],slope_id:id,version:view.version,actor:control('actor').value.trim(),
        reason:control('reason').value.trim(),confirmed:control('accepted').checked};
      if(body.operation==='update_subject') Object.assign(body,{subject_id:item.id,subject_revision:item.revision,
        label:control('label').value.trim(),parent_id:control('parent_id').value||null});
      if(body.operation==='withdraw') Object.assign(body,{record_id:item.record_id,record_revision:item.revision});
      if(body.operation==='release') body.binding_id=item.id;
      form.inert=true; status.textContent='正在保存更正…';
      try{
        await requestJson(api+'/attributes',{method:'POST',body});
      }catch(error){
        form.inert=false; status.textContent=error.message;
        return;
      }
      if(current===data){
        message('已保存更正。原始资料和修改记录仍可查。');
        await select('slope',id);
      }
      refresh().catch(e=>message('已保存，但列表刷新失败。'+e.message,true));
    };
  }
  function draw(hash='') {
    if (current.slope) {
      const {slope}=current;
      $('detail').innerHTML=dossier(current);
      const graph=$('dossierGraph'),toggle=$('toggleGraph');
      const renderGraph=()=>{
        toggle.setAttribute('aria-expanded',String(graphOpen));
        toggle.textContent=graphOpen?'收起关系图谱':'关系图谱';
        graph.hidden=!graphOpen;
        if(graphOpen)window.SlopeKGGraph.mount(graph,slope.id);
      };
      toggle.onclick=()=>{graphOpen=!graphOpen;renderGraph();};
      renderGraph();
      const context=current;
      $('archiveCorrection').ontoggle=e=>{ if(e.target.open && current===context) corrections(context); };
      const host=$('attributes');
      if (window.SlopeKGAttributes) {
        window.SlopeKGAttributes.mount(host,slope,supplementURL).then(()=>{
          if(!host.isConnected || hash!=='#attributes')return;
          const recordId=slope.id===originalSlope && query.get('record');
          const entry=recordId && [...host.querySelectorAll('article[data-record]')].find(row=>row.dataset.record===recordId);
          if(recordId && !entry)message('未找到这项已采用值，档案可能已更新。',true);
          if(entry){
            entry.querySelector('.attribute-source')?.setAttribute('open','');
            entry.tabIndex=-1;
            entry.focus({preventScroll:true});
          }
          (entry||host).scrollIntoView?.({block:entry?'center':'start'});
        });
      }
      if (hash==='#identity') $('identity').scrollIntoView?.({block:'start'});
    } else {
      $('detail').innerHTML=sourceHTML(current);
    }
  }
  async function select(kind,id,hash='') {
    const seq=++detailRequest;
    if (kind!=='slope' || id!==originalSlope) $('fromRun').hidden=true;
    selected={kind,id};
    current=null;
    $('filter').value=kind==='document'?'documents':'all';
    renderList();
    $('detail').innerHTML='<p role="status">正在读取…</p>';
    try {
      const scope=kind==='document'?{snapshot_id:id}:{slope_id:id};
      const data=await getJson(api+'?'+params(scope));
      if (seq!==detailRequest) return;
      if (data[kind]?.id!==id) throw Error('资料已变化，请刷新列表后重新打开。');
      current=data;
      if (kind==='document') {
        const sites=data.document.slope_groups || [];
        if (!sites.length) views.delete(id);
        else if (!sites.some(site=>site.id===views.get(id))) views.set(id,sites[0].id);
      }
      setAddress(kind,id,hash);
      draw(hash);
    } catch (e) {
      if (seq!==detailRequest) return;
      $('detail').innerHTML=`<p role="alert" class="library-warning">${esc(e.message)}</p>
        <button type="button" class="button secondary" id="retryDetail">重新打开</button>`;
      $('retryDetail').onclick=()=>select(kind,id,hash);
    }
  }
  function edit(existing) {
    profile=existing || null;
    $('identityForm').reset();
    $('identityTitle').textContent=existing?'编辑边坡信息':'新建边坡';
    $('identityName').value=existing?.name || '';
    $('masterIdentityInputs').innerHTML=Object.entries(fields).map(([code,title])=>{
      const hint=code.endsWith('_m')?'如 K2402+458，也可填米数':'';
      return `<label>${title}${code==='side'?
        '<select id="master-side"><option value="">未填写</option><option>左侧</option><option>右侧</option></select>':
        `<input id="master-${code}" maxlength="200" placeholder="${hint}">`}</label>`;
    }).join('');
    for(const code of Object.keys(fields)) $('master-'+code).value=display(existing?.attributes || {},code) || '';
    $('createIdentityDistinct').hidden=true;
    $('createDistinctReason').required=false;
    $('identityError').textContent='';
    $('identityDialog').showModal();
  }
  async function save(e) {
    e.preventDefault();
    if (identityBusy || !$('identityForm').reportValidity()) return;
    const body=profile ? {slope_id:profile.slope_id,revision:profile.revision} : {operation:'create'};
    if (!profile && !$('createIdentityDistinct').hidden) {
      body.distinct_reason=$('createDistinctReason').value.trim();
      body.distinct_confirmed=!!body.distinct_reason;
    }
    const attributes={};
    for (const code of Object.keys(fields)) {
      const value=$('master-'+code).value.trim();
      if (!value) continue;
      if(code.endsWith('_m')){
        attributes[code.slice(0,-1)+'raw']=value;
        const m=meters(value);
        if(/^\d+(\.\d+)?$/.test(m)) attributes[code]=m;
      } else attributes[code]=value;
    }
    if(!attributes.route_code || !attributes.start_station_m || !attributes.end_station_m){
      delete attributes.start_station_m;
      delete attributes.end_station_m;
    }
    Object.assign(body,{name:$('identityName').value.trim(),actor:$('identityActor').value.trim(),
      reason:$('identityReason').value.trim(),attributes,confirmed:true});
    identityBusy=true;
    $('identityForm').inert=true;
    $('identityError').textContent='正在保存…';
    let result;
    try {
      result=await requestJson(api+'/identity',{method:'POST',body});
    } catch (err) {
      $('identityError').textContent=err.message;
      if (!profile && err.status===409 && /区分依据|同一边坡/.test(err.message)) {
        $('createIdentityDistinct').hidden=false;
        $('createDistinctReason').required=true;
      }
      return;
    } finally {identityBusy=false;$('identityForm').inert=false;}
    $('identityDialog').close();
    const id=result.slope_id;
    $('search').value='';
    message(profile?'边坡信息已更新。':'已新建边坡，可填写属性或补充资料。');
    select('slope',id);
    refresh().catch(err=>message('已保存，但列表刷新失败。'+err.message,true));
  }
  async function initialize() {
    $('reload').hidden=true;
    message();
    if (runId) {
      const scope={run:runId,route:query.get('route') || 'agent'};
      if (documentId) scope.document_id=documentId;
      if (originalSlope) scope.slope_id=originalSlope;
      $('fromRun').hidden=false;
      const a=document.createElement('a');
      a.className='button secondary';
      a.href=archivedRun?window.SlopeKGNav.withReturn(archivedRun):reviewURL(scope);
      a.textContent=archivedRun?'查看历史记录 →':'核对本次识别结果 →';
      $('fromRun').replaceChildren(a);
    }
    try {
      if (!await refresh()) return;
      if (sourceId && query.get('case')) views.set(sourceId,query.get('case'));
      if (sourceId) await select('document',sourceId);
      else if (originalSlope) await select('slope',originalSlope,location.hash);
      else if (archivedRun) $('detail').textContent='该识别方法已停用。可查看历史记录和已入库的档案依据。';
      else if (runId) $('detail').innerHTML='<h2>查看本次识别结果</h2><p>打开上方核对表查看拟填内容，也可从列表查看已有档案。</p>';
      else if (catalog.slopes.length) await select('slope',catalog.slopes[0].id);
      else if (catalog.snapshots.length) await select('document',catalog.snapshots[0].id);
      else $('detail').innerHTML='<h2>还没有边坡档案</h2><p>可以手工新建边坡，或先识别一份工程资料。</p>';
    } catch (e) {
      message(e.message,true);
      $('reload').hidden=false;
      $('rows').textContent=e.payload?.error_type==='cleanup_pending'?'请先完成页面上方的清理。':'列表读取失败。';
    }
  }
  function events() {
    $('reload').onclick=initialize;
    $('search').oninput=renderList;
    $('filter').onchange=()=>{ $('search').value='';renderList(); };
    $('rows').onclick=e=>{
      const row=e.target.closest('[data-id]');
      if (!row || selected?.id===row.dataset.id && current) return;
      message();
      select(row.dataset.kind,row.dataset.id);
      if (window.matchMedia?.('(max-width:800px)').matches) $('detail').scrollIntoView({block:'start'});
    };
    $('createSlope').onclick=()=>edit();
    $('cancelIdentity').onclick=()=>$('identityDialog').close();
    $('identityDialog').oncancel=e=>{if (identityBusy) e.preventDefault();};
    $('identityForm').onsubmit=save;
    $('identityName').oninput=$('masterIdentityInputs').oninput=()=>{
      $('createIdentityDistinct').hidden=true;
      $('createDistinctReason').value='';
      $('createDistinctReason').required=false;
    };
    function chooseSite(id) {
      const doc=current.document;
      views.set(doc.id,id);
      setAddress('document',doc.id);
      draw();
      $('caseSelect')?.focus({preventScroll:true});
    }
    $('detail').onchange=e=>{if (e.target.id==='caseSelect') chooseSite(e.target.value);};
    $('detail').onclick=e=>{
      const button=e.target.closest('button');
      if (!button) return;
      if (button.id==='editIdentity') edit(current.identity);
      if (button.dataset.case) chooseSite(button.dataset.case);
      if (button.dataset.page) {
        $('pageTitle').textContent='第 '+button.dataset.page+' 页';
        $('pageError').textContent='';
        const pdf=$('detail').querySelector('[data-pdf]');
        $('fullEvidence').hidden=!pdf;
        if (pdf) $('fullEvidence').href=pdf.href+'#page='+button.dataset.page;
        $('evidenceImage').src=button.dataset.image;
        $('evidenceDialog').showModal();
      }
    };
    $('closeEvidence').onclick=()=>$('evidenceDialog').close();
    $('evidenceDialog').onclose=()=>$('evidenceImage').removeAttribute('src');
    $('evidenceImage').onerror=()=>{$('pageError').textContent='暂时无法显示原页，请打开原件查看。';};
    document.addEventListener('attributes-changed',()=>{
      if(graphOpen && current?.slope)window.SlopeKGGraph.mount($('dossierGraph'),current.slope.id);
      refresh().catch(err=>message('属性已保存，但列表刷新失败。'+err.message,true));
    });
    document.addEventListener('record-deleted',async e=>{
      const {kind,id}=e.detail;
      if (!['source','slope','slope_batch','attribute'].includes(kind)) return;
      e.preventDefault();
      const removed=kind==='slope_batch'?JSON.parse(id):[id];
      if (kind==='attribute') {
        $('attributes')?.dispatchEvent(new CustomEvent('refresh-attributes'));
        refresh().catch(err=>message('已删除，列表刷新失败。'+err.message,true));
        return;
      }
      const active=selected;
      ++detailRequest;
      if (kind==='source') catalog.snapshots=catalog.snapshots.filter(row=>row.id!==id);
      else catalog.slopes=catalog.slopes.filter(row=>!removed.includes(row.id));
      if (active && removed.includes(active.id)) {
        selected=current=null;
        $('fromRun').hidden=true;
        setAddress();
        $('detail').innerHTML='<p>已删除，请选择其他记录。</p>';
      }
      renderList();
      message('已删除。');
      try {
        if (await refresh() && selected && selected===active) await select(active.kind,active.id,location.hash);
      } catch (error) {message('删除已完成，更新列表失败。'+error.message,true);}
    });
  }
  events();
  initialize();
})();

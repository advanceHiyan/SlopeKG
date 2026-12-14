(function () {
  'use strict';
  const {getJson,requestJson,escapeHtml:esc}=window.SlopeKGApi;
  const $=id=>document.getElementById(id);
  const api='/api/slope-library';
  const params=values=>new URLSearchParams(values).toString();
  const query=new URLSearchParams(location.search);
  const originalSlope=query.get('slope_id'), assessmentId=query.get('hybrid_case');
  const sourceId=query.get('snapshot_id') || query.get('snapshot') ||
    (query.get('record_kind')==='source' && query.get('record_id'));
  const runId=!sourceId && query.get('run');
  const documentId=query.get('document_id') || query.get('document');
  const recognitionLabels={partial:'识别部分完成',interrupted:'识别已中断',failed:'识别失败',cancelled:'识别已停止'};
  const fields={route_code:'路线编号',side:'左右侧',start_station_m:'起点桩号',end_station_m:'终点桩号',
    namespace:'编号所属单位或项目',external_id:'边坡编号'};
  const join=values=>values.filter(Boolean).join(' · ');
  const views=new Map();
  let catalog={slopes:[],snapshots:[]},current,selected,profile,assessment;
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
    const values={slope_id:id};
    if (id===assessment?.slope_id) values.hybrid_case=assessmentId;
    return link('slope-library',values);
  }
  function supplementURL(id) {
    const values={new:'1',slope_id:id};
    if (id===assessment?.slope_id) values.hybrid_case=assessmentId;
    return link('pdf-ingestion',values);
  }
  function assessmentHTML(id) {
    if (assessment?.slope_id===id) {
      const values={slope_id:id,hybrid_case:assessmentId};
      return `<a data-return-assessment class="button secondary" href="${esc(link('slope-assessment',values))}">返回原评价</a>
        <a data-revise-assessment class="button" href="${esc(link('slope-assessment',{...values,editing:'1'}))}">用补充资料重新研判</a>`;
    }
    return `<a class="button" href="${esc(link('slope-assessment',{slope_id:id,history:'latest'}))}">专业研判 →</a>`;
  }
  async function checkAssessment() {
    if (!originalSlope || !assessmentId) return;
    try {
      const result=await getJson('/api/slope-assessment/hybrid-case?'+params({case_id:assessmentId}));
      if (result.case?.slope_id!==originalSlope || result.case.case_id!==assessmentId) throw Error();
      assessment=result.case;
      if (current?.slope?.id!==originalSlope) return;
      $('assessmentContinuation').innerHTML=assessmentHTML(originalSlope);
      const add=$('attributes').querySelector('[data-supplement]');
      if (add) add.href=supplementURL(originalSlope);
      setAddress('slope',originalSlope,location.hash);
    } catch {
      if (current?.slope?.id===originalSlope) message('未找到对应的原评价，可从本坡的研判历史中查找。',true);
    }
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
      if (id===originalSlope && assessmentId) q.set('hybrid_case',assessmentId);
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
  const display=(attrs,code)=>code.endsWith('_m') ? station(attrs[code]) : attrs[code];
  function identityHTML(identity) {
    if (!identity) return '<p class="library-warning">无法读取身份信息，请重新打开这处档案。</p>';
    const attrs=identity.attributes || {};
    const history=(identity.history || []).map(event=>{
      const changes=Object.entries(event.changes).map(([code,change])=>{
        const title=code==='name'?'边坡名称':fields[code];
        const value=v=>v==null?'未填':display({[code]:v},code);
        return `${title}　${value(change.before)} → ${value(change.after)}`;
      });
      return `<article><strong>${esc(event.actor)}</strong> · ${esc(new Date(event.at).toLocaleString('zh-CN'))}
        <p>${esc(event.reason)}</p>${changes.map(c=>`<p>${esc(c)}</p>`).join('')}</article>`;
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
    return `<header class="library-detail-heading"><h2>${esc(slope.name)}</h2>
      <div class="action-row" id="assessmentContinuation">${assessmentHTML(slope.id)}</div></header>
      <section id="identity" class="identity-box">
        <div class="library-actions"><strong>边坡信息</strong><div class="action-row">
          <a class="button secondary" data-field-slope href="${esc(link('field',{slope_id:slope.id}))}">查边坡</a>
          <button type="button" class="button secondary" id="editIdentity"${identity?'':' disabled'}>编辑边坡信息</button></div>
        </div>${identityHTML(identity)}
      </section>
      ${files.size?`<details class="library-originals"><summary>原始资料（${files.size} 份）</summary>
        ${[...files].map(([id,file])=>`<p><a href="${esc(link('slope-library',{snapshot_id:id}))}">${esc(file.document)}</a>
          <a target="_blank" rel="noopener" href="${esc(local(file.pdf_url))}">打开原件 ↗</a></p>`).join('')}</details>`:''}
      <section id="attributes" data-attribute-panel></section>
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
  function sourceHTML(data) {
    const {document:doc,sources}=data;
    const file=sources[0]?.snapshot;
    const pdf=local(file?.pdf_url) || (doc.source_hash?api+'/source?'+params({source:doc.source_hash}):'');
    const sites=doc.slope_groups || [];
    const active=sites.find(c=>c.id===views.get(doc.id)) || sites[0];
    const activeIndex=sites.indexOf(active);
    const members=new Set(active?.member_ids || []);
    const pages=new Map();
    for (const source of sources) {
      if (active && active.id!==source.id && !members.has(source.id)) continue;
      for (const fact of source.snapshot?.object?.facts || []) {
        for (const ref of fact.evidence || []) {
          const p=ref.physical_page || ref.page;
          if (Number.isInteger(p) && p>0 && local(ref.image_url)) pages.set(p,ref.image_url);
        }
      }
    }
    const task=doc.route==='agent' && doc.run_id ? link('pdf-ingestion',{run:doc.run_id,tab:'results',stage:'facts'}) : '';
    const detail=[recognitionLabels[doc.recognition_status],doc.selected_pages?.length && `已选 ${doc.selected_pages.length} 页`,
      sites.length && `${sites.length} 处边坡`, `${doc.adopted_fields || 0} 项已采用`].filter(Boolean).join(' · ');
    const go=(index,title)=>sites[index] ? `<button type="button" data-case="${esc(sites[index].id)}" class="button secondary">${title}</button>` :
      `<button type="button" class="button secondary" disabled>${title}</button>`;
    const visit=active?.slope_id?`<a class="button secondary" data-dossier href="${esc(dossierURL(active.slope_id))}">打开边坡档案</a>`:'';
    return `<header class="library-detail-heading">
      <h2>${esc(doc.name)}</h2>
      <a class="button" data-review href="${esc(reviewURL({snapshot_id:doc.id}))}">核对入库 →</a>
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
  function draw(hash='') {
    if (current.slope) {
      const {slope}=current;
      $('detail').innerHTML=dossier(current);
      const host=$('attributes');
      if (window.SlopeKGAttributes) {
        window.SlopeKGAttributes.mount(host,slope,supplementURL).then(()=>{
          if (host.isConnected && hash==='#attributes') host.scrollIntoView?.({block:'start'});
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
      if (value) attributes[code]=code.endsWith('_m')?meters(value):value;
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
      if (originalSlope && assessmentId) scope.hybrid_case=assessmentId;
      $('fromRun').hidden=false;
      $('fromRun').innerHTML=`<a class="button secondary" href="${esc(reviewURL(scope))}">核对本次识别结果 →</a>`;
    }
    try {
      if (!await refresh()) return;
      if (sourceId && query.get('case')) views.set(sourceId,query.get('case'));
      if (sourceId) await select('document',sourceId);
      else if (originalSlope) await select('slope',originalSlope,location.hash);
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
    document.addEventListener('attributes-changed',()=>refresh().catch(err=>message('属性已保存，但列表刷新失败。'+err.message,true)));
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
  checkAssessment();
  initialize();
})();

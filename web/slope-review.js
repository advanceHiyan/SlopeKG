(function () {
  'use strict';
  const $=id=>document.getElementById(id);
  const {requestJson,escapeHtml:esc}=window.SlopeKGApi;
  const endpoint='/api/slope-library/form';
  const query=new URLSearchParams(location.search);
  const input=query.get('snapshot_id') ? {snapshot_id:query.get('snapshot_id')} :
    {run_id:query.get('run'),route:query.get('route') || 'agent'};
  if (query.get('slope_id')) input.slope_id=query.get('slope_id');
  if (input.run_id && query.get('document_id')) input.document_id=query.get('document_id');
  const stageLabels={current:'现状',design:'设计',as_built:'竣工',historical:'历史',unknown:''};
  const name=group=>group.name || group.slope_name || group.location || '未命名边坡';
  const text=value=>value!=='' && value!=null;
  const writable=row=>['new','same','conflict'].includes(row.state);
  const batchable=row=>row.state==='new' || row.state==='same';
  const alternatives=row=>row.choices?.length ? row.choices : [row];
  const selected=row=>alternatives(row).find(choice=>choice.id===row.accept);
  const cards=()=>$('groups').querySelectorAll('[data-group]');
  let preview, groups=[], sources=[], targets={}, resolutions={}, busy=false, stale=false, attempt=null;
  const params=values=>new URLSearchParams(values).toString();
  function dossierURL(id) {
    return './slope-library.html?'+params({slope_id:id})+'#attributes';
  }
  function backLink() {
    if (window.SlopeKGNav?.returnTo) {
      $('return').href=window.SlopeKGNav.returnTo;
      $('return').textContent='← 返回上一页';
    } else if (input.slope_id) {
      $('return').href=dossierURL(input.slope_id);
      $('return').textContent='← 返回边坡档案';
    } else if (input.run_id && input.route==='agent') {
      $('return').href='./pdf-ingestion.html?'+params({run:input.run_id,tab:'results',stage:'facts'});
      $('return').textContent='← 返回识别结果';
    } else if (input.snapshot_id) $('return').href+='?'+params({snapshot_id:input.snapshot_id});
  }
  function status(message,error=false) {
    $('status').textContent=message;
    $('status').classList.toggle('review-error',error);
  }
  function open(dialog) {
    dialog.showModal();
    dialog.scrollTop=0;
  }
  function evidence(label,refs,title,scenario) {
    if (!refs?.length) return esc(label);
    const i=sources.push({refs,title,label,scenario})-1;
    return `<button type="button" class="source-link" data-evidence="${i}" title="查看${esc(title)}的原文依据">${esc(label)}</button>`;
  }
  function localURL(raw,page) {
    if (!raw) return '';
    try {
      const url=new URL(raw,location.href);
      if (url.origin!==location.origin || !['http:','https:'].includes(url.protocol)) return '';
      if (page) url.hash='page='+page;
      return url.href;
    } catch {return '';}
  }
  function showEvidence(index) {
    const {refs,title,label,scenario}=sources[index];
    const wording=window.SlopeKGApi.cellWording(label,scenario,refs);
    $('evidenceTitle').textContent=title+' · 原文依据';
    $('quotes').innerHTML=(wording?`<p>${esc(wording)}</p>`:'')+refs.map(ref=>{
      const link=localURL(ref.pdf_url,ref.page), image=localURL(ref.image_url);
      const page=ref.page ? `第 ${ref.page} 页` : '原件';
      return `<article>
        <strong>${esc(ref.document || '资料原文')}</strong>
        ${link?`<a target="_blank" rel="noopener" href="${esc(link)}">${esc(page)} ↗</a>`:esc(page)}
        ${ref.quote?`<blockquote>${esc(ref.quote)}</blockquote>`:''}
        ${image?`<img loading="lazy" src="${esc(image)}" alt="${esc(page)}原图">`:''}
      </article>`;
    }).join('');
    open($('evidence'));
  }
  function scope(row) {
    const parts=[row.subject_label,row.part,stageLabels[row.stage] ?? row.stage,row.scenario,row.scope];
    return window.SlopeKGApi.compactScope(parts,[],row.scenario);
  }
  function rowHTML(row,i,disabled) {
    const {state,label}=row;
    const context=scope(row), title=[label,context].filter(Boolean).join(' · ');
    const old=text(row.old) ? evidence(row.old,row.old_source,title+' · 当前值',row.scenario) : '<span class="empty">空白</span>';
    let next;
    if (state==='kept') next='<span class="empty">本次未提及</span>';
    else if (state==='conflict') next=alternatives(row).map(choice=>
      `<div>${evidence(choice.value,choice.source,title+' · '+choice.value,row.scenario)}</div>`).join('');
    else next=evidence(row.value,row.source,title+' · 拟填值',row.scenario);
    const binding=`data-row="${i}"${disabled?' disabled':''}`;
    let decision;
    if (state==='conflict') {
      const placeholder=text(row.old)?'保留当前值':'暂不采用';
      decision=`<select ${binding} aria-label="${esc(title)}采用哪个值"><option value="">${placeholder}</option>
        ${alternatives(row).map((choice,j)=>`<option value="${j}"${row.accept===choice.id?' selected':''}>${choice.same?'只补依据':text(row.old)?'替换为':'采用'} ${esc(choice.value)}</option>`).join('')}</select>`;
    } else if (state==='new' || state==='same') {
      decision=`<label class="check"><input type="checkbox" ${binding}${row.accept?' checked':''}>${state==='same'?'只补依据':'填入空白'}</label>`;
    } else decision=state==='attached'?'':'<span class="empty">保留当前值</span>';
    return `<tr class="state-${esc(state)}">
      <th scope="row">${esc(label)}${row.description?`<details class="review-help"><summary aria-label="查看${esc(label)}的说明">?</summary><p>${esc(row.description)}</p></details>`:''}${context?`<small>${esc(context)}</small>`:''}</th>
      <td data-column="当前值">${old}</td>
      <td data-column="本次资料">${next}</td>
      <td data-column="处理">${decision}${row.reason?`<small>${esc(row.reason)}</small>`:''}</td>
    </tr>`;
  }
  function table(group,states) {
    let lastSection,body='';
    group.rows.forEach((row,i)=>{
      if (!states.includes(row.state)) return;
      if (row.section && row.section!==lastSection) {
        lastSection=row.section;
        body+=`<tr class="review-section"><th colspan="4" scope="rowgroup">${esc(row.section)}</th></tr>`;
      }
      body+=rowHTML(row,i,!group.available);
    });
    return body?`<table class="review-table"><thead><tr>
      <th scope="col">属性</th><th scope="col">当前值</th><th scope="col">本次资料</th><th scope="col">处理</th>
      </tr></thead><tbody>${body}</tbody></table>`:'';
  }
  function documentsOf(group) {
    const sites=group.worksites || [];
    return sites.map(site=>[site.document,sites.length>1 && site.name,site.number].filter(Boolean).join(' · '));
  }
  function confirmedSources(group,accepted) {
    if (!(group.worksites?.length>1)) return group;
    const ids=new Set(accepted.flatMap(row=>selected(row).snapshot_ids || []));
    if (!ids.size) return group;
    const worksites=group.worksites.filter(site=>ids.has(site.snapshot_id));
    return {...group,worksites,name:worksites[0].name};
  }
  function problemHTML(group) {
    const options=group.targets || [];
    const joined=options.some(t=>t.id.startsWith('@source:'));
    const labels=documentsOf(group);
    const sites=(group.worksites || [{id:group.id}]).map((site,i)=>{
      const target=targets[site.id];
      const action=target?.slope_id==='@new'?'单独新建':target?.slope_id.startsWith('@source:')?'合建':'已指定档案';
      const undo=labels.length>1 && target?.slope_id!=='@new'?'拆开此份':'撤销指定';
      return `<p class="location">${esc(labels[i] || '')}${target?`　${action} · ${esc(target.reason)}
        <button type="button" class="source-link" data-clear-target="${esc(site.id)}">${undo}</button>`:''}</p>`;
    }).join('');
    if (!group.problem && (!options.length || (options.length===1 && options[0].id==='@new'))) return sites;
    const title=group.problem?'确认对应的档案':group.slope_id?'更改关联或新建档案':
      joined?'与本批资料合建或补充已有档案':'补充已有档案';
    return sites+`<div class="${group.problem?'review-notice':'target-choice'}">${esc(group.problem || '')}
      ${options.length ? `<details class="resolve"><summary>${title}</summary>
        <form data-target>
          <label>对应档案<select name="slope_id" required><option value="">选择档案</option>
          ${options.map(t=>`<option value="${esc(t.id)}">${t.origin?'从这里进入 · ':''}${esc(t.name)}</option>`).join('')}</select></label>
          <label>判断依据<input name="reason" required placeholder="填写辨认这处边坡的依据"></label>
          <button class="button secondary" type="submit">重新对照</button>
          <p role="alert" class="review-error"></p>
        </form></details>`:'<p>归属资料不全，本次跳过这处，其他边坡可以继续。</p>'}
    </div>`;
  }
  function subjectHTML(group) {
    const matches=group.subject_matches || [];
    if (!matches.length) return '';
    const count=matches.filter(link=>resolutions[link.id]).length;
    return `<details class="unchanged local-match"><summary>核实同一部位或对象 · 已关联 ${count} / ${matches.length}</summary>
      <p>同名的危岩、结构面或设施可能分属不同部位。已有同一实物的证据时可合并对照，否则各自保留。</p>
      ${matches.map((link,i)=>{
        const chosen=resolutions[link.id];
        const item=link.choices.find(c=>c.id===chosen?.subject_id);
        const sourceName=link.display_path || link.name;
        const heading=evidence(sourceName,link.source,sourceName);
        if (item) return `<p>${heading} → ${evidence(item.display_path || item.label,item.source,item.display_path || item.label)} · ${esc(chosen.reason)}
          <button class="source-link" type="button" data-detach="${i}">撤销本次关联</button></p>`;
        return `<details class="resolve"><summary>${esc(sourceName)} · 分开保存</summary>
          <p>本次资料　${heading}</p>
          <form data-local="${i}">
          <label>已有对象<select name="subject_id" required><option value="">选择有依据的同一对象</option>
          ${link.choices.map((c,n)=>`<option value="${esc(c.id)}">${n+1}. ${esc(c.display_path || c.label)}${c.source?.[0]?' · '+esc(c.source[0].document)+' p'+esc(c.source[0].page):''}</option>`).join('')}</select></label>
          <div>已有依据　${link.choices.map((c,n)=>evidence((n+1)+'. '+(c.display_path || c.label),c.source,c.display_path || c.label)).join('　')}</div>
          <label>同一对象的依据<input name="reason" required maxlength="500" placeholder="例如原件中的共同编号和实测位置"></label>
          <button type="submit" class="button secondary">关联后重新对照</button>
          <p role="alert" class="review-error"></p></form></details>`;
      }).join('')}</details>`;
  }
  function groupHTML(group,i) {
    const {rows,gaps}=group;
    const count=state=>rows.filter(r=>r.state===state).length;
    const changes=count('new'), conflicts=count('conflict'), same=count('same'), kept=count('kept'), attached=count('attached');
    const location=[group.route_code,group.location,group.side,group.scope].filter(s=>s && !name(group).includes(s)).join(' · ');
    const destination=group.problem?'归属待确认':group.slope_id?'补充已有档案':'新建档案';
    const summary=[attached&&`已采用 ${attached}`,attached && group.available && changes+same && `尚可补充 ${changes+same} 项`,
      changes&&`新增 ${changes}`,conflicts&&`有差异 ${conflicts}`,same&&`相同 ${same}`,kept&&`未提及 ${kept}`,gaps.length&&`未填成 ${gaps.length}`].filter(Boolean).join(' · ');
    const reference=group.identity_source?.length ?
      evidence('归属依据',group.identity_source,name(group)+' · 位置') :
      group.sample_source?.length ? evidence('资料原页',group.sample_source,name(group)+' · 资料原页') : '';
    return `<article class="card review-group" data-group="${i}">
      <div class="group-head">
        <div><span class="destination${group.problem?' blocked':''}">${destination}</span>
          ${group.slope_id && group.slope_name ? `<a href="${esc(dossierURL(group.slope_id))}" target="_blank" rel="noopener">${esc(group.slope_name)} ↗</a>`:''}
          ${reference}</div>
        ${group.available && rows.some(batchable)?`<label class="check"><input type="checkbox" data-include>全选${changes && same?'新增和补依据':changes?'新增项':'补依据项'}</label>`:''}
      </div>
      <details class="group-body" ${i===0 || group.problem?'open':''}>
        <summary><strong>${esc(name(group))}</strong><span>${esc(summary || '暂无可填内容')}</span></summary>
        ${location?`<p class="location">${esc(location)}</p>`:''}
        ${group.match?`<p class="location">关联依据 · ${esc(group.match)}</p>`:'' }
        ${problemHTML(group)}
        ${subjectHTML(group)}
        ${group.available?`<div class="review-batch field-actions" role="group" aria-label="${esc(name(group))}的字段选择">
          <span data-selected-count></span>
          <button type="button" class="source-link" data-pick="clear">清空本处勾选</button>
          ${changes && (same || conflicts)?`<button type="button" class="button secondary" data-pick="new">仅选择可新增项</button>`:''}
        </div>`:''}
        ${table(group,['new','conflict'])}
        ${same?`<details class="unchanged"${!changes&&!conflicts?' open':''}><summary>相同 ${same} 项 · 只补依据</summary>${table(group,['same'])}</details>`:''}
        ${kept?`<details class="unchanged"><summary>本次未提及 ${kept} 项 · 保留当前值</summary>${table(group,['kept'])}</details>`:''}
        ${attached?`<details class="unchanged"><summary>已采用 ${attached} 项 · 无需重复保存</summary>${table(group,['attached'])}</details>`:''}
        ${gaps.length?`<details class="unchanged gaps"${!rows.length?' open':''}><summary>未填成 ${gaps.length} 项 · 查看原因</summary>
          ${gaps.map(g=>`<p>${evidence(g.label || '原文',g.source,g.label || '资料')}　${esc(g.reason)}</p>`).join('')}</details>`:''}
      </details>
    </article>`;
  }
  function plan() {
    return groups.filter(g=>g.available).map(group=>{
      const accepted=group.rows.filter(r=>r.accept && writable(r));
      const supported=accepted.filter(r=>r.state==='same' || selected(r)?.same).length;
      const replacements=accepted.filter(r=>r.state==='conflict' && text(r.old) && !selected(r)?.same);
      const added=accepted.length-supported-replacements.length;
      return {group,accepted,supported,replacements,added};
    }).filter(entry=>entry.accepted.length);
  }
  function exclusions() {
    let unused=0,held=0,blocked=0,gaps=preview?.gaps?.length || 0;
    const skipped=groups.map(group=>{
      const rows=group.rows.filter(r=>writable(r) && !r.accept);
      gaps+=group.gaps.length;
      if (group.problem) blocked++;
      else for (const row of rows) {
        if (batchable(row)) unused++;
        else held++;
      }
      return {group,rows};
    });
    const message=[blocked && `${blocked} 处归属待确认`,unused && `未勾选 ${unused} 项`,
      held && `${held} 项差异不采用`,gaps && `${gaps} 项未填成`].filter(Boolean).join(' · ');
    return {skipped,message,count:unused+held};
  }
  function selectionSummary(adopted) {
    return `<p><strong>本次采用 ${adopted} 项、跳过 ${exclusions().count} 项</strong></p>`;
  }
  function omissionsHTML() {
    const {skipped,message}=exclusions();
    const gapList=gaps=>(gaps || []).map(g=>`<li>未填成 · ${esc(g.label || '原文')} · ${esc(g.reason)}</li>`).join('');
    const byGroup=skipped.map(({group,rows})=>{
      if (!rows.length && !group.gaps.length && !group.problem) return '';
      const items=rows.map(row=>{
        const reason=group.problem?'归属待确认':row.state==='conflict'?'差异未选':row.state==='same'?'未补依据':'未勾选';
        const label=[row.label,scope(row)].filter(Boolean).join(' · ');
        const old=row.state==='conflict' && text(row.old)?`（保留原值 ${esc(row.old)}）`:'';
        return `<li>${reason} · ${esc(label)} · ${esc(alternatives(row).map(c=>c.value).join(' / '))}${old}</li>`;
      }).join('');
      return `<p><strong>${esc(name(group))}</strong> ${esc(group.problem || '')}</p><ul>${items}${gapList(group.gaps)}</ul>`;
    }).join('');
    const unassigned=preview.gaps?.length?`<p>未归到具体边坡</p><ul>${gapList(preview.gaps)}</ul>`:'';
    return byGroup || unassigned ? `<details class="skipped-items"><summary>查看本次未写入的内容${message?' · '+message:''}</summary>
      ${byGroup}${unassigned}</details>`: '';
  }
  function update() {
    const active=plan();
    const counts=new Map(active.map(p=>[p.group,p.accepted.length]));
    cards().forEach((card,i)=>{
      const label=card.querySelector('[data-selected-count]');
      if (!label) return;
      const count=counts.get(groups[i]) || 0;
      label.textContent=`本处已选 ${count} 项，共 ${groups[i].rows.filter(writable).length} 项可选`;
      card.querySelector('[data-pick="clear"]').disabled=!count;
      const toggle=card.querySelector('[data-include]');
      if (toggle) {
        const options=groups[i].rows.filter(batchable);
        toggle.checked=options.every(r=>r.accept);
        toggle.indeterminate=!toggle.checked && options.some(r=>r.accept);
      }
    });
    const added=active.reduce((n,p)=>n+p.added,0);
    const sources=active.reduce((n,p)=>n+p.supported,0);
    const replaced=active.reduce((n,p)=>n+p.replacements.length,0);
    const skipped=groups.length-active.length;
    $('impact').textContent=active.length?`${active.length} 处 · 新增 ${added} 项 · 补依据 ${sources} 项 · 替换 ${replaced} 项`:'暂无要写入的内容';
    $('excluded').textContent=[skipped&&`${skipped} 处不写入`,exclusions().message].filter(Boolean).join(' · ');
    $('batchLabel').textContent=`共 ${groups.length} 处，已选 ${active.length} 处。仅保存勾选内容。`;
    $('includeAll').disabled=!groups.some(g=>g.available && g.rows.some(r=>batchable(r) && !r.accept));
    $('clearAll').disabled=!active.length;
    $('review').disabled=busy || stale || !active.length;
  }
  function render(next,choices,focus) {
    const prior=new Map(groups.map(g=>[g.id,g]));
    const expanded=new Set([...cards()].filter(c=>c.querySelector('.group-body').open).map(c=>groups[c.dataset.group].id));
    const restored=preview!=null;
    preview=next;targets=choices;sources=[];stale=false;
    let regrouped=false;
    const priorSiteIds=new Set(groups.flatMap(g=>(g.worksites || []).map(s=>s.id)));
    groups=next.groups.map(g=>{
      const previous=prior.get(g.id);
      const sites=g.worksites || [], previousSites=previous?.worksites || [];
      const changed=sites.some(s=>priorSiteIds.has(s.id)) &&
        (sites.length!==previousSites.length || sites.some((s,i)=>s.id!==previousSites[i].id));
      if (changed) regrouped=true;
      const sameTarget=!changed && previous && previous.slope_id===g.slope_id && previous.available;
      const previousRows=new Map((sameTarget?previous.rows:[]).map(r=>[r.id,r]));
      const available=!g.problem && g.rows.some(writable);
      const rows=g.rows.map(row=>{
        const before=previousRows.get(row.id);
        let accept=available && !changed && !sameTarget && (next.groups.length===1 || g.id===focus) && batchable(row) ? row.id : '';
        if (before && before.state===row.state && before.old===row.old && before.value===row.value) {
          if (!before.accept) accept='';
          else if (alternatives(row).some(c=>c.id===before.accept && c.value===selected(before)?.value)) accept=before.accept;
        }
        return {...row,accept};
      });
      return {...g,rows,gaps:g.gaps || [],available};
    });
    $('documents').textContent=[...new Set(next.documents.map(d=>d.name))].join('、');
    const notes = next.source_count? `<p>${esc(next.source_count)} 条背景和原文资料，可在识别结果中查阅。</p>`:'';
    const issues = next.gaps?.length ? `<details class="gaps"><summary>${next.gaps.length} 项未归到具体边坡，已保留出处</summary>
      ${next.gaps.map(g=>`<p>${evidence(g.label || '原文',g.source,g.label || '资料')}　${esc(g.reason)}</p>`).join('')}</details>` : '';
    const docs = next.documents.filter(d=>d.id).map(d=>`<a href="./slope-library.html?snapshot_id=${encodeURIComponent(d.id)}" target="_blank" rel="noopener">${esc(d.name)} · 原文与图件 ↗</a>`).join('　');
    $('notices').innerHTML=(next.errors || []).map(e=>`<p>${esc(e)}</p>`).join('')+issues+notes+(docs?`<p>${docs}</p>`:'');
    $('notices').hidden=!$('notices').textContent;
    $('jumpBox').hidden=groups.length<2;
    $('batch').hidden=groups.length<2;
    $('groupJump').innerHTML=groups.map((g,i)=>`<option value="${i}">${i+1} · ${esc(name(g))}</option>`).join('');
    $('groups').innerHTML=groups.map(groupHTML).join('');
    $('workspace').hidden=!groups.length;
    cards().forEach((card,index)=>{
      const group=groups[index];
      const focused=group.id===focus || group.worksites?.some(site=>site.id===focus);
      if (restored) card.querySelector('.group-body').open=expanded.has(group.id) || focused || !!group.problem;
      if (focused) {
        $('groupJump').value=String(index);
        card.scrollIntoView({block:'start'});
      }
    });
    const allSaved=groups.length && groups.every(g=>!g.problem && !g.gaps.length && g.rows.some(r=>r.state==='attached') &&
      g.rows.every(r=>r.state==='attached' || r.state==='kept')) && !next.gaps?.length && !next.errors?.length;
    status(!groups.length?'未找到可核对的边坡，当前没有写入档案。':allSaved?'可采用项已全部写入，无需重复保存。点击档案名称可查看或修改。':
      regrouped?'归属已调整，请重新勾选合建或拆开的资料。其他档案的选择已保留。':restored?'已按最新资料重新对照，请核对本次影响。':'当前为预览，本次尚未写入档案。点击数值可查依据，确认保存后只写入选中的项。');
    update();
  }
  function remaining(group,remove) {
    const next={...resolutions};
    const pending=[remove];
    while (pending.length) {
      const parent=pending.pop();
      for (const item of group.subject_matches || []) {
        if (!next[item.id] || (remove && item.id!==remove && parent!==item.parent)) continue;
        pending.push(next[item.id].subject_id);
        delete next[item.id];
      }
    }
    return next;
  }
  async function load(nextTargets=targets,focus=null,form=null,local=resolutions) {
    if (busy) return;
    busy=true;
    $('workspace').inert=true;
    $('retry').hidden=true;
    const message='正在核对资料、位置和档案…';
    status(message);
    if (form) form.querySelector('[role=alert]').textContent=message;
    try {
      const body={operation:'preview',...input};
      if (Object.keys(nextTargets).length) body.targets=nextTargets;
      if (Object.keys(local).length) body.resolutions=local;
      const result=await requestJson(endpoint,{method:'POST',body,timeoutMs:60000});
      resolutions=local;
      if (input.run_id==='live' && result.run_id) input.run_id=result.run_id;
      render(result,nextTargets,focus);
    } catch (e) {
      status(e.message,true);
      if (form) form.querySelector('[role=alert]').textContent=e.message;
      else $('retry').hidden=false;
    } finally {
      busy=false;$('workspace').inert=false;update();
    }
  }
  function confirmationRows(accepted,replacements) {
    const field=row=>esc([row.label,scope(row)].filter(Boolean).join(' · '));
    const changes=replacements.map(row=>
      `<p class="replace">替换 · ${field(row)}　${esc(row.old)} → ${esc(selected(row).value)}</p>`).join('');
    const other=accepted.filter(row=>!replacements.includes(row));
    const rows=other.map(row=>{
      const choice=selected(row);
      const action=row.state==='same' || choice.same?'补依据':'新增';
      return `<li><span>${action} · ${field(row)}</span><strong>${esc(choice.value)}</strong></li>`;
    }).join('');
    const list=rows?`<ul class="confirm-fields">${rows}</ul>`:'';
    return changes+(other.length>6?`<details><summary>查看新增及补依据的 ${other.length} 项</summary>${list}</details>`:list);
  }
  function ask() {
    const active=plan();
    if (busy || stale || !active.length) return;
    const created=active.filter(p=>!p.group.slope_id);
    $('save').textContent=created.length?'确认新建 '+created.length+' 处并保存':'确认采用并保存';
    const explain=created.some(({group})=>group.targets?.some(t=>t.id!=='@new'));
    $('summary').innerHTML=selectionSummary(active.reduce((n,p)=>n+p.accepted.length,0))+
      (explain?`<p class="review-notice">将新建 ${created.length} 处档案。如属同一处，请返回表格选择合建或补充已有档案。</p>`:'')+
      active.map(({group,accepted,added,supported,replacements})=>{
        const included=confirmedSources(group,accepted);
        return `<article><strong>${esc(name(included))}</strong>
      ${documentsOf(included).map(label=>`<p class="location">${esc(label)}</p>`).join('')}
      ${included.worksites?.length<group.worksites?.length?'<p>未选中任何项的资料不会新增关联。</p>':''}
      <p>${group.slope_id?'补充 '+esc(group.slope_name || '已有档案'):'新建档案'} · 新增 ${added} 项 · 补依据 ${supported} 项 · 替换 ${replacements.length} 项</p>
      ${confirmationRows(accepted,replacements)}</article>`;
      }).join('')+
      `<p class="muted">只保存以上选择，已有值不会因缺项被清空。</p>`;
    $('omissions').innerHTML=omissionsHTML();
    $('saveStatus').textContent='';
    open($('confirm'));
    $('actor').focus({preventScroll:true});
  }
  function receipt(result) {
    $('workspace').hidden=true;
    $('batch').hidden=true;
    $('notices').hidden=true;
    $('jumpBox').hidden=true;
    $('receipt').hidden=false;
    const adopted=result.slopes.reduce((n,s)=>n+Number(s.added)+Number(s.supported)+Number(s.replaced),0);
    $('receipt').innerHTML=`<h2>${esc(result.message || '已保存到档案。')}</h2>`+selectionSummary(adopted)+
      result.slopes.map(s=>`<article class="card"><h3>${esc(s.name)}</h3>
        <p>新增 ${esc(s.added)} 项 · 补依据 ${esc(s.supported)} 项 · 替换 ${esc(s.replaced)} 项</p>
        ${s.kept?`<p>原有 ${esc(s.kept)} 项值未变${s.supported?'（含只补依据的项）':''}。</p>`:''}
        <div class="result-actions">
          <a class="button" href="${esc(dossierURL(s.id))}">查看或修改档案</a>
        </div></article>`).join('')+omissionsHTML();
    $('receipt').focus();
    $('receipt').scrollIntoView({block:'start'});
  }
  async function save(event) {
    event.preventDefault();
    const active=plan();
    if (busy || stale || !active.length || !$('confirm').open) return;
    const actor=$('actor').value.trim();
    if (!actor) {$('saveStatus').textContent='请填写操作人。';return;}
    const request={operation:'adopt',...input,version:preview.version,actor,confirmed:true,
      groups:active.map(({group,accepted})=>({id:group.id,accept:accepted.map(row=>row.accept)}))};
    if (Object.keys(targets).length) request.targets=targets;
    if (Object.keys(resolutions).length) request.resolutions=resolutions;
    const key=JSON.stringify(request);
    if (attempt?.key!==key) {
      const operation_id=crypto.randomUUID?.() || [...crypto.getRandomValues(new Uint8Array(16))].map(n=>n.toString(16).padStart(2,'0')).join('');
      attempt={key,operation_id};
    }
    busy=true;
    $('actor').disabled=$('save').disabled=$('back').disabled=true;
    $('saveStatus').textContent='正在写入档案…';
    try {
      const body={...request,operation_id:attempt.operation_id};
      const result=await requestJson(endpoint,{method:'POST',body,timeoutMs:120000});
      receipt(result);
      $('confirm').close();
      status('');
    } catch (e) {
      if (e.status===409) {
        stale=true;
        $('confirm').close();
        status(e.message+' 请重新读取后再确认。',true);
        $('retry').hidden=false;
        $('retry').focus();
      } else {
        $('saveStatus').textContent=e.status && e.status<500 ? e.message : '尚未确认保存结果，可重试同一次提交。'+e.message;
      }
    } finally {
      busy=false;
      $('actor').disabled=$('save').disabled=$('back').disabled=false;
      update();
    }
  }
  function start() {
    backLink();
    const archived=window.SlopeKGNav?.archivedResult?.(input.route,input.run_id,input.document_id);
    if (archived) {
      status('该识别方法已停用，原有档案依据仍可查阅。');
      const a=document.createElement('a');
      a.href=window.SlopeKGNav.withReturn(archived);
      a.textContent='查看历史记录 →';
      $('documents').append(a);
      return;
    }
    if (!input.snapshot_id && !input.run_id) {
      status('没有指定待核对的识别资料，请从识别结果或资料库打开。',true);
      return;
    }
    $('retry').onclick=()=>load(stale?{}:targets,null,null,stale?{}:resolutions);
    $('review').onclick=ask;
    function pickRows(card,group,pick) {
      for (const input of card.querySelectorAll('[data-row]')) {
        const row=group.rows[input.dataset.row];
        if ((pick==='check' || pick==='uncheck') && !batchable(row)) continue;
        row.accept=pick==='check' || (pick==='new' && row.state==='new') ? row.id : '';
        if (row.state==='conflict') input.value='';
        else input.checked=!!row.accept;
      }
    }
    function selectGroups(include) {
      if (busy || stale) return;
      cards().forEach((card,i)=>{
        if (groups[i].available) pickRows(card,groups[i],include?'check':'clear');
      });
      update();
    }
    $('includeAll').onclick=()=>selectGroups(true);
    $('clearAll').onclick=()=>selectGroups(false);
    $('back').onclick=()=>$('confirm').close();
    $('confirm').oncancel=e=>{if (busy)e.preventDefault();};
    $('saveForm').onsubmit=save;
    $('closeEvidence').onclick=()=>$('evidence').close();
    $('evidence').onclose=()=>{$('quotes').replaceChildren();};
    $('groupJump').onchange=()=>{
      const card=cards()[$('groupJump').value];
      card.querySelector('.group-body').open=true;
      card.scrollIntoView({block:'start'});
    };
    $('notices').onclick=$('groups').onclick=e=>{
      const button=e.target.closest('button');
      if (!button || busy) return;
      if ('evidence' in button.dataset) showEvidence(button.dataset.evidence);
      if ('pick' in button.dataset && !stale) {
        const card=button.closest('[data-group]');
        pickRows(card,groups[card.dataset.group],button.dataset.pick);
        update();
      }
      if ('clearTarget' in button.dataset) {
        const group=groups[button.closest('[data-group]').dataset.group];
        const id=button.dataset.clearTarget;
        const copy={...targets};delete copy[id];
        load(copy,id,null,remaining(group));
      }
      if ('detach' in button.dataset) {
        const group=groups[button.closest('[data-group]').dataset.group];
        load(targets,group.id,null,remaining(group,group.subject_matches[button.dataset.detach].id));
      }
    };
    $('groups').onsubmit=e=>{
      e.preventDefault();
      const form=e.target;
      if (busy || !form.reportValidity()) return;
      if (form.matches('[data-local]')) {
        const group=groups[form.closest('[data-group]').dataset.group];
        const link=group.subject_matches[form.dataset.local];
        const reason=form.elements.reason.value.trim();
        if (!reason) {form.querySelector('[role=alert]').textContent='请填写同一对象的依据。';return;}
        load(targets,group.id,form,{...resolutions,[link.id]:{subject_id:form.elements.subject_id.value,reason}});
        return;
      }
      if (!form.matches('[data-target]')) return;
      const group=groups[form.closest('[data-group]').dataset.group];
      const target={slope_id:form.elements.slope_id.value,reason:form.elements.reason.value.trim()};
      if (!target.reason) {form.querySelector('[role=alert]').textContent='请说明判断依据。';return;}
      load({...targets,[group.id]:target},group.id,form,remaining(group));
    };
    $('groups').onchange=e=>{
      const control=e.target;
      const card=control.closest('[data-group]');
      if (!card || busy) return;
      const group=groups[card.dataset.group];
      if ('include' in control.dataset && group.available) {
        pickRows(card,group,control.checked?'check':'uncheck');
        if (control.checked) card.querySelector('.group-body').open=true;
      } else if ('row' in control.dataset && group.available) {
        const row=group.rows[control.dataset.row];
        row.accept=row.state==='conflict' ? alternatives(row)[control.value]?.id || '' : control.checked?row.id:'';
      }
      update();
    };
    load();
  }
  start();
})();

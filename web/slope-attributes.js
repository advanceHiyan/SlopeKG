(function () {
  'use strict';
  const {getJson, requestJson, escapeHtml: esc} = window.SlopeKGApi;
  const scopeUI = window.SlopeKGEvidenceScope;
  const endpoint = '/api/slope-library/attributes';
  const text = value => typeof value === 'object' ? JSON.stringify(value, null, 2) : String(value ?? '');
  const referenceKinds = new Set(['attachment','external_reference']);
  const states = {pending:'待核对',adopted:'已采用',rejected:'不采用'};
  function sourceHTML(source, pdfURL) {
    if (source.kind === 'reference_registration') return `<strong>人工引用登记 · 非工程事实</strong><p>登记人：${esc(source.registrant)} · 日期：${esc(source.registered_at)}</p><blockquote>${esc(source.basis)}</blockquote>`;
    if (source.kind === 'field_observation') return `<strong>人工现场记录</strong><p>观察人：${esc(source.observer)} · 观察日期：${esc(source.observed_at)} · 录入人：${esc(source.recorded_by || '')}</p><blockquote>${esc(source.original_description)}</blockquote>`;
    const refs = source.references || [{physical_page:source.physical_page,quote:source.quote}];
    return `<strong>归档资料原文</strong>${refs.map(r=>`<blockquote>第 ${esc(r.physical_page)} 页：${esc(r.quote)}</blockquote>`).join('')}${pdfURL?`<a href="${esc(pdfURL)}#page=${Number(refs[0]?.physical_page)||1}" target="_blank" rel="noopener">打开原件核对 ↗</a>`:''}`;
  }
  async function mount(host, slope) {
    let data, contract, editing = null, saving = false, candidatePage = 0, section = new URLSearchParams(location.search).has("review_binding") ? "candidates" : "adopted";
    host.className = 'attribute-panel'; host.id = 'attributes';
    const error = message => {const el=host.querySelector('[data-attribute-message]'); if(el){el.textContent=message;el.className='attribute-error';}};
    const sourceURL = source => data.sources.find(s=>s.binding_id===source.binding_id)?.pdf_url || '';
    async function load(message = '', preserveDraft = false) {
      const draft = preserveDraft ? host.querySelector('[data-attribute-form]') : null, previousEditing = editing;
      const reviewDrafts = preserveDraft ? [...host.querySelectorAll('[data-attribute-review]')] : [];
      const [view, dictionary] = await Promise.all([getJson(endpoint+'?'+new URLSearchParams({slope_id:slope.id})), contract ? Promise.resolve(null) : getJson('/api/attribute-dictionary')]);
      if (!host.isConnected) return;
      data=view;contract=contract || dictionary.compiled_contract;
      if (!contract?.fields) throw new Error('属性字典尚未提供通用采集契约，请刷新服务后重试。');
      render(message);
      if (draft) {const editor=host.querySelector('[data-attribute-editor]');editor.hidden=false;editor.append(draft);editing=previousEditing;}
      for (const form of reviewDrafts) {
        const id=form.dataset.attributeReview, row=data.records.find(r=>r.record_id===id);
        const target=[...host.querySelectorAll('[data-review-host]')].find(el=>el.dataset.reviewHost===id);
        if(!target)continue;
        form.elements.confirmed.checked=false;target.append(form);
        if(row.revision!==Number(form.dataset.recordRevision)) {form.querySelector('[type=submit]').disabled=true;form.querySelector('[data-form-error]').textContent='该属性已有新版本。草稿保留，请重新打开“核对”并对照新版本填写。';}
      }
      if(draft||reviewDrafts.length)error('已刷新记录并保留草稿。请重新核对；已被修改的原记录须重新打开修正，不能覆盖他人的版本。');
    }
    const specFor = row => contract.fields.find(f=>f.code===row.field_code);
    const fieldLabel = row => specFor(row)?.label_path || specFor(row)?.label || row.field_label || row.raw_field || row.field_code;
    function grouped(rows, renderRow) {
      const groups=new Map();
      for(const row of rows){const raw=String(row.raw_field||row.field_label||'');const title=specFor(row)?.section_label||(/桩号|编号|名称|位置|路基形式|路线|日期/.test(raw)?'基本信息':/稳定|安全系数|破坏|趋势|成因|投影/.test(raw)?'稳定性与灾害':/处治|防治|防护|治理|监测|养护/.test(raw)?'防护与处治':/坡|岩|土|地层|风化|节理|裂隙|产状/.test(raw)?'坡体与地质':'其他原文信息');if(!groups.has(title))groups.set(title,[]);groups.get(title).push(row);}
      return [...groups].map(([title,items])=>`<section class="attribute-section"><h4>${esc(title)} <small>（${items.length} 项）</small></h4>${items.map(renderRow).join('')}</section>`).join('');
    }
    function fieldOptions(seed) {
      const groups=new Map();
      for(const f of contract.fields.filter(f=>f.selectable||referenceKinds.has(f.collection_kind))){const title=f.section_label||'其他属性';if(!groups.has(title))groups.set(title,[]);groups.get(title).push(f);}
      return [...groups].map(([title,items])=>`<optgroup label="${esc(title)}">${items.map(f=>`<option value="${esc(f.code)}" ${f.code===seed.field_code?'selected':''}>${esc(f.label_path||f.label)}</option>`).join('')}</optgroup>`).join('');
    }
    function recordHTML(row) {
      const spec=contract.fields.find(f=>f.code===row.field_code);
      return `<article class="attribute-record" data-record="${esc(row.record_id)}"><div class="attribute-toolbar"><strong>${esc(fieldLabel(row))}</strong>${referenceKinds.has(row.collection_kind || spec?.collection_kind)?'<span class="library-badge">资料引用，不进入工程研判</span>':''}<span class="library-badge ${row.status==='adopted'&&!row.issues?.length?'':'pending'}">${esc(states[row.status] || row.status)} · 第 ${row.revision} 版</span></div><p class="attribute-value">${esc(text(row.raw_value))} ${esc(row.unit)}</p>${row.effective_revision && row.effective_revision !== row.revision ? `<p class="library-warning">本次修订尚未替代已采用版本。${referenceKinds.has(row.collection_kind || spec?.collection_kind)?'当前引用登记仍采用':'当前研判仍使用'}第 ${row.effective_revision} 版：${esc(text(row.effective_record?.raw_value))}</p>` : ''}${row.item_key?`<p class="small">所属记录 / 重复项：${esc(row.item_key)}</p>`:''}${scopeUI.summary(row.fact_scope)}<details class="attribute-source"><summary>查看来源与原始描述</summary>${sourceHTML(row.source,sourceURL(row.source))}</details>${row.issues?.length?`<p class="library-warning">${row.issues.map(esc).join('；')}</p>`:''}<p class="small muted">录入：${esc(row.recorded_by || row.actor || '')} · ${esc(row.reason)}</p><div class="attribute-actions"><button type="button" data-remove-kind="attribute" data-remove-id="${esc(row.record_id)}">删除…</button><button type="button" class="button secondary" data-edit-record="${esc(row.record_id)}">修正并另存版本</button><button type="button" class="button secondary" data-review-record="${esc(row.record_id)}">核对 / 调整采用状态</button></div><div data-review-host="${esc(row.record_id)}"></div><details class="attribute-history"><summary>版本与核对历史</summary>${(row.history||[]).map(h=>`<p>第 ${h.revision} 版：${esc(text(h.raw_value))} · ${esc(h.recorded_by || h.actor || '')} · ${esc(h.reason)}</p>`).join('')}${(row.reviews||[]).map(r=>`<p>${esc(r.actor)}：${r.decision==='adopt'?'采用':'不采用'} · ${esc(r.reason)}</p>`).join('')||'<p>尚无核对记录。</p>'}</details></article>`;
    }
    function render(message='') {
      editing=null;
      const binding=new URLSearchParams(location.search).get('review_binding');
      const candidates=data.candidates.map((c,i)=>({...c,index:i})).filter(c=>!binding||c.source.binding_id===binding).map(c=>({...c,record:data.records.find(r=>[r,...(r.history||[])].some(v=>v.candidate_reference?.candidate_id===c.candidate_id))}));
      const adopted=data.adopted_records||data.records.filter(r=>r.status==='adopted');
      const pageSize=12,pages=Math.max(1,Math.ceil(candidates.length/pageSize));candidatePage=Math.min(candidatePage,pages-1);
      const visibleCandidates=candidates.slice(candidatePage*pageSize,(candidatePage+1)*pageSize);
      const pager=pages>1?`<nav class="attribute-actions" aria-label="识别值分页"><button class="button secondary" data-candidate-page="${candidatePage-1}" ${candidatePage===0?'disabled':''}>上一页</button><span>第 ${candidatePage+1} / ${pages} 页 · 共 ${candidates.length} 条</span><button class="button secondary" data-candidate-page="${candidatePage+1}" ${candidatePage===pages-1?'disabled':''}>下一页</button></nav>`:'';
      host.innerHTML=`<div class="attribute-toolbar"><h3>边坡属性<span data-help="如何确认属性">从识别值中选取属性，对照原文检查字段、数值、单位和适用部位，保存待核对记录，再确认采用。已采用页显示当前采用版本；修改不会直接覆盖它。</span></h3><button type="button" class="button secondary" data-add-attribute>手动添加属性</button><button type="button" class="button secondary" data-reload-attributes>刷新</button></div>
      <div class="attribute-tabs" role="group" aria-label="属性处理阶段">${[['candidates','识别值',candidates.length],['records','待核对与修改记录',data.records.length],['adopted','已采用属性',adopted.length]].map(([id,label,n])=>`<button data-attribute-tab="${id}" aria-pressed="${section===id}">${label}（${n}）</button>`).join('')}</div>
      <p data-attribute-message role="status">${esc(message)}</p><div data-attribute-editor hidden></div>
      <div data-attribute-group="candidates" ${section==='candidates'?'':'hidden'}><p class="library-next-step">对照原文，选择需要核对的识别值。${binding?'当前显示刚选择的资料。 <button class="button secondary" data-all-candidates>显示本边坡全部资料</button>':''}</p>${pager}${grouped(visibleCandidates,c=>`<article class="attribute-record"><strong>${esc(fieldLabel(c))}</strong><p class="attribute-value">${esc(text(c.raw_value))} ${esc(c.unit)}</p><details class="attribute-source"><summary>查看原文依据</summary>${sourceHTML(c.source,c.pdf_url)}</details>${!c.identity_ready?'<p class="library-warning">所属边坡尚未核对，请展开下方“来源资料与识别原文”，选择并核对所属边坡。</p>':''}${c.issues?.length?`<p class="library-warning">${c.issues.map(esc).join('；')}</p>`:''}${c.record?`<p class="small">已整理为属性记录 · ${esc(states[c.record.status]||c.record.status)}</p><button class="button secondary" data-latest-record="${esc(c.record.record_id)}">查看对应属性</button>`:`<button type="button" class="button" data-use-candidate="${c.index}" ${!c.identity_ready||c.issues?.length?'disabled':''}>核对这项属性</button>`}</article>`)||'<p>没有可核对的识别值。请先关联识别资料，或手动添加属性。</p>'}${pager}</div>
      <div data-attribute-group="records" ${section==='records'?'':'hidden'}><p class="library-next-step">待核对的记录需确认采用，才会进入“已采用属性”。</p><div data-attribute-records>${grouped(data.records,recordHTML)||'<p>尚未整理属性。先从“识别值”选择一项核对。</p>'}</div></div>
      <div data-attribute-group="adopted" ${section==='adopted'?'':'hidden'}>${grouped(adopted,r=>`<article class="attribute-record"><strong>${esc(fieldLabel(r))}</strong><p class="attribute-value">${esc(text(r.raw_value))} ${esc(r.unit)}</p><span class="library-badge">已采用 · 第 ${r.revision} 版</span>${scopeUI.summary(r.fact_scope)}${r.issues?.length?`<p class="library-warning">${r.issues.map(esc).join('；')}</p>`:''}<details><summary>查看采用依据与原文</summary>${sourceHTML(r.source,sourceURL(r.source))}</details><button class="button secondary" data-latest-record="${esc(r.record_id)}">查看或修改记录</button></article>`)||'<p>尚无已采用属性。请先核对识别值，或手动添加属性。</p>'}</div>
      ${data.legacy.length?`<details><summary>旧提取字段（待核对）· ${data.legacy.length} 条</summary>${data.legacy.map(r=>`<p>${esc(r.label||r.field||r.field_code||'原记录')}：${esc((r.field==='review_status' && r.value==='automatic_evidence_validated_not_human_reviewed')?'已通过自动证据检查，尚未人工核对':text(r.value??r.raw_value))}</p>`).join('')}</details>`:''}`;
    }
    function renderPreservingDraft() {
      const draft=host.querySelector('[data-attribute-form]'),previousEditing=editing;
      const reviews=[...host.querySelectorAll('[data-attribute-review]')];
      render();
      if(draft){const editor=host.querySelector('[data-attribute-editor]');editor.hidden=false;editor.append(draft);editing=previousEditing;}
      for(const form of reviews)[...host.querySelectorAll('[data-review-host]')].find(el=>el.dataset.reviewHost===form.dataset.attributeReview)?.append(form);
    }
    function openEditor(record=null,candidate=null) {
      editing={record,candidate};
      const seed=record||candidate||{}, source=seed.source||{kind:data.sources.length?'document_excerpt':'field_observation'}, spec=contract.fields.find(f=>f.code===seed.field_code);
      const kind=referenceKinds.has(spec?.collection_kind)?'reference_registration':source.kind, form=host.querySelector('[data-attribute-editor]');form.hidden=false;
      const format=Array.isArray(seed.raw_value)?'list':typeof seed.raw_value==='number'?'number':typeof seed.raw_value==='boolean'||seed.raw_value&&typeof seed.raw_value==='object'?'json':'text';
      const originalScope=seed.fact_scope || {subject:{part_raw:text(seed.reported_scope?.scope || '')},observation_time:{raw:text(seed.reported_scope?.time || ''),precision:'unknown'},report_time:{raw:text(seed.report_date_raw || ''),precision:'unknown'},scenario:{raw:text(seed.reported_scope?.condition || ''),status:'unknown'}};
      form.innerHTML=`<form data-attribute-form><h4>${record?'修正属性，保留原版本':'新增属性记录'}</h4><label>属性字段<select name="field_code" required><option value="">选择属性</option>${fieldOptions(seed)}</select></label><p class="small muted" data-field-note>${esc(spec?.description||'原文仍待分类或规范化时，先保留原值。')}</p><div class="attribute-grid"><label>原值格式<select name="value_format"><option value="text">原文文字</option><option value="number">数字</option><option value="list">列表（每行一项）</option><option value="json">结构化 JSON</option></select></label><label>单位<input name="unit" value="${esc(seed.unit||'')}"/></label></div><label>原值<textarea name="raw_value" required>${esc(format==='list'?seed.raw_value.join('\n'):text(seed.raw_value))}</textarea></label><label>所属记录 / 重复项标识<input name="item_key" value="${esc(seed.item_key||'')}" placeholder="同一设施或同一次灾害的多项属性用相同标识；不同记录分别填写"/></label><label>资料来源<select name="source_kind"><option value="document_excerpt" ${kind==='document_excerpt'?'selected':''}>归档资料原文</option><option value="field_observation" ${kind==='field_observation'?'selected':''}>人工现场观察</option><option value="reference_registration" ${kind==='reference_registration'?'selected':''}>人工引用登记</option></select></label><fieldset data-origin="document_excerpt"><legend>原文来源</legend><label>已关联资料<select name="binding_id" required><option value="">请选择原件</option>${data.sources.map(s=>`<option value="${esc(s.binding_id)}" ${s.binding_id===source.binding_id?'selected':''}>${esc(s.document)} · ${esc(s.label)}</option>`).join('')}</select></label>${!data.sources.length?'<p class="library-warning">尚无关联原件。可先在资料库关联来源，或选择人工现场观察。</p>':''}<label><span>PDF 页码<span data-help="PDF 页码怎么填">按文件从第一页开始计数，不是页面上印刷的页码。</span></span><input type="number" name="physical_page" min="1" step="1" required value="${esc(source.physical_page||source.references?.[0]?.physical_page||'')}"/></label><label>对应原文<textarea name="quote" required>${esc(source.quote||source.references?.[0]?.quote||'')}</textarea></label>${candidate&&source.references?.length>1?'<p class="small">这条识别值有多处原文依据，将同时保留；下方编辑第一处引句。</p>':''}<a data-open-original target="_blank" rel="noopener" hidden>打开原件核对 ↗</a></fieldset><fieldset data-origin="field_observation"><legend>现场记录</legend><div class="attribute-grid"><label>观察人<input name="observer" required value="${esc(source.observer||'')}"/></label><label>观察日期<input name="observed_at" type="date" required value="${esc(source.observed_at||'')}"/></label></div><label>现场原始描述<textarea name="original_description" required>${esc(source.original_description||'')}</textarea></label></fieldset><fieldset data-origin="reference_registration"><legend>引用登记</legend><p>只登记网址或已归档图件；不抓取、不解译，也不作为工程事实进入研判。</p><div class="attribute-grid"><label>登记人<input name="registrant" required value="${esc(source.registrant||'')}"/></label><label>登记日期<input name="registered_at" type="date" required value="${esc(source.registered_at||'')}"/></label></div><label>登记依据<textarea name="reference_basis" required>${esc(source.basis||'')}</textarea></label><label data-figure-selector hidden>选择已有归档图件（可多选）<select name="figure_refs" multiple>${(data.reference_options?.archived_figures||[]).map((f,i)=>`<option value="${i}" ${!f.identity_ready?'disabled':''} ${Array.isArray(seed.raw_value)&&seed.raw_value.some(v=>v.snapshot_id===f.snapshot_id&&v.index===f.index&&v.binding_id===f.binding_id)?'selected':''}>${esc(f.document)} · 第 ${esc(f.page)} 页 · ${esc(f.caption||'图件')}${!f.identity_ready?' · 归属待核对':''}</option>`).join('')}</select></label><p data-reference-note class="small"></p></fieldset><details data-scope-details open><summary>原始资料的部位、时间和工况</summary>${scopeUI.editor(originalScope,'attribute_scope')}</details><div class="attribute-grid"><label>录入人<input name="actor" required autocomplete="name"/></label><label>录入 / 修正依据<input name="reason" required/></label></div><p class="small muted">保存后请核对并选择是否采用。</p><div class="attribute-actions"><button type="submit" class="button">保存待核对记录</button><button type="button" class="button secondary" data-cancel-attribute>取消</button></div><p data-form-error role="alert" class="attribute-error"></p></form>`;
      form.querySelector('[name=value_format]').value=format;switchField();openOriginal();
      form.scrollIntoView({behavior:'smooth',block:'start'});
    }
    function switchField() {
      const form=host.querySelector('[data-attribute-form]');if(!form)return;
      const spec=contract.fields.find(f=>f.code===form.elements.field_code.value), kind=spec?.collection_kind;
      const reference=referenceKinds.has(kind),attachment=kind==='attachment';
      for(const option of form.elements.source_kind.options)option.disabled=reference ? option.value!=='reference_registration' : option.value==='reference_registration';
      if(reference)form.elements.source_kind.value='reference_registration';
      else if(form.elements.source_kind.value==='reference_registration')form.elements.source_kind.value=data.sources.length?'document_excerpt':'field_observation';
      form.elements.value_format.disabled=reference;
      if(reference)form.elements.value_format.value='list';
      form.elements.unit.disabled=reference;
      form.elements.raw_value.disabled=attachment;form.elements.raw_value.closest('label').hidden=attachment;
      form.elements.figure_refs.disabled=!attachment;form.elements.figure_refs.required=attachment;
      form.querySelector('[data-figure-selector]').hidden=!attachment;
      form.querySelector('[data-reference-note]').textContent=attachment?'仅选择本边坡已归档、归属已核对的图件；没有可选图件时请先关联已有资料。':'原值每行登记一个 http 或 https 网址，仅保存引用，不访问网址。';
      form.querySelector('[data-field-note]').textContent=reference?'此项按资料引用保存，与工程属性分开使用。':spec?.note||'原文仍待分类或规范化时，先保留原值。';
      form.querySelector('[data-scope-details]').hidden=reference;
      switchSource();
    }
    function switchSource() {
      const form=host.querySelector('[data-attribute-form]');if(!form)return;
      for(const fs of form.querySelectorAll('[data-origin]')) {fs.hidden=fs.dataset.origin!==form.elements.source_kind.value;fs.disabled=fs.hidden;}
    }
    function openOriginal() {
      const form=host.querySelector('[data-attribute-form]');if(!form)return;
      const source=data.sources.find(s=>s.binding_id===form.elements.binding_id.value),a=form.querySelector('[data-open-original]');
      a.hidden=!source?.pdf_url;if(source?.pdf_url)a.href=source.pdf_url+'#page='+(Number(form.elements.physical_page.value)||1);
    }
    function reviewEditor(id) {
      const row=data.records.find(r=>r.record_id===id),target=[...host.querySelectorAll('[data-review-host]')].find(el=>el.dataset.reviewHost===id);
      target.innerHTML=`<form class="attribute-review" data-attribute-review="${esc(id)}" data-record-revision="${row.revision}"><label>采用意见<select name="decision" required><option value="">请选择</option><option value="adopt">采用此版本</option><option value="reject">不采用此版本</option></select></label><div class="attribute-grid"><label>核对人<input name="actor" required/></label><label>核对依据<input name="reason" required/></label></div><label class="confirm"><input name="confirmed" type="checkbox" required/>已核对原值、来源、部位与时段；采用仅针对本条第 ${row.revision} 版。</label><button type="submit" class="button secondary">保存核对记录</button><p data-form-error class="attribute-error" role="alert"></p></form>`;
    }
    host.addEventListener('input',event=>{if(event.target.name==='physical_page')openOriginal();});
    host.addEventListener('change',event=>{if(event.target.name==='source_kind')switchSource();if(event.target.name==='field_code')switchField();if(['binding_id','physical_page'].includes(event.target.name))openOriginal();});
    host.addEventListener('click',event=>{
      if(saving)return;
      const paging=event.target.closest('[data-candidate-page]');
      if(paging){candidatePage=Number(paging.dataset.candidatePage);renderPreservingDraft();host.scrollIntoView({block:'start'});return;}
      const tab=event.target.closest('[data-attribute-tab]'),latest=event.target.closest('[data-latest-record]');
      if(tab||latest){section=latest?'records':tab.dataset.attributeTab;renderPreservingDraft();if(latest)[...host.querySelectorAll('[data-record]')].find(r=>r.dataset.record===latest.dataset.latestRecord)?.scrollIntoView({block:'nearest'});return;}
      if(event.target.closest('[data-all-candidates]')){const url=new URL(location.href);url.searchParams.delete('review_binding');history.replaceState(null,'',url);candidatePage=0;renderPreservingDraft();return;}
      if(event.target.closest('[data-add-attribute]'))openEditor();
      if(event.target.closest('[data-reload-attributes]'))load('',true).catch(e=>error(e.message));
      if(event.target.closest('[data-cancel-attribute]')){host.querySelector('[data-attribute-editor]').hidden=true;editing=null;}
      const edit=event.target.closest('[data-edit-record]'),candidate=event.target.closest('[data-use-candidate]'),review=event.target.closest('[data-review-record]');
      if(edit)openEditor(data.records.find(r=>r.record_id===edit.dataset.editRecord));
      if(candidate)openEditor(null,data.candidates[Number(candidate.dataset.useCandidate)]);
      if(review)reviewEditor(review.dataset.reviewRecord);
    });
    host.addEventListener('submit',async event=>{
      const form=event.target;if(!form.matches('[data-attribute-form],[data-attribute-review]'))return;
      event.preventDefault();if(saving||!form.reportValidity())return;
      const values=new FormData(form),body={slope_id:slope.id,version:data.version,actor:values.get('actor'),reason:values.get('reason')};
      const button=form.querySelector('[type=submit]');saving=true;button.disabled=true;form.querySelector('[data-form-error]').textContent='';
      try {
        if(form.matches('[data-attribute-review]')) {
          const row=data.records.find(r=>r.record_id===form.dataset.attributeReview);
          Object.assign(body,{operation:'review',record_id:row.record_id,record_revision:Number(form.dataset.recordRevision),review_revision:row.review_revision,decision:values.get('decision'),confirmed:values.has('confirmed')});
        } else {
          let raw=values.get('raw_value');const selectedSpec=contract.fields.find(f=>f.code===values.get('field_code'));const format=referenceKinds.has(selectedSpec?.collection_kind)?'list':values.get('value_format');
          if(selectedSpec?.collection_kind==='attachment')raw=[...form.elements.figure_refs.selectedOptions].map(o=>{const f=data.reference_options.archived_figures[Number(o.value)];return {binding_id:f.binding_id,snapshot_id:f.snapshot_id,index:f.index};});
          if(format==='number'){if(!raw.trim()||!Number.isFinite(Number(raw)))throw new Error('请输入有效数字，未知请改用原文文字保存。');raw=Number(raw);}
          if(format==='list'&&!Array.isArray(raw))raw=raw.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
          if(format==='json'){try{raw=JSON.parse(raw);}catch(_){throw new Error('结构化原值不是有效 JSON。也可改用原文文字保存。');}}
          const origin=values.get('source_kind');let source;
          if(origin==='reference_registration')source={kind:origin,registrant:values.get('registrant'),registered_at:values.get('registered_at'),basis:values.get('reference_basis')};
          else if(origin==='field_observation')source={kind:origin,observer:values.get('observer'),observed_at:values.get('observed_at'),original_description:values.get('original_description')};
          else {const row=data.sources.find(s=>s.binding_id===values.get('binding_id'));if(!row)throw new Error('请选择已关联原件。');source={kind:origin,binding_id:row.binding_id,source_hash:row.source_hash,snapshot_id:row.snapshot_id,physical_page:Number(values.get('physical_page')),quote:values.get('quote')};
            const previous=editing.candidate?.source||editing.record?.source;
            if(previous?.binding_id===source.binding_id&&previous.references?.length>1)source.references=[{physical_page:source.physical_page,quote:source.quote},...previous.references.slice(1)];}
          Object.assign(body,{operation:'append',field_code:values.get('field_code'),raw_value:raw,unit:values.get('unit')||'',item_key:values.get('item_key'),source,fact_scope:referenceKinds.has(selectedSpec?.collection_kind)?{}:scopeUI.read(form.querySelector('.scope-editor'),slope.id)});
          if(editing.record)Object.assign(body,{supersedes_record_id:editing.record.record_id,record_revision:editing.record.revision});
          if(editing.candidate)body.candidate_id=editing.candidate.candidate_id;
        }
        const saved=await requestJson(endpoint,{method:'POST',body});section=body.operation==='review'&&body.decision==='adopt'?'adopted':'records';await load(body.operation==='review'?(body.decision==='adopt'?'已确认采用，已采用属性已更新。':'已标记不采用。'):'已保存待核对记录。请在下方确认采用或不采用。');if(body.operation==='append'&&saved.record)reviewEditor(saved.record.record_id);document.dispatchEvent(new CustomEvent('attributes-changed'));
      } catch(e) {if(form.isConnected)form.querySelector('[data-form-error]').textContent=e.message;else error(e.message);}
      finally {saving=false;if(button.isConnected)button.disabled=false;}
    });
    host.innerHTML='<p>正在读取属性记录…</p>';
    try{await load();}catch(e){host.innerHTML=`<h3>边坡属性<span data-help="核对与采用">新增或修改的值需要核对。选择“采用”后，才可作为新评估的依据。</span></h3><p data-attribute-message class="attribute-error" role="alert">${esc(e.message)}</p><button type="button" class="button secondary" data-reload-attributes>重新读取</button>`;}
  }
  window.SlopeKGAttributes={mount};
})();

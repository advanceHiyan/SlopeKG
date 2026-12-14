(function () {
  'use strict';
  const {getJson, requestJson, escapeHtml: esc} = window.SlopeKGApi;
  const scopeUI = window.SlopeKGEvidenceScope;
  const endpoint = '/api/slope-library/attributes';
  const text = value => typeof value === 'object' ? JSON.stringify(value, null, 2) : String(value ?? '');
  const referenceKinds = new Set(['attachment','external_reference']);
  function sourceHTML(source, pdfURL) {
    if (source.kind === 'reference_registration') return `<strong>人工引用登记 · 非工程事实</strong><p>登记人：${esc(source.registrant)} · 日期：${esc(source.registered_at)}</p><blockquote>${esc(source.basis)}</blockquote>`;
    if (source.kind === 'field_observation') return `<strong>人工现场记录</strong><p>观察人：${esc(source.observer)} · 观察日期：${esc(source.observed_at)} · 录入人：${esc(source.recorded_by || '')}</p><blockquote>${esc(source.original_description)}</blockquote>`;
    const refs = source.references || [{physical_page:source.physical_page,quote:source.quote}];
    return `<strong>归档资料原文</strong>${refs.map(r=>`<blockquote>第 ${esc(r.physical_page)} 页：${esc(r.quote)}</blockquote>`).join('')}${pdfURL?`<a href="${esc(pdfURL)}#page=${Number(refs[0]?.physical_page)||1}" target="_blank" rel="noopener">打开原件 ↗</a>`:''}`;
  }
  async function mount(host, slope, batchLink) {
    let data, contract, editing = null, saving = false, loading = false;
    host.className = 'attribute-panel'; host.id = 'attributes';
    const error = message => {const el=host.querySelector('[data-attribute-message]'); if(el){el.textContent=message;el.className='attribute-error';}};
    const sourceURL = source => data.sources.find(s=>s.binding_id===source.binding_id)?.pdf_url || '';
    async function load() {
      if(loading || saving)return;
      loading=true;
      try {
        const [view, dictionary] = await Promise.all([getJson(endpoint+'?'+new URLSearchParams({slope_id:slope.id})), contract ? Promise.resolve(null) : getJson('/api/attribute-dictionary')]);
        if (!host.isConnected) return;
        contract=contract || dictionary.compiled_contract;
        if (!contract?.fields) throw new Error('属性字典尚未提供通用采集契约，请刷新服务后重试。');
        applyView(view);
      } finally {loading=false;}
    }
    function applyView(view, savedForm=null, message='') {
      if(view.slope_id && view.slope_id!==slope.id)throw new Error('收到的档案与当前边坡不符，请重新读取。');
      // Reuse live forms so a successful save only clears the submitted draft.
      const draft=host.querySelector('[data-attribute-form]'), previous=editing;
      const reports=[...host.querySelectorAll('[data-report-form]')].filter(form=>form!==savedForm);
      const keepAttribute=draft && draft!==savedForm;
      if (keepAttribute || reports.length) message+=(savedForm?'其余草稿已保留。':'已刷新并保留草稿，请核对后再保存。');
      data=view;
      render(message);
      if(keepAttribute){
        const editor=host.querySelector('[data-attribute-editor]');
        editor.hidden=false;editor.append(draft);editing=previous;
        if (previous.record && !data.records.some(r=>r.record_id===previous.record.record_id && r.revision===previous.record.revision)) {
          draft.querySelector('[type=submit]').disabled=true;
          draft.querySelector('[data-form-error]').textContent='原属性已变化。请复制所需内容，取消编辑后重新核对。';
        }
      }
      for (const form of reports) {
        const id=form.dataset.reportForm, row=data.records.find(r=>r.record_id===id);
        const target=[...host.querySelectorAll('[data-report-host]')].find(el=>el.dataset.reportHost===id);
        const stale=!target || row?.revision!==Number(form.dataset.recordRevision) ||
          (row.review_revision || 0)!==Number(form.dataset.reviewRevision);
        if(!savedForm || stale)form.elements.confirmed.checked=false;
        if(stale){
          form.querySelector('[type=submit]').disabled=true;
          form.querySelector('[data-form-error]').textContent='原上报已变化或已处理。草稿仅供复制，请关闭后重新核对。';
        } else if(!savedForm)form.querySelector('[data-form-error]').textContent='';
        (target || host).append(form);
        if(target)target.closest('[data-reports]').open=true;
      }
    }
    const specFor = row => contract.fields.find(f=>f.code===row.field_code);
    const fieldLabel = row => specFor(row)?.label_path || specFor(row)?.label || row.field_label || row.field_code;
    const isReport = row => row.status==='pending' && row.is_field_report;
    function grouped(rows, renderRow) {
      const order=new Map(contract.fields.map((f,i)=>[f.code,i]));
      const groups=new Map();
      for(const row of [...rows].sort((a,b)=>(order.get(a.field_code)??Infinity)-(order.get(b.field_code)??Infinity))){
        const title=specFor(row)?.section_label || '其他属性';
        if(!groups.has(title))groups.set(title,[]);
        groups.get(title).push(row);
      }
      return [...groups].map(([title,items])=>{
        const records=items.map(renderRow).join('');
        const common=items.every(x=>x.field_code==='route_name' || x.field_code?.startsWith('administrative_division.'));
        if(common && !items.some(x=>x.issues?.length)) {
          return `<details class="route-attributes"><summary>${items.map(x=>esc(text(x.raw_value))).join(' · ')}</summary>${records}</details>`;
        }
        return `<section class="attribute-section"><h4>${esc(title)} <small>（${items.length} 项）</small></h4>${records}</section>`;
      }).join('');
    }
    function fieldOptions(seed) {
      const groups=new Map();
      for(const f of contract.fields.filter(f=>f.selectable||referenceKinds.has(f.collection_kind))){const title=f.section_label||'其他属性';if(!groups.has(title))groups.set(title,[]);groups.get(title).push(f);}
      return [...groups].map(([title,items])=>`<optgroup label="${esc(title)}">${items.map(f=>`<option value="${esc(f.code)}" ${f.code===seed.field_code?'selected':''}>${esc(f.label_path||f.label)}</option>`).join('')}</optgroup>`).join('');
    }
    function metadata(row) {
      const s=row.fact_scope || {}, values=[
        ['部位',s.subject?.part_raw], ['观测时间',s.observation_time?.raw || s.observation_time?.start],
        ['报告时间',s.report_time?.raw || s.report_time?.start], ['工况',s.scenario?.raw]
      ];
      return values.filter(([,v])=>v).map(([name,v])=>`<span>${name} · ${esc(v)}</span>`).join('');
    }
    function changeLog(item) {
      const labels = {raw_value:'原值',unit:'单位',item_key:'部位标识',fact_scope:'适用范围',source:'来源',
        candidate:'识别依据',identity_revision:'边坡信息',dictionary_fingerprint:'字典依据'};
      const describe = (key, value, side) => {
        if (value == null || value === '') return '未填';
        if (key === 'candidate') return value.candidate_id?'<details><summary>识别项编号</summary>'+esc(value.candidate_id)+'</details>':'无';
        if (key === 'source') {
          const name=data.sources.find(s=>s.binding_id===value.binding_id)?.document;
          return (name ? esc(name) + ' ' : '') + sourceHTML(value,sourceURL(value));
        }
        if (key === 'fact_scope') {
          const parts=[value.subject?.part_raw,value.observation_time?.raw,value.report_time?.raw,value.scenario?.raw,value.note].filter(Boolean);
          return esc(parts.join(' · ')) + '<details><summary>完整范围</summary><pre>'+esc(text(value))+'</pre></details>';
        }
        if(key==='supporting_sources')return value.map(s=>esc(s.document)+sourceHTML(s,sourceURL(s))).join('')||'无';
        const unit=key==='raw_value'?(item.changes.unit?.[side] ?? item.unit):'';
        return esc(text(value))+(unit?' '+esc(unit):'');
      };
      labels.supporting_sources='补充依据';
      const title=[item.field,item.part,item.scenario].filter(Boolean).join(' · ');
      return '<div class="attr-change"><p><strong>'+esc(title)+'</strong></p>'+
        Object.entries(item.changes).map(([k,d])=>'<div>'+esc(labels[k]||k)+' · '+describe(k,d.before,'before')+' → '+describe(k,d.after,'after')+'</div>').join('')+
        '<p class="small">'+esc(item.at ? new Date(item.at).toLocaleString('zh-CN') : '')+' · '+esc(item.actor)+' · '+esc(item.reason)+'</p></div>';
    }
    function renderRecord(row) {
      const id=esc(row.record_id),source=row.source,latest=data.records.find(x=>x.record_id===row.record_id) || row;
      const current=latest.revision===row.revision;
      const page=source.physical_page||source.references?.[0]?.physical_page;
      const ref=source.kind==='field_observation'?'现场记录':source.kind==='reference_registration'?'引用信息':page?'第 '+page+' 页':'原文';
      const part=row.fact_scope?.subject?.part_raw;
      const history=(latest.changes || []).map(changeLog).join('');
      const log=(row.reviews||[]).map(r=>`<p>${esc(r.at?.slice(0,10))} ${esc(r.actor)} · ${r.decision==='adopt'?'采用':'不采用'}${r.reason!==row.reason?' · '+esc(r.reason):''}</p>`).join('');
      return `<article class="attribute-record" data-record="${id}">
        <div class="attribute-line">
          <div><strong>${esc(fieldLabel(row)?.replace(/^([^/]+) \/ 数值$/,'$1'))}</strong>${part && part!=='报告所列路段'?`<small>${esc(part)}</small>`:''}</div>
          <div class="attribute-value">${esc(text(row.raw_value))} ${esc(row.unit)}</div>
          ${current&&!isReport(row)?`<button type="button" class="attr-action" data-edit-record="${id}">${row.status==='adopted'?'编辑':'重新核对'}</button>`:''}
        </div>
        ${referenceKinds.has(row.collection_kind)?'<small>资料引用，不进入工程研判</small>':''}
        ${row.issues?.length?`<p class="library-warning">${row.issues.map(esc).join('，')}</p>`:''}
        ${row.effective_revision && row.effective_revision!==row.revision?`<p class="small">当前采用 · ${esc(text(row.effective_record?.raw_value))} ${esc(row.effective_record?.unit)}</p>`:''}
        <details class="attribute-source"><summary>${esc(ref)} · 详情</summary>
          ${sourceHTML(source,sourceURL(source))}
          ${(row.supporting_sources||[]).map(s=>'<p>补充依据 · '+esc(s.document)+'</p>'+sourceHTML(s,sourceURL(s))).join('')}
          <div class="attr-meta">${metadata(row)}</div>
          <p class="small muted">${esc(row.recorded_by || row.actor)} · ${esc(row.reason)}</p>
          ${row.reviews?.length>1 ? `<details><summary>处理记录</summary>${log}</details>`:''}
          ${current?`<div class="attribute-actions"><button class="attr-action danger" data-remove-kind="attribute" data-remove-id="${id}">删除这项属性…</button></div>`:''}
        </details>
        ${current&&history ? `<details class="attribute-source"><summary>修改记录（${latest.changes.length}）</summary>${history}</details>`:''}
        ${current&&isReport(row)?`<button class="button secondary" data-handle-report="${id}">处理现场上报</button><div data-report-host="${id}"></div>`:''}
      </article>`;
    }
    function render(message='') {
      editing=null;
      const adopted=data.adopted_records;
      const reports=data.records.filter(isReport);
      const archived=data.records.filter(r=>r.status!=='adopted'&&!isReport(r));
      const target=batchLink ? batchLink(slope.id,'add') : './library-batch.html?'+new URLSearchParams({slope_id:slope.id,view:'add'});
      host.innerHTML=`<div class="attribute-toolbar"><h3>档案属性</h3>
        ${data.sources.length?`<a class="button secondary" data-batch-view="add" ${target?`href="${esc(target)}"`:'aria-disabled="true"'}>补充资料</a>`:''}
        <button type="button" class="button secondary" data-add-attribute>手动添加属性</button></div>
        <p data-attribute-message role="status">${esc(message)}</p><div data-attribute-editor hidden></div>
        <div data-attribute-group="adopted">${grouped(adopted,renderRecord) || '<p class="attribute-empty">暂未填写属性。已有的原件可在下方查看。</p>'}</div>
        ${reports.length?`<details class="archive-extra" data-reports><summary>现场上报（${reports.length}）</summary>${reports.map(renderRecord).join('')}</details>`:''}
        ${archived.length?`<details class="archive-extra" data-archive><summary>未入档的历史资料</summary>${archived.map(renderRecord).join('')}</details>`:''}
        ${data.legacy.length?`<details class="archive-extra"><summary>旧档案资料</summary>${data.legacy.map(r=>`<p>${esc(r.label||r.field||r.field_code||'原记录')} · ${esc(text(r.value??r.raw_value))}</p>`).join('')}</details>`:''}`;
    }
    function openEditor(record=null) {
      if(editing){error('请先保存或取消正在编辑的内容。');host.querySelector('[data-attribute-editor]').scrollIntoView({block:'start'});return;}
      editing={record};
      const seed=record||{}, source=seed.source||{kind:data.sources.length?'document_excerpt':'field_observation'}, spec=contract.fields.find(f=>f.code===seed.field_code);
      const kind=referenceKinds.has(spec?.collection_kind)?'reference_registration':source.kind, form=host.querySelector('[data-attribute-editor]');form.hidden=false;
      const format=Array.isArray(seed.raw_value)?'list':typeof seed.raw_value==='number'?'number':typeof seed.raw_value==='boolean'||seed.raw_value&&typeof seed.raw_value==='object'?'json':'text';
      const originalScope=seed.fact_scope || {};
      form.innerHTML=`<form data-attribute-form><h4>${record?'编辑属性':'手动添加属性'}</h4>
        <label>属性字段<select name="field_code" required><option value="">选择属性</option>${fieldOptions(seed)}</select></label><p class="small muted" data-field-note>${esc(spec?.description||'')}</p>
        <div class="attribute-grid">
        <details data-format><summary>更多格式</summary><label>原值格式<select name="value_format"><option value="text">原文文字</option><option value="number">数字</option><option value="list">列表（每行一项）</option><option value="json">结构化 JSON</option></select></label></details>
        <label>单位<input name="unit" value="${esc(seed.unit||'')}"/></label></div>
        <label>原值<textarea name="raw_value" required>${esc(format==='list'?seed.raw_value.join('\n'):text(seed.raw_value))}</textarea></label>
        <label data-repeated>所属设施或记录名称<input name="item_key" value="${esc(seed.item_key||'')}" placeholder="同一设施或同一次灾害的多项属性用相同标识；不同记录分别填写"/></label>
        <label>资料来源<select name="source_kind"><option value="document_excerpt" ${kind==='document_excerpt'?'selected':''}>归档资料原文</option><option value="field_observation" ${kind==='field_observation'?'selected':''}>人工现场观察</option><option value="reference_registration" ${kind==='reference_registration'?'selected':''}>人工引用登记</option></select></label>
        <fieldset data-origin="document_excerpt"><legend>原文来源</legend>
        <label>已关联资料<select name="binding_id" required><option value="">请选择原件</option>${data.sources.map(s=>`<option value="${esc(s.binding_id)}" ${s.binding_id===source.binding_id?'selected':''}>${esc(s.document)} · ${esc(s.label)}</option>`).join('')}</select></label>${!data.sources.length?'<p class="library-warning">尚无关联原件。可先在资料库关联来源，或选择人工现场观察。</p>':''}<label><span>PDF 页码<span data-help="PDF 页码怎么填">按文件从第一页开始计数，不是页面上印刷的页码。</span></span><input type="number" name="physical_page" min="1" step="1" required value="${esc(source.physical_page||source.references?.[0]?.physical_page||'')}"/></label>
        <label>对应原文<textarea name="quote" required>${esc(source.quote||source.references?.[0]?.quote||'')}</textarea></label>${source.references?.length>1?'<p class="small">同时保留其他引句，此处可编辑第一条。</p>':''}<a data-open-original target="_blank" rel="noopener" hidden>打开原件 ↗</a></fieldset>
        <fieldset data-origin="field_observation"><legend>现场记录</legend>
        <div class="attribute-grid">
        <label>观察人<input name="observer" required value="${esc(source.observer||'')}"/></label>
        <label>观察日期<input name="observed_at" type="date" required value="${esc(source.observed_at||'')}"/></label></div>
        <label>现场原始描述<textarea name="original_description" required>${esc(source.original_description||'')}</textarea></label></fieldset>
        <fieldset data-origin="reference_registration"><legend>引用登记</legend><p>只登记网址或已归档图件；不抓取、不解译，也不作为工程事实进入研判。</p>
        <div class="attribute-grid">
        <label>登记人<input name="registrant" required value="${esc(source.registrant||'')}"/></label>
        <label>登记日期<input name="registered_at" type="date" required value="${esc(source.registered_at||'')}"/></label></div>
        <label>登记依据<textarea name="reference_basis" required>${esc(source.basis||'')}</textarea></label>
        <label data-figure-selector hidden>选择已有归档图件（可多选）<select name="figure_refs" multiple>${(data.reference_options?.archived_figures||[]).map((f,i)=>`<option value="${i}" ${!f.identity_ready?'disabled':''} ${Array.isArray(seed.raw_value)&&seed.raw_value.some(v=>v.snapshot_id===f.snapshot_id&&v.index===f.index&&v.binding_id===f.binding_id)?'selected':''}>${esc(f.document)} · 第 ${esc(f.page)} 页 · ${esc(f.caption||'图件')}${!f.identity_ready?' · 归属待核对':''}</option>`).join('')}</select></label><p data-reference-note class="small"></p></fieldset><details data-scope-details><summary>部位、时间和工况</summary>${scopeUI.editor(originalScope,'attribute_scope')}</details>
        <div class="attribute-grid">
        <label>录入人<input name="actor" required autocomplete="name"/></label>
        <label>填写依据<input name="reason" required/></label></div><p class="small muted">请确认数值、来源和适用部位。保存后直接更新档案，修改会留痕。</p>
        <div class="attribute-actions"><button type="submit" class="button">确认保存到档案</button><button type="button" class="button secondary" data-cancel-attribute>取消</button></div><p data-form-error role="alert" class="attribute-error"></p></form>`;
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
      form.querySelector('[data-repeated]').hidden=!spec?.repeat_path;
      if(!editing.record)form.elements.unit.value=spec?.unit||'';
      else for(const item of form.elements.field_code.options)item.disabled=item.value!==editing.record.field_code;
      form.elements.value_format.disabled=reference;
      form.querySelector('[data-format]').hidden=reference;
      if(reference)form.elements.value_format.value='list';
      form.elements.unit.disabled=reference;
      form.elements.raw_value.disabled=attachment;form.elements.raw_value.closest('label').hidden=attachment;
      form.elements.figure_refs.disabled=!attachment;form.elements.figure_refs.required=attachment;
      form.querySelector('[data-figure-selector]').hidden=!attachment;
      form.querySelector('[data-reference-note]').textContent=attachment?'仅选择本边坡已归档、归属已核对的图件；没有可选图件时请先关联已有资料。':'原值每行登记一个 http 或 https 网址，仅保存引用，不访问网址。';
      form.querySelector('[data-field-note]').textContent=reference?'此项按资料引用保存，与工程属性分开使用。':spec?.note||'';
      form.querySelector('[data-scope-details]').hidden=reference;
      switchSource();
    }
    function switchSource() {
      const form=host.querySelector('[data-attribute-form]');if(!form)return;
      if(form.elements.source_kind.value==='field_observation')form.querySelector('[data-scope-details]').open=true;
      for(const fs of form.querySelectorAll('[data-origin]')) {fs.hidden=fs.dataset.origin!==form.elements.source_kind.value;fs.disabled=fs.hidden;}
    }
    function openOriginal() {
      const form=host.querySelector('[data-attribute-form]');if(!form)return;
      const source=data.sources.find(s=>s.binding_id===form.elements.binding_id.value),a=form.querySelector('[data-open-original]');
      a.hidden=!source?.pdf_url;if(source?.pdf_url)a.href=source.pdf_url+'#page='+(Number(form.elements.physical_page.value)||1);
    }
    function reportEditor(id) {
      const row=data.records.find(r=>r.record_id===id),target=[...host.querySelectorAll('[data-report-host]')].find(el=>el.dataset.reportHost===id);
      if(target.querySelector('form')){target.querySelector('select').focus();return;}
      target.innerHTML=`<form class="report-form" data-report-form="${esc(id)}" data-record-revision="${row.revision}" data-review-revision="${row.review_revision || 0}"><label>处理意见<select name="decision" required><option value="">请选择</option><option value="adopt">加入档案</option><option value="reject">不采用这条上报</option></select></label><div class="attribute-grid"><label>处理人<input name="actor" required/></label><label>处理依据<input name="reason" required/></label></div><label class="confirm"><input name="confirmed" type="checkbox" required/>已确认现场记录、部位与日期。</label><button type="submit" class="button secondary">确认处理</button> <button type="button" class="button secondary" data-cancel-report>取消处理</button><p data-form-error class="attribute-error" role="alert"></p></form>`;
    }
    host.addEventListener('input',event=>{if(event.target.name==='physical_page')openOriginal();});
    host.addEventListener('change',event=>{if(event.target.name==='source_kind')switchSource();if(event.target.name==='field_code')switchField();if(['binding_id','physical_page'].includes(event.target.name))openOriginal();});
    host.addEventListener('click',event=>{
      if(saving)return;
      if(event.target.closest('[data-add-attribute]'))openEditor();
      if(event.target.closest('[data-reload-attributes]'))load().catch(e=>error(e.message));
      if(event.target.closest('[data-cancel-report]'))event.target.closest('form').remove();
      if(event.target.closest('[data-cancel-attribute]')){const editor=host.querySelector('[data-attribute-editor]');editor.hidden=true;editor.replaceChildren();editing=null;}
      const edit=event.target.closest('[data-edit-record]'),review=event.target.closest('[data-handle-report]');
      if(edit)openEditor(data.records.find(r=>r.record_id===edit.dataset.editRecord));
      if(review)reportEditor(review.dataset.handleReport);
    });
    host.addEventListener('submit',async event=>{
      const form=event.target;if(!form.matches('[data-attribute-form],[data-report-form]'))return;
      event.preventDefault();if(saving||loading||form.querySelector('[type=submit]').disabled||!form.reportValidity())return;
      const values=new FormData(form),body={slope_id:slope.id,version:data.version,actor:values.get('actor'),reason:values.get('reason')};
      const button=form.querySelector('[type=submit]');saving=true;button.disabled=true;form.querySelector('[data-form-error]').textContent='';
      try {
        if(form.matches('[data-report-form]')) {
          const row=data.records.find(r=>r.record_id===form.dataset.reportForm);
          Object.assign(body,{operation:'handle_report',record_id:row.record_id,record_revision:Number(form.dataset.recordRevision),review_revision:row.review_revision,decision:values.get('decision'),confirmed:values.has('confirmed')});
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
            const previous=editing.record?.source;
            if(previous?.binding_id===source.binding_id&&previous.references?.length>1)source.references=[{physical_page:source.physical_page,quote:source.quote},...previous.references.slice(1)];}
          Object.assign(body,{operation:'save_adopted',confirmed:true,field_code:values.get('field_code'),raw_value:raw,unit:values.get('unit')||'',item_key:values.get('item_key'),source,fact_scope:referenceKinds.has(selectedSpec?.collection_kind)?{}:scopeUI.read(form.querySelector('.scope-editor'),slope.id)});
          if(editing.record)Object.assign(body,{record_id:editing.record.record_id,record_revision:editing.record.revision});
        }
        const saved=await requestJson(endpoint,{method:'POST',body});
        if(!host.isConnected)return;
        applyView(saved,form,body.decision==='reject'?'记录已保留，未加入档案。':'已保存到档案。');
        host.scrollIntoView({block:'nearest'});
        document.dispatchEvent(new CustomEvent('attributes-changed'));
      } catch(e) {if(!form.isConnected){error(e.message);return;}
        const alert=form.querySelector('[data-form-error]');
        alert.textContent=e.payload?.error || e.message;
        if(e.status===409)alert.insertAdjacentHTML('beforeend',' <button type="button" data-reload-attributes class="button secondary">刷新并保留填写内容</button>');}
      finally {saving=false;if(button.isConnected)button.disabled=false;}
    });
    host.innerHTML='<p>正在读取属性记录…</p>';
    try{await load();}catch(e){host.innerHTML=`<h3>档案属性</h3><p data-attribute-message class="attribute-error" role="alert">${esc(e.message)}</p><button type="button" class="button secondary" data-reload-attributes>重新读取</button>`;}
  }
  window.SlopeKGAttributes={mount};
})();

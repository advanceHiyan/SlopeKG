(function () {
  'use strict';
  const {getJson, requestJson, escapeHtml:esc} = window.SlopeKGApi;
  const endpoint = '/api/slope-library/attributes';
  const stages = {unknown:'未说明',current:'现状',design:'设计',as_built:'竣工',historical:'历史'};
  const roles = {unknown:'未说明',observed:'观测',computed:'计算',requirement:'要求',design:'设计',judgement:'评价'};
  const kinds = {boolean:'是或否',number:'数值',integer:'整数',date:'日期',datetime:'日期和时间',string:'文字',enum:'选项',uri:'网址',file_ref:'归档图件'};
  const isReference = spec => ['attachment','external_reference'].includes(spec.collection_kind);
  const label = spec => spec.label_path || spec.label;
  const present = v => v != null && v !== '' && (!Array.isArray(v) || v.length > 0);
  const listType = spec => spec.data_type?.startsWith('array<');
  const scopeTime = time => time?.raw || [time?.start,time?.end!==time?.start && time?.end].filter(Boolean).join(' 至 ');
  const asText = value => Array.isArray(value) ? value.map(asText).join('、') :
    typeof value==='boolean' ? (value ? '是' : '否') : String(value ?? '');
  const unitName = unit => unit==='degree' ? '°' : unit;
  const unitText = (raw, unit) => {
    const value = asText(raw);
    const suffix=unitName(unit);
    if (!suffix || !value || unit==='1' || unit==='坡比' || value.trim().endsWith(suffix)) return value;
    return value+(['°','%'].includes(suffix)?'':' ')+suffix;
  };

  // Shared with the settings preview. Editable prose never controls the form.
  function bounds(limits) {
    return [
      present(limits.minimum) && '最小值 '+limits.minimum,
      present(limits.maximum) && '最大值 '+limits.maximum,
      present(limits.exclusive_minimum) && '大于 '+limits.exclusive_minimum,
      present(limits.exclusive_maximum) && '小于 '+limits.exclusive_maximum,
      limits.maximum_expression==='current_year' && '不晚于本年',
      limits.format_hint
    ].filter(Boolean).join(' · ');
  }
  function fieldHelp(spec) {
    const type = spec.data_type?.replace(/^array<(.+)>$/, '$1');
    const rules = [
      kinds[type] && (listType(spec)?'多项':'')+kinds[type],
      spec.unit && spec.unit!=='1' && '标准单位 '+unitName(spec.unit),
      spec.units?.length && '可用单位 '+spec.units.map(unitName).join('、'),
      bounds(spec.constraints || {}),
      ...Object.entries(spec.unit_constraints || {}).map(([unit,c])=>unitName(unit)+'　'+bounds(c)),
      spec.repeat_path && '同类对象可分开填写'
    ].filter(Boolean);
    return [
      `<p class="attribute-description">${esc(spec.description || '尚未填写说明。')}</p>`,
      rules.length && `<p>${esc(rules.join(' · '))}</p>`,
      spec.enum?.length && `<p>可选值　${esc(asText(spec.enum))}</p>`,
      spec.condition_label && `<p>适用条件　${esc(spec.condition_label)}</p>`
    ].filter(Boolean).join('');
  }

  function normalizedText(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return '';
    const amount = value.range?.join('～') ?? value.ratio?.join('∶') ?? value.value;
    if (!present(amount)) return '';
    const prefix = [value.stat, value.about && '约', value.op].filter(Boolean).join('');
    return unitText(prefix + amount, value.unit);
  }

  function scopeLabel(parts,shown='',condition='') {
    return window.SlopeKGApi.compactScope(parts,[shown],condition);
  }

  // A name in the source (e.g. W1) can recur under two different parents or predate a correction.
  function ownerLabel(view,subjectId,key,condition='') {
    const subject=subjectId && view.subjects?.find(s=>s.id===subjectId);
    const path=subject && (subject.display_path || subject.label);
    return path || window.SlopeKGApi.compactScope([key],[condition],condition) || key || '';
  }

  const measures = {metric:'测项',direction:'方向',type:'读数类型',basis:'基准说明',datum:'基准值',start:'起算时间'};
  function scopeText(scope={},key='',brief=false,view={}) {
    const part=scope.subject?.part_raw || (scope.scope_kind==='whole' ? '整坡' : '');
    return scopeLabel([part, scope.scenario?.key, stages[scope.stage] && scope.stage!=='unknown' && stages[scope.stage],
      scope.calculation_unit && '计算单元 '+scope.calculation_unit,
      scope.related_subjects?.length && '组合成员 '+scope.related_subjects.map(id=>ownerLabel(view,id,'') || '原对象已缺失').join('、'),
      roles[scope.role] && scope.role!=='unknown' && roles[scope.role],scope.mode,scope.method,scope.topic,scope.parameter_kind,scope.measure_kind,scope.symbol,
      ...Object.entries(measures).map(([k,title])=>scope.measurement?.[k] && title+' '+scope.measurement[k]),
      scope.scenario?.status==='not_applicable'?(!brief && '工况不适用'):scope.scenario?.raw,scopeTime(scope.observation_time),scope.note],key,scope.scenario?.raw);
  }

  const compact = text => text.normalize('NFKC').toLowerCase().replace(/\s/g,'');
  function matchesField(query,spec,owner,scope,value) {
    const name=compact(label(spec));
    if ([name,spec.section_label,owner,scope,value].some(s=>s && compact(s).includes(query))) return true;
    // “稳定系数”也能找到“稳定性 / 计算系数”。数字和对象名只做连续匹配。
    if (!/^[\p{Script=Han}]{3,}$/u.test(query)) return false;
    let offset=0;
    for (const char of query) {
      offset=name.indexOf(char,offset)+1;
      if (!offset) return false;
    }
    return true;
  }

  function pageLink(source, page) {
    if (!source?.pdf_url || !page) return '';
    let url;
    try {url=new URL(source.pdf_url,location.href);} catch {return '';}
    if (url.origin !== location.origin || !['https:','http:'].includes(url.protocol)) return '';
    url.hash='page='+page;
    return url.href;
  }

  function sourceHTML(source={}, sources=[]) {
    const by = source.recorded_by ? ' · 录入人 '+esc(source.recorded_by) : '';
    if (source.kind==='manual') return `<strong>人工填写${by}</strong><blockquote>${esc(source.basis)}</blockquote>`;
    if (source.kind==='reference_registration') return `<strong>人工引用登记</strong><p>登记人 ${esc(source.registrant)} · ${esc(source.registered_at)}${by}</p><blockquote>${esc(source.basis)}</blockquote>`;
    if (source.kind==='field_observation') return `<strong>现场观察</strong><p>观察人 ${esc(source.observer)} · ${esc(source.observed_at)}${by}</p><blockquote>${esc(source.original_description)}</blockquote>`;
    const file = sources.find(s=>s.binding_id===source.binding_id) || source;
    const refs = source.references?.length ? source.references : [source];
    return `<strong>${esc(file.document || source.document || '归档资料')}</strong>`+refs.map(ref=>{
      const page = ref.physical_page, link = pageLink(file,page);
      const title = page ? `第 ${esc(page)} 页` : '原文';
      return `<blockquote>${link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${title} ↗</a>`:title}　${esc(ref.quote)}</blockquote>`;
    }).join('');
  }

  function changeHTML(item,view) {
    const sources=view.sources;
    const titles = {raw_value:'原值',unit:'单位',item_key:'对象',fact_scope:'适用范围',source:'来源',
      supporting_sources:'补充依据',candidate:'识别依据',identity_revision:'边坡信息',dictionary_fingerprint:'字典依据'};
    function describe(key,v,side) {
      if (!present(v)) return '未填';
      if (key==='source') return sourceHTML(v,sources);
      if (key==='supporting_sources') return v.map(s=>sourceHTML(s,sources)).join('');
      if (key==='fact_scope') return esc([scopeText(v,'',false,view),scopeTime(v.report_time)].filter(Boolean).join(' · ') || '未填');
      if (key==='raw_value') return esc(unitText(v,item.changes.unit?.[side] ?? item.unit));
      if (key==='candidate') return v.candidate_id?'识别记录已关联':'无';
      return esc(typeof v==='object' ? JSON.stringify(v) : v);
    }
    const atScope = !item.changes.fact_scope && scopeLabel([item.part,item.scenario]);
    return `<div class="attr-change"><p class="small">${esc([item.at && new Date(item.at).toLocaleString('zh-CN'),item.actor,atScope,item.reason].filter(Boolean).join(' · '))}</p>`+
      Object.entries(item.changes).map(([key,pair])=>`<div>${esc(titles[key] || key)} · ${describe(key,pair.before,'before')} → ${describe(key,pair.after,'after')}</div>`).join('')+'</div>';
  }

  function displayValue(row,view) {
    if (row.collection_kind==='attachment' && Array.isArray(row.raw_value)) {
      return row.raw_value.map(item=>{
        const file = view.reference_options?.archived_figures?.find(f=>sameFigure(f,item));
        return item.filename || (file ? figureName(file) : '归档图件');
      }).join('、');
    }
    return unitText(row.raw_value,row.unit);
  }
  const figureName = file => `${file.document} · 第 ${file.page} 页 · ${file.caption || '图件'}`;
  const sameFigure = (f,v) => v.snapshot_id===f.snapshot_id && v.index===f.index;

  // Keep the document wording primary. Conversions are supplementary, never JS numbers.
  function currentHTML(row,view,canRemove=true) {
    const value = displayValue(row,view), standard = normalizedText(row.normalized_value);
    const scenario=row.fact_scope?.scenario;
    const owner=ownerLabel(view,row.subject_id,row.item_key,scenario?.raw);
    const condition=scenario?.status==='known' ? scopeLabel([scenario.raw],owner,scenario.raw) : '';
    const meta = scopeText(row.fact_scope,[canRemove && owner,condition,
      row.subject_id && row.fact_scope?.subject?.part_raw===row.item_key && row.item_key].filter(Boolean).join(' · '),true,view);
    const original=[row.item_key && row.item_key!==owner && '原记录 '+row.item_key,
      row.fact_scope?.subject?.part_raw && '原部位 '+row.fact_scope.subject.part_raw].filter(Boolean).join(' · ');
    const sourceEvidence=source=>{
      const spelling=window.SlopeKGApi.cellWording(row.raw_value,scenario?.raw,source?.references,standard||value);
      return (spelling?'<p class="cell-wording">'+esc(spelling)+'</p>':'')+sourceHTML(source,view.sources);
    };
    const comparable = text => compact(text).replace(/(\d)[～~–—-](?=\d)/g,'$1~');
    const reportDate = scopeTime(row.fact_scope?.report_time);
    const evidence = [row.source,...(row.supporting_sources||[])].map(sourceEvidence).join('');
    const log = row.changes || [];
    const details = [
      row.recorded_by || row.actor,
      row.reason!==row.source?.basis && row.reason,
      reportDate && '报告时间 '+reportDate
    ].filter(Boolean).join(' · ');
    return `<div class="attribute-current">
      <details class="attribute-source"><summary>${condition?`<span class="attr-condition">${esc(condition)}</span> `:''}<span class="attribute-value">${esc(value)}</span> <small>依据${row.supporting_sources?.length ? `（${1+row.supporting_sources.length}）` : ''}</small></summary>
        <div class="attr-evidence">${original?`<p>${esc(original)}</p>`:""}${evidence}${details ? `<p class="small">${esc(details)}</p>`:''}
        ${canRemove ? `<button type="button" class="attr-action danger" data-remove-kind="attribute" data-remove-id="${esc(row.record_id)}">删除这项属性…</button>`:''}</div>
      </details>
      ${meta ? `<small>${esc(meta)}</small>` : ''}
      ${standard && comparable(standard)!==comparable(value) ? `<small class="attr-standard">统一值 ${esc(standard)}</small>`:''}
      ${isReference(row) ? '<small>仅作资料引用</small>':''}
      ${row.issues?.length ? `<p class="library-warning">${esc(row.issues.join('，'))}</p>`:''}
      ${log.length ? `<details class="attribute-log"><summary>修改记录（${log.length}）</summary>${log.map(c=>changeHTML(c,view)).join('')}</details>`:''}
    </div>`;
  }

  // Build the form from the dictionary, including every unfilled member of every object.
  function attributeRows(fields,view) {
    const single = new Map(), groups = new Map(), byCode = new Map(fields.map(f=>[f.code,f]));
    for (const row of view.adopted_records) {
      if (row.is_field_report) continue;
      const path = byCode.get(row.field_code)?.repeat_path;
      let values = single;
      if (path) {
        // One object name can recur in several segments or scenarios. Use the
        // same position as comparison. A new sibling inherits no source or method.
        const {subject,scope_kind,observation_time,stage,scenario,calculation_unit,related_subjects} = row.fact_scope || {};
        const seed = {subject,scope_kind,observation_time,stage,scenario,calculation_unit,related_subjects};
        const id = JSON.stringify([row.subject_id,row.position_key || [row.item_key,seed]]);
        if (!groups.has(path)) groups.set(path,new Map());
        const positions = groups.get(path);
        if (!positions.has(id)) positions.set(id,{key:row.item_key,subjectId:row.subject_id,seed,values:new Map()});
        values = positions.get(id).values;
      }
      if (!values.has(row.field_code)) values.set(row.field_code,[]);
      values.get(row.field_code).push(row);
    }
    const rows = [];
    const identity = view.identity_values || {};
    function emptyLabel(spec) {
      // 仅凭整坡明确的前提判断适用性，不把缺记录、局部或不同工况的值外推到全坡。
      const noDetails = spec.repeat_path && !groups.has(spec.repeat_path);
      if (!spec.repeat_path || noDetails) {
        for (const condition of spec.conditions || []) {
          const parents=single.get(condition.field) || [];
          if (parents.length!==1) continue;
          const [parent]=parents, scope=parent.fact_scope || {};
          if (parent.subject_id || parent.item_key || scope.scope_kind!=='whole' ||
              scope.scenario?.status==='known' || scope.calculation_unit || scope.observation_time?.start) continue;
          if (present(parent.normalized_value) && !condition.in.includes(parent.normalized_value)) return '当前不适用';
        }
      }
      return noDetails?'暂无明细':'未填';
    }
    function add(spec,{key='',seed,subjectId,values=single}={}) {
      const readOnly = spec.identity || Object.hasOwn(identity,spec.code);
      const records = values.get(spec.code) || [];
      const value = identity[spec.code];
      if (readOnly || !records.length) rows.push({spec,key,seed,subjectId,readOnly,value,filled:present(value),empty:emptyLabel(spec)});
      else records.forEach((record,i)=>rows.push({spec,key:record.item_key,record,filled:true,last:i===records.length-1}));
    }
    for (const spec of fields) {
      // Preserve the dictionary order even when an object owns several fields.
      if (!spec.repeat_path) add(spec);
      else for (const group of groups.get(spec.repeat_path)?.values() || [{}]) add(spec,group);
    }
    return rows;
  }
  function unitControl(spec,row) {
    const current=row.unit ?? spec.unit ?? '';
    if (spec.units?.length) {
      const choices=new Set([...spec.units,current].filter(Boolean));
      return `<label>原单位<select name="unit" required><option value="">选择单位</option>
        ${[...choices].map(unit=>`<option value="${esc(unit)}"${current===unit?' selected':''}>${esc(unitName(unit))}</option>`).join('')}
      </select></label>`;
    }
    if ((!current && !spec.unit) || spec.unit==='1') return '';
    const lengths=['mm','cm','m','km'];
    const list=lengths.includes(spec.unit) ? '<datalist id="attributeUnits">'+lengths.map(u=>`<option value="${u}"></option>`).join('')+'</datalist>' : '';
    return `<label>原单位<input name="unit" value="${esc(unitName(current))}" ${list?'list="attributeUnits"':''}></label>${list}`;
  }
  function formMarkup({spec,record,key,seed,subjectId},view,scopeUI) {
    const row = record || {}, scope = row.fact_scope || seed || {}, source = row.source || {};
    const localOnly = !!(row.subject_id || subjectId || (spec.subject_kind && spec.subject_kind!=='hazard_site'));
    const owner=ownerLabel(view,row.subject_id || subjectId,key,scope.scenario?.raw);
    const context=scopeLabel([owner,scope.subject?.part_raw===key?'':scope.subject?.part_raw,scope.scenario?.raw],'',scope.scenario?.raw);
    const reference = isReference(spec), attachment = spec.collection_kind==='attachment';
    const figures = view.reference_options?.archived_figures || [];
    const selected = value => value ? ' selected' : '';
    const options = (choices,active) => Object.entries(choices).map(([code,title])=>`<option value="${code}"${selected(code===active)}>${esc(title)}</option>`).join('');
    const draft = Array.isArray(row.raw_value) ? row.raw_value.join('\n') : asText(row.raw_value);
    const list = listType(spec), suggestions = spec.data_type==='boolean' ? ['是','否'] : spec.enum || [];
    const numeric = ['integer','number'].includes(spec.data_type);
    const placeholder = spec.data_type==='number' ? '保留约、最大、区间等原词' : numeric ? '填写整数' : '按原文填写';
    const input = attachment ? `<label>已归档图件（可多选）<select name="figure_refs" multiple required>
      ${figures.map((f,i)=>`<option value="${i}"${!f.identity_ready?' disabled':''}${selected(Array.isArray(row.raw_value) && row.raw_value.some(v=>sameFigure(f,v)))}>${esc(figureName(f))}${!f.identity_ready?' · 归属未确认':''}</option>`).join('')}</select></label>
      ${figures.some(f=>f.identity_ready) ? '' : '<p class="library-warning">暂无可用图件，请先补充包含图件的资料。</p>'}` :
      `<div class="attribute-inputs">
        <label>${reference?'引用网址':'原值'}${list?'（每行一项）':''}
        ${list || (!numeric && !suggestions.length) ? `<textarea name="raw_value" required>${esc(draft)}</textarea>` :
          `<input name="raw_value" required value="${esc(draft)}" placeholder="${placeholder}" ${suggestions.length?'list="attributeChoices"':''}>`}
        </label>
        ${list?'':unitControl(spec,row)}
      </div>
      ${suggestions.length ? (list ? `<small>可选值　${esc(asText(suggestions))}</small>` : `<datalist id="attributeChoices">${suggestions.map(v=>`<option value="${esc(v)}"></option>`).join('')}</datalist>`) : ''}`;
    const registration = `<fieldset><legend>资料引用</legend>
      <div class="attribute-grid">
        <label>登记人<input name="registrant" required value="${esc(source.registrant)}"></label>
        <label>登记日期<input name="registered_at" type="date" required value="${esc(source.registered_at)}"></label>
      </div>
      <label>登记依据<input name="reference_basis" required value="${esc(source.basis)}"></label>
      <small>${attachment?'只登记本档案的图件。':'每行一个 http 或 https 网址，仅保存链接。'}仅作资料引用。</small>
    </fieldset>`;
    const candidates=(view.subjects || []).filter(s=>s.id!==(row.subject_id || subjectId));
    const members=scope.related_subjects || [];
    const evidence = `<label>本次依据
      <select name="source_kind">
        <option value="manual">人工填写</option>
        <option value="field_observation">现场观察</option>
        ${(view.sources || []).length ? '<option value="document_excerpt">归档资料原文</option>' : ''}
      </select></label>
      <fieldset data-origin="document_excerpt" disabled hidden><legend>原文来源</legend>
        <label>已关联资料<select name="binding_id" required><option value="">请选择原件</option>
        ${(view.sources || []).map(s=>`<option value="${esc(s.binding_id)}"${selected(s.binding_id===source.binding_id)}>${esc([s.document,s.label].filter(Boolean).join(' · '))}</option>`).join('')}</select></label>
        <label>PDF 页码（从文件第 1 页起）<input type="number" name="physical_page" min="1" step="1" required value="${esc(source.physical_page || source.references?.[0]?.physical_page)}"></label>
        <a data-open-original target="_blank" rel="noopener" hidden>打开原页 ↗</a>
        <label>对应原文<textarea name="quote" required>${esc(source.quote || source.references?.[0]?.quote)}</textarea></label>
        ${source.references?.length>1 ? '<small data-extra-quotes>同一原件的其他引句将一并保留。</small>':''}
      </fieldset>
      <fieldset data-origin="field_observation" disabled hidden><legend>现场记录</legend>
        <div class="attribute-grid">
          <label>观察人<input name="observer" required value="${esc(source.observer)}"></label>
          <label>观察日期<input name="observed_at" type="date" required value="${esc(source.observed_at)}"></label>
        </div>
        <label>现场原始描述<textarea name="original_description" required>${esc(source.original_description)}</textarea></label>
        <small>请填写下方的观察部位。整坡观察可在适用范围选“整坡”。</small>
      </fieldset>
      <details data-combination ${scope.calculation_unit || members.length ? 'open':''}>
        <summary>计算单元与组合成员（选填）</summary>
        <small>仅按归档原文或现场记录填写。仅关联有依据、共同参与本次计算的对象。</small>
        <label>计算单元<input name="calculation_unit" maxlength="200" placeholder="如原文中的 2-2′ 剖面" value="${esc(scope.calculation_unit)}"></label>
        ${candidates.length>=2 || members.length ? `<fieldset><legend>组合成员（至少两项，可全部取消）</legend>
          <div class="attribute-members">${candidates.map(s=>`<label class="confirm"><input name="related_subjects" type="checkbox" value="${esc(s.id)}" ${members.includes(s.id)?'checked':''}>${esc(s.display_path || s.label)}</label>`).join('')}</div>
          </fieldset>` : '<small>本坡暂无两个可供选择的其他局部对象。</small>'}
      </details>
      <details data-scope-details ${scopeText(scope,'',false,view) || spec.repeat_path ? 'open':''}><summary>部位、时间及工况</summary>
        <div class="attribute-grid">
          <label>阶段<select name="stage">${options(stages,spec.code==='design_note'?'design':scope.stage)}</select></label>
          <label>用途<select name="role">${options(roles,spec.code==='design_note'?'design':['stability.factor','stability.residual_thrust_kn_m'].includes(spec.code)?'computed':
            spec.code==='stability.requirement'?'requirement':spec.code==='stability.conclusion'?'judgement':scope.role)}</select></label>
          <label>破坏模式<input name="mode" value="${esc(scope.mode)}"></label>
          ${(spec.code.startsWith('stability.') || scope.method)?`<label>计算方法<input name="method" value="${esc(scope.method)}"></label>`:''}
          ${spec.code.startsWith('material.')?`<label>试验或取值组<input name="topic" value="${esc(scope.topic)}"></label>`:
            spec.code==='conclusion'||scope.topic?`<label>结论主题<input name="topic" value="${esc(scope.topic)}"></label>`:''}
          ${spec.code==='facility_dimensions'?`<label>尺寸名称<input name="parameter_kind" placeholder="如顶宽、底宽" value="${esc(scope.parameter_kind)}"></label>`:
            spec.code.startsWith('material.')||scope.parameter_kind?`<label>参数口径<input name="parameter_kind" placeholder="如试验值、推荐值" value="${esc(scope.parameter_kind)}"></label>`:''}
          ${spec.code==='seismic_fortification_level'||scope.measure_kind?`<label>设防类别<input name="measure_kind" value="${esc(scope.measure_kind)}"></label>`:''}
          ${spec.code==='monitoring.measurement'||scope.measurement?Object.entries(measures).map(([k,title])=>
            `<label>${title}<input name="measurement.${k}" ${k==='type'?'placeholder="绝对、累计或增量"':''} value="${esc(scope.measurement?.[k])}"></label>`).join(''):''}
          <label>原文符号<input name="symbol" value="${esc(scope.symbol)}"></label>
          <label>适用范围说明<input name="scope_note" value="${esc(scope.note)}"></label>
        </div>${reference?'':scopeUI.editor(scope,'attribute_scope',localOnly)}
      </details>`;
    return `<form data-attribute-form>
      <h4>${record?'修改':'填写'} · ${esc(label(spec))}${context?' · '+esc(context):''}</h4>
      <details class="attribute-form-help"><summary>查看属性说明</summary>${fieldHelp(spec)}</details>
      ${record ? `<p class="small">当前值　${esc(displayValue(row,view))}。原值和原依据保留在修改记录中。</p>`:''}
      ${!reference && !record && !subjectId && view.subjects?.length?`<label>关联已有部位或对象<select name="subject_id">
        <option value="">不关联已有对象</option>
        ${view.subjects.map(s=>`<option value="${esc(s.id)}">${esc(s.display_path || s.label)}</option>`).join('')}
      </select></label>`:''}
      ${spec.repeat_path ? `<label>${key && owner!==key?'原记录名称':'所属对象'}<input name="item_key" value="${esc(key)}" placeholder="填写具体部位、设施或记录名称" required ${key?'readonly':''}></label>`:''}
      ${input}
      ${reference?registration:evidence}
      <div class="attribute-grid">
        <label>录入人<input name="actor" required autocomplete="name"></label>
        <label>${reference?'登记说明':record?'修改依据':'填写依据'}<input name="reason" required placeholder="说明本次填写的依据"></label>
      </div>
      <div class="attribute-actions">
        <button class="button" type="submit">确认保存到档案</button>
        <button class="button secondary" type="button" data-cancel-attribute>取消</button>
        <p data-form-error class="attribute-error" role="alert"></p>
      </div>
    </form>`;
}
  function readEntry(form,editing,view,slopeId,scopeUI) {
    const values = new FormData(form), get = name => values.get(name)?.trim() || '';
    const {record,spec} = editing;
    let raw = get('raw_value');
    const sourceKind = get('source_kind');
    let source;
    if (spec.collection_kind==='attachment') {
      raw = values.getAll('figure_refs').map(i=>{
        const {binding_id,snapshot_id,index} = view.reference_options.archived_figures[i];
        return {binding_id,snapshot_id,index};
      });
    } else if (listType(spec)) raw = raw.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
    else if (spec.data_type==='boolean' && ['是','否'].includes(raw)) raw = raw==='是';
    if (!present(raw)) throw new Error('请填写原值。');
    if (isReference(spec)) {
      source={kind:'reference_registration',registrant:get('registrant'),registered_at:get('registered_at'),basis:get('reference_basis')};
    } else if (sourceKind==='field_observation') {
      source={kind:sourceKind,observer:get('observer'),observed_at:get('observed_at'),original_description:get('original_description')};
    } else if (sourceKind==='document_excerpt') {
      const document = view.sources.find(s=>s.binding_id===get('binding_id'));
      if (!document) throw new Error('请选择已关联原件。');
      source={kind:sourceKind,binding_id:document.binding_id,snapshot_id:document.snapshot_id,source_hash:document.source_hash,
        physical_page:Number(get('physical_page')),quote:get('quote')};
      const previous=record?.source;
      if (previous?.binding_id===source.binding_id && previous.references?.length>1)
        source.references=[{physical_page:source.physical_page,quote:source.quote},...previous.references.slice(1)];
    } else {
      source={kind:'manual',basis:get('reason')};
    }
    let scope={};
    if (!isReference(spec)) {
      const original = record?.fact_scope || editing.seed || {};
      const entered = scopeUI.read(form.querySelector('.scope-editor'),slopeId);
      scope={...original,...entered};
      // Editing a value must not create a scope change for previously absent options.
      if (record && !original.scope_kind && entered.scope_kind==='unknown') delete scope.scope_kind;
      const members=values.getAll('related_subjects');
      if (members.length===1) throw new Error('组合至少需要两个成员，若无组合请取消勾选。');
      if (members.includes(get('subject_id'))) throw new Error('请从组合成员中去掉当前属性自身所属的对象。');
      if ((members.length || get('calculation_unit')) && sourceKind==='manual')
        throw new Error('填写计算单元或组合成员时，请将“本次依据”改为归档资料原文或现场观察，并提供对应原文。');
      if (members.length) scope.related_subjects=members;
      else delete scope.related_subjects;
      for (const key of ['stage','role','symbol','mode','calculation_unit','method','topic','measure_kind','parameter_kind','note']) {
        if (!form.elements.namedItem(key==='note'?'scope_note':key)) continue;
        const value=get(key==='note'?'scope_note':key);
        if (!value || (['stage','role'].includes(key) && value==='unknown' && !original[key])) delete scope[key];
        else scope[key]=value;
      }
      if (form.elements.namedItem('measurement.metric')) {
        const details=Object.fromEntries(Object.keys(measures).map(k=>[k,get('measurement.'+k)]).filter(([,v])=>v));
        if (Object.keys(details).length) scope.measurement=details;
        else delete scope.measurement;
      }
      if (entered.scenario.raw===original.scenario?.raw && entered.scenario.status===original.scenario.status
          && (entered.scenario.code || '')===(original.scenario.code || '')
          && (entered.scenario.key || '')===(original.scenario.key || ''))
        scope.scenario=original.scenario;
      if (sourceKind==='field_observation' && !scope.subject.part_raw && scope.scope_kind!=='whole')
        throw new Error('现场观察须填写部位或选择整坡。');
    }
    const entry={operation:'save_adopted',confirmed:true,field_code:spec.code,raw_value:raw,unit:spec.unit==='1'?'1':get('unit'),
      item_key:get('item_key') || record?.item_key || '',source,fact_scope:scope};
    const subjectId=record?.subject_id || editing.subjectId || get('subject_id');
    if (subjectId) entry.subject_id=subjectId;
    if (record) Object.assign(entry,{record_id:record.record_id,record_revision:record.revision});
    return entry;
}
  // A fixed popover stays beside its trigger in keyboard order, outside the table layout.
  let activeHelp;
  function closeHelp(restoreFocus=false) {
    if(!activeHelp)return;
    const {button,panel}=activeHelp;
    if(restoreFocus && panel.contains(document.activeElement))button.focus({preventScroll:true});
    panel.hidePopover?.();
    panel.hidden=true;
    button.setAttribute('aria-expanded','false');
    activeHelp=null;
  }
  function placeHelp() {
    if(!activeHelp)return;
    const {button,panel}=activeHelp;
    const rect=button.getBoundingClientRect();
    const width=document.documentElement.clientWidth || innerWidth;
    const height=document.documentElement.clientHeight || innerHeight;
    if(!button.isConnected || rect.bottom<0 || rect.top>height || rect.right<0 || rect.left>width){
      closeHelp();
      return;
    }
    const above=rect.top-12, below=height-rect.bottom-12;
    panel.style.maxWidth=Math.max(0,width-24)+'px';
    panel.style.maxHeight=Math.max(0,above,below)+'px';
    const box=panel.getBoundingClientRect();
    const left=rect.left+(rect.width-box.width)/2;
    panel.style.left=Math.max(12,Math.min(left,width-box.width-12))+'px';
    const flip=box.height>below && above>below;
    panel.style.top=(flip ? rect.top-box.height : rect.bottom)+'px';
    panel.dataset.placement=flip?'above':'below';
  }
  function inHelp(node) {
    return activeHelp && node instanceof Node &&
      (activeHelp.button.contains(node) || activeHelp.panel.contains(node));
  }
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape' && activeHelp){
      event.preventDefault();
      event.stopPropagation();
      closeHelp(true);
    }
  },true);
  document.addEventListener('pointerdown',event=>{if(!inHelp(event.target))closeHelp();});
  window.addEventListener('resize',placeHelp);
  document.addEventListener('scroll',event=>{if(!inHelp(event.target))placeHelp();},true);

  async function mount(host,slope,supplementLink) {
    const scopeUI=window.SlopeKGEvidenceScope;
    let view, contract, rows, editing, opener, mode, saving=false, loading=false;
    const select = selector=>host.querySelector(selector);
    const find = (selector,test)=>[...host.querySelectorAll(selector)].find(test);
    const isReport = row=>row.status==='pending' && row.is_field_report;
    const notify = (message,error=false)=>{
      const node=select('[data-attribute-message]');
      node.textContent=message;node.classList.toggle('attribute-error',error);
    };
    const target = supplementLink ? supplementLink(slope.id) : './pdf-ingestion.html?'+new URLSearchParams({new:'1',slope_id:slope.id});
    host.className='attribute-panel'; host.id='attributes';
    host.innerHTML=`<div class="attribute-toolbar">
      <h3>档案属性</h3>
      ${target?`<a class="button secondary" data-supplement href="${esc(target)}">补充资料</a>`:''}
    </div>
    <p data-attribute-message role="status">正在读取档案属性…</p>
    <button type="button" class="button secondary" data-reload-attributes hidden>重新读取</button>
    <details id="slopePhotos" class="slope-photos" hidden><summary></summary>
      <div class="attached-photos"></div>
      <div class="action-row"><button type="button" class="button secondary" data-pick-figure>关联原件图件</button>
      <button type="button" class="button secondary" data-upload-photo>上传本坡图片</button></div>
      <div data-photo-editor></div>
    </details>
    <div class="attribute-tools" hidden>
      <div data-attribute-filters role="group" aria-label="显示字段"></div>
      <input type="search" data-attribute-search aria-label="查找属性、部位、工况或数值" placeholder="查找属性、部位、工况或数值">
    </div>
    <div class="attribute-count small" role="status"></div>
    <div data-attribute-editor hidden></div>
    <div data-attribute-group="adopted"></div>
    <div data-report-list></div>`;

    const search=select('[data-attribute-search]');
    search.addEventListener('input',()=>{ if (view) renderTable(); });
    function renderTable() {
      if(activeHelp && host.contains(activeHelp.button))closeHelp();
      select('.attribute-tools').hidden=false;
      const query=compact(search.value);
      let matched=0,shown=0;
      const onlyDesign=rows.some(r=>r.filled && r.spec.code==='design_note') &&
        !rows.some(r=>r.filled && r.spec.code==='slope_height_m');
      const filters = {filled:'已有值',all:'全部字段',blank:'空白'};
      select('[data-attribute-filters]').innerHTML=Object.entries(filters).map(([key,title])=>
        `<button type="button" data-view-mode="${key}" aria-pressed="${mode===key}">${title}</button>`).join('');
      const sections=new Map();
      rows.forEach((item,i)=>{
        const {spec,filled,record,value,readOnly,key,last}=item;
        const owner=ownerLabel(view,record?.subject_id || item.subjectId,key,record?.fact_scope?.scenario?.raw);
        const position=scopeText(record?.fact_scope || item.seed,owner,true,view);
        if (query && !matchesField(query,spec,[owner,key].filter(Boolean).join(' '),position,record?displayValue(record,view):asText(value))) return;
        matched++;
        if (mode!=='all' && filled!==(mode==='filled')) return;
        shown++;
        const title = spec.section_label || '其他属性';
        if (!sections.has(title)) sections.set(title,[]);
        const name=esc(label(spec));
        const rendered = record ? currentHTML(record,view) :
          `<div class="attribute-current">${position?`<small>${esc(position)}</small>`:''}
          <span class="${filled?'attribute-value':'attribute-empty'}">${filled?esc(asText(value)):item.empty}</span></div>`;
        const action = record?.source?.verification==='uploaded_image' ? '<a class="attr-action" href="#slopePhotos" data-open-photos>查看图片</a>' : readOnly ? '<a class="attr-action" href="#identity">身份信息</a>' :
          `<button type="button" class="attr-action" data-entry="${i}" ${record ? `data-edit-record="${esc(record.record_id)}"` : `data-fill-field="${esc(spec.code)}"`}>${record?'修改':'填写'}</button>`+
          (last ? `<button type="button" class="attr-action" data-add-row="${i}" title="另填其他部位、对象或工况">另填一项</button>`:'');
        sections.get(title).push(`<article class="attribute-record" data-field="${esc(spec.code)}" ${record?`data-record="${esc(record.record_id)}"`:''}>
          <div class="attribute-line">
            <div><strong>${name}</strong> <button type="button" class="attribute-help-toggle" aria-label="${name}的说明" aria-expanded="false" aria-controls="fieldHelp${i}" data-show-help>?</button>
              <div class="attribute-help" id="fieldHelp${i}" role="region" aria-label="${name}的说明" popover="manual" hidden></div>
              ${owner?`<small class="attribute-object">${esc(owner)}</small>`:''}
              ${onlyDesign && spec.code==='slope_height_m'?'<small>未见现状坡高。设计资料另列，不能替代实况。</small>':''}
              ${!filled && spec.condition_label?`<small>适用条件　${esc(spec.condition_label)}</small>`:''}
            </div>
            ${rendered}
            <div class="attribute-controls">${action}</div>
          </div>
        </article>`);
      });
      select('.attribute-count').textContent=query
        ? (matched ? `匹配 ${matched} 项，当前显示 ${shown} 项`+(matched>shown?'，切换到“全部字段”可看全。':'') : '没有匹配项，请换个关键词或清空搜索。')
        : '';
      select('[data-attribute-group]').innerHTML=[...sections].map(([title,items])=>
        `<section class="attribute-section"><h4>${esc(title)} <small>（${items.length} 项）</small></h4>${items.join('')}</section>`).join('') ||
        (query?'':`<p class="attribute-empty">${mode==='blank'?'没有空白项。':mode==='filled'?'暂无已填属性，切换到“全部字段”即可填写。':'暂无字段定义。'}</p>`);
    }

    const currentFor=report=>report?.current_record_id && view.adopted_records.find(r=>r.record_id===report.current_record_id);
    function renderReports(submitted) {
      const drafts = [...host.querySelectorAll('[data-report-form]')].filter(form=>form!==submitted);
      const reports = view.records.filter(isReport);
      const list=select('[data-report-list]');
      list.innerHTML=reports.length ? `<details class="archive-extra" data-reports ${drafts.length?'open':''}><summary>现场上报（${reports.length}）</summary>`+
        reports.map(r=>`<article class="attribute-record"><strong>${esc(r.field_label || contract.fields.find(f=>f.code===r.field_code)?.label || '现场记录')}</strong>
          <small>${esc(ownerLabel(view,r.subject_id,r.item_key))}</small>
          ${currentFor(r)?`<div>当前档案${currentHTML(currentFor(r),view,false)}</div><div>本次上报</div>`:''}
          ${currentHTML(r,view,false)}
          <button type="button" class="button secondary" data-handle-report="${esc(r.record_id)}">处理现场上报</button>
          <div data-report-host="${esc(r.record_id)}"></div></article>`).join('')+'</details>' : '';
      for (const form of drafts) {
        const id=form.dataset.reportForm;
        const report=reports.find(r=>r.record_id===id);
        const current=currentFor(report);
        const changed=!report || report.revision!==Number(form.dataset.recordRevision) ||
          (current?.record_id || '')!==form.dataset.currentId || String(current?.revision || '')!==form.dataset.currentRevision;
        if (!submitted || changed) form.elements.confirmed.checked=false;
        if (changed) form.querySelector('[type=submit]').disabled=true;
        form.querySelector('[data-form-error]').textContent=changed?'原上报或当前档案值已变化。草稿仅供复制，请关闭后重新核对。':'';
        (find('[data-report-host]',n=>n.dataset.reportHost===id) || list).append(form);
      }
    }

    const gallery=select('#slopePhotos');
    function drawPhotos(){
      if(!contract.fields.some(f=>f.code==='photos' && f.collection_kind==='attachment'))return;
      const options=view.reference_options?.archived_figures||[];
      const attached=view.adopted_records.filter(r=>r.collection_kind==='attachment');
      const count=attached.reduce((n,r)=>n+r.raw_value.length,0);
      gallery.hidden=false;
      gallery.querySelector('summary').textContent='本坡图件（'+count+' 张）';
      gallery.querySelector('.attached-photos').innerHTML=attached.map(row=>{
        const uploaded=row.source.verification==='uploaded_image';
        return `<article><div class="photo-strip">${row.raw_value.map(item=>{
          const f=options.find(x=>sameFigure(x,item));
          const src=uploaded?'/api/slope-library/photo?'+new URLSearchParams({slope_id:slope.id,record_id:row.record_id}):f?.image_url;
          const title=uploaded?item.filename:f?.caption||'原件图件';
          const page=f && pageLink(f,f.page);
          return `<figure>${src?`<a target="_blank" rel="noopener" href="${esc(src)}"><img loading="lazy" src="${esc(src)}" alt="${esc(title)}"></a>`:''}
            <figcaption>${esc(title)} · ${uploaded?'单坡上传':page?`<a href="${esc(page)}" target="_blank" rel="noopener">${esc(f.document)} 第 ${f.page} 页 ↗</a>`:'原件关联已变化'}</figcaption></figure>`;
        }).join('')}</div>
        <small>${esc(row.source.basis)} · ${esc(row.recorded_by)} · ${esc(row.source.registered_at)}</small>
        ${row.issues?.length?`<p class="library-warning">${esc(row.issues.join('，'))}</p>`:''}
        <button type="button" class="attr-action danger" data-remove-kind="attribute" data-remove-id="${esc(row.record_id)}">${uploaded?'删除上传图片…':row.raw_value.length>1?'解除这组图件关联…':'解除图件关联…'}</button></article>`;
      }).join('')||'<p class="small">尚未挂图。可从关联资料中选择，也可上传现场图片。</p>';
    }
    function editPhoto(upload){
      const slot=select('[data-photo-editor]');
      if(slot.querySelector('form') || editing){notify('请先保存或取消正在填写的内容。',true);return;}
      const attached=view.adopted_records.filter(r=>r.collection_kind==='attachment').flatMap(r=>r.raw_value);
      const options=(view.reference_options?.archived_figures||[]).map((f,i)=>({f,i}))
        .filter(({f})=>f.identity_ready && !attached.some(v=>sameFigure(f,v)));
      if(!upload && !options.length){
        slot.innerHTML='<p>暂无可关联的图件，请核对来源归属或上传本坡图片。</p>';return;
      }
      slot.innerHTML=`<form data-attach-photo="${upload?'upload':'archive'}">
        <h4>${esc(slope.name)} · ${upload?'上传本坡图片':'关联原件图件'}</h4>
        ${upload?'<label>选择静态图片（JPEG、PNG、WebP，最大 12 MB）<input type="file" name="photo" accept="image/jpeg,image/png,image/webp" required></label>':
          `<p>同一原件可能包含多处边坡，请核对图题和原页。只保存所选图片的引用。</p>
          <label>原件图件<select name="figure" required>${options.map(({f,i})=>`<option value="${i}">${esc(figureName(f))}</option>`).join('')}</select></label>
          <a data-photo-source target="_blank" rel="noopener">查看原件页 ↗</a>`}
        <img class="photo-preview" alt="所选图件预览" hidden>
        <label>登记人<input name="actor" required maxlength="100"></label>
        <label>来源或关联依据<input name="reason" placeholder="例如：勘察图题注明本坡桩号" required maxlength="300"></label>
        <p data-form-error role="alert"></p>
        <div class="attribute-actions"><button type="submit" class="button">确认挂到本坡</button>
        <button type="button" class="button secondary" data-close-photo>取消</button></div></form>`;
      const form=slot.querySelector('form'), img=form.querySelector('img');
      const preview=()=>{
        if(upload){
          const file=form.elements.photo.files[0];
          img.hidden=true;
          if(!file)return;
          const previewURL=URL.createObjectURL(file);
          img.onload=img.onerror=()=>URL.revokeObjectURL(previewURL);
          img.src=previewURL;
        }else{
          const f=view.reference_options.archived_figures[form.elements.figure.value];
          img.src=f.image_url;
          form.querySelector('[data-photo-source]').href=pageLink(f,f.page);
        }
        img.hidden=false;
      };
      (upload?form.elements.photo:form.elements.figure).onchange=preview;
      if(!upload)preview();
      form.onsubmit=async event=>{
        event.preventDefault();
        if(saving||loading||!host.isConnected)return;
        const error=form.querySelector('[data-form-error]'), submit=form.querySelector('[type=submit]');
        const actor=form.elements.actor.value.trim(),reason=form.elements.reason.value.trim();
        const body={slope_id:slope.id,version:view.version,actor,reason,confirmed:true};
        saving=true;submit.disabled=true;error.textContent='正在保存图件…';
        try{
          let next;
          if(upload){
            const file=form.elements.photo.files[0];
            if(file.size>12*1024*1024)throw Error('图片超过 12 MB，请重新选择。');
            const response=await fetch('/api/slope-library/photo',{method:'POST',body:file,
              headers:{'X-Slope-Photo':encodeURIComponent(JSON.stringify({...body,name:file.name}))}});
            next=await response.json();
            if(!response.ok)throw Error(next.error||'上传失败');
          }else{
            const {binding_id,snapshot_id,index}=view.reference_options.archived_figures[form.elements.figure.value];
            next=await requestJson(endpoint,{method:'POST',body:{...body,operation:'save_adopted',field_code:'photos',
              raw_value:[{binding_id,snapshot_id,index}],fact_scope:{scope_kind:'whole',subject:{part_raw:'整坡'}},
              source:{kind:'reference_registration',registrant:actor,registered_at:new Date().toLocaleDateString('sv-SE'),basis:reason}}});
          }
          if(!host.isConnected)return;
          slot.replaceChildren();
          applyView(next,null,'图件已保存到本坡。');
          document.dispatchEvent(new CustomEvent('attributes-changed'));
        }catch(e){error.textContent=e.message;}
        finally{saving=false;submit.disabled=false;}
      };
    }

    function applyView(next,submitted=null,message='') {
      if (next.slope_id && next.slope_id!==slope.id) throw new Error('档案已切换，请重新打开当前边坡。');
      if(view && view.version!==next.version && select('[data-attach-photo]')){
        select('[data-photo-editor]').replaceChildren();
        message+='档案已变化，请重新选择图件。';
      }
      view=next;
      drawPhotos();
      rows=attributeRows(contract.fields,view);
      if (!mode) mode=view.adopted_records.length?'filled':'all';
      const draft=select('[data-attribute-form]');
      if (draft && submitted===draft) {
        closeEditor();
        if (mode==='blank') message+='可切换到“已有值”查看。';
      } else if (draft) {
        const previous=editing.record;
        const changed=previous && !view.adopted_records.some(r=>r.record_id===previous.record_id && r.revision===previous.revision);
        if (changed) draft.querySelector('[type=submit]').disabled=true;
        draft.querySelector('[data-form-error]').textContent=changed?'原属性已变化。草稿仅供复制，请关闭后重新核对。':'';
      }
      renderTable();
      renderReports(submitted);
      if (select('form')) message+=submitted?'其余草稿已保留。':'已刷新并保留草稿，请核对后再保存。';
      notify(message);
    }

    async function load() {
      if (loading || saving) return;
      loading=true;
      host.setAttribute('aria-busy','true');
      select('[data-reload-attributes]').hidden=true;
      try {
        const [next,dictionary]=await Promise.all([
          getJson(endpoint+'?'+new URLSearchParams({slope_id:slope.id})), getJson('/api/attribute-dictionary')
        ]);
        if (!host.isConnected) return;
        if (!Array.isArray(dictionary.compiled_contract?.fields)) throw new Error('未读取到属性定义，请重试。');
        contract=dictionary.compiled_contract;
        applyView(next);
      } catch (e) {
        notify(e.message,true);
        select('[data-reload-attributes]').hidden=false;
      } finally {loading=false;host.removeAttribute('aria-busy');}
    }

    function openEditor(row,additional,button) {
      const editor=select('[data-attribute-editor]');
      if (select('[data-attach-photo]')){notify('请先保存或取消正在登记的图件。',true);return;}
      if (editing) notify('请先保存或取消正在填写的内容。',true);
      else {
        opener=button;
        editing=additional ? {spec:row.spec,key:''} : row;
        editor.innerHTML=formMarkup(editing,view,scopeUI);
        const previous=editing.record;
        if (previous?.fact_scope?.calculation_unit || previous?.fact_scope?.related_subjects?.length) {
          const origin=editor.querySelector('[name=source_kind]');
          if (origin && [...origin.options].some(o=>o.value===previous.source.kind)) {
            origin.value=previous.source.kind;
            sourceFields({target:origin});
          }
        }
        if (row.spec.code.startsWith('stability.')) {
          const part=editor.querySelector('[name="attribute_scope.part_raw"]');
          part.closest('label').replaceChildren('适用部位（按原文填写）',part);
          part.placeholder='如整坡、上段、W5 危岩体，范围不详可留空';
        }
        editor.hidden=false;
        notify('');
      }
      editor.scrollIntoView({block:'start'});
      editor.querySelector('[name=raw_value],[name=figure_refs]')?.focus({preventScroll:true});
    }
    function closeEditor(restorePosition=false) {
      const editor=select('[data-attribute-editor]');
      editor.hidden=true;editor.replaceChildren();editing=null;
      if (restorePosition && opener?.isConnected) opener.focus();
      opener=null;
    }
    function openReport(id) {
      const report=view.records.find(r=>r.record_id===id && isReport(r));
      const panel=find('[data-report-host]',n=>n.dataset.reportHost===id);
      const current=currentFor(report);
      if (!panel.querySelector('form')) panel.innerHTML=`<form data-report-form="${esc(id)}" data-record-revision="${report.revision}"
          data-current-id="${esc(current?.record_id || '')}" data-current-revision="${current?.revision || ''}">
        ${current?'<p>这项已有采用值。请展开两项依据核对。替换后，原值和依据保留在修改记录中。</p>':''}
        <label>处理意见<select name="decision" required><option value="">请选择</option>
          <option value="adopt">${current?'用本次上报替换当前值及依据':'加入档案'}</option>
          <option value="reject">${current?'保留当前值，不采用本次上报':'不采用这条上报'}</option></select></label>
        <div class="attribute-grid">
          <label>处理人<input name="actor" required></label><label>处理依据<input name="reason" required></label>
        </div>
        <label class="confirm"><input name="confirmed" type="checkbox" required>已确认现场记录、部位和日期。</label>
        <button type="submit" class="button secondary">确认处理</button>
        <button type="button" class="button secondary" data-cancel-report>取消处理</button>
        <p data-form-error class="attribute-error" role="alert"></p></form>`;
      panel.querySelector('select').focus();
    }
    function sourceFields(event) {
      const form=event.target.closest('[data-attribute-form]');
      if (form && event.target.name==='subject_id') {
        const extent=form.querySelector('[name="attribute_scope.scope_kind"]');
        if (!extent || (editing.spec.subject_kind && editing.spec.subject_kind!=='hazard_site')) return;
        const linked=!!event.target.value;
        if (linked && !extent.disabled) extent.dataset.previous=extent.value;
        extent.value=linked?'local':extent.dataset.previous || 'unknown';
        extent.disabled=linked;
        return;
      }
      if (!form || !['binding_id','physical_page','source_kind'].includes(event.target.name)) return;
      const kind=form.elements.source_kind.value;
      for (const fs of form.querySelectorAll('[data-origin]')) fs.hidden=fs.disabled=fs.dataset.origin!==kind;
      if (kind==='field_observation') form.querySelector('[data-scope-details]').open=true;
      const original=view.sources?.find(s=>s.binding_id===form.elements.binding_id.value);
      const href=pageLink(original,Number(form.elements.physical_page.value) || 1);
      const link=form.querySelector('[data-open-original]');
      link.hidden=!href;link.href=href;
      const more=form.querySelector('[data-extra-quotes]');
      if (more) more.hidden=original?.binding_id!==editing.record?.source?.binding_id;
    }
    host.addEventListener('input',sourceFields);
    host.addEventListener('change',sourceFields);
    host.addEventListener('refresh-attributes',load);
    function showHelp(button) {
      if(activeHelp?.button===button)return;
      closeHelp();
      const row=button.closest('[data-field]'), panel=button.nextElementSibling;
      if(!panel.childElementCount){
        const code=row.dataset.field;
        panel.innerHTML=fieldHelp(contract.fields.find(f=>f.code===code))+
          `<a href="./settings.html?${esc(new URLSearchParams({field:code}).toString())}#attribute-descriptions" target="_blank" rel="noopener">查看或编辑说明 ↗</a>`;
      }
      activeHelp={button,panel};
      panel.hidden=false;
      panel.showPopover?.();
      button.setAttribute('aria-expanded','true');
      placeHelp();
    }
    host.addEventListener('pointerover',event=>{
      const button=event.target.closest('[data-show-help]');
      if(button && event.pointerType==='mouse')showHelp(button);
    });
    host.addEventListener('pointerout',event=>{
      if(event.pointerType==='mouse' && inHelp(event.target) && !inHelp(event.relatedTarget)
          && !activeHelp.panel.contains(document.activeElement))closeHelp();
    });
    host.addEventListener('focusin',event=>{
      if(event.target.matches('[data-show-help]'))showHelp(event.target);
    });
    host.addEventListener('focusout',event=>{
      if(inHelp(event.target) && !inHelp(event.relatedTarget))closeHelp();
    });
    host.addEventListener('click',event=>{
      if(event.target.closest('[data-open-photos]'))gallery.open=true;
      const button=event.target.closest('button');
      if (!button || saving || loading) return;
      const d=button.dataset;
      if('pickFigure' in d || 'uploadPhoto' in d)editPhoto('uploadPhoto' in d);
      if('closePhoto' in d)select('[data-photo-editor]').replaceChildren();
      if ('reloadAttributes' in d) { load();return; }
      if (d.viewMode) {mode=d.viewMode;renderTable();select(`[data-view-mode="${mode}"]`).focus({preventScroll:true});}
      if ('showHelp' in d) {
        if(activeHelp?.button===button && activeHelp.clicked)closeHelp();
        else {
          showHelp(button);
          if(activeHelp)activeHelp.clicked=true;
        }
      }
      if ('entry' in d) openEditor(rows[d.entry],false,button);
      if ('addRow' in d) openEditor(rows[d.addRow],true,button);
      if ('cancelAttribute' in d) { closeEditor(true);notify(''); }
      if ('cancelReport' in d) button.closest('form').remove();
      if ('handleReport' in d) openReport(d.handleReport);
    });
    host.addEventListener('submit',async event=>{
      const form=event.target;
      if (!form.matches('[data-attribute-form],[data-report-form]')) return;
      event.preventDefault();
      const button=form.querySelector('[type=submit]');
      if (loading || saving || button.disabled || !form.reportValidity()) return;
      const values=new FormData(form);
      const body={slope_id:slope.id,version:view.version,actor:values.get('actor').trim(),reason:values.get('reason').trim()};
      const error=form.querySelector('[data-form-error]');
      error.textContent='';
      const controls=[...form.elements].filter(el=>!el.disabled);
      saving=true;button.disabled=true;
      const title=button.textContent;button.textContent='正在保存…';
      try {
        if (!body.actor || !body.reason) throw new Error('请填写姓名和依据。');
        if (form.matches('[data-report-form]')) {
          Object.assign(body,{operation:'handle_report',record_id:form.dataset.reportForm,
            record_revision:Number(form.dataset.recordRevision),
            decision:values.get('decision'),confirmed:values.has('confirmed')});
          if (body.decision==='adopt' && form.dataset.currentId) {
            body.replace_record_id=form.dataset.currentId;
            body.replace_revision=Number(form.dataset.currentRevision);
          }
        } else Object.assign(body,readEntry(form,editing,view,slope.id,scopeUI));
        for (const input of controls) input.disabled=true;
        const next=await requestJson(endpoint,{method:'POST',body});
        if (!host.isConnected) return;
        applyView(next,form,body.decision==='reject'?'记录已保留，未加入档案。':'已保存到档案。');
        host.scrollIntoView({block:'start'});
        document.dispatchEvent(new CustomEvent('attributes-changed'));
      } catch(e) {
        error.textContent=e.payload?.error || e.message;
        if (e.status===409) error.insertAdjacentHTML('beforeend',' <button type="button" data-reload-attributes class="button secondary">刷新并保留填写内容</button>');
      } finally {
        saving=false;button.textContent=title;
        for (const input of controls) input.disabled=false;
      }
    });
    await load();
  }
  window.SlopeKGAttributes = {mount,fieldHelp};
})();

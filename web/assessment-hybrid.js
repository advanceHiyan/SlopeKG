(function () {
  'use strict';
  const root = document.getElementById('hybridAssessment');
  if (!root) return;
  const { requestJson: request, escapeHtml: esc } = window.SlopeKGApi;
  const api = '/api/slope-assessment/';
  const $ = selector => root.querySelector(selector);
  const state = { slopes: [], rules: [], methods: [], sources: null, selectedSlope: '', sourceStatus: 'idle', current: null, history: [], calculations: [], previous: null, busy: false, job: null };
  const query = new URL(location.href).searchParams;
  const initialCase = query.get('hybrid_case');
  const initialJob = query.get('hybrid_job');
  // Responses started before a deletion must not restore the deleted case.
  let pageRevision = 0;
  const labels = { macro: '宏观迹象', calculation: '解析计算', standard: '规范评价', scoring: '指标评分', monitoring: '监测资料', external: '外力资料', integration: '综合研判', unknown: '工况待核对', natural: '天然工况', normal: '正常工况', rainfall: '降雨工况', other: '资料记载的其他工况（仅保存）', saturated: '饱和工况', storm: '暴雨工况', seismic: '地震工况', candidate: '待核对', context: '用于研判上下文', trial: '可试算', disabled: '已停用', completed: '候选研判', calculated: '计算回执', failed: '研判未完成', ok: '计算完成', missing_input: '缺少参数', invalid_input: '参数有误', nonconvergent: '未收敛', not_applicable: '工况不适用', unresolved_rule: '判据未解决', agree: '同意候选判断', disagree: '不同意', needs_evidence: '需补证' };
  const label = value => labels[value] || value || '';
  const list = values => (values || []).length ? `<ul class="ha-notes">${values.map(v => `<li>${esc(typeof v === 'object' ? JSON.stringify(v) : v)}</li>`).join('')}</ul>` : '';
  const technicalDetails = errors => errors?.length ? `<details class="ha-technical-errors"><summary>查看技术详情</summary>${list(errors)}</details>` : '';
  function valueText(value) {
    if (typeof value === 'boolean') return value ? '是' : '否';
    if (Array.isArray(value)) return value.map(valueText).join('、');
    return value && typeof value === 'object' ? JSON.stringify(value) : String(value ?? '');
  }
  const reading = window.SlopeRuleReading;
  const scopeUI = window.SlopeKGEvidenceScope;
  const basisLabel = value => ({direct_source:'依据来自原文，判断由模型提出',calculation:'计算回执',interpretation:'解释性推论，待核对',missing_evidence:'本次证据缺失'}[value] || '历史记录未区分依据类型');
  const missingLabel = value => String(value ?? '').replace(/\bobservation_time\b/g, '观测时间').replace(/\breport_time\b/g, '报告时间').replace(/\bscenario\b/g, '评价工况');
  const missingText = value => typeof value === 'object' && value ? '本次选定证据未提供：' + missingLabel(value.item) : '历史模型缺项说明（尚未核对）：' + missingLabel(value);
  const dateText = value => { const d = new Date(value); return Number.isNaN(d.getTime()) ? value || '' : d.toLocaleString('zh-CN', { hour12: false }); };
  const libraryURL = () => {
    const slopeId = state.sources?.slope.id || state.current?.case.slope_id || '';
    return './slope-library.html?' + new URLSearchParams({slope_id:slopeId,
      ...(state.current?.case.slope_id === slopeId ? {hybrid_case:state.current.case.case_id} : {})});
  };
  const ruleURL = id => `./rules.html?${new URLSearchParams({ rule_id: id, slope_id: state.sources?.slope.id || '', ...(state.current ? { hybrid_case: state.current.case.case_id } : {}), ...(state.previous ? { editing: '1' } : {}), ...(query.get('suggest') === '1' && state.sources?.slope.id === query.get('slope_id') ? { suggest: '1' } : {}) })}`;
  const draftKey = () => `slopekg.assessment.draft.v2:${state.sources?.slope.id}:${state.previous || 'new'}`;
  function draftData() {
    const form = $('#haCreateForm');
    // The selector may already point to the next slope when saving the old draft.
    if (!form || form.closest('section').hidden || state.sourceStatus !== 'ready' || form.dataset.slopeId !== state.sources?.slope.id) return null;
    return { part_raw: state.sources.part_raw || '', subject_id: state.sources.subject_id || '', fields: Object.fromEntries(['periodPrecision', 'start', 'end', 'scenario', 'actor', 'reason'].map(k => [k, form.elements[k].value])),
      testRun: form.elements.testRun.checked,
      evidence: checked('haEvidence'), rules: checked('haRule'), calculations: state.calculations,
      pending: { rule: $('#haCalcRule').value, basis: $('#haParameterBasis').value, choices: parameterChoices(), sheet: sheetDraft() },
      version: state.sources.selection_version, ruleVersions: Object.fromEntries(state.rules.map(r => [r.id, r.revision])) };
  }
  function saveDraft(keepStatus = false) {
    const draft = draftData(); if (!draft) return;
    try { sessionStorage.setItem(draftKey(), JSON.stringify(draft)); if (!keepStatus) $('#haDraftStatus').textContent = '草稿已保留在当前标签页，刷新后可继续；尚未提交评价。'; }
    catch (_) { $('#haDraftStatus').textContent = '浏览器无法保留草稿，请在离开前保存本次证据。'; }
  }
  function restoreSelection(draft) {
    if (!draft) return;
    const form = $('#haCreateForm');
    form.elements.periodPrecision.value = draft.fields?.periodPrecision || 'day';
    setPeriodInputs(form);
    form.elements.testRun.checked = form.elements.testRun.disabled || draft.testRun === true;
    Object.entries(draft.fields || {}).forEach(([k, v]) => { if (form.elements[k]) form.elements[k].value = v; });
    let removed = 0;
    for (const [name, values] of [['haEvidence', draft.evidence], ['haRule', draft.rules]]) {
      (values || []).forEach(id => { const input = [...form.querySelectorAll(`input[name="${name}"]`)].find(el => el.value === id); if (input && !input.disabled) input.checked = true; else removed++; });
    }
    const changed = draft.version !== state.sources.selection_version || checked('haRule').some(id => draft.ruleVersions?.[id] !== state.rules.find(r => r.id === id)?.revision);
    state.calculations = changed ? [] : (draft.calculations || []).filter(c => checked('haRule').includes(c.rule_id) && c.evidence_ids.every(id => checked('haEvidence').includes(id)));
    form.elements.reviewed.checked = false;
    refreshCalcOptions();
    if (!changed && draft.pending?.rule && checked('haRule').includes(draft.pending.rule)) {
      const rule = state.rules.find(r => r.id === draft.pending.rule);
      $('#haCalcRule').value = rule.id;
      resetCalculation(rule, draft.pending.choices, draft.pending.sheet);
      $('#haParameterBasis').value = draft.pending.basis || '';
    }
    renderCalcQueue(); updateSelection();
    $('#haDraftStatus').textContent = removed || changed ? '' : '已带入上次选择和填写内容，请重新核对后确认。';
    if (removed || changed) {
      const warning = document.createElement('p');
      warning.className = 'ha-warning ha-restore-warning';
      warning.textContent = (removed ? `有 ${removed} 项已不可用，未再选入。` : '') +
        (draft.version == null ? '请重新核对当前档案，原计算不会自动沿用。' : '资料或规则版本已变化，原计算和范围修改需重新核对。');
      $('#haDraftStatus').before(warning);
    }
  }
  function updateSelection() {
    if (!$('#haCreateForm')) return;
    const selected = checked('haEvidence'), rules = checked('haRule');
    const available = state.sources.evidence.filter(e => e.admissible).length;
    $('#haSelectionCount').textContent = `已选 ${selected.length} / ${available} 条可用证据 · ${rules.length} 条规则`;
    $('#haCoverage').textContent = available - selected.length > 0 ? `还有 ${available - selected.length} 条可用证据未采用。请同时核对支持、相反和不同部位的记录，避免只选支持某个判断的资料。` : '已选入全部可用证据，仍需核对对象、时段和工况是否一致。';
    const search = $('#haEvidenceSearch').value.trim().toLowerCase(), page = $('#haEvidencePage').value, only = $('#haEvidenceFilter').value;
    let shown = 0;
    $('#haEvidenceList').querySelectorAll('[data-evidence-index]').forEach(row => {
      const e = state.sources.evidence[Number(row.dataset.evidenceIndex)];
      const citations = search || page ? [e, ...secondaryCitations(e)] : [];
      const match = (!search || [e.display_field, e.field, valueText(e.value), e.scope_hint, e.label, e.observer, e.recorded_by,
        ...citations.flatMap(ref => [ref.document, ref.quote])].join(' ').toLowerCase().includes(search)) &&
        (!page || citations.some(ref => String(ref.page || ref.physical_page) === page)) &&
        (!only || (only === 'selected' ? selected.includes(e.evidence_id) : only === 'unselected' ? e.admissible && !selected.includes(e.evidence_id) : !e.admissible));
      row.hidden = !match; if (match) shown++;
    });
    $('#haEvidenceEmpty').hidden = shown > 0;
    const branch = $('#haBranch').value, term = $('#haRuleSearch').value.trim().toLowerCase();
    $('#haRuleList').querySelectorAll('[data-rule-index]').forEach(row => {
      const r = state.rules[Number(row.dataset.ruleIndex)];
      row.hidden = (branch ? r.branch !== branch : ['monitoring', 'external'].includes(r.branch)) || (term && ![r.title, r.condition_text, r.output_text, ...Object.values(r.archive_guide?.fields || {}).map(f => f.label)].join(' ').toLowerCase().includes(term));
    });
    $('#haCreateForm').dispatchEvent(new Event('review-filter'));
  }
  async function beginRevision() {
    const c = state.current.case, p = c.packet;
    const sources = await request(`${api}library-sources?slope_id=${encodeURIComponent(c.slope_id)}`);
    if (sources.slope?.id !== c.slope_id) throw new Error('读取的资料与当前边坡不一致，请重新读取后再核对。');
    const rules = (await request('/api/rules/entries')).entries;
    state.previous = c.case_id; state.sources = sources; state.rules = rules;
    const part = state.history.find(h => h.case_id === c.case_id)?.part_raw ?? p.scope.subject?.part_raw ?? '';
    const seed = { part_raw: part, subject_id: p.scope.subject?.subject_id || '', testRun: !!c.test_run, fields: { periodPrecision: p.scope.time.precision || 'day', start: p.scope.time.start || '', end: p.scope.time.end || '', scenario: p.scope.scenario.code, actor: c.actor, reason: c.reason }, evidence: p.evidence.map(e => e.evidence_id), rules: p.rules.map(r => r.id || r.rule_id), calculations: [], version: null };
    renderSelection(seed); $('#haCase').hidden = true; updateURL({ editing: '1' }); saveDraft(true);
    $('#haSelection').scrollIntoView({ behavior: 'smooth' });
  }
  function safeURL(value) {
    if (!value) return '';
    try { const url = new URL(value, location.href); return url.origin === location.origin && ['http:', 'https:'].includes(url.protocol) ? url.href : ''; } catch (_) { return ''; }
  }
  function link(value, text) { const url = safeURL(value); return url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(text)} ↗</a>` : ''; }
  function updateURL(values) { const url = new URL(location.href); Object.entries(values).forEach(([k, v]) => v ? url.searchParams.set(k, v) : url.searchParams.delete(k)); history.replaceState(null, '', url); }
  function notice(message, error = false) {
    const el = $('#haNotice'); el.textContent = message || ''; el.className = error ? 'ha-error' : 'ha-status'; el.hidden = !message;
    const progress = $('#haJobProgress');
    if (progress) { progress.hidden = !state.job; progress.textContent = message || '研判正在进行，完成后会自动显示结果。'; }
    if (state.job && $('.ha-case-overview h3')) $('.ha-case-overview h3').textContent = '正在研判，完成后自动显示结果';
    else if (state.current && $('.ha-case-overview')) $('.ha-case-overview').outerHTML = caseOverview(state.current);
    if ($('#haEmptyResult')) $('#haEmptyResult').hidden = !!state.job;
    if (error) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }
  function selectionReady() {
    const form = $('#haCreateForm'), slopeId = state.selectedSlope;
    return !!slopeId && state.sourceStatus === 'ready' && state.sources?.slope.id === slopeId
      && $('#haSlope').value === slopeId && new URL(location.href).searchParams.get('slope_id') === slopeId
      && form?.dataset.slopeId === slopeId && !form.closest('section').hidden;
  }
  function busy(value) { state.busy = value; root.querySelectorAll('[data-busy]').forEach(el => { el.disabled = value || el.hasAttribute('data-stale') || (!!el.closest('#haCreateForm') && !selectionReady()); }); }
  function checked(name) { return [...root.querySelectorAll(`input[name="${name}"]:checked`)].map(el => el.value); }
  function usableRule(rule) { return !rule.archive_guide?.standalone_only && !rule.parameter_error && rule.source_status === 'current' && rule.kind !== 'incomplete' && ['context', 'trial'].includes(rule.mode); }
  const pendingCondition = code => ['unknown', 'other'].includes(code);
  function secondaryCitations(e) {
    const references = (e.references || []).slice(1);
    for (const entry of e.supporting_sources || []) {
      const source = entry.source || entry;
      for (const item of source.references || []) references.push({
        ...item, document:source.document, pdf_url:source.pdf_url, source_hash:source.source_hash
      });
    }
    return references;
  }
  function sourceDetails(e) {
    const citations = secondaryCitations(e);
    const additional = citations.map(r => {
      const page = r.page || r.physical_page, address = safeURL(r.pdf_url || (r.source_hash ? '/api/slope-library/source?source=' + encodeURIComponent(r.source_hash) : ''));
      return '<blockquote>' + esc(r.quote) + '</blockquote>' + esc(r.document || '') +
        (address && page ? link(address.split('#')[0] + '#page=' + page, '第 ' + page + ' 页') : '');
    }).join('');
    if (e.source_kind === 'manual') return '<details><summary>人工填写 · 查看依据</summary><p>' + esc(e.recorded_by) + ' · ' + esc(e.basis || e.source?.basis) + '</p><blockquote>' + esc(e.quote) + '</blockquote><p>仅作补充说明，不能替代现场记录和原件。</p>' + additional + '</details>';
    if (e.source_kind === 'field_observation') return `<details><summary>核对人工现场记录</summary><p>观察人：${esc(e.source?.observer || e.observer)} · 日期：${esc(e.source?.observed_at || e.observed_at)} · 录入人：${esc(e.source?.recorded_by || e.recorded_by || '')}</p><blockquote>${esc(e.quote)}</blockquote>${scopeUI?.summary(e.fact_scope) || ''}<p class="ha-muted">本次评估使用的是保存时的现场记录。</p>${additional}</details>`;
    const pdf = safeURL(e.pdf_url);
    const image = safeURL(e.image_url);
    return `<details><summary>核对原文与原页 · 第 ${esc(e.page ?? '?')} 页</summary><blockquote>${esc(e.quote)}</blockquote><p class="ha-source">${esc(e.label || e.document || '')} ${pdf ? link(`${pdf.split('#')[0]}#page=${e.page || 1}`, '打开 PDF 原页') : ''}</p>${scopeUI?.summary(e.fact_scope) || ''}${additional}${list(e.issues)}${image ? `<details><summary>查看原页图像</summary><a href="${esc(image)}" target="_blank" rel="noopener"><img loading="lazy" src="${esc(image)}" alt="第 ${esc(e.page)} 页原件"/></a></details>` : ''}</details>`;
  }
  function changeSummary(change) {
    const then = displayValue({value:change.previous_value,unit:change.previous_unit}) || '未填写';
    const now = displayValue({value:change.current_value,unit:change.current_unit}) || '未填写';
    const reason = change.reason ? `<details><summary>查看档案填写依据</summary><p>${esc(change.reason)}</p></details>` : '';
    return `<strong>${esc(change.field)}</strong> · 当时取值 ${esc(then)} · 现档 ${esc(now)}${reason}`;
  }
  function evidenceChanges(data) {
    const support = data?.support_changes?.length
      ? '<details><summary>档案已补充同值出处，原研判仍保留当时依据</summary>' +
        list(data.support_changes.map(c => c.field + ' · 新增 ' + c.count + ' 处')) + '</details>' : '';
    if (!data?.evidence_changes?.length) return support;
    return support + `<div class="ha-warning"><strong>所用证据与当前档案有差异</strong><ul>${data.evidence_changes.map(c => `<li>${changeSummary(c)}</li>`).join('')}</ul>请核对来源和现值。原评价保留当时的取值。</div>`;
  }
  function displayValue(e) {
    const raw = valueText(e.value);
    const unit = String(e.unit || '').trim();
    return unit && unit !== '1' && !raw.trimEnd().endsWith(unit) ? raw + ' ' + unit : raw;
  }
  function contextLabel(e) {
    return e.scope_use === 'local_observation' ? ['局部观察', e.subject_path || e.fact_scope?.subject?.part_raw].filter(Boolean).join(' · ') : '';
  }
  function evidenceLabel(e) {
    const source = e.source_kind === 'manual' ? ['人工填写',e.recorded_by] : e.source_kind === 'field_observation'
      ? ['现场记录', e.source?.observed_at || e.observed_at, e.source?.observer || e.observer]
      : [e.document, e.label !== e.document ? e.label : '', e.page ? `第 ${e.page} 页` : ''];
    return [contextLabel(e), (e.display_field || e.field) + ' ' + displayValue(e), '档案采用值', ...source].filter(Boolean).join(' · ');
  }
  const decisionText = code => ({accept:'采用',reject:'不采用',needs_evidence:'需补证'}[code] || code);
  function itemReceipt(result,item) {
    if (!item?.receipt_id) return null;
    return result.calculations?.find(r => r.receipt_id === item.receipt_id);
  }
  function reviewHistory(result,reviews,agreement) {
    return reviews.filter(r => r.result_id === result.result_id).map(r => {
      const details = (r.items || []).map(row => {
        const item = result.review_items?.find(i => i.item_id === row.item_id);
        const receipt = itemReceipt(result, item);
        const title = receipt ? calculationSummary(receipt, state.current.case.packet) : esc(item?.title || '历史核对项');
        return `<li>${title} · ${esc(decisionText(row.decision))} · ${esc(row.reason)}</li>`;
      });
      return `<div class="ha-review"><strong>${esc(r.actor)} · ${esc(r.decision === 'agree' ? agreement : label(r.decision))}</strong> ${esc(r.reason)} <small>${esc(dateText(r.created_at))}</small>
        ${details.length ? `<details><summary>逐项复核意见 · ${details.length} 项</summary><ul>${details.join('')}</ul></details>` : ''}</div>`;
    }).join('');
  }
  function itemReviewHTML(result,reviews) {
    if (!result.review_items?.length) return '';
    const prior = {};
    for (const r of reviews.filter(r=>r.result_id===result.result_id)) for(const item of r.items||[])prior[item.item_id]=item;
    const rows = result.review_items.map(item => {
      const receipt = itemReceipt(result,item);
      const status = {met:'满足',not_met:'不满足',unknown:'未知',conflict:'冲突'}[item.proposed_status];
      const description = receipt ? calcResult(receipt) : `<p class="ha-muted">${esc(basisLabel(item.basis_kind))}${status ? ' · 模型建议状态：'+status : ''}</p>
        ${item.reason ? `<p>模型解释（尚未核对）：${esc(item.reason)}</p>` : ''}
        ${item.support?.length ? `<details><summary>本项支持依据</summary>${evidenceReferences(item.support)}</details>` : ''}
        ${item.counterevidence?.length ? `<details><summary>本项反证</summary>${evidenceReferences(item.counterevidence)}</details>` : ''}`;
      const prev = prior[item.item_id];
      return `<fieldset class="ha-item-review" data-review-item="${esc(item.item_id)}"><legend>${esc(item.title)}</legend>
        ${description}
        ${prev ? `<p class="ha-muted">已有意见：${esc(decisionText(prev.decision))} · ${esc(prev.reason)}</p>` : ''}
        <label>本项意见<select data-item-decision><option value="">本次暂不新增意见</option><option value="accept" ${receipt && receipt.result?.status !== 'ok' ? 'disabled' : ''}>${receipt ? '认可本项计算回执' : '采用这项判断或缺项说明'}</option><option value="reject">不采用</option><option value="needs_evidence">需要补充证据</option></select></label>
        <label>逐项核对依据<textarea data-item-reason></textarea></label></fieldset>`;
    });
    return `<p class="ha-warning">以下逐项意见与技术校验分别保存。整体同意前，须核对所有项目，可分次记录。</p>${rows.join('')}`;
  }
  function skeleton() {
    root.innerHTML = `<div id="haNotice" role="status" aria-live="polite" hidden></div><section class="ha-card">${!state.slopes.length ? '<div class="ha-warning" id="haOnboarding"><p>还没有边坡档案。识别 PDF 后，在整表中确认位置和属性即可入库。</p><a class="button" href="./pdf-ingestion.html?new=1">上传或识别 PDF</a> <a class="button secondary" href="./slope-library.html">打开边坡资料库</a></div>' : ''}<div class="ha-toolbar"><h2>本次评价对象</h2><a id="haLibraryLink" href="./slope-library.html" target="_blank" rel="noopener">核对资料归属 ↗</a><a href="./rules.html" target="_blank" rel="noopener">阅读规则 ↗</a></div><label>边坡<select id="haSlope" data-busy><option value="">选择边坡</option>${state.slopes.map(s => `<option value="${esc(s.id)}">${esc(s.name || s.label || s.id)}</option>`).join('')}</select></label><div id="haHistory"></div></section><div id="haCase"></div><div id="haSelection"></div><section class="ha-card"><details id="haStandalone"><summary>独立试算 · 不写入边坡研判</summary><p class="ha-muted">用于检查计算方法。示例是合成数值，参数需自行填写。</p><label>方法<select id="haTrialMethod"><option value="">选择方法</option>${state.methods.map(m => `<option value="${esc(m.id)}">${esc(m.title)}</option>`).join('')}</select></label><div id="haTrialInputs"></div><button type="button" class="button secondary" data-action="trial" data-busy>独立试算</button><div id="haTrialResult"></div></details></section>`;
  }
  function renderHistory() {
    const current = state.current?.case;
    const isTest = c => c.test_run || c.test_only;
    const tests = state.history.filter(isTest);
    const showTests = state.showTests || (current && isTest(current));
    const rows = state.history.filter(c => showTests || !isTest(c));
    if (current && !rows.some(c => c.case_id === current.case_id)) rows.unshift(current);
    const options = rows.map(c => `<option value="${esc(c.case_id)}" ${c.case_id === current?.case_id ? 'selected' : ''}>${c.test_run ? '测试评估 · ' : c.test_only ? '调试 · ' : ''}${c.stale_reasons?.length ? '依据已变化 · ' : c.read_only ? '只读 · ' : ''}${esc(dateText(c.created_at))} · ${esc(c.part_raw || (c.subject_id ? '局部对象' : '整坡'))} · ${esc((c.reason || '已保存评价').slice(0, 36))}${(c.reason || '').length > 36 ? '…' : ''}</option>`);
    const warning = state.historyFailed ? '<p class="ha-warning" role="alert">历史列表暂未更新，当前操作不受影响。<button type="button" data-action="reload-history" data-busy class="button small secondary">重读历史列表</button></p>' : '';
    $('#haHistory').innerHTML = warning + (rows.length ? `<label>已保存的评价版本<select id="haHistorySelect" data-busy><option value="">新建评价 / 返回本坡草稿</option>${options.join('')}</select></label>` : warning ? '' : tests.length ? '<p class="ha-muted">尚无日常评估。</p>' : '<p class="ha-muted">尚无已保存的评价版本。</p>');
    if (tests.length && !(current && isTest(current))) $('#haHistory').insertAdjacentHTML('beforeend',`<label class="ha-check"><input type="checkbox" id="haTestHistory" ${showTests?'checked':''} /><span>显示测试和调试记录（${tests.length}）</span></label>`);
    if ($('#haHistorySelect')) $('#haHistorySelect').disabled = state.busy;
  }
  async function loadHistory(slopeId) {
    const revision = pageRevision;
    try {
      const data = await request(`${api}hybrid-history?slope_id=${encodeURIComponent(slopeId)}`);
      if (revision !== pageRevision || slopeId !== state.selectedSlope) return;
      state.history = data.cases || [];
      state.historyFailed = false;
    } catch {
      if (revision !== pageRevision || slopeId !== state.selectedSlope) return;
      state.historyFailed = true;
    }
    renderHistory();
  }
  async function loadSlope(slopeId, preserveCase = false) {
    const revision = pageRevision;
    saveDraft();
    state.selectedSlope = slopeId; state.sourceStatus = slopeId ? 'loading' : 'idle'; state.sources = null;
    state.showTests = false; state.history = []; state.historyFailed = false; $('#haHistory').innerHTML = ''; $('#haSelection').innerHTML = '';
    $('#haSlope').value = slopeId;
    $('#haLibraryLink').href = `./slope-library.html?slope_id=${encodeURIComponent(slopeId)}`;
    updateURL({ slope_id: slopeId, ...(!slopeId || slopeId !== query.get('slope_id') ? { suggest: null } : {}) });
    if (!preserveCase) { $('#haCase').hidden = false; state.current = null; state.previous = null; state.calculations = []; $('#haCase').innerHTML = ''; updateURL({ slope_id: slopeId, hybrid_case: null, hybrid_job: null, editing: null, history: null, record_route: null, record_kind: null, record_id: null }); }
    if (!slopeId) return;
    notice('正在读取本边坡的资料与现场证据…');
    $('#haSelection').innerHTML = '<section class="ha-card"><p role="status">正在读取所选边坡的资料，读取成功后才能保存本次证据。</p></section>';
    try {
      const sources = await request(`${api}library-sources?slope_id=${encodeURIComponent(slopeId)}`);
      if (revision !== pageRevision) return;
      if (sources.slope?.id !== slopeId) throw new Error('读取的资料与当前边坡不一致，请重试。');
      await loadHistory(slopeId);
      if (revision !== pageRevision) return;
      if (state.historyFailed && !preserveCase) throw new Error('当前边坡的历史记录读取失败，请重新读取后再开始评价。');
      state.sources = sources; state.sourceStatus = 'ready';
      renderSelection(); notice('');
    } catch (error) {
      if (revision !== pageRevision) return;
      state.sources = null; state.sourceStatus = 'failed'; state.history = []; $('#haHistory').innerHTML = '';
      $('#haSelection').innerHTML = `<section class="ha-card"><p class="ha-error">所选边坡的资料尚未读取成功，暂不能保存本次证据。已有草稿仍按各自边坡保留，可切回后继续核对。</p><button type="button" class="button secondary" data-action="retry-sources" data-busy>重新读取当前边坡资料</button></section>`;
      throw error;
    }
  }
  // Filter the existing controls in place so checkboxes, scope editors and drafts survive navigation.
  function reviewFilters(kind, step, listSelector) {
    const section = $(step), rows = $(listSelector);
    const evidence = kind === 'evidence';
    const search = section.querySelector('.ha-filter-grid');
    const panel = document.createElement('div');
    panel.className = 'ha-review-filters';
    panel.innerHTML = `<div class="ha-review-choices" role="group" aria-label="${evidence ? '证据' : '规则'}范围">
      <button type="button" data-view="review">已选及建议 <b></b></button>
      <button type="button" data-view="all">全部 <b></b></button>
      ${evidence ? '<button type="button" data-view="other">查反证及其他未选项 <b></b></button><button type="button" data-view="blocked">暂不可选 <b></b></button>' : ''}
      </div><details><summary>${evidence ? '搜索原文或页码' : '按名称或方向查找'}</summary></details>`;
    search.before(panel);
    panel.querySelector('details').append(search);
    if (evidence) $('#haEvidenceFilter').closest('label').hidden = true;
    const empty = document.createElement('p');
    empty.className = 'ha-muted';
    empty.textContent = '没有符合条件的记录，请切换至全部或清空筛选。';
    rows.after(empty);
    const cards = [...rows.querySelectorAll(':scope > article')].map(item => {
      return {item, input: item.querySelector('input[type=checkbox]'), suggested: !!item.querySelector('.ha-suggestion-tag')};
    });
    let view = cards.some(c => c.suggested || c.input.checked) ? 'review' : 'all';
    const buttons = panel.querySelectorAll('[data-view]');
    // Text, page or branch searches cover the whole list, including unselected records.
    function searchAll() { view = 'all'; rows.scrollTop = 0; }
    search.addEventListener('input', searchAll);
    search.addEventListener('change', searchAll);
    function filter() {
      const counts = {all: cards.length, review: 0, other: 0, blocked: 0};
      let visible = 0, selected = 0;
      for (const {item, input, suggested} of cards) {
        const match = {all: true, review: suggested || input.checked, other: !input.checked && !input.disabled, blocked: input.disabled};
        if (input.checked) selected++;
        for (const key of ['review','other','blocked']) if (match[key]) counts[key]++;
        item.hidden = item.hidden || !match[view];
        if (!item.hidden) visible++;
      }
      for (const button of buttons) {
        button.setAttribute('aria-pressed', String(button.dataset.view === view));
        button.querySelector('b').textContent = counts[button.dataset.view];
      }
      empty.hidden = visible > 0 || !cards.length;
      if (evidence) $('#haEvidenceEmpty').hidden = true;
      $(`[data-count="${kind}"]`).textContent = `已选 ${selected}/${cards.length}`;
    }
    panel.addEventListener('click', event => {
      const button = event.target.closest('[data-view]');
      if (!button) return;
      view = button.dataset.view;
      search.querySelectorAll('input,select').forEach(el => { el.value = ''; });
      panel.querySelector('details').open = false;
      rows.scrollTop = 0;
      updateSelection();
    });
    return filter;
  }

  function setupReviewSteps(form) {
    form.classList.add('ha-guided');
    const nav = form.querySelector('.ha-steps');
    const steps = [$('#haEvidenceStep'), $('#haRuleStep'), $('#haScopeStep')];
    const titles = ['核对依据', '核对判据', '确认'];
    nav.innerHTML = steps.map((step,i) => `<button type="button" data-step="${i}" aria-controls="${step.id}">
      ${i+1} ${titles[i]} ${i < 2 ? `<small data-count="${i ? 'rules' : 'evidence'}"></small>` : ''}</button>`).join('');
    form.prepend(nav);
    const controls = document.createElement('div');
    controls.className = 'ha-review-next';
    controls.innerHTML = '<button type="button" class="button secondary">上一步</button><button type="button" class="button">下一步</button>';
    $('#haCalculations').after(controls);
    const previous = controls.firstElementChild, next = controls.lastElementChild;
    const confirmation = document.createElement('div');
    confirmation.className = 'ha-review-summary';
    steps[2].prepend(confirmation);
    form.addEventListener('keydown', event => {
      if (event.key === 'Enter' && event.target.matches('input') && !event.isComposing) event.preventDefault();
    });
    let active = 0;
    function showStep(index, navigate = true) {
      active = index;
      const confirming = active === 2;
      steps.forEach((step, i) => { step.hidden = i !== active; });
      nav.querySelectorAll('[data-step]').forEach((el, i) => el.setAttribute('aria-current', i === active ? 'step' : 'false'));
      $('#haCalculations').hidden = active !== 1;
      $('.ha-selection-footer').hidden = !confirming;
      const suggestions = form.querySelector('.ha-suggestions');
      if (suggestions) suggestions.hidden = confirming;
      previous.hidden = active === 0;
      next.hidden = confirming;
      next.textContent = '下一步 · ' + (titles[active + 1] || '');
      if (confirming) {
        const evidence = checked('haEvidence'), rules = checked('haRule');
        const chosen = state.sources.evidence.filter(e => evidence.includes(e.evidence_id));
        const selectedTitles = state.rules.filter(r => rules.includes(r.id)).map(r => r.title);
        confirmation.innerHTML = `<strong>${esc(state.sources.slope.name || state.sources.slope.label)} · ${esc(state.sources.part_raw || (state.sources.subject_id ? '局部对象' : '整坡'))} · ${evidence.length} 条证据 · ${rules.length} 条规则</strong>
          ${!evidence.length || !rules.length ? '<p class="ha-warning">请返回前两步，至少选择一条证据和一条规则。</p>' :
          `<p>${esc(selectedTitles.join('、'))}</p><details><summary>复查所选原文</summary>${list(chosen.map(e => evidenceLabel(e) + ' · ' + e.quote))}</details>`}
          ${state.calculations.length ? `<strong>本次计算 · ${state.calculations.length} 项</strong>${state.calculations.map(c => calculationSummary(c, state.sources)).join('')}` : ''}
          ${pendingCalculation() ? '<p class="ha-warning">还有参数未加入。请返回第 2 步加入计算或清空待录内容。</p>' : ''}`;
      }
      if (navigate) {
        nav.querySelector('[aria-current="step"]').focus({preventScroll:true});
        nav.scrollIntoView({block:'start'});
      }
    }
    nav.addEventListener('click', event => {
      const button = event.target.closest('[data-step]');
      if (button) showStep(Number(button.dataset.step));
    });
    previous.addEventListener('click', () => showStep(active - 1));
    next.addEventListener('click', () => showStep(active + 1));
    const evidenceFilter = reviewFilters('evidence', '#haEvidenceStep', '#haEvidenceList');
    const ruleFilter = reviewFilters('rules', '#haRuleStep', '#haRuleList');
    form.addEventListener('review-filter', () => { evidenceFilter(); ruleFilter(); });
    const primary = [...$('#haEvidenceList').querySelectorAll('.ha-suggestion-tag')];
    if (primary.length === 1) primary[0].closest('article').querySelector('details').open = true;
    showStep(0, false);
    updateSelection();
  }

  function prepareSuggestions(draft) {
    const data = state.sources, proposed = data.suggestions;
    if (state.previous) { setupReviewSteps($('#haCreateForm')); return; }
    if (!proposed || state.current) return;
    const form = $('#haCreateForm');
    const inputs = [];
    for (const [name, ids] of [['haEvidence', proposed.evidence_ids], ['haRule', proposed.rule_ids]]) {
      const suggested = new Set(Array.isArray(ids) ? ids : []);
      for (const el of form.querySelectorAll(`[name="${name}"]`)) {
        if (el.disabled || !suggested.has(el.value)) continue;
        const row = el.closest('article');
        row.querySelector('strong').insertAdjacentHTML('beforebegin', '<span class="ha-suggestion-tag">建议核对</span>');
        inputs.push(el);
      }
    }
    // Move suggested records ahead of the long list, preserving their original order.
    for (const input of [...inputs].reverse()) {
      const item = input.closest('article');
      item.parentElement.prepend(item);
    }
    const count = inputs.filter(el => el.name === 'haEvidence').length;
    const notes = values => Array.isArray(values) ? list(values.filter(s => typeof s === 'string')) : '';
    const gaps = notes(proposed.gaps), reasons = notes(proposed.reasons);
    const records = new Map((data.unfiltered?.evidence || data.evidence).map(e => [e.evidence_id,e]));
    const leads = (proposed.leads || []).filter(item => records.has(item.evidence_id));
    const clues = leads.length ? '<details class="ha-review-gaps"><summary>可查原文 ' + leads.length +
      ' 条 · ' + esc(leads[0].reason) + '</summary><p>这些线索只供查阅。核实对象、阶段和调查依据后再使用。</p>' +
      leads.map(item => {
        const e = records.get(item.evidence_id);
        return '<article><strong>' + esc([item.part,e.field,displayValue(e)].filter(Boolean).join(' · ')) +
          '</strong><p>' + esc(item.references.join('、') + ' · ' + item.reason) + '</p>' + sourceDetails(e) + '</article>';
      }).join('') + '</details>' : '';
    const area = document.createElement('section');
    area.className = 'ha-suggestions';
    area.innerHTML = `<div class="ha-toolbar"><p role="status" aria-live="polite"></p>
      ${inputs.length ? '<button class="button small secondary" type="button" data-choice="select" data-busy>勾选建议项</button><button class="button small ghost" type="button" data-choice="clear" data-busy>取消建议项勾选</button>' : ''}</div>

      ${clues}
      ${gaps ? `<details class="ha-review-gaps"><summary>待核对 ${proposed.gaps.length} 项 · ${esc(proposed.gaps[0])}</summary>${gaps}</details>` : ''}
      ${reasons ? `<details><summary>查看建议依据</summary>${reasons}</details>` : ''}`;
    $('#haDraftStatus').after(area);
    const status = area.querySelector('[role="status"]');
    function choose(select) {
      inputs.forEach(el => { el.checked = select; });
      if (select && !draft) {
        if ([...form.elements.scenario.options].some(o => o.value === proposed.scenario)) form.elements.scenario.value = proposed.scenario;
        const period = proposed.time;
        if (period && ['day','month','unknown'].includes(period.precision)) {
          form.elements.periodPrecision.value = period.precision;
          setPeriodInputs(form);
          form.elements.start.value = period.start || '';
          form.elements.end.value = period.end || '';
        }
      }
      form.elements.reviewed.checked = false;
      refreshCalcOptions();
      updateSelection();
      status.textContent = select
        ? `建议核对 ${count} 条证据、${inputs.length - count} 条规则，尚未确认。`
        : '已取消建议项勾选，其余选择保留。';
    }
    area.addEventListener('click', event => {
      const button = event.target.closest('[data-choice]');
      if (!button || state.busy || !selectionReady()) return;
      choose(button.dataset.choice === 'select');
      saveDraft();
    });
    if (draft) status.textContent = '已保留你的草稿，建议项仅作标记。';
    else if (inputs.length) choose(true);
    else status.textContent = '暂无自动建议，可在「全部」中核对依据和判据。';
    if (!draft) $('#haDraftStatus').textContent = '';
    setupReviewSteps(form);
  }

  function setPeriodInputs(form) {
    const mode = form.elements.periodPrecision.value;
    const unknown = mode === 'unknown';
    for (const input of [form.elements.start, form.elements.end]) {
      input.closest('label').hidden = unknown;
      input.required = !unknown;
      input.disabled = unknown;
      input.type = mode === 'month' ? 'month' : 'date';
      if (unknown) input.value = '';
    }
    form.querySelector('[data-period-note]').hidden = !unknown;
  }
  function renderSelection(seed, change) {
    if (!state.sources) return;
    const hidden = state.current && !state.previous;
    const source = state.sources.unfiltered || state.sources;
    let draft = seed;
    if (change) {
      // A different target never inherits checked evidence, trials or confirmation.
      state.partDrafts.set(state.sources.subject_id || state.sources.part_raw, draftData());
      draft = state.partDrafts.get(change.part_raw);
    } else {
      state.partDrafts = new Map();
      if (!hidden) {
        try { draft = JSON.parse(sessionStorage.getItem(draftKey())) || seed; } catch (_) { /* Storage can be disabled. */ }
      }
    }
    const requested = change?.part_raw ?? (draft?.subject_id || draft?.part_raw || '');
    const target = requested && source.parts?.find(item => (item.subject_id || item.part_raw) === requested);
    const missing = requested && !target;
    const part = target?.part_raw || '';
    const data = state.sources = { ...source, unfiltered: source, part_raw: part, subject_id: target?.subject_id || '',
      suggestions: target ? target.suggestions : source.suggestions,
      evidence: source.evidence.filter(e => target ? (target.subject_id ? target.subject_id === e.subject_id :
        !e.subject_id && e.part_raw === part) : !(e.part_raw || e.subject_id) || e.local_observation)
        .map(e => ({ ...e, scope_use: !target && (e.part_raw || e.subject_id) ? 'local_observation' : 'target',
          parameter: target ? target.parameters?.[e.evidence_id] : (e.part_raw || e.subject_id) ? null : e.parameter }))
    };
    const pages = [...new Set(data.evidence.flatMap(e => [e.page,
      ...secondaryCitations(e).map(ref => ref.page || ref.physical_page)]).filter(Boolean))].sort((a,b) => a-b);
    const unavailable = state.rules.filter(r => r.source_status !== 'current').length;
    $('#haSelection').innerHTML = `<section class="ha-card ha-selection" ${hidden ? 'hidden' : ''}><form id="haCreateForm" novalidate data-slope-id="${esc(data.slope.id)}">
      <div class="ha-toolbar ${state.previous ? 'ha-revision' : ''}"><h2>${state.previous ? '补充核对 · 建立新评价' : '准备本次研判'}</h2>${state.previous ? '<button type="button" class="button ghost" data-action="cancel-version">返回已保存结果</button>' : ''}</div>
      ${data.parts?.length ? `<label>研判对象<select id="haTargetPart" data-busy><option value="">整坡</option>${data.parts.map(p => `<option value="${esc(p.subject_id || p.part_raw)}"${p === target ? ' selected' : ''}>${esc(p.part_raw || "局部对象")}${p.subject_id && (!p.part_raw || data.parts.filter(a => a.part_raw === p.part_raw).length > 1) ? " · " + esc(p.subject_id.slice(-7)) : ""}</option>`).join('')}</select></label>` : ''}
      ${data.evidence.some(e => e.scope_use === 'local_observation') ? '<small class="ha-muted">局部观察仅供补充，不能代替整坡参数或判断依据。</small>' : ''}
      ${missing ? '<p class="ha-warning" role="alert">原研判对象已没有可用依据。当前显示整坡，未带入原选择和计算，请重新核对。</p>' : ''}
      <p id="haDraftStatus" class="ha-muted">选择和填写内容会保留在当前标签页；保存后才进入评价记录。</p>
      ${state.previous ? evidenceChanges(state.current) : ''}
      <nav class="ha-steps" aria-label="本次研判步骤"><a href="#haEvidenceStep">1 核对依据</a><a href="#haRuleStep">2 核对判据</a><a href="#haScopeStep">3 确认</a></nav>
      <section id="haEvidenceStep" class="ha-step"><h3>1 核对依据</h3><p data-help="怎样核对资料">只列已采用且来源可核验的档案值。同一值的多个出处合并展示。不同部位、阶段、工况请分别核对。</p>
      ${data.excluded_records?.length ? '<details><summary>档案中另有 ' + data.excluded_records.length + ' 项未作为研判依据</summary>' + list(data.excluded_records.map(r => r.field + ' · ' + displayValue(r) + ' · ' + r.reason)) + '</details>' : ''}
      ${!data.evidence.length ? `<div class="ha-warning">${data.parts?.length ? '没有整坡证据，可在上方选择具体对象。' : '还没有可用于本次研判的证据。'}<a href="${libraryURL()}" target="_blank" rel="noopener">去资料库补充并采用档案值</a>，完成后刷新此页。</div>` : ''}
      <div class="ha-filter-grid"><label>查找资料<input id="haEvidenceSearch" type="search" placeholder="部位、观察项、关键词或原文"/></label><label>原件页序<select id="haEvidencePage"><option value="">全部页</option>${pages.map(p => `<option value="${esc(p)}">第 ${esc(p)} 页</option>`).join('')}</select></label><label>查看范围<select id="haEvidenceFilter"><option value="">全部记录</option><option value="selected">已选</option><option value="unselected">可用但未选</option><option value="unavailable">待处理</option></select></label></div>
      <p id="haCoverage" class="ha-warning"></p><div class="ha-evidence-list" id="haEvidenceList">${data.evidence.map((e,i) => `<article class="ha-item" data-evidence-index="${i}" data-unavailable="${!e.admissible}"><label class="ha-check"><input type="checkbox" name="haEvidence" value="${esc(e.evidence_id)}" ${e.admissible ? '' : 'disabled'}/><span><strong>${e.scope_use === 'local_observation' ? '局部观察 · ' : ''}${esc(e.display_field || e.field)}：${esc(displayValue(e))}</strong><small>${e.review_status === 'archive_adopted' ? '档案采用值 · ' : ''}${e.source_kind === 'manual' ? '人工填写' : e.source_kind === 'field_observation' ? '人工现场记录 · ' + esc(e.observed_at || e.source?.observed_at || '') : esc(e.label || e.document) + ' · 第 ' + esc(e.page ?? '?') + ' 页'}${e.admissible ? '' : ' · ' + esc(e.excluded_reason || '归属或原文待核对，暂不可采用')}</small></span></label>${e.scope_hint ? `<p class="ha-scope-hint">${esc(e.scope_hint)}</p>` : ''}${sourceDetails(e)}<a href="${libraryURL()}#attributes">在档案中核对和修订</a>${!e.admissible ? `<a href="${libraryURL()}" target="_blank" rel="noopener">处理资料归属（在新页打开）</a>` : ''}</article>`).join('')}<p id="haEvidenceEmpty" hidden>没有符合条件的记录，请更换关键词或查看范围。筛选不会取消已选项。</p></div></section>
      <section id="haRuleStep" class="ha-step"><h3>2 核对判据</h3><p data-help="怎样选择规则">选择符合本次问题和现场条件的规则。缺少哪些资料，会在评估结果中列出。</p>
      <div class="ha-filter-grid"><label>查找规则<input id="haRuleSearch" type="search" placeholder="例如：变形、发育程度、稳定系数"/></label><label>判断方向<select id="haBranch"><option value="">全部当前类别</option>${Object.entries({macro:'查看变形与破坏迹象',standard:'对照规范判断发育程度',calculation:'根据参数进行计算',scoring:'按指标取分',integration:'综合各项结果',monitoring:'监测资料（暂缓）',external:'外力资料（暂缓）'}).map(([key,text]) => `<option value="${key}">${text}</option>`).join('')}</select></label></div>
      ${unavailable ? `<p class="ha-warning">${unavailable} 条规则的来源文件暂不可用，不能选入。可打开规则查看缺失来源，由规则维护人员核对原件位置。</p>` : ''}
      <div class="ha-rule-cards" id="haRuleList">${state.rules.map((r,i) => r.kind === 'incomplete' || r.mode === 'disabled' ? '' : `<article class="ha-item" data-rule-index="${i}" data-branch="${esc(r.branch)}"><label class="ha-check"><input name="haRule" type="checkbox" value="${esc(r.id)}" ${usableRule(r) ? '' : 'disabled'}/><span><strong>${esc(r.title)}</strong><small>${esc(reading ? reading.modeLabel(r) : label(r.mode))} · 第 ${esc(r.revision)} 版${r.parameter_error ? ' · 固定参数待维护' : r.source_status !== 'current' ? ' · 原件待恢复' : ''}</small></span></label>
      <p class="ha-rule-output">可回答：${esc(r.output_text || '判据尚未完整，不能独立给出结论。')}</p><details><summary>采用前核对：条件、所需资料与限制</summary>${reading ? reading.renderConditions(r) : `<p class="ha-preserve">${esc(r.condition_text)}</p>`}<h4>需要的资料</h4>${list(r.input_requirements)}${reading?.renderArchiveGuide(r) || ''}<h4>使用限制</h4>${reading ? reading.renderLimitations(r) : list(r.limitations)}${r.evaluation_policy ? `<p class="ha-muted">需逐项核对 ${r.evaluation_policy.conditions.length} 个条件；系统自动加入中高风险排查。缺证据或有冲突时不提出低风险候选。</p>` : ''}</details><a href="${ruleURL(r.id)}" target="_blank" rel="noopener">阅读完整规则与原文 ↗</a></article>`).join('')}</div></section>
      <details id="haCalculations"><summary>需要数值计算？选择档案参数</summary><p class="ha-muted">请选择已核实的精确值。范围和约数不直接取作试算参数。缺少完整参数定义的方法仅可独立试算。</p><label>所选规则中的计算项<select id="haCalcRule"><option value="">先选定可试算规则</option></select></label><div id="haCalcInputs"></div><label>补充取值说明（可选）<textarea id="haParameterBasis" placeholder="各参数来自哪一页、哪一段或哪项核对"></textarea></label><button type="button" class="button secondary" data-action="add-calculation">加入本次计算</button><button type="button" class="button ghost" data-action="clear-calculation">清空待录内容</button><div id="haCalcQueue"></div></details>
      <section id="haScopeStep" class="ha-step"><h3>3 确认评价时段和工况</h3><p data-help="评价时段怎么填">填写这次要评价的时间范围，例如一次降雨过程。资料本身的观测日期请在上一步核对。</p><div class="ha-grid"><label>评价时段<select name="periodPrecision"><option value="day">按日期</option><option value="month">按月份</option><option value="unknown">时间不详</option></select></label><span class="ha-muted" data-period-note hidden>保留时间不详，不推定观测日或同期发生。</span><label>开始<input type="date" name="start" required/></label><label>结束<input type="date" name="end" required/></label><label>评价工况<select name="scenario" required><option value="">请选择</option><option value="not_applicable">工况不适用（如静态坡度）</option><option value="unknown">工况待核对（可先保存）</option><option value="natural">天然工况</option><option value="normal">正常工况</option><option value="rainfall">降雨工况</option><option value="saturated">饱和工况</option><option value="storm">暴雨工况</option><option value="seismic">地震工况</option><option value="other">资料记载的其他工况（仅保存）</option></select></label><label>核对人<input name="actor" required autocomplete="name"/></label></div><label>核对说明<textarea name="reason" required placeholder="例如：采用报告哪次调查、哪些部位的记录；为何适用这些规则。"></textarea></label><label class="ha-check"><input type="checkbox" name="testRun" ${state.previous && state.current?.case?.test_run ? 'checked disabled' : ''}/><span>标记为测试评估，不进入日常列表。真实模型调用仍会产生用量。</span></label><label class="ha-check"><input type="checkbox" name="reviewed" required/><span>已核对所选证据的真实来源、边坡对象和评价时段</span></label></section>
      <footer class="ha-selection-footer"><strong id="haSelectionCount" aria-live="polite"></strong><div class="ha-toolbar"><button type="submit" class="button" data-busy>保存证据并开始研判</button><small>将调用模型</small><button type="button" class="button secondary" data-action="create-only" data-busy>仅保存本次证据</button><small>不调用模型，可稍后继续</small></div></footer></form></section>`;
    state.calculations = [];
    updateSelection(); renderCalcQueue();
    if (!hidden) {
      const form = $('#haCreateForm');
      if (change && !draft) {
        form.elements.actor.value = change.actor;
        form.elements.testRun.checked = change.testRun || form.elements.testRun.disabled;
      }
      if (!missing) restoreSelection(draft);
      prepareSuggestions(draft);
      if (missing) {
        $('#haDraftStatus').textContent = '';
        const status = form.querySelector('.ha-suggestions [role="status"]');
        if (status) status.textContent = '请按当前对象重新选择依据。';
      }
    }
    busy(state.busy);
  }
  // Independent trials started from the rule library use the version in the link.
  // Keep both the calculation and return route separate from any open assessment.
  let boundTrial = null;
  function returnRuleURL() {
    const params = new URLSearchParams();
    for (const key of ['rule_id', 'slope_id', 'hybrid_case', 'editing', 'suggest']) {
      if (query.get(key)) params.set(key, query.get(key));
    }
    return './rules.html?' + params;
  }
  function intervalFields(fixed, prefix) {
    const angle = fixed.unit === 'deg';
    const unit = angle ? '°' : fixed.unit;
    const range = b => [
      b.lower == null ? '' : `${b.lower}${unit} ${b.lower_inclusive ? '≤' : '<'} `,
      angle ? '坡度' : '数值',
      b.upper == null ? '' : ` ${b.upper_inclusive ? '≤' : '<'} ${b.upper}${unit}`
    ].join('');
    const rows = fixed.bands.map(b => `<tr><td>${esc(range(b))}</td><td>${esc(b.score)} 分</td></tr>`).join('');
    return `<label class="ha-angle-input">${angle ? '坡度（°）' : '数值（' + esc(unit) + '）'}<input type="number" step="any" inputmode="decimal" data-input="x" data-type="number" data-prefix="${prefix}" ${angle ? 'min="0" max="90" placeholder="请输入 0 到 90 之间的角度"' : ''}/></label>
      <details class="ha-trial-bands"><summary>查看分档及边界</summary><div class="ha-table-scroll"><table><thead><tr><th>取值范围</th><th>分项得分</th></tr></thead><tbody>${rows}</tbody></table></div></details>`;
  }
  function intervalResult(r) {
    const detail = r.intermediates || {}, matches = detail.matches || [];
    const unit = detail.input_unit === 'deg' ? '°' : detail.input_unit;
    const input = `${esc(detail.x)}${esc(unit)}`;
    if (r.status === 'ok' && matches.length === 1 && Number.isFinite(r.value)) {
      return `<article class="ha-trial-value"><strong>${esc(r.value)} 分</strong><p>${input} 对应「${esc(matches[0].label)}」档。仅为分项试算，未加权或评定等级。</p></article>`;
    }
    if (r.status === 'unresolved_rule') {
      const reason = matches.length
        ? `<p>${input} 位于重叠边界，请核对取分口径。</p>${list(matches.map(m => `「${m.label}」档 · ${m.score} 分`))}`
        : `<p>当前规则没有覆盖 ${input}，请核对原表和输入单位。</p>`;
      return `<div class="ha-warning"><strong>暂不能确定得分</strong>${reason}未自动选档或评定等级。</div>`;
    }
    return '<p class="ha-error">分档或输入不完整，请核对数值。若仍无法试算，请返回规则库检查分档设置。</p>';
  }
  async function openRuleTrial() {
    document.title = '规则试算 · SlopeKG';
    const heading = document.querySelector('.page-heading h1');
    if (heading) heading.textContent = '规则试算';
    for (const item of document.querySelectorAll('.local-records, .page-heading .assessment-links')) item.hidden = true;
    root.innerHTML = `<section class="ha-card ha-bound-trial" id="haStandalone">
      <a href="${esc(returnRuleURL())}">← 返回规则库核对原文</a>
      <div id="haNotice" role="status" aria-live="polite">正在核对规则版本…</div><div id="haTrialPanel"></div></section>`;
    if (!['method', 'rule_id', 'revision'].every(k => query.getAll(k).length === 1 && query.get(k)?.trim()) ||
        !/^[1-9]\d*$/.test(query.get('revision')) || !Number.isSafeInteger(Number(query.get('revision')))) {
      throw new Error('试算链接缺少有效的规则、版本或方法，请从规则库重新进入。');
    }
    const [rule, methods] = await Promise.all([
      request('/api/rules/entry?id=' + encodeURIComponent(query.get('rule_id'))),
      request(api + 'methods')
    ]);
    if (rule.id !== query.get('rule_id') || rule.revision !== Number(query.get('revision')) ||
        (rule.latest_revision != null && rule.latest_revision !== rule.revision)) {
      throw new Error('规则版本与链接不一致，请返回规则库核对当前版本。');
    }
    state.methods = methods.methods || [];
    const method = state.methods.find(m => m.id === query.get('method'));
    if (!method || rule.method_id !== method.id || rule.kind !== 'deterministic' || rule.mode !== 'trial' ||
        rule.source_status !== 'current' || !rule.executable) {
      throw new Error('该规则的来源、启用状态或计算方法已变化，请返回规则库核对。');
    }
    const fixed = rule.method_parameters || {};
    const interval = method.id === 'interval_score';
    if (interval && (!Array.isArray(fixed.bands) || !fixed.bands.length || !fixed.unit ||
        fixed.bands.some(b => !b || !Number.isFinite(b.score)))) {
      throw new Error('该规则尚未设置完整的分档与单位，请联系规则维护人。');
    }
    boundTrial = rule;
    notice('');
    $('#haTrialPanel').innerHTML = `<h2>${esc(rule.title)} <span class="ha-tag">第 ${esc(rule.revision)} 版</span></h2>
      <p class="ha-muted">独立试算，不会写入边坡研判。</p>
      <div id="haTrialInputs">${inputFields(method, 'trial', fixed)}</div>
      <button type="button" class="button" data-action="trial" data-busy>${interval ? '试算分项得分' : '开始试算'}</button>
      <div id="haTrialResult" role="status" aria-live="polite"></div>`;
  }
  let trialVersion = 0;
  function invalidateTrial() {
    ++trialVersion;
    if ($('#haTrialResult')) $('#haTrialResult').innerHTML = '';
  }
  async function runTrial() {
    const rule = boundTrial;
    const methodId = rule?.method_id || $('#haTrialMethod')?.value;
    if (!methodId) throw new Error('请选择计算方法。');
    invalidateTrial();
    const version = trialVersion;
    const interval = methodId === 'interval_score';
    if (interval && !rule) throw new Error('请先从规则库选择要试算的分表。');
    if (interval) {
      const input = $('#haTrialInputs [data-input=x]');
      if (!input.value || !input.checkValidity()) {
        input.focus();
        throw new Error(rule.method_parameters.unit === 'deg' ? '请填写 0° 到 90° 之间的坡度。' : '请填写有效的试算数值。');
      }
    }
    const body = { method_id: methodId, inputs: readInputs('trial') };
    if (rule) Object.assign(body, {rule_id: rule.id, rule_revision: rule.revision});
    let result;
    try { result = await request(api + 'calculate', { method: 'POST', body }); }
    catch (error) {
      if (version === trialVersion) throw error;
      return;
    }
    if (version !== trialVersion) return;
    if (rule && (result.rule_id !== rule.id || result.rule_revision !== rule.revision || result.method_id !== methodId)) {
      throw new Error('计算回执与规则版本不符，本次不显示结果。请返回规则库重新试算。');
    }
    $('#haTrialResult').innerHTML = interval ? intervalResult(result) : calcResult(result);
  }

  function inputFields(method, prefix, fixed = {}) {
    if (!method) return '';
    if (method.id === 'interval_score') {
      if (Array.isArray(fixed.bands) && fixed.bands.length && fixed.unit) return intervalFields(fixed, prefix);
      const links = state.rules.filter(r => r.method_id === method.id && r.executable).map(r => {
        const search = new URLSearchParams({method: method.id, rule_id: r.id, revision: r.revision});
        const current = new URL(location.href).searchParams;
        for (const key of ['slope_id', 'hybrid_case', 'editing', 'suggest']) {
          if (current.get(key)) search.set(key, current.get(key));
        }
        return `<a class="button secondary" href="?${esc(search.toString())}">${esc(r.title)}</a>`;
      });
      return `<p>不同表格的分档不同，请先选择一条规则。</p><div class="ha-toolbar">${links.join('') || '<a href="./rules.html">前往规则库核对分档与单位</a>'}</div>`;
    }
    const required = method.input_schema?.required || [];
    return `<p class="ha-muted">${esc(method.source)}；输入单位以各字段为准。</p>${method.formula_lines?.length ? `<section class="ha-formula">${method.formula_lines.map(line => `<p>${esc(line)}</p>`).join('')}</section>${list(method.limitations)}` : ''}<div class="ha-grid">${Object.entries(method.input_schema?.properties || {}).filter(([key]) => !(key in fixed)).map(([key, spec]) => {
      const title = `${spec.title || (key === 'slices' ? '条块参数' : key)}${spec.unit ? ` (${spec.unit})` : ''}${required.includes(key) ? ' *' : ''}`;
      if (spec.ui_hint === 'slice_table' || key === 'slices' && spec.items?.properties) return `<fieldset class="ha-slice-editor" data-method="${esc(method.id)}" data-prefix="${prefix}"><legend>${esc(title)}</legend><p class="ha-muted">请按表中单位逐条填写。留空表示未提供。</p><div class="ha-table-scroll"><table><thead><tr><th>条块</th>${Object.values(spec.items.properties).map(s => `<th>${esc(s.title)}<small>${esc(s.unit)}</small></th>`).join('')}<th>操作</th></tr></thead><tbody>${sliceRow(spec, 1)}</tbody></table></div><button type="button" class="button secondary" data-action="add-slice">添加条块</button></fieldset>`;
      if (key === 'solver' && (boundTrial || prefix === 'case')) return `<details><summary>迭代设置（选填）</summary>${Object.entries(spec.properties).map(([k,v]) =>
        `<label>${esc(v.title || '迭代上限')}<input type="number" step="any" data-solver="${esc(k)}" data-prefix="${prefix}" placeholder="默认 ${esc(v.default)}"/></label>`).join('')}</details>`;
      if (key === 'bracket' && (boundTrial || prefix === 'case')) return `<details><summary>反算稳定系数（与正算二选一）</summary>${['区间下限','区间上限'].map(s =>
        `<label>${s}<input type="number" step="any" data-bound data-prefix="${prefix}"/></label>`).join('')}</details>`;
      if (spec.type === 'object' || spec.type === 'array') return `<details><summary>${esc(title)} · 结构化参数</summary><textarea class="ha-json" data-input="${esc(key)}" data-type="json" data-prefix="${prefix}" aria-label="${esc(title)}" placeholder="尚未填写；请根据原始资料输入 JSON"></textarea></details>`;
      if (spec.enum) return `<label>${esc(title)}<select data-input="${esc(key)}" data-prefix="${prefix}"><option value="">尚未填写</option>${spec.enum.map(v => `<option value="${esc(v)}">${esc(v === 'normal' ? '正常工况' : v === 'natural' ? '天然工况' : v)}</option>`).join('')}</select></label>`;
      return `<label>${esc(title)}<input data-input="${esc(key)}" data-prefix="${prefix}" data-type="${spec.type === 'number' || spec.type === 'integer' ? 'number' : 'string'}" type="${spec.type === 'number' || spec.type === 'integer' ? 'number' : 'text'}" step="any" placeholder="尚未填写"/></label>`;
    }).join('')}</div>${boundTrial ? '' : `${Object.keys(fixed).length ? `<details><summary>本规则的固定判据（不可用参数覆盖）</summary><pre>${esc(JSON.stringify(fixed, null, 2))}</pre></details>` : ''}<details><summary>查看合成示例与字段定义（不会自动填入）</summary><p class="ha-muted">以下仅说明软件输入格式，不是本边坡的参数或验证案例。</p><pre>${esc(JSON.stringify(method.example, null, 2))}</pre><pre>${esc(JSON.stringify(method.input_schema, null, 2))}</pre></details>`}`;
  }
  function sliceRow(spec, index) {
    return `<tr><th scope="row">${index}</th>${Object.entries(spec.items.properties).map(([key, field]) => `<td><input type="number" step="any" data-slice-field="${esc(key)}" aria-label="第 ${index} 条 · ${esc(field.title)} (${esc(field.unit)})" placeholder="未填写"/></td>`).join('')}<td><button type="button" class="button ghost" data-action="remove-slice" aria-label="移除第 ${index} 条">移除</button></td></tr>`;
  }
  function numberSlices(editor) {
    const spec = state.methods.find(m => m.id === editor.dataset.method).input_schema.properties.slices;
    editor.querySelectorAll('tbody tr').forEach((row, index) => {
      row.querySelector('th').textContent = index + 1;
      row.querySelectorAll('[data-slice-field]').forEach(input => { const f = spec.items.properties[input.dataset.sliceField]; input.setAttribute('aria-label', `第 ${index + 1} 条 · ${f.title} (${f.unit})`); });
      row.querySelector('button').setAttribute('aria-label', `移除第 ${index + 1} 条`);
    });
  }
  function readInputs(prefix) {
    const inputs = {};
    root.querySelectorAll(`[data-prefix="${prefix}"][data-input]`).forEach(el => {
      const raw = el.value.trim(); if (!raw) return;
      try { inputs[el.dataset.input] = el.dataset.type === 'json' ? JSON.parse(raw) : el.dataset.type === 'number' ? Number(raw) : raw; } catch (_) { throw new Error(`${el.dataset.input} 的 JSON 格式有误`); }
      if (el.dataset.type === 'number' && !Number.isFinite(inputs[el.dataset.input])) throw new Error(`${el.dataset.input} 需要有限数值`);
    });
    root.querySelectorAll(`[data-prefix="${prefix}"][data-solver]`).forEach(el => {
      if (el.value.trim()) (inputs.solver ||= {})[el.dataset.solver] = Number(el.value);
    });
    const bracket = [...root.querySelectorAll(`[data-prefix="${prefix}"][data-bound]`)].map(el => el.value.trim());
    if (bracket.some(Boolean)) {
      if (!bracket.every(Boolean)) throw new Error('请同时填写反算区间的下限和上限。');
      inputs.bracket = bracket.map(Number);
    }
    const table = root.querySelector(`.ha-slice-editor[data-prefix="${prefix}"]`);
    if (table) inputs.slices = [...table.querySelectorAll('tbody tr')].map(row => {
      const values = {};
      row.querySelectorAll('[data-slice-field]').forEach(el => {
        if (!el.value.trim()) return;
        const value = Number(el.value);
        if (!Number.isFinite(value)) throw new Error(`${el.getAttribute('aria-label')}需要有限数值`);
        values[el.dataset.sliceField] = value;
      });
      return values;
    });
    if (!Object.keys(inputs).length) throw new Error('尚未填写本次参数；合成示例不会作为输入。');
    return inputs;
  }
  const parameterLabels = {fs:'稳定系数 Fs', fst:'要求值 Fst', ks:'要求值 Ks', x:'坡度'};
  const parameterChoices = () => Object.fromEntries([...root.querySelectorAll('#haCalcInputs [data-parameter]')]
    .map(el => [el.dataset.parameter, el.value]));
  function refreshCalcOptions() {
    const chosen = checked('haRule'), select = $('#haCalcRule'), previous = select.value;
    const methods = state.rules.filter(r => chosen.includes(r.id) && r.executable && usableRule(r) && (r.archive_guide?.parameters?.length || r.archive_guide?.special));
    select.innerHTML = '<option value="">选择计算规则</option>' + methods.map(r =>
      '<option value="' + esc(r.id) + '">' + esc(r.title) + '</option>').join('');
    select.value = methods.some(r => r.id === previous) ? previous : '';
    if (methods.length) $('#haCalculations').open = true;
    if (!select.value) resetCalculation();
    else showParameters(methods.find(r => r.id === select.value), parameterChoices(), sheetDraft());
  }
  function materialOptions() {
    const selected = checked('haEvidence');
    return state.sources.evidence.filter(e => selected.includes(e.evidence_id) && e.material_input &&
      e.scope_use !== 'local_observation' && e.admissible);
  }
  function attachMaterialPickers() {
    const body = $('#haCalcInputs');
    const records = materialOptions();
    body.querySelectorAll('input[data-input], input[data-slice-field]').forEach(el => {
      const field = el.dataset.input || el.dataset.sliceField;
      if (!['c_kpa', 'phi_deg'].includes(field) || el.nextElementSibling?.hasAttribute('data-material')) return;
      const picker = document.createElement('select');
      picker.dataset.material = field;
      picker.setAttribute('aria-label', (field === 'c_kpa' ? '黏聚力' : '内摩擦角') + '来源');
      picker.innerHTML = '<option value="">本次给定</option>' +
        records.filter(e => e.material_input.name === field).map(e =>
          '<option value="' + esc(e.evidence_id) + '">' + esc(evidenceLabel(e) + ' · ' + e.scope_hint) + '</option>').join('');
      el.after(picker);
      picker.onchange = () => {
        const record = records.find(e => e.evidence_id === picker.value);
        el.readOnly = !!record;
        el.value = record ? String(record.material_input.value) : '';
        $('#haCreateForm').elements.reviewed.checked = false;
      };
    });
  }
  function sheetDraft() {
    const body = $('#haCalcInputs');
    if (!body?.querySelector('[data-section]')) return null;
    return {count: body.querySelectorAll('tbody tr').length,
      values: [...body.querySelectorAll('input, select, textarea')].map(e => e.value)};
  }
  function previousSheets(rule) {
    const c = state.current?.case;
    if (!state.previous || c?.case_id !== state.previous || state.sources.slope.id !== c.slope_id ||
        (c.packet.scope.subject?.subject_id || '') !== (state.sources.subject_id || '')) return [];
    return (c.packet.calculation_requests || []).filter(s => s.special && s.input_provenance &&
      s.method_id === rule.method_id && s.rule_id === rule.id && s.rule_revision === rule.revision);
  }
  function copySheet(index) {
    const rule = state.rules.find(r => r.id === $('#haCalcRule').value);
    const old = rule && previousSheets(rule)[index];
    if (!old) throw new Error('原计算与本次对象或规则修订不同，不能带入。');
    if (sheetDraft()?.values.some(v => v !== '') || $('#haParameterBasis').value.trim())
      throw new Error('当前已有填写内容。要带入上次参数，请先清空本次计算。');
    const scenario = $('#haCreateForm').elements.scenario;
    if (scenario.value && scenario.value !== old.inputs.scenario)
      throw new Error('本次评价与上次专项计算的工况不一致，不能带入。');
    showSheet(rule, {count: old.inputs.slices?.length});
    const body = $('#haCalcInputs');
    body.querySelector('[data-section]').value = old.special.section;
    body.querySelector('[data-surface]').value = old.special.surface;
    const fill = (el, path, value) => {
      if (old.input_provenance[path]?.source === 'case_input' && value != null) el.value = String(value);
    };
    body.querySelectorAll('[data-input]').forEach(el => fill(el, el.dataset.input, old.inputs[el.dataset.input]));
    body.querySelectorAll('[data-solver]').forEach(el => fill(el,'solver.'+el.dataset.solver,old.inputs.solver?.[el.dataset.solver]));
    body.querySelectorAll('[data-bound]').forEach((el,i) => fill(el,'bracket['+i+']',old.inputs.bracket?.[i]));
    body.querySelectorAll('[data-slice-field]').forEach(el => {
      const i = el.closest('tr').sectionRowIndex, key = el.dataset.sliceField;
      fill(el,'slices['+i+'].'+key,old.inputs.slices?.[i]?.[key]);
    });
    $('#haCreateForm').elements.reviewed.checked = false;
    saveDraft();
    notice('已带入上次给定参数。请核对剖面、滑面、工况和时段，重新选择材料依据并填写本次取值说明。');
  }
  function showSheet(rule, draft) {
    const method = state.methods.find(m => m.id === rule.method_id);
    if (!method) throw new Error('专项输入定义缺失，请刷新后重试。');
    const body = $('#haCalcInputs');
    body.innerHTML = '<p>逐行对照计算书。至少选择一项本对象的已采用材料参数，其他值按本次给定保存。请在下方注明原表、页码、条分次序和补充依据。</p>' +
      previousSheets(rule).map((sheet,i) => '<details><summary>上次专项参数 · ' + esc(sheet.special.section) + ' · ' +
        esc(sheet.special.surface) + '</summary><p>原取值说明　' + esc(sheet.parameter_basis) + '</p>' +
        '<button class="button secondary" type="button" data-action="copy-sheet" data-index="' + i +
        '">带入上次人工参数，重新选择档案依据</button></details>').join('') +
      '<div class="ha-grid"><label>剖面<input data-section></label><label>滑面或滑弧<input data-surface></label></div>' +
      inputFields(method, 'case', rule.method_parameters || {});
    const spec = method.input_schema.properties.slices;
    const rows = body.querySelector('tbody');
    if (rows && draft && Number.isInteger(draft.count) && draft.count <= spec.maxItems) {
      for (let i = 1; i < draft.count; i++) rows.insertAdjacentHTML('beforeend', sliceRow(spec, i + 1));
    }
    attachMaterialPickers();
    if (Array.isArray(draft?.values)) body.querySelectorAll('input, select, textarea').forEach((el, i) => {
      el.value = draft.values[i] ?? '';
      if (el.hasAttribute('data-material') && draft.values[i]) el.onchange();
    });
  }
  function checkSheet(inputs, schema, prefix = '') {
    const required = [...(schema.required || [])];
    if (inputs.pw_kn_m) required.push('water_surface_angle_deg');
    if (inputs.t0_kn_m || inputs.e0_kn) required.push('alpha0_deg');
    const missing = required.filter(k => !(k in inputs)).map(k => schema.properties[k].title || k);
    if (missing.length) throw new Error(prefix + '专项计算缺少' + missing.join('、') + '，未填写不能算作零。');
    if (schema.oneOf && schema.oneOf.filter(s => s.required.every(k => k in inputs)).length !== 1)
      throw new Error('请选择给定稳定系数正算或给定区间反算，二者只可填一项。');
    inputs.slices?.forEach((s,i) => checkSheet(s, schema.properties.slices.items, '第 ' + (i+1) + ' 个条块'));
  }
  function readSheet(rule, inputs, links) {
    const body = $('#haCalcInputs'), section = body.querySelector('[data-section]').value.trim(),
      surface = body.querySelector('[data-surface]').value.trim();
    if (!section || !surface || !$('#haParameterBasis').value.trim())
      throw new Error('请填写剖面、滑面和取值说明。');
    Object.assign(inputs, readInputs('case'));
    body.querySelectorAll('[data-material]').forEach(el => {
      if (!el.value) return;
      const row = el.closest('tr');
      const prefix = row ? 'slices[' + row.sectionRowIndex + '].' : '';
      links[prefix + el.dataset.material] = el.value;
    });
    if (!Object.keys(links).length) throw new Error('请在材料参数旁选择档案依据。全部自行给定可使用独立试算。');
    if (!inputs.scenario) throw new Error('请根据计算书确认工况。');
    checkSheet(inputs, state.methods.find(m => m.id === rule.method_id).input_schema);
    const scenario = $('#haCreateForm').elements.scenario;
    if (!scenario.value) scenario.value = inputs.scenario;
    return {section, surface, links};
  }
  function showParameters(rule, choices = {}, draft) {
    if (rule?.archive_guide?.special) return showSheet(rule, draft);
    const selected = checked('haEvidence');
    const records = state.sources.evidence.filter(e => selected.includes(e.evidence_id) && e.parameter);
    $('#haCalcInputs').innerHTML = (rule?.archive_guide?.parameters || []).map(key => {
      if (Object.hasOwn(rule.method_parameters || {}, key))
        return '<p>' + parameterLabels[key] + ' · 规则固定值 ' + esc(rule.method_parameters[key]) + '</p>';
      const options = records.filter(e => e.parameter.name === key);
      const optional = key === 'fst' ? '（Fs ≤ 1 时可空）' : '';
      const available = options.length ? '请选择档案依据' : '所选档案缺少可用的' + parameterLabels[key];
      const reasons = !options.length && key==='x' ? state.sources.evidence
        .filter(e=>selected.includes(e.evidence_id) && e.field_code==='slope_gradient').map(e=>{
          const s=e.fact_scope || {};
          if (e.scope_use==='local_observation') return '请切换到该坡面的研判对象。';
          if (!s.stage || s.stage==='unknown') return '坡度所属阶段不详。请先对照原页，在档案中核实阶段，拟设计值不能参与现状试算。';
          if (e.source_kind==='manual') return '仅有人工说明，请核实原件或现场记录。';
          return '请核对该部位的实测单值、单位和用途。约数、范围与坡比不能直接取值。';
        }) : [];
      const choice = choices[key] || (options.length === 1 && key !== 'fst' ? options[0].evidence_id : '');
      return '<label>' + parameterLabels[key] + optional + '<select data-parameter="' + key + '"><option value="">' +
        available + '</option>' + options.map(e => '<option value="' + esc(e.evidence_id) + '"' +
          (e.evidence_id === choice ? ' selected' : '') + '>' + esc(evidenceLabel(e) + ' · ' + e.scope_hint) +
          '</option>').join('') + '</select></label>' + [...new Set(reasons)].map(msg=>'<p class="ha-warning">'+esc(msg)+'</p>').join('');
    }).join('');
  }
  function pendingCalculation() {
    return !!($('#haCalcRule').value || $('#haParameterBasis').value.trim());
  }
  function resetCalculation(rule, choices, draft) {
    const select = $('#haCalcRule');
    select.value = rule?.id || '';
    showParameters(rule, choices, draft);
    $('#haParameterBasis').value = '';
  }
  function addCalculation() {
    const rule = state.rules.find(r => r.id === $('#haCalcRule').value);
    if (!rule?.executable || !usableRule(rule)) throw new Error('请先选择能对应档案参数的规则。');
    const inputs = {...rule.method_parameters}, links = {}, sources = [];
    const special = rule.archive_guide?.special ? readSheet(rule, inputs, links) : null;
    if (special) {
      const selected = materialOptions();
      for (const id of new Set(Object.values(links))) {
        const record = selected.find(e => e.evidence_id === id);
        if (!record) throw new Error('所用材料依据已取消选择。');
        sources.push(record);
      }
    }
    for (const [key,id] of Object.entries(parameterChoices())) {
      const row = state.sources.evidence.find(e => e.evidence_id === id);
      if (!row && key === 'fst' && inputs.fs <= 1) continue;
      if (!row || row.parameter?.name !== key) throw new Error('请核对并选择' + parameterLabels[key] + '的档案依据。');
      inputs[key] = row.parameter.value;
      links[key] = id;
      sources.push(row);
    }
    if (!sources.length) throw new Error('所选规则还缺少可核实的参数。');
    const scenarios = new Set(sources.map(e => e.fact_scope.scenario.code));
    const scenario = sources[0].fact_scope.scenario.code;
    if (rule.method_id !== 'interval_score' && (scenarios.size !== 1 || !['normal','natural'].includes(scenario)))
      throw new Error('请使用同一正常或天然工况的参数。');
    if (special && (inputs.scenario !== scenario || $('#haCreateForm').elements.scenario.value !== scenario))
      throw new Error('专项计算、材料依据和评价工况不一致，请核对后再加入。');
    if (rule.method_id === 'interval_score' && !$('#haCreateForm').elements.scenario.value) {
      $('#haCreateForm').elements.scenario.value = 'not_applicable';
    }
    if (rule.method_id === 'stability_3334') inputs.scenario = scenario;
    const ids = [...new Set(Object.values(links))];
    const basis = $('#haParameterBasis').value.trim() || Object.keys(links).map(k => parameterLabels[k] + '取自已采用档案').join('，');
    if (state.calculations.some(c => c.rule_id === rule.id && JSON.stringify(c.inputs) === JSON.stringify(inputs) &&
        JSON.stringify(c.special || null) === JSON.stringify(special) &&
        c.evidence_ids.length === ids.length && ids.every(id => c.evidence_ids.includes(id))))
      throw new Error('相同规则、参数和依据已经加入。要更改说明，请先移除原项。');
    state.calculations.push({rule_id: rule.id, method_id: rule.method_id, inputs, evidence_ids: ids,
      parameter_basis: basis, parameter_evidence: links, ...(special ? {special} : {})});
    resetCalculation();
    $('#haCreateForm').elements.reviewed.checked = false;
    renderCalcQueue(); saveDraft(); notice('计算参数已加入，可在第 3 步核对。');
  }
  function sheetSummary(c, sheet, provenance, fixed, method, evidence) {
    const sourceNames = {rule:'规则固定', archive:'档案实值', case_input:'本次给定'};
    const rows = [];
    function visit(value, path, schema, prefix, fixedValue) {
      if (Array.isArray(value)) return value.forEach((v,i) => {
        const title = path === 'slices' ? '第 ' + (i+1) + ' 条 · ' : i ? '区间上限' : '区间下限';
        visit(v, path+'['+i+']', schema?.items, title, fixedValue);
      });
      if (value && typeof value === 'object') return Object.entries(value).forEach(([k,v]) => {
        visit(v, path ? path+'.'+k : k, schema?.properties?.[k], prefix, fixedValue || (!path && Object.hasOwn(fixed,k)));
      });
      const ref = provenance?.[path];
      const id = ref ? ref.evidence_id : sheet.links?.[path];
      const record = id && evidence.find(e => e.evidence_id === id);
      const source = ref?.source || (id ? 'archive' : fixedValue ? 'rule' : 'case_input');
      const name = prefix + (schema?.title || (path.startsWith('bracket') ? '' : path));
      const amount = path === 'scenario' ? label(value) : displayValue({value:String(value), unit:schema?.unit});
      rows.push('<tr><th scope="row">'+esc(name)+'</th><td>'+esc(amount)+'</td><td>'+esc(sourceNames[source]) +
        (record ? ' · ' + esc(evidenceLabel(record)) : id ? ' · 请重新选择依据' : '') + '</td></tr>');
    }
    visit(c.inputs || {}, '', method?.input_schema, '', false);
    return '<details><summary>专项计算书 · ' + esc(sheet.section) + ' · ' + esc(sheet.surface) +
      '</summary><div class="ha-table-scroll"><table><thead><tr><th>参数</th><th>取值</th><th>依据</th></tr></thead><tbody>' +
      rows.join('') + '</tbody></table></div></details>';
  }
  function calculationSummary(c, packet) {
    const rule = packet.rules?.find(r => (r.id || r.rule_id) === c.rule_id) ||
      (!packet.rules && state.rules.find(r => r.id === c.rule_id));
    const request = packet.calculation_requests?.find(r => r.request_id === c.request_id);
    const method = state.methods.find(m => m.id === c.method_id);
    const values = Object.entries(c.inputs || {}).filter(([key]) => !['unit','bands'].includes(key)).map(([key,v]) => {
      const spec = method?.input_schema?.properties?.[key];
      if (key === 'x' && c.inputs.unit === 'deg') return `坡度 ${v}°`;
      const display = Array.isArray(v) ? `${v.length} 项` : typeof v === 'object' ? '见明细' : label(String(v));
      return `${spec?.title || key} ${displayValue({value:display, unit:spec?.unit})}`;
    });
    const evidence = (packet.evidence || []).filter(e => c.evidence_ids?.includes(e.evidence_id));
    const revision = c.rule_revision || rule?.revision;
    const sheet = request?.special || c.special;
    const sheetInfo = sheet ? sheetSummary(c, sheet, request?.input_provenance || c.input_provenance,
      rule?.method_parameters || {}, method, evidence) : '';
    return `<p><strong>${esc(rule?.title || method?.title || c.method_id)}${revision ? ' · 第 ' + esc(revision) + ' 版' : ''}</strong> ${esc(values.join('，'))}</p>
      <p>${esc(c.parameter_basis || request?.parameter_basis || '')}</p>${sheetInfo}${list(evidence.map(e => {
        const key = Object.keys(c.parameter_evidence || request?.parameter_evidence || {}).find(k => (c.parameter_evidence || request.parameter_evidence)[k] === e.evidence_id);
        return (parameterLabels[key] ? parameterLabels[key] + ' ← ' : '') + evidenceLabel(e);
      }))}`;
  }
  function renderCalcQueue() {
    const el = $('#haCalcQueue'); if (!el) return;
    el.innerHTML = state.calculations.map((c, index) => `<div class="ha-item">${calculationSummary(c, state.sources)} <button type="button" class="button small ghost" data-action="remove-calculation" data-index="${index}">移除</button><details><summary>查看已加入参数</summary><pre>${esc(JSON.stringify(c.inputs, null, 2))}</pre></details></div>`).join('');
  }
  function calcResult(c) {
    const r = c.result || c;
    const method = state.methods.find(m => m.id === (c.method_id || r.method_id));
    const units = { state: '', '1': '无量纲', score: '分', deg: '度', '由unit声明': '按原值单位' };
    const unit = Object.hasOwn(units, r.unit) ? units[r.unit] : r.unit;
    const displayedValue = typeof r.value === 'number' && Number.isFinite(r.value) ? Number(r.value.toPrecision(10)) : r.value;
    const missing = (r.missing || []).map(path => {
      let schema = method?.input_schema;
      const parts = String(path).replace(/\[(\d+)\]/g, '.$1').split('.');
      const names = [];
      for (const part of parts) {
        if (/^\d+$/.test(part)) { names.push(`第 ${Number(part) + 1} 项`); schema = schema?.items; }
        else { schema = schema?.properties?.[part]; names.push(schema?.title || ({ slices: '土条参数', bands: '评分区间', unit: '原值单位', solver: '求解参数' })[part] || '输入参数'); }
      }
      const fieldUnit = Object.hasOwn(units, schema?.unit) ? units[schema.unit] : schema?.unit;
      return names.join(' · ') + (fieldUnit ? `（${fieldUnit}）` : '');
    });
    const message = r.status === 'missing_input' ? '请补齐以下参数后再计算。' : r.status === 'invalid_input' ? (boundTrial ? r.message || '请核对输入范围、单位与工况。' : '参数不符合计算要求，请核对输入范围、单位与工况；具体原因见计算回执。') : r.message || '';
    const forceMethods = ['circular_project_20261127', 'planar_project_20261127'];
    const forces = forceMethods.includes(c.method_id || r.method_id) ? r.intermediates?.slices : null;
    const forceRow = (name, row) => `<tr><th>${esc(name)}</th>${['n_kn_m', 't_kn_m', 'r_kn_m'].map(k => `<td>${esc(row[k] == null ? '—' : Number(row[k]).toPrecision(8))}</td>`).join('')}</tr>`;
    return `<article class="ha-item">${c.receipt_id ? calculationSummary(c, state.current.case.packet) : ''}<strong>${esc(method?.title || '计算结果')}</strong> · ${esc(label(r.status))}<p>${esc(message)}${r.value !== undefined && r.value !== null ? ` ${esc(valueText(displayedValue))}${unit ? `（${esc(unit)}）` : ''}` : ''}</p>${c.receipt_id && r.status==='unresolved_rule' && (c.method_id || r.method_id)==='interval_score' && r.intermediates ? intervalResult(r) : ''}${list(missing)}${forces?.length ? `<div class="ha-table-scroll"><table><caption>受力复核（kN/m）</caption><thead><tr><th>条块</th><th>法向力 N</th><th>下滑力 T</th><th>抗滑力 R</th></tr></thead><tbody>${forces.map((row, i) => forceRow(i + 1, row)).join('')}${r.intermediates.totals ? forceRow('合计', r.intermediates.totals) : ''}</tbody></table></div>` : ''}${boundTrial ? '' : `<details><summary>计算输入与回执</summary><pre>${esc(JSON.stringify(c, null, 2))}</pre></details>`}</article>`;
  }
  function evidenceReferences(rows) {
    return (rows || []).map(ref => {
      const e = state.current.case.packet.evidence.find(item => item.evidence_id === ref.evidence_id);
      return `<article class="ha-item"><p>模型引用说明（尚未核对）：${esc(ref.reason)}</p><blockquote>${esc(ref.quote)}</blockquote>${e ? `<p class="ha-muted">${contextLabel(e) ? esc(contextLabel(e)) + ' · ' : ''}${esc(e.field)} · ${e.source_kind === 'manual' ? '人工填写' : e.source_kind === 'field_observation' ? '人工现场记录' : esc(e.label || e.document || '') + ' · 第 ' + esc(e.page) + ' 页'}</p>${sourceDetails(e)}` : '<p class="ha-error">该证据编号不在本次冻结证据中。</p>'}</article>`;
    }).join('');
  }
  function renderChecks(checks) {
    const statuses = { met: '满足', not_met: '不满足', unknown: '证据不足', conflict: '证据冲突', not_applicable: '不适用' };
    const outcomes = { candidate: '条件满足 · 候选待复核', no_match: '所核条件未命中', needs_review: '需要补证或复核', not_applicable: '本次不适用' };
    return (checks || []).map(check => `<section class="ha-condition-checks"><h3>${esc(check.title || state.current.case.packet.rules.find(r => (r.id || r.rule_id) === check.rule_id)?.title || '规则条件核对')}</h3><p>${esc(outcomes[check.outcome] || '逐项核对')}</p>${(check.conditions || []).map(c => `<article><h4>${esc(c.title || c.group || '待核对条件')} · <span class="ha-condition-status">模型建议：${esc(statuses[c.status] || '待复核')}</span></h4><p class="ha-muted">模型解释（尚未核对）：${esc(c.reason)}</p>${c.support?.length ? `<details><summary>支持证据 · ${c.support.length} 条</summary>${evidenceReferences(c.support)}</details>` : ''}${c.counterevidence?.length ? `<details><summary>相反或冲突证据 · ${c.counterevidence.length} 条</summary>${evidenceReferences(c.counterevidence)}</details>` : ''}</article>`).join('')}</section>`).join('');
  }
  function caseOverview(data) {
    const latest = [...(data.results || [])].reverse().filter(r => !r.question).sort((a,b) => String(b.created_at).localeCompare(String(a.created_at)))[0];
    const reviews = [...(data.reviews || [])].reverse().filter(r => r.result_id === latest?.result_id).sort((a,b) => String(b.created_at).localeCompare(String(a.created_at)));
    const missing = latest?.assessment?.missing || [];
    let status = '已有候选判断，待人工复核';
    if (data.read_only) status = '历史评价只读，可查看当时的结果和复核意见';
    else if (data.stale_reasons?.length) status = '依据已变化，原结果仅供回看，请重新核对';
    else if (pendingCondition(data.case.packet.scope.scenario.code)) status = '资料已保存，工况待核对';
    else if (!latest) status = '资料已保存，等待开始研判';
    else if (latest.status === 'failed') status = '本次研判失败，尚无新的有效判断';
    else if (reviews.length) status = {needs_evidence:'已记录复核意见：需要补充证据',disagree:'已记录复核意见：不同意本次结果',agree:'已记录人工复核意见，请结合原结果阅读'}[reviews[0].decision] || '已有复核意见';
    else if (latest.status === 'calculated') status = latest.calculations?.some(c => c.result?.status !== 'ok') ? '部分计算未得出结果，请核对计算回执' : '计算已完成，等待核对回执';
    else if (latest.assessment?.decision === 'abstain') status = '证据不足，暂未形成候选判断';
    else if (latest.assessment?.decision === 'no_match') status = '所核条件未命中，不能据此认定安全';
    return `<div class="ha-case-overview"><p class="ha-eyebrow">当前进度</p><h3>${esc(status)}</h3>${missing.length ? `<p>结果列出 ${missing.length} 项待补信息。可从下方缺项进入补证，或保留原选择后重新核对。</p>` : '<p>本页判断只针对所选历史资料与工况，不能直接代表今天的现场状态。</p>'}<a href="#haResults">${latest ? '查看判断与下一步 ↓' : '查看任务状态 ↓'}</a></div>`;
  }
  function renderCase() {
    const data = state.current;
    if (!data) { $('#haCase').innerHTML = ''; return; }
    const c = data.case, packet = c.packet, scope = packet.scope;
    const pendingScenario = pendingCondition(scope.scenario.code);
    const stale = [...(data.stale_reasons || []), ...(data.read_only ? [data.read_only_reason] : [])];
    $('#haCase').innerHTML = `<section class="ha-card">${caseOverview(data)}<div class="ha-toolbar"><h2>${esc(c.slope_name)} · ${esc(scope.subject?.part_raw || (scope.subject?.subject_id ? '局部对象' : '整坡'))} · ${c.test_run ? '测试评估' : c.test_only ? '开发验证评价' : '资料研判'}</h2><button type="button" class="button secondary" data-action="new-version" data-busy>补充资料 / 重新核对</button></div><p class="ha-muted">${scope.time.precision === 'unknown' ? '评价时间不详' : esc(scope.time.start) + ' 至 ' + esc(scope.time.end)} · ${esc(label(scope.scenario.code))} · ${esc(c.actor)} · ${esc(dateText(c.created_at))}</p><details><summary>本次核对说明</summary><p>${esc(c.reason)}</p></details>${stale.length ? `<div class="ha-error">${data.read_only ? '历史评价只读；可重新选择资料建立新版本。' : '本次快照已有变化，保留旧结果。继续研判需重新核对。'}${list(stale)}</div>` : ''}${evidenceChanges(data)}${coverageDetails(packet)}${pendingScenario ? '<p class="ha-warning">工况待核对：请点击“补充资料 / 重新核对”，核实工况并建立新评价后再开始研判。</p>' : ''}<div class="ha-toolbar"><button type="button" class="button" data-action="run" data-busy ${stale.length || pendingScenario ? 'data-stale disabled' : ''}>${data.results?.length ? '重新运行当前资料（调用模型）' : '开始研判（调用模型）'}</button>${packet.calculation_requests?.length ? `<button type="button" class="button secondary" data-action="calculate-only" data-busy ${stale.length || pendingScenario ? 'data-stale disabled' : ''}>仅运行已保存计算</button>` : ''}</div><details><summary>本次已冻结的证据、规则与计算参数</summary><h3>采用证据</h3>${packet.evidence.map(e => `<article class="ha-item"><strong>${e.scope_use === 'local_observation' ? '局部观察 · ' : ''}${esc(e.display_field || e.field)}：${esc(displayValue(e))}</strong>${e.scope_hint ? esc(e.scope_hint) : ""}${sourceDetails(e)}</article>`).join('')}<h3>采用规则</h3>${packet.rules.map(r => `<p><a target="_blank" rel="noopener" href="${ruleURL(r.id || r.rule_id)}&revision=${encodeURIComponent(r.revision)}">${esc(r.title)} · 第 ${esc(r.revision)} 版</a>${r.auto_included ? ' <span class="ha-tag">低风险必要排查 · 自动加入</span>' : ''}</p>`).join('')}${packet.calculation_requests?.length ? `<h3>参数依据</h3>${packet.calculation_requests.map(r => calculationSummary(r,packet) + `<details><summary>查看计算输入原始记录</summary><pre>${esc(JSON.stringify(r, null, 2))}</pre></details>`).join('')}` : ''}</details>${data.read_only ? '' : archiveActions()}</section><div id="haJobProgress" class="ha-status ha-job-progress" role="status" aria-live="polite" hidden></div><div id="haResults">${[...(data.results || [])].reverse().map(result => renderResult(result, data.reviews || [], stale.length > 0)).join('') || `<section id="haEmptyResult" class="ha-card"><h3>本次证据已保存，尚无研判结果。</h3><p>${pendingScenario ? '先核对工况并建立新评价；本次保存没有调用模型。' : '点击上方“开始研判”，完成后将在这里显示判断、依据与待补信息。'}</p></section>`}</div>`;
    busy(state.busy); notice($('#haNotice').textContent);
    root.querySelectorAll('[data-stale]').forEach(el => { el.disabled = true; });
  }
  function renderResult(result, reviews, stale) {
    const a = result.assessment;
    stale = stale || !!result.stale_reasons?.length;
    const canQuestion = result.status === 'completed' && !stale;
    const abstained = result.status === 'completed' && a?.decision === 'abstain';
    const noMatch = result.status === 'completed' && a?.decision === 'no_match';
    const heading = result.question ? '本次结果的追问' : abstained ? '未提出候选判断' : noMatch ? '所核条件未命中' : label(result.status);
    const agreement = result.status === 'calculated' ? '认可计算回执' : abstained ? '同意暂不判断' : noMatch ? '同意本次未命中' : '同意候选判断';
    const unresolved = result.calculations?.some(c => c.result?.status !== 'ok' || c.result?.value == null);
    return `<section class="ha-card ha-result" data-result-id="${esc(result.result_id)}"><div class="ha-toolbar"><h2>${esc(heading)}</h2><span class="ha-muted">${esc(dateText(result.created_at))}</span></div>${result.question ? `<blockquote>${esc(result.question)}</blockquote>` : ''}${result.status === 'failed' ? `<div class="ha-error">模型调用或结果校验失败，本次没有生成有效研判。${technicalDetails(result.agent?.errors)}</div>` : ''}${a ? `${(a.judgments || []).map(j => `<article class="ha-item ha-judgment"><strong>${esc(j.label)} · 模型候选，待核对</strong><p class="ha-muted">${esc(basisLabel(j.basis_kind))}</p>${j.support?.length ? `<details><summary>本项依据</summary>${evidenceReferences(j.support)}</details>` : ''}<details><summary>模型解释（尚未核对）</summary><p>${esc(j.reason)}</p></details><a href="${ruleURL(j.rule_id)}&revision=${encodeURIComponent(j.revision)}" target="_blank" rel="noopener">采用规则 · 第 ${esc(j.revision)} 版</a></article>`).join('')}${result.question ? `<p class="ha-muted">模型解释（尚未核对）</p><div class="ha-result-summary">${reading ? reading.renderText(a.summary) : esc(a.summary)}</div>` : `<details class="ha-summary-detail" ${a.judgments?.length ? '' : 'open'}><summary>阅读模型原始说明（尚未核对）</summary><div class="ha-result-summary">${reading ? reading.renderText(a.summary) : esc(a.summary)}</div></details>`}${a.support?.length ? `<details class="ha-support"><summary>判断依据 · ${a.support.length} 条</summary>${evidenceReferences(a.support)}</details>` : ''}${a.counterevidence?.length ? `<details class="ha-counter-evidence"><summary>相反或冲突证据 · ${a.counterevidence.length} 条</summary>${evidenceReferences(a.counterevidence)}</details>` : ''}${renderChecks(a.rule_checks)}${a.missing?.length ? `<h3>本次还缺什么</h3>${list(a.missing.map(missingText))}${!stale ? `<div class="ha-next-actions"><strong>下一步</strong><p>已有资料请在档案中核对并采用所需属性。还缺资料时，可补充现场记录或识别新资料。</p><a class="button secondary" data-action="open-archive" href="${libraryURL()}#attributes">去档案补充证据</a> <button type="button" class="button secondary" data-action="new-version" data-busy>重新选择已有资料</button><p><a href="${libraryURL()}" target="_blank" rel="noopener">查看资料库 ↗</a> · <a href="./pdf-ingestion.html?new=1&amp;${libraryURL().split('?')[1]}" target="_blank" rel="noopener">识别新的资料 ↗</a></p></div>` : ''}` : ''}` : ''}${result.calculations?.length ? `<details ${result.status === 'calculated' ? 'open' : ''}><summary>计算回执 · ${result.calculations.length} 项</summary>${result.calculations.map(calcResult).join('')}</details>` : ''}${result.status === 'completed' ? `<p class="ha-muted">${result.question ? '本回答解释已有结果，不改写原候选判断。' : noMatch ? '所核条款未命中，不等于边坡安全，也不代表完成其他规则的评价。' : abstained ? '本次未形成候选判断，可核对下列依据与待补证据后继续处理。' : '以上为基于所选资料的候选判断，人工复核记录附在本结果下。'}</p>` : ''}${canQuestion ? `<form class="ha-question" data-result="${esc(result.result_id)}"><label>围绕这份结果继续问<textarea name="question" required placeholder="例如：哪条证据支持这个判断？还需核对哪一处？"></textarea></label><button type="submit" class="button secondary" data-busy>追问本次结果（调用模型）</button></form>` : ''}${['completed', 'calculated'].includes(result.status) && !result.question && !stale ? `<details class="ha-review"><summary>记录人工复核</summary><form class="ha-review-form" data-result="${esc(result.result_id)}">${itemReviewHTML(result,reviews)}<div class="ha-grid"><label>复核意见<select name="decision" required><option value="">请选择复核意见</option><option value="agree" ${unresolved ? 'disabled' : ''}>${agreement}</option><option value="disagree">不同意</option><option value="needs_evidence">需要补充证据</option></select></label><label>复核人<input name="actor" required/></label></div><label>依据与意见<textarea name="reason" required></textarea></label><button class="button secondary" type="submit" data-busy>保存复核记录</button></form></details>` : ''}${reviewHistory(result,reviews,agreement)}</section>`;
  }
  function coverageDetails(packet) {
    const requirements = packet.requirements || [];
    if (!requirements.length) return '';
    const missing = requirements.filter(r => (!r.kind || ['evidence','parameter'].includes(r.kind)) && !r.candidate_ids.length).length;
    return '<details><summary>条件与参数依据 · ' + missing + ' 项缺少对应档案值</summary>' +
      requirements.map(r => {
        const rule = packet.rules.find(item => item.rule_id === r.rule_id);
        const used = packet.evidence.filter(e => r.used_ids?.includes(e.evidence_id));
        const rows = packet.evidence.filter(e => r.candidate_ids.includes(e.evidence_id) && !used.includes(e));
        const issues = (r.excluded || []).map(issue => {
          const item = packet.evidence.find(e => e.evidence_id === issue.evidence_id);
          return (item ? evidenceLabel(item) + ' · ' : '') + issue.reason;
        });
        const reason = r.note || '没有对应的已采用值，须核对本项是否适用。';
        return '<p><strong>' + esc(rule?.title) + ' · ' + esc(parameterLabels[r.name] || r.name) + '</strong></p>' +
          (r.scope ? '<small>' + esc(r.scope) + '</small>' : '') +
          (used.length ? '<p>本次计算引用</p>' + list(used.map(evidenceLabel)) : '') +
          (rows.length ? '<p>候选依据，需结合原文核实</p>' + list(rows.map(evidenceLabel)) : '') +
          (!used.length && !rows.length ? '<p>' + esc(reason) + '</p>' : '') +
          (issues.length ? '<details><summary>未使用的依据及原因</summary>' + list(issues) + '</details>' : '');
      }).join('') + '</details>';
  }
  function archiveActions() {
    return `<section class="ha-next-actions"><h3>补充或更正证据</h3><p>在资料库保存新资料后，回到本页重新选择证据。原评价保留不变。</p><a class="button secondary" href="${libraryURL()}#attributes">到资料库补充资料</a> <button class="button secondary" type="button" data-action="new-version">重新选证，建立新评价</button></section>`;
  }
  function checkCase(data, expectedId) {
    if (!data?.case?.case_id || (expectedId && data.case.case_id !== expectedId) ||
        data.case.slope_id !== state.selectedSlope || data.case.slope_id !== $('#haSlope').value)
      throw new Error('读取的评价与所选记录或边坡不一致，请重新读取。');
  }
  async function setCase(data, refresh = true) {
    checkCase(data);
    state.current = data; state.previous = null; $('#haCase').hidden = false;
    $('#haLibraryLink').href = libraryURL();
    const switched = new URL(location.href).searchParams.get('record_id') !== data.case.case_id;
    updateURL({ slope_id: data.case.slope_id, hybrid_case: data.case.case_id, editing: null, history: null,
      ...(switched ? {record_id:null,record_kind:null,record_route:null} : {}) });
    renderCase(); renderSelection(); renderHistory();
    if (refresh) await loadHistory(data.case.slope_id);
  }
  async function fetchCase(caseId) {
    const revision = pageRevision;
    const data = await request(`${api}hybrid-case?case_id=${encodeURIComponent(caseId)}`);
    if (revision !== pageRevision) return;
    checkCase(data, caseId);
    await setCase(data, false);
  }
  async function selectHistory(caseId) {
    saveDraft();
    const previousId = state.current?.case.case_id || '';
    if (!caseId) return loadSlope(state.selectedSlope);
    try {
      await fetchCase(caseId);
    } catch (error) {
      if ($('#haHistorySelect')) $('#haHistorySelect').value = previousId;
      throw new Error(`未能切换评价，仍显示${previousId ? '原评价' : '本坡草稿'}。${error.message}`);
    }
  }
  async function create(run) {
    if (!selectionReady()) throw new Error('当前边坡与已读取资料不一致或资料尚未读取成功，请重新读取后再保存。');
    const form = $('#haCreateForm');
    if (pendingCalculation()) {
      form.querySelector('[data-step="1"]')?.click();
      $('#haCalculations').open = true;
      throw new Error('有未加入的计算参数。请先加入本次计算，或清空待录内容后再保存。');
    }
    if (!form.reportValidity()) return;
    const f = new FormData(form), evidence = checked('haEvidence'), rules = checked('haRule');
    if (run && pendingCondition(f.get('scenario'))) throw new Error('工况待核对：请先仅保存本次证据，核对工况后再建立新评价并开始研判。');
    if (!evidence.length || !rules.length) throw new Error('请至少选择一条已核对证据和一条适用规则。');
    if (state.calculations.some(c => !rules.includes(c.rule_id) || c.evidence_ids.some(id => !evidence.includes(id)))) throw new Error('已加入计算的规则或依据被取消，请移除该计算并重新核对。');
    if (state.calculations.some(c => c.method_id !== 'interval_score' && c.evidence_ids.some(id =>
        state.sources.evidence.find(e => e.evidence_id === id)?.fact_scope?.scenario?.code !== f.get('scenario')))) throw new Error('计算工况与本次评价工况不一致，请核对后分别建案。天然工况、正常工况须与本次所选名称一致。');
    const body = { slope_id: state.sources.slope.id, part_raw: state.sources.part_raw, ...(state.sources.subject_id ? {subject_id:state.sources.subject_id} : {}), selection_version: state.sources.selection_version, evidence_ids: evidence, rule_refs: state.rules.filter(r => rules.includes(r.id)).map(r => ({ id: r.id, revision: r.revision })), evidence_reviewed: f.has('reviewed'), actor: f.get('actor'), reason: f.get('reason'), test_run: form.elements.testRun.checked, time: f.get('periodPrecision') === 'unknown' ? { precision:'unknown' } : { ...(f.get('periodPrecision')==='month'?{precision:'month'}:{}), start: f.get('start'), end: f.get('end') }, scenario: f.get('scenario'), calculation_requests: state.calculations, ...(state.previous ? { previous_case_id: state.previous } : {}) };
    const key = draftKey();
    const created = await request(`${api}hybrid-create`, { method: 'POST', body });
    try { sessionStorage.removeItem(key); } catch (_) {}
    await setCase(created);
    document.dispatchEvent(new CustomEvent('records-changed'));
    $('#haCase').scrollIntoView({ behavior: 'smooth' });
    if (run) await startRun({}); else notice('本次证据与规则版本已保存。');
  }
  async function startRun(extra) {
    if (pendingCondition(state.current?.case.packet.scope.scenario.code)) throw new Error('工况待核对：证据已保存，请重新核对工况并建立新评价后再开始研判。');
    if (state.current?.read_only || state.current?.stale_reasons?.length) throw new Error('资料或规则已有变化，请先重新核对并创建评价版本。');
    const job = await request(`${api}hybrid-run`, { method: 'POST', body: { case_id: state.current.case.case_id, ...extra } });
    state.job = job.job_id; updateURL({ hybrid_job: state.job });
    busy(true); notice(extra.question ? '正在围绕已保存结果生成回答…' : '正在执行计算与资料研判，结果将自动保存。');
    document.dispatchEvent(new CustomEvent('records-changed'));
    await poll();
  }
  async function poll() {
    if (!state.job) return;
    const revision = pageRevision;
    try {
      const job = await request(`${api}hybrid-job?job_id=${encodeURIComponent(state.job)}`);
      if (revision !== pageRevision) return;
      if (job.status === 'running' || job.status === 'queued') {
        const started = Date.parse(job.started_at), seconds = Number.isFinite(started) ? Math.max(0, Math.floor((Date.now()-started)/1000)) : null;
        const elapsed = seconds === null ? '' : ` · 已等待 ${Math.floor(seconds/60)} 分 ${seconds%60} 秒`;
        notice(`${job.status === 'queued' ? '任务排队中' : '正在执行研判'}${elapsed}。刚刚更新任务状态，完成后自动显示结果。`);
        setTimeout(poll, 1200); return;
      }
      if (job.case_id && job.case_id !== state.current.case.case_id) {
        state.job = null; updateURL({ hybrid_job: null }); busy(false);
        notice('该任务不属于当前评价，已停止跟踪。请从评估记录查看对应结果。', true);
        return;
      }
      await fetchCase(state.current.case.case_id);
      if (revision !== pageRevision) return;
      state.job = null; updateURL({ hybrid_job: null }); busy(false);
      document.dispatchEvent(new CustomEvent('records-changed'));
      root.querySelectorAll('[data-stale]').forEach(el => { el.disabled = true; });
      if (job.stale_reasons?.length) notice('研判期间档案或规则已变动。请重新核对受影响的依据。', true);
      else if (job.status === 'interrupted') notice('本次任务的最终状态未能确认，可能已有结果保存。请先核对下方已有结果，再决定是否重试。', true);
      else if (job.status === 'failed') notice('本次任务失败，没有生成新的有效研判。可查看技术详情后重试。', true);
      else {
        const result = state.current.results?.find(r => r.result_id === job.result_id);
        notice(result?.status === 'calculated' ? '计算回执已保存，未调用模型。请逐项核对参数与结果。' :
          result?.question ? '追问已保存，原判断与复核意见保留。' : '结果已保存，可以查看依据、记录复核或继续追问。');
      }
      const details = [job.error, job.persistence_warning].filter(Boolean);
      if (details.length) $('#haNotice').insertAdjacentHTML('beforeend', technicalDetails(details));
    } catch (error) {
      if (revision !== pageRevision) return;
      if (error.status === 404) { state.job = null; updateURL({ hybrid_job: null }); busy(false); notice(`任务记录不可用：${error.message}。已保存案例仍可查看。`, true); }
      else { busy(true); notice(`暂时无法读取任务状态：${error.message}。正在重试同一任务查询；刷新页面也可恢复。`, true); setTimeout(poll, 5000); }
    }
  }
  async function perform(fn) {
    if (state.busy) return;
    busy(true); notice('');
    try { await fn(); } catch (error) { notice(error.message, true); }
    finally { if (!state.job) { busy(false); root.querySelectorAll('[data-stale]').forEach(el => { el.disabled = true; }); } }
  }
  root.addEventListener('change', event => {
    const el = event.target;
    if (el.closest('#haTrialInputs') || el.id === 'haTrialMethod') invalidateTrial();
    if (el.id === 'haSlope') perform(() => loadSlope(el.value));
    else if (el.id === 'haTargetPart') {
      renderSelection(null, { part_raw: el.value, actor: el.form.elements.actor.value, testRun: el.form.elements.testRun.checked });
      $('#haTargetPart')?.focus({ preventScroll: true });
      saveDraft(true);
    }
    else if (el.id === 'haTestHistory') { state.showTests = el.checked; renderHistory(); }
    else if (el.name === 'periodPrecision') { setPeriodInputs(el.form); el.form.elements.reviewed.checked = false; }
    else if (el.id === 'haHistorySelect') perform(() => selectHistory(el.value));
    else if (el.name === 'haRule' || el.name === 'haEvidence') {
      refreshCalcOptions(); $('#haCreateForm').elements.reviewed.checked = false; updateSelection(); }
    else if (['start', 'end', 'scenario'].includes(el.name) && el.closest('#haCreateForm')) $('#haCreateForm').elements.reviewed.checked = false;
    else if (['haBranch', 'haEvidencePage', 'haEvidenceFilter'].includes(el.id)) updateSelection();
    else if (el.id === 'haCalcRule') resetCalculation(state.rules.find(r => r.id === el.value));
    else if (el.id === 'haTrialMethod') { $('#haTrialInputs').innerHTML = inputFields(state.methods.find(m => m.id === el.value), 'trial'); $('#haTrialResult').innerHTML = ''; }
  });
  root.addEventListener('input', event => {
    if (event.target.closest('#haTrialInputs')) invalidateTrial();
    if (['haEvidenceSearch', 'haRuleSearch'].includes(event.target.id)) updateSelection();
    if (event.target.closest('#haCreateForm')) { if (['start', 'end', 'scenario'].includes(event.target.name)) $('#haCreateForm').elements.reviewed.checked = false; saveDraft(); }
  });
  root.addEventListener('change', event => { if (event.target.closest('#haCreateForm')) saveDraft(); });
  root.addEventListener('click', event => {
    const el = event.target.closest('[data-action]'); if (!el) return;
    perform(async () => {
      const action = el.dataset.action;
      if (action === 'create-only') await create(false);
      else if (action === 'reload-history') await loadHistory(state.selectedSlope);
      else if (action === 'retry-sources') {
        const params = new URL(location.href).searchParams, editing = params.get('editing') === '1', job = params.get('hybrid_job');
        await loadSlope(state.selectedSlope, !!state.current);
        if (state.current) {
          await setCase(state.current);
          if (job) { state.job = job; busy(true); notice('正在恢复任务状态…'); await poll(); }
          else if (editing) await beginRevision();
        }
      }
      else if (action === 'run' || action === 'calculate-only') await startRun({ calculate_only: action === 'calculate-only' });
      else if (action === 'new-version') await beginRevision();
      else if (action === 'cancel-version') { saveDraft(); state.previous = null; updateURL({ editing: null }); $('#haCase').hidden = false; renderSelection(); $('#haCase').scrollIntoView({ behavior: 'smooth' }); }
      else if (action === 'trial') await runTrial();
      else if (action === 'add-calculation') addCalculation();
      else if (action === 'copy-sheet') copySheet(Number(el.dataset.index));
      else if (action === 'clear-calculation') { resetCalculation(); saveDraft(); }
      else if (action === 'add-slice' || action === 'remove-slice') {
        const editor = el.closest('.ha-slice-editor'), rows = editor.querySelector('tbody');
        const spec = state.methods.find(m => m.id === editor.dataset.method).input_schema.properties.slices;
        if (action === 'add-slice') { if (rows.rows.length >= spec.maxItems) throw new Error('已达到条块数量上限。'); rows.insertAdjacentHTML('beforeend', sliceRow(spec, rows.rows.length + 1)); }
        else { el.closest('tr').remove(); if (!rows.rows.length) rows.innerHTML = sliceRow(spec, 1); }
        numberSlices(editor);
        if (editor.dataset.prefix === 'trial') invalidateTrial();
        if (editor.dataset.prefix === 'case') attachMaterialPickers();
        saveDraft();
      }
      else if (action === 'remove-calculation') { state.calculations.splice(Number(el.dataset.index), 1); renderCalcQueue(); saveDraft(); }
    });
  });
  root.addEventListener('submit', event => {
    event.preventDefault(); const form = event.target;
    perform(async () => {
      if (form.id !== 'haCreateForm' && !form.reportValidity()) return;
      const f = new FormData(form);
      if (form.id === 'haCreateForm') await create(true);
      else if (form.classList.contains('ha-question')) await startRun({ result_id: form.dataset.result, question: f.get('question') });
      else if (form.classList.contains('ha-review-form')) { if ([...form.querySelectorAll('[data-review-item]')].some(el => el.querySelector('[data-item-reason]').value.trim() && !el.querySelector('[data-item-decision]').value)) throw new Error('填写了逐项核对依据，请同时选择该项意见。');
        await request(`${api}hybrid-review`, { method: 'POST', body: { result_id: form.dataset.result, decision: f.get('decision'), actor: f.get('actor'), reason: f.get('reason'), items:[...form.querySelectorAll('[data-review-item]')].filter(el=>el.querySelector('[data-item-decision]').value).map(el=>({item_id:el.dataset.reviewItem,decision:el.querySelector('[data-item-decision]').value,reason:el.querySelector('[data-item-reason]').value})) } }); try { await fetchCase(state.current.case.case_id); } catch {
          form.querySelector('button[type=submit]').setAttribute('data-stale', '');
          notice('复核已保存，结果暂未刷新。请重新打开本评价，勿重复提交。', true); return;
        }
        notice('人工复核记录已保存。'); }
    });
  });
  document.addEventListener('record-deleted', event => {
    const target = event.detail, params = new URL(location.href).searchParams;
    if (target.kind !== 'assessment' || !$('#haSlope')) return;
    const slopeId = state.selectedSlope || params.get('slope_id') || '';
    try { sessionStorage.removeItem(`slopekg.assessment.draft.v1:${slopeId}:${target.id}`); } catch (_) {}
    state.history = state.history.filter(row => row.case_id !== target.id);
    if (target.id !== (state.current?.case.case_id || params.get('hybrid_case'))) {
      renderHistory();
      return;
    }
    event.preventDefault();
    ++pageRevision;
    state.history = []; state.showTests = false;
    state.current = null; state.previous = null; state.job = null; state.sources = null; state.calculations = [];
    updateURL({ hybrid_case: null, hybrid_job: null, editing: null,
      ...(params.get('record_id') === target.id ? {record_id:null,record_kind:null,record_route:null} : {}) });
    skeleton(); busy(false);
    notice('评估已删除。可选择边坡重新开始，或查看其他评估记录。');
  });
  async function init() {
    const revision = pageRevision;
    try {
      if (query.has('rule_id') || query.has('revision')) return await openRuleTrial();
      const [slopes, rules, methods] = await Promise.all([request('/api/slope-library'), request('/api/rules/entries'), request(`${api}methods`)]);
      if (revision !== pageRevision) return;
      state.slopes = slopes.slopes || []; state.rules = rules.entries || []; state.methods = methods.methods || []; skeleton(); busy(true);
      if (initialCase) {
        let data;
        try { data = await request(`${api}hybrid-case?case_id=${encodeURIComponent(initialCase)}`); }
        catch (error) {
          if (revision !== pageRevision) return;
          if (error.status !== 404) throw error;
          updateURL({hybrid_case:null,hybrid_job:null,editing:null,
            ...(query.get('record_id') === initialCase ? {record_id:null,record_kind:null,record_route:null} : {})});
          notice('这条评估已删除或不存在。请选择边坡重新开始，或查看其他评估记录。');
          return;
        }
        if (revision !== pageRevision) return;
        if (data.case?.case_id !== initialCase || (query.get('slope_id') && query.get('slope_id') !== data.case.slope_id)) {
          throw new Error('链接中的边坡和历史评价不一致，请从档案重新进入。');
        }
        state.current = data; await loadSlope(data.case.slope_id, true);
        if (revision !== pageRevision) return;
        await setCase(data, false);
      }
      else if (query.get('slope_id')) {
        await loadSlope(query.get('slope_id'));
        if (revision !== pageRevision) return;
        const latest = state.history.find(c => !c.test_run && !c.test_only);
        if (query.get('history') === 'latest' && latest) await fetchCase(latest.case_id);
      }
      const directMethod = state.methods.find(m => m.id === query.get('method'));
      if (directMethod) { $('#haStandalone').open = true; $('#haTrialMethod').value = directMethod.id; $('#haTrialInputs').innerHTML = inputFields(directMethod, 'trial'); $('#haStandalone').scrollIntoView({ behavior: 'smooth' }); }
      if (query.get('editing') === '1' && initialCase && !initialJob) await beginRevision();
      if (initialJob && initialCase) { state.job = initialJob; busy(true); notice('正在恢复任务状态…'); await poll(); }
    } catch (error) { if (revision !== pageRevision) return; if ($('#haNotice')) notice(error.message, true); else root.innerHTML = `<p class="ha-error">读取研判工作台失败：${esc(error.message)}</p>`; }
    finally { if (revision === pageRevision && !state.job) busy(false); }
  }
  init();
})();

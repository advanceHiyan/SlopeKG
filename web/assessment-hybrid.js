(function () {
  'use strict';
  const root = document.getElementById('hybridAssessment');
  if (!root) return;
  const { requestJson: request, escapeHtml: esc } = window.SlopeKGApi;
  const api = '/api/slope-assessment/';
  const $ = selector => root.querySelector(selector);
  const state = { slopes: [], rules: [], methods: [], sources: null, current: null, history: [], calculations: [], previous: null, busy: false, job: null };
  const query = new URL(location.href).searchParams;
  const initialCase = query.get('hybrid_case');
  const initialJob = query.get('hybrid_job');
  const labels = { macro: '宏观迹象', calculation: '解析计算', standard: '规范评价', scoring: '指标评分', monitoring: '监测资料', external: '外力资料', integration: '综合研判', natural: '天然工况', normal: '正常工况', rainfall: '降雨工况', other: '资料记载的其他工况', candidate: '待核对', context: '用于研判上下文', trial: '可试算', disabled: '已停用', completed: '候选研判', calculated: '计算回执', failed: '研判未完成', ok: '计算完成', missing_input: '缺少参数', invalid_input: '参数有误', nonconvergent: '未收敛', not_applicable: '工况不适用', unresolved_rule: '判据未解决', agree: '同意候选判断', disagree: '不同意', needs_evidence: '需补证' };
  const label = value => labels[value] || value || '';
  const list = values => (values || []).length ? `<ul class="ha-notes">${values.map(v => `<li>${esc(typeof v === 'object' ? JSON.stringify(v) : v)}</li>`).join('')}</ul>` : '';
  const technicalDetails = errors => errors?.length ? `<details class="ha-technical-errors"><summary>查看技术详情</summary>${list(errors)}</details>` : '';
  const valueText = value => value && typeof value === 'object' ? JSON.stringify(value) : String(value ?? '');
  function safeURL(value) {
    if (!value) return '';
    try { const url = new URL(value, location.href); return url.origin === location.origin && ['http:', 'https:'].includes(url.protocol) ? url.href : ''; } catch (_) { return ''; }
  }
  function link(value, text) { const url = safeURL(value); return url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(text)} ↗</a>` : ''; }
  function updateURL(values) { const url = new URL(location.href); Object.entries(values).forEach(([k, v]) => v ? url.searchParams.set(k, v) : url.searchParams.delete(k)); history.replaceState(null, '', url); }
  function notice(message, error = false) { const el = $('#haNotice'); el.textContent = message || ''; el.className = error ? 'ha-error' : 'ha-status'; el.hidden = !message; }
  function busy(value) { state.busy = value; root.querySelectorAll('[data-busy]').forEach(el => { el.disabled = value; }); }
  function checked(name) { return [...root.querySelectorAll(`input[name="${name}"]:checked`)].map(el => el.value); }
  function usableRule(rule) { return rule.source_status === 'current' && rule.mode !== 'disabled' && (rule.kind === 'incomplete' || ['context', 'trial'].includes(rule.mode)); }
  function sourceDetails(e) {
    const pdf = safeURL(e.pdf_url);
    const image = safeURL(e.image_url);
    return `<details><summary>核对原文与原页 · 第 ${esc(e.page ?? '?')} 页</summary><blockquote>${esc(e.quote)}</blockquote><p class="ha-source">${esc(e.label || e.document || '')} ${pdf ? link(`${pdf.split('#')[0]}#page=${e.page || 1}`, '打开 PDF 原页') : ''}</p>${list(e.issues)}${e.reported_scope ? `<p class="ha-muted">原记录范围：${esc(valueText(e.reported_scope))}</p>` : ''}${image ? `<details><summary>查看原页图像</summary><a href="${esc(image)}" target="_blank" rel="noopener"><img loading="lazy" src="${esc(image)}" alt="第 ${esc(e.page)} 页原件"/></a></details>` : ''}</details>`;
  }
  function skeleton() {
    root.innerHTML = `<div id="haNotice" role="status" aria-live="polite" hidden></div><section class="ha-card"><div class="ha-toolbar"><h2>本次评价对象</h2><a href="./slope-library.html">管理资料归属</a><a href="./rules.html">维护规则</a></div><label>边坡<select id="haSlope" data-busy><option value="">选择边坡</option>${state.slopes.map(s => `<option value="${esc(s.id)}">${esc(s.name || s.label || s.id)}</option>`).join('')}</select></label><p class="ha-muted">评价所选资料对应的时段。实时监测接入和外力动态推演暂不开展。</p><div id="haHistory"></div></section><div id="haCase"></div><div id="haSelection"></div><section class="ha-card"><details id="haStandalone"><summary>独立试算 · 不写入边坡研判</summary><p class="ha-muted">用于检查计算方法。示例是合成数值，参数需自行填写。</p><label>方法<select id="haTrialMethod"><option value="">选择方法</option>${state.methods.map(m => `<option value="${esc(m.id)}">${esc(m.title)}</option>`).join('')}</select></label><div id="haTrialInputs"></div><button type="button" class="button secondary" data-action="trial" data-busy>独立试算</button><div id="haTrialResult"></div></details></section>`;
  }
  async function loadHistory(slopeId) {
    const data = await request(`${api}hybrid-history?slope_id=${encodeURIComponent(slopeId)}`);
    state.history = data.cases || [];
    $('#haHistory').innerHTML = state.history.length ? `<label>已保存的评价版本<select id="haHistorySelect" data-busy><option value="">选择历史版本</option>${state.history.map(c => `<option value="${esc(c.case_id)}" ${c.case_id === state.current?.case.case_id ? 'selected' : ''}>${esc(c.created_at)} · ${esc(c.reason)}</option>`).join('')}</select></label>` : '<p class="ha-muted">尚无已保存的评价版本。</p>';
  }
  async function loadSlope(slopeId, preserveCase = false) {
    if (!preserveCase) { state.current = null; state.previous = null; state.calculations = []; $('#haCase').innerHTML = ''; updateURL({ slope_id: slopeId, hybrid_case: null, hybrid_job: null }); }
    if (!slopeId) { state.sources = null; $('#haSelection').innerHTML = ''; $('#haHistory').innerHTML = ''; return; }
    notice('正在读取本边坡的原页证据…');
    state.sources = await request(`${api}library-sources?slope_id=${encodeURIComponent(slopeId)}`);
    $('#haSlope').value = slopeId;
    await loadHistory(slopeId);
    renderSelection(); notice('');
  }
  function renderSelection() {
    const data = state.sources;
    if (!data) return;
    const hidden = state.current && !state.previous;
    $('#haSelection').innerHTML = `<section class="ha-card" ${hidden ? 'hidden' : ''}><form id="haCreateForm"><div class="ha-toolbar"><h2>${state.previous ? '重新核对并创建评价版本' : '核对本次资料'}</h2><span class="ha-count">${data.evidence.filter(e => e.admissible).length} 条可选证据</span></div>${!data.evidence.length ? '<p>当前来源还没有带原页定位的证据。请先在资料库关联识别结果并核对对象。</p>' : ''}<div class="ha-list">${data.evidence.map(e => `<article class="ha-item" data-unavailable="${!e.admissible}"><label class="ha-check"><input type="checkbox" name="haEvidence" value="${esc(e.evidence_id)}" ${e.admissible ? '' : 'disabled'}/><span><strong>${esc(e.field)}：${esc(valueText(e.value))} ${esc(e.unit)}</strong><small>${esc(e.label || e.document)} · 第 ${esc(e.page ?? '?')} 页${e.admissible ? '' : ' · 归属或原文待核对，暂不可采用'}</small></span></label>${sourceDetails(e)}${!e.admissible ? '<a href="./slope-library.html">去资料库处理归属或证据问题</a>' : ''}</article>`).join('')}</div>
      <h3>选择本次使用的规则</h3><p class="ha-muted">按本边坡适用性逐条选择。选择低风险条款时，系统会自动加入必要的中高风险排查规则。</p><div class="ha-toolbar"><label>规则类别<select id="haBranch"><option value="">当前可用类别</option>${Object.entries(labels).filter(([key]) => ['macro', 'calculation', 'standard', 'scoring', 'integration', 'monitoring', 'external'].includes(key)).map(([key, text]) => `<option value="${key}">${text}</option>`).join('')}</select></label></div><div class="ha-list" id="haRuleList">${state.rules.map(r => `<article class="ha-item" data-branch="${esc(r.branch)}" ${['monitoring', 'external'].includes(r.branch) ? 'hidden' : ''}><label class="ha-check"><input name="haRule" type="checkbox" value="${esc(r.id)}" ${usableRule(r) ? '' : 'disabled'}/><span><strong>${esc(r.title)}</strong><small>第 ${esc(r.revision)} 版 · ${esc(label(r.branch))} · ${esc(label(r.mode))}${r.source_status !== 'current' ? ' · 来源不可用' : ''}</small></span></label><details><summary>查看适用条件与输出</summary><p>${esc(r.condition_text)}</p><p>${esc(r.output_text)}</p>${list(r.limitations)}${r.evaluation_policy ? `<p class="ha-muted">需逐项核对 ${r.evaluation_policy.conditions.length} 个条件，并自动排查中高风险。条件缺失或冲突时不提出低风险候选。</p>` : ''}<a href="./rules.html?rule_id=${encodeURIComponent(r.id)}" target="_blank" rel="noopener">查看规则与原文</a></details></article>`).join('')}</div>
      <details id="haCalculations"><summary>添加解析计算或分项取分（有参数时使用）</summary><p class="ha-muted">先选择可试算规则，再填写本工点参数并绑定依据。规则内固定判据自动保留。</p><label>所选规则中的计算项<select id="haCalcRule"><option value="">先选定可试算规则</option></select></label><div id="haCalcInputs"></div><div id="haCalcEvidence"></div><label>参数取值依据<textarea id="haParameterBasis" placeholder="各参数来自哪一页、哪一段或哪项核对"></textarea></label><button type="button" class="button secondary" data-action="add-calculation">加入本次计算</button><div id="haCalcQueue"></div></details>
      <div class="ha-grid"><label>资料对应时段 · 开始<input type="date" name="start" required/></label><label>结束<input type="date" name="end" required/></label><label>评价工况<select name="scenario" required><option value="">请选择</option><option value="natural">天然工况</option><option value="normal">正常工况</option><option value="rainfall">降雨工况（仅按已有资料研判）</option><option value="other">资料记载的其他工况</option></select></label><label>核对人<input name="actor" required autocomplete="name"/></label></div><label>核对说明<textarea name="reason" required placeholder="说明对象、评价时段和规则适用性的核对依据"></textarea></label><label class="ha-check"><input type="checkbox" name="reviewed" required/><span>已核对所选证据的原页、边坡对象和评价时段</span></label><div class="ha-toolbar"><button type="submit" class="button" data-busy>保存证据并开始研判</button><button type="button" class="button secondary" data-action="create-only" data-busy>仅保存本次证据</button></div></form></section>`;
    renderCalcQueue();
  }
  function inputFields(method, prefix, fixed = {}) {
    if (!method) return '';
    const required = method.input_schema?.required || [];
    return `<p class="ha-muted">${esc(method.source)}；输入单位以各字段为准。</p><div class="ha-grid">${Object.entries(method.input_schema?.properties || {}).filter(([key]) => !(key in fixed)).map(([key, spec]) => {
      const title = `${spec.title || key}${spec.unit ? ` (${spec.unit})` : ''}${required.includes(key) ? ' *' : ''}`;
      if (spec.ui_hint === 'slice_table') return `<fieldset class="ha-slice-editor" data-method="${esc(method.id)}" data-prefix="${prefix}"><legend>${esc(title)}</legend><p class="ha-muted">逐条填写；空值不会补为 0。每行按单位宽度计力，滑面长度不是条宽。</p><div class="ha-table-scroll"><table><thead><tr><th>条块</th>${Object.values(spec.items.properties).map(s => `<th>${esc(s.title)}<small>${esc(s.unit)}</small></th>`).join('')}<th>操作</th></tr></thead><tbody>${sliceRow(spec, 1)}</tbody></table></div><button type="button" class="button secondary" data-action="add-slice">添加条块</button></fieldset>`;
      if (spec.type === 'object' || spec.type === 'array') return `<details><summary>${esc(title)} · 结构化参数</summary><textarea class="ha-json" data-input="${esc(key)}" data-type="json" data-prefix="${prefix}" aria-label="${esc(title)}" placeholder="尚未填写；请根据原始资料输入 JSON"></textarea></details>`;
      if (spec.enum) return `<label>${esc(title)}<select data-input="${esc(key)}" data-prefix="${prefix}"><option value="">尚未填写</option>${spec.enum.map(v => `<option value="${esc(v)}">${esc(v === 'normal' ? '正常工况' : v === 'natural' ? '天然工况' : v)}</option>`).join('')}</select></label>`;
      return `<label>${esc(title)}<input data-input="${esc(key)}" data-prefix="${prefix}" data-type="${spec.type === 'number' || spec.type === 'integer' ? 'number' : 'string'}" type="${spec.type === 'number' || spec.type === 'integer' ? 'number' : 'text'}" step="any" placeholder="尚未填写"/></label>`;
    }).join('')}</div>${Object.keys(fixed).length ? `<details><summary>本规则的固定判据（不可用参数覆盖）</summary><pre>${esc(JSON.stringify(fixed, null, 2))}</pre></details>` : ''}<details><summary>查看合成示例与字段定义（不会自动填入）</summary><p class="ha-muted">以下仅说明软件输入格式，不是本边坡的参数或验证案例。</p><pre>${esc(JSON.stringify(method.example, null, 2))}</pre><pre>${esc(JSON.stringify(method.input_schema, null, 2))}</pre></details>`;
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
  function refreshCalcOptions() {
    const selected = checked('haRule');
    const select = $('#haCalcRule'); const previous = select.value;
    select.innerHTML = '<option value="">选择计算规则</option>' + state.rules.filter(r => selected.includes(r.id) && r.executable).map(r => `<option value="${esc(r.id)}">${esc(r.title)}</option>`).join('');
    select.value = previous;
    if (!select.value) $('#haCalcInputs').innerHTML = '';
    const ids = checked('haEvidence');
    $('#haCalcEvidence').innerHTML = `<p>本项参数依据（从所选证据中选择）：</p>${state.sources.evidence.filter(e => ids.includes(e.evidence_id)).map(e => `<label class="ha-check"><input type="checkbox" name="haCalcEvidence" value="${esc(e.evidence_id)}"/><span>${esc(e.field)} · 第 ${esc(e.page)} 页</span></label>`).join('') || '暂无所选证据'}`;
  }
  function renderCalcQueue() {
    const el = $('#haCalcQueue'); if (!el) return;
    el.innerHTML = state.calculations.map((c, index) => `<div class="ha-item"><strong>${esc(state.rules.find(r => r.id === c.rule_id)?.title || c.method_id)}</strong> · ${esc(c.parameter_basis)} <button type="button" class="button small ghost" data-action="remove-calculation" data-index="${index}">移除</button><details><summary>查看已加入参数</summary><pre>${esc(JSON.stringify(c.inputs, null, 2))}</pre></details></div>`).join('');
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
    const message = r.status === 'missing_input' ? '请补齐以下参数后再计算。' : r.status === 'invalid_input' ? '参数不符合计算要求，请核对输入范围、单位与工况；具体原因见计算回执。' : r.message || '';
    const forceMethods = ['circular_project_20261127', 'planar_project_20261127'];
    const forces = forceMethods.includes(c.method_id || r.method_id) ? r.intermediates?.slices : null;
    const forceRow = (name, row) => `<tr><th>${esc(name)}</th>${['n_kn_m', 't_kn_m', 'r_kn_m'].map(k => `<td>${esc(row[k] == null ? '—' : Number(row[k]).toPrecision(8))}</td>`).join('')}</tr>`;
    return `<article class="ha-item"><strong>${esc(method?.title || '计算结果')}</strong> · ${esc(label(r.status))}<p>${esc(message)}${r.value !== undefined && r.value !== null ? ` ${esc(valueText(displayedValue))}${unit ? `（${esc(unit)}）` : ''}` : ''}</p>${list(missing)}${forces?.length ? `<div class="ha-table-scroll"><table><caption>受力复核（kN/m）</caption><thead><tr><th>条块</th><th>法向力 N</th><th>下滑力 T</th><th>抗滑力 R</th></tr></thead><tbody>${forces.map((row, i) => forceRow(i + 1, row)).join('')}${r.intermediates.totals ? forceRow('合计', r.intermediates.totals) : ''}</tbody></table></div>` : ''}<details><summary>计算输入与回执</summary><pre>${esc(JSON.stringify(c, null, 2))}</pre></details></article>`;
  }
  function evidenceReferences(rows) {
    return (rows || []).map(ref => {
      const e = state.current.case.packet.evidence.find(item => item.evidence_id === ref.evidence_id);
      return `<article class="ha-item"><p>${esc(ref.reason)}</p><blockquote>${esc(ref.quote)}</blockquote>${e ? `<p class="ha-muted">${esc(e.field)} · ${esc(e.label)} · 第 ${esc(e.page)} 页</p>${sourceDetails(e)}` : '<p class="ha-error">该证据编号不在本次冻结证据中。</p>'}</article>`;
    }).join('');
  }
  function renderChecks(checks) {
    const statuses = { met: '满足', not_met: '不满足', unknown: '证据不足', conflict: '证据冲突', not_applicable: '不适用' };
    const outcomes = { candidate: '条件满足 · 候选待复核', no_match: '所核条件未命中', needs_review: '需要补证或复核', not_applicable: '本次不适用' };
    return (checks || []).map(check => `<section class="ha-condition-checks"><h3>${esc(check.title || state.current.case.packet.rules.find(r => (r.id || r.rule_id) === check.rule_id)?.title || '规则条件核对')}</h3><p>${esc(outcomes[check.outcome] || '逐项核对')}</p>${(check.conditions || []).map(c => `<article><h4>${esc(c.title || c.group || '待核对条件')} · <span class="ha-condition-status">${esc(statuses[c.status] || '待复核')}</span></h4><p>${esc(c.reason)}</p>${c.support?.length ? `<details><summary>支持证据 · ${c.support.length} 条</summary>${evidenceReferences(c.support)}</details>` : ''}${c.counterevidence?.length ? `<details><summary>相反或冲突证据 · ${c.counterevidence.length} 条</summary>${evidenceReferences(c.counterevidence)}</details>` : ''}</article>`).join('')}</section>`).join('');
  }
  function renderCase() {
    const data = state.current;
    if (!data) { $('#haCase').innerHTML = ''; return; }
    const c = data.case, packet = c.packet, scope = packet.scope;
    const stale = data.stale_reasons || [];
    $('#haCase').innerHTML = `<section class="ha-card"><div class="ha-toolbar"><h2>${esc(c.slope_name)} · ${c.test_only ? '模拟评价' : '资料研判'}</h2><button type="button" class="button secondary" data-action="new-version" data-busy>重新核对并建新版本</button></div><p class="ha-muted">${esc(scope.time.start)} 至 ${esc(scope.time.end)} · ${esc(label(scope.scenario.code))} · ${esc(c.actor)} · ${esc(c.created_at)}</p><p>${esc(c.reason)}</p>${stale.length ? `<div class="ha-error">本次快照已有变化，保留旧结果；继续研判需重新核对。${list(stale)}</div>` : ''}<div class="ha-toolbar"><button type="button" class="button" data-action="run" data-busy ${stale.length ? 'data-stale disabled' : ''}>开始 / 重新研判</button>${packet.calculation_requests?.length ? `<button type="button" class="button secondary" data-action="calculate-only" data-busy ${stale.length ? 'data-stale disabled' : ''}>仅运行已保存计算</button>` : ''}</div><details><summary>本次已冻结的证据、规则与计算参数</summary><h3>采用证据</h3>${packet.evidence.map(e => `<article class="ha-item"><strong>${esc(e.field)}：${esc(valueText(e.value))} ${esc(e.unit)}</strong>${sourceDetails(e)}</article>`).join('')}<h3>采用规则</h3>${packet.rules.map(r => `<p><a target="_blank" rel="noopener" href="./rules.html?rule_id=${encodeURIComponent(r.id || r.rule_id)}&revision=${encodeURIComponent(r.revision)}">${esc(r.title)} · 第 ${esc(r.revision)} 版</a>${r.auto_included ? ' <span class="ha-tag">低风险必要排查 · 自动加入</span>' : ''}</p>`).join('')}${packet.calculation_requests?.length ? `<h3>参数依据</h3>${packet.calculation_requests.map(r => `<p>${esc(r.parameter_basis)}</p><pre>${esc(JSON.stringify(r, null, 2))}</pre>`).join('')}` : ''}</details>${supplementForm(packet)}</section><div id="haResults">${(data.results || []).map(result => renderResult(result, data.reviews || [], stale.length > 0)).join('') || '<section class="ha-card"><p>本次证据已保存，尚无研判结果。</p></section>'}</div>`;
    busy(state.busy);
    root.querySelectorAll('[data-stale]').forEach(el => { el.disabled = true; });
  }
  function renderResult(result, reviews, stale) {
    const a = result.assessment;
    const canQuestion = result.status === 'completed' && !stale;
    const abstained = result.status === 'completed' && a?.decision === 'abstain';
    const noMatch = result.status === 'completed' && a?.decision === 'no_match';
    const heading = result.question ? '本次结果的追问' : abstained ? '未提出候选判断' : noMatch ? '所核条件未命中' : label(result.status);
    return `<section class="ha-card ha-result" data-result-id="${esc(result.result_id)}"><div class="ha-toolbar"><h2>${esc(heading)}</h2><span class="ha-muted">${esc(result.created_at)}</span></div>${result.question ? `<blockquote>${esc(result.question)}</blockquote>` : ''}${result.status === 'failed' ? `<div class="ha-error">模型调用或结果校验失败，本次没有生成有效研判。${technicalDetails(result.agent?.errors)}</div>` : ''}${a ? `<p class="ha-result-summary">${esc(a.summary)}</p>${(a.judgments || []).map(j => `<article class="ha-item ha-judgment"><strong>${esc(j.label)}</strong><details><summary>判断说明</summary><p>${esc(j.reason)}</p></details><a href="./rules.html?rule_id=${encodeURIComponent(j.rule_id)}&revision=${encodeURIComponent(j.revision)}" target="_blank" rel="noopener">采用规则 · 第 ${esc(j.revision)} 版</a></article>`).join('')}${a.support?.length ? `<details class="ha-support"><summary>判断依据 · ${a.support.length} 条</summary>${evidenceReferences(a.support)}</details>` : ''}${a.counterevidence?.length ? `<details class="ha-counter-evidence"><summary>相反或冲突证据 · ${a.counterevidence.length} 条</summary>${evidenceReferences(a.counterevidence)}</details>` : ''}${renderChecks(a.rule_checks)}${a.missing?.length ? `<h3>本次还缺什么</h3>${list(a.missing)}` : ''}` : ''}${result.calculations?.length ? `<details ${result.status === 'calculated' ? 'open' : ''}><summary>计算回执 · ${result.calculations.length} 项</summary>${result.calculations.map(calcResult).join('')}</details>` : ''}${result.status === 'completed' ? `<p class="ha-muted">${result.question ? '本回答解释已有结果，不改写原候选判断。' : noMatch ? '所核条款未命中，不等于边坡安全，也不代表完成其他规则的评价。' : abstained ? '本次未形成候选判断，可核对下列依据与待补证据后继续处理。' : '以上为基于所选资料的候选判断，人工复核记录附在本结果下。'}</p>` : ''}${canQuestion ? `<form class="ha-question" data-result="${esc(result.result_id)}"><label>围绕这份结果继续问<textarea name="question" required placeholder="例如：哪条证据支持这个判断？还需核对哪一处？"></textarea></label><button type="submit" class="button secondary" data-busy>追问本次结果</button></form>` : ''}${['completed', 'calculated'].includes(result.status) && !result.question && !stale ? `<details class="ha-review"><summary>记录人工复核</summary><form class="ha-review-form" data-result="${esc(result.result_id)}"><div class="ha-grid"><label>复核意见<select name="decision"><option value="agree">${abstained ? '同意暂不判断' : noMatch ? '同意本次未命中' : '同意候选判断'}</option><option value="disagree">不同意</option><option value="needs_evidence">需要补充证据</option></select></label><label>复核人<input name="actor" required/></label></div><label>依据与意见<textarea name="reason" required></textarea></label><button class="button secondary" type="submit" data-busy>保存复核记录</button></form></details>` : ''}${reviews.filter(r => r.result_id === result.result_id).map(r => `<p class="ha-review"><strong>${esc(r.actor)} · ${esc(r.decision === 'agree' && (abstained || noMatch) ? (abstained ? '同意暂不判断' : '同意本次未命中') : label(r.decision))}</strong> ${esc(r.reason)} <small>${esc(r.created_at)}</small></p>`).join('')}</section>`;
  }
  function supplementForm(packet) {
    const sources = [...new Map(packet.evidence.map(e => [e.source_hash, e])).values()];
    return `<details><summary>补充证据 / 更正本次证据</summary><p class="ha-muted">保存后创建新评价版本，保留原记录；原计算参数清空，需按更正证据重新核对。</p><form id="haSupplement"><label>处理方式<select name="evidence_id"><option value="">追加一条证据</option>${packet.evidence.map(e => `<option value="${esc(e.evidence_id)}">更正：${esc(e.field)} · 第 ${esc(e.page)} 页</option>`).join('')}</select></label><div class="ha-grid"><label>本次来源文件<select name="source_hash" required><option value="">选择来源</option>${sources.map(e => `<option value="${esc(e.source_hash)}">${esc(e.label || e.document)}</option>`).join('')}</select></label><label>PDF 物理页码<input name="page" type="number" min="1" step="1" required/></label><label>字段 / 观察项<input name="field" required/></label><label>值<input name="value" required/></label><label>单位<input name="unit"/></label><label>核对人<input name="actor" required/></label></div><label>原文摘录<textarea name="quote" required></textarea></label><label>适用部位与时段说明<textarea name="scope_note" required></textarea></label><label>补充 / 更正原因<textarea name="reason" required></textarea></label><label class="ha-check"><input name="source_reviewed" type="checkbox" required/><span>已打开原页并核对摘录、对象及适用范围</span></label><button class="button secondary" type="submit" data-busy>保存为新评价版本</button></form></details>`;
  }
  async function setCase(data) {
    state.current = data; state.previous = null;
    updateURL({ slope_id: data.case.slope_id, hybrid_case: data.case.case_id });
    renderCase(); renderSelection(); await loadHistory(data.case.slope_id);
  }
  async function fetchCase(caseId) { await setCase(await request(`${api}hybrid-case?case_id=${encodeURIComponent(caseId)}`)); }
  async function create(run) {
    const form = $('#haCreateForm');
    if (!form.reportValidity()) return;
    const f = new FormData(form), evidence = checked('haEvidence'), rules = checked('haRule');
    if (!evidence.length || !rules.length) throw new Error('请至少选择一条已核对证据和一条适用规则。');
    if (state.calculations.some(c => !rules.includes(c.rule_id) || c.evidence_ids.some(id => !evidence.includes(id)))) throw new Error('已加入计算的规则或依据被取消，请移除该计算并重新核对。');
    if (state.calculations.some(c => c.inputs.scenario && c.inputs.scenario !== f.get('scenario'))) throw new Error('计算工况与本次评价工况不一致，请核对后分别建案。天然工况、正常工况须与本次所选名称一致。');
    const body = { slope_id: state.sources.slope.id, selection_version: state.sources.selection_version, evidence_ids: evidence, rule_refs: state.rules.filter(r => rules.includes(r.id)).map(r => ({ id: r.id, revision: r.revision })), evidence_reviewed: f.has('reviewed'), actor: f.get('actor'), reason: f.get('reason'), time: { start: f.get('start'), end: f.get('end') }, scenario: f.get('scenario'), calculation_requests: state.calculations, ...(state.previous ? { previous_case_id: state.previous } : {}) };
    await setCase(await request(`${api}hybrid-create`, { method: 'POST', body }));
    if (run) await startRun({}); else notice('本次证据与规则版本已保存。');
  }
  async function startRun(extra) {
    if (state.current?.stale_reasons?.length) throw new Error('资料或规则已有变化，请先重新核对并创建评价版本。');
    const job = await request(`${api}hybrid-run`, { method: 'POST', body: { case_id: state.current.case.case_id, ...extra } });
    state.job = job.job_id; updateURL({ hybrid_job: state.job });
    busy(true); notice(extra.question ? '正在围绕已保存结果生成回答…' : '正在执行计算与资料研判，结果将自动保存。');
    await poll();
  }
  async function poll() {
    if (!state.job) return;
    try {
      const job = await request(`${api}hybrid-job?job_id=${encodeURIComponent(state.job)}`);
      if (job.status === 'running' || job.status === 'queued') { setTimeout(poll, 1200); return; }
      state.job = null; updateURL({ hybrid_job: null }); busy(false);
      await fetchCase(job.case_id || state.current.case.case_id);
      if (['failed', 'interrupted'].includes(job.status)) {
        notice(`本次任务${job.status === 'interrupted' ? '已中断' : '失败'}，没有生成新的有效研判。可查看技术详情后重试。`, true);
        if (job.error) $('#haNotice').insertAdjacentHTML('beforeend', technicalDetails([job.error]));
      }
      else notice('结果已保存，可以查看依据、记录复核或继续追问。');
    } catch (error) {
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
    if (el.id === 'haSlope') perform(() => loadSlope(el.value));
    else if (el.id === 'haHistorySelect' && el.value) perform(() => fetchCase(el.value));
    else if (el.name === 'haRule' || el.name === 'haEvidence') refreshCalcOptions();
    else if (el.id === 'haBranch') root.querySelectorAll('#haRuleList [data-branch]').forEach(row => { row.hidden = el.value ? row.dataset.branch !== el.value : ['monitoring', 'external'].includes(row.dataset.branch); });
    else if (el.id === 'haCalcRule') { const rule = state.rules.find(r => r.id === el.value); $('#haCalcInputs').innerHTML = inputFields(state.methods.find(m => m.id === rule?.method_id), 'case', rule?.method_parameters); }
    else if (el.id === 'haTrialMethod') { $('#haTrialInputs').innerHTML = inputFields(state.methods.find(m => m.id === el.value), 'trial'); $('#haTrialResult').innerHTML = ''; }
    else if (el.name === 'evidence_id' && el.closest('#haSupplement')) {
      const e = state.current.case.packet.evidence.find(row => row.evidence_id === el.value); const form = el.form;
      ['source_hash', 'page', 'quote', 'field', 'value', 'unit'].forEach(key => { form.elements[key].value = e ? valueText(e[key]) : ''; });
      form.elements.source_reviewed.checked = false;
    }
  });
  root.addEventListener('click', event => {
    const el = event.target.closest('[data-action]'); if (!el) return;
    perform(async () => {
      const action = el.dataset.action;
      if (action === 'create-only') await create(false);
      else if (action === 'run' || action === 'calculate-only') await startRun({ calculate_only: action === 'calculate-only' });
      else if (action === 'new-version') { state.previous = state.current.case.case_id; state.calculations = []; state.sources = await request(`${api}library-sources?slope_id=${encodeURIComponent(state.current.case.slope_id)}`); const catalog = await request('/api/rules/entries'); state.rules = catalog.entries; renderSelection(); $('#haSelection').scrollIntoView({ behavior: 'smooth' }); }
      else if (action === 'trial') { const methodId = $('#haTrialMethod').value; if (!methodId) throw new Error('请选择计算方法。'); const result = await request(`${api}calculate`, { method: 'POST', body: { method_id: methodId, inputs: readInputs('trial') } }); $('#haTrialResult').innerHTML = calcResult(result); }
      else if (action === 'add-calculation') { const r = state.rules.find(rule => rule.id === $('#haCalcRule').value); if (!r) throw new Error('先选择一条可试算规则。'); const ids = checked('haCalcEvidence'); const basis = $('#haParameterBasis').value.trim(); if (!ids.length || !basis) throw new Error('请为计算参数选择证据并填写取值依据。'); state.calculations.push({ rule_id: r.id, method_id: r.method_id, inputs: { ...r.method_parameters, ...readInputs('case') }, evidence_ids: ids, parameter_basis: basis }); renderCalcQueue(); notice('计算参数已加入；保存评价后可执行。'); }
      else if (action === 'add-slice' || action === 'remove-slice') {
        const editor = el.closest('.ha-slice-editor'), rows = editor.querySelector('tbody');
        const spec = state.methods.find(m => m.id === editor.dataset.method).input_schema.properties.slices;
        if (action === 'add-slice') { if (rows.rows.length >= spec.maxItems) throw new Error('已达到条块数量上限。'); rows.insertAdjacentHTML('beforeend', sliceRow(spec, rows.rows.length + 1)); }
        else { el.closest('tr').remove(); if (!rows.rows.length) rows.innerHTML = sliceRow(spec, 1); }
        numberSlices(editor);
      }
      else if (action === 'remove-calculation') { state.calculations.splice(Number(el.dataset.index), 1); renderCalcQueue(); }
    });
  });
  root.addEventListener('submit', event => {
    event.preventDefault(); const form = event.target;
    perform(async () => {
      if (!form.reportValidity()) return;
      const f = new FormData(form);
      if (form.id === 'haCreateForm') await create(true);
      else if (form.classList.contains('ha-question')) await startRun({ result_id: form.dataset.result, question: f.get('question') });
      else if (form.classList.contains('ha-review-form')) { await request(`${api}hybrid-review`, { method: 'POST', body: { result_id: form.dataset.result, decision: f.get('decision'), actor: f.get('actor'), reason: f.get('reason') } }); await fetchCase(state.current.case.case_id); notice('人工复核记录已保存。'); }
      else if (form.id === 'haSupplement') { const body = Object.fromEntries(f); body.case_id = state.current.case.case_id; body.page = Number(body.page); body.source_reviewed = f.has('source_reviewed'); if (!body.evidence_id) delete body.evidence_id; await setCase(await request(`${api}hybrid-supplement`, { method: 'POST', body })); notice('已保存为新的评价版本。原记录保留，旧计算参数未沿用。'); }
    });
  });
  async function init() {
    if (query.has('case_id') || query.has('source_case') || ['1', 'true'].includes(query.get('legacy')) || location.hash === '#wsLegacy') document.getElementById('wsLegacy').open = true;
    try {
      const [slopes, rules, methods] = await Promise.all([request('/api/slope-library'), request('/api/rules/entries'), request(`${api}methods`)]);
      state.slopes = slopes.slopes || []; state.rules = rules.entries || []; state.methods = methods.methods || []; skeleton();
      if (initialCase) { const data = await request(`${api}hybrid-case?case_id=${encodeURIComponent(initialCase)}`); state.current = data; await loadSlope(data.case.slope_id, true); await setCase(data); }
      else if (query.get('slope_id')) await loadSlope(query.get('slope_id'));
      if (initialJob && initialCase) { state.job = initialJob; busy(true); notice('正在恢复任务状态…'); await poll(); }
    } catch (error) { if ($('#haNotice')) notice(error.message, true); else root.innerHTML = `<p class="ha-error">读取研判工作台失败：${esc(error.message)}</p>`; }
  }
  init();
})();

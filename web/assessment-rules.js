(function () {
  'use strict';
  const root = document.getElementById('assessmentRules');
  if (!root) return;
  const { requestJson: request, escapeHtml: esc } = window.SlopeKGApi;
  const $ = selector => root.querySelector(selector);
  const reading = window.SlopeRuleReading;
  const scopeQuery = new URLSearchParams(location.search);
  const assessmentURL = new URL('./slope-assessment.html', location.href);
  ['slope_id', 'hybrid_case', 'editing', 'suggest'].forEach(key => { if (scopeQuery.get(key)) assessmentURL.searchParams.set(key, scopeQuery.get(key)); });
  const state = { entries: [], methods: [], selected: null, busy: false };
  const kinds = { deterministic: '计算规则', qualitative: '原文判据', incomplete: '流程说明' };
  const modes = { candidate: '尚未启用', context: '按原文研判', trial: '参数计算', disabled: '已停用' };
  const branches = { macro: '宏观迹象', calculation: '解析计算', standard: '规范评价', scoring: '指标评分', monitoring: '监测资料', external: '外力资料', integration: '综合研判' };
  const listFields = { hazard_types: '适用灾害类型', allowed_outputs: '允许的判断用语', input_requirements: '需要哪些输入', limitations: '适用边界', review_issues: '待核对事项' };
  const textFields = ['title', 'condition_text', 'output_text', 'output_kind'];
  const bullet = values => values?.length ? `<ul class="ha-notes">${values.map(v => `<li>${esc(v)}</li>`).join('')}</ul>` : '';
  function message(text, error = false) { const el = $('#arNotice'); el.textContent = text || ''; el.className = error ? 'ha-error' : 'ha-status'; el.hidden = !text; }
  async function perform(fn) {
    if (state.busy) return;
    state.busy = true; root.querySelectorAll('[data-busy]').forEach(el => { el.disabled = true; }); message('');
    const editor = $('#arForm');
    if (editor) editor.inert = true;
    try { await fn(); } catch (error) { message(error.message, true); }
    finally {
      if (editor) editor.inert = false;
      state.busy = false; root.querySelectorAll('[data-busy]').forEach(el => { el.disabled = false; });
    }
  }
  const formValues = form => JSON.stringify([...new FormData(form)]);
  const initialValues = new WeakMap();
  function unsaved() {
    const form = $('#arForm');
    return form && formValues(form) !== initialValues.get(form);
  }
  function switchEditor(action) {
    if (state.busy) return;
    if (!unsaved()) return perform(action);
    message('有未保存的规则内容，切换后会丢失。');
    const notice = $('#arNotice');
    notice.insertAdjacentHTML('beforeend', '<button type="button" class="button small secondary">继续编辑</button> <button type="button" class="button small ghost">放弃修改并切换</button>');
    const [keep, discard] = notice.querySelectorAll('button');
    keep.onclick = () => { message(''); $('#arForm')?.scrollIntoView({block:'nearest'}); };
    discard.onclick = () => perform(action);
    keep.focus();
  }
  window.addEventListener('beforeunload', event => {
    if (unsaved()) { event.preventDefault(); event.returnValue = ''; }
  });
  function setRuleURL(id, revision) {
    const url = new URL(location.href);
    if (id) url.searchParams.set('rule_id', id); else url.searchParams.delete('rule_id');
    if (revision) url.searchParams.set('revision', revision); else url.searchParams.delete('revision');
    history.replaceState(null, '', url);
  }
  function options(values, selected) { return Object.entries(values).map(([value, name]) => `<option value="${esc(value)}" ${value === selected ? 'selected' : ''}>${esc(name)}</option>`).join(''); }
  function sourceView(source) {
    const path = source.resolved_path || source.path || '';
    const safePath = path && !path.includes('..') && !/[:\\]/.test(path) && !path.startsWith('/');
    const pages = source.pages || [];
    const pageName = source.source_kind === 'slides' || /\.pptx$/i.test(path) ? '幻灯片' : /\.pdf$/i.test(path) ? 'PDF 物理页' : '页';
    const url = safePath ? '/' + path.split('/').map(encodeURIComponent).join('/') : '';
    return `<article class="ha-item"><strong>${esc(source.standard || path)}</strong><p>${esc(source.clause)}${pages.length ? ` · ${pageName} ${esc(pages.join('、'))}` : ''}</p>${source.quote ? `<blockquote>${esc(source.quote)}</blockquote>` : ''}<p>${url && source.status !== 'missing' ? `<a href="${esc(url)}${pages.length && pageName === 'PDF 物理页' ? `#page=${pages[0]}` : ''}" target="_blank" rel="noopener">打开原始文件 ↗</a>` : '原始文件当前不可用'} · ${source.status === 'current' ? '文件哈希一致' : '文件需重新核对'}</p><details><summary>来源定位</summary><p>${esc(path)}</p><p>SHA-256：${esc(source.sha256)}</p><p>原文核对状态：${esc(source.source_check || '未记录')}</p></details></article>`;
  }
  function renderList(revealSaved = false) {
    const search = ($('#arSearch').value || '').trim().toLowerCase();
    const branch = $('#arBranch').value, mode = $('#arMode').value;
    const showOther = $('#arShowOther')?.checked;
    const currentRules = state.entries.filter(reading.isAssessmentRule);
    const rows = state.entries.filter(e => (showOther || reading.isAssessmentRule(e)) && (!branch || e.branch === branch) && (!mode || e.mode === mode) && (!search || [e.title, e.condition_text, e.output_text, e.id, ...Object.values(e.archive_guide?.fields || {}).map(f => f.label), ...(e.input_requirements || []), ...(e.hazard_types || []), ...(e.sources || []).map(source => source.standard)].join(' ').toLowerCase().includes(search)));
    const active = currentRules.filter(e => e.executable).length;
    const context = currentRules.filter(e => e.kind === 'qualitative' && e.context_available).length;
    if (state.selected && !$('#arForm') && !rows.some(e => e.id === state.selected.id)) {
      if (revealSaved) {
        $('#arSearch').value = $('#arBranch').value = $('#arMode').value = '';
        return renderList();
      }
      state.selected = null;
      setRuleURL();
    }
    const filtered = search || branch || mode || showOther;
    $('#arCount').textContent = `${filtered ? '当前显示 ' + rows.length + ' 项 · ' : ''}${currentRules.length} 条规则 · ${active} 条可试算 · ${context} 条原文辅助 · ${state.entries.length - currentRules.length} 项说明或暂缓`;
    if (!state.selected && !$('#arForm')) {
      const trials = rows.filter(e => e.executable);
      $('#arDetail').innerHTML = `<h2>先看适用场景，再看判定条件</h2>
        <p>选择规则查看原文、所需资料和适用限制。原文辅助项需结合具体边坡的证据逐条核对。</p>
        ${trials.length ? `<h3>可试算的规则</h3><p class="ha-muted">选择一项查看分档或计算条件，再填写参数。独立试算不会写入边坡研判。</p>
          <div class="ha-trial-index">${trials.map(r => `<button type="button" data-action="select" data-id="${esc(r.id)}">${esc(r.title)}</button>`).join('')}</div>` : ''}`;
    }
    $('#arList').innerHTML = rows.map(e => `<button type="button" class="ha-list-button" data-action="select" data-id="${esc(e.id)}" aria-current="${state.selected?.id === e.id}"><strong>${esc(e.title)}</strong><small>${esc(branches[e.branch])} · ${esc(kinds[e.kind])} · 第 ${esc(e.revision)} 版</small><small>${esc(reading.modeLabel(e))}${e.source_status !== 'current' ? ' · 暂不可用：请核对原件' : e.parameter_error ? ' · 固定参数待核对' : ''}</small></button>`).join('') || '<p>没有符合筛选条件的规则。</p>';
  }
  function renderDetail() {
    const e = state.selected;
    if (!e) { $('#arDetail').replaceChildren(); renderList(); return; }
    const historical = e.latest_revision && e.revision !== e.latest_revision;
    const issueText = (e.review_issues || []).filter(item => !/^RV-\d+$/i.test(item.trim()));
    const calculationURL = new URL(assessmentURL);
    calculationURL.searchParams.set('method', e.method_id);
    calculationURL.searchParams.set('rule_id', e.id);
    calculationURL.searchParams.set('revision', e.revision);
    $('#arDetail').innerHTML = `<div class="ha-toolbar"><h2>${esc(e.title)}</h2>${historical ? '<button type="button" class="button secondary" data-action="latest" data-busy>回到当前版本</button>' : ''}</div>
      <p><span class="ha-tag">${esc(reading.modeLabel(e))}</span><span class="ha-tag">第 ${esc(e.revision)} 版${historical ? ' · 历史版本' : ''}</span>${e.adoption_status === 'not_confirmed' && e.kind !== 'incomplete' ? '<span class="ha-tag">尚未确认采用</span>' : ''}</p>
      ${e.method_id && e.executable && !historical ? `<p><a class="button" href="${esc(calculationURL.href)}">${e.archive_guide?.slots?.some(slot => slot.codes.includes('slope_gradient')) && e.method_id === 'interval_score' ? '输入坡度试算' : '填写参数并计算'}</a> <small class="ha-muted">按第 ${esc(e.revision)} 版试算，不写入研判。</small></p>` : ''}
      ${e.parameter_error ? `<p class="ha-error">规则固定参数需维护后才能试算。${esc(e.parameter_error)}</p>` : ''}
      <div class="${e.source_status !== 'current' ? 'ha-error' : 'ha-rule-note'}"><strong>${e.source_status !== 'current' ? '暂不能采用' : '使用说明'}</strong><p>${esc(reading.availability(e))}</p>${e.source_status !== 'current' && !historical ? '<button type="button" class="button secondary" data-action="source" data-busy>核对并更新来源</button>' : ''}</div>
      <p class="ha-muted">${esc((e.hazard_types || []).join('、'))}${e.hazard_types?.length ? ' · ' : ''}${esc(branches[e.branch] || '')}</p>
      ${e.kind === 'incomplete' ? '' : `<h3>能得到什么判断</h3>${reading.renderText(e.output_text || '输出含义尚未整理')}${bullet(e.allowed_outputs)}`}
      ${issueText.length ? `<div class="ha-rule-note ha-source-problem"><h3>原文中尚未解决的具体问题</h3>${bullet(issueText)}<p><button type="button" class="button small secondary" data-action="show-sources">查看对应原文与文件</button></p></div>` : ''}
      ${e.context?.formula_lines?.length ? `<section class="ha-formula"><h3>计算公式</h3>${e.context.formula_lines.map(line => `<p>${esc(line)}</p>`).join('')}</section>` : ''}
      ${e.input_requirements?.length ? `<h3>所需资料或参数</h3>${bullet(e.input_requirements)}` : ''}
      ${reading.renderArchiveGuide(e)}
      <h3>${e.kind === 'incomplete' ? '导图原文说明' : '逐条对照判定条件'}</h3>${reading.renderConditions(e)}
      ${e.evaluation_policy ? `<h3>本条需要完成的核对</h3><p class="ha-muted">每个条件分别核对；缺失或冲突时不能提出低风险候选。系统同时排查中高风险迹象。</p>${bullet(e.evaluation_policy.conditions.map(c => c.title))}` : ''}
      ${e.limitations?.length ? `<details class="ha-rule-limits"><summary>适用范围与使用说明</summary>${reading.renderLimitations(e)}</details>` : ''}

      <details class="ha-rule-sources"><summary>查看原始来源与摘录</summary>${(e.sources || []).map(sourceView).join('')}</details>
      <details class="ha-rule-maintenance" id="arMaintenance"><summary>规则维护与版本记录</summary><p class="ha-muted">维护解释、使用方式或来源会创建新版本，既有评价保留原版本。阅读和采用规则无需编辑。</p>${historical ? '<p>历史版本只供查阅，请回到当前版本后维护。</p>' : `<div class="ha-toolbar"><button type="button" class="button secondary" data-action="edit" data-busy>编辑解释与使用方式</button><button type="button" class="button secondary" data-action="source" data-busy>更新来源</button>${e.mode !== 'disabled' ? '<button type="button" class="button ghost" data-action="disable" data-busy>停用规则</button>' : ''}</div>`}
      <details><summary>版本记录</summary>${(e.history || []).map(r => `<p><button type="button" class="button small ghost" data-action="revision" data-revision="${esc(r.revision)}">第 ${esc(r.revision)} 版</button> ${esc(modes[r.mode])} · ${esc(r.actor || '初始整理')} · ${esc(r.created_at || '')}<br/>${esc(r.reason || '')}</p>`).join('')}</details><div id="arEditor"></div></details>`;
  }
  function display(entry, revision, revealSaved = false) {
    state.selected = entry;
    if (!reading.isAssessmentRule(state.selected)) $('#arShowOther').checked = true;
    setRuleURL(entry.id, revision);
    renderDetail(); renderList(revealSaved);
    if (window.matchMedia?.('(max-width: 850px)').matches) $('#arDetail').scrollIntoView({block:'start'});
  }
  async function select(id, revision) {
    const entry = await request(`/api/rules/entry?id=${encodeURIComponent(id)}${revision ? `&revision=${encodeURIComponent(revision)}` : ''}`);
    display(entry, revision);
  }
  function renderEditor(action) {
    const isNew = action === 'new'; const e = isNew ? { kind: 'qualitative', mode: 'candidate', branch: 'macro', output_kind: 'observation', method_parameters: {}, context: {} } : state.selected;
    if (isNew) $('#arDetail').innerHTML = '<h2>新增规则</h2><div id="arEditor"></div>';
    const target = $('#arEditor');
    if ($('#arMaintenance')) $('#arMaintenance').open = true;
    if (action === 'source') {
      target.innerHTML = `<form id="arForm" class="ha-editor" data-mode="source"><h3>更新原始来源</h3><p class="ha-muted">核对新文件及摘录后另存规则版本，历史版本仍指向原来源。多来源规则每次更换其中一项。</p><label>要更换的来源<select name="source_index">${(e.sources || []).map((s, i) => `<option value="${i}">${esc(s.standard || s.path)}</option>`).join('')}</select></label><label>项目内原件路径<input name="source_path" required/></label><label>资料名称<input name="source_standard"/></label><div class="ha-grid"><label>PDF 物理页 / 幻灯片（逗号分隔）<input name="source_pages"/></label><label>条款位置<input name="source_clause"/></label></div><label>原文摘录<textarea name="source_quote"></textarea></label><label>来源变更依据<textarea name="source_change_reason" required placeholder="说明新来件版本、替换关系及核对依据"></textarea></label><label>维护人<input name="actor" required/></label><label>规则变更原因<textarea name="reason" required></textarea></label><div class="ha-toolbar"><button type="submit" class="button" data-busy>保存来源新版本</button><button type="button" class="button ghost" data-action="cancel">取消编辑</button></div></form>`;
      fillSource(0); target.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); return;
    }
    if (action === 'disable') target.innerHTML = `<form id="arForm" class="ha-editor" data-mode="disable"><h3>记录停用原因</h3><p>保存为新版本，既有案例仍保留原版本。</p><label>操作人<input name="actor" required/></label><label>停用原因<textarea name="reason" required></textarea></label><button type="submit" class="button" data-busy>保存停用版本</button></form>`;
    else target.innerHTML = `<form id="arForm" class="ha-editor" data-mode="${action}"><label>规则名称<input name="title" value="${esc(e.title || '')}" required/></label><div class="ha-grid"><label>类型<select name="kind">${options(kinds, e.kind)}</select></label><label>使用方式<select name="mode">${options(modes, e.mode)}</select></label><label>所属分支<select name="branch">${options(branches, e.branch)}</select></label><label>输出含义<input name="output_kind" value="${esc(e.output_kind || 'observation')}" required/></label></div><label>适用条件<textarea name="condition_text">${esc(e.condition_text || '')}</textarea></label><label>输出解释<textarea name="output_text">${esc(e.output_text || '')}</textarea></label><div class="ha-grid">${Object.entries(listFields).map(([key, title]) => `<label>${title}（每行一项）<textarea name="${key}">${esc((e[key] || []).join('\n'))}</textarea></label>`).join('')}</div><details><summary>计算方法与高级参数</summary><label>绑定方法<select name="method_id"><option value="">不绑定计算方法</option>${state.methods.map(m => `<option value="${esc(m.id)}" ${m.id === e.method_id ? 'selected' : ''}>${esc(m.title)}</option>`).join('')}</select></label><p class="ha-muted">仅确定计算类可绑定方法。固定判据如评分区间写入方法参数，作为规则版本保留。</p><label>方法固定参数（JSON 对象）<textarea class="ha-json" name="method_parameters">${esc(JSON.stringify(e.method_parameters || {}, null, 2))}</textarea></label><label>补充上下文（JSON 对象）<textarea class="ha-json" name="context">${esc(JSON.stringify(e.context || {}, null, 2))}</textarea></label></details>${isNew ? `<fieldset><legend>登记原始来源</legend><p class="ha-muted">原件须已在项目目录内。登记后保留文件哈希与原始摘录；后续编辑解释不覆盖原文。</p><label>项目内原件路径<input name="source_path" placeholder="data/rawPDF/…/规范.pdf" required/></label><label>规范 / 资料名称<input name="source_standard"/></label><div class="ha-grid"><label>PDF 物理页 / 幻灯片（逗号分隔）<input name="source_pages" placeholder="10,11"/></label><label>条款位置<input name="source_clause" placeholder="例如：表4"/></label></div><label>原文摘录<textarea name="source_quote"></textarea></label></fieldset>` : '<p class="ha-muted">本次只改解释和使用方式，原始来源与摘录保持原记录。</p>'}<label>维护人<input name="actor" required/></label><label>变更原因<textarea name="reason" required></textarea></label><div class="ha-toolbar"><button type="submit" class="button" data-busy>${isNew ? '登记新规则' : '保存为新版本'}</button><button type="button" class="button ghost" data-action="cancel">取消编辑</button></div></form>`;
    target.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }
  function fillSource(index) {
    const source = state.selected.sources[index];
    for (const key of ['path', 'standard', 'clause', 'quote', 'pages']) {
      const field = $(`#arForm [name="source_${key}"]`);
      field.value = String(source[key] ?? '');
      initialValues.set(field, field.value);
    }
    $('#arForm [name=source_index]').dataset.loaded = index;
  }
  function switchSource(select) {
    const previous = select.dataset.loaded;
    if (previous === select.value) return;
    const revised = [...select.form.elements].some(field => initialValues.has(field) && field.value !== initialValues.get(field));
    if (revised) {
      select.value = previous;
      message('当前来源有未保存的修改。请先保存或取消编辑，再更换另一项来源。', true);
      $('#arNotice').scrollIntoView({block:'nearest'});
      return;
    }
    fillSource(Number(select.value));
  }
  function parseObject(raw, name) { let value; try { value = JSON.parse(raw || '{}'); } catch (_) { throw new Error(`${name} 的 JSON 格式有误。`); } if (!value || Array.isArray(value) || typeof value !== 'object') throw new Error(`${name} 必须是 JSON 对象。`); return value; }
  async function save(form) {
    if (!form.reportValidity()) return;
    const f = new FormData(form), isNew = form.dataset.mode === 'new';
    let entry = {};
    if (form.dataset.mode === 'disable') entry.mode = 'disabled';
    else if (form.dataset.mode === 'source') {
      const rawPages = f.get('source_pages').trim(), pages = rawPages ? rawPages.split(/[,，、\s]+/).map(Number) : [];
      if (pages.some(n => !Number.isInteger(n) || n < 1)) throw new Error('页码应为正整数，用逗号分隔。');
      const keys = ['path', 'sha256', 'source_document_id', 'pages', 'clause', 'quote', 'standard'];
      entry.sources = state.selected.sources.map(s => Object.fromEntries(keys.filter(k => s[k] !== undefined).map(k => [k, s[k]])));
      const index = Number(f.get('source_index'));
      if (!Number.isInteger(index) || !entry.sources[index]) throw new Error('请选择要更换的来源。');
      entry.sources[index] = { path: f.get('source_path').trim(), pages, standard: f.get('source_standard').trim(), clause: f.get('source_clause').trim(), quote: f.get('source_quote').trim() };
    }
    else {
      [...textFields, 'kind', 'mode', 'branch'].forEach(k => { entry[k] = f.get(k).trim(); });
      Object.keys(listFields).forEach(k => { entry[k] = f.get(k).split('\n').map(v => v.trim()).filter(Boolean); });
      entry.method_id = f.get('method_id') || null; entry.method_parameters = parseObject(f.get('method_parameters'), '方法固定参数'); entry.context = parseObject(f.get('context'), '补充上下文');
      if (entry.kind !== 'deterministic' && (entry.method_id || entry.mode === 'trial')) throw new Error('仅确定计算类可以绑定方法并用于试算。');
      if (entry.kind === 'incomplete' && !['candidate', 'disabled'].includes(entry.mode)) throw new Error('待补条款只能登记为待核对或停用。');
      if (isNew) {
        const rawPages = f.get('source_pages').trim(); const pages = rawPages ? rawPages.split(/[,，、\s]+/).map(Number) : [];
        if (pages.some(n => !Number.isInteger(n) || n < 1)) throw new Error('页码应为正整数，用逗号分隔。');
        entry.sources = [{ path: f.get('source_path').trim(), pages, clause: f.get('source_clause').trim(), standard: f.get('source_standard').trim(), quote: f.get('source_quote').trim() }];
      }
    }
    const body = { ...(isNew ? {} : { id: state.selected.id }), expected_revision: isNew ? 0 : state.selected.revision, actor: f.get('actor').trim(), reason: f.get('reason').trim(), entry };
    if (form.dataset.mode === 'source') body.source_change_reason = f.get('source_change_reason').trim();
    const saved = await request('/api/rules/entries', { method: 'POST', body });
    // The POST already returns the complete stored entry and its history. A failed
    // extra GET must never leave a committed registration open for another POST.
    const index = state.entries.findIndex(e => e.id === saved.id);
    if (index === -1) state.entries.push(saved); else state.entries[index] = saved;
    display(saved, null, true);
    message(`已保存第 ${saved.revision} 版。原有版本和引用保留。`);
  }
  root.addEventListener('input', event => { if (event.target.id === 'arSearch') renderList(); });
  root.addEventListener('change', event => { if (['arBranch', 'arMode', 'arShowOther'].includes(event.target.id)) renderList(); if (event.target.name === 'source_index') switchSource(event.target); });
  root.addEventListener('click', event => {
    const el = event.target.closest('[data-action]'); if (!el) return;
    const action = el.dataset.action;
    const run = ['show-sources', 'cancel'].includes(action) ? perform : switchEditor;
    run(async () => {
      if (action === 'select') await select(el.dataset.id);
      else if (action === 'show-sources') { const source = $('.ha-rule-sources'); source.open = true; source.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
      else if (action === 'revision') await select(state.selected.id, el.dataset.revision);
      else if (action === 'latest') await select(state.selected.id);
      else if (['edit', 'new', 'disable', 'source'].includes(action)) {
        renderEditor(action);
        const form = $('#arForm');
        initialValues.set(form, formValues(form));
      }
      else if (action === 'cancel') { renderDetail(); renderList(); }
    });
  });
  root.addEventListener('submit', event => { event.preventDefault(); if (event.target.id === 'arForm') perform(() => save(event.target)); });
  async function init() {
    try {
      const [catalog, methods] = await Promise.all([request('/api/rules/entries'), request('/api/slope-assessment/methods')]); state.entries = catalog.entries || []; state.methods = methods.methods || [];
      root.innerHTML = `<div id="arNotice" role="status" aria-live="polite" hidden></div><div class="ha-toolbar"><h2>当前规则 <small id="arCount" class="ha-count"></small></h2><a class="button secondary" href="${esc(assessmentURL.href)}">${scopeQuery.get('slope_id') ? '返回当前边坡研判' : '选择边坡并研判'}</a><details><summary>维护规则库</summary><button type="button" class="button secondary" data-action="new" data-busy>登记新规则</button></details></div><div class="ha-rules-layout"><section class="ha-card"><label>搜索<input type="search" id="arSearch" placeholder="名称、规范、适用灾害或所需资料"/></label><div class="ha-grid"><label>判断内容<select id="arBranch"><option value="">全部</option>${options(branches)}</select></label><label>使用方式<select id="arMode"><option value="">全部</option>${options(modes)}</select></label></div><label class="ha-catalog-options"><input type="checkbox" id="arShowOther"/>显示流程说明和暂缓内容</label><div id="arList" class="ha-list"></div></section><section id="arDetail" class="ha-card"></section></div>`;
      renderList(); const query = new URL(location.href).searchParams; if (query.get('rule_id')) await perform(() => select(query.get('rule_id'), query.get('revision')));
    } catch (error) { if ($('#arNotice')) message(error.message, true); else root.innerHTML = `<p class="ha-error">读取规则失败：${esc(error.message)}</p>`; }
  }
  init();
})();

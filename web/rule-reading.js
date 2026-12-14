(function () {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const bullet = values => values?.length ? `<ul class="ha-notes">${values.map(v => `<li>${esc(v)}</li>`).join('')}</ul>` : '';
  function renderText(text) {
    const lines = String(text || '').split(/\r?\n/).map(line => line.trim()).filter(Boolean);
    let html = '', inList = false;
    for (const line of lines) {
      const item = /^(?:[（(]\d+[）)]|[①②③④⑤⑥⑦⑧⑨⑩])/.test(line);
      if (item && !inList) { html += '<ul class="ha-rule-clauses">'; inList = true; }
      if (!item && inList) { html += '</ul>'; inList = false; }
      html += item ? `<li>${esc(line)}</li>` : `<p>${esc(line)}</p>`;
    }
    return html + (inList ? '</ul>' : '');
  }
  function renderConditions(rule) {
    const table = rule.context?.raw_table;
    // Only render explicit source columns/rows; never infer clause AND/OR semantics.
    if (Array.isArray(table?.columns) && table.columns.length && Array.isArray(table.rows) && table.rows.every(Array.isArray)) {
      const normalized = value => String(value || '').replace(/[\s｜|]/g, '');
      const renderedRows = new Set(table.rows.map(row => normalized(row.join('｜'))));
      const explanation = String(rule.condition_text || '').split(/\r?\n/).filter(line => !renderedRows.has(normalized(line))).join('\n').trim();
      return `<div class="ha-table-scroll ha-rule-table" tabindex="0" role="region" aria-label="规则条件对照表"><table><caption>${esc(table.title || rule.title)} · 来源表格整理</caption><thead><tr>${table.columns.map(c => `<th scope="col">${esc(c)}</th>`).join('')}</tr></thead><tbody>${table.rows.map(row => `<tr>${row.map((cell, i) => i ? `<td>${renderText(cell)}</td>` : `<th scope="row">${esc(cell)}</th>`).join('')}</tr>`).join('')}</tbody></table></div>${table.notes?.length ? `<div class="ha-rule-note"><strong>读表说明</strong>${bullet(table.notes)}</div>` : ''}${explanation ? `<div class="ha-rule-explanation"><h4>补充判据</h4>${renderText(explanation)}</div>` : ''}`;
    }
    return `<div class="ha-rule-conditions">${renderText(rule.condition_text || '判定条件尚未整理，暂不能据此完成判断。')}</div>`;
  }
  function renderLimitations(rule) {
    // These exact legacy entries are prohibited practices, not applicability requirements.
    const prohibited = new Set(['直接把单个特征、坡度或阶段等同于整体发育等级', '把表5阶段名改写为表4发育程度而不解释依据', '让LLM自己补出现场事实或改变已核实数值']);
    const items = rule.limitations || [];
    return bullet(items.map(text => prohibited.has(text) ? `不得${text}` : text));
  }
  function renderArchiveGuide(rule) {
    const guide = rule.archive_guide;
    if (!guide?.slots?.length) return '';
    const slots = guide.slots.map(slot => {
      const names = slot.codes.map(code => guide.fields[code]?.label).filter(Boolean);
      return '<li><strong>' + esc(slot.name) + '</strong> · ' + esc(names.join('、') || '未找到对应的档案字段') + '</li>';
    }).join('');
    const fields = Object.values(guide.fields).map(field =>
      '<dt><strong>' + esc(field.label) + '</strong></dt><dd>' + esc(field.description) + '</dd>').join('');
    return '<details class="ha-archive-guide"><summary>查看对应的档案字段</summary>' +
      '<p class="ha-muted">字段用于查找依据。请逐项核对对象、时段、工况和原文。</p><ul>' + slots +
      '</ul><details><summary>字段填写说明</summary><dl>' + fields + '</dl></details></details>';
  }
  function modeLabel(rule) {
    if (rule.mode === 'disabled') return '已停用';
    if (rule.kind === 'incomplete') return '流程说明 · 不参与判定';
    if (rule.archive_guide?.standalone_only && rule.executable) return '仅可独立试算';
    return { context: '按原文研判', trial: '参数计算', candidate: '尚未启用' }[rule.mode] || '尚未配置';
  }
  function availability(rule) {
    if (rule.source_status !== 'current') return '原始文件缺失或版本不一致，暂不能用于新研判。请由规则维护人核对原件位置与版本，并更新来源。';
    if (rule.mode === 'disabled') return '此规则已停用，可以查阅历史内容，不能用于新研判。';
    if (rule.kind === 'incomplete') return rule.output_text || '这是流程说明，没有可执行判据，不需要作为本次研判的输入。';
    if (rule.mode === 'candidate') return '尚未启用；可以阅读原文和适用说明。';
    if (rule.mode === 'trial' && !rule.executable) return '当前没有可执行的计算方法，需由规则维护人核对方法配置。';
    if (rule.archive_guide?.standalone_only) return '参数尚不能逐项对应档案值。请在此独立试算，结果不会写入边坡研判。';
    return rule.mode === 'trial' ? '填写参数后计算，结果保留单位和中间量。' : '按原文逐条比对本次证据，保留每项判断及其出处。';
  }
  const isAssessmentRule = rule => rule.kind !== 'incomplete' && rule.mode !== 'disabled';
  window.SlopeRuleReading = { renderText, renderConditions, renderLimitations, renderArchiveGuide, modeLabel, availability, isAssessmentRule };
})();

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
      const additionalExplanation = normalized(rule.condition_text) !== normalized(table.rows.map(row => row.join('｜')).join('\n'));
      return `<div class="ha-table-scroll ha-rule-table" tabindex="0" role="region" aria-label="规则条件对照表"><table><caption>${esc(table.title || rule.title)} · 来源表格整理</caption><thead><tr>${table.columns.map(c => `<th scope="col">${esc(c)}</th>`).join('')}</tr></thead><tbody>${table.rows.map(row => `<tr>${row.map((cell, i) => i ? `<td>${renderText(cell)}</td>` : `<th scope="row">${esc(cell)}</th>`).join('')}</tr>`).join('')}</tbody></table></div>${table.notes?.length ? `<div class="ha-rule-note"><strong>读表说明</strong>${bullet(table.notes)}</div>` : ''}${additionalExplanation && rule.condition_text ? `<h4>当前版本的条件说明</h4>${renderText(rule.condition_text)}` : ''}`;
    }
    return `<div class="ha-rule-conditions">${renderText(rule.condition_text || '判定条件尚未整理，暂不能据此完成判断。')}</div>`;
  }
  function renderLimitations(rule) {
    // These exact legacy entries are prohibited practices, not applicability requirements.
    const prohibited = new Set(['直接把单个特征、坡度或阶段等同于整体发育等级', '把表5阶段名改写为表4发育程度而不解释依据', '让LLM自己补出现场事实或改变已核实数值']);
    const items = rule.limitations || [];
    return bullet(items.map(text => prohibited.has(text) ? `不得${text}` : text));
  }
  function modeLabel(rule) {
    if (rule.mode === 'disabled') return '已停用';
    if (rule.kind === 'incomplete') return '判据待补，不能据此定级';
    return { context: '辅助对照证据', trial: '有参数时可试算', candidate: '待确认使用方式' }[rule.mode] || '使用方式待核对';
  }
  function availability(rule) {
    if (rule.source_status !== 'current') return '原始文件缺失或版本不一致，暂不能用于新研判。请由规则维护人核对原件位置与版本，并更新来源。';
    if (rule.mode === 'disabled') return '此规则已停用，可以查阅历史内容，不能用于新研判。';
    if (rule.kind === 'incomplete') return '判据尚未补全，只能提示待解决的问题，不能据此形成等级判断。';
    if (rule.mode === 'candidate') return '本条还在待核对状态，需由规则维护人确认适用条件与使用方式。';
    if (rule.mode === 'trial' && !rule.executable) return '当前没有可执行的计算方法，需由规则维护人核对方法配置。';
    return rule.mode === 'trial' ? '可用已核对的参数进行试算；计算结果仍需专业复核。' : '可辅助逐项对照原文证据；不代表已完成专业签认。';
  }
  window.SlopeRuleReading = { renderText, renderConditions, renderLimitations, modeLabel, availability };
})();

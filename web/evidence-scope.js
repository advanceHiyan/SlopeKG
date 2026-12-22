(function () {
  'use strict';
  const {escapeHtml: esc} = window.SlopeKGApi;
  const precisions = {unknown:'未提供确切日期',day:'日',month:'月',year:'年',range:'起止日期'};
  function timeEditor(key, title, time = {}, prefix) {
    const name = field => `${prefix}.${key}.${field}`;
    return `<fieldset class="scope-time"><legend>${title}</legend><label>日期原文<input name="${name('raw')}" value="${esc(time.raw || '')}" placeholder="如：报告记载的目前；2021年4月"/></label><div class="scope-grid"><label>日期精度<select name="${name('precision')}">${Object.entries(precisions).map(([v,t])=>`<option value="${v}" ${v===(time.precision||'unknown')?'selected':''}>${t}</option>`).join('')}</select></label><label>日期 / 起点<input name="${name('start')}" value="${esc(time.start || '')}" placeholder="年 / 年-月 / 年-月-日；未知留空"/></label><label>区间终点<input name="${name('end')}" value="${esc(time.end || '')}" placeholder="仅区间填写"/></label></div></fieldset>`;
  }
  const scenarios = {natural:'天然',normal:'正常',rainfall:'降雨',saturated:'饱和',storm:'暴雨',seismic:'地震',other:'组合或其他'};
  function editor(scope = {}, prefix = 'fact_scope', local = false) {
    const scenario=scope.scenario || {};
    const options=(items,current)=>Object.entries(items).map(([value,name])=>
      `<option value="${value}"${value===current?' selected':''}>${name}</option>`).join('');
    return `<div class="scope-editor" data-scope-prefix="${esc(prefix)}">
      <div class="scope-grid">
        <label>适用范围<select name="${prefix}.scope_kind" ${local?'disabled':''}>
          ${options({unknown:'未明确',whole:'整坡',local:'局部'},local?'local':scope.scope_kind)}
        </select></label>
        <label>原文部位 / 对象范围<input name="${prefix}.part_raw" value="${esc(scope.subject?.part_raw || '')}" placeholder="如上部土层、坡脚挡墙"/></label>
      </div>
      ${timeEditor('observation_time','实际观测时间',scope.observation_time,prefix)}
      ${timeEditor('report_time','报告时间（不代替观测日期）',scope.report_time,prefix)}
      <div class="scope-grid">
        <label>原文工况<input name="${prefix}.scenario.raw" ${scenario.status==='not_applicable'?'disabled':''} value="${esc(scenario.raw || '')}" placeholder="原文没有说明则留空"/></label>
        <label>工况信息<select name="${prefix}.scenario.status">
          ${options({unknown:'未明确',known:'原文已明确',not_applicable:'不适用'},scenario.status)}
        </select></label>
      </div>
      <div class="scope-grid" data-condition ${scenario.status==='known'?'':'hidden'}>
        <label>工况类别<select name="${prefix}.scenario.code">${options({'':'未分类',...scenarios},scenario.code)}</select></label>
        <label>工况限定<input name="${prefix}.scenario.key" maxlength="500" value="${esc(scenario.key || '')}" placeholder="如 24 h、具体荷载组合，无则留空"/></label>
      </div>
    </div>`;
  }
  document.addEventListener('change',event=>{
    const el=event.target;
    if (!el.name?.endsWith('.scenario.status')) return;
    const host=el.closest('[data-scope-prefix]');
    if (!host) return;
    host.querySelector('[data-condition]').hidden=el.value!=='known';
    const raw=host.querySelector('[name$=".scenario.raw"]');
    raw.disabled=el.value==='not_applicable';
    if (raw.disabled) {
      raw.dataset.previous=raw.value;
      raw.value='';
    } else if (!raw.value && raw.dataset.previous) {
      raw.value=raw.dataset.previous;
      delete raw.dataset.previous;
    }
  });
  function read(host, slopeId) {
    const prefix = host.dataset.scopePrefix;
    const get = key => host.querySelector(`[name="${prefix}.${key}"]`).value.trim();
    const time = key => ({raw:get(`${key}.raw`),precision:get(`${key}.precision`),start:get(`${key}.start`) || null,end:get(`${key}.end`) || null});
    const status=get('scenario.status');
    const scenario={status,raw:status==='not_applicable'?'':get('scenario.raw')};
    if (status==='known') {
      if (get('scenario.code')) scenario.code=get('scenario.code');
      if (get('scenario.key')) scenario.key=get('scenario.key');
    }
    return {scope_kind:get('scope_kind'),subject:{canonical_object_id:slopeId,part_raw:get('part_raw')},
      observation_time:time('observation_time'),report_time:time('report_time'),scenario};
  }
  function timeText(time) {
    if (!time) return '未明确';
    const values = [time.raw, time.start && [time.start,time.end].filter(Boolean).join(' 至 ')].filter(Boolean);
    return (values.join('；') || '未明确') + (time.precision==='unknown'?'（具体日期未知）':'');
  }
  function summary(scope) {
    if (!scope) return '<p class="muted">原记录的部位、观测日期与工况尚未逐项核对。</p>';
    return `<dl class="scope-summary"><div><dt>部位</dt><dd>${esc(scope.subject?.part_raw || '未明确')}</dd></div><div><dt>观测时间</dt><dd>${esc(timeText(scope.observation_time))}</dd></div><div><dt>报告时间</dt><dd>${esc(timeText(scope.report_time))}</dd></div><div><dt>工况</dt><dd>${esc(scope.scenario?.status==='not_applicable'?'不适用':scope.scenario?.raw || '未明确')}</dd></div></dl>`;
  }
  window.SlopeKGEvidenceScope = {editor,read,summary};
})();

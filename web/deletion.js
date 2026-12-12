(function () {
  'use strict';
  const api = window.SlopeKGApi, esc = api.escapeHtml;
  let dialog, previewController;
  let previewGeneration = 0;
  const changed = () => document.dispatchEvent(new CustomEvent('records-changed'));
  function failureHTML(operation) {
    const reason = operation.reason || operation.error || '上次清理未完成，请重试。';
    return '<p>' + esc(reason) + '</p>' + (operation.error && operation.error !== reason
      ? '<details class="cleanup-details"><summary>技术详情</summary><pre>' + esc(operation.error) + '</pre></details>' : '');
  }
  function blocked(operations) {
    let notice = document.getElementById('cleanupRecovery');
    if (!notice) {
      notice = document.createElement('section'); notice.id = 'cleanupRecovery'; notice.className = 'cleanup-recovery';
      notice.setAttribute('role', 'alert'); (document.querySelector('main') || document.body).prepend(notice);
    }
    notice.innerHTML = '<strong>有删除操作未完成</strong>' + operations.map((op, i) =>
      '<div><p>' + esc(op.label || '待清理记录') + '</p>' + failureHTML(op) + '<div class="action-row"><button data-cleanup="' + i + '">重试清理</button>' +
      (op.url ? '<a href="' + esc(op.url) + '">查看对应记录</a>' : '') + '</div></div>').join('');
    notice.onclick = e => {
      const button = e.target.closest('[data-cleanup]');
      if (button) resume(operations[Number(button.dataset.cleanup)], () => location.reload());
    };
  }
  document.addEventListener('cleanup-blocked', e => blocked(e.detail));
  function show() {
    if (!dialog) { dialog = document.createElement('dialog'); dialog.className = 'record-dialog'; dialog.setAttribute('aria-label', '删除确认'); document.body.append(dialog); dialog.addEventListener('close', () => { if (dialog.open) return; ++previewGeneration; previewController?.abort(); }); }
    if (!dialog.open) dialog.showModal();
    return dialog;
  }
  function same(a, b) { return a?.kind === b?.kind && a?.id === b?.id && (a?.route || '') === (b?.route || ''); }
  function forgetTask(target) {
    if(target.kind!=='task'||target.route!=='agent')return;
    for(const key of Object.keys(sessionStorage))if(key.startsWith('slopekg-agent-scroll:'+target.id+':'))sessionStorage.removeItem(key);
    try{const saved=JSON.parse(sessionStorage.getItem('slopekg-agent-context')||'{}');if(new URL(saved.url,location.href).searchParams.get('run')===target.id)sessionStorage.removeItem('slopekg-agent-context');}catch(_){}
  }
  function refreshAfter(target) {
    if (!document.dispatchEvent(new CustomEvent('record-deleted', {detail:target, cancelable:true}))) return;
    const url = new URL(location.href);
    try{const back=new URL(url.searchParams.get('return_to'),location.href);if([back.searchParams.get('run'),back.searchParams.get('record_id'),back.searchParams.get('snapshot'),back.searchParams.get('slope_id')].includes(target.id))url.searchParams.delete('return_to');}catch(_){}
    if (url.searchParams.get('record_id') === target.id)
      for (const key of ['record_kind','record_id','record_route']) url.searchParams.delete(key);
    if (target.kind === 'assessment') {
      if (url.searchParams.get('hybrid_case') === target.id)
        for (const key of ['hybrid_case','hybrid_job','editing']) url.searchParams.delete(key);
      for (const key of ['case_id','source_case'])
        if (url.searchParams.get(key) === target.id) url.searchParams.delete(key);
    }
    if (target.kind === 'assessment_run' && url.searchParams.get('hybrid_job') === target.id)
      url.searchParams.delete('hybrid_job');
    if (target.kind === 'task' && target.route === 'agent') {
      forgetTask(target);
      if (url.searchParams.get('run') === target.id) url.search = '?new=1';
    }
    location.href = url.href;
  }
  async function execute(body, done, target) {
    const status = dialog.querySelector('[data-status]');
    dialog.querySelectorAll('button').forEach(b => b.disabled = true);
    status.textContent = '正在清理…';
    try {
      const result = await api.requestJson('/api/deletions', {method:'POST', body});
      if (result.status === 'complete') { forgetTask(target); dialog.close(); changed(); await done(result); return; }
      status.innerHTML = '<strong>' + esc(result.message || '删除尚未完成') + '</strong>' + failureHTML(result);
      const retry = document.createElement('button'); retry.textContent = '重试清理';
      retry.onclick = () => execute({operation_id:result.id}, done, target);
      status.append(document.createElement('br'), retry); changed();
    } catch (error) {
      status.textContent = error.message;
      const retry = document.createElement('button'); retry.textContent = '重新检查并重试';
      retry.onclick = async () => {
        try {
          const data = await api.getJson('/api/deletions/catalog');
          const pending = (data.pending || []).find(p => same(p.target, target));
          if (pending) return resume(pending, done);
          if (!(data.items || []).some(p => same(p.target, target))) { dialog.close(); changed(); await done(); return; }
          await open(target, done);
        } catch (e) { status.textContent = e.message; status.append(retry); }
      };
      status.append(document.createElement('br'), retry);
    } finally { const cancel = dialog.querySelector('[data-cancel]'); if (cancel) cancel.disabled = false; }
  }
  function resume(operation, done = () => refreshAfter(operation.target)) {
    ++previewGeneration; previewController?.abort();
    show().innerHTML = '<h2>重试清理</h2><p>' + esc(operation.label || '上次删除的记录') + '</p><div role="alert">' + failureHTML(operation) + '</div><p data-status role="status"></p><div class="action-row"><button data-cancel>关闭</button><button data-retry>重试清理</button></div>';
    dialog.querySelector('[data-cancel]').onclick = () => dialog.close();
    dialog.querySelector('[data-retry]').onclick = () => execute({operation_id:operation.id}, done, operation.target);
  }
  async function open(target, done = () => refreshAfter(target)) {
    previewController?.abort();
    const generation = ++previewGeneration, controller = new AbortController();
    previewController = controller;
    show().innerHTML = '<p role="status">正在检查删除范围和关联…</p><button data-cancel>取消</button>';
    dialog.querySelector('[data-cancel]').onclick = () => { ++previewGeneration; controller.abort(); dialog.close(); };
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const plan = await api.requestJson('/api/deletions/preview', {method:'POST', body:{target}, signal:controller.signal});
      if (generation !== previewGeneration || !dialog.open) return;
      const title = target.kind === 'assessment' ? '删除评估记录 · ' : '删除 ';
      dialog.innerHTML = '<h2>' + title + esc(plan.label) + '</h2><p>' + esc(plan.message) + '</p>' +
        (plan.blockers.length ? '<p role="alert"><strong>暂时不能删除，请先处理：</strong></p><ul>' + plan.blockers.map(b => '<li>' + (b.url ? '<a href="' + esc(b.url) + '">' + esc(b.label) + '</a>' : esc(b.label)) + (b.context ? '<small class="block">资料时期：'+esc(b.context)+(b.created_at?' · 创建于 '+esc(new Date(b.created_at).toLocaleString('zh-CN',{hour12:false})):'')+'</small>' : '') + (b.reasons?.length ? '<small class="block">'+b.reasons.map(esc).join('；')+'</small>' : '') + '</li>').join('') + '</ul>' :
          '<p>将永久删除该记录及对应文件，此操作不能撤销。</p>') +
        ((plan.effects || []).length ? '<ul>' + plan.effects.map(x => '<li>' + esc(x) + '</li>').join('') + '</ul>' : '') +
        (plan.selection?.length ? '<details><summary>边坡范围（' + plan.selection.length + ' 处）</summary><ul>' + plan.selection.map(s=>'<li>'+esc(s.name)+'</li>').join('') + '</ul></details>' : '') +
        '<details><summary>文件范围（' + plan.paths.length + ' 项）</summary><ul>' + plan.paths.map(p => '<li>' + esc(p) + '</li>').join('') + '</ul></details>' +
        '<p role="status" data-status></p><div class="action-row"><button data-cancel>取消</button>' + (plan.allowed ? '<button data-confirm>确认永久删除</button>' : '') + '</div>';
      dialog.querySelector('[data-cancel]').onclick = () => dialog.close();
      const confirm = dialog.querySelector('[data-confirm]');
      if (confirm) confirm.onclick = () => execute({target, revision:plan.revision}, done, target);
    } catch (e) {
      if (generation !== previewGeneration || !dialog.open) return;
      const message = controller.signal.aborted ? '检查超时，尚未执行删除。请关闭后重试。' : e.message;
      dialog.innerHTML = '<p role="alert">' + esc(message) + '</p><button data-cancel>关闭</button>';
      dialog.querySelector('button').onclick = () => dialog.close();
    } finally { clearTimeout(timeout); if (previewController === controller) previewController = null; }
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-remove-kind]');
    if (b) open({kind:b.dataset.removeKind, id:b.dataset.removeId, route:b.dataset.removeRoute || ''});
  });
  window.SlopeKGDeletion = {open, resume, same, failureHTML};
})();

(function () {
  'use strict';
  const page = location.pathname.split('/').pop(), params = new URLSearchParams(location.search);
  const pages = new Set(['settings', 'agent-recognition', 'assessment-debug', 'assets', 'data-status', 'document-recognition', 'formulas', 'graph', 'index', 'inspection-history', 'knowledge-recognition', 'monitoring-baseline', 'monitoring', 'overview', 'pdf-ingestion', 'recognition-debug', 'basic-recognition', 'visual-recognition', 'risk', 'rule-sources', 'rules', 'slope-assessment', 'slope-library', 'slopes']);
  pages.add('field');
  pages.add('library-batch');
  function localPage(value) {
    if (typeof value !== 'string' || !value.trim()) return '';
    try {
      const u = new URL(value, location.href);
      return pages.has(u.pathname.split('/').pop().replace(/\.html$/, '')) && u.origin === location.origin && /^\/web\/[a-z0-9-]+\.html$/.test(u.pathname) ? u.pathname + u.search + u.hash : '';
    } catch (_) { return ''; }
  }
  function withReturn(value, from = location.pathname + location.search + location.hash) {
    const target = localPage(value), back = localPage(from);
    if (!target) return '#';
    const u = new URL(target, location.origin);
    if (back) u.searchParams.set('return_to', back);
    return u.pathname + u.search + u.hash;
  }
  const returnTo = localPage(params.get('return_to') || '');
  const methods = [
    ['basic', 'basic-recognition.html', '基读 Basic'],
    ['knowledge', 'knowledge-recognition.html', '知联 Knowledge（暂时归档）'],
    ['visual', 'visual-recognition.html', '视读 Visual（暂时归档）'],
    ['document', 'document-recognition.html', '整读 Document'],
    ['agent', 'pdf-ingestion.html', '智能识别'],
  ];
  const methodLabels = Object.fromEntries(methods.map(([id, , label]) => [id, label]));
  const currentMethod = methods.find(([, file]) => file === page)?.[0];
  window.SlopeKGNav = { localPage, withReturn, returnTo, methodLabels, currentMethod };
  const oldBack = document.getElementById('recognitionBack');
  let header = document.querySelector('.site-header');
  if (!header) { header = document.createElement('header'); header.className = 'site-header'; document.body.prepend(header); }
  header.classList.add('app-header');
  const links = [
    ['field.html', '查边坡'],
    ['slope-assessment.html', '专业研判'],
    ['slope-library.html', '边坡资料库'],
    ['rules.html', '规则库'],
    ['settings.html', '设置'],
  ];
  const moreLinks = [
    ['pdf-ingestion.html', '识别任务'],
    ['overview.html', '项目总览与导出'],
    ['data-status.html', '数据与接口'],
    ['recognition-debug.html', '识别调试'],
  ];
  function link([file, title]) {
    const current = page === file ? 'page' : currentMethod && file === 'pdf-ingestion.html' ? 'location' : '';
    return `<a href="./${file}" ${current ? `class="active" aria-current="${current}"` : ''}>${title}</a>`;
  }
  header.innerHTML = `<div class="app-header-inner"><a class="app-brand" href="./index.html">SlopeKG<small>边坡资料与风险分析</small></a><nav class="app-nav" aria-label="主导航">${links.map(link).join('')}<details class="app-more"><summary>后台管理</summary><div>${moreLinks.map(link).join('')}</div></details></nav></div>`;
  if (oldBack || returnTo) {
    const bar = document.createElement('div'); bar.className = 'app-context';
    const a = oldBack || document.createElement('a'); a.className = 'context-back';
    if (returnTo) a.href = returnTo;
    a.textContent = returnTo ? '← 返回刚才的任务 / 页面' : '← 返回识别结果';
    bar.append(a); header.after(bar);
  }
  const methodNav = document.querySelector('.method-nav');
  if (methodNav) {
    const taskPath = '/web/pdf-ingestion.html';
    let task = returnTo.startsWith(taskPath + '?') ? returnTo : '';
    if (!task && currentMethod !== 'agent') {
      try {
        const saved = JSON.parse(sessionStorage.getItem('slopekg-agent-context') || '{}');
        const target = localPage(saved.url);
        if (target.startsWith(taskPath + '?')) task = target;
      } catch (_) {}
    }
    for (const [id, file, label] of methods) {
      const a = document.createElement('a');
      const target = id === 'agent' && task ? task : `./${file}`;
      a.href = id === 'agent' && currentMethod === 'agent' ? location.href
        : returnTo && target !== returnTo ? withReturn(target, returnTo) : target;
      a.textContent = label;
      if (id === currentMethod) {
        a.classList.add('active');
        a.setAttribute('aria-current', 'page');
      }
      methodNav.append(a);
    }
    if (['knowledge', 'visual'].includes(currentMethod)) {
      const notice = document.createElement('p');
      notice.className = 'notice';
      notice.textContent = '此方法已归档，历史记录仍可查看。新资料建议使用智能识别。';
      methodNav.after(notice);
    }
  }
  document.addEventListener('click', event => {
    if (!event.target.closest('.app-more')) header.querySelector('.app-more').open = false;
  });
  // Supplemental help floats beside its label; required actions stay in the page.
  const helpEntries = new Map();
  let activeHelp = null, pinnedHelp = false, helpTimer, helpNumber = 0;
  const helpIcon = '<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false"><circle cx="10" cy="10" r="7.5"/><path d="M7.9 7.4a2.2 2.2 0 0 1 4.3.6c0 1.6-2.2 1.7-2.2 3.2"/><circle class="help-dot" cx="10" cy="14" r=".65"/></svg>';
  function closeHelp() {
    clearTimeout(helpTimer);
    if (!activeHelp) return;
    const {button, panel} = activeHelp;
    if (panel.hidePopover && panel.matches(':popover-open')) panel.hidePopover();
    panel.hidden = true; button.setAttribute('aria-expanded', 'false');
    activeHelp = null; pinnedHelp = false;
  }
  function placeHelp() {
    if (!activeHelp) return;
    const {button, panel} = activeHelp;
    if (!button.isConnected) { closeHelp(); return; }
    const rect = button.getBoundingClientRect(), box = panel.getBoundingClientRect();
    const width = document.documentElement.clientWidth || innerWidth;
    const height = document.documentElement.clientHeight || innerHeight;
    const left = Math.max(12, Math.min(rect.left + rect.width / 2 - box.width / 2, width - box.width - 12));
    const above = rect.bottom + box.height + 12 > height && rect.top > box.height + 12;
    panel.style.left = left + 'px';
    panel.style.top = Math.max(12, Math.min(above ? rect.top - box.height - 8 : rect.bottom + 8, height - box.height - 12)) + 'px';
    panel.dataset.placement = above ? 'above' : 'below';
    panel.style.setProperty('--help-arrow', Math.max(12, Math.min(rect.left + rect.width / 2 - left, box.width - 12)) + 'px');
  }
  function openHelp(entry, pin = false) {
    clearTimeout(helpTimer);
    if (activeHelp !== entry) closeHelp();
    activeHelp = entry; pinnedHelp = pin || pinnedHelp;
    const {button, panel} = entry;
    // A help trigger inside a modal must remain within that modal's accessible tree.
    const owner = button.closest('dialog[open]') || document.body;
    if (panel.parentElement !== owner) owner.append(panel);
    panel.hidden = false;
    if (panel.showPopover && !panel.matches(':popover-open')) panel.showPopover();
    button.setAttribute('aria-expanded', 'true'); placeHelp();
  }
  function leaveHelp(entry) {
    clearTimeout(helpTimer);
    helpTimer = setTimeout(() => {
      if (activeHelp === entry && !pinnedHelp && document.activeElement !== entry.button) closeHelp();
    }, 140);
  }
  function help(root = document) {
    for (const note of root.querySelectorAll('[data-help]')) {
      const label = note.dataset.help, wrap = document.createElement('span'); wrap.className = 'context-help';
      const button = document.createElement('button'); button.type = 'button'; button.className = 'context-help-trigger';
      button.innerHTML = helpIcon; button.setAttribute('aria-label', label);
      button.setAttribute('aria-expanded', 'false');
      const panel = document.createElement('div'); panel.className = 'context-help-popover'; panel.id = 'context-help-' + (++helpNumber);
      panel.setAttribute('role', 'tooltip'); panel.setAttribute('popover', 'manual'); panel.hidden = true;
      button.setAttribute('aria-describedby', panel.id); button.setAttribute('aria-controls', panel.id);
      note.removeAttribute('data-help'); note.className = 'help-copy';
      const heading = note.previousElementSibling;
      if (heading?.matches('h1,h2,h3,h4')) heading.append(wrap); else note.before(wrap);
      wrap.append(button); panel.append(note); document.body.append(panel);
      const entry = {button, panel, wrap}; helpEntries.set(button, entry);
      button.addEventListener('click', () => { if (activeHelp === entry && pinnedHelp) closeHelp(); else openHelp(entry, true); });
      button.addEventListener('focus', () => openHelp(entry));
      button.addEventListener('blur', () => leaveHelp(entry));
      button.addEventListener('pointerenter', event => { if (event.pointerType !== 'touch') {clearTimeout(helpTimer); helpTimer = setTimeout(() => openHelp(entry), 200);} });
      button.addEventListener('pointerleave', () => leaveHelp(entry));
      panel.addEventListener('pointerenter', () => clearTimeout(helpTimer));
      panel.addEventListener('pointerleave', () => leaveHelp(entry));
    }
  }
  document.addEventListener('pointerdown', event => { if (activeHelp && !activeHelp.wrap.contains(event.target) && !activeHelp.panel.contains(event.target)) closeHelp(); });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && activeHelp) {event.preventDefault(); event.stopImmediatePropagation(); closeHelp();} }, true);
  document.addEventListener('close', closeHelp, true);
  window.addEventListener('resize', placeHelp);
  document.addEventListener('scroll', placeHelp, true);
  help();
  new MutationObserver(changes => {
    for (const change of changes) for (const node of change.addedNodes)
      if (node.nodeType === 1 && !node.closest('.context-help-popover')) help(node.parentElement || node);
    for (const [button, entry] of helpEntries) if (!button.isConnected) {
      if (activeHelp === entry) closeHelp();
      entry.panel.remove(); helpEntries.delete(button);
    }
  }).observe(document.body, {childList: true, subtree: true});
})();

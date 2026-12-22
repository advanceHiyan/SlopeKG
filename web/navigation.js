(function () {
  'use strict';
  const feedbackForm = 'https://u1qsgit8o46.feishu.cn/share/base/form/shrcnCyL1jmcMrj8AF1hn1Q6OBg';
  const page = location.pathname.split('/').pop();
  // Old bookmarks may contain task parameters. Never forward them to Feishu.
  if (page === 'feedback.html') {
    document.getElementById('feedbackLink').href = feedbackForm;
    location.replace(feedbackForm);
    return;
  }

  const settingsCurrent = page === 'settings.html' ? ' aria-current="page"' : '';
  const tools = `
      <a class="app-feedback" aria-label="提反馈" href="${feedbackForm}" target="_blank"
         rel="noopener noreferrer" referrerpolicy="no-referrer" title="在新标签页打开飞书反馈表"><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M8 18H6l-3 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4v7a4 4 0 0 1-4 4H8Z"/><path d="M8 9h8m-8 4h5"/></svg>反馈</a>
      <a class="app-settings" href="./settings.html" title="设置" aria-label="设置"${settingsCurrent}><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M10 2h4l.6 2.6 2 .9 2.4-.8 2 3.5-1.8 1.8v4l1.8 1.8-2 3.5-2.4-.8-2 .9L14 22h-4l-.6-2.6-2-.9-2.4.8-2-3.5 1.8-1.8v-4L3 8.2l2-3.5 2.4.8 2-.9Z"/><circle cx="12" cy="12" r="3.4"/></svg></a>`;
  // 目录及首帧恢复在 theme.js 完成。两种页头和设置页共用同一组操作。
  function installThemes(tools) {
    const catalog = window.SlopeKGTheme;
    if (!catalog?.themes.size) return;
    const {key, themes, apply} = catalog;
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'theme-trigger';
    trigger.setAttribute('aria-label', '切换主题');
    trigger.setAttribute('popovertarget', 'theme-picker');
    trigger.innerHTML = '<svg aria-hidden="true" width="21" height="21" viewBox="0 0 24 24"><path d="M12 3a9 9 0 1 0 0 18h1a2 2 0 0 0 1.6-3.2 2 2 0 0 1 1.6-3.2h1.3A3.5 3.5 0 0 0 21 11c0-4.5-4.2-8-9-8Z"/><path stroke-width="2.8" d="M7 13h.01M9 8.5h.01M14 7.5h.01M17 11h.01"/></svg>';
    const picker = document.createElement('div');
    picker.id = 'theme-picker';
    picker.setAttribute('popover', 'auto');
    picker.setAttribute('role', 'group');
    picker.setAttribute('aria-label', '显示主题');
    picker.innerHTML = '<strong>显示主题</strong>';
    tools.prepend(trigger);
    tools.after(picker);
    function position() {
      const rect = trigger.getBoundingClientRect();
      picker.style.top = Math.round(rect.bottom + 6) + 'px';
      picker.style.right = Math.max(8, document.documentElement.clientWidth - rect.right - 48) + 'px';
    }
    picker.addEventListener('beforetoggle', position);
    window.addEventListener('resize', position);
    const settings = document.querySelector('.theme-choices');
    const options = [];
    function sync() {
      const current = document.documentElement.dataset.theme;
      trigger.title = '显示主题 · ' + themes.get(current);
      for (const button of options) button.setAttribute('aria-pressed', String(button.value === current));
    }
    for (const group of [picker, settings]) {
      if (!group) continue;
      for (const [id, name] of themes) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'theme-option';
        button.value = id;
        const sample = document.createElement('span');
        sample.className = 'theme-sample';
        sample.dataset.theme = id;
        sample.setAttribute('aria-hidden', 'true');
        button.append(sample, name);
        button.addEventListener('click', () => {
          apply(id);
          sync();
          const status = document.getElementById('theme-status');
          try {
            localStorage.setItem(key, id);
            if (status) status.textContent = '已保存到当前浏览器。';
          } catch {
            if (status) status.textContent = '浏览器禁用了存储，主题仅在本页生效。';
          }
          if (group === picker) {
            picker.hidePopover();
            trigger.focus({preventScroll:true});
          }
        });
        options.push(button);
        group.append(button);
      }
    }
    sync();
    window.addEventListener('storage', event => {
      if (event.key === key || event.key === null) {
        apply(event.newValue);
        sync();
      }
    });
    window.addEventListener('pageshow', event => {
      if (!event.persisted) return;
      try { apply(localStorage.getItem(key)); sync(); } catch { /* 保留本页选择 */ }
    });
  }

  const fieldTools = document.querySelector('.mast .app-tools');
  if (fieldTools) {
    fieldTools.innerHTML = tools;
    installThemes(fieldTools);
    return;
  }

  const params = new URLSearchParams(location.search);
  const links = [
    ['field.html', '查边坡'],
    ['pdf-ingestion.html', '识别任务'],
    ['slope-library.html', '边坡资料库'],
    ['rules.html', '规则库'],
    ['analysis.html', '专业分析'],
  ];
  const moreLinks = [
    ['overview.html', '项目总览'],
    ['knowledge-graph.html', '知识图谱'],
    ['data-status.html', '数据与接口'],
    ['recognition-debug.html', '识别调试'],
  ];
  // A document title may contain a project or uploaded file name.
  const pageLabels = new Map([...links, ...moreLinks,
    ['slope-review.html', '核对入库'], ['overview.html', '项目总览'], ['settings.html', '设置'],
    ['basic-recognition.html', '基读'], ['document-recognition.html', '整读'],
    ['slopes.html', '边坡档案'],
    ['assets.html', '资料资产'], ['formulas.html', '公式'], ['rule-sources.html', '规则来源'],
    ['inspection-history.html', '巡检记录'], ['monitoring.html', '监测'], ['monitoring-baseline.html', '监测基线'],
  ]);
  const returnPages = new Set([...pageLabels.keys(), 'index.html', 'agent-recognition.html']);
  function localPage(value) {
    if (typeof value !== 'string' || !value.trim()) return '';
    try {
      const u = new URL(value, location.href);
      return returnPages.has(u.pathname.split('/').pop()) && u.origin === location.origin && /^\/web\/[a-z0-9-]+\.html$/.test(u.pathname) ? u.pathname + u.search + u.hash : '';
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
    ['document', 'document-recognition.html', '整读 Document'],
    ['agent', 'pdf-ingestion.html', '智能识别'],
  ];
  const methodLabels = Object.fromEntries(methods.map(([id, , label]) => [id, label]));
  const currentMethod = methods.find(([, file]) => file === page)?.[0];
  // Stored route IDs can still name a source or deletion target, never a new task.
  const archivedMethods = {knowledge:'知联', visual:'视读'};
  function archivedResult(route, run, documentId) {
    if (!run || !route || Object.hasOwn(methodLabels, route)) return '';
    if (!Object.hasOwn(archivedMethods, route) || run==='live' || run.startsWith('open-'))
      return './recognition-debug.html?route=&tab=history';
    const query = new URLSearchParams({route,run,stage:'facts'});
    if (documentId) query.set('document',documentId);
    return './recognition-debug.html?' + query;
  }
  window.SlopeKGNav = { localPage, withReturn, returnTo, methodLabels, currentMethod, archivedMethods, archivedResult };
  const oldBack = document.getElementById('recognitionBack');
  let header = document.querySelector('.site-header');
  if (!header) { header = document.createElement('header'); header.className = 'site-header'; document.body.prepend(header); }
  header.classList.add('app-header');
  const sectionPage = currentMethod ? 'pdf-ingestion.html' : page === 'slope-review.html' ? 'slope-library.html' : page;
  function link([file, title]) {
    const current = page === file ? 'page' : sectionPage === file ? 'location' : '';
    return `<a href="./${file}" ${current ? `class="active" aria-current="${current}"` : ''}>${title}</a>`;
  }
  const chevron = '<svg class="app-chevron" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="m4 6 4 4 4-4"/></svg>';
  const currentLabel = pageLabels.get(page);
  header.innerHTML = `<div class="app-header-inner">
    <a class="app-brand" href="./index.html">SlopeKG<small>边坡资料与规则库</small></a>
    <button type="button" class="app-menu-toggle" aria-controls="appNav" aria-expanded="false"
      aria-label="导航${currentLabel ? '，当前' + currentLabel : ''}">${currentLabel || '导航'}${chevron}</button>
    <nav class="app-nav" id="appNav" aria-label="主导航">${links.map(link).join('')}
      <details class="app-more"><summary>后台管理${chevron}</summary><div>${moreLinks.map(link).join('')}</div></details>
    </nav>
    <nav class="app-tools" aria-label="辅助操作">${tools}</nav></div>`;
  installThemes(header.querySelector('.app-tools'));
  const toggle = header.querySelector('.app-menu-toggle');
  const nav = header.querySelector('.app-nav');
  const more = header.querySelector('.app-more');
  function collapseNav() {
    toggle.setAttribute('aria-expanded', 'false');
    more.open = false;
  }
  toggle.addEventListener('click', () => {
    if (toggle.getAttribute('aria-expanded') === 'true') collapseNav();
    else toggle.setAttribute('aria-expanded', 'true');
  });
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
  }
  function closeOutside(event) {
    if (more.open && !more.contains(event.target)) more.open = false;
    if (toggle.getAttribute('aria-expanded') === 'true' && !toggle.contains(event.target) && !nav.contains(event.target)) collapseNav();
  }
  document.addEventListener('click', closeOutside);
  document.addEventListener('focusin', closeOutside);
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    if (more.open) { more.open = false; more.querySelector('summary').focus(); }
    else if (toggle.getAttribute('aria-expanded') === 'true') { collapseNav(); toggle.focus(); }
  });
  window.matchMedia?.('(max-width: 860px)').addEventListener?.('change', collapseNav);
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

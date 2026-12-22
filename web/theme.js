// 在正文解析前从同源 theme.css 读取皮肤目录并恢复本机选择。导航接管后续交互。
(() => {
  'use strict';
  const key = 'slopekg.theme';
  const themes = new Map();
  const sheet = document.getElementById('site-theme').sheet;
  for (const rule of sheet?.cssRules || []) {
    const name = rule.style?.getPropertyValue('--theme-name').trim();
    const id = name && rule.selectorText.split('[data-theme="')[1]?.split('"')[0];
    if (id) themes.set(id, name);
  }
  function apply(id) {
    const root = document.documentElement;
    root.dataset.theme = themes.has(id) ? id : 'forest';
    const bar = document.querySelector('meta[name="theme-color"]');
    if (bar) bar.content = getComputedStyle(root).getPropertyValue('--panel').trim();
  }
  let saved;
  try { saved = localStorage.getItem(key); } catch { /* 禁用存储时仍可在当前页切换 */ }
  apply(saved);
  window.SlopeKGTheme = {key, themes, apply};
})();

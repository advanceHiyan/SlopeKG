(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const {requestJson} = window.SlopeKGApi;
  const panel = $('amap'), form = $('amapForm'), state = $('amapState');
  const status = $('amapStatus'), clear = $('amapClear'), retry = $('amapRetry');
  let busy = false;

  function showMessage(text, error = false) {
    status.textContent = text;
    status.classList.toggle('error', error);
  }

  async function update(body) {
    if (busy) return;
    busy = true;
    retry.hidden = true;
    for (const input of form.elements) input.disabled = true;
    showMessage(!body ? '正在读取地图配置…' : body.clear ? '正在清除…' : '正在保存…');
    try {
      const {configured, can_edit} = await requestJson('/api/amap/config', body ? {method:'POST', body} : {});
      form.reset();
      form.hidden = !can_edit;
      state.textContent = configured ? '已配置' : '未配置';
      state.classList.toggle('off', !configured);
      clear.hidden = !can_edit || !configured;
      $('amapOpen').hidden = !configured;
      const saved = configured ? '配置已保存，请打开地图验证能否使用。' : body?.clear ? '地图配置已清除。' : '';
      showMessage(saved + (can_edit ? '' : '请在运行服务的本机修改地图配置。'));
    } catch (error) {
      // Do not echo an API response that might contain a submitted credential.
      if (!body) state.textContent = '读取失败';
      retry.hidden = false;
      if (error.status === 403) {
        form.reset();
        form.hidden = true;
        showMessage('请在运行服务的本机修改地图配置。', true);
      } else {
        showMessage(!body ? '无法读取地图配置，请检查本机服务。' :
          '地图配置更新失败，请重新读取后再试。', true);
      }
    } finally {
      busy = false;
      for (const input of form.elements) input.disabled = false;
    }
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    if (busy || form.hidden) return;
    const key = $('amapKey').value.trim(), securityJsCode = $('amapSecurityCode').value.trim();
    if (![key, securityJsCode].every(value => /^[a-zA-Z0-9_-]{8,128}$/.test(value))) {
      showMessage('网页 Key 和安全密钥均需 8 至 128 位，仅可使用字母、数字、下划线和短横线。', true);
    } else if (key === securityJsCode) {
      showMessage('网页 Key 和安全密钥不能相同，请分别从高德控制台复制。', true);
    } else {
      update({key, securityJsCode});
    }
  });
  clear.onclick = () => {
    if (!busy && !form.hidden && !clear.hidden && window.confirm('清除本机高德地图配置？重新配置前无法打开高德底图，边坡资料将保留。')) {
      update({clear:true});
    }
  };
  retry.onclick = () => update();
  function openFromLink() {
    if (location.hash === '#amap') panel.open = true;
  }
  window.addEventListener('hashchange', openFromLink);
  openFromLink();
  update();
})();

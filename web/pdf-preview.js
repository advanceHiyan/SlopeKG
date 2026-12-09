(function () {
  'use strict';
  function url(path) {
    const parts = String(path).split('/');
    if (parts[0] !== 'data' || parts[1] !== 'rawPDF' || parts.length < 3 ||
        parts.some(p => !p || p === '.' || p === '..' || p.includes('\\'))) throw Error('原文路径不在资料目录内');
    return '/' + parts.map(encodeURIComponent).join('/');
  }
  document.addEventListener('click', e => {
    const button = e.target.closest('[data-preview-pdf]'); if (!button) return;
    e.preventDefault();
    const dialog = document.createElement('dialog'); dialog.className = 'record-dialog';
    const form = document.createElement('form'); form.method = 'dialog';
    const close = document.createElement('button'); close.textContent = '关闭预览'; form.append(close); dialog.append(form);
    try {
      const original = url(button.dataset.previewPdf);
      const title = document.createElement('h2'); title.textContent = button.dataset.previewPdf.split('/').pop(); form.prepend(title);
      const toolbar = document.createElement('div'); toolbar.className = 'action-row';
      toolbar.innerHTML = '<button data-prev>上一页</button><label>原页 <input type="number" min="1" value="1" aria-label="原文页码" style="width:70px"></label><span data-pages></span><button data-next>下一页</button>';
      const link = document.createElement('a'); link.href = original; link.target = '_blank'; link.rel = 'noopener'; link.textContent = '打开 PDF'; link.dataset.fullPdf = '';
      toolbar.append(link);
      const status = document.createElement('p'); status.setAttribute('role', 'status');
      const img = document.createElement('img'); img.className = 'pdf-preview-page'; img.alt = 'PDF 原文预览';
      dialog.append(toolbar, status, img);
      let page = 1, total = 1, blobURL = '', controller, revision = 0;
      async function load() {
        const version = ++revision; controller?.abort(); controller = new AbortController();
        status.textContent = '正在读取原页…'; img.hidden = true;
        toolbar.querySelectorAll('button').forEach(b => b.disabled = true);
        try {
          const response = await fetch('/api/recognition/documents/preview?' + new URLSearchParams({source:button.dataset.previewPdf, page}), {signal:controller.signal});
          if (!response.ok) {const data = await response.json(); throw Error(data.error || 'HTTP ' + response.status);}
          const blob = await response.blob(); if (version !== revision) return;
          total = Number(response.headers.get('X-PDF-Pages')) || 1;
          if (blobURL) URL.revokeObjectURL(blobURL); blobURL = URL.createObjectURL(blob); img.src = blobURL; img.hidden = false;
          toolbar.querySelector('input').value = page; toolbar.querySelector('input').max = total;
          toolbar.querySelector('[data-pages]').textContent = '/ ' + total;
          toolbar.querySelector('[data-prev]').disabled = page <= 1; toolbar.querySelector('[data-next]').disabled = page >= total;
          status.textContent = '';
        } catch (error) { if (version === revision && error.name !== 'AbortError') status.textContent = '原页读取失败：' + error.message; }
      }
      toolbar.querySelector('[data-prev]').onclick = () => {page = Math.max(1,page-1);load();};
      toolbar.querySelector('[data-next]').onclick = () => {page = Math.min(total,page+1);load();};
      toolbar.querySelector('input').onchange = e => {page = Math.max(1, Math.min(total, Math.trunc(Number(e.target.value)) || 1));load();};
      dialog.addEventListener('close', () => {revision++;controller?.abort();if(blobURL)URL.revokeObjectURL(blobURL);dialog.remove();});
      load();
    } catch (error) { const p = document.createElement('p'); p.setAttribute('role','alert'); p.textContent = error.message; dialog.append(p); dialog.addEventListener('close', () => dialog.remove()); }
    document.body.append(dialog); dialog.showModal();
  });
})();

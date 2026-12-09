const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { JSDOM, VirtualConsole } = require('jsdom');

// Real page markup and event handlers, with in-memory API responses and no server.
async function recognition(t, paths) {
  const errors = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', error => errors.push(error.message));
  const dom = new JSDOM(readFileSync(path.join(__dirname, '../../web/pdf-ingestion.html'), 'utf8'), {
    url: 'http://slopekg.test/web/pdf-ingestion.html', runScripts: 'outside-only', virtualConsole,
  });
  const { window } = dom;
  window.fetch = async () => ({ok:true,headers:{get:()=> '1'},blob:async()=>new window.Blob(['png'])});
  window.URL.createObjectURL = () => 'blob:preview';
  window.URL.revokeObjectURL = () => {};
  window.SlopeKGApi = {
    escapeHtml: value => String(value).replace(/[&<>"']/g, character => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[character])),
  };
  window.HTMLDialogElement.prototype.showModal = function() { this.setAttribute('open', ''); };
  window.HTMLDialogElement.prototype.close = function() { this.removeAttribute('open'); this.dispatchEvent(new window.Event('close')); };
  window.document.getElementById('files').innerHTML = paths.map(file => '<button data-preview-pdf="' + window.SlopeKGApi.escapeHtml(file) + '">预览</button>').join('');
  const dialog = { get open() { return !!window.document.querySelector('.record-dialog[open]'); }, close() { window.document.querySelector('.record-dialog').close(); } };

  t.after(() => { dom.window.close(); assert.deepEqual(errors, []); });
  window.eval(readFileSync(path.join(__dirname, '../../web/pdf-preview.js'), 'utf8'));
  await new Promise(resolve => setImmediate(resolve));
  return { window, document: window.document, dialog };
}

test('root PDF preview uses the API project-relative path exactly once', async t => {
  const file = 'data/rawPDF/边坡 调查.pdf';
  const { document, dialog } = await recognition(t, [file]);
  document.querySelector('[data-preview-pdf]').click();
  assert.equal(document.querySelector('[data-full-pdf]').getAttribute('href'),
    '/data/rawPDF/%E8%BE%B9%E5%9D%A1%20%E8%B0%83%E6%9F%A5.pdf');
  assert.equal(dialog.open, true);
  dialog.close();
  assert.equal(document.querySelector('[data-full-pdf]'), null);
});

test('nested PDF preview encodes each raw path segment without changing directories', async t => {
  const file = 'data/rawPDF/工程 甲/二级目录/边坡 #1 100% %2e%2e.pdf';
  const { document, dialog } = await recognition(t, [file]);
  document.querySelector('[data-preview-pdf]').click();
  const url = new URL(document.querySelector('[data-full-pdf]').href);
  assert.equal(url.pathname, '/' + file.split('/').map(encodeURIComponent).join('/'));
  assert.equal(decodeURIComponent(url.pathname), '/' + file);
  assert.equal(url.search, '');
  assert.equal(url.hash, '');
  assert.equal(dialog.open, true);
});

test('preview refuses paths outside the raw PDF directory or containing traversal', async t => {
  const invalid = [
    'data/rawPDF-other/边坡.pdf', 'data/边坡.pdf', '/data/rawPDF/边坡.pdf',
    'data/rawPDF/../边坡.pdf', 'data/rawPDF/子目录/../../边坡.pdf',
    'data/rawPDF/子目录\\..\\边坡.pdf', 'data/rawPDF//边坡.pdf', 'data/rawPDF/',
  ];
  const { document, dialog } = await recognition(t, invalid);
  for (const button of document.querySelectorAll('[data-preview-pdf]')) {
    button.click();
    assert.equal(document.querySelector('[data-full-pdf]'), null, button.dataset.previewPdf);
    assert.equal(dialog.open, true, button.dataset.previewPdf);
    assert.match(document.querySelector('.record-dialog [role=alert]').textContent, /资料目录/);
    dialog.close();
  }
});

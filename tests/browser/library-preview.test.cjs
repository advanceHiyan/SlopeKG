const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { JSDOM, VirtualConsole } = require('jsdom');

// Real page markup and event handlers, with in-memory API responses and no server.
async function library(t, paths) {
  const errors = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', error => errors.push(error.message));
  const dom = new JSDOM(readFileSync(path.join(__dirname, '../../web/pdf-library.html'), 'utf8'), {
    url: 'http://slopekg.test/web/pdf-library.html', runScripts: 'outside-only', virtualConsole,
  });
  const { window } = dom;
  const documents = paths.map(file => ({ path: file, name: file.split('/').at(-1), size_bytes: 1024 }));
  window.SlopeKGApi = {
    getJson: async url => {
      if (url === '/api/recognition/documents') return { documents };
      if (url === '/api/agent-recognition/runs') return { runs: [] };
      throw Error(`Unexpected request: ${url}`);
    },
    escapeHtml: value => String(value).replace(/[&<>"']/g, character => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[character])),
  };
  const dialog = window.document.getElementById('libraryPreview');
  dialog.showModal = () => dialog.setAttribute('open', '');
  dialog.close = () => {
    dialog.removeAttribute('open');
    dialog.dispatchEvent(new window.Event('close'));
  };
  t.after(() => { dom.window.close(); assert.deepEqual(errors, []); });
  window.eval(readFileSync(path.join(__dirname, '../../web/library.js'), 'utf8'));
  await new Promise(resolve => setImmediate(resolve));
  return { window, document: window.document, dialog };
}

test('root PDF preview uses the API project-relative path exactly once', async t => {
  const file = 'data/rawPDF/边坡 调查.pdf';
  const { document, dialog } = await library(t, [file]);
  document.querySelector('[data-preview]').click();
  assert.equal(document.getElementById('libraryPdf').getAttribute('src'),
    '/data/rawPDF/%E8%BE%B9%E5%9D%A1%20%E8%B0%83%E6%9F%A5.pdf');
  assert.equal(document.getElementById('libraryPreviewTitle').textContent, file);
  assert.equal(dialog.open, true);
  dialog.close();
  assert.equal(document.getElementById('libraryPdf').getAttribute('src'), 'about:blank');
});

test('nested PDF preview encodes each raw path segment without changing directories', async t => {
  const file = 'data/rawPDF/工程 甲/二级目录/边坡 #1 100% %2e%2e.pdf';
  const { document, dialog } = await library(t, [file]);
  document.querySelector('[data-preview]').click();
  const url = new URL(document.getElementById('libraryPdf').src);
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
  const { document, dialog } = await library(t, invalid);
  for (const button of document.querySelectorAll('[data-preview]')) {
    button.click();
    assert.equal(document.getElementById('libraryPdf').getAttribute('src'), null, button.dataset.preview);
    assert.equal(dialog.open, false, button.dataset.preview);
    assert.match(document.getElementById('libraryStatus').textContent, /原文预览失败.*资料目录/);
  }
});

test('search and selection preserve project-relative paths before and after preview', async t => {
  const file = 'data/rawPDF/工程 甲/调查.pdf';
  const { window, document } = await library(t, [file, 'data/rawPDF/other.pdf']);
  document.querySelector('[data-file]').click();
  assert.equal(document.getElementById('identifySelected').disabled, false);
  const search = document.getElementById('librarySearch');
  search.value = '工程 甲';
  search.dispatchEvent(new window.Event('input'));
  assert.equal(document.querySelectorAll('[data-preview]').length, 1);
  document.querySelector('[data-preview]').click();
  assert.equal(document.querySelector('[data-file]').dataset.file, file);
  assert.equal(document.querySelector('[data-file]').checked, true);
});

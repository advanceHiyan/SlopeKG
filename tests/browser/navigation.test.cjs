const assert = require('node:assert/strict');
const {test} = require('node:test');
const {readFileSync, readdirSync} = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const web = path.resolve(__dirname, '../../web');
const read = file => readFileSync(path.join(web, file), 'utf8');
const script = read('navigation.js');
function render(t, file, media) {
  const {window} = new JSDOM('<title>私人资料</title><header class="site-header"></header><main><button>正文</button></main>', {
    url: 'http://slopekg.test/web/' + file + '?doc=secret&return_to=%2Fweb%2Frules.html%3Ftoken%3D123#private',
    runScripts: 'outside-only',
  });
  t.after(() => window.close());
  if (media) window.matchMedia = () => media;
  window.eval(script);
  return window.document;
}

test('primary links stay one click from the menu and separate from feedback and settings', t => {
  const doc = render(t, 'pdf-ingestion.html');
  assert.deepEqual([...doc.querySelectorAll('.app-nav > a, .app-more > summary')].map(a => a.textContent),
    ['查边坡', '识别任务', '边坡资料库', '专业研判', '规则库', '后台管理']);
  assert.equal(doc.querySelector('.app-nav > [aria-current=page]').getAttribute('href'), './pdf-ingestion.html');
  assert.equal(doc.querySelectorAll('.app-header .app-tools > a').length, 2);
  const tools = doc.querySelector('.app-header-inner > .app-tools');
  assert.equal(tools.querySelector('.app-feedback[aria-label="提反馈"]').textContent, '反馈');
  assert.ok(tools.querySelector('.app-settings[aria-label="设置"][title="设置"] svg[aria-hidden=true]'));
  assert.equal(doc.querySelector('.context-back').getAttribute('href'), '/web/rules.html?token=123');
  const settings = render(t, 'settings.html');
  assert.equal(settings.querySelector('.app-tools [aria-current=page]').getAttribute('href'), './settings.html');
});

test('compact menu reports the current page, restores keyboard focus and closes on leaving', t => {
  const media = new EventTarget();
  const doc = render(t, 'library-batch.html', media);
  const btn = doc.querySelector('.app-menu-toggle');
  const nav = doc.getElementById(btn.getAttribute('aria-controls'));
  const more = nav.querySelector('details');
  const escape = () => doc.dispatchEvent(new doc.defaultView.KeyboardEvent('keydown', {key:'Escape'}));
  assert.equal(btn.textContent, '批量核对');
  assert.equal(btn.getAttribute('aria-expanded'), 'false');
  btn.click();
  assert.equal(btn.getAttribute('aria-expanded'), 'true');
  assert.equal(nav.querySelector('[aria-current=location]').textContent, '边坡资料库');
  more.querySelector('summary').click();
  more.querySelector('a').focus();
  escape();
  assert.equal(more.open, false);
  assert.equal(doc.activeElement, more.querySelector('summary'));
  assert.equal(btn.getAttribute('aria-expanded'), 'true');
  escape();
  assert.equal(btn.getAttribute('aria-expanded'), 'false');
  assert.equal(doc.activeElement, btn);
  for (const leave of [() => doc.querySelector('main').click(), () => doc.querySelector('.app-feedback').focus(),
                       () => media.dispatchEvent(new Event('change'))]) {
    btn.click();
    more.open = true;
    leave();
    assert.equal(btn.getAttribute('aria-expanded'), 'false');
    assert.equal(more.open, false);
  }
  const other = render(t, 'document-recognition.html');
  assert.equal(other.querySelector('.app-menu-toggle').textContent, '整读');
  assert.equal(other.querySelector('.app-nav [aria-current=location]').textContent, '识别任务');
});

test('compact navigation uses known labels and never exposes an unknown file name', t => {
  const pages = readdirSync(web).filter(name => name.endsWith('.html') &&
    !['feedback.html', 'field.html'].includes(name) && read(name).includes('src="./navigation.js'));
  assert.ok(pages.includes('slope-library.html'));
  for (const name of [...pages, 'secret-filename.html']) {
    const label = render(t, name).querySelector('.app-menu-toggle').textContent;
    assert.equal(label === '导航', name === 'secret-filename.html', name);
  }
});

test('return links accept local legacy routes but exclude links redirected outside the app', t => {
  const doc = render(t, 'agent-recognition.html');
  const {localPage} = doc.defaultView.SlopeKGNav;
  for (const path of ['/web/agent-recognition.html?job=1', '/web/index.html', '/web/field.html#lookup']) {
    assert.equal(localPage(path), path);
  }
  for (const path of ['https://other.test/web/field.html', '/private/web/field.html', '/web/unknown.html',
                      '/web/feedback.html?from=field', doc.querySelector('.app-feedback').href]) {
    assert.equal(localPage(path), '');
  }
});

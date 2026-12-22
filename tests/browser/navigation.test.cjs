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
    ['查边坡', '识别任务', '边坡资料库', '规则库', '专业分析', '后台管理']);
  assert.equal(render(t,'analysis.html').querySelector('.app-nav > [aria-current=page]').textContent,'专业分析');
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
  const doc = render(t, 'slope-review.html', media);
  const btn = doc.querySelector('.app-menu-toggle');
  const nav = doc.getElementById(btn.getAttribute('aria-controls'));
  const more = nav.querySelector('details');
  const escape = () => doc.dispatchEvent(new doc.defaultView.KeyboardEvent('keydown', {key:'Escape'}));
  assert.equal(btn.textContent, '核对入库');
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

test('review return links preserve the slope, run, source and active tab without accepting external destinations',t=>{
  const doc=render(t,'slope-library.html');
  const nav=doc.defaultView.SlopeKGNav;
  const review='/web/slope-review.html?route=agent&run=run-2&slope_id=slope9';
  const previous='/web/slope-library.html?snapshot_id=doc-3&case=site4#identity';
  const url=new URL(nav.withReturn(review,previous),doc.location.origin);
  assert.equal(url.pathname,'/web/slope-review.html');
  assert.equal(url.searchParams.get('slope_id'),'slope9');
  assert.equal(url.searchParams.get('run'),'run-2');
  assert.equal(url.searchParams.get('return_to'),previous);
  assert.equal(nav.localPage(review),review);
  assert.equal(nav.localPage('https://other.example'+review),'');
});

test('old archive bookmarks retain the validated return path and never invoke a second store',async ()=>{
  const location=new URL('https://local.test/web/slopes.html?slope_id=s1#attributes');
  let result;
  location.replace=url=>{result=new URL(url);};
  const back='/web/field.html?slope_id=s1';
  await require('node:vm').runInNewContext(read('portal.js'),{
    window:{SlopeKGNav:{returnTo:back}},document:{body:{dataset:{page:'slopes'}}},location,URL,URLSearchParams,
  });
  assert.equal(result.pathname,'/web/slope-library.html');
  assert.equal(result.searchParams.get('slope_id'),'s1');
  assert.equal(result.searchParams.get('return_to'),back);
  assert.equal(result.hash,'#attributes');
});

test('the home page opens field lookup even with extra URL parameters or a section',()=>{
  for (const suffix of ['', '?q=G347', '?map=1&slope_id=s1#attributes', '?old=1']) {
    const location=new URL('https://local.test/web/index.html'+suffix);
    let result;
    location.replace=url=>{result=new URL(url,location);};
    require('node:vm').runInNewContext(read('index.html').match(/<script>([\s\S]*?)<\/script>/)[1],{location,URLSearchParams});
    assert.equal(result.pathname,'/web/field.html');
    assert.equal(result.search+result.hash,suffix);
  }
});

const assert = require('node:assert/strict');
const {readFileSync, readdirSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');
const {JSDOM} = require('jsdom');

const web = join(__dirname, '../../web');
const read = name => readFileSync(join(web, name), 'utf8');
const navigation = read('navigation.js');
const form = 'https://u1qsgit8o46.feishu.cn/share/base/form/shrcnCyL1jmcMrj8AF1hn1Q6OBg';
const query = '?from=field&run_id=private&slope_id=secret&return_to=https://other.test/#evidence';
const pages = readdirSync(web).filter(name => name.endsWith('.html') && !name.endsWith('.template.html') &&
  !['feedback.html', 'index.html', 'agent-recognition.html'].includes(name));

for (const origin of ['http://127.0.0.1:8765', 'https://slopekg.test']) {
  test('home and each workbench open the same Feishu form without forwarding context from ' + origin, () => {
    assert.ok(pages.includes('field.html') && pages.includes('pdf-ingestion.html'));
    for (const name of pages) {
      const url = origin + '/web/' + name + query;
      const {window} = new JSDOM(read(name), {url, runScripts:'outside-only'});
      try {
        const doc = window.document;
        assert.equal(doc.querySelectorAll('script[src^="./navigation.js"]').length, 1, name);
        doc.title = '私人资料.pdf';
        window.eval(navigation);
        const links = doc.querySelectorAll('.app-tools a.app-feedback');
        assert.equal(links.length, 1, name);
        const [link] = links;
        assert.equal(link.getAttribute('href'), form, name);
        assert.equal(link.target, '_blank', name);
        assert.equal(link.rel, 'noopener noreferrer', name);
        assert.equal(link.getAttribute('referrerpolicy'), 'no-referrer', name);
        assert.match(link.title, /飞书/, name);
        assert.equal(window.location.href, url);
      } finally { window.close(); }
    }
  });

  test('legacy feedback bookmark replaces itself with the fixed form from ' + origin, t => {
    const url = origin + '/web/feedback.html' + query;
    const {window} = new JSDOM(read('feedback.html'), {url});
    t.after(() => window.close());
    const {document} = window;
    assert.equal(document.querySelector('meta[name=referrer]').content, 'no-referrer');
    assert.equal(document.querySelector('form, input, textarea'), null);
    assert.equal(document.scripts.length, 1);
    assert.equal(new URL(document.scripts[0].src).pathname, '/web/navigation.js');
    // JSDOM does not perform cross-origin navigations. Capture the exact replacement target.
    const targets = [];
    const location = new URL(url);
    location.replace = target => targets.push(target);
    runInNewContext(navigation, {location, document, URLSearchParams});
    assert.deepEqual(targets, [form]);
    const link = document.querySelector('a');
    assert.equal(link.href, form);
    assert.equal(link.rel, 'noopener noreferrer');
    assert.equal(link.getAttribute('referrerpolicy'), 'no-referrer');
  });
}

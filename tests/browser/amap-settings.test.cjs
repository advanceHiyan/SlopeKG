const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');
const read = file => readFileSync(path.resolve(__dirname, '../../web', file), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
const configured = {configured:true, can_edit:true, key:'existing-web-key'};

async function page(t, handler, hash = '#amap') {
  const dom = new JSDOM(read('settings.html'), {
    url:'http://localhost/web/settings.html' + hash, runScripts:'outside-only'
  });
  const w = dom.window;
  t.after(() => w.close());
  w.eval(read('api.js'));
  w.fetch = async (url, options) => {
    if (url === '/api/settings/models') return {ok:true, json:async () => ({tasks:[], models:[]})};
    assert.equal(url, '/api/amap/config');
    const payload = await handler(options.method, options.body && JSON.parse(options.body));
    return {ok:true, json:async () => payload};
  };
  w.eval(read('settings.js'));
  w.eval(read('amap-settings.js'));
  await tick();
  return {w, $:id => w.document.getElementById(id)};
}

test('map deep link, save and confirmed clear stay separate from model settings', async t => {
  const calls = [];
  const {w, $} = await page(t, (method, body) => {
    calls.push([method, body]);
    return body && !body.clear ? configured : {configured:false, can_edit:true, key:''};
  });
  assert.ok($('amap').open);
  assert.ok($('amapOpen').hidden);
  assert.equal($('amapSecurityCode').type, 'password');
  $('amapKey').value = ' web-key-1 ';
  $('amapSecurityCode').value = 'web-key-1';
  $('amapSave').click();
  assert.match($('amapStatus').textContent, /不能相同/);
  $('amapSecurityCode').value = ' sample-secret ';
  $('amapSave').click();
  $('amapSave').click();
  await tick();
  assert.deepEqual(calls, [['GET', undefined], ['POST', {key:'web-key-1', securityJsCode:'sample-secret'}]]);
  assert.equal($('amapKey').value + $('amapSecurityCode').value, '');
  assert.match($('amapStatus').textContent, /打开地图验证/);
  assert.equal($('amapOpen').hidden, false);
  assert.equal($('amapOpen').getAttribute('href'), './field.html?map=1');
  w.confirm = () => false;
  $('amapClear').click();
  assert.equal(calls.length, 2);
  w.confirm = () => true;
  $('amapClear').click();
  await tick();
  assert.deepEqual(calls[2], ['POST', {clear:true}]);
  assert.ok($('amapOpen').hidden && $('amapClear').hidden);
  assert.equal($('status').textContent, '');
});

test('read-only map settings never display credentials or allow updates', async t => {
  const calls = [];
  const {w, $} = await page(t, method => {
    calls.push(method);
    return {...configured, can_edit:false};
  }, '');
  assert.equal($('amap').open, false);
  assert.ok($('amapForm').hidden);
  assert.equal($('amapKey').value, '');
  assert.doesNotMatch($('amap').textContent, /existing-web-key/);
  assert.equal($('amapOpen').hidden, false);
  $('amapForm').dispatchEvent(new w.Event('submit', {cancelable:true}));
  assert.deepEqual(calls, ['GET']);
});

test('map failures allow retry without exposing an error payload', async t => {
  let attempts = 0;
  const {$} = await page(t, method => {
    if (++attempts === 1 || method === 'POST') throw Error('private-test-value');
    return configured;
  });
  assert.ok($('amapForm').hidden);
  assert.equal($('amapRetry').hidden, false);
  $('amapRetry').click();
  await tick();
  assert.equal($('amapForm').hidden, false);
  $('amapKey').value = 'new-test-key';
  $('amapSecurityCode').value = 'private-test-value';
  $('amapSave').click();
  await tick();
  assert.match($('amapStatus').textContent, /更新失败/);
  assert.doesNotMatch($('amap').textContent, /private-test-value/);
  assert.equal($('amapSave').disabled, false);
});

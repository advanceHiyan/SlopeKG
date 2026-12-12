const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { setTimeout: pause } = require('node:timers/promises');
const { JSDOM, VirtualConsole } = require('jsdom');

const read = name => readFileSync(join(__dirname, '../../web', name), 'utf8');
const source = { path:'data/rawPDF/a.pdf', standard:'来源甲', pages:[3], quote:'条款甲', status:'current' };
const rule = { id:'A', title:'甲表', kind:'qualitative', branch:'macro', output_kind:'observation',
  mode:'context', revision:1, condition_text:'测试', source_status:'current', sources:[source, {...source, standard:'来源乙'}] };
const second = { ...rule, id:'B', title:'乙表', parameter_error:'分档不完整', kind:'deterministic', mode:'trial' };

async function open(t) {
  const errors = [], requests = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', e => errors.push(e.message));
  const {window} = new JSDOM(read('rules.html'), {runScripts:'outside-only', virtualConsole:vc,
    url:'http://local.test/web/rules.html?slope_id=s&hybrid_case=c&rule_id=A'});
  t.after(() => { window.close(); assert.deepEqual(errors, []); });
  window.HTMLElement.prototype.scrollIntoView = () => {};
  let committed = false;
  window.fetch = async (url, options={}) => {
    const target = new URL(url, window.location.href);
    requests.push({ path:target.pathname, method:options.method || 'GET' });
    if (committed) return { ok:false, status:503, json:async () => ({error:'后续网络中断'}) };
    const data = { entries:{entries:[rule,second]}, methods:{methods:[]},
      entry:target.searchParams.get('id') === 'B' ? second : rule };
    if (options.method === 'POST') {
      committed = true;
      const body = JSON.parse(options.body);
      return {ok:true, json:async () => ({...rule,...body.entry,id:'C',revision:1})};
    }
    return {ok:true, json:async () => data[target.pathname.split('/').at(-1)]};
  };
  for (const file of ['api.js', 'rule-reading.js', 'assessment-rules.js']) window.eval(read(file));
  const find = selector => window.document.querySelector(selector);
  const set = (selector, value) => {
    const el = find(selector);
    el.value = value;
    el.dispatchEvent(new window.Event('input', {bubbles:true}));
    el.dispatchEvent(new window.Event('change', {bubbles:true}));
  };
  const click = async selector => { find(selector).click(); await pause(0); };
  await pause(0);
  return {find,set,click,requests,window};
}

test('a committed registration uses its receipt even if all subsequent network calls fail', async t => {
  const {find,set,click,requests,window} = await open(t);
  await click('[data-action=new]');
  set('#arSearch','甲表');
  for (const [key,value] of Object.entries({title:'丙表',source_path:source.path,source_pages:'3',
      source_quote:'测试条款',actor:'维护员',reason:'核对资料'})) set('#arForm [name='+key+']',value);
  await click('#arForm [type=submit]');
  assert.equal(requests.filter(r=>r.method==='POST').length,1);
  assert.equal(requests.at(-1).method,'POST');
  assert.equal(find('#arForm'),null);
  assert.match(find('#arNotice').textContent,/已保存第 1 版/);
  assert.match(find('#arDetail h2').textContent,/丙表/);
  assert.ok(find('#arList [data-id=C]'));
  assert.equal(new URL(window.location.href).searchParams.get('rule_id'),'C');
});

test('switch requires explicit discard and filtering never discards ongoing edits', async t => {
  const {find,set,click} = await open(t);
  await click('[data-action=edit]');
  set('[name=title]','甲表修订');
  set('#arSearch','乙表');
  await click('[data-id=B]');
  assert.match(find('#arNotice').textContent,/未保存/);
  await click('#arNotice button');
  assert.equal(find('[name=title]').value,'甲表修订');
  await click('[data-id=B]');
  await click('#arNotice button:last-child');
  assert.equal(find('#arForm'), null);
  assert.match(find('#arDetail h2').textContent,/乙表/);
  assert.match(find('#arDetail').textContent,/分档不完整/);
  assert.equal(find('#arDetail a[href*="method="]'),null);
});

test('filtering clears unmatched detail and keeps the assessment return path', async t => {
  const {find,set,window} = await open(t);
  set('#arSearch','乙表');
  assert.doesNotMatch(find('#arDetail').textContent,/甲表/);
  assert.match(find('#arCount').textContent,/当前显示 1 项/);
  const query = new URL(window.location.href).searchParams;
  assert.equal(query.has('rule_id'),false);
  assert.equal(query.get('slope_id'),'s');
  assert.equal(query.get('hybrid_case'),'c');
});

test('changing a source never silently discards the edited excerpt', async t => {
  const {find,set,click} = await open(t);
  await click('[data-action=source]');
  set('[name=source_index]','1');
  assert.equal(find('[name=source_standard]').value,'来源乙');
  set('[name=source_quote]','刚核对的摘录');
  set('[name=source_index]','0');
  assert.equal(find('[name=source_index]').value,'1');
  assert.equal(find('[name=source_quote]').value,'刚核对的摘录');
  assert.match(find('#arNotice').textContent,/当前来源有未保存/);
});

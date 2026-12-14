const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { setTimeout: wait } = require('node:timers/promises');
const { JSDOM, VirtualConsole } = require('jsdom');

const read = name => readFileSync(join(__dirname, '../../web', name), 'utf8');
const band = {lower: 25, upper: 40, lower_inclusive: true, upper_inclusive: true, score: 25, label: '25～40'};
const angle = {id: 'angle10', revision: 2, method_id: 'interval_score', title: '附表十坡度分项', kind: 'deterministic',
  mode: 'trial', executable: true, source_status: 'current', method_parameters: {unit: 'deg', bands: [band]}, sources: []};
const rule = {id: 'r1', revision: 1, mode: 'context', kind: 'qualitative', title: '核对迹象', source_status: 'current'};
const suggestions = {evidence_ids: ['e1', 'e2', 'other'], rule_ids: ['r1','r2'], reasons: ['同一部位'], gaps: ['工况待核对']};
const evidence = {evidence_id: 'e1', field: '迹象', admissible: true, quote: '记录', scope_hint: '坡脚 <img src=x>'};

async function until(check) {
  for (let i=0; i<100; i++) { if (check()) return; await wait(8); }
  assert.fail('页面未出现预期状态');
}

function page(t, path, {custom = () => undefined, draft} = {}) {
  const isRules = path.startsWith('rules.html');
  const requests = [], errors = [], vc = new VirtualConsole();
  vc.on('jsdomError', e => errors.push(e.message));
  const {window} = new JSDOM(read(isRules ? 'rules.html' : 'slope-assessment.html'),
    {runScripts: 'outside-only', url:'http://demo.test/web/' + path, virtualConsole: vc});
  t.after(() => { window.close(); assert.deepEqual(errors, []); });
  window.HTMLElement.prototype.scrollIntoView = () => {};
  if (draft) window.sessionStorage.setItem('slopekg.assessment.draft.v2:s:new', JSON.stringify(draft));
  window.fetch = async (url, options = {}) => {
    const target = new URL(url,window.location.href);
    const op = target.pathname.split('/').at(-1);
    const req = {op, query:Object.fromEntries(target.searchParams), body:options.body && JSON.parse(options.body)};
    requests.push(req);
    const defaults = {
      entry:angle, entries:{entries:[angle, rule, {...rule,id:'r2',source_status:'unavailable'}]},
      methods:{methods:[{id:'interval_score',title:'分项计算'}]},
      'slope-library':{slopes:[{id:'s',name:'测试边坡'},{id:'t',name:'其他边坡'}]},
      'hybrid-history':{cases:[]},
      'library-sources':{slope:{id:req.query.slope_id}, evidence:[evidence, {...evidence, evidence_id:'e2',admissible:false},
        {...evidence,evidence_id:'e3'}], suggestions, selection_version:'v1'}
    };
    const data = await custom(req) ?? defaults[op];
    if (data === undefined) throw Error('未预期的请求 ' + op);
    return {ok: !data.error, status: data.error ? 409 : 200, json: async () => structuredClone(data)};
  };
  for (const name of ['api.js', 'rule-reading.js','evidence-scope.js',isRules ? 'assessment-rules.js' : 'assessment-hybrid.js']) window.eval(read(name));
  const find = selector => window.document.querySelector(selector);
  const set = (selector,value) => {
    const input = find(selector);
    if (input.type === 'checkbox') input.checked=value; else input.value=value;
    input.dispatchEvent(new window.Event('change',{bubbles:true}));
  };
  return {find,set,requests,window};
}

const path = 'slope-assessment.html?rule_id=angle10&revision=2&method=interval_score';
const score = {rule_id:'angle10', rule_revision:2, method_id:'interval_score', status:'ok',value:25,unit:'score',
  intermediates:{input_unit:'deg',x:32,matches:[{label:'25～40',score:25}]}};

test('快捷列表仅含可试算规则，筛选不丢失新增草稿', async t => {
  const {find,set,window} = page(t,'rules.html');
  await until(() => find('.ha-trial-index'));
  assert.equal(find('.ha-trial-index').querySelectorAll('button').length,1);
  find('[data-action=new]').click();
  await until(() => find('#arForm'));
  set('[name=title]', '未保存的名称');
  find('#arSearch').value='分项';
  find('#arSearch').dispatchEvent(new window.Event('input',{bubbles:true}));
  assert.equal(find('[name=title]').value,'未保存的名称');
  await wait(0);
  find('[data-action=cancel]').click();
  await until(() => find('.ha-trial-index'));
  assert.equal(find('#arForm'),null);
});

test('从规则库跳转，保留版本及返回边坡，仅传试算值，展示分档与重叠', async t => {
  const rules = page(t,'rules.html?rule_id=angle10&slope_id=s');
  await until(() => rules.find('#arDetail a[href*="method="]'));
  const target = new URL(rules.find('#arDetail a[href*="method="]').href);
  assert.deepEqual(Object.fromEntries(target.searchParams),{method:'interval_score',rule_id:'angle10',revision:'2',slope_id:'s'});
  const ui = page(t,'slope-assessment.html'+target.search,{custom: r => {
    if (r.op !== 'calculate') return;
    return r.body.inputs.x === 32 ? score : {...score, status:'unresolved_rule',value:null,
      intermediates:{input_unit:'deg',x:40,matches:[{label:'25～40',score:25},{label:'40～50',score:55}]}};
  }});
  const {find,set,requests} = ui;
  await until(() => find('[data-input=x]'));
  assert.equal(find('#haTrialInputs').querySelectorAll('input').length,1);
  assert.equal(find('#haTrialInputs textarea, #haTrialInputs pre, #haCreateForm'),null);
  assert.match(find('#haTrialInputs table').textContent,/25° ≤ 坡度 ≤ 40°/);
  assert.match(find('#haStandalone a').href,/rules.html\?rule_id=angle10&slope_id=s/);
  set('[data-input=x]',91); find('[data-action=trial]').click();
  await until(() => find('#haNotice').textContent.includes('90°'));
  assert.equal(requests.filter(r=>r.body).length,0);
  set('[data-input=x]',32); find('[data-action=trial]').click();
  await until(() => find('#haTrialResult strong'));
  assert.match(find('#haTrialResult').textContent,/25 分/);
  assert.deepEqual(requests.at(-1).body,{method_id:'interval_score',rule_id:'angle10',rule_revision:2,inputs:{x:32}});
  set('[data-input=x]',40);
  assert.equal(find('#haTrialResult').textContent,'');
  find('[data-action=trial]').click();
  await until(() => find('#haTrialResult .ha-warning'));
  assert.match(find('#haTrialResult').textContent,/重叠边界.*25 分.*55 分/);
  assert.equal(find('#haTrialResult pre'),null);
  assert.ok(requests.every(r=>['entry','calculate','methods'].includes(r.op)));
});

test('版本缺失、重复、过期、方法不匹配或原件异常时禁止降级试算', async t => {
  for (const [query,changes] of [[path.replace('&revision=2',''),{}],[path+'&revision=2',{}],[path,{revision:3}],
    [path,{method_id:'other'}],[path,{source_status:'unavailable'}],[path,{executable:false}]]) {
    const {find,requests} = page(t,query,{custom:r=>r.op==='entry'?{...angle,...changes}:undefined});
    await until(()=>find('#haNotice.ha-error'));
    assert.equal(find('[data-action=trial]'),null);
    assert.ok(requests.every(r=>!r.body));
  }
});

test('过期回执或错误版本均不能展示为试算结果', async t => {
  let finish, first = true;
  const {find,set} = page(t,path,{custom:r=>{
    if (r.op !== 'calculate') return;
    if (first) { first=false; return new Promise(resolve=>{finish=resolve;}); }
    return {...score,rule_revision:1};
  }});
  await until(()=>find('[data-input=x]'));
  set('[data-input=x]',32); find('[data-action=trial]').click();
  await until(()=>finish);
  set('[data-input=x]',33); finish(score);
  await until(()=>!find('[data-action=trial]').disabled);
  assert.equal(find('#haTrialResult').textContent,'');
  find('[data-action=trial]').click();
  await until(()=>find('#haNotice.ha-error'));
  assert.match(find('#haNotice').textContent,/版本不符/);
  assert.equal(find('#haTrialResult').textContent,'');
});

test('专家页按当前边坡预选可用建议，允许撤销，核对状态不得自动确认', async t => {
  const {find,set,requests,window} = page(t,'slope-assessment.html?slope_id=s&suggest=1');
  await until(()=>find('.ha-suggestions') && !find('#haSlope').disabled);
  assert.equal(find('[value=e1]').checked,true);
  assert.equal(find('[value=e2]').checked,false);
  assert.equal(find('[value=r1]').checked,true);
  assert.equal(find('[value=r2]').checked,false);
  assert.equal(find('[name=reviewed]').checked,false);
  assert.match(find('.ha-scope-hint').textContent,/坡脚/);
  assert.equal(find('.ha-scope-hint img'),null);
  assert.match(find('.ha-suggestions').textContent,/工况待核对/);
  assert.equal(window.sessionStorage.length,0);
  set('[value=e3]',true); set('[name=reviewed]',true);
  find('[data-choice=clear]').click();
  assert.equal(find('[value=e1]').checked,false);
  assert.equal(find('[value=e3]').checked,true);
  assert.equal(find('[name=reviewed]').checked,false);
  find('[data-choice=select]').click();
  assert.equal(find('[value=e1]').checked,true);
  set('#haSlope','t');
  await until(()=>find('[data-slope-id=t]'));
  assert.ok(find('.ha-guided'));
  assert.ok(find('.ha-suggestions'));
  assert.equal(find('[name=haEvidence]:checked')?.value,'e1');
  assert.equal(find('[name=haRule]:checked')?.value,'r1');
  assert.ok(requests.every(r=>!r.body));
});

test('保留已有草稿，建议不覆盖手动选择和说明', async t => {
  const draft = {fields:{reason:'现场复核'},evidence:['e3'],rules:[],version:'v1'};
  const {find,requests} = page(t,'slope-assessment.html?slope_id=s&suggest=1',{draft});
  await until(()=>find('.ha-suggestions'));
  assert.match(find('.ha-suggestions').textContent,/保留你的草稿/);
  assert.equal(find('[value=e1]').checked,false);
  assert.equal(find('[value=e3]').checked,true);
  assert.equal(find('[value=r1]').checked,false);
  assert.equal(find('[name=reason]').value,'现场复核');
  assert.ok(requests.every(r=>!r.body));
});

test('长列表的三步核对可直达建议、反证与待核对项，切换不丢手动选择或草稿', async t => {
  const rows = Array.from({length:31},(_,i)=>({...evidence, evidence_id:'ev'+i,
    admissible:i!==0, quote:i===1?'现场有相反记录':('记录'+i)}));
  const rules = Array.from({length:23},(_,i)=>({...rule,id:'r'+i,title:'判据'+i}));
  const {find,set,window,requests} = page(t,'slope-assessment.html?slope_id=s&suggest=1',{custom:r=>{
    if (r.op==='entries') return {entries:rules};
    if (r.op==='library-sources') return {slope:{id:'s',name:'测试坡'},evidence:rows,
      selection_version:'v1',suggestions:{...suggestions,evidence_ids:['ev30'],rule_ids:['r22']}};
  }});
  const shown = id => window.document.querySelectorAll(id+' > article:not([hidden])').length;
  await until(()=>find('.ha-guided') && !find('#haSlope').disabled);
  assert.doesNotMatch(find('#hybridAssessment').textContent,/实时监测接入/);
  assert.equal(find('#haEvidenceStep').hidden,false);
  assert.equal(find('#haRuleStep').hidden,true);
  assert.equal(find('#haScopeStep').hidden,true);
  assert.equal(find('.ha-selection-footer').hidden,true);
  assert.equal(shown('#haEvidenceList'),1);
  assert.equal(find('#haEvidenceList article:not([hidden]) details').open,true);
  assert.match(find('[data-count=evidence]').textContent,/1\/31/);
  assert.match(find('[data-count=rules]').textContent,/1\/23/);
  const search = find('#haEvidenceSearch');
  search.value='相反记录';
  search.dispatchEvent(new window.Event('input',{bubbles:true}));
  assert.equal(shown('#haEvidenceList'),1);
  assert.equal(find('[value=ev1]').closest('article').hidden,false);
  assert.equal(find('[value=ev30]').checked,true);
  find('[data-view=blocked]').click();
  assert.equal(shown('#haEvidenceList'),1);
  assert.equal(find('[value=ev0]').closest('article').hidden,false);
  assert.equal(find('[value=ev0]').disabled,true);
  find('[data-view=other]').click();
  assert.equal(shown('#haEvidenceList'),29);
  assert.equal(find('[value=ev1]').closest('article').hidden,false);
  set('[value=ev1]',true);
  find('[data-view=all]').click();
  assert.equal(shown('#haEvidenceList'),31);
  find('[data-view=review]').click();
  assert.equal(shown('#haEvidenceList'),2);
  find('.ha-review-next button:last-child').click();
  assert.equal(find('#haRuleStep').hidden,false);
  assert.equal(find('#haEvidenceStep').hidden,true);
  assert.equal(shown('#haRuleList'),1);
  find('#haRuleStep [data-view=all]').click();
  assert.equal(shown('#haRuleList'),23);
  set('[value=r17]',true);
  find('[data-step="2"]').click();
  assert.equal(find('.ha-selection-footer').hidden,false);
  assert.equal(find('#haScopeStep').hidden,false);
  assert.match(find('.ha-review-summary').textContent,/2 条证据 · 2 条规则/);
  assert.match(find('.ha-review-summary').textContent,/现场有相反记录/);
  assert.equal(find('[name=reviewed]').checked,false);
  set('[name=actor]','测试核对人');
  set('[name=reason]','测试说明');
  find('[data-step="0"]').click();
  assert.equal(find('[value=ev1]').checked,true);
  assert.equal(find('[value=r17]').checked,true);
  find('[data-step="2"]').click();
  assert.equal(find('[name=actor]').value,'测试核对人');
  assert.equal(find('[name=reason]').value,'测试说明');
  assert.equal(requests.some(r=>r.body),false);
});

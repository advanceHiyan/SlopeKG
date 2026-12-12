const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {setImmediate: tick} = require('node:timers/promises');
const {JSDOM} = require('jsdom');

const read = file => readFileSync(join(__dirname, '../../web', file), 'utf8');
const historical = {
  case:{case_id:'old', target_ref:'原试点滑坡', scope:{time:{raw:'当时的调查资料'}}, resolution_version:1},
  facts:[], contexts:[], reviews:[],
  results:[{is_current:true, resolved_variables:{}, table17_result:{grade:'危险性中等'},
    partials:{stability_axes:[], professional_context_task:{execution_status:'not_run'}},
    minimal_missing:[], conflicts:[], trace_derivation_ids:[]}]
};

async function open(t, targets, hash=''){
  const {window} = new JSDOM(read('risk.html'), {
    runScripts:'outside-only', url:'https://slopekg.test/web/risk.html?legacy=1'+hash
  });
  t.after(()=>window.close());
  const calls = [], find = selector => window.document.querySelector(selector);
  const submit = ()=>find('#assessmentStart').dispatchEvent(new window.Event('submit',{cancelable:true}));
  window.SlopeKGNav={methodLabels:{}};
  window.SlopeKGApi={
    escapeHtml:s=>String(s).replaceAll('<','&lt;'),
    async requestJson(path, options){
      calls.push([path,options]);
      if(path.endsWith('/targets')){
        if(targets instanceof Error)throw targets;
        return {targets};
      }
      if(path.includes('/case?')||path.endsWith('/run'))return historical;
      throw Error('意外调用 '+path);
    }
  };
  window.eval(read('standard-assessment.js'));
  assert.equal(find('#assessmentRun').disabled,true);
  await tick();
  return {find,calls,submit};
}

test('缺少旧试点或全部对象不适用时，禁止新建并提供专业研判入口',async t=>{
  for(const targets of [[],[{id:'x',supported:false,label:'不适用对象'}]]){
    const {find,calls,submit}=await open(t,targets);
    assert.match(find('#assessmentAvailability').textContent,/暂无可评估的滑坡对象/);
    assert.equal(find('#assessmentAvailability + a').getAttribute('href'),'./slope-assessment.html');
    for(const id of ['assessmentTarget','assessmentPeriod','assessmentRun'])assert.equal(find('#'+id).disabled,true);
    submit();await tick();
    assert.equal(calls.length,1);
  }
});

test('对象列表为空或加载失败，历史结果仍能查看且不会重新启用新建按钮',async t=>{
  for(const targets of [[],new Error('offline')]){
    const {find,calls,submit}=await open(t,targets,'#case=old&workspace=debug');
    assert.match(find('#assessmentAvailability').textContent,targets instanceof Error?/读取失败/:/暂无可评估/);
    assert.equal(find('#assessmentWorkspace').hidden,false);
    assert.equal(find('#assessmentWorkspace .assessment-grade').textContent,'危险性中等');
    assert.equal(find('#assessmentRun').disabled,true);
    assert.equal(find('#assessmentDownload').disabled,false);
    submit();await tick();
    assert.equal(calls.length,2);
    assert.equal(calls[1][0],'/api/standard-assessment/case?case_id=old&workspace=debug');
  }
});

test('存在受支持的试点时，沿用原有对象和时期提交方式',async t=>{
  const {find,calls,submit}=await open(t,[{id:'x',supported:false,label:'不适用对象'},
    {id:'accepted',supported:true,label:'试点滑坡'}]);
  assert.equal(find('#assessmentRun').disabled,false);
  assert.equal(find('#assessmentTarget').value,'accepted');
  find('#assessmentPeriod').value='event2016';
  submit();await tick();
  assert.equal(calls[1][0],'/api/standard-assessment/run');
  assert.equal(calls[1][1].body.target_ref,'accepted');
  assert.equal(calls[1][1].body.time_selector.kind,'event_period');
});

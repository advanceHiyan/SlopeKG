import fs from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {turnCompletion} from './turn_completion.mjs';

const spec=JSON.parse(await fs.readFile(process.argv[2],'utf8'));
const requireRuntime=createRequire(path.join(spec.modules,'..','package.json'));
const sdk=JSON.parse(await fs.readFile(requireRuntime.resolve('@deepseek-ai/dsh-sdk-client/package.json'),'utf8'));
const runtime=JSON.parse(await fs.readFile(requireRuntime.resolve('@deepseek-ai/dsh/package.json'),'utf8'));
if(sdk.version!==runtime.version || (spec.expected_version && runtime.version!==spec.expected_version))
  throw Error('Project SDK/runtime version changed; check compatibility before assessment');
const {DeepSeekHarness}=await import(pathToFileURL(requireRuntime.resolve('@deepseek-ai/dsh-sdk-client')).href);
const plugin=path.join(path.dirname(fileURLToPath(import.meta.url)),'assessment_tools.mjs');
const model={id:spec.model,name:spec.model,contextWindow:spec.context_window??1000000,maxTokens:spec.max_tokens,inputModalities:['text']};
const patches=[
  ...['persistent-bash','persistent-pwsh','str-replace-editor','terminal-bash','terminal-pwsh',
      'session-log-deepseek','plugin-package-inventory-deepseek'].map(id=>({id,disabled:true})),
  {id:'llm-deepseek',config:{apiKeyEnv:'DEEPSEEK_API_KEY',baseURL:spec.gateway_url,
    retryPolicy:{mode:'normal',maxRetries:0},
    thinking:'enabled',reasoningEffort:spec.reasoning_effort,maxTokens:spec.max_tokens,
    defaultContextWindow:spec.context_window??1000000,streamIdleTimeoutMs:600000,models:[model]}},
  {id:'agent-spine',config:{includeHarnessIdentity:false,includeRuntimeContext:false,
    persona:spec.system_prompt,workspaceContext:false,skills:{enabled:false},toolBash:false,toolJobs:false,
    maxParallelToolCalls:1}},
  {insert:[{id:'slopekg-assessment-tools',name:pathToFileURL(plugin).href}]},
];
const patchPath=path.join(spec.control_dir,'profile.patch.json');
await fs.writeFile(patchPath,JSON.stringify(patches,null,2));
const env={};
for(const key of ['SystemRoot','WINDIR','COMSPEC','PATH','PATHEXT','SystemDrive','PROCESSOR_ARCHITECTURE',
  'NUMBER_OF_PROCESSORS','LANG','HTTPS_PROXY','HTTP_PROXY','NO_PROXY','SSL_CERT_FILE','SSL_CERT_DIR'])
  if(process.env[key])env[key]=process.env[key];
Object.assign(env,{DSH_HOME:spec.dsh_home,HOME:spec.user_home,USERPROFILE:spec.user_home,
  APPDATA:path.join(spec.user_home,'AppData/Roaming'),LOCALAPPDATA:path.join(spec.user_home,'AppData/Local'),
  XDG_CONFIG_HOME:path.join(spec.user_home,'config'),XDG_CACHE_HOME:path.join(spec.user_home,'cache'),
  TEMP:path.join(spec.control_dir,'temp'),TMP:path.join(spec.control_dir,'temp'),
  DEEPSEEK_API_KEY:process.env.SLOPEKG_GATEWAY_TOKEN,DEEPSEEK_BASE_URL:spec.gateway_url,
  DSH_MAX_TOKENS_AS_SUCCESS:'false',SLOPEKG_DSH_MODULES:spec.modules,
  SLOPEKG_AGENT_WORKSPACE:spec.workspace,SLOPEKG_AGENT_TOOL_AUDIT:path.join(spec.control_dir,'tool_calls.jsonl'),
  SLOPEKG_ASSESSMENT_PYTHON:spec.assessment_python,SLOPEKG_ASSESSMENT_TOOL_SCRIPT:spec.assessment_tool_script});
for(const folder of [env.APPDATA,env.LOCALAPPDATA,env.TEMP,env.XDG_CONFIG_HOME,env.XDG_CACHE_HOME])
  await fs.mkdir(folder,{recursive:true});
const harness=new DeepSeekHarness({profile:'sdk-minimal',patches:[patchPath],
  dshHome:spec.dsh_home,cwd:spec.workspace,processCwd:spec.workspace,env,
  provider:'deepseek-official',model:spec.model,reasoningEffort:spec.reasoning_effort,maxTokens:spec.max_tokens,
  initializeTimeoutMs:60000,requestTimeoutMs:60000,shutdownTimeoutMs:10000});
let timedOut=false;
const deadline=setTimeout(()=>{timedOut=true;harness.close().catch(()=>{});},spec.timeout_seconds*1000);
const save=(name,value)=>fs.writeFile(path.join(spec.control_dir,name),JSON.stringify(value,null,2));
try {
  await harness.start();
  const audit=(await fs.readFile(path.join(spec.control_dir,'tool_calls.jsonl'),'utf8')).trim().split('\n').map(JSON.parse);
  const registration=audit.find(x=>x.event==='registered');
  const expected=['get_rule_context','get_case_evidence','calculate','submit_assessment'];
  if(!registration || registration.allowed.length!==expected.length || expected.some(x=>!registration.allowed.includes(x)))
    throw Error('Assessment capability probe failed');
  await save('compatibility.json',{sdk_version:sdk.version,runtime_version:runtime.version,tools:registration.allowed,handshake:'passed'});
  if(!spec.preflight_only){
    const run=async prompt=>{
      const result=await harness.run(prompt,{sessionId:spec.session_id,onNotification:n=>{
        if(n.method==='session.event' && n.params.sessionId===spec.session_id)
          process.stdout.write(JSON.stringify({assessment_event:n.params.event})+'\n');
      }});
      // The SDK may resolve as idle following a transport error. Only a
      // completed turn is eligible for the business submission correction.
      const completion=turnCompletion(result,spec.session_id);
      if(completion.status!=='completed')throw Error('评估会话未正常完成，已停止自动修正。');
    };
    await run(spec.task_prompt);
    if(timedOut)throw Error('Assessment timed out');
    let accepted=false;
    try{accepted=JSON.parse(await fs.readFile(path.join(spec.control_dir,'submission.json'),'utf8')).accepted===true;}catch{}
    if(!accepted){
      let state={};try{state=JSON.parse(await fs.readFile(path.join(spec.control_dir,'tool-state.json'),'utf8'));}catch{}
      if((state.submissions??0)>=2)throw Error('Assessment submission rejected after one correction');
      await save('repair.json',{attempted:true});
      await run('尚未收到通过校验的 submit_assessment。检查完整规则和证据覆盖，完成剩余读取；根据工具错误修正一次并提交。不得捏造缺失信息或更改规则。');
    }
    if(timedOut)throw Error('Assessment timed out');
    const result=JSON.parse(await fs.readFile(path.join(spec.control_dir,'submission.json'),'utf8'));
    if(!result.accepted)throw Error('No accepted assessment submission');
  }
  process.stdout.write(JSON.stringify({status:spec.preflight_only?'ready':'completed'})+'\n');
} catch(error) {
  await fs.writeFile(path.join(spec.control_dir,'sdk_error.txt'),String(error.stack??error));
  console.error(String(error.message??error));process.exitCode=1;
} finally {
  clearTimeout(deadline);
  try{await harness.close();}catch(e){process.exitCode=1;console.error('Assessment SDK cleanup failed');}
}

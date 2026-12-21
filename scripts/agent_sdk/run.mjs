/* scripts/agent_sdk：DSHscan 的 Node SDK 适配与受控阅读工具，不是业务资料目录。
 * 本入口接收 Python 冻结的启动协议；workspace 保存本次输入和成果，control_dir
 * 保存会话配置、事件与回执。模型配置来自 config，经 Python 网关转发请求；
 * web 页面通过后端读取这些记录。目录改名不应改变既有任务及产物路径。
 */
import fs from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {continueDelivery} from './delivery_check.mjs';
import {visibleTraceEvent} from './trace_events.mjs';
import {turnCompletion} from './turn_completion.mjs';

const spec=JSON.parse(await fs.readFile(process.argv[2],'utf8'));
const requireRuntime=createRequire(path.join(spec.modules,'..','package.json'));
const sdkManifest=JSON.parse(await fs.readFile(requireRuntime.resolve('@deepseek-ai/dsh-sdk-client/package.json'),'utf8'));
const runtimeManifest=JSON.parse(await fs.readFile(requireRuntime.resolve('@deepseek-ai/dsh/package.json'),'utf8'));
if(sdkManifest.version!==runtimeManifest.version)throw Error('SDK/runtime version mismatch: select a matching installation');
if(spec.expected_version && runtimeManifest.version!==spec.expected_version)throw Error('Runtime changed: recheck the candidate SDK and update the project runtime selection explicitly');
const {DeepSeekHarness}=await import(pathToFileURL(requireRuntime.resolve('@deepseek-ai/dsh-sdk-client')).href);
const plugin=path.join(path.dirname(fileURLToPath(import.meta.url)),'workspace_tools.mjs');
const model={id:spec.model,name:spec.model,contextWindow:spec.context_window??1000000,maxTokens:spec.max_tokens,
  inputModalities:spec.input_modalities??['text','image'],
  ...(spec.reading_mode==='ocr'?{}:{imagePixelBudget:4000000,imageMaxBytes:5242880})};
const patch=[
  ...['persistent-bash','persistent-pwsh','str-replace-editor','terminal-bash','terminal-pwsh',
      'session-log-deepseek','plugin-package-inventory-deepseek'].map(id=>({id,disabled:true})),
  {id:'llm-deepseek',config:{apiKeyEnv:'DEEPSEEK_API_KEY',baseURL:spec.gateway_url,
    // A transport failure does not establish whether generation was billed.
    retryPolicy:{mode:'normal',maxRetries:0},
    thinking:'enabled',reasoningEffort:spec.reasoning_effort,maxTokens:spec.max_tokens,
    defaultContextWindow:spec.context_window??1000000,streamIdleTimeoutMs:600000,models:[model],
    maxInlineRequestImageBytes:20*1024*1024,maxRequestFilesBytes:128*1024*1024,maxImagesPerRequest:600,
    // Allow the gateway's upload budget plus local processing before SDK fallback.
    // Delete run-owned files on exit. Keep the expiry backstop beyond hour-long readings.
    filesApiTimeoutMs:180000,fileExpiresAfterSeconds:7200,fileRefreshMarginSeconds:300}},
  {id:'agent-spine',config:{includeHarnessIdentity:false,includeRuntimeContext:false,
    persona:spec.system_prompt,workspaceContext:false,skills:{enabled:false},toolBash:false,toolJobs:false,
    maxParallelToolCalls:4}},
  {insert:[{id:'token-meter',name:'@deepseek-ai/dsh-token-meter'},
    {id:'compaction-basic',name:'@deepseek-ai/dsh-compaction-basic',config:{
      maxTokens:spec.max_tokens,thresholdRatio:spec.output_budget==='server_remaining'?0.6:Math.max(0.2,((spec.context_window??1000000)-spec.max_tokens-32000)/(spec.context_window??1000000)),retainRatio:0.16}},
    {id:'slopekg-context-guard',name:new URL('./context_guard.mjs',import.meta.url).href},
    {id:'slopekg-attachments',name:'@deepseek-ai/dsh-attachment-local',config:{dshHome:spec.dsh_home,
    normalizedImageMaxPixels:8000000,normalizedImageMaxBytes:8388608}},
    {id:'slopekg-document-tools',name:pathToFileURL(plugin).href}]},
];
const patchPath=path.join(spec.control_dir,'profile.patch.json');
await fs.writeFile(patchPath,JSON.stringify(patch,null,2));
const childEnv={};
for(const k of ['SystemRoot','WINDIR','COMSPEC','PATH','PATHEXT','SystemDrive','PROCESSOR_ARCHITECTURE',
  'NUMBER_OF_PROCESSORS','LANG','HTTPS_PROXY','HTTP_PROXY','NO_PROXY','SSL_CERT_FILE','SSL_CERT_DIR'])
  if(process.env[k])childEnv[k]=process.env[k];
Object.assign(childEnv,{DSH_HOME:spec.dsh_home,HOME:spec.user_home,USERPROFILE:spec.user_home,
  APPDATA:path.join(spec.user_home,'AppData/Roaming'),LOCALAPPDATA:path.join(spec.user_home,'AppData/Local'),
  XDG_CONFIG_HOME:path.join(spec.user_home,'config'),XDG_CACHE_HOME:path.join(spec.user_home,'cache'),
  TEMP:path.join(spec.control_dir,'temp'),TMP:path.join(spec.control_dir,'temp'),
  DEEPSEEK_API_KEY:process.env.SLOPEKG_GATEWAY_TOKEN,DEEPSEEK_BASE_URL:spec.gateway_url,
  DSH_MAX_TOKENS_AS_SUCCESS:'false',SLOPEKG_DSH_MODULES:spec.modules,
  SLOPEKG_AGENT_WORKSPACE:spec.workspace,SLOPEKG_AGENT_TOOL_AUDIT:path.join(spec.control_dir,'tool_calls.jsonl'),
  SLOPEKG_DELIVERY_SHAPE:JSON.stringify(spec.delivery_shape??null),
  SLOPEKG_TOOL_PROMPTS:JSON.stringify(spec.tool_prompts),
  SLOPEKG_RECOGNITION_PYTHON:spec.recognition_python,SLOPEKG_READING_MODE:spec.reading_mode??'image',
  SLOPEKG_DELIVERY_CHECK_SCRIPT:spec.delivery_check_script});
for(const dir of [childEnv.APPDATA,childEnv.LOCALAPPDATA,childEnv.TEMP,childEnv.XDG_CONFIG_HOME,childEnv.XDG_CACHE_HOME])
  await fs.mkdir(dir,{recursive:true});
const harness=new DeepSeekHarness({profile:'sdk-minimal',patches:[patchPath],
  dshHome:spec.dsh_home,cwd:spec.workspace,processCwd:spec.workspace,env:childEnv,
  provider:'deepseek-official',model:spec.model,reasoningEffort:spec.reasoning_effort,maxTokens:spec.max_tokens,
  initializeTimeoutMs:60000,requestTimeoutMs:60000,shutdownTimeoutMs:10000});
const compatibility={sdk_version:sdkManifest.version,runtime_version:runtimeManifest.version,
  public_api:'DeepSeekHarness.start/run/close',profile:'sdk-minimal',started_at:new Date().toISOString()};
let timedOut=false;
const deadline=spec.timeout_seconds ? setTimeout(()=>{timedOut=true;harness.close().catch(()=>{});},spec.timeout_seconds*1000) : null;
let stopping=false;
let completion={schema_version:1,session_id:spec.session_id,status:'running',attempt:0,turns:[]};
const saveCompletion=()=>fs.writeFile(path.join(spec.control_dir,'sdk-completion.json'),JSON.stringify(completion,null,2));
const interruption=async()=>{
  let cancelled=stopping;
  try{await fs.access(path.join(spec.control_dir,'stop.request.json'));cancelled=true;}
  catch(error){if(error.code!=='ENOENT')throw error;}
  if(cancelled)return {status:'cancelled',code:'cancelled',message:'用户主动停止；已生成文件保留，未完成最终核验。'};
  if(timedOut)return {status:'failed',code:'timeout',message:'识别达到本次运行时间上限；已有候选已保留，尚未完成最终核验。'};
  return null;
};
const stopWatcher=setInterval(async()=>{
  if(stopping)return;
  try{await fs.access(path.join(spec.control_dir,'stop.request.json'));}catch{return;}
  stopping=true;
  await harness.close().catch(()=>{});
},500);
try{
  await harness.start();
  const audit=(await fs.readFile(path.join(spec.control_dir,'tool_calls.jsonl'),'utf8')).trim().split('\n').map(JSON.parse);
  const registration=audit.find(e=>e.event==='registered');
  if(!registration || registration.allowed.length!==7)throw Error('Document-tool capability probe failed');
  compatibility.tools=registration.allowed;
  compatibility.handshake='passed';
  await fs.writeFile(path.join(spec.control_dir,'compatibility.json'),JSON.stringify(compatibility,null,2));
  if(spec.preflight_only){console.log(JSON.stringify({status:'ready',...compatibility}));}
  else{
    const result=await continueDelivery({spec,run: async prompt=>{
      completion={schema_version:1,session_id:spec.session_id,status:'running',attempt:completion.attempt+1,turns:[]};
      await saveCompletion(); // A repair may not inherit the first turn's success.
      const result=await harness.run(prompt,{sessionId:spec.session_id,onNotification:n=>{
        const event = n.params?.event;
        if (n.method === 'session.event' && n.params.sessionId === spec.session_id) {
          if(event?.type==='turn/end')completion.turns.push({seq:event.seq,turn:event.data?.turn,reason:event.data?.reason});
          if(visibleTraceEvent(event))process.stdout.write(JSON.stringify({slopekg_trace: event})+'\n');
        }
      }});
      Object.assign(completion,turnCompletion(result,spec.session_id),await interruption());
      await saveCompletion();
      if(completion.status!=='completed')throw Error(completion.message);
      return result;
    },stopped: async()=>Boolean(await interruption())});
    const stopped=await interruption();
    if(stopped){Object.assign(completion,stopped);await saveCompletion();throw Error(completion.message);}
    console.log(JSON.stringify({status:'idle',session_id:result.sessionId,final_response:result.finalResponse}));
  }
}catch(e){
  const stopped=await interruption();
  if(stopped)Object.assign(completion,stopped);
  else if(!['failed','cancelled'].includes(completion.status))Object.assign(completion,
    {status:'failed',code:'sdk_error',message:'识别会话执行异常；已有候选已保留，详情见 SDK 错误记录。'});
  await saveCompletion();
  await fs.writeFile(path.join(spec.control_dir,'sdk_error.txt'),String(e.stack??e));
  console.error(String(e.message??e));process.exitCode=1;
}finally{
  clearTimeout(deadline);
  clearInterval(stopWatcher);
  try{await harness.close();}catch(e){
    process.exitCode=1;console.error('SDK cleanup failed: '+e.message);
    if(completion.status==='completed'){
      Object.assign(completion,{status:'failed',code:'cleanup_error',message:'识别会话未正常关闭；已有候选已保留，需核查会话状态。'});
      await saveCompletion();
    }
  }
}

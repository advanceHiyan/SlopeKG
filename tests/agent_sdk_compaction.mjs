// Real SDK + native compaction, synthetic loopback provider (no model API usage).
import fs from 'node:fs/promises';
import path from 'node:path';
import http from 'node:http';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';

const [modules,root]=process.argv.slice(2);
const req=createRequire(path.join(modules,'..','package.json'));
const {DeepSeekHarness}=await import(pathToFileURL(req.resolve('@deepseek-ai/dsh-sdk-client')));
const calls=[];
let failCompact=false;
const server=http.createServer(async(request,response)=>{
  let raw='';for await(const chunk of request)raw+=chunk;
  const body=JSON.parse(raw),compact=request.headers['x-deepseek-harness-compact']==='1';
  calls.push({compact,body});
  response.writeHead(200,{'Content-Type':'text/event-stream'});
  const text=compact?'Saved checkpoint: synthetic input reviewed; continue the requested task.':'Synthetic response complete.';
  response.end('data: '+JSON.stringify({choices:[{index:0,delta:{role:'assistant',content:text},finish_reason:null}]})+'\n\n'+
    'data: '+JSON.stringify({choices:[{index:0,delta:{},finish_reason:compact&&failCompact?'length':'stop'}],usage:{prompt_tokens:compact?10000:10,completion_tokens:10,total_tokens:compact?10010:20}})+'\n\ndata: [DONE]\n\n');
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
await fs.mkdir(root,{recursive:true});
const patches=[
  ...['persistent-bash','persistent-pwsh','str-replace-editor','terminal-bash','terminal-pwsh','session-log-deepseek','plugin-package-inventory-deepseek'].map(id=>({id,disabled:true})),
  {id:'llm-deepseek',config:{baseURL:`http://127.0.0.1:${server.address().port}`,apiKeyEnv:'DSH_SYNTHETIC_TEST_KEY',
    models:[{id:'deepseek-flash',name:'synthetic',contextWindow:1000000,maxTokens:393216}],maxTokens:393216}},
  {insert:[{id:'token-meter',name:'@deepseek-ai/dsh-token-meter'},
    {id:'compaction-basic',name:'@deepseek-ai/dsh-compaction-basic',config:{thresholdRatio:0.001,retainRatio:0.00016,maxTokens:393216}},
    {id:'slopekg-context-guard',name:new URL('../scripts/agent_sdk/context_guard.mjs',import.meta.url).href}]},
];
const patchFile=path.join(root,'patch.json');await fs.writeFile(patchFile,JSON.stringify(patches));
const harness=new DeepSeekHarness({profile:'sdk-minimal',patches:[patchFile],dshHome:root,cwd:root,processCwd:root,
  provider:'deepseek-official',model:'deepseek-flash',maxTokens:393216,
  env:{...process.env,DSH_HOME:root,DSH_SYNTHETIC_TEST_KEY:'synthetic-not-a-secret'},initializeTimeoutMs:60000});
try{
  await harness.start();
  const sessionId='compaction-test-'+randomUUID();
  await harness.run('Synthetic archival text. '.repeat(3000),{sessionId});
  await harness.run('Continue the synthetic task. '.repeat(100),{sessionId});
  await harness.run('Finish the synthetic task.',{sessionId});
  assert(calls.some(c=>c.compact),'native summarization was not triggered');
  assert(calls.every(c=>c.body.max_tokens===393216),'summary must retain maximum output limit');
  const last=calls.at(-1).body;
  assert(JSON.stringify(last).includes('<compacted-summary>'),'checkpoint not used in next request');
  assert(JSON.stringify(last).length<10000,'old full input remained in the request');
  const failedSession='compaction-failure-'+randomUUID();
  await harness.run('Synthetic archival text. '.repeat(3000),{sessionId:failedSession});
  await harness.run('Continue the synthetic task. '.repeat(100),{sessionId:failedSession});
  failCompact=true;
  await harness.run('Finish the synthetic task.',{sessionId:failedSession}).catch(()=>{});
  assert(calls.at(-1).compact,'generation continued after a truncated checkpoint');
  console.log(JSON.stringify({passed:true,calls:calls.length,compactions:calls.filter(c=>c.compact).length,
    final_request_bytes:Buffer.byteLength(JSON.stringify(last)),all_max_tokens:393216,truncated_checkpoint_stopped:true}));
}finally{await harness.close();await new Promise(resolve=>server.close(resolve));}

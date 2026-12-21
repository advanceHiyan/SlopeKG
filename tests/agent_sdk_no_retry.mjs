// Run the production SDK recognition entry point against a synthetic loopback gateway only.
import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import fs from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
import {toolPrompts} from './agent_sdk_prompts.mjs';

const modules=process.argv[2]??JSON.parse(await fs.readFile(
  new URL('../.private/agent-runtime/runtime.json',import.meta.url),'utf8')).modules;
const token='synthetic-loopback-test-only';
const maxTokens=393216;
const temp=await fs.realpath(os.tmpdir());

test('run.mjs stops on an ambiguous gateway failure without a retry or a delivery repair',async t=>{
  const root=await fs.mkdtemp(path.join(temp,'slopekg-sdk-no-retry-'));
  const calls=[];
  let sentTools;
  const server=http.createServer(async(req,res)=>{
    let raw='';
    for await(const chunk of req)raw+=chunk;
    const body=JSON.parse(raw);
    sentTools=body.tools;
    calls.push({method:req.method,path:req.url,synthetic:req.headers.authorization==='Bearer '+token,
      model:body.model,max_tokens:body.max_tokens});
    // Any retry gets a non-retryable error, so even a regression terminates promptly.
    res.writeHead(calls.length===1?502:400,{'Content-Type':'application/json','Connection':'close'});
    res.end(JSON.stringify({error:{type:'invalid_request_error',message:'Synthetic upstream failure'}}));
  });
  t.after(async()=>{
    await new Promise(resolve=>server.close(resolve));
    assert.equal(path.dirname(await fs.realpath(root)),temp);
    await fs.rm(root,{recursive:true,force:true,maxRetries:3});
  });
  await new Promise((resolve,reject)=>server.once('error',reject).listen(0,'127.0.0.1',resolve));
  const control=path.join(root,'control');
  const workspace=path.join(root,'workspace');
  await fs.mkdir(control);
  await fs.mkdir(workspace);
  const spec={
    modules:path.resolve(modules),control_dir:control,workspace,
    gateway_url:'http://127.0.0.1:'+server.address().port,
    dsh_home:path.join(root,'dsh'),user_home:path.join(root,'user'),
    model:'deepseek-flash',max_tokens:maxTokens,reasoning_effort:'max',
    system_prompt:'Synthetic offline test.',task_prompt:'Return a single word.',
    tool_prompts:toolPrompts(),
    session_id:'synthetic-no-retry',timeout_seconds:45,
  };
  const launch=path.join(control,'launch.json');
  await fs.writeFile(launch,JSON.stringify(spec));
  const env={SLOPEKG_GATEWAY_TOKEN:token,NO_PROXY:'127.0.0.1,localhost',TEMP:root,TMP:root};
  for(const key of ['SystemRoot','WINDIR','COMSPEC','PATH','PATHEXT','SystemDrive',
    'PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','LANG']){
    if(process.env[key])env[key]=process.env[key];
  }
  const script=fileURLToPath(new URL('../scripts/agent_sdk/run.mjs',import.meta.url));
  const result=await promisify(execFile)(process.execPath,[script,launch],{
    cwd:workspace,env,timeout:60000,windowsHide:true,
  }).then(()=>({code:0}),error=>error);
  const files=await fs.readdir(control);
  const repairs=files.filter(name=>['delivery-check.json','delivery-repair.json','repair.json'].includes(name));
  t.diagnostic(JSON.stringify({requests:calls.length,repairs,exit:result.code}));
  assert.equal(result.code,1,result.stderr);
  assert.ok(files.includes('compatibility.json'),result.stderr);
  assert.deepEqual(calls,[{method:'POST',path:'/chat/completions',synthetic:true,
    model:'deepseek-flash',max_tokens:maxTokens}]);
  const view=sentTools.find(t=>t.function.name==='view_image').function;
  assert.equal(view.description,spec.tool_prompts.view_image);
  assert.equal(view.parameters.properties.scale.description,spec.tool_prompts.scale);
  assert.deepEqual(repairs,[]);
  const completion=JSON.parse(await fs.readFile(path.join(control,'sdk-completion.json'),'utf8'));
  assert.equal(completion.status,'failed');
  assert.equal(completion.turns[0].reason.error.code,'SERVER');
});

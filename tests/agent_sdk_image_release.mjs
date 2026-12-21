// Exercise the installed SDK's native surface and replay without a provider or a live run.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {apply} from '../scripts/agent_sdk/context_guard.mjs';
import {toolPrompts} from './agent_sdk_prompts.mjs';

const modules=process.argv[2]??JSON.parse(await fs.readFile(
  new URL('../.private/agent-runtime/runtime.json',import.meta.url),'utf8')).modules;
const req=createRequire(path.join(modules,'..','package.json'));
const sdk=name=>import(pathToFileURL(req.resolve('@deepseek-ai/dsh-'+name)));
const {Session}=await sdk('session');
const {TokenMeter}=await sdk('token-meter');
const {Context}=await import(pathToFileURL(req.resolve('@deepseek-ai/cordis')));
const {agentEvents}=await sdk('agent');
const {toolPairingBalancedAfter}=await sdk('compaction');
const {createToolResultMessage,createAssistantMessage}=await sdk('llm');
const session=Session.create('test-image-release');
const input='inputs/test/第1页.png';
const attachment={attachmentId:'sha256:'+'a'.repeat(64),width:60,height:50,bytes:400,mediaType:'image/png'};
const assistant=content=>session.append('assistant/message',{message:createAssistantMessage({
  source:{provider:'test',model:'test'},content})},{surfaceOp:'append'});
function view({name='view_image',isError=false}={}){
  // A provider may reuse both the call ID and attachment on a reread.
  const callId='reused-call',args=JSON.stringify({path:input,left:4,top:8,width:60,height:50,scale:2});
  assistant([{type:'tool-call',id:callId,name,arguments:args}]);
  const call=session.append('tool/call',{callId,name,arguments:args});
  const message=createToolResultMessage({callId,isError,content:[
    {type:'text',text:JSON.stringify({path:input,crop:{left:4,top:8,width:60,height:50},image:attachment})},
    {type:'image',attachment}]});
  const event=session.append('tool/result',{message},{surfaceOp:'append',sourceEventSeqs:[call.seq]});
  return {event,key:{path:input,attachment_id:attachment.attachmentId,call_id:callId,call_seq:call.seq}};
}
const inspect=s=>s.deriveMessages().filter(m=>m.source.kind==='tool').map(m=>m.content[0].content);
const images=s=>inspect(s).map(blocks=>blocks.some(b=>b.type==='image'));
const root=await fs.mkdtemp(path.join(os.tmpdir(),'slopekg-image-release-'));
const file=path.join(root,'reading-checkpoint.json');
const checkpoint=(release,schema=1)=>fs.writeFile(file,JSON.stringify({schema,release}));
try{
  process.env.SLOPEKG_AGENT_TOOL_AUDIT=path.join(root,'tool_calls.jsonl');
  process.env.SLOPEKG_READING_MODE='image';
  const prompts=toolPrompts();
  process.env.SLOPEKG_TOOL_PROMPTS=JSON.stringify(prompts);
  const order=[];
  const ctx=new Context();
  ctx.on('agent/pre-step',async(_,next)=>{order.push(images(session));return next();});
  apply({tokenMeter:TokenMeter.prototype,on:ctx.on.bind(ctx)});
  const events=agentEvents(ctx,{session});
  const step=()=>events.waterfall('agent/pre-step',{signal:new AbortController().signal},async()=>true);

  const first=view(),again=view(),failed=view({isError:true}),other=view({name:'read_text'});
  assistant([{type:'text',text:'Synthetic page reviewed.'}]);
  const original=session.events;
  await step(); // no checkpoint
  await fs.writeFile(file,'{');
  await step(); // incomplete write
  await checkpoint([first.key],2);
  await step();
  for(const mismatch of [{path:'inputs/wrong.png'},{attachment_id:'bad'},{call_id:'other'},
    {call_seq:undefined},{call_seq:first.event.seq}]){
    await checkpoint([{...first.key,...mismatch}]);
    await step();
  }
  assert.equal(session.seq,original.length);
  await checkpoint([first.key,first.key,failed.key,other.key]);
  await step();
  assert.deepEqual(order.at(-1),[false,true,true,true],'the compactor must see the new surface');
  assert.deepEqual(session.events.slice(0,original.length),original);
  assert.equal(session.seq,original.length+2);
  const [price,replacement]=session.events.slice(-2);
  assert.equal(price.type,'compaction/prune');
  assert.equal(price.data.shadowedTokenCount,TokenMeter.prototype.estimateMessage(first.event.data.message));
  assert.deepEqual(price.data.shadowedSeqs,[first.event.seq]);
  assert.deepEqual(replacement.surfaceOp,{op:'replace',start:first.event.seq,end:first.event.seq});
  assert.deepEqual(replacement.sourceEventSeqs,[first.event.seq]);
  assert.equal(toolPairingBalancedAfter(session,replacement.seq),true);
  assert.equal(replacement.data.message.id,first.event.data.message.id);
  assert.deepEqual(inspect(session)[0][0],first.event.data.message.content[0].content[0]);
  assert.match(inspect(session)[0].at(-1).text,/view_image/);
  assert.equal(inspect(session)[0].at(-1).text,prompts.image_released);
  assert.deepEqual(Session.create(session.id,session.events).deriveMessages(),session.deriveMessages());

  await step();
  assert.equal(session.seq,original.length+2,'checkpoint replay is idempotent');
  const fresh=view();
  await checkpoint([first.key,again.key,fresh.key]);
  await step();
  assert.deepEqual(images(session),[false,false,true,true,true],'new result must reach a model step first');
  assistant([{type:'text',text:'Synthetic reread complete.'}]);
  await checkpoint([first.key,again.key]);
  await step();
  assert.equal(images(session).at(-1),true,'reread must remain visible until separately acknowledged');
  await checkpoint([first.key,again.key,fresh.key]);
  await step();
  assert.deepEqual(images(session),[false,false,true,true,false]);
  assert.deepEqual(Session.create(session.id,session.events).deriveMessages(),session.deriveMessages());

  session.append('compaction/end',{error:'synthetic failure'});
  await assert.rejects(step(),/上下文整理失败/);
  session.append('compaction/end',{});
  assert.equal(await step(),true);
  console.log(JSON.stringify({passed:true,released:3,replay:true,reread:true,compactionGuard:true}));
}finally{
  await fs.rm(file,{force:true});
  await fs.rmdir(root);
}

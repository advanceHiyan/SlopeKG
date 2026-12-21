import fs from 'node:fs/promises';
import path from 'node:path';

export const name='slopekg-context-guard';
export const inject=['compaction','tokenMeter'];

async function releaseReviewedImages(session,meter,file,signal,placeholder){
  let checkpoint;
  try{checkpoint=JSON.parse(await fs.readFile(file,'utf8'));}
  catch(error){
    if(error.code==='ENOENT'||error instanceof SyntaxError)return;
    throw error;
  }
  if(checkpoint?.schema!==1||!Array.isArray(checkpoint.release)||!checkpoint.release.length)return;
  signal.throwIfAborted();
  const verified=new Map(checkpoint.release.map(row=>[row?.call_seq,row]));
  const events=session.events;
  const lastReply=events.findLast(e=>e.type==='assistant/message'&&!e.data.interrupted)?.seq??-1;
  // A reread may reuse both the call ID and the attachment. Only the original
  // result linked to this exact tool/call event can be released.
  for(const seq of [...session.surface.nodes]){
    const event=events[seq];
    if(seq>=lastReply||event.type!=='tool/result'||event.surfaceOp!=='append')continue;
    const call=events[event.sourceEventSeqs?.[0]];
    if(call?.type!=='tool/call'||call.data.name!=='view_image')continue;
    const row=verified.get(call.seq);
    if(!row?.call_id||row.call_id!==call.data.callId||!row.path||!row.attachment_id)continue;
    const message=event.data.message,result=message.content[0];
    if(result.isError||result.toolCallId!==row.call_id)continue;
    const images=result.content.filter(block=>block.type==='image');
    if(images.length!==1||images[0].attachment.attachmentId!==row.attachment_id)continue;
    let args;
    try{args=JSON.parse(call.data.arguments);}catch{continue;}
    if(args?.path!==row.path)continue;
    verified.delete(call.seq);
    const content=result.content.map(block=>block.type==='image'
      ?{type:'text',text:placeholder}:block);
    // The native meter consumes the price on the immediately following replace.
    // Session.append snapshots the new message, preserving the original event.
    session.append('compaction/prune',{shadowedRange:{start:seq,end:seq},shadowedSeqs:[seq],
      shadowedTokenCount:meter.estimateMessage(message)});
    session.append('tool/result',{...event.data,message:{...message,content:[{...result,content}]}},
      {surfaceOp:{op:'replace',start:seq,end:seq},sourceEventSeqs:[seq]});
  }
}

export function apply(ctx){
  const audit=process.env.SLOPEKG_AGENT_TOOL_AUDIT;
  if(audit&&process.env.SLOPEKG_READING_MODE!=='ocr'){
    const file=path.join(path.dirname(audit),'reading-checkpoint.json');
    const placeholder=JSON.parse(process.env.SLOPEKG_TOOL_PROMPTS).image_released;
    ctx.on('agent/pre-step',async({agent,signal},next)=>{
      await releaseReviewedImages(agent.session,ctx.tokenMeter,file,signal,placeholder);
      return next();
    },{prepend:true});
  }
  // Native compaction normally logs failures and continues. Recognition must not
  // continue on an incomplete checkpoint; a later successful retry clears this guard.
  ctx.on('agent/pre-step',async({agent},next)=>{
    const last=agent.session.events.findLast(event=>event.type==='compaction/end');
    if(last?.data?.error)throw Error('上下文整理失败，识别已停止；已有成果保留，请查看压缩调用详情后重试。');
    return next();
  });
}

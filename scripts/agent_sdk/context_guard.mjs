// Native compaction normally logs failures and continues. Recognition must not
// continue on an incomplete checkpoint; a later successful retry clears this guard.
export const name='slopekg-context-guard';
export const inject=['compaction'];
export function apply(ctx){
  ctx.on('agent/pre-step',async({agent},next)=>{
    const last=agent.session.events.findLast(event=>event.type==='compaction/end');
    if(last?.data?.error)throw Error('上下文整理失败，识别已停止；已有成果保留，请查看压缩调用详情后重试。');
    return next();
  });
}

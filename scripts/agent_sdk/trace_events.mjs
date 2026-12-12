const visible = new Set([
  'step/start', 'step/end', 'user/message', 'assistant/message', 'tool/call', 'tool/result',
]);

export function visibleTraceEvent(event) {
  if(event?.type==='tool/result' && event.surfaceOp?.op==='replace')return false;
  return visible.has(event?.type) ||
    (event?.type === 'assistant/chunk' && event.data?.chunk?.type === 'text-delta');
}

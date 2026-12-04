// SDK run() resolves at idle, including after a turn error. Only the owned
// interval's terminal events can establish successful model completion.
export function turnCompletion(result, sessionId) {
  const turns = (Array.isArray(result?.events) ? result.events : [])
    .filter(event => event?.type === 'turn/end')
    .map(event => ({seq: event.seq, turn: event.data?.turn, reason: event.data?.reason}));
  const rootNotifications = (Array.isArray(result?.notifications) ? result.notifications : [])
    .filter(notification => notification?.params?.sessionId === sessionId);
  const last = rootNotifications.at(-1);
  const idle = result?.sessionId === sessionId && last?.method === 'session.status' && last.params.status === 'idle';
  const incomplete = turns.filter(turn => turn.reason?.kind !== 'completed');
  if (idle && turns.length && !incomplete.length)
    return {status: 'completed', code: 'completed', turns};
  if (incomplete.length && incomplete.every(turn => turn.reason?.kind === 'aborted' && turn.reason.reason?.kind === 'user'))
    return {status: 'cancelled', code: 'cancelled', turns,
      message: '用户主动停止识别会话；已生成文件保留，未完成最终核验。'};
  const cause = {
    error: '识别会话因请求错误而中断',
    'max-tokens': '模型输出达到长度上限，本次识别未完成',
    blocked: '识别会话被运行条件阻止',
    interrupted: '识别会话发生中断',
    aborted: '识别会话被终止',
  }[incomplete[0]?.reason?.kind] || '无法确认识别会话正常结束';
  return {status: 'failed', code: incomplete.length ? 'turn_error' : 'missing_completion', turns,
    message: incomplete.length ? cause + '；已有候选已保留，需继续核对后才能标为完成。' :
      '缺少有效的识别会话完成凭据；已有候选已保留，不能确认本次识别已完成。'};
}

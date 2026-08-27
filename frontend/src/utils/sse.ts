// SSE 事件源工具
export function createJobLogStream(onMessage: (data: string) => void): EventSource {
  const es = new EventSource('/api/task/logs')
  es.onmessage = (ev) => onMessage(ev.data)
  es.onerror = (e) => console.error('[SSE] error', e)
  return es
}

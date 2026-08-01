import type { Decision, Mode, ModeInfo, StageEvent } from './types'

const BASE = ''

export async function fetchHealth(): Promise<{
  status: string
  deepseek: boolean
  neodata: boolean
  message?: string | null
}> {
  const res = await fetch(`${BASE}/api/health`)
  if (!res.ok) throw new Error('后端未启动或无法连接')
  return res.json()
}

export async function fetchModes(): Promise<ModeInfo[]> {
  const res = await fetch(`${BASE}/api/modes`)
  const data = await res.json()
  return data.modes as ModeInfo[]
}

export async function resolveSymbol(q: string): Promise<{ code: string; name: string }> {
  const res = await fetch(`${BASE}/api/resolve?q=${encodeURIComponent(q)}`)
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || '解析失败')
  }
  return res.json()
}

export async function searchSymbols(q: string): Promise<Array<{ code: string; name: string }>> {
  const res = await fetch(`${BASE}/api/search?q=${encodeURIComponent(q)}`)
  const data = await res.json()
  return data.results || []
}

export async function startAnalyze(body: {
  symbol: string
  query?: string
  mode?: Mode
}): Promise<{ task_id: string; symbol: string; mode: Mode; stream_url: string }> {
  const res = await fetch(`${BASE}/api/analyze`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    const detail = err.detail
    throw new Error(typeof detail === 'string' ? detail : detail?.msg || '启动分析失败')
  }
  return res.json()
}

export async function fetchResult(taskId: string) {
  const res = await fetch(`${BASE}/api/analyze/${taskId}`)
  if (!res.ok) throw new Error('获取结果失败')
  return res.json()
}

export async function screenStocks(strategy: string, limit = 20) {
  const res = await fetch(`${BASE}/api/screen?strategy=${strategy}&limit=${limit}`)
  if (!res.ok) throw new Error('选股失败')
  return res.json()
}

export async function fetchPositions() {
  const res = await fetch(`${BASE}/api/positions`)
  const data = await res.json()
  return data.positions || []
}

export async function addPosition(body: {
  symbol: string
  name?: string
  cost_price?: number
  shares?: number
  note?: string
}) {
  const res = await fetch(`${BASE}/api/positions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) throw new Error('添加持仓失败')
  return res.json()
}

export async function removePosition(symbol: string) {
  const res = await fetch(`${BASE}/api/positions/${symbol}`, { method: 'DELETE' })
  return res.json()
}

export async function fetchHistory(limit = 50) {
  const res = await fetch(`${BASE}/api/history?limit=${limit}`)
  const data = await res.json()
  return data.history || []
}

export async function addHistory(body: {
  symbol: string
  name?: string
  action?: string
  price?: number
  verdict?: string
  note?: string
}) {
  const res = await fetch(`${BASE}/api/history`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) throw new Error('添加历史失败')
  return res.json()
}

export function subscribeSSE(
  taskId: string,
  handlers: {
    onEvent: (e: StageEvent) => void
    onDone?: () => void
    onError?: (msg: string) => void
  },
): () => void {
  const es = new EventSource(`${BASE}/api/analyze/${taskId}/stream`)
  let closed = false

  const finish = () => {
    if (closed) return
    closed = true
    handlers.onDone?.()
    es.close()
  }

  const forward = (type: string) => (ev: MessageEvent) => {
    try {
      const data = JSON.parse(ev.data)

      if (type === 'ping') return

      if (type === 'snapshot') {
        if (data.status === 'failed' || data.error) {
          handlers.onError?.(data.error || '分析失败')
          handlers.onEvent({
            type: 'error',
            task_id: taskId,
            message: data.error || '分析失败',
          })
        }
        if (data.decision) {
          handlers.onEvent({
            type: 'decision',
            task_id: taskId,
            message: '已完成',
            decision: data.decision as Decision,
            progress: 1,
          })
        }
        if (Array.isArray(data.reports)) {
          for (const report of data.reports) {
            handlers.onEvent({
              type: 'agent_done',
              task_id: taskId,
              agent_id: report.agent_id,
              agent_name: report.agent_name,
              phase: report.phase,
              message: `${report.agent_name || report.agent_id} 报告已汇总`,
              report,
            })
          }
        }
        finish()
        return
      }

      if (type === 'done' || data.type === 'done') {
        finish()
        return
      }

      handlers.onEvent(data as StageEvent)
      if (data.type === 'error') {
        handlers.onError?.(data.message || '分析失败')
      }
    } catch {
      /* ignore */
    }
  }

  ;[
    'stage_start',
    'agent_start',
    'agent_done',
    'relay',
    'decision',
    'error',
    'done',
    'snapshot',
    'message',
    'ping',
  ].forEach((t) => es.addEventListener(t, forward(t)))

  es.onerror = () => {
    fetchResult(taskId)
      .then((data) => {
        if (data.status === 'failed' || data.error) {
          handlers.onError?.(data.error || '分析失败')
          finish()
        } else if (data.status === 'completed') {
          if (data.decision) {
            handlers.onEvent({
              type: 'decision',
              task_id: taskId,
              message: '已完成',
              decision: data.decision,
              progress: 1,
            })
          }
          finish()
        }
      })
      .catch(() => {})
  }

  return () => {
    closed = true
    es.close()
  }
}

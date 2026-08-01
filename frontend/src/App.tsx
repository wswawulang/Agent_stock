import { useEffect, useMemo, useRef, useState } from 'react'
import {
  addHistory,
  addPosition,
  fetchHealth,
  fetchHistory,
  fetchModes,
  fetchPositions,
  removePosition,
  resolveSymbol,
  screenStocks,
  searchSymbols,
  startAnalyze,
  subscribeSSE,
} from './api'
import {
  AGENT_META,
  MODE_AGENTS,
  PHASE_LABELS,
  STRATEGY_LABELS,
  type AgentReport,
  type AgentStatus,
  type Decision,
  type HistoryItem,
  type Mode,
  type ModeInfo,
  type Phase,
  type Position,
  type ScreenItem,
  type StockProfile,
  type Tab,
  type TimelineItem,
} from './types'

const DEFAULT_MODES: ModeInfo[] = [
  { mode: 'full', label: '完整分析', description: '12人全方位', headcount: 12, phases: ['P1', 'P2', 'P3', 'P4'] },
  { mode: 'quick', label: '快速分析', description: '3人速览', headcount: 3, phases: ['P1', 'P3'] },
  { mode: 'debate', label: '辩论模式', description: 'P2-P4决策', headcount: 8, phases: ['P2', 'P3', 'P4'] },
  { mode: 'risk', label: '风险诊断', description: '持仓风控', headcount: 8, phases: ['P1', 'P3', 'P4'] },
]

type AgentStateMap = Record<string, AgentStatus>

export default function App() {
  const [tab, setTab] = useState<Tab>('analyze')
  const [modes, setModes] = useState<ModeInfo[]>(DEFAULT_MODES)
  const [mode, setMode] = useState<Mode>('full')
  const [symbolInput, setSymbolInput] = useState('')
  const [resolvedSymbol, setResolvedSymbol] = useState<{ code: string; name: string } | null>(null)
  const [suggestions, setSuggestions] = useState<Array<{ code: string; name: string }>>([])
  const [showSuggestions, setShowSuggestions] = useState(false)
  const [query, setQuery] = useState('')
  const [running, setRunning] = useState(false)
  const [progress, setProgress] = useState(0)
  const [activePhase, setActivePhase] = useState<Phase | null>(null)
  const [donePhases, setDonePhases] = useState<Set<Phase>>(new Set())
  const [agentStatus, setAgentStatus] = useState<AgentStateMap>({})
  const [reports, setReports] = useState<AgentReport[]>([])
  const [timeline, setTimeline] = useState<TimelineItem[]>([])
  const [decision, setDecision] = useState<Decision | null>(null)
  const [error, setError] = useState('')
  const [deepseekReady, setDeepseekReady] = useState<boolean | null>(null)
  const unsubRef = useRef<(() => void) | null>(null)
  const searchTimeout = useRef<number | null>(null)

  // 选股
  const [strategy, setStrategy] = useState('momentum')
  const [screenItems, setScreenItems] = useState<ScreenItem[]>([])
  const [screenLoading, setScreenLoading] = useState(false)

  // 持仓
  const [positions, setPositions] = useState<Position[]>([])
  const [newPosition, setNewPosition] = useState({ symbol: '', cost_price: '', shares: '' })

  // 历史
  const [history, setHistory] = useState<HistoryItem[]>([])

  useEffect(() => {
    fetchModes().then(setModes).catch(() => setModes(DEFAULT_MODES))
    fetchHealth()
      .then((h) => {
        setDeepseekReady(h.deepseek)
        if (!h.deepseek) {
          setError(h.message || '未配置 DEEPSEEK_API_KEY，请在 .env 填写密钥后重启后端')
        }
      })
      .catch(() => {
        setDeepseekReady(false)
        setError('无法连接后端 http://127.0.0.1:8000 ，请先运行 start-backend.bat')
      })
    loadPositions()
    loadHistory()
    return () => unsubRef.current?.()
  }, [])

  const currentMode = useMemo(
    () => modes.find((m) => m.mode === mode) || DEFAULT_MODES[0],
    [modes, mode],
  )

  const agentsInMode = MODE_AGENTS[mode]

  const resetBoard = () => {
    setProgress(0)
    setActivePhase(null)
    setDonePhases(new Set())
    setReports([])
    setTimeline([])
    setDecision(null)
    setError('')
    const init: AgentStateMap = {}
    agentsInMode.forEach((id) => {
      init[id] = 'waiting'
    })
    setAgentStatus(init)
  }

  const pushTimeline = (message: string, type: string) => {
    setTimeline((prev) =>
      [
        {
          id: `${Date.now()}-${Math.random()}`,
          message,
          type,
          time: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
        },
        ...prev,
      ].slice(0, 40),
    )
  }

  // 输入联想
  const onSymbolInput = (val: string) => {
    setSymbolInput(val)
    setResolvedSymbol(null)
    if (searchTimeout.current) clearTimeout(searchTimeout.current)
    if (!val.trim()) {
      setSuggestions([])
      setShowSuggestions(false)
      return
    }
    searchTimeout.current = window.setTimeout(() => {
      searchSymbols(val.trim())
        .then((res) => {
          setSuggestions(res)
          setShowSuggestions(res.length > 0)
        })
        .catch(() => setSuggestions([]))
    }, 300)
  }

  const pickSuggestion = (item: { code: string; name: string }) => {
    setSymbolInput(`${item.name} ${item.code}`)
    setResolvedSymbol(item)
    setShowSuggestions(false)
  }

  const onAnalyze = async () => {
    if (!symbolInput.trim() || running) return
    unsubRef.current?.()
    resetBoard()
    setRunning(true)

    try {
      // 先解析代码/名称
      let code = symbolInput.trim()
      let name = ''
      if (!/^\d{6}$/.test(code)) {
        const resolved = await resolveSymbol(code)
        code = resolved.code
        name = resolved.name
        setResolvedSymbol(resolved)
      } else if (resolvedSymbol) {
        name = resolvedSymbol.name
      }

      const res = await startAnalyze({
        symbol: code,
        query: query.trim() || undefined,
        mode,
      })
      pushTimeline(`主理人已创建任务 ${name || res.symbol} · ${res.mode}`, 'relay')

      unsubRef.current = subscribeSSE(res.task_id, {
        onEvent: (e) => {
          if (typeof e.progress === 'number') setProgress(e.progress)
          if (e.phase) setActivePhase(e.phase)
          if (e.message) pushTimeline(e.message, e.type)

          if (e.type === 'agent_start' && e.agent_id && e.agent_id !== 'orchestrator') {
            setAgentStatus((s) => ({ ...s, [e.agent_id!]: 'running' }))
          }
          if (e.type === 'agent_done' && e.agent_id) {
            setAgentStatus((s) => ({ ...s, [e.agent_id!]: 'done' }))
            if (e.report) {
              setReports((prev) => {
                const others = prev.filter((r) => r.agent_id !== e.report!.agent_id)
                return [...others, e.report!]
              })
            }
          }
          if (e.type === 'stage_start' && e.phase) {
            const order: Phase[] = currentMode.phases
            const idx = order.indexOf(e.phase)
            if (idx > 0) {
              setDonePhases((prev) => {
                const next = new Set(prev)
                order.slice(0, idx).forEach((p) => next.add(p))
                return next
              })
            }
          }
          if (e.type === 'decision' && e.decision) {
            setDecision(e.decision)
            setDonePhases(new Set(currentMode.phases))
            setActivePhase(null)
            setProgress(1)  // 决策时进度拉满
            // 沉淀到历史
            addHistory({
              symbol: code,
              name: name || code,
              action: 'analyze',
              verdict: e.decision.verdict,
              note: e.decision.rationale?.slice(0, 100),
            }).then(loadHistory)
          }
          if (e.type === 'error') {
            setError(e.message || '分析失败')
          }
        },
        onDone: () => setRunning(false),
        onError: (msg) => {
          setError(msg)
          setRunning(false)
        },
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : '启动失败')
      setRunning(false)
    }
  }

  // 选股
  const onScreen = async () => {
    setScreenLoading(true)
    setError('')
    try {
      const data = await screenStocks(strategy, 20)
      setScreenItems(data.items || [])
    } catch (err) {
      setError(err instanceof Error ? err.message : '选股失败')
    } finally {
      setScreenLoading(false)
    }
  }

  // 持仓
  const loadPositions = () => {
    fetchPositions().then(setPositions).catch(() => setPositions([]))
  }

  const onAddPosition = async () => {
    if (!newPosition.symbol.trim()) return
    try {
      await addPosition({
        symbol: newPosition.symbol.trim(),
        cost_price: newPosition.cost_price ? parseFloat(newPosition.cost_price) : undefined,
        shares: newPosition.shares ? parseFloat(newPosition.shares) : undefined,
      })
      setNewPosition({ symbol: '', cost_price: '', shares: '' })
      loadPositions()
    } catch (err) {
      setError(err instanceof Error ? err.message : '添加失败')
    }
  }

  const onRemovePosition = async (symbol: string) => {
    await removePosition(symbol)
    loadPositions()
  }

  // 历史
  const loadHistory = () => {
    fetchHistory(50).then(setHistory).catch(() => setHistory([]))
  }

  return (
    <div className="app">
      <nav className="navbar">
        <div className="logo">
          <div className="logo-icon">📊</div>
          <span>交易分析团队</span>
        </div>
        <div className="tabs">
          <button className={`tab ${tab === 'analyze' ? 'active' : ''}`} onClick={() => setTab('analyze')}>
            分析
          </button>
          <button className={`tab ${tab === 'screen' ? 'active' : ''}`} onClick={() => setTab('screen')}>
            选股
          </button>
          <button className={`tab ${tab === 'portfolio' ? 'active' : ''}`} onClick={() => setTab('portfolio')}>
            持仓
          </button>
          <button className={`tab ${tab === 'history' ? 'active' : ''}`} onClick={() => setTab('history')}>
            历史
          </button>
        </div>
      </nav>

      {error && <div className="error-banner">{error}</div>}

      {tab === 'analyze' && (
        <>
          <header className="hero">
            <h1>多方博弈 · 逼近真相</h1>
            <p>主理人中转 · 13 Agent 协作 · A股智能分析</p>
          </header>

          <section className="card compose">
            <div className="mode-grid">
              {modes.map((m) => (
                <button
                  key={m.mode}
                  type="button"
                  className={`mode-card ${mode === m.mode ? 'active' : ''}`}
                  onClick={() => !running && setMode(m.mode)}
                >
                  <div className="mode-name">{m.label}</div>
                  <div className="mode-desc">{m.description}</div>
                </button>
              ))}
            </div>

            <div className="search-box">
              <div className="search-input-wrap">
                <input
                  className="search-input"
                  value={symbolInput}
                  onChange={(e) => onSymbolInput(e.target.value)}
                  onFocus={() => suggestions.length > 0 && setShowSuggestions(true)}
                  onBlur={() => setTimeout(() => setShowSuggestions(false), 200)}
                  placeholder="输入股票代码或名称，如 600519 或 茅台"
                  disabled={running}
                />
                {showSuggestions && suggestions.length > 0 && (
                  <div className="suggestions">
                    {suggestions.map((s) => (
                      <div key={s.code} className="suggestion-item" onClick={() => pickSuggestion(s)}>
                        <span className="name">{s.name}</span>
                        <span className="code">{s.code}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
              <input
                className="search-input"
                style={{ maxWidth: 280 }}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="可选：帮我分析 / 快速看看"
                disabled={running}
              />
              <button
                className="btn"
                type="button"
                onClick={onAnalyze}
                disabled={running || !symbolInput.trim() || deepseekReady === false}
              >
                {running ? '分析中…' : '开始分析'}
              </button>
            </div>

            {deepseekReady === false && (
              <p style={{ margin: 0, fontSize: '0.88rem', color: 'var(--text-secondary)' }}>
                请在项目根目录或 backend/.env 设置 DEEPSEEK_API_KEY，保存后重启后端再分析
              </p>
            )}

            <div className="progress-bar" aria-hidden>
              <span style={{ width: `${Math.round(progress * 100)}%` }} />
            </div>
          </section>

          <div className="layout">
            <section className="card">
              <h2 className="card-title">五阶段流水线</h2>
              <div className="pipeline">
                {currentMode.phases.map((phase) => {
                  const phaseAgents = agentsInMode.filter((id) => AGENT_META[id]?.phase === phase)
                  const isActive = activePhase === phase
                  const isDone = donePhases.has(phase)
                  return (
                    <div key={phase} className={`phase ${isActive ? 'active' : ''} ${isDone ? 'done' : ''}`}>
                      <div className="phase-head">
                        <div className="phase-name">
                          {phase} · {PHASE_LABELS[phase]}
                        </div>
                        <div className="phase-badge">{isDone ? '完成' : isActive ? '进行中' : '等待'}</div>
                      </div>
                      <div className="agents">
                        {phaseAgents.map((id) => {
                          const st = agentStatus[id] || 'idle'
                          const label = st === 'running' ? '工作中' : st === 'done' ? '已提交' : '待命'
                          return (
                            <div key={id} className={`agent-card ${st}`}>
                              <div className="name">{AGENT_META[id]?.short || id}</div>
                              <div className="status">{label}</div>
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  )
                })}
              </div>
            </section>

            <section className="card">
              <h2 className="card-title">主理人中转</h2>
              <div className="timeline">
                {timeline.length === 0 ? (
                  <div className="empty">输入标的后开始，主理人将调度全队</div>
                ) : (
                  timeline.map((t) => (
                    <div key={t.id} className="timeline-item">
                      <strong>{t.time}</strong>
                      {t.message}
                    </div>
                  ))
                )}
              </div>

              {decision && (
                <div className={`decision-card verdict-${decision.verdict.toLowerCase()}`}>
                  <div className="verdict-icon">
                    {decision.verdict === 'BUY' && '📈'}
                    {decision.verdict === 'SELL' && '📉'}
                    {decision.verdict === 'HOLD' && '⏸️'}
                    {decision.verdict === 'PASS' && '⛔'}
                  </div>
                  <div className={`verdict ${decision.verdict}`}>{decision.verdict}</div>
                  <p className="rationale">{decision.rationale}</p>
                  <div className="decision-meta">
                    {decision.position_pct != null && <span>仓位 {decision.position_pct}%</span>}
                    {decision.trade_plan?.entry_price != null && <span>入场 {decision.trade_plan.entry_price}</span>}
                    {decision.trade_plan?.target_price != null && <span>目标 {decision.trade_plan.target_price}</span>}
                    {decision.trade_plan?.stop_loss != null && <span>止损 {decision.trade_plan.stop_loss}</span>}
                    {decision.trade_plan?.risk_reward != null && (
                      <span>R-R 1:{decision.trade_plan.risk_reward.toFixed(2)}</span>
                    )}
                  </div>
                </div>
              )}

              <h2 className="card-title">成员报告</h2>
              <div className="reports">
                {reports.length === 0 ? (
                  <div className="empty">报告将经主理人汇总后显示</div>
                ) : (
                  // 按阶段正序：P1 → P2 → P3 → P4
                  [...reports]
                    .sort((a, b) => {
                      const order = { P1: 0, P2: 1, P3: 2, P4: 3 }
                      return (order[a.phase] || 0) - (order[b.phase] || 0)
                    })
                    .map((r) => (
                    <details key={r.agent_id + (r.created_at || '')} className="report">
                      <summary>
                        <span>
                          {r.agent_name}
                          {r.verdict ? ` · ${r.verdict}` : ''}
                        </span>
                        <span className="chip">{r.phase}</span>
                      </summary>
                      <div className="body">
                        {r.summary && (
                          <p>
                            <strong>摘要</strong>：{r.summary}
                          </p>
                        )}
                        {r.content}
                      </div>
                    </details>
                  ))
                )}
              </div>
            </section>
          </div>
        </>
      )}

      {tab === 'screen' && (
        <section className="card">
          <h2 className="card-title">智能选股</h2>
          <div style={{ display: 'flex', gap: 12, marginBottom: 20, alignItems: 'center' }}>
            <select
              className="search-input"
              style={{ maxWidth: 200, height: 44 }}
              value={strategy}
              onChange={(e) => setStrategy(e.target.value)}
            >
              {Object.entries(STRATEGY_LABELS).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <button className="btn" style={{ height: 44 }} onClick={onScreen} disabled={screenLoading}>
              {screenLoading ? '筛选中…' : '开始筛选'}
            </button>
          </div>
          <div className="screen-grid">
            {screenItems.length === 0 ? (
              <div className="empty">选择策略后点击筛选</div>
            ) : (
              screenItems.map((item) => (
                <div
                  key={item.code}
                  className="screen-item"
                  onClick={() => {
                    setSymbolInput(`${item.name} ${item.code}`)
                    setResolvedSymbol({ code: item.code, name: item.name })
                    setTab('analyze')
                  }}
                >
                  <div className="head">
                    <div>
                      <div className="name">{item.name}</div>
                      <div className="code">{item.code}</div>
                    </div>
                    <div className="score">{item.score.toFixed(0)}</div>
                  </div>
                  <div style={{ fontSize: '0.9rem', color: 'var(--text-secondary)' }}>
                    {item.price && `¥${item.price.toFixed(2)}`}
                    {item.change_pct != null && ` · ${item.change_pct > 0 ? '+' : ''}${item.change_pct.toFixed(2)}%`}
                  </div>
                  <ProfileInfo item={item} compact />
                  {item.reasons.length > 0 && (
                    <div className="reasons">
                      {item.reasons.map((r, i) => (
                        <span key={i} className="reason">
                          {r}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </section>
      )}

      {tab === 'portfolio' && (
        <section className="card">
          <h2 className="card-title">我的持仓</h2>
          <div style={{ display: 'flex', gap: 12, marginBottom: 20 }}>
            <input
              className="search-input"
              style={{ height: 44 }}
              placeholder="股票代码"
              value={newPosition.symbol}
              onChange={(e) => setNewPosition({ ...newPosition, symbol: e.target.value })}
            />
            <input
              className="search-input"
              style={{ height: 44, maxWidth: 140 }}
              placeholder="成本价"
              type="number"
              value={newPosition.cost_price}
              onChange={(e) => setNewPosition({ ...newPosition, cost_price: e.target.value })}
            />
            <input
              className="search-input"
              style={{ height: 44, maxWidth: 140 }}
              placeholder="股数"
              type="number"
              value={newPosition.shares}
              onChange={(e) => setNewPosition({ ...newPosition, shares: e.target.value })}
            />
            <button className="btn" style={{ height: 44 }} onClick={onAddPosition}>
              添加
            </button>
          </div>
          <div className="list">
            {positions.length === 0 ? (
              <div className="empty">暂无持仓</div>
            ) : (
              positions.map((p) => (
                <div key={p.id} className="list-item">
                  <div className="info">
                    <div className="name">
                      {p.name} <span style={{ color: 'var(--text-secondary)', fontSize: '0.85rem' }}>{p.symbol}</span>
                    </div>
                    <div className="meta">
                      {p.cost_price && `成本 ¥${p.cost_price}`}
                      {p.shares && ` · ${p.shares}股`}
                      {p.note && ` · ${p.note}`}
                    </div>
                    <ProfileInfo item={p} />
                  </div>
                  <div className="actions">
                    <button
                      className="btn btn-secondary"
                      style={{ height: 36, padding: '0 16px', fontSize: '0.85rem' }}
                      onClick={() => {
                        setSymbolInput(`${p.name} ${p.symbol}`)
                        setResolvedSymbol({ code: p.symbol, name: p.name })
                        setMode('risk')
                        setTab('analyze')
                      }}
                    >
                      诊断
                    </button>
                    <button
                      className="btn btn-secondary"
                      style={{ height: 36, padding: '0 16px', fontSize: '0.85rem' }}
                      onClick={() => onRemovePosition(p.symbol)}
                    >
                      删除
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      )}

      {tab === 'history' && (
        <section className="card">
          <h2 className="card-title">历史购票沉淀</h2>
          <div className="list">
            {history.length === 0 ? (
              <div className="empty">暂无历史记录</div>
            ) : (
              history.map((h) => (
                <div key={h.id} className="list-item">
                  <div className="info">
                    <div className="name">
                      {h.name} <span style={{ color: 'var(--text-secondary)', fontSize: '0.85rem' }}>{h.symbol}</span>
                    </div>
                    <div className="meta">
                      {h.action === 'analyze' && '分析'}
                      {h.action === 'buy' && '买入'}
                      {h.action === 'sell' && '卖出'}
                      {h.action === 'watch' && '关注'}
                      {h.verdict && ` · ${h.verdict}`}
                      {h.price && ` · ¥${h.price}`}
                      {h.note && ` · ${h.note}`}
                    </div>
                    <div className="meta" style={{ fontSize: '0.78rem', marginTop: 4 }}>
                      {h.created_at ? new Date(h.created_at).toLocaleString('zh-CN') : ''}
                    </div>
                    <ProfileInfo item={h} />
                  </div>
                  <div className="actions">
                    <button
                      className="btn btn-secondary"
                      style={{ height: 36, padding: '0 16px', fontSize: '0.85rem' }}
                      onClick={() => {
                        setSymbolInput(`${h.name} ${h.symbol}`)
                        setResolvedSymbol({ code: h.symbol, name: h.name })
                        setTab('analyze')
                      }}
                    >
                      再分析
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      )}
    </div>
  )
}

/** 公司资料展示：行业/概念标签 + 题材 + 主营业务 */
function ProfileInfo({ item, compact }: { item: StockProfile; compact?: boolean }) {
  const concepts = (item.concepts || []).slice(0, compact ? 4 : 8)
  const themes = (item.themes || []).slice(0, 3)
  const hasAny = item.industry || concepts.length > 0 || themes.length > 0 || item.main_business
  if (!hasAny) return null
  return (
    <div className="profile-info">
      {(item.industry || concepts.length > 0) && (
        <div className="tags">
          {item.industry && <span className="tag tag-industry">{item.industry}</span>}
          {concepts.map((c) => (
            <span key={c} className="tag">
              {c}
            </span>
          ))}
        </div>
      )}
      {themes.length > 0 && <div className="biz-line">题材：{themes.join('、')}</div>}
      {item.main_business && <div className="biz-line">主营：{item.main_business}</div>}
    </div>
  )
}

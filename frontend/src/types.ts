export type Mode = 'full' | 'quick' | 'debate' | 'risk'
export type Phase = 'P1' | 'P2' | 'P3' | 'P4'
export type Verdict = 'BUY' | 'SELL' | 'HOLD' | 'PASS'
export type AgentStatus = 'idle' | 'running' | 'done' | 'waiting'
export type Tab = 'analyze' | 'screen' | 'portfolio' | 'history'

export interface ModeInfo {
  mode: Mode
  label: string
  description: string
  headcount: number
  phases: Phase[]
}

export interface TradePlan {
  entry_price?: number | null
  target_price?: number | null
  stop_loss?: number | null
  position_pct?: number | null
  risk_reward?: number | null
  passed?: boolean
  note?: string
}

export interface Decision {
  verdict: Verdict
  position_pct?: number | null
  trade_plan?: TradePlan | null
  rationale: string
  decided_by: string
}

export interface AgentReport {
  agent_id: string
  agent_name: string
  phase: Phase
  summary: string
  content: string
  verdict?: Verdict | null
  confidence?: number | null
  extras?: Record<string, unknown>
  created_at?: string
}

export interface StageEvent {
  type: string
  task_id: string
  phase?: Phase
  agent_id?: string
  agent_name?: string
  message: string
  report?: AgentReport
  decision?: Decision
  progress?: number
  timestamp?: string
}

export interface TimelineItem {
  id: string
  message: string
  time: string
  type: string
}

export interface StockProfile {
  industry?: string | null
  concepts?: string[]
  themes?: string[]
  main_business?: string | null
}

export interface ScreenItem extends StockProfile {
  code: string
  name: string
  price?: number
  change_pct?: number
  score: number
  reasons: string[]
  snapshot?: {
    technical?: string
    pe?: number
    roe?: number
    main_net?: number
  }
}

export interface Position extends StockProfile {
  id: string
  symbol: string
  name: string
  cost_price?: number
  shares?: number
  note?: string
  created_at?: string
  updated_at?: string
}

export interface HistoryItem extends StockProfile {
  id: string
  symbol: string
  name: string
  action: string
  price?: number
  verdict?: string
  note?: string
  created_at?: string
}

export const AGENT_META: Record<string, { name: string; phase: Phase; short: string }> = {
  tech: { name: '技术分析师', phase: 'P1', short: '技术' },
  fundamental: { name: '基本面分析师', phase: 'P1', short: '基本面' },
  news: { name: '新闻分析师', phase: 'P1', short: '新闻' },
  sentiment: { name: '情绪分析师', phase: 'P1', short: '情绪' },
  bull: { name: '多头研究员', phase: 'P2', short: '多头' },
  bear: { name: '空头研究员', phase: 'P2', short: '空头' },
  research_lead: { name: '研究主管', phase: 'P2', short: '研究主管' },
  trader: { name: '交易员', phase: 'P3', short: '交易员' },
  risk_aggressive: { name: '激进风险分析师', phase: 'P4', short: '激进' },
  risk_conservative: { name: '保守风险分析师', phase: 'P4', short: '保守' },
  risk_neutral: { name: '中性风险分析师', phase: 'P4', short: '中性' },
  risk_lead: { name: '风险主管', phase: 'P4', short: '风险主管' },
}

export const MODE_AGENTS: Record<Mode, string[]> = {
  full: [
    'tech',
    'fundamental',
    'news',
    'sentiment',
    'bull',
    'bear',
    'research_lead',
    'trader',
    'risk_aggressive',
    'risk_conservative',
    'risk_neutral',
    'risk_lead',
  ],
  quick: ['tech', 'fundamental', 'trader'],
  debate: [
    'bull',
    'bear',
    'research_lead',
    'trader',
    'risk_aggressive',
    'risk_conservative',
    'risk_neutral',
    'risk_lead',
  ],
  risk: [
    'tech',
    'news',
    'sentiment',
    'trader',
    'risk_aggressive',
    'risk_conservative',
    'risk_neutral',
    'risk_lead',
  ],
}

export const PHASE_LABELS: Record<Phase, string> = {
  P1: '数据收集',
  P2: '串行辩论',
  P3: '交易执行',
  P4: '风险评估',
}

export const STRATEGY_LABELS: Record<string, string> = {
  momentum: '动量',
  value: '价值',
  fund_flow: '资金流',
  balanced: '均衡',
}

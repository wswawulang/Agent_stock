"""请求、报告与决策数据结构。"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class Mode(str, Enum):
    """四种工作模式。"""

    FULL = "full"  # 完整分析
    QUICK = "quick"  # 快速分析
    DEBATE = "debate"  # 辩论模式
    RISK = "risk"  # 风险诊断


class Phase(str, Enum):
    """流水线阶段。"""

    P1 = "P1"  # 数据收集
    P2 = "P2"  # 串行辩论
    P3 = "P3"  # 交易员
    P4 = "P4"  # 风险评估


class Verdict(str, Enum):
    """投资结论。"""

    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"
    PASS = "PASS"  # 交易员因 R-R 不足放弃


class AgentId(str, Enum):
    """团队成员（含主理人）。"""

    ORCHESTRATOR = "orchestrator"  # 主理人
    TECH = "tech"  # 技术分析师
    FUNDAMENTAL = "fundamental"  # 基本面分析师
    NEWS = "news"  # 新闻分析师
    SENTIMENT = "sentiment"  # 情绪分析师
    BULL = "bull"  # 多头研究员
    BEAR = "bear"  # 空头研究员
    RESEARCH_LEAD = "research_lead"  # 研究主管
    TRADER = "trader"  # 交易员
    RISK_AGGRESSIVE = "risk_aggressive"  # 激进风险分析师
    RISK_CONSERVATIVE = "risk_conservative"  # 保守风险分析师
    RISK_NEUTRAL = "risk_neutral"  # 中性风险分析师
    RISK_LEAD = "risk_lead"  # 风险主管


AGENT_LABELS: Dict[AgentId, str] = {
    AgentId.ORCHESTRATOR: "主理人",
    AgentId.TECH: "技术分析师",
    AgentId.FUNDAMENTAL: "基本面分析师",
    AgentId.NEWS: "新闻分析师",
    AgentId.SENTIMENT: "情绪分析师",
    AgentId.BULL: "多头研究员",
    AgentId.BEAR: "空头研究员",
    AgentId.RESEARCH_LEAD: "研究主管",
    AgentId.TRADER: "交易员",
    AgentId.RISK_AGGRESSIVE: "激进风险分析师",
    AgentId.RISK_CONSERVATIVE: "保守风险分析师",
    AgentId.RISK_NEUTRAL: "中性风险分析师",
    AgentId.RISK_LEAD: "风险主管",
}


class AnalyzeRequest(BaseModel):
    """发起分析请求。"""

    symbol: str = Field(..., description="股票代码，如 600519")
    query: str = Field("", description="自然语言需求，用于意图路由")
    mode: Optional[Mode] = Field(None, description="显式指定模式；为空则按 query 推断")
    existing_reports: Optional[Dict[str, Any]] = Field(
        None, description="辩论模式可传入已有 P1 报告"
    )
    position_info: Optional[Dict[str, Any]] = Field(
        None, description="风险诊断可传入持仓信息"
    )


class AgentReport(BaseModel):
    """单个 Agent 的结构化报告。"""

    agent_id: AgentId
    agent_name: str
    phase: Phase
    summary: str = ""
    content: str = ""
    verdict: Optional[Verdict] = None
    confidence: Optional[float] = None
    extras: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=datetime.now)


class TradePlan(BaseModel):
    """交易员输出的参数计划。"""

    entry_price: Optional[float] = None
    target_price: Optional[float] = None
    stop_loss: Optional[float] = None
    position_pct: Optional[float] = None  # 建议仓位百分比 0-100
    risk_reward: Optional[float] = None  # 风险回报比，如 2.0 表示 1:2
    passed: bool = False  # True 表示因 R-R 不足 PASS
    note: str = ""


class Decision(BaseModel):
    """最终决策。"""

    verdict: Verdict
    position_pct: Optional[float] = None
    trade_plan: Optional[TradePlan] = None
    rationale: str = ""
    decided_by: AgentId = AgentId.RISK_LEAD


class StageEvent(BaseModel):
    """SSE 推送的阶段事件。"""

    type: str  # stage_start / agent_start / agent_done / relay / decision / error / done
    task_id: str
    phase: Optional[Phase] = None
    agent_id: Optional[AgentId] = None
    agent_name: Optional[str] = None
    message: str = ""
    report: Optional[AgentReport] = None
    decision: Optional[Decision] = None
    progress: float = 0.0
    timestamp: datetime = Field(default_factory=datetime.now)


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class AnalyzeResult(BaseModel):
    """任务完整结果快照。"""

    task_id: str
    symbol: str
    symbol_name: str = ""
    mode: Mode
    status: TaskStatus = TaskStatus.PENDING
    reports: List[AgentReport] = Field(default_factory=list)
    decision: Optional[Decision] = None
    market_snapshot: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.now)
    finished_at: Optional[datetime] = None

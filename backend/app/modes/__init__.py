"""四种工作模式调度表。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from app.models.schemas import AgentId, Mode, Phase


@dataclass(frozen=True)
class ModePlan:
    """单个模式的阶段与参与者。"""

    mode: Mode
    label: str
    description: str
    phases: Sequence[Phase]
    agents_by_phase: Dict[Phase, Sequence[AgentId]]
    headcount: int  # 不含主理人


MODE_PLANS: Dict[Mode, ModePlan] = {
    Mode.FULL: ModePlan(
        mode=Mode.FULL,
        label="完整分析",
        description="全方位评估，12人，P1→P2→P3→P4",
        phases=(Phase.P1, Phase.P2, Phase.P3, Phase.P4),
        agents_by_phase={
            Phase.P1: (
                AgentId.TECH,
                AgentId.FUNDAMENTAL,
                AgentId.NEWS,
                AgentId.SENTIMENT,
            ),
            Phase.P2: (AgentId.BULL, AgentId.BEAR, AgentId.RESEARCH_LEAD),
            Phase.P3: (AgentId.TRADER,),
            Phase.P4: (
                AgentId.RISK_AGGRESSIVE,
                AgentId.RISK_CONSERVATIVE,
                AgentId.RISK_NEUTRAL,
                AgentId.RISK_LEAD,
            ),
        },
        headcount=12,
    ),
    Mode.QUICK: ModePlan(
        mode=Mode.QUICK,
        label="快速分析",
        description="技术+基本面+交易员，3人，耗时短",
        phases=(Phase.P1, Phase.P3),
        agents_by_phase={
            Phase.P1: (AgentId.TECH, AgentId.FUNDAMENTAL),
            Phase.P3: (AgentId.TRADER,),
        },
        headcount=3,
    ),
    Mode.DEBATE: ModePlan(
        mode=Mode.DEBATE,
        label="辩论模式",
        description="已有报告时做决策，8人，仅P2-P4",
        phases=(Phase.P2, Phase.P3, Phase.P4),
        agents_by_phase={
            Phase.P2: (AgentId.BULL, AgentId.BEAR, AgentId.RESEARCH_LEAD),
            Phase.P3: (AgentId.TRADER,),
            Phase.P4: (
                AgentId.RISK_AGGRESSIVE,
                AgentId.RISK_CONSERVATIVE,
                AgentId.RISK_NEUTRAL,
                AgentId.RISK_LEAD,
            ),
        },
        headcount=8,
    ),
    Mode.RISK: ModePlan(
        mode=Mode.RISK,
        label="风险诊断",
        description="持仓后风控，侧重风险，8人",
        phases=(Phase.P1, Phase.P3, Phase.P4),
        agents_by_phase={
            Phase.P1: (AgentId.TECH, AgentId.NEWS, AgentId.SENTIMENT),
            Phase.P3: (AgentId.TRADER,),
            Phase.P4: (
                AgentId.RISK_AGGRESSIVE,
                AgentId.RISK_CONSERVATIVE,
                AgentId.RISK_NEUTRAL,
                AgentId.RISK_LEAD,
            ),
        },
        headcount=8,
    ),
}


def infer_mode(query: str, explicit: Optional[Mode] = None) -> Mode:
    """根据自然语言意图推断模式；显式指定优先。"""
    if explicit is not None:
        return explicit
    q = (query or "").strip().lower()
    if not q:
        return Mode.FULL

    # 快速
    if any(k in q for k in ("快速", "简单分析", "简单看看", "快速看看", "速览")):
        return Mode.QUICK
    # 风险诊断
    if any(k in q for k in ("风险", "风控", "持仓", "诊断", "仓位风险")):
        return Mode.RISK
    # 辩论（已有数据只要决策）
    if any(k in q for k in ("辩论", "只要决策", "已有报告", "已有数据", "直接决策")):
        return Mode.DEBATE
    # 完整
    if any(k in q for k in ("帮我分析", "该不该买", "全面", "完整", "深度")):
        return Mode.FULL

    return Mode.FULL


def get_mode_plan(mode: Mode) -> ModePlan:
    return MODE_PLANS[mode]


def list_modes() -> List[Dict[str, object]]:
    return [
        {
            "mode": p.mode.value,
            "label": p.label,
            "description": p.description,
            "headcount": p.headcount,
            "phases": [ph.value for ph in p.phases],
        }
        for p in MODE_PLANS.values()
    ]

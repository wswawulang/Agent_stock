"""Agent 基类。"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from app.llm.deepseek import DeepSeekClient
from app.models.schemas import (
    AGENT_LABELS,
    AgentId,
    AgentReport,
    Phase,
    TradePlan,
    Verdict,
)

logger = logging.getLogger(__name__)


class BaseAgent:
    """所有分析 Agent 的基类；不得与其他 Agent 直连。"""

    agent_id: AgentId
    phase: Phase
    system_prompt: str

    def __init__(self, llm: DeepSeekClient) -> None:
        self.llm = llm

    @property
    def name(self) -> str:
        return AGENT_LABELS[self.agent_id]

    async def run(self, context: Dict[str, Any]) -> AgentReport:
        """执行分析并返回结构化报告。"""
        user_prompt = self.build_user_prompt(context)
        data = await self.llm.chat_json(self.system_prompt, user_prompt)
        return self.to_report(data, context)

    def build_user_prompt(self, context: Dict[str, Any]) -> str:
        symbol = context.get("symbol", "")
        name = context.get("symbol_name", "")
        payload = {
            "symbol": symbol,
            "symbol_name": name,
            "market_data": context.get("market_slice", {}),
            "relayed_reports": context.get("relayed_reports", []),
            "investment_plan": context.get("investment_plan"),
            "trade_plan": context.get("trade_plan"),
            "position_info": context.get("position_info"),
            "extra_instruction": context.get("extra_instruction", ""),
        }
        return (
            f"请分析 A 股标的 {symbol}（{name}）。\n"
            f"以下为经主理人中转后的上下文 JSON：\n"
            f"{json.dumps(payload, ensure_ascii=False, default=str)}"
        )

    def to_report(self, data: Dict[str, Any], context: Dict[str, Any]) -> AgentReport:
        verdict = _parse_verdict(data.get("verdict"))
        extras = dict(data.get("extras") or {})
        # 交易员特殊字段
        if self.agent_id == AgentId.TRADER:
            extras["trade_plan"] = _extract_trade_plan(data).model_dump()
        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.name,
            phase=self.phase,
            summary=str(data.get("summary") or data.get("结论") or "")[:800],
            content=str(data.get("content") or data.get("分析") or data.get("summary") or ""),
            verdict=verdict,
            confidence=_parse_float(data.get("confidence")),
            extras=extras,
        )


def _parse_verdict(v: Any) -> Optional[Verdict]:
    if v is None:
        return None
    s = str(v).upper().strip()
    for item in Verdict:
        if item.value == s:
            return item
    mapping = {"买入": Verdict.BUY, "卖出": Verdict.SELL, "持有": Verdict.HOLD, "放弃": Verdict.PASS}
    return mapping.get(str(v).strip())


def _parse_float(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _extract_trade_plan(data: Dict[str, Any]) -> TradePlan:
    """从交易员 JSON 中提取交易参数，并执行 R-R < 1:1 则 PASS。"""
    entry = _parse_float(data.get("entry_price"))
    target = _parse_float(data.get("target_price"))
    stop = _parse_float(data.get("stop_loss"))
    pos = _parse_float(data.get("position_pct"))
    rr = _parse_float(data.get("risk_reward"))
    note = str(data.get("note") or data.get("summary") or "")

    # 若未给 rr 则自行计算
    if rr is None and entry and target and stop and entry != stop:
        risk = abs(entry - stop)
        reward = abs(target - entry)
        if risk > 0:
            rr = reward / risk

    passed = False
    verdict = _parse_verdict(data.get("verdict"))
    if rr is not None and rr < 1.0:
        passed = True
        verdict = Verdict.PASS
        note = (note + " | ").lstrip(" |") + "风险回报比低于1:1，交易PASS"
    if str(data.get("verdict", "")).upper() == "PASS":
        passed = True

    plan = TradePlan(
        entry_price=entry,
        target_price=target,
        stop_loss=stop,
        position_pct=pos,
        risk_reward=rr,
        passed=passed,
        note=note,
    )
    # 把 verdict 写回 data 供 to_report 使用
    if passed:
        data["verdict"] = Verdict.PASS.value
    elif verdict:
        data["verdict"] = verdict.value
    return plan

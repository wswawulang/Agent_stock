"""主理人：不做分析，只负责调度、传递信息、编排报告。"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional
from uuid import uuid4

from app.agents.roles import build_agent_registry
from app.bus.message_bus import MessageBus
from app.data.hub import DataHub, normalize_symbol
from app.llm.deepseek import DeepSeekClient
from app.modes import ModePlan, get_mode_plan, infer_mode
from app.models.schemas import (
    AGENT_LABELS,
    AgentId,
    AgentReport,
    AnalyzeRequest,
    AnalyzeResult,
    Decision,
    Mode,
    Phase,
    StageEvent,
    TaskStatus,
    TradePlan,
    Verdict,
)

logger = logging.getLogger(__name__)

EventHandler = Callable[[StageEvent], Awaitable[None]]


class Orchestrator:
    """编排层主理人。"""

    def __init__(
        self,
        llm: Optional[DeepSeekClient] = None,
        data_hub: Optional[DataHub] = None,
    ) -> None:
        self.llm = llm or DeepSeekClient()
        self.data_hub = data_hub or DataHub()
        self.agents = build_agent_registry(self.llm)
        self.tasks: Dict[str, AnalyzeResult] = {}

    async def run(
        self,
        request: AnalyzeRequest,
        on_event: Optional[EventHandler] = None,
        task_id: Optional[str] = None,
    ) -> AnalyzeResult:
        """执行一次完整流水线。"""
        task_id = task_id or str(uuid4())
        symbol = normalize_symbol(request.symbol)
        mode = infer_mode(request.query, request.mode)
        plan = get_mode_plan(mode)

        result = AnalyzeResult(
            task_id=task_id,
            symbol=symbol,
            mode=mode,
            status=TaskStatus.RUNNING,
        )
        self.tasks[task_id] = result

        async def emit(**kwargs: Any) -> None:
            event = StageEvent(task_id=task_id, **kwargs)
            if on_event:
                await on_event(event)

        try:
            if not self.llm.available:
                raise RuntimeError("未配置 DEEPSEEK_API_KEY，请在 .env 中填写后重启服务")

            await emit(
                type="stage_start",
                message=f"主理人启动「{plan.label}」模式，标的 {symbol}",
                progress=0.02,
            )

            # 拉取市场数据（辩论模式若已有报告可弱化，但仍尽量拉行情供交易员）
            snapshot = await self.data_hub.fetch_snapshot(symbol)
            result.symbol_name = str(snapshot.get("name") or symbol)
            result.market_snapshot = {
                "quote": snapshot.get("quote"),
                "fetched_at": snapshot.get("fetched_at"),
                "errors": snapshot.get("errors"),
            }

            await emit(
                type="relay",
                agent_id=AgentId.ORCHESTRATOR,
                agent_name="主理人",
                message=f"主理人已汇总市场数据：{result.symbol_name}（{symbol}）",
                progress=0.08,
            )

            bus = MessageBus()
            bus.subscribe(self._bus_to_events(task_id, on_event))

            reports_by_agent: Dict[AgentId, AgentReport] = {}

            # 辩论模式：注入已有 P1 报告
            if mode == Mode.DEBATE and request.existing_reports:
                for key, val in request.existing_reports.items():
                    try:
                        aid = AgentId(key)
                    except ValueError:
                        continue
                    if isinstance(val, dict):
                        rep = AgentReport(
                            agent_id=aid,
                            agent_name=AGENT_LABELS.get(aid, key),
                            phase=Phase.P1,
                            summary=str(val.get("summary", "")),
                            content=str(val.get("content", "")),
                            extras=val.get("extras") or {},
                        )
                        reports_by_agent[aid] = rep
                        result.reports.append(rep)

            total_agents = sum(len(plan.agents_by_phase[p]) for p in plan.phases)
            done_agents = 0

            trade_plan: Optional[TradePlan] = None
            research_verdict: Optional[Verdict] = None

            for phase in plan.phases:
                agents_in_phase = list(plan.agents_by_phase[phase])
                await emit(
                    type="stage_start",
                    phase=phase,
                    agent_id=AgentId.ORCHESTRATOR,
                    agent_name="主理人",
                    message=f"主理人开启阶段 {phase.value}",
                    progress=0.1 + 0.8 * (done_agents / max(total_agents, 1)),
                )

                if phase == Phase.P1:
                    # 并行：四路（或子集）齐了才继续
                    phase_reports = await self._run_parallel(
                        task_id=task_id,
                        agents=agents_in_phase,
                        phase=phase,
                        bus=bus,
                        snapshot=snapshot,
                        reports_by_agent=reports_by_agent,
                        request=request,
                        on_event=on_event,
                        result=result,
                    )
                    for r in phase_reports:
                        reports_by_agent[r.agent_id] = r
                    done_agents += len(agents_in_phase)
                    await emit(
                        type="relay",
                        phase=phase,
                        agent_id=AgentId.ORCHESTRATOR,
                        agent_name="主理人",
                        message=f"P1 报告已齐（{len(phase_reports)}份），主理人放行下一站",
                        progress=0.1 + 0.8 * (done_agents / max(total_agents, 1)),
                    )

                elif phase == Phase.P2:
                    # 串行：多头 → 空头 → 研究主管
                    for aid in agents_in_phase:
                        ctx = self._build_context(
                            snapshot=snapshot,
                            reports_by_agent=reports_by_agent,
                            request=request,
                            for_agent=aid,
                        )
                        report = await self._run_one(
                            task_id=task_id,
                            agent_id=aid,
                            phase=phase,
                            bus=bus,
                            context=ctx,
                            on_event=on_event,
                            result=result,
                        )
                        reports_by_agent[aid] = report
                        done_agents += 1
                        if aid == AgentId.RESEARCH_LEAD and report.verdict:
                            research_verdict = report.verdict

                elif phase == Phase.P3:
                    aid = AgentId.TRADER
                    ctx = self._build_context(
                        snapshot=snapshot,
                        reports_by_agent=reports_by_agent,
                        request=request,
                        for_agent=aid,
                    )
                    if research_verdict:
                        ctx["investment_plan"] = {
                            "research_verdict": research_verdict.value,
                            "summary": reports_by_agent.get(
                                AgentId.RESEARCH_LEAD,
                                AgentReport(
                                    agent_id=AgentId.RESEARCH_LEAD,
                                    agent_name="研究主管",
                                    phase=Phase.P2,
                                ),
                            ).summary,
                        }
                    report = await self._run_one(
                        task_id=task_id,
                        agent_id=aid,
                        phase=phase,
                        bus=bus,
                        context=ctx,
                        on_event=on_event,
                        result=result,
                    )
                    reports_by_agent[aid] = report
                    done_agents += 1
                    tp_data = (report.extras or {}).get("trade_plan")
                    if tp_data:
                        trade_plan = TradePlan(**tp_data)

                elif phase == Phase.P4:
                    # 三风险并行，再风险主管
                    parallel_ids = [
                        a
                        for a in agents_in_phase
                        if a
                        in (
                            AgentId.RISK_AGGRESSIVE,
                            AgentId.RISK_CONSERVATIVE,
                            AgentId.RISK_NEUTRAL,
                        )
                    ]
                    lead_ids = [a for a in agents_in_phase if a == AgentId.RISK_LEAD]

                    if parallel_ids:
                        phase_reports = await self._run_parallel(
                            task_id=task_id,
                            agents=parallel_ids,
                            phase=phase,
                            bus=bus,
                            snapshot=snapshot,
                            reports_by_agent=reports_by_agent,
                            request=request,
                            on_event=on_event,
                            result=result,
                            trade_plan=trade_plan,
                        )
                        for r in phase_reports:
                            reports_by_agent[r.agent_id] = r
                        done_agents += len(parallel_ids)

                    for aid in lead_ids:
                        ctx = self._build_context(
                            snapshot=snapshot,
                            reports_by_agent=reports_by_agent,
                            request=request,
                            for_agent=aid,
                            trade_plan=trade_plan,
                        )
                        report = await self._run_one(
                            task_id=task_id,
                            agent_id=aid,
                            phase=phase,
                            bus=bus,
                            context=ctx,
                            on_event=on_event,
                            result=result,
                        )
                        reports_by_agent[aid] = report
                        done_agents += 1

            # 组装最终决策
            decision = self._compose_decision(
                mode=mode,
                reports_by_agent=reports_by_agent,
                trade_plan=trade_plan,
            )
            result.decision = decision
            result.status = TaskStatus.COMPLETED
            result.finished_at = datetime.now()

            await emit(
                type="decision",
                agent_id=decision.decided_by,
                agent_name=AGENT_LABELS[decision.decided_by],
                message=f"最终裁决：{decision.verdict.value}",
                decision=decision,
                progress=0.98,
            )
            await emit(
                type="done",
                message="主理人已完成报告编排",
                decision=decision,
                progress=1.0,
            )
            return result

        except Exception as exc:  # noqa: BLE001
            logger.exception("任务失败 %s", task_id)
            result.status = TaskStatus.FAILED
            result.error = str(exc)
            result.finished_at = datetime.now()
            await emit(type="error", message=str(exc), progress=1.0)
            return result

    def _bus_to_events(
        self, task_id: str, on_event: Optional[EventHandler]
    ) -> Callable[[Dict[str, Any]], Awaitable[None]]:
        async def handler(payload: Dict[str, Any]) -> None:
            if not on_event:
                return
            report = None
            if payload.get("report"):
                try:
                    report = AgentReport(**payload["report"])
                except Exception:  # noqa: BLE001
                    report = None
            await on_event(
                StageEvent(
                    type=payload.get("type", "relay"),
                    task_id=task_id,
                    phase=Phase(payload["phase"]) if payload.get("phase") else None,
                    agent_id=AgentId.ORCHESTRATOR,
                    agent_name="主理人",
                    message=payload.get("message", ""),
                    report=report,
                )
            )

        return handler

    async def _run_parallel(
        self,
        *,
        task_id: str,
        agents: List[AgentId],
        phase: Phase,
        bus: MessageBus,
        snapshot: Dict[str, Any],
        reports_by_agent: Dict[AgentId, AgentReport],
        request: AnalyzeRequest,
        on_event: Optional[EventHandler],
        result: AnalyzeResult,
        trade_plan: Optional[TradePlan] = None,
    ) -> List[AgentReport]:
        async def one(aid: AgentId) -> AgentReport:
            ctx = self._build_context(
                snapshot=snapshot,
                reports_by_agent=reports_by_agent,
                request=request,
                for_agent=aid,
                trade_plan=trade_plan,
            )
            return await self._run_one(
                task_id=task_id,
                agent_id=aid,
                phase=phase,
                bus=bus,
                context=ctx,
                on_event=on_event,
                result=result,
            )

        return list(await asyncio.gather(*[one(a) for a in agents]))

    async def _run_one(
        self,
        *,
        task_id: str,
        agent_id: AgentId,
        phase: Phase,
        bus: MessageBus,
        context: Dict[str, Any],
        on_event: Optional[EventHandler],
        result: AnalyzeResult,
    ) -> AgentReport:
        agent = self.agents[agent_id]
        name = AGENT_LABELS[agent_id]

        if on_event:
            await on_event(
                StageEvent(
                    type="agent_start",
                    task_id=task_id,
                    phase=phase,
                    agent_id=agent_id,
                    agent_name=name,
                    message=f"{name} 开始工作",
                )
            )

        # 主理人先下发上下文
        await bus.relay(
            from_agent=AgentId.ORCHESTRATOR,
            to_agent=agent_id,
            phase=phase,
            payload={"context_keys": list(context.keys())},
            note=f"主理人向{name}下发材料",
        )

        report = await agent.run(context)

        # Agent 只能交回主理人
        await bus.deliver_to_orchestrator(
            from_agent=agent_id,
            phase=phase,
            report=report,
            note=f"{name} 向主理人提交报告",
        )

        result.reports.append(report)

        if on_event:
            await on_event(
                StageEvent(
                    type="agent_done",
                    task_id=task_id,
                    phase=phase,
                    agent_id=agent_id,
                    agent_name=name,
                    message=f"{name} 完成",
                    report=report,
                )
            )
        return report

    def _build_context(
        self,
        *,
        snapshot: Dict[str, Any],
        reports_by_agent: Dict[AgentId, AgentReport],
        request: AnalyzeRequest,
        for_agent: AgentId,
        trade_plan: Optional[TradePlan] = None,
    ) -> Dict[str, Any]:
        """按角色裁剪市场数据切片，并附上主理人转发的上游报告。"""
        market_slice: Dict[str, Any] = {
            "quote": snapshot.get("quote"),
        }
        if for_agent == AgentId.TECH:
            market_slice["technical"] = snapshot.get("technical")
        elif for_agent == AgentId.FUNDAMENTAL:
            market_slice["fundamental"] = snapshot.get("fundamental")
        elif for_agent == AgentId.NEWS:
            market_slice["news"] = snapshot.get("news")
        elif for_agent == AgentId.SENTIMENT:
            market_slice["fund_flow"] = snapshot.get("fund_flow")
        else:
            # 下游可看摘要级行情 + 已转发报告
            market_slice["technical_summary"] = {
                k: snapshot.get("technical", {}).get(k)
                for k in ("close", "trend", "macd", "rsi", "change_pct")
            }
            market_slice["fundamental_summary"] = {
                k: snapshot.get("fundamental", {}).get(k)
                for k in ("pe", "pb", "valuation_hint", "financial_indicators")
            }
            market_slice["fund_flow_summary"] = {
                k: snapshot.get("fund_flow", {}).get(k)
                for k in ("main_net_inflow", "main_net_inflow_pct", "northbound_latest")
            }
            market_slice["news_headlines"] = [
                n.get("title") for n in (snapshot.get("news") or [])[:5]
            ]

        # 主理人转发的报告（按角色需要）
        relayed: List[Dict[str, Any]] = []
        p1_ids = (AgentId.TECH, AgentId.FUNDAMENTAL, AgentId.NEWS, AgentId.SENTIMENT)

        if for_agent == AgentId.BULL:
            for aid in p1_ids:
                if aid in reports_by_agent:
                    relayed.append(_report_brief(reports_by_agent[aid]))
        elif for_agent == AgentId.BEAR:
            for aid in p1_ids:
                if aid in reports_by_agent:
                    relayed.append(_report_brief(reports_by_agent[aid]))
            if AgentId.BULL in reports_by_agent:
                relayed.append(_report_brief(reports_by_agent[AgentId.BULL]))
        elif for_agent == AgentId.RESEARCH_LEAD:
            for aid in (*p1_ids, AgentId.BULL, AgentId.BEAR):
                if aid in reports_by_agent:
                    relayed.append(_report_brief(reports_by_agent[aid]))
        elif for_agent == AgentId.TRADER:
            for aid in reports_by_agent:
                if aid != AgentId.TRADER:
                    relayed.append(_report_brief(reports_by_agent[aid]))
        elif for_agent in (
            AgentId.RISK_AGGRESSIVE,
            AgentId.RISK_CONSERVATIVE,
            AgentId.RISK_NEUTRAL,
            AgentId.RISK_LEAD,
        ):
            for aid in reports_by_agent:
                if aid not in (
                    AgentId.RISK_AGGRESSIVE,
                    AgentId.RISK_CONSERVATIVE,
                    AgentId.RISK_NEUTRAL,
                    AgentId.RISK_LEAD,
                ) or (
                    for_agent == AgentId.RISK_LEAD
                    and aid
                    in (
                        AgentId.RISK_AGGRESSIVE,
                        AgentId.RISK_CONSERVATIVE,
                        AgentId.RISK_NEUTRAL,
                    )
                ):
                    relayed.append(_report_brief(reports_by_agent[aid]))

        return {
            "symbol": snapshot.get("symbol"),
            "symbol_name": snapshot.get("name"),
            "market_slice": market_slice,
            "relayed_reports": relayed,
            "trade_plan": trade_plan.model_dump() if trade_plan else None,
            "position_info": request.position_info,
        }

    def _compose_decision(
        self,
        *,
        mode: Mode,
        reports_by_agent: Dict[AgentId, AgentReport],
        trade_plan: Optional[TradePlan],
    ) -> Decision:
        """根据模式与报告组装最终决策。"""
        if trade_plan and trade_plan.passed:
            return Decision(
                verdict=Verdict.PASS,
                position_pct=0,
                trade_plan=trade_plan,
                rationale=trade_plan.note or "风险回报比不足，交易PASS",
                decided_by=AgentId.TRADER,
            )

        if AgentId.RISK_LEAD in reports_by_agent:
            lead = reports_by_agent[AgentId.RISK_LEAD]
            pos = None
            if lead.extras and lead.extras.get("position_pct") is not None:
                try:
                    pos = float(lead.extras["position_pct"])
                except (TypeError, ValueError):
                    pos = None
            if pos is None and trade_plan:
                pos = trade_plan.position_pct
            return Decision(
                verdict=lead.verdict or Verdict.HOLD,
                position_pct=pos,
                trade_plan=trade_plan,
                rationale=lead.summary or lead.content[:500],
                decided_by=AgentId.RISK_LEAD,
            )

        # 快速模式：以交易员结论为准，否则研究主管/技术+基本面综合
        if AgentId.TRADER in reports_by_agent:
            tr = reports_by_agent[AgentId.TRADER]
            return Decision(
                verdict=tr.verdict or Verdict.HOLD,
                position_pct=trade_plan.position_pct if trade_plan else None,
                trade_plan=trade_plan,
                rationale=tr.summary or tr.content[:500],
                decided_by=AgentId.TRADER,
            )

        if AgentId.RESEARCH_LEAD in reports_by_agent:
            rl = reports_by_agent[AgentId.RESEARCH_LEAD]
            return Decision(
                verdict=rl.verdict or Verdict.HOLD,
                trade_plan=trade_plan,
                rationale=rl.summary,
                decided_by=AgentId.RESEARCH_LEAD,
            )

        return Decision(
            verdict=Verdict.HOLD,
            trade_plan=trade_plan,
            rationale="未能形成明确裁决，默认 HOLD",
            decided_by=AgentId.ORCHESTRATOR,
        )


def _report_brief(report: AgentReport) -> Dict[str, Any]:
    return {
        "agent_id": report.agent_id.value,
        "agent_name": report.agent_name,
        "phase": report.phase.value,
        "summary": report.summary,
        "content": report.content[:2000],
        "verdict": report.verdict.value if report.verdict else None,
        "confidence": report.confidence,
    }

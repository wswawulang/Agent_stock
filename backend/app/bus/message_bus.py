"""主理人消息总线：Agent 之间严禁直连，一律经此中转。"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional

from app.models.schemas import AgentId, AgentReport, Phase


EventCallback = Callable[[Dict[str, Any]], Awaitable[None]]


@dataclass
class BusMessage:
    """经主理人中转的消息。"""

    from_agent: AgentId
    to_agent: AgentId
    phase: Phase
    payload: Dict[str, Any]
    report: Optional[AgentReport] = None
    created_at: datetime = field(default_factory=datetime.now)


class MessageBus:
    """
    唯一信道。
    - 所有 Agent 报告先交给主理人（ORCHESTRATOR）
    - 主理人再按阶段分发给下游
    """

    def __init__(self) -> None:
        self._inbox: Dict[AgentId, List[BusMessage]] = defaultdict(list)
        self._history: List[BusMessage] = []
        self._listeners: List[EventCallback] = []
        self._lock = asyncio.Lock()

    def subscribe(self, callback: EventCallback) -> None:
        self._listeners.append(callback)

    async def _emit(self, event: Dict[str, Any]) -> None:
        for cb in self._listeners:
            await cb(event)

    async def relay(
        self,
        *,
        from_agent: AgentId,
        to_agent: AgentId,
        phase: Phase,
        payload: Dict[str, Any],
        report: Optional[AgentReport] = None,
        note: str = "",
    ) -> BusMessage:
        """主理人中转一条消息。"""
        msg = BusMessage(
            from_agent=from_agent,
            to_agent=to_agent,
            phase=phase,
            payload=payload,
            report=report,
        )
        async with self._lock:
            self._inbox[to_agent].append(msg)
            self._history.append(msg)

        await self._emit(
            {
                "type": "relay",
                "from_agent": from_agent.value,
                "to_agent": to_agent.value,
                "phase": phase.value,
                "message": note
                or f"主理人中转：{from_agent.value} → {to_agent.value}",
                "report": report.model_dump(mode="json") if report else None,
            }
        )
        return msg

    async def deliver_to_orchestrator(
        self,
        *,
        from_agent: AgentId,
        phase: Phase,
        report: AgentReport,
        note: str = "",
    ) -> BusMessage:
        """Agent 将报告交给主理人（禁止直连其他 Agent）。"""
        return await self.relay(
            from_agent=from_agent,
            to_agent=AgentId.ORCHESTRATOR,
            phase=phase,
            payload={"report": report.model_dump(mode="json")},
            report=report,
            note=note or f"{report.agent_name} 向主理人提交报告",
        )

    def collect_for(self, agent_id: AgentId) -> List[BusMessage]:
        return list(self._inbox.get(agent_id, []))

    def history(self) -> List[BusMessage]:
        return list(self._history)

"""FastAPI 入口：分析任务与 SSE 进度流。"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncGenerator, Dict, List, Optional
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sse_starlette.sse import EventSourceResponse

from app.config import get_settings
from app.data.hub import SymbolError, normalize_symbol
from app.data.profile import fetch_profile
from app.data.resolver import resolve_symbol, search_symbols
from app.modes import infer_mode, list_modes
from app.models.schemas import (
    AnalyzeRequest,
    AnalyzeResult,
    Mode,
    TaskStatus,
)
from app.orchestrator import Orchestrator
from app.screener import Screener
from app.storage import (
    add_history,
    add_position,
    clear_history,
    list_history,
    list_positions,
    remove_position,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

settings = get_settings()
app = FastAPI(title="A股交易分析团队", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

orchestrator = Orchestrator()
screener = Screener(orchestrator.data_hub)

# task_id -> 订阅队列
_event_queues: Dict[str, List[asyncio.Queue]] = {}
# task_id -> 历史事件缓冲（解决 SSE 晚于首事件的竞态）
_event_buffers: Dict[str, List[Dict[str, Any]]] = {}
_queue_lock = asyncio.Lock()


@app.get("/api/health")
async def health() -> Dict[str, Any]:
    # 每次读取最新配置，避免改 .env 后仍显示旧状态
    from app.config import Settings

    get_settings.cache_clear()
    live = Settings()
    return {
        "status": "ok",
        "deepseek": live.has_deepseek,
        "neodata": live.has_neodata,
        "message": None
        if live.has_deepseek
        else "未配置 DEEPSEEK_API_KEY，请在项目根目录或 backend/.env 中填写后重启后端",
    }


@app.get("/api/modes")
async def modes() -> Dict[str, Any]:
    return {"modes": list_modes()}


@app.get("/api/infer-mode")
async def api_infer_mode(query: str = "", mode: Optional[str] = None) -> Dict[str, str]:
    explicit = Mode(mode) if mode else None
    return {"mode": infer_mode(query, explicit).value}


# ---------------------------------------------------------------------- #
# 股票解析
# ---------------------------------------------------------------------- #

@app.get("/api/resolve")
async def api_resolve(q: str) -> Dict[str, Any]:
    """代码或名称 → 标准代码。"""
    try:
        return resolve_symbol(q)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/search")
async def api_search(q: str, limit: int = 8) -> Dict[str, Any]:
    """联想搜索候选。"""
    return {"results": search_symbols(q, limit)}


# ---------------------------------------------------------------------- #
# 选股
# ---------------------------------------------------------------------- #

@app.get("/api/screen")
async def api_screen(
    strategy: str = "momentum",
    limit: int = 20,
) -> Dict[str, Any]:
    """选股：momentum / value / fund_flow / balanced。"""
    if strategy not in ("momentum", "value", "fund_flow", "balanced"):
        raise HTTPException(status_code=400, detail="strategy 不合法")
    items = await screener.screen(strategy=strategy, limit=min(limit, 50))
    return {"strategy": strategy, "count": len(items), "items": items}


# ---------------------------------------------------------------------- #
# 持仓
# ---------------------------------------------------------------------- #

async def _enrich_profiles(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """并发补充 行业/概念/题材/主营业务（带缓存，重复代码几乎零耗时）。"""

    async def _one(item: Dict[str, Any]) -> None:
        symbol = item.get("symbol") or item.get("code") or ""
        if not symbol:
            return
        try:
            prof = await asyncio.to_thread(fetch_profile, symbol)
            item["industry"] = prof.get("industry")
            item["concepts"] = prof.get("concepts") or []
            item["themes"] = prof.get("themes") or []
            item["main_business"] = prof.get("main_business")
        except Exception as exc:  # noqa: BLE001
            logger.debug("资料补充失败 %s: %s", symbol, exc)

    await asyncio.gather(*(_one(it) for it in items))
    return items


@app.get("/api/positions")
async def api_list_positions() -> Dict[str, Any]:
    positions = list_positions()
    await _enrich_profiles(positions)
    return {"positions": positions}


@app.post("/api/positions")
async def api_add_position(body: Dict[str, Any]) -> Dict[str, Any]:
    symbol = body.get("symbol", "")
    if not symbol:
        raise HTTPException(status_code=400, detail="请提供股票代码")
    try:
        item = add_position(
            symbol=symbol,
            name=body.get("name", ""),
            cost_price=body.get("cost_price"),
            shares=body.get("shares"),
            note=body.get("note", ""),
        )
        return {"ok": True, "position": item}
    except SymbolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/positions/{symbol}")
async def api_remove_position(symbol: str) -> Dict[str, Any]:
    ok = remove_position(symbol)
    return {"ok": ok}


# ---------------------------------------------------------------------- #
# 历史购票沉淀
# ---------------------------------------------------------------------- #

@app.get("/api/history")
async def api_list_history(limit: int = 50) -> Dict[str, Any]:
    history = list_history(min(limit, 200))
    await _enrich_profiles(history)
    return {"history": history}


@app.post("/api/history")
async def api_add_history(body: Dict[str, Any]) -> Dict[str, Any]:
    symbol = body.get("symbol", "")
    if not symbol:
        raise HTTPException(status_code=400, detail="请提供股票代码")
    try:
        item = add_history(
            symbol=symbol,
            name=body.get("name", ""),
            action=body.get("action", "analyze"),
            price=body.get("price"),
            verdict=body.get("verdict"),
            note=body.get("note", ""),
            meta=body.get("meta"),
        )
        return {"ok": True, "history": item}
    except SymbolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/history")
async def api_clear_history() -> Dict[str, Any]:
    clear_history()
    return {"ok": True}


@app.post("/api/analyze")
async def start_analyze(req: AnalyzeRequest) -> Dict[str, Any]:
    """启动分析任务，立即返回 task_id。"""
    if not req.symbol or not req.symbol.strip():
        raise HTTPException(status_code=400, detail="请提供股票代码")

    # 未配置 Key 时直接返回可读错误，避免前端看起来“没反应”
    from app.config import Settings

    get_settings.cache_clear()
    live = Settings()
    if not live.has_deepseek:
        raise HTTPException(
            status_code=400,
            detail="未配置 DEEPSEEK_API_KEY。请编辑 .env 填入 DeepSeek 密钥后重启后端（start-backend.bat）",
        )

    try:
        symbol = normalize_symbol(req.symbol)
    except SymbolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    mode = infer_mode(req.query, req.mode)
    if mode == Mode.DEBATE and not req.existing_reports:
        logger.info("辩论模式未提供 existing_reports，将用实时行情摘要支撑辩论")

    task_id = str(uuid4())

    orchestrator.tasks[task_id] = AnalyzeResult(
        task_id=task_id,
        symbol=symbol,
        mode=mode,
        status=TaskStatus.PENDING,
    )
    async with _queue_lock:
        _event_queues[task_id] = []
        _event_buffers[task_id] = []

    async def broadcast(event) -> None:
        payload = event.model_dump(mode="json")
        async with _queue_lock:
            buf = _event_buffers.setdefault(task_id, [])
            buf.append(payload)
            # 限制缓冲长度，避免内存膨胀
            if len(buf) > 500:
                del buf[: len(buf) - 500]
            queues = list(_event_queues.get(task_id, []))
        for q in queues:
            try:
                await q.put(payload)
            except Exception:  # noqa: BLE001
                pass

    async def runner() -> None:
        try:
            await orchestrator.run(req, on_event=broadcast, task_id=task_id)
        finally:
            async with _queue_lock:
                for q in list(_event_queues.get(task_id, [])):
                    await q.put({"type": "_end"})

    asyncio.create_task(runner())

    return {
        "task_id": task_id,
        "symbol": symbol,
        "mode": mode.value,
        "stream_url": f"/api/analyze/{task_id}/stream",
    }


@app.get("/api/analyze/{task_id}/stream")
async def stream_analyze(task_id: str) -> EventSourceResponse:
    """SSE：阶段进度、Agent 状态、中间报告、最终决策。"""
    if task_id not in orchestrator.tasks:
        raise HTTPException(status_code=404, detail="任务不存在")

    queue: asyncio.Queue = asyncio.Queue()
    async with _queue_lock:
        # 先回放缓冲，再订阅后续事件
        replay = list(_event_buffers.get(task_id, []))
        _event_queues.setdefault(task_id, []).append(queue)

    async def gen() -> AsyncGenerator[Dict[str, str], None]:
        try:
            task = orchestrator.tasks.get(task_id)
            if task and task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                yield {
                    "event": "snapshot",
                    "data": json.dumps(task.model_dump(mode="json"), ensure_ascii=False),
                }
                yield {
                    "event": "done",
                    "data": json.dumps({"type": "done"}, ensure_ascii=False),
                }
                return

            # 回放已发生事件（含 error）
            for item in replay:
                etype = item.get("type", "message")
                yield {
                    "event": etype,
                    "data": json.dumps(item, ensure_ascii=False, default=str),
                }

            # 若回放后任务已结束，不再阻塞
            task = orchestrator.tasks.get(task_id)
            if task and task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                yield {
                    "event": "snapshot",
                    "data": json.dumps(task.model_dump(mode="json"), ensure_ascii=False),
                }
                yield {
                    "event": "done",
                    "data": json.dumps({"type": "done"}, ensure_ascii=False),
                }
                return

            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=180.0)
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "{}"}
                    continue

                if item.get("type") == "_end":
                    # 结束前再推一次快照，确保失败原因可见
                    task = orchestrator.tasks.get(task_id)
                    if task:
                        yield {
                            "event": "snapshot",
                            "data": json.dumps(
                                task.model_dump(mode="json"), ensure_ascii=False
                            ),
                        }
                    yield {
                        "event": "done",
                        "data": json.dumps({"type": "done"}, ensure_ascii=False),
                    }
                    break

                etype = item.get("type", "message")
                yield {
                    "event": etype,
                    "data": json.dumps(item, ensure_ascii=False, default=str),
                }
        finally:
            async with _queue_lock:
                qs = _event_queues.get(task_id, [])
                if queue in qs:
                    qs.remove(queue)

    return EventSourceResponse(gen())


@app.get("/api/analyze/{task_id}")
async def get_analyze(task_id: str) -> AnalyzeResult:
    task = orchestrator.tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task

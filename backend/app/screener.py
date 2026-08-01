"""选股机制：基于交易分析策略的多维打分（新浪排行榜）。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.data.http_util import http_get
from app.data.hub import DataHub, normalize_symbol
from app.data.profile import fetch_profile

logger = logging.getLogger(__name__)


class Screener:
    """从市场筛选候选标的，并用 DataHub 做二次打分。"""

    def __init__(self, data_hub: Optional[DataHub] = None) -> None:
        self.data_hub = data_hub or DataHub()

    async def screen(
        self,
        *,
        strategy: str = "momentum",  # momentum / value / fund_flow / balanced
        limit: int = 20,
        min_market_cap: Optional[float] = None,
        max_pe: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """
        选股主流程：
        1. 从新浪拉候选池（按策略选不同排序）
        2. 对每个候选拉快照并打分
        3. 返回排序后的列表
        """
        candidates = self._fetch_candidates(strategy, limit * 2)

        async def _eval_one(c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            code = c["code"]
            try:
                snap = await self.data_hub.fetch_snapshot(code)
                score, reasons = self._score(snap, strategy)
                return {
                    "code": code,
                    "name": snap.get("name") or c.get("name") or code,
                    "price": (snap.get("quote") or {}).get("price"),
                    "change_pct": (snap.get("quote") or {}).get("change_pct"),
                    "score": score,
                    "reasons": reasons,
                    "snapshot": {
                        "technical": (snap.get("technical") or {}).get("trend"),
                        "pe": (snap.get("fundamental") or {}).get("pe"),
                        "roe": (snap.get("fundamental") or {}).get("roe"),
                        "main_net": (snap.get("fund_flow") or {}).get("main_net_inflow"),
                    },
                }
            except Exception as exc:  # noqa: BLE001
                logger.debug("选股打分失败 %s: %s", code, exc)
                return None

        results = await asyncio.gather(*(_eval_one(c) for c in candidates))
        scored = [r for r in results if r is not None]
        scored.sort(key=lambda x: x.get("score", 0), reverse=True)
        top = scored[:limit]

        # 只对最终返回的 top N 补充概念/题材/主营业务，控制耗时
        async def _enrich(item: Dict[str, Any]) -> None:
            try:
                prof = await asyncio.to_thread(fetch_profile, item["code"])
                item["industry"] = prof.get("industry")
                item["concepts"] = prof.get("concepts") or []
                item["themes"] = prof.get("themes") or []
                item["main_business"] = prof.get("main_business")
            except Exception as exc:  # noqa: BLE001
                logger.debug("资料补充失败 %s: %s", item["code"], exc)

        await asyncio.gather(*(_enrich(it) for it in top))
        return top

    def _fetch_candidates(self, strategy: str, limit: int) -> List[Dict[str, Any]]:
        """从新浪拉候选池。"""
        # sort: changepercent=涨幅, mktcap=市值, per=市盈率, amount=成交额
        sort_map = {
            "momentum": "changepercent",  # 涨幅
            "value": "per",  # PE 低
            "fund_flow": "amount",  # 成交额（近似资金活跃）
            "balanced": "changepercent",
        }
        sort = sort_map.get(strategy, "changepercent")
        asc = "1" if strategy == "value" else "0"  # value 升序，其他降序
        url = (
            "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
            f"Market_Center.getHQNodeData?page=1&num={limit}&sort={sort}&asc={asc}&node=hs_a&symbol=&_s_r_a=init"
        )
        resp = http_get(url, referer="https://finance.sina.com.cn/", timeout=12)
        data = resp.json()
        if not isinstance(data, list):
            raise RuntimeError("新浪排行榜返回格式异常")
        out = []
        for item in data:
            code = item.get("code")
            if not code:
                continue
            # 过滤北交所（8/9开头）
            if code.startswith(("8", "9")):
                continue
            out.append(
                {
                    "code": normalize_symbol(code),
                    "name": item.get("name", code),
                    "price": _num(item.get("trade")),
                    "change_pct": _num(item.get("changepercent")),
                    "pe": _num(item.get("per")),
                    "pb": _num(item.get("pb")),
                    "mktcap": _num(item.get("mktcap")),
                }
            )
        return out

    def _score(self, snap: Dict[str, Any], strategy: str) -> tuple[float, List[str]]:
        """根据快照打分，返回 (score, reasons)。"""
        score = 50.0
        reasons: List[str] = []
        tech = snap.get("technical") or {}
        fund = snap.get("fundamental") or {}
        flow = snap.get("fund_flow") or {}
        quote = snap.get("quote") or {}

        # 技术面
        trend = tech.get("trend", "")
        if trend == "多头排列":
            score += 15
            reasons.append("均线多头排列")
        elif trend == "空头排列":
            score -= 15
            reasons.append("均线空头排列")
        rsi = tech.get("rsi")
        if rsi is not None:
            if 30 < rsi < 70:
                score += 5
                reasons.append(f"RSI {rsi:.0f} 健康")
            elif rsi >= 70:
                score -= 5
                reasons.append(f"RSI {rsi:.0f} 超买")
            elif rsi <= 30:
                score += 3
                reasons.append(f"RSI {rsi:.0f} 超卖反弹机会")
        macd = tech.get("macd") or {}
        if macd.get("cross") == "金叉":
            score += 8
            reasons.append("MACD 金叉")
        elif macd.get("cross") == "死叉":
            score -= 8
            reasons.append("MACD 死叉")

        # 基本面
        roe = fund.get("roe")
        if roe is not None:
            if roe > 15:
                score += 12
                reasons.append(f"ROE {roe:.1f}% 优秀")
            elif roe > 8:
                score += 6
                reasons.append(f"ROE {roe:.1f}% 良好")
            elif roe < 0:
                score -= 10
                reasons.append(f"ROE {roe:.1f}% 亏损")
        pe = fund.get("pe")
        if pe is not None and pe > 0:
            if pe < 20:
                score += 8
                reasons.append(f"PE {pe:.1f} 偏低")
            elif pe > 60:
                score -= 6
                reasons.append(f"PE {pe:.1f} 偏高")
        gross = fund.get("gross_margin")
        if gross is not None and gross > 30:
            score += 5
            reasons.append(f"毛利率 {gross:.1f}% 较高")

        # 资金
        main_net = flow.get("main_net_inflow")
        if main_net is not None:
            if main_net > 0:
                score += 10
                reasons.append("主力净流入为正")
            else:
                score -= 8
                reasons.append("主力净流出")

        # 策略加权
        if strategy == "value":
            if pe and 0 < pe < 25:
                score += 10
            if roe and roe > 12:
                score += 8
        elif strategy == "momentum":
            change = quote.get("change_pct")
            if change and change > 3:
                score += 8
                reasons.append(f"今日涨幅 {change:.1f}%")
        elif strategy == "fund_flow":
            if main_net and main_net > 1e7:
                score += 12
                reasons.append("主力大幅流入")

        return max(0, min(100, score)), reasons[:6]


def _num(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None

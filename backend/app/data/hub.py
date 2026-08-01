"""A股数据中枢：新浪/腾讯/东财个股接口（避免全市场拉取被掐断）。"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from app.data.http_util import http_get
from app.data.indicators import compute_indicators
from app.data.neodata_adapter import NeoDataAdapter

logger = logging.getLogger(__name__)


class SymbolError(ValueError):
    """股票代码非法。"""


def normalize_symbol(symbol: str) -> str:
    """规范化为 6 位 A 股代码；非法则抛错。"""
    raw = (symbol or "").strip()
    s = re.sub(r"\D", "", raw)
    if len(s) > 6:
        s = s[-6:]
    if len(s) == 0:
        raise SymbolError("股票代码不能为空")
    if len(s) < 6:
        s = s.zfill(6)
    if s == "000000" or not re.fullmatch(r"\d{6}", s):
        raise SymbolError(f"无效的股票代码: {symbol}")
    # A股常见号段粗校验
    if not s.startswith(("0", "1", "2", "3", "6", "8", "9")):
        raise SymbolError(f"不像 A 股代码: {s}")
    return s


def market_prefix(symbol: str) -> str:
    """返回 sh/sz 前缀。"""
    code = normalize_symbol(symbol)
    if code.startswith(("5", "6", "9")):
        return "sh"
    return "sz"


def secid_of(symbol: str) -> str:
    """东方财富 secid。"""
    code = normalize_symbol(symbol)
    return f"1.{code}" if market_prefix(code) == "sh" else f"0.{code}"


def em_code_of(symbol: str) -> str:
    """东财 F10 代码，如 SH600530。"""
    code = normalize_symbol(symbol)
    return f"SH{code}" if market_prefix(code) == "sh" else f"SZ{code}"


class DataHub:
    """统一拉取并整理分析所需市场数据。"""

    def __init__(self) -> None:
        self.neodata = NeoDataAdapter()
        self._cache: Dict[str, Dict[str, Any]] = {}

    async def fetch_snapshot(self, symbol: str) -> Dict[str, Any]:
        """拉取完整市场快照（带简单缓存）。"""
        code = normalize_symbol(symbol)
        if code in self._cache:
            return self._cache[code]

        name = code
        quote: Dict[str, Any] = {}
        technical: Dict[str, Any] = {}
        fundamental: Dict[str, Any] = {}
        news: List[Dict[str, Any]] = []
        fund_flow: Dict[str, Any] = {}
        errors: List[str] = []

        # —— 实时行情（新浪 → 腾讯 → 东财） ——
        try:
            quote, name = self._fetch_quote(code)
            quote = self._enrich_quote(code, quote)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"行情: {exc}")
            logger.warning("拉取行情失败 %s: %s", code, exc)

        # —— 历史 K 线 + 技术指标（新浪 → 腾讯） ——
        try:
            hist = self._fetch_kline(code)
            if hist is not None and not hist.empty:
                technical = compute_indicators(hist)
            else:
                errors.append("K线: 无数据")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"K线: {exc}")
            logger.warning("拉取K线失败 %s: %s", code, exc)

        # —— 基本面 ——
        try:
            fundamental = self._fetch_fundamental(code, quote)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"基本面: {exc}")
            logger.warning("拉取基本面失败 %s: %s", code, exc)

        # —— 新闻 ——
        try:
            news = self._fetch_news(code)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"新闻: {exc}")
            logger.warning("拉取新闻失败 %s: %s", code, exc)

        # —— 资金流向 ——
        try:
            fund_flow = self._fetch_fund_flow(code)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"资金: {exc}")
            logger.warning("拉取资金流向失败 %s: %s", code, exc)

        neo_quote = await self.neodata.fetch_quote(code)
        neo_fin = await self.neodata.fetch_financials(code)

        snapshot = {
            "symbol": code,
            "name": name or quote.get("name") or code,
            "quote": quote,
            "technical": technical,
            "fundamental": fundamental,
            "news": news,
            "fund_flow": fund_flow,
            "neodata": {"quote": neo_quote, "financials": neo_fin},
            "errors": errors,
            "fetched_at": datetime.now().isoformat(),
        }
        # 有核心数据才缓存，避免把失败结果锁死
        if quote or technical:
            self._cache[code] = snapshot
        return snapshot

    # ------------------------------------------------------------------ #
    # 行情
    # ------------------------------------------------------------------ #
    def _fetch_quote(self, code: str) -> Tuple[Dict[str, Any], str]:
        errors: List[str] = []
        for fn in (self._quote_sina, self._quote_tencent, self._quote_eastmoney):
            try:
                q = fn(code)
                if q and q.get("price") is not None:
                    return q, str(q.get("name") or code)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{fn.__name__}: {exc}")
        raise RuntimeError("; ".join(errors) or "行情全部失败")

    def _enrich_quote(self, code: str, quote: Dict[str, Any]) -> Dict[str, Any]:
        """主源缺 PE/PB/市值时，用腾讯/东财补齐。"""
        need = ("pe", "pb", "total_mv", "circ_mv", "turnover")
        if all(quote.get(k) is not None for k in need):
            return quote
        for fn in (self._quote_tencent, self._quote_eastmoney):
            try:
                extra = fn(code)
            except Exception:  # noqa: BLE001
                continue
            for k in need:
                if quote.get(k) is None and extra.get(k) is not None:
                    quote[k] = extra[k]
            if quote.get("name") in (None, "", code) and extra.get("name"):
                quote["name"] = extra["name"]
        return quote

    def _quote_sina(self, code: str) -> Dict[str, Any]:
        prefix = market_prefix(code)
        url = f"https://hq.sinajs.cn/list={prefix}{code}"
        resp = http_get(url, referer="https://finance.sina.com.cn", timeout=8)
        # 新浪常为 GBK
        text = resp.content.decode("gbk", errors="ignore")
        m = re.search(r'="([^"]*)"', text)
        if not m or not m.group(1):
            raise RuntimeError("新浪无行情")
        parts = m.group(1).split(",")
        if len(parts) < 32:
            raise RuntimeError("新浪字段不足")
        price = _num(parts[3])
        pre_close = _num(parts[2])
        change = None
        change_pct = None
        if price is not None and pre_close:
            change = price - pre_close
            change_pct = change / pre_close * 100
        return {
            "code": code,
            "name": parts[0],
            "price": price,
            "pre_close": pre_close,
            "open": _num(parts[1]),
            "high": _num(parts[4]),
            "low": _num(parts[5]),
            "volume": _num(parts[8]),
            "amount": _num(parts[9]),
            "change": change,
            "change_pct": change_pct,
            "source": "sina",
        }

    def _quote_tencent(self, code: str) -> Dict[str, Any]:
        prefix = market_prefix(code)
        url = f"https://qt.gtimg.cn/q={prefix}{code}"
        resp = http_get(url, timeout=8)
        text = resp.content.decode("gbk", errors="ignore")
        m = re.search(r'="([^"]*)"', text)
        if not m or not m.group(1) or "pv_none_match" in text:
            raise RuntimeError("腾讯无行情")
        parts = m.group(1).split("~")
        if len(parts) < 50:
            raise RuntimeError("腾讯字段不足")
        return {
            "code": code,
            "name": parts[1],
            "price": _num(parts[3]),
            "pre_close": _num(parts[4]),
            "open": _num(parts[5]),
            "volume": _num(parts[6]),  # 手
            "amount": None,
            "high": _num(parts[33]) if len(parts) > 33 else None,
            "low": _num(parts[34]) if len(parts) > 34 else None,
            "change": _num(parts[31]) if len(parts) > 31 else None,
            "change_pct": _num(parts[32]) if len(parts) > 32 else None,
            "pe": _num(parts[39]) if len(parts) > 39 else None,
            "total_mv": (_num(parts[45]) * 1e8) if len(parts) > 45 and _num(parts[45]) else None,
            "circ_mv": (_num(parts[44]) * 1e8) if len(parts) > 44 and _num(parts[44]) else None,
            "turnover": _num(parts[38]) if len(parts) > 38 else None,
            "source": "tencent",
        }

    def _quote_eastmoney(self, code: str) -> Dict[str, Any]:
        url = "https://push2.eastmoney.com/api/qt/stock/get"
        fields = "f57,f58,f43,f44,f45,f46,f47,f48,f50,f60,f116,f117,f162,f167,f168,f169,f170"
        resp = http_get(
            url,
            params={"secid": secid_of(code), "fields": fields},
            referer="https://quote.eastmoney.com/",
            timeout=10,
        )
        data = (resp.json() or {}).get("data") or {}
        if not data:
            raise RuntimeError("东财无行情")
        # 价格字段多为“元*100”
        price = _em_price(data.get("f43"))
        pre_close = _em_price(data.get("f60"))
        change = None
        change_pct = _em_price(data.get("f170"))  # 涨跌幅也常*100
        if price is not None and pre_close is not None:
            change = price - pre_close
            if change_pct is None and pre_close:
                change_pct = change / pre_close * 100
        return {
            "code": str(data.get("f57") or code),
            "name": str(data.get("f58") or code),
            "price": price,
            "pre_close": pre_close,
            "open": _em_price(data.get("f46")),
            "high": _em_price(data.get("f44")),
            "low": _em_price(data.get("f45")),
            "volume": _num(data.get("f47")),
            "amount": _num(data.get("f48")),
            "change": change,
            "change_pct": change_pct,
            "pe": _em_price(data.get("f162")),
            "pb": _em_price(data.get("f167")),
            "total_mv": _num(data.get("f116")),
            "circ_mv": _num(data.get("f117")),
            "turnover": _em_price(data.get("f168")),
            "source": "eastmoney",
        }

    # ------------------------------------------------------------------ #
    # K线
    # ------------------------------------------------------------------ #
    def _fetch_kline(self, code: str) -> pd.DataFrame:
        errors: List[str] = []
        for fn in (self._kline_sina, self._kline_tencent):
            try:
                df = fn(code)
                if df is not None and not df.empty:
                    return df
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{fn.__name__}: {exc}")
        raise RuntimeError("; ".join(errors) or "K线全部失败")

    def _kline_sina(self, code: str) -> pd.DataFrame:
        prefix = market_prefix(code)
        url = (
            "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
            f"CN_MarketData.getKLineData?symbol={prefix}{code}&scale=240&ma=no&datalen=180"
        )
        resp = http_get(url, referer="https://finance.sina.com.cn", timeout=12)
        rows = resp.json()
        if not rows:
            raise RuntimeError("新浪K线空")
        df = pd.DataFrame(rows)
        df = df.rename(
            columns={
                "day": "date",
                "open": "open",
                "high": "high",
                "low": "low",
                "close": "close",
                "volume": "volume",
            }
        )
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        return df.dropna(subset=["close"]).reset_index(drop=True)

    def _kline_tencent(self, code: str) -> pd.DataFrame:
        prefix = market_prefix(code)
        url = (
            "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
            f"?param={prefix}{code},day,,,180,qfq"
        )
        resp = http_get(url, timeout=12)
        payload = resp.json() or {}
        node = ((payload.get("data") or {}).get(f"{prefix}{code}") or {})
        rows = node.get("qfqday") or node.get("day") or []
        if not rows:
            raise RuntimeError("腾讯K线空")
        # [date, open, close, high, low, volume]
        records = []
        for r in rows:
            if len(r) < 6:
                continue
            records.append(
                {
                    "date": r[0],
                    "open": r[1],
                    "close": r[2],
                    "high": r[3],
                    "low": r[4],
                    "volume": r[5],
                }
            )
        df = pd.DataFrame(records)
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        return df.dropna(subset=["close"]).reset_index(drop=True)

    # ------------------------------------------------------------------ #
    # 基本面
    # ------------------------------------------------------------------ #
    def _fetch_fundamental(self, code: str, quote: Dict[str, Any]) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "pe": quote.get("pe"),
            "pb": quote.get("pb"),
            "total_mv": quote.get("total_mv"),
            "circ_mv": quote.get("circ_mv"),
        }
        url = "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/ZYZBAjaxNew"
        resp = http_get(
            url,
            params={"type": "0", "code": em_code_of(code)},
            referer="https://emweb.securities.eastmoney.com/",
            timeout=12,
        )
        data = (resp.json() or {}).get("data") or []
        if not data:
            result["financial_error"] = "东财主要指标为空"
            return result
        latest = data[0]
        picked = {
            "报告期": latest.get("REPORT_DATE") or latest.get("REPORT_DATE_NAME"),
            "ROE(%)": latest.get("ROEJQ"),
            "毛利率(%)": latest.get("XSMLL"),
            "资产负债率(%)": latest.get("ZCFZL"),
            "营收": latest.get("TOTALOPERATEREVE"),
            "归母净利润": latest.get("PARENTNETPROFIT"),
            "营收同比(%)": latest.get("TOTALOPERATEREVETZ"),
            "净利同比(%)": latest.get("PARENTNETPROFITTZ"),
            "EPS": latest.get("EPSJB"),
        }
        result["financial_indicators"] = {
            k: _stringify(v) for k, v in picked.items() if v is not None
        }
        result["financial_date"] = _stringify(picked.get("报告期"))
        result["roe"] = _num(latest.get("ROEJQ"))
        result["gross_margin"] = _num(latest.get("XSMLL"))
        result["debt_ratio"] = _num(latest.get("ZCFZL"))

        pe = result.get("pe")
        if pe and pe > 0:
            if pe < 15:
                result["valuation_hint"] = "PE 相对偏低，可能低估或盈利承压"
            elif pe < 30:
                result["valuation_hint"] = "PE 处于常见区间"
            else:
                result["valuation_hint"] = "PE 偏高，估值较贵或成长溢价"
        elif result.get("roe") is not None:
            result["valuation_hint"] = "缺少有效 PE，请结合 ROE/成长性综合判断"
        return result

    # ------------------------------------------------------------------ #
    # 新闻
    # ------------------------------------------------------------------ #
    def _fetch_news(self, code: str) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        # 优先 akshare（此前可用）
        try:
            import akshare as ak

            df = ak.stock_news_em(symbol=code)
            if df is not None and not df.empty:
                for _, row in df.head(8).iterrows():
                    items.append(
                        {
                            "title": str(row.get("新闻标题", row.get("标题", ""))),
                            "time": str(row.get("发布时间", row.get("时间", ""))),
                            "source": str(row.get("文章来源", row.get("来源", ""))),
                            "url": str(row.get("新闻链接", "")),
                            "kind": "news",
                        }
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug("akshare 新闻失败: %s", exc)

        if items:
            return items

        # 回退：新浪个股新闻页标题
        prefix = market_prefix(code)
        url = (
            "https://vip.stock.finance.sina.com.cn/corp/go.php/"
            f"vCB_AllNewsStock/symbol/{prefix}{code}.phtml"
        )
        resp = http_get(url, referer="https://finance.sina.com.cn", timeout=12)
        html = resp.content.decode("gbk", errors="ignore")
        # 简单抓取标题与日期
        pattern = re.compile(
            r'<a[^>]+href="(https?://[^"]+)"[^>]*>([^<]{8,80})</a>\s*</div>\s*'
            r'<div[^>]*>\s*(\d{4}-\d{2}-\d{2})',
            re.I,
        )
        for m in pattern.finditer(html):
            items.append(
                {
                    "title": m.group(2).strip(),
                    "time": m.group(3),
                    "source": "新浪财经",
                    "url": m.group(1),
                    "kind": "news",
                }
            )
            if len(items) >= 8:
                break
        return items

    # ------------------------------------------------------------------ #
    # 资金
    # ------------------------------------------------------------------ #
    def _fetch_fund_flow(self, code: str) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        flow_errors: List[str] = []

        # 东财日级资金 → 失败再试分钟资金最后一根汇总
        try:
            recent = self._fund_flow_day(code)
            result["individual_recent"] = recent
            if recent:
                result["main_net_inflow"] = recent[-1].get("main_net")
                result["main_net_inflow_pct"] = recent[-1].get("main_net_pct")
        except Exception as exc:  # noqa: BLE001
            flow_errors.append(str(exc))
            try:
                today = self._fund_flow_today(code)
                if today:
                    result["individual_recent"] = [today]
                    result["main_net_inflow"] = today.get("main_net")
                    result["main_net_inflow_pct"] = today.get("main_net_pct")
            except Exception as exc2:  # noqa: BLE001
                flow_errors.append(str(exc2))
                result["individual_error"] = "; ".join(flow_errors)

        # 北向资金（市场级）
        try:
            nb = http_get(
                "https://push2.eastmoney.com/api/qt/kamt.rtmin/get",
                params={"fields1": "f1,f2,f3,f4", "fields2": "f51,f52,f53,f54,f55,f56"},
                referer="https://data.eastmoney.com/",
                timeout=10,
            )
            nb_data = (nb.json() or {}).get("data") or {}
            s2n = nb_data.get("s2n") or []
            if s2n:
                last = str(s2n[-1]).split(",")
                result["northbound_latest"] = {
                    "time": last[0] if last else "",
                    "hgt_net": last[1] if len(last) > 1 else "",
                    "sgt_net": last[2] if len(last) > 2 else "",
                    "north_net": last[3] if len(last) > 3 else "",
                }
        except Exception as exc:  # noqa: BLE001
            result["northbound_error"] = str(exc)
        return result

    def _fund_flow_day(self, code: str) -> List[Dict[str, Any]]:
        params = {
            "lmt": 10,
            "klt": 101,
            "secid": secid_of(code),
            "fields1": "f1,f2,f3,f7",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
        }
        referer = f"https://data.eastmoney.com/zjlx/{code}.html"
        # push2delay 更稳定；push2his 作备用
        last_err: Optional[Exception] = None
        data: Dict[str, Any] = {}
        for host in (
            "https://push2delay.eastmoney.com/api/qt/stock/fflow/daykline/get",
            "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get",
        ):
            try:
                resp = http_get(
                    host, params=params, referer=referer, timeout=12, retries=2
                )
                data = (resp.json() or {}).get("data") or {}
                if data.get("klines"):
                    break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
        klines = data.get("klines") or []
        recent: List[Dict[str, Any]] = []
        for line in klines[-5:]:
            parts = str(line).split(",")
            if len(parts) < 2:
                continue
            recent.append(
                {
                    "date": parts[0],
                    "main_net": _num(parts[1]),
                    "small_net": _num(parts[2]) if len(parts) > 2 else None,
                    "mid_net": _num(parts[3]) if len(parts) > 3 else None,
                    "large_net": _num(parts[4]) if len(parts) > 4 else None,
                    "super_net": _num(parts[5]) if len(parts) > 5 else None,
                    "main_net_pct": _num(parts[6]) if len(parts) > 6 else None,
                }
            )
        if not recent:
            raise RuntimeError(f"东财日资金为空: {last_err}")
        return recent

    def _fund_flow_today(self, code: str) -> Dict[str, Any]:
        """分钟资金最后一根，作为当日主力净流入近似。"""
        params = {
            "lmt": 0,
            "klt": 1,
            "secid": secid_of(code),
            "fields1": "f1,f2,f3,f7",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
        }
        referer = f"https://data.eastmoney.com/zjlx/{code}.html"
        data: Dict[str, Any] = {}
        for host in (
            "https://push2delay.eastmoney.com/api/qt/stock/fflow/kline/get",
            "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get",
        ):
            try:
                resp = http_get(
                    host, params=params, referer=referer, timeout=12, retries=1
                )
                data = (resp.json() or {}).get("data") or {}
                if data.get("klines"):
                    break
            except Exception:  # noqa: BLE001
                continue
        klines = data.get("klines") or []
        if not klines:
            raise RuntimeError("东财分钟资金为空")
        parts = str(klines[-1]).split(",")
        return {
            "date": parts[0] if parts else datetime.now().strftime("%Y-%m-%d"),
            "main_net": _num(parts[1]) if len(parts) > 1 else None,
            "main_net_pct": _num(parts[6]) if len(parts) > 6 else None,
            "note": "来自当日分钟资金末值",
        }


def _num(v: Any) -> Optional[float]:
    try:
        if v is None or v == "" or (isinstance(v, float) and pd.isna(v)):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _em_price(v: Any) -> Optional[float]:
    """东财部分价格字段为元*100。"""
    n = _num(v)
    if n is None:
        return None
    # 明显是放大价格时缩放；市值类字段不要走这里
    if abs(n) >= 1000:
        return n / 100.0
    # 股价常见 1~1000，东财常用 *100，如 499 -> 4.99
    if abs(n) >= 100:
        return n / 100.0
    return n


def _stringify(v: Any) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    return str(v)

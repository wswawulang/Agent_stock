"""技术指标计算。"""

from __future__ import annotations

from typing import Any, Dict, List

import numpy as np
import pandas as pd


def _safe_float(v: Any) -> float | None:
    try:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def compute_indicators(df: pd.DataFrame) -> Dict[str, Any]:
    """
    基于日 K 计算均线、MACD、RSI、KDJ、布林带与量价摘要。
    期望列：date, open, high, low, close, volume
    """
    if df is None or df.empty or len(df) < 30:
        return {"error": "K线数据不足，无法计算技术指标", "bars": 0}

    data = df.copy()
    for col in ("open", "high", "low", "close", "volume"):
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data = data.dropna(subset=["close"]).reset_index(drop=True)

    close = data["close"]
    high = data["high"]
    low = data["low"]
    volume = data["volume"]

    # 均线
    for n in (5, 10, 20, 60):
        data[f"ma{n}"] = close.rolling(n).mean()

    # MACD
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    dif = ema12 - ema26
    dea = dif.ewm(span=9, adjust=False).mean()
    macd = (dif - dea) * 2
    data["dif"] = dif
    data["dea"] = dea
    data["macd"] = macd

    # RSI(14)
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.rolling(14).mean()
    avg_loss = loss.rolling(14).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    data["rsi"] = 100 - (100 / (1 + rs))

    # KDJ(9,3,3)
    low_n = low.rolling(9).min()
    high_n = high.rolling(9).max()
    rsv = (close - low_n) / (high_n - low_n).replace(0, np.nan) * 100
    data["k"] = rsv.ewm(com=2, adjust=False).mean()
    data["d"] = data["k"].ewm(com=2, adjust=False).mean()
    data["j"] = 3 * data["k"] - 2 * data["d"]

    # 布林带(20,2)
    mid = close.rolling(20).mean()
    std = close.rolling(20).std()
    data["boll_mid"] = mid
    data["boll_upper"] = mid + 2 * std
    data["boll_lower"] = mid - 2 * std

    last = data.iloc[-1]
    prev = data.iloc[-2] if len(data) > 1 else last

    # 量价关系摘要
    vol_ma5 = volume.rolling(5).mean().iloc[-1]
    vol_ratio = float(volume.iloc[-1] / vol_ma5) if vol_ma5 and vol_ma5 > 0 else None
    price_chg = float((close.iloc[-1] / close.iloc[-2] - 1) * 100) if len(close) > 1 else None

    recent = data.tail(10)
    bars: List[Dict[str, Any]] = []
    for _, row in recent.iterrows():
        bars.append(
            {
                "date": str(row.get("date", "")),
                "open": _safe_float(row["open"]),
                "high": _safe_float(row["high"]),
                "low": _safe_float(row["low"]),
                "close": _safe_float(row["close"]),
                "volume": _safe_float(row["volume"]),
            }
        )

    trend = "震荡"
    ma5 = _safe_float(last.get("ma5"))
    ma20 = _safe_float(last.get("ma20"))
    ma60 = _safe_float(last.get("ma60"))
    if ma5 and ma20 and ma60:
        if ma5 > ma20 > ma60:
            trend = "多头排列"
        elif ma5 < ma20 < ma60:
            trend = "空头排列"

    return {
        "bars_count": len(data),
        "latest_date": str(last.get("date", "")),
        "close": _safe_float(last["close"]),
        "change_pct": price_chg,
        "ma": {
            "ma5": ma5,
            "ma10": _safe_float(last.get("ma10")),
            "ma20": ma20,
            "ma60": ma60,
        },
        "macd": {
            "dif": _safe_float(last.get("dif")),
            "dea": _safe_float(last.get("dea")),
            "macd": _safe_float(last.get("macd")),
            "cross": "金叉"
            if _safe_float(prev.get("dif")) is not None
            and _safe_float(prev.get("dea")) is not None
            and _safe_float(last.get("dif")) is not None
            and _safe_float(last.get("dea")) is not None
            and prev["dif"] < prev["dea"]
            and last["dif"] >= last["dea"]
            else (
                "死叉"
                if _safe_float(prev.get("dif")) is not None
                and _safe_float(prev.get("dea")) is not None
                and prev["dif"] > prev["dea"]
                and last["dif"] < last["dea"]
                else "无"
            ),
        },
        "rsi": _safe_float(last.get("rsi")),
        "kdj": {
            "k": _safe_float(last.get("k")),
            "d": _safe_float(last.get("d")),
            "j": _safe_float(last.get("j")),
        },
        "boll": {
            "upper": _safe_float(last.get("boll_upper")),
            "mid": _safe_float(last.get("boll_mid")),
            "lower": _safe_float(last.get("boll_lower")),
        },
        "volume": {
            "latest": _safe_float(last["volume"]),
            "vol_ma5": _safe_float(vol_ma5),
            "vol_ratio": vol_ratio,
        },
        "trend": trend,
        "recent_bars": bars,
    }

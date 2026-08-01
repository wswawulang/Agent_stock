"""持仓与历史购票沉淀（本地 JSON 持久化）。"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from app.data.hub import normalize_symbol

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_DATA_DIR.mkdir(parents=True, exist_ok=True)
_POSITIONS_FILE = _DATA_DIR / "positions.json"
_HISTORY_FILE = _DATA_DIR / "history.json"


def _load(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 %s 失败: %s", path, exc)
        return []


def _save(path: Path, data: List[Dict[str, Any]]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------- #
# 持仓
# ---------------------------------------------------------------------- #

def list_positions() -> List[Dict[str, Any]]:
    return _load(_POSITIONS_FILE)


def add_position(
    symbol: str,
    name: str = "",
    cost_price: Optional[float] = None,
    shares: Optional[float] = None,
    note: str = "",
) -> Dict[str, Any]:
    code = normalize_symbol(symbol)
    positions = _load(_POSITIONS_FILE)
    # 已存在则更新
    for p in positions:
        if p.get("symbol") == code:
            p.update(
                {
                    "name": name or p.get("name") or code,
                    "cost_price": cost_price if cost_price is not None else p.get("cost_price"),
                    "shares": shares if shares is not None else p.get("shares"),
                    "note": note or p.get("note", ""),
                    "updated_at": datetime.now().isoformat(),
                }
            )
            _save(_POSITIONS_FILE, positions)
            return p
    item = {
        "id": str(uuid4()),
        "symbol": code,
        "name": name or code,
        "cost_price": cost_price,
        "shares": shares,
        "note": note,
        "created_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat(),
    }
    positions.append(item)
    _save(_POSITIONS_FILE, positions)
    return item


def remove_position(symbol: str) -> bool:
    code = normalize_symbol(symbol)
    positions = _load(_POSITIONS_FILE)
    new = [p for p in positions if p.get("symbol") != code]
    if len(new) == len(positions):
        return False
    _save(_POSITIONS_FILE, new)
    return True


# ---------------------------------------------------------------------- #
# 历史购票（分析/交易记录沉淀）
# ---------------------------------------------------------------------- #

def list_history(limit: int = 50) -> List[Dict[str, Any]]:
    data = _load(_HISTORY_FILE)
    return data[-limit:][::-1]  # 最新在前


def add_history(
    symbol: str,
    name: str = "",
    action: str = "analyze",  # analyze / buy / sell / watch
    price: Optional[float] = None,
    verdict: Optional[str] = None,
    note: str = "",
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    code = normalize_symbol(symbol)
    history = _load(_HISTORY_FILE)
    item = {
        "id": str(uuid4()),
        "symbol": code,
        "name": name or code,
        "action": action,
        "price": price,
        "verdict": verdict,
        "note": note,
        "meta": meta or {},
        "created_at": datetime.now().isoformat(),
    }
    history.append(item)
    _save(_HISTORY_FILE, history)
    return item


def clear_history() -> None:
    _save(_HISTORY_FILE, [])

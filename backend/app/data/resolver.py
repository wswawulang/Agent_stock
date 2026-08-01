"""股票名称/代码解析。"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from app.data.http_util import http_get
from app.data.hub import normalize_symbol, market_prefix

logger = logging.getLogger(__name__)


def resolve_symbol(query: str) -> Dict[str, Any]:
    """
    输入代码或名称，返回 {code, name, source}。
    纯数字直接规范化；中文/字母走新浪搜索建议。
    """
    q = (query or "").strip()
    if not q:
        raise ValueError("请输入股票代码或名称")

    # 纯数字或带前缀
    digits = re.sub(r"\D", "", q)
    if digits and len(digits) >= 6:
        code = normalize_symbol(q)
        return {"code": code, "name": code, "source": "input"}

    # 名称搜索（新浪）
    url = f"https://suggest3.sinajs.cn/suggest/type=11&key={q}"
    resp = http_get(url, referer="https://suggest3.sinajs.cn/", timeout=8)
    text = resp.content.decode("gbk", errors="ignore")
    m = re.search(r'="([^"]*)"', text)
    if not m or not m.group(1):
        raise ValueError(f"未找到股票: {q}")
    parts = m.group(1).split(",")
    # 格式: name,type,code,fullcode,name,...
    if len(parts) < 4:
        raise ValueError(f"未找到股票: {q}")
    code = normalize_symbol(parts[2])
    name = parts[0] or code
    return {"code": code, "name": name, "source": "sina"}


def search_symbols(keyword: str, limit: int = 8) -> List[Dict[str, Any]]:
    """搜索候选列表（供前端联想）。"""
    q = (keyword or "").strip()
    if not q:
        return []
    url = f"https://suggest3.sinajs.cn/suggest/type=11&key={q}"
    try:
        resp = http_get(url, referer="https://suggest3.sinajs.cn/", timeout=8)
        text = resp.content.decode("gbk", errors="ignore")
        m = re.search(r'="([^"]*)"', text)
        if not m or not m.group(1):
            return []
        # 新浪返回多条用 \n 分隔
        results = []
        for line in m.group(1).split("\n"):
            parts = line.split(",")
            if len(parts) >= 4:
                results.append(
                    {
                        "code": normalize_symbol(parts[2]),
                        "name": parts[0] or parts[2],
                        "full_code": parts[3],
                    }
                )
        return results[:limit]
    except Exception as exc:  # noqa: BLE001
        logger.debug("搜索失败: %s", exc)
        return []

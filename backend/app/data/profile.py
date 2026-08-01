"""公司资料：行业、概念、题材、主营业务（东财 F10，带缓存）。"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from app.data.http_util import http_get
from app.data.hub import normalize_symbol

logger = logging.getLogger(__name__)

# 资料变化缓慢，内存缓存 24 小时
_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}
_TTL = 24 * 3600

_F10_BASE = "https://emweb.securities.eastmoney.com/PC_HSF10"
_REFERER = "https://emweb.securities.eastmoney.com/"

# 风格/交易/指数类板块黑名单（不属于"概念"）
_BOARD_STOP = {
    "题材股", "小盘股", "大盘股", "中盘股", "高市净率", "低市净率", "高市盈率", "低市盈率",
    "融资融券", "深股通", "沪股通", "港股通", "QFII重仓", "基金重仓", "社保重仓", "机构重仓",
    "创业板综", "深成500", "中证500", "沪深300", "上证50", "上证180", "中证1000", "深证100",
    "股权激励", "员工持股", "转债标的", "次新股", "ST股", "含可转债", "含H股", "含B股", "AB股",
    "举牌", "破发", "破净", "高送转", "低价股", "高价股", "百元股", "预盈预增", "预亏预减",
    "MSCI中国", "富时罗素", "标普道琼斯", "证金持股", "国资入股", "标准普尔",
    "权重股", "行业龙头", "茅指数", "宁组合", "消费风格", "成长风格", "价值风格",
    "东方财富热股", "人气股", "热股", "央视50", "央视财经50", "HS300", "深证成指",
}


def fetch_profile(symbol: str) -> Dict[str, Any]:
    """
    拉取公司资料：
    - industry: 所属行业（东财一级）
    - concepts: 概念板块列表（已过滤地区/风格/指数板块）
    - themes: 核心题材关键词（主营业务类要点）
    - main_business: 主营构成（按产品优先，含收入占比）
    """
    code = normalize_symbol(symbol)
    hit = _CACHE.get(code)
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]

    profile: Dict[str, Any] = {
        "industry": None,
        "concepts": [],
        "themes": [],
        "main_business": None,
    }
    em_code = _to_em_code(code)

    # 1) 核心题材：所属板块（行业+概念）与题材要点
    try:
        resp = http_get(
            f"{_F10_BASE}/CoreConception/PageAjax",
            params={"code": em_code},
            referer=_REFERER,
            timeout=10,
        )
        data = resp.json() or {}
        industry, concepts = _split_boards(data.get("ssbk") or [])
        profile["industry"] = industry
        profile["concepts"] = concepts
        profile["themes"] = [
            p["KEYWORD"]
            for p in (data.get("hxtc") or [])
            if p.get("KEY_CLASSIF") == "主营业务" and p.get("KEYWORD")
        ][:6]
    except Exception as exc:  # noqa: BLE001
        logger.debug("核心题材拉取失败 %s: %s", code, exc)

    # 2) 经营分析：主营构成（按产品优先，其次按行业）
    try:
        resp = http_get(
            f"{_F10_BASE}/BusinessAnalysis/PageAjax",
            params={"code": em_code},
            referer=_REFERER,
            timeout=10,
        )
        data = resp.json() or {}
        profile["main_business"] = _main_business(data.get("zygcfx") or [])
    except Exception as exc:  # noqa: BLE001
        logger.debug("主营构成拉取失败 %s: %s", code, exc)

    _CACHE[code] = (time.time(), profile)
    return profile


def _to_em_code(code: str) -> str:
    """300364 -> SZ300364；600519 -> SH600519。"""
    if code.startswith(("6", "9")):
        return f"SH{code}"
    return f"SZ{code}"


def _split_boards(boards: List[Dict[str, Any]]) -> tuple[Optional[str], List[str]]:
    """把所属板块拆成 行业（rank=1）与 概念（rank>3 且过滤噪音板块）。"""
    industry: Optional[str] = None
    concepts: List[str] = []
    for b in boards:
        name = (b.get("BOARD_NAME") or "").strip()
        if not name:
            continue
        rank = b.get("BOARD_RANK") or 99
        if rank == 1:
            industry = name
            continue
        # rank 2-3 是行业二/三级分类，不算概念
        if rank <= 3:
            continue
        if _is_noise_board(name):
            continue
        if name not in concepts:
            concepts.append(name)
    return industry, concepts[:12]


def _is_noise_board(name: str) -> bool:
    # 东财部分指数板块带下划线后缀，如 上证180_
    clean = name.rstrip("_")
    if clean in _BOARD_STOP:
        return True
    # 地区板块，如 北京板块 / 上海板块
    if clean.endswith("板块"):
        return True
    # 交易异动类，如 昨日涨停 / 今日主力流入
    if clean.startswith(("昨日", "今日", "上周", "本月", "连续")):
        return True
    return False


def _main_business(items: List[Dict[str, Any]]) -> Optional[str]:
    """从主营构成取最新报告期：按产品(type=2)优先，其次按行业(type=1)。"""
    if not items:
        return None
    latest = max(str(i.get("REPORT_DATE") or "") for i in items)
    pool = [i for i in items if str(i.get("REPORT_DATE") or "") == latest]
    for op_type in ("2", "1"):
        seg = [
            i for i in pool
            if str(i.get("MAINOP_TYPE")) == op_type
            and i.get("ITEM_NAME")
            and "其他" not in str(i["ITEM_NAME"])
        ]
        if seg:
            seg.sort(key=lambda i: -(i.get("MBI_RATIO") or 0))
            parts = []
            for i in seg[:3]:
                ratio = i.get("MBI_RATIO")
                if ratio:
                    parts.append(f"{i['ITEM_NAME']}({ratio * 100:.0f}%)")
                else:
                    parts.append(str(i["ITEM_NAME"]))
            return "、".join(parts)
    return None

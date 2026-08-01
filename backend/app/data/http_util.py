"""HTTP 请求工具：带重试与浏览器头。"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

import requests

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def http_get(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 12.0,
    retries: int = 2,
    referer: Optional[str] = None,
) -> requests.Response:
    """带重试的 GET。"""
    hdrs = dict(DEFAULT_HEADERS)
    if referer:
        hdrs["Referer"] = referer
    if headers:
        hdrs.update(headers)
    last_exc: Optional[Exception] = None
    for i in range(retries + 1):
        try:
            resp = requests.get(url, params=params, headers=hdrs, timeout=timeout)
            resp.raise_for_status()
            resp.encoding = "utf-8"  # JSON 里的 \u 转义是 ASCII，统一用 UTF-8
            return resp
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            logger.debug("HTTP GET 失败(%s/%s) %s: %s", i + 1, retries + 1, url, exc)
            time.sleep(0.4 * (i + 1))
    raise RuntimeError(f"请求失败: {url}") from last_exc

"""NeoData 可插拔适配器（无 Key 时跳过）。"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import httpx

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class NeoDataAdapter:
    """NeoData 金融数据适配器骨架。"""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    @property
    def enabled(self) -> bool:
        return self.settings.has_neodata

    async def fetch_quote(self, symbol: str) -> Dict[str, Any]:
        """拉取行情；未配置时返回空。"""
        if not self.enabled:
            logger.info("NeoData 未配置，跳过行情拉取 symbol=%s", symbol)
            return {}
        url = f"{self.settings.neodata_base_url.rstrip('/')}/quote/{symbol}"
        headers = {"Authorization": f"Bearer {self.settings.neodata_api_key}"}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                return resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning("NeoData 行情拉取失败: %s", exc)
            return {"error": str(exc)}

    async def fetch_financials(self, symbol: str) -> Dict[str, Any]:
        """拉取财务；未配置时返回空。"""
        if not self.enabled:
            logger.info("NeoData 未配置，跳过财务拉取 symbol=%s", symbol)
            return {}
        url = f"{self.settings.neodata_base_url.rstrip('/')}/financials/{symbol}"
        headers = {"Authorization": f"Bearer {self.settings.neodata_api_key}"}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                return resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning("NeoData 财务拉取失败: %s", exc)
            return {"error": str(exc)}

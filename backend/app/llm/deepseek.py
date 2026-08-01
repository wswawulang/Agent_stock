"""DeepSeek LLM 客户端（OpenAI 兼容）。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Optional

from openai import AsyncOpenAI

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class DeepSeekClient:
    """封装 DeepSeek Chat Completions。"""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self._client: Optional[AsyncOpenAI] = None
        if self.settings.has_deepseek:
            self._client = AsyncOpenAI(
                api_key=self.settings.deepseek_api_key,
                base_url=self.settings.deepseek_base_url,
                timeout=self.settings.llm_timeout,
                max_retries=self.settings.llm_max_retries,
            )

    @property
    def available(self) -> bool:
        return self._client is not None

    async def chat(
        self,
        system: str,
        user: str,
        temperature: Optional[float] = None,
    ) -> str:
        """普通文本对话。"""
        if not self._client:
            raise RuntimeError("未配置 DEEPSEEK_API_KEY，无法调用大模型")

        resp = await self._client.chat.completions.create(
            model=self.settings.deepseek_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature
            if temperature is not None
            else self.settings.llm_temperature,
        )
        content = resp.choices[0].message.content or ""
        return content.strip()

    async def chat_json(
        self,
        system: str,
        user: str,
        temperature: Optional[float] = None,
    ) -> Dict[str, Any]:
        """要求模型返回 JSON，并尽量解析。"""
        enriched_system = (
            system
            + "\n\n你必须只输出合法 JSON 对象，不要 markdown 代码块，不要额外说明文字。"
        )
        text = await self.chat(enriched_system, user, temperature=temperature)
        return parse_json_loose(text)


def parse_json_loose(text: str) -> Dict[str, Any]:
    """宽松解析模型输出的 JSON。"""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
        return {"raw": data}
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
        logger.warning("JSON 解析失败，回退为原文摘要")
        return {"summary": text[:500], "content": text, "parse_error": True}

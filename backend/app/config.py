"""应用配置。"""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

# 同时尝试 backend/.env 与项目根目录 .env
_BACKEND_DIR = Path(__file__).resolve().parents[1]
_PROJECT_ROOT = _BACKEND_DIR.parent
_ENV_CANDIDATES = (
    Path.cwd() / ".env",
    _BACKEND_DIR / ".env",
    _PROJECT_ROOT / ".env",
)
_ENV_FILES = tuple(str(p) for p in _ENV_CANDIDATES if p.exists()) or (".env",)


class Settings(BaseSettings):
    """从环境变量加载配置。"""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"

    neodata_api_key: str = ""
    neodata_base_url: str = ""

    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    llm_timeout: float = 120.0
    llm_max_retries: int = 2
    llm_temperature: float = 0.4

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def has_deepseek(self) -> bool:
        return bool(self.deepseek_api_key and self.deepseek_api_key != "sk-your-key-here")

    @property
    def has_neodata(self) -> bool:
        return bool(self.neodata_api_key and self.neodata_base_url)


@lru_cache
def get_settings() -> Settings:
    return Settings()

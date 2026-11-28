from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/ccdev"
    app_name: str = "股东会议案表决（虚构演示）"
    # 演示种子议案的默认有效期（天），R3 短截止议案单独配置秒数
    seed_proposal_days: int = 7
    seed_short_deadline_seconds: int = 120
    # 增发认购：先配后缴方案的缴款期限（秒，自分配完成起算）
    seed_pay_window_seconds: int = 300
    cors_origins: str = "http://localhost:5173,http://localhost:8080,http://127.0.0.1:5173"


@lru_cache
def get_settings() -> Settings:
    return Settings()

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, SecretStr
from arq.connections import RedisSettings
from typing import ClassVar


class Settings(BaseSettings):
    DATABASE_URL: str

    BOT_TOKEN: str | None = None

    WEBHOOK_BASE_URL: str = ""
    WEBHOOK_PATH: str = "/telegram/webhook"
    WEBHOOK_SECRET: str = ""

    WEB_SERVER_HOST: str = "127.0.0.1"
    WEB_SERVER_PORT: int = 8080

    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str
    JWT_ISSUER: str
    JWT_AUDIENCE: str

    ACCESS_TOKEN_EXPIRE_MINUTES: int
    REFRESH_TOKEN_EXPIRE_DAYS: int

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    TOKENIZER_ENCODING: str

    OPENAI_API_KEY: SecretStr | None = None
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    MIN_SIMILARITY: float = Field(default=0.65, ge=-1, le=1)

    REDIS_SETTINGS: ClassVar[RedisSettings] = RedisSettings(host="redis", port=6379)
    QUEUE_NAME: str = "rag:demo"


settings = Settings()
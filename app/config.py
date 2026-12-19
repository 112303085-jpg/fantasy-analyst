"""設定都從環境變數讀取，部署平台上填好即可。"""

import os
from dataclasses import dataclass


@dataclass
class Settings:
    yahoo_client_id: str = os.environ.get("YAHOO_CLIENT_ID", "")
    yahoo_client_secret: str = os.environ.get("YAHOO_CLIENT_SECRET", "")
    base_url: str = os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")
    secret_key: str = os.environ.get("SECRET_KEY", "dev-only-change-me")
    database_url: str = os.environ.get("DATABASE_URL", "sqlite:///./fantasy_analyst.db")
    demo_mode: bool = os.environ.get("DEMO_MODE", "0") == "1"

    @property
    def redirect_uri(self) -> str:
        return f"{self.base_url}/auth/callback"

    @property
    def yahoo_ready(self) -> bool:
        return bool(self.yahoo_client_id and self.yahoo_client_secret)


settings = Settings()

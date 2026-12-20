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
    # 個人模式（Colab／自己電腦）：只有一位使用者，授權存在檔案裡，用授權碼登入
    local_mode: bool = os.environ.get("LOCAL_MODE", "0") == "1"
    data_dir: str = os.environ.get("DATA_DIR", ".")

    @property
    def token_file(self) -> str:
        return os.path.join(self.data_dir, "yahoo_token.json")

    @property
    def redirect_uri(self) -> str:
        if self.local_mode:
            # 要跟 Yahoo app 設定的 Redirect URI 一模一樣；沒設定就用 oob（Yahoo 直接顯示授權碼）
            return os.environ.get("YAHOO_REDIRECT_URI", "oob")
        return f"{self.base_url}/auth/callback"

    @property
    def yahoo_ready(self) -> bool:
        return bool(self.yahoo_client_id and self.yahoo_client_secret)


settings = Settings()

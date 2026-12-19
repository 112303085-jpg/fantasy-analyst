"""持續登入的使用者：每天在 waiver 處理前，先幫他們把推薦算好存進資料庫。
    python -m jobs.precompute
"""

from __future__ import annotations

import sys
import traceback

from app.config import settings
from app.data import store
from app.data.yahoo import YahooClient, YahooOAuth, YahooSource
from app.main import load_shared
from app.service import DEFAULT_SETTINGS, analyze


def main() -> int:
    oauth = YahooOAuth(settings.yahoo_client_id, settings.yahoo_client_secret, settings.redirect_uri)
    shared = load_shared({})
    users = store.persistent_users()
    print(f"持續登入的使用者：{len(users)} 人")
    for guid, refresh in users:
        try:
            token = oauth.refresh(refresh)
            token.setdefault("refresh_token", refresh)
            store.update_refresh_token(guid, token["refresh_token"])
            src = YahooSource(YahooClient(oauth, token))
            for lg in src.leagues():
                key = lg["league_key"]
                cache_key = f"past:{guid}:{key}"
                cached, _ = store.get_blob(cache_key, {})
                past = {int(k): v for k, v in (cached or {}).items()}
                data, new = src.league_data(key, past)
                if new:
                    store.put_blob(cache_key, {**{str(k): v for k, v in past.items()},
                                               **{str(k): v for k, v in new.items()}})
                cfg = {**DEFAULT_SETTINGS, **store.get_settings(guid, key)}
                store.save_recommendation(guid, key, analyze(data, shared, cfg))
                print(f"  {guid[:6]}… {lg['name']} 完成")
        except Exception:
            print(f"  {guid[:6]}… 失敗")
            traceback.print_exc()
    return 0


if __name__ == "__main__":
    sys.exit(main())

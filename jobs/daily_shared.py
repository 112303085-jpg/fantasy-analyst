"""每日共用資料：賽程、已結束比賽的 box score、ESPN 傷兵名單（含變化偵測）。

所有使用者共用，每天跑一次就好（GitHub Actions）。第一次執行會補抓整季的 box score。
    python -m jobs.daily_shared
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from app.data import store
from app.data.espn import fetch_injuries, groq_estimate_out_days, snapshot_diff
from app.data.nba_cdn import fetch_boxscore, fetch_schedule


def main() -> int:
    now = datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    with httpx.Client(follow_redirects=True) as client:
        games = fetch_schedule(client)
        store.save_schedule(games)
        print(f"賽程：{len(games)} 場")

        done = store.logged_game_ids()
        todo = [g for g in games if g.status == 3 and g.us_date < today and g.game_id not in done]
        print(f"需要補抓 box score：{len(todo)} 場")
        failed = 0
        for i, g in enumerate(todo, 1):
            try:
                store.save_game_logs(fetch_boxscore(client, g))
            except httpx.HTTPError as e:
                failed += 1
                print(f"  {g.game_id} 失敗：{e}")
            if i % 50 == 0:
                print(f"  已完成 {i}/{len(todo)}")
            time.sleep(0.3)

        try:
            injuries = fetch_injuries(client, today)
        except httpx.HTTPError as e:
            injuries = None
            print(f"ESPN 傷兵名單抓取失敗（{e}），沿用上一次的資料")
        if injuries is not None:
            for inj in injuries:
                if inj["status"].lower() == "out" and not inj["return_date"]:
                    inj["est_days"] = groq_estimate_out_days(inj["comment"])
            prev, _ = store.get_blob("injuries", {"list": [], "changed_at": None})
            events = snapshot_diff(prev.get("list", []), injuries)
            changed_at = now.isoformat() if events else prev.get("changed_at")
            store.put_blob("injuries", {"list": injuries, "changed_at": changed_at})
            if events:
                old, _ = store.get_blob("injury_events", [])
                store.put_blob("injury_events", (events + (old or []))[:300])
            print(f"傷兵名單：{len(injuries)} 人，變化 {len(events)} 筆")

    store.put_blob("shared_meta", {"updated_at": now.isoformat()})
    return 1 if failed > len(todo) // 2 and todo else 0


if __name__ == "__main__":
    sys.exit(main())

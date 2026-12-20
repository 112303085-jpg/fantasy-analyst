"""每日共用資料：賽程、已結束比賽的 box score、傷兵名單（含變化偵測）。

預設用 ESPN 的公開 API（Colab、GitHub Actions 都抓得到）；設定 NBA_SOURCE=nba 改用 NBA 官方 CDN
（它會擋大部分雲端主機）。第一次執行會補抓整季的 box score。
    python -m jobs.daily_shared
"""

from __future__ import annotations

import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from app.data import espn_api, store
from app.data.espn import groq_estimate_out_days, snapshot_diff

AHEAD_DAYS = 21      # 賽程往後抓三週（本週剩下的比賽 + 之後幾週）
RECHECK_DAYS = 3     # 最近幾天的賽程每次都重抓（比賽狀態會變）


def season_start(today: date) -> date:
    y = today.year if today.month >= 9 else today.year - 1
    return date(y, 10, 15)


def update_espn(client: httpx.Client, today: date) -> tuple[int, int]:
    scanned, _ = store.get_blob("espn_scanned_dates", [])
    scanned = set(scanned or [])
    d, end = season_start(today), today + timedelta(days=AHEAD_DAYS)
    games = []
    while d <= end:
        key = d.isoformat()
        if key not in scanned or d >= today - timedelta(days=RECHECK_DAYS):
            try:
                games += espn_api.fetch_scoreboard(client, d)
                if d < today - timedelta(days=RECHECK_DAYS):
                    scanned.add(key)
            except httpx.HTTPError as e:
                print(f"  {key} 賽程失敗：{e}")
            time.sleep(0.15)
        d += timedelta(days=1)
    store.save_schedule(games)
    store.put_blob("espn_scanned_dates", sorted(scanned))

    done = store.logged_game_ids()
    todo = [g for g in store.load_schedule() if g.status == 3 and g.game_id not in done]
    print(f"賽程：更新 {len(games)} 場；需要補抓 box score：{len(todo)} 場")
    failed = 0
    for i, g in enumerate(todo, 1):
        try:
            store.save_game_logs(espn_api.fetch_summary(client, g))
        except httpx.HTTPError as e:
            failed += 1
            print(f"  {g.game_id} 失敗：{e}")
        if i % 50 == 0:
            print(f"  已完成 {i}/{len(todo)}")
        time.sleep(0.2)
    return len(todo), failed


def update_nba(client: httpx.Client, today: date) -> tuple[int, int]:
    from app.data.nba_cdn import fetch_boxscore, fetch_schedule
    games = fetch_schedule(client)
    store.save_schedule(games)
    done = store.logged_game_ids()
    todo = [g for g in games if g.status == 3 and g.us_date < today and g.game_id not in done]
    print(f"賽程：{len(games)} 場；需要補抓 box score：{len(todo)} 場")
    failed = 0
    for g in todo:
        try:
            store.save_game_logs(fetch_boxscore(client, g))
        except httpx.HTTPError:
            failed += 1
        time.sleep(0.3)
    return len(todo), failed


def update_injuries(client: httpx.Client, now: datetime) -> None:
    try:
        injuries = espn_api.fetch_injuries(client)
    except (httpx.HTTPError, ValueError) as e:
        print(f"傷兵名單抓取失敗（{e}），沿用上一次的資料")
        return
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


def main() -> int:
    now = datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    source = os.environ.get("NBA_SOURCE", "espn")
    with httpx.Client(follow_redirects=True) as client:
        todo, failed = (update_nba if source == "nba" else update_espn)(client, today)
        update_injuries(client, now)
        try:
            own = espn_api.fetch_ownership(client, today)
            store.put_blob("ownership", own)
            print(f"持有率：{len(own)} 人")
        except Exception as e:  # 持有率只是參考，抓不到不影響其他資料
            print(f"持有率抓取失敗：{e}")
    store.put_blob("shared_meta", {"updated_at": now.isoformat(), "source": source})
    print("完成")
    return 1 if todo and failed > todo // 2 else 0


if __name__ == "__main__":
    sys.exit(main())

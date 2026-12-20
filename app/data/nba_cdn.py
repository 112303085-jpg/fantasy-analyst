"""NBA 官方 CDN 的公開 JSON：賽程與每場 box score。

這是 cdn.nba.com 的靜態檔，不是常擋雲端伺服器的 stats.nba.com。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone

import httpx

from app.data.teams import normalize_team
from app.models import Game

SCHEDULE_URL = "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2_1.json"
BOXSCORE_URL = "https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{game_id}.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/126.0 Safari/537.36",
           "Referer": "https://www.nba.com/", "Origin": "https://www.nba.com", "Accept": "application/json"}


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_schedule(data: dict) -> list[Game]:
    games: list[Game] = []
    for gd in data.get("leagueSchedule", {}).get("gameDates", []):
        for g in gd.get("games", []):
            gid = str(g.get("gameId", ""))
            # 只收例行賽（002…，季中錦標賽的分組賽也在內）；季前賽 001…、盃賽冠軍戰 006… 不算 fantasy
            if not gid.startswith("002"):
                continue
            est = _parse_dt(g.get("gameDateEst")) or _parse_dt(g.get("gameDateTimeEst"))
            utc = _parse_dt(g.get("gameDateTimeUTC")) or _parse_dt(g.get("gameDateUTC"))
            if est is None or utc is None:
                continue
            home = normalize_team(g.get("homeTeam", {}).get("teamTricode"))
            away = normalize_team(g.get("awayTeam", {}).get("teamTricode"))
            if not home or not away:
                continue
            games.append(Game(game_id=gid, us_date=est.date(), start_utc=utc, home=home, away=away,
                              status=int(g.get("gameStatus", 1) or 1)))
    return games


_MIN_RE = re.compile(r"PT(?:(\d+)M)?(?:([\d.]+)S)?")


def parse_minutes(s: str | None) -> float:
    if not s:
        return 0.0
    if ":" in s:
        mm, ss = s.split(":", 1)
        return int(mm) + float(ss) / 60
    m = _MIN_RE.fullmatch(s)
    if not m:
        return 0.0
    return int(m.group(1) or 0) + float(m.group(2) or 0) / 60


def parse_boxscore(data: dict, us_date: date) -> list[dict]:
    """回傳每位球員一列；沒上場的人也列出（played=False），用來判斷「有他／沒他」。"""
    game = data.get("game", {})
    gid = str(game.get("gameId", ""))
    rows = []
    for side in ("homeTeam", "awayTeam"):
        t = game.get(side, {})
        team = normalize_team(t.get("teamTricode"))
        for p in t.get("players", []):
            st = p.get("statistics", {}) or {}
            minutes = parse_minutes(st.get("minutes") or st.get("minutesCalculated"))
            played = str(p.get("played", "0")) == "1" and minutes > 0
            name = p.get("name") or f"{p.get('firstName', '')} {p.get('familyName', '')}".strip()
            rows.append({
                "nba_id": str(p.get("personId")), "name": name, "team": team, "game_id": gid,
                "us_date": us_date, "min": round(minutes, 2), "played": played,
                "position": p.get("position", "") or "",
                "FGM": st.get("fieldGoalsMade", 0), "FGA": st.get("fieldGoalsAttempted", 0),
                "FTM": st.get("freeThrowsMade", 0), "FTA": st.get("freeThrowsAttempted", 0),
                "3PTM": st.get("threePointersMade", 0), "PTS": st.get("points", 0),
                "REB": st.get("reboundsTotal", 0), "AST": st.get("assists", 0),
                "ST": st.get("steals", 0), "BLK": st.get("blocks", 0), "TO": st.get("turnovers", 0),
            })
    return rows


def fetch_schedule(client: httpx.Client) -> list[Game]:
    r = client.get(SCHEDULE_URL, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return parse_schedule(r.json())


def fetch_boxscore(client: httpx.Client, game: Game) -> list[dict]:
    r = client.get(BOXSCORE_URL.format(game_id=game.game_id), headers=HEADERS, timeout=30)
    r.raise_for_status()
    return parse_boxscore(r.json(), game.us_date)

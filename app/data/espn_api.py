"""ESPN 的公開 JSON API：每日賽程、box score、傷兵名單。

NBA 官方 CDN 會擋 Google Colab 這類雲端主機（回 403），ESPN 的 API 不會，所以預設用 ESPN。
- 賽程：scoreboard?dates=YYYYMMDD（一次一天；查詢的日期就是美東比賽日）
- box score：summary?event=<id>
- 傷兵：injuries（含預計回歸日期）
- 持有率：ESPN fantasy 的球員列表（percentOwned），當作「這個人有多少人搶」的參考
"""

from __future__ import annotations

from datetime import date

import httpx

from app.data.nba_cdn import _parse_dt
from app.data.teams import ESPN_TEAM_NAMES, normalize_team
from app.models import Game

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
HEADERS = {"User-Agent": "Mozilla/5.0 (FantasyAnalyst)", "Accept": "application/json"}
_STATE = {"pre": 1, "in": 2, "post": 3}


def parse_scoreboard(data: dict, us_date: date) -> list[Game]:
    games = []
    for e in data.get("events", []):
        if (e.get("season") or {}).get("type") != 2:        # 只收例行賽
            continue
        comp = (e.get("competitions") or [{}])[0]
        teams = {c.get("homeAway"): normalize_team((c.get("team") or {}).get("abbreviation"))
                 for c in comp.get("competitors", [])}
        start = _parse_dt(e.get("date") or comp.get("date"))
        if not teams.get("home") or not teams.get("away") or start is None:
            continue
        st = ((e.get("status") or {}).get("type") or {})
        status = 3 if st.get("completed") else _STATE.get(st.get("state"), 1)
        games.append(Game(game_id=str(e["id"]), us_date=us_date, start_utc=start,
                          home=teams["home"], away=teams["away"], status=status))
    return games


def _made_att(s: str) -> tuple[int, int]:
    try:
        m, a = s.split("-")
        return int(m), int(a)
    except (ValueError, AttributeError):
        return 0, 0


def _num(s) -> float:
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def parse_summary(data: dict, game: Game) -> list[dict]:
    rows = []
    for t in (data.get("boxscore") or {}).get("players", []):
        team = normalize_team((t.get("team") or {}).get("abbreviation"))
        for block in t.get("statistics", []):
            names = block.get("names") or block.get("labels") or []
            for a in block.get("athletes", []):
                ath = a.get("athlete") or {}
                st = dict(zip(names, a.get("stats") or []))
                minutes = _num(st.get("MIN"))
                played = bool(st) and not a.get("didNotPlay") and minutes > 0
                fgm, fga = _made_att(st.get("FG", ""))
                tpm, _ = _made_att(st.get("3PT", ""))
                ftm, fta = _made_att(st.get("FT", ""))
                rows.append({
                    "nba_id": f"E{ath.get('id')}", "name": ath.get("displayName", ""), "team": team,
                    "game_id": game.game_id, "us_date": game.us_date, "min": minutes if played else 0.0,
                    "played": played, "position": (ath.get("position") or {}).get("abbreviation", "") or "",
                    "FGM": fgm, "FGA": fga, "FTM": ftm, "FTA": fta, "3PTM": tpm,
                    "PTS": _num(st.get("PTS")), "REB": _num(st.get("REB")), "AST": _num(st.get("AST")),
                    "ST": _num(st.get("STL")), "BLK": _num(st.get("BLK")), "TO": _num(st.get("TO")),
                })
    return rows


def parse_injuries(data: dict) -> list[dict]:
    out = []
    for team in data.get("injuries", []):
        team_code = ESPN_TEAM_NAMES.get(team.get("displayName", ""), "")
        for inj in team.get("injuries", []):
            ath = inj.get("athlete") or {}
            details = inj.get("details") or {}
            rd = details.get("returnDate")
            try:
                ret = date.fromisoformat(rd[:10]) if rd else None
            except ValueError:
                ret = None
            out.append({
                "name": ath.get("displayName", ""),
                "team": normalize_team((ath.get("team") or {}).get("abbreviation")) or team_code,
                "status": inj.get("status", ""),
                "fantasy_status": ((details.get("fantasyStatus") or {}).get("abbreviation") or ""),
                "return_date": ret, "return_text": rd or "",
                "comment": inj.get("shortComment") or inj.get("longComment") or "",
            })
    return out


def fetch_scoreboard(client: httpx.Client, d: date) -> list[Game]:
    r = client.get(f"{BASE}/scoreboard", params={"dates": d.strftime("%Y%m%d")}, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return parse_scoreboard(r.json(), d)


def fetch_summary(client: httpx.Client, game: Game) -> list[dict]:
    r = client.get(f"{BASE}/summary", params={"event": game.game_id}, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return parse_summary(r.json(), game)


def fetch_injuries(client: httpx.Client) -> list[dict]:
    r = client.get(f"{BASE}/injuries", headers=HEADERS, timeout=30)
    r.raise_for_status()
    return parse_injuries(r.json())


FANTASY_URL = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/fba/seasons/{season}/players"


def espn_season(today: date) -> int:
    """ESPN 用球季結束的年份：2026-27 球季 = 2027。"""
    return today.year + 1 if today.month >= 8 else today.year


def parse_ownership(data: list) -> dict[str, float]:
    """回傳 {正規化名字: 持有率 0-100}。"""
    from app.data.names import normalize_name
    out: dict[str, float] = {}
    for p in data or []:
        pct = (p.get("ownership") or {}).get("percentOwned")
        name = p.get("fullName")
        if name and pct is not None:
            key = normalize_name(name)
            out[key] = max(out.get(key, 0.0), round(float(pct), 1))
    return out


def fetch_ownership(client: httpx.Client, today: date) -> dict[str, float]:
    import json
    flt = {"players": {"limit": 1500, "sortPercOwned": {"sortPriority": 1, "sortAsc": False}}}
    r = client.get(FANTASY_URL.format(season=espn_season(today)),
                   params={"scoringPeriodId": 0, "view": "players_wl"},
                   headers={**HEADERS, "X-Fantasy-Filter": json.dumps(flt)}, timeout=60)
    r.raise_for_status()
    return parse_ownership(r.json())

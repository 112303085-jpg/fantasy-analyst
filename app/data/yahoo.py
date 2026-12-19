"""Yahoo Fantasy API：OAuth 2.0 登入與聯盟資料。

Yahoo 的 JSON 很特別：清單是 {"0": {...}, "1": {...}, "count": 2}，物件常被拆成
[{a}, {b}, …] 的陣列。下面的 _items / _flat 專門處理這兩種形狀。
"""

from __future__ import annotations

import base64
import time
from datetime import date
from urllib.parse import urlencode

import httpx

from app.categories import (BASE_STATS, YAHOO_DISPLAY_TO_CAT, YAHOO_FGM_FGA_ID, YAHOO_FTM_FTA_ID,
                            YAHOO_STAT_ID_TO_CAT, cat_value)
from app.data.teams import normalize_team
from app.models import LeagueData, LeagueSettings, Matchup, Player, Team

AUTH_URL = "https://api.login.yahoo.com/oauth2/request_auth"
TOKEN_URL = "https://api.login.yahoo.com/oauth2/get_token"
API = "https://fantasysports.yahooapis.com/fantasy/v2/"


# ---------- OAuth ----------

class YahooOAuth:
    def __init__(self, client_id: str, client_secret: str, redirect_uri: str):
        self.client_id, self.client_secret, self.redirect_uri = client_id, client_secret, redirect_uri

    def authorize_url(self, state: str) -> str:
        q = {"client_id": self.client_id, "redirect_uri": self.redirect_uri, "response_type": "code",
             "scope": "fspt-r", "state": state, "language": "zh-tw"}
        return f"{AUTH_URL}?{urlencode(q)}"

    def _post(self, data: dict) -> dict:
        auth = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        r = httpx.post(TOKEN_URL, data=data, headers={"Authorization": f"Basic {auth}"}, timeout=20)
        r.raise_for_status()
        tok = r.json()
        tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
        return tok

    def exchange(self, code: str) -> dict:
        return self._post({"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri})

    def refresh(self, refresh_token: str) -> dict:
        return self._post({"grant_type": "refresh_token", "refresh_token": refresh_token,
                           "redirect_uri": self.redirect_uri})


class YahooClient:
    """token 是 dict（access_token、refresh_token、expires_at）；過期時自動換新。"""

    def __init__(self, oauth: YahooOAuth, token: dict):
        self.oauth, self.token = oauth, token
        self.http = httpx.Client(timeout=30)

    def _access(self) -> str:
        if time.time() >= self.token.get("expires_at", 0):
            new = self.oauth.refresh(self.token["refresh_token"])
            new.setdefault("refresh_token", self.token["refresh_token"])
            self.token = new
        return self.token["access_token"]

    def get(self, path: str) -> dict:
        r = self.http.get(API + path, params={"format": "json"},
                          headers={"Authorization": f"Bearer {self._access()}"})
        r.raise_for_status()
        return r.json()["fantasy_content"]


# ---------- JSON 形狀處理 ----------

def _items(container, name: str) -> list:
    if not isinstance(container, dict):
        return []
    n = int(container.get("count", 0) or 0)
    keys = [str(i) for i in range(n)] if n else sorted((k for k in container if k.isdigit()), key=int)
    return [container[k][name] for k in keys if isinstance(container.get(k), dict) and name in container[k]]


def _flat(x) -> dict:
    out: dict = {}
    if isinstance(x, dict):
        out.update(x)
    elif isinstance(x, list):
        for e in x:
            out.update(_flat(e))
    return out


def _positions(info: dict) -> list[str]:
    ep = info.get("eligible_positions")
    pos: list[str] = []
    if isinstance(ep, list):
        for e in ep:
            if isinstance(e, dict) and "position" in e:
                pos.append(e["position"])
    elif isinstance(ep, dict) and "position" in ep:
        v = ep["position"]
        pos.extend(v if isinstance(v, list) else [v])
    if not pos and info.get("display_position"):
        pos = info["display_position"].split(",")
    return [p for p in pos if p not in {"IL", "IL+", "NA", "BN"}]


def parse_player(entry) -> Player:
    info = _flat(entry[0] if isinstance(entry, list) else entry)
    extra = _flat(entry[1:]) if isinstance(entry, list) else {}
    sel = _flat(extra.get("selected_position", [])).get("position")
    name = info.get("name", {})
    return Player(
        key=info.get("player_key", ""), name=name.get("full", "") if isinstance(name, dict) else str(name),
        team=normalize_team(info.get("editorial_team_abbr")), positions=_positions(info),
        status=info.get("status", "") or "", selected_position=sel,
        injury_note=info.get("injury_note", "") or "",
    )


def parse_stats(stats: list) -> dict[str, float]:
    """team_stats → 原始數據（FGM、FGA…）與類別值。"""
    raw: dict[str, float] = {}
    for s in stats:
        st = s.get("stat", s)
        sid, val = str(st.get("stat_id")), st.get("value")
        if val in (None, "", "-"):
            continue
        if sid in (YAHOO_FGM_FGA_ID, YAHOO_FTM_FTA_ID) and "/" in str(val):
            m, a = (float(x or 0) for x in str(val).split("/"))
            if sid == YAHOO_FGM_FGA_ID:
                raw["FGM"], raw["FGA"] = m, a
            else:
                raw["FTM"], raw["FTA"] = m, a
        elif sid in YAHOO_STAT_ID_TO_CAT:
            raw[YAHOO_STAT_ID_TO_CAT[sid]] = float(val)
    return raw


def cat_values(raw: dict[str, float]) -> dict[str, float]:
    vals = dict(raw)
    for cat in ("FG%", "FT%"):
        made, att = ("FGM", "FGA") if cat == "FG%" else ("FTM", "FTA")
        if att in raw:
            vals[cat] = cat_value(raw, cat)
    return vals


SCORING = {"head": "each", "headone": "most", "roto": "each", "point": "each"}


# ---------- 聯盟資料 ----------

class YahooSource:
    def __init__(self, client: YahooClient):
        self.c = client

    def leagues(self) -> list[dict]:
        fc = self.c.get("users;use_login=1/games;game_keys=nba/leagues")
        user = fc["users"]["0"]["user"]
        out = []
        for game in _items(_flat(user[1:]).get("games", {}), "game"):
            gparts = game if isinstance(game, list) else [game]
            leagues = _flat(gparts[1:]).get("leagues", {})
            for lg in _items(leagues, "league"):
                meta = _flat(lg)
                out.append({"league_key": meta.get("league_key"), "name": meta.get("name"),
                            "num_teams": int(meta.get("num_teams", 0) or 0), "season": meta.get("season"),
                            "scoring_type": SCORING.get(meta.get("scoring_type", "head"), "each")})
        return out

    def settings(self, league_key: str) -> LeagueSettings:
        fc = self.c.get(f"league/{league_key}/settings")
        meta = _flat(fc["league"][0])
        st = _flat(_flat(fc["league"][1:]).get("settings", []))
        slots: list[str] = []
        for rp in st.get("roster_positions", []):
            r = rp.get("roster_position", rp)
            slots += [r["position"]] * int(r.get("count", 1))
        cats = []
        for s in st.get("stat_categories", {}).get("stats", []):
            s = s.get("stat", s)
            if str(s.get("is_only_display_stat", "0")) == "1":
                continue
            cat = YAHOO_DISPLAY_TO_CAT.get(s.get("display_name")) or YAHOO_STAT_ID_TO_CAT.get(str(s.get("stat_id")))
            if cat:
                cats.append(cat)
        return LeagueSettings(league_key=league_key, name=meta.get("name", ""),
                              num_teams=int(meta.get("num_teams", 0) or 0),
                              scoring_type=SCORING.get(meta.get("scoring_type", "head"), "each"),
                              roster_slots=slots, categories=cats,
                              current_week=int(meta.get("current_week", 1) or 1))

    def teams_with_rosters(self, league_key: str) -> list[Team]:
        fc = self.c.get(f"league/{league_key}/teams/roster")
        teams = []
        for t in _items(_flat(fc["league"][1:]).get("teams", {}), "team"):
            meta = _flat(t[0])
            roster = _flat(t[1:]).get("roster", {})
            players_c = roster.get("0", {}).get("players", {}) if isinstance(roster, dict) else {}
            players = [parse_player(p) for p in _items(players_c, "player")]
            teams.append(Team(team_key=meta.get("team_key", ""), name=meta.get("name", ""),
                              is_mine=str(meta.get("is_owned_by_current_login", "0")) == "1", players=players))
        return teams

    def scoreboard(self, league_key: str, week: int) -> list[dict]:
        fc = self.c.get(f"league/{league_key}/scoreboard;week={week}")
        sb = _flat(fc["league"][1:]).get("scoreboard", {})
        matchups = _items(sb.get("0", {}).get("matchups", {}), "matchup")
        out = []
        for m in matchups:
            teams = []
            for t in _items(m.get("0", {}).get("teams", {}), "team"):
                meta = _flat(t[0])
                extra = _flat(t[1:])
                raw = parse_stats(extra.get("team_stats", {}).get("stats", []))
                teams.append({"team_key": meta.get("team_key"), "name": meta.get("name"), "raw": raw})
            out.append({"week": int(m.get("week", week)), "week_start": m.get("week_start"),
                        "week_end": m.get("week_end"), "status": m.get("status"), "teams": teams})
        return out

    def free_agents(self, league_key: str, pages: int = 4) -> list[Player]:
        seen: dict[str, Player] = {}
        for sort_type, n in (("lastweek", pages), ("season", 2)):
            for i in range(n):
                fc = self.c.get(f"league/{league_key}/players;status=FA;sort=AR;sort_type={sort_type};"
                                f"start={i * 25};count=25")
                for p in _items(_flat(fc["league"][1:]).get("players", {}), "player"):
                    pl = parse_player(p)
                    seen.setdefault(pl.key, pl)
        return list(seen.values())

    def league_data(self, league_key: str, past_cache: dict[int, dict] | None = None) -> tuple[LeagueData, dict]:
        """回傳聯盟資料，以及新抓到、可以存進快取的過去週次。"""
        settings = self.settings(league_key)
        teams = self.teams_with_rosters(league_key)
        mine = next((t for t in teams if t.is_mine), None)
        cur = self.scoreboard(league_key, settings.current_week)
        matchup = None
        if mine:
            for m in cur:
                keys = [t["team_key"] for t in m["teams"]]
                if mine.team_key in keys:
                    opp = next(k for k in keys if k != mine.team_key)
                    matchup = Matchup(week=m["week"], week_start=date.fromisoformat(m["week_start"]),
                                      week_end=date.fromisoformat(m["week_end"]), my_team_key=mine.team_key,
                                      opp_team_key=opp, current={t["team_key"]: t["raw"] for t in m["teams"]})
        past_cache = dict(past_cache or {})
        new_cache = {}
        for w in range(1, settings.current_week):
            if w not in past_cache:
                sb = self.scoreboard(league_key, w)
                past_cache[w] = new_cache[w] = {"week": w, "teams": {
                    t["team_key"]: cat_values(t["raw"]) for m in sb for t in m["teams"]}}
        past = [past_cache[w] for w in sorted(past_cache)]
        fas = self.free_agents(league_key)
        return LeagueData(settings=settings, teams=teams, matchup=matchup, free_agents=fas,
                          past_weeks=past), new_cache


def ensure_base(raw: dict[str, float]) -> dict[str, float]:
    return {s: float(raw.get(s, 0.0)) for s in BASE_STATS}

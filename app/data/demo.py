"""示範模式：產生虛構的球員、賽程、逐場紀錄與聯盟。

沒有 Yahoo 金鑰時也能打開網站看到完整功能，也方便展示作業。所有球員名字與數據都是虛構的。
資料裡刻意放了三種傷病情境：主力確定缺陣、主力每日觀察（GTD）、主力剛復出。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

import numpy as np

from app.data.teams import TEAM_NAMES_TW
from app.models import Game, LeagueData, LeagueSettings, Matchup, Player, SharedData, Team

FIRST = ["Aaron", "Bryce", "Caleb", "Dante", "Elias", "Felix", "Gavin", "Hugo", "Isaac", "Jonah", "Kai",
         "Leo", "Marco", "Nico", "Owen", "Pierce", "Quinn", "Rory", "Silas", "Tobias", "Uriah", "Victor",
         "Wade", "Xander", "Yusuf", "Zane"]
LAST = ["Ashford", "Brennan", "Calloway", "Delacroix", "Ellery", "Fairbanks", "Galloway", "Hollis", "Ingram",
        "Jessup", "Kessler", "Lockhart", "Merriweather", "Northcutt", "Oakley", "Pemberton", "Quill",
        "Ravenscroft", "Sinclair", "Thackeray", "Underhill", "Vantongeren", "Whitlock", "Yardley", "Zellweger"]

# 每分鐘產量：PTS 由投籃算出，這裡只放其他類別與命中率
ARCH = {
    "G": dict(REB=.12, AST=.19, ST=.035, BLK=.010, TO=.070, FGA=.46, fg=.45, FTA=.13, ft=.83, three=.38),
    "W": dict(REB=.17, AST=.08, ST=.032, BLK=.020, TO=.050, FGA=.41, fg=.46, FTA=.10, ft=.78, three=.33),
    "B": dict(REB=.33, AST=.07, ST=.025, BLK=.065, TO=.055, FGA=.37, fg=.57, FTA=.15, ft=.64, three=.06),
}
POSITIONS = {"G": ["PG", "SG", "G", "Util"], "W": ["SG", "SF", "F", "Util"], "B": ["PF", "C", "F", "Util"]}
ROSTER_SLOTS = ["PG", "SG", "G", "SF", "PF", "F", "C", "C", "Util", "Util", "BN", "BN", "BN", "IL", "IL"]
TEAM_SHAPE = ["G", "G", "W", "B", "B", "G", "W", "W", "B", "G", "W", "B", "B"]   # 前 5 人先發
BASE_MIN = [34, 33, 33, 32, 30, 24, 22, 20, 19, 14, 11, 8, 6]
LEAGUE_TEAMS = ["我的隊伍", "示範隊 A", "示範隊 B", "示範隊 C", "示範隊 D", "示範隊 E", "示範隊 F",
                "示範隊 G", "示範隊 H", "示範隊 I"]


def season_start(today: date) -> date:
    y = today.year if today.month >= 9 else today.year - 1
    return date(y, 10, 20)


def week_bounds(start: date, d: date) -> tuple[int, date, date]:
    """第 1 週從開季到第一個週日，之後每週一到週日。"""
    first_end = start + timedelta(days=(6 - start.weekday()) % 7)
    if d <= first_end:
        return 1, start, first_end
    k = (d - first_end - timedelta(days=1)).days // 7
    ws = first_end + timedelta(days=1 + 7 * k)
    return k + 2, ws, ws + timedelta(days=6)


class DemoWorld:
    def __init__(self, today_us: date, seed: int = 7):
        self.today = today_us
        self.rng = np.random.default_rng(seed)
        self.start = season_start(today_us)
        self.teams = sorted(TEAM_NAMES_TW)
        self._players()
        self._schedule()
        self._scenarios()
        self._logs()

    def _players(self):
        self.players = []
        n = 0
        for team in self.teams:
            for slot, arch in enumerate(TEAM_SHAPE):
                name = f"{FIRST[n % len(FIRST)]} {LAST[(n * 7) % len(LAST)]}"
                mult = float(np.exp(self.rng.normal(0, 0.18)))
                self.players.append({
                    "nba_id": f"D{n:04d}", "name": name, "team": team, "arch": arch, "slot": slot,
                    "base_min": BASE_MIN[slot] + float(self.rng.normal(0, 1.5)),
                    "mult": mult * (1.08 if slot < 5 else 1.0),
                    "fg": ARCH[arch]["fg"] + float(self.rng.normal(0, 0.025)),
                    "ft": min(0.93, ARCH[arch]["ft"] + float(self.rng.normal(0, 0.06))),
                })
                n += 1
        self.by_id = {p["nba_id"]: p for p in self.players}

    def _schedule(self):
        self.games: list[Game] = []
        d, gid = self.start, 1
        end = self.start + timedelta(days=175)
        while d <= end:
            playing = [t for t in self.teams if self.rng.random() < 0.5]
            self.rng.shuffle(playing)
            for i in range(0, len(playing) - 1, 2):
                start_utc = datetime.combine(d + timedelta(days=1), time(0, 30), tzinfo=timezone.utc)
                self.games.append(Game(game_id=f"002{gid:07d}", us_date=d, start_utc=start_utc,
                                       home=playing[i], away=playing[i + 1], status=3 if d < self.today else 1))
                gid += 1
            d += timedelta(days=1)

    def _scenarios(self):
        """三個情境都放在先發大個子身上，讓替補長人受惠、出現在自由球員名單裡。"""
        bigs = [p for p in self.players if p["slot"] == 3]
        self.out_star, self.gtd_star, self.back_star = bigs[2], bigs[11], bigs[20]
        self.absences = {
            self.out_star["nba_id"]: (self.today - timedelta(days=12), self.today + timedelta(days=30)),
            self.back_star["nba_id"]: (self.today - timedelta(days=14), self.today - timedelta(days=3)),
        }

    def _absent(self, pid: str, d: date) -> bool:
        if pid not in self.absences:
            return False
        a, b = self.absences[pid]
        return a <= d <= b

    def _logs(self):
        self.logs = []
        for g in self.games:
            if g.us_date >= self.today:
                continue
            for team in (g.home, g.away):
                roster = [p for p in self.players if p["team"] == team]
                missing = [p for p in roster if self._absent(p["nba_id"], g.us_date)]
                extra: dict[str, float] = {}
                for m in missing:
                    # 同位置的替補拿走大部分上場時間
                    same = sorted([p for p in roster if p["arch"] == m["arch"] and p not in missing],
                                  key=lambda p: p["slot"])
                    for p, share in zip(same[1:3], (0.7, 0.3)):
                        extra[p["nba_id"]] = extra.get(p["nba_id"], 0) + m["base_min"] * share
                for p in roster:
                    self.logs.append(self._line(p, g, 0.0 if p in missing else
                                                p["base_min"] + extra.get(p["nba_id"], 0.0)))

    def _line(self, p: dict, g: Game, minutes: float) -> dict:
        r = self.rng
        row = {"nba_id": p["nba_id"], "name": p["name"], "team": p["team"], "game_id": g.game_id,
               "us_date": g.us_date, "position": p["arch"]}
        if minutes <= 0:
            return {**row, "min": 0.0, "played": False, **{k: 0 for k in
                    ("FGM", "FGA", "FTM", "FTA", "3PTM", "PTS", "REB", "AST", "ST", "BLK", "TO")}}
        mins = max(1.0, minutes + float(r.normal(0, 3.5)))
        a = ARCH[p["arch"]]
        k = p["mult"] * mins
        fga = int(r.poisson(a["FGA"] * k))
        fgm = int(r.binomial(fga, min(max(p["fg"], 0.3), 0.7)))
        tpm = int(r.binomial(fgm, a["three"]))
        fta = int(r.poisson(a["FTA"] * k))
        ftm = int(r.binomial(fta, p["ft"]))
        return {**row, "min": round(mins, 1), "played": True, "FGM": fgm, "FGA": fga, "FTM": ftm, "FTA": fta,
                "3PTM": tpm, "PTS": 2 * (fgm - tpm) + 3 * tpm + ftm,
                "REB": int(r.poisson(a["REB"] * k)), "AST": int(r.poisson(a["AST"] * k)),
                "ST": int(r.poisson(a["ST"] * k)), "BLK": int(r.poisson(a["BLK"] * k)),
                "TO": int(r.poisson(a["TO"] * k))}

    # ---------- 給系統用的介面 ----------

    def shared(self) -> SharedData:
        injuries = [
            {"name": self.out_star["name"], "team": self.out_star["team"], "status": "Out",
             "return_date": self.absences[self.out_star["nba_id"]][1] + timedelta(days=1),
             "return_text": "", "comment": "（示範）膝蓋扭傷，預計缺陣約四週。"},
            {"name": self.gtd_star["name"], "team": self.gtd_star["team"], "status": "Day-To-Day",
             "return_date": None, "return_text": "", "comment": "（示範）腳踝不適，賽前才決定是否出賽。"},
        ]
        now = datetime.now(timezone.utc)
        return SharedData(schedule=self.games, game_logs=self.logs, injuries=injuries, updated_at=now,
                          injury_changed_at=now - timedelta(hours=3))

    def _yahoo_status(self, pid: str) -> str:
        if pid == self.out_star["nba_id"]:
            return "INJ"
        if pid == self.gtd_star["nba_id"]:
            return "GTD"
        return ""

    def _to_player(self, p: dict, key_prefix: str) -> Player:
        return Player(key=f"{key_prefix}.p.{p['nba_id']}", name=p["name"], team=p["team"],
                      positions=POSITIONS[p["arch"]], status=self._yahoo_status(p["nba_id"]))

    def league(self, league_key: str, scoring_type: str) -> LeagueData:
        season_min = {}
        for row in self.logs:
            if row["played"]:
                season_min.setdefault(row["nba_id"], []).append(row["min"])
        value = {pid: float(np.mean(m)) * self.by_id[pid]["mult"] for pid, m in season_min.items()}
        # 受傷的主力照樣被選走（不能出現在自由球員名單），替補則留在自由球員裡
        ranked = sorted(self.by_id, key=lambda pid: value.get(pid, 0)
                        + (100 if pid in {self.out_star["nba_id"], self.back_star["nba_id"]} else 0), reverse=True)
        n_teams, per_team = len(LEAGUE_TEAMS), 13
        rosters = [[] for _ in range(n_teams)]
        i = 0
        for rnd in range(per_team):
            order = range(n_teams) if rnd % 2 == 0 else range(n_teams - 1, -1, -1)
            for t in order:
                rosters[t].append(ranked[i])
                i += 1
        drafted = set(ranked[: n_teams * per_team])

        week, ws, we = week_bounds(self.start, self.today)
        teams = []
        for t, ids in enumerate(rosters):
            players = [self._to_player(self.by_id[pid], league_key) for pid in ids]
            for p in players:
                p.selected_position = "IL" if p.status == "INJ" else "BN"
            teams.append(Team(team_key=f"{league_key}.t.{t + 1}", name=LEAGUE_TEAMS[t], is_mine=(t == 0),
                              players=players))
        fas = [self._to_player(p, league_key) for pid, p in self.by_id.items() if pid not in drafted]

        def team_totals(ids: list[str], a: date, b: date) -> dict[str, float]:
            tot = {k: 0.0 for k in ("FGM", "FGA", "FTM", "FTA", "3PTM", "PTS", "REB", "AST", "ST", "BLK", "TO")}
            for row in self.logs:
                if row["nba_id"] in ids and a <= row["us_date"] <= b and row["played"]:
                    for k in tot:
                        tot[k] += row[k]
            return tot

        opp = 1 + (week % (n_teams - 1))
        current = {teams[t].team_key: team_totals(rosters[t], ws, self.today - timedelta(days=1))
                   for t in (0, opp)}
        matchup = Matchup(week=week, week_start=ws, week_end=we, my_team_key=teams[0].team_key,
                          opp_team_key=teams[opp].team_key, current=current)

        from app.data.yahoo import cat_values
        past = []
        for w in range(1, week):
            d = self.start + timedelta(days=1)
            while week_bounds(self.start, d)[0] < w:
                d += timedelta(days=1)
            _, a, b = week_bounds(self.start, d)
            past.append({"week": w, "teams": {teams[t].team_key: cat_values(team_totals(rosters[t], a, b))
                                              for t in range(n_teams)}})

        settings = LeagueSettings(league_key=league_key,
                                  name="示範聯盟（每類各算）" if scoring_type == "each" else "示範聯盟（贏多數類別）",
                                  num_teams=n_teams, scoring_type=scoring_type, roster_slots=ROSTER_SLOTS,
                                  categories=["FG%", "FT%", "3PTM", "PTS", "REB", "AST", "ST", "BLK", "TO"],
                                  current_week=week)
        return LeagueData(settings=settings, teams=teams, matchup=matchup, free_agents=fas, past_weeks=past)


class DemoSource:
    LEAGUES = {"demo.l.1": "each", "demo.l.2": "most"}

    def __init__(self, world: DemoWorld):
        self.world = world

    def leagues(self) -> list[dict]:
        return [{"league_key": k, "name": "示範聯盟（每類各算）" if v == "each" else "示範聯盟（贏多數類別）",
                 "num_teams": 10, "season": str(self.world.start.year), "scoring_type": v}
                for k, v in self.LEAGUES.items()]

    def league_data(self, league_key: str, past_cache=None):
        return self.world.league(league_key, self.LEAGUES.get(league_key, "each")), {}


_WORLD: DemoWorld | None = None


def demo_world(today_us: date) -> DemoWorld:
    global _WORLD
    if _WORLD is None or _WORLD.today != today_us:
        _WORLD = DemoWorld(today_us)
    return _WORLD

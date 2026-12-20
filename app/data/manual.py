"""貼上名單模式：不用 Yahoo API。

在 Yahoo 網頁上全選、複製隊伍頁（或對戰頁、自由球員頁），貼進來，系統會從文字裡
找出 NBA 球員的名字（全名，或 Yahoo 手機版常見的「N. Jokić」縮寫），用 NBA 真實逐場
紀錄做分析。本週累計比數由逐場紀錄估算（名單上每個人都算進去）。
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from app.data.names import normalize_name
from app.data.teams import TEAM_NAMES_TW, normalize_team
from app.models import LeagueData, LeagueSettings, Matchup, Player, Team

MANUAL_KEY = "manual"
DEFAULT_SLOTS = "PG,SG,G,SF,PF,F,C,C,Util,Util,BN,BN,BN,IL,IL"
DEFAULT_INPUT = {
    "my_name": "我的隊伍", "opp_name": "對手", "my_text": "", "opp_text": "", "fa_text": "",
    "scoring_type": "each", "num_teams": 10, "roster_slots": DEFAULT_SLOTS, "week_start": "",
    "league_url": "",
}
_STATUS_RE = re.compile(r"\b(INJ|GTD|DTD|O|Q|SUSP|NA)\b")
_STATUS_MAP = {"Q": "GTD"}     # Yahoo 的 Q（Questionable）當作每日觀察
# Yahoo 網頁複製下來時，名字後面會直接黏著這些字（例如「Shai Gilgeous-AlexanderNew Player Note」）
_NOISE_RE = re.compile(r"(No new player Notes?|New Player Notes?|Player Notes?|Video Forecast|Breaking News|"
                       r"Injury Update|Free Agent)", re.I)
_POS = {"PG": ["PG", "G", "Util"], "SG": ["SG", "G", "Util"], "SF": ["SF", "F", "Util"],
        "PF": ["PF", "F", "Util"], "C": ["C", "Util"], "G": ["PG", "SG", "G", "Util"],
        "F": ["SF", "PF", "F", "Util"]}


class PlayerIndex:
    """從逐場紀錄建立的 NBA 球員名冊（以最新一場的球隊為準）。"""

    def __init__(self, game_logs: list[dict]):
        latest: dict[str, dict] = {}
        positions: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for r in game_logs:
            pid = r["nba_id"]
            if pid not in latest or r["us_date"] >= latest[pid]["us_date"]:
                latest[pid] = r
            if r.get("position"):
                positions[pid][r["position"]] += 1
        self.latest = latest
        self.full: dict[str, list[str]] = defaultdict(list)
        self.short: dict[str, list[str]] = defaultdict(list)
        for pid, r in latest.items():
            n = normalize_name(r["name"])
            if not n:
                continue
            self.full[n].append(pid)
            parts = n.split()
            if len(parts) >= 2:
                self.short[f"{parts[0][0]} {' '.join(parts[1:])}"].append(pid)
        self.position = {pid: max(c, key=c.get) for pid, c in positions.items() if c}

    def positions_of(self, pid: str) -> list[str]:
        # 優先用 Yahoo 頁面上寫的守備位置（例如「UTA - SF,PF」），沒有才用 box score 推測
        ypos = self.yahoo_pos.get(pid)
        if ypos:
            out: list[str] = []
            for x in ypos:
                for slot in _POS.get(x, []):
                    if slot not in out:
                        out.append(slot)
            if out:
                return out
        return _POS.get(self.position.get(pid, ""), ["SF", "PF", "F", "Util"])

    def extract(self, text: str) -> list[tuple[str, str]]:
        """回傳 [(nba_id, Yahoo 狀態)]，依出現順序、不重複。"""
        found: list[tuple[str, str]] = []
        seen: set[str] = set()
        if not hasattr(self, "yahoo_pos"):
            self.yahoo_pos, self.yahoo_team = {}, {}
        lines = [_NOISE_RE.sub(" ", ln) for ln in (text or "").splitlines() if ln.strip()]
        for i, line in enumerate(lines):
            norm = f" {normalize_name(line)} "
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            context = line + " " + nxt
            # Yahoo 網頁格式：名字／「OKC - PG」／狀態或比賽時間，狀態可能在第三行
            if re.match(r"\s*[A-Za-z]{2,4}\s+-\s+[A-Z,]+", nxt) and i + 2 < len(lines):
                context += " " + lines[i + 2]
            # 球隊縮寫常在下一行（「OKC - PG」）
            teams = {normalize_team(t) for t in re.findall(r"\b[A-Za-z]{2,4}\b", context)}
            status_m = _STATUS_RE.search(context)
            status = _STATUS_MAP.get(status_m.group(1), status_m.group(1)) if status_m else ""
            hits: list[tuple[int, str]] = []
            for table in (self.full, self.short):
                for name, pids in table.items():
                    pos = norm.find(f" {name} ")
                    if pos < 0:
                        continue
                    if len(pids) == 1:
                        pid = pids[0]
                    else:   # 同名（或同縮寫）的人不只一位：用同一行的球隊縮寫判斷，還是分不出來就不收
                        same_team = [p for p in pids if self.latest[p]["team"] in teams]
                        pid = same_team[0] if len(same_team) == 1 else None
                    if pid and pid not in seen and all(pid != h[1] for h in hits):
                        hits.append((pos, pid))
                if hits:
                    break      # 找到全名就不再用縮寫比對，避免重複
            pos_m = re.match(r"\s*([A-Za-z]{2,4})\s+-\s+([A-Z,]+)", nxt)
            for _, pid in sorted(hits):
                seen.add(pid)
                found.append((pid, status))
                if pos_m and len(hits) == 1:
                    self.yahoo_pos[pid] = [x for x in pos_m.group(2).split(",") if x in _POS]
                    team = normalize_team(pos_m.group(1))
                    if team in TEAM_NAMES_TW:
                        self.yahoo_team[pid] = team
        return found


def week_of(today_us: date, week_start: str = "") -> tuple[date, date]:
    if week_start:
        ws = date.fromisoformat(week_start)
    else:
        ws = today_us - timedelta(days=today_us.weekday())     # 週一
    return ws, ws + timedelta(days=6)


class ManualSource:
    def __init__(self, inputs: dict, game_logs: list[dict], injuries: list[dict], today_us: date):
        self.inp = {**DEFAULT_INPUT, **(inputs or {})}
        self.logs = game_logs
        self.index = PlayerIndex(game_logs)
        self.today = today_us
        self.injuries = injuries

    def leagues(self) -> list[dict]:
        return [{"league_key": MANUAL_KEY, "name": "貼上名單（不用 Yahoo）", "num_teams": int(self.inp["num_teams"]),
                 "season": "", "scoring_type": self.inp["scoring_type"]}]

    def _player(self, pid: str, status: str) -> Player:
        r = self.index.latest[pid]
        team = getattr(self.index, "yahoo_team", {}).get(pid) or r["team"]
        return Player(key=f"manual.p.{pid}", name=r["name"], team=team,
                      positions=self.index.positions_of(pid), status=status,
                      selected_position="IL" if status in {"INJ", "O"} else "BN")

    def _totals(self, pids: set[str], a: date, b: date) -> dict[str, float]:
        tot = {k: 0.0 for k in ("FGM", "FGA", "FTM", "FTA", "3PTM", "PTS", "REB", "AST", "ST", "BLK", "TO")}
        for r in self.logs:
            if r["nba_id"] in pids and a <= r["us_date"] <= b and r.get("played"):
                for k in tot:
                    tot[k] += r.get(k, 0)
        return tot

    def league_data(self, league_key: str = MANUAL_KEY, past_cache=None):
        mine = self.index.extract(self.inp["my_text"])
        opp = self.index.extract(self.inp["opp_text"])
        taken = {p for p, _ in mine} | {p for p, _ in opp}
        # 只推薦真的在自由市場的人：沒有貼自由球員頁就不推薦（避免推薦已經被其他隊選走的球員）
        fa_ids = [(p, s) for p, s in self.index.extract(self.inp["fa_text"]) if p not in taken]

        ws, we = week_of(self.today, self.inp.get("week_start", ""))
        my_team = Team(team_key="manual.t.1", name=self.inp["my_name"] or "我的隊伍", is_mine=True,
                       players=[self._player(p, s) for p, s in mine])
        opp_team = Team(team_key="manual.t.2", name=self.inp["opp_name"] or "對手",
                        players=[self._player(p, s) for p, s in opp])
        yesterday = min(self.today - timedelta(days=1), we)
        matchup = Matchup(week=0, week_start=ws, week_end=we, my_team_key=my_team.team_key,
                          opp_team_key=opp_team.team_key,
                          current={my_team.team_key: self._totals({p for p, _ in mine}, ws, yesterday),
                                   opp_team.team_key: self._totals({p for p, _ in opp}, ws, yesterday)})
        slots = [s.strip() for s in str(self.inp["roster_slots"]).split(",") if s.strip()]
        settings = LeagueSettings(league_key=MANUAL_KEY, name="貼上名單", num_teams=int(self.inp["num_teams"]),
                                  scoring_type=self.inp["scoring_type"], roster_slots=slots,
                                  categories=["FG%", "FT%", "3PTM", "PTS", "REB", "AST", "ST", "BLK", "TO"],
                                  current_week=0)
        data = LeagueData(settings=settings, teams=[my_team, opp_team], matchup=matchup,
                          free_agents=[self._player(p, s) for p, s in fa_ids], past_weeks=[],
                          notes={"fa_missing": not fa_ids})
        return data, {}

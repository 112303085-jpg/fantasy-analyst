"""系統內部共用的資料結構。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass
class Game:
    game_id: str
    us_date: date            # 美東日期（NBA 官方比賽日）
    start_utc: datetime      # 開賽時間（UTC）
    home: str
    away: str
    status: int = 1          # 1 未開打、2 進行中、3 已結束


@dataclass
class Projection:
    """球員每場的預測（平均與變異數）。"""
    mean: dict[str, float]
    var: dict[str, float]
    minutes: float
    games: int = 0                  # 本季出賽數
    recent_games: int = 0           # 近況區間出賽數
    season_minutes: float = 0.0
    recent_minutes: float = 0.0


@dataclass
class Player:
    key: str                         # Yahoo player_key（示範模式用假的）
    name: str
    team: str                        # NBA 三碼
    positions: list[str] = field(default_factory=list)
    status: str = ""                 # ""、GTD、DTD、O、INJ、SUSP、NA
    selected_position: str | None = None
    nba_id: str | None = None
    proj: Projection | None = None
    out_until: date | None = None    # 預計缺陣到哪一天（含，美東日期）
    role_notes: list[dict] = field(default_factory=list)  # 角色變化說明
    injury_note: str = ""
    own: float | None = None          # ESPN 持有率（%）

    @property
    def is_out_status(self) -> bool:
        return self.status in {"O", "INJ", "SUSP", "NA", "IL", "IL+"}

    @property
    def is_questionable(self) -> bool:
        return self.status in {"GTD", "DTD"}


@dataclass
class Team:
    team_key: str
    name: str
    is_mine: bool = False
    players: list[Player] = field(default_factory=list)


@dataclass
class Matchup:
    week: int
    week_start: date
    week_end: date
    my_team_key: str
    opp_team_key: str
    current: dict[str, dict[str, float]]   # team_key → 原始數據累計（FGM、FGA…）


@dataclass
class LeagueSettings:
    league_key: str
    name: str
    num_teams: int
    scoring_type: str                 # "each"（每類各算）或 "most"（贏多數類別）
    roster_slots: list[str]           # 每天的先發格子，例如 ["PG","SG","G","SF","PF","F","C","C","Util","Util"]
    categories: list[str]
    current_week: int


@dataclass
class LeagueData:
    settings: LeagueSettings
    teams: list[Team]
    matchup: Matchup | None
    free_agents: list[Player]
    past_weeks: list[dict]            # [{"week": n, "teams": {team_key: {cat: value}}}]
    notes: dict = field(default_factory=dict)   # 例如 {"fa_missing": True}

    def my_team(self) -> Team:
        return next(t for t in self.teams if t.is_mine)

    def team(self, key: str) -> Team:
        return next(t for t in self.teams if t.team_key == key)


@dataclass
class SharedData:
    """所有使用者共用、每天更新一次的資料。"""
    schedule: list[Game]
    game_logs: list[dict]             # 每列：nba_id, name, team, game_id, us_date, min, FGM…TO, played
    injuries: list[dict]              # ESPN：name, team, status, return_date, comment
    updated_at: datetime | None = None
    injury_changed_at: datetime | None = None
    ownership: dict = field(default_factory=dict)   # 正規化名字 → ESPN 持有率（%）

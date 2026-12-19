"""球員每場表現預測：近況與整季加權混合。

做法是混合「每分鐘產量」和「上場時間」兩部分，這樣角色變化（上場時間改變）
可以直接換算成新的預測。命中率類別分別預測命中數與出手數。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from app.categories import BASE_STATS
from app.models import Projection

RECENT_DAYS = 14
SHRINK_GAMES = 2.0      # 近況場次少時，往整季平均收斂的強度


def build_projections(game_logs: list[dict], today_us: date, recent_weight: float = 0.7,
                      recent_days: int = RECENT_DAYS) -> dict[str, Projection]:
    """game_logs 每列需有 nba_id、us_date、min、played 與 BASE_STATS。"""
    by_player: dict[str, list[dict]] = defaultdict(list)
    for row in game_logs:
        if row.get("played") and row.get("min", 0) > 0:
            by_player[row["nba_id"]].append(row)

    cutoff = today_us - timedelta(days=recent_days)
    out: dict[str, Projection] = {}
    for pid, rows in by_player.items():
        out[pid] = _project(rows, cutoff, recent_weight)
    return out


def _project(rows: list[dict], cutoff: date, w: float) -> Projection:
    season_min = np.array([r["min"] for r in rows], dtype=float)
    recent = [r for r in rows if r["us_date"] > cutoff]
    n_r = len(recent)
    w_eff = w * n_r / (n_r + SHRINK_GAMES) if n_r else 0.0

    tot_min_s = season_min.sum()
    min_s = season_min.mean()
    min_r = float(np.mean([r["min"] for r in recent])) if recent else min_s
    tot_min_r = sum(r["min"] for r in recent)
    minutes = w_eff * min_r + (1 - w_eff) * min_s

    mean: dict[str, float] = {}
    var: dict[str, float] = {}
    for s in BASE_STATS:
        vals = np.array([r.get(s, 0.0) for r in rows], dtype=float)
        rate_s = vals.sum() / tot_min_s if tot_min_s > 0 else 0.0
        rate_r = (sum(r.get(s, 0.0) for r in recent) / tot_min_r) if tot_min_r > 0 else rate_s
        rate = w_eff * rate_r + (1 - w_eff) * rate_s
        m = rate * minutes
        season_mean = vals.mean()
        season_var = vals.var(ddof=1) if len(vals) > 1 else max(season_mean, 1.0)
        v = season_var * (m / season_mean) if season_mean > 0 else m
        mean[s] = float(m)
        var[s] = float(max(v, 0.5 * m, 1e-6))

    return Projection(mean=mean, var=var, minutes=float(minutes), games=len(rows),
                      recent_games=n_r, season_minutes=float(min_s), recent_minutes=float(min_r))


def scale_minutes(p: Projection, new_minutes: float) -> Projection:
    """上場時間改變時，按比例調整每場預測。"""
    if p.minutes <= 0:
        return p
    k = max(new_minutes, 0.0) / p.minutes
    return Projection(
        mean={s: v * k for s, v in p.mean.items()},
        var={s: v * k for s, v in p.var.items()},
        minutes=new_minutes, games=p.games, recent_games=p.recent_games,
        season_minutes=p.season_minutes, recent_minutes=p.recent_minutes,
    )


def projection_from_averages(avg: dict[str, float], minutes: float = 0.0, games: int = 0) -> Projection:
    """沒有逐場紀錄時（例如新秀），用 Yahoo 的賽季平均當預測，變異數以卜瓦松近似。"""
    mean = {s: float(avg.get(s, 0.0)) for s in BASE_STATS}
    var = {s: max(v, 1e-6) for s, v in mean.items()}
    return Projection(mean=mean, var=var, minutes=minutes, games=games,
                      season_minutes=minutes, recent_minutes=minutes)

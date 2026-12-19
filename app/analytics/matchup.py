"""本週對戰：剩餘場次、每日先發、勝率模擬。

每一隊剩下的成績視為常態分布（平均、變異數由每場預測 × 實際能上場的場次加總）。
命中率類別先抽出手數，再依出手數條件抽命中數，最後算比例。
所有候選換人都共用同一組亂數（common random numbers），比較才穩定。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import numpy as np

from app.analytics.lineup import active_slots, assign
from app.categories import BASE_STATS, CATEGORIES, LOWER_IS_BETTER, PCT_CATS
from app.models import Game, Player

DEFAULT_OUT_DAYS = {"O": 1, "INJ": 365, "SUSP": 365, "NA": 365, "IL": 365, "IL+": 365}
N_SIMS = 2000
_IDX = {s: i for i, s in enumerate(BASE_STATS)}


def upcoming_games(schedule: list[Game], start: date, end: date, now: datetime) -> dict[date, set[str]]:
    """start～end（美東日期）之間還沒開打的比賽：日期 → 有比賽的球隊。"""
    out: dict[date, set[str]] = defaultdict(set)
    for g in schedule:
        if start <= g.us_date <= end and g.status == 1 and g.start_utc > now:
            out[g.us_date].update({g.home, g.away})
    return out


def is_out_on(p: Player, d: date, today_us: date) -> bool:
    if not p.is_out_status:
        return False
    if p.out_until is not None:
        return d <= p.out_until
    return d < today_us + timedelta(days=DEFAULT_OUT_DAYS.get(p.status, 1))


def counted_games(players: list[Player], games_by_date: dict[date, set[str]], roster_slots: list[str],
                  value: dict[str, float], today_us: date, start: date | None = None) -> dict[str, int]:
    """每位球員在剩下日子裡，實際排進先發、會算分的場數。"""
    slots = active_slots(roster_slots)
    counts: dict[str, int] = defaultdict(int)
    for d in sorted(games_by_date):
        if start is not None and d < start:
            continue
        teams = games_by_date[d]
        playing = [(p.key, p.positions or ["Util"], value.get(p.key, 0.0))
                   for p in players
                   if p.team in teams and p.proj is not None and not is_out_on(p, d, today_us)]
        for key in assign(playing, slots):
            counts[key] += 1
    return dict(counts)


def remaining_dist(players: list[Player], counts: dict[str, int]) -> tuple[np.ndarray, np.ndarray]:
    mean = np.zeros(len(BASE_STATS))
    var = np.zeros(len(BASE_STATS))
    for p in players:
        n = counts.get(p.key, 0)
        if not n or p.proj is None:
            continue
        for s, i in _IDX.items():
            mean[i] += n * p.proj.mean.get(s, 0.0)
            var[i] += n * p.proj.var.get(s, 0.0)
    return mean, var


def current_vector(totals: dict[str, float]) -> np.ndarray:
    return np.array([float(totals.get(s, 0.0)) for s in BASE_STATS])


class Simulator:
    def __init__(self, n: int = N_SIMS, seed: int = 20261220):
        rng = np.random.default_rng(seed)
        self.n = n
        self.z_me = rng.standard_normal((n, len(BASE_STATS)))
        self.z_opp = rng.standard_normal((n, len(BASE_STATS)))

    def _totals(self, cur: np.ndarray, mean: np.ndarray, var: np.ndarray, z: np.ndarray) -> dict[str, np.ndarray]:
        sd = np.sqrt(np.maximum(var, 0.0))
        out: dict[str, np.ndarray] = {}
        for cat in CATEGORIES:
            if cat in PCT_CATS:
                made, att = PCT_CATS[cat]
                im, ia = _IDX[made], _IDX[att]
                a_noise = sd[ia] * z[:, ia]
                p = mean[im] / mean[ia] if mean[ia] > 0 else 0.0
                v_res = max(var[im] - p * p * var[ia], 0.05 * var[im], 0.0)
                tot_a = np.maximum(cur[ia] + mean[ia] + a_noise, 1e-9)
                tot_m = cur[im] + mean[im] + p * a_noise + np.sqrt(v_res) * z[:, im]
                tot_m = np.clip(tot_m, 0.0, tot_a)
                out[cat] = np.where(tot_a > 1e-6, tot_m / tot_a, 0.0)
            else:
                i = _IDX[cat]
                out[cat] = np.maximum(cur[i] + mean[i] + sd[i] * z[:, i], 0.0)
        return out

    def run(self, cur_me, rem_me, cur_opp, rem_opp) -> np.ndarray:
        """回傳 (n, 9) 的結果矩陣：1 = 我贏、0.5 = 平手、0 = 我輸。"""
        me = self._totals(cur_me, rem_me[0], rem_me[1], self.z_me)
        op = self._totals(cur_opp, rem_opp[0], rem_opp[1], self.z_opp)
        res = np.zeros((self.n, len(CATEGORIES)))
        for j, cat in enumerate(CATEGORIES):
            eps = 1e-4 if cat in PCT_CATS else 0.5
            diff = me[cat] - op[cat]
            if cat in LOWER_IS_BETTER:
                diff = -diff
            res[:, j] = np.where(np.abs(diff) < eps, 0.5, (diff > 0).astype(float))
        return res


def summarize(outcomes: np.ndarray, scoring_type: str, cats: list[str] | None = None) -> dict:
    """依計分方式算目標值。cats 只取部分類別時，用於「本週 punt」試算。"""
    cats = cats if cats is not None else CATEGORIES
    idx = [CATEGORIES.index(c) for c in cats]
    sub = outcomes[:, idx]
    wins = sub.sum(axis=1)
    n_c = len(idx)
    p_win = float(np.mean(wins > n_c / 2) + 0.5 * np.mean(np.isclose(wins, n_c / 2)))
    expected = float(wins.mean())
    objective = expected / n_c if scoring_type == "each" else p_win
    return {"expected_cats": expected, "p_win": p_win, "objective": objective, "n_cats": n_c}


def per_cat_probs(outcomes: np.ndarray) -> dict[str, float]:
    return {c: float(outcomes[:, j].mean()) for j, c in enumerate(CATEGORIES)}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)

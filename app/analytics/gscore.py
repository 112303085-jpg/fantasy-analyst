"""G-score 與百分位數。

G-score（Rosenof, arXiv:2307.02188）在 z-score 的分母加上球員每週表現的波動：

    G = (x - μ) / sqrt(σ² + τ²)

σ 是球員之間的標準差，τ² 是球員「每週平均每場」表現的變異數（球員間平均）。
我們有逐場紀錄，所以 τ² = 每場變異數 / 每週場數。
命中率類別用「影響量」：命中數 − 聯盟命中率 × 出手數。
"""

from __future__ import annotations

import numpy as np

from app.categories import CATEGORIES, LOWER_IS_BETTER, PCT_CATS
from app.models import Projection

GAMES_PER_WEEK = 3.5


def _cat_mean_var(p: Projection, cat: str, lg_pct: dict[str, float]) -> tuple[float, float]:
    if cat in PCT_CATS:
        made, att = PCT_CATS[cat]
        a, m = p.mean.get(att, 0.0), p.mean.get(made, 0.0)
        pct = m / a if a > 0 else 0.0
        lg = lg_pct[cat]
        impact = m - lg * a
        # 命中數在給定出手數下近似二項分布
        var = a * pct * (1 - pct) + (pct - lg) ** 2 * p.var.get(att, 0.0)
        return impact, max(var, 1e-6)
    return p.mean.get(cat, 0.0), p.var.get(cat, 1e-6)


class GScoreModel:
    """pool：決定平均與標準差的球員池（約聯盟隊數 × 13 人）。
    reference：算百分位數時拿來比較的球員（預設＝pool；建議放所有有固定上場的球員，
    不然掉出池子的人百分位數都會是 0）。"""

    def __init__(self, pool: dict[str, Projection], games_per_week: float = GAMES_PER_WEEK,
                 reference: dict[str, Projection] | None = None):
        self.gpw = games_per_week
        self.lg_pct: dict[str, float] = {}
        for cat, (made, att) in PCT_CATS.items():
            tm = sum(p.mean.get(made, 0.0) for p in pool.values())
            ta = sum(p.mean.get(att, 0.0) for p in pool.values())
            self.lg_pct[cat] = tm / ta if ta > 0 else 0.0
        self.params: dict[str, tuple[float, float, float]] = {}
        self.pool_values: dict[str, np.ndarray] = {}
        for cat in CATEGORIES:
            mv = [_cat_mean_var(p, cat, self.lg_pct) for p in pool.values()]
            means = np.array([m for m, _ in mv])
            tau2 = float(np.mean([v for _, v in mv])) / self.gpw if mv else 1.0
            mu = float(means.mean()) if len(means) else 0.0
            sigma2 = float(means.var()) if len(means) else 1.0
            self.params[cat] = (mu, sigma2, tau2)
        # 百分位數的比較對象
        ref = reference if reference else pool
        for cat in CATEGORIES:
            self.pool_values[cat] = np.sort([self.cat_g(p, cat) for p in ref.values()])
        self.pool_projs = list(ref.values())
        self._total_cache: dict[frozenset, np.ndarray] = {}

    def cat_g(self, p: Projection, cat: str) -> float:
        mu, sigma2, tau2 = self.params[cat]
        m, _ = _cat_mean_var(p, cat, self.lg_pct)
        g = (m - mu) / np.sqrt(sigma2 + tau2)
        return float(-g if cat in LOWER_IS_BETTER else g)

    def scores(self, p: Projection, punts: set[str] = frozenset()) -> dict:
        per_cat = {c: self.cat_g(p, c) for c in CATEGORIES}
        total = sum(v for c, v in per_cat.items() if c not in punts)
        return {"per_cat": per_cat, "total": total}

    def percentile(self, cat: str, g: float) -> float:
        arr = self.pool_values[cat]
        if len(arr) == 0:
            return 50.0
        return float(100.0 * np.searchsorted(arr, g, side="right") / len(arr))

    def total_percentile(self, total: float, punts: set[str]) -> float:
        key = frozenset(punts)
        if key not in self._total_cache:
            self._total_cache[key] = np.sort([sum(self.cat_g(p, c) for c in CATEGORIES if c not in punts)
                                              for p in self.pool_projs])
        totals = self._total_cache[key]
        return float(100.0 * np.searchsorted(totals, total, side="right") / max(len(totals), 1))


def build_pool(projs: dict[str, Projection], pool_size: int, min_minutes: float = 15.0,
               min_games: int = 3) -> dict[str, Projection]:
    """可用球員池：先用全部有上場的人算一次，再取總 G 最高的 pool_size 人重算。"""
    eligible = {k: p for k, p in projs.items() if p.minutes >= min_minutes and p.games >= min_games}
    if len(eligible) <= pool_size:
        return eligible
    first = GScoreModel(eligible)
    ranked = sorted(eligible, key=lambda k: first.scores(eligible[k])["total"], reverse=True)
    return {k: eligible[k] for k in ranked[:pool_size]}

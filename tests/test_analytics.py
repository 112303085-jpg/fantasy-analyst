"""分析核心：先發格子、模擬、G-score、punt、全聯盟對戰、角色變化。"""

from datetime import date, datetime, timedelta, timezone

import numpy as np

from app.analytics.allplay import all_play
from app.analytics.gscore import GScoreModel
from app.analytics.lineup import assign, slot_accepts
from app.analytics.matchup import Simulator, current_vector, per_cat_probs, summarize
from app.analytics.projection import build_projections, scale_minutes
from app.analytics.roles import minute_adjustments
from app.categories import BASE_STATS
from app.models import Projection


def test_slots():
    assert slot_accepts("G", ["SG"]) and slot_accepts("Util", ["C"]) and not slot_accepts("C", ["PF"])
    # 兩個 C 只能擺一個進 C 格，另一個要放 Util；最佳解要讓三個人都上
    got = assign([("a", ["C"], 3), ("b", ["C", "PF"], 2), ("c", ["PG"], 1)], ["C", "PF", "PG"])
    assert got == {"a", "b", "c"}
    # 格子不夠時，留下價值高的人
    assert assign([("a", ["C"], 1), ("b", ["C"], 5)], ["C"]) == {"b"}


def _proj(**m):
    mean = {s: float(m.get(s, 0)) for s in BASE_STATS}
    return Projection(mean=mean, var={s: max(v, 0.5) for s, v in mean.items()}, minutes=30, games=10)


def test_simulator_sanity():
    sim = Simulator(n=1000)
    cur = {"FGM": 100, "FGA": 200, "FTM": 40, "FTA": 50, "3PTM": 30, "PTS": 300, "REB": 150, "AST": 80,
           "ST": 20, "BLK": 15, "TO": 40}
    zero = (np.zeros(len(BASE_STATS)), np.zeros(len(BASE_STATS)))
    # 一樣的比數、沒有剩餘比賽 → 每類平手
    out = sim.run(current_vector(cur), zero, current_vector(cur), zero)
    assert np.allclose(out, 0.5)
    # 我大幅領先 REB、失誤較少
    opp = {**cur, "REB": 100, "TO": 60}
    probs = per_cat_probs(sim.run(current_vector(cur), zero, current_vector(opp), zero))
    assert probs["REB"] == 1.0 and probs["TO"] == 1.0
    s = summarize(sim.run(current_vector(cur), zero, current_vector(opp), zero), "each")
    assert abs(s["expected_cats"] - (2 + 7 * 0.5)) < 1e-9


def test_gscore_direction():
    pool = {"big": _proj(FGM=8, FGA=13, FTM=2, FTA=5, REB=12, BLK=2.5, PTS=18, TO=1.5),
            "guard": _proj(FGM=7, FGA=16, FTM=5, FTA=6, AST=8, ST=1.5, PTS=21, TO=3.5, **{"3PTM": 2.5}),
            "wing": _proj(FGM=5, FGA=11, FTM=2, FTA=3, REB=5, PTS=13, TO=1.5, **{"3PTM": 1.5})}
    model = GScoreModel(pool)
    big = model.scores(pool["big"])["per_cat"]
    guard = model.scores(pool["guard"])["per_cat"]
    assert big["REB"] > 0 and big["FT%"] < 0 and big["FG%"] > 0
    assert guard["TO"] < 0          # 失誤多 → 負分
    assert model.scores(pool["big"], frozenset({"FT%"}))["total"] > model.scores(pool["big"])["total"]


def test_projection_recent_weight():
    today = date(2026, 12, 20)
    logs = []
    for i in range(30):
        d = today - timedelta(days=60 - 2 * i)
        mins = 15 if d < today - timedelta(days=14) else 30   # 最近兩週上場時間翻倍
        logs.append({"nba_id": "x", "us_date": d, "min": mins, "played": True,
                     **{s: mins / 3 for s in BASE_STATS}})
    p0 = build_projections(logs, today, recent_weight=0.0)["x"]
    p1 = build_projections(logs, today, recent_weight=1.0)["x"]
    assert p1.minutes > p0.minutes + 8
    assert abs(scale_minutes(p0, p0.minutes * 2).mean["REB"] - 2 * p0.mean["REB"]) < 1e-9


def _team_logs(today, star_absent):
    logs = []
    for i in range(10):
        d = today - timedelta(days=20 - 2 * i)
        out = star_absent(i)
        gid = f"g{i:02d}"
        logs.append({"nba_id": "star", "team": "POR", "game_id": gid, "us_date": d, "min": 0 if out else 34,
                     "played": not out})
        logs.append({"nba_id": "backup", "team": "POR", "game_id": gid, "us_date": d,
                     "min": 30 if out else 14, "played": True})
        logs.append({"nba_id": "guard", "team": "POR", "game_id": gid, "us_date": d, "min": 32, "played": True})
    return logs


def _adj(logs, today, backup_base):
    return minute_adjustments(logs, {"star"}, set(), {"star": ["C"], "backup": ["C"], "guard": ["PG"]},
                              {"star": "POR", "backup": "POR", "guard": "POR"},
                              {"star": 34, "backup": backup_base, "guard": 32}, {"star": "Star"}, today)


def test_role_adjustment():
    today = date(2026, 12, 20)
    # 剛被列為缺陣（最近都有上場，季初缺過 3 場、替補當時打 30 分鐘）→ 替補上場時間大增
    adj = _adj(_team_logs(today, lambda i: i in (1, 2, 3)), today, backup_base=15)
    assert adj["backup"]["minutes"] > 24
    assert "guard" not in adj or adj["guard"]["minutes"] - 32 < adj["backup"]["minutes"] - 15
    # 已經缺陣一段時間（最近 5 場都沒打）→ 替補的近況早就反映了，不再加
    adj2 = _adj(_team_logs(today, lambda i: i >= 5), today, backup_base=26)
    assert "backup" not in adj2


def test_all_play():
    weeks = [{"week": 1, "teams": {
        "me": {"FG%": .5, "FT%": .8, "3PTM": 50, "PTS": 500, "REB": 200, "AST": 100, "ST": 30, "BLK": 20, "TO": 50},
        "a": {"FG%": .4, "FT%": .7, "3PTM": 40, "PTS": 400, "REB": 150, "AST": 90, "ST": 20, "BLK": 10, "TO": 60},
        "b": {"FG%": .6, "FT%": .9, "3PTM": 60, "PTS": 600, "REB": 250, "AST": 120, "ST": 40, "BLK": 30, "TO": 40}}}]
    r = all_play(weeks, "me", "most")
    assert r["weeks"][0]["w"] == 1 and r["weeks"][0]["l"] == 1 and r["weeks"][0]["teams_beaten"] == 1
    assert r["category_strengths"]["REB"] == 0.5

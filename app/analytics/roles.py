"""傷病與角色變化：主力缺陣時，隊友的上場時間會變多。

兩種方法依樣本數混合：
1. 有他／沒他：本季這位主力缺陣的場次裡，隊友實際打了幾分鐘。
2. 重新分配：把缺陣球員的上場時間，依位置相近程度與平常的輪替比例分給隊友。

傷癒回歸則反過來：近期因他缺陣而變多的上場時間，會回到「有他在」時的水準。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

GUARDS, WINGS, BIGS = {"PG", "SG", "G"}, {"SF", "F", "SG"}, {"PF", "C", "F"}
MIN_STAR_MINUTES = 18.0      # 缺陣球員至少要有這麼多上場時間，才值得重新分配
WINDOW_DAYS = 45
PRIOR_GAMES = 3.0            # 有他／沒他樣本少於這個數時，比較依賴重新分配
MAX_MINUTES = 36.0
MAX_BOOST = 12.0             # 單一球員最多加幾分鐘
RECENT_TEAM_GAMES = 5        # 看缺陣球員在球隊最近幾場有沒有上場


def _group(positions: list[str]) -> set[str]:
    pos = {p.upper() for p in positions}
    g = set()
    if pos & GUARDS:
        g.add("G")
    if pos & {"SF", "F"}:
        g.add("W")
    if pos & BIGS:
        g.add("B")
    return g or {"W"}


def _similarity(a: list[str], b: list[str]) -> float:
    ga, gb = _group(a), _group(b)
    if ga & gb:
        return 1.0
    if ("G" in ga and "B" in gb) or ("B" in ga and "G" in gb):
        return 0.2
    return 0.5


def _team_games(logs: list[dict], team: str, since: date) -> dict[str, dict[str, float]]:
    """球隊最近的比賽：game_id → {nba_id: 上場分鐘}（沒上場為 0）。"""
    games: dict[str, dict[str, float]] = defaultdict(dict)
    for r in logs:
        if r["team"] == team and r["us_date"] >= since:
            games[r["game_id"]][r["nba_id"]] = r["min"] if r.get("played") else 0.0
    return games


def minute_adjustments(logs: list[dict], out_ids: set[str], returning_ids: set[str],
                       positions: dict[str, list[str]], team_of: dict[str, str],
                       base_minutes: dict[str, float], names: dict[str, str], today_us: date) -> dict[str, dict]:
    """回傳 nba_id → {"minutes": 新的預估上場時間, "notes": [原因…]}。"""
    since = today_us - timedelta(days=WINDOW_DAYS)
    adj: dict[str, dict] = {}

    def bump(pid: str, delta: float, note: dict):
        base = base_minutes.get(pid, 0.0)
        cur = adj.setdefault(pid, {"minutes": base, "notes": []})
        # 越接近上限加得越少：最多只補到「目前和上限之間的一半」
        ceiling = max(base, base + 0.5 * (MAX_MINUTES - base))
        new = min(ceiling, max(0.0, cur["minutes"] + delta))
        note = {**note, "delta": round(new - cur["minutes"], 1)}
        cur["minutes"] = new
        if abs(note["delta"]) >= 0.5:
            cur["notes"].append(note)

    for star in out_ids:
        team = team_of.get(star)
        star_min = base_minutes.get(star, 0.0)
        if not team or star_min < MIN_STAR_MINUTES:
            continue
        games = _team_games(logs, team, since)
        # 只看這位球員加入球隊之後的比賽（避免把交易前的場次當成「沒他」）
        joined = min((gid for gid, g in games.items() if star in g), default=None)
        if joined is None:
            continue
        games = {gid: g for gid, g in games.items() if gid >= joined}
        with_g = [g for g in games.values() if g.get(star, 0) > 0]
        without_g = [g for g in games.values() if g.get(star, 0) == 0]
        # 缺陣已經一段時間的話，隊友最近的上場時間（也就是 base_minutes）早就反映了，不能再加一次。
        # presence = 他在球隊最近幾場裡有上場的比例；完全沒上場就等於 0，不再重新分配。
        recent = [games[gid] for gid in sorted(games)[-RECENT_TEAM_GAMES:]]
        presence = sum(1 for g in recent if g.get(star, 0) > 0) / max(len(recent), 1)
        if presence == 0:
            continue
        mates = [pid for pid in base_minutes if team_of.get(pid) == team and pid != star and pid not in out_ids]

        weights = {m: base_minutes[m] * _similarity(positions.get(m, []), positions.get(star, []))
                   for m in mates if base_minutes.get(m, 0) >= 6}
        wsum = sum(weights.values()) or 1.0
        n = len(without_g)
        for m in mates:
            redistrib = star_min * weights.get(m, 0.0) / wsum * presence
            delta = redistrib
            if n and with_g:
                # 目標是「沒有他時」的實際上場時間，跟目前的預估比
                mo = sum(g.get(m, 0.0) for g in without_g) / n
                k = n / (n + PRIOR_GAMES)
                delta = k * (mo - base_minutes.get(m, 0.0)) + (1 - k) * redistrib
            delta = min(delta, MAX_BOOST)
            if delta >= 1.5:
                bump(m, delta, {"type": "injury", "player": names.get(star, star), "delta": round(delta, 1),
                                "samples": n})

    for back in returning_ids:
        team = team_of.get(back)
        if not team:
            continue
        games = _team_games(logs, team, since)
        with_g = [g for g in games.values() if g.get(back, 0) > 0]
        if len(with_g) < 2:
            continue
        for m in [pid for pid in base_minutes if team_of.get(pid) == team and pid != back]:
            mw = sum(g.get(m, 0.0) for g in with_g) / len(with_g)
            delta = mw - base_minutes.get(m, 0.0)
            if delta <= -1.5:
                bump(m, delta, {"type": "return", "player": names.get(back, back), "delta": round(delta, 1),
                                "samples": len(with_g)})
    return adj


def recently_absent(logs: list[dict], pid: str, team: str, today_us: date, last_n: int = 5) -> bool:
    """這位球員在球隊最近 last_n 場是否缺陣了至少 3 場（用來判斷「剛復出」）。"""
    games = _team_games(logs, team, today_us - timedelta(days=21))
    recent = sorted(games.items(), key=lambda kv: kv[0])[-last_n:]
    missed = sum(1 for _, g in recent if g.get(pid, 0) == 0)
    return missed >= 3

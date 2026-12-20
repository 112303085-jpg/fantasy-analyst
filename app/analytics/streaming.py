"""Streaming 推薦：評估每一組「撿 A、丟 B」對本週勝率的影響，以及本週 punt 建議。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from itertools import combinations

import numpy as np

from app.analytics.gscore import GScoreModel
from app.analytics.matchup import (Simulator, counted_games, current_vector, is_out_on, per_cat_probs,
                                   remaining_dist, summarize, upcoming_games)
from app.categories import CATEGORIES
from app.models import Game, Player

MIN_MINUTES = 20.0
TOP_K = 20
SPECIALISTS_PER_CAT = 4
SURE_WIN, SURE_LOSS = 0.85, 0.15


@dataclass
class StreamContext:
    my_players: list[Player]
    opp_players: list[Player]
    free_agents: list[Player]
    schedule: list[Game]
    roster_slots: list[str]
    week_start: date
    week_end: date
    today_us: date
    now: datetime
    current_me: dict[str, float]
    current_opp: dict[str, float]
    scoring_type: str = "each"
    punts: frozenset[str] = frozenset()
    core_keys: frozenset[str] = frozenset()
    protect_keys: frozenset[str] = frozenset()   # 自動保護（百分位數高）的球員
    add_effective: str = "same"     # "same" 當天生效、"next" 隔天生效
    move_limit: int | None = None   # None = 沒有換人次數限制（每日 streaming）；數字 = 每週上限
    target_day: date | None = None  # 每日 streaming 要看哪一天（美東日期）；None = 下一個比賽日
    stream_slots: int = 3           # 每日 streaming：只考慮丟名單裡價值最低的幾位


def _values(players: list[Player], model: GScoreModel, punts) -> dict[str, float]:
    return {p.key: model.scores(p.proj, punts)["total"] for p in players if p.proj is not None}


def evaluate(ctx: StreamContext, model: GScoreModel, sim: Simulator | None = None) -> dict:
    sim = sim or Simulator()
    games = upcoming_games(ctx.schedule, max(ctx.week_start, ctx.today_us), ctx.week_end, ctx.now)
    eff = ctx.today_us if ctx.add_effective == "same" else ctx.today_us + timedelta(days=1)
    rank_cats = [c for c in CATEGORIES if c not in ctx.punts]

    pool_for_values = ctx.my_players + ctx.opp_players + ctx.free_agents
    values = _values(pool_for_values, model, ctx.punts)
    cur_me, cur_opp = current_vector(ctx.current_me), current_vector(ctx.current_opp)

    opp_counts = counted_games(ctx.opp_players, games, ctx.roster_slots, values, ctx.today_us)
    rem_opp = remaining_dist(ctx.opp_players, opp_counts)

    def run_roster(players: list[Player]):
        counts = counted_games(players, games, ctx.roster_slots, values, ctx.today_us)
        out = sim.run(cur_me, remaining_dist(players, counts), cur_opp, rem_opp)
        return out, counts

    base_out, base_counts = run_roster(ctx.my_players)
    base_probs = per_cat_probs(base_out)
    base_rank = summarize(base_out, ctx.scoring_type, rank_cats)
    base_true = summarize(base_out, ctx.scoring_type)

    # 候選人：當天或之後有比賽、能上場、上場時間夠
    def games_from(p: Player, start: date) -> list[date]:
        return [d for d in sorted(games) if d >= start and p.team in games[d]
                and not is_out_on(p, d, ctx.today_us)]

    # 沒有換人限制：每日 streaming，只看目標那一天（隔天可以再換人，所以場數不重要）
    daily = ctx.move_limit is None
    days = sorted(d for d in games if d >= eff)
    target = None
    if daily and days:
        target = ctx.target_day if ctx.target_day in days else days[0]

    def plays_target(p: Player) -> bool:
        return target is not None and p.team in games.get(target, set()) and not is_out_on(p, target, ctx.today_us)

    cands = [p for p in ctx.free_agents if p.proj is not None and p.proj.minutes >= MIN_MINUTES
             and (plays_target(p) if daily else games_from(p, eff))]
    chosen: dict[str, Player] = {}
    # 候選人只看球員本身的價值，不乘場數
    for p in sorted(cands, key=lambda p: values.get(p.key, 0), reverse=True)[:TOP_K]:
        chosen[p.key] = p
    # 各類別的專家（為了本週 punt 試算，例如罰球很差但籃板很強的長人）
    for cat in CATEGORIES:
        ranked = sorted(cands, key=lambda p: model.cat_g(p.proj, cat), reverse=True)
        for p in ranked[:SPECIALISTS_PER_CAT]:
            chosen.setdefault(p.key, p)

    droppable = [p for p in ctx.my_players if p.key not in ctx.core_keys and p.key not in ctx.protect_keys
                 and p.selected_position not in {"IL", "IL+"}]

    if daily and target is not None:
        # 每日 streaming 只動名單最弱的幾格，主力不會為了一天被換掉
        droppable = sorted(droppable, key=lambda p: values.get(p.key, 0))[:max(1, ctx.stream_slots)]
        before_days = {d: t for d, t in games.items() if d < target}
        after_days = {d: t for d, t in games.items() if d > target}
        base_before = counted_games(ctx.my_players, before_days, ctx.roster_slots, values, ctx.today_us)
        fa_ok = [p for p in ctx.free_agents if p.proj is not None and p.proj.minutes >= MIN_MINUTES]

        def best_streamer(d: date, exclude: str) -> Player | None:
            # 之後每天那一格也會繼續 stream：用當天有比賽、價值最高的自由球員代表
            pool = [p for p in fa_ok if p.key != exclude and p.team in games[d] and not is_out_on(p, d, ctx.today_us)]
            return max(pool, key=lambda p: values.get(p.key, 0), default=None)

    moves = []
    for add in chosen.values():
        for drop in droppable:
            if daily and target is not None:
                # 目標那天之前：原名單；那天：換上撿來的人；之後：丟掉的人不在了，
                # 撿來的人只算那一天（隔天可以再換別的 streamer），所以不看場數
                rest = [p for p in ctx.my_players if p.key != drop.key]
                counts = dict(base_before)
                parts = [counted_games(rest + [add], {target: games[target]}, ctx.roster_slots, values, ctx.today_us)]
                extra: dict[str, Player] = {}
                for d, t in after_days.items():
                    st = best_streamer(d, add.key)
                    day_roster = rest + ([st] if st else [])
                    if st:
                        # 同一位 streamer 可能出現在不同天，用不同 key 分開算
                        k2 = f"{st.key}@{d.isoformat()}"
                        values[k2] = values.get(st.key, 0.0)
                        st = replace(st, key=k2)
                        day_roster = rest + [st]
                        extra[st.key] = st
                    parts.append(counted_games(day_roster, {d: t}, ctx.roster_slots, values, ctx.today_us))
                for part in parts:
                    for k, v in part.items():
                        counts[k] = counts.get(k, 0) + v
                counts_roster = ctx.my_players + [add] + list(extra.values())
            else:
                # 丟掉的人：生效日之後的比賽不再算；撿來的人：生效日起才算
                roster = [p for p in ctx.my_players if p.key != drop.key]
                dropped_tail = replace(drop, key=drop.key + "#before")
                counts_roster = roster + [dropped_tail, add]
                counts = _counts_with_effective(counts_roster, dropped_tail, add, games, ctx, values, eff)
            out = sim.run(cur_me, remaining_dist(counts_roster, counts), cur_opp, rem_opp)
            moves.append({
                "add": add, "drop": drop, "outcomes": out,
                "probs": per_cat_probs(out),
                "rank": summarize(out, ctx.scoring_type, rank_cats),
                "true": summarize(out, ctx.scoring_type),
                "add_games": games_from(add, eff),
                "drop_games": games_from(drop, eff),
                "drop_plays_target": plays_target(drop),
            })

    moves.sort(key=lambda m: m["rank"]["objective"], reverse=True)
    return {
        "base": {"probs": base_probs, "rank": base_rank, "true": base_true, "counts": base_counts,
                 "outcomes": base_out},
        "moves": moves,
        "rank_cats": rank_cats,
        "daily": daily, "target_day": target, "days": days,
        "effective_date": eff,
        "games_by_date": games,
    }


def _counts_with_effective(players, dropped_tail: Player, add: Player, games, ctx: StreamContext,
                           values, eff: date) -> dict[str, int]:
    """被丟的人只算生效日以前的比賽，撿來的人只算生效日以後的比賽。"""
    before = {d: t for d, t in games.items() if d < eff}
    after = {d: t for d, t in games.items() if d >= eff}
    others = [p for p in players if p.key not in {dropped_tail.key, add.key}]
    c1 = counted_games(others + [dropped_tail], before, ctx.roster_slots,
                       {**values, dropped_tail.key: values.get(dropped_tail.key.split("#")[0], 0)}, ctx.today_us)
    c2 = counted_games(others + [add], after, ctx.roster_slots, values, ctx.today_us)
    total: dict[str, int] = {}
    for c in (c1, c2):
        for k, v in c.items():
            total[k] = total.get(k, 0) + v
    return total


def describe_move(move: dict, base_probs: dict[str, float], punts) -> dict:
    helped, hurt = [], []
    for c in CATEGORIES:
        d = move["probs"][c] - base_probs[c]
        if abs(d) < 0.02:
            continue
        item = {"cat": c, "before": base_probs[c], "after": move["probs"][c], "punted": c in punts}
        (helped if d > 0 else hurt).append(item)
    helped.sort(key=lambda x: x["after"] - x["before"], reverse=True)
    hurt.sort(key=lambda x: x["after"] - x["before"])
    return {"helped": helped, "hurt": hurt}


def weekly_punt_suggestions(result: dict, scoring_type: str, user_punts, max_punt: int = 2, top: int = 3) -> list[dict]:
    """試算放掉 0～2 類：放掉的類別不再拿來挑人，再看真正的整週目標值會不會提高。"""
    base = result["base"]
    options = [{"move": None, "outcomes": base["outcomes"]}] + [
        {"move": m, "outcomes": m["outcomes"]} for m in result["moves"]]
    free_cats = [c for c in CATEGORIES if c not in user_punts]
    combos = [()]
    for k in range(1, max_punt + 1):
        combos += list(combinations(free_cats, k))

    rows = []
    for combo in combos:
        cats = [c for c in free_cats if c not in combo]
        best = max(options, key=lambda o: summarize(o["outcomes"], scoring_type, cats)["objective"])
        true = summarize(best["outcomes"], scoring_type)
        rows.append({"punt": list(combo), "move": best["move"], "true": true})

    no_punt = next(r for r in rows if not r["punt"])
    rows.sort(key=lambda r: (round(r["true"]["objective"], 4), -len(r["punt"])), reverse=True)
    out, seen = [], set()
    for r in rows:
        if not r["punt"] or r["true"]["objective"] <= no_punt["true"]["objective"] + 0.005:
            continue
        mv = r["move"]
        ident = None if mv is None else (mv["add"].key, mv["drop"].key)
        if ident in seen:          # 不同的放棄組合挑到同一組換人，只留放棄最少類的那個
            continue
        seen.add(ident)
        out.append({**r, "baseline": no_punt["true"]})
        if len(out) >= top:
            break
    return out


def category_status(probs: dict[str, float]) -> dict[str, str]:
    out = {}
    for c, p in probs.items():
        if p >= SURE_WIN:
            out[c] = "穩贏"
        elif p <= SURE_LOSS:
            out[c] = "大概輸定"
        elif 0.35 <= p <= 0.65:
            out[c] = "拉鋸"
        else:
            out[c] = "領先" if p > 0.5 else "落後"
    return out

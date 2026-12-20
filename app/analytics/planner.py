"""本週換人計畫。

- 沒有換人次數限制：每天推薦一位 stream 的人（同一個位置每天輪換）。
  挑人的時候假設之後每天那格也會繼續換人，所以不會因為誰這週場數多就排比較前面。
- 有次數限制（例如每週 4 次）：用貪婪法一次決定一步「哪天、撿誰、丟誰」最能提高本週勝率，
  做滿次數或再換也不會更好就停。撿來的人會一直留到週末（或被之後的計畫換掉）。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from app.analytics.gscore import GScoreModel
from app.analytics.matchup import (Simulator, counted_games, current_vector, is_out_on, per_cat_probs,
                                   remaining_dist, summarize, upcoming_games)
from app.analytics.streaming import MIN_MINUTES, StreamContext, _values
from app.categories import CATEGORIES
from app.models import Player

FAR = date(2100, 1, 1)
CAND_TOP = 12
CAND_PER_CAT = 1
SEARCH_SIMS = 600


@dataclass
class Move:
    day: date
    add: Player
    drop: Player


@dataclass
class _Stint:
    player: Player
    start: date
    end: date            # 不含


@dataclass
class Plan:
    moves: list[Move] = field(default_factory=list)


def make_plan(ctx: StreamContext, model: GScoreModel, fast: bool = False) -> dict:
    """fast=True：搜尋範圍小一點（給 punt 試算用），最後勝率仍用完整模擬次數。"""
    cand_top, per_cat = (8, 1) if fast else (CAND_TOP, CAND_PER_CAT)
    games = upcoming_games(ctx.schedule, max(ctx.week_start, ctx.today_us), ctx.week_end, ctx.now)
    eff = ctx.today_us if ctx.add_effective == "same" else ctx.today_us + timedelta(days=1)
    days = sorted(d for d in games if d >= eff)
    rank_cats = [c for c in CATEGORIES if c not in ctx.punts]
    values = _values(ctx.my_players + ctx.opp_players + ctx.free_agents, model, ctx.punts)
    cur_me, cur_opp = current_vector(ctx.current_me), current_vector(ctx.current_opp)
    opp_counts = counted_games(ctx.opp_players, games, ctx.roster_slots, values, ctx.today_us)
    rem_opp = remaining_dist(ctx.opp_players, opp_counts)
    search_sim, final_sim = Simulator(n=300 if fast else SEARCH_SIMS), Simulator()

    def plays(p: Player, d: date) -> bool:
        return p.team in games.get(d, set()) and not is_out_on(p, d, ctx.today_us)

    def stints_of(moves: list[Move], fill_from: date | None = None):
        st = {p.key: _Stint(p, date.min, FAR) for p in ctx.my_players}
        for mv in moves:
            if mv.drop.key in st:
                st[mv.drop.key].end = mv.day
            st[mv.add.key] = _Stint(mv.add, mv.day, FAR)
        out = list(st.values())
        if fill_from is not None:
            # 每日模式：撿來的人只打到 fill_from 前一天，之後每天那幾格換成當天最好的自由球員
            added = {mv.add.key for mv in moves}
            streamers = [s for s in out if s.player.key in added and s.end == FAR]
            for s in streamers:
                s.end = fill_from
            used = {s.player.key for s in out}
            for d in days:
                if d < fill_from or not streamers:
                    continue
                pool = sorted((p for p in fa_ok if p.key not in used and plays(p, d)),
                              key=lambda p: values.get(p.key, 0), reverse=True)[:len(streamers)]
                for best in pool:
                    k = f"{best.key}@{d.isoformat()}"
                    values[k] = values.get(best.key, 0.0)
                    out.append(_Stint(replace(best, key=k), d, d + timedelta(days=1)))
        return out

    def run(stints, sim):
        counts: dict[str, int] = {}
        for d, teams in games.items():
            roster = [s.player for s in stints if s.start <= d < s.end]
            for k, v in counted_games(roster, {d: teams}, ctx.roster_slots, values, ctx.today_us).items():
                counts[k] = counts.get(k, 0) + v
        players = {s.player.key: s.player for s in stints}
        out = sim.run(cur_me, remaining_dist(list(players.values()), counts), cur_opp, rem_opp)
        return out, counts

    def score(out) -> float:
        return summarize(out, ctx.scoring_type, rank_cats)["objective"]

    # 自由球員標示缺陣、又不知道什麼時候回來的，不推薦撿
    fa_ok = [p for p in ctx.free_agents if p.proj is not None and p.proj.minutes >= MIN_MINUTES
             and not (p.is_out_status and p.out_until is None)]

    def candidates(pool: list[Player]) -> list[Player]:
        chosen: dict[str, Player] = {}
        for p in sorted(pool, key=lambda p: values.get(p.key, 0), reverse=True)[:cand_top]:
            chosen[p.key] = p
        for cat in rank_cats:
            for p in sorted(pool, key=lambda p: model.cat_g(p.proj, cat), reverse=True)[:per_cat]:
                chosen.setdefault(p.key, p)
        return list(chosen.values())

    can_drop = [p for p in ctx.my_players if p.key not in ctx.core_keys and p.key not in ctx.protect_keys
                and p.selected_position not in {"IL", "IL+"}]
    slots = sorted(can_drop, key=lambda p: values.get(p.key, 0))[:max(1, ctx.stream_slots)]

    base_out, _ = run(stints_of([]), final_sim)
    moves: list[Move] = []
    steps: list[dict] = []
    daily = ctx.move_limit is None

    if daily:
        used = {p.key for p in ctx.my_players}
        for d in days:
            nxt = d + timedelta(days=1)
            for _ in range(len(slots)):          # 一天可以換好幾格（最多 streaming 位置數）
                stints_now = {s.player.key: s for s in stints_of(moves)}
                active = lambda k: k in stints_now and stints_now[k].end == FAR
                drops = [mv.add for mv in moves if active(mv.add.key) and stints_now[mv.add.key].start < d]
                drops += [p for p in slots if active(p.key)]
                keep = score(run(stints_of(moves, fill_from=nxt), search_sim)[0])
                pool = [p for p in fa_ok if p.key not in used and plays(p, d)]
                options = []
                for add in candidates(pool):
                    for drop in drops:
                        out, _ = run(stints_of(moves + [Move(d, add, drop)], fill_from=nxt), search_sim)
                        options.append((score(out), add, drop))
                options.sort(key=lambda o: o[0], reverse=True)
                if not options or options[0][0] <= keep + 0.002:
                    break
                _, add, drop = options[0]
                alts = []
                for _, a, _dr in options[1:]:
                    if a.key != add.key and a.key not in {x.key for x in alts}:
                        alts.append(a)
                    if len(alts) >= 2:
                        break
                moves.append(Move(d, add, drop))
                used.add(add.key)
                steps.append({"move": moves[-1], "alts": alts})
    else:
        used = {p.key for p in ctx.my_players}
        cur_score = score(run(stints_of([]), search_sim)[0])
        for _ in range(int(ctx.move_limit)):
            best = None
            stints_now = {s.player.key: s for s in stints_of(moves)}
            added = [mv.add for mv in moves]
            drop_pool = slots + [a for a in added if a.key in stints_now and stints_now[a.key].end == FAR]
            for add in candidates([p for p in fa_ok if p.key not in used]):
                for d in days:
                    if not plays(add, d):
                        continue
                    for drop in drop_pool:
                        s = stints_now.get(drop.key)
                        if s is None or s.end != FAR or s.start >= d:
                            continue
                        sc = score(run(stints_of(moves + [Move(d, add, drop)]), search_sim)[0])
                        if best is None or sc > best[0]:
                            best = (sc, Move(d, add, drop))
            if best is None or best[0] <= cur_score + 0.002:
                break
            cur_score = best[0]
            moves.append(best[1])
            used.add(best[1].add.key)
            steps.append({"move": best[1], "alts": []})
        moves.sort(key=lambda m: m.day)
        steps.sort(key=lambda s: s["move"].day)

    # 照計畫做到每一步之後的勝率（用完整模擬次數）
    prev = base_out
    for i, st in enumerate(steps):
        upto = [s["move"] for s in steps[:i + 1]]
        out, _ = run(stints_of(sorted(upto, key=lambda m: m.day)), final_sim)
        st["before"] = summarize(prev, ctx.scoring_type)
        st["after"] = summarize(out, ctx.scoring_type)
        prev = out
    final_out = prev
    return {
        "daily": daily, "days": days, "effective_date": eff,
        "base": summarize(base_out, ctx.scoring_type), "final": summarize(final_out, ctx.scoring_type),
        "base_probs": per_cat_probs(base_out), "final_probs": per_cat_probs(final_out),
        "steps": steps, "slots": slots,
    }


def strengths(model: GScoreModel, p: Player, punts, top: int = 3) -> list[str]:
    """這位球員最能幫忙的類別（G-score 為正、由高到低）。"""
    if p.proj is None:
        return []
    gs = [(c, model.cat_g(p.proj, c)) for c in CATEGORIES if c not in punts]
    # 「少失誤」對低使用率的人很常見、參考價值低，排在最後
    ranked = sorted(gs, key=lambda x: (x[0] != "TO", x[1]), reverse=True)
    return [c for c, g in ranked if g > 0.2][:top]


LOST, SAFE = 0.25, 0.85


def punt_options(ctx: StreamContext, model: GScoreModel, plan: dict, max_combos: int = 4) -> dict:
    """本週 punt 建議：照計畫做之後還是很難贏的類別，試著放掉，重新排一次換人計畫比比看。"""
    probs = plan["final_probs"]
    free = [c for c in CATEGORIES if c not in ctx.punts]
    lost = sorted((c for c in free if probs[c] <= LOST), key=lambda c: probs[c])
    safe = [c for c in free if probs[c] >= SAFE]
    combos: list[tuple[str, ...]] = [(c,) for c in lost[:3]]
    if len(lost) >= 2:
        combos.append(tuple(lost[:2]))
    combos = combos[:max_combos]

    def key(summary: dict) -> float:
        return summary["objective"]

    base = plan["final"]
    rows = []
    for combo in combos:
        alt = make_plan(replace(ctx, punts=frozenset(ctx.punts) | set(combo)), model, fast=True)
        gain = key(alt["final"]) - key(base)
        rows.append({"punt": list(combo), "plan": alt, "gain": gain})
    rows.sort(key=lambda r: r["gain"], reverse=True)
    good = [r for r in rows if r["gain"] > 0.008 and r["plan"]["final"]["p_win"] >= base["p_win"] - 0.01]
    return {"lost": lost, "safe": safe, "tried": rows, "suggested": good}

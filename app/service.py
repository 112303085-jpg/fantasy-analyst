"""把資料與分析串起來，產生網站五個頁面需要的內容。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.analytics.allplay import all_play, averages_vs_league
from app.data.names import normalize_name
from app.analytics.gscore import GAMES_PER_WEEK, GScoreModel, build_pool
from app.analytics.matchup import Simulator
from app.analytics.planner import make_plan, punt_options, strengths
from app.analytics.projection import build_projections, scale_minutes
from app.analytics.roles import minute_adjustments, recently_absent
from app.analytics.streaming import (StreamContext, category_status, describe_move, evaluate,
                                     weekly_punt_suggestions)
from app.categories import CAT_LABELS, CATEGORIES, cat_value, compare
from app.data.espn import estimate_out_days
from app.data.names import NameMatcher
from app.data.teams import team_name_tw
from app.models import LeagueData, Player, SharedData

ET, TW = ZoneInfo("America/New_York"), ZoneInfo("Asia/Taipei")
WEEKDAYS = "一二三四五六日"
OUT_STATUSES = {"O", "INJ", "SUSP", "NA"}
Q_STATUSES = {"GTD", "DTD"}

DEFAULT_SETTINGS = {
    "scoring_type": None,        # None = 跟著聯盟設定
    "add_effective": "same",
    "punts": [],
    "recent_weight": 0.7,
    "core_keys": [],
    "protect_pct": 80,           # 百分位數到這個以上的球員不會被建議丟掉（0 = 不保護）
    "protect_own": 60,           # ESPN 持有率到這個 % 以上的球員不會被建議丟掉（0 = 不看）
    "move_limit": None,          # None = 沒有換人次數限制（每日 streaming）；數字 = 每週上限
    "stream_slots": 3,           # 每日 streaming：只考慮丟價值最低的幾位
    "stream_day": None,          # 每日 streaming 要看哪一天（美東日期 ISO）；None = 下一個比賽日
}


def us_today(now: datetime) -> date:
    return now.astimezone(ET).date()


def tw_label(dt: datetime) -> str:
    t = dt.astimezone(TW)
    return f"{t.month}/{t.day}（{WEEKDAYS[t.weekday()]}）"


def tw_time(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    t = dt.astimezone(TW)
    return f"{t.month}/{t.day} {t:%H:%M}"


def _pos_from_log(code: str) -> list[str]:
    if code in {"PG", "SG", "SF", "PF", "C"}:
        return [code]
    return {"G": ["PG", "SG"], "F": ["SF", "PF"], "W": ["SF"], "B": ["PF", "C"]}.get(code, ["SF"])


def analyze(league: LeagueData, shared: SharedData, user_settings: dict | None = None,
            now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    cfg = {**DEFAULT_SETTINGS, **(user_settings or {})}
    today = us_today(now)
    scoring = cfg["scoring_type"] or league.settings.scoring_type
    punts = frozenset(cfg["punts"])
    logs = shared.game_logs

    # 1. 逐場紀錄 → 每場預測
    projs = build_projections(logs, today, float(cfg["recent_weight"]))

    latest: dict[str, dict] = {}
    for r in logs:
        if r["nba_id"] not in latest or r["us_date"] >= latest[r["nba_id"]]["us_date"]:
            latest[r["nba_id"]] = r
    matcher = NameMatcher()
    for pid, r in latest.items():
        matcher.add(pid, r["name"], r["team"])

    league_players: list[Player] = [p for t in league.teams for p in t.players] + league.free_agents
    own = shared.ownership or {}
    for p in league_players:
        p.nba_id = matcher.match(p.name, p.team)
        p.own = own.get(normalize_name(p.name))

    # 2. 傷病：Yahoo 狀態為主，ESPN 補預計回歸日期
    status_by_nba: dict[str, str] = {p.nba_id: p.status for p in league_players if p.nba_id}
    espn_by_nba: dict[str, dict] = {}
    for inj in shared.injuries:
        pid = matcher.match(inj["name"], inj.get("team", ""))
        if pid:
            espn_by_nba[pid] = inj
    confirmed, questionable = set(), set()
    for pid in set(status_by_nba) | set(espn_by_nba):
        ys = status_by_nba.get(pid, "")
        es = (espn_by_nba.get(pid) or {}).get("status", "")
        if ys in OUT_STATUSES or es.lower() == "out":
            confirmed.add(pid)
        elif ys in Q_STATUSES or "day" in es.lower():
            questionable.add(pid)
    team_of = {pid: r["team"] for pid, r in latest.items()}
    base_minutes = {pid: pr.minutes for pid, pr in projs.items()}
    returning = {pid for pid in projs if pid not in confirmed and pid not in questionable
                 and projs[pid].season_minutes >= 18 and recently_absent(logs, pid, team_of.get(pid, ""), today)}
    positions = {pid: _pos_from_log(r.get("position", "")) for pid, r in latest.items()}
    positions.update({p.nba_id: p.positions for p in league_players if p.nba_id and p.positions})
    names = {pid: r["name"] for pid, r in latest.items()}

    # 球員池用調整前的預估，避免傷病調整把整個池子的標準拉偏
    base_projs = dict(projs)
    adj = minute_adjustments(logs, confirmed, returning, positions, team_of, base_minutes, names, today)
    for pid, a in adj.items():
        if pid in projs:
            projs[pid] = scale_minutes(projs[pid], a["minutes"])
    adj_q = minute_adjustments(logs, questionable, set(), positions, team_of, base_minutes, names, today)

    for p in league_players:
        if not p.nba_id or p.nba_id not in projs:
            continue
        p.proj = projs[p.nba_id]
        inj = espn_by_nba.get(p.nba_id)
        if inj and inj.get("return_date"):
            rd = inj["return_date"]
            rd = date.fromisoformat(rd) if isinstance(rd, str) else rd
            p.out_until = rd - timedelta(days=1)
        elif inj and p.nba_id in confirmed:
            days = inj.get("est_days") or estimate_out_days(inj.get("comment", ""))
            if days:
                p.out_until = today + timedelta(days=int(days) - 1)
        if p.nba_id in confirmed and not p.is_out_status:
            p.status = "O"
        notes = [{**n, "confidence": "確定"} for n in adj.get(p.nba_id, {}).get("notes", [])]
        notes += [{**n, "confidence": "尚未確定"} for n in adj_q.get(p.nba_id, {}).get("notes", [])]
        p.role_notes = notes
        if inj and inj.get("comment"):
            p.injury_note = inj["comment"]

    # 3. G-score
    pool = build_pool(base_projs, league.settings.num_teams * 13)
    regulars = {k: p for k, p in base_projs.items() if p.minutes >= 15 and p.games >= 5}
    model = GScoreModel(pool, reference=regulars or pool)

    result = {
        "league": {"key": league.settings.league_key, "name": league.settings.name,
                   "scoring_type": scoring, "league_scoring_type": league.settings.scoring_type,
                   "num_teams": league.settings.num_teams, "week": league.settings.current_week,
                   "manual": league.settings.league_key == "manual",
                   "fa_missing": bool(league.notes.get("fa_missing"))},
        "settings": cfg,
        "generated_at": tw_time(now),
        "generated_at_iso": now.isoformat(),
        "data_updated_at": tw_time(shared.updated_at),
        "injury_changed_at_iso": shared.injury_changed_at.isoformat() if shared.injury_changed_at else None,
        "categories": [{"key": c, "label": CAT_LABELS[c]} for c in CATEGORIES],
    }
    result["overview"] = _overview(league, model, punts)
    result["allplay"] = _allplay(league, scoring)
    if league.matchup:
        result.update(_matchup_and_streaming(league, shared, model, cfg, scoring, punts, today, now))
    result["questionable"] = _questionable(league, adj_q, team_of, base_minutes, names)
    return result


def _player_row(p: Player, model: GScoreModel, punts) -> dict:
    row = {"key": p.key, "name": p.name, "team": p.team, "team_tw": team_name_tw(p.team),
           "positions": [x for x in p.positions if x not in {"Util", "G", "F"}] or p.positions,
           "status": p.status, "injury_note": p.injury_note, "notes": p.role_notes,
           "selected_position": p.selected_position, "matched": p.proj is not None, "own": p.own,
           "back_label": (f"{(p.out_until + timedelta(days=2)).month}/{(p.out_until + timedelta(days=2)).day}"
                          if p.out_until and p.is_out_status else None)}
    if p.proj is None:
        return row
    sc = model.scores(p.proj, punts)
    row.update({
        "minutes": round(p.proj.minutes, 1),
        "per_game": {s: round(v, 2) for s, v in p.proj.mean.items()},
        "g": {c: round(v, 2) for c, v in sc["per_cat"].items()},
        "pct": {c: round(model.percentile(c, v)) for c, v in sc["per_cat"].items()},
        "g_total": round(sc["total"], 2),
        "pct_total": round(model.total_percentile(sc["total"], punts)),
    })
    return row


def _overview(league: LeagueData, model: GScoreModel, punts) -> dict:
    mine = league.my_team()
    rows = sorted((_player_row(p, model, punts) for p in mine.players),
                  key=lambda r: r.get("g_total", -99), reverse=True)
    # 全員都算有上場的隊伍強度：每人每場預測 × 每週場數
    strength = {}
    for t in league.teams:
        tot = defaultdict(float)
        for p in t.players:
            if p.proj:
                for s, v in p.proj.mean.items():
                    tot[s] += v * GAMES_PER_WEEK
        strength[t.team_key] = {c: cat_value(tot, c) for c in CATEGORIES}
    ranks = {}
    for c in CATEGORIES:
        order = sorted(strength, key=lambda k: strength[k][c], reverse=(c != "TO"))
        ranks[c] = {"rank": order.index(mine.team_key) + 1, "value": strength[mine.team_key][c],
                    "league_avg": sum(s[c] for s in strength.values()) / len(strength)}
    unmatched = [p.name for p in mine.players if p.proj is None]
    return {"team_name": mine.name, "players": rows, "strength": ranks, "unmatched": unmatched}


def _allplay(league: LeagueData, scoring: str) -> dict:
    my_key = league.my_team().team_key
    ap = all_play(league.past_weeks, my_key, scoring)
    ap["averages"] = averages_vs_league(league.past_weeks, my_key)
    return ap


def _opponent_name(league: LeagueData) -> str:
    return league.team(league.matchup.opp_team_key).name


def _objective_view(s: dict, scoring: str) -> dict:
    return {"expected_cats": round(s["expected_cats"], 2), "p_win": round(s["p_win"], 3),
            "objective": round(s["objective"], 4), "scoring_type": scoring}


def _matchup_and_streaming(league, shared, model, cfg, scoring, punts, today, now) -> dict:
    m = league.matchup

    def own_of(p) -> float | None:
        return p.own

    mine, opp = league.team(m.my_team_key), league.team(m.opp_team_key)
    ctx = StreamContext(
        my_players=mine.players, opp_players=opp.players, free_agents=league.free_agents,
        schedule=shared.schedule, roster_slots=league.settings.roster_slots,
        week_start=m.week_start, week_end=m.week_end, today_us=today, now=now,
        current_me=m.current.get(m.my_team_key, {}), current_opp=m.current.get(m.opp_team_key, {}),
        scoring_type=scoring, punts=punts, core_keys=frozenset(cfg["core_keys"]),
        protect_keys=frozenset(p.key for p in mine.players
                               if (p.proj and cfg.get("protect_pct")
                                   and model.total_percentile(model.scores(p.proj, punts)["total"], punts)
                                   >= cfg["protect_pct"])
                               or (cfg.get("protect_own") and (own_of(p) or 0) >= cfg["protect_own"])),
        add_effective=cfg["add_effective"], move_limit=cfg.get("move_limit"),
        stream_slots=int(cfg.get("stream_slots") or 3),
        target_day=date.fromisoformat(cfg["stream_day"]) if cfg.get("stream_day") else None)
    res = evaluate(ctx, model, Simulator())
    base = res["base"]

    # 美東日期 → 台灣日期標籤（以該隊當天比賽的開賽時間換算）
    game_time: dict[tuple[str, date], datetime] = {}
    for g in shared.schedule:
        game_time[(g.home, g.us_date)] = game_time[(g.away, g.us_date)] = g.start_utc

    def labels(team: str, dates: list[date]) -> list[str]:
        return [tw_label(game_time[(team, d)]) for d in dates if (team, d) in game_time]

    day_time: dict[date, datetime] = {}
    for g in shared.schedule:
        if g.us_date not in day_time or g.start_utc < day_time[g.us_date]:
            day_time[g.us_date] = g.start_utc

    def day_label(d: date | None) -> str | None:
        return tw_label(day_time[d]) if d in day_time else None

    cur_me = {c: cat_value(ctx.current_me, c) for c in CATEGORIES}
    cur_opp = {c: cat_value(ctx.current_opp, c) for c in CATEGORIES}
    matchup = {
        "week": m.week, "opponent": opp.name, "my_team": mine.name,
        "week_range": f"{m.week_start.month}/{m.week_start.day}–{m.week_end.month}/{m.week_end.day}（美東）",
        "current": {c: {"mine": cur_me[c], "opp": cur_opp[c], "leading": compare(c, cur_me[c], cur_opp[c])}
                    for c in CATEGORIES},
        "probs": {c: round(v, 3) for c, v in base["probs"].items()},
        "status": category_status(base["probs"]),
        "summary": _objective_view(base["true"], scoring),
        "games_left": {"mine": sum(base["counts"].values()),
                       "opp": None},
    }
    # 對手剩餘先發場次
    from app.analytics.matchup import counted_games
    vals = {p.key: model.scores(p.proj, punts)["total"] for p in opp.players if p.proj}
    matchup["games_left"]["opp"] = sum(counted_games(opp.players, res["games_by_date"],
                                                     league.settings.roster_slots, vals, today).values())

    # 本週換人計畫（沒限制：每天一位；有限制：哪幾天撿誰丟誰）
    plan = make_plan(ctx, model)
    final_view = {"probs": plan["final_probs"]}
    cat_changes = describe_move(final_view, plan["base_probs"], punts)
    steps = []
    for st in plan["steps"]:
        mv = st["move"]
        steps.append({
            "day": mv.day.isoformat(), "day_label": day_label(mv.day),
            "add": _player_row(mv.add, model, punts), "drop": _player_row(mv.drop, model, punts),
            "strengths": strengths(model, mv.add, punts),
            "add_games": labels(mv.add.team, [d for d in plan["days"] if d >= mv.day and mv.add.team in res["games_by_date"].get(d, set())]),
            "alts": [{"name": a.name, "team_tw": team_name_tw(a.team)} for a in st["alts"]],
            "before": _objective_view(st["before"], scoring), "after": _objective_view(st["after"], scoring),
        })

    # 本週 punt：照計畫做之後還是很難贏的類別，放掉後重新排計畫比比看
    po = punt_options(ctx, model, plan)

    def plan_steps(pl, n=3):
        return [{"day_label": day_label(st["move"].day), "add": st["move"].add.name,
                 "add_team_tw": team_name_tw(st["move"].add.team), "drop": st["move"].drop.name}
                for st in pl["steps"][:n]]

    punt_rows = []
    for r in po["suggested"][:2]:
        ch = describe_move({"probs": r["plan"]["final_probs"]}, plan["final_probs"], frozenset())
        punt_rows.append({
            "punt": r["punt"], "baseline": _objective_view(plan["final"], scoring),
            "after": _objective_view(r["plan"]["final"], scoring),
            "helped": [h for h in ch["helped"] if h["cat"] not in r["punt"]][:4],
            "hurt": [h for h in ch["hurt"] if h["cat"] not in r["punt"]][:3], "steps": plan_steps(r["plan"]),
        })
    punt_info = {"lost": [{"cat": c, "p": round(plan["final_probs"][c], 3)} for c in po["lost"]],
                 "safe": [{"cat": c, "p": round(plan["final_probs"][c], 3)} for c in po["safe"]],
                 "tried": [{"punt": r["punt"], "p_win": round(r["plan"]["final"]["p_win"], 3)} for r in po["tried"]],
                 "plan_p_win": round(plan["final"]["p_win"], 3)}
    return {
        "matchup": matchup,
        "streaming": {"daily": plan["daily"], "move_limit": cfg.get("move_limit"),
                      "steps": steps, "base": _objective_view(plan["base"], scoring),
                      "final": _objective_view(plan["final"], scoring),
                      "helped": cat_changes["helped"], "hurt": cat_changes["hurt"],
                      "slots": [p.name for p in plan["slots"]],
                      "protected": [p.name for p in mine.players if p.key in ctx.protect_keys],
                      "no_free_agents": not league.free_agents,
                      "add_effective": cfg["add_effective"]},
        "weekly_punts": punt_rows, "punt_info": punt_info,
    }


def _questionable(league: LeagueData, adj_q: dict, team_of: dict, base_minutes: dict, names: dict) -> list[dict]:
    """還在每日觀察的主力：如果他不打，哪些自由球員的上場時間會變多。一位主力一組。"""
    groups: dict[str, dict] = {}
    for p in league.free_agents:
        if not p.nba_id or p.nba_id not in adj_q or not p.proj:
            continue
        for n in adj_q[p.nba_id]["notes"]:
            if n.get("type") != "injury" or n["delta"] < 2.5:
                continue
            g = groups.setdefault(n["player"], {"star": n["player"], "beneficiaries": []})
            g["beneficiaries"].append({"name": p.name, "team_tw": team_name_tw(p.team),
                                       "positions": [x for x in p.positions if x not in {"Util", "G", "F"}],
                                       "minutes_now": round(p.proj.minutes, 1), "delta": n["delta"],
                                       "samples": n.get("samples", 0)})
    star_ids = {v: k for k, v in names.items()}
    out = []
    for g in groups.values():
        sid = star_ids.get(g["star"])
        g["team_tw"] = team_name_tw(team_of.get(sid, "")) if sid else ""
        g["star_minutes"] = round(base_minutes.get(sid, 0.0), 1) if sid else None
        g["beneficiaries"].sort(key=lambda b: b["delta"], reverse=True)
        g["beneficiaries"] = g["beneficiaries"][:3]
        out.append(g)
    out.sort(key=lambda g: g["beneficiaries"][0]["delta"], reverse=True)
    return out[:8]

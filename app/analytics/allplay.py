"""全聯盟對戰、各類別對全聯盟勝率、各類別平均與聯盟比較（Fantasy Falcon 原有的三個功能）。"""

from __future__ import annotations

from app.categories import CATEGORIES, compare


def _match_result(mine: dict, theirs: dict, cats: list[str]) -> tuple[float, float]:
    w = sum(compare(c, mine[c], theirs[c]) for c in cats)
    return w, len(cats) - w


def all_play(past_weeks: list[dict], my_key: str, scoring_type: str, cats: list[str] | None = None) -> dict:
    cats = cats or CATEGORIES
    weeks_out = []
    cat_wins = {c: 0.0 for c in cats}
    cat_games = 0
    tot_w = tot_l = tot_t = 0
    for wk in past_weeks:
        teams = wk["teams"]
        if my_key not in teams:
            continue
        mine = teams[my_key]
        w = l = t = 0
        for key, other in teams.items():
            if key == my_key:
                continue
            cw, cl = _match_result(mine, other, cats)
            for c in cats:
                cat_wins[c] += compare(c, mine[c], other[c])
            cat_games += 1
            if scoring_type == "each":
                # 每類各算：把每一類當成一場
                w += sum(1 for c in cats if compare(c, mine[c], other[c]) == 1.0)
                l += sum(1 for c in cats if compare(c, mine[c], other[c]) == 0.0)
                t += sum(1 for c in cats if compare(c, mine[c], other[c]) == 0.5)
            else:
                if cw > cl:
                    w += 1
                elif cl > cw:
                    l += 1
                else:
                    t += 1
        tot_w, tot_l, tot_t = tot_w + w, tot_l + l, tot_t + t
        beat = sum(1 for k, o in teams.items() if k != my_key and
                   _match_result(mine, o, cats)[0] > _match_result(mine, o, cats)[1])
        weeks_out.append({"week": wk["week"], "w": w, "l": l, "t": t, "teams_beaten": beat,
                          "num_opponents": len(teams) - 1})
    strengths = {c: (cat_wins[c] / cat_games if cat_games else None) for c in cats}
    return {"weeks": weeks_out, "total": {"w": tot_w, "l": tot_l, "t": tot_t}, "category_strengths": strengths}


def averages_vs_league(past_weeks: list[dict], my_key: str, cats: list[str] | None = None) -> dict:
    cats = cats or CATEGORIES
    per_team: dict[str, dict[str, list[float]]] = {}
    for wk in past_weeks:
        for key, vals in wk["teams"].items():
            d = per_team.setdefault(key, {c: [] for c in cats})
            for c in cats:
                d[c].append(vals[c])
    avg = {k: {c: (sum(v[c]) / len(v[c]) if v[c] else 0.0) for c in cats} for k, v in per_team.items()}
    if my_key not in avg:
        return {}
    out = {}
    for c in cats:
        league = sum(a[c] for a in avg.values()) / len(avg)
        ordered = sorted(avg, key=lambda k: avg[k][c], reverse=(c != "TO"))
        out[c] = {"mine": avg[my_key][c], "league": league, "rank": ordered.index(my_key) + 1,
                  "num_teams": len(avg)}
    return out

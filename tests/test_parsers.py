"""資料來源解析：用跟真實回應同形狀的小樣本測試。"""

from datetime import date

from app.data.espn import estimate_out_days, parse_injuries, parse_return_date, snapshot_diff
from app.data.names import NameMatcher, normalize_name
from app.data.nba_cdn import parse_boxscore, parse_minutes, parse_schedule
from app.data.teams import normalize_team, team_name_tw
from app.data.yahoo import YahooSource, _flat, _items, cat_values, parse_player, parse_stats


def test_minutes():
    assert abs(parse_minutes("PT34M12.00S") - 34.2) < 1e-6
    assert parse_minutes("PT00M00.00S") == 0
    assert abs(parse_minutes("28:30") - 28.5) < 1e-6


def test_schedule_and_boxscore():
    sched = {"leagueSchedule": {"gameDates": [{"games": [
        {"gameId": "0022600123", "gameStatus": 3, "gameDateEst": "2026-12-18T00:00:00Z",
         "gameDateTimeUTC": "2026-12-19T00:30:00Z", "homeTeam": {"teamTricode": "POR"},
         "awayTeam": {"teamTricode": "GSW"}},
        {"gameId": "0012600001", "gameStatus": 3, "gameDateEst": "2026-10-05T00:00:00Z",
         "gameDateTimeUTC": "2026-10-06T00:30:00Z", "homeTeam": {"teamTricode": "LAL"},
         "awayTeam": {"teamTricode": "BOS"}}]}]}}
    games = parse_schedule(sched)
    assert len(games) == 1 and games[0].us_date == date(2026, 12, 18) and games[0].home == "POR"

    box = {"game": {"gameId": "0022600123", "homeTeam": {"teamTricode": "POR", "players": [
        {"personId": 1, "name": "Test Center", "played": "1", "position": "C",
         "statistics": {"minutes": "PT31M00.00S", "fieldGoalsMade": 7, "fieldGoalsAttempted": 11, "freeThrowsMade": 2,
                        "freeThrowsAttempted": 5, "threePointersMade": 0, "points": 16, "reboundsTotal": 12,
                        "assists": 2, "steals": 1, "blocks": 3, "turnovers": 2}},
        {"personId": 2, "name": "Hurt Guard", "played": "0", "statistics": {"minutes": ""}}]},
        "awayTeam": {"teamTricode": "GSW", "players": []}}}
    rows = parse_boxscore(box, date(2026, 12, 18))
    assert rows[0]["played"] and rows[0]["REB"] == 12 and rows[0]["team"] == "POR"
    assert rows[1]["played"] is False


ESPN_HTML = """
<div><div class="Table__Title"><span>Portland Trail Blazers</span></div>
<table><thead><tr><th>NAME</th></tr></thead><tbody>
<tr><td><a>Test Center</a></td><td>C</td><td>Jan 5</td><td>Out</td><td>Dec 18: Test Center (knee) is out at least two weeks.</td></tr>
<tr><td><a>Other Guy</a></td><td>G</td><td>Dec 21</td><td>Day-To-Day</td><td>Questionable.</td></tr>
</tbody></table></div>
"""


def test_espn():
    rows = parse_injuries(ESPN_HTML, date(2026, 12, 20))
    assert rows[0]["team"] == "POR" and rows[0]["status"] == "Out"
    assert rows[0]["return_date"] == date(2027, 1, 5)
    assert parse_return_date("Dec 21", date(2026, 12, 20)) == date(2026, 12, 21)
    assert estimate_out_days(rows[0]["comment"]) == 14
    assert estimate_out_days("out for the remainder of the season") == 365
    ev = snapshot_diff(rows[1:], rows)
    assert ev[0]["name"] == "Test Center"


def test_names_and_teams():
    assert normalize_name("Nikola Jokić") == "nikola jokic"
    assert normalize_name("Jaren Jackson Jr.") == "jaren jackson"
    assert normalize_name("D'Angelo Russell") == "dangelo russell"
    m = NameMatcher()
    m.add("1", "Luka Dončić", "LAL")
    assert m.match("Luka Doncic", "LAL") == "1"
    assert normalize_team("GS") == "GSW" and normalize_team("pho") == "PHX"
    assert team_name_tw("POR") == "拓荒者" and team_name_tw("TOR") == "暴龍" and team_name_tw("WAS") == "巫師"


# ---------- Yahoo（依官方 JSON 的形狀組成的小樣本） ----------

def _yplayer(key, name, abbr, pos, status="", sel="BN"):
    return {"player": [[{"player_key": key}, {"player_id": key.split(".")[-1]},
                        {"name": {"full": name, "first": name.split()[0], "last": name.split()[-1]}},
                        {"status": status} if status else [], {"editorial_team_abbr": abbr},
                        {"display_position": ",".join(pos)},
                        {"eligible_positions": [{"position": p} for p in pos + ["Util"]]}],
                       {"selected_position": [{"coverage_type": "date"}, {"position": sel}]}]}


def _stats(fgm, fga, ftm, fta, tpm, pts, reb, ast, st, blk, to):
    vals = {"9004003": f"{fgm}/{fga}", "5": f"{fgm / fga:.3f}", "9007006": f"{ftm}/{fta}",
            "8": f"{ftm / fta:.3f}", "10": tpm, "12": pts, "15": reb, "16": ast, "17": st, "18": blk, "19": to}
    return {"team_stats": {"coverage_type": "week", "stats": [{"stat": {"stat_id": k, "value": str(v)}}
                                                               for k, v in vals.items()]}}


class FakeClient:
    def __init__(self):
        self.token = {}

    def get(self, path):
        lk = "466.l.1234"
        if path.startswith("users;use_login=1"):
            return {"users": {"0": {"user": [[{"guid": "G1"}], {"games": {"0": {"game": [
                {"game_key": "466", "code": "nba"},
                {"leagues": {"0": {"league": [{"league_key": lk, "name": "最後的救贖", "num_teams": 14,
                                               "scoring_type": "head", "season": "2026"}]}, "count": 1}}]},
                "count": 1}}]}, "count": 1}}
        if path.endswith("/settings"):
            return {"league": [{"league_key": lk, "name": "最後的救贖", "num_teams": 14, "scoring_type": "headone",
                                "current_week": 2},
                               {"settings": [{"roster_positions": [
                                   {"roster_position": {"position": "PG", "count": 1}},
                                   {"roster_position": {"position": "C", "count": 2}},
                                   {"roster_position": {"position": "Util", "count": 2}},
                                   {"roster_position": {"position": "BN", "count": 3}}],
                                   "stat_categories": {"stats": [
                                       {"stat": {"stat_id": 9004003, "display_name": "FGM/FGA", "is_only_display_stat": "1"}},
                                       {"stat": {"stat_id": 5, "display_name": "FG%"}},
                                       {"stat": {"stat_id": 18, "display_name": "BLK"}}]}}]}]}
        if path.endswith("/teams/roster"):
            return {"league": [{"league_key": lk}, {"teams": {"0": {"team": [
                [{"team_key": f"{lk}.t.1"}, {"name": "蹦挖老闆"}, {"is_owned_by_current_login": 1}],
                {"roster": {"coverage_type": "date", "0": {"players": {
                    "0": _yplayer("466.p.1", "Test Center", "Por", ["C"]),
                    "1": _yplayer("466.p.2", "Hurt Guard", "GS", ["PG", "SG"], "INJ", "IL"), "count": 2}}}}]},
                "1": {"team": [[{"team_key": f"{lk}.t.2"}, {"name": "對手"}],
                               {"roster": {"0": {"players": {"count": 0}}}}]}, "count": 2}}]}
        if "scoreboard" in path:
            wk = int(path.split("week=")[1])
            return {"league": [{"league_key": lk}, {"scoreboard": {"week": wk, "0": {"matchups": {"0": {"matchup": {
                "week": str(wk), "week_start": "2026-10-27", "week_end": "2026-11-02", "status": "midevent",
                "0": {"teams": {"0": {"team": [[{"team_key": f"{lk}.t.1"}, {"name": "蹦挖老闆"}],
                                               _stats(40, 90, 10, 14, 9, 99, 50, 20, 7, 9, 12)]},
                                "1": {"team": [[{"team_key": f"{lk}.t.2"}, {"name": "對手"}],
                                               _stats(35, 80, 12, 15, 11, 93, 41, 25, 6, 3, 15)]},
                                "count": 2}}}}, "count": 1}}}}]}
        if "players;status=FA" in path:
            start = int(path.split("start=")[1].split(";")[0])
            players = {"count": 0} if start else {"0": _yplayer("466.p.9", "Free Agent", "NY", ["PF", "C"]),
                                                  "count": 1}
            return {"league": [{"league_key": lk}, {"players": players}]}
        raise AssertionError(path)


def test_yahoo_shapes():
    assert _items({"0": {"x": 1}, "1": {"x": 2}, "count": 2}, "x") == [1, 2]
    assert _flat([{"a": 1}, [{"b": 2}], []]) == {"a": 1, "b": 2}
    p = parse_player(_yplayer("466.p.2", "Hurt Guard", "GS", ["PG", "SG"], "INJ", "IL")["player"])
    assert p.team == "GSW" and p.status == "INJ" and p.selected_position == "IL" and "PG" in p.positions
    raw = parse_stats(_stats(40, 90, 10, 14, 9, 99, 50, 20, 7, 9, 12)["team_stats"]["stats"])
    assert raw["FGM"] == 40 and raw["FGA"] == 90 and raw["BLK"] == 9
    assert abs(cat_values(raw)["FG%"] - 40 / 90) < 1e-9


def test_yahoo_source():
    src = YahooSource(FakeClient())
    lgs = src.leagues()
    assert lgs[0]["name"] == "最後的救贖" and lgs[0]["num_teams"] == 14
    st = src.settings("466.l.1234")
    assert st.scoring_type == "most" and st.roster_slots.count("C") == 2 and st.categories == ["FG%", "BLK"]
    data, new_cache = src.league_data("466.l.1234")
    assert data.my_team().name == "蹦挖老闆"
    assert data.matchup.current[data.matchup.my_team_key]["FGA"] == 90
    assert 1 in new_cache and data.past_weeks[0]["teams"]["466.l.1234.t.2"]["BLK"] == 3
    assert data.free_agents[0].name == "Free Agent"

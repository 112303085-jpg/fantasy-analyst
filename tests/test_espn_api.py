"""ESPN API 解析：樣本形狀照實際回應（2026-12 用瀏覽器確認過）。"""

from datetime import date, datetime, timezone

from app.data import espn_api
from app.data.espn_api import parse_injuries, parse_scoreboard, parse_summary
from app.models import Game

SCOREBOARD = {"events": [
    {"id": "401910133", "date": "2026-12-19T00:00Z", "season": {"slug": "regular-season", "type": 2, "year": 2027},
     "status": {"type": {"state": "post", "completed": True}},
     "competitions": [{"competitors": [{"homeAway": "home", "team": {"abbreviation": "CHA"}},
                                       {"homeAway": "away", "team": {"abbreviation": "OKC"}}]}]},
    {"id": "401910999", "date": "2026-12-19T03:00Z", "season": {"type": 2},
     "status": {"type": {"state": "pre", "completed": False}},
     "competitions": [{"competitors": [{"homeAway": "home", "team": {"abbreviation": "GS"}},
                                       {"homeAway": "away", "team": {"abbreviation": "UTAH"}}]}]},
    {"id": "1", "date": "2026-10-05T00:00Z", "season": {"type": 1}, "status": {"type": {"state": "post"}},
     "competitions": [{"competitors": []}]},
]}

SUMMARY = {"boxscore": {"players": [{"team": {"abbreviation": "OKC"}, "statistics": [{
    "names": ["MIN", "PTS", "FG", "3PT", "FT", "REB", "AST", "TO", "STL", "BLK", "OREB", "DREB", "PF", "+/-"],
    "athletes": [
        {"athlete": {"id": "4222252", "displayName": "Isaiah Hartenstein", "position": {"abbreviation": "C"}},
         "starter": True, "didNotPlay": False,
         "stats": ["30", "11", "5-6", "1-2", "0-0", "5", "4", "1", "1", "0", "2", "3", "3", "-1"]},
        {"athlete": {"id": "3", "displayName": "Alex Caruso"}, "didNotPlay": True, "reason": "LEFT ANKLE SPRAIN",
         "stats": []}]}]}]}}

INJURIES = {"injuries": [{"displayName": "Atlanta Hawks", "injuries": [
    {"status": "Out", "shortComment": "re-evaluated in 10-14 days", "athlete": {"displayName": "Aaron Wiggins",
     "team": {"abbreviation": "ATL"}}, "details": {"returnDate": "2027-01-10", "fantasyStatus": {"abbreviation": "OUT"}}},
    {"status": "Day-To-Day", "athlete": {"displayName": "Someone Else"}, "details": {}}]}]}


def test_scoreboard():
    games = parse_scoreboard(SCOREBOARD, date(2026, 12, 18))
    assert [g.game_id for g in games] == ["401910133", "401910999"]
    assert games[0].status == 3 and games[0].home == "CHA" and games[0].us_date == date(2026, 12, 18)
    assert games[1].home == "GSW" and games[1].away == "UTA" and games[1].status == 1
    assert games[0].start_utc == datetime(2026, 12, 19, tzinfo=timezone.utc)


def test_summary():
    g = Game("401910133", date(2026, 12, 18), datetime(2026, 12, 19, tzinfo=timezone.utc), "CHA", "OKC", 3)
    rows = parse_summary(SUMMARY, g)
    a, b = rows
    assert a["nba_id"] == "E4222252" and a["played"] and a["min"] == 30
    assert (a["FGM"], a["FGA"], a["3PTM"], a["REB"], a["ST"], a["TO"], a["PTS"]) == (5, 6, 1, 5, 1, 1, 11)
    assert b["played"] is False and b["min"] == 0


def test_injuries():
    inj = parse_injuries(INJURIES)
    assert inj[0]["return_date"] == date(2027, 1, 10) and inj[0]["team"] == "ATL" and inj[0]["status"] == "Out"
    assert inj[1]["team"] == "ATL" and inj[1]["return_date"] is None


def test_daily_job_with_espn(tmp_path, monkeypatch):
    from app.config import settings
    from app.data import espn_api, store
    import jobs.daily_shared as job
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path}/d.db")
    store.reset_engine()
    calls = {"sb": 0}

    def sb(client, d):
        calls["sb"] += 1
        return parse_scoreboard(SCOREBOARD, d) if d == date(2026, 12, 18) else []

    monkeypatch.setattr(espn_api, "fetch_scoreboard", sb)
    monkeypatch.setattr(espn_api, "fetch_summary", lambda c, g: parse_summary(SUMMARY, g))
    monkeypatch.setattr(espn_api, "fetch_injuries", lambda c: parse_injuries(INJURIES))
    monkeypatch.setattr(espn_api, "fetch_ownership", lambda c, t: {"jaren jackson jr": 63.1})
    monkeypatch.setattr(job.time, "sleep", lambda s: None)
    assert job.main() == 0
    assert {g.game_id for g in store.load_schedule()} == {"401910133", "401910999"}
    logs = store.load_game_logs()
    assert len(logs) == 2 and logs[0]["nba_id"].startswith("E")
    assert store.get_blob("injuries")[0]["list"][0]["name"] == "Aaron Wiggins"
    first = calls["sb"]
    job.main()                    # 第二次只會重抓最近幾天和未來的賽程
    assert calls["sb"] - first < first


def test_parse_ownership():
    from app.data.names import normalize_name
    data = [{"fullName": "Jaren Jackson Jr.", "ownership": {"percentOwned": 63.14}},
            {"fullName": "Jusuf Nurkić", "ownership": {"percentOwned": 12.0}},
            {"fullName": "No Data"}]
    own = espn_api.parse_ownership(data)
    assert own[normalize_name("Jaren Jackson Jr.")] == 63.1
    assert own[normalize_name("Jusuf Nurkic")] == 12.0      # 去掉重音也對得上
    assert espn_api.espn_season(__import__("datetime").date(2026, 12, 20)) == 2027

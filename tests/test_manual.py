"""貼上名單模式與個人模式（Colab）。"""

from datetime import date, datetime, timezone

from fastapi.testclient import TestClient

from app.config import settings
from app.data import store
from app.data.demo import DemoWorld
from app.data.manual import ManualSource, PlayerIndex


def _logs():
    base = {"FGM": 5, "FGA": 10, "FTM": 2, "FTA": 3, "3PTM": 1, "PTS": 13, "REB": 5, "AST": 3, "ST": 1, "BLK": 1,
            "TO": 2, "played": True, "min": 30}
    return [
        {**base, "nba_id": "1", "name": "Nikola Jokić", "team": "DEN", "game_id": "g1", "us_date": date(2026, 12, 15), "position": "C"},
        {**base, "nba_id": "2", "name": "Jalen Williams", "team": "OKC", "game_id": "g2", "us_date": date(2026, 12, 15), "position": "SF"},
        {**base, "nba_id": "3", "name": "Jaylin Williams", "team": "OKC", "game_id": "g2", "us_date": date(2026, 12, 15), "position": "PF"},
        {**base, "nba_id": "4", "name": "Jaren Jackson Jr.", "team": "MEM", "game_id": "g3", "us_date": date(2026, 12, 16), "position": "PF"},
    ]


def test_extract_full_and_short_names():
    idx = PlayerIndex(_logs())
    text = """Starters
    PG  Nikola Jokic  Den - C   INJ
    SF  Ja. Williams OKC - SF
    Jaren Jackson Jr. Mem - PF,C
    N. Jokić"""   # 重複出現的球員只算一次
    found = idx.extract(text)
    assert [p for p, _ in found] == ["1", "4"]
    assert found[0][1] == "INJ"
    # 縮寫：J. Williams 有兩位同隊，無法判斷 → 不收；J. Jackson 只有一位 → 收
    assert [p for p, _ in idx.extract("J. Williams OKC\nJ. Jackson Mem")] == ["4"]


YAHOO_COPY = """PG
\t
Nikola JokićNew Player Note
DEN - C
7:00 pm @ ATL
\t
@ATL
SF
\t
Jalen WilliamsPlayer Note
OKC - SF
C
\t
Jaren Jackson Jr.Video ForecastPlayer Note
MEM - PF,C
\tINJ
"""


def test_extract_yahoo_copied_page():
    found = PlayerIndex(_logs()).extract(YAHOO_COPY)
    assert [p for p, _ in found] == ["1", "2", "4"]
    assert found[2][1] == "INJ"


def test_yahoo_positions_and_team():
    idx = PlayerIndex(_logs())
    idx.extract(YAHOO_COPY)
    assert idx.positions_of("4") == ["PF", "F", "Util", "C"]     # 照 Yahoo 寫的 PF,C
    assert idx.positions_of("2") == ["SF", "F", "Util"]
    assert idx.yahoo_team["4"] == "MEM"


def test_manual_league_data():
    src = ManualSource({"my_text": "Nikola Jokić Den", "opp_text": "Jaren Jackson Jr. Mem", "week_start": "2026-12-14"},
                       _logs(), [], date(2026, 12, 17))
    data, _ = src.league_data()
    assert data.my_team().players[0].name == "Nikola Jokić"
    assert data.matchup.current["manual.t.1"]["REB"] == 5
    assert data.free_agents == []          # 沒貼自由球員頁就不推薦
    src2 = ManualSource({"my_text": "Nikola Jokić Den", "fa_text": "Jalen Williams OKC\nNikola Jokic DEN\nJaren Jackson Jr. Mem Q"},
                        _logs(), [], date(2026, 12, 17))
    d2, _ = src2.league_data()
    assert [(p.name, p.status) for p in d2.free_agents] == [("Jalen Williams", ""), ("Jaren Jackson Jr.", "GTD")]


def test_local_mode_api(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path}/t.db")
    monkeypatch.setattr(settings, "local_mode", True)
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    store.reset_engine()
    import app.main as main
    main._shared_cache.update(at=0.0, data=None)
    now = datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc)
    w = DemoWorld(date(2026, 12, 15))
    store.save_schedule(w.games)
    store.save_game_logs(w.logs)
    c = TestClient(main.app)
    me = c.get("/api/me").json()
    assert me["local"] and not me["yahoo_connected"]
    lg = c.get("/api/leagues").json()
    assert lg["leagues"][-1]["league_key"] == "manual"
    teams = sorted({p["team"] for p in w.players})
    mine = "\n".join(p["name"] + " " + p["team"] for p in w.players if p["team"] == teams[0])
    opp = "\n".join(p["name"] + " " + p["team"] for p in w.players if p["team"] == teams[1])
    r = c.post("/api/manual", json={"my_text": mine, "opp_text": opp}).json()
    assert len(r["found"]["my_text"]) == 13 and len(r["found"]["opp_text"]) == 13
    res = c.get("/api/league/manual?refresh=1").json()
    assert res["league"]["manual"] and len(res["overview"]["players"]) == 13
    assert "matchup" in res and res["streaming"]["no_free_agents"] is True and res["streaming"]["steps"] == []
    page = c.get("/auth/login").text
    assert "Client ID" in page or "授權碼" in page

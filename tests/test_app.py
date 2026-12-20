"""網站 API：示範模式從登入到推薦、設定、持續登入保護。"""

import os

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_fantasy.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.data import store  # noqa: E402
from app.main import app  # noqa: E402


def test_demo_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(store.settings, "database_url", f"sqlite:///{tmp_path}/t.db")
    store.reset_engine()
    c = TestClient(app)
    assert c.get("/api/me").json()["logged_in"] is False
    assert c.get("/api/leagues").status_code == 401

    c.get("/auth/demo", follow_redirects=False)
    me = c.get("/api/me").json()
    assert me["logged_in"] and me["demo"]

    leagues = c.get("/api/leagues").json()["leagues"]
    key = leagues[0]["league_key"]
    r = c.get(f"/api/league/{key}").json()
    assert r["overview"]["players"] and "matchup" in r and r["generated_at"]

    s = c.post(f"/api/settings/{key}", json={"punts": ["AST", "FT%", "XX"], "recent_weight": 1.5,
                                              "add_effective": "next"}).json()
    assert s["punts"] == ["AST", "FT%"] and s["recent_weight"] == 1.0 and s["add_effective"] == "next"
    r2 = c.get(f"/api/league/{key}?refresh=1").json()
    assert r2["settings"]["punts"] == ["AST", "FT%"]

    # 沒有換人限制 → 每天一位 streamer，每一步都在不同天
    st = r2["streaming"]
    assert st["daily"] is True and st["move_limit"] is None
    days = [x["day"] for x in st["steps"]]
    assert len(days) == len(set(days))
    if len(st["steps"]) > 1:      # 之後每天換掉的是前一天撿來的人
        assert st["steps"][1]["drop"]["name"] == st["steps"][0]["add"]["name"]
    # 有換人限制 → 最多 2 步，依日期排序
    c.post(f"/api/settings/{key}", json={"move_limit": 2})
    st3 = c.get(f"/api/league/{key}?refresh=1").json()["streaming"]
    assert st3["daily"] is False and st3["move_limit"] == 2 and len(st3["steps"]) <= 2
    assert [x["day"] for x in st3["steps"]] == sorted(x["day"] for x in st3["steps"])
    assert st3["final"]["p_win"] >= st3["base"]["p_win"] - 0.02

    assert c.post("/api/persistent", json={"enabled": True}).status_code == 400   # 示範模式不行
    assert c.get("/api/status").status_code == 200


def test_encryption_roundtrip():
    tok = store.encrypt("refresh-abc")
    assert tok != "refresh-abc" and store.decrypt(tok) == "refresh-abc"

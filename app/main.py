"""Fantasy Analyst 網站後端。"""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import InvalidToken
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.data import store
from app.data.demo import DemoSource, demo_world
from app.data.yahoo import YahooClient, YahooOAuth, YahooSource
from app.models import SharedData
from app.service import DEFAULT_SETTINGS, analyze, us_today
from app.categories import CATEGORIES

STATIC = Path(__file__).parent / "static"
COOKIE = "fa_session"
app = FastAPI(title="Fantasy Analyst")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


# ---------- 登入狀態（加密 cookie） ----------

def _oauth() -> YahooOAuth:
    return YahooOAuth(settings.yahoo_client_id, settings.yahoo_client_secret, settings.redirect_uri)


def _read_session(request: Request) -> dict | None:
    raw = request.cookies.get(COOKIE)
    if not raw:
        return None
    try:
        return json.loads(store.decrypt(raw))
    except (InvalidToken, ValueError):
        return None


def _write_session(resp, sess: dict) -> None:
    resp.set_cookie(COOKIE, store.encrypt(json.dumps(sess)), httponly=True, samesite="lax",
                    secure=settings.base_url.startswith("https"), max_age=60 * 60 * 24 * 30)


def _require(request: Request) -> dict:
    sess = _read_session(request)
    if not sess:
        raise HTTPException(401, "請先登入")
    return sess


def _source(sess: dict):
    if sess.get("demo"):
        return DemoSource(demo_world(us_today(datetime.now(timezone.utc))))
    client = YahooClient(_oauth(), sess["token"])
    return YahooSource(client)


# ---------- 共用資料（每個程序快取 10 分鐘） ----------

_shared_cache: dict = {"at": 0.0, "data": None}


def load_shared(sess: dict) -> SharedData:
    if sess.get("demo"):
        return demo_world(us_today(datetime.now(timezone.utc))).shared()
    if _shared_cache["data"] is not None and time.time() - _shared_cache["at"] < 600:
        return _shared_cache["data"]
    inj, _ = store.get_blob("injuries", {"list": [], "changed_at": None})
    meta, _ = store.get_blob("shared_meta", {})
    changed = inj.get("changed_at")
    data = SharedData(
        schedule=store.load_schedule(), game_logs=store.load_game_logs(), injuries=inj.get("list", []),
        updated_at=datetime.fromisoformat(meta["updated_at"]) if meta.get("updated_at") else None,
        injury_changed_at=datetime.fromisoformat(changed) if changed else None)
    _shared_cache.update(at=time.time(), data=data)
    return data


# ---------- 頁面與登入 ----------

@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/auth/login")
def login():
    if not settings.yahoo_ready:
        return RedirectResponse("/auth/demo")
    state = secrets.token_urlsafe(16)
    resp = RedirectResponse(_oauth().authorize_url(state))
    resp.set_cookie("fa_state", state, httponly=True, samesite="lax", max_age=600)
    return resp


@app.get("/auth/callback")
def callback(request: Request, code: str = "", state: str = ""):
    if not code or state != request.cookies.get("fa_state"):
        raise HTTPException(400, "登入驗證失敗，請重新登入")
    tok = _oauth().exchange(code)
    guid = tok.get("xoauth_yahoo_guid") or secrets.token_hex(8)
    if store.is_persistent(guid):
        store.update_refresh_token(guid, tok["refresh_token"])
    resp = RedirectResponse("/")
    _write_session(resp, {"guid": guid, "token": tok})
    resp.delete_cookie("fa_state")
    return resp


@app.get("/auth/demo")
def demo_login():
    resp = RedirectResponse("/")
    _write_session(resp, {"guid": "demo", "demo": True})
    return resp


@app.post("/auth/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


# ---------- API ----------

@app.get("/api/me")
def me(request: Request):
    sess = _read_session(request)
    return {"logged_in": bool(sess), "demo": bool(sess and sess.get("demo")),
            "persistent": bool(sess and not sess.get("demo") and store.is_persistent(sess["guid"])),
            "yahoo_ready": settings.yahoo_ready}


@app.get("/api/leagues")
def leagues(request: Request):
    sess = _require(request)
    return {"leagues": _source(sess).leagues()}


def _user_settings(sess: dict, league_key: str) -> dict:
    return {**DEFAULT_SETTINGS, **store.get_settings(sess["guid"], league_key)}


@app.get("/api/settings/{league_key}")
def get_settings(request: Request, league_key: str):
    sess = _require(request)
    return _user_settings(sess, league_key)


@app.post("/api/settings/{league_key}")
def save_settings(request: Request, league_key: str, body: dict = Body(...)):
    sess = _require(request)
    cur = _user_settings(sess, league_key)
    if "scoring_type" in body and body["scoring_type"] in (None, "each", "most"):
        cur["scoring_type"] = body["scoring_type"]
    if body.get("add_effective") in ("same", "next"):
        cur["add_effective"] = body["add_effective"]
    if "punts" in body:
        cur["punts"] = [c for c in body["punts"] if c in CATEGORIES][:8]
    if "recent_weight" in body:
        cur["recent_weight"] = min(1.0, max(0.0, float(body["recent_weight"])))
    if "core_keys" in body:
        cur["core_keys"] = [str(k) for k in body["core_keys"]][:20]
    store.save_settings(sess["guid"], league_key, cur)
    return cur


@app.post("/api/persistent")
def persistent(request: Request, body: dict = Body(...)):
    sess = _require(request)
    if sess.get("demo"):
        raise HTTPException(400, "示範模式不能開啟持續登入")
    store.set_persistent(sess["guid"], sess["token"]["refresh_token"] if body.get("enabled") else None)
    return {"persistent": store.is_persistent(sess["guid"])}


@app.get("/api/league/{league_key}")
def league(request: Request, league_key: str, refresh: int = 0):
    sess = _require(request)
    guid = sess["guid"]
    shared = load_shared(sess)

    if not refresh and not sess.get("demo") and store.is_persistent(guid):
        saved = store.load_recommendation(guid, league_key)
        if saved:
            saved["source"] = "precomputed"
            saved["stale"] = _is_stale(saved, shared)
            return saved

    src = _source(sess)
    cache_key = f"past:{guid}:{league_key}"
    cached, _ = store.get_blob(cache_key, {})
    past_cache = {int(k): v for k, v in (cached or {}).items()}
    data, new_cache = src.league_data(league_key, past_cache)
    if new_cache and not sess.get("demo"):
        store.put_blob(cache_key, {**{str(k): v for k, v in past_cache.items()},
                                   **{str(k): v for k, v in new_cache.items()}})
    result = analyze(data, shared, _user_settings(sess, league_key))
    result["source"] = "live"
    result["stale"] = False
    if not sess.get("demo") and store.is_persistent(guid):
        store.save_recommendation(guid, league_key, result)
    resp = JSONResponse(json.loads(json.dumps(result, default=str)))
    if isinstance(src, YahooSource) and src.c.token is not sess.get("token"):
        _write_session(resp, {**sess, "token": src.c.token})      # 換過的新 token 寫回 cookie
        if store.is_persistent(guid):
            store.update_refresh_token(guid, src.c.token["refresh_token"])
    return resp


@app.get("/api/status")
def status(request: Request):
    """前端每 5 分鐘問一次：傷病資料有沒有在推薦算完之後更新。"""
    sess = _require(request)
    shared = load_shared(sess)
    return {"injury_changed_at_iso": shared.injury_changed_at.isoformat() if shared.injury_changed_at else None,
            "data_updated_at_iso": shared.updated_at.isoformat() if shared.updated_at else None}


def _is_stale(saved: dict, shared: SharedData) -> bool:
    """推薦算完之後，傷病狀態又有變化。"""
    if not shared.injury_changed_at or not saved.get("generated_at_iso"):
        return False
    return shared.injury_changed_at > datetime.fromisoformat(saved["generated_at_iso"])

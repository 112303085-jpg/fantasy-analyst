"""Fantasy Analyst 網站後端。"""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import InvalidToken
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.data import store
from app.data.demo import DemoSource, demo_world
from app.data.manual import DEFAULT_INPUT, MANUAL_KEY, ManualSource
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


def _load_token() -> dict | None:
    try:
        with open(settings.token_file, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save_token(tok: dict | None) -> None:
    if tok is None:
        Path(settings.token_file).unlink(missing_ok=True)
        return
    Path(settings.token_file).parent.mkdir(parents=True, exist_ok=True)
    with open(settings.token_file, "w", encoding="utf-8") as f:
        json.dump(tok, f)


def _read_session(request: Request) -> dict | None:
    raw = request.cookies.get(COOKIE)
    sess = None
    if raw:
        try:
            sess = json.loads(store.decrypt(raw))
        except (InvalidToken, ValueError):
            sess = None
    if settings.local_mode and not (sess and sess.get("demo")):
        # 個人模式：只有一位使用者，Yahoo 授權存在 Drive／本機的檔案裡
        return {"guid": "local", "local": True, "token": _load_token()}
    return sess


def _write_session(resp, sess: dict) -> None:
    resp.set_cookie(COOKIE, store.encrypt(json.dumps(sess)), httponly=True, samesite="lax",
                    secure=settings.base_url.startswith("https"), max_age=60 * 60 * 24 * 30)


def _require(request: Request) -> dict:
    sess = _read_session(request)
    if not sess:
        raise HTTPException(401, "請先登入")
    return sess


def _manual_source(sess: dict) -> ManualSource:
    shared = load_shared(sess)
    inputs = store.get_settings(sess["guid"], MANUAL_KEY).get("manual", {})
    return ManualSource(inputs, shared.game_logs, shared.injuries, us_today(datetime.now(timezone.utc)))


def _source(sess: dict, league_key: str | None = None):
    if sess.get("demo"):
        return DemoSource(demo_world(us_today(datetime.now(timezone.utc))))
    if sess.get("local") and (league_key == MANUAL_KEY or not sess.get("token")):
        return _manual_source(sess)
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
        injury_changed_at=datetime.fromisoformat(changed) if changed else None,
        ownership=store.get_blob("ownership", {})[0] or {})
    _shared_cache.update(at=time.time(), data=data)
    return data


# ---------- 頁面與登入 ----------

@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


LOGIN_PAGE = """<!DOCTYPE html><html lang="zh-Hant-TW"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Yahoo 登入｜Fantasy Analyst</title>
<link rel="stylesheet" href="/static/style.css"></head><body><main><div class="card" style="max-width:620px;margin:40px auto">
<h2>用 Yahoo 帳號登入</h2>{body}</div></main></body></html>"""


@app.get("/auth/login")
def login():
    if settings.local_mode:
        if not settings.yahoo_ready:
            return HTMLResponse(LOGIN_PAGE.format(body=
                "<p class='sub'>還沒設定 Yahoo 的 Client ID 和 Client Secret。請在 Colab 左側的「鑰匙」圖示（Secrets）"
                "新增 YAHOO_CLIENT_ID 和 YAHOO_CLIENT_SECRET，再重新執行筆記本。</p><a class='btn' href='/'>回首頁</a>"))
        url = _oauth().authorize_url(secrets.token_urlsafe(8))
        return HTMLResponse(LOGIN_PAGE.format(body=f"""
<p class='sub'>1. 按下面的按鈕，在新分頁登入 Yahoo 並按「同意」。</p>
<p><a class='btn primary' href='{url}' target='_blank' rel='noopener'>前往 Yahoo 授權</a></p>
<p class='sub'>2. 按「同意」之後，Yahoo 會顯示一組授權碼；或是跳到一個打不開的 localhost 網頁，
這時把<b>網址列整串網址</b>複製下來（裡面有 code=…）。貼在下面就好，兩種都可以。</p>
<form method='post' action='/auth/code'><input name='code' required placeholder='貼上授權碼或整串網址'
 style='width:100%;padding:8px;border:1px solid var(--line);border-radius:8px'>
<p><button class='btn primary' type='submit'>完成登入</button> <a class='btn ghost' href='/'>取消</a></p></form>"""))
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


@app.post("/auth/code")
async def auth_code(request: Request):
    """個人模式：用 Yahoo 顯示的授權碼換 token，存進檔案。"""
    form = await request.form()
    code = str(form.get("code", "")).strip()
    if "code=" in code:      # 貼的是整串網址：從網址裡取出 code
        from urllib.parse import parse_qs, urlparse
        code = (parse_qs(urlparse(code).query).get("code") or [""])[0]
    if not code:
        raise HTTPException(400, "請貼上授權碼")
    try:
        tok = _oauth().exchange(code)
    except Exception as e:  # noqa: BLE001
        return HTMLResponse(LOGIN_PAGE.format(body=f"<p class='error'>換取授權失敗：{type(e).__name__}。"
                                                   "授權碼只能用一次、幾分鐘內有效，請重新取得一組。</p>"
                                                   "<a class='btn' href='/auth/login'>重新登入</a>"), status_code=400)
    _save_token(tok)
    return RedirectResponse("/", status_code=303)


@app.get("/auth/demo")
def demo_login():
    resp = RedirectResponse("/")
    _write_session(resp, {"guid": "demo", "demo": True})
    return resp


@app.post("/auth/logout")
def logout():
    if settings.local_mode:
        _save_token(None)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


# ---------- API ----------

@app.get("/api/me")
def me(request: Request):
    sess = _read_session(request)
    local = bool(sess and sess.get("local"))
    return {"logged_in": bool(sess), "demo": bool(sess and sess.get("demo")), "local": local,
            "yahoo_connected": bool(sess and sess.get("token")),
            "persistent": bool(sess and not sess.get("demo") and not local and store.is_persistent(sess["guid"])),
            "yahoo_ready": settings.yahoo_ready}


@app.get("/api/leagues")
def leagues(request: Request):
    sess = _require(request)
    if not sess.get("local"):
        return {"leagues": _source(sess).leagues()}
    out, err = [], None
    if sess.get("token"):
        try:
            src = _source(sess)
            out = src.leagues()
            if src.c.token is not sess["token"]:
                _save_token(src.c.token)
        except Exception as e:  # noqa: BLE001
            code = getattr(getattr(e, "response", None), "status_code", None)
            err = ("Yahoo 還沒開通 Fantasy Sports API 權限（審核中），先用「貼上名單」。" if code in (401, 403)
                   else f"讀取 Yahoo 聯盟失敗（{code or type(e).__name__}），先用「貼上名單」。")
    return {"leagues": out + _manual_source(sess).leagues(), "yahoo_error": err}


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
    if "move_limit" in body:
        v = body["move_limit"]
        cur["move_limit"] = None if v in (None, "", 0, "0") else max(1, min(30, int(v)))
    if "protect_own" in body:
        cur["protect_own"] = max(0, min(100, int(body["protect_own"])))
    if "stream_slots" in body:
        cur["stream_slots"] = max(1, min(8, int(body["stream_slots"] or 3)))
    if "stream_day" in body:
        v = body["stream_day"]
        cur["stream_day"] = v if (isinstance(v, str) and len(v) == 10) else None
    if "protect_pct" in body:
        cur["protect_pct"] = max(0, min(100, int(body["protect_pct"])))
    if "core_keys" in body:
        cur["core_keys"] = [str(k) for k in body["core_keys"]][:20]
    store.save_settings(sess["guid"], league_key, cur)
    return cur


@app.post("/api/persistent")
def persistent(request: Request, body: dict = Body(...)):
    sess = _require(request)
    if sess.get("demo") or sess.get("local"):
        raise HTTPException(400, "示範模式和個人模式不能開啟持續登入")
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

    src = _source(sess, league_key)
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
        if sess.get("local"):
            _save_token(src.c.token)
        else:
            _write_session(resp, {**sess, "token": src.c.token})      # 換過的新 token 寫回 cookie
        if not sess.get("local") and store.is_persistent(guid):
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


@app.get("/api/manual")
def get_manual(request: Request):
    sess = _require(request)
    return {**DEFAULT_INPUT, **store.get_settings(sess["guid"], MANUAL_KEY).get("manual", {})}


@app.post("/api/manual")
def save_manual(request: Request, body: dict = Body(...)):
    """貼上名單模式的輸入：兩隊名單、自由球員、計分方式、先發格子、週開始日。"""
    sess = _require(request)
    cur = store.get_settings(sess["guid"], MANUAL_KEY)
    manual = {**DEFAULT_INPUT, **cur.get("manual", {})}
    for k in ("my_name", "opp_name", "my_text", "opp_text", "fa_text", "roster_slots", "week_start", "league_url"):
        if k in body:
            manual[k] = str(body[k])[:20000]
    if body.get("scoring_type") in ("each", "most"):
        manual["scoring_type"] = body["scoring_type"]
    if "num_teams" in body:
        manual["num_teams"] = max(2, min(20, int(body["num_teams"])))
    cur["manual"] = manual
    store.save_settings(sess["guid"], MANUAL_KEY, cur)
    src = _manual_source(sess)
    found = {k: [src.index.latest[p]["name"] for p, _ in src.index.extract(manual[k])]
             for k in ("my_text", "opp_text", "fa_text")}
    return {"manual": manual, "found": found}

"""資料庫：共用資料、使用者設定、持續登入授權（加密）、預先算好的推薦。

本機預設用 SQLite；部署時把 DATABASE_URL 設成免費的 Postgres。
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from datetime import date, datetime, timezone

from cryptography.fernet import Fernet
from sqlalchemy import (JSON, Boolean, Column, Date, DateTime, Float, Integer, String, Text, create_engine,
                        delete, select)
from sqlalchemy.orm import DeclarativeBase, Session

from app.config import settings
from app.models import Game


class Base(DeclarativeBase):
    pass


class GameLog(Base):
    __tablename__ = "game_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    nba_id = Column(String(20), index=True)
    name = Column(String(80))
    team = Column(String(4), index=True)
    game_id = Column(String(20), index=True)
    us_date = Column(Date, index=True)
    min = Column(Float)
    played = Column(Boolean)
    position = Column(String(4))
    stats = Column(JSON)


class ScheduleGame(Base):
    __tablename__ = "schedule"
    game_id = Column(String(20), primary_key=True)
    us_date = Column(Date, index=True)
    start_utc = Column(DateTime(timezone=True))
    home = Column(String(4))
    away = Column(String(4))
    status = Column(Integer)


class Blob(Base):
    __tablename__ = "blobs"
    key = Column(String(80), primary_key=True)
    value = Column(JSON)
    updated_at = Column(DateTime(timezone=True))


class User(Base):
    __tablename__ = "users"
    guid = Column(String(80), primary_key=True)
    persistent = Column(Boolean, default=False)
    refresh_enc = Column(Text, nullable=True)       # 只有開「持續登入」才會有值，加密存放
    updated_at = Column(DateTime(timezone=True))


class UserSettings(Base):
    __tablename__ = "user_settings"
    id = Column(Integer, primary_key=True, autoincrement=True)
    guid = Column(String(80), index=True)
    league_key = Column(String(40), index=True)
    value = Column(JSON)


class Recommendation(Base):
    __tablename__ = "recommendations"
    id = Column(Integer, primary_key=True, autoincrement=True)
    guid = Column(String(80), index=True)
    league_key = Column(String(40), index=True)
    value = Column(JSON)
    created_at = Column(DateTime(timezone=True))


_engine = None
_engine_lock = threading.Lock()


def engine():
    global _engine
    if _engine is not None:
        return _engine
    with _engine_lock:
        if _engine is not None:
            return _engine
        url = settings.database_url
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                url = "postgresql+psycopg://" + url[len(prefix):]
        eng = create_engine(url, future=True, pool_pre_ping=True)
        Base.metadata.create_all(eng)
        _engine = eng
    return _engine


def reset_engine():
    global _engine
    _engine = None


def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(settings.secret_key.encode()).digest())
    return Fernet(key)


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


# ---------- 共用資料 ----------

def save_schedule(games: list[Game]) -> None:
    with Session(engine()) as s:
        for g in games:
            s.merge(ScheduleGame(game_id=g.game_id, us_date=g.us_date, start_utc=g.start_utc, home=g.home,
                                 away=g.away, status=g.status))
        s.commit()


def load_schedule() -> list[Game]:
    with Session(engine()) as s:
        rows = s.scalars(select(ScheduleGame)).all()
        out = []
        for r in rows:
            st = r.start_utc if r.start_utc.tzinfo else r.start_utc.replace(tzinfo=timezone.utc)
            out.append(Game(game_id=r.game_id, us_date=r.us_date, start_utc=st, home=r.home, away=r.away,
                            status=r.status))
        return out


def logged_game_ids() -> set[str]:
    with Session(engine()) as s:
        return set(s.scalars(select(GameLog.game_id).distinct()).all())


def save_game_logs(rows: list[dict]) -> None:
    keys = {"nba_id", "name", "team", "game_id", "us_date", "min", "played", "position"}
    with Session(engine()) as s:
        for gid in {r["game_id"] for r in rows}:
            s.execute(delete(GameLog).where(GameLog.game_id == gid))
        for r in rows:
            s.add(GameLog(**{k: r[k] for k in keys}, stats={k: v for k, v in r.items() if k not in keys}))
        s.commit()


def load_game_logs() -> list[dict]:
    with Session(engine()) as s:
        out = []
        for r in s.scalars(select(GameLog)).all():
            row = {"nba_id": r.nba_id, "name": r.name, "team": r.team, "game_id": r.game_id,
                   "us_date": r.us_date, "min": r.min, "played": r.played, "position": r.position}
            row.update(r.stats or {})
            out.append(row)
        return out


def _jsonable(v):
    return json.loads(json.dumps(v, default=lambda o: o.isoformat() if isinstance(o, (date, datetime)) else str(o)))


def put_blob(key: str, value) -> None:
    with Session(engine()) as s:
        s.merge(Blob(key=key, value=_jsonable(value), updated_at=now_utc()))
        s.commit()


def get_blob(key: str, default=None):
    with Session(engine()) as s:
        b = s.get(Blob, key)
        return (b.value, b.updated_at) if b else (default, None)


# ---------- 使用者 ----------

def get_settings(guid: str, league_key: str) -> dict:
    with Session(engine()) as s:
        row = s.scalars(select(UserSettings).where(UserSettings.guid == guid,
                                                   UserSettings.league_key == league_key)).first()
        return dict(row.value) if row else {}


def save_settings(guid: str, league_key: str, value: dict) -> None:
    with Session(engine()) as s:
        row = s.scalars(select(UserSettings).where(UserSettings.guid == guid,
                                                   UserSettings.league_key == league_key)).first()
        if row:
            row.value = _jsonable(value)
        else:
            s.add(UserSettings(guid=guid, league_key=league_key, value=_jsonable(value)))
        s.commit()


def set_persistent(guid: str, refresh_token: str | None) -> None:
    """開啟時加密保存 refresh token；關閉時刪除。"""
    with Session(engine()) as s:
        u = s.get(User, guid) or User(guid=guid)
        u.persistent = refresh_token is not None
        u.refresh_enc = encrypt(refresh_token) if refresh_token else None
        u.updated_at = now_utc()
        s.merge(u)
        if refresh_token is None:
            s.execute(delete(Recommendation).where(Recommendation.guid == guid))
        s.commit()


def is_persistent(guid: str) -> bool:
    with Session(engine()) as s:
        u = s.get(User, guid)
        return bool(u and u.persistent)


def persistent_users() -> list[tuple[str, str]]:
    with Session(engine()) as s:
        return [(u.guid, decrypt(u.refresh_enc)) for u in s.scalars(select(User).where(User.persistent)).all()
                if u.refresh_enc]


def update_refresh_token(guid: str, refresh_token: str) -> None:
    with Session(engine()) as s:
        u = s.get(User, guid)
        if u and u.persistent:
            u.refresh_enc = encrypt(refresh_token)
            u.updated_at = now_utc()
            s.commit()


def save_recommendation(guid: str, league_key: str, value: dict) -> None:
    with Session(engine()) as s:
        s.execute(delete(Recommendation).where(Recommendation.guid == guid,
                                               Recommendation.league_key == league_key))
        s.add(Recommendation(guid=guid, league_key=league_key, value=_jsonable(value), created_at=now_utc()))
        s.commit()


def load_recommendation(guid: str, league_key: str) -> dict | None:
    with Session(engine()) as s:
        r = s.scalars(select(Recommendation).where(Recommendation.guid == guid,
                                                   Recommendation.league_key == league_key)).first()
        return dict(r.value) if r else None

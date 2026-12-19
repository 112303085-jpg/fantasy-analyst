"""ESPN NBA injuries 頁面：預計回歸日期與傷況說明。

頁面是 HTML，用寬鬆的方式解析：每個表格往前找最近的隊名，每列取五欄
（姓名、位置、預計回歸日期、狀態、說明）。ESPN 改版時只需要調整這個檔案。
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta, timezone

import httpx
from bs4 import BeautifulSoup

from app.data.teams import ESPN_TEAM_NAMES

INJURIES_URL = "https://www.espn.com/nba/injuries"
HEADERS = {"User-Agent": "Mozilla/5.0 (FantasyAnalyst)"}
_MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}


def parse_return_date(s: str, today: date) -> date | None:
    """「Dec 22」這種沒有年份的日期：取今天之後最近的那一天。"""
    m = re.match(r"\s*([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})", s or "")
    if not m or m.group(1).title() not in _MONTHS:
        return None
    month, day = _MONTHS[m.group(1).title()], int(m.group(2))
    for year in (today.year, today.year + 1):
        try:
            d = date(year, month, day)
        except ValueError:
            return None
        if d >= today - timedelta(days=7):
            return d
    return None


def parse_injuries(html: str, today: date) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for table in soup.find_all("table"):
        title = table.find_previous(string=lambda s: s and s.strip() in ESPN_TEAM_NAMES)
        team = ESPN_TEAM_NAMES.get(title.strip()) if title else ""
        for tr in table.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 5:
                continue
            name, _pos, ret, status, comment = (td.get_text(" ", strip=True) for td in tds[:5])
            if not name:
                continue
            out.append({"name": name, "team": team, "status": status, "return_date": parse_return_date(ret, today),
                        "return_text": ret, "comment": comment})
    return out


def fetch_injuries(client: httpx.Client, today: date) -> list[dict]:
    r = client.get(INJURIES_URL, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return parse_injuries(r.text, today)


_WEEKS = re.compile(r"(\d+)\s*(?:-|to)\s*(\d+)\s*weeks?", re.I)
_WEEK1 = re.compile(r"(?:at least|about|approximately|roughly)?\s*(\w+)\s+weeks?", re.I)
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8}


def estimate_out_days(comment: str) -> int | None:
    """沒有預計回歸日期時，從說明文字粗估缺陣天數（規則版；有 Groq 金鑰時改用 AI）。"""
    if not comment:
        return None
    c = comment.lower()
    if "season" in c and ("out for" in c or "remainder" in c):
        return 365
    m = _WEEKS.search(c)
    if m:
        return 7 * int(m.group(1))
    m = _WEEK1.search(c)
    if m:
        w = m.group(1)
        n = int(w) if w.isdigit() else _WORDS.get(w)
        if n:
            return 7 * n
    return None


def groq_estimate_out_days(comment: str) -> int | None:
    """用 Groq 讀傷況說明，回傳預估缺陣天數；沒有金鑰或失敗時退回規則版。"""
    key = os.environ.get("GROQ_API_KEY")
    if not key or not comment:
        return estimate_out_days(comment)
    model = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")
    prompt = ("Read this NBA injury note and estimate how many more days the player will miss. "
              'Reply with JSON only: {"days": <integer or null>}. Note: ' + comment)
    try:
        r = httpx.post("https://api.groq.com/openai/v1/chat/completions",
                       headers={"Authorization": f"Bearer {key}"},
                       json={"model": model, "temperature": 0,
                             "messages": [{"role": "user", "content": prompt}]}, timeout=20)
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
        days = json.loads(text[text.find("{"): text.rfind("}") + 1]).get("days")
        return int(days) if days is not None else estimate_out_days(comment)
    except Exception:
        return estimate_out_days(comment)


def snapshot_diff(prev: list[dict], cur: list[dict]) -> list[dict]:
    """比對兩次快照，找出「剛被列為缺陣」和「剛從名單消失（復出）」的球員。"""
    key = lambda r: (r["name"], r["team"])
    p = {key(r): r for r in prev}
    c = {key(r): r for r in cur}
    events = []
    for k, r in c.items():
        if k not in p or p[k]["status"] != r["status"]:
            events.append({"type": "status", "name": r["name"], "team": r["team"], "status": r["status"],
                           "at": datetime.now(timezone.utc).isoformat()})
    for k, r in p.items():
        if k not in c:
            events.append({"type": "cleared", "name": r["name"], "team": r["team"], "status": "",
                           "at": datetime.now(timezone.utc).isoformat()})
    return events

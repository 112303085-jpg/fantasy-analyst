"""球員名字正規化與跨來源比對（Yahoo ↔ NBA CDN ↔ ESPN）。"""

import re
import unicodedata

_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def normalize_name(name: str) -> str:
    """去掉重音、標點與 Jr./III 等字尾，轉小寫。"""
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", name)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower().replace("’", "'")
    s = re.sub(r"[.'`]", "", s)
    s = re.sub(r"[^a-z0-9 \-]", " ", s)
    s = s.replace("-", " ")
    parts = [p for p in s.split() if p and p not in _SUFFIXES]
    return " ".join(parts)


class NameMatcher:
    """把外部名字對到 Yahoo 球員。

    先用「名字 + 球隊」比對，再只用名字（名字唯一時），最後套用手動對照表。
    """

    def __init__(self, overrides: dict[str, str] | None = None):
        # overrides: 外部名字（正規化後） → 正規化後的 Yahoo 名字
        self.overrides = {normalize_name(k): normalize_name(v) for k, v in (overrides or {}).items()}
        self._by_name_team: dict[tuple[str, str], str] = {}
        self._by_name: dict[str, list[str]] = {}

    def add(self, key: str, name: str, team: str = "") -> None:
        n = normalize_name(name)
        self._by_name_team[(n, team)] = key
        self._by_name.setdefault(n, []).append(key)

    def match(self, name: str, team: str = "") -> str | None:
        n = normalize_name(name)
        n = self.overrides.get(n, n)
        if (n, team) in self._by_name_team:
            return self._by_name_team[(n, team)]
        keys = self._by_name.get(n, [])
        if len(keys) == 1:
            return keys[0]
        return None

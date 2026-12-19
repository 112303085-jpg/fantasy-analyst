"""每天的先發格子分配。

有比賽的人比格子多時，坐板凳的人不算分。把球員依價值排序，逐一用增廣路徑
（Kuhn 演算法）塞進可用格子；這在 transversal matroid 上的貪婪法即為最佳解。
"""

from __future__ import annotations

ACTIVE_EXCLUDE = {"BN", "IL", "IL+", "NA"}


def slot_accepts(slot: str, positions: list[str]) -> bool:
    s = slot.upper()
    pos = {p.upper() for p in positions}
    if s in {"UTIL", "U"}:
        return True
    if s == "G":
        return bool(pos & {"PG", "SG", "G"})
    if s == "F":
        return bool(pos & {"SF", "PF", "F"})
    return s in pos


def active_slots(roster_slots: list[str]) -> list[str]:
    return [s for s in roster_slots if s.upper() not in ACTIVE_EXCLUDE]


def assign(players: list[tuple[str, list[str], float]], slots: list[str]) -> set[str]:
    """players：(id, 可打位置, 價值)。回傳排進先發的球員 id。"""
    match: dict[int, str] = {}           # 格子 index → 球員 id
    pos_of = {pid: pos for pid, pos, _ in players}

    def try_place(pid: str, seen: set[int]) -> bool:
        for i, slot in enumerate(slots):
            if i in seen or not slot_accepts(slot, pos_of[pid]):
                continue
            seen.add(i)
            if i not in match or try_place(match[i], seen):
                match[i] = pid
                return True
        return False

    for pid, _, _ in sorted(players, key=lambda x: x[2], reverse=True):
        try_place(pid, set())
    return set(match.values())

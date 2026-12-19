"""9-cat 類別定義。

計數類別直接加總；命中率類別由命中數／出手數組成，TO 越少越好。
"""

CATEGORIES = ["FG%", "FT%", "3PTM", "PTS", "REB", "AST", "ST", "BLK", "TO"]

# 每個類別需要的原始數據
BASE_STATS = ["FGM", "FGA", "FTM", "FTA", "3PTM", "PTS", "REB", "AST", "ST", "BLK", "TO"]

PCT_CATS = {"FG%": ("FGM", "FGA"), "FT%": ("FTM", "FTA")}
COUNT_CATS = ["3PTM", "PTS", "REB", "AST", "ST", "BLK", "TO"]
LOWER_IS_BETTER = {"TO"}

CAT_LABELS = {
    "FG%": "投籃命中率",
    "FT%": "罰球命中率",
    "3PTM": "三分球",
    "PTS": "得分",
    "REB": "籃板",
    "AST": "助攻",
    "ST": "抄截",
    "BLK": "阻攻",
    "TO": "失誤",
}

# Yahoo 的 display_name 與 stat_id 對應（以 display_name 為主，stat_id 為備用）
YAHOO_DISPLAY_TO_CAT = {
    "FG%": "FG%",
    "FT%": "FT%",
    "3PTM": "3PTM",
    "PTS": "PTS",
    "REB": "REB",
    "AST": "AST",
    "ST": "ST",
    "STL": "ST",
    "BLK": "BLK",
    "TO": "TO",
}
YAHOO_STAT_ID_TO_CAT = {
    "5": "FG%", "8": "FT%", "10": "3PTM", "12": "PTS", "15": "REB",
    "16": "AST", "17": "ST", "18": "BLK", "19": "TO",
}
YAHOO_FGM_FGA_ID = "9004003"
YAHOO_FTM_FTA_ID = "9007006"


def cat_value(totals: dict, cat: str) -> float:
    """由原始數據算出某類別的值（命中率回傳比例）。"""
    if cat in PCT_CATS:
        made, att = PCT_CATS[cat]
        a = totals.get(att, 0.0)
        return totals.get(made, 0.0) / a if a > 0 else 0.0
    return totals.get(cat, 0.0)


def compare(cat: str, mine: float, theirs: float) -> float:
    """1 = 我贏、0 = 我輸、0.5 = 平手。"""
    if abs(mine - theirs) < 1e-9:
        return 0.5
    better = mine < theirs if cat in LOWER_IS_BETTER else mine > theirs
    return 1.0 if better else 0.0

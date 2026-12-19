"""NBA 球隊代碼與台灣慣用隊名。"""

# NBA 官方三碼 → 台灣隊名
TEAM_NAMES_TW = {
    "ATL": "老鷹", "BOS": "塞爾提克", "BKN": "籃網", "CHA": "黃蜂", "CHI": "公牛",
    "CLE": "騎士", "DAL": "獨行俠", "DEN": "金塊", "DET": "活塞", "GSW": "勇士",
    "HOU": "火箭", "IND": "溜馬", "LAC": "快艇", "LAL": "湖人", "MEM": "灰熊",
    "MIA": "熱火", "MIL": "公鹿", "MIN": "灰狼", "NOP": "鵜鶘", "NYK": "尼克",
    "OKC": "雷霆", "ORL": "魔術", "PHI": "七六人", "PHX": "太陽", "POR": "拓荒者",
    "SAC": "國王", "SAS": "馬刺", "TOR": "暴龍", "UTA": "爵士", "WAS": "巫師",
}

# Yahoo / ESPN 使用的縮寫 → NBA 官方三碼
_ALIASES = {
    "GS": "GSW", "NY": "NYK", "NO": "NOP", "NOR": "NOP", "SA": "SAS", "PHO": "PHX",
    "UTAH": "UTA", "WSH": "WAS", "BRK": "BKN", "BK": "BKN", "CHO": "CHA",
    "GOLDEN STATE": "GSW", "NEW YORK": "NYK", "SAN ANTONIO": "SAS", "NEW ORLEANS": "NOP",
}

# ESPN 傷兵頁用的隊伍全名 → 三碼
ESPN_TEAM_NAMES = {
    "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN",
    "Charlotte Hornets": "CHA", "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE",
    "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN", "Detroit Pistons": "DET",
    "Golden State Warriors": "GSW", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
    "LA Clippers": "LAC", "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL",
    "Memphis Grizzlies": "MEM", "Miami Heat": "MIA", "Milwaukee Bucks": "MIL",
    "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NOP", "New York Knicks": "NYK",
    "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI",
    "Phoenix Suns": "PHX", "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC",
    "San Antonio Spurs": "SAS", "Toronto Raptors": "TOR", "Utah Jazz": "UTA",
    "Washington Wizards": "WAS",
}


def normalize_team(abbr: str | None) -> str:
    if not abbr:
        return ""
    a = abbr.strip().upper()
    a = _ALIASES.get(a, a)
    return a if a in TEAM_NAMES_TW else a


def team_name_tw(abbr: str | None) -> str:
    code = normalize_team(abbr)
    return TEAM_NAMES_TW.get(code, code)

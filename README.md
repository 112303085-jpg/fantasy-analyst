# Fantasy Analyst

給 Yahoo NBA 9-cat H2H 玩家的中文分析網站，是 Fantasy Falcon 的改善版。用 Yahoo 帳號登入後可以看：

- **隊伍總覽**：每位球員的 G-score（以百分位數顯示）、全員都算有上場的各類別隊伍強度排名，可勾選 punt 類別。
- **本週對戰**：目前比數、每一類與整體的當下勝率（剩餘賽程 × 每日先發格子 × 模擬 2,000 次），以及**本週 punt 建議**。
- **Streaming 推薦**：每一組「撿 A、丟 B」對整週勝率的提升，標出幫助與拖累的類別、本週剩幾場（台灣日期）。
- **傷病與角色變化**：主力缺陣時，隊友的上場時間會變多（有他／沒他的實際紀錄 + 上場時間重新分配），並標示「已確定缺陣」或「傳聞、尚未確定」。
- **全聯盟對戰**：每週跟聯盟每一隊比一次的戰績、各類別對全聯盟勝率、各類別週平均與聯盟平均比較。

沒有 Yahoo 金鑰時也能用 **示範模式**（虛構的球員與聯盟）看到全部功能。

## Colab 個人版（最快，只給自己用）

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/112303085-jpg/fantasy-analyst/blob/main/colab.ipynb)

1. 點上面的按鈕打開筆記本，選單「執行階段 → 全部執行」。
2. 第一次會抓整季的 NBA 逐場資料（約 3～5 分鐘），存在 Google Drive 的 `fantasy-analyst` 資料夾。
3. 最後一格會出現「打開 Fantasy Analyst」的連結。
4. **還沒連結 Yahoo**：到「貼上名單」分頁，把 Yahoo 隊伍頁全選、複製、貼上，按「分析」。
5. **Yahoo 審核通過後**：在 Colab 左側「鑰匙」圖示新增 `YAHOO_CLIENT_ID`、`YAHOO_CLIENT_SECRET`（並開啟筆記本存取權），重新執行，按網站右上角「連結 Yahoo」，貼上 Yahoo 給的授權碼一次就好。Redirect URI 預設用 `https://localhost:8000/auth/callback`（跟 Yahoo app 設定一致即可，要改就在 Secrets 加 `YAHOO_REDIRECT_URI`）；同意之後跳到打不開的 localhost 網頁時，把整串網址貼回網站即可。

## 本機執行

```bash
pip install -r requirements.txt
DEMO_MODE=1 uvicorn app.main:app --reload
# 打開 http://localhost:8000 ，按「先看示範」
python -m pytest        # 跑測試
```

## 部署（全部用免費方案）

需要三樣東西：一個網站主機、一個 Postgres 資料庫、GitHub Actions（跑每日排程）。下面以 Render + Neon 為例，換成其他免費平台也可以。

1. **資料庫**：在 Neon（或任何免費 Postgres）建一個資料庫，複製連線字串當作 `DATABASE_URL`。
2. **SECRET_KEY**：產生一組隨機字串，網站和 GitHub Actions 要用**同一組**（持續登入的授權用它加密）：
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
3. **網站**：把這個 repo 連到 Render，它會讀 `render.yaml`。填入環境變數 `DATABASE_URL`、`SECRET_KEY`，先部署一次拿到網址（例如 `https://fantasy-analyst.onrender.com`），再把這個網址填進 `BASE_URL`。
4. **Yahoo 開發者 app**：到 <https://developer.yahoo.com/apps/create/> 建立 app：
   - Redirect URI：`<BASE_URL>/auth/callback`（必須是 https）
   - API 權限：勾選 Fantasy Sports 的讀取（Read）
   - 拿到的 Client ID / Client Secret 填進網站的 `YAHOO_CLIENT_ID`、`YAHOO_CLIENT_SECRET`
5. **GitHub Actions**：在 repo 的 Settings → Secrets and variables → Actions 加入 `DATABASE_URL`、`SECRET_KEY`、`YAHOO_CLIENT_ID`、`YAHOO_CLIENT_SECRET`、`BASE_URL`（`GROQ_API_KEY` 選填，用來讀 ESPN 的傷況說明）。
6. **第一次補資料**：到 Actions → 「每日共用資料與預先計算」→ Run workflow，job 填 `shared`。第一次會補抓整季的 box score，大約要跑十幾分鐘，之後每天只抓前一天的比賽。

免費主機一段時間沒人用會休眠，第一次打開要等幾十秒；展示前先自己打開一次。

## 資料來源

| 資料 | 來源 |
| --- | --- |
| 聯盟、名單、對手、自由球員、聯盟設定、傷病狀態 | Yahoo Fantasy API（OAuth 登入，唯讀權限 `fspt-r`） |
| 賽程、每場 box score（逐場紀錄、上場時間） | ESPN 的公開 JSON API（預設；NBA 官方 CDN 會擋 Colab 等雲端主機，設定 `NBA_SOURCE=nba` 才會改用） |
| 傷病狀態、預計回歸日期、傷況說明 | ESPN 的 injuries API |

## 演算法重點

- **G-score**（Rosenof, [arXiv:2307.02188](https://arxiv.org/abs/2307.02188)）：`G = (x − μ) / sqrt(σ² + τ²)`，τ² 是球員每週平均表現的波動（每場變異數 ÷ 每週 3.5 場）。命中率類別用「命中數 − 聯盟命中率 × 出手數」。
- **預測**：每分鐘產量與上場時間分開，近 14 天與整季加權（設定頁可調比重）；角色改變時直接換算新的上場時間。
- **對戰模擬**：每天依先發格子排陣（增廣路徑演算法，坐板凳的不算分），剩餘成績視為常態分布，命中率先抽出手數再抽命中數；所有候選換人共用同一組亂數，比較才穩定。
- **邊際勝率**：撿來的人從生效日起才算、丟掉的人生效日之後不算；已經穩贏或穩輸的類別，數值自然趨近 0。
- **本週 punt**：試算放掉 0～2 類（46 種組合），放掉的類別不拿來挑人，再用全部 9 類看真正的整週結果。

## 檔案結構

```
app/
  main.py            網站後端（FastAPI）、Yahoo 登入、API
  service.py         把資料和分析串起來，產生五個頁面的內容
  analytics/         G-score、預測、先發格子、對戰模擬、streaming、全聯盟對戰、角色變化
  data/              Yahoo、NBA CDN、ESPN、名字比對、資料庫、示範資料
  static/            中文網頁（index.html、app.js、style.css）
jobs/                每日共用資料、持續登入預先計算
.github/workflows/   GitHub Actions 排程
tests/               測試
```

## 已知限制

- Yahoo、ESPN、NBA CDN 的解析是依照公開文件與回應格式寫的，並用同形狀的樣本測試過；第一次接上真資料時，如果某個欄位對不上，需要微調 `app/data/` 裡對應的檔案。
- Yahoo API 是否提供「撿人當天或隔天生效」還沒確認，目前在設定頁讓使用者自己選（預設當天）。
- 持續登入的預先計算時間固定在台灣時間 13:43，請依聯盟的 waiver 處理時間調整 `.github/workflows/daily.yml`。

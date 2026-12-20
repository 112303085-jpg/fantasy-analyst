"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const CAT_LABEL = { "FG%": "FG%", "FT%": "FT%", "3PTM": "3PTM", PTS: "PTS", REB: "REB", AST: "AST", ST: "ST", BLK: "BLK", TO: "TO" };
const CATS = Object.keys(CAT_LABEL);
const STATUS_TW = { O: "缺陣", INJ: "受傷", GTD: "每日觀察", DTD: "每日觀察", SUSP: "禁賽", NA: "無法出賽" };

const state = { me: null, leagues: [], leagueKey: null, data: null, settings: null, tab: "overview", busy: false };

function store(key, val) {
  try { if (val === undefined) return localStorage.getItem(key); localStorage.setItem(key, val); } catch (e) { return null; }
}

async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: "same-origin", headers: { "Content-Type": "application/json" }, ...opts });
  if (r.status === 401) { showLogin(); throw new Error("請先登入"); }
  if (!r.ok) {
    let msg = `伺服器錯誤（${r.status}）`;
    try { msg = (await r.json()).detail || msg; } catch (e) { /* 保留預設訊息 */ }
    throw new Error(msg);
  }
  return r.json();
}

function showLogin() {
  $("loginView").hidden = false; $("appView").hidden = true; $("topActions").hidden = true;
}

async function init() {
  state.me = await api("/api/me");
  if (!state.me.logged_in) return showLogin();
  $("loginView").hidden = true; $("appView").hidden = false; $("topActions").hidden = false;
  const { leagues, yahoo_error } = await api("/api/leagues");
  state.leagues = leagues;
  $("yahooBtn").hidden = !(state.me.local && !state.me.yahoo_connected);
  $("logoutBtn").textContent = state.me.local ? (state.me.yahoo_connected ? "登出 Yahoo" : "") : "登出";
  $("logoutBtn").hidden = state.me.local && !state.me.yahoo_connected;
  const yb = $("yahooBanner");
  if (yahoo_error) { yb.textContent = yahoo_error; yb.hidden = false; }
  else if (state.me.local && !state.me.yahoo_connected) { yb.innerHTML = '還沒連結 Yahoo：先用「貼上名單」分析，或按右上角「連結 Yahoo」。'; yb.hidden = false; }
  const sel = $("leagueSelect");
  sel.innerHTML = leagues.map((l) => `<option value="${esc(l.league_key)}">${esc(l.name)}</option>`).join("");
  if (!leagues.length) { showError("這個 Yahoo 帳號目前沒有 NBA 聯盟。"); return; }
  const saved = store("fa_league");
  state.leagueKey = leagues.some((l) => l.league_key === saved) ? saved : leagues[0].league_key;
  sel.value = state.leagueKey;
  await loadLeague(false);
  setInterval(checkStale, 5 * 60 * 1000);
}

function showError(msg) { const e = $("error"); e.textContent = msg; e.hidden = !msg; }

async function loadLeague(refresh) {
  if (state.busy) return;
  state.busy = true; $("loading").hidden = false; showError("");
  try {
    const [data, settings] = await Promise.all([
      api(`/api/league/${encodeURIComponent(state.leagueKey)}?refresh=${refresh ? 1 : 0}`),
      api(`/api/settings/${encodeURIComponent(state.leagueKey)}`),
    ]);
    state.data = data; state.settings = settings;
    if (data.league.manual) state.manual = await api("/api/manual");
    renderAll();
  } catch (e) { showError(e.message); }
  finally { state.busy = false; $("loading").hidden = true; }
}

async function checkStale() {
  if (!state.data || state.busy) return;
  try {
    const d = await api(`/api/status`);
    const gen = state.data.generated_at_iso;
    $("staleBanner").hidden = !(d.injury_changed_at_iso && gen && d.injury_changed_at_iso > gen);
  } catch (e) { /* 背景檢查失敗就略過 */ }
}

// ---------- 小工具 ----------

const fmtCat = (c, v) => (v == null ? "–" : (c === "FG%" || c === "FT%") ? Number(v).toFixed(3).replace(/^0/, "") : Math.round(v));
const pctStr = (p) => `${Math.round(p * 100)}%`;
function pctCell(p) {
  if (p == null) return "–";
  const h = p >= 50 ? 140 : 0;
  const a = Math.abs(p - 50) / 50;
  return `<span class="pct" style="background:hsla(${h},55%,45%,${(0.12 + a * 0.45).toFixed(2)})">${p}</span>`;
}
function objText(o) {
  return `本週勝率 ${pctStr(o.p_win)}`;
}
function objDelta(before, after) {
  const up = after.p_win >= before.p_win;
  return `<span class="wp-l">本週勝率</span><span class="wp">${pctStr(before.p_win)} → <b class="${up ? "up" : "down"}">${pctStr(after.p_win)}</b></span>`;
}
function statusBadge(s) {
  if (!s) return "";
  const cls = s === "GTD" || s === "DTD" ? "warn" : "bad";
  return `<span class="badge ${cls}">${esc(STATUS_TW[s] || s)}</span>`;
}
function notesHtml(notes) {
  return (notes || []).map((n) => {
    const conf = n.confidence === "確定" ? `<span class="badge bad">已確定缺陣</span>` : `<span class="badge warn">傳聞、尚未確定</span>`;
    const what = n.type === "return"
      ? `${esc(n.player)} 復出，預估上場時間 ${n.delta} 分鐘`
      : `${esc(n.player)} 缺陣，預估上場時間 +${n.delta} 分鐘`;
    return `<div class="note">${what}${conf}${n.samples ? `<span class="badge">實際樣本 ${n.samples} 場</span>` : ""}</div>`;
  }).join("");
}
const punts = () => new Set(state.settings?.punts || []);

// ---------- 畫面 ----------

function renderAll() {
  const d = state.data;
  const src = d.source === "precomputed" ? "（持續登入：系統預先算好）" : "";
  $("statusbar").innerHTML = `<span>產生時間：台灣時間 ${esc(d.generated_at)}${src}</span>` +
    (d.data_updated_at ? `<span>球員資料更新：${esc(d.data_updated_at)}</span>` : "") +
    `<span>計分：${d.league.scoring_type === "most" ? "贏多數類別才算贏" : "每類各算勝負"}</span>`;
  $("staleBanner").hidden = !d.stale;
  const manual = !!d.league.manual;
  $("manualTabBtn").hidden = !manual;
  if (manual && !d.overview.players.length && state.tab === "overview") selectTab("manual");
  if (!manual && state.tab === "manual") selectTab("overview");
  if (manual) renderManual(); else $("tab-manual").innerHTML = "";
  renderQuick(); renderOverview(); renderMatchup(); renderStreaming(); renderAllplay(); renderSettings();
}

// 常用設定放在最上面：改了就直接重新計算
function renderQuick() {
  const s = state.settings, d = state.data, P = punts();
  const opt = (v, cur, label) => `<option value="${v}" ${String(cur) === String(v) ? "selected" : ""}>${label}</option>`;
  const lg = d.league.league_scoring_type === "most" ? "贏多數類別" : "每類各算";
  const ml = s.move_limit ? "limit" : "none";
  const wp = (d.weekly_punts || [])[0];
  const sugg = wp ? `<div class="q-sugg">本週建議放掉 <b>${wp.punt.join("、")}</b>：本週勝率 ${pctStr(wp.baseline.p_win)} → ${pctStr(wp.after.p_win)}
      <button class="btn primary" id="qApplyPunt">套用</button></div>` : "";
  $("quickbar").innerHTML = `
    <div class="q-row">
      <label class="q-field"><span>計分方式</span><select id="qScoring">${opt("", s.scoring_type || "", `跟著聯盟（${lg}）`)}${opt("each", s.scoring_type || "", "每類各算勝負")}${opt("most", s.scoring_type || "", "贏多數類別才算贏")}</select></label>
      <label class="q-field"><span>換人次數</span><select id="qMl">${opt("none", ml, "沒有限制（每天 stream）")}${opt("limit", ml, "有限制")}</select>
        <input type="number" id="qMlN" min="1" max="30" value="${s.move_limit || 4}" ${s.move_limit ? "" : "hidden"}><em ${s.move_limit ? "" : "hidden"}>次／週</em></label>
      <label class="q-field"><span>撿人生效</span><select id="qEff">${opt("same", s.add_effective, "當天")}${opt("next", s.add_effective, "隔天")}</select></label>
    </div>
    <div class="q-row">
      <div class="q-field"><span>Punt 類別</span><div class="q-cats">${CATS.map((c) => `<button class="q-cat ${P.has(c) ? "on" : ""}" data-cat="${c}">${c}</button>`).join("")}</div></div>
      ${sugg}
    </div>`;
  const save = async (body) => {
    try {
      await api(`/api/settings/${encodeURIComponent(state.leagueKey)}`, { method: "POST", body: JSON.stringify(body) });
      await loadLeague(true);
    } catch (e) { showError(e.message); }
  };
  $("qScoring").onchange = (e) => save({ scoring_type: e.target.value || null });
  $("qEff").onchange = (e) => save({ add_effective: e.target.value });
  $("qMl").onchange = (e) => save({ move_limit: e.target.value === "limit" ? Number($("qMlN").value) || 4 : null });
  $("qMlN").onchange = (e) => save({ move_limit: Number(e.target.value) || 4 });
  document.querySelectorAll("#quickbar .q-cat").forEach((b) => b.onclick = () => {
    const next = new Set(P); next.has(b.dataset.cat) ? next.delete(b.dataset.cat) : next.add(b.dataset.cat);
    save({ punts: [...next] });
  });
  const ap = $("qApplyPunt");
  if (ap) ap.onclick = () => save({ punts: [...new Set([...P, ...wp.punt])] });
}

function selectTab(tab) {
  state.tab = tab;
  document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("active", x.dataset.tab === tab));
  document.querySelectorAll(".panel").forEach((p) => { p.hidden = p.id !== `tab-${tab}`; });
}

function renderManual() {
  const m = state.manual || {};
  const ta = (id, label, hint, val) => `<div class="setting"><h3>${label}</h3><p>${hint}</p>
    <textarea id="${id}" rows="7" style="width:100%;font:inherit;padding:8px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)">${esc(val)}</textarea>
    <div class="meta" id="${id}_found"></div></div>`;
  const inp = (id, val, ph, w) => `<input id="${id}" value="${esc(val)}" placeholder="${esc(ph)}" style="width:${w};padding:7px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)">`;
  $("tab-manual").innerHTML = `<div class="card"><h2>貼上名單（不用 Yahoo）</h2>
    <p class="sub">在 Yahoo 網頁上打開隊伍頁，全選（Ctrl+A／⌘A）、複製，貼到下面；系統會自動找出 NBA 球員。數據都是 NBA 真實逐場紀錄。</p>
    <div class="setting"><h3>Yahoo 聯盟網址（選填）</h3><p>貼上你在 Yahoo 的隊伍頁網址（例如 https://basketball.fantasysports.yahoo.com/nba/55244/6），下面會出現直接打開各頁的按鈕。</p>
      ${inp("m_league_url", m.league_url || "", "https://basketball.fantasysports.yahoo.com/nba/…/…", "100%")}<div class="opts" id="yahooLinks" style="margin-top:8px"></div></div>
    <div class="setting"><h3>隊名</h3><div class="opts">${inp("m_my_name", m.my_name, "我的隊伍", "180px")}${inp("m_opp_name", m.opp_name, "對手", "180px")}</div></div>
    ${ta("m_my_text", "我的名單", "貼上你的隊伍頁。", m.my_text || "")}
    ${ta("m_opp_text", "對手名單", "貼上本週對手的隊伍頁。", m.opp_text || "")}
    ${ta("m_fa_text", "自由球員（要有這份才會推薦）", "貼上 Yahoo 的自由球員頁；一頁 25 人，可以翻頁後接著往下貼。Streaming 推薦和「可能受惠」只會從這份名單裡挑。", m.fa_text || "")}
    <div class="setting"><h3>聯盟設定</h3>
      <div class="opts"><label><input type="radio" name="m_scoring" value="each" ${m.scoring_type !== "most" ? "checked" : ""}>每類各算勝負</label>
      <label><input type="radio" name="m_scoring" value="most" ${m.scoring_type === "most" ? "checked" : ""}>贏多數類別才算贏</label>
      <label>聯盟隊數 ${inp("m_num_teams", m.num_teams || 10, "10", "64px")}</label>
      <label>本週開始（美東日期，留空 = 這週一）${inp("m_week_start", m.week_start || "", "2026-12-14", "130px")}</label></div>
      <p style="margin-top:10px">每天的先發格子（Yahoo 聯盟設定裡的 Roster Positions，用逗號分隔）</p>${inp("m_slots", m.roster_slots, "PG,SG,G,SF,PF,F,C,C,Util,Util,BN,BN,BN,IL,IL", "100%")}</div>
    <p class="sub">本週目前比數是用逐場紀錄估算的（名單上每個人這週打過的比賽都算進去），可能跟 Yahoo 上顯示的略有差距。</p>
    <div class="setting"><button class="btn primary" id="saveManual">分析</button></div></div>`;
  $("saveManual").onclick = saveManual;
  const links = () => {
    const m2 = ($("m_league_url").value || "").match(/fantasysports\.yahoo\.com\/nba\/(\d+)\/(\d+)/);
    const box = $("yahooLinks");
    if (!m2) { box.innerHTML = ""; return; }
    const base = `https://basketball.fantasysports.yahoo.com/nba/${m2[1]}`;
    const a = (href, t) => `<a class="btn" href="${href}" target="_blank" rel="noopener">${t}</a>`;
    box.innerHTML = a(`${base}/${m2[2]}`, "打開我的隊伍頁") + a(`${base}/matchup?mid1=${m2[2]}`, "打開本週對戰（點對手隊名）")
      + a(`${base}/players?status=FA&pos=P&cut_type=33&stat1=S_L14&myteam=0&sort=AR&sdir=1`, "打開自由球員（近 14 天排序）");
  };
  $("m_league_url").oninput = links;
  links();
}

async function saveManual() {
  const v = (id) => $(id).value;
  const body = {
    league_url: v("m_league_url"), my_name: v("m_my_name"), opp_name: v("m_opp_name"), my_text: v("m_my_text"), opp_text: v("m_opp_text"),
    fa_text: v("m_fa_text"), num_teams: Number(v("m_num_teams")) || 10, week_start: v("m_week_start").trim(),
    roster_slots: v("m_slots"), scoring_type: document.querySelector("input[name=m_scoring]:checked")?.value || "each",
  };
  try {
    const r = await api("/api/manual", { method: "POST", body: JSON.stringify(body) });
    state.manual = r.manual;
    await loadLeague(true);
    selectTab("overview");
    const n = (k) => r.found[k].length;
    showError(n("my_text") ? "" : "我的名單裡找不到 NBA 球員，請確認貼上的是 Yahoo 隊伍頁的文字。");
    $("yahooBanner").hidden = false;
    $("yahooBanner").textContent = `找到我的球員 ${n("my_text")} 位、對手 ${n("opp_text")} 位` +
      `、自由球員 ${n("fa_text")} 位` + (n("fa_text") ? "。" : "（沒有自由球員名單，所以不會有 streaming 推薦）。");
  } catch (e) { showError(e.message); }
}

function renderOverview() {
  const o = state.data.overview, P = punts();
  const head = CATS.map((c) => `<th class="${P.has(c) ? "punted" : ""}">${c}</th>`).join("");
  const rows = o.players.map((p) => {
    const cells = CATS.map((c) => `<td class="${P.has(c) ? "punted" : ""}">${p.pct ? pctCell(p.pct[c]) : "–"}</td>`).join("");
    return `<tr><td class="l">${esc(p.name)}${statusBadge(p.status)}<div class="meta">${esc(p.team_tw)} · ${esc((p.positions || []).join("/"))}</div></td>
      <td>${p.minutes ?? "–"}</td>${cells}<td>${p.pct_total != null ? pctCell(p.pct_total) : "–"}</td></tr>`;
  }).join("");
  const strength = CATS.map((c) => {
    const s = o.strength[c];
    const cls = P.has(c) ? "muted" : s.rank <= 3 ? "" : s.rank >= state.data.league.num_teams - 2 ? "hurt" : "muted";
    return `<span class="chip ${cls}">${c} 第 ${s.rank} 名</span>`;
  }).join("");
  const manual = !!state.data.league.manual;
  if (manual && !o.players.length) { $("tab-overview").innerHTML = `<div class="card empty">還沒有名單：請到「貼上名單」貼上你的隊伍。</div>`; return; }
  const strengthCard = manual ? "" : `
    <div class="card"><h2>${esc(o.team_name)}：各類別隊伍強度</h2>
      <p class="sub">名單上每個人都算有上場，換算成每週產量後跟聯盟各隊比較（共 ${state.data.league.num_teams} 隊）。</p>
      <div class="chips">${strength}</div></div>`;
  $("tab-overview").innerHTML = `${strengthCard}
    <div class="card"><h2>球員價值（百分位數）</h2>
      <p class="sub">以 G-score 計算，數字代表贏過百分之幾的可用球員；50 是平均。灰色是你設定 punt 的類別，不算進總分。</p>
      <div class="table-wrap"><table><thead><tr><th class="l">球員</th><th>分鐘</th>${head}<th>總分</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      ${o.unmatched.length ? `<p class="sub">找不到逐場紀錄的球員：${o.unmatched.map(esc).join("、")}</p>` : ""}
    </div>`;
}

function renderMatchup() {
  const d = state.data, m = d.matchup;
  if (!m) { $("tab-matchup").innerHTML = `<div class="card empty">目前沒有進行中的對戰。</div>`; return; }
  const weekTitle = d.league.manual ? "本週" : `第 ${m.week} 週`;
  const rows = CATS.map((c) => {
    const cur = m.current[c], p = m.probs[c], st = m.status[c];
    const cls = st === "穩贏" || st === "領先" ? "good" : st === "大概輸定" || st === "落後" ? "bad" : "warn";
    return `<tr class="${punts().has(c) ? "punted" : ""}"><td class="l">${c}</td><td>${fmtCat(c, cur.mine)}</td><td>${fmtCat(c, cur.opp)}</td>
      <td><div class="bar mid"><span style="width:${Math.round(p * 100)}%"></span></div></td><td>${pctStr(p)}</td>
      <td class="l"><span class="badge ${cls}">${st}</span></td></tr>`;
  }).join("");
  const wp = d.weekly_punts || [];
  const puntHtml = wp.length ? wp.map((r) => `<div class="move"><div class="move-head">
      <div class="who">本週放掉 <b>${r.punt.join("、")}</b></div><div class="delta">${objDelta(r.baseline, r.after)}</div></div>
      <div class="meta">不額外放棄時，最好的換人可以到 ${objText(r.baseline)}；放掉之後可以到 ${objText(r.after)}。</div>
      ${r.move ? `<div class="meta">做法：撿 ${esc(r.move.add)}（${esc(r.move.add_team_tw)}）、丟 ${esc(r.move.drop)}</div>` : ""}</div>`).join("")
    : `<p class="empty">這週不需要額外放棄類別：照一般的 streaming 推薦就是最好的做法。</p>`;
  $("tab-matchup").innerHTML = `
    <div class="card"><h2>${weekTitle}：${esc(m.my_team)} vs ${esc(m.opponent)}</h2>
      <p class="sub">${esc(m.week_range)} · 剩餘會算分的場次：我 ${m.games_left.mine} 場、對手 ${m.games_left.opp} 場</p>
      <div class="kpis"><div class="kpi"><div class="v">${pctStr(m.summary.p_win)}</div><div class="l">本週勝率</div></div>
        <div class="kpi"><div class="v">${m.summary.expected_cats.toFixed(1)} / 9</div><div class="l">預估贏的類別數</div></div></div></div>
    <div class="card"><h2>目前比數與各類別勝率</h2><p class="sub">勝率由剩下的賽程、每日先發格子與球員預測模擬 2,000 次算出。</p>
      <div class="table-wrap"><table><thead><tr><th class="l">類別</th><th>我</th><th>對手</th><th>勝率</th><th></th><th class="l">狀態</th></tr></thead>
      <tbody>${rows}</tbody></table></div></div>
    <div class="card"><h2>本週 punt 建議</h2><p class="sub">依這週的對手和目前比數，試算放掉 0～2 類，看哪一種讓整週表現最好。</p>${puntHtml}</div>`;
}

function renderStreaming() {
  const d = state.data, s = d.streaming;
  if (!s) { $("tab-streaming").innerHTML = `<div class="card empty">目前沒有進行中的對戰，無法計算 streaming 推薦。</div>`; return; }
  const P = punts();
  if (s.no_free_agents) {
    $("tab-streaming").innerHTML = `<div class="card empty">還沒有自由球員名單：請到「貼上名單」分頁，貼上 Yahoo 的自由球員頁（Players → 篩選 Free Agents），系統只會從那份名單裡推薦。</div>`;
    return;
  }
  const catName = { "FG%": "FG%", "FT%": "FT%", "3PTM": "三分", PTS: "得分", REB: "籃板", AST: "助攻", ST: "抄截", BLK: "阻攻", TO: "失誤" };
  const chip = (h, hurt) => `<span class="chip ${h.punted ? "muted" : hurt ? "hurt" : ""}">${catName[h.cat] || h.cat} ${pctStr(h.before)} → ${pctStr(h.after)}</span>`;
  const reason = (notes) => (notes || []).filter((n) => n.delta >= 2).slice(0, 2).map((n) => n.type === "return"
    ? `${esc(n.player)} 復出，上場時間少 ${Math.abs(n.delta)} 分鐘`
    : `${esc(n.player)} 缺陣，預估多打 ${n.delta} 分鐘`).join("；");
  const sorted = [...s.moves].sort((a, b) => b.after.p_win - a.after.p_win || b.after.objective - a.after.objective);
  const moves = sorted.length ? sorted.map((mv, i) => {
    const helped = mv.helped.filter((h) => !h.punted).slice(0, 3), hurt = mv.hurt.filter((h) => !h.punted).slice(0, 2);
    const why = reason(mv.add.notes);
    const alt = (mv.alt_drops || []).length ? `<div class="meta">也可以改丟：${mv.alt_drops.map((a) => `${esc(a.name)}（${objText(a.after)}）`).join("、")}</div>` : "";
    return `<div class="move">
      <div class="move-head"><div class="who">${i + 1}. 撿 <span class="add">${esc(mv.add.name)}</span>${statusBadge(mv.add.status)}　丟 <span class="drop">${esc(mv.drop.name)}</span></div>
        <div class="delta">${objDelta(mv.before, mv.after)}</div></div>
      <div class="meta">${esc(mv.add.team_tw)} · ${esc((mv.add.positions || []).join("/"))} · 預估 ${mv.add.minutes} 分鐘${mv.add.own != null ? ` · 持有率 ${Math.round(mv.add.own)}%` : ""}${mv.drop.own != null ? `；${esc(mv.drop.name)} 持有率 ${Math.round(mv.drop.own)}%` : ""}${s.daily
        ? (mv.drop_plays_target ? `；${esc(mv.drop.name)} 當天也有比賽` : `；${esc(mv.drop.name)} 當天沒有比賽`)
        : ""}</div>
      <div class="chips">${helped.length ? `<span class="chip-l">加強</span>${helped.map((h) => chip(h, false)).join("")}` : ""}${hurt.length ? `<span class="chip-l">變弱</span>${hurt.map((h) => chip(h, true)).join("")}` : ""}</div>
      ${why ? `<div class="note">${why}</div>` : ""}${alt}</div>`;
  }).join("") : `<p class="empty">自由球員裡沒有比現在名單更好的人，這週不用換。</p>`;
  const q = d.questionable || [];
  const qHtml = q.length ? `<div class="card"><h2>可能受惠（尚未確定）</h2>
      <p class="sub">下面這些主力正在每日觀察。如果他不打，同隊的這幾位自由球員上場時間會變多，可以先留意。</p>
      ${q.map((g) => `<div class="move"><div class="who"><b>${esc(g.star)}</b>${g.team_tw ? `（${esc(g.team_tw)}）` : ""}<span class="badge warn">每日觀察</span></div>
        <div class="chips">${g.beneficiaries.map((b) => `<span class="chip">${esc(b.name)}：${b.minutes_now} → ${(b.minutes_now + b.delta).toFixed(1)} 分鐘</span>`).join("")}</div></div>`).join("")}
    </div>` : "";
  const eff = s.add_effective === "same" ? "撿人當天生效" : "撿人隔天生效";
  $("tab-streaming").innerHTML = `
    <div class="card"><h2>Streaming 推薦</h2>
      ${s.daily ? `<p class="sub">沒有換人次數限制：每天 streaming。只看你選的那一天撿誰最好，之後幾天那個位置也會繼續換人，所以不比場數；只會丟名單裡最弱的 ${s.stream_slots || 3} 位。</p>
      <div class="opts daypick">${(s.days || []).map((x) => `<button class="btn ${x.date === s.target_day ? "primary" : ""}" data-day="${x.date}">${esc(x.label || x.date)}</button>`).join("")}</div>`
        : `<p class="sub">每週最多換 ${s.move_limit} 次：撿來的人會留到週末，所以看整週。</p>`}
      ${s.daily && sorted.length ? `<div class="note"><b>建議把 ${esc(sorted[0].drop.name)} 的位置拿來每天 stream</b>：本週勝率 ${pctStr(s.base.p_win)} → ${pctStr(sorted[0].after.p_win)}。
        下面是 ${esc(s.target_label || "")} 撿誰最好（差距不大時，挑你看得順眼的就好）。</div>` : ""}
      <p class="sub">目前${objText(s.base)}。下面依「換完之後的本週勝率」排序${s.daily ? `，只列 ${esc(s.target_label || "")} 有比賽的自由球員` : ""}，每位只列最好的丟人選擇（${eff}${P.size ? `；已 punt：${[...P].join("、")}` : ""}）。</p>
      ${(s.protected || []).length ? `<p class="sub">不會被建議丟掉的人（百分位數 ${s.protect_pct} 以上、ESPN 持有率 ${s.protect_own}% 以上，或你鎖定的核心球員）：${s.protected.map(esc).join("、")}。可以在「設定」調整。</p>` : ""}
      ${moves}</div>${qHtml}`;
  document.querySelectorAll("#tab-streaming [data-day]").forEach((b) => b.onclick = async () => {
    try {
      await api(`/api/settings/${encodeURIComponent(state.leagueKey)}`, { method: "POST", body: JSON.stringify({ stream_day: b.dataset.day }) });
      state.settings.stream_day = b.dataset.day;
      await loadLeague(true);
      document.querySelector('button[data-tab="streaming"]')?.click();
    } catch (e) { showError(e.message); }
  });
}

function renderAllplay() {
  const a = state.data.allplay;
  if (state.data.league.manual) { $("tab-allplay").innerHTML = `<div class="card empty">全聯盟對戰需要整個聯盟每週的成績，等 Yahoo 審核通過、連結 Yahoo 之後就能看。</div>`; return; }
  if (!a.weeks.length) { $("tab-allplay").innerHTML = `<div class="card empty">第一週還沒結束，還沒有可以比較的資料。</div>`; return; }
  const each = state.data.league.scoring_type === "each";
  const weeks = [...a.weeks].reverse().map((w) => `<tr><td class="l">第 ${w.week} 週</td><td>${w.w}-${w.l}-${w.t}</td>
      <td>${w.teams_beaten} / ${w.num_opponents} 隊</td></tr>`).join("");
  const strengths = CATS.map((c) => {
    const v = a.category_strengths[c];
    return `<tr class="${punts().has(c) ? "punted" : ""}"><td class="l">${c}</td><td><div class="bar mid"><span style="width:${Math.round((v || 0) * 100)}%"></span></div></td><td>${v == null ? "–" : pctStr(v)}</td>
      <td>${fmtCat(c, a.averages[c]?.mine)}</td><td>${fmtCat(c, a.averages[c]?.league)}</td><td>${a.averages[c] ? `第 ${a.averages[c].rank} 名` : "–"}</td></tr>`;
  }).join("");
  $("tab-allplay").innerHTML = `<div class="grid2">
    <div class="card"><h2>全聯盟對戰戰績</h2><p class="sub">每週都跟聯盟其他每一隊比一次${each ? "（每類各算，戰績以類別計）" : ""}。</p>
      <div class="kpis"><div class="kpi"><div class="v">${a.total.w}-${a.total.l}-${a.total.t}</div><div class="l">累計（勝-敗-和）</div></div></div>
      <div class="table-wrap"><table><thead><tr><th class="l">週次</th><th>戰績</th><th>贏過</th></tr></thead><tbody>${weeks}</tbody></table></div></div>
    <div class="card"><h2>各類別對全聯盟勝率</h2><p class="sub">每類贏過其他隊的比例，以及每週平均跟聯盟平均的比較。</p>
      <div class="table-wrap"><table><thead><tr><th class="l">類別</th><th>勝率</th><th></th><th>我的週平均</th><th>聯盟平均</th><th>排名</th></tr></thead>
      <tbody>${strengths}</tbody></table></div></div></div>`;
}

function renderSettings() {
  const s = state.settings, d = state.data;
  const roster = d.overview.players;
  const radio = (name, val, cur, label) => `<label><input type="radio" name="${name}" value="${val}" ${cur === val ? "checked" : ""}>${label}</label>`;
  const persistent = state.me.demo || state.me.local ? `<p class="sub">${state.me.local ? "個人模式（Colab）沒有一直開著的主機，所以不能預先計算；每次打開時當場算。" : "示範模式不能開啟持續登入。"}</p>` :
    `<label><input type="checkbox" id="persistToggle" ${state.me.persistent ? "checked" : ""}> 開啟持續登入</label>`;
  $("tab-settings").innerHTML = `<div class="card">
    <p class="sub" style="margin-top:12px">計分方式、換人次數、撿人生效時間和 punt 類別在頁面最上方。這裡是進階設定。</p>
    <div class="setting"><h3>Streaming 位置</h3>
      <p>沒有換人限制時，只考慮丟掉名單裡最弱的 <input type="number" id="ssN" min="1" max="8" value="${s.stream_slots || 3}" style="width:50px"> 位（streaming 用的位置）。</p></div>
    <div class="setting"><h3>近況比重：<span id="rwVal">${Math.round(s.recent_weight * 100)}%</span></h3><p>0% 只看整季平均，100% 只看近 14 天。</p>
      <input type="range" id="rw" min="0" max="100" step="5" value="${Math.round(s.recent_weight * 100)}"></div>
    <div class="setting"><h3>自動保護主力：百分位數 <span id="ppVal">${s.protect_pct ?? 80}</span> 以上</h3><p>這些人不會被建議丟掉。設成 0 就不保護。</p>
      <input type="range" id="pp" min="0" max="100" step="5" value="${s.protect_pct ?? 80}"></div>
    <div class="setting"><h3>持有率保護：<span id="poVal">${s.protect_own ?? 60}</span>% 以上</h3><p>ESPN 被持有率到這個以上的人（大家都會搶的球員）不會被建議丟掉。設成 0 就不看持有率。</p>
      <input type="range" id="po" min="0" max="100" step="5" value="${s.protect_own ?? 60}"></div>
    <div class="setting"><h3>核心球員</h3><p>勾選的球員不會被建議丟掉。</p>
      <div class="opts">${roster.map((p) => `<label><input type="checkbox" name="core" value="${esc(p.key)}" ${s.core_keys.includes(p.key) ? "checked" : ""}>${esc(p.name)}</label>`).join("")}</div></div>
    <div class="setting"><h3>持續登入</h3><p>開啟後，系統會加密保存你的 Yahoo 授權，每天在 waiver 處理前先幫你算好推薦，登入就能直接看。關閉時會刪除保存的授權。</p>${persistent}</div>
    <div class="setting"><button class="btn primary" id="saveSettings">儲存並重新計算</button></div></div>`;
  $("rw").oninput = (e) => { $("rwVal").textContent = `${e.target.value}%`; };
  $("pp").oninput = (e) => { $("ppVal").textContent = e.target.value; };
  $("po").oninput = (e) => { $("poVal").textContent = e.target.value; };
  $("saveSettings").onclick = saveSettings;
  const t = $("persistToggle");
  if (t) t.onchange = async () => {
    try { const r = await api("/api/persistent", { method: "POST", body: JSON.stringify({ enabled: t.checked }) }); state.me.persistent = r.persistent; }
    catch (e) { showError(e.message); t.checked = !t.checked; }
  };
}

async function saveSettings() {
  const q = (sel) => [...document.querySelectorAll(sel)];
  const body = {
    recent_weight: Number($("rw").value) / 100,
    protect_pct: Number($("pp").value),
    protect_own: Number($("po").value),
    stream_slots: Number($("ssN").value) || 3,
    core_keys: q('input[name=core]:checked').map((e) => e.value),
  };
  try {
    await api(`/api/settings/${encodeURIComponent(state.leagueKey)}`, { method: "POST", body: JSON.stringify(body) });
    await loadLeague(true);
  } catch (e) { showError(e.message); }
}

// ---------- 事件 ----------

$("tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-tab]");
  if (b) selectTab(b.dataset.tab);
});
$("leagueSelect").addEventListener("change", (e) => { state.leagueKey = e.target.value; store("fa_league", state.leagueKey); loadLeague(false); });
$("refreshBtn").addEventListener("click", () => loadLeague(true));
$("logoutBtn").addEventListener("click", async () => {
  if (state.me.local && !confirm("確定要登出 Yahoo？之後要重新取得授權碼。")) return;
  await fetch("/auth/logout", { method: "POST" }); location.href = "/";
});

init().catch((e) => showError(e.message));

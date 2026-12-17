const API = (() => {
  const q = new URLSearchParams(location.search).get("api");
  if (q) return q.replace(/\/$/, "");
  return "";
})();
const LOGIN_KEY = "discipline-write-login";

const CHECK_LABELS = {
  volume_down_yin: "放量下跌（阴线）",
  volume_down_volume: "放量下跌（量能）",
  volume_down_new_low: "放量日创阶段新低",
  bias_divergence: "BIAS 背离",
  bottom_zone: "底部区域内",
  bottom_day_volume: "底部连续放量",
  no_recent_new_low: "近几日未创新低",
  rsi_below_threshold: "RSI 低于阈值",
  rsi_rising: "RSI 抬升",
};

const REASON_HIDES_CHECKS = {
  turnover_below: [],
  recent_new_low: ["no_recent_new_low"],
  bottom_zone: ["bottom_zone"],
};

function rejectionReasonText(rejection, reason) {
  const detail = (rejection && rejection.detail) || {};
  const days = detail.no_new_low_days || (state.params && state.params.no_new_low_days) || 3;
  const labels = {
    turnover_below: "成交额不达标",
    missing_turnover: "成交额缺失，不能评估",
    short: "历史长度不够，无法计算成交额",
    recent_new_low: "近" + days + "日仍创新低",
    bottom_zone: "放量不在底部区间",
    bottom_day_volume: "底部区间成交量不足",
    volume_down_volume: "放量下跌的成交量不足",
    volume_down_not_yin: "下跌当日不是阴线",
    volume_down_not_new_low: "下跌当日没有创出新低",
    bias_divergence: "BIAS 没有背离",
    rsi_level: "RSI 没有低于低位阈值",
    rsi_rising: "RSI 没有较前一日抬升",
    insufficient_history: "历史长度不够",
  };
  const looksLikeCode = (text) => /^[a-z][a-z0-9_]*$/.test(String(text || ""));
  const labelOf = (item) => labels[item] || (looksLikeCode(item) ? "未进入观察池" : item);
  if (reason) return labelOf(reason);
  const reasons = (rejection && rejection.reasons) || [];
  if (reasons.length) return reasons.map(labelOf).join("；");
  const summary = rejection && rejection.summary;
  if (summary === "成交额均值低于门槛") return labels.turnover_below;
  if (summary === "近端仍在创新低") return labels.recent_new_low;
  if (summary && looksLikeCode(summary)) return "未进入观察池";
  return summary || "未进入观察池";
}

function riskOnAt(alert) {
  const snap = alert && alert.regime_snapshot;
  if (!snap) return null;
  if (snap.risk_on != null) return !!snap.risk_on;
  const indexGood = snap.index && snap.index.good;
  const avgGood = snap.average_price && snap.average_price.good;
  if (indexGood == null && avgGood == null) return null;
  return indexGood === true && avgGood === true;
}

function isTimeBlocked(alert) {
  return !!(alert && (alert.blocked_by_time || alert.block_reason === "time"));
}

function isMarketBlocked(alert) {
  return !!(alert && (alert.blocked_by_market || alert.block_reason === "market"));
}

function marketChipForAlert(buy, suppressed) {
  const blocked = !!(suppressed && !buy && isMarketBlocked(suppressed));
  const snap = ((blocked ? suppressed : buy) || {}).regime_snapshot || {};
  const indexGood = snap.index ? snap.index.good : null;
  const avgGood = snap.average_price ? snap.average_price.good : null;
  if (blocked) {
    if (indexGood === false && avgGood === true) {
      return { t: "触发当时上证综指未站上20日均线，被市场条件拦住", pass: false, known: true };
    }
    if (avgGood === false && indexGood === true) {
      return { t: "触发当时全A平均未站上20日均线，被市场条件拦住", pass: false, known: true };
    }
    return { t: (suppressed.block_label || "被市场条件拦住"), pass: false, known: true };
  }
  const at = riskOnAt(buy || suppressed);
  if (at != null) {
    return { t: at ? "触发当时市场偏多，允许买入提示" : "触发当时市场未同时偏多，买入被拦住", pass: at, known: true };
  }
  return { t: state.riskOn ? "当前市场偏多，允许买入提示" : "当前市场未同时偏多，暂停买入提示", pass: state.riskOn, known: true };
}

function timeChipForAlert(suppressed) {
  if (!isTimeBlocked(suppressed)) return null;
  return { t: (suppressed.block_label || "被时间条件拦住") + "，早盘金叉仅供观察", pass: false, known: true };
}

function afternoonRallyText(alert) {
  const r = alert && alert.afternoon_rally;
  if (!r) return null;
  if (!r.applicable) return "触发时尚在早盘，午后涨幅不适用。此项只供判断，不是买入门槛。";
  const stock = r.symbol_change == null
    ? "个股午后涨幅暂缺"
    : ("个股午后 " + fmtPct(r.symbol_change) + (r.label ? "，" + r.label : ""));
  const idx = r.index_change == null
    ? "上证综指午后涨幅暂缺"
    : ("上证综指午后 " + fmtPct(r.index_change) + (r.index_rallied ? "（已大涨）" : ""));
  return stock + "；" + idx + "。此项只供判断，不是买入门槛。";
}

function carryForwardText(buy) {
  const ind = buy && buy.market_snapshot && buy.market_snapshot.indicators;
  if (!ind || !ind.carry_forward) return null;
  const crossAt = ind.cross_at ? String(ind.cross_at).replace("T", " ").slice(0, 16) : "早盘";
  return "早盘金叉（" + crossAt + "）在下午窗口内仍然有效，已转为买入提示。";
}

function findPosition(symbol) {
  return (state.positions || []).find(p => p.symbol === symbol) || null;
}

function clockToMinutes(s) {
  const m = String(s || "").trim().match(/^(\d{1,2}):(\d{2})$/);
  if (!m) return null;
  return Number(m[1]) * 60 + Number(m[2]);
}

function asDate(value) {
  if (value == null || value === "") return null;
  const text = String(value).slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(text) ? text : null;
}

function sessionSources() {
  const health = state.health || {};
  const regimeBody = state.regimeBody || {};
  return [health, health.session, regimeBody, regimeBody.session, regimeBody.book]
    .filter(item => item && typeof item === "object");
}

function sessionField(keys) {
  for (const source of sessionSources()) {
    for (const key of keys) {
      if (Object.prototype.hasOwnProperty.call(source, key) && source[key] != null && source[key] !== "") {
        return source[key];
      }
    }
  }
  return undefined;
}

function warningPresent(code) {
  const warnings = (state.health && state.health.warnings) || [];
  return warnings.some(item => item && item.code === code);
}

function indexSeriesMissing() {
  if (sessionField(["index_daily_empty", "index_series_empty"]) === true) return true;
  const daily = state.indexDaily;
  if (!daily || daily.failed) return true;
  return !Array.isArray(daily.bars) || daily.bars.length === 0;
}

// The trading day is not the newest bar among stocks and 上证综指.
// Health as_of alone is not that day. The backend has to report the stock
// date, the index date, the average-price date, whether they agree, and the
// latest closed trading day. Missing any of those fails closed.
function assessBook() {
  const src = state.health || {};
  if (!src.data_source) return { kind: "connecting" };
  if (src.data_source === "sample") {
    if (state.indexDaily && !state.indexDaily.failed && Array.isArray(state.indexDaily.bars) && state.indexDaily.bars.length === 0) {
      return { kind: "incomplete", indexEmpty: true };
    }
    return { kind: "sample" };
  }
  if (src.scan_status === "not_scanned" || !src.last_scan_at) {
    return { kind: "unscanned", latest: asDate(sessionField(["latest_closed_trading_day"])) };
  }
  const stock = asDate(sessionField(["stock_as_of", "stocks_as_of"]));
  const latest = asDate(sessionField(["latest_closed_trading_day", "latest_closed_day"]));
  const agree = sessionField(["dates_agree"]);
  let index = asDate(sessionField(["index_as_of"]));
  let average = asDate(sessionField(["average_as_of", "average_price_as_of"]));
  const regime = state.regime || {};
  if (!index && regime.index) index = asDate(regime.index.as_of);
  if (!average && regime.average_price) average = asDate(regime.average_price.as_of);
  const indexEmpty = indexSeriesMissing();
  const hasFields = !!(stock && index && average && latest && (agree === true || agree === false));
  const sameDate = !!(stock && stock === index && index === average);
  if (!hasFields || agree !== true || !sameDate || indexEmpty) {
    return { kind: "incomplete", indexEmpty };
  }
  if (stock < latest) return { kind: "stale", session: stock, latest };
  if (stock !== latest) return { kind: "incomplete", indexEmpty: false };
  return { kind: "current", session: stock };
}

function bookShowsBuyPrompts() {
  if (state.loading) return false;
  const kind = assessBook().kind;
  return kind === "current" || kind === "sample";
}

function bookStatusNotes() {
  let note = "";
  if (warningPresent("history_fallback")) note += "东方财富行情受限，本次改用备用数据源。";
  if (warningPresent("universe_from_cache") && assessBook().kind !== "current") note += "本次结果来自缓存，不作为最近交易日。";
  return note;
}

function histBannerText() {
  const src = state.health || {};
  if (state.loading || !src.data_source) return "正在连接行情。系统只提示买卖，绝不会下单。";
  const book = assessBook();
  const tail = bookStatusNotes() + "系统只提示买卖，绝不会下单。";
  if (book.kind === "sample") {
    return "当前是样例数据（截至 " + (src.as_of || "—") + "），不是真实行情，不能用来做盘中决策。" + tail;
  }
  if (book.kind === "unscanned") {
    return "还没有扫描。最近已收盘交易日是 " + (book.latest || "未知") + "。数据不完整，不展示买入提示。登录后点「重新扫描」才会拉取行情。" + tail;
  }
  if (book.kind === "stale") {
    return "数据过期。股票、上证综指和平均价同为 " + book.session + "，早于最近已收盘交易日 " + book.latest + "。这次扫描不作为成功扫描，不展示买入提示。" + tail;
  }
  if (book.kind === "current") {
    return "本次扫描的交易日是 " + book.session + "，与最近已收盘交易日一致。这不是正在交易的实时盘面。" + tail;
  }
  const indexBit = book.indexEmpty ? "上证综指日线为空。" : "";
  return "数据不完整。" + indexBit + "股票、上证综指和平均价未被确认为同一个最近已收盘交易日。这次扫描不作为成功扫描，不展示买入提示。" + tail;
}

const state = {
  tab: "pool",
  selected: null,
  params: null,
  regime: null,
  regimeDetail: "",
  riskOn: false,
  pool: [],
  alerts: [],
  health: null,
  error: "",
  loading: true,
  scanning: false,
  charts: {},
  rejections: [],
  positions: [],
  regimeBody: null,
  indexDaily: null,
  poolView: "active",
  dailyFullRange: false,
  journals: JSON.parse(localStorage.getItem("discipline-journal") || "[]"),
  paramsMsg: "",
};

function $(id) { return document.getElementById(id); }

function readLogin() {
  try {
    const raw = sessionStorage.getItem(LOGIN_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || !parsed.username || !parsed.password) return null;
    return { username: String(parsed.username), password: String(parsed.password) };
  } catch {
    return null;
  }
}

function writeLogin(username, password) {
  sessionStorage.setItem(LOGIN_KEY, JSON.stringify({ username, password }));
}

function clearLogin() {
  sessionStorage.removeItem(LOGIN_KEY);
}

function encodeBasic(username, password) {
  const bytes = new TextEncoder().encode(String(username) + ":" + String(password));
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) binary += String.fromCharCode(bytes[i]);
  return btoa(binary);
}

function authHeader(login) {
  const current = login || readLogin();
  if (!current) return {};
  return { Authorization: "Basic " + encodeBasic(current.username, current.password) };
}

function writeMethod(method) {
  return ["POST", "PUT", "PATCH", "DELETE"].includes(String(method || "GET").toUpperCase());
}

async function api(path, opts = {}) {
  const method = opts.method || "GET";
  const headers = { "content-type": "application/json", ...(opts.headers || {}) };
  if (writeMethod(method) || opts.auth) Object.assign(headers, authHeader(opts.login));
  const res = await fetch(API + path, { method, body: opts.body, headers });
  const text = await res.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  if (!res.ok) {
    const error = new Error(res.status === 401
      ? "需要登录。这次没有写入。"
      : formatApiDetail(body && body.detail, text, res.status));
    error.status = res.status;
    throw error;
  }
  return body;
}

let loginWait = null;

function renderLogin() {
  const btn = $("loginBtn");
  if (!btn) return;
  const login = readLogin();
  btn.textContent = login ? ("已登录 " + login.username) : "登录后才能扫描和记录";
}

function finishLogin(ok) {
  const wait = loginWait;
  loginWait = null;
  const dialog = $("loginDialog");
  if (dialog && dialog.open) dialog.close();
  const pass = $("loginPass");
  if (pass) pass.value = "";
  if (wait) wait.resolve(!!ok);
  renderLogin();
}

function openLogin(message) {
  if (loginWait) return loginWait.promise;
  const dialog = $("loginDialog");
  const saved = readLogin();
  $("loginUser").value = saved ? saved.username : "";
  $("loginPass").value = "";
  $("loginMsg").textContent = message || "扫描、保存参数、记下买入需要登录。查看行情不需要。";
  dialog.showModal();
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  loginWait = { promise, resolve };
  return promise;
}

async function checkLogin(username, password) {
  try {
    await api("/api/session", { auth: true, login: { username, password } });
    return true;
  } catch {
    return false;
  }
}

async function ensureLogin() {
  if (readLogin()) return true;
  return openLogin("扫描、保存参数、记下买入需要登录。查看行情不需要。");
}

async function rejectIfLoggedOut(err) {
  if (!err || err.status !== 401) return false;
  clearLogin();
  state.error = "登录没有通过，这次没有写入。";
  render();
  openLogin("登录没有通过，这次没有写入。请再输入账号和口令。");
  return true;
}

async function loadAll() {
  state.loading = true;
  state.indexDaily = null;
  state.error = "";
  render();
  try {
    const health = await api("/api/health");
    state.health = health;
    // Sample may auto-scan once on a fresh process. Never auto-scan AkShare:
    // the first live pass is slow, and a failed or in-flight scan must not
    // be retried just because the page loaded.
    if (health.data_source !== "akshare" && !health.last_scan_at) {
      try { await api("/api/scan", { method: "POST", body: JSON.stringify({ refresh: false }) }); }
      catch (e) { /* still try reads */ }
    }
    const [params, regime, pool, alerts, rejections, taken] = await Promise.all([
      api("/api/params"),
      api("/api/regime"),
      api("/api/pool?status=all"),
      api("/api/alerts?type=all"),
      api("/api/rejections").catch(() => ({ rejections: [] })),
      api("/api/taken-buys").catch(() => ({ positions: [] })),
    ]);
    state.params = params;
    state.regimeBody = regime;
    state.regime = regime.regime;
    state.riskOn = !!regime.risk_on;
    state.regimeDetail = regime.detail || "";
    state.pool = pool.members || [];
    state.alerts = alerts.alerts || [];
    state.rejections = (rejections && rejections.rejections) || [];
    state.positions = (taken && taken.positions) || [];
    const indexSymbol = (regime.regime && regime.regime.index && regime.regime.index.symbol)
      || (params && params.index_symbol)
      || "000001.SH";
    try {
      const indexDaily = await api("/api/charts/" + encodeURIComponent(indexSymbol) + "/daily");
      state.indexDaily = { bars: (indexDaily && indexDaily.bars) || [], failed: false };
    } catch (e) {
      state.indexDaily = { bars: [], failed: true };
    }
    if (!state.selected || !findMember(state.selected)) {
      const first = listRows()[0];
      state.selected = first ? first.symbol : (state.pool[0] && state.pool[0].symbol) || null;
    }
    fillParams();
  } catch (err) {
    state.error = "后端接口连不上（" + API + "）：" + err.message;
  } finally {
    state.loading = false;
    render();
    if (state.selected) loadCharts(state.selected);
  }
}

function findMember(symbol) {
  return state.pool.find(m => m.symbol === symbol) || null;
}

function findRejection(symbol) {
  return (state.rejections || []).find(r => r.symbol === symbol) || null;
}

function activeMembers() {
  return state.pool.filter(m => !m.status || m.status === "active");
}

function exitedMembers() {
  return state.pool.filter(m => m.status === "exited_stage_low");
}

function formatApiDetail(detail, text, status) {
  if (Array.isArray(detail)) {
    const msgs = detail.map(d => (d && d.msg) || JSON.stringify(d)).filter(Boolean);
    if (msgs.length) return msgs.join("；");
  }
  if (typeof detail === "string" && detail) return detail;
  if (detail && typeof detail === "object") return JSON.stringify(detail);
  return text || String(status);
}

function formatYuanWan(v) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return (Number(v) / 10000).toFixed(0) + " 万";
}

function alertsFor(symbol, type) {
  return state.alerts.filter(a => a.symbol === symbol && (!type || a.alert_type === type));
}

function listRows() {
  if (state.tab === "alerts") {
    const showBuys = bookShowsBuyPrompts();
    const seen = new Set();
    const rows = [];
    for (const a of state.alerts) {
      if (a.alert_type !== "buy" && a.alert_type !== "buy_suppressed" && a.alert_type !== "sell") continue;
      if (!showBuys && a.alert_type !== "sell") continue;
      if (seen.has(a.symbol)) continue;
      seen.add(a.symbol);
      rows.push({
        symbol: a.symbol,
        name: a.name,
        member: findMember(a.symbol),
        buy: a.alert_type === "buy" ? a : null,
        suppressed: a.alert_type === "buy_suppressed" ? a : null,
        sell: a.alert_type === "sell" ? a : null,
      });
    }
    for (const a of state.alerts) {
      if (!seen.has(a.symbol)) continue;
      const row = rows.find(r => r.symbol === a.symbol);
      if (!row) continue;
      if (showBuys && a.alert_type === "buy") row.buy = a;
      if (showBuys && a.alert_type === "buy_suppressed") row.suppressed = a;
      if (a.alert_type === "sell") row.sell = a;
    }
    return rows;
  }
  if (state.tab === "pool" && state.poolView === "rejected") {
    const rows = (state.rejections || []).slice().sort((a, b) => {
      const da = (a.reasons || []).length;
      const db = (b.reasons || []).length;
      if (da !== db) return da - db;
      return String(a.symbol).localeCompare(String(b.symbol));
    });
    return rows.map(r => ({
      symbol: r.symbol,
      name: r.name,
      member: null,
      rejection: r,
      buy: null,
      suppressed: null,
    }));
  }
  const members = (state.tab === "pool" && state.poolView === "exited") ? exitedMembers() : activeMembers();
  return members.map(m => ({
    symbol: m.symbol,
    name: m.name,
    member: m,
    rejection: null,
    buy: alertsFor(m.symbol, "buy")[0] || null,
    suppressed: alertsFor(m.symbol, "buy_suppressed")[0] || null,
  }));
}

function fmtNum(v, d) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return Number(v).toFixed(d == null ? 2 : d);
}

function fmtPct(v) {
  if (v == null || Number.isNaN(Number(v))) return "";
  const n = Number(v);
  return (n >= 0 ? "+" : "") + n.toFixed(2) + "%";
}

function maDeviation(leg) {
  if (!leg || leg.close == null || !leg.ma) return null;
  return (leg.close - leg.ma) / leg.ma * 100;
}

function renderMarket() {
  const regime = state.regime;
  const index = regime && regime.index;
  const avg = regime && regime.average_price;
  const riskOn = state.riskOn;

  $("indexName").textContent = (index && index.symbol === "000001.SH") ? "上证综指" : ((index && index.symbol) || "上证综指");
  $("indexVal").textContent = index && index.close != null ? fmtNum(index.close, 2) : "—";
  const iDev = maDeviation(index);
  $("indexChg").textContent = iDev == null ? "" : "相对均线 " + fmtPct(iDev);
  $("indexVal").className = "v " + (iDev != null && iDev >= 0 ? "up" : "down");
  $("indexChg").className = "chg " + (iDev != null && iDev >= 0 ? "up" : "down");
  if (!index || index.status === "unavailable" || index.good == null) {
    $("indexPill").textContent = "数据不可用";
    $("indexPill").className = "pill off";
  } else {
    $("indexPill").textContent = index.good ? "收盘站上20日均线" : "未站上20日均线";
    $("indexPill").className = "pill " + (index.good ? "ok" : "off");
  }

  $("avgName").textContent = "全A算术平均（除ST、停牌）";
  $("avgVal").textContent = avg && avg.close != null ? fmtNum(avg.close, 2) : "—";
  const aDev = maDeviation(avg);
  $("avgChg").textContent = aDev == null ? "" : "相对均线 " + fmtPct(aDev);
  $("avgVal").className = "v " + (aDev != null && aDev >= 0 ? "up" : "down");
  $("avgChg").className = "chg " + (aDev != null && aDev >= 0 ? "up" : "down");
  if (!avg || avg.status === "unavailable" || avg.good == null) {
    $("avgPill").textContent = "数据不可用";
    $("avgPill").className = "pill off";
  } else {
    $("avgPill").textContent = avg.good ? "收盘站上20日均线" : "未站上20日均线";
    $("avgPill").className = "pill " + (avg.good ? "ok" : "off");
  }

  const book = assessBook();
  const showBuys = bookShowsBuyPrompts();
  const box = $("buyState");
  if (!showBuys) {
    box.className = "buy-state pause";
    box.textContent = "买入提示：不展示";
  } else if (riskOn) {
    box.className = "buy-state on";
    box.textContent = "买入提示：开启";
  } else {
    box.className = "buy-state pause";
    box.textContent = "买入提示：已暂停";
  }

  const hist = $("histBanner");
  if (hist) hist.textContent = histBannerText();

  const banner = $("banner");
  if (state.error) {
    banner.className = "banner show";
    banner.textContent = state.error;
  } else if (book.kind === "incomplete" || book.kind === "stale") {
    banner.className = "banner";
    banner.textContent = "";
  } else if (!riskOn && showBuys) {
    banner.className = "banner show";
    banner.textContent = state.regimeDetail || "市场条件未同时偏多（上证综指或全A平均未收在20日均线上方），观察池保持，但暂停发出买入提示。";
  } else {
    banner.className = "banner";
    banner.textContent = "";
  }

  const src = state.health || {};
  const orders = String(src.orders_enabled === false ? "false" : src.orders_enabled);
  if (state.loading) {
    $("dataSource").textContent = "正在连接接口…";
    $("foot").textContent = "正在连接行情。系统不会下单。";
  } else if (state.scanning) {
    $("dataSource").textContent = "正在扫描，拉取行情需要几分钟…";
    $("foot").textContent = "扫描进行中。系统不会下单。orders_enabled=" + orders;
  } else if (book.kind === "unscanned") {
    $("dataSource").textContent = "还没有扫描 · 最近已收盘交易日 " + (book.latest || "未知") + " · 只提示不下单";
    $("foot").textContent = "已对接 " + (API || "本页") + "。还没有扫描，不展示买入提示。登录后点「重新扫描」。系统不会下单。orders_enabled=" + orders;
  } else if (book.kind === "sample") {
    const asOf = src.as_of || "—";
    $("dataSource").textContent = "样例数据，不是真实行情 · 截至 " + asOf + " · 只提示不下单";
    $("foot").textContent = "已对接 " + (API || "本页") + "。当前是样例数据，截至 " + asOf + "。观察池、买卖提示、日K/15分钟成交量和 RSI 来自规则引擎。已按提示买入写在后端，并据此计算下一交易日盈亏。系统不会下单。orders_enabled=" + orders;
  } else if (book.kind === "current") {
    $("dataSource").textContent = "已收盘交易日 " + book.session + " · 只提示不下单";
    $("foot").textContent = "已对接 " + (API || "本页") + "。本次扫描的交易日是 " + book.session + "，与最近已收盘交易日一致。这不是正在交易的实时盘面。系统不会下单。orders_enabled=" + orders;
  } else if (book.kind === "stale") {
    $("dataSource").textContent = "数据过期 · 不作为成功扫描 · 只提示不下单";
    $("foot").textContent = "已对接 " + (API || "本页") + "。数据过期，不作为成功扫描，不展示买入提示。系统不会下单。orders_enabled=" + orders;
  } else if (book.kind === "incomplete") {
    $("dataSource").textContent = "数据不完整 · 不作为成功扫描 · 只提示不下单";
    $("foot").textContent = "已对接 " + (API || "本页") + "。数据不完整，不作为成功扫描，不展示买入提示。系统不会下单。orders_enabled=" + orders;
  } else {
    $("dataSource").textContent = "正在连接接口…";
    $("foot").textContent = "正在连接行情。系统不会下单。";
  }
}

function renderList() {
  const list = $("list");
  if (state.tab === "params") {
    $("params").classList.add("show");
    list.style.display = "none";
    $("paramsMsg").textContent = state.paramsMsg;
    return;
  }
  $("params").classList.remove("show");
  list.style.display = "block";
  updatePoolViews();

  if (state.tab === "journal") {
    const positions = (state.positions || []).map(pos => {
      const pnl = pos.pnl == null
        ? "次日盈亏尚未算出（下一交易日数据还没有）"
        : ((pos.pnl_label || "次日盈亏") + " " + fmtNum(pos.pnl, 3) + "（" + fmtPct(pos.pnl_ratio) + "）" + (pos.profitable ? "，已触发卖出提示" : ""));
      const bought = pos.bought_at ? String(pos.bought_at).replace("T", " ").slice(0, 16) : "";
      return `
      <div class="j-item">
        <div class="t">${escapeHtml(bought)}</div>
        <div><b>${escapeHtml(pos.symbol)}</b> ${escapeHtml(pos.name || "")} · ${escapeHtml(pos.label || "已按提示买入")}</div>
        <div class="meta" style="margin-top:6px;color:var(--muted)">买入价 ${escapeHtml(fmtNum(pos.price, 3))} · ${escapeHtml(pnl)}</div>
      </div>`;
    }).join("");
    const notes = state.journals.map(j => `
      <div class="j-item">
        <div class="t">${escapeHtml(j.time)}</div>
        <div><b>${escapeHtml(j.code)}</b> ${escapeHtml(j.name)} · ${escapeHtml(j.action)}</div>
        <div class="meta" style="margin-top:6px;color:var(--muted)">${escapeHtml(j.note)}</div>
      </div>
    `).join("");
    list.innerHTML = (positions + notes) || `<div class="empty">还没有执行记录</div>`;
    return;
  }

  if (state.loading) {
    list.innerHTML = `<div class="empty">正在从接口加载…</div>`;
    return;
  }
  const rows = listRows();
  if (!rows.length) {
    const hiddenBuys = state.tab === "alerts" && !bookShowsBuyPrompts()
      && (state.alerts || []).some(a => a.alert_type === "buy" || a.alert_type === "buy_suppressed");
    const emptyText = state.error
      ? "接口暂不可用"
      : (hiddenBuys ? ((assessBook().kind === "stale" ? "数据过期" : "数据不完整") + "，不展示买入提示") : "暂无记录");
    list.innerHTML = `<div class="empty">${emptyText}</div>`;
    return;
  }

  list.innerHTML = rows.map((row) => {
    const m = row.member;
    const rej = row.rejection;
    const blocked = !!(row.suppressed && !row.buy);
    const crossed = !!(row.buy || row.suppressed);
    const exited = !!(m && m.status === "exited_stage_low");
    let tag;
    if (state.tab === "alerts") {
      const chips = [];
      if (row.buy) chips.push(`<span class="chip ok">买入提示</span>`);
      if (row.sell) chips.push(`<span class="chip ok">卖出提示</span>`);
      if (row.suppressed && !row.buy) chips.push(`<span class="chip warn">${escapeHtml(row.suppressed.block_label || (isTimeBlocked(row.suppressed) ? "被时间条件拦住" : "被市场条件拦住"))}</span>`);
      else if (row.suppressed && isTimeBlocked(row.suppressed)) chips.push(`<span class="chip warn">${escapeHtml(row.suppressed.block_label || "被时间条件拦住")}</span>`);
      tag = chips.join("") || `<span class="chip">提示</span>`;
    } else if (rej) {
      tag = `<span class="chip warn">${escapeHtml(rejectionReasonText(rej))}</span>`;
    } else if (!bookShowsBuyPrompts() && (row.buy || row.suppressed)) {
      tag = `<span class="chip warn">${assessBook().kind === "stale" ? "数据过期" : "数据不完整"}</span>`;
    } else if (exited) {
      tag = `<span class="chip warn">已出池</span>`;
    } else {
      tag = `<span class="chip">剩余 ${m ? m.trading_days_remaining : "—"} 个交易日</span>`;
    }
    let meta = "";
    if (rej) {
      meta = `<span class="chip">${escapeHtml(String(rej.trade_date || ""))}</span>`;
    } else if (exited) {
      meta = `
        ${m.exited_on ? `<span class="chip">出池 ${escapeHtml(m.exited_on)}</span>` : ""}
        <span class="chip warn">跌破阶段低点</span>
        ${m.exit_close != null ? `<span class="chip">出池收盘 ${escapeHtml(fmtNum(m.exit_close, 3))}</span>` : ""}
      `;
    } else {
      meta = `
        ${m ? `<span class="chip">入池 ${escapeHtml(m.entered_on)}</span>` : ""}
        ${bookShowsBuyPrompts() && crossed ? `<span class="chip">15分钟金叉</span>` : ""}
        ${bookShowsBuyPrompts() && !crossed ? `<span class="chip">等待金叉</span>` : ""}
        ${bookShowsBuyPrompts() && blocked ? `<span class="chip warn">未发买入提示</span>` : ""}
        ${!bookShowsBuyPrompts() ? `<span class="chip warn">不展示买入提示</span>` : ""}
      `;
    }
    return `
      <button class="item ${row.symbol === state.selected ? "active" : ""}" data-symbol="${escapeHtml(row.symbol)}">
        <div class="h">
          <div><span class="code">${escapeHtml(row.symbol)}</span><span class="name">${escapeHtml(row.name)}</span></div>
          ${tag}
        </div>
        <div class="meta">${meta}</div>
      </button>
    `;
  }).join("");

  list.querySelectorAll(".item").forEach(el => {
    el.addEventListener("click", () => {
      state.selected = el.dataset.symbol;
      render();
      loadCharts(state.selected);
    });
  });
}

function renderDetail() {
  const symbol = state.selected;
  const member = symbol ? findMember(symbol) : null;
  const rejection = symbol ? findRejection(symbol) : null;
  const buy = symbol ? alertsFor(symbol, "buy")[0] : null;
  const suppressed = symbol ? alertsFor(symbol, "buy_suppressed")[0] : null;
  const sell = symbol ? alertsFor(symbol, "sell")[0] : null;
  const observe = symbol ? alertsFor(symbol, "observe")[0] : null;
  const position = symbol ? findPosition(symbol) : null;
  const snap = (member && member.market_snapshot) || (observe && observe.market_snapshot);
  const ind = (snap && snap.indicators) || (rejection && rejection.detail && rejection.detail.checks ? { checks: rejection.detail.checks, rsi: rejection.detail.rsi, rsi_prev: rejection.detail.rsi_prev } : {});
  const name = (member && member.name) || (rejection && rejection.name) || (buy && buy.name) || (suppressed && suppressed.name) || (sell && sell.name) || (observe && observe.name) || "";

  if (!symbol) {
    $("stockTitle").textContent = state.loading ? "加载中…" : "暂无标的";
    $("stockSub").textContent = state.error || "";
    $("conds").innerHTML = "";
    $("alertBox").innerHTML = "";
    return;
  }

  $("stockTitle").textContent = `${name}  ${symbol}`;
  const exited = !!(member && member.status === "exited_stage_low");
  let subParts;
  if (rejection && !member) {
    subParts = ["未进入观察池", rejection.trade_date ? "判定日 " + rejection.trade_date : ""];
  } else if (exited) {
    subParts = [
      member.entered_on ? "入池 " + member.entered_on : "",
      member.exited_on ? "出池 " + member.exited_on : "已出池",
      `阶段低点 ${fmtNum(member.stage_low, 3)}，出池收盘 ${fmtNum(member.exit_close, 3)}`,
    ];
  } else {
    subParts = [
      member ? "入池 " + member.entered_on : "",
      member ? "观察剩余 " + member.trading_days_remaining + " 个交易日" : "当前不在观察池",
      member ? `阶段低点 ${fmtNum(member.stage_low, 3)}，入池收盘 ${fmtNum(member.entry_close, 3)}` : "",
    ];
  }
  $("stockSub").textContent = subParts.filter(Boolean).join(" · ");

  const showBuys = bookShowsBuyPrompts();
  const checks = (ind && ind.checks) || {};
  const hiddenChecks = new Set();
  if (rejection && !member) {
    (rejection.reasons || []).forEach(reason => {
      (REASON_HIDES_CHECKS[reason] || []).forEach(key => hiddenChecks.add(key));
    });
  }
  const conds = Object.keys(CHECK_LABELS)
    .filter(k => !hiddenChecks.has(k))
    .map(k => ({ t: CHECK_LABELS[k], pass: !!checks[k], known: k in checks }));
  if (rejection && !member) {
    (rejection.reasons || []).forEach(reason => {
      conds.unshift({ t: rejectionReasonText(rejection, reason), pass: false, known: true });
    });
  }
  if (ind.rsi != null) {
    conds.push({ t: `入池 RSI ${fmtNum(ind.rsi, 1)}（前一日 ${fmtNum(ind.rsi_prev, 1)}）`, pass: !!checks.rsi_rising && !!checks.rsi_below_threshold, known: true });
  }
  if (rejection && rejection.detail) {
    const d = rejection.detail;
    if (d.average_turnover != null || d.min_avg_turnover != null) {
      conds.push({
        t: `近20日均成交额 ${formatYuanWan(d.average_turnover)}，门槛 ${formatYuanWan(d.min_avg_turnover)}`,
        pass: !d.below_threshold,
        known: true,
      });
    }
  }
  if ((!rejection || member) && showBuys) {
    const timeChip = timeChipForAlert(suppressed);
    if (timeChip) conds.push(timeChip);
    if (buy || isMarketBlocked(suppressed)) conds.push(marketChipForAlert(buy, suppressed));
    conds.push({ t: (buy || suppressed) ? "15分钟 5/20 均线金叉" : "15分钟尚未金叉", pass: !!(buy || suppressed), known: true });
    const rally = afternoonRallyText(buy || suppressed);
    if (rally) conds.push({ t: rally, pass: !!(buy && buy.afternoon_rally && buy.afternoon_rally.rallied), known: true });
    const carry = carryForwardText(buy);
    if (carry) conds.push({ t: carry, pass: true, known: true });
    if (position) {
      const pnl = position.pnl == null
        ? "下一交易日盈亏尚未算出"
        : ((position.pnl_label || "次日盈亏") + " " + fmtNum(position.pnl, 3) + "（" + fmtPct(position.pnl_ratio) + "）");
      conds.push({ t: (position.label || "已按提示买入") + "，买入价 " + fmtNum(position.price, 3) + "，" + pnl, pass: !!position.profitable, known: true });
    }
    if (sell) conds.push({ t: "次日浮盈卖出提示（只提示不下单）", pass: true, known: true });
  }
  $("conds").innerHTML = conds.filter(c => c.known).map(c => `<span class="cond ${c.pass ? "pass" : "fail"}">${escapeHtml(c.t)}</span>`).join("");

  const btnDid = $("btnDid");
  const btnClear = $("btnClearTaken");
  if (btnDid && btnClear) {
    if (!showBuys) {
      btnDid.hidden = true;
      btnClear.hidden = true;
    } else if (position) {
      btnDid.hidden = true;
      btnClear.hidden = false;
    } else {
      btnDid.hidden = !buy;
      btnClear.hidden = true;
    }
  }

  const alertBox = $("alertBox");
  const boxes = [];
  if (rejection && !member) {
    boxes.push(`<div class="cond fail" style="display:inline-block">未进入观察池：${escapeHtml(rejectionReasonText(rejection))}。</div>`);
  } else if (exited) {
    boxes.push(`<div class="cond fail" style="display:inline-block">已出池：收盘跌破入池时的阶段低点（出池收盘 ${escapeHtml(fmtNum(member.exit_close, 3))}，阶段低点 ${escapeHtml(fmtNum(member.stage_low, 3))}）。</div>`);
  }
  if (!showBuys && (buy || suppressed || member)) {
    const label = assessBook().kind === "stale" ? "数据过期" : "数据不完整";
    boxes.push(`<div class="cond fail" style="display:inline-block">${label}，不展示买入提示。</div>`);
  }
  if (showBuys && buy) {
    boxes.push(`<div class="cond pass" style="display:inline-block">买入提示：池内标的在买入窗口内的 15 分钟金叉已触发（规则 ${escapeHtml(buy.rule_id)}）。这是触发当时的快照，不是当前盘面，系统不会下单。</div>`);
  }
  if (showBuys && suppressed) {
    const label = suppressed.block_label || (isTimeBlocked(suppressed) ? "被时间条件拦住" : "被市场条件拦住");
    if (isTimeBlocked(suppressed)) {
      boxes.push(`<div class="cond fail" style="display:inline-block">另有一条记录：不是没有信号，而是${escapeHtml(label)}，早盘金叉仅供观察。窗口内若金叉仍有效，会再发买入提示。</div>`);
    } else if (!buy) {
      boxes.push(`<div class="cond fail" style="display:inline-block">未发出买入提示：不是没有信号，而是${escapeHtml(label)}。市场转好且再次出现买点后才会提示。</div>`);
    }
  }
  if (sell) {
    const ind = (sell.market_snapshot && sell.market_snapshot.indicators) || {};
    const pnlBit = ind.pnl != null ? "次日盈亏 " + fmtNum(ind.pnl, 3) + "（" + fmtPct(ind.pnl_ratio) + "）" : "次日已出现浮盈";
    boxes.push(`<div class="cond pass" style="display:inline-block">卖出提示：已按提示买入的标的在下一交易日浮盈（${escapeHtml(pnlBit)}，规则 ${escapeHtml(sell.rule_id)}）。只提示，不下单。</div>`);
  }
  if (!boxes.length) {
    boxes.push(`<div class="cond" style="display:inline-block">仍在观察：等待买入窗口内 15 分钟快均线上穿慢均线。</div>`);
  }
  alertBox.innerHTML = boxes.join(" ");


  const cached = state.charts[symbol];
  if (cached) {
    drawDaily(member, cached.daily);
    drawMinute(member, buy || suppressed, cached.intraday);
  }
}

async function loadCharts(symbol) {
  if (!symbol) return;
  try {
    const period = state.params && state.params.rsi_period;
    const q = period ? ("?rsi_period=" + period) : "";
    const [daily, intraday] = await Promise.all([
      api("/api/charts/" + encodeURIComponent(symbol) + "/daily" + q),
      api("/api/charts/" + encodeURIComponent(symbol) + "/15m" + q),
    ]);
    state.charts[symbol] = { daily, intraday };
    if (state.selected === symbol && state.tab !== "params" && state.tab !== "journal") {
      const member = findMember(symbol);
      const buy = alertsFor(symbol, "buy")[0];
      const suppressed = alertsFor(symbol, "buy_suppressed")[0];
      drawDaily(member, daily);
      drawMinute(member, buy || suppressed, intraday);
    }
  } catch (err) {
    if (state.selected === symbol) {
      $("alertBox").insertAdjacentHTML("beforeend", `<div class="cond fail" style="display:inline-block;margin-left:8px">K线读取失败：${escapeHtml(err.message)}</div>`);
    }
  }
}

function mapBars(bars) {
  return (bars || []).map(b => ({
    o: b.open, h: b.high, l: b.low, c: b.close,
    vol: b.volume, rsi: b.rsi,
    date: b.trade_date, end: b.end_time,
  }));
}

function markVolumeDays(bars, member) {
  const snap = member && member.market_snapshot;
  const ind = snap && snap.indicators;
  if (!ind) return bars;
  const dumpDate = ind.volume_down && ind.volume_down.trade_date;
  const bottomDates = new Set((ind.bottom_days || []).map(d => d.trade_date));
  const newLow = !!(ind.volume_down && ind.volume_down.is_new_low);
  const biasDiv = !!(ind.checks && ind.checks.bias_divergence);
  return bars.map(b => ({
    ...b,
    dump: !!(dumpDate && b.date === dumpDate),
    bottom: bottomDates.has(b.date),
    newLow: !!(dumpDate && b.date === dumpDate && newLow),
    biasDiv: !!(dumpDate && b.date === dumpDate && biasDiv),
  }));
}

function ma(arr, p, key = "c") {
  return arr.map((_, i) => {
    if (i + 1 < p) return null;
    let s = 0;
    for (let j = i - p + 1; j <= i; j++) s += arr[j][key];
    return s / p;
  });
}

function rsi(bars, period) {
  const out = new Array(bars.length).fill(null);
  if (bars.length <= period) return out;
  let gain = 0, loss = 0;
  for (let i = 1; i <= period; i++) {
    const d = bars[i].c - bars[i - 1].c;
    if (d >= 0) gain += d; else loss -= d;
  }
  let avgG = gain / period, avgL = loss / period;
  out[period] = avgL === 0 ? 100 : 100 - 100 / (1 + avgG / avgL);
  for (let i = period + 1; i < bars.length; i++) {
    const d = bars[i].c - bars[i - 1].c;
    const g = d > 0 ? d : 0;
    const l = d < 0 ? -d : 0;
    avgG = (avgG * (period - 1) + g) / period;
    avgL = (avgL * (period - 1) + l) / period;
    out[i] = avgL === 0 ? 100 : 100 - 100 / (1 + avgG / avgL);
  }
  return out;
}

function rsiLine(bars, period) {
  if (bars.some(b => b.rsi != null)) return bars.map(b => (b.rsi == null ? null : b.rsi));
  return rsi(bars, period);
}

function drawCandle(canvas, bars, opts = {}) {
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 700;
  const h = opts.height || 280;
  canvas.width = Math.floor(w * dpr);
  canvas.height = Math.floor(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = "#0d131a";
  ctx.fillRect(0, 0, w, h);

  if (!bars || !bars.length) {
    ctx.fillStyle = "#8a98a8";
    ctx.font = "13px sans-serif";
    ctx.fillText("没有可用的K线", 16, 28);
    return;
  }

  const gap = 8;
  const volH = opts.volume ? 58 : 0;
  const rsiH = opts.rsi ? 72 : 0;
  const stack = (volH ? volH + gap : 0) + (rsiH ? rsiH + gap : 0);
  const pad = { l: 8, r: 52, t: 16, b: 8 + stack };
  const cw = w - pad.l - pad.r;
  const ch = h - pad.t - pad.b;
  const volTop = pad.t + ch + gap;
  const rsiTop = h - 8 - rsiH;
  const highs = bars.map(b => b.h);
  const lows = bars.map(b => b.l);
  let min = Math.min(...lows);
  let max = Math.max(...highs);
  if (opts.focusRecent) {
    const recent = bars.slice(-Math.min(bars.length, opts.focusRecent));
    max = Math.max(...recent.map(b => b.h));
    min = Math.min(...recent.map(b => b.l), min);
    if (opts.zone) {
      min = Math.min(min, opts.zone.low);
      max = Math.max(max, opts.zone.high);
    }
    const padSpan = (max - min) || 1;
    min -= padSpan * 0.08;
    max += padSpan * 0.12;
  }
  const span = max - min || 1;
  const x = i => pad.l + (i + 0.5) * (cw / bars.length);
  const y = v => pad.t + (max - v) / span * ch;
  const slot = cw / bars.length;
  const bw = Math.max(3, Math.min(slot * 0.7, slot - 1.5));

  ctx.strokeStyle = "#22303c";
  ctx.lineWidth = 1;
  for (let g = 0; g < 4; g++) {
    const gy = pad.t + ch * g / 3;
    ctx.beginPath(); ctx.moveTo(pad.l, gy); ctx.lineTo(w - pad.r, gy); ctx.stroke();
  }

  if (opts.zone) {
    const { low, high } = opts.zone;
    ctx.fillStyle = "rgba(224,176,74,0.22)";
    ctx.fillRect(pad.l, y(high), cw, Math.max(2, y(low) - y(high)));
    ctx.strokeStyle = "rgba(224,176,74,0.8)";
    ctx.setLineDash([4, 3]);
    ctx.beginPath(); ctx.moveTo(pad.l, y(high)); ctx.lineTo(w - pad.r, y(high)); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(pad.l, y(low)); ctx.lineTo(w - pad.r, y(low)); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#e0b04a";
    ctx.font = "12px sans-serif";
    const pct = state.params ? (state.params.bottom_zone_ratio * 100).toFixed(0) : "10";
    const labelY = Math.max(pad.t + 12, y(high) - 8);
    ctx.fillText("底部区域（阶段低点上方" + pct + "%）", pad.l + 8, labelY);
  }

  ctx.save();
  ctx.beginPath();
  ctx.rect(pad.l, pad.t, cw, ch);
  ctx.clip();
  bars.forEach((b, i) => {
    const up = b.c >= b.o;
    const color = up ? "#ef5350" : "#26a69a";
    const yh = y(b.h);
    const yl = y(b.l);
    const yo = y(b.o);
    const yc = y(b.c);
    const top = Math.min(yo, yc);
    const bot = Math.max(yo, yc);
    const bh = Math.max(4, bot - top);
    const bodyTop = (bot - top) < 4 ? (top + bot) / 2 - 2 : top;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    ctx.moveTo(x(i), yh);
    ctx.lineTo(x(i), yl);
    ctx.stroke();
    ctx.fillRect(x(i) - bw / 2, bodyTop, bw, bh);
    ctx.strokeRect(x(i) - bw / 2, bodyTop, bw, bh);
    ctx.lineWidth = 1;
  });
  ctx.restore();

  if (opts.maFast || opts.maSlow) {
    const drawMa = (arr, color) => {
      ctx.strokeStyle = color; ctx.lineWidth = 1.2; ctx.beginPath();
      let start = false;
      arr.forEach((v, i) => {
        if (v == null) return;
        if (!start) { ctx.moveTo(x(i), y(v)); start = true; }
        else ctx.lineTo(x(i), y(v));
      });
      ctx.stroke();
    };
    if (opts.maFast) drawMa(opts.maFast, "#e0b04a");
    if (opts.maSlow) drawMa(opts.maSlow, "#5b9fd6");
  }

  (opts.marks || []).forEach(m => {
    ctx.fillStyle = m.color;
    ctx.font = "12px sans-serif";
    const dy = m.dy == null ? 0 : m.dy;
    ctx.fillText(m.text, Math.max(pad.l, x(m.i) - 22), y(bars[m.i].h) - 10 + dy);
  });

  if (opts.volume) {
    const maxV = Math.max(...bars.map(b => b.vol || 0)) || 1;
    const vy = v => volTop + volH - (v / maxV) * (volH - 14);
    ctx.strokeStyle = "#22303c";
    ctx.beginPath(); ctx.moveTo(pad.l, volTop); ctx.lineTo(w - pad.r, volTop); ctx.stroke();
    bars.forEach((b, i) => {
      ctx.fillStyle = (b.dump || b.bottom) ? "rgba(224,176,74,0.8)" : ((b.c >= b.o) ? "rgba(239,83,80,0.55)" : "rgba(38,166,154,0.55)");
      const vh = Math.max(1, (volTop + volH) - vy(b.vol || 0));
      ctx.fillRect(x(i) - bw / 2, vy(b.vol || 0), bw, vh);
    });
    ctx.fillStyle = "#8a98a8";
    ctx.font = "11px sans-serif";
    ctx.textAlign = "left";
    ctx.fillText("成交量", pad.l + 4, volTop + 12);
  }

  if (opts.rsi) {
    const period = opts.rsiPeriod || 14;
    const line = opts.rsiValues || rsiLine(bars, period);
    const low = opts.rsiLow != null ? opts.rsiLow : 30;
    const ry = v => rsiTop + (100 - v) / 100 * rsiH;
    ctx.strokeStyle = "#22303c";
    ctx.beginPath(); ctx.moveTo(pad.l, rsiTop); ctx.lineTo(w - pad.r, rsiTop); ctx.stroke();
    ctx.setLineDash([3, 3]);
    ctx.strokeStyle = "rgba(224,176,74,0.45)";
    ctx.beginPath(); ctx.moveTo(pad.l, ry(low)); ctx.lineTo(w - pad.r, ry(low)); ctx.stroke();
    ctx.strokeStyle = "rgba(138,152,168,0.35)";
    ctx.beginPath(); ctx.moveTo(pad.l, ry(70)); ctx.lineTo(w - pad.r, ry(70)); ctx.stroke();
    ctx.setLineDash([]);
    ctx.strokeStyle = "#c792ea";
    ctx.lineWidth = 1.3;
    ctx.beginPath();
    let started = false;
    line.forEach((v, i) => {
      if (v == null) return;
      if (!started) { ctx.moveTo(x(i), ry(v)); started = true; }
      else ctx.lineTo(x(i), ry(v));
    });
    ctx.stroke();
    ctx.lineWidth = 1;
    const last = [...line].reverse().find(v => v != null);
    ctx.fillStyle = "#c792ea";
    ctx.font = "11px sans-serif";
    ctx.textAlign = "left";
    ctx.fillText("RSI(" + period + ")", pad.l + 4, rsiTop + 12);
    ctx.fillStyle = "#e0b04a";
    ctx.fillText("低位 " + low, pad.l + 70, rsiTop + 12);
    ctx.fillStyle = "#8a98a8";
    ctx.textAlign = "right";
    ctx.fillText("70", w - 6, ry(70) + 3);
    ctx.fillText(String(low), w - 6, ry(low) + 3);
    if (last != null) {
      ctx.fillStyle = "#c792ea";
      ctx.fillText(last.toFixed(1), w - 6, rsiTop + 12);
    }
    ctx.textAlign = "left";
  }

  ctx.fillStyle = "#8a98a8";
  ctx.font = "11px sans-serif";
  ctx.textAlign = "right";
  ctx.fillText(max.toFixed(2), w - 6, pad.t + 8);
  ctx.fillText(min.toFixed(2), w - 6, pad.t + ch);
  ctx.textAlign = "left";
  if (opts.focusRecent) {
    const fullHigh = Math.max(...highs);
    if (fullHigh > max + 1e-9) {
      ctx.fillStyle = "#e0b04a";
      ctx.font = "11px sans-serif";
      ctx.fillText("前高 " + fullHigh.toFixed(2) + " 已超出图顶，可切换看全区间", pad.l + 8, pad.t + 12);
    }
  }
}

function drawDaily(member, daily) {
  const canvas = $("dailyChart");
  if (!daily || !daily.bars || !daily.bars.length) {
    drawCandle(canvas, [], { height: 400 });
    return;
  }
  let bars = markVolumeDays(mapBars(daily.bars), member);
  if (bars.length > 60) bars = bars.slice(-60);
  const marks = [];
  bars.forEach((b, i) => {
    if (b.dump) {
      marks.push({ i, text: "放量下跌", color: "#e0b04a", dy: 0 });
      marks.push({ i, text: "跌势", color: "#e0b04a", dy: -14 });
      if (b.biasDiv) marks.push({ i, text: "乖离背离", color: "#c792ea", dy: -28 });
    }
    if (b.bottom && (i === 0 || !bars[i - 1].bottom)) marks.push({ i, text: "底部放量", color: "#e0b04a", dy: 0 });
  });
  const stageLow = member && member.stage_low;
  const ratio = (state.params && state.params.bottom_zone_ratio) || 0.1;
  const zone = stageLow != null ? { low: stageLow, high: stageLow * (1 + ratio) } : null;
  const p = state.params || {};
  const rangeBtn = $("dailyRangeBtn");
  if (rangeBtn) rangeBtn.textContent = state.dailyFullRange ? "看底部" : "看全区间";
  drawCandle(canvas, bars, {
    height: 400, volume: true, rsi: true,
    focusRecent: state.dailyFullRange ? 0 : 20,
    rsiPeriod: daily.rsi_period || p.rsi_period || 14,
    rsiLow: p.rsi_threshold != null ? p.rsi_threshold : 30,
    rsiValues: rsiLine(bars, daily.rsi_period || 14),
    zone, marks,
  });
}

function drawMinute(member, buyAlert, intraday) {
  const canvas = $("minChart");
  if (!intraday || !intraday.bars || !intraday.bars.length) {
    drawCandle(canvas, [], { height: 400 });
    return;
  }
  const p = state.params || {};
  const bars = mapBars(intraday.bars);
  const fast = p.buy_fast_period || 5;
  const slow = p.buy_slow_period || 20;
  const ma5 = ma(bars, fast);
  const ma20 = ma(bars, slow);
  const marks = [];
  for (let i = 1; i < bars.length; i++) {
    if (ma5[i] != null && ma20[i] != null && ma5[i - 1] != null && ma20[i - 1] != null
      && ma5[i - 1] <= ma20[i - 1] && ma5[i] > ma20[i]) {
      marks.push({ i, text: "5/20金叉", color: "#ef5350" });
    }
  }
  drawCandle(canvas, bars, {
    height: 400, volume: true, rsi: true,
    rsiPeriod: intraday.rsi_period || p.rsi_period || 14,
    rsiLow: p.rsi_threshold != null ? p.rsi_threshold : 30,
    rsiValues: rsiLine(bars, intraday.rsi_period || 14),
    maFast: ma5, maSlow: ma20, marks,
  });
}

function fillParams() {
  const p = state.params;
  if (!p) return;
  $("p_avgAmountWan").value = p.min_avg_turnover / 10000;
  $("p_volMult").value = p.volume_multiplier;
  $("p_bottomPct").value = p.bottom_zone_ratio * 100;
  $("p_bottomVolDays").value = p.consecutive_bottom_days;
  $("p_rsiLow").value = p.rsi_threshold;
  $("p_rsiPeriod").value = p.rsi_period;
  $("p_newLowDays").value = p.new_low_lookback;
  $("p_noNewLowDays").value = p.no_new_low_days;
  $("p_poolDays").value = p.pool_ttl_trading_days;
  $("p_maFast").value = p.buy_fast_period;
  $("p_maSlow").value = p.buy_slow_period;
  if ($("p_buyStart")) $("p_buyStart").value = p.buy_window_start || "13:00";
  if ($("p_buyEnd")) $("p_buyEnd").value = p.buy_window_end || "15:00";
  if ($("p_rallyPct")) $("p_rallyPct").value = p.afternoon_rally_threshold != null ? p.afternoon_rally_threshold * 100 : 1;
  if ($("p_rallyBase")) $("p_rallyBase").value = p.afternoon_rally_baseline || "11:30";
  if ($("p_sellMinPct")) $("p_sellMinPct").value = p.sell_min_profit_ratio != null ? p.sell_min_profit_ratio * 100 : 0;
  $("p_techEtfs").value = (p.tech_etfs || []).join("\n");
}

function readParamPatch() {
  const num = id => Number($(id).value);
  return {
    min_avg_turnover: num("p_avgAmountWan") * 10000,
    volume_multiplier: num("p_volMult"),
    bottom_zone_ratio: num("p_bottomPct") / 100,
    consecutive_bottom_days: num("p_bottomVolDays"),
    rsi_threshold: num("p_rsiLow"),
    rsi_period: num("p_rsiPeriod"),
    new_low_lookback: num("p_newLowDays"),
    no_new_low_days: num("p_noNewLowDays"),
    pool_ttl_trading_days: num("p_poolDays"),
    buy_fast_period: num("p_maFast"),
    buy_slow_period: num("p_maSlow"),
    buy_window_start: $("p_buyStart") ? $("p_buyStart").value.trim() : undefined,
    buy_window_end: $("p_buyEnd") ? $("p_buyEnd").value.trim() : undefined,
    afternoon_rally_threshold: $("p_rallyPct") ? num("p_rallyPct") / 100 : undefined,
    afternoon_rally_baseline: $("p_rallyBase") ? $("p_rallyBase").value.trim() : undefined,
    sell_min_profit_ratio: $("p_sellMinPct") ? num("p_sellMinPct") / 100 : undefined,
    tech_etfs: $("p_techEtfs").value.split(/[\n,，]/).map(s => s.trim()).filter(Boolean),
  };
}

async function saveParams() {
  if (!(await ensureLogin())) return;
  const patch = readParamPatch();
  if (!(patch.rsi_threshold > 0)) {
    state.paramsMsg = "RSI 低位阈值必须大于 0，未提交。";
    renderList();
    return;
  }
  if (!(patch.buy_fast_period < patch.buy_slow_period)) {
    state.paramsMsg = "快均线周期必须短于慢均线，未提交。";
    renderList();
    return;
  }
  const startMin = clockToMinutes(patch.buy_window_start);
  const endMin = clockToMinutes(patch.buy_window_end);
  if (startMin == null || endMin == null || !(startMin < endMin)) {
    state.paramsMsg = "买入窗口开始必须早于结束，格式为 HH:MM，未提交。";
    renderList();
    return;
  }
  state.paramsMsg = "正在保存并重算…";
  renderList();
  try {
    const body = await api("/api/params", { method: "PUT", body: JSON.stringify(patch) });
    state.params = body.params;
    state.paramsMsg = "已保存。观察池 " + (body.scan && body.scan.pool_active) + " 只，买入提示 " + (body.scan && body.scan.buy_alerts) + " 条。";
    fillParams();
    await loadAll();
  } catch (err) {
    if (await rejectIfLoggedOut(err)) {
      state.paramsMsg = "保存失败：需要登录。这次没有写入。";
      renderList();
      return;
    }
    state.paramsMsg = "保存失败：" + err.message;
    renderList();
  }
}

function appendLocalNote(symbol, action, note) {
  const member = findMember(symbol);
  const buy = alertsFor(symbol, "buy")[0];
  const name = (member && member.name) || (buy && buy.name) || symbol;
  const now = new Date();
  const time = `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,"0")}-${String(now.getDate()).padStart(2,"0")} ${String(now.getHours()).padStart(2,"0")}:${String(now.getMinutes()).padStart(2,"0")}`;
  state.journals.unshift({ time, code: symbol, name, action, note });
  localStorage.setItem("discipline-journal", JSON.stringify(state.journals));
}

async function recordTakenBuy() {
  const symbol = state.selected;
  if (!symbol) return;
  const buy = alertsFor(symbol, "buy")[0];
  if (!buy) return;
  if (!(await ensureLogin())) return;
  try {
    await api("/api/taken-buys", { method: "POST", body: JSON.stringify({ symbol, alert_id: buy.id }) });
    appendLocalNote(symbol, "已按提示买入（只记录，系统不下单）", "已写入后端，次日盈亏按下一交易日计算。");
    await loadAll();
  } catch (err) {
    if (await rejectIfLoggedOut(err)) return;
    state.error = "记录买入失败：" + err.message;
    render();
  }
}

async function clearTakenBuy() {
  const symbol = state.selected;
  if (!symbol) return;
  if (!(await ensureLogin())) return;
  try {
    await api("/api/taken-buys/" + encodeURIComponent(symbol), { method: "DELETE" });
    appendLocalNote(symbol, "已撤销买入记录", "对应的次日卖出提示一并清除。");
    await loadAll();
  } catch (err) {
    if (await rejectIfLoggedOut(err)) return;
    state.error = "撤销记录失败：" + err.message;
    render();
  }
}

function markJournal(did) {
  const symbol = state.selected;
  if (!symbol) return;
  if (did) {
    recordTakenBuy();
    return;
  }
  const buy = alertsFor(symbol, "buy")[0];
  appendLocalNote(symbol, "未按纪律执行", buy
    ? "当时有买入提示，但未按提示买入。"
    : "记录时没有可执行的买入提示。");
  state.tab = "journal";
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.tab === "journal"));
  render();
}

function escapeHtml(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function updatePoolViews() {
  const box = $("poolViews");
  if (!box) return;
  const isPool = state.tab === "pool";
  box.classList.toggle("show", isPool);
  const counts = {
    active: activeMembers().length,
    exited: exitedMembers().length,
    rejected: (state.rejections || []).length,
  };
  const labels = { active: "在池", exited: "已出池", rejected: "未进池" };
  box.querySelectorAll(".subtab").forEach(btn => {
    const view = btn.dataset.view;
    btn.classList.toggle("active", state.poolView === view);
    btn.textContent = labels[view] + (counts[view] ? " " + counts[view] : "");
  });
}

function render() {
  renderLogin();
  renderMarket();
  renderList();
  if (state.tab !== "params" && state.tab !== "journal") renderDetail();
}

function init() {
  document.querySelectorAll(".tab").forEach(tab => {
    tab.addEventListener("click", () => {
      state.tab = tab.dataset.tab;
      document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t === tab));
      const rows = (state.tab === "params" || state.tab === "journal") ? [] : listRows();
      if (rows.length && !rows.some(r => r.symbol === state.selected)) state.selected = rows[0].symbol;
      render();
      if (state.selected && state.tab !== "params" && state.tab !== "journal") loadCharts(state.selected);
    });
  });
  document.querySelectorAll("#poolViews .subtab").forEach(btn => {
    btn.addEventListener("click", () => {
      state.poolView = btn.dataset.view;
      const rows = listRows();
      if (rows.length && !rows.some(r => r.symbol === state.selected)) state.selected = rows[0].symbol;
      render();
      if (state.selected && state.tab === "pool") loadCharts(state.selected);
    });
  });
  $("scanBtn").addEventListener("click", async () => {
    if (!(await ensureLogin())) return;
    state.error = "";
    state.scanning = true;
    $("scanBtn").disabled = true;
    render();
    try {
      await api("/api/scan", { method: "POST", body: JSON.stringify({ refresh: true }) });
      state.scanning = false;
      await loadAll();
    } catch (err) {
      state.scanning = false;
      if (!(await rejectIfLoggedOut(err))) {
        state.error = "扫描失败：" + err.message;
        render();
      }
    } finally {
      $("scanBtn").disabled = false;
    }
  });
  $("loginBtn").addEventListener("click", () => openLogin());
  $("loginForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const username = $("loginUser").value.trim();
    const password = $("loginPass").value;
    if (!username || !password) {
      $("loginMsg").textContent = "请填写账号和口令。";
      return;
    }
    $("loginMsg").textContent = "正在核对…";
    $("loginSubmit").disabled = true;
    const ok = await checkLogin(username, password);
    $("loginSubmit").disabled = false;
    if (!ok) {
      $("loginMsg").textContent = "没有通过。账号或口令不对，或服务器还没有配置写入账号。口令没有被保存。";
      $("loginPass").value = "";
      return;
    }
    writeLogin(username, password);
    finishLogin(true);
  });
  $("loginCancel").addEventListener("click", () => {
    if ($("loginDialog").open) $("loginDialog").close();
  });
  $("logoutBtn").addEventListener("click", () => {
    clearLogin();
    if ($("loginDialog").open) $("loginDialog").close();
    renderLogin();
  });
  $("loginDialog").addEventListener("close", () => {
    if (!loginWait) return;
    const wait = loginWait;
    loginWait = null;
    $("loginPass").value = "";
    wait.resolve(false);
    renderLogin();
  });
  $("btnDid").addEventListener("click", () => markJournal(true));
  $("btnClearTaken").addEventListener("click", () => clearTakenBuy());
  $("btnSkip").addEventListener("click", () => markJournal(false));
  $("saveParams").addEventListener("click", () => saveParams());
  $("dailyRangeBtn").addEventListener("click", () => {
    state.dailyFullRange = !state.dailyFullRange;
    if (state.tab !== "params" && state.tab !== "journal") renderDetail();
  });
  window.addEventListener("resize", () => {
    if (state.tab !== "params" && state.tab !== "journal") renderDetail();
  });
  loadAll();
}

init();

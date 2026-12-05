const API = "http://127.0.0.1:8741";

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
  charts: {},
  journals: JSON.parse(localStorage.getItem("discipline-journal") || "[]"),
  paramsMsg: "",
};

function $(id) { return document.getElementById(id); }

async function api(path, opts = {}) {
  const res = await fetch(API + path, {
    ...opts,
    headers: { "content-type": "application/json", ...(opts.headers || {}) },
  });
  const text = await res.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  if (!res.ok) {
    const detail = body && body.detail ? JSON.stringify(body.detail) : text || res.status;
    throw new Error(detail);
  }
  return body;
}

async function loadAll() {
  state.loading = true;
  state.error = "";
  render();
  try {
    const health = await api("/api/health");
    state.health = health;
    if (!health.last_scan_at || health.pool_active === 0 && !health.as_of) {
      try { await api("/api/scan", { method: "POST", body: JSON.stringify({ refresh: false }) }); }
      catch (e) { /* still try reads */ }
    }
    const [params, regime, pool, alerts] = await Promise.all([
      api("/api/params"),
      api("/api/regime"),
      api("/api/pool?status=active"),
      api("/api/alerts?type=all"),
    ]);
    state.params = params;
    state.regime = regime.regime;
    state.riskOn = !!regime.risk_on;
    state.regimeDetail = regime.detail || "";
    state.pool = pool.members || [];
    state.alerts = alerts.alerts || [];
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

function alertsFor(symbol, type) {
  return state.alerts.filter(a => a.symbol === symbol && (!type || a.alert_type === type));
}

function listRows() {
  if (state.tab === "alerts") {
    const seen = new Set();
    const rows = [];
    for (const a of state.alerts) {
      if (a.alert_type !== "buy" && a.alert_type !== "buy_suppressed") continue;
      if (seen.has(a.symbol)) continue;
      seen.add(a.symbol);
      rows.push({
        symbol: a.symbol,
        name: a.name,
        member: findMember(a.symbol),
        buy: a.alert_type === "buy" ? a : null,
        suppressed: a.alert_type === "buy_suppressed" ? a : null,
      });
    }
    for (const a of state.alerts) {
      if (!seen.has(a.symbol)) continue;
      const row = rows.find(r => r.symbol === a.symbol);
      if (a.alert_type === "buy") row.buy = a;
      if (a.alert_type === "buy_suppressed") row.suppressed = a;
    }
    return rows;
  }
  return state.pool.map(m => ({
    symbol: m.symbol,
    name: m.name,
    member: m,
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

  const box = $("buyState");
  if (riskOn) {
    box.className = "buy-state on";
    box.textContent = "买入提示：开启";
  } else {
    box.className = "buy-state pause";
    box.textContent = "买入提示：已暂停";
  }

  const banner = $("banner");
  if (state.error) {
    banner.className = "banner show";
    banner.textContent = state.error;
  } else if (!riskOn) {
    banner.className = "banner show";
    banner.textContent = state.regimeDetail || "市场条件未同时偏多（上证综指或全A平均未收在20日均线上方），观察池保持，但暂停发出买入提示。";
  } else {
    banner.className = "banner";
    banner.textContent = "";
  }

  const src = state.health || {};
  const asOf = src.as_of || (regime && regime.index && regime.index.as_of) || "—";
  const source = src.data_source === "sample" ? "后端 sample 样本数据" : (src.data_source || "后端接口");
  $("dataSource").textContent = source + " · 截至 " + asOf;
  $("foot").textContent = "已对接 " + API + "。观察池、买入提示、日K/15分钟成交量和 RSI 来自规则引擎（当前是 " + source + "）。复盘记录只保存在本机。系统不会下单。orders_enabled=" + String(src.orders_enabled === false ? "false" : src.orders_enabled);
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

  if (state.tab === "journal") {
    list.innerHTML = state.journals.map(j => `
      <div class="j-item">
        <div class="t">${escapeHtml(j.time)}</div>
        <div><b>${escapeHtml(j.code)}</b> ${escapeHtml(j.name)} · ${escapeHtml(j.action)}</div>
        <div class="meta" style="margin-top:6px;color:var(--muted)">${escapeHtml(j.note)}</div>
      </div>
    `).join("") || `<div class="empty">还没有执行记录</div>`;
    return;
  }

  if (state.loading) {
    list.innerHTML = `<div class="empty">正在从接口加载…</div>`;
    return;
  }
  const rows = listRows();
  if (!rows.length) {
    list.innerHTML = `<div class="empty">${state.error ? "接口暂不可用" : "暂无记录"}</div>`;
    return;
  }

  list.innerHTML = rows.map((row) => {
    const m = row.member;
    const blocked = !!(row.suppressed && !row.buy);
    const crossed = !!(row.buy || row.suppressed);
    const tag = state.tab === "alerts"
      ? (row.buy ? `<span class="chip ok">买入提示</span>` : `<span class="chip warn">${escapeHtml((row.suppressed && row.suppressed.block_label) || "被市场条件拦住")}</span>`)
      : `<span class="chip">剩余 ${m ? m.trading_days_remaining : "—"} 个交易日</span>`;
    return `
      <button class="item ${row.symbol === state.selected ? "active" : ""}" data-symbol="${escapeHtml(row.symbol)}">
        <div class="h">
          <div><span class="code">${escapeHtml(row.symbol)}</span><span class="name">${escapeHtml(row.name)}</span></div>
          ${tag}
        </div>
        <div class="meta">
          ${m ? `<span class="chip">入池 ${escapeHtml(m.entered_on)}</span>` : ""}
          ${crossed ? `<span class="chip">15分钟金叉</span>` : `<span class="chip">等待金叉</span>`}
          ${blocked ? `<span class="chip warn">未发买入提示</span>` : ""}
        </div>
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
  const buy = symbol ? alertsFor(symbol, "buy")[0] : null;
  const suppressed = symbol ? alertsFor(symbol, "buy_suppressed")[0] : null;
  const observe = symbol ? alertsFor(symbol, "observe")[0] : null;
  const snap = (member && member.market_snapshot) || (observe && observe.market_snapshot);
  const ind = (snap && snap.indicators) || {};
  const name = (member && member.name) || (buy && buy.name) || (suppressed && suppressed.name) || (observe && observe.name) || "";

  if (!symbol) {
    $("stockTitle").textContent = state.loading ? "加载中…" : "暂无标的";
    $("stockSub").textContent = state.error || "";
    $("conds").innerHTML = "";
    $("alertBox").innerHTML = "";
    return;
  }

  $("stockTitle").textContent = `${name}  ${symbol}`;
  const left = member ? `观察剩余 ${member.trading_days_remaining} 个交易日` : "当前不在观察池";
  const entered = member ? `入池 ${member.entered_on}` : "";
  const stage = member ? `阶段低点 ${fmtNum(member.stage_low, 3)}，入池收盘 ${fmtNum(member.entry_close, 3)}` : "";
  $("stockSub").textContent = [entered, left, stage].filter(Boolean).join(" · ");

  const checks = ind.checks || {};
  const conds = Object.keys(CHECK_LABELS).map(k => ({ t: CHECK_LABELS[k], pass: !!checks[k], known: k in checks }));
  if (ind.rsi != null) {
    conds.push({ t: `入池 RSI ${fmtNum(ind.rsi, 1)}（前一日 ${fmtNum(ind.rsi_prev, 1)}）`, pass: !!checks.rsi_rising && !!checks.rsi_below_threshold, known: true });
  }
  conds.push({ t: state.riskOn ? "市场偏多，允许买入提示" : "市场未同时偏多，暂停买入提示", pass: state.riskOn, known: true });
  conds.push({ t: (buy || suppressed) ? "15分钟 5/20 均线金叉" : "15分钟尚未金叉", pass: !!(buy || suppressed), known: true });
  $("conds").innerHTML = conds.filter(c => c.known).map(c => `<span class="cond ${c.pass ? "pass" : "fail"}">${escapeHtml(c.t)}</span>`).join("");

  const alertBox = $("alertBox");
  if (buy) {
    alertBox.innerHTML = `<div class="cond pass" style="display:inline-block">买入提示：池内标的 15 分钟金叉已触发（规则 ${escapeHtml(buy.rule_id)}），当时大盘与全A平均均站上 20 日均线。</div>`;
  } else if (suppressed) {
    const label = suppressed.block_label || "被市场条件拦住";
    alertBox.innerHTML = `<div class="cond fail" style="display:inline-block">未发出买入提示：不是没有信号，而是${escapeHtml(label)}。市场转好且再次出现买点后才会提示。</div>`;
  } else {
    alertBox.innerHTML = `<div class="cond" style="display:inline-block">仍在观察：等待 15 分钟快均线上穿慢均线。</div>`;
  }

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
  return bars.map(b => ({
    ...b,
    dump: !!(dumpDate && b.date === dumpDate),
    bottom: bottomDates.has(b.date),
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
  const min = Math.min(...lows);
  const max = Math.max(...highs);
  const span = max - min || 1;
  const x = i => pad.l + (i + 0.5) * (cw / bars.length);
  const y = v => pad.t + (max - v) / span * ch;
  const bw = Math.max(2, cw / bars.length - 2);

  ctx.strokeStyle = "#22303c";
  ctx.lineWidth = 1;
  for (let g = 0; g < 4; g++) {
    const gy = pad.t + ch * g / 3;
    ctx.beginPath(); ctx.moveTo(pad.l, gy); ctx.lineTo(w - pad.r, gy); ctx.stroke();
  }

  if (opts.zone) {
    const { low, high } = opts.zone;
    ctx.fillStyle = "rgba(224,176,74,0.08)";
    ctx.fillRect(pad.l, y(high), cw, Math.max(2, y(low) - y(high)));
    ctx.strokeStyle = "rgba(224,176,74,0.45)";
    ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(pad.l, y(high)); ctx.lineTo(w - pad.r, y(high)); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#e0b04a";
    ctx.font = "11px sans-serif";
    const pct = state.params ? (state.params.bottom_zone_ratio * 100).toFixed(0) : "10";
    ctx.fillText("底部区域（阶段低点上方" + pct + "%）", pad.l + 8, y(high) - 6);
  }

  bars.forEach((b, i) => {
    const up = b.c >= b.o;
    ctx.strokeStyle = ctx.fillStyle = up ? "#ef5350" : "#26a69a";
    ctx.beginPath();
    ctx.moveTo(x(i), y(b.h));
    ctx.lineTo(x(i), y(b.l));
    ctx.stroke();
    const top = y(Math.max(b.o, b.c));
    const bh = Math.max(1, Math.abs(y(b.c) - y(b.o)));
    ctx.fillRect(x(i) - bw / 2, top, bw, bh);
  });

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
    ctx.font = "11px sans-serif";
    ctx.fillText(m.text, x(m.i) - 18, y(bars[m.i].h) - 8);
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
}

function drawDaily(member, daily) {
  const canvas = $("dailyChart");
  if (!daily || !daily.bars || !daily.bars.length) {
    drawCandle(canvas, [], { height: 420 });
    return;
  }
  let bars = markVolumeDays(mapBars(daily.bars), member);
  const marks = [];
  bars.forEach((b, i) => {
    if (b.dump) marks.push({ i, text: "放量下跌", color: "#e0b04a" });
    if (b.bottom && (i === 0 || !bars[i - 1].bottom)) marks.push({ i, text: "底部放量", color: "#e0b04a" });
  });
  const stageLow = member && member.stage_low;
  const ratio = (state.params && state.params.bottom_zone_ratio) || 0.1;
  const zone = stageLow != null ? { low: stageLow, high: stageLow * (1 + ratio) } : null;
  const p = state.params || {};
  drawCandle(canvas, bars, {
    height: 420, volume: true, rsi: true,
    rsiPeriod: daily.rsi_period || p.rsi_period || 14,
    rsiLow: p.rsi_threshold != null ? p.rsi_threshold : 30,
    rsiValues: rsiLine(bars, daily.rsi_period || 14),
    zone, marks,
  });
}

function drawMinute(member, buyAlert, intraday) {
  const canvas = $("minChart");
  if (!intraday || !intraday.bars || !intraday.bars.length) {
    drawCandle(canvas, [], { height: 360 });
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
    height: 360, volume: true, rsi: true,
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
  };
}

async function saveParams() {
  state.paramsMsg = "正在保存并重算…";
  renderList();
  try {
    const body = await api("/api/params", { method: "PUT", body: JSON.stringify(readParamPatch()) });
    state.params = body.params;
    state.paramsMsg = "已保存。观察池 " + (body.scan && body.scan.pool_active) + " 只，买入提示 " + (body.scan && body.scan.buy_alerts) + " 条。";
    fillParams();
    await loadAll();
  } catch (err) {
    state.paramsMsg = "保存失败：" + err.message;
    renderList();
  }
}

function markJournal(did) {
  const symbol = state.selected;
  if (!symbol) return;
  const member = findMember(symbol);
  const buy = alertsFor(symbol, "buy")[0];
  const name = (member && member.name) || (buy && buy.name) || symbol;
  const now = new Date();
  const time = `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,"0")}-${String(now.getDate()).padStart(2,"0")} ${String(now.getHours()).padStart(2,"0")}:${String(now.getMinutes()).padStart(2,"0")}`;
  state.journals.unshift({
    time,
    code: symbol,
    name,
    action: did ? "按纪律执行（仅记录，系统不下单）" : "未按纪律执行",
    note: state.riskOn
      ? "记录时市场偏多。"
      : "记录时买入提示处于暂停（市场条件未同时满足）。",
  });
  localStorage.setItem("discipline-journal", JSON.stringify(state.journals));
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

function render() {
  renderMarket();
  renderList();
  if (state.tab !== "params" && state.tab !== "journal") renderDetail();
}

function init() {
  document.querySelectorAll(".tab").forEach(tab => {
    tab.addEventListener("click", () => {
      state.tab = tab.dataset.tab;
      document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t === tab));
      render();
    });
  });
  $("scanBtn").addEventListener("click", () => {
    api("/api/scan", { method: "POST", body: JSON.stringify({ refresh: true }) })
      .then(() => loadAll())
      .catch(err => { state.error = "扫描失败：" + err.message; render(); });
  });
  $("btnDid").addEventListener("click", () => markJournal(true));
  $("btnSkip").addEventListener("click", () => markJournal(false));
  $("saveParams").addEventListener("click", () => saveParams());
  window.addEventListener("resize", () => {
    if (state.tab !== "params" && state.tab !== "journal") renderDetail();
  });
  loadAll();
}

init();

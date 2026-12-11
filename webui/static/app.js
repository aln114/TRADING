"use strict";
// Paper-trading desk. Talks only to /api/* on this origin; the engine checks the token.
// Money is handled as BigInt paise, never as floating point.

const $ = (id) => document.getElementById(id);
const TOKEN_KEY = "scalper.engineToken";

const MESSAGES = {
  MarketClosed: ["Market is closed. Entries are allowed 09:15 to 15:30 IST, Monday to Friday.", "warn"],
  DailyLossLocked: ["Entries are stopped for today (loss limit or the stop button). Exits still work.", "bad"],
  TooManyLots: ["Lot limit reached (per trade or open at once). Exit a position or lower the lots.", "bad"],
  LossCapExceeded: ["This stop-loss could lose more than today's remaining loss limit. Use a tighter stop or fewer lots.", "bad"],
  StaleQuote: ["Prices haven't updated for a few seconds, so entries are paused. Exits still work.", "warn"],
  BrokerError: ["The broker refused the order. Nothing was opened.", "bad"],
  InstrumentNotFound: ["That strike isn't in today's instrument list. Pick a closer strike.", "bad"],
  InvalidRequest: ["Check the stop-loss and lots, then try again.", "bad"],
  ValueError: ["That can't be done for this position.", "bad"],
  KeyError: ["That position no longer exists. The list has been refreshed.", "bad"],
  EngineUnavailable: ["The engine isn't running. Start it with: python -m scalper --demo", "bad"],
};

let token = null;
let snap = null;
let status = null;
let lastSpot = null;
let busy = false;
let maxLots = 1;
let exiting = false;

// ---------- money as paise ----------
function toPaise(s) {
  if (s === null || s === undefined) return null;
  const str = String(s).trim();
  const neg = str.startsWith("-");
  const [i, f = ""] = str.replace("-", "").split(".");
  const p = BigInt(i || "0") * 100n + BigInt((f + "00").slice(0, 2));
  return neg ? -p : p;
}
function fmtPaise(p, signed = false) {
  if (p === null) return "–";
  const neg = p < 0n;
  const a = neg ? -p : p;
  const rupees = (a / 100n).toLocaleString("en-IN");
  const paise = String(a % 100n).padStart(2, "0");
  const sign = neg ? "−" : signed && p > 0n ? "+" : "";
  return `${sign}${rupees}.${paise}`;
}
function fmtPrice(s) { return s === null || s === undefined ? "–" : fmtPaise(toPaise(s)); }
function tone(el, p) {
  el.classList.toggle("pos", p !== null && p > 0n);
  el.classList.toggle("neg", p !== null && p < 0n);
}

// ---------- API ----------
async function api(method, path, body) {
  const init = { method, headers: { "X-Engine-Token": token } };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let r;
  try {
    r = await fetch(`/api/${path}`, init);
  } catch {
    return { ok: false, status: 0, data: { error: "EngineUnavailable" } };
  }
  let data = null;
  try { data = await r.json(); } catch { data = null; }
  if (r.status === 401) disconnect("The engine token was refused. Paste the token the engine printed at start-up.");
  return { ok: r.ok, status: r.status, data };
}

function say(text, kind = "") {
  const m = $("msg");
  m.textContent = text;
  m.className = "msg" + (kind ? ` msg-${kind}` : "");
}
function sayError(res) {
  const code = (res.data && res.data.error) || (res.status === 422 ? "InvalidRequest" : "");
  const [text, kind] = MESSAGES[code] || [`Request failed (${res.status || "no response"}).`, "bad"];
  say(text, kind);
}

// ---------- connect ----------
function connect(t) {
  token = t;
  sessionStorage.setItem(TOKEN_KEY, t);
  $("connect").hidden = true;
  $("desk").hidden = false;
  refresh();
}
function disconnect(reason) {
  token = null;
  sessionStorage.removeItem(TOKEN_KEY);
  $("desk").hidden = true;
  $("connect").hidden = false;
  $("connect-error").textContent = reason || "";
}

// ---------- rendering ----------
function offset() { return Number(document.querySelector("input[name=offset]:checked").value); }

function renderStatus() {
  if (!status) return;
  const feed = status.feed || {};
  $("f-source").textContent = feed.source === "DEMO" ? "Demo (simulated)" : feed.source === "XTS" ? "Broker (live)" : "–";
  $("f-market").textContent = status.market_open ? "Open" : "Closed";
  $("f-lock").textContent = status.locked ? "Stopped for today" : "Allowed";
  if (feed.running === false) $("f-source").textContent += " (feed stopped)";
  else if (feed.last_error) $("f-source").textContent += " (feed error)";
  $("f-lock").className = status.locked ? "neg" : "";
  const pnl = toPaise(status.realized);
  $("f-pnl").textContent = fmtPaise(pnl, true);
  tone($("f-pnl"), pnl);
  maxLots = status.max_lots_per_trade || 1;
  $("lots").max = String(maxLots);
  $("lots-hint").textContent = `Max ${maxLots} per trade`;
}

function renderMarket() {
  if (!snap) return;
  const spotEl = $("spot");
  const sp = toPaise(snap.spot);
  spotEl.textContent = fmtPaise(sp);
  if (lastSpot !== null && sp !== null && sp !== lastSpot) {
    spotEl.classList.remove("up", "down");
    void spotEl.offsetWidth;
    spotEl.classList.add(sp > lastSpot ? "up" : "down");
    setTimeout(() => spotEl.classList.remove("up", "down"), 250);
  }
  lastSpot = sp;
  $("atm").textContent = snap.atm ?? "–";
  $("expiry").textContent = snap.expiry
    ? new Date(snap.expiry + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" })
    : "–";
  const age = Number(snap.spot_age_s);
  const ageEl = $("age");
  ageEl.textContent = Number.isFinite(age) ? (age > 3 ? `Prices ${age.toFixed(0)} s old` : "Prices live") : "";
  ageEl.classList.toggle("stale", age > 3);
  if (snap.now) $("f-time").textContent = snap.now.slice(11, 19);
  for (const [leg, key] of [["ce", "ce"], ["pe", "pe"]]) {
    const l = snap[key];
    $(`${leg}-name`).textContent = l ? `${l.strike} ${leg.toUpperCase()}` : "No strike";
    $(`${leg}-ltp`).textContent = l && l.ltp ? `₹${fmtPrice(l.ltp)}` : "–";
  }
  const canBuy = !busy && status && status.market_open && !status.locked;
  $("buy-ce").disabled = !canBuy || !snap.ce;
  $("buy-pe").disabled = !canBuy || !snap.pe;
}

function cell(text, cls = "") {
  const td = document.createElement("td");
  td.textContent = text;
  if (cls) td.className = cls;
  return td;
}

function renderOpen(trades) {
  const body = $("open-rows");
  body.replaceChildren();
  const ltps = (snap && snap.position_ltp) || {};
  for (const t of trades) {
    const tr = document.createElement("tr");
    const ltp = ltps[t.instrument_id] ?? null;
    const unreal = ltp === null ? null
      : (toPaise(ltp) - toPaise(t.entry)) * BigInt(t.lots) * BigInt(t.lot_size);
    const pnlCell = cell(unreal === null ? "–" : fmtPaise(unreal, true), "r num");
    tone(pnlCell, unreal);
    tr.append(
      cell(`${t.strike} ${t.option_type}`),
      cell(String(t.lots), "r num"),
      cell(fmtPrice(t.entry), "r num"),
      cell(fmtPrice(ltp), "r num"),
      cell(fmtPrice(t.sl), "r num"),
      pnlCell,
    );
    const act = document.createElement("td");
    const wrap = document.createElement("div");
    wrap.className = "row-actions";
    const half = button("Exit half", () => exitTrade(t.trade_id, "0.5"));
    half.disabled = t.lots < 2 || exiting;
    half.title = t.lots < 2 ? "Needs at least 2 lots" : "";
    const full = button("Exit", () => exitTrade(t.trade_id, "1"));
    full.disabled = exiting;
    wrap.append(half, full);
    act.append(wrap);
    tr.append(act);
    body.append(tr);
  }
  $("open-empty").hidden = trades.length > 0;
  $("square-off").disabled = trades.length === 0;
}

function renderClosed(trades) {
  const body = $("closed-rows");
  body.replaceChildren();
  const whyText = { SL: "Stop hit", MANUAL: "Exited", SQUARE_OFF: "Squared off", EXPIRED: "Expired" };
  for (const t of trades.slice().reverse()) {
    const p = toPaise(t.realized);
    const pnl = cell(fmtPaise(p, true), "r num");
    tone(pnl, p);
    const tr = document.createElement("tr");
    tr.append(cell(`${t.strike} ${t.option_type}`), cell(fmtPrice(t.entry), "r num"),
      cell(fmtPrice(t.exit), "r num"), cell(whyText[t.exit_reason] || t.exit_reason || ""), pnl);
    body.append(tr);
  }
  $("closed-empty").hidden = trades.length > 0;
}

function button(label, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "btn btn-small";
  b.textContent = label;
  b.addEventListener("click", onClick);
  return b;
}

// ---------- actions ----------
async function buy(optionType) {
  if (busy || !snap || !snap.spot) return;
  const sl = $("sl").value.trim();
  if (!/^\d{1,4}(\.\d{1,2})?$/.test(sl) || toPaise(sl) <= 0n) {
    say("Enter the stop-loss as points, for example 15 or 12.5.", "bad");
    return;
  }
  const lots = Number($("lots").value);
  if (!Number.isInteger(lots) || lots < 1 || lots > maxLots) {
    say(`Lots must be between 1 and ${maxLots}.`, "bad");
    return;
  }
  busy = true; // one click, one order: buttons stay disabled until the answer arrives
  renderMarket();
  const id = "ui" + crypto.randomUUID().replaceAll("-", "").slice(0, 24);
  say(`Sending BUY ${optionType}…`);
  const res = await api("POST", "orders/enter", {
    client_order_id: id, option_type: optionType, offset: offset(),
    lots, sl_points: sl, spot: snap.spot,
  });
  busy = false;
  if (res.ok) {
    const t = res.data;
    say(`Bought ${t.lots} lot ${t.strike} ${t.option_type} at ₹${fmtPrice(t.entry)}. Stop at ₹${fmtPrice(t.sl)}.`, "good");
  } else {
    sayError(res);
  }
  refresh();
}

async function exitTrade(id, fraction) {
  if (exiting) return; // one click, one exit
  exiting = true;
  document.querySelectorAll("#open-rows button").forEach((b) => { b.disabled = true; });
  const res = await api("POST", `orders/${encodeURIComponent(id)}/exit`, { fraction });
  exiting = false;
  if (res.ok) {
    const t = res.data;
    const age = Number(t.exit_quote_age_s);
    const stale = Number.isFinite(age) && age > 3 ? ` Note: that price was ${age} s old.` : "";
    say((t.open ? `Exited half. ${t.lots} lot left.` : `Exited at ₹${fmtPrice(t.exit)}.`) + stale,
      stale ? "warn" : "good");
  } else sayError(res);
  refresh();
}

async function squareOff() {
  const res = await api("POST", "orders/square-off-all");
  if (res.ok) say(`Squared off ${res.data.length} position(s).`, "good"); else sayError(res);
  refresh();
}

async function kill() {
  const dlg = $("confirm-kill");
  dlg.returnValue = "";
  dlg.showModal();
  dlg.addEventListener("close", async () => {
    if (dlg.returnValue !== "ok") return;
    const res = await api("POST", "kill");
    if (res.ok) say(`Squared off ${res.data.length} position(s). Entries are stopped for today.`, "warn");
    else sayError(res);
    refresh();
  }, { once: true });
}

// ---------- polling ----------
let refreshing = false;
async function refresh() {
  if (!token || refreshing) return;
  refreshing = true;
  try {
    const [st, mk, trades] = await Promise.all([
      api("GET", "status"), api("GET", `market?offset=${offset()}`), api("GET", "trades"),
    ]);
    if (!token) return;
    if (st.ok) status = st.data;
    if (mk.ok) snap = mk.data;
    renderStatus();
    renderMarket();
    if (trades.ok) {
      renderOpen(trades.data.filter((t) => t.open));
      renderClosed(trades.data.filter((t) => !t.open));
    }
    if (!st.ok && st.status !== 401) sayError(st);
  } finally {
    refreshing = false;
  }
}

// ---------- start ----------
document.addEventListener("DOMContentLoaded", () => {
  // The engine prints a link with #token=...; take it, then remove it from the address bar.
  const m = location.hash.match(/token=([A-Za-z0-9_\-]+)/);
  if (m) {
    sessionStorage.setItem(TOKEN_KEY, m[1]);
    history.replaceState(null, "", location.pathname);
  }
  $("connect-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const t = $("token").value.trim();
    if (t) { $("token").value = ""; connect(t); }
  });
  $("buy-ce").addEventListener("click", () => buy("CE"));
  $("buy-pe").addEventListener("click", () => buy("PE"));
  $("square-off").addEventListener("click", squareOff);
  $("kill").addEventListener("click", kill);
  $("lots-down").addEventListener("click", () => { $("lots").value = Math.max(1, Number($("lots").value) - 1); });
  $("lots-up").addEventListener("click", () => { $("lots").value = Math.min(maxLots, Number($("lots").value) + 1); });
  document.querySelectorAll("input[name=offset]").forEach((r) => r.addEventListener("change", refresh));

  const saved = sessionStorage.getItem(TOKEN_KEY);
  if (saved) connect(saved); else disconnect("");
  setInterval(refresh, 1000);
});

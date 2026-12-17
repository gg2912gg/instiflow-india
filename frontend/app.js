/* InstiFlow India - Frontend Controller */

const state = {
  snapshot: null,
  alerts: [],
  unreadCount: 0,
  config: null,
  chartsCache: null,
  cloudMode: false,
  cloudDataBase: "./data",
  mobileView: "feeds",
  activeTab: "accumulation",
  accumStage: "ALL",
  railFilter: "ALL",
  search: "",
  side: "ALL",
  dealType: "ALL",
  entity: "ALL",
  minValueCr: 0,
  soundEnabled: true,
  nextScanInSec: 0,
  lastSeenAlertEpoch: 0,
  currentModalSymbol: null,
};

const STORAGE_WL_KEY = "instiflow_mobile_watchlist_v1";
const STORAGE_READ_KEY = "instiflow_mobile_read_v1";
const STORAGE_PAT_KEY = "instiflow_gh_pat_v1";
const RAW_CLOUD_BASE = "https://raw.githubusercontent.com/gg2912gg/instiflow-india/main/docs/data";

function loadLocalWatchlist() {
  try {
    const raw = localStorage.getItem(STORAGE_WL_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch (_) {
    return [];
  }
}

function saveLocalWatchlist(list) {
  try {
    localStorage.setItem(STORAGE_WL_KEY, JSON.stringify(list));
  } catch (_) {}
}

function loadLocalReadIds() {
  try {
    const raw = localStorage.getItem(STORAGE_READ_KEY);
    return new Set(raw ? JSON.parse(raw) : []);
  } catch (_) {
    return new Set();
  }
}

function saveLocalReadIds(ids) {
  try {
    localStorage.setItem(STORAGE_READ_KEY, JSON.stringify(Array.from(ids).slice(0, 400)));
  } catch (_) {}
}

const fmtINR = (val) => {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  return "₹" + Number(val).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
};

const fmtQty = (qty) => {
  const n = Number(qty || 0);
  if (n >= 1e7) return `${(n / 1e7).toFixed(2)} Cr (${n.toLocaleString("en-IN")})`;
  if (n >= 1e5) return `${(n / 1e5).toFixed(2)} L (${n.toLocaleString("en-IN")})`;
  return n.toLocaleString("en-IN");
};

const esc = (s) =>
  String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");

function playAlertChime(side = "BUY") {
  if (!state.soundEnabled) return;
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const notes = side === "BUY" ? [587.33, 880.0] : [523.25, 392.0];
    notes.forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.08, ctx.currentTime + i * 0.11);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + i * 0.11 + 0.22);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(ctx.currentTime + i * 0.11);
      osc.stop(ctx.currentTime + i * 0.11 + 0.24);
    });
  } catch (_) {}
}

function sendBrowserPush(alert) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  try {
    new Notification(`${alert.exchange} ${alert.side}: ${alert.symbol} @ ₹${Number(alert.price).toFixed(2)}`, {
      body: `Qty: ${Number(alert.qty).toLocaleString("en-IN")} (₹${alert.value_cr} Cr) — ${alert.client_name}`,
    });
  } catch (_) {}
}

function showLiveBanner(alert) {
  const banner = document.getElementById("liveBanner");
  const txt = document.getElementById("liveBannerText");
  banner.classList.remove("hidden", "sell-banner");
  if (alert.side === "SELL") banner.classList.add("sell-banner");
  txt.textContent = alert.headline;
}

async function apiGet(url) {
  const r = await fetch(url, { cache: "no-store" });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

async function apiPost(url, body = null) {
  const opts = { method: "POST", headers: { "Content-Type": "application/json" } };
  if (body !== null) opts.body = JSON.stringify(body);
  const r = await fetch(url, opts);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

function renderHeaderAndKpis() {
  const snap = state.snapshot;
  if (!snap) return;

  const mkt = snap.market_status || {};
  const pill = document.getElementById("marketPhasePill");
  pill.classList.remove("live", "post");
  if (mkt.is_live) pill.classList.add("live");
  else if (mkt.phase === "POST_MARKET") pill.classList.add("post");
  document.getElementById("marketPhaseText").textContent = state.cloudMode
    ? `☁ Cloud 24/7 · ${mkt.label || "Live"}`
    : mkt.label || "Ready";
  document.getElementById("liveDateText").textContent = snap.volume_timestamp || snap.fetched_at || snap.live_date || "Live";
  document.getElementById("asOnDate").textContent = snap.as_on_date || "Latest";
  if (state.cloudMode) {
    document.getElementById("nextScanText").textContent = snap.fetched_at ? `Synced ${snap.fetched_at}` : "Cloud Sync";
    document.getElementById("scanNowBtn").innerHTML = `<span class="btn-icon">↻</span> ${localStorage.getItem(STORAGE_PAT_KEY) ? "Live Scan Now" : "Refresh Cloud"}`;
  }

  // FII / DII macro badges
  const fii = (snap.fii_dii || []).find((x) => (x.category || "").includes("FII"));
  const dii = (snap.fii_dii || []).find((x) => (x.category || "").includes("DII"));
  const setMacro = (id, label, row) => {
    const el = document.getElementById(id);
    el.classList.remove("pos", "neg");
    if (!row) {
      el.textContent = `${label}: —`;
      return;
    }
    const net = Number(row.net_cr || 0);
    el.textContent = `${label}: ${net >= 0 ? "+" : ""}₹${net.toLocaleString("en-IN")} Cr`;
    el.classList.add(net >= 0 ? "pos" : "neg");
  };
  setMacro("macroFiiBadge", "FII/FPI", fii);
  setMacro("macroDiiBadge", "DII", dii);

  const s = snap.summary || {};
  document.getElementById("kpiBuyCr").textContent = `₹${Number(s.directional_buy_cr || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 })} Cr`;
  const buyCnt = (snap.directional_deals || []).filter((d) => d.side === "BUY").length;
  const sellCnt = (snap.directional_deals || []).filter((d) => d.side === "SELL").length;
  document.getElementById("kpiBuyCount").textContent = `${buyCnt} directional buy deal(s)`;

  document.getElementById("kpiSellCr").textContent = `₹${Number(s.directional_sell_cr || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 })} Cr`;
  document.getElementById("kpiSellCount").textContent = `${sellCnt} directional sell deal(s)`;

  const net = Number(s.directional_net_cr || 0);
  document.getElementById("kpiNetCr").textContent = `${net >= 0 ? "+" : ""}₹${net.toLocaleString("en-IN", { minimumFractionDigits: 2 })} Cr`;
  const liveBlockSuffix =
    (s.live_block_count || 0) > 0
      ? ` · Live Blocks Today: ₹${Number(s.live_block_cr || 0).toLocaleString("en-IN")} Cr (${s.live_block_count})`
      : "";
  document.getElementById("kpiBlockMeta").textContent =
    `${s.block_count || 0} Block · ${s.bulk_count || 0} Bulk · ${s.churn_filtered_count || 0} HFT hidden${liveBlockSuffix}`;

  document.getElementById("kpiAlertCount").textContent = String(state.alerts.length);
  const latest = state.alerts[0];
  document.getElementById("kpiAlertLatest").textContent = latest
    ? `${latest.side} ${latest.symbol} @ ₹${Number(latest.price).toFixed(2)} (₹${latest.value_cr} Cr)`
    : "No alerts triggered yet";

  // Tab counts
  const accPicks = (snap.accumulation && snap.accumulation.picks) || [];
  document.getElementById("cntAccum").textContent = accPicks.length;
  const todayCnt = (snap.live_block_deals || []).length + (snap.volume_shockers || []).length;
  document.getElementById("cntToday").textContent = todayCnt;
  document.getElementById("cntDirectional").textContent = (snap.directional_deals || []).length;
  document.getElementById("cntConsensus").textContent = (snap.consensus || []).length;
  const wk = snap.weekly_highlights || {};
  const wkCnt = (wk.top_deals || []).length + (wk.top_investors || []).length + (snap.sast_filings || []).length;
  document.getElementById("cntWeekly").textContent = wkCnt;
  document.getElementById("cntRaw").textContent = (snap.raw_deals || []).length;

  if (state.config) {
    document.getElementById("railThresholdSub").textContent =
      `Triggering at ≥ ₹${state.config.min_value_cr} Cr` +
      (state.config.exclude_churn ? " · Excl. HFT churn" : "") +
      (state.config.institutions_only ? " · Institutions only" : "");
  }
}

function matchesDealFilters(d) {
  const q = state.search.trim().toLowerCase();
  if (q) {
    const hay = `${d.symbol} ${d.company_name} ${d.client_name} ${d.entity_label}`.toLowerCase();
    if (!hay.includes(q)) return false;
  }
  if (state.side !== "ALL" && d.side !== state.side) return false;
  if (state.dealType !== "ALL" && d.deal_type !== state.dealType) return false;
  if (state.entity === "INST_ONLY" && !d.is_institution) return false;
  const wl = new Set((state.config && state.config.watchlist) || []);
  if (state.entity === "WATCHLIST" && !wl.has(d.symbol)) return false;
  if (Number(d.value_cr || 0) < state.minValueCr) return false;
  return true;
}

function renderDealsTable(deals, showChurnBadge = false) {
  const wl = new Set((state.config && state.config.watchlist) || []);
  const rows = deals.filter(matchesDealFilters);
  if (!rows.length) {
    return `<div class="empty-state">No deals match your current filters. Try lowering the ₹ Cr threshold or switching tabs.</div>`;
  }

  const body = rows
    .map((d) => {
      const starred = wl.has(d.symbol);
      const spread = d.spread_vs_deal_pct;
      const spreadHtml =
        spread === null || spread === undefined
          ? `<span class="muted-txt">—</span>`
          : `<span class="${spread >= 0 ? "pos-txt" : "neg-txt"} num">${spread >= 0 ? "+" : ""}${spread.toFixed(2)}%</span>`;
      const churnTag = showChurnBadge && d.is_roundtrip_churn ? `<span class="badge badge-churn">CHURN ${d.directional_ratio}%</span>` : "";

      return `<tr data-symbol="${esc(d.symbol)}">
        <td>
          <div class="sym-cell">
            <button class="star-btn ${starred ? "starred" : ""}" data-star="${esc(d.symbol)}" title="Toggle priority watchlist">${starred ? "★" : "☆"}</button>
            <div>
              <div class="sym-name">${esc(d.symbol)}</div>
              <div class="comp-name" title="${esc(d.company_name)}">${esc(d.company_name)}</div>
            </div>
          </div>
        </td>
        <td>
          <span class="badge ${d.deal_type === "BLOCK" ? "badge-block" : "badge-bulk"}">${esc(d.exchange)} ${esc(d.deal_type)}</span>
          <div class="muted-txt" style="margin-top:3px;">${esc(d.date)}</div>
        </td>
        <td>
          <span class="badge ${d.side === "BUY" ? "badge-buy" : "badge-sell"}">${esc(d.side)}</span>
          ${churnTag}
        </td>
        <td><span class="price-pill">${fmtINR(d.price)}</span></td>
        <td class="num">${d.cmp ? fmtINR(d.cmp) : "—"}<div>${spreadHtml}</div></td>
        <td class="num">${fmtQty(d.qty)}</td>
        <td class="val-cr">₹${Number(d.value_cr).toLocaleString("en-IN", { minimumFractionDigits: 2 })} Cr</td>
        <td>
          <div class="client-name">${esc(d.client_name)}</div>
          <span class="badge ${d.is_institution ? "badge-inst" : "badge-bulk"}" style="margin-top:3px;">${esc(d.entity_label)}</span>
        </td>
      </tr>`;
    })
    .join("");

  return `<table>
    <thead>
      <tr>
        <th>Stock</th>
        <th>Feed / Date</th>
        <th>Side</th>
        <th>Deal Price</th>
        <th>CMP / vs Deal</th>
        <th>Quantity</th>
        <th>Value (₹ Cr)</th>
        <th>Institution / Client</th>
      </tr>
    </thead>
    <tbody>${body}</tbody>
  </table>`;
}

function renderConsensusTable() {
  const q = state.search.trim().toLowerCase();
  const wl = new Set((state.config && state.config.watchlist) || []);
  const rows = (state.snapshot?.consensus || []).filter((c) => {
    if (q && !`${c.symbol} ${c.company_name} ${c.buyers.join(" ")} ${c.sellers.join(" ")}`.toLowerCase().includes(q)) return false;
    if (state.entity === "WATCHLIST" && !wl.has(c.symbol)) return false;
    if (c.total_cr < state.minValueCr) return false;
    return true;
  });
  if (!rows.length) return `<div class="empty-state">No stock consensus rows match your filter.</div>`;

  const body = rows
    .map((c) => {
      const biasClass = c.bias === "ACCUMULATION" ? "badge-buy" : c.bias === "DISTRIBUTION" ? "badge-sell" : "badge-block";
      return `<tr data-symbol="${esc(c.symbol)}">
        <td>
          <div class="sym-name">${esc(c.symbol)}</div>
          <div class="comp-name">${esc(c.company_name)}</div>
        </td>
        <td><span class="badge ${biasClass}">${esc(c.bias)}</span></td>
        <td class="num pos-txt">₹${c.buy_cr.toFixed(2)} Cr<div class="muted-txt">${c.avg_buy_price ? "@ " + fmtINR(c.avg_buy_price) : "—"}</div></td>
        <td class="num neg-txt">₹${c.sell_cr.toFixed(2)} Cr<div class="muted-txt">${c.avg_sell_price ? "@ " + fmtINR(c.avg_sell_price) : "—"}</div></td>
        <td class="num ${c.net_cr >= 0 ? "pos-txt" : "neg-txt"}">${c.net_cr >= 0 ? "+" : ""}₹${c.net_cr.toFixed(2)} Cr</td>
        <td class="num">${c.cmp ? fmtINR(c.cmp) : "—"}</td>
        <td style="font-size:11px;max-width:280px;">
          ${c.buyers.length ? `<div class="pos-txt">▲ ${esc(c.buyers.slice(0, 2).join(" | "))}${c.buyers.length > 2 ? ` +${c.buyers.length - 2}` : ""}</div>` : ""}
          ${c.sellers.length ? `<div class="neg-txt">▼ ${esc(c.sellers.slice(0, 2).join(" | "))}${c.sellers.length > 2 ? ` +${c.sellers.length - 2}` : ""}</div>` : ""}
        </td>
      </tr>`;
    })
    .join("");

  return `<table>
    <thead>
      <tr>
        <th>Stock</th>
        <th>Institutional Bias</th>
        <th>Total Buy &amp; Avg Price</th>
        <th>Total Sell &amp; Avg Price</th>
        <th>Net Flow</th>
        <th>Current CMP</th>
        <th>Key Participants</th>
      </tr>
    </thead>
    <tbody>${body}</tbody>
  </table>`;
}

function renderTodayLiveTab() {
  const q = state.search.trim().toLowerCase();
  const wl = new Set((state.config && state.config.watchlist) || []);

  const liveBlocks = (state.snapshot?.live_block_deals || []).filter((b) => {
    if (q && !`${b.symbol} ${b.company_name} ${b.note}`.toLowerCase().includes(q)) return false;
    if (state.entity === "WATCHLIST" && !wl.has(b.symbol)) return false;
    if (Number(b.value_cr || 0) < state.minValueCr) return false;
    return true;
  });

  const shockers = (state.snapshot?.volume_shockers || []).filter((v) => {
    if (q && !`${v.symbol} ${v.company_name}`.toLowerCase().includes(q)) return false;
    if (state.side === "BUY" && v.p_change < 0) return false;
    if (state.side === "SELL" && v.p_change >= 0) return false;
    if (state.entity === "WATCHLIST" && !wl.has(v.symbol)) return false;
    return true;
  });
  const active = (state.snapshot?.most_active || []).slice(0, 15);

  const blockRows = liveBlocks
    .map((b) => {
      const starred = wl.has(b.symbol);
      const spread = b.spread_vs_deal_pct;
      const spreadHtml =
        spread === null || spread === undefined
          ? `<span class="muted-txt">—</span>`
          : `<span class="${spread >= 0 ? "pos-txt" : "neg-txt"} num">${spread >= 0 ? "+" : ""}${spread.toFixed(2)}%</span>`;
      return `<tr data-symbol="${esc(b.symbol)}">
        <td>
          <div class="sym-cell">
            <button class="star-btn ${starred ? "starred" : ""}" data-star="${esc(b.symbol)}" title="Toggle priority watchlist">${starred ? "★" : "☆"}</button>
            <div>
              <div class="sym-name">${esc(b.symbol)}</div>
              <div class="comp-name">${esc(b.company_name)}</div>
            </div>
          </div>
        </td>
        <td>
          <span class="badge badge-block">${esc(b.exchange)} ${esc(b.session || "BLOCK")}</span>
          <div class="muted-txt" style="margin-top:3px;">${esc(b.date)}</div>
        </td>
        <td><span class="price-pill">${fmtINR(b.price)}</span></td>
        <td class="num">${b.cmp ? fmtINR(b.cmp) : "—"}<div>${spreadHtml}</div></td>
        <td class="num">${fmtQty(b.qty)}</td>
        <td class="val-cr">₹${Number(b.value_cr).toLocaleString("en-IN", { minimumFractionDigits: 2 })} Cr</td>
        <td class="muted-txt">${esc(b.note)}</td>
      </tr>`;
    })
    .join("");

  const shockerRows = shockers
    .map(
      (v) => `<tr data-symbol="${esc(v.symbol)}">
        <td><div class="sym-name">${esc(v.symbol)}</div><div class="comp-name">${esc(v.company_name)}</div></td>
        <td><span class="badge ${v.p_change >= 0 ? "badge-buy" : "badge-sell"}">${esc(v.signal)}</span></td>
        <td><span class="price-pill">${fmtINR(v.ltp)}</span></td>
        <td class="num ${v.p_change >= 0 ? "pos-txt" : "neg-txt"}">${v.p_change >= 0 ? "+" : ""}${v.p_change.toFixed(2)}%</td>
        <td class="num" style="color:#fcd34d;font-weight:700;">${v.vol_mult_1w.toFixed(2)}x</td>
        <td class="num">${esc(v.volume_display)}</td>
        <td class="val-cr">₹${Number(v.turnover_cr).toLocaleString("en-IN", { minimumFractionDigits: 2 })} Cr</td>
      </tr>`
    )
    .join("");

  const activeRows = active
    .map(
      (a) => `<tr data-symbol="${esc(a.symbol)}">
        <td><div class="sym-name">${esc(a.symbol)}</div><div class="muted-txt">Updated ${esc(a.updated)}</div></td>
        <td><span class="price-pill">${fmtINR(a.ltp)}</span></td>
        <td class="num ${a.p_change >= 0 ? "pos-txt" : "neg-txt"}">${a.p_change >= 0 ? "+" : ""}${a.p_change.toFixed(2)}%</td>
        <td class="num">${fmtQty(a.qty)}</td>
        <td class="val-cr">₹${Number(a.turnover_cr).toLocaleString("en-IN", { minimumFractionDigits: 2 })} Cr</td>
        <td class="num muted-txt">${fmtINR(a.day_low)} – ${fmtINR(a.day_high)}</td>
      </tr>`
    )
    .join("");

  return `
    <div style="padding:10px 12px;font-weight:700;color:#34d399;border-bottom:1px solid var(--border);background:rgba(16,185,129,0.06);">
      ⚡ Live Same-Day Block Deal Windows (NSE &amp; BSE · ${esc(state.snapshot?.live_date || "Today")} · ${liveBlocks.length} print(s))
    </div>
    <table>
      <thead><tr><th>Stock</th><th>Exchange / Window</th><th>Block Price</th><th>CMP / vs Block</th><th>Quantity</th><th>Value (₹ Cr)</th><th>Notes</th></tr></thead>
      <tbody>${blockRows || '<tr><td colspan="7" class="empty-state">No live Block Window deals printed today yet (NSE windows: 08:45–09:00 &amp; 14:05–14:20 IST).</td></tr>'}</tbody>
    </table>
    <div style="padding:10px 12px;font-weight:700;color:#38bdf8;border-top:1px solid var(--border);border-bottom:1px solid var(--border);margin-top:8px;">
      Intraday Volume Shockers (Live NSE Unusual Quantity Multipliers · ${esc(state.snapshot?.volume_timestamp || "")})
    </div>
    <table>
      <thead><tr><th>Stock</th><th>Footprint</th><th>LTP Price</th><th>Change %</th><th>Vol vs 1W Avg</th><th>Shares Traded</th><th>Turnover</th></tr></thead>
      <tbody>${shockerRows || '<tr><td colspan="7" class="empty-state">No volume shockers match filter.</td></tr>'}</tbody>
    </table>
    <div style="padding:10px 12px;font-weight:700;color:#38bdf8;border-top:1px solid var(--border);border-bottom:1px solid var(--border);margin-top:8px;">
      Most Active NSE Stocks by ₹ Turnover
    </div>
    <table>
      <thead><tr><th>Stock</th><th>LTP Price</th><th>Change %</th><th>Shares Traded</th><th>Turnover</th><th>Day Range</th></tr></thead>
      <tbody>${activeRows}</tbody>
    </table>`;
}

function renderWeeklyAndSast() {
  const wk = state.snapshot?.weekly_highlights || {};
  const merged = [...(wk.top_deals || []), ...(wk.top_investors || [])];
  const sast = state.snapshot?.sast_filings || [];

  const wkRows = merged
    .map(
      (d) => `<tr data-symbol="${esc(d.symbol)}">
        <td><div class="sym-name">${esc(d.symbol)}</div><div class="comp-name">${esc(d.company_name)}</div></td>
        <td><span class="badge badge-block">${esc(d.exchange)} ${esc(d.deal_type)}</span><div class="muted-txt">${esc(d.date)}</div></td>
        <td><span class="badge ${d.side === "BUY" ? "badge-buy" : "badge-sell"}">${esc(d.side)}</span></td>
        <td><span class="price-pill">${fmtINR(d.price)}</span></td>
        <td class="num">${d.cmp ? fmtINR(d.cmp) : "—"}</td>
        <td class="num">${fmtQty(d.qty)}</td>
        <td class="val-cr">₹${Number(d.value_cr).toLocaleString("en-IN", { minimumFractionDigits: 2 })} Cr</td>
        <td><div class="client-name">${esc(d.client_name)}</div><span class="badge ${d.is_institution ? "badge-inst" : "badge-bulk"}">${esc(d.entity_label)}</span></td>
      </tr>`
    )
    .join("");

  const sastRows = sast
    .map(
      (s) => `<tr data-symbol="${esc(s.symbol)}">
        <td><div class="sym-name">${esc(s.symbol)}</div><div class="comp-name">${esc(s.company_name)}</div></td>
        <td><span class="badge ${s.side === "BUY" ? "badge-buy" : "badge-sell"}">${esc(s.side)}</span><div class="muted-txt">${esc(s.mode)}</div></td>
        <td class="num">${fmtQty(s.qty)}</td>
        <td class="num">${esc(s.pct_transacted)}% → ${esc(s.pct_after)}%</td>
        <td><div class="client-name">${esc(s.acquirer_name)}</div><span class="badge ${s.is_institution ? "badge-inst" : "badge-bulk"}">${s.promoter ? "Promoter" : esc(s.entity_label)}</span></td>
        <td class="muted-txt">${esc(s.reported_at)}</td>
      </tr>`
    )
    .join("");

  return `
    <div style="padding:10px 12px;font-weight:700;color:#38bdf8;border-bottom:1px solid var(--border);">
      NSE &amp; BSE Weekly Top Institutional Block / Mutual Fund Deals
    </div>
    <table>
      <thead><tr><th>Stock</th><th>Exchange / Date</th><th>Side</th><th>Deal Price</th><th>CMP</th><th>Qty</th><th>Value (₹ Cr)</th><th>Institution</th></tr></thead>
      <tbody>${wkRows || '<tr><td colspan="8" class="empty-state">No weekly highlight records loaded.</td></tr>'}</tbody>
    </table>
    <div style="padding:10px 12px;font-weight:700;color:#38bdf8;border-top:1px solid var(--border);border-bottom:1px solid var(--border);margin-top:8px;">
      SEBI SAST Reg 29 Disclosures (Substantial Acquisitions &amp; Disposals)
    </div>
    <table>
      <thead><tr><th>Stock</th><th>Action / Mode</th><th>Shares</th><th>Stake Change</th><th>Acquirer / Seller</th><th>Reported</th></tr></thead>
      <tbody>${sastRows || '<tr><td colspan="6" class="empty-state">No SAST disclosures found.</td></tr>'}</tbody>
    </table>`;
}

function renderAccumulationTab() {
  const acc = state.snapshot?.accumulation || {};
  const picks = acc.picks || [];
  const bhavDates = acc.bhav_dates || [];
  const q = state.search.trim().toLowerCase();
  const wl = new Set((state.config && state.config.watchlist) || []);

  const filtered = picks.filter((p) => {
    if (q && !`${p.symbol} ${p.stage} ${(p.reasons || []).join(" ")} ${(p.inst_deals || []).join(" ")}`.toLowerCase().includes(q)) return false;
    if (state.entity === "WATCHLIST" && !wl.has(p.symbol)) return false;
    if (state.accumStage === "PRIME_BUY" && p.stage_code !== "PRIME_BUY") return false;
    if (state.accumStage === "STEALTH" && p.stage_code !== "STEALTH") return false;
    if (state.accumStage === "CATALYST" && !(p.inst_deals && p.inst_deals.length) && !(p.reasons || []).some((r) => r.includes("Live Vol") || r.includes("F&O OI"))) return false;
    return true;
  });

  const stageBadgeClass = (code) => {
    if (code === "PRIME_BUY") return "stage-prime";
    if (code === "STEALTH") return "stage-stealth";
    if (code === "EXTENDED") return "stage-extended";
    return "stage-watch";
  };

  const scoreClass = (sc) => (sc >= 68 ? "score-high" : sc >= 55 ? "score-mid" : "score-low");

  const rows = filtered
    .map((p) => {
      const starred = wl.has(p.symbol);
      const chips = (p.reasons || []).map((r) => `<span class="reason-chip">${esc(r)}</span>`).join("");
      const instLine = (p.inst_deals || []).length
        ? `<div class="muted-txt" style="color:#c4b5fd;margin-top:3px;">${esc(p.inst_deals[0])}</div>`
        : "";
      return `<tr data-symbol="${esc(p.symbol)}">
        <td>
          <div class="sym-cell">
            <button class="star-btn ${starred ? "starred" : ""}" data-star="${esc(p.symbol)}" title="Toggle priority watchlist">${starred ? "★" : "☆"}</button>
            <span class="score-pill ${scoreClass(p.score)}">${p.score}</span>
            <div>
              <div class="sym-name">${esc(p.symbol)}</div>
              <span class="badge ${stageBadgeClass(p.stage_code)}">${esc(p.stage)}</span>
            </div>
          </div>
        </td>
        <td class="num">
          <div style="font-weight:700;color:#f8fafc;">${fmtINR(p.cmp)}</div>
          <div class="${p.chg_1d_pct >= 0 ? "pos-txt" : "neg-txt"}" style="font-size:11px;">1D ${p.chg_1d_pct >= 0 ? "+" : ""}${p.chg_1d_pct}% · 5D ${p.chg_5d_pct >= 0 ? "+" : ""}${p.chg_5d_pct}%</div>
        </td>
        <td class="num">
          <div><strong style="color:#7dd3fc;">${p.latest_deliv_pct}%</strong> <span class="muted-txt">(5D avg ${p.avg_5d_deliv_pct}%)</span></div>
          <div style="font-size:11px;color:#fcd34d;font-weight:600;">Surge ${p.deliv_surge_x}x · ${p.high_deliv_days}/5 high days</div>
        </td>
        <td>
          <span class="buyzone-pill">${esc(p.buy_zone)}</span>
          <div class="muted-txt" style="margin-top:3px;">Stop: ₹${Number(p.invalidation).toLocaleString("en-IN")} · RSI ${p.rsi14 ?? "—"}</div>
        </td>
        <td>
          <div class="reason-list">${chips}</div>
          ${instLine}
        </td>
      </tr>`;
    })
    .join("");

  const latestBhav = bhavDates.length ? bhavDates[bhavDates.length - 1] : "—";
  return `
    <div class="accum-header-bar">
      <div>
        <div style="font-weight:700;color:#34d399;">🎯 Institutional Accumulation Watchlist (${acc.universe_scanned || 0} NSE EQ Stocks Analyzed · Bhavcopy through ${esc(latestBhav)} + Live Today)</div>
        <div class="muted-txt">Scores combine 5-day NSE Delivery % &amp; Surge, 20D Up/Down Volume &amp; OBV, EMA20/50 trend, F&amp;O Long OI, and Bulk/Block buys. Click any row for 5-day delivery &amp; chart.</div>
      </div>
      <div class="accum-filters" id="accumStageFilters">
        <button class="pill ${state.accumStage === "ALL" ? "active" : ""}" data-astage="ALL">All (${picks.length})</button>
        <button class="pill ${state.accumStage === "PRIME_BUY" ? "active" : ""}" data-astage="PRIME_BUY">🟢 Prime Buy Zone</button>
        <button class="pill ${state.accumStage === "STEALTH" ? "active" : ""}" data-astage="STEALTH">🕵️ Stealth 55%+ Deliv</button>
        <button class="pill ${state.accumStage === "CATALYST" ? "active" : ""}" data-astage="CATALYST">🔥 Insti / Block / Vol</button>
      </div>
    </div>
    <table>
      <thead>
        <tr>
          <th>Score / Stock / Stage</th>
          <th>CMP &amp; Trend</th>
          <th>Delivery Conviction</th>
          <th>Buy Zone &amp; Risk Level</th>
          <th>Accumulation Signals</th>
        </tr>
      </thead>
      <tbody>${rows || '<tr><td colspan="5" class="empty-state">No accumulation stocks match this filter.</td></tr>'}</tbody>
    </table>`;
}

function renderActiveTab() {
  const wrap = document.getElementById("tableWrap");
  if (!state.snapshot) return;

  const showFilterBar = state.activeTab !== "weekly";
  document.getElementById("filterBar").style.display = showFilterBar ? "flex" : "none";

  if (state.activeTab === "accumulation") {
    wrap.innerHTML = renderAccumulationTab();
  } else if (state.activeTab === "today") {
    wrap.innerHTML = renderTodayLiveTab();
  } else if (state.activeTab === "directional") {
    const asOn = state.snapshot.as_on_date || "";
    const liveDt = state.snapshot.live_date || "";
    const note =
      asOn && liveDt && asOn !== liveDt
        ? `<div style="padding:8px 12px;font-size:11px;background:rgba(245,158,11,0.1);color:#fcd34d;border-bottom:1px solid var(--border);">Showing official EOD named client Bulk &amp; Block Deals from <strong>${esc(asOn)}</strong>. Today's (${esc(liveDt)}) named bulk/block clients publish after 6:00 PM IST — check <strong>⚡ Today Live</strong> for today's live Block Windows &amp; Volume Shockers.</div>`
        : "";
    wrap.innerHTML = note + renderDealsTable(state.snapshot.directional_deals || [], false);
  } else if (state.activeTab === "consensus") {
    wrap.innerHTML = renderConsensusTable();
  } else if (state.activeTab === "weekly") {
    wrap.innerHTML = renderWeeklyAndSast();
  } else if (state.activeTab === "raw") {
    wrap.innerHTML = renderDealsTable(state.snapshot.raw_deals || [], true);
  }
}

function renderAlertsRail() {
  const list = document.getElementById("alertsList");
  const badge = document.getElementById("unreadBadge");
  const mBadge = document.getElementById("mobileAlertBadge");
  if (state.unreadCount > 0) {
    badge.textContent = String(state.unreadCount);
    badge.classList.remove("hidden");
    mBadge.textContent = String(state.unreadCount);
    mBadge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
    mBadge.classList.add("hidden");
  }

  const wl = new Set((state.config && state.config.watchlist) || []);
  const filtered = state.alerts.filter((a) => {
    if (state.railFilter === "BUY") return a.side === "BUY";
    if (state.railFilter === "SELL") return a.side === "SELL";
    if (state.railFilter === "INST") return a.is_institution;
    if (state.railFilter === "WATCHLIST") return wl.has(a.symbol) || a.in_watchlist;
    return true;
  });

  if (!filtered.length) {
    list.innerHTML = `<div class="empty-state">No alerts match this view. Click <strong>🔔 Test Alert</strong> or adjust your ₹ Cr threshold in <strong>⚙ Rules &amp; Alerts</strong>.</div>`;
    return;
  }

  list.innerHTML = filtered
    .map((a) => {
      const delivs = Object.entries(a.deliveries || {})
        .map(([k, v]) => {
          const ok = v === "OK" || v === "SENT" || v === "DRAFTED";
          const cls = ok ? "ok" : String(v).startsWith("ERR") ? "err" : "";
          return `<span class="deliv-chip ${cls}">${esc(k)}: ${esc(v)}</span>`;
        })
        .join("");
      return `<div class="alert-card ${a.side === "BUY" ? "buy" : "sell"} ${a.read ? "" : "unread"}" data-symbol="${esc(a.symbol)}">
        <div class="alert-top">
          <div>
            <span class="badge ${a.side === "BUY" ? "badge-buy" : "badge-sell"}">${esc(a.side)}</span>
            <span class="badge badge-bulk">${esc(a.exchange)} ${esc(a.category)}</span>
          </div>
          <span class="muted-txt">${esc(a.triggered_at)}</span>
        </div>
        <div class="alert-main">
          <span class="alert-sym">${esc(a.symbol)}</span>
          <span class="alert-price">@ ${fmtINR(a.price)}</span>
        </div>
        <div class="alert-meta">
          Qty: <strong class="num">${fmtQty(a.qty)}</strong> · <span class="val-cr">₹${Number(a.value_cr).toFixed(2)} Cr</span>
        </div>
        <div class="alert-client">${esc(a.client_name)} · <span style="color:#c4b5fd;">${esc(a.entity_label)}</span></div>
        <div class="alert-deliveries">${delivs}</div>
      </div>`;
    })
    .join("");
}

function buildStockChartSvg(candles, deals) {
  if (!candles || candles.length < 2) {
    return `<div class="empty-state">1-month historical chart unavailable for this symbol on Yahoo Finance.</div>`;
  }
  const w = 820;
  const h = 230;
  const padL = 62, padR = 16, padT = 16, padB = 28;
  const prices = candles.flatMap((c) => [c.high, c.low]);
  for (const d of deals || []) {
    if (d.price) prices.push(Number(d.price));
  }
  const minP = Math.min(...prices) * 0.985;
  const maxP = Math.max(...prices) * 1.015;
  const span = Math.max(0.01, maxP - minP);

  const xAt = (i) => padL + (i / (candles.length - 1)) * (w - padL - padR);
  const yAt = (p) => padT + ((maxP - p) / span) * (h - padT - padB);

  const linePts = candles.map((c, i) => `${xAt(i).toFixed(1)},${yAt(c.close).toFixed(1)}`).join(" ");
  const areaPts = `${padL},${h - padB} ${linePts} ${xAt(candles.length - 1).toFixed(1)},${h - padB}`;

  // Grid ticks
  const gridLines = [0, 0.25, 0.5, 0.75, 1]
    .map((f) => {
      const p = minP + f * span;
      const y = yAt(p);
      return `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="#1e2d4a" stroke-dasharray="3,3" />
              <text x="${padL - 6}" y="${y + 4}" fill="#8b9bb4" font-size="10" text-anchor="end" font-family="monospace">₹${p.toFixed(1)}</text>`;
    })
    .join("");

  // Horizontal deal price lines
  const seenDealPrices = new Set();
  const dealLines = (deals || [])
    .slice(0, 6)
    .map((d) => {
      const key = `${d.side}:${d.price}`;
      if (seenDealPrices.has(key)) return "";
      seenDealPrices.add(key);
      const y = yAt(d.price);
      const col = d.side === "BUY" ? "#10b981" : "#f43f5e";
      return `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="${col}" stroke-width="1.5" stroke-dasharray="6,4" />
              <rect x="${w - padR - 150}" y="${y - 16}" width="148" height="15" rx="3" fill="${col}" fill-opacity="0.9" />
              <text x="${w - padR - 76}" y="${y - 5}" fill="#070b14" font-size="10" font-weight="700" text-anchor="middle" font-family="monospace">${d.side} DEAL @ ₹${Number(d.price).toFixed(2)}</text>`;
    })
    .join("");

  return `<svg class="chart-svg" viewBox="0 0 ${w} ${h}">
    ${gridLines}
    <polygon points="${areaPts}" fill="rgba(56, 189, 248, 0.12)" />
    <polyline points="${linePts}" fill="none" stroke="#38bdf8" stroke-width="2.2" />
    ${dealLines}
    <text x="${padL}" y="${h - 8}" fill="#8b9bb4" font-size="10">${candles[0].date}</text>
    <text x="${w - padR}" y="${h - 8}" fill="#8b9bb4" font-size="10" text-anchor="end">${candles[candles.length - 1].date}</text>
  </svg>`;
}

async function openStockModal(symbol) {
  if (!symbol) return;
  state.currentModalSymbol = symbol;
  const modal = document.getElementById("stockModal");
  const body = document.getElementById("stockModalBody");
  document.getElementById("stockModalTitle").textContent = symbol;
  document.getElementById("stockModalSub").textContent = "Loading 1-month chart and institutional deal breakdown...";
  modal.classList.remove("hidden");
  body.innerHTML = `<div class="empty-state">Loading ${esc(symbol)} details...</div>`;

  try {
    let data;
    if (state.cloudMode) {
      if (!state.chartsCache) {
        try {
          state.chartsCache = await apiGet(`${state.cloudDataBase}/charts.json?ts=${Date.now()}`);
        } catch (_) {
          state.chartsCache = {};
        }
      }
      const deals = (state.snapshot?.all_aggregated_deals || []).filter((d) => d.symbol === symbol);
      const liveBlocks = (state.snapshot?.live_block_deals || []).filter((b) => b.symbol === symbol);
      const volItem = (state.snapshot?.volume_shockers || []).find((v) => v.symbol === symbol);
      const accItem = ((state.snapshot?.accumulation || {}).picks || []).find((p) => p.symbol === symbol);
      const wl = new Set((state.config && state.config.watchlist) || []);
      data = {
        symbol,
        history: (state.chartsCache && state.chartsCache[symbol]) || [],
        deals,
        live_blocks: liveBlocks,
        volume_shocker: volItem || null,
        accumulation: accItem || null,
        in_watchlist: wl.has(symbol),
      };
    } else {
      data = await apiGet(`/api/stock/${encodeURIComponent(symbol)}`);
    }
    const btn = document.getElementById("modalWatchBtn");
    btn.textContent = data.in_watchlist ? "★ In Watchlist" : "☆ Add to Watchlist";
    btn.classList.toggle("active", data.in_watchlist);

    const deals = data.deals || [];
    const liveBlocks = (data.live_blocks || []).map((b) => ({
      side: b.side_hint || "BUY",
      exchange: b.exchange,
      deal_type: b.session || "BLOCK WINDOW",
      price: b.price,
      qty: b.qty,
      value_cr: b.value_cr,
      client_name: b.note || "Exchange Block Window",
      entity_label: "Live Block Window",
      company_name: b.company_name,
    }));
    const allDeals = [...liveBlocks, ...deals];
    const comp = allDeals[0]?.company_name || data.volume_shocker?.company_name || symbol;
    document.getElementById("stockModalSub").textContent = `${comp} · Institutional Buy/Sell Price Levels vs 1M Price Action`;

    const dealRows = allDeals
      .map(
        (d) => `<tr>
          <td><span class="badge ${d.side === "BUY" ? "badge-buy" : "badge-sell"}">${esc(d.side)}</span></td>
          <td><span class="badge badge-block">${esc(d.exchange)} ${esc(d.deal_type)}</span></td>
          <td><span class="price-pill">${fmtINR(d.price)}</span></td>
          <td class="num">${fmtQty(d.qty)}</td>
          <td class="val-cr">₹${Number(d.value_cr).toFixed(2)} Cr</td>
          <td>${esc(d.client_name)} <span class="muted-txt">(${esc(d.entity_label)})</span></td>
        </tr>`
      )
      .join("");

    let accHtml = "";
    if (data.accumulation) {
      const a = data.accumulation;
      const delivRows = (a.deliv_history || [])
        .map(
          (dh) => `<tr>
            <td>${esc(dh.date)}</td>
            <td class="num">${fmtINR(dh.close)}</td>
            <td class="num ${dh.chg_pct >= 0 ? "pos-txt" : "neg-txt"}">${dh.chg_pct >= 0 ? "+" : ""}${dh.chg_pct}%</td>
            <td class="num" style="color:#7dd3fc;font-weight:700;">${dh.deliv_pct}%</td>
            <td class="num">${fmtQty(dh.deliv_qty)}</td>
            <td class="val-cr">₹${Number(dh.turnover_cr).toFixed(2)} Cr</td>
          </tr>`
        )
        .join("");
      accHtml = `
        <div class="verdict-card">
          <div class="verdict-item"><div class="v-lbl">Accumulation Score</div><div class="v-val" style="color:#34d399;">${a.score}/100 · ${esc(a.stage)}</div></div>
          <div class="verdict-item"><div class="v-lbl">Reference Buy Zone</div><div class="v-val" style="color:#6ee7b7;">${esc(a.buy_zone)}</div></div>
          <div class="verdict-item"><div class="v-lbl">Invalidation / Stop</div><div class="v-val" style="color:#fb7185;">₹${Number(a.invalidation).toLocaleString("en-IN")}</div></div>
          <div class="verdict-item"><div class="v-lbl">RSI(14) · Up/Dn Vol</div><div class="v-val">${a.rsi14 ?? "—"} · ${a.up_dn_vol_ratio ?? "—"}x</div></div>
        </div>
        <div style="font-weight:700;margin-bottom:6px;color:#34d399;">5-Day NSE Delivery Accumulation History</div>
        <table style="margin-bottom:14px;">
          <thead><tr><th>Date</th><th>Close</th><th>Chg %</th><th>Delivery %</th><th>Delivered Qty</th><th>Turnover</th></tr></thead>
          <tbody>${delivRows}</tbody>
        </table>`;
    }

    body.innerHTML = `
      ${accHtml}
      <div class="chart-box">${buildStockChartSvg(data.history, allDeals)}</div>
      <div style="font-weight:700;margin-bottom:8px;color:#38bdf8;">Institutional &amp; Large Deals on ${esc(symbol)}</div>
      <table>
        <thead><tr><th>Side</th><th>Type</th><th>Deal Price</th><th>Quantity</th><th>Value</th><th>Client / Institution</th></tr></thead>
        <tbody>${dealRows || '<tr><td colspan="6" class="empty-state">No direct Bulk/Block rows for this symbol in today\'s snapshot.</td></tr>'}</tbody>
      </table>`;
  } catch (err) {
    body.innerHTML = `<div class="empty-state">Failed to load stock details: ${esc(err.message)}</div>`;
  }
}

function populateSettingsForm() {
  const c = state.config;
  if (!c) return;
  document.getElementById("cfgMinVal").value = c.min_value_cr;
  document.getElementById("cfgPollSec").value = c.poll_interval_sec;
  document.getElementById("cfgVolMult").value = c.min_vol_mult;
  document.getElementById("cfgVolTurn").value = c.min_vol_turnover_cr;
  document.getElementById("cfgExcludeChurn").checked = !!c.exclude_churn;
  document.getElementById("cfgInstOnly").checked = !!c.institutions_only;
  document.getElementById("cfgVolAlerts").checked = !!c.alert_on_volume_spikes;
  document.getElementById("cfgWatchlistOnly").checked = !!c.watchlist_only;
  document.getElementById("cfgWatchlist").value = (c.watchlist || []).join(", ");

  const ch = c.channels || {};
  document.getElementById("chWinToast").checked = !!ch.windows_toast;
  document.getElementById("chGmailSmtp").checked = !!ch.gmail_smtp;
  document.getElementById("chGmailCli").checked = !!ch.gmail_cli_draft;
  document.getElementById("chTelegram").checked = !!ch.telegram;
  document.getElementById("chNtfy").checked = !!ch.ntfy;
  document.getElementById("chWebhook").checked = !!ch.webhook;
  document.getElementById("cfgEmailTo").value = c.email_to || "";

  const sec = c.secrets_configured || {};
  document.getElementById("gmailCliStatus").textContent = sec.gmail_cli_available ? "CLI ready" : "local only";
  document.getElementById("secGmailStatus").textContent = sec.gmail_app_password ? "Configured ✓" : "";
  document.getElementById("secTgStatus").textContent = sec.telegram ? "Configured ✓" : "";
  document.getElementById("secNtfyStatus").textContent = sec.ntfy ? "Configured ✓" : "";
  document.getElementById("secWebhookStatus").textContent = sec.webhook ? "Configured ✓" : "";
  document.getElementById("settingsSaveMsg").textContent = "";

  const hasPat = !!localStorage.getItem(STORAGE_PAT_KEY);
  document.getElementById("secGhPatStatus").textContent = hasPat ? "Saved in browser ✓" : "";
  document.getElementById("cfgGhPat").value = "";

  const cloudNotice = document.getElementById("cloudNoticeBox");
  const submitBtn = document.querySelector("#settingsForm button[type='submit']");
  if (state.cloudMode) {
    cloudNotice.classList.remove("hidden");
    cloudNotice.innerHTML =
      "<strong>☁ Running in 24/7 GitHub Cloud Mode:</strong> Threshold rules &amp; alert secrets are stored in your GitHub repo Settings → Secrets. To enable <strong>1-Tap Live Scan</strong> directly from your phone, paste a fine-grained GitHub Token (<code>Actions: Read &amp; Write</code> on <code>instiflow-india</code>) above and click Save.";
    submitBtn.disabled = false;
    submitBtn.textContent = "Save Mobile Token";
  } else {
    cloudNotice.classList.add("hidden");
    submitBtn.disabled = false;
    submitBtn.textContent = "Save Rules & Apply";
  }
}

function applyPayload(data, triggerNewFeedback = false) {
  if (data.snapshot) state.snapshot = data.snapshot;
  if (data.config) state.config = data.config;
  if (data.alerts) {
    state.alerts = data.alerts.alerts || [];
    state.unreadCount = data.alerts.unread_count || 0;
  }
  if (data.scanner && data.scanner.next_scan_in_sec !== undefined) {
    state.nextScanInSec = data.scanner.next_scan_in_sec;
  }

  if (triggerNewFeedback && data.new_alerts && data.new_alerts.length > 0) {
    const newest = data.new_alerts[0];
    showLiveBanner(newest);
    playAlertChime(newest.side);
    sendBrowserPush(newest);
  } else if (state.alerts.length > 0 && state.alerts[0].triggered_epoch > state.lastSeenAlertEpoch && state.lastSeenAlertEpoch > 0) {
    const newest = state.alerts[0];
    showLiveBanner(newest);
    playAlertChime(newest.side);
    sendBrowserPush(newest);
  }
  if (state.alerts.length > 0) {
    state.lastSeenAlertEpoch = Math.max(state.lastSeenAlertEpoch, state.alerts[0].triggered_epoch || 0);
  }

  renderHeaderAndKpis();
  renderActiveTab();
  renderAlertsRail();
}

async function loadCloudSnapshot(triggerNewFeedback = false) {
  const ts = Date.now();
  const [localSnap, rawSnap] = await Promise.all([
    apiGet(`./data/snapshot.json?ts=${ts}`).catch(() => null),
    apiGet(`${RAW_CLOUD_BASE}/snapshot.json?ts=${ts}`).catch(() => null),
  ]);
  const useRaw =
    rawSnap && (!localSnap || Number(rawSnap.fetched_epoch || 0) >= Number(localSnap.fetched_epoch || 0));
  const base = useRaw ? RAW_CLOUD_BASE : "./data";
  state.cloudDataBase = base;
  const snapshot = useRaw ? rawSnap : localSnap;
  if (!snapshot) throw new Error("Unable to fetch cloud snapshot");

  const [alerts, config] = await Promise.all([
    apiGet(`${base}/alerts.json?ts=${ts}`),
    apiGet(`${base}/config.json?ts=${ts}`).catch(() => ({
      min_value_cr: 10,
      exclude_churn: true,
      institutions_only: false,
      watchlist: [],
      channels: { dashboard: true },
    })),
  ]);
  state.chartsCache = null;
  const localWl = loadLocalWatchlist();
  config.watchlist = Array.from(new Set([...(config.watchlist || []), ...localWl])).sort();
  const readIds = loadLocalReadIds();
  const alertList = (alerts.alerts || []).map((a) => ({ ...a, read: a.read || readIds.has(a.alert_id) }));
  const unread = alertList.filter((a) => !a.read).length;
  applyPayload(
    {
      snapshot,
      config,
      alerts: { alerts: alertList, unread_count: unread },
    },
    triggerNewFeedback
  );
}

async function triggerLiveCloudScan(btn) {
  const pat = localStorage.getItem(STORAGE_PAT_KEY);
  if (!pat) {
    await loadCloudSnapshot(true);
    return;
  }
  const hdrs = {
    Authorization: `Bearer ${pat}`,
    Accept: "application/vnd.github+json",
    "Content-Type": "application/json",
  };
  const disp = await fetch(
    "https://api.github.com/repos/gg2912gg/instiflow-india/actions/workflows/instiflow-watcher.yml/dispatches",
    { method: "POST", headers: hdrs, body: JSON.stringify({ ref: "main" }) }
  );
  if (!disp.ok) {
    await loadCloudSnapshot(true);
    return;
  }
  const prevEpoch = Number(state.snapshot?.fetched_epoch || 0);
  for (let i = 0; i < 18; i += 1) {
    btn.textContent = `Live Scanning (${(i + 1) * 3}s)...`;
    await new Promise((r) => setTimeout(r, 3000));
    try {
      const rawSnap = await apiGet(`${RAW_CLOUD_BASE}/snapshot.json?ts=${Date.now()}`);
      if (Number(rawSnap?.fetched_epoch || 0) > prevEpoch) {
        await loadCloudSnapshot(true);
        return;
      }
    } catch (_) {}
  }
  await loadCloudSnapshot(true);
}

async function loadInitial() {
  const host = window.location.hostname;
  const likelyStatic = host.endsWith("github.io") || host.endsWith("pages.dev") || host.endsWith("netlify.app");
  document.querySelector(".workspace-grid").classList.add("mobile-feeds");
  if (!likelyStatic) {
    try {
      const data = await apiGet("/api/snapshot");
      state.cloudMode = false;
      applyPayload(data, false);
      return;
    } catch (_) {
      // Fall back to static cloud JSON files when served without FastAPI backend
    }
  }
  try {
    state.cloudMode = true;
    await loadCloudSnapshot(false);
  } catch (err) {
    document.getElementById("tableWrap").innerHTML = `<div class="empty-state">Error loading feeds: ${esc(err.message)}</div>`;
  }
}

// Event Wiring
document.getElementById("mainTabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab");
  if (!btn) return;
  document.querySelectorAll("#mainTabs .tab").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  state.activeTab = btn.dataset.tab;
  renderActiveTab();
});

document.getElementById("searchInput").addEventListener("input", (e) => {
  state.search = e.target.value;
  renderActiveTab();
});
document.getElementById("sideFilter").addEventListener("change", (e) => {
  state.side = e.target.value;
  renderActiveTab();
});
document.getElementById("typeFilter").addEventListener("change", (e) => {
  state.dealType = e.target.value;
  renderActiveTab();
});
document.getElementById("entityFilter").addEventListener("change", (e) => {
  state.entity = e.target.value;
  renderActiveTab();
});
document.getElementById("minValPills").addEventListener("click", (e) => {
  const btn = e.target.closest(".pill");
  if (!btn) return;
  document.querySelectorAll("#minValPills .pill").forEach((p) => p.classList.remove("active"));
  btn.classList.add("active");
  state.minValueCr = Number(btn.dataset.min || 0);
  renderActiveTab();
});

document.getElementById("railFilters").addEventListener("click", (e) => {
  const btn = e.target.closest(".rail-pill");
  if (!btn) return;
  document.querySelectorAll("#railFilters .rail-pill").forEach((p) => p.classList.remove("active"));
  btn.classList.add("active");
  state.railFilter = btn.dataset.rfilter;
  renderAlertsRail();
});

async function toggleSymbolWatchlist(sym) {
  if (state.cloudMode) {
    const cur = new Set((state.config && state.config.watchlist) || []);
    if (cur.has(sym)) cur.delete(sym);
    else cur.add(sym);
    const updated = Array.from(cur).sort();
    if (state.config) state.config.watchlist = updated;
    saveLocalWatchlist(updated);
    return updated;
  }
  const res = await apiPost(`/api/watchlist/${encodeURIComponent(sym)}`);
  if (state.config) state.config.watchlist = res.watchlist;
  return res.watchlist;
}

document.getElementById("mobileViewBar").addEventListener("click", (e) => {
  const btn = e.target.closest(".mobile-view-btn");
  if (!btn) return;
  document.querySelectorAll(".mobile-view-btn").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  const view = btn.dataset.mview;
  state.mobileView = view;
  const grid = document.querySelector(".workspace-grid");
  grid.classList.remove("mobile-feeds", "mobile-alerts");
  grid.classList.add(view === "alerts" ? "mobile-alerts" : "mobile-feeds");
});

document.getElementById("tableWrap").addEventListener("click", async (e) => {
  const astageBtn = e.target.closest("[data-astage]");
  if (astageBtn) {
    state.accumStage = astageBtn.dataset.astage;
    renderActiveTab();
    return;
  }
  const starBtn = e.target.closest("[data-star]");
  if (starBtn) {
    e.stopPropagation();
    await toggleSymbolWatchlist(starBtn.dataset.star);
    renderActiveTab();
    renderAlertsRail();
    return;
  }
  const tr = e.target.closest("tr[data-symbol]");
  if (tr) openStockModal(tr.dataset.symbol);
});

document.getElementById("alertsList").addEventListener("click", (e) => {
  const card = e.target.closest(".alert-card[data-symbol]");
  if (card) openStockModal(card.dataset.symbol);
});

document.getElementById("modalWatchBtn").addEventListener("click", async () => {
  if (!state.currentModalSymbol) return;
  const wl = await toggleSymbolWatchlist(state.currentModalSymbol);
  const inWl = wl.includes(state.currentModalSymbol);
  const btn = document.getElementById("modalWatchBtn");
  btn.textContent = inWl ? "★ In Watchlist" : "☆ Add to Watchlist";
  renderActiveTab();
  renderAlertsRail();
});

document.getElementById("scanNowBtn").addEventListener("click", async () => {
  const btn = document.getElementById("scanNowBtn");
  btn.disabled = true;
  btn.textContent = state.cloudMode ? "Live Syncing..." : "Scanning...";
  try {
    if (state.cloudMode) {
      await triggerLiveCloudScan(btn);
    } else {
      const data = await apiPost("/api/scan");
      applyPayload(data, true);
    }
  } finally {
    btn.disabled = false;
    btn.innerHTML = state.cloudMode
      ? `<span class="btn-icon">↻</span> ${localStorage.getItem(STORAGE_PAT_KEY) ? "Live Scan Now" : "Refresh Cloud"}`
      : `<span class="btn-icon">↻</span> Scan Now`;
  }
});

document.getElementById("testAlertBtn").addEventListener("click", async () => {
  const btn = document.getElementById("testAlertBtn");
  btn.disabled = true;
  try {
    if (state.cloudMode) {
      const top = state.alerts[0] || {
        alert_id: `PREVIEW:${Date.now()}`,
        category: "BLOCK_DEAL",
        exchange: "NSE",
        symbol: "SHADOWFAX",
        side: "BUY",
        price: 300.4,
        qty: 2124526,
        value_cr: 63.82,
        client_name: "SMALLCAP WORLD FUND INC (Preview)",
        entity_label: "FPI / Global Fund",
        triggered_at: "Now",
        triggered_epoch: Date.now() / 1000,
        read: false,
        headline: "PREVIEW · NSE BLOCK BUY: SHADOWFAX @ Rs 300.40 (Rs 63.82 Cr) — Cloud alerts send automatically via Email/Telegram/ntfy",
        deliveries: { preview: "OK" },
      };
      showLiveBanner(top);
      playAlertChime(top.side);
      sendBrowserPush(top);
      return;
    }
    const res = await apiPost("/api/alerts/test");
    state.alerts = res.alerts.alerts || [];
    state.unreadCount = res.alerts.unread_count || 0;
    showLiveBanner(res.alert);
    playAlertChime(res.alert.side);
    sendBrowserPush(res.alert);
    renderHeaderAndKpis();
    renderAlertsRail();
  } finally {
    btn.disabled = false;
  }
});

document.getElementById("markReadBtn").addEventListener("click", async () => {
  if (state.cloudMode) {
    const ids = loadLocalReadIds();
    state.alerts.forEach((a) => {
      a.read = true;
      ids.add(a.alert_id);
    });
    saveLocalReadIds(ids);
    state.unreadCount = 0;
    renderHeaderAndKpis();
    renderAlertsRail();
    return;
  }
  const res = await apiPost("/api/alerts/read");
  state.alerts = res.alerts || [];
  state.unreadCount = res.unread_count || 0;
  renderHeaderAndKpis();
  renderAlertsRail();
});

document.getElementById("clearAlertsBtn").addEventListener("click", async () => {
  if (state.cloudMode) {
    state.alerts = [];
    state.unreadCount = 0;
    renderHeaderAndKpis();
    renderAlertsRail();
    return;
  }
  const res = await apiPost("/api/alerts/clear");
  state.alerts = res.alerts || [];
  state.unreadCount = res.unread_count || 0;
  renderHeaderAndKpis();
  renderAlertsRail();
});

document.getElementById("exportCsvBtn").addEventListener("click", () => {
  if (!state.cloudMode) {
    window.location.href = "/api/export/csv";
    return;
  }
  const rows = state.snapshot?.directional_deals || [];
  const header = ["Date", "Exchange", "DealType", "Symbol", "Company", "Side", "Qty", "DealPrice_INR", "CMP_INR", "SpreadPct", "Value_Cr", "ClientName", "EntityType"];
  const lines = [header.join(",")];
  for (const r of rows) {
    const vals = [r.date, r.exchange, r.deal_type, r.symbol, r.company_name, r.side, r.qty, r.price, r.cmp ?? "", r.spread_vs_deal_pct ?? "", r.value_cr, r.client_name, r.entity_label];
    lines.push(vals.map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(","));
  }
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `institutional_deals_${(state.snapshot?.as_on_date || "latest").replace(/\s+/g, "_")}.csv`;
  a.click();
});

document.getElementById("soundToggleBtn").addEventListener("click", (e) => {
  state.soundEnabled = !state.soundEnabled;
  e.currentTarget.classList.toggle("active", state.soundEnabled);
  e.currentTarget.textContent = state.soundEnabled ? "🔊 Sound ON" : "🔇 Sound OFF";
});

document.getElementById("browserNotifyBtn").addEventListener("click", async (e) => {
  if (!("Notification" in window)) return;
  const perm = await Notification.requestPermission();
  e.currentTarget.classList.toggle("active", perm === "granted");
  e.currentTarget.textContent = perm === "granted" ? "🖥 Push ON" : "🖥 Push Blocked";
});

document.getElementById("dismissBannerBtn").addEventListener("click", () => {
  document.getElementById("liveBanner").classList.add("hidden");
});

document.getElementById("settingsBtn").addEventListener("click", () => {
  populateSettingsForm();
  document.getElementById("settingsModal").classList.remove("hidden");
});

document.querySelectorAll("[data-close]").forEach((el) => {
  el.addEventListener("click", () => {
    document.getElementById(el.dataset.close).classList.add("hidden");
  });
});

document.getElementById("settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const ghPat = document.getElementById("cfgGhPat").value.trim();
  if (ghPat) {
    localStorage.setItem(STORAGE_PAT_KEY, ghPat);
  }
  if (state.cloudMode) {
    document.getElementById("settingsSaveMsg").textContent = ghPat ? "Mobile Live Token saved ✓" : "Nothing changed";
    renderHeaderAndKpis();
    setTimeout(() => document.getElementById("settingsModal").classList.add("hidden"), 550);
    return;
  }
  const payload = {
    min_value_cr: Number(document.getElementById("cfgMinVal").value || 10),
    poll_interval_sec: Number(document.getElementById("cfgPollSec").value || 90),
    min_vol_mult: Number(document.getElementById("cfgVolMult").value || 4),
    min_vol_turnover_cr: Number(document.getElementById("cfgVolTurn").value || 250),
    exclude_churn: document.getElementById("cfgExcludeChurn").checked,
    institutions_only: document.getElementById("cfgInstOnly").checked,
    alert_on_volume_spikes: document.getElementById("cfgVolAlerts").checked,
    watchlist_only: document.getElementById("cfgWatchlistOnly").checked,
    watchlist: document.getElementById("cfgWatchlist").value,
    email_to: document.getElementById("cfgEmailTo").value,
    channels: {
      dashboard: true,
      windows_toast: document.getElementById("chWinToast").checked,
      gmail_smtp: document.getElementById("chGmailSmtp").checked,
      gmail_cli_draft: document.getElementById("chGmailCli").checked,
      telegram: document.getElementById("chTelegram").checked,
      ntfy: document.getElementById("chNtfy").checked,
      webhook: document.getElementById("chWebhook").checked,
    },
  };
  const gmailPw = document.getElementById("cfgGmailAppPw").value.trim();
  const tgToken = document.getElementById("cfgTgToken").value.trim();
  const tgChat = document.getElementById("cfgTgChatId").value.trim();
  const ntfyTopic = document.getElementById("cfgNtfyTopic").value.trim();
  const whUrl = document.getElementById("cfgWebhookUrl").value.trim();
  if (gmailPw) payload.gmail_app_password = gmailPw;
  if (tgToken) payload.telegram_bot_token = tgToken;
  if (tgChat) payload.telegram_chat_id = tgChat;
  if (ntfyTopic) payload.ntfy_topic = ntfyTopic;
  if (whUrl) payload.webhook_url = whUrl;

  const res = await apiPost("/api/config", payload);
  applyPayload({ config: res.config, alerts: res.alerts }, false);
  document.getElementById("settingsSaveMsg").textContent = "Saved & applied ✓";
  setTimeout(() => document.getElementById("settingsModal").classList.add("hidden"), 550);
});

// Periodic lightweight UI sync + countdown ticker
setInterval(() => {
  if (state.cloudMode) return;
  if (state.nextScanInSec > 0) state.nextScanInSec -= 1;
  document.getElementById("nextScanText").textContent = `${state.nextScanInSec}s`;
}, 1000);

setInterval(async () => {
  try {
    if (state.cloudMode) {
      await loadCloudSnapshot(true);
    } else {
      const data = await apiGet("/api/snapshot");
      applyPayload(data, true);
    }
  } catch (_) {}
}, 30000);

loadInitial();

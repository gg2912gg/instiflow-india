"""Multi-factor Indian Stock Institutional Accumulation Analyzer."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
import io
import re
import time
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

IST = ZoneInfo("Asia/Kolkata")
NSE_BHAV_URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{ddmmyyyy}.csv"

# Common NSE ETF / Liquid / Gilt / Index fund symbol patterns to exclude from stock accumulation picks
ETF_EXCLUDE_RE = re.compile(
    r"(BEES|ETF|IETF|LIQUID|GILT|GOLD|SILVER|BHARAT22|CPSEETF|MON100|MAFANG|HANGSENG|NIFTY|SENSEX|NEXT50|MIDCAP|SMALLCAP|SDL2|BOND|CASE$|ADD$|PVTBANK$|SBIBANKNIF|SBIPVTBNK|HDFCSML|ABSLLIQUID|AXISILVER|KOTAKSILV|ICICIB22|SETFNIF)",
    re.I,
)


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "" or val == "-":
        return default
    try:
        return float(str(val).replace(",", "").strip())
    except (ValueError, TypeError):
        return default


def _to_int(val: Any, default: int = 0) -> int:
    return int(round(_to_float(val, float(default))))


def _is_etf_or_fund(symbol: str) -> bool:
    s = (symbol or "").upper().strip()
    if not s:
        return True
    if ETF_EXCLUDE_RE.search(s):
        return True
    return False


def _compute_rsi(closes: pd.Series, period: int = 14) -> float | None:
    if len(closes) < period + 2:
        return None
    delta = closes.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    last_gain = float(gain.iloc[-1])
    last_loss = float(loss.iloc[-1])
    if last_loss == 0:
        return 100.0 if last_gain > 0 else 50.0
    rs = last_gain / last_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _compute_technicals(df: pd.DataFrame) -> dict[str, Any]:
    if df is None or df.empty or len(df) < 15:
        return {}
    closes = df["Close"].dropna()
    volumes = df["Volume"].dropna()
    highs = df["High"].dropna()
    lows = df["Low"].dropna()
    if len(closes) < 15:
        return {}

    cmp_val = float(closes.iloc[-1])
    prev_val = float(closes.iloc[-2]) if len(closes) >= 2 else cmp_val
    chg_1d = ((cmp_val - prev_val) / prev_val * 100) if prev_val else 0.0
    close_5d = float(closes.iloc[-6]) if len(closes) >= 6 else float(closes.iloc[0])
    chg_5d = ((cmp_val - close_5d) / close_5d * 100) if close_5d else 0.0
    close_20d = float(closes.iloc[-21]) if len(closes) >= 21 else float(closes.iloc[0])
    chg_20d = ((cmp_val - close_20d) / close_20d * 100) if close_20d else 0.0

    ema20 = float(closes.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(closes.ewm(span=50, adjust=False).mean().iloc[-1]) if len(closes) >= 35 else ema20
    rsi14 = _compute_rsi(closes, 14)

    # 20-day Up-Volume vs Down-Volume ratio & On-Balance Volume slope
    recent = df.tail(21).copy()
    recent["diff"] = recent["Close"].diff()
    up_vol = float(recent.loc[recent["diff"] > 0, "Volume"].sum())
    dn_vol = float(recent.loc[recent["diff"] < 0, "Volume"].sum())
    up_dn_vol_ratio = round(up_vol / max(1.0, dn_vol), 2)

    obv = (recent["Volume"] * recent["diff"].apply(lambda d: 1 if d > 0 else (-1 if d < 0 else 0))).cumsum()
    obv_rising = bool(len(obv) >= 10 and obv.iloc[-1] > obv.iloc[:-5].mean())

    avg_vol_20 = float(volumes.tail(21).iloc[:-1].mean()) if len(volumes) >= 5 else float(volumes.mean())
    vol_vs_20d = round(float(volumes.iloc[-1]) / max(1.0, avg_vol_20), 2)

    high_60d = float(highs.tail(60).max())
    low_20d = float(lows.tail(20).min())
    high_20d = float(highs.tail(20).max())
    dist_from_high_pct = round(((cmp_val - high_60d) / high_60d) * 100, 2) if high_60d else 0.0
    dist_above_ema20_pct = round(((cmp_val - ema20) / ema20) * 100, 2) if ema20 else 0.0
    range_20d_pct = round(((high_20d - low_20d) / max(0.01, low_20d)) * 100, 2)

    return {
        "cmp": round(cmp_val, 2),
        "chg_1d_pct": round(chg_1d, 2),
        "chg_5d_pct": round(chg_5d, 2),
        "chg_20d_pct": round(chg_20d, 2),
        "ema20": round(ema20, 2),
        "ema50": round(ema50, 2),
        "above_ema20": cmp_val >= ema20 * 0.995,
        "above_ema50": cmp_val >= ema50 * 0.99,
        "rsi14": rsi14,
        "up_dn_vol_ratio": up_dn_vol_ratio,
        "obv_rising": obv_rising,
        "vol_vs_20d": vol_vs_20d,
        "high_60d": round(high_60d, 2),
        "low_20d": round(low_20d, 2),
        "dist_from_60d_high_pct": dist_from_high_pct,
        "dist_above_ema20_pct": dist_above_ema20_pct,
        "range_20d_pct": range_20d_pct,
    }


class AccumulationAnalyzer:
    """Computes institutional accumulation scores across Bhavcopy delivery, deals, F&O OI, and price action."""

    def __init__(self) -> None:
        self._bhav_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._tech_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def fetch_recent_bhavcopies(self, session: Any, num_days: int = 5) -> list[tuple[str, list[dict[str, Any]]]]:
        """Download and cache the latest N trading days of NSE full Bhavcopy (with delivery %)."""
        now = datetime.now(IST)
        now_ts = time.time()
        results: list[tuple[str, list[dict[str, Any]]]] = []

        for offset in range(0, 14):
            if len(results) >= num_days:
                break
            dt = now - timedelta(days=offset)
            if dt.weekday() >= 5:
                continue
            key = dt.strftime("%d%m%Y")
            label = dt.strftime("%d-%b-%Y")

            cached = self._bhav_cache.get(key)
            if cached and (now_ts - cached[0] < 3600):
                if cached[1]:
                    results.append((label, cached[1]))
                continue

            url = NSE_BHAV_URL.format(ddmmyyyy=key)
            try:
                r = session.get(url, headers={"Referer": "https://www.nseindia.com/"}, timeout=15)
                if r.status_code != 200 or "DELIV_PER" not in r.text[:300]:
                    self._bhav_cache[key] = (now_ts - 2400, [])
                    continue
                rows: list[dict[str, Any]] = []
                reader = csv.DictReader(io.StringIO(r.text))
                for raw in reader:
                    row = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
                    if row.get("SERIES") != "EQ":
                        continue
                    sym = row.get("SYMBOL", "").upper()
                    if not sym or _is_etf_or_fund(sym):
                        continue
                    turnover_cr = round(_to_float(row.get("TURNOVER_LACS")) / 100.0, 2)
                    deliv_pct = round(_to_float(row.get("DELIV_PER")), 2)
                    deliv_qty = _to_int(row.get("DELIV_QTY"))
                    ttl_qty = _to_int(row.get("TTL_TRD_QNTY"))
                    close_p = round(_to_float(row.get("CLOSE_PRICE")), 2)
                    prev_p = round(_to_float(row.get("PREV_CLOSE")), 2)
                    open_p = round(_to_float(row.get("OPEN_PRICE")), 2)
                    if close_p <= 15 or turnover_cr < 5.0 or ttl_qty <= 0:
                        continue
                    chg_pct = round(((close_p - prev_p) / prev_p) * 100, 2) if prev_p > 0 else 0.0
                    rows.append(
                        {
                            "date": row.get("DATE1") or label,
                            "symbol": sym,
                            "close": close_p,
                            "open": open_p,
                            "prev_close": prev_p,
                            "chg_pct": chg_pct,
                            "ttl_qty": ttl_qty,
                            "deliv_qty": deliv_qty,
                            "deliv_pct": deliv_pct,
                            "turnover_cr": turnover_cr,
                        }
                    )
                self._bhav_cache[key] = (now_ts, rows)
                if rows:
                    results.append((label, rows))
            except Exception:
                continue

        # Order chronological: oldest -> newest
        results.reverse()
        return results

    def _batch_technicals(self, symbols: list[str], ttl_sec: int = 300) -> dict[str, dict[str, Any]]:
        now_ts = time.time()
        out: dict[str, dict[str, Any]] = {}
        to_fetch: list[str] = []
        for sym in symbols:
            if not sym or not re.match(r"^[A-Z0-9&-]+$", sym):
                continue
            cached = self._tech_cache.get(sym)
            if cached and (now_ts - cached[0] < ttl_sec):
                out[sym] = cached[1]
            else:
                to_fetch.append(sym)

        if not to_fetch:
            return out

        yf_map = {f"{s}.NS": s for s in to_fetch[:50]}
        try:
            df = yf.download(
                tickers=list(yf_map.keys()),
                period="3mo",
                interval="1d",
                group_by="ticker",
                progress=False,
                threads=True,
                auto_adjust=False,
            )
            if df is not None and not df.empty:
                is_multi = isinstance(df.columns, pd.MultiIndex)
                for yf_tick, sym in yf_map.items():
                    try:
                        sub = df[yf_tick] if is_multi else df
                        tech = _compute_technicals(sub.dropna(subset=["Close"]))
                        if tech:
                            self._tech_cache[sym] = (now_ts, tech)
                            out[sym] = tech
                    except Exception:
                        continue
        except Exception:
            pass
        return out

    def analyze(
        self,
        session: Any,
        directional_deals: list[dict[str, Any]],
        live_block_deals: list[dict[str, Any]],
        volume_shockers: list[dict[str, Any]],
        oi_spurts: list[dict[str, Any]],
        is_live: bool,
    ) -> dict[str, Any]:
        """Run multi-factor institutional accumulation analysis and return ranked buy watchlist."""
        bhav_days = self.fetch_recent_bhavcopies(session, num_days=5)
        per_sym: dict[str, list[dict[str, Any]]] = {}
        for _dt_label, rows in bhav_days:
            for r in rows:
                per_sym.setdefault(r["symbol"], []).append(r)

        # Index live & institutional catalysts by symbol
        inst_buys: dict[str, list[dict[str, Any]]] = {}
        for d in directional_deals:
            if d["side"] == "BUY" and (d["is_institution"] or d["entity_code"] == "MARQUEE") and d["value_cr"] >= 3.0:
                inst_buys.setdefault(d["symbol"], []).append(d)

        live_blocks_map: dict[str, dict[str, Any]] = {}
        for b in live_block_deals:
            live_blocks_map[b["symbol"]] = b

        vol_map: dict[str, dict[str, Any]] = {}
        for v in volume_shockers:
            if not _is_etf_or_fund(v["symbol"]) and v.get("p_change", 0.0) > 0:
                vol_map[v["symbol"]] = v

        oi_map: dict[str, dict[str, Any]] = {}
        for o in oi_spurts:
            if o.get("avg_oi_chg_pct", 0.0) >= 4.0:
                oi_map[o["symbol"]] = o

        # Stage 1: Quantitative pre-scoring from Bhavcopy delivery + catalysts
        pre_candidates: list[dict[str, Any]] = []
        all_syms = set(per_sym.keys()) | set(inst_buys.keys()) | set(vol_map.keys()) | set(live_blocks_map.keys())

        for sym in all_syms:
            if _is_etf_or_fund(sym):
                continue
            hist = per_sym.get(sym, [])
            has_catalyst = sym in inst_buys or sym in vol_map or sym in live_blocks_map or sym in oi_map
            if len(hist) < 3 and not has_catalyst:
                continue

            if hist:
                latest = hist[-1]
                avg_turnover = sum(x["turnover_cr"] for x in hist) / len(hist)
                # Filter out micro-turnover stocks unless backed by direct institutional deal
                if avg_turnover < 15.0 and sym not in inst_buys and sym not in live_blocks_map:
                    continue
                avg_deliv_pct = round(sum(x["deliv_pct"] for x in hist) / len(hist), 1)
                prior_deliv_qtys = [x["deliv_qty"] for x in hist[:-1]]
                base_deliv = (sum(prior_deliv_qtys) / len(prior_deliv_qtys)) if prior_deliv_qtys else latest["deliv_qty"]
                deliv_surge = round(latest["deliv_qty"] / max(1.0, base_deliv), 2)
                high_deliv_days = sum(1 for x in hist if x["deliv_pct"] >= 50.0)
                up_deliv_days = sum(1 for x in hist if x["deliv_pct"] >= 45.0 and x["chg_pct"] >= -0.3)
                up_deliv_val = sum(x["turnover_cr"] * (x["deliv_pct"] / 100.0) for x in hist if x["chg_pct"] >= 0)
                dn_deliv_val = sum(x["turnover_cr"] * (x["deliv_pct"] / 100.0) for x in hist if x["chg_pct"] < 0)
                deliv_bias_ratio = round(up_deliv_val / max(1.0, dn_deliv_val), 2)
                bhav_chg_5d = round(((latest["close"] - hist[0]["close"]) / max(0.01, hist[0]["close"])) * 100, 2)
            else:
                latest = {"close": 0.0, "deliv_pct": 0.0, "turnover_cr": 0.0, "chg_pct": 0.0}
                avg_turnover = 0.0
                avg_deliv_pct = 0.0
                deliv_surge = 1.0
                high_deliv_days = 0
                up_deliv_days = 0
                deliv_bias_ratio = 1.0
                bhav_chg_5d = 0.0

            # Pre-filter: require meaningful delivery strength OR direct institutional/volume catalyst
            pre_score = 0.0
            if avg_deliv_pct >= 50:
                pre_score += min(25.0, (avg_deliv_pct - 40) * 0.8)
            if latest["deliv_pct"] >= 55:
                pre_score += 10.0
            if deliv_surge >= 1.4:
                pre_score += min(15.0, (deliv_surge - 1.0) * 8.0)
            if up_deliv_days >= 3:
                pre_score += 8.0
            if deliv_bias_ratio >= 1.5 and up_deliv_val > 25:
                pre_score += 8.0
            if sym in inst_buys:
                pre_score += 25.0
            if sym in live_blocks_map:
                pre_score += 18.0
            if sym in vol_map:
                pre_score += 15.0
            if sym in oi_map:
                pre_score += 10.0

            if pre_score < 22.0:
                continue

            pre_candidates.append(
                {
                    "symbol": sym,
                    "pre_score": pre_score,
                    "hist": hist,
                    "latest_bhav": latest,
                    "avg_turnover_cr": round(avg_turnover, 2),
                    "avg_5d_deliv_pct": avg_deliv_pct,
                    "latest_deliv_pct": latest["deliv_pct"],
                    "deliv_surge_x": deliv_surge,
                    "high_deliv_days": high_deliv_days,
                    "up_deliv_days": up_deliv_days,
                    "deliv_bias_ratio": deliv_bias_ratio,
                    "bhav_chg_5d": bhav_chg_5d,
                }
            )

        pre_candidates.sort(key=lambda x: x["pre_score"], reverse=True)
        top_candidates = pre_candidates[:45]

        # Stage 2: Enrich top 45 with 3-month technical buying structure via yfinance
        tech_map = self._batch_technicals([c["symbol"] for c in top_candidates], ttl_sec=180 if is_live else 1800)

        picks: list[dict[str, Any]] = []
        for c in top_candidates:
            sym = c["symbol"]
            tech = tech_map.get(sym, {})
            vol_item = vol_map.get(sym)
            oi_item = oi_map.get(sym)
            deals = inst_buys.get(sym, [])
            blk = live_blocks_map.get(sym)

            cmp_val = (vol_item["ltp"] if vol_item else None) or tech.get("cmp") or c["latest_bhav"].get("close") or 0.0
            if cmp_val <= 0:
                continue
            chg_1d = vol_item["p_change"] if vol_item else tech.get("chg_1d_pct", c["latest_bhav"].get("chg_pct", 0.0))
            chg_5d = tech.get("chg_5d_pct", c["bhav_chg_5d"])

            # Composite Score (0-100) across 4 pillars
            score = 0.0
            reasons: list[str] = []

            # 1) Delivery Conviction (max 35)
            deliv_pts = 0.0
            if c["avg_5d_deliv_pct"] >= 55:
                deliv_pts += 12.0
                reasons.append(f"5D Avg Delivery {c['avg_5d_deliv_pct']}%")
            elif c["avg_5d_deliv_pct"] >= 45:
                deliv_pts += 7.0
            if c["latest_deliv_pct"] >= 60:
                deliv_pts += 8.0
            if c["deliv_surge_x"] >= 1.5:
                deliv_pts += min(10.0, (c["deliv_surge_x"] - 1.0) * 5.0)
                reasons.append(f"Delivery Surge {c['deliv_surge_x']}x")
            if c["deliv_bias_ratio"] >= 1.5 and c["up_deliv_days"] >= 3:
                deliv_pts += 5.0
                reasons.append(f"{c['up_deliv_days']}/{len(c['hist'])} Green High-Deliv Days")
            score += min(35.0, deliv_pts)

            # 2) Technical Accumulation Trend & OBV (max 25)
            tech_pts = 0.0
            if tech.get("above_ema20") and tech.get("above_ema50"):
                tech_pts += 10.0
                reasons.append("Above EMA20 & EMA50")
            elif tech.get("above_ema20"):
                tech_pts += 5.0
            if tech.get("up_dn_vol_ratio", 0.0) >= 1.35:
                tech_pts += 8.0
                reasons.append(f"20D Up/Down Vol {tech['up_dn_vol_ratio']}x")
            if tech.get("obv_rising"):
                tech_pts += 7.0
                reasons.append("Rising OBV")
            score += min(25.0, tech_pts)

            # 3) Direct Institutional / Live Footprint (max 25)
            inst_pts = 0.0
            inst_names: list[str] = []
            inst_buy_price = None
            if deals:
                total_buy_cr = round(sum(d["value_cr"] for d in deals), 2)
                inst_buy_price = deals[0]["price"]
                inst_names = [f"{d['client_name']} (₹{d['price']:,.2f}, ₹{d['value_cr']:.1f} Cr)" for d in deals[:2]]
                inst_pts += min(20.0, 12.0 + total_buy_cr * 0.15)
                reasons.append(f"Direct Insti Buy ₹{total_buy_cr:.1f} Cr @ ₹{inst_buy_price:,.2f}")
            if blk:
                inst_pts += 12.0
                inst_names.append(f"{blk['exchange']} Block ₹{blk['price']:,.2f} (₹{blk['value_cr']:.1f} Cr)")
                reasons.append(f"Live Block Window ₹{blk['value_cr']:.1f} Cr")
            if vol_item:
                inst_pts += min(12.0, 6.0 + vol_item["vol_mult_1w"] * 0.4)
                reasons.append(f"Live Vol {vol_item['vol_mult_1w']:.1f}x (₹{vol_item['turnover_cr']:.0f} Cr)")
            if oi_item:
                inst_pts += 8.0
                reasons.append(f"F&O OI +{oi_item['avg_oi_chg_pct']:.1f}%")
            score += min(25.0, inst_pts)

            # 4) Buy-Zone Risk/Reward Quality (max 15, penalize parabolic chase!)
            rsi = tech.get("rsi14")
            dist_ema20 = tech.get("dist_above_ema20_pct", 0.0)
            rr_pts = 0.0
            if rsi is not None:
                if 48 <= rsi <= 68:
                    rr_pts += 10.0
                    reasons.append(f"RSI {rsi} (Buy Zone)")
                elif 68 < rsi <= 76:
                    rr_pts += 5.0
                elif rsi > 78:
                    rr_pts -= 6.0
            if -2.5 <= dist_ema20 <= 6.5:
                rr_pts += 5.0
            elif dist_ema20 > 14.0 or chg_1d > 11.0:
                rr_pts -= 8.0
            score += rr_pts

            final_score = int(round(max(10.0, min(99.0, score))))

            # Determine Buy Stage classification
            is_extended = (chg_1d >= 10.0) or (dist_ema20 >= 13.0) or (rsi is not None and rsi >= 78.0)
            if is_extended:
                stage = "EXTENDED (WAIT PULLBACK)"
                stage_code = "EXTENDED"
            elif deals and (inst_buy_price and cmp_val <= inst_buy_price * 1.05):
                stage = "INSTI BUY ZONE"
                stage_code = "PRIME_BUY"
            elif c["avg_5d_deliv_pct"] >= 55.0 and tech.get("range_20d_pct", 99) <= 12.0 and tech.get("above_ema20"):
                stage = "STEALTH ACCUMULATION"
                stage_code = "STEALTH"
            elif tech.get("above_ema20") and tech.get("above_ema50") and (rsi is None or rsi <= 70):
                stage = "PRIME BUY ZONE"
                stage_code = "PRIME_BUY"
            else:
                stage = "ACCUMULATING"
                stage_code = "WATCH"

            ema20 = tech.get("ema20") or cmp_val * 0.97
            low_20d = tech.get("low_20d") or cmp_val * 0.93
            buy_low = round(min(cmp_val, ema20 * 0.995), 2)
            buy_high = round(cmp_val * 1.015, 2)
            invalidation = round(min(low_20d * 0.99, ema20 * 0.965), 2)

            picks.append(
                {
                    "symbol": sym,
                    "score": final_score,
                    "stage": stage,
                    "stage_code": stage_code,
                    "cmp": round(cmp_val, 2),
                    "chg_1d_pct": round(chg_1d, 2),
                    "chg_5d_pct": round(chg_5d, 2),
                    "latest_deliv_pct": c["latest_deliv_pct"],
                    "avg_5d_deliv_pct": c["avg_5d_deliv_pct"],
                    "deliv_surge_x": c["deliv_surge_x"],
                    "high_deliv_days": c["high_deliv_days"],
                    "avg_turnover_cr": c["avg_turnover_cr"],
                    "rsi14": rsi,
                    "ema20": tech.get("ema20"),
                    "ema50": tech.get("ema50"),
                    "up_dn_vol_ratio": tech.get("up_dn_vol_ratio"),
                    "obv_rising": tech.get("obv_rising"),
                    "dist_from_60d_high_pct": tech.get("dist_from_60d_high_pct"),
                    "buy_zone": f"₹{buy_low:,.2f} – ₹{buy_high:,.2f}",
                    "invalidation": invalidation,
                    "inst_deals": inst_names,
                    "reasons": reasons[:6],
                    "deliv_history": [
                        {
                            "date": x["date"],
                            "close": x["close"],
                            "chg_pct": x["chg_pct"],
                            "deliv_pct": x["deliv_pct"],
                            "deliv_qty": x["deliv_qty"],
                            "turnover_cr": x["turnover_cr"],
                        }
                        for x in c["hist"]
                    ],
                }
            )

        # Sort Prime Buy & Stealth setups ahead of Extended blowoffs when scores tie
        stage_priority = {"PRIME_BUY": 3, "STEALTH": 3, "WATCH": 2, "EXTENDED": 1}
        picks.sort(key=lambda p: (p["score"] + stage_priority.get(p["stage_code"], 0) * 3, p["avg_turnover_cr"]), reverse=True)

        return {
            "bhav_dates": [d[0] for d in bhav_days],
            "universe_scanned": len(per_sym),
            "picks": picks[:30],
        }

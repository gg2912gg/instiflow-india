"""Multi-source Indian Market Institutional Data Engine (NSE, BSE, SEBI SAST, yfinance)."""

from __future__ import annotations

import csv
from datetime import datetime, time as dtime
import io
import json
import logging
import re
import threading
import time
from typing import Any
from zoneinfo import ZoneInfo

from curl_cffi import requests as cffi_requests
import pandas as pd
import yfinance as yf

logging.getLogger("yfinance").setLevel(logging.CRITICAL)

from backend.accumulation import AccumulationAnalyzer
from backend.classifier import analyze_deals_directional, build_stock_consensus, classify_entity

IST = ZoneInfo("Asia/Kolkata")

NSE_HOME = "https://www.nseindia.com/"
NSE_LARGE_DEAL_PAGE = "https://www.nseindia.com/market-data/large-deals"
NSE_LARGE_DEAL_API = "https://www.nseindia.com/api/snapshot-capital-market-largedeal"
NSE_LIVE_BLOCK_PAGE = "https://www.nseindia.com/market-data/block-deal"
NSE_LIVE_BLOCK_API = "https://www.nseindia.com/api/block-deal"
NSE_BULK_CSV = "https://nsearchives.nseindia.com/content/equities/bulk.csv"
NSE_BLOCK_CSV = "https://nsearchives.nseindia.com/content/equities/block.csv"
NSE_FIIDII_API = "https://www.nseindia.com/api/fiidiiTradeReact"
NSE_VOL_GAINERS_API = "https://www.nseindia.com/api/live-analysis-volume-gainers"
NSE_ACTIVE_VAL_API = "https://www.nseindia.com/api/live-analysis-most-active-securities?index=value"
NSE_ACTIVE_VOL_API = "https://www.nseindia.com/api/live-analysis-most-active-securities?index=volume"
NSE_OI_SPURTS_API = "https://www.nseindia.com/api/live-analysis-oi-spurts-underlyings"
NSE_SAST_API = "https://www.nseindia.com/api/corporate-sast-reg29"

BSE_HOME_DEALS_API = "https://api.bseindia.com/BseIndiaAPI/api/HomeBulkblockDealNew/w?scripcode="
MC_BULK_BSE_URL = "https://www.moneycontrol.com/stocks/marketstats/bulk-deals/bse/"
MC_BLOCK_BSE_URL = "https://www.moneycontrol.com/stocks/marketstats/block-deals/bse/"


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "" or val == "-":
        return default
    try:
        return float(str(val).replace(",", "").strip())
    except (ValueError, TypeError):
        return default


def _to_int(val: Any, default: int = 0) -> int:
    return int(round(_to_float(val, float(default))))


def _parse_indian_lakh_str(val: Any) -> int:
    """Parse NSE volume strings like '221.74 L' or '2,422.89 L' into share counts."""
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val or "").replace(",", "").strip().upper()
    if not s or s == "-":
        return 0
    if s.endswith("L"):
        return int(_to_float(s[:-1]) * 1e5)
    if s.endswith("CR"):
        return int(_to_float(s[:-2]) * 1e7)
    return _to_int(s)


def _parse_cr_str(val: Any) -> float:
    """Parse turnover strings like '1,753.99 Cr' into float Cr."""
    if isinstance(val, (int, float)):
        return round(float(val), 2)
    s = str(val or "").replace(",", "").strip().upper()
    if s.endswith("CR"):
        return round(_to_float(s[:-2]), 2)
    return round(_to_float(s), 2)


def get_market_status(now: datetime | None = None) -> dict[str, Any]:
    """Return current Indian equity market phase and block deal window context."""
    now = now or datetime.now(IST)
    wd = now.weekday()  # 0=Mon .. 6=Sun
    t = now.time()

    if wd >= 5:
        phase, label, is_live = "WEEKEND", "Weekend · Last Session Replay", False
    elif dtime(8, 45) <= t <= dtime(9, 0):
        phase, label, is_live = "BLOCK_AM", "Morning Block Deal Window (08:45–09:00)", True
    elif dtime(9, 0) < t < dtime(9, 15):
        phase, label, is_live = "PRE_OPEN", "NSE/BSE Pre-Open Session", True
    elif dtime(9, 15) <= t <= dtime(15, 30):
        if dtime(14, 5) <= t <= dtime(14, 20):
            phase, label, is_live = "BLOCK_PM", "Afternoon Block Window (14:05–14:20)", True
        else:
            phase, label, is_live = "LIVE", "Market Live (09:15–15:30 IST)", True
    elif dtime(15, 30) < t <= dtime(21, 0):
        phase, label, is_live = "POST_MARKET", "Post-Market · Bulk/Block Disclosures", False
    else:
        phase, label, is_live = "CLOSED", "After Hours · Latest Session Data", False

    return {
        "phase": phase,
        "label": label,
        "is_live": is_live,
        "ist_time": now.strftime("%d %b %Y, %H:%M:%S IST"),
        "ist_iso": now.isoformat(),
    }


class MarketDataEngine:
    """Thread-safe warm-session client for NSE, BSE, Moneycontrol, and yfinance."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session: cffi_requests.Session | None = None
        self._nse_warmed_at: float = 0.0
        self._snapshot_cache: dict[str, Any] | None = None
        self._snapshot_at: float = 0.0
        self._cmp_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._history_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._accumulation = AccumulationAnalyzer()

    def _get_session(self, warm_nse: bool = False) -> cffi_requests.Session:
        with self._lock:
            if self._session is None:
                self._session = cffi_requests.Session(impersonate="chrome")
            if warm_nse and (time.time() - self._nse_warmed_at > 600):
                try:
                    self._session.get(NSE_HOME, timeout=12)
                    self._session.get(NSE_LARGE_DEAL_PAGE, headers={"Referer": NSE_HOME}, timeout=12)
                    self._nse_warmed_at = time.time()
                except Exception:
                    pass
            return self._session

    def _reset_session(self) -> None:
        with self._lock:
            self._session = cffi_requests.Session(impersonate="chrome")
            self._nse_warmed_at = 0.0

    def _nse_get_json(self, url: str, referer: str = NSE_HOME) -> Any:
        s = self._get_session(warm_nse=True)
        resp = s.get(url, headers={"Referer": referer, "Accept": "application/json"}, timeout=12)
        if resp.status_code in (401, 403):
            self._reset_session()
            s = self._get_session(warm_nse=True)
            resp = s.get(url, headers={"Referer": referer, "Accept": "application/json"}, timeout=12)
        resp.raise_for_status()
        return resp.json()

    def _fetch_nse_large_deals(self) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], list[str]]:
        errors: list[str] = []
        raw_deals: list[dict[str, Any]] = []
        short_deals: list[dict[str, Any]] = []
        as_on_date = ""

        try:
            payload = self._nse_get_json(NSE_LARGE_DEAL_API, referer=NSE_LARGE_DEAL_PAGE)
            as_on_date = str(payload.get("as_on_date") or "")
            for key, deal_type in (("BLOCK_DEALS_DATA", "BLOCK"), ("BULK_DEALS_DATA", "BULK")):
                for r in payload.get(key) or []:
                    qty = _to_int(r.get("qty"))
                    price = _to_float(r.get("watp"))
                    if not r.get("symbol") or qty <= 0 or price <= 0:
                        continue
                    raw_deals.append(
                        {
                            "id": f"NSE:{deal_type}:{r.get('date', as_on_date)}:{r.get('symbol')}:{r.get('buySell')}:{r.get('clientName', '')[:40]}:{qty}",
                            "exchange": "NSE",
                            "deal_type": deal_type,
                            "date": str(r.get("date") or as_on_date),
                            "symbol": str(r.get("symbol")).strip().upper(),
                            "company_name": str(r.get("name") or r.get("symbol")).strip(),
                            "side": str(r.get("buySell") or "").strip().upper(),
                            "qty": qty,
                            "price": round(price, 2),
                            "value_cr": round((qty * price) / 1e7, 2),
                            "client_name": str(r.get("clientName") or "UNKNOWN").strip(),
                            "remarks": str(r.get("remarks") or "-").strip(),
                        }
                    )
            for r in payload.get("SHORT_DEALS_DATA") or []:
                qty = _to_int(r.get("qty"))
                if r.get("symbol") and qty > 0:
                    short_deals.append(
                        {
                            "date": str(r.get("date") or as_on_date),
                            "symbol": str(r.get("symbol")).strip().upper(),
                            "company_name": str(r.get("name") or r.get("symbol")).strip(),
                            "qty": qty,
                            "remarks": str(r.get("remarks") or "-").strip(),
                        }
                    )
        except Exception as exc:
            errors.append(f"NSE large-deal API failed ({exc}); trying archive CSV fallback")
            raw_deals.extend(self._fetch_nse_csv_fallback(errors))
            if raw_deals and not as_on_date:
                as_on_date = raw_deals[0]["date"]

        return as_on_date, raw_deals, short_deals, errors

    def _fetch_nse_csv_fallback(self, errors: list[str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        s = self._get_session(warm_nse=False)
        for url, deal_type in ((NSE_BLOCK_CSV, "BLOCK"), (NSE_BULK_CSV, "BULK")):
            try:
                r = s.get(url, headers={"Referer": NSE_HOME}, timeout=12)
                if r.status_code != 200:
                    continue
                reader = csv.DictReader(io.StringIO(r.text))
                for item in reader:
                    sym = (item.get("Symbol") or "").strip().upper()
                    qty = _to_int(item.get("Quantity Traded"))
                    price = _to_float(item.get("Trade Price / Wght. Avg. Price"))
                    if not sym or qty <= 0 or price <= 0:
                        continue
                    dt = (item.get("Date") or "").strip()
                    side = (item.get("Buy/Sell") or "").strip().upper()
                    cli = (item.get("Client Name") or "UNKNOWN").strip()
                    rows.append(
                        {
                            "id": f"NSE:{deal_type}:{dt}:{sym}:{side}:{cli[:40]}:{qty}",
                            "exchange": "NSE",
                            "deal_type": deal_type,
                            "date": dt,
                            "symbol": sym,
                            "company_name": (item.get("Security Name") or sym).strip(),
                            "side": side,
                            "qty": qty,
                            "price": round(price, 2),
                            "value_cr": round((qty * price) / 1e7, 2),
                            "client_name": cli,
                            "remarks": (item.get("Remarks") or "-").strip(),
                        }
                    )
            except Exception as exc:
                errors.append(f"NSE CSV {deal_type} fallback error: {exc}")
        return rows

    def _fetch_nse_live_block_deals(self) -> tuple[str, list[dict[str, Any]]]:
        """Fetch live same-day NSE Block Window deals (08:45-09:00 and 14:05-14:20 IST)."""
        deals: list[dict[str, Any]] = []
        ts = ""
        try:
            payload = self._nse_get_json(NSE_LIVE_BLOCK_API, referer=NSE_LIVE_BLOCK_PAGE)
            ts = str(payload.get("timestamp") or "")
            for r in payload.get("data") or []:
                sym = str(r.get("symbol") or "").strip().upper()
                qty = _to_int(r.get("totalTradedVolume"))
                price = round(_to_float(r.get("lastPrice") or r.get("open")), 2)
                if not sym or qty <= 0 or price <= 0:
                    continue
                val_inr = _to_float(r.get("totalTradedValue"))
                val_cr = round(val_inr / 1e7, 2) if val_inr > 0 else round((qty * price) / 1e7, 2)
                session = str(r.get("session") or "Session 1").strip()
                upd = str(r.get("lastUpdateTime") or ts).strip()
                pchange = round(_to_float(r.get("pchange")), 2)
                deals.append(
                    {
                        "id": f"NSE:BLOCK_WINDOW:{upd.split(' ')[0]}:{session}:{sym}:{qty}:{price}",
                        "exchange": "NSE",
                        "deal_type": "BLOCK_WINDOW",
                        "session": session,
                        "date": upd or ts,
                        "symbol": sym,
                        "company_name": sym,
                        "price": price,
                        "prev_close": round(_to_float(r.get("previousClose")), 2),
                        "p_change": pchange,
                        "qty": qty,
                        "value_cr": val_cr,
                        "side_hint": "BUY" if pchange >= 0 else "SELL",
                        "note": f"NSE {session} Block Window Print (client disclosed EOD)",
                    }
                )
        except Exception:
            pass
        return ts, deals

    def _fetch_bse_live_deals(self) -> list[dict[str, Any]]:
        """Fetch live same-day BSE Block Window prints from HomeBulkblockDealNew."""
        deals: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str, int, float]] = set()
        try:
            s = self._get_session(warm_nse=False)
            r = s.get(
                BSE_HOME_DEALS_API,
                headers={"Referer": "https://www.bseindia.com/", "Origin": "https://www.bseindia.com"},
                timeout=10,
            )
            if r.status_code != 200:
                return deals
            data = r.json()
            for table_key in ("Table", "Table1", "Table2"):
                for row in data.get(table_key) or []:
                    scrip = str(row.get("SCRIPCODE") or row.get("ScripCode") or row.get("scrip_cd") or "").strip()
                    comp = str(row.get("Security_Name") or row.get("short_name") or scrip).strip()
                    qty = _to_int(row.get("volume") or row.get("QTY") or row.get("Quantity"))
                    price = round(_to_float(row.get("price") or row.get("Rate") or row.get("Trade_Price")), 2)
                    if not scrip or qty <= 0 or price <= 0:
                        continue
                    session_num = str(row.get("Session") or row.get("SessionNO") or "1").strip()
                    key = (scrip, session_num, qty, price)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)

                    # Extract short symbol slug from BSE stock URL when available
                    sym = scrip
                    img_url = str(row.get("IMAGE") or "").strip("/")
                    if img_url:
                        parts = img_url.split("/")
                        if len(parts) >= 2 and parts[-2] and not parts[-2].isdigit():
                            sym = parts[-2].upper()

                    val_cr = round(_to_float(row.get("Turnover") or row.get("TurnOver")), 2)
                    if val_cr <= 0:
                        val_cr = round((qty * price) / 1e7, 2)

                    raw_dt = str(row.get("InstDttm") or row.get("PostGre_TimeStamp") or row.get("TRANDATE") or "").strip()
                    date_str = raw_dt[:19].replace("T", " ") if raw_dt else datetime.now(IST).strftime("%d-%b-%Y")
                    pchange = round(_to_float(row.get("PreChange") or row.get("change")), 2)
                    deals.append(
                        {
                            "id": f"BSE:BLOCK_WINDOW:{date_str[:10]}:S{session_num}:{scrip}:{qty}:{price}",
                            "exchange": "BSE",
                            "deal_type": "BLOCK_WINDOW",
                            "session": f"Session {session_num}",
                            "date": date_str,
                            "symbol": sym,
                            "scrip_code": scrip,
                            "company_name": comp,
                            "price": price,
                            "prev_close": round(_to_float(row.get("preccloserate")), 2),
                            "p_change": pchange,
                            "qty": qty,
                            "value_cr": val_cr,
                            "side_hint": "BUY" if pchange >= 0 else "SELL",
                            "note": f"BSE Session {session_num} Block Window Print (Scrip {scrip})",
                        }
                    )
        except Exception:
            pass
        return deals

    def _fetch_fii_dii(self) -> list[dict[str, Any]]:
        try:
            raw = self._nse_get_json(NSE_FIIDII_API)
            out = []
            for row in raw or []:
                out.append(
                    {
                        "category": str(row.get("category") or ""),
                        "date": str(row.get("date") or ""),
                        "buy_cr": round(_to_float(row.get("buyValue")), 2),
                        "sell_cr": round(_to_float(row.get("sellValue")), 2),
                        "net_cr": round(_to_float(row.get("netValue")), 2),
                    }
                )
            return out
        except Exception:
            return []

    def _fetch_volume_shockers(self) -> tuple[list[dict[str, Any]], str]:
        try:
            payload = self._nse_get_json(NSE_VOL_GAINERS_API)
            ts = str(payload.get("timestamp") or "")
            items = []
            for r in payload.get("data") or []:
                vol = _parse_indian_lakh_str(r.get("volume"))
                w1_avg = _to_int(r.get("week1AvgVolume"))
                w1_mult = round(_to_float(r.get("week1volChange")), 2)
                w2_mult = round(_to_float(r.get("week2volChange")), 2)
                ltp = round(_to_float(r.get("ltp")), 2)
                chg = round(_to_float(r.get("pChange")), 2)
                turnover_cr = _parse_cr_str(r.get("turnover"))
                items.append(
                    {
                        "symbol": str(r.get("symbol") or "").strip().upper(),
                        "company_name": str(r.get("companyName") or "").strip(),
                        "ltp": ltp,
                        "p_change": chg,
                        "volume": vol,
                        "volume_display": str(r.get("volume") or ""),
                        "week1_avg_vol": w1_avg,
                        "vol_mult_1w": w1_mult,
                        "vol_mult_2w": w2_mult,
                        "turnover_cr": turnover_cr,
                        "signal": "ACCUMULATION SPIKE" if chg >= 0 else "DISTRIBUTION SPIKE",
                    }
                )
            items.sort(key=lambda x: x["turnover_cr"], reverse=True)
            return items, ts
        except Exception:
            return [], ""

    def _fetch_most_active(self) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        for url in (NSE_ACTIVE_VAL_API, NSE_ACTIVE_VOL_API):
            try:
                payload = self._nse_get_json(url)
                for r in payload.get("data") or []:
                    sym = str(r.get("symbol") or "").strip().upper()
                    if not sym:
                        continue
                    val_cr = round(_to_float(r.get("totalTradedValuecsv")) / 1e7, 2)
                    if val_cr <= 0:
                        val_cr = _parse_cr_str(r.get("totalTradedValue"))
                    prev = seen.get(sym)
                    entry = {
                        "symbol": sym,
                        "ltp": round(_to_float(r.get("lastPrice")), 2),
                        "p_change": round(_to_float(r.get("pChange")), 2),
                        "qty": _to_int(r.get("quantityTraded") or r.get("totalTradedVolumecsv")),
                        "turnover_cr": val_cr,
                        "open": round(_to_float(r.get("open")), 2),
                        "day_high": round(_to_float(r.get("dayHigh")), 2),
                        "day_low": round(_to_float(r.get("dayLow")), 2),
                        "prev_close": round(_to_float(r.get("previousClose")), 2),
                        "year_high": round(_to_float(r.get("yearHigh")), 2),
                        "year_low": round(_to_float(r.get("yearLow")), 2),
                        "updated": str(r.get("lastUpdateTime") or ""),
                    }
                    if prev is None or entry["turnover_cr"] > prev["turnover_cr"]:
                        seen[sym] = entry
            except Exception:
                continue
        out = list(seen.values())
        out.sort(key=lambda x: x["turnover_cr"], reverse=True)
        return out

    def _fetch_oi_spurts(self) -> list[dict[str, Any]]:
        try:
            payload = self._nse_get_json(NSE_OI_SPURTS_API)
            out = []
            for r in (payload.get("data") or [])[:40]:
                sym = str(r.get("symbol") or "").strip().upper()
                if not sym:
                    continue
                out.append(
                    {
                        "symbol": sym,
                        "latest_oi": _to_int(r.get("latestOI")),
                        "change_oi": _to_int(r.get("changeInOI")),
                        "avg_oi_chg_pct": round(_to_float(r.get("avgInOI")), 2),
                        "volume": _to_int(r.get("volume")),
                        "underlying": round(_to_float(r.get("underlyingValue")), 2),
                    }
                )
            return out
        except Exception:
            return []

    def _fetch_sast_filings(self) -> list[dict[str, Any]]:
        try:
            payload = self._nse_get_json(NSE_SAST_API)
            out = []
            for r in (payload.get("data") or [])[:40]:
                acq_qty = _to_int(r.get("noOfShareAcq"))
                sale_qty = _to_int(r.get("noOfShareSale"))
                qty = acq_qty if acq_qty > 0 else sale_qty
                if qty <= 0:
                    continue
                sale_type = str(r.get("acqSaleType") or "").strip()
                side = "SELL" if sale_qty > 0 or "DISP" in sale_type.upper() or "SALE" in sale_type.upper() else "BUY"
                acq_name = str(r.get("acquirerName") or "").strip()
                ent_code, ent_label, is_inst = classify_entity(acq_name)
                out.append(
                    {
                        "symbol": str(r.get("symbol") or "").strip().upper(),
                        "company_name": str(r.get("company") or "").strip(),
                        "acquirer_name": acq_name,
                        "entity_code": ent_code,
                        "entity_label": ent_label,
                        "is_institution": is_inst,
                        "side": side,
                        "mode": str(r.get("acquisitionMode") or "-").strip(),
                        "qty": qty,
                        "pct_transacted": str(r.get("totAcqShare") or r.get("totSaleShare") or "-"),
                        "pct_after": str(r.get("totAftShare") or "-"),
                        "promoter": str(r.get("promoterType") or "") == "Y",
                        "date": str(r.get("acquirerDate") or r.get("timestamp") or ""),
                        "reported_at": str(r.get("timestamp") or ""),
                    }
                )
            return out
        except Exception:
            return []

    def _fetch_moneycontrol_highlights(self) -> dict[str, list[dict[str, Any]]]:
        """Pull weekly top institutional Block/Bulk/Insider highlights across NSE & BSE."""
        highlights: dict[str, list[dict[str, Any]]] = {"top_deals": [], "top_investors": [], "top_insiders": []}
        try:
            s = self._get_session(warm_nse=False)
            r = s.get(MC_BULK_BSE_URL, timeout=12)
            if r.status_code != 200:
                return highlights
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
            if not m:
                return highlights
            data = json.loads(m.group(1)).get("props", {}).get("pageProps", {}).get("data", {})
            tw = data.get("topWeeklyDealsData") or {}
            for src_key, dst_key in (
                ("topDeal", "top_deals"),
                ("topInvestor", "top_investors"),
                ("topInsider", "top_insiders"),
            ):
                rows = []
                for item in tw.get(src_key) or []:
                    qty = _to_int(item.get("quantity"))
                    price = _to_float(item.get("deal_price"))
                    # Moneycontrol dealValue is typically in Rs Cr (or we compute if missing)
                    val_cr = round(_to_float(item.get("dealValue")), 2)
                    if val_cr <= 0 and qty > 0 and price > 0:
                        val_cr = round((qty * price) / 1e7, 2)
                    client = str(item.get("boughtBy") or "").strip().title()
                    ent_code, ent_label, is_inst = classify_entity(client)
                    action = str(item.get("action") or "").upper()
                    side = "SELL" if "SELL" in action or "DISP" in action or "SALE" in action else "BUY"
                    rows.append(
                        {
                            "symbol": str(item.get("symbol") or "").strip().upper(),
                            "company_name": str(item.get("stockName") or item.get("sc_comp") or "").strip(),
                            "exchange": str(item.get("exchange") or "NSE").upper(),
                            "sector": str(item.get("sector") or "-").strip(),
                            "deal_type": str(item.get("deal_type") or "bulk").upper(),
                            "side": side,
                            "action_label": str(item.get("action") or side),
                            "date": str(item.get("deal_date") or ""),
                            "qty": qty,
                            "price": round(price, 2),
                            "value_cr": val_cr,
                            "client_name": client,
                            "entity_code": ent_code,
                            "entity_label": ent_label,
                            "is_institution": is_inst,
                            "deals_count": _to_int(item.get("dealsCount"), 1),
                        }
                    )
                highlights[dst_key] = rows
        except Exception:
            pass
        return highlights

    def _enrich_with_cmp(self, symbols: list[str], ttl_sec: int) -> dict[str, dict[str, Any]]:
        """Batch fetch latest CMP and 1D % change for NSE/BSE symbols using yfinance with TTL cache."""
        now = time.time()
        clean_syms = []
        result: dict[str, dict[str, Any]] = {}
        for sym in symbols:
            if not sym or not re.match(r"^[A-Z0-9&-]+$", sym):
                continue
            cached = self._cmp_cache.get(sym)
            if cached and (now - cached[0] < ttl_sec):
                result[sym] = cached[1]
            else:
                clean_syms.append(sym)

        if not clean_syms:
            return result

        # Limit single batch size to keep UI fast
        batch = clean_syms[:45]
        yf_map = {
            f"{s}.BO" if s.isdigit() else f"{s}.NS": s
            for s in batch
        }
        tickers = list(yf_map.keys())
        try:
            df = yf.download(
                tickers=tickers,
                period="5d",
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
                        closes = sub["Close"].dropna()
                        if closes.empty:
                            continue
                        cmp_val = round(float(closes.iloc[-1]), 2)
                        prev_val = round(float(closes.iloc[-2]), 2) if len(closes) >= 2 else cmp_val
                        chg_pct = round(((cmp_val - prev_val) / prev_val) * 100, 2) if prev_val else 0.0
                        info = {"cmp": cmp_val, "cmp_change_pct": chg_pct}
                        self._cmp_cache[sym] = (now, info)
                        result[sym] = info
                    except Exception:
                        continue
        except Exception:
            pass

        return result

    def get_stock_history(self, symbol: str) -> dict[str, Any]:
        """Fetch 1-month daily OHLCV candles for a symbol to overlay institutional deal prices."""
        sym = re.sub(r"[^A-Z0-9&-]", "", (symbol or "").upper())
        if not sym:
            return {"symbol": symbol, "candles": []}
        now = time.time()
        cached = self._history_cache.get(sym)
        if cached and (now - cached[0] < 600):
            return {"symbol": sym, "candles": cached[1]}

        yf_sym = f"{sym}.BO" if sym.isdigit() else f"{sym}.NS"
        candles: list[dict[str, Any]] = []
        try:
            df = yf.download(yf_sym, period="1mo", interval="1d", progress=False, auto_adjust=False)
            if df is not None and not df.empty:
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                for idx, row in df.iterrows():
                    c = _to_float(row.get("Close"))
                    if c <= 0:
                        continue
                    candles.append(
                        {
                            "date": idx.strftime("%Y-%m-%d"),
                            "open": round(_to_float(row.get("Open")), 2),
                            "high": round(_to_float(row.get("High")), 2),
                            "low": round(_to_float(row.get("Low")), 2),
                            "close": round(c, 2),
                            "volume": _to_int(row.get("Volume")),
                        }
                    )
                self._history_cache[sym] = (now, candles)
        except Exception:
            pass
        return {"symbol": sym, "candles": candles}

    def fetch_snapshot(self, force: bool = False) -> dict[str, Any]:
        """Fetch and assemble full institutional market snapshot with caching."""
        mkt = get_market_status()
        cache_ttl = 30 if mkt["is_live"] else 180
        if not force and self._snapshot_cache and (time.time() - self._snapshot_at < cache_ttl):
            # Update current IST clock string even on cached payload
            snap = dict(self._snapshot_cache)
            snap["market_status"] = mkt
            return snap

        as_on_date, nse_raw, short_deals, errors = self._fetch_nse_large_deals()
        live_block_ts, nse_live_blocks = self._fetch_nse_live_block_deals()
        bse_live_blocks = self._fetch_bse_live_deals()
        live_block_deals = sorted(nse_live_blocks + bse_live_blocks, key=lambda x: x["value_cr"], reverse=True)

        enriched_raw, aggregated_deals = analyze_deals_directional(nse_raw)
        fii_dii = self._fetch_fii_dii()
        vol_shockers, vol_ts = self._fetch_volume_shockers()
        most_active = self._fetch_most_active()
        oi_spurts = self._fetch_oi_spurts()
        sast_filings = self._fetch_sast_filings()
        weekly_highlights = self._fetch_moneycontrol_highlights()

        # Enrich deals with CMP & Spread vs Institutional Price
        top_syms = []
        for d in aggregated_deals:
            if not d["is_roundtrip_churn"] or d["deal_type"] == "BLOCK":
                top_syms.append(d["symbol"])
        for b in live_block_deals:
            top_syms.append(b.get("scrip_code") or b["symbol"])
            top_syms.append(b["symbol"])
        for d in weekly_highlights.get("top_deals", []):
            top_syms.append(d["symbol"])
        cmp_ttl = 120 if mkt["is_live"] else 1800
        cmp_map = self._enrich_with_cmp(list(dict.fromkeys(top_syms)), ttl_sec=cmp_ttl)

        # Also pull CMP from NSE most_active if available
        for ma in most_active:
            cmp_map.setdefault(ma["symbol"], {"cmp": ma["ltp"], "cmp_change_pct": ma["p_change"]})
        for vs in vol_shockers:
            cmp_map.setdefault(vs["symbol"], {"cmp": vs["ltp"], "cmp_change_pct": vs["p_change"]})

        for b in live_block_deals:
            cinfo = cmp_map.get(b["symbol"]) or cmp_map.get(b.get("scrip_code", ""))
            if cinfo and cinfo.get("cmp"):
                cmp_val = cinfo["cmp"]
                b["cmp"] = cmp_val
                b["cmp_change_pct"] = cinfo.get("cmp_change_pct")
                b["spread_vs_deal_pct"] = round(((cmp_val - b["price"]) / b["price"]) * 100, 2) if b["price"] else None
            else:
                b["cmp"] = None
                b["cmp_change_pct"] = None
                b["spread_vs_deal_pct"] = None

        for collection in (aggregated_deals, enriched_raw):
            for d in collection:
                cinfo = cmp_map.get(d["symbol"])
                if cinfo and cinfo.get("cmp"):
                    cmp_val = cinfo["cmp"]
                    d["cmp"] = cmp_val
                    d["cmp_change_pct"] = cinfo.get("cmp_change_pct")
                    d["spread_vs_deal_pct"] = round(((cmp_val - d["price"]) / d["price"]) * 100, 2) if d["price"] else None
                else:
                    d["cmp"] = None
                    d["cmp_change_pct"] = None
                    d["spread_vs_deal_pct"] = None

        for grp in ("top_deals", "top_investors", "top_insiders"):
            for item in weekly_highlights.get(grp, []):
                cinfo = cmp_map.get(item["symbol"])
                if cinfo and cinfo.get("cmp") and item.get("price"):
                    cmp_val = cinfo["cmp"]
                    item["cmp"] = cmp_val
                    item["spread_vs_deal_pct"] = round(((cmp_val - item["price"]) / item["price"]) * 100, 2)
                else:
                    item["cmp"] = None
                    item["spread_vs_deal_pct"] = None

        consensus = build_stock_consensus(aggregated_deals)
        directional_deals = [d for d in aggregated_deals if not d["is_roundtrip_churn"]]
        accumulation = self._accumulation.analyze(
            session=self._get_session(warm_nse=True),
            directional_deals=directional_deals,
            live_block_deals=live_block_deals,
            volume_shockers=vol_shockers,
            oi_spurts=oi_spurts,
            is_live=mkt["is_live"],
        )

        buy_total_cr = round(sum(d["value_cr"] for d in directional_deals if d["side"] == "BUY"), 2)
        sell_total_cr = round(sum(d["value_cr"] for d in directional_deals if d["side"] == "SELL"), 2)
        block_count = sum(1 for d in directional_deals if d["deal_type"] == "BLOCK")
        bulk_count = sum(1 for d in directional_deals if d["deal_type"] == "BULK")
        churn_filtered_count = len(aggregated_deals) - len(directional_deals)
        acc_picks = accumulation.get("picks") or []
        prime_buy_count = sum(1 for p in acc_picks if p["stage_code"] in ("PRIME_BUY", "STEALTH"))

        snapshot = {
            "fetched_at": datetime.now(IST).strftime("%d %b %Y, %H:%M:%S IST"),
            "fetched_epoch": time.time(),
            "as_on_date": as_on_date,
            "live_date": datetime.now(IST).strftime("%d-%b-%Y"),
            "live_block_timestamp": live_block_ts,
            "market_status": mkt,
            "errors": errors,
            "summary": {
                "directional_buy_cr": buy_total_cr,
                "directional_sell_cr": sell_total_cr,
                "directional_net_cr": round(buy_total_cr - sell_total_cr, 2),
                "directional_count": len(directional_deals),
                "block_count": block_count,
                "bulk_count": bulk_count,
                "live_block_count": len(live_block_deals),
                "live_block_cr": round(sum(b["value_cr"] for b in live_block_deals), 2),
                "raw_count": len(enriched_raw),
                "churn_filtered_count": churn_filtered_count,
                "volume_shocker_count": len(vol_shockers),
                "accumulation_count": len(acc_picks),
                "prime_buy_count": prime_buy_count,
            },
            "fii_dii": fii_dii,
            "live_block_deals": live_block_deals,
            "directional_deals": directional_deals,
            "all_aggregated_deals": aggregated_deals,
            "raw_deals": enriched_raw,
            "consensus": consensus,
            "accumulation": accumulation,
            "oi_spurts": oi_spurts,
            "volume_shockers": vol_shockers,
            "volume_timestamp": vol_ts,
            "most_active": most_active,
            "short_deals": short_deals,
            "sast_filings": sast_filings,
            "weekly_highlights": weekly_highlights,
        }

        self._snapshot_cache = snapshot
        self._snapshot_at = time.time()
        return snapshot

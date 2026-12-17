"""FastAPI application and background institutional market scanner."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import csv
import io
from pathlib import Path
import time
from typing import Any

from fastapi import Body, FastAPI
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.alert_engine import AlertEngine
from backend.data_engine import MarketDataEngine, get_market_status

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

data_engine = MarketDataEngine()
alert_engine = AlertEngine()

_scanner_state: dict[str, Any] = {
    "running": False,
    "last_scan_epoch": 0.0,
    "next_scan_epoch": 0.0,
    "last_error": "",
    "scans_completed": 0,
}


async def _run_scan(force: bool = True, dispatch_external: bool = True) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    snapshot = await asyncio.to_thread(data_engine.fetch_snapshot, force)
    new_alerts = await asyncio.to_thread(alert_engine.evaluate_snapshot, snapshot, dispatch_external)
    _scanner_state["last_scan_epoch"] = time.time()
    _scanner_state["scans_completed"] += 1
    _scanner_state["last_error"] = "; ".join(snapshot.get("errors") or [])
    return snapshot, new_alerts


async def _background_scanner_loop() -> None:
    _scanner_state["running"] = True
    # Cold start: populate alert feed without firing duplicate external popups on historical data
    first_boot = len(alert_engine.alerts) == 0
    try:
        await _run_scan(force=True, dispatch_external=not first_boot)
    except Exception as exc:
        _scanner_state["last_error"] = str(exc)

    while _scanner_state["running"]:
        cfg_interval = int(alert_engine.config.get("poll_interval_sec", 90))
        mkt = get_market_status()
        # Poll briskly during live/post-market disclosure hours; slow down overnight/weekends
        sleep_sec = cfg_interval if (mkt["is_live"] or mkt["phase"] == "POST_MARKET") else max(cfg_interval, 300)
        _scanner_state["next_scan_epoch"] = time.time() + sleep_sec
        await asyncio.sleep(sleep_sec)
        if not _scanner_state["running"]:
            break
        try:
            await _run_scan(force=True, dispatch_external=True)
        except Exception as exc:
            _scanner_state["last_error"] = str(exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_background_scanner_loop())
    try:
        yield
    finally:
        _scanner_state["running"] = False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="InstiFlow India · Institutional Watcher & Alert Terminal",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    now = time.time()
    next_in = max(0, int(_scanner_state["next_scan_epoch"] - now)) if _scanner_state["next_scan_epoch"] else 0
    return {
        "status": "ok",
        "market_status": get_market_status(),
        "scanner": {
            "running": _scanner_state["running"],
            "scans_completed": _scanner_state["scans_completed"],
            "next_scan_in_sec": next_in,
            "last_error": _scanner_state["last_error"],
        },
    }


@app.get("/api/snapshot")
async def get_snapshot(force: bool = False) -> dict[str, Any]:
    snapshot, new_alerts = await _run_scan(force=force, dispatch_external=force)
    alerts_data = alert_engine.get_alerts()
    now = time.time()
    next_in = max(0, int(_scanner_state["next_scan_epoch"] - now)) if _scanner_state["next_scan_epoch"] else 0
    return {
        "snapshot": snapshot,
        "alerts": alerts_data,
        "new_alerts": new_alerts,
        "config": alert_engine.get_public_config(),
        "scanner": {
            "scans_completed": _scanner_state["scans_completed"],
            "next_scan_in_sec": next_in,
        },
    }


@app.post("/api/scan")
async def trigger_scan() -> dict[str, Any]:
    snapshot, new_alerts = await _run_scan(force=True, dispatch_external=True)
    alerts_data = alert_engine.get_alerts()
    return {
        "snapshot": snapshot,
        "alerts": alerts_data,
        "new_alerts": new_alerts,
        "config": alert_engine.get_public_config(),
    }


@app.get("/api/alerts")
async def list_alerts(limit: int = 100) -> dict[str, Any]:
    return alert_engine.get_alerts(limit=limit)


@app.post("/api/alerts/read")
async def mark_alerts_read() -> dict[str, Any]:
    return alert_engine.mark_all_read()


@app.post("/api/alerts/clear")
async def clear_alerts() -> dict[str, Any]:
    return alert_engine.clear_alerts()


@app.post("/api/alerts/test")
async def fire_test_alert() -> dict[str, Any]:
    alert = await asyncio.to_thread(alert_engine.send_test_alert)
    return {"alert": alert, "alerts": alert_engine.get_alerts()}


@app.get("/api/config")
async def get_config() -> dict[str, Any]:
    return alert_engine.get_public_config()


@app.post("/api/config")
async def update_config(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    updated = alert_engine.update_config(payload)
    # Re-evaluate cached snapshot against updated thresholds so newly qualifying deals appear
    snap = await asyncio.to_thread(data_engine.fetch_snapshot, False)
    new_alerts = await asyncio.to_thread(alert_engine.evaluate_snapshot, snap, False)
    return {"config": updated, "new_alerts": new_alerts, "alerts": alert_engine.get_alerts()}


@app.post("/api/watchlist/{symbol}")
async def toggle_watchlist(symbol: str) -> dict[str, Any]:
    wl = alert_engine.toggle_watchlist(symbol)
    return {"watchlist": wl}


@app.get("/api/stock/{symbol}")
async def get_stock_detail(symbol: str) -> JSONResponse:
    sym = symbol.strip().upper()
    history = await asyncio.to_thread(data_engine.get_stock_history, sym)
    snap = await asyncio.to_thread(data_engine.fetch_snapshot, False)
    deals = [d for d in (snap.get("all_aggregated_deals") or []) if d["symbol"] == sym]
    live_blocks = [b for b in (snap.get("live_block_deals") or []) if b["symbol"] == sym]
    raw = [d for d in (snap.get("raw_deals") or []) if d["symbol"] == sym]
    consensus = next((c for c in (snap.get("consensus") or []) if c["symbol"] == sym), None)
    vol_item = next((v for v in (snap.get("volume_shockers") or []) if v["symbol"] == sym), None)
    acc_item = next((p for p in ((snap.get("accumulation") or {}).get("picks") or []) if p["symbol"] == sym), None)
    return JSONResponse(
        {
            "symbol": sym,
            "history": history.get("candles") or [],
            "deals": deals,
            "live_blocks": live_blocks,
            "raw_deals": raw,
            "consensus": consensus,
            "volume_shocker": vol_item,
            "accumulation": acc_item,
            "in_watchlist": sym in (alert_engine.config.get("watchlist") or []),
        }
    )


@app.get("/api/export/csv")
async def export_csv() -> StreamingResponse:
    snap = await asyncio.to_thread(data_engine.fetch_snapshot, False)
    rows = snap.get("directional_deals") or []
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Date",
            "Exchange",
            "DealType",
            "Symbol",
            "Company",
            "Side",
            "Qty",
            "DealPrice_INR",
            "CMP_INR",
            "SpreadPct",
            "Value_Cr",
            "ClientName",
            "EntityType",
            "DirectionalPct",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r.get("date"),
                r.get("exchange"),
                r.get("deal_type"),
                r.get("symbol"),
                r.get("company_name"),
                r.get("side"),
                r.get("qty"),
                r.get("price"),
                r.get("cmp") or "",
                r.get("spread_vs_deal_pct") if r.get("spread_vs_deal_pct") is not None else "",
                r.get("value_cr"),
                r.get("client_name"),
                r.get("entity_label"),
                r.get("directional_ratio"),
            ]
        )
    buf.seek(0)
    filename = f"institutional_deals_{snap.get('as_on_date') or 'latest'}.csv".replace(" ", "_")
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

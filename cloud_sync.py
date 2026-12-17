"""24/7 Cloud Watcher & GitHub Pages Static Bundle Generator for InstiFlow India."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from backend.alert_engine import AlertEngine, _read_json, _write_json
from backend.data_engine import MarketDataEngine

CLOUD_STATE_DIR = BASE_DIR / "cloud_state"
FRONTEND_DIR = BASE_DIR / "frontend"
DOCS_DIR = BASE_DIR / "docs"
DOCS_DATA_DIR = DOCS_DIR / "data"


def _sync_static_frontend() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    for name in ("style.css", "app.js", "manifest.json", "icon.svg"):
        src = FRONTEND_DIR / name
        if src.exists():
            shutil.copy2(src, DOCS_DIR / name)

    html_text = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    html_text = html_text.replace('"/static/', '"./').replace("'/static/", "'./")
    (DOCS_DIR / "index.html").write_text(html_text, encoding="utf-8")


def _build_charts_bundle(engine: MarketDataEngine, snapshot: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    prev_charts = _read_json(DOCS_DATA_DIR / "charts.json", {})
    if not isinstance(prev_charts, dict):
        prev_charts = {}

    symbols: list[str] = []
    for p in ((snapshot.get("accumulation") or {}).get("picks") or [])[:25]:
        symbols.append(p["symbol"])
    for b in snapshot.get("live_block_deals") or []:
        symbols.append(b["symbol"])
    for d in snapshot.get("directional_deals") or []:
        symbols.append(d["symbol"])
    for v in (snapshot.get("volume_shockers") or [])[:12]:
        symbols.append(v["symbol"])
    for item in (snapshot.get("weekly_highlights") or {}).get("top_deals", []):
        symbols.append(item["symbol"])

    unique_syms = list(dict.fromkeys(symbols))[:55]
    charts: dict[str, list[dict[str, Any]]] = {}
    for sym in unique_syms:
        hist = engine.get_stock_history(sym).get("candles") or []
        if hist:
            charts[sym] = hist
        elif sym in prev_charts:
            charts[sym] = prev_charts[sym]
    return charts


def _sanitize_public_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Strip personal email addresses before publishing config.json to public GitHub Pages."""
    clean = json.loads(json.dumps(cfg))
    clean["email_to"] = ""
    clean["email_from"] = ""
    return clean


def main() -> int:
    os.environ["INSTIFLOW_STATE_DIR"] = str(CLOUD_STATE_DIR)
    CLOUD_STATE_DIR.mkdir(parents=True, exist_ok=True)

    engine = MarketDataEngine()
    alerter = AlertEngine(state_dir=CLOUD_STATE_DIR)

    # Keep personal email addresses out of git-tracked cloud_state/config.json
    if not os.environ.get("GMAIL_SENDER"):
        alerter.update_config({"email_from": "", "email_to": ""})

    # Optional GitHub Variables / Env rule overrides
    if os.environ.get("MIN_VALUE_CR"):
        alerter.update_config({"min_value_cr": float(os.environ["MIN_VALUE_CR"])})
    if os.environ.get("INSTITUTIONS_ONLY"):
        alerter.update_config({"institutions_only": os.environ["INSTITUTIONS_ONLY"].lower() in ("1", "true", "yes")})
    if os.environ.get("WATCHLIST"):
        alerter.update_config({"watchlist": os.environ["WATCHLIST"]})

    snapshot = engine.fetch_snapshot(force=True)
    new_alerts = alerter.evaluate_snapshot(snapshot, dispatch_external=True, sync_dispatch=True)

    _sync_static_frontend()
    charts = _build_charts_bundle(engine, snapshot)

    _write_json(DOCS_DATA_DIR / "snapshot.json", snapshot)
    _write_json(DOCS_DATA_DIR / "alerts.json", alerter.get_alerts(limit=150))
    _write_json(DOCS_DATA_DIR / "charts.json", charts)
    _write_json(DOCS_DATA_DIR / "config.json", _sanitize_public_config(alerter.get_public_config()))

    print(
        f"[InstiFlow Cloud Sync] Session={snapshot.get('as_on_date')} | "
        f"Directional={len(snapshot.get('directional_deals', []))} | "
        f"VolShockers={len(snapshot.get('volume_shockers', []))} | "
        f"Charts={len(charts)} | NewAlerts={len(new_alerts)} | "
        f"Errors={snapshot.get('errors') or 'none'}"
    )
    for a in new_alerts:
        print("  DISPATCHED:", a["headline"], "| deliveries:", a.get("deliveries"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

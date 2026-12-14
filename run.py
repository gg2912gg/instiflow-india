"""Single-click launcher & CLI watcher for InstiFlow India."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser

import uvicorn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backend.alert_engine import AlertEngine
from backend.data_engine import MarketDataEngine


def run_cli_check() -> None:
    """Execute one-shot NSE/BSE institutional scan, trigger alerts, and print summary."""
    engine = MarketDataEngine()
    alerter = AlertEngine()
    snap = engine.fetch_snapshot(force=True)
    new_alerts = alerter.evaluate_snapshot(snap, dispatch_external=True, sync_dispatch=True)

    print(f"\n=== InstiFlow India | {snap['market_status']['label']} | As on: {snap['as_on_date']} ===")
    for fd in snap.get("fii_dii", []):
        print(f"  {fd['category']:8s}: Buy Rs {fd['buy_cr']:,.2f} Cr | Sell Rs {fd['sell_cr']:,.2f} Cr | Net Rs {fd['net_cr']:+,.2f} Cr")

    print(f"\nDirectional Institutional Deals ({len(snap['directional_deals'])}):")
    for d in snap["directional_deals"][:20]:
        cmp_str = f" | CMP Rs {d['cmp']:,.2f} ({d['spread_vs_deal_pct']:+.2f}%)" if d.get("cmp") else ""
        print(
            f"  {d['exchange']} {d['deal_type']:5s} | {d['side']:4s} | {d['symbol']:12s} @ Rs {d['price']:8,.2f} | "
            f"Qty {d['qty']:10,d} (Rs {d['value_cr']:6.2f} Cr) | {d['entity_label']:17s} | {d['client_name']}{cmp_str}"
        )

    print(f"\nNewly Dispatched Alerts: {len(new_alerts)}")
    for a in new_alerts:
        print("  ALERT:", a["headline"])


def open_browser(port: int) -> None:
    time.sleep(1.4)
    webbrowser.open(f"http://127.0.0.1:{port}")


def main() -> None:
    parser = argparse.ArgumentParser(description="InstiFlow India Dashboard & Watcher")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8055")))
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser window")
    parser.add_argument("--check", action="store_true", help="Run one-shot CLI scan and exit")
    args = parser.parse_args()

    if args.check:
        run_cli_check()
        return

    print("=" * 72)
    print("  INSTIFLOW INDIA - INSTITUTIONAL BUY/SELL & BLOCK DEAL TERMINAL")
    print(f"  Dashboard: http://127.0.0.1:{args.port}")
    print(f"  API Docs:  http://127.0.0.1:{args.port}/docs")
    print("=" * 72)

    if not args.no_browser:
        threading.Thread(target=open_browser, args=(args.port,), daemon=True).start()

    uvicorn.run("backend.main:app", host="127.0.0.1", port=args.port, reload=False, log_level="info")


if __name__ == "__main__":
    main()

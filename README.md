# InstiFlow India · 24/7 Institutional Flow & Accumulation Terminal

A live Indian equity market (NSE & BSE) institutional watcher, **Accumulation Buy-Candidate Screener**, mobile PWA dashboard, and multi-channel price alert terminal.

## Features
- **🎯 Institutional Accumulation Analyzer (`backend/accumulation.py`):** Scans 1,200+ liquid NSE `EQ` stocks across the last 5 NSE Bhavcopy files (`DELIV_PER`, `DELIV_QTY`, turnover), combines them with 3-month `yfinance` technicals (`EMA20`, `EMA50`, `RSI14`, 20D Up/Down Volume Ratio, OBV slope), F&O Open Interest spurts (`live-analysis-oi-spurts-underlyings`), live intraday Volume Shockers, and institutional Bulk/Block deals to score (`0–100`) and classify stocks into `PRIME BUY ZONE`, `INSTI BUY ZONE`, `STEALTH ACCUMULATION`, `ACCUMULATING`, or `EXTENDED (WAIT PULLBACK)` with reference buy zones and invalidation levels.
- **⚡ Live NSE & BSE Block Windows + Volume Shockers:** Real-time same-day block prints (`nseindia.com/api/block-deal` and BSE `HomeBulkblockDealNew/w`), intraday `live-analysis-volume-gainers`, and Most Active stocks by ₹ turnover.
- **EOD Named Client Bulk & Block Deals:** Filters out intraday HFT/prop round-trips to isolate genuine directional FPI/MF/PE/Marquee buying and selling with execution prices vs CMP.

## Running Live 24/7 (Even With PC Completely Off)

1. **GitHub Pages Mobile PWA + Instant `raw.githubusercontent.com` Sync:**
   - Open `https://gg2912gg.github.io/instiflow-india/` on mobile (supports *Add to Home Screen*).
   - Paste a fine-grained GitHub Token (`Actions: Read & Write` on `gg2912gg/instiflow-india`) inside **⚙ Rules & Alerts** to enable **1-Tap Live Scan Now** directly from your phone.
   - To guarantee reliable 10-minute automated scans all day Mon–Fri (bypassing GitHub's daytime `schedule:` cron delays), paste [scripts/google_apps_script_trigger.js](scripts/google_apps_script_trigger.js) into `https://script.google.com` with a 10-minute time trigger.
2. **Always-Live Python Web Server (`Dockerfile` + `render.yaml`):**
   - Deploy `gg2912gg/instiflow-india` directly to **Render.com** (Blueprint / Docker) or **Hugging Face Spaces (Docker)** to run `uvicorn backend.main:app` live 24/7 with zero static lag.
3. **Local Desktop Live Server:**
   ```powershell
   python run.py
   ```
   Opens `http://127.0.0.1:8055` with automatic 90s live polling and Windows Toast alerts.

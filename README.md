# InstiFlow India · 24/7 Institutional Flow & Price Alert Terminal

A real-time Indian equity market (NSE & BSE) institutional watcher, mobile-friendly PWA dashboard, and multi-channel price alert engine — runs **both locally on Windows** and **24/7 in the cloud via GitHub Actions + GitHub Pages** even when your PC is completely turned off.

## Key Capabilities
- **Live NSE & BSE Institutional Deals:** Official **Block Deals**, **Bulk Deals**, and **Short Deals** (`snapshot-capital-market-largedeal` + `nsearchives` CSV fallback + BSE `HomeBulkblockDealNew` + weekly institutional highlights + SEBI **SAST Reg 29**).
- **HFT / Prop-Desk Churn Filter:** Pairs same-day `(Symbol, Client)` buys & sells to isolate genuine directional institutional accumulation/distribution from intraday HFT round-trips.
- **Entity Classification:** Classifies `FPI / Global Fund`, `Domestic MF / Ins`, `PE / VC / AIF`, `Marquee Investor`, `Corp / HNI / Desk`, and `HFT / Prop / Arb`.
- **Execution Price vs Current CMP:** Displays **Deal Price (₹)** alongside live **CMP (₹)**, **% Spread vs Deal Price**, and a 1-month daily chart with deal price lines overlaid.
- **Intraday Heavy Volume Shockers:** Tracks NSE `live-analysis-volume-gainers` (`3x–15x+` volume spikes) and Most Active stocks by ₹ turnover during market hours (`09:15–15:30 IST`).
- **Mobile PWA + 24/7 Alerts:** Installable on iOS/Android home screens (`Add to Home Screen`) and sends alerts via **Gmail SMTP**, **Telegram Bot**, **ntfy.sh Mobile Push**, **Discord/Slack Webhook**, or **Windows Toast** (locally).

## 24/7 Cloud Setup (Works with PC Completely Off)
GitHub Actions (`.github/workflows/instiflow-watcher.yml`) runs Mon–Fri every 15 minutes during IST market hours (`08:30–16:29 IST`) and every 20 minutes during EOD disclosure hours (`17:30–21:29 IST`), refreshing the mobile dashboard (`docs/`) and dispatching alerts for newly detected trades.

Add any of these **GitHub Repository Secrets** (`Settings → Secrets and variables → Actions`):
1. **Email Alerts:** `GMAIL_SENDER`, `GMAIL_APP_PASSWORD`, and optionally `RECIPIENT_EMAIL`
2. **Mobile Instant Push (Zero-Bot Setup via [ntfy](https://ntfy.sh)):** `NTFY_TOPIC` (install the free `ntfy` iOS/Android app and subscribe to your private topic)
3. **Telegram Alerts:** `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`
4. **Webhook Alerts:** `WEBHOOK_URL`

## Local Desktop Mode
```powershell
python run.py
```
Open `http://127.0.0.1:8055` (API docs at `http://127.0.0.1:8055/docs`). One-shot CLI check: `python run.py --check`.

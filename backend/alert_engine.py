"""Persistent institutional alert evaluator and multi-channel notification dispatcher."""

from __future__ import annotations

from datetime import datetime
from email.message import EmailMessage
import html
import json
import os
from pathlib import Path
import shutil
import smtplib
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULT_CONFIG: dict[str, Any] = {
    "min_value_cr": 10.0,
    "exclude_churn": True,
    "institutions_only": False,
    "alert_on_volume_spikes": True,
    "min_vol_mult": 4.0,
    "min_vol_turnover_cr": 250.0,
    "watchlist": [],
    "watchlist_only": False,
    "poll_interval_sec": 90,
    "email_to": "",
    "email_from": "",
    "channels": {
        "dashboard": True,
        "windows_toast": True,
        "gmail_smtp": False,
        "gmail_cli_draft": False,
        "telegram": False,
        "ntfy": False,
        "webhook": False,
    },
}

DEFAULT_SECRETS: dict[str, str] = {
    "gmail_app_password": "",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "ntfy_topic": "",
    "webhook_url": "",
}


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


class AlertEngine:
    """Evaluates institutional market snapshots, deduplicates triggers, and dispatches alerts."""

    def __init__(self, state_dir: Path | str | None = None) -> None:
        self._lock = threading.Lock()
        env_dir = os.environ.get("INSTIFLOW_STATE_DIR")
        self.data_dir = Path(state_dir or env_dir or (BASE_DIR / "data"))
        self.config_file = self.data_dir / "config.json"
        self.secrets_file = self.data_dir / "secrets.json"
        self.alerts_file = self.data_dir / "alerts_history.json"

        self.config: dict[str, Any] = self._load_config()
        self.secrets: dict[str, str] = self._load_secrets()
        self._apply_env_overrides()
        self.alerts: list[dict[str, Any]] = self._load_alerts()
        self._seen_ids: set[str] = {a["alert_id"] for a in self.alerts if "alert_id" in a}

    def _load_config(self) -> dict[str, Any]:
        saved = _read_json(self.config_file, {})
        cfg = dict(DEFAULT_CONFIG)
        cfg.update({k: v for k, v in saved.items() if k != "channels"})
        channels = dict(DEFAULT_CONFIG["channels"])
        if isinstance(saved.get("channels"), dict):
            channels.update(saved["channels"])
        cfg["channels"] = channels
        if not self.config_file.exists():
            _write_json(self.config_file, cfg)
        return cfg

    def _load_secrets(self) -> dict[str, str]:
        saved = _read_json(self.secrets_file, {})
        sec = dict(DEFAULT_SECRETS)
        if isinstance(saved, dict):
            sec.update({k: str(v or "") for k, v in saved.items() if k in sec})
        return sec

    def _apply_env_overrides(self) -> None:
        """Apply cloud/CI environment secrets & channel flags in-memory without writing secrets to disk."""
        env_secret_map = (
            ("GMAIL_APP_PASSWORD", "gmail_app_password", "gmail_smtp"),
            ("TELEGRAM_BOT_TOKEN", "telegram_bot_token", None),
            ("TELEGRAM_CHAT_ID", "telegram_chat_id", None),
            ("NTFY_TOPIC", "ntfy_topic", "ntfy"),
            ("WEBHOOK_URL", "webhook_url", "webhook"),
        )
        for env_key, sec_key, chan_key in env_secret_map:
            val = os.environ.get(env_key, "").strip()
            if val and not self.secrets[sec_key]:
                self.secrets[sec_key] = val
                if chan_key:
                    self.config["channels"][chan_key] = True
        if self.secrets.get("telegram_bot_token") and self.secrets.get("telegram_chat_id"):
            if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
                self.config["channels"]["telegram"] = True
        if os.environ.get("GMAIL_SENDER"):
            self.config["email_from"] = os.environ["GMAIL_SENDER"].strip()
        if os.environ.get("RECIPIENT_EMAIL"):
            self.config["email_to"] = os.environ["RECIPIENT_EMAIL"].strip()
        elif os.environ.get("GMAIL_SENDER") and not self.config.get("email_to"):
            self.config["email_to"] = os.environ["GMAIL_SENDER"].strip()

    def _load_alerts(self) -> list[dict[str, Any]]:
        data = _read_json(self.alerts_file, [])
        return data if isinstance(data, list) else []

    def get_public_config(self) -> dict[str, Any]:
        with self._lock:
            out = json.loads(json.dumps(self.config))
            out["secrets_configured"] = {
                "gmail_app_password": bool(self.secrets.get("gmail_app_password")),
                "telegram": bool(self.secrets.get("telegram_bot_token") and self.secrets.get("telegram_chat_id")),
                "ntfy": bool(self.secrets.get("ntfy_topic")),
                "webhook": bool(self.secrets.get("webhook_url")),
                "gmail_cli_available": shutil.which("gmail") is not None,
            }
            return out

    def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for key in (
                "min_value_cr",
                "exclude_churn",
                "institutions_only",
                "alert_on_volume_spikes",
                "min_vol_mult",
                "min_vol_turnover_cr",
                "watchlist_only",
                "poll_interval_sec",
                "email_to",
                "email_from",
            ):
                if key in payload:
                    self.config[key] = payload[key]

            if "watchlist" in payload:
                wl = payload["watchlist"]
                if isinstance(wl, str):
                    wl = [s.strip().upper() for s in wl.split(",") if s.strip()]
                elif isinstance(wl, list):
                    wl = [str(s).strip().upper() for s in wl if str(s).strip()]
                self.config["watchlist"] = sorted(set(wl))

            if isinstance(payload.get("channels"), dict):
                self.config["channels"].update(payload["channels"])

            # Optional secret updates (only overwrite if non-empty string provided)
            sec_changed = False
            for skey in DEFAULT_SECRETS:
                if skey in payload and isinstance(payload[skey], str) and payload[skey].strip():
                    self.secrets[skey] = payload[skey].strip()
                    sec_changed = True
                if payload.get(f"clear_{skey}"):
                    self.secrets[skey] = ""
                    sec_changed = True

            self.config["min_value_cr"] = max(0.5, float(self.config["min_value_cr"]))
            self.config["poll_interval_sec"] = max(30, min(900, int(self.config["poll_interval_sec"])))
            _write_json(self.config_file, self.config)
            if sec_changed:
                _write_json(self.secrets_file, self.secrets)

        return self.get_public_config()

    def toggle_watchlist(self, symbol: str) -> list[str]:
        sym = (symbol or "").strip().upper()
        if not sym:
            return self.config["watchlist"]
        with self._lock:
            wl = list(self.config["watchlist"])
            if sym in wl:
                wl.remove(sym)
            else:
                wl.append(sym)
            self.config["watchlist"] = sorted(set(wl))
            _write_json(self.config_file, self.config)
            return list(self.config["watchlist"])

    def get_alerts(self, limit: int = 100) -> dict[str, Any]:
        with self._lock:
            items = self.alerts[:limit]
            unread = sum(1 for a in self.alerts if not a.get("read"))
            return {"alerts": items, "unread_count": unread, "total_count": len(self.alerts)}

    def mark_all_read(self) -> dict[str, Any]:
        with self._lock:
            for a in self.alerts:
                a["read"] = True
            _write_json(self.alerts_file, self.alerts[:300])
        return self.get_alerts()

    def clear_alerts(self) -> dict[str, Any]:
        with self._lock:
            self.alerts = []
            # Keep seen_ids only for current session? Clear so user can re-trigger if desired
            self._seen_ids.clear()
            _write_json(self.alerts_file, [])
        return self.get_alerts()

    def evaluate_snapshot(
        self,
        snapshot: dict[str, Any],
        dispatch_external: bool = True,
        sync_dispatch: bool = False,
    ) -> list[dict[str, Any]]:
        """Evaluate snapshot against active rules and emit newly triggered alerts."""
        cfg = self.config
        watchlist_set = set(cfg.get("watchlist") or [])
        wl_only = bool(cfg.get("watchlist_only") and watchlist_set)
        min_val = float(cfg.get("min_value_cr", 10.0))
        exclude_churn = bool(cfg.get("exclude_churn", True))
        inst_only = bool(cfg.get("institutions_only", False))

        candidates: list[dict[str, Any]] = []
        deals_pool = snapshot.get("all_aggregated_deals") or []

        for d in deals_pool:
            if exclude_churn and d.get("is_roundtrip_churn"):
                continue
            if inst_only and not d.get("is_institution"):
                continue
            if d.get("value_cr", 0.0) < min_val:
                continue
            if wl_only and d["symbol"] not in watchlist_set:
                continue

            alert_id = f"DEAL:{d['id']}"
            side = d["side"]
            qty_lakh = d["qty"] / 1e5
            headline = (
                f"{d['exchange']} {d['deal_type']} {side}: {d['symbol']} @ Rs {d['price']:,.2f} | "
                f"{qty_lakh:.2f}L qty (Rs {d['value_cr']:.2f} Cr) — {d['client_name']}"
            )
            candidates.append(
                {
                    "alert_id": alert_id,
                    "category": f"{d['deal_type']}_DEAL",
                    "exchange": d["exchange"],
                    "symbol": d["symbol"],
                    "company_name": d.get("company_name") or d["symbol"],
                    "side": side,
                    "price": d["price"],
                    "cmp": d.get("cmp"),
                    "spread_vs_deal_pct": d.get("spread_vs_deal_pct"),
                    "qty": d["qty"],
                    "value_cr": d["value_cr"],
                    "deal_date": d.get("date") or snapshot.get("as_on_date", ""),
                    "client_name": d["client_name"],
                    "entity_label": d.get("entity_label", ""),
                    "is_institution": bool(d.get("is_institution")),
                    "in_watchlist": d["symbol"] in watchlist_set,
                    "headline": headline,
                }
            )

        for b in snapshot.get("live_block_deals") or []:
            if b.get("value_cr", 0.0) < min_val:
                continue
            if wl_only and b["symbol"] not in watchlist_set:
                continue
            side = b.get("side_hint") or "BUY"
            qty_lakh = b["qty"] / 1e5
            headline = (
                f"{b['exchange']} LIVE BLOCK WINDOW ({b['session']}): {b['symbol']} @ Rs {b['price']:,.2f} | "
                f"{qty_lakh:.2f}L qty (Rs {b['value_cr']:,.2f} Cr)"
            )
            candidates.append(
                {
                    "alert_id": f"LIVEBLOCK:{b['id']}",
                    "category": "BLOCK_WINDOW",
                    "exchange": b["exchange"],
                    "symbol": b["symbol"],
                    "company_name": b.get("company_name") or b["symbol"],
                    "side": side,
                    "price": b["price"],
                    "cmp": b.get("cmp"),
                    "spread_vs_deal_pct": b.get("spread_vs_deal_pct"),
                    "qty": b["qty"],
                    "value_cr": b["value_cr"],
                    "deal_date": b.get("date") or snapshot.get("live_date", ""),
                    "client_name": b.get("note") or f"{b['exchange']} {b['session']} Block Print",
                    "entity_label": "Live Block Window",
                    "is_institution": True,
                    "in_watchlist": b["symbol"] in watchlist_set,
                    "headline": headline,
                }
            )

        if cfg.get("alert_on_volume_spikes", True):
            min_mult = float(cfg.get("min_vol_mult", 4.0))
            min_turn = float(cfg.get("min_vol_turnover_cr", 250.0))
            vol_date = (snapshot.get("volume_timestamp") or snapshot.get("as_on_date") or "").split(" ")[0]
            for v in snapshot.get("volume_shockers") or []:
                if v.get("vol_mult_1w", 0.0) < min_mult or v.get("turnover_cr", 0.0) < min_turn:
                    continue
                if wl_only and v["symbol"] not in watchlist_set:
                    continue
                side = "BUY" if v.get("p_change", 0.0) >= 0 else "SELL"
                alert_id = f"VOL:{vol_date}:{v['symbol']}:{side}"
                headline = (
                    f"NSE VOLUME SPIKE ({v['vol_mult_1w']:.1f}x) {side}: {v['symbol']} @ Rs {v['ltp']:,.2f} "
                    f"({v['p_change']:+.2f}%) | Turnover Rs {v['turnover_cr']:,.2f} Cr"
                )
                candidates.append(
                    {
                        "alert_id": alert_id,
                        "category": "VOLUME_SPIKE",
                        "exchange": "NSE",
                        "symbol": v["symbol"],
                        "company_name": v.get("company_name") or v["symbol"],
                        "side": side,
                        "price": v["ltp"],
                        "cmp": v["ltp"],
                        "spread_vs_deal_pct": 0.0,
                        "qty": v.get("volume", 0),
                        "value_cr": v["turnover_cr"],
                        "deal_date": vol_date,
                        "client_name": f"Intraday Volume {v['vol_mult_1w']:.1f}x 1W Avg",
                        "entity_label": "Intraday Footprint",
                        "is_institution": False,
                        "in_watchlist": v["symbol"] in watchlist_set,
                        "headline": headline,
                    }
                )

        newly_triggered: list[dict[str, Any]] = []
        now_ist = datetime.now(IST)
        with self._lock:
            for c in candidates:
                if c["alert_id"] in self._seen_ids:
                    continue
                self._seen_ids.add(c["alert_id"])
                c["triggered_at"] = now_ist.strftime("%d %b, %H:%M:%S IST")
                c["triggered_epoch"] = time.time()
                c["read"] = False
                c["deliveries"] = {"dashboard": "OK"}
                self.alerts.insert(0, c)
                newly_triggered.append(c)

            if newly_triggered:
                self.alerts = self.alerts[:300]
                _write_json(self.alerts_file, self.alerts)

        if newly_triggered and dispatch_external:
            if sync_dispatch:
                statuses = self._dispatch_batch(newly_triggered)
                with self._lock:
                    for a in newly_triggered:
                        a["deliveries"].update(statuses)
                    _write_json(self.alerts_file, self.alerts)
            else:
                self._dispatch_batch_async(newly_triggered)

        return newly_triggered

    def send_test_alert(self) -> dict[str, Any]:
        """Fire a synthetic test alert across all enabled notification channels."""
        now_ist = datetime.now(IST)
        test_alert = {
            "alert_id": f"TEST:{int(time.time())}",
            "category": "TEST_ALERT",
            "exchange": "NSE",
            "symbol": "SHADOWFAX",
            "company_name": "Shadowfax Technologies Ltd (Test Alert)",
            "side": "BUY",
            "price": 300.40,
            "cmp": 300.40,
            "spread_vs_deal_pct": 0.0,
            "qty": 2124526,
            "value_cr": 63.82,
            "deal_date": now_ist.strftime("%d-%b-%Y"),
            "client_name": "SMALLCAP WORLD FUND INC (Test Trigger)",
            "entity_label": "FPI / Global Fund",
            "is_institution": True,
            "in_watchlist": False,
            "headline": "TEST ALERT · NSE BLOCK BUY: SHADOWFAX @ Rs 300.40 | 21.25L qty (Rs 63.82 Cr) — SMALLCAP WORLD FUND INC",
            "triggered_at": now_ist.strftime("%d %b, %H:%M:%S IST"),
            "triggered_epoch": time.time(),
            "read": False,
            "deliveries": {"dashboard": "OK"},
        }
        with self._lock:
            self.alerts.insert(0, test_alert)
            self.alerts = self.alerts[:300]
            _write_json(self.alerts_file, self.alerts)

        # Dispatch synchronously for test button so user sees exact delivery status immediately
        statuses = self._dispatch_batch([test_alert])
        with self._lock:
            test_alert["deliveries"].update(statuses)
            _write_json(self.alerts_file, self.alerts)
        return test_alert

    def _dispatch_batch_async(self, alerts: list[dict[str, Any]]) -> None:
        def _worker() -> None:
            statuses = self._dispatch_batch(alerts)
            with self._lock:
                for a in alerts:
                    a["deliveries"].update(statuses)
                _write_json(self.alerts_file, self.alerts)

        threading.Thread(target=_worker, daemon=True).start()

    def _dispatch_batch(self, alerts: list[dict[str, Any]]) -> dict[str, str]:
        channels = self.config.get("channels") or {}
        results: dict[str, str] = {}

        if channels.get("windows_toast") and sys.platform == "win32":
            results["windows_toast"] = self._send_windows_toast(alerts)
        if channels.get("gmail_smtp"):
            results["gmail_smtp"] = self._send_gmail_smtp(alerts)
        if channels.get("gmail_cli_draft"):
            results["gmail_cli"] = self._send_gmail_cli(alerts)
        if channels.get("telegram"):
            results["telegram"] = self._send_telegram(alerts)
        if channels.get("ntfy"):
            results["ntfy"] = self._send_ntfy(alerts)
        if channels.get("webhook"):
            results["webhook"] = self._send_webhook(alerts)

        return results

    def _send_windows_toast(self, alerts: list[dict[str, Any]]) -> str:
        top = alerts[0]
        extra = f" (+{len(alerts) - 1} more)" if len(alerts) > 1 else ""
        title = f"{top['exchange']} {top['side']}: {top['symbol']} @ Rs {top['price']:,.2f}{extra}"
        body = f"Qty: {top['qty']:,} (Rs {top['value_cr']:.2f} Cr) | {top['client_name']}"

        ps_script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$textNodes = $template.GetElementsByTagName("text")
$textNodes.Item(0).AppendChild($template.CreateTextNode({json.dumps(title)})) | Out-Null
$textNodes.Item(1).AppendChild($template.CreateTextNode({json.dumps(body)})) | Out-Null
$toast = [Windows.UI.Notifications.ToastNotification]::new($template)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("PowerShell").Show($toast)
"""
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return "SENT" if proc.returncode == 0 else f"ERR: {(proc.stderr or 'failed')[:80]}"
        except Exception as exc:
            return f"ERR: {exc}"

    def _build_email_html(self, alerts: list[dict[str, Any]]) -> str:
        rows_html = []
        for a in alerts[:25]:
            badge_bg = "#064e3b" if a["side"] == "BUY" else "#4c0519"
            badge_fg = "#34d399" if a["side"] == "BUY" else "#fb7185"
            rows_html.append(
                f"<tr>"
                f"<td style='padding:10px;border-bottom:1px solid #1e293b;font-weight:700;color:#f8fafc;'>{html.escape(a['symbol'])}<br><span style='font-size:11px;font-weight:400;color:#94a3b8;'>{html.escape(a['exchange'])} · {html.escape(a['category'])}</span></td>"
                f"<td style='padding:10px;border-bottom:1px solid #1e293b;'><span style='background:{badge_bg};color:{badge_fg};padding:3px 8px;border-radius:4px;font-weight:700;font-size:12px;'>{html.escape(a['side'])}</span></td>"
                f"<td style='padding:10px;border-bottom:1px solid #1e293b;font-weight:700;color:#38bdf8;font-size:14px;'>&#8377;{a['price']:,.2f}</td>"
                f"<td style='padding:10px;border-bottom:1px solid #1e293b;color:#e2e8f0;'>{a['qty']:,}<br><span style='color:#fbbf24;font-weight:600;'>&#8377;{a['value_cr']:.2f} Cr</span></td>"
                f"<td style='padding:10px;border-bottom:1px solid #1e293b;color:#cbd5e1;font-size:12px;'>{html.escape(a['client_name'])}<br><span style='color:#64748b;'>{html.escape(a.get('entity_label', ''))}</span></td>"
                f"</tr>"
            )
        return (
            "<div style='font-family:Segoe UI,Arial,sans-serif;background:#0b1120;color:#e2e8f0;padding:20px;border-radius:10px;'>"
            "<h2 style='margin:0 0 6px 0;color:#38bdf8;'>InstiFlow India · Institutional Deal Alert</h2>"
            f"<p style='margin:0 0 16px 0;color:#94a3b8;font-size:13px;'>Triggered at {html.escape(alerts[0]['triggered_at'])} · {len(alerts)} alert(s)</p>"
            "<table style='width:100%;border-collapse:collapse;background:#111827;border:1px solid #1e293b;'>"
            "<thead><tr style='background:#1e293b;color:#94a3b8;font-size:12px;text-align:left;'>"
            "<th style='padding:10px;'>Stock</th><th style='padding:10px;'>Side</th><th style='padding:10px;'>Deal Price</th>"
            "<th style='padding:10px;'>Qty / Value</th><th style='padding:10px;'>Institution / Entity</th></tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody></table>"
            "</div>"
        )

    def _send_gmail_smtp(self, alerts: list[dict[str, Any]]) -> str:
        app_pw = self.secrets.get("gmail_app_password", "").replace(" ", "")
        sender = (self.config.get("email_from") or os.environ.get("GMAIL_SENDER") or "").strip()
        recipient = (self.config.get("email_to") or os.environ.get("RECIPIENT_EMAIL") or sender).strip()
        if not app_pw or not sender or not recipient:
            return "SKIPPED (missing Gmail SMTP config)"

        top = alerts[0]
        subject = (
            f"[InstiFlow] {top['side']} {top['symbol']} @ Rs {top['price']:,.2f} "
            f"(Rs {top['value_cr']:.2f} Cr)"
        )
        if len(alerts) > 1:
            subject += f" +{len(alerts) - 1} more"

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = recipient
        msg.set_content("\n".join(a["headline"] for a in alerts[:25]))
        msg.add_alternative(self._build_email_html(alerts), subtype="html")

        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as smtp:
                smtp.login(sender, app_pw)
                smtp.send_message(msg)
            return "SENT"
        except Exception as exc:
            return f"ERR: {str(exc)[:80]}"

    def _send_gmail_cli(self, alerts: list[dict[str, Any]]) -> str:
        if not shutil.which("gmail"):
            return "SKIPPED (gmail CLI not in PATH)"
        recipient = (self.config.get("email_to") or os.environ.get("RECIPIENT_EMAIL") or "").strip()
        if not recipient:
            return "SKIPPED (no recipient email set)"
        top = alerts[0]
        subject = f"InstiFlow Alert - {top['side']} {top['symbol']} at Rs {top['price']:.2f}"
        if len(alerts) > 1:
            subject += f" and {len(alerts) - 1} more"

        body_html = self._build_email_html(alerts)
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as tf:
                tf.write(body_html)
                tmp_path = tf.name
            env = dict(os.environ)
            if recipient:
                env["AGY_ACCOUNT"] = recipient
            # Use create-draft if AGY_UNATTENDED is set, otherwise try send and fall back to draft
            cmd_action = "create-draft" if env.get("AGY_UNATTENDED") else "send"
            proc = subprocess.run(
                [
                    "gmail",
                    "mutate",
                    cmd_action,
                    "--to",
                    recipient,
                    "--subject",
                    subject,
                    "--html",
                    "--body-file",
                    tmp_path,
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if proc.returncode == 0:
                return "SENT" if cmd_action == "send" else "DRAFTED"
            return f"ERR: {(proc.stderr or proc.stdout or 'failed')[:80]}"
        except Exception as exc:
            return f"ERR: {str(exc)[:80]}"
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    def _send_telegram(self, alerts: list[dict[str, Any]]) -> str:
        token = self.secrets.get("telegram_bot_token", "")
        chat_id = self.secrets.get("telegram_chat_id", "")
        if not token or not chat_id:
            return "SKIPPED (no Telegram credentials)"

        lines = ["<b>InstiFlow India · Institutional Alert</b>", ""]
        for a in alerts[:10]:
            icon = "🟢" if a["side"] == "BUY" else "🔴"
            lines.append(
                f"{icon} <b>{html.escape(a['symbol'])}</b> ({html.escape(a['exchange'])} {html.escape(a['category'])})\n"
                f"Side: <b>{a['side']}</b> @ <b>₹{a['price']:,.2f}</b>\n"
                f"Qty: {a['qty']:,} (<b>₹{a['value_cr']:.2f} Cr</b>)\n"
                f"Entity: {html.escape(a['client_name'])}\n"
            )
        payload = json.dumps({"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"}).encode("utf-8")
        try:
            req = Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=12) as resp:
                return "SENT" if resp.status == 200 else f"HTTP {resp.status}"
        except Exception as exc:
            return f"ERR: {str(exc)[:80]}"

    def _send_ntfy(self, alerts: list[dict[str, Any]]) -> str:
        topic = self.secrets.get("ntfy_topic", "").strip().lstrip("/")
        if not topic:
            return "SKIPPED (no ntfy topic)"
        top = alerts[0]
        title = f"{top['exchange']} {top['side']}: {top['symbol']} @ Rs {top['price']:,.2f}"
        if len(alerts) > 1:
            title += f" (+{len(alerts) - 1} more)"
        body = "\n".join(a["headline"] for a in alerts[:6])
        try:
            req = Request(
                f"https://ntfy.sh/{topic}",
                data=body.encode("utf-8"),
                headers={
                    "Title": title,
                    "Priority": "high",
                    "Tags": "chart_with_upwards_trend" if top["side"] == "BUY" else "chart_with_downwards_trend",
                },
                method="POST",
            )
            with urlopen(req, timeout=12) as resp:
                return "SENT" if 200 <= resp.status < 300 else f"HTTP {resp.status}"
        except Exception as exc:
            return f"ERR: {str(exc)[:80]}"

    def _send_webhook(self, alerts: list[dict[str, Any]]) -> str:
        url = self.secrets.get("webhook_url", "")
        if not url:
            return "SKIPPED (no Webhook URL)"
        text = "**InstiFlow India Alert**\n" + "\n".join(f"• {a['headline']}" for a in alerts[:10])
        payload = json.dumps({"content": text, "text": text, "alerts": alerts[:10]}).encode("utf-8")
        try:
            req = Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
            with urlopen(req, timeout=12) as resp:
                return "SENT" if 200 <= resp.status < 300 else f"HTTP {resp.status}"
        except Exception as exc:
            return f"ERR: {str(exc)[:80]}"

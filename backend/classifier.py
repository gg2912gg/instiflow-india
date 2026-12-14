"""Institutional entity classification and directional net-flow pairing."""

from __future__ import annotations

from collections import defaultdict
import re
from typing import Any

# Ordered rules: HFT/Prop first so high-frequency market makers are isolated accurately.
ENTITY_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "HFT_PROP",
        "HFT / Prop / Arb",
        (
            "GRAVITON",
            "JUMP TRADING",
            "QE SECURITIES",
            "ALGOCORE",
            "NK SECURITIES",
            "TOWER RESEARCH",
            "HUDSON RIVER",
            "JAINAM BROKING",
            "ALPHA GOOSE",
            "MICROCURVES",
            "FIELDKRAFT",
            "OPTIVER",
            "IMC ",
            "JANE STREET",
            "CITADEL",
            "XTX ",
            "MANIPUT",
            "ALPHAGREP",
            "SETU SECURITIES",
            "SHREE BAHUBALI",
            "MULTIPLIER SHARE",
            "ARTHASHASTRA",
            "KUBER EQUITY",
        ),
    ),
    (
        "DII_MF",
        "Domestic MF / Ins",
        (
            "MUTUAL FUND",
            "MF ",
            "ASSET MANAGEMENT",
            "AMC",
            "LIFE INSURANCE",
            "GENERAL INSURANCE",
            "SBI LIFE",
            "HDFC LIFE",
            "ICICI PRUDENTIAL",
            "NIPPON INDIA",
            "KOTAK MAHINDRA",
            "AXIS MUTUAL",
            "TATA MUTUAL",
            "MIRAE ASSET",
            "DSP ",
            "UTI ",
            "LIC OF INDIA",
            "EDELWEISS",
            "QUANT MUTUAL",
            "MOTILAL OSWAL",
            "BANDHAN MUTUAL",
            "CANARA ROBECO",
            "SUNDARAM",
            "INVESCO",
            "FRANKLIN TEMPLETON",
            "BARODA BNP",
            "PPFAS",
            "PARAG PARIKH",
            "WHITE OAK",
            "BAJAJ ALLIANZ",
            "MAX LIFE",
        ),
    ),
    (
        "FPI",
        "FPI / Global Fund",
        (
            "GOLDMAN SACHS",
            "MORGAN STANLEY",
            "NOMURA",
            "BNP PARIBAS",
            "SOCIETE GENERALE",
            "CITIGROUP",
            "BOFA",
            "BANK OF AMERICA",
            "MERRILL LYNCH",
            "JPMORGAN",
            "JP MORGAN",
            "UBS ",
            "CLSA",
            "HSBC",
            "CREDIT SUISSE",
            "BARCLAYS",
            "DEUTSCHE BANK",
            "FIDELITY",
            "SMALLCAP WORLD",
            "AMERICAN FUNDS",
            "CAPITAL GROUP",
            "BLACKROCK",
            "VANGUARD",
            "NORGES BANK",
            "GQG PARTNERS",
            "COPTHALL",
            "MAURITIUS",
            "SINGAPORE",
            "GOVERNMENT OF SINGAPORE",
            "MONETARY AUTHORITY",
            "ABU DHABI",
            "GIC ",
            "TEMASEK",
            "CANADA PENSION",
            "CPPIB",
            "CDPQ",
            "T. ROWE",
            "BAILLIE GIFFORD",
            "SCHRODER",
            "VONTOBEL",
            "MATTHEWS",
            "WASATCH",
            "AL MEHWAR",
            "ELARA INDIA",
            "APMS INVESTMENT",
            "MASSACHUSETTS",
            "OPPENHEIMER",
            "POLUS GLOBAL",
            "FLORINTREE",
            "FPI",
            "FOREIGN PORTFOLIO",
        ),
    ),
    (
        "PE_VC_AIF",
        "PE / VC / AIF",
        (
            "VENTURES",
            "CAPITAL PARTNERS",
            "PEAK XV",
            "SEQUOIA",
            "ELEVATION CAPITAL",
            "BLACKSTONE",
            "BCP TOPCO",
            "WARBURG",
            "KKR",
            "CARLYLE",
            "BAIN CAPITAL",
            "CHRYS",
            "TPG ",
            "GENERAL ATLANTIC",
            "ADVENT",
            "APAX",
            "WESTBRIDGE",
            "STEADVIEW",
            "TIGER GLOBAL",
            "SOFTBANK",
            "ACCEL",
            "LIGHTSPEED",
            "NEXUS VENTURE",
            "MATRIX PARTNERS",
            "PROSUS",
            "NASPERS",
            "ALTERNATIVE INVESTMENT",
            "AIF",
            "TRUST",
            "FUND",
            "PARTNERS",
            "INVESTMENTS",
        ),
    ),
]

MARQUEE_INDIVIDUALS = (
    "ASHISH KACHOLIA",
    "VIJAY KEDIA",
    "MUKUL AGRAWAL",
    "RAMESH DAMANI",
    "ANIRUDH DAMANI",
    "SUNIL SINGHANIA",
    "PORINJU",
    "DOLLY KHANNA",
    "MADHUSUDAN KELA",
    "NEMISH SHAH",
    "JHUNJHUNWALA",
    "REKHA JHUNJHUNWALA",
    "AKASH BHANSALI",
    "KENNETH ANDRADE",
)

HNI_CORP_MARKERS = ("LLP", "LIMITED", "LTD", "PRIVATE", "PVT", "HUF", "HOLDINGS", "FINVEST", "ENTERPRISES")


def classify_entity(client_name: str) -> tuple[str, str, bool]:
    """Return (code, label, is_core_institution) for a client name."""
    upper = re.sub(r"\s+", " ", (client_name or "").upper()).strip()
    if not upper:
        return ("OTHER", "Unknown", False)

    for code, label, patterns in ENTITY_RULES:
        if any(pat in upper for pat in patterns):
            is_inst = code in {"DII_MF", "FPI", "PE_VC_AIF"}
            return (code, label, is_inst)

    if any(name in upper for name in MARQUEE_INDIVIDUALS):
        return ("MARQUEE", "Marquee Investor", False)

    if any(marker in upper for marker in HNI_CORP_MARKERS):
        return ("CORP_HNI", "Corp / HNI / Desk", False)

    return ("INDIVIDUAL", "Individual / HNI", False)


def analyze_deals_directional(raw_deals: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Pair same-day (exchange, deal_type, date, symbol, client) rows to isolate genuine
    directional institutional flows from same-day HFT/prop-desk round-trips.

    Returns:
      - enriched_raw: original rows annotated with entity metadata + directional ratio
      - aggregated_flows: one directional row per (exchange, deal_type, date, symbol, client)
    """
    grouped: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}

    for row in raw_deals:
        key = (
            row["exchange"],
            row["deal_type"],
            row["date"],
            row["symbol"],
            row["client_name"].upper(),
        )
        entry = grouped.setdefault(
            key,
            {
                "exchange": row["exchange"],
                "deal_type": row["deal_type"],
                "date": row["date"],
                "symbol": row["symbol"],
                "company_name": row["company_name"],
                "client_name": row["client_name"],
                "buy_qty": 0,
                "buy_val": 0.0,
                "sell_qty": 0,
                "sell_val": 0.0,
                "remarks": set(),
            },
        )
        qty = int(row["qty"])
        price = float(row["price"])
        if row["side"] == "BUY":
            entry["buy_qty"] += qty
            entry["buy_val"] += qty * price
        elif row["side"] == "SELL":
            entry["sell_qty"] += qty
            entry["sell_val"] += qty * price
        if row.get("remarks") and row["remarks"] != "-":
            entry["remarks"].add(str(row["remarks"]))

    ratio_lookup: dict[tuple[str, str, str, str, str], tuple[float, bool]] = {}
    aggregated: list[dict[str, Any]] = []

    for key, g in grouped.items():
        bq, bv = g["buy_qty"], g["buy_val"]
        sq, sv = g["sell_qty"], g["sell_val"]
        gross_qty = bq + sq
        net_qty = bq - sq
        dir_ratio = (abs(net_qty) / gross_qty) if gross_qty > 0 else 0.0

        entity_code, entity_label, is_institution = classify_entity(g["client_name"])
        # Block deals are single-window negotiated institutional prints unless flagged HFT.
        is_block = g["deal_type"] == "BLOCK"
        is_roundtrip_churn = (not is_block and dir_ratio < 0.65) or entity_code == "HFT_PROP"

        if net_qty >= 0 and bq > 0:
            side = "BUY"
            eff_qty = abs(net_qty) if not is_block and sq > 0 else bq
            eff_price = bv / bq
            gross_cr = bv / 1e7
            net_cr = (bv - sv) / 1e7
        elif sq > 0:
            side = "SELL"
            eff_qty = abs(net_qty) if not is_block and bq > 0 else sq
            eff_price = sv / sq
            gross_cr = sv / 1e7
            net_cr = (sv - bv) / 1e7
        else:
            continue

        ratio_lookup[key] = (dir_ratio, is_roundtrip_churn)
        aggregated.append(
            {
                "id": f"{g['exchange']}:{g['deal_type']}:{g['date']}:{g['symbol']}:{side}:{g['client_name'][:48]}",
                "exchange": g["exchange"],
                "deal_type": g["deal_type"],
                "date": g["date"],
                "symbol": g["symbol"],
                "company_name": g["company_name"],
                "side": side,
                "qty": eff_qty,
                "gross_qty": gross_qty,
                "buy_qty": bq,
                "sell_qty": sq,
                "price": round(eff_price, 2),
                "value_cr": round(abs(net_cr) if sq > 0 and bq > 0 else gross_cr, 2),
                "gross_value_cr": round(gross_cr, 2),
                "client_name": g["client_name"],
                "entity_code": entity_code,
                "entity_label": entity_label,
                "is_institution": is_institution,
                "directional_ratio": round(dir_ratio * 100, 1),
                "is_roundtrip_churn": is_roundtrip_churn,
                "remarks": ", ".join(sorted(g["remarks"])) or "-",
            }
        )

    aggregated.sort(key=lambda x: (x["deal_type"] == "BLOCK", x["value_cr"]), reverse=True)

    enriched_raw: list[dict[str, Any]] = []
    for row in raw_deals:
        key = (
            row["exchange"],
            row["deal_type"],
            row["date"],
            row["symbol"],
            row["client_name"].upper(),
        )
        dir_ratio, is_churn = ratio_lookup.get(key, (1.0, False))
        entity_code, entity_label, is_inst = classify_entity(row["client_name"])
        enriched = dict(row)
        enriched.update(
            {
                "entity_code": entity_code,
                "entity_label": entity_label,
                "is_institution": is_inst,
                "directional_ratio": round(dir_ratio * 100, 1),
                "is_roundtrip_churn": is_churn,
            }
        )
        enriched_raw.append(enriched)

    return enriched_raw, aggregated


def build_stock_consensus(aggregated_deals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group directional deals by stock symbol to show institutional buyer/seller consensus."""
    by_stock: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "symbol": "",
            "company_name": "",
            "exchanges": set(),
            "deal_types": set(),
            "buy_cr": 0.0,
            "sell_cr": 0.0,
            "buy_qty": 0,
            "sell_qty": 0,
            "buyers": [],
            "sellers": [],
            "weighted_buy_num": 0.0,
            "weighted_sell_num": 0.0,
            "cmp": None,
            "pct_change": None,
        }
    )

    for d in aggregated_deals:
        if d["is_roundtrip_churn"]:
            continue
        sym = d["symbol"]
        bucket = by_stock[sym]
        bucket["symbol"] = sym
        bucket["company_name"] = d["company_name"] or sym
        bucket["exchanges"].add(d["exchange"])
        bucket["deal_types"].add(d["deal_type"])
        if d.get("cmp") is not None:
            bucket["cmp"] = d["cmp"]
            bucket["pct_change"] = d.get("cmp_change_pct")

        tag = f"{d['client_name']} (₹{d['price']:,.2f}, ₹{d['value_cr']:.2f} Cr)"
        if d["side"] == "BUY":
            bucket["buy_cr"] += d["value_cr"]
            bucket["buy_qty"] += d["qty"]
            bucket["weighted_buy_num"] += d["qty"] * d["price"]
            bucket["buyers"].append(tag)
        else:
            bucket["sell_cr"] += d["value_cr"]
            bucket["sell_qty"] += d["qty"]
            bucket["weighted_sell_num"] += d["qty"] * d["price"]
            bucket["sellers"].append(tag)

    results: list[dict[str, Any]] = []
    for sym, b in by_stock.items():
        net_cr = round(b["buy_cr"] - b["sell_cr"], 2)
        avg_buy_p = round(b["weighted_buy_num"] / b["buy_qty"], 2) if b["buy_qty"] else None
        avg_sell_p = round(b["weighted_sell_num"] / b["sell_qty"], 2) if b["sell_qty"] else None
        results.append(
            {
                "symbol": sym,
                "company_name": b["company_name"],
                "exchanges": sorted(b["exchanges"]),
                "deal_types": sorted(b["deal_types"]),
                "buy_cr": round(b["buy_cr"], 2),
                "sell_cr": round(b["sell_cr"], 2),
                "net_cr": net_cr,
                "total_cr": round(b["buy_cr"] + b["sell_cr"], 2),
                "avg_buy_price": avg_buy_p,
                "avg_sell_price": avg_sell_p,
                "cmp": b["cmp"],
                "pct_change": b["pct_change"],
                "buyer_count": len(b["buyers"]),
                "seller_count": len(b["sellers"]),
                "buyers": b["buyers"],
                "sellers": b["sellers"],
                "bias": "ACCUMULATION" if net_cr > 0.5 else ("DISTRIBUTION" if net_cr < -0.5 else "MATCHED BLOCK"),
            }
        )

    results.sort(key=lambda x: x["total_cr"], reverse=True)
    return results

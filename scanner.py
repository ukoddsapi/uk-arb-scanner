#!/usr/bin/env python3
"""
UK Football Arbitrage Scanner

Scans 25+ UK bookmakers for guaranteed-profit arbitrage opportunities.
Uses UKOddsApi's built-in arbitrage endpoint.

Requires UKOddsApi Scale plan.
Sign up at https://ukoddsapi.com

Usage:
    pip install -r requirements.txt
    cp .env.example .env  # Add your API key
    python scanner.py
"""

import os
import sys
import time
import json
import logging
from datetime import date, datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv()

# ─── Configuration ───────────────────────────────────────────
API_KEY = os.getenv("UKODDS_API_KEY")
BASE_URL = os.getenv("UKODDS_BASE_URL", "https://api.ukoddsapi.com")

BANKROLL = float(os.getenv("BANKROLL", "500"))
MIN_PROFIT = float(os.getenv("MIN_PROFIT", "0.5"))
SCAN_INTERVAL = int(os.getenv("SCAN_INTERVAL", "60"))
ROUND_STAKES = int(os.getenv("ROUND_STAKES", "1"))
LOG_FILE = os.getenv("LOG_FILE", "arbs.json")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
# ─────────────────────────────────────────────────────────────

if not API_KEY:
    print("❌ UKODDS_API_KEY not set. Copy .env.example to .env and add your key.")
    sys.exit(1)

headers = {"X-Api-Key": API_KEY}
seen_arbs = set()
arb_log = []

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("arb-scanner")


def verify_key():
    """Check API key is valid."""
    r = requests.get(f"{BASE_URL}/v1/auth/verify", headers=headers, timeout=10)
    if not r.json().get("ok"):
        print("❌ Invalid API key. Get yours at ukoddsapi.com")
        sys.exit(1)
    log.info("✅ API key verified")


def fetch_arbs():
    """Fetch current arbitrage opportunities."""
    try:
        r = requests.get(
            f"{BASE_URL}/v1/football/arbitrage",
            headers=headers,
            params={
                "date": date.today().isoformat(),
                "min_profit": MIN_PROFIT,
                "total_stake": BANKROLL,
                "round_to": ROUND_STAKES,
            },
            timeout=30,
        )

        if r.status_code == 429:
            retry = int(r.headers.get("Retry-After", 60))
            log.warning(f"⏳ Rate limited. Waiting {retry}s...")
            time.sleep(retry)
            return []

        if r.status_code == 403:
            log.error("❌ Arbitrage endpoint requires Scale plan. Upgrade at ukoddsapi.com")
            sys.exit(1)

        r.raise_for_status()
        return r.json().get("arbitrages", [])

    except requests.exceptions.RequestException as e:
        log.error(f"❌ API error: {e}")
        return []


def arb_key(arb):
    """Generate a unique key for deduplication."""
    legs = tuple(
        (leg["bookmaker_code"], leg["selection"], leg["odds"])
        for leg in arb["legs"]
    )
    return (arb["event_id"], arb["market_id"], legs)


def send_telegram(message):
    """Send alert to Telegram (optional)."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": "Markdown",
            },
            timeout=10,
        )
    except Exception:
        pass


def log_arb(arb):
    """Append arb to JSON log file."""
    entry = {
        "timestamp": datetime.now().isoformat(),
        "event": arb["event_title"],
        "market": arb["market_name"],
        "profit_pct": arb["profit_percentage"],
        "legs": [
            {
                "bookmaker": leg["bookmaker_name"],
                "selection": leg["selection"],
                "odds": leg["odds"],
            }
            for leg in arb["legs"]
        ],
    }
    if "stake_plan" in arb:
        entry["stake_plan"] = {
            "total_stake": arb["stake_plan"]["total_stake"],
            "sure_profit": arb["stake_plan"]["sure_profit"],
            "roi_percent": arb["stake_plan"]["roi_percent"],
        }
    arb_log.append(entry)

    with open(LOG_FILE, "w") as f:
        json.dump(arb_log, f, indent=2)


def display_arb(arb):
    """Print arb to terminal and optionally send to Telegram."""
    profit = arb["profit_percentage"]
    plan = arb.get("stake_plan", {})

    if profit >= 5:
        icon = "🔥🔥🔥"
    elif profit >= 3:
        icon = "🔥🔥"
    elif profit >= 1:
        icon = "🔥"
    else:
        icon = "💡"

    print()
    print(f"{'='*65}")
    print(f"{icon}  NEW ARB: {profit:.2f}% profit")
    print(f"{'='*65}")
    print(f"⚽ {arb['event_title']}")
    print(f"   {arb.get('competition', '')}")
    print(f"   Kick-off: {arb.get('kickoff_utc', 'N/A')}")
    print(f"   Market: {arb['market_name']} — {arb.get('description', '')}")
    print()

    if plan and "legs" in plan:
        print(f"   💰 Stake Plan (£{plan['total_stake']:.0f})")
        print(f"   {'Bookmaker':<18}{'Bet':<20}{'Odds':>6}{'Stake':>10}{'Return':>10}")
        print(f"   {'-'*64}")
        for leg in plan["legs"]:
            print(
                f"   {leg['bookmaker_name']:<18}"
                f"{leg['selection']:<20}"
                f"{leg['odds']:>6.2f}"
                f"{'£'+str(leg['stake_amount_final']):>10}"
                f"{'£'+f'{leg[\"return_amount\"]:.2f}':>10}"
            )
        print()
        print(f"   ✅ Guaranteed profit: £{plan['sure_profit']:.2f} ({plan['roi_percent']:.1f}% ROI)")
    else:
        for leg in arb["legs"]:
            print(f"   📗 {leg['selection']} @ {leg['odds']} — {leg['bookmaker_name']} ({leg['stake_percentage']:.1f}%)")

    # Telegram notification
    if plan and "legs" in plan:
        msg = (
            f"{icon} *ARB: {profit:.2f}% profit*\n\n"
            f"⚽ {arb['event_title']}\n"
            f"📈 {arb['market_name']}: {arb.get('description', '')}\n\n"
        )
        for leg in plan["legs"]:
            msg += f"📗 {leg['bookmaker_name']}: {leg['selection']} @ {leg['odds']} — £{leg['stake_amount_final']}\n"
        msg += f"\n✅ Profit: £{plan['sure_profit']:.2f} ({plan['roi_percent']:.1f}% ROI)"
        send_telegram(msg)

    log_arb(arb)


def run():
    """Main scan loop."""
    verify_key()

    print()
    print("=" * 65)
    print("🇬🇧  UK FOOTBALL ARBITRAGE SCANNER")
    print(f"    Scanning 25+ UK bookmakers every {SCAN_INTERVAL}s")
    print(f"    Bankroll: £{BANKROLL:.0f} | Min profit: {MIN_PROFIT}%")
    print(f"    Logging to: {LOG_FILE}")
    if TELEGRAM_BOT_TOKEN:
        print(f"    Telegram alerts: enabled")
    print("=" * 65)
    print()

    scan_count = 0
    total_found = 0

    while True:
        scan_count += 1
        now = datetime.now().strftime("%H:%M:%S")
        arbs = fetch_arbs()

        new_arbs = []
        for arb in arbs:
            key = arb_key(arb)
            if key not in seen_arbs:
                seen_arbs.add(key)
                new_arbs.append(arb)

        if new_arbs:
            total_found += len(new_arbs)
            log.info(f"🔔 Scan #{scan_count}: {len(new_arbs)} NEW arb(s)!")
            for arb in sorted(new_arbs, key=lambda a: -a["profit_percentage"]):
                display_arb(arb)
        else:
            remaining = len(seen_arbs)
            print(f"[{now}] Scan #{scan_count}: No new arbs. ({remaining} tracked, {total_found} total found)")

        time.sleep(SCAN_INTERVAL)


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        print(f"\n\n👋 Scanner stopped. {len(arb_log)} arbs logged to {LOG_FILE}")

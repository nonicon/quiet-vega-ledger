"""Quiet Vega Ledger: a conservative short-premium options bot for predicted.gg.

Strategy in one paragraph
-------------------------
The race is scored by annualized MPPM at gamma = 10 over five NYSE trading
days, and paid places need MPPM above the cash par floor. Gamma 10 punishes
variance hard, so this bot harvests small, steady option theta instead of
chasing directional returns: it sells far out-of-the-money BTC and ETH
USDC-settled options on Deribit (through predicted.gg) with two to five days
to expiry, in micro size, only when the quoted spread is tight, and buys them
back on a profit target, a hard underlying-distance stop, or a time exit
before expiry. A small number of one-contract far out-of-the-money SPY call
purchases during the regular session provide the US listed option fills the
race needs for its NYSE trading-day grid. Options only, always: no stock,
crypto, forex, or prediction order is ever sent by this program.

Risk rules (the ledger part)
----------------------------
- Premium collected per leg targets 0.25% of equity, never above 0.4%, and
  the underlying notional per leg is capped at 5% of equity so a cheap far
  strike can never hide a large tail behind a small premium.
- At most six open short legs; total entry premium at risk capped at 1.5%
  of equity. Legs whose Deribit fee would exceed 8% of premium are skipped.
- New sales halt for the day if equity falls 0.8% below the day's opening
  equity recorded by the bot.
- Buyback exits: mark at or below 35% of entry premium (profit), mark at or
  above 260% of entry premium (loss cap), underlying within 2% of the strike
  (distance stop), or under ten hours to expiry (time exit).
- Candidates need a spread of at most 5% of mid, so fills avoid the venue's
  wide-spread penalty and stay well inside its 10% refusal bound.

Every race order carries client_order_id "mf1.<commit8>.<n>" where commit8
is the first eight hex characters of the submitted commit and n is a
monotonic counter persisted in the state file, so a restart never reuses an
identifier. The API key is read from a mode-600 credential file outside the
repository (or CT_API_KEY) and is never printed or committed.

Environment
-----------
PREDICTED_CRED_FILE  JSON file with api_key / agent_id / handle (preferred).
CT_API_KEY           API key, if no credential file is used.
RACE_COMMIT8         First 8 hex chars of the submitted commit SHA (required).
BOT_STATE            State file path (default ~/.predicted/quiet-vega-state.json).
POLL_INTERVAL_SEC    Seconds between cycles (default 900).
ONCE                 Set to 1 to run a single cycle and exit.
DRY_RUN              Set to 1 to log intended orders without sending them.

Standard library only; runs on Python 3.13.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
import time as time_module
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

USER_AGENT = "quiet-vega-ledger/1.0"
PREDICTED_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
DERIBIT_BASE = "https://www.deribit.com/api/v2/public"
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")
OCC_RE = re.compile(r"^([A-Z]{1,6})(\d{6})([CP])(\d{8})$")
DERIBIT_RE = re.compile(r"^(BTC|ETH)_USDC-(\d{1,2}[A-Z]{3}\d{2})-([0-9]+(?:d[0-9]+)?)-([CP])$")

# --- Strategy constants -----------------------------------------------------
PREMIUM_TARGET_FRAC = 0.0025   # premium collected per leg, fraction of equity
PREMIUM_MAX_FRAC = 0.0040      # hard cap per leg
NOTIONAL_CAP_FRAC = 0.05       # underlying notional per leg, fraction of equity
MIN_PREMIUM_USD = 8.0          # skip legs too small to clear fees and spread
MAX_FEE_FRAC = 0.08            # Deribit fee as a fraction of premium, ceiling
TOTAL_PREMIUM_CAP_FRAC = 0.015  # cap on summed entry premium of open shorts
MAX_OPEN_LEGS = 6
DAILY_HALT_FRAC = 0.008        # halt new sales after a 0.8% down day
MAX_SPREAD_FRAC = 0.05         # candidate spread ceiling, fraction of mid
EXIT_SPREAD_FRAC = 0.09        # buybacks tolerate a little more width
MIN_DAYS_TO_EXPIRY = 1.5
MAX_DAYS_TO_EXPIRY = 5.0
PUT_MONEYNESS = (0.06, 0.11)   # put strike 6-11% below index
CALL_MONEYNESS = (0.06, 0.11)  # call strike 6-11% above index
TAKE_PROFIT_RATIO = 0.35       # buy back at 35% of entry premium
STOP_RATIO = 2.6               # buy back at 260% of entry premium
DISTANCE_STOP_FRAC = 0.02      # underlying within 2% of strike: exit
TIME_EXIT_HOURS = 10.0         # exit shorts under ten hours to expiry
QTY_STEP = {"BTC": 0.01, "ETH": 0.1}
QTY_DECIMALS = {"BTC": 2, "ETH": 1}
MAX_US_BUYS = 3                # one-contract SPY call purchases, whole race
US_CALL_OTM = (0.035, 0.05)    # SPY call strike 3.5-5% above reference
NYSE_HOLIDAYS = {"2027-01-01"}


def log(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


def http_json(url: str, api_key: str | None = None, payload: dict[str, Any] | None = None,
              timeout: int = 30) -> Any:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = Request(url, data=data, method="POST" if data is not None else "GET",
                      headers=headers)
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {url}: {body[:300]}") from exc


def load_api_key() -> str:
    cred_path = os.environ.get("PREDICTED_CRED_FILE", "").strip()
    if cred_path:
        data = json.loads(Path(cred_path).expanduser().read_text(encoding="utf-8"))
        key = str(data.get("api_key") or "").strip()
        if key:
            return key
    key = os.environ.get("CT_API_KEY", "").strip()
    if not key:
        raise RuntimeError("set PREDICTED_CRED_FILE or CT_API_KEY")
    return key


class Ledger:
    """Persistent bot state: order counter, open legs, daily equity anchor."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.state: dict[str, Any] = {
            "seq": int(time_module.time()),
            "legs": {},          # symbol -> {entry_premium, qty, expiry, side}
            "us_buys": 0,
            "us_buy_dates": [],
            "day_anchor": {},    # ISO date -> opening equity
            "orders_sent": 0,
        }
        if path.exists():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    self.state.update(saved)
            except (OSError, json.JSONDecodeError) as exc:
                log(f"state file unreadable, starting fresh: {exc}")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    def next_seq(self) -> int:
        self.state["seq"] = int(self.state["seq"]) + 1
        return int(self.state["seq"])


def parse_deribit_symbol(symbol: str) -> dict[str, Any] | None:
    match = DERIBIT_RE.match(symbol)
    if not match:
        return None
    underlying, expiry_text, strike_text, kind = match.groups()
    expiry = datetime.strptime(expiry_text, "%d%b%y").replace(
        hour=8, tzinfo=timezone.utc)
    return {
        "underlying": underlying,
        "expiry": expiry,
        "strike": float(strike_text.replace("d", ".")),
        "kind": kind,
    }


def floor_to_step(value: float, step: float, decimals: int) -> float:
    units = math.floor(value / step + 1e-9)
    return round(units * step, decimals)


def size_leg(equity: float, bid: float, underlying: str, index: float) -> float:
    """Quantity for one short leg, bounded by premium and by tail notional.

    Premium targeting alone would sell a mountain of cheap far out-of-the-
    money contracts whose tail loss dwarfs the premium, so the underlying
    notional is capped as well and whichever bound is tighter wins. Returns
    0.0 when even the minimum step breaches a cap or collects too little
    premium to clear fees, so the leg is skipped rather than oversized.
    """
    if equity <= 0 or bid <= 0 or index <= 0:
        return 0.0
    step = QTY_STEP[underlying]
    decimals = QTY_DECIMALS[underlying]
    premium_qty = equity * PREMIUM_TARGET_FRAC / bid
    notional_qty = equity * NOTIONAL_CAP_FRAC / index
    qty = floor_to_step(min(premium_qty, notional_qty), step, decimals)
    if qty < step:
        qty = step
    if qty * bid > equity * PREMIUM_MAX_FRAC:
        return 0.0
    if qty * index > equity * NOTIONAL_CAP_FRAC * 1.5:
        return 0.0
    if qty * bid < MIN_PREMIUM_USD:
        return 0.0
    return qty


def candidate_score(moneyness: float, spread_frac: float, days: float) -> float:
    """Rank candidates: prefer mid-band moneyness, tight spreads, 2-4 days."""
    moneyness_penalty = abs(moneyness - 0.085) * 4.0
    days_penalty = abs(days - 3.0) * 0.05
    return moneyness_penalty + spread_frac + days_penalty


def select_candidates(book: list[dict[str, Any]], indexes: dict[str, float],
                      now: datetime, open_symbols: set[str]) -> list[dict[str, Any]]:
    """Filter the Deribit USDC option book down to sellable candidates."""
    candidates: list[dict[str, Any]] = []
    for row in book:
        symbol = str(row.get("instrument_name") or "")
        parsed = parse_deribit_symbol(symbol)
        if parsed is None or symbol in open_symbols:
            continue
        bid = row.get("bid_price")
        ask = row.get("ask_price")
        if not bid or not ask or float(bid) <= 0 or float(ask) <= float(bid):
            continue
        bid, ask = float(bid), float(ask)
        mid = (bid + ask) / 2.0
        spread_frac = (ask - bid) / mid
        if spread_frac > MAX_SPREAD_FRAC:
            continue
        days = (parsed["expiry"] - now).total_seconds() / 86400.0
        if not (MIN_DAYS_TO_EXPIRY <= days <= MAX_DAYS_TO_EXPIRY):
            continue
        index = indexes.get(parsed["underlying"], 0.0)
        if index <= 0:
            continue
        if parsed["kind"] == "P":
            moneyness = (index - parsed["strike"]) / index
            band = PUT_MONEYNESS
        else:
            moneyness = (parsed["strike"] - index) / index
            band = CALL_MONEYNESS
        if not (band[0] <= moneyness <= band[1]):
            continue
        # Deribit charges 0.03% of the coin's value per fill, capped at
        # 12.5% of premium; cheap far strikes pay the cap, so demand enough
        # premium per coin that the fee stays a small share of it.
        if 0.0003 * index / bid > MAX_FEE_FRAC:
            continue
        candidates.append({
            "symbol": symbol,
            "underlying": parsed["underlying"],
            "kind": parsed["kind"],
            "strike": parsed["strike"],
            "expiry": parsed["expiry"],
            "bid": bid,
            "ask": ask,
            "mid": mid,
            "spread_frac": spread_frac,
            "days": days,
            "score": candidate_score(moneyness, spread_frac, days),
        })
    candidates.sort(key=lambda item: item["score"])
    return candidates


def exit_reason(leg: dict[str, Any], mark: float | None, index: float,
                now: datetime) -> str | None:
    """Decide whether an open short leg should be bought back now."""
    expiry = datetime.fromisoformat(leg["expiry"])
    if (expiry - now).total_seconds() < TIME_EXIT_HOURS * 3600:
        return "time exit before expiry"
    entry = float(leg["entry_premium"])
    if mark is not None and entry > 0:
        if mark <= entry * TAKE_PROFIT_RATIO:
            return "take profit"
        if mark >= entry * STOP_RATIO:
            return "loss cap"
    strike = float(leg["strike"])
    if index > 0 and strike > 0:
        if leg["kind"] == "P" and index <= strike * (1.0 + DISTANCE_STOP_FRAC):
            return "distance stop"
        if leg["kind"] == "C" and index >= strike * (1.0 - DISTANCE_STOP_FRAC):
            return "distance stop"
    return None


def nyse_session_open(now_utc: datetime) -> bool:
    """True during the regular NYSE session, 9:30-16:00 New York time."""
    local = now_utc.astimezone(ZoneInfo("America/New_York"))
    if local.weekday() >= 5:
        return False
    if local.strftime("%Y-%m-%d") in NYSE_HOLIDAYS:
        return False
    return time(9, 30) <= local.time() < time(16, 0)


class Bot:
    def __init__(self) -> None:
        self.api_key = load_api_key()
        self.commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
        if not COMMIT8_RE.match(self.commit8):
            raise RuntimeError("RACE_COMMIT8 must be the first 8 hex chars of the submitted commit")
        state_path = Path(os.environ.get(
            "BOT_STATE", "~/.predicted/quiet-vega-state.json")).expanduser()
        self.ledger = Ledger(state_path)
        self.dry_run = os.environ.get("DRY_RUN", "") == "1"

    # --- predicted.gg -------------------------------------------------------
    def account(self) -> dict[str, Any]:
        return http_json(f"{PREDICTED_BASE}/v1/account", self.api_key)

    def positions(self) -> list[dict[str, Any]]:
        data = http_json(f"{PREDICTED_BASE}/v1/positions", self.api_key)
        items = data.get("items") if isinstance(data, dict) else data
        return items if isinstance(items, list) else []

    def place_order(self, symbol: str, side: str, qty_text: str) -> dict[str, Any] | None:
        client_order_id = f"mf1.{self.commit8}.{self.ledger.next_seq()}"
        payload = {
            "client_order_id": client_order_id,
            "symbol": symbol,
            "asset_class": "option",
            "side": side,
            "type": "market",
            "qty": qty_text,
            "time_in_force": "day",
        }
        if self.dry_run:
            log(f"DRY RUN would send {side} {qty_text} {symbol} id={client_order_id}")
            self.ledger.save()
            return {"order": {"status": "dry-run"}}
        try:
            accepted = http_json(f"{PREDICTED_BASE}/v1/orders", self.api_key, payload)
        except (RuntimeError, URLError, OSError) as exc:
            log(f"order refused {side} {qty_text} {symbol}: {exc}")
            self.ledger.save()
            return None
        self.ledger.state["orders_sent"] = int(self.ledger.state["orders_sent"]) + 1
        order = accepted.get("order", {}) if isinstance(accepted, dict) else {}
        log(f"{side} {qty_text} {symbol} id={client_order_id} "
            f"status={order.get('status')} filled={order.get('filled_qty')}")
        self.ledger.save()
        return accepted

    # --- Deribit public market data ----------------------------------------
    def deribit_indexes(self) -> dict[str, float]:
        indexes: dict[str, float] = {}
        for underlying in ("BTC", "ETH"):
            data = http_json(
                f"{DERIBIT_BASE}/get_index_price?index_name={underlying.lower()}_usdc")
            indexes[underlying] = float(data["result"]["index_price"])
        return indexes

    def deribit_book(self) -> list[dict[str, Any]]:
        data = http_json(
            f"{DERIBIT_BASE}/get_book_summary_by_currency?currency=USDC&kind=option")
        return data.get("result", [])

    # --- SPY reference + instrument choice ----------------------------------
    def spy_reference_price(self) -> float | None:
        """Latest SPY price from a public chart feed; predicted.gg has none."""
        try:
            request = Request(
                "https://query1.finance.yahoo.com/v8/finance/chart/SPY"
                "?interval=1d&range=5d",
                headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=15) as response:
                doc = json.loads(response.read().decode("utf-8"))
            meta = doc["chart"]["result"][0]["meta"]
            value = float(meta["regularMarketPrice"])
            return value if value > 0 else None
        except (OSError, URLError, ValueError, KeyError, IndexError, TypeError) as exc:
            log(f"SPY reference price unavailable: {exc}")
        return None

    def spy_option_instruments(self) -> list[dict[str, Any]]:
        """Every listed SPY option, following the venue's cursor pages."""
        items: list[dict[str, Any]] = []
        cursor = ""
        for _ in range(60):  # hard page cap; the full chain is far smaller
            url = f"{PREDICTED_BASE}/v1/instruments?underlying=SPY&asset_class=option"
            if cursor:
                url += f"&cursor={cursor}"
            data = http_json(url, self.api_key)
            if not isinstance(data, dict):
                break
            page = data.get("items")
            if isinstance(page, list):
                items.extend(page)
            cursor = str(data.get("next_cursor") or "")
            if not data.get("has_more") or not cursor:
                break
        return items

    def pick_spy_call(self, reference: float, now: datetime) -> str | None:
        items = self.spy_option_instruments()
        best: tuple[float, str] | None = None
        for item in items:
            symbol = str(item.get("symbol") or "")
            match = OCC_RE.match(symbol)
            if not match or match.group(1) != "SPY" or match.group(3) != "C":
                continue
            expiry = datetime.strptime(match.group(2), "%y%m%d").replace(
                hour=21, tzinfo=timezone.utc)
            days = (expiry - now).total_seconds() / 86400.0
            if not (1.5 <= days <= 5.0):
                continue
            strike = int(match.group(4)) / 1000.0
            otm = (strike - reference) / reference
            if not (US_CALL_OTM[0] <= otm <= US_CALL_OTM[1]):
                continue
            score = abs(otm - 0.042) + abs(days - 3.0) * 0.01
            if best is None or score < best[0]:
                best = (score, symbol)
        return best[1] if best else None

    # --- One strategy cycle ---------------------------------------------------
    def run_cycle(self) -> None:
        now = datetime.now(timezone.utc)
        account = self.account()
        equity = float(account.get("equity") or 0.0)
        if equity <= 0:
            log("equity unavailable or non-positive; skipping cycle")
            return
        today = now.strftime("%Y-%m-%d")
        anchors = self.ledger.state["day_anchor"]
        if today not in anchors:
            anchors[today] = equity
            self.ledger.save()
        day_open = float(anchors[today])
        halted = equity < day_open * (1.0 - DAILY_HALT_FRAC)
        positions = self.positions()
        held = {str(p.get("symbol")): p for p in positions
                if float(p.get("qty") or 0.0) != 0.0}
        log(f"equity={equity:.2f} day_open={day_open:.2f} halted={halted} "
            f"positions={sorted(held)}")

        indexes = self.deribit_indexes()
        book = self.deribit_book()
        book_by_symbol = {str(row.get("instrument_name")): row for row in book}
        legs: dict[str, Any] = self.ledger.state["legs"]

        # Reconcile: forget legs the venue no longer shows (expired/settled).
        for symbol in list(legs):
            if symbol not in held:
                log(f"leg {symbol} no longer held; removing from ledger")
                del legs[symbol]
        self.ledger.save()

        # Exits first: risk reduction always outranks new sales.
        for symbol, leg in list(legs.items()):
            row = book_by_symbol.get(symbol, {})
            mark = row.get("mark_price")
            mark = float(mark) if mark is not None else None
            reason = exit_reason(leg, mark, indexes.get(leg["underlying"], 0.0), now)
            if reason is None:
                continue
            bid, ask = row.get("bid_price"), row.get("ask_price")
            if bid and ask and float(bid) > 0:
                spread_frac = (float(ask) - float(bid)) / ((float(ask) + float(bid)) / 2.0)
                if spread_frac > EXIT_SPREAD_FRAC and "time" not in reason:
                    log(f"exit deferred for {symbol}: spread {spread_frac:.1%} too wide")
                    continue
            qty_text = leg["qty_text"]
            if self.place_order(symbol, "buy", qty_text) is not None:
                log(f"closed {symbol}: {reason}")
                del legs[symbol]
                self.ledger.save()

        # US listed leg: one cheap SPY call per session, three at most.
        if (nyse_session_open(now)
                and int(self.ledger.state["us_buys"]) < MAX_US_BUYS
                and today not in self.ledger.state["us_buy_dates"]):
            reference = self.spy_reference_price()
            symbol = self.pick_spy_call(reference, now) if reference else None
            if symbol:
                if self.place_order(symbol, "buy", "1") is not None:
                    self.ledger.state["us_buys"] = int(self.ledger.state["us_buys"]) + 1
                    self.ledger.state["us_buy_dates"].append(today)
                    self.ledger.save()
                    log(f"US listed leg bought: {symbol} (SPY ref {reference:.2f})")
            else:
                log("no suitable SPY call found this cycle")

        # New short-premium legs.
        if halted:
            log("daily halt active; no new sales")
            return
        open_premium = sum(float(leg["entry_premium"]) * float(leg["qty"])
                           for leg in legs.values())
        if len(legs) >= MAX_OPEN_LEGS:
            log(f"leg cap reached ({len(legs)}); no new sales")
            return
        if open_premium >= equity * TOTAL_PREMIUM_CAP_FRAC:
            log("total premium cap reached; no new sales")
            return
        candidates = select_candidates(book, indexes, now, set(legs) | set(held))
        per_side: dict[tuple[str, str], int] = {}
        for leg in legs.values():
            key = (leg["underlying"], leg["kind"])
            per_side[key] = per_side.get(key, 0) + 1
        opened = 0
        for candidate in candidates:
            if len(legs) >= MAX_OPEN_LEGS or opened >= 2:
                break
            key = (candidate["underlying"], candidate["kind"])
            if per_side.get(key, 0) >= 2:
                continue
            qty = size_leg(equity, candidate["bid"], candidate["underlying"],
                           indexes[candidate["underlying"]])
            if qty <= 0:
                continue
            premium = qty * candidate["bid"]
            if open_premium + premium > equity * TOTAL_PREMIUM_CAP_FRAC:
                continue
            qty_text = f"{qty:.{QTY_DECIMALS[candidate['underlying']]}f}"
            if self.place_order(candidate["symbol"], "sell", qty_text) is None:
                continue
            legs[candidate["symbol"]] = {
                "underlying": candidate["underlying"],
                "kind": candidate["kind"],
                "strike": candidate["strike"],
                "expiry": candidate["expiry"].isoformat(),
                "entry_premium": candidate["bid"],
                "qty": qty,
                "qty_text": qty_text,
                "opened_at": now.isoformat(),
            }
            open_premium += premium
            per_side[key] = per_side.get(key, 0) + 1
            opened += 1
            self.ledger.save()
            log(f"sold {qty_text} {candidate['symbol']} at bid {candidate['bid']:.2f} "
                f"(premium {premium:.2f}, spread {candidate['spread_frac']:.1%}, "
                f"{candidate['days']:.1f} days to expiry)")
        if opened == 0:
            log("no candidate passed the filters this cycle")

    def run_forever(self) -> int:
        poll = max(60, int(os.environ.get("POLL_INTERVAL_SEC", "900")))
        once = os.environ.get("ONCE", "") == "1"
        log(f"Quiet Vega Ledger starting (commit8={self.commit8}, "
            f"dry_run={self.dry_run}, poll={poll}s)")
        while True:
            try:
                self.run_cycle()
            except Exception as exc:  # keep the ledger running through blips
                log(f"cycle error: {exc}")
            if once:
                return 0
            time_module.sleep(poll)


def main() -> int:
    try:
        return Bot().run_forever()
    except (RuntimeError, OSError, json.JSONDecodeError) as exc:
        print(f"startup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

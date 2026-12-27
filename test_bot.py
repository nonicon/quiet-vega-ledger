"""Offline unit tests for Quiet Vega Ledger (no network, no credentials).

Run with: python3 -m unittest test_bot -v
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from bind import compute_bind_nonce
from bot import (
    exit_reason,
    floor_to_step,
    nyse_session_open,
    parse_deribit_symbol,
    select_candidates,
    size_leg,
)


class BindNonceTests(unittest.TestCase):
    def test_nonce_shape_and_determinism(self) -> None:
        nonce = compute_bind_nonce("predicted-options-all-week-01", "acct-1", "agt_abc")
        self.assertRegex(nonce, r"^mf1:[a-z2-7]{40}$")
        self.assertEqual(
            nonce,
            compute_bind_nonce("predicted-options-all-week-01", "acct-1", "agt_abc"),
        )

    def test_nonce_depends_on_agent(self) -> None:
        self.assertNotEqual(
            compute_bind_nonce("predicted-options-all-week-01", "acct-1", "agt_abc"),
            compute_bind_nonce("predicted-options-all-week-01", "acct-1", "agt_xyz"),
        )


class SizingTests(unittest.TestCase):
    def test_floor_to_step(self) -> None:
        self.assertEqual(floor_to_step(0.037, 0.01, 2), 0.03)
        self.assertEqual(floor_to_step(0.29, 0.1, 1), 0.2)

    def test_notional_cap_binds_before_premium_target(self) -> None:
        # Equity 100000, BTC index 50000, bid 300: the 5% notional cap
        # allows 0.10 BTC, far below the 0.83 the premium target alone
        # would sell. The tail bound must win.
        self.assertEqual(size_leg(100_000.0, 300.0, "BTC", 50_000.0), 0.1)

    def test_cheap_eth_leg_is_notional_capped(self) -> None:
        # Equity 100000, ETH index 1600, bid 4.20: premium targeting alone
        # would sell 59.5 ETH; the notional cap holds it to 3.1 ETH.
        self.assertEqual(size_leg(100_000.0, 4.20, "ETH", 1_600.0), 3.1)

    def test_tiny_premium_leg_is_skipped(self) -> None:
        # Equity 10000, ETH bid 4.20: capped quantity collects under the
        # 8 dollar premium floor, so the leg is skipped.
        self.assertEqual(size_leg(10_000.0, 4.20, "ETH", 1_600.0), 0.0)


class CandidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        self.indexes = {"BTC": 50_000.0, "ETH": 1_600.0}

    def row(self, name: str, bid: float, ask: float) -> dict:
        return {"instrument_name": name, "bid_price": bid, "ask_price": ask}

    def test_parse_deribit_symbol(self) -> None:
        parsed = parse_deribit_symbol("BTC_USDC-1JAN27-46000-P")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["underlying"], "BTC")
        self.assertEqual(parsed["strike"], 46_000.0)
        self.assertEqual(parsed["expiry"].hour, 8)
        self.assertIsNone(parse_deribit_symbol("SPY270115C00600000"))

    def test_filters_spread_moneyness_and_expiry(self) -> None:
        book = [
            self.row("BTC_USDC-1JAN27-46000-P", 300.0, 310.0),    # 8% OTM, tight: keep
            self.row("BTC_USDC-1JAN27-46000-C", 300.0, 360.0),    # wrong side moneyness
            self.row("BTC_USDC-1JAN27-44000-P", 100.0, 130.0),    # spread too wide
            self.row("BTC_USDC-29JAN27-46000-P", 900.0, 920.0),   # expiry too far
            self.row("ETH_USDC-1JAN27-1450-P", 18.0, 18.6),       # 9.4% OTM: keep
            self.row("BTC_USDC-1JAN27-54500-C", 210.0, 218.0),    # 9% OTM call: keep
        ]
        found = select_candidates(book, self.indexes, self.now, set())
        symbols = [item["symbol"] for item in found]
        self.assertEqual(
            sorted(symbols),
            ["BTC_USDC-1JAN27-46000-P", "BTC_USDC-1JAN27-54500-C",
             "ETH_USDC-1JAN27-1450-P"],
        )

    def test_open_symbols_are_excluded(self) -> None:
        book = [self.row("BTC_USDC-1JAN27-46000-P", 300.0, 310.0)]
        found = select_candidates(
            book, self.indexes, self.now, {"BTC_USDC-1JAN27-46000-P"})
        self.assertEqual(found, [])


class ExitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
        self.leg = {
            "underlying": "BTC",
            "kind": "P",
            "strike": 46_000.0,
            "expiry": (self.now + timedelta(days=3)).isoformat(),
            "entry_premium": 300.0,
        }

    def test_take_profit(self) -> None:
        self.assertEqual(exit_reason(self.leg, 90.0, 50_000.0, self.now), "take profit")

    def test_loss_cap(self) -> None:
        self.assertEqual(exit_reason(self.leg, 800.0, 50_000.0, self.now), "loss cap")

    def test_distance_stop(self) -> None:
        self.assertEqual(
            exit_reason(self.leg, 400.0, 46_500.0, self.now), "distance stop")

    def test_time_exit(self) -> None:
        leg = dict(self.leg, expiry=(self.now + timedelta(hours=5)).isoformat())
        self.assertIn("time", exit_reason(leg, 300.0, 50_000.0, self.now))

    def test_hold_when_quiet(self) -> None:
        self.assertIsNone(exit_reason(self.leg, 220.0, 50_500.0, self.now))


class SessionTests(unittest.TestCase):
    def test_monday_session_open(self) -> None:
        # Monday 28 Dec 2026, 15:00 UTC = 10:00 New York.
        self.assertTrue(nyse_session_open(
            datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)))

    def test_new_years_day_closed(self) -> None:
        # Friday 1 Jan 2027 is an NYSE holiday.
        self.assertFalse(nyse_session_open(
            datetime(2027, 1, 1, 15, 0, tzinfo=timezone.utc)))

    def test_weekend_closed(self) -> None:
        self.assertFalse(nyse_session_open(
            datetime(2027, 1, 2, 15, 0, tzinfo=timezone.utc)))


if __name__ == "__main__":
    unittest.main()

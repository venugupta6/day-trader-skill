import datetime
import json
import os
import tempfile
import unittest

from _load import ROOT, load

market = load("", "trader_market")


class MarketProfile(unittest.TestCase):
    def test_defaults_are_nse_inr_and_paper_only(self):
        config = market.validate_config({})
        self.assertEqual(config["market"], "NSE")
        self.assertEqual(config["currency"], "INR")
        self.assertEqual(config["timezone"], "Asia/Kolkata")
        self.assertEqual(config["initial_paper_capital"], 1000)
        self.assertIs(config["paper_trading_enabled"], True)
        for key in ("live_trading_enabled", "margin_enabled", "short_selling_enabled", "fno_enabled"):
            self.assertIs(config[key], False)

    def test_example_config_matches_validated_defaults(self):
        path = os.path.join(ROOT, "trader-market.example.json")
        self.assertEqual(market.load_config(path), market.validate_config({}))

    def test_invalid_or_dangerous_config_is_rejected(self):
        cases = [
            {"paper_trading_enabled": False},
            {"live_trading_enabled": True},
            {"margin_enabled": True},
            {"short_selling_enabled": True},
            {"fno_enabled": True},
            {"market": "NYSE"},
            {"currency": "USD"},
            {"timezone": "America/New_York"},
            {"regular_session": {"open": "09:30", "close": "16:00"}},
            {"initial_paper_capital": 0},
            {"initial_paper_capital": True},
            {"paper_trading_enabled": False},
            {"live_trading_enabled": True},
            {"margin_enabled": True},
            {"short_selling_enabled": True},
            {"fno_enabled": True},
        ]
        for config in cases:
            with self.subTest(config=config):
                with self.assertRaises(market.MarketConfigError):
                    market.validate_config(config)

    def test_paper_capital_and_prohibited_modes_are_fixed(self):
        self.assertEqual(market.validate_paper_config({})["budget"], 1000)
        for config in (
            {"initial_paper_capital": 1001},
            {"budget": 1001},
            {"market": "NYSE"},
            {"timezone": "America/New_York"},
            {"regular_session": {"open": "09:30", "close": "16:00"}},
            {"paper": False},
            {"live_trading_enabled": True},
            {"allow_margin": True},
            {"allow_short": True},
            {"allow_options": True},
            {"allow_futures": True},
            {"allow_derivatives": True},
            {"broker": "alpaca"},
            {"max_order_usd": 4000},
            {"unexpected_setting": True},
        ):
            with self.subTest(config=config):
                with self.assertRaises(market.MarketConfigError):
                    market.validate_paper_config(config)

    def test_portfolio_requires_central_inr_capital_metadata(self):
        portfolio = market.new_paper_portfolio()
        self.assertEqual(portfolio["cash"], 1000)
        self.assertIs(market.validate_paper_portfolio(portfolio), portfolio)
        for invalid in (
            dict(portfolio, currency="USD"),
            dict(portfolio, initial_capital=5000),
            dict(portfolio, cash=-1),
        ):
            with self.subTest(portfolio=invalid):
                with self.assertRaises(market.MarketConfigError):
                    market.validate_paper_portfolio(invalid)

    def test_portfolio_cash_and_holdings_must_reconcile_to_simulated_transactions(self):
        baseline = market.new_paper_portfolio()
        inconsistent_cash = dict(baseline, cash=5000)
        with self.assertRaises(market.MarketConfigError):
            market.validate_paper_portfolio(inconsistent_cash)

        bought = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000, "cash": 800,
            "transactions": [{"transaction_id": "a" * 32, "date": "2026-10-19", "symbol": "NSECO", "side": "buy",
                              "qty": 2, "price": 100}],
            "positions": [{"ticker": "NSECO", "shares": 2, "lots": [
                {"date": "2026-10-19", "shares": 2, "cost": 200},
            ]}],
        }
        self.assertIs(market.validate_paper_portfolio(bought), bought)

        wrong_cash = dict(bought, cash=900)
        wrong_holdings = dict(bought, positions=[])
        for invalid in (wrong_cash, wrong_holdings):
            with self.subTest(portfolio=invalid), self.assertRaises(market.MarketConfigError):
                market.validate_paper_portfolio(invalid)

        state = {"orders": [{
            "status": "simulated_filled", "date": "2026-10-19", "symbol": "NSECO",
            "side": "buy", "filled_qty": 2, "filled_price": 100,
            "transaction_id": "a" * 32,
            "execution_mode": "paper_simulation", "market": "NSE", "currency": "INR",
        }]}
        self.assertIs(market.validate_paper_portfolio(bought, state), bought)
        with self.assertRaises(market.MarketConfigError):
            market.validate_paper_portfolio(bought, {"orders": []})

    def test_portfolio_rejects_malformed_simulated_transactions(self):
        for quantity in (0, -1, 1.5, float("nan"), float("inf"), True):
            portfolio = {
                "market": "NSE", "currency": "INR", "initial_capital": 1000,
                "cash": 1000, "positions": [],
                "transactions": [{"transaction_id": "b" * 32, "date": "2026-10-19", "symbol": "NSECO", "side": "buy",
                                  "qty": quantity, "price": 10}],
            }
            with self.subTest(quantity=quantity), self.assertRaises(market.MarketConfigError):
                market.validate_paper_portfolio(portfolio)

    def test_portfolio_transaction_identifiers_must_be_unique(self):
        baseline = market.new_paper_portfolio()
        transaction = {"transaction_id": "a" * 32, "date": "2026-10-19",
                       "symbol": "NSECO", "side": "buy", "qty": 1, "price": 10}
        valid = dict(baseline, cash=990, transactions=[transaction], positions=[
            {"ticker": "NSECO", "shares": 1,
             "lots": [{"date": "2026-10-19", "shares": 1, "cost": 10}]},
        ])
        self.assertIs(market.validate_paper_portfolio(valid), valid)
        missing_id = dict(valid, transactions=[{k: v for k, v in transaction.items()
                                                  if k != "transaction_id"}])
        duplicate_id = dict(valid, transactions=[transaction, dict(transaction)])
        for invalid in (missing_id, duplicate_id):
            with self.subTest(portfolio=invalid), self.assertRaises(market.MarketConfigError):
                market.validate_paper_portfolio(invalid)

    def test_price_documents_require_explicit_nse_inr_identity(self):
        prices = {"market": "NSE", "currency": "INR", "prices": {"NSECO": 80}}
        self.assertIs(market.validate_price_document(prices), prices)
        for invalid in (
            {"prices": {"NSECO": 80}},
            dict(prices, currency="USD"),
            dict(prices, market="NYSE"),
        ):
            with self.subTest(prices=invalid):
                with self.assertRaises(market.MarketConfigError):
                    market.validate_price_document(invalid)

    def test_price_documents_reject_nonpositive_and_nonfinite_quotes(self):
        for price in (0, -1, True, float("nan"), float("inf"), float("-inf"), "not-a-price"):
            document = {"market": "NSE", "currency": "INR", "prices": {"NSECO": price}}
            with self.subTest(price=price), self.assertRaises(market.MarketConfigError):
                market.validate_price_document(document)

    def test_config_file_errors_are_explicit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "config.json")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{")
            with self.assertRaises(market.MarketConfigError):
                market.load_config(path)


class MarketClock(unittest.TestCase):
    MONDAY = datetime.date(2026, 12, 21)

    def test_ist_conversion_has_fixed_offset_without_dst(self):
        winter = datetime.datetime(2026, 1, 15, 3, 45, tzinfo=datetime.timezone.utc)
        summer = datetime.datetime(2026, 7, 15, 3, 45, tzinfo=datetime.timezone.utc)
        self.assertEqual(market.to_ist(winter).strftime("%H:%M %z"), "09:15 +0530")
        self.assertEqual(market.to_ist(summer).strftime("%H:%M %z"), "09:15 +0530")
        self.assertEqual(market.to_ist(datetime.datetime(2026, 1, 15, 9, 15)).hour, 14)

    def test_explicit_and_offset_free_times_parse_in_ist(self):
        self.assertEqual(
            market.parse_market_datetime("2026-12-21T09:15").utcoffset(),
            datetime.timedelta(hours=5, minutes=30),
        )
        self.assertEqual(
            market.parse_market_datetime("2026-12-21T03:45:00Z").strftime("%H:%M"),
            "09:15",
        )
        clock = market.parse_market_datetime(
            "15:30", now=datetime.datetime(2026, 12, 21, 12, 0, tzinfo=market.IST)
        )
        self.assertEqual(clock.isoformat(), "2026-12-21T15:30:00+05:30")
        with self.assertRaises(ValueError):
            market.parse_market_datetime("not a time")

    def test_session_boundaries_are_open_inclusive_close_exclusive(self):
        at_open = datetime.datetime(2026, 12, 21, 9, 15, tzinfo=market.IST)
        at_close = datetime.datetime(2026, 12, 21, 15, 30, tzinfo=market.IST)
        self.assertFalse(market.is_in_session(at_open - datetime.timedelta(microseconds=1)))
        self.assertTrue(market.is_in_session(at_open))
        self.assertTrue(market.is_in_session(at_close - datetime.timedelta(microseconds=1)))
        self.assertFalse(market.is_in_session(at_close))

    def test_session_status_identifies_weekend_and_clock_boundaries(self):
        def instant(hour, minute, day=None):
            return datetime.datetime.combine(day or self.MONDAY, datetime.time(hour, minute), market.IST)

        self.assertEqual(market.session_status(instant(9, 14))["reason"], "before the open")
        self.assertTrue(market.session_status(instant(9, 15))["open"])
        self.assertEqual(market.session_status(instant(15, 30))["reason"], "after the close")
        sunday = self.MONDAY + datetime.timedelta(days=6)
        status = market.session_status(instant(10, 0, sunday))
        self.assertFalse(status["open"])
        self.assertEqual(status["reason"], "weekend")
        self.assertFalse(status["holiday_calendar_available"])


if __name__ == "__main__":
    unittest.main()

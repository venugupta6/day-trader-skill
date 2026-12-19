import hashlib
import unittest

from _load import load

check = load("trader-risk", "check")
market = load("", "trader_market")
NOW = check.parse_now("2026-10-19 10:15")
TODAY = "2026-10-19"


def equity_order(**overrides):
    order = {
        "market": "NSE",
        "symbol": "NSECO",
        "asset_class": "equity",
        "currency": "INR",
        "side": "buy",
        "qty": "8",
        "type": "market",
        "time_in_force": "day",
        "order_class": "bracket",
        "take_profit_price": "85.86",
        "stop_loss_price": "74.14",
        "plan": {"entry": 80, "stop": 74.14, "target": 85.86},
    }
    order.update(overrides)
    return order


def simulated_record(symbol, date=TODAY, side="buy", kind="entry", max_loss=1,
                     status="simulated_filled"):
    return {"status": status, "date": date, "symbol": symbol, "side": side,
            "kind": kind, "max_loss": max_loss, "filled_qty": 1, "filled_price": 1,
            "transaction_id": _transaction_id(date, symbol, side),
            "execution_mode": "paper_simulation", "market": "NSE", "currency": "INR"}


def _transaction_id(date, symbol, side, sequence=0):
    payload = "%s|%s|%s|%s" % (date, symbol, side, sequence)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _transaction(date, symbol, side, qty, price, sequence=0):
    return {"transaction_id": _transaction_id(date, symbol, side, sequence),
            "date": date, "symbol": symbol, "side": side, "qty": qty, "price": price}


def custom_order(symbol, qty="1", entry=80, stop=77.5, target=85):
    return equity_order(
        symbol=symbol, qty=str(qty), stop_loss_price=stop, take_profit_price=target,
        plan={"entry": entry, "stop": stop, "target": target},
    )


class PaperRisk(unittest.TestCase):
    def test_untagged_or_non_inr_quote_files_are_rejected(self):
        for prices in (
            {"prices": {"NSECO": 80}},
            {"market": "NSE", "currency": "USD", "prices": {"NSECO": 80}},
            {"market": "NSE", "currency": "INR", "NSECO": 80},
        ):
            with self.subTest(prices=prices), self.assertRaises(check.RiskError):
                check.load_prices(prices)

    def test_invalid_nonfinite_and_nonpositive_quotes_are_rejected(self):
        for price in (0, -1, True, float("nan"), float("inf"), float("-inf"), "not-a-price"):
            document = {"market": "NSE", "currency": "INR", "prices": {"NSECO": price}}
            with self.subTest(price=price), self.assertRaises(check.RiskError):
                check.load_prices(document)

    def test_fresh_stale_future_missing_and_undated_prices(self):
        stamp = lambda value: check.parse_utc(value)
        scenarios = (
            ("fresh", 82, stamp("2026-10-19T04:40:00Z"), 82, True),
            ("stale", 82, stamp("2026-10-19T04:29:00Z"), 80, False),
            ("future", 82, stamp("2026-10-19T05:05:00Z"), 80, False),
            ("undated", 82, None, 80, False),
            ("missing", None, None, 80, False),
        )
        for name, quote, timestamp, expected_entry, fresh in scenarios:
            with self.subTest(name=name):
                prices = {"NSECO": quote} if quote is not None else {}
                times = {"NSECO": timestamp} if quote is not None else {}
                result = check.check([custom_order("NSECO")], {}, prices=prices,
                                     now=NOW, price_times=times)
                order = result["results"][0]
                self.assertEqual(order["entry_ref"], expected_entry)
                self.assertEqual(order["entry_ref_from"] == "price", fresh)
                self.assertEqual(order["risk_per_share"], expected_entry - 77.5)

    def test_limit_order_risk_uses_the_limit_price(self):
        order = custom_order("NSECO")
        order.update({"type": "limit", "limit_price": 79})
        result = check.check([order], {}, prices={"NSECO": 84}, now=NOW)
        risk = result["results"][0]
        self.assertEqual(risk["entry_ref"], 79)
        self.assertEqual(risk["entry_ref_from"], "limit")
        self.assertEqual(risk["risk_per_share"], 1.5)

    def test_max_order_and_minimum_order_limits_are_independent(self):
        over_max = custom_order("NSECO", qty="51")
        max_result = check.check([over_max], {"max_order_inr": 4000}, prices={"NSECO": 80},
                                 now=NOW)
        self.assertEqual(max_result["results"][0]["verdict"], "BLOCK")
        self.assertIn("max order", " ".join(max_result["results"][0]["reasons"]))

        under_min = custom_order("NSECO", qty="1", entry=4, stop=3, target=5)
        min_result = check.check([under_min], {"min_order_inr": 100}, prices={"NSECO": 4},
                                 now=NOW)
        self.assertEqual(min_result["results"][0]["verdict"], "BLOCK")
        self.assertIn("minimum order", " ".join(min_result["results"][0]["reasons"]))

    def test_invalid_proposal_quantities_are_blocked_without_numeric_exceptions(self):
        for quantity in ("nan", "inf", "-inf", "0", "-1", "1.5", True):
            with self.subTest(quantity=quantity):
                order = custom_order("NSECO", qty=quantity)
                order.update({"order_class": None, "stop_loss_price": None,
                              "take_profit_price": None})
                result = check.check([order], {}, prices={"NSECO": 80}, now=NOW)
                self.assertEqual(result["results"][0]["verdict"], "BLOCK")
                self.assertIn("qty", " ".join(result["results"][0]["reasons"]))

    def test_valid_trade_uses_inr_profile_and_fixed_capital(self):
        result = check.check([equity_order()], {}, prices={"NSECO": 80}, now=NOW)
        order = result["results"][0]
        self.assertEqual(order["verdict"], "PASS")
        self.assertEqual((order["value_inr"], order["max_loss"]), (640, 46.88))
        self.assertEqual(result["execution_mode"], "paper_simulation")
        self.assertEqual(result["currency"], "INR")
        self.assertEqual(result["initial_paper_capital"], 1000)
        self.assertEqual(result["cash_after"], 360)
        self.assertTrue(any("holiday calendar unavailable" in w for w in result["warnings"]))

    def test_cash_and_loss_limits_block_oversized_proposal(self):
        order = equity_order(qty="12")
        result = check.check([order], {}, prices={"NSECO": 80}, now=NOW)
        reasons = " ".join(result["results"][0]["reasons"])
        self.assertEqual(result["results"][0]["verdict"], "BLOCK")
        self.assertIn("cash:", reasons)
        self.assertIn("position:", reasons)
        self.assertIn("loss:", reasons)

    def test_currency_and_asset_class_must_be_nse_equity_inr(self):
        for order, reason in (
            (equity_order(market="NYSE"), "market:"),
            (equity_order(currency="USD"), "currency:"),
            (equity_order(asset_class="option"), "asset:"),
            (equity_order(asset_class="future"), "asset:"),
            (equity_order(symbol="NSECO26OCTFUT"), "asset:"),
        ):
            with self.subTest(order=order):
                result = check.check([order], {}, prices={"NSECO": 80}, now=NOW)
                self.assertEqual(result["results"][0]["verdict"], "BLOCK")
                self.assertIn(reason, " ".join(result["results"][0]["reasons"]))

    def test_unsafe_configuration_is_rejected(self):
        for override in (
            {"initial_paper_capital": 5000},
            {"budget": 5000},
            {"currency": "USD"},
            {"market": "NYSE"},
            {"timezone": "America/New_York"},
            {"live_trading_enabled": True},
            {"margin_enabled": True},
            {"allow_short": True},
            {"allow_options": True},
            {"allow_futures": True},
            {"broker": "alpaca"},
            {"max_order_usd": 4000},
        ):
            with self.subTest(override=override), self.assertRaises(check.RiskError):
                check.check([equity_order()], override, now=NOW)

    def test_missing_portfolio_uses_central_capital(self):
        result = check.check([equity_order()], {}, prices={"NSECO": 80}, now=NOW)
        self.assertEqual(result["cash_after"], 360)
        self.assertEqual(result["initial_paper_capital"], market.INITIAL_PAPER_CAPITAL)

    def test_portfolio_with_increased_capital_is_rejected(self):
        portfolio = {"currency": "INR", "initial_capital": 5000, "cash": 5000, "positions": []}
        with self.assertRaises(check.RiskError):
            check.check([equity_order()], {}, portfolio=portfolio, now=NOW)

    def test_usd_style_orders_and_unsigned_modes_cannot_pass(self):
        order = equity_order()
        del order["currency"]
        result = check.check([order], {}, now=NOW)
        self.assertEqual(result["results"][0]["verdict"], "BLOCK")
        self.assertIn("currency:", " ".join(result["results"][0]["reasons"]))
        order = equity_order()
        del order["qty"]
        order["notional"] = "100"
        result = check.check([order], {}, now=NOW)
        self.assertIn("notional_inr", " ".join(result["results"][0]["reasons"]))

    def test_short_sale_and_derivatives_are_blocked(self):
        short = equity_order(side="sell", order_class=None, stop_loss_price=None, take_profit_price=None)
        result = check.check([short], {}, now=NOW)
        self.assertEqual(result["results"][0]["verdict"], "BLOCK")
        self.assertIn("short:", " ".join(result["results"][0]["reasons"]))

    def test_exit_can_pass_after_entry_window_if_shares_are_held(self):
        portfolio = {
            "market": "NSE",
            "currency": "INR",
            "initial_capital": 1000,
            "cash": 360,
            "transactions": [_transaction(TODAY, "NSECO", "buy", 8, 80)],
            "positions": [{"ticker": "NSECO", "shares": 8, "lots": [
                {"date": TODAY, "shares": 8, "cost": 640},
            ]}],
        }
        sell = equity_order(side="sell", qty="8", order_class=None,
                            stop_loss_price=None, take_profit_price=None, plan={})
        late = check.parse_now("2026-10-19 15:30")
        result = check.check([sell], {}, portfolio=portfolio, prices={"NSECO": 80}, now=late)
        self.assertEqual(result["results"][0]["verdict"], "PASS")
        self.assertEqual(result["results"][0]["kind"], "exit")

    def test_shared_session_boundary_and_ist_cutoff(self):
        order = equity_order()
        before_open = check.check([order], {}, prices={"NSECO": 80},
                                  now=check.parse_now("2026-10-19 09:14"))
        at_cutoff = check.check([order], {}, prices={"NSECO": 80},
                                now=check.parse_now("2026-10-19 09:45"))
        after_close = check.check([order], {}, prices={"NSECO": 80},
                                  now=check.parse_now("2026-10-19 15:30"))
        self.assertEqual(before_open["results"][0]["verdict"], "BLOCK")
        self.assertEqual(at_cutoff["results"][0]["verdict"], "PASS")
        self.assertEqual(after_close["results"][0]["verdict"], "BLOCK")

    def test_only_simulated_fills_count_for_daily_duplicate_limit(self):
        state = {"orders": [{
            "status": "simulated_filled", "date": TODAY, "symbol": "NSECO", "side": "buy",
            "kind": "entry", "max_loss": 46.88, "filled_qty": 8, "filled_price": 80,
            "transaction_id": _transaction_id(TODAY, "NSECO", "buy"),
            "execution_mode": "paper_simulation", "market": "NSE", "currency": "INR",
        }]}
        portfolio = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000, "cash": 360,
            "transactions": [_transaction(TODAY, "NSECO", "buy", 8, 80)],
            "positions": [{"ticker": "NSECO", "shares": 8, "lots": [
                {"date": TODAY, "shares": 8, "cost": 640},
            ]}],
        }
        result = check.check([equity_order()], {}, portfolio=portfolio, state=state,
                             prices={"NSECO": 80}, now=NOW)
        self.assertEqual(result["today"]["simulated_orders"], 1)
        self.assertEqual(result["today"]["loss_at_risk_inr"], 46.88)
        self.assertIn("already simulated today", " ".join(result["results"][0]["reasons"]))

    def test_cumulative_daily_loss_and_daily_entries_orders_are_enforced(self):
        state = {"orders": [simulated_record("OTHER", max_loss=148)]}
        portfolio = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000, "cash": 999,
            "transactions": [_transaction(TODAY, "OTHER", "buy", 1, 1)],
            "positions": [{"ticker": "OTHER", "shares": 1, "lots": [
                {"date": TODAY, "shares": 1, "cost": 1},
            ]}],
        }
        loss = check.check([custom_order("NSECO")], {"max_daily_loss_inr": 150},
                           portfolio=portfolio, state=state, prices={"NSECO": 80}, now=NOW)
        self.assertEqual(loss["results"][0]["verdict"], "BLOCK")
        self.assertIn("daily loss:", " ".join(loss["results"][0]["reasons"]))

        entries = {"orders": [simulated_record("OTHER")]}
        trade_cap = check.check([custom_order("NSECO")], {"max_trades_per_day": 1},
                                portfolio=portfolio, state=entries, prices={"NSECO": 80}, now=NOW)
        order_cap = check.check([custom_order("NSECO")], {"max_orders_per_day": 1},
                                portfolio=portfolio, state=entries, prices={"NSECO": 80}, now=NOW)
        self.assertIn("trades:", " ".join(trade_cap["results"][0]["reasons"]))
        self.assertIn("daily limit:", " ".join(order_cap["results"][0]["reasons"]))

    def test_batch_entries_cannot_cross_daily_loss_trade_or_order_caps(self):
        orders = [custom_order("FIRST"), custom_order("SECOND")]
        loss = check.check(orders, {"max_daily_loss_inr": 3},
                           prices={"FIRST": 80, "SECOND": 80}, now=NOW)
        trades = check.check(orders, {"max_trades_per_day": 1},
                             prices={"FIRST": 80, "SECOND": 80}, now=NOW)
        daily_orders = check.check(orders, {"max_orders_per_day": 1},
                                   prices={"FIRST": 80, "SECOND": 80}, now=NOW)
        for result, phrase in ((loss, "daily loss:"), (trades, "trades:"),
                               (daily_orders, "daily limit:")):
            with self.subTest(phrase=phrase):
                self.assertEqual([r["verdict"] for r in result["results"]], ["PASS", "BLOCK"])
                self.assertIn(phrase, " ".join(result["results"][1]["reasons"]))

    def test_day_rollover_excludes_prior_day_fills(self):
        state = {"orders": [simulated_record("OLD", date="2026-10-16", max_loss=150)]}
        portfolio = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000, "cash": 999,
            "transactions": [_transaction("2026-10-16", "OLD", "buy", 1, 1)],
            "positions": [{"ticker": "OLD", "shares": 1, "lots": [
                {"date": "2026-10-16", "shares": 1, "cost": 1},
            ]}],
        }
        result = check.check([custom_order("NSECO")],
                             {"max_daily_loss_inr": 3, "max_trades_per_day": 1,
                              "max_orders_per_day": 1},
                             portfolio=portfolio, state=state, prices={"NSECO": 80}, now=NOW)
        self.assertEqual(result["results"][0]["verdict"], "PASS")
        self.assertEqual(result["today"]["simulated_orders"], 0)
        self.assertEqual(result["today"]["entries_simulated"], 0)
        self.assertEqual(result["today"]["loss_at_risk_inr"], 0)

    def test_declined_proposals_and_exits_do_not_count_as_new_entries(self):
        state = {"orders": [
            simulated_record("EXITED", date="2026-10-16"),
            simulated_record("DECLINED", status="declined"),
            simulated_record("EXITED", side="sell", kind="exit"),
        ]}
        portfolio = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000, "cash": 1000,
            "transactions": [
                _transaction("2026-10-16", "EXITED", "buy", 1, 1),
                _transaction(TODAY, "EXITED", "sell", 1, 1),
            ],
            "positions": [],
        }
        result = check.check([custom_order("NSECO")], {"max_trades_per_day": 1},
                             portfolio=portfolio,
                             state=state, prices={"NSECO": 80}, now=NOW)
        self.assertEqual(result["results"][0]["verdict"], "PASS")
        self.assertEqual(result["today"]["simulated_orders"], 1)
        self.assertEqual(result["today"]["entries_simulated"], 0)

    def test_sequential_exit_releases_cash_for_a_later_entry(self):
        portfolio = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000,
            "cash": 50,
            "transactions": [_transaction(TODAY, "OLD", "buy", 5, 190)],
            "positions": [{"ticker": "OLD", "shares": 5, "lots": [
                {"date": TODAY, "shares": 5, "cost": 950},
            ]}],
        }
        exit_order = equity_order(
            symbol="OLD", side="sell", qty="5", order_class=None,
            stop_loss_price=None, take_profit_price=None, plan={},
        )
        buy_order = custom_order("NEW", qty="8")
        result = check.check([exit_order, buy_order], {}, portfolio=portfolio,
                             prices={"OLD": 200, "NEW": 80}, now=NOW)
        self.assertEqual([r["verdict"] for r in result["results"]], ["PASS", "PASS"])
        self.assertEqual([r["kind"] for r in result["results"]], ["exit", "entry"])
        self.assertEqual(result["cash_after"], 410)

    def test_only_simulated_holdings_allow_partial_exits_and_prevent_shorts(self):
        portfolio = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000,
            "cash": 670,
            "transactions": [
                _transaction(TODAY, "NSECO", "buy", 2, 60, 0),
                _transaction(TODAY, "NSECO", "buy", 3, 70, 1),
            ],
            "positions": [{"ticker": "NSECO", "shares": 5, "lots": [
                {"date": TODAY, "shares": 2, "cost": 120},
                {"date": TODAY, "shares": 3, "cost": 210},
            ]}],
        }
        def exit_order(qty):
            return equity_order(symbol="NSECO", side="sell", qty=str(qty), order_class=None,
                                stop_loss_price=None, take_profit_price=None, plan={})
        result = check.check([exit_order(2), exit_order(2), exit_order(2)], {},
                             portfolio=portfolio, prices={"NSECO": 80}, now=NOW)
        self.assertEqual([r["kind"] for r in result["results"]], ["exit", "exit", "entry"])
        self.assertEqual([r["verdict"] for r in result["results"]], ["PASS", "PASS", "BLOCK"])
        self.assertEqual(result["cash_after"], 990)
        self.assertIn("short:", " ".join(result["results"][2]["reasons"]))


if __name__ == "__main__":
    unittest.main()

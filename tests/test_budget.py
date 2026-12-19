import json
import os
import tempfile
import unittest

from _load import ROOT, load

size = load("trader-budget", "size")
market = load("", "trader_market")
CFG_PATH = os.path.join(ROOT, "trader-budget", "config.example.json")


def plan():
    return {"market": "NSE", "currency": "INR", "symbol": "NSECO", "side": "buy",
            "date": "2026-10-19", "entry": 80, "stop": 74.14, "target": 85.86}


def config():
    with open(CFG_PATH, encoding="utf-8") as fh:
        return json.load(fh)


class PaperSizing(unittest.TestCase):
    def test_plan_is_sized_to_fixed_inr_capital_and_emits_inr_equity_order(self):
        result = size.size_trade(plan(), config(), today="2026-10-19")
        self.assertEqual(result["budget"], 1000)
        self.assertEqual(result["currency"], "INR")
        self.assertEqual((result["qty"], result["cost"], result["max_loss"]), (8, 640, 46.88))
        order = size.bracket_order(result)
        self.assertEqual(order["asset_class"], "equity")
        self.assertEqual(order["currency"], "INR")
        self.assertEqual(order["qty"], "8")
        self.assertEqual(order["stop_loss_price"], "74.14")
        self.assertEqual(order["take_profit_price"], "85.86")
        self.assertNotIn("take_profit_limit_price", order)

    def test_sizing_respects_cash_and_never_uses_an_increased_budget(self):
        result = size.size_trade(plan(), config(), cash=500, today="2026-10-19")
        self.assertEqual(result["qty"], 5)
        self.assertEqual(result["budget"], market.INITIAL_PAPER_CAPITAL)
        with self.assertRaises(size.SizeError):
            size.size_trade(plan(), config(), budget=1001, today="2026-10-19")
        with self.assertRaises(size.SizeError):
            size.size([], config(), budget=1001)

    def test_high_price_and_stop_risk_are_preserved(self):
        result = size.size_trade(plan(), config(), price=82, today="2026-10-19")
        self.assertEqual(result["entry"], 82)
        self.assertEqual(result["qty"], 6)
        self.assertEqual(result["max_loss"], 47.16)
        self.assertEqual(result["reward_risk"], 0.49)
        self.assertIsNotNone(result["refusal"])

    def test_lower_quote_does_not_reduce_the_sizing_reference(self):
        result = size.size_trade(plan(), config(), price=78, today="2026-10-19")
        self.assertEqual(result["entry"], 80)
        self.assertEqual(result["entry_from"], "plan")
        self.assertEqual(result["risk_per_share"], 5.86)

    def test_each_sizing_limit_can_bind_independently(self):
        cases = (
            (dict(config(), max_loss_per_trade_inr=20, max_position_pct=100,
                  max_order_inr=1000, cash_buffer_pct=0), None, 3, "max loss"),
            (dict(config(), max_loss_per_trade_inr=1000, max_position_pct=20,
                  max_order_inr=1000, cash_buffer_pct=0), None, 2, "position cap"),
            (dict(config(), max_loss_per_trade_inr=1000, max_position_pct=100,
                  max_order_inr=200, cash_buffer_pct=0), None, 2, "max order"),
            (dict(config(), max_loss_per_trade_inr=1000, max_position_pct=100,
                  max_order_inr=1000, cash_buffer_pct=0), 240, 3, "cash"),
        )
        for cfg, cash, qty, bound in cases:
            with self.subTest(bound=bound):
                result = size.size_trade(plan(), cfg, cash=cash, today="2026-10-19")
                self.assertEqual((result["qty"], result["bound_by"]), (qty, bound))

    def test_limit_order_uses_limit_price_instead_of_higher_quote(self):
        result = size.size_trade(plan(), config(), limit=78, price=82, today="2026-10-19")
        order = size.bracket_order(result)
        self.assertEqual((result["entry"], result["entry_from"]), (78, "limit"))
        self.assertEqual(result["risk_per_share"], 3.86)
        self.assertEqual(order["limit_price"], "78.00")

    def test_zero_share_and_below_minimum_refusals_do_not_write_orders(self):
        with tempfile.TemporaryDirectory() as folder:
            cases = (
                (dict(config(), max_loss_per_trade_inr=5), plan()),
                (dict(config(), max_loss_per_trade_inr=1, min_order_inr=5),
                 dict(plan(), symbol="NSECO", entry=4, stop=3, target=5)),
            )
            for index, (cfg, trade) in enumerate(cases):
                with self.subTest(index=index):
                    plan_path = os.path.join(folder, "plan-%d.json" % index)
                    config_path = os.path.join(folder, "config-%d.json" % index)
                    out_path = os.path.join(folder, "orders-%d.json" % index)
                    with open(plan_path, "w", encoding="utf-8") as fh:
                        json.dump(trade, fh)
                    with open(config_path, "w", encoding="utf-8") as fh:
                        json.dump(cfg, fh)
                    self.assertEqual(size.main([
                        "--plan", plan_path, "--config", config_path,
                        "--portfolio", os.path.join(folder, "missing-portfolio"),
                        "--now", "2026-10-19 10:15", "--write", out_path,
                    ]), 1)
                    self.assertFalse(os.path.exists(out_path))

    def test_freshness_missing_and_undated_prices(self):
        now = size.parse_now("2026-10-19 10:15")
        base = {"market": "NSE", "currency": "INR", "prices": {"NSECO": 82}}
        fresh = dict(base, detail={"NSECO": {"time": "2026-10-19T04:40:00Z"}})
        stale = dict(base, detail={"NSECO": {"time": "2026-10-19T04:29:00Z"}})
        future = dict(base, detail={"NSECO": {"time": "2026-10-19T05:05:00Z"}})
        undated = dict(base)
        self.assertEqual(size.fresh_price(fresh, "NSECO", now)[2], True)
        self.assertEqual(size.fresh_price(stale, "NSECO", now)[2], False)
        self.assertEqual(size.fresh_price(future, "NSECO", now)[2], False)
        price, timestamp, is_fresh = size.fresh_price(undated, "NSECO", now)
        self.assertEqual((price, timestamp, is_fresh), (82, None, False))
        self.assertEqual(size.fresh_price(dict(base, prices={}), "NSECO", now),
                         (None, None, False))

    def test_invalid_nonfinite_and_nonpositive_price_documents_are_rejected(self):
        for price in (0, -1, "nan", "inf", "-inf", "not-a-price"):
            with self.subTest(price=price), self.assertRaises(size.SizeError):
                size.fresh_price({"market": "NSE", "currency": "INR",
                                  "prices": {"NSECO": price}}, "NSECO",
                                 size.parse_now("2026-10-19 10:15"))

    def test_portfolio_cash_caps_trade_size(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "portfolio.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"market": "NSE", "currency": "INR", "initial_capital": 1000,
                           "cash": 100, "positions": []}, fh)
            plan_path = os.path.join(folder, "plan.json")
            with open(plan_path, "w", encoding="utf-8") as fh:
                json.dump(plan(), fh)
            self.assertEqual(size.main(["--plan", plan_path, "--config", CFG_PATH, "--portfolio", path]), 1)

    def test_portfolio_with_increased_capital_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "portfolio.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"market": "NSE", "currency": "INR", "initial_capital": 5000,
                           "cash": 5000, "positions": []}, fh)
            plan_path = os.path.join(folder, "plan.json")
            with open(plan_path, "w", encoding="utf-8") as fh:
                json.dump(plan(), fh)
            self.assertEqual(size.main(["--plan", plan_path, "--config", CFG_PATH, "--portfolio", path]), 1)

    def test_unsafe_config_overrides_are_rejected(self):
        for override in ({"initial_paper_capital": 5000}, {"currency": "USD"},
                         {"live_trading_enabled": True}, {"allow_margin": True},
                         {"allow_short": True}, {"allow_options": True},
                         {"allow_futures": True}, {"broker": "alpaca"}):
            with self.subTest(override=override), self.assertRaises(size.SizeError):
                size.size_trade(plan(), dict(config(), **override), today="2026-10-19")

    def test_legacy_unmarked_plan_cannot_be_converted_to_an_nse_proposal(self):
        old_plan = dict(plan())
        old_plan.pop("market")
        old_plan.pop("currency")
        with self.assertRaisesRegex(size.SizeError, "must explicitly identify NSE and INR"):
            size.size_trade(old_plan, config(), today="2026-10-19")

    def test_untagged_or_non_inr_quotes_cannot_be_used_for_sizing(self):
        for prices in (
            {"prices": {"NSECO": 80}},
            {"market": "NSE", "currency": "USD", "prices": {"NSECO": 80}},
            {"market": "NSE", "currency": "INR", "NSECO": 80},
        ):
            with self.subTest(prices=prices), self.assertRaises(size.SizeError):
                size.fresh_price(prices, "NSECO", size.parse_now("2026-10-19 10:15"))

    def test_weights_stay_within_fixed_capital_and_return_inr_orders(self):
        rows = size.parse_weights({"EXAMPLE": 60, "DEMO": 40})
        result = size.size(rows, config(), whole=False)
        self.assertEqual(result["budget"], 1000)
        self.assertLessEqual(result["invested"], 900)
        self.assertEqual(result["currency"], "INR")
        orders = size.orders_from(result)
        self.assertTrue(all(o["asset_class"] == "equity" and o["currency"] == "INR" for o in orders))
        self.assertTrue(all("notional_inr" in o and "notional" not in o for o in orders))

    def test_weighted_allocation_redistributes_caps_and_rounds_whole_shares_in_inr(self):
        rows = size.parse_weights({"NSECO": 60, "DEMO": 30, "SAMPLE": 10})
        capped = size.size(rows, dict(config(), cash_buffer_pct=0, max_position_pct=40,
                                      min_order_inr=1), whole=False)
        amounts = {p["ticker"]: p["amount_inr"] for p in capped["positions"]}
        self.assertEqual(amounts, {"NSECO": 400, "DEMO": 400, "SAMPLE": 200})
        self.assertEqual(capped["idle"], 0)

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "prices.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"market": "NSE", "currency": "INR",
                           "prices": {"NSECO": 83, "DEMO": 131}}, fh)
            prices = size.load_prices(path)
        whole = size.size(size.parse_weights({"NSECO": 50, "DEMO": 50}),
                          dict(config(), max_position_pct=50), prices=prices, whole=True)
        self.assertLessEqual(whole["invested"], whole["investable"])
        for position in whole["positions"]:
            self.assertEqual(position["shares"], int(position["shares"]))
            self.assertEqual(position["amount_inr"], position["shares"] * prices[position["ticker"]])

    def test_cli_writes_local_paper_order_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            out = os.path.join(folder, "orders.json")
            plan_path = os.path.join(folder, "plan.json")
            with open(plan_path, "w", encoding="utf-8") as fh:
                json.dump(plan(), fh)
            self.assertEqual(size.main(["--plan", plan_path, "--config", CFG_PATH, "--now",
                                        "2026-10-19 10:15", "--write", out]), 0)
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
        self.assertEqual(doc["execution_mode"], "paper_simulation")
        self.assertEqual(doc["market"], "NSE")
        self.assertEqual(doc["currency"], "INR")
        self.assertEqual(doc["initial_paper_capital"], 1000)
        self.assertEqual(doc["orders"][0]["asset_class"], "equity")

    def test_config_example_uses_only_inr_limits_and_fixed_capital(self):
        with open(os.path.join(ROOT, "trader-budget", "config.example.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
        checked = market.validate_paper_config(cfg)
        self.assertEqual(checked["initial_paper_capital"], 1000)
        self.assertEqual(checked["currency"], "INR")
        self.assertEqual(checked["max_loss_per_trade_inr"], 50)
        for key in cfg:
            self.assertNotIn("_usd", key)


if __name__ == "__main__":
    unittest.main()

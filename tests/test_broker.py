import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from _load import ROOT, load

ticket = load("trader-broker", "ticket")
check = load("trader-risk", "check")
CONFIG = os.path.join(ROOT, "trader-budget", "config.example.json")
NOW = "2026-10-19 10:15"
TODAY = "2026-10-19"

ORDER = {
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
    "plan": {"entry": 80, "stop": 74.14, "target": 85.86, "max_loss": 46.88},
}


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ticket.main(argv)
    return code, out.getvalue(), err.getvalue()


def seed_ledger_fill(path, symbol, side, qty, price, date):
    portfolio = ticket.portfolio_state(path)
    transaction_id = uuid.uuid4().hex
    ticket._apply_ledger_fill(portfolio, symbol, side, qty, price, date, transaction_id)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(portfolio, fh)
    return transaction_id


class ExplicitYes(unittest.TestCase):
    def test_only_one_explicit_unconditional_yes_is_accepted(self):
        for reply in ("yes", "Yes.", "YES", "y", "yes buy NSECO"):
            self.assertTrue(ticket.parse_yes(reply, ORDER)[0], reply)
        for reply in ("", "sure", "okay", "yes to all", "yes both", "yes but wait",
                      "yes?", "yes if it is under 80", "no"):
            self.assertFalse(ticket.parse_yes(reply, ORDER)[0], reply)


class PaperTicketFlow(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.orders = os.path.join(self.folder, "orders.json")
        self.config = os.path.join(self.folder, "config.json")
        self.risk = os.path.join(self.folder, "state", "risk.json")
        self.state = os.path.join(self.folder, "state", "broker.json")
        self.portfolio = os.path.join(self.folder, "portfolio.json")
        self.prices = os.path.join(self.folder, "prices.json")
        with open(self.orders, "w", encoding="utf-8") as fh:
            json.dump({"execution_mode": "paper_simulation", "currency": "INR",
                       "market": "NSE", "initial_paper_capital": 1000, "orders": [ORDER]}, fh)
        shutil.copy(CONFIG, self.config)

    def tearDown(self):
        shutil.rmtree(self.folder)

    def common(self, cmd, *extra, now=NOW):
        return [cmd, *extra, "--orders", self.orders, "--config", self.config, "--risk", self.risk,
                "--state", self.state, "--portfolio", self.portfolio, "--now", now]

    def run_risk(self, now=NOW):
        return check.main(["--orders", self.orders, "--config", self.config, "--portfolio", self.portfolio,
                           "--prices", self.prices, "--state", self.state, "--now", now, "--out", self.risk])

    def state_doc(self):
        with open(self.state, encoding="utf-8") as fh:
            return json.load(fh)

    def test_proposal_is_not_ready_until_exact_risk_pass(self):
        code, text, _ = run(self.common("show", "--index", "1"))
        self.assertEqual(code, 1)
        self.assertIn("NOT READY", text)
        self.assertNotIn('Reply "yes"', text)
        self.assertEqual(self.run_risk(), 0)
        code, text, _ = run(self.common("show", "--index", "1"))
        self.assertEqual(code, 0)
        self.assertIn("READY: trader-risk PASS", text)
        self.assertIn('"currency": "INR"', text)
        self.assertIn('"asset_class": "equity"', text)
        self.assertNotIn("place_stock_order", text)

    def test_yes_then_simulated_fill_updates_shared_inr_ledger(self):
        self.assertEqual(self.run_risk(), 0)
        code, _, _ = run(self.common("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 0)
        code, text, _ = run(self.common("result", "--index", "1", "--status", "filled",
                                        "--filled-qty", "8", "--filled-price", "80",
                                        "--portfolio", self.portfolio, now="2026-10-19 10:16"))
        self.assertEqual(code, 0)
        self.assertIn("local paper simulation", text)
        rows = self.state_doc()["orders"]
        self.assertEqual([r["status"] for r in rows], ["approved", "simulated_filled"])
        with open(self.portfolio, encoding="utf-8") as fh:
            portfolio = json.load(fh)
        self.assertEqual(portfolio["currency"], "INR")
        self.assertEqual(portfolio["initial_capital"], 1000)
        self.assertEqual(portfolio["cash"], 360)
        self.assertEqual(portfolio["positions"][0]["shares"], 8)

    def test_fill_requires_approval_and_never_exceeds_available_cash(self):
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "8", "--filled-price", "80",
                                       "--portfolio", self.portfolio))
        self.assertEqual(code, 1)
        self.assertIn("no yes recorded", err)
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "8", "--filled-price", "130",
                                       "--portfolio", self.portfolio))
        self.assertEqual(code, 1)
        self.assertIn("exceeds available INR cash", err)

    def test_changed_order_is_not_covered_by_risk_fingerprint(self):
        self.assertEqual(self.run_risk(), 0)
        with open(self.orders, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["orders"][0]["qty"] = "7"
        with open(self.orders, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        code, text, _ = run(self.common("show", "--index", "1"))
        self.assertEqual(code, 1)
        self.assertIn("not in the last risk check", text)

    def test_configuration_cannot_enable_broker_or_increase_capital(self):
        with open(self.config, encoding="utf-8") as fh:
            config = json.load(fh)
        config["initial_paper_capital"] = 5000
        with open(self.config, "w", encoding="utf-8") as fh:
            json.dump(config, fh)
        code, _, err = run(self.common("show"))
        self.assertEqual(code, 1)
        self.assertIn("fixed at INR 1000", err)

    def test_sell_fill_cannot_exceed_simulated_shares(self):
        portfolio = ticket.market.new_paper_portfolio()
        with self.assertRaises(ticket.TicketError):
            ticket._apply_ledger_fill(portfolio, "NSECO", "sell", 1, 80, TODAY, uuid.uuid4().hex)

    def test_direct_fill_helper_cannot_change_portfolio(self):
        before = os.path.exists(self.portfolio)
        with self.assertRaisesRegex(ticket.TicketError, "direct fills are disabled"):
            ticket.apply_fill(self.portfolio, {}, "NSECO", "buy", 1, 80, TODAY)
        self.assertEqual(os.path.exists(self.portfolio), before)

    def test_historical_dates_cannot_authorize_an_existing_approval(self):
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        before_state = self.state_doc()
        for clock_arg, reason in (("--today", "historical --today"), ("--now", "historical --now")):
            args = self.common("result", "--index", "1", "--status", "filled",
                               "--filled-qty", "8", "--filled-price", "80",
                               clock_arg, TODAY if clock_arg == "--today" else NOW)
            with self.subTest(clock=clock_arg), \
                    patch.object(ticket.market, "isolated_test_paths_enabled", return_value=False), \
                    patch.object(ticket.market, "validate_paper_paths", return_value=None):
                code, _, err = run(args)
                self.assertEqual(code, 1)
                self.assertIn(reason, err)
                self.assertEqual(self.state_doc(), before_state)
        self.assertFalse(os.path.exists(self.portfolio))

    def test_alternate_portfolio_path_cannot_create_another_account(self):
        alternate = os.path.join(self.folder, "second-portfolio.json")
        args = self.common("show", "--index", "1")
        args[args.index("--portfolio") + 1] = alternate
        with patch.object(ticket.market, "isolated_test_paths_enabled", return_value=False):
            code, _, err = run(args)
        self.assertEqual(code, 1)
        self.assertIn("canonical project path", err)
        self.assertFalse(os.path.exists(alternate))

    def test_interrupted_fill_write_recovers_both_ledgers(self):
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        original = ticket._write_json_atomic
        failed = {"state": False}

        def fail_once(path, data):
            if path == self.state and not failed["state"]:
                failed["state"] = True
                raise OSError("injected state write failure")
            return original(path, data)

        args = self.common("result", "--index", "1", "--status", "filled",
                           "--filled-qty", "8", "--filled-price", "80")
        with patch.object(ticket, "_write_json_atomic", side_effect=fail_once):
            code, _, err = run(args)
        self.assertEqual(code, 0, err)
        self.assertTrue(failed["state"])
        state = self.state_doc()
        portfolio = ticket.portfolio_state(self.portfolio, state)
        self.assertEqual(state["orders"][-1]["status"], "simulated_filled")
        self.assertEqual(portfolio["cash"], 360)
        self.assertFalse(os.path.exists(ticket._transaction_journal_path(self.state)))

    def test_concurrent_fills_serialize_and_invalidate_the_losing_snapshot(self):
        second = dict(ORDER, symbol="OTHER", qty="2",
                      plan={"entry": 80, "stop": 74.14, "target": 85.86})
        with open(self.orders, "w", encoding="utf-8") as fh:
            json.dump({"execution_mode": "paper_simulation", "currency": "INR",
                       "market": "NSE", "initial_paper_capital": 1000,
                       "orders": [ORDER, second]}, fh)
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        self.assertEqual(run(self.common("approve", "--index", "2", "--reply", "yes"))[0], 0)
        barrier = threading.Barrier(2)
        outcomes = []
        outcomes_lock = threading.Lock()

        def fill(index, qty):
            args = type("Args", (), {
                "orders": self.orders, "config": self.config, "risk": self.risk,
                "state": self.state, "portfolio": self.portfolio, "now": NOW, "today": None,
                "status": "filled", "index": index, "filled_qty": qty,
                "filled_price": "80", "note": None,
            })()
            barrier.wait()
            try:
                result = ticket.cmd_result(args)
                outcome = ("ok", result)
            except ticket.TicketError as exc:
                outcome = ("error", str(exc))
            with outcomes_lock:
                outcomes.append(outcome)

        threads = [threading.Thread(target=fill, args=(1, "8")),
                   threading.Thread(target=fill, args=(2, "2"))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sum(kind == "ok" for kind, _ in outcomes), 1)
        state = self.state_doc()
        self.assertEqual(sum(r["status"] == "simulated_filled" for r in state["orders"]), 1)
        ticket.portfolio_state(self.portfolio, state)

    def test_blocked_and_prior_day_risk_results_cannot_be_approved_or_filled(self):
        self.assertEqual(self.run_risk(), 0)
        code, _, err = run(self.common("approve", "--index", "1", "--reply", "yes",
                                       now="2026-10-20 10:15"))
        self.assertEqual(code, 1)
        self.assertIn("not today", err)
        self.assertEqual(run(self.common(
            "result", "--index", "1", "--status", "filled", "--filled-qty", "8",
            "--filled-price", "80", "--portfolio", self.portfolio,
            now="2026-10-20 10:15"))[0], 1)
        self.assertFalse(os.path.exists(self.portfolio))

        with open(self.orders, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["orders"][0]["qty"] = "12"
        with open(self.orders, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        self.assertEqual(self.run_risk(), 1)
        code, _, err = run(self.common("approve", "--index", "1", "--reply", "yes"))
        self.assertEqual(code, 1)
        self.assertIn("BLOCKED by trader-risk", err)
        self.assertFalse(os.path.exists(self.state))
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "8", "--filled-price", "80",
                                       "--portfolio", self.portfolio))
        self.assertEqual(code, 1)
        self.assertIn("no yes recorded", err)
        self.assertFalse(os.path.exists(self.portfolio))

    def test_declined_proposal_cannot_later_be_filled(self):
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("decline", "--index", "1", "--reply", "no"))[0], 0)
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "8", "--filled-price", "80",
                                       "--portfolio", self.portfolio))
        self.assertEqual(code, 1)
        self.assertIn("no yes recorded", err)
        self.assertFalse(os.path.exists(self.portfolio))
        self.assertEqual([r["status"] for r in self.state_doc()["orders"]], ["declined"])

    def test_previous_day_approval_cannot_be_filled_today(self):
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        code, _, err = run(self.common(
            "result", "--index", "1", "--status", "filled", "--filled-qty", "8",
            "--filled-price", "80", "--portfolio", self.portfolio,
            now="2026-10-20 10:15"))
        self.assertEqual(code, 1)
        self.assertIn("no yes recorded today", err)
        self.assertFalse(os.path.exists(self.portfolio))
        self.assertEqual([r["status"] for r in self.state_doc()["orders"]], ["approved"])

    def test_fill_rejects_risk_result_that_becomes_blocked_after_approval(self):
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        with open(self.risk, encoding="utf-8") as fh:
            risk = json.load(fh)
        risk["results"][0]["verdict"] = "BLOCK"
        with open(self.risk, "w", encoding="utf-8") as fh:
            json.dump(risk, fh)
        before_state = self.state_doc()
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "8", "--filled-price", "80"))
        self.assertEqual(code, 1)
        self.assertIn("current trader-risk result is BLOCK", err)
        self.assertEqual(self.state_doc(), before_state)
        self.assertFalse(os.path.exists(self.portfolio))

    def test_approval_becomes_stale_after_another_order_fills(self):
        second = dict(ORDER, symbol="OTHER", qty="2", take_profit_price="36",
                      stop_loss_price="27", plan={"entry": 30, "stop": 27, "target": 36})
        with open(self.orders, "w", encoding="utf-8") as fh:
            json.dump({"execution_mode": "paper_simulation", "currency": "INR",
                       "market": "NSE", "initial_paper_capital": 1000,
                       "orders": [ORDER, second]}, fh)
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        self.assertEqual(run(self.common("approve", "--index", "2", "--reply", "yes"))[0], 0)
        self.assertEqual(run(self.common("result", "--index", "1", "--status", "filled",
                                         "--filled-qty", "8", "--filled-price", "80"))[0], 0)
        with open(self.portfolio, "rb") as fh:
            before_portfolio = fh.read()
        before_state = self.state_doc()
        code, _, err = run(self.common("result", "--index", "2", "--status", "filled",
                                       "--filled-qty", "2", "--filled-price", "30"))
        self.assertEqual(code, 1)
        self.assertIn("stale", err)
        with open(self.portfolio, "rb") as fh:
            self.assertEqual(fh.read(), before_portfolio)
        self.assertEqual(self.state_doc(), before_state)

    def test_changed_portfolio_invalidates_approval_without_changing_ledger(self):
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        transaction_id = seed_ledger_fill(self.portfolio, "OTHER", "buy", 1, 10, TODAY)
        state = self.state_doc()
        state["orders"].append({
            "status": "simulated_filled", "date": TODAY, "symbol": "OTHER", "side": "buy",
            "filled_qty": 1, "filled_price": 10,
            "transaction_id": transaction_id,
            "execution_mode": "paper_simulation", "market": "NSE", "currency": "INR",
        })
        with open(self.state, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        with open(self.portfolio, "rb") as fh:
            before_portfolio = fh.read()
        before_state = self.state_doc()
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "8", "--filled-price", "80"))
        self.assertEqual(code, 1)
        self.assertTrue("stale" in err or "changed" in err)
        with open(self.portfolio, "rb") as fh:
            self.assertEqual(fh.read(), before_portfolio)
        self.assertEqual(self.state_doc(), before_state)

    def test_actual_fill_price_is_rechecked_against_trade_risk(self):
        with open(self.orders, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["orders"][0]["take_profit_price"] = "110"
        doc["orders"][0]["plan"]["target"] = 110
        with open(self.orders, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        before_state = self.state_doc()
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "8", "--filled-price", "90"))
        self.assertEqual(code, 1)
        self.assertIn("breach current risk limits", err)
        self.assertIn("loss:", err)
        self.assertEqual(self.state_doc(), before_state)
        self.assertFalse(os.path.exists(self.portfolio))

    def test_fill_records_actual_rechecked_loss_for_cumulative_daily_limits(self):
        with open(self.orders, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["orders"][0]["take_profit_price"] = "110"
        doc["orders"][0]["plan"]["target"] = 110
        with open(self.orders, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        with open(self.config, encoding="utf-8") as fh:
            config = json.load(fh)
        config["max_loss_per_trade_inr"] = 100
        config["max_daily_loss_inr"] = 100
        with open(self.config, "w", encoding="utf-8") as fh:
            json.dump(config, fh)

        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "8", "--filled-price", "85"))
        self.assertEqual(code, 0, err)
        fill = self.state_doc()["orders"][-1]
        self.assertEqual(fill["max_loss"], 86.88)

        self.assertEqual(self.run_risk(), 1)
        with open(self.risk, encoding="utf-8") as fh:
            rechecked = json.load(fh)
        self.assertEqual(rechecked["today"]["loss_at_risk_inr"], 86.88)
        self.assertIn("daily loss:", " ".join(rechecked["results"][0]["reasons"]))

    def test_limit_order_fill_cannot_exceed_approved_limit(self):
        with open(self.orders, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["orders"][0]["type"] = "limit"
        doc["orders"][0]["limit_price"] = "80"
        with open(self.orders, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        before_state = self.state_doc()
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "8", "--filled-price", "80.01"))
        self.assertEqual(code, 1)
        self.assertIn("violates the approved limit price", err)
        self.assertEqual(self.state_doc(), before_state)
        self.assertFalse(os.path.exists(self.portfolio))

    def test_fill_cannot_exceed_approved_quantity_or_change_ledger(self):
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        before = self.state_doc()
        code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                       "--filled-qty", "9", "--filled-price", "80",
                                       "--portfolio", self.portfolio))
        self.assertEqual(code, 1)
        self.assertIn("exceeds the approved paper proposal", err)
        self.assertEqual(self.state_doc(), before)
        self.assertFalse(os.path.exists(self.portfolio))

    def test_invalid_nonfinite_and_fractional_fills_do_not_change_ledger(self):
        self.assertEqual(self.run_risk(), 0)
        self.assertEqual(run(self.common("approve", "--index", "1", "--reply", "yes"))[0], 0)
        before = self.state_doc()
        for qty, price in (("nan", "80"), ("inf", "80"), ("0", "80"),
                           ("1.5", "80"), ("1", "inf"), ("1", "-1")):
            with self.subTest(qty=qty, price=price):
                code, _, err = run(self.common("result", "--index", "1", "--status", "filled",
                                               "--filled-qty", qty, "--filled-price", price,
                                               "--portfolio", self.portfolio))
                self.assertEqual(code, 1)
                self.assertTrue(err)
                self.assertEqual(self.state_doc(), before)
                self.assertFalse(os.path.exists(self.portfolio))

    def test_corrupted_portfolio_cannot_inject_cash_or_holdings(self):
        invalid = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000, "cash": 5000,
            "positions": [], "transactions": [],
        }
        with open(self.portfolio, "w", encoding="utf-8") as fh:
            json.dump(invalid, fh)
        with open(self.portfolio, "rb") as fh:
            before = fh.read()
        with self.assertRaises(ticket.TicketError):
            ticket.portfolio_state(self.portfolio, {"orders": []})
        with open(self.portfolio, "rb") as fh:
            self.assertEqual(fh.read(), before)

        invalid["cash"] = 1000
        invalid["positions"] = [{"ticker": "NSECO", "shares": 10, "lots": [
            {"date": TODAY, "shares": 10, "cost": 100},
        ]}]
        with open(self.portfolio, "w", encoding="utf-8") as fh:
            json.dump(invalid, fh)
        with open(self.portfolio, "rb") as fh:
            before = fh.read()
        with self.assertRaises(ticket.TicketError):
            ticket.portfolio_state(self.portfolio, {"orders": []})
        with open(self.portfolio, "rb") as fh:
            self.assertEqual(fh.read(), before)

    def test_portfolio_transactions_must_match_broker_fill_records(self):
        fabricated = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000, "cash": 5990,
            "transactions": [
                {"transaction_id": "c" * 32, "date": TODAY, "symbol": "NSECO",
                 "side": "buy", "qty": 1, "price": 10},
                {"transaction_id": "d" * 32, "date": TODAY, "symbol": "NSECO",
                 "side": "sell", "qty": 1, "price": 5000},
            ],
            "positions": [],
        }
        with open(self.portfolio, "w", encoding="utf-8") as fh:
            json.dump(fabricated, fh)
        with self.assertRaises(ticket.TicketError):
            ticket.portfolio_state(self.portfolio, {"orders": []})

    def test_nonfinite_and_fractional_proposal_quantities_cannot_be_approved(self):
        self.assertEqual(self.run_risk(), 0)
        for quantity in ("nan", "inf", "-inf", "0", "-1", "1.5"):
            with self.subTest(quantity=quantity):
                with open(self.orders, encoding="utf-8") as fh:
                    doc = json.load(fh)
                doc["orders"][0]["qty"] = quantity
                with open(self.orders, "w", encoding="utf-8") as fh:
                    json.dump(doc, fh)
                self.assertEqual(self.run_risk(), 1)
                code, _, err = run(self.common("approve", "--index", "1", "--reply", "yes"))
                self.assertEqual(code, 1)
                self.assertTrue(err)
                self.assertFalse(os.path.exists(self.state))
                with open(self.orders, "w", encoding="utf-8") as fh:
                    json.dump({"execution_mode": "paper_simulation", "currency": "INR",
                               "market": "NSE", "initial_paper_capital": 1000, "orders": [ORDER]}, fh)
                self.assertEqual(self.run_risk(), 0)

    def test_partial_sell_uses_fifo_lots_and_releases_inr_cash(self):
        portfolio = {
            "market": "NSE", "currency": "INR", "initial_capital": 1000,
            "cash": 870, "transactions": [
                {"transaction_id": "e" * 32, "date": "2026-10-17", "symbol": "NSECO",
                 "side": "buy", "qty": 2, "price": 20},
                {"transaction_id": "f" * 32, "date": "2026-10-18", "symbol": "NSECO",
                 "side": "buy", "qty": 3, "price": 30},
            ], "positions": [{"ticker": "NSECO", "shares": 5, "lots": [
                {"id": "first", "date": "2026-10-17", "shares": 2, "cost": 40},
                {"id": "second", "date": "2026-10-18", "shares": 3, "cost": 90},
            ]}],
        }
        with open(self.portfolio, "w", encoding="utf-8") as fh:
            json.dump(portfolio, fh)
        updated = ticket.portfolio_state(self.portfolio)
        ticket._apply_ledger_fill(updated, "NSECO", "sell", 3, 40, TODAY, uuid.uuid4().hex)
        self.assertEqual(updated["cash"], 990)
        position = updated["positions"][0]
        self.assertEqual(position["shares"], 2)
        self.assertEqual(position["lots"], [
            {"id": "second", "date": "2026-10-18", "shares": 2.0, "cost": 60.0},
        ])

    def test_buy_sell_sequence_preserves_cash_and_partial_lots(self):
        first = ticket.portfolio_state(self.portfolio)
        ticket._apply_ledger_fill(first, "NSECO", "buy", 2, 10, TODAY, uuid.uuid4().hex)
        self.assertEqual(first["cash"], 980)
        second = first
        ticket._apply_ledger_fill(second, "NSECO", "buy", 3, 20, TODAY, uuid.uuid4().hex)
        self.assertEqual(second["cash"], 920)
        partial = second
        ticket._apply_ledger_fill(partial, "NSECO", "sell", 1, 30, TODAY, uuid.uuid4().hex)
        self.assertEqual(partial["cash"], 950)
        final = partial
        ticket._apply_ledger_fill(final, "NSECO", "sell", 3, 25, TODAY, uuid.uuid4().hex)
        self.assertEqual(final["cash"], 1025)
        self.assertEqual(final["positions"][0]["shares"], 1)
        self.assertEqual(final["positions"][0]["lots"][0]["shares"], 1.0)
        self.assertEqual(final["positions"][0]["lots"][0]["cost"], 20.0)

    def test_flatten_is_a_bounded_proposal_not_an_automatic_fill(self):
        portfolio = {"market": "NSE", "currency": "INR", "initial_capital": 1000,
                     "cash": 600,                      "transactions": [
                     {"transaction_id": "7" * 32, "date": TODAY, "symbol": "NSECO",
                      "side": "buy", "qty": 5, "price": 80}],
                     "positions": [{"ticker": "NSECO", "shares": 5,
                     "lots": [{"date": TODAY, "shares": 5, "cost": 400}]}]}
        with open(self.portfolio, "w", encoding="utf-8") as fh:
            json.dump(portfolio, fh)
        fill_state = {"orders": [{
            "status": "simulated_filled", "date": TODAY, "symbol": "NSECO", "side": "buy",
            "kind": "entry", "qty": "5", "filled_qty": 5, "filled_price": 80,
            "transaction_id": "7" * 32,
            "max_loss": 0, "execution_mode": "paper_simulation", "market": "NSE", "currency": "INR",
        }]}
        os.makedirs(os.path.dirname(self.state), exist_ok=True)
        with open(self.state, "w", encoding="utf-8") as fh:
            json.dump(fill_state, fh)
        args = ["flatten", "--symbol", "NSECO", "--orders", self.orders,
                "--portfolio", self.portfolio, "--config", self.config, "--state", self.state,
                "--now", NOW]
        code, _, _ = run(args)
        self.assertEqual(code, 0)
        with open(self.orders, encoding="utf-8") as fh:
            proposal = json.load(fh)
        self.assertEqual(proposal["orders"][0]["qty"], "5")
        self.assertEqual(proposal["orders"][0]["side"], "sell")
        self.assertEqual(proposal["status"], "proposed")
        with open(self.portfolio, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), portfolio)
        self.assertEqual(self.state_doc(), fill_state)
        args[args.index("--symbol") + 1] = "NOTHELD"
        self.assertEqual(run(args)[0], 1)
        args = ["flatten", "--symbol", "NSECO", "--qty", "5.5", "--orders", self.orders,
                "--portfolio", self.portfolio, "--config", self.config, "--state", self.state,
                "--now", NOW]
        self.assertEqual(run(args)[0], 1)

    def test_portfolio_must_keep_fixed_starting_capital_and_inr(self):
        for invalid in (
            {"market": "NSE", "currency": "USD", "initial_capital": 1000, "cash": 1000, "positions": []},
            {"market": "NSE", "currency": "INR", "initial_capital": 5000, "cash": 5000, "positions": []},
        ):
            with self.subTest(portfolio=invalid), tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "portfolio.json")
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(invalid, fh)
                with self.assertRaises(ticket.TicketError):
                    ticket.portfolio_state(path)

    def test_no_standalone_fill_or_external_execution_command_exists(self):
        with self.assertRaises(SystemExit):
            ticket.main(["fill", "--symbol", "NSECO"])
        self.assertFalse(hasattr(ticket, "tool_input"))
        self.assertFalse(hasattr(ticket, "place_order"))
        self.assertFalse(hasattr(ticket, "execute_order"))


if __name__ == "__main__":
    unittest.main()

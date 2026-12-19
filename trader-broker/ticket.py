#!/usr/bin/env python3
"""Local simulated paper-order workflow. Standard library only, no network.

This module cannot contact a broker or execute an external order. It records
local paper approvals and simulated fills in the INR portfolio ledger.

    python3 ticket.py show                    # every order, READY or not
    python3 ticket.py show --index 1 --json   # one ticket as JSON
    python3 ticket.py approve --index 1 --reply "yes"
    python3 ticket.py result --index 1 --status filled --filled-qty 2 --filled-price 364.20
    python3 ticket.py flatten --symbol NSECO
    python3 ticket.py log

Dates are IST dates; --now pins display and test clocks only. Execution
authorization always uses the actual IST clock.
"""

import argparse
import datetime
import hashlib
import importlib.util
import json
import math
import os
import re
import sys
import uuid
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import trader_market as market

ORDER_FIELDS = ("market", "symbol", "asset_class", "currency", "side", "qty", "notional_inr", "type", "time_in_force", "limit_price",
                "order_class", "take_profit_price", "stop_loss_price")
STRING_FIELDS = ("qty", "notional_inr", "limit_price", "take_profit_price", "stop_loss_price")
TIF_WORDS = {"day": "good for today", "gtc": "good until canceled", "opg": "at the open",
             "cls": "at the close", "ioc": "immediate or cancel", "fok": "fill or kill"}
YES_WORDS = ("yes", "y")
BATCH_WORDS = {"all", "every", "everything", "rest", "remaining", "them", "both", "batch", "each"}
DOUBT_WORDS = {"no", "not", "dont", "don't", "wait", "cancel", "stop", "but", "maybe", "later",
               "hold", "unless", "if"}


class TicketError(Exception):
    pass


# ---------------------------------------------------------------- time
def parse_now(text):
    """ISO time -> naive UTC. Offset-free input is interpreted as IST."""
    try:
        return market.parse_market_utc(text)
    except ValueError as exc:
        raise TicketError("--now wants an ISO time in IST, or an explicit UTC offset") from exc


def ist_iso(now_utc):
    """Serialize a UTC instant with the fixed IST offset."""
    return market.to_ist(now_utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- files

def read_json(path, what, required=True):
    if not path or not os.path.exists(path):
        if required:
            raise TicketError("no %s at %s" % (what, path))
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as e:
        raise TicketError("%s is not valid JSON: %s" % (path, e))


def write_json(path, data):
    _write_json_atomic(path, data)


def _write_json_atomic(path, data):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, allow_nan=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    _fsync_directory(d or ".")


def _fsync_directory(path):
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def _paper_state_lock(state_path):
    directory = os.path.dirname(state_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    lock_path = state_path + ".lock"
    with open(lock_path, "a+") as lock_file:
        if os.name == "nt":
            import msvcrt
            lock_file.seek(0)
            if os.path.getsize(lock_path) == 0:
                lock_file.write(" ")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _transaction_journal_path(state_path):
    return state_path + ".paper-transaction.json"


def _recover_paper_transaction(portfolio_path, state_path):
    journal_path = _transaction_journal_path(state_path)
    journal = read_json(journal_path, "paper transaction journal", required=False)
    if journal is None:
        return
    if (not isinstance(journal, dict) or
            journal.get("portfolio_path") != os.path.realpath(portfolio_path) or
            journal.get("state_path") != os.path.realpath(state_path) or
            not isinstance(journal.get("portfolio"), dict) or
            not isinstance(journal.get("state"), dict)):
        raise TicketError("paper transaction journal is invalid; execution is blocked for recovery")
    try:
        market.validate_paper_portfolio(journal["portfolio"], journal["state"])
        _write_json_atomic(portfolio_path, journal["portfolio"])
        _write_json_atomic(state_path, journal["state"])
        os.unlink(journal_path)
        _fsync_directory(os.path.dirname(journal_path) or ".")
    except (OSError, market.MarketConfigError) as exc:
        raise TicketError("paper transaction recovery is incomplete; execution remains blocked: %s" % exc) from exc


def _commit_paper_transaction(portfolio_path, state_path, portfolio, state):
    journal = {
        "portfolio_path": os.path.realpath(portfolio_path),
        "state_path": os.path.realpath(state_path),
        "portfolio": portfolio,
        "state": state,
    }
    journal_path = _transaction_journal_path(state_path)
    try:
        market.validate_paper_portfolio(portfolio, state)
        _write_json_atomic(journal_path, journal)
        try:
            _recover_paper_transaction(portfolio_path, state_path)
        except TicketError:
            _recover_paper_transaction(portfolio_path, state_path)
    except (OSError, market.MarketConfigError) as exc:
        raise TicketError("paper fill could not be committed safely: %s" % exc) from exc


def rec_day(rec):
    """The trading day a decision belongs to: its "date" (the day it was made under), else the day of "at"."""
    return str(rec.get("date") or str(rec.get("at", ""))[:10])


def _authorization_clock(a):
    if market.isolated_test_paths_enabled():
        return _clock(a)
    actual_now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    actual_today = market.to_ist_naive(actual_now).date().isoformat()
    supplied_today = getattr(a, "today", None)
    if supplied_today and supplied_today != actual_today:
        raise TicketError("historical --today values cannot authorize paper execution")
    supplied_now = getattr(a, "now", None)
    if supplied_now and market.to_ist_naive(parse_now(supplied_now)).date().isoformat() != actual_today:
        raise TicketError("historical --now values cannot authorize paper execution")
    return actual_now, actual_today


# ---------------------------------------------------------------- the order

def fingerprint(order):
    """Same function as trader-risk/check.py: identifies the exact order."""
    core = {k: order[k] for k in ORDER_FIELDS if k in order and order[k] is not None}
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _str_num(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        f = float(v)
        return str(int(f)) if f == int(f) else repr(f)
    return str(v)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def paper_order(order):
    """Return local proposal fields without notes or non-executable metadata."""
    return {k: (_str_num(order[k]) if k in STRING_FIELDS else order[k])
            for k in ORDER_FIELDS if k in order and order[k] is not None}


def _money(v):
    f = float(v)
    s = "{:,.2f}".format(f)
    return "₹" + (s[:-3] if s.endswith(".00") else s)


def _p(v):
    return "%.2f" % float(v)


def is_bracket(order):
    oc = str(order.get("order_class") or "").lower()
    legs = order.get("take_profit_price") is not None or order.get("stop_loss_price") is not None
    return oc == "bracket" or (not oc and legs)


def max_loss(order):
    """(INR, stop) lost if the stop fills exactly at the stop, or (None, stop)."""
    stop = _f(order.get("stop_loss_price")) or _f((order.get("plan") or {}).get("stop"))
    q = _f(order.get("qty"))
    if not stop or not q:
        return None, stop
    plan = order.get("plan") or {}
    if str(order.get("type", "market")) == "limit" and _f(order.get("limit_price")):
        entry = _f(order["limit_price"])
    elif _f(plan.get("max_loss")) is not None:
        return round(_f(plan["max_loss"]), 2), stop
    else:
        entry = _f(plan.get("entry"))
    if not entry:
        return None, stop
    risk = abs(entry - stop)
    return round(q * int(round(risk * 100)) / 100.0, 2), stop


def plain_parts(order):
    """The ticket in plain words, one part per line."""
    side = str(order.get("side", "")).upper()
    sym = order.get("symbol", "?")
    typ = str(order.get("type", "market"))
    tif = TIF_WORDS.get(str(order.get("time_in_force", "day")), order.get("time_in_force"))
    if is_bracket(order):
        how = "limit %s" % _p(order["limit_price"]) if typ == "limit" and order.get("limit_price") else typ
        parts = ["%s %s %s, %s, %s" % (side, _str_num(order.get("qty")), sym, how, tif)]
        if order.get("stop_loss_price") is not None:
            leg = "stop-loss %s" % _p(order["stop_loss_price"])
            parts.append(leg)
        if order.get("take_profit_price") is not None:
            parts.append("take-profit %s" % _p(order["take_profit_price"]))
        loss, stop = max_loss(order)
        if loss is not None:
            parts.append("max loss about %s if the stop fills at %s (it can fill worse in a fast market)"
                         % (_money(loss), _p(stop)))
        return parts
    if order.get("notional_inr") is not None:
        what = "%s of %s" % (_money(order["notional_inr"]), sym)
    else:
        q = _str_num(order.get("qty"))
        what = "%s share%s of %s" % (q, "" if q == "1" else "s", sym)
    if typ == "limit":
        how = "limit order at %s" % _money(order.get("limit_price"))
    elif typ == "stop":
        how = "stop order at %s" % _money(order.get("stop_price"))
    elif typ == "stop_limit":
        how = "stop %s, limit %s" % (_money(order.get("stop_price")), _money(order.get("limit_price")))
    else:
        how = "%s order" % typ.replace("_", " ")
    return ["%s %s, %s, %s" % (side, what, how, tif)]


def plain(order):
    """BUY INR notional or shares of an NSE equity, with any stop/target in INR."""
    return " / ".join(plain_parts(order))


def amount_numbers(order):
    nums = []
    for k in ("notional_inr", "qty", "limit_price", "stop_loss_price", "take_profit_price"):
        if order.get(k) is not None:
            v = _f(order[k])
            if v is not None:
                nums.append(v)
    loss, _ = max_loss(order)
    if loss is not None:
        nums.append(loss)
    return nums


def parse_yes(reply, order, batch_symbols=()):
    """Is this reply an explicit yes for THIS one order? Returns (ok, why)."""
    raw = (reply or "").strip()
    if not raw:
        return False, "the reply is empty"
    if "?" in raw:
        return False, "the reply is a question, not a yes"
    words = re.findall(r"[a-z']+", raw.lower())
    if not words or words[0] not in YES_WORDS:
        return False, "only a reply that starts with \"yes\" counts (not ok, sure, go, do it)"
    if BATCH_WORDS & set(words):
        return False, "a yes covers one order at a time, not a batch"
    if DOUBT_WORDS & set(words[1:]):
        return False, "the reply has a condition or a doubt in it; ask again"
    sym = str(order.get("symbol", "")).upper()
    tokens = set(re.findall(r"[A-Z][A-Z.\-]{0,6}", raw.upper()))
    others = {s.upper() for s in batch_symbols} - {sym}
    named = tokens & others
    if named:
        return False, "the reply names %s, but this order is for %s" % (", ".join(sorted(named)), sym)
    nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", raw)]
    if nums:
        want = amount_numbers(order)
        if not any(abs(n - w) < 0.005 for n in nums for w in want):
            return False, "the reply says %s, but this order is %s" % (
                ", ".join(_str_num(n) for n in nums), plain(order))
    return True, "explicit yes for %s" % plain(order)


# ---------------------------------------------------------------- state

def load_state(path):
    return read_json(path, "broker state", required=False) or {"orders": []}


def latest(state, fp, today):
    """The latest decision recorded today for this fingerprint, or None."""
    found = None
    for rec in state.get("orders", []):
        if rec.get("fingerprint") == fp and rec_day(rec) == today:
            found = rec
    return found


def risk_verdict(risk, fp, today):
    if not risk:
        return None, "trader-risk has not checked these orders (run check.py)"
    if (risk.get("execution_mode") != "paper_simulation" or risk.get("market") != "NSE"
            or risk.get("currency") != "INR"
            or risk.get("initial_paper_capital") != market.INITIAL_PAPER_CAPITAL):
        return None, "risk record is not a validated INR paper-simulation result"
    if risk.get("date") != today:
        return None, "the risk check is from %s, not today; run check.py again" % risk.get("date")
    for r in risk.get("results", []):
        if r.get("fingerprint") == fp:
            return r, None
    return None, "this exact order was not in the last risk check (it changed or is new); run check.py again"


def status_of(order, risk, state, today):
    """(ready, label, risk_result)"""
    if order.get("market") != "NSE" or order.get("currency") != "INR" or order.get("asset_class") != "equity":
        return False, "NOT READY: only explicitly tagged NSE/INR cash-equity proposals are supported", None
    try:
        market.validate_paper_order_size(order)
    except market.MarketConfigError as exc:
        return False, "NOT READY: format: %s" % exc, None
    fp = fingerprint(order)
    rv, why = risk_verdict(risk, fp, today)
    if rv is None:
        return False, "NOT READY: " + why, None
    if rv.get("verdict") != "PASS":
        return False, "BLOCKED by trader-risk: " + "; ".join(rv.get("reasons", [])), rv
    rec = latest(state, fp, today)
    if rec:
        st = rec.get("status")
        if st == "approved":
            return False, "APPROVED for local simulation at %s" % rec.get("at"), rv
        return False, "DONE: %s at %s" % (st, rec.get("at")), rv
    return True, "READY: trader-risk PASS, waiting for your yes", rv


def kind_of(order, rv):
    """entry or exit, as trader-risk saw it (older checks: a buy is an entry)."""
    if rv and rv.get("kind"):
        return rv["kind"]
    return "entry" if str(order.get("side", "")).lower() == "buy" else "exit"


def risk_checker():
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "trader-risk", "check.py")
    spec = importlib.util.spec_from_file_location("trader_risk_check_for_ticket", path)
    if spec is None or spec.loader is None:
        raise TicketError("cannot load trader-risk to revalidate this simulated fill")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def portfolio_state(path, state=None):
    pf = read_json(path, "paper portfolio", required=False)
    if pf is None:
        pf = market.new_paper_portfolio()
    try:
        market.validate_paper_portfolio(pf, state)
    except market.MarketConfigError as exc:
        raise TicketError(str(exc)) from exc
    return pf


def daily_fill_records(state, today):
    return [rec for rec in (state or {}).get("orders", [])
            if rec.get("status") == "simulated_filled" and rec_day(rec) == today]


def risk_context(risk, cfg, pf, state, today):
    checker = risk_checker()
    try:
        normalized_cfg = market.validate_paper_config(dict(checker.DEFAULTS, **cfg))
        current = {
            "portfolio_fingerprint": market.fingerprint_json(pf),
            "configuration_fingerprint": market.fingerprint_json(normalized_cfg),
            "daily_state_fingerprint": market.fingerprint_json(daily_fill_records(state, today)),
        }
    except market.MarketConfigError as exc:
        raise TicketError("cannot safely validate paper execution context: %s" % exc) from exc
    for key, value in current.items():
        if risk.get(key) != value:
            raise TicketError("risk check is stale for the current portfolio, configuration, or daily fills; "
                              "run trader-risk again")
    return current


# ---------------------------------------------------------------- rendering

def render(order, idx, total, cfg, risk, state, today):
    ready, label, rv = status_of(order, risk, state, today)
    lines = ["PAPER SIMULATION %d of %d, INR %d starting capital"
             % (idx, total, market.INITIAL_PAPER_CAPITAL)]
    for part in plain_parts(order):
        lines.append("  " + part)
    if order.get("why"):
        lines.append("  why: " + order["why"])
    lines.append("  " + label)
    for w in (rv or {}).get("warnings", []):
        lines.append("  note: " + w)
    lines.append("  local simulated order:")
    for l in json.dumps(paper_order(order), indent=2).splitlines():
        lines.append("    " + l)
    if ready:
        lines.append("  Reply \"yes\" to approve this local paper simulation, or \"no\" to skip it.")
    return "\n".join(lines), ready


def ticket_json(order, idx, cfg, risk, state, today):
    ready, label, rv = status_of(order, risk, state, today)
    loss, stop = max_loss(order)
    return {"index": idx, "ready": ready, "status": label, "plain": plain(order),
            "fingerprint": fingerprint(order), "execution_mode": "paper_simulation",
            "market": "NSE", "currency": "INR", "initial_paper_capital": market.INITIAL_PAPER_CAPITAL,
            "paper_order": paper_order(order), "why": order.get("why", ""),
            "bracket": is_bracket(order), "max_loss": loss, "stop": stop}


# ---------------------------------------------------------------- fills -> portfolio

def apply_fill(*args, **kwargs):
    raise TicketError("direct fills are disabled; use ticket.py result after validated approval")


def _apply_ledger_fill(pf, symbol, side, qty, price, date, transaction_id):
    """Mutate an already-validated portfolio value; callers must commit with its fill record."""
    symbol = symbol.upper()
    try:
        qty, price = float(qty), float(price)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TicketError("a simulated fill needs finite positive quantity and INR price") from exc
    if side not in ("buy", "sell") or not math.isfinite(qty) or not math.isfinite(price) or qty <= 0 or price <= 0:
        raise TicketError("a simulated fill needs buy/sell, positive quantity and positive INR price")
    if not qty.is_integer():
        raise TicketError("NSE cash-equity simulated fills must use whole shares")
    raw_cost = qty * price
    if not math.isfinite(raw_cost):
        raise TicketError("simulated fill INR value must be finite")
    cost = round(raw_cost, 2)
    pos = None
    for p in pf.setdefault("positions", []):
        if str(p.get("ticker", "")).upper() == symbol:
            pos = p
    if side == "buy":
        if cost > float(pf["cash"]) + 0.005:
            raise TicketError("simulated buy exceeds available INR cash; margin is disabled")
        if pos is None:
            pos = {"ticker": symbol, "shares": 0.0, "lots": []}
            pf["positions"].append(pos)
        lots = pos.setdefault("lots", [])
        lots.append({"id": "%s-%d" % (symbol, len(lots) + 1), "date": date, "shares": qty, "cost": cost})
        pos["shares"] = round(float(pos.get("shares", 0)) + qty, 6)
        pf["cash"] = round(float(pf.get("cash", 0)) - cost, 2)
    else:
        if pos is None or float(pos.get("shares", 0)) + 1e-9 < qty:
            raise TicketError("cannot record selling %s %s: the portfolio holds %s"
                              % (_str_num(qty), symbol, pos.get("shares", 0) if pos else 0))
        left = qty
        for lot in sorted(pos.get("lots", []), key=lambda l: l.get("date", "")):
            if left <= 1e-9:
                break
            take = min(left, float(lot["shares"]))
            per = float(lot["cost"]) / float(lot["shares"]) if float(lot["shares"]) else 0
            lot["cost"] = round(float(lot["cost"]) - per * take, 2)
            lot["shares"] = round(float(lot["shares"]) - take, 6)
            left -= take
        pos["lots"] = [l for l in pos.get("lots", []) if float(l["shares"]) > 1e-9]
        pos["shares"] = round(float(pos["shares"]) - qty, 6)
        if pos["shares"] <= 1e-9:
            pf["positions"].remove(pos)
        pf["cash"] = round(float(pf.get("cash", 0)) + cost, 2)
    pf["market"] = "NSE"
    pf["currency"] = "INR"
    pf["initial_capital"] = market.INITIAL_PAPER_CAPITAL
    pf.setdefault("transactions", []).append({
        "transaction_id": transaction_id, "date": date, "symbol": symbol,
        "side": side, "qty": qty, "price": price,
    })
    try:
        market.validate_paper_portfolio(pf)
    except market.MarketConfigError as exc:
        raise TicketError(str(exc)) from exc
    return transaction_id


# ---------------------------------------------------------------- commands

def _clock(a):
    now = parse_now(getattr(a, "now", None))
    today = getattr(a, "today", None) or market.to_ist_naive(now).date().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", today):
        raise TicketError("--today wants a date like 2026-10-19")
    return now, today


def _load(a):
    try:
        market.validate_paper_paths(a.portfolio, a.state)
    except market.MarketConfigError as exc:
        raise TicketError(str(exc)) from exc
    doc = read_json(a.orders, "orders file (run trader-budget, or ticket.py flatten, first)")
    orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
    if not isinstance(orders, list) or not orders:
        raise TicketError("no orders in %s" % a.orders)
    raw_cfg = read_json(a.config, "config", required=False) or {}
    try:
        cfg = market.validate_paper_config(raw_cfg)
    except market.MarketConfigError as exc:
        raise TicketError(str(exc)) from exc
    risk = read_json(a.risk, "risk check", required=False)
    state = load_state(a.state)
    now, today = _clock(a)
    return orders, cfg, risk, state, today, now


def _pick(orders, index):
    if index is None:
        raise TicketError("say which order: --index N")
    if not 1 <= index <= len(orders):
        raise TicketError("there is no order %d (there are %d)" % (index, len(orders)))
    return orders[index - 1]


def _cmd_show(a):
    orders, cfg, risk, state, today, now = _load(a)
    picks = [(a.index, _pick(orders, a.index))] if a.index else list(enumerate(orders, 1))
    if a.json:
        out = [ticket_json(o, i, cfg, risk, state, today) for i, o in picks]
        print(json.dumps(out[0] if a.index else out, indent=2))
        return 0 if any(t["ready"] for t in out) else 1
    blocks, any_ready = [], False
    for i, o in picks:
        text, ready = render(o, i, len(orders), cfg, risk, state, today)
        blocks.append(text)
        any_ready = any_ready or ready
    print("\n\n".join(blocks))
    print("\nOne order at a time: a yes covers one ticket, never the batch. Education and tooling, "
          "not financial advice.")
    return 0 if any_ready else 1


def _cmd_approve(a):
    orders, cfg, risk, state, today, now = _load(a)
    now, today = _authorization_clock(a)
    order = _pick(orders, a.index)
    ready, label, rv = status_of(order, risk, state, today)
    if not ready:
        raise TicketError("order %d is not ready: %s" % (a.index, label))
    pf = portfolio_state(a.portfolio, state)
    context = risk_context(risk, cfg, pf, state, today)
    try:
        risk_snapshot = market.fingerprint_json(risk)
    except market.MarketConfigError as exc:
        raise TicketError("risk result cannot be safely fingerprinted") from exc
    ok, why = parse_yes(a.reply, order, [o.get("symbol", "") for o in orders])
    if not ok:
        print("Not recorded: %s. Ask the user again with the ticket for order %d." % (why, a.index))
        return 1
    loss, stop = max_loss(order)
    rec = {"at": ist_iso(now), "date": today, "index": a.index, "fingerprint": fingerprint(order),
           "symbol": str(order.get("symbol", "")).upper(), "side": order.get("side"),
           "qty": order.get("qty"), "kind": kind_of(order, rv), "max_loss": loss, "stop": stop,
           "plain": plain(order), "status": "approved", "reply": a.reply,
           "execution_mode": "paper_simulation", "market": "NSE", "currency": "INR",
           "risk_snapshot": risk_snapshot, **context}
    state.setdefault("orders", []).append(rec)
    write_json(a.state, state)
    print("Recorded your yes for order %d: %s." % (a.index, plain(order)))
    print("Approved for local paper simulation only. No broker or external tool was called.")
    print("To record a simulated fill, use ticket.py result --index %d --status filled "
          "--filled-qty Q --filled-price INR_PRICE." % a.index)
    return 0


def _cmd_decline(a):
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    rec = {"at": ist_iso(now), "date": today, "index": a.index, "fingerprint": fingerprint(order),
           "symbol": str(order.get("symbol", "")).upper(), "side": order.get("side"),
           "plain": plain(order), "status": "declined", "reply": a.reply or "no"}
    state.setdefault("orders", []).append(rec)
    write_json(a.state, state)
    print("Recorded: you said no to order %d (%s). Nothing was sent." % (a.index, plain(order)))
    return 0


def _cmd_result(a):
    orders, cfg, risk, state, today, now = _load(a)
    if a.status == "filled":
        now, today = _authorization_clock(a)
    order = _pick(orders, a.index)
    fp = fingerprint(order)
    rec = latest(state, fp, today)
    if not rec or rec.get("status") != "approved":
        raise TicketError("order %d has no yes recorded today; a result can only follow an approval" % a.index)
    if a.status == "filled":
        try:
            quantity, notional = market.validate_paper_order_size(order)
        except market.MarketConfigError as exc:
            raise TicketError("the approved proposal has invalid size: %s" % exc) from exc
        current_risk, reason = risk_verdict(risk, fp, today)
        if current_risk is None:
            raise TicketError("cannot fill: %s" % reason)
        if current_risk.get("verdict") != "PASS":
            raise TicketError("cannot fill: current trader-risk result is BLOCK")
        try:
            risk_snapshot = market.fingerprint_json(risk)
        except market.MarketConfigError as exc:
            raise TicketError("current risk result cannot be safely fingerprinted") from exc
        if rec.get("risk_snapshot") != risk_snapshot:
            raise TicketError("approval is stale because the risk result changed; recheck and approve again")
        pf = portfolio_state(a.portfolio, state)
        context = risk_context(risk, cfg, pf, state, today)
        if any(rec.get(key) != value for key, value in context.items()):
            raise TicketError("approval is stale because the portfolio, configuration, or daily fills changed")
    new_status = "simulated_filled" if a.status == "filled" else a.status
    new = {"at": ist_iso(now), "date": today, "index": a.index, "fingerprint": fp, "symbol": rec["symbol"],
           "side": rec["side"], "plain": rec["plain"], "status": new_status,
           "execution_mode": "paper_simulation", "market": "NSE", "currency": "INR"}
    for k in ("qty", "kind", "max_loss", "stop"):
        if rec.get(k) is not None:
            new[k] = rec[k]
    if a.note:
        new["note"] = a.note
    if a.status == "filled":
        if not a.filled_qty or not a.filled_price:
            raise TicketError("a simulated fill requires --filled-qty and --filled-price in INR")
        fill_qty, fill_price = _f(a.filled_qty), _f(a.filled_price)
        if (fill_qty is None or fill_price is None or not math.isfinite(fill_qty) or
                not math.isfinite(fill_price) or fill_qty <= 0 or fill_price <= 0):
            raise TicketError("simulated fill quantity and INR price must be positive numbers")
        if not fill_qty.is_integer():
            raise TicketError("NSE cash-equity simulated fills must use whole shares")
        side = str(order.get("side", "")).lower()
        proposed_qty = quantity
        if proposed_qty is None and notional is not None:
            proposed_qty = notional / fill_price
        if proposed_qty is None or fill_qty > proposed_qty + 1e-9:
            raise TicketError("simulated fill quantity exceeds the approved paper proposal")
        if side == "buy" and round(fill_qty * fill_price, 2) > float(pf["cash"]) + 0.005:
            raise TicketError("simulated buy exceeds available INR cash; margin is disabled")
        limit_price = _f(order.get("limit_price"))
        if order.get("type") == "limit" and limit_price is not None:
            violates_limit = ((side == "buy" and fill_price > limit_price + 0.005) or
                              (side == "sell" and fill_price < limit_price - 0.005))
            if violates_limit:
                raise TicketError("simulated fill price violates the approved limit price")

        fill_order = dict(order)
        if quantity is not None:
            fill_order["qty"] = _str_num(fill_qty)
        else:
            fill_order["notional_inr"] = round(fill_qty * fill_price, 2)
        checker = risk_checker()
        try:
            rechecked = checker.check([fill_order], cfg, portfolio=pf,
                                      prices={rec["symbol"]: fill_price}, state=state,
                                      today=today, now=now)
        except checker.RiskError as exc:
            raise TicketError("cannot revalidate simulated fill risk: %s" % exc) from exc
        if rechecked["results"][0]["verdict"] != "PASS":
            reasons = "; ".join(rechecked["results"][0]["reasons"])
            raise TicketError("simulated fill would breach current risk limits: %s" % reasons)
        actual_loss = rechecked["results"][0].get("max_loss")
        if actual_loss is None:
            new.pop("max_loss", None)
        else:
            new["max_loss"] = actual_loss
        transaction_id = uuid.uuid4().hex
        new["transaction_id"] = transaction_id
        _apply_ledger_fill(pf, rec["symbol"], rec["side"], fill_qty, fill_price, today, transaction_id)
        new["filled_qty"], new["filled_price"] = fill_qty, fill_price
    state["orders"].append(new)
    if a.status == "filled":
        try:
            market.validate_paper_portfolio(pf, state)
        except market.MarketConfigError as exc:
            raise TicketError(str(exc)) from exc
        _commit_paper_transaction(a.portfolio, a.state, pf, state)
    else:
        write_json(a.state, state)
    print("Recorded local paper simulation %d as %s." % (a.index, new_status))
    if a.status == "filled":
        print("Updated the INR paper portfolio at %s." % a.portfolio)
    return 0


def _cmd_flatten(a):
    raw_cfg = read_json(a.config, "config", required=False) or {}
    try:
        cfg = market.validate_paper_config(raw_cfg)
    except market.MarketConfigError as exc:
        raise TicketError(str(exc)) from exc
    sym = a.symbol.strip().upper()
    now, today = _clock(a)
    state = load_state(a.state)
    pf = portfolio_state(a.portfolio, state)
    held = sum(_f(p.get("shares", p.get("qty"))) or 0 for p in pf.get("positions", [])
               if str(p.get("ticker") or p.get("symbol") or "").upper() == sym)
    qty = _f(a.qty) if a.qty is not None else held
    if qty is None or not math.isfinite(qty) or qty <= 0 or qty > held + 1e-9:
        raise TicketError("flatten quantity must be positive and no greater than the simulated %s holding (%s)"
                          % (sym, _str_num(held)))
    if not qty.is_integer():
        raise TicketError("NSE cash-equity flatten proposals must use whole shares")
    plan = read_json(a.plan, "plan", required=False) or {}
    flat_by = (plan.get("flat_by") if str(plan.get("symbol", "")).upper() == sym else None) \
        or cfg.get("flat_by") or "15:25"
    order = {"market": "NSE", "symbol": sym, "asset_class": "equity", "currency": "INR",
             "side": "sell", "qty": _str_num(qty),
             "type": "market", "time_in_force": "day",
             "why": "paper simulation flat by %s IST: closes the %s day trade before the close"
             % (flat_by, sym)}
    old = read_json(a.orders, "orders", required=False)
    replaced = len(old.get("orders", [])) if isinstance(old, dict) else 0
    doc = {"created_by": "trader-broker", "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "status": "proposed", "execution_mode": "paper_simulation", "currency": "INR",
           "market": "NSE",
           "initial_paper_capital": market.INITIAL_PAPER_CAPITAL,
           "note": "Local simulated paper order only. No broker or external execution is available.",
           "source": "ticket.py flatten %s on %s" % (sym, today), "orders": [order]}
    write_json(a.orders, doc)
    print("Flatten %s: %s (flat by %s IST)." % (sym, plain(order), flat_by))
    print("Wrote it to %s%s." % (a.orders, (" (it replaced %d earlier proposal%s)"
                                             % (replaced, "" if replaced == 1 else "s")) if replaced else ""))
    if a.qty is None:
        print("The quantity comes from the simulated INR paper portfolio.")
    print("Next:")
    print("  1. trader-risk: check.py. A sell that only closes what you hold is never blocked by the daily")
    print("     limits or the entry window.")
    print("  2. ticket.py show, then approve the local paper simulation.")
    return 0


def _cmd_log(a):
    state = load_state(a.state)
    now, today = _clock(a)
    rows = [r for r in state.get("orders", []) if a.all or rec_day(r) == today]
    if not rows:
        print("No decisions recorded%s." % ("" if a.all else " today"))
        return 1
    for r in rows:
        reply = (' reply "%s"' % r["reply"]) if r.get("reply") and r["status"] in ("approved", "declined") else ""
        loss = (" max loss %s" % _money(r["max_loss"])) \
            if r.get("max_loss") is not None and r["status"] == "simulated_filled" else ""
        idx = ("#%s" % r["index"]) if r.get("index") is not None else "  "
        print("%s  %s %-16s %s%s%s" % (r.get("at"), idx, r.get("status"), r.get("plain"), reply, loss))
    filled = sum(1 for r in rows if r.get("status") == "simulated_filled")
    print("%d simulated fill%s%s." % (filled, "" if filled == 1 else "s", "" if a.all else " today"))
    return 0


def _locked_paper_command(handler, has_portfolio=True):
    def run(a):
        portfolio_path = getattr(a, "portfolio", market.PAPER_PORTFOLIO_PATH)
        state_path = getattr(a, "state", market.PAPER_BROKER_STATE_PATH)
        if not has_portfolio:
            portfolio_path = market.PAPER_PORTFOLIO_PATH
        try:
            market.validate_paper_paths(portfolio_path, state_path)
        except market.MarketConfigError as exc:
            raise TicketError(str(exc)) from exc
        with _paper_state_lock(state_path):
            _recover_paper_transaction(portfolio_path, state_path)
            return handler(a)
    return run


cmd_show = _locked_paper_command(_cmd_show)
cmd_approve = _locked_paper_command(_cmd_approve)
cmd_decline = _locked_paper_command(_cmd_decline)
cmd_result = _locked_paper_command(_cmd_result)
cmd_flatten = _locked_paper_command(_cmd_flatten)
cmd_log = _locked_paper_command(_cmd_log, has_portfolio=False)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Local INR paper-order simulator (trader-broker).")
    sub = ap.add_subparsers(dest="cmd")

    def clock(p):
        p.add_argument("--now", help="pretend it is this IST time, e.g. \"2026-10-19 10:15\"")
        p.add_argument("--today", help="YYYY-MM-DD (default: today in IST)")

    def common(p):
        p.add_argument("--orders", default="trader/orders.json")
        p.add_argument("--config", default="trader/config.json")
        p.add_argument("--risk", default="trader/state/risk.json")
        p.add_argument("--state", default=market.PAPER_BROKER_STATE_PATH)
        p.add_argument("--portfolio", default=market.PAPER_PORTFOLIO_PATH)
        clock(p)

    p = sub.add_parser("show", help="render the tickets")
    common(p)
    p.add_argument("--index", type=int)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("approve", help="record the user's explicit yes for one order")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply", required=True, help="the user's reply, word for word")
    p = sub.add_parser("decline", help="record a no")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply")
    p = sub.add_parser("result", help="record a local paper simulation result")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--status", required=True, choices=["filled", "cancelled", "rejected"])
    p.add_argument("--note")
    p.add_argument("--filled-qty")
    p.add_argument("--filled-price")
    p = sub.add_parser("flatten", help="create a local simulated sell against held shares")
    p.add_argument("--symbol", required=True)
    p.add_argument("--qty", help="shares in the simulated portfolio (default: trader/portfolio.json)")
    p.add_argument("--orders", default="trader/orders.json", help="where the ticket is written")
    p.add_argument("--portfolio", default=market.PAPER_PORTFOLIO_PATH)
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--state", default=market.PAPER_BROKER_STATE_PATH)
    clock(p)
    p = sub.add_parser("log", help="today's decisions")
    p.add_argument("--state", default=market.PAPER_BROKER_STATE_PATH)
    clock(p)
    p.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"show": cmd_show, "approve": cmd_approve, "decline": cmd_decline, "result": cmd_result,
                "flatten": cmd_flatten, "log": cmd_log}[a.cmd](a)
    except TicketError as e:
        print("ticket.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""NSE market profile, configuration validation, and session clock utilities."""

import datetime
import hashlib
import json
import math
import os
import re
import sys
from datetime import timedelta, timezone


MARKET = "NSE"
CURRENCY = "INR"
TIMEZONE = "Asia/Kolkata"
IST = timezone(timedelta(hours=5, minutes=30), "IST")
SESSION_OPEN = datetime.time(9, 15)
SESSION_CLOSE = datetime.time(15, 30)
INITIAL_PAPER_CAPITAL = 1000
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
PAPER_PORTFOLIO_PATH = os.path.join(PROJECT_ROOT, "trader", "portfolio.json")
PAPER_BROKER_STATE_PATH = os.path.join(PROJECT_ROOT, "trader", "state", "broker.json")
ISOLATED_TEST_PATHS_ENV = "TRADER_TEST_ALLOW_ISOLATED_PAPER_PATHS"

DEFAULT_CONFIG = {
    "market": MARKET,
    "currency": CURRENCY,
    "timezone": TIMEZONE,
    "regular_session": {"open": "09:15", "close": "15:30"},
    "initial_paper_capital": INITIAL_PAPER_CAPITAL,
    "paper_trading_enabled": True,
    "live_trading_enabled": False,
    "margin_enabled": False,
    "short_selling_enabled": False,
    "fno_enabled": False,
}

_LOCKED_FALSE = (
    "live_trading_enabled",
    "margin_enabled",
    "short_selling_enabled",
    "fno_enabled",
)


class MarketConfigError(ValueError):
    """Raised when an NSE profile is invalid or enables a disabled capability."""


def isolated_test_paths_enabled():
    return os.environ.get(ISOLATED_TEST_PATHS_ENV) == "1" and "unittest" in sys.modules


def validate_paper_paths(portfolio_path, state_path=None):
    """Keep execution state in the one project portfolio unless tests opt into isolation."""
    if isolated_test_paths_enabled():
        return
    expected = ((portfolio_path, PAPER_PORTFOLIO_PATH, "portfolio"),
                (state_path, PAPER_BROKER_STATE_PATH, "broker state"))
    for path, canonical, label in expected:
        if path is not None and os.path.realpath(os.path.abspath(path)) != os.path.realpath(canonical):
            raise MarketConfigError("%s path must be the canonical project path: %s" % (label, canonical))


def validate_config(config):
    """Merge a partial config with safe NSE defaults and validate its invariants."""
    if not isinstance(config, dict):
        raise MarketConfigError("configuration must be a JSON object")

    normalized = dict(DEFAULT_CONFIG)
    normalized.update(config)
    normalized["regular_session"] = dict(DEFAULT_CONFIG["regular_session"])
    if "regular_session" in config:
        supplied = config["regular_session"]
        if not isinstance(supplied, dict):
            raise MarketConfigError("regular_session must be an object")
        normalized["regular_session"].update(supplied)

    for key, expected in (("market", MARKET), ("currency", CURRENCY), ("timezone", TIMEZONE)):
        if normalized.get(key) != expected:
            raise MarketConfigError("%s must be %s for this NSE-only profile" % (key, expected))

    if normalized["regular_session"] != DEFAULT_CONFIG["regular_session"]:
        raise MarketConfigError("NSE regular_session must be 09:15-15:30 IST")

    capital = normalized.get("initial_paper_capital")
    if isinstance(capital, bool) or not isinstance(capital, (int, float)) or capital != INITIAL_PAPER_CAPITAL:
        raise MarketConfigError("initial_paper_capital is fixed at INR %d" % INITIAL_PAPER_CAPITAL)

    if normalized.get("paper_trading_enabled") is not True:
        raise MarketConfigError("paper_trading_enabled must remain true")
    for key in _LOCKED_FALSE:
        if normalized.get(key) is not False:
            raise MarketConfigError("%s must remain false in the paper-only profile" % key)
    return normalized


_PAPER_DEFAULTS = {
    "market": MARKET,
    "timezone": TIMEZONE,
    "regular_session": DEFAULT_CONFIG["regular_session"],
    "initial_paper_capital": INITIAL_PAPER_CAPITAL,
    "currency": CURRENCY,
    "paper_trading_enabled": True,
    "live_trading_enabled": False,
    "margin_enabled": False,
    "short_selling_enabled": False,
    "fno_enabled": False,
    "allow_margin": False,
    "allow_short": False,
    "allow_options": False,
    "allow_futures": False,
    "allow_derivatives": False,
    "paper": True,
    "budget": INITIAL_PAPER_CAPITAL,
}

_PROHIBITED_CONFIG_KEYS = {
    "broker",
    "budget",
    "max_order_usd",
    "min_order_usd",
    "max_loss_per_trade_usd",
    "max_daily_loss_usd",
    "pdt_guard",
    "sec_user_agent",
    "broker_type",
    "broker_account",
    "live",
}

_PAPER_RULE_KEYS = {
    "cash_buffer_pct",
    "max_position_pct",
    "max_order_inr",
    "min_order_inr",
    "max_loss_per_trade_inr",
    "max_daily_loss_inr",
    "max_trades_per_day",
    "max_orders_per_day",
    "min_reward_risk",
    "require_stop",
    "no_entries_before",
    "no_entries_after",
    "flat_by",
    "fractional",
    "blocked",
}


def validate_paper_config(config):
    """Return one normalized INR-only paper config or reject unsafe overrides."""
    if not isinstance(config, dict):
        raise MarketConfigError("paper configuration must be a JSON object")
    if "broker" in config:
        raise MarketConfigError("external broker configuration is not supported; execution is simulated locally")
    for key in _PROHIBITED_CONFIG_KEYS & config.keys():
        if key == "budget" and config[key] == INITIAL_PAPER_CAPITAL:
            continue
        if key != "broker":
            raise MarketConfigError("%s is not a supported NSE paper setting" % key)
    unknown = config.keys() - _PAPER_DEFAULTS.keys() - _PAPER_RULE_KEYS - _PROHIBITED_CONFIG_KEYS
    if unknown:
        raise MarketConfigError("unsupported paper configuration key(s): %s" % ", ".join(sorted(unknown)))

    normalized = dict(_PAPER_DEFAULTS)
    normalized.update(config)
    for key, expected in (("market", MARKET), ("currency", CURRENCY), ("timezone", TIMEZONE)):
        if normalized.get(key) != expected:
            raise MarketConfigError("%s must be %s for this NSE-only paper profile" % (key, expected))
    if not isinstance(normalized["regular_session"], dict) or normalized["regular_session"] != DEFAULT_CONFIG[
            "regular_session"]:
        raise MarketConfigError("NSE regular_session must be 09:15-15:30 IST")
    capital = normalized.get("initial_paper_capital")
    if isinstance(capital, bool) or not isinstance(capital, (int, float)) or capital != INITIAL_PAPER_CAPITAL:
        raise MarketConfigError("initial_paper_capital is fixed at INR %d" % INITIAL_PAPER_CAPITAL)
    if normalized.get("budget") != INITIAL_PAPER_CAPITAL:
        raise MarketConfigError("starting paper budget is fixed at INR %d" % INITIAL_PAPER_CAPITAL)
    for key, expected in _PAPER_DEFAULTS.items():
        if key in ("budget", "regular_session", "market", "timezone", "currency",
                   "initial_paper_capital"):
            continue
        if normalized.get(key) is not expected:
            raise MarketConfigError("%s must remain %s for paper-only execution" % (key, expected))
    for key in ("allow_fno", "futures_enabled", "derivatives_enabled", "options_enabled"):
        if normalized.get(key) not in (None, False):
            raise MarketConfigError("%s is disabled for this paper profile" % key)
    return normalized


def new_paper_portfolio():
    """Create the canonical simulated account, funded only with initial INR capital."""
    return {
        "market": MARKET,
        "currency": CURRENCY,
        "initial_capital": INITIAL_PAPER_CAPITAL,
        "cash": float(INITIAL_PAPER_CAPITAL),
        "positions": [],
        "transactions": [],
    }


def fingerprint_json(value):
    """Stable digest for local risk and paper-ledger snapshots."""
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise MarketConfigError("state contains values that cannot be safely fingerprinted") from exc
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def validate_paper_order_size(order):
    """Return one validated whole-share quantity or positive INR notional."""
    if not isinstance(order, dict):
        raise MarketConfigError("proposal must be an object")
    qty = order.get("qty")
    notional = order.get("notional_inr")
    if (qty is None) == (notional is None):
        raise MarketConfigError("give exactly one of qty or notional_inr")
    if qty is not None:
        if isinstance(qty, bool):
            raise MarketConfigError("qty must be a finite positive whole-share quantity")
        try:
            quantity = float(qty)
        except (TypeError, ValueError, OverflowError) as exc:
            raise MarketConfigError("qty must be a finite positive whole-share quantity") from exc
        if not math.isfinite(quantity) or quantity <= 0 or not quantity.is_integer():
            raise MarketConfigError("qty must be a finite positive whole-share quantity")
        return quantity, None
    if isinstance(notional, bool):
        raise MarketConfigError("notional_inr must be a finite positive amount")
    try:
        amount = float(notional)
    except (TypeError, ValueError, OverflowError) as exc:
        raise MarketConfigError("notional_inr must be a finite positive amount") from exc
    if not math.isfinite(amount) or amount <= 0:
        raise MarketConfigError("notional_inr must be a finite positive amount")
    return None, amount


def validate_paper_portfolio(portfolio, broker_state=None):
    """Validate persisted portfolio currency and fixed starting-capital provenance."""
    if not isinstance(portfolio, dict):
        raise MarketConfigError("paper portfolio must be a JSON object")
    if portfolio.get("market") != MARKET:
        raise MarketConfigError("paper portfolio market must be NSE")
    if portfolio.get("currency") != CURRENCY:
        raise MarketConfigError("paper portfolio currency must be INR")
    capital = portfolio.get("initial_capital")
    if isinstance(capital, bool) or not isinstance(capital, (int, float)) or capital != INITIAL_PAPER_CAPITAL:
        raise MarketConfigError("paper portfolio initial_capital must be INR %d" % INITIAL_PAPER_CAPITAL)
    cash = portfolio.get("cash")
    if isinstance(cash, bool) or not isinstance(cash, (int, float)) or not math.isfinite(cash) or cash < 0:
        raise MarketConfigError("paper portfolio cash must be a finite non-negative INR amount")
    positions = portfolio.get("positions")
    transactions = portfolio.get("transactions")
    if not isinstance(positions, list):
        raise MarketConfigError("paper portfolio positions must be a list")
    if transactions is None:
        if cash != INITIAL_PAPER_CAPITAL or positions:
            raise MarketConfigError("paper portfolio needs simulated transaction history to verify its balance")
        transactions = []
    if not isinstance(transactions, list):
        raise MarketConfigError("paper portfolio transactions must be a list")

    expected_cash = float(INITIAL_PAPER_CAPITAL)
    expected_positions = {}
    transaction_ids = set()
    for index, transaction in enumerate(transactions):
        if not isinstance(transaction, dict):
            raise MarketConfigError("paper transaction %d must be an object" % index)
        transaction_id = transaction.get("transaction_id")
        if (not isinstance(transaction_id, str) or not re.fullmatch(r"[0-9a-f]{32}", transaction_id)
                or transaction_id in transaction_ids):
            raise MarketConfigError("paper transaction %d needs a unique transaction identifier" % index)
        transaction_ids.add(transaction_id)
        symbol = transaction.get("symbol")
        side = transaction.get("side")
        date = transaction.get("date")
        if not isinstance(symbol, str) or not symbol.strip() or symbol != symbol.strip().upper():
            raise MarketConfigError("paper transaction %d needs an uppercase symbol" % index)
        if side not in ("buy", "sell"):
            raise MarketConfigError("paper transaction %d side must be buy or sell" % index)
        try:
            if not isinstance(date, str) or datetime.date.fromisoformat(date).isoformat() != date:
                raise ValueError
        except ValueError as exc:
            raise MarketConfigError("paper transaction %d needs an ISO date" % index) from exc
        qty = transaction.get("qty")
        price = transaction.get("price")
        if (isinstance(qty, bool) or not isinstance(qty, (int, float)) or
                not math.isfinite(qty) or qty <= 0 or not float(qty).is_integer()):
            raise MarketConfigError("paper transaction %d quantity must be finite positive whole shares" % index)
        if (isinstance(price, bool) or not isinstance(price, (int, float)) or
                not math.isfinite(price) or price <= 0):
            raise MarketConfigError("paper transaction %d price must be a finite positive INR amount" % index)
        amount = round(qty * price, 2)
        position = expected_positions.setdefault(symbol, {"shares": 0.0, "lots": []})
        if side == "buy":
            if amount > expected_cash + 0.005:
                raise MarketConfigError("paper transaction %d exceeds available INR cash" % index)
            expected_cash = round(expected_cash - amount, 2)
            position["shares"] = round(position["shares"] + qty, 6)
            position["lots"].append({"date": date, "shares": float(qty), "cost": amount})
        else:
            if position["shares"] + 1e-9 < qty:
                raise MarketConfigError("paper transaction %d sells more shares than were held" % index)
            expected_cash = round(expected_cash + amount, 2)
            left = float(qty)
            for lot in sorted(position["lots"], key=lambda item: item["date"]):
                if left <= 1e-9:
                    break
                take = min(left, lot["shares"])
                per_share = lot["cost"] / lot["shares"] if lot["shares"] else 0
                lot["cost"] = round(lot["cost"] - per_share * take, 2)
                lot["shares"] = round(lot["shares"] - take, 6)
                left -= take
            position["lots"] = [lot for lot in position["lots"] if lot["shares"] > 1e-9]
            position["shares"] = round(position["shares"] - qty, 6)
            if position["shares"] <= 1e-9:
                expected_positions.pop(symbol)

    if abs(float(cash) - expected_cash) > 0.005:
        raise MarketConfigError("paper portfolio cash does not match its simulated transaction history")
    actual_positions = {}
    for index, position in enumerate(positions):
        if not isinstance(position, dict):
            raise MarketConfigError("paper position %d must be an object" % index)
        symbol = position.get("ticker") or position.get("symbol")
        if (not isinstance(symbol, str) or not symbol.strip() or
                symbol != symbol.strip().upper() or symbol in actual_positions):
            raise MarketConfigError("paper position %d needs a unique uppercase ticker" % index)
        shares = position.get("shares", position.get("qty"))
        if (isinstance(shares, bool) or not isinstance(shares, (int, float)) or
                not math.isfinite(shares) or shares <= 0 or not float(shares).is_integer()):
            raise MarketConfigError("paper position %s shares must be finite positive whole shares" % symbol)
        lots = position.get("lots")
        if not isinstance(lots, list):
            raise MarketConfigError("paper position %s needs recorded cost-basis lots" % symbol)
        checked_lots = []
        for lot in lots:
            if not isinstance(lot, dict):
                raise MarketConfigError("paper position %s has an invalid lot" % symbol)
            lot_shares, lot_cost, lot_date = lot.get("shares"), lot.get("cost"), lot.get("date")
            if (isinstance(lot_shares, bool) or not isinstance(lot_shares, (int, float)) or
                    not math.isfinite(lot_shares) or lot_shares <= 0 or
                    isinstance(lot_cost, bool) or not isinstance(lot_cost, (int, float)) or
                    not math.isfinite(lot_cost) or lot_cost < 0 or
                    not isinstance(lot_date, str)):
                raise MarketConfigError("paper position %s has an invalid lot" % symbol)
            checked_lots.append({"date": lot_date, "shares": float(lot_shares), "cost": float(lot_cost)})
        actual_positions[symbol] = {"shares": float(shares), "lots": checked_lots}

    if actual_positions.keys() != expected_positions.keys():
        raise MarketConfigError("paper portfolio holdings do not match its simulated transaction history")
    for symbol, expected in expected_positions.items():
        actual = actual_positions[symbol]
        if abs(actual["shares"] - expected["shares"]) > 1e-6:
            raise MarketConfigError("paper portfolio shares for %s do not match its simulated transaction history"
                                    % symbol)
        actual_lots = sorted(actual["lots"], key=lambda item: item["date"])
        expected_lots = sorted(expected["lots"], key=lambda item: item["date"])
        if len(actual_lots) != len(expected_lots):
            raise MarketConfigError("paper portfolio lots for %s do not match its simulated transaction history"
                                    % symbol)
        for actual_lot, expected_lot in zip(actual_lots, expected_lots):
            if (actual_lot["date"] != expected_lot["date"] or
                    abs(actual_lot["shares"] - expected_lot["shares"]) > 1e-6 or
                    abs(actual_lot["cost"] - expected_lot["cost"]) > 0.005):
                raise MarketConfigError("paper portfolio lots for %s do not match its simulated transaction history"
                                        % symbol)
    if broker_state is not None:
        if not isinstance(broker_state, dict) or not isinstance(broker_state.get("orders", []), list):
            raise MarketConfigError("broker state must contain a simulated orders list")
        if any(not isinstance(record, dict) for record in broker_state.get("orders", [])):
            raise MarketConfigError("broker state orders must be objects")
        fills = [record for record in broker_state.get("orders", [])
                 if record.get("status") == "simulated_filled"]
        recorded = []
        for index, record in enumerate(fills):
            symbol = record.get("symbol")
            side = record.get("side")
            date = record.get("date") or str(record.get("at", ""))[:10]
            qty, price = record.get("filled_qty"), record.get("filled_price")
            if (record.get("market") != MARKET or record.get("currency") != CURRENCY or
                    record.get("execution_mode") != "paper_simulation" or
                    not isinstance(symbol, str) or side not in ("buy", "sell") or
                    isinstance(qty, bool) or not isinstance(qty, (int, float)) or
                    isinstance(price, bool) or not isinstance(price, (int, float))):
                raise MarketConfigError("simulated broker fill %d is missing valid fill details" % index)
            recorded.append({
                "transaction_id": record.get("transaction_id"),
                "date": date, "symbol": symbol.strip().upper(), "side": side,
                "qty": float(qty), "price": float(price),
            })
        canonical_transactions = [{
            "transaction_id": transaction["transaction_id"],
            "date": transaction["date"], "symbol": transaction["symbol"],
            "side": transaction["side"], "qty": float(transaction["qty"]),
            "price": float(transaction["price"]),
        } for transaction in transactions]
        if fingerprint_json(recorded) != fingerprint_json(canonical_transactions):
            raise MarketConfigError("paper portfolio transactions do not match recorded simulated broker fills")
    return portfolio


def validate_price_document(document):
    """Require explicit market and currency tags before using prices in INR workflows."""
    if not isinstance(document, dict):
        raise MarketConfigError("price data must be an NSE/INR JSON object")
    if document.get("market") != MARKET:
        raise MarketConfigError("price data market must be NSE")
    if document.get("currency") != CURRENCY:
        raise MarketConfigError("price data currency must be INR")
    prices = document.get("prices")
    if not isinstance(prices, dict):
        raise MarketConfigError("price data must contain a prices object")
    for symbol, value in prices.items():
        try:
            price = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise MarketConfigError("price for %s must be a positive finite INR value" % symbol) from exc
        if isinstance(value, bool) or not math.isfinite(price) or price <= 0:
            raise MarketConfigError("price for %s must be a positive finite INR value" % symbol)
    return document


def load_config(path):
    """Load and validate JSON configuration, surfacing file and parse errors."""
    if not path or not os.path.isfile(path):
        raise MarketConfigError("no market configuration file at %s" % path)
    try:
        with open(path, encoding="utf-8") as fh:
            config = json.load(fh)
    except (OSError, ValueError) as exc:
        raise MarketConfigError("%s is not valid JSON: %s" % (path, exc))
    return validate_config(config)


def to_ist(value):
    """Convert a datetime to IST; naive datetimes are treated as UTC."""
    if not isinstance(value, datetime.datetime):
        raise TypeError("value must be a datetime")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(IST)


def to_ist_naive(value):
    """Convert to IST wall time without tzinfo for existing bar calculations."""
    return to_ist(value).replace(tzinfo=None)


def to_utc(value):
    """Convert a datetime to naive UTC; naive datetimes are interpreted as IST."""
    if not isinstance(value, datetime.datetime):
        raise TypeError("value must be a datetime")
    if value.tzinfo is None:
        value = value.replace(tzinfo=IST)
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def parse_market_datetime(text, now=None):
    """Parse ISO datetime text; offset-free text is interpreted as IST.

    A time-only value uses today's IST date. ``None`` returns the current time
    in IST, or the supplied aware ``now`` value.
    """
    if text is None:
        return to_ist(now) if now is not None else datetime.datetime.now(IST)
    raw = str(text).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    if len(raw) == 5 and raw[2] == ":":
        today = to_ist(now).date() if now is not None else datetime.datetime.now(IST).date()
        raw = "%sT%s" % (today.isoformat(), raw)
    try:
        parsed = datetime.datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("time must be ISO format, with offset-free values interpreted as IST") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed.astimezone(IST)


def parse_market_utc(text, now=None):
    """Parse market-local input and return naive UTC for existing serializers."""
    return to_utc(parse_market_datetime(text, now=now))


def is_trading_weekday(day):
    """Whether a date is Monday-Friday; NSE holidays are not yet modeled."""
    return day.weekday() < 5


def calendar_warning(day):
    """Return a warning because the NSE holiday/special-session calendar is absent."""
    if is_trading_weekday(day):
        return "NSE holiday calendar unavailable; weekday session status may be wrong on exchange holidays."
    return None


def session_bounds(day):
    """Return the weekday regular-session bounds in IST, or None on weekends.

    Exchange holidays and special sessions require a maintained NSE calendar
    and are intentionally not inferred here.
    """
    if not is_trading_weekday(day):
        return None
    start = datetime.datetime.combine(day, SESSION_OPEN, IST)
    end = datetime.datetime.combine(day, SESSION_CLOSE, IST)
    return start, end


def is_in_session(value):
    """True during 09:15 inclusive through 15:30 exclusive on weekdays."""
    local = to_ist(value)
    bounds = session_bounds(local.date())
    return bool(bounds and bounds[0] <= local < bounds[1])


def session_status(value):
    """Describe the regular weekday session at an instant in IST."""
    local = to_ist(value)
    bounds = session_bounds(local.date())
    result = {
        "market": MARKET,
        "currency": CURRENCY,
        "timezone": TIMEZONE,
        "now": local.isoformat(),
        "date": local.date().isoformat(),
        "opens": SESSION_OPEN.strftime("%H:%M"),
        "closes": SESSION_CLOSE.strftime("%H:%M"),
        "open": False,
        "holiday_calendar_available": False,
    }
    if bounds is None:
        result["reason"] = "weekend"
    elif local < bounds[0]:
        result["reason"] = "before the open"
    elif local >= bounds[1]:
        result["reason"] = "after the close"
    else:
        result["open"] = True
        result["reason"] = "regular session"
    return result

---
name: trader-risk
description: >-
  NSE paper-trade risk checker. Validates local INR cash-equity proposals
  against the fixed INR 1,000 starting-capital profile, shared simulated
  portfolio, order and position limits, stop, reward-to-risk, daily risk and
  IST session. Rejects non-INR proposals and derivatives. It has no broker or
  external execution path; a PASS only allows trader-broker to display a
  local simulation ticket. Use after trader-budget and before trader-broker.
argument-hint: "[path to orders.json]"
---

# trader-risk

The risk checker validates every local proposal before a paper simulation.
It reads the configuration, simulated portfolio, optional prices and local
simulation history. It writes PASS or BLOCK results with a fingerprint of
each exact proposal. trader-broker will not show an order as ready unless the
same proposal passed today.

The account starts with exactly **₹1,000** in the shared central profile.
Portfolio records must retain `currency: INR` and `initial_capital: 1000`.
Paper trading is mandatory. Live trading, margin, short selling, options,
futures and F&O are disabled and cannot be enabled through configuration.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/check.py"                          # check local proposals
python3 "${CLAUDE_SKILL_DIR}/check.py" --json
python3 "${CLAUDE_SKILL_DIR}/check.py" --no-write               # do not record results
python3 "${CLAUDE_SKILL_DIR}/check.py" --now "2026-10-19 10:15" # pin IST time
```

## What it reads and writes

| File | Purpose |
| --- | --- |
| `trader/orders.json` | Local proposals from trader-budget or trader-broker flatten |
| `trader/config.json` | INR limits; unsafe settings fail validation |
| `trader/portfolio.json` | Shared simulated cash and positions |
| `trader/prices.json` | Optional prices tagged `market: NSE` and `currency: INR`; untagged/legacy USD quotes are rejected |
| `trader/state/broker.json` | Local simulated results used for daily limits |
| `trader/state/risk.json` | Exact-proposal PASS/BLOCK records |

Risk checks use the canonical project portfolio and broker-state paths.
Historical `--now` / `--today` values can inspect or test past sessions, but
cannot authorize a real-time simulated fill.

If the portfolio is missing, the checker starts from the central INR 1,000.
An existing portfolio without canonical INR and starting-capital metadata is
rejected. Portfolio cash, not a configurable budget, limits buys.
Only explicitly tagged NSE/INR prices can affect risk checks; legacy alerts
quotes are not approved paper-trading prices.

## Checks

Only NSE cash-equity proposals with `asset_class: equity` and `currency: INR`
are accepted. Order quantity or INR notional must be present, the order type
and time-in-force must be supported, and bracket proposals must have valid
stop and target prices. Option-like and futures-like symbols are rejected.

For entries, the checker also enforces:

- blocked ticker list, minimum and maximum order, and maximum position size;
- shared portfolio cash and configured cash buffer; margin is not available;
- required stop, maximum loss per trade and minimum reward:risk;
- maximum simulated entries, orders and daily stop-loss exposure;
- no duplicate entry for a symbol and side;
- configured entry cutoff and NSE regular session, 09:15–15:30 Asia/Kolkata.

The market session is shared through `trader_market.py`; it does not depend
on the computer's timezone or US daylight-saving rules. Weekdays are not a
holiday calendar: the checker warns that NSE holiday and special-session
information is unavailable. It does not claim that a weekday is an exchange
trading day.

A fresh price can raise the entry used for risk calculations when it is above
the plan entry. Stale prices are not used to increase confidence or reduce
measured risk. The full planned stop loss of simulated entries counts against
the daily risk limit.

An exit that only reduces an existing position is not blocked by entry-only
limits or the configured entry cutoff. A sell exceeding held shares is always
blocked; short selling is prohibited.

## Workflow

1. If there is a relevant fresh, explicitly tagged NSE/INR quote in
   `trader/prices.json`, use it as an input to the risk check. No market-data
   provider is configured by this paper-only phase.
2. Run `check.py`. Exit code 0 means every proposal passed; 1 means at least
   one was blocked.
3. Tell the user the outcome and reasons. A PASS is not a recommendation or
   approval to trade.
4. If any proposal field changes, rerun the check. trader-broker requires an
   exact fingerprint match and a same-day risk result.
5. Before recording any local simulation, ask the user for an explicit yes
   for that single proposal. No external order is sent.

## Safety

- Education and tooling, not financial advice.
- A PASS means only that the local paper proposal passed these checks.
- Never edit a proposal or weaken a limit to make it pass.
- Never imply that a paper simulation reached an exchange or broker.
- Do not add a broker connector or invoke any external order-placement tool.
- Live trading, margin, short selling, options, futures and F&O remain
  disabled.

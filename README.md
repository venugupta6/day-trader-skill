# The Day Trader skill

NSE-only paper-trading project. Phase 1 establishes the market profile,
reusable IST session utilities and a fixed ₹1,000 starting capital. No live
trading or broker integration is available.

## NSE paper-trading profile

[trader_market.py](./trader_market.py) is the central profile and shared
market/session utility. It fixes the market to NSE, currency to INR, timezone
to Asia/Kolkata, and regular hours to 09:15–15:30 IST. Paper trading is
mandatory; live trading, margin, short selling, options, futures and F&O are
disabled.

The local sizing, risk and simulated-broker workflows use one INR portfolio
ledger. Its initial capital is exactly ₹1,000 and cannot be increased by a
configuration override. The simulator does not connect to a real account,
exchange or broker, and it does not send orders.

NSE holiday and special-session calendars are not implemented. Weekday
session checks warn that a holiday may be present; they do not claim a
weekday is an exchange trading day.

This is an early paper-trading foundation, not a production-ready NSE
trading system. NSE market-data and instrument integrations are not part of
this phase. Existing scanner, news, fundamentals, and other strategy modules
may retain legacy market-specific assumptions; they are not validated as NSE
data sources and must not be used to authorize a paper order. News and
fundamental integrations are outside the current scope.

## Paper workflow

```text
trader-exit plan -> trader-budget size -> trader-risk PASS/BLOCK
                 -> trader-broker local approval and simulated fill
```

The risk checker validates the exact INR equity proposal and the current
simulated ledger before the local ticket can be approved. A PASS is not a
recommendation. An explicit yes records a local simulation only; nothing is
sent externally.

## Skills

| Skill | Role in this project |
| --- | --- |
| `/trader-scanner` | Legacy strategy scanner; not an NSE data integration |
| `/trader-news` | Legacy news workflow; not part of NSE paper execution |
| `/trader-entry` | Entry timing and strategy calculations |
| `/trader-exit` | Stop, target and exit planning |
| `/trader-timemachine` | Historical strategy simulation |
| `/trader-budget` | INR position sizing with the fixed paper capital |
| `/trader-risk` | NSE session and paper proposal checks |
| `/trader-broker` | Local-only paper approval and fill simulation |
| `/trader-alerts` | Local price/plan alerts; no broker actions |
| `/trader-analyst` | Legacy fundamental analysis; outside NSE integration scope |
| `/trader-pelosi` | Legacy filings tracker; outside NSE execution scope |

Skills outside the paper workflow are not evidence of NSE support. Their
providers and assumptions require separate review before any future use.

## Install

Paste this into Claude:

```
https://github.com/Jakeschincariol/day-trader-skill

install skill
```

Or install the plugin in Claude Code:

```
/plugin marketplace add Jakeschincariol/day-trader-skill
/plugin install day-trader-skill@day-trader-skill
```

The tools require Python 3.8 or newer and use the standard library.

## Local commands

```bash
python3 trader-budget/size.py --write
python3 trader-risk/check.py
python3 trader-broker/ticket.py show
python3 -m unittest discover -s tests -v
```

Commands create or validate local paper files. The broker skill cannot call
live order-placement tools. A missing portfolio starts at ₹1,000; an existing
portfolio must preserve its INR currency and fixed starting-capital metadata.

## Fine print

**Education and tooling, not financial advice.** Strategy calculations and
historical simulations do not predict future results.

**Paper only.** The current execution path is local simulation. There is no
live broker, Zerodha, Alpaca or other order-placement integration.

**Prices and calendars.** No NSE market-data provider or holiday calendar is
implemented in this phase. A weekday session warning is not confirmation
that the exchange is open. Price documents used by sizing or risk must carry
`market: NSE` and `currency: INR`; legacy quote files are rejected.

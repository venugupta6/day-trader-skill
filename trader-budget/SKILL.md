---
name: trader-budget
description: >-
  NSE paper-trade position sizing. Sizes an equity plan from trader-exit using
  the centrally fixed INR 1,000 starting capital, simulated portfolio cash,
  position cap, order cap, cash buffer and maximum loss. Writes local INR
  paper proposals only. Configuration cannot increase starting capital or
  enable live trading, margin, short selling, options or futures. Use after
  trader-exit creates a plan and before trader-risk checks the exact proposal.
argument-hint: "[optional INR 1,000 budget]"
---

# trader-budget

This tool sizes long NSE cash-equity paper trades. It uses the trade plan
(entry, stop and target), applies the configuration limits, and writes a
local proposal. It does not place or schedule orders. Only the local
trader-broker simulator can record an approved paper result.

The starting paper capital is fixed at **₹1,000** in `trader_market.py`.
Configuration overrides cannot raise it. After simulated fills, the shared
portfolio ledger's available cash may be lower; new proposals use that cash.
The paper profile is INR-only and permanently disables live trading, margin,
short selling, options and futures.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py"                       # size trader/plan.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --write               # write a local proposal
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit --write       # limit at the plan entry
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit 80.00 --json  # limit at INR 80
python3 "${CLAUDE_SKILL_DIR}/size.py" --weights EXAMPLE=40,DEMO=60
```

`--budget` is accepted only when equal to ₹1,000. `--now` accepts an IST
timestamp; offset-free timestamps mean Asia/Kolkata time.
The CLI uses the canonical project portfolio and broker-state paths; alternate
paths are rejected outside isolated tests.

## Files

| File | Purpose |
| --- | --- |
| `trader/config.json` | INR risk rules based on `config.example.json` |
| `trader/plan.json` | Entry, stop, target and setup from trader-exit |
| `trader/prices.json` | Optional fresh price tagged `market: NSE` and `currency: INR`; legacy quote files are rejected |
| `trader/portfolio.json` | Shared simulated INR cash and holdings |
| `trader/orders.json` | Local proposal written with `--write` |

If a portfolio exists, it must identify `currency: INR` and
`initial_capital: 1000`. An unmarked or inconsistent ledger is rejected.
Without a ledger, sizing starts from the central INR 1,000 capital and applies
the configured cash buffer.
Only explicitly tagged NSE/INR prices can affect sizing; the legacy alerts
quote output is not an approved paper-trading price source.

## Sizing

For a long trade, the number of whole shares is the smallest of:

| Limit | Calculation |
| --- | --- |
| Maximum loss | `max_loss_per_trade_inr / (entry - stop)` |
| Position cap | `₹1,000 x max_position_pct / entry` |
| Maximum order | `max_order_inr / entry` |
| Available cash | Ledger cash less the configured cash buffer, divided by entry |

For a limit order, sizing uses its limit. For a market proposal, it uses the
plan entry or a fresh price when that price is higher. A stale price does not
raise or lower the reference price. The stop must be below entry and the
target above entry for a long. Reward:risk must meet `min_reward_risk`.

No proposal is written when sizing yields zero shares, the ticker is blocked,
the stop or target is invalid, the plan is for another day, the order is
under its configured minimum, or reward:risk is too small. Short plans are
rejected.

## Example

Illustrative inputs only: a hypothetical NSE equity at ₹80, with a ₹74.14
stop and ₹85.86 target, gives ₹5.86 risk per share. With a ₹50 per-trade
maximum loss, that limit allows 8 shares. Their ₹640 cost is within the
₹750 position cap and ₹900 maximum investable amount after a 10% cash buffer.
The maximum loss at the stop is ₹46.88. These numbers illustrate arithmetic;
they are not quotes, a recommendation, or a prediction.

The proposal includes the NSE equity class, INR currency, quantity, order
type, day time-in-force, stop and target. trader-risk must approve that exact
proposal before it can be shown as ready by trader-broker.

## Weights mode

`--weights EXAMPLE=40,DEMO=60` or `--targets FILE` splits no more than the
fixed starting capital across symbols. It observes available ledger cash,
cash buffer, position cap, minimum order and whole-share prices when enabled.
Weights mode creates local buy proposals; it is not a way to increase
capital or bypass validation. Because the proposals have no stop, trader-risk
blocks them when `require_stop` is true. Do not disable that safety rule.

## Safety

- The capital limit is centrally fixed at ₹1,000; never ask for or imply a
  larger paper budget.
- Report every limit and which one determines the share count.
- A stop is not a guarantee of a particular fill or loss.
- Do not describe a proposal as an order sent to an exchange or broker.
- Require trader-risk to check the proposal, then ask for explicit user
  approval (a clear yes for that one proposal) before a local paper simulation.
- This is education and tooling, not financial advice. A risk PASS is not a
  recommendation.
- Never enable live trading, margin, short selling, options, futures or F&O.

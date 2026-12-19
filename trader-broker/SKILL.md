---
name: trader-broker
description: >-
  Local NSE paper-order simulator. Reviews an INR proposal that passed the
  paper risk check, records the user's explicit yes or no, creates simulated
  fills, updates the shared INR 1,000-starting-capital portfolio ledger, and
  records local decisions. It has no broker connector, external execution,
  order-placement tool instructions, live trading, margin, short selling,
  options or futures. Use only for a local paper simulation after
  /trader-risk has checked the exact proposal.
argument-hint: "[order number]"
---

# trader-broker

This skill works only with local paper files. It cannot connect to a broker,
send an order, read a real account, or cancel a real order. An approval means
approval to record a local simulation; it never authorizes external execution.

The paper account starts with exactly **₹1,000**. Its persisted ledger must
identify `currency: INR` and `initial_capital: 1000`. Existing portfolios
without this metadata or transaction identifiers are rejected rather than
treated as funded accounts. Use only the canonical project portfolio and
broker-state files; alternate paths are reserved for isolated tests.

## Commands

```bash
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show --index 1 --json
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes"
python3 "${CLAUDE_SKILL_DIR}/ticket.py" result --index 1 --status filled \
  --filled-qty 2 --filled-price 364.20
python3 "${CLAUDE_SKILL_DIR}/ticket.py" flatten --symbol NSECO
python3 "${CLAUDE_SKILL_DIR}/ticket.py" log
```

`show` displays the local proposal and requires a current risk-check PASS for
that exact proposal. `approve` records one explicit user yes; it does not call
anything outside this process. `result --status filled` records a simulated
fill only, bounded by the approved quantity, current cash, and shares held.
The fill price is entered as INR. Approvals and fills use the actual IST date
and clock; `--today` or `--now` cannot make a historical approval executable.

`flatten` creates a local sell proposal only for shares present in the
simulated portfolio. It cannot read broker positions. The sell still requires
a risk check and explicit approval before a simulated fill.

## Local state

| File | Purpose |
| --- | --- |
| `trader/orders.json` | Local paper proposals from trader-budget or `flatten` |
| `trader/state/risk.json` | Exact-proposal validation from trader-risk |
| `trader/state/broker.json` | Local approvals and simulated results |
| `trader/portfolio.json` | Shared INR cash, holdings, and cost-basis lots |

When no portfolio exists, the simulator initializes it from the central
`INITIAL_PAPER_CAPITAL` constant. It never uses config to raise that amount.
The portfolio records the fixed initial capital and INR currency across
subsequent simulated fills. Fill records and ledger transactions share a
unique transaction identifier. Fill commits are serialized and use a local
recovery journal so a partial portfolio/state write is recovered before the
next command proceeds.

Purchases that exceed available cash are refused. Margin is always disabled.
Sales exceeding held shares are refused. Short sales are always disabled.
Derivative and option asset classes are always refused.

The modules do not import a broker SDK, issue HTTP requests, or construct
connector-specific order arguments. There is no `fill` shortcut: the simulated
result command requires an approval record for the exact risk-checked proposal.
No background or scheduled process places or simulates an order.

## Safety limits

- The paper-only configuration must retain INR and the fixed ₹1,000 starting
  capital.
- Configurations enabling live trading, margin, short selling, options, or
  futures are rejected.
- Legacy broker selectors and USD-denominated limit fields are rejected.
- A simulated buy cannot make cash negative.
- A simulated sell cannot exceed the recorded position.
- A fill cannot exceed the quantity approved in the proposal.
- Portfolio records without the canonical capital and currency metadata fail
  closed and require deliberate local migration.

Every decision is local and reversible only by editing local simulation
records; it has no effect on a real account. This is education and tooling,
not financial advice. A risk PASS is not a recommendation. Ask the user
before recording a paper simulation, and do not imply that anything was sent
to a market.

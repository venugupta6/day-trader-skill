---
name: trader-exit
description: >-
  Exit Planner. Sets your stop and your target before you enter, so you know
  when to get out. Reads the entry from trader-entry (or a price you give),
  puts the stop at the opening-range midpoint by default (or the range low,
  your price, a percent, or a multiple of the ATR), rounds it down to the
  cent, and sets the target at 2R (or 1R, or your price). Refuses a stop at or
  above the entry, a target at or below it, or a stop too tight to survive the
  spread, and says why. Writes trader/plan.json for the Time Machine, the
  Budget Manager and Price Alerts. Long side only. Use when the user says
  "where's my stop", "set my stop and target", "plan the exit", "when do I get
  out", "stop loss", "what's my R", "risk reward", or right after
  /trader-entry triggers, before /trader-timemachine.
argument-hint: "[--stop or-mid|or-low|price:X|pct:X|atr:K] [--target 2R|1R|price:X]"
---

# trader-exit

> **NSE Phase 1 status:** session boundaries use 09:15–15:30 IST. NSE
> holidays and special sessions are not modeled and are explicitly warned
> about. Yahoo data and the US-symbol example below are legacy, not validated
> NSE market data.

The Exit Planner decides how a trade ends before it starts. The stop is where
the setup has failed. The target is where you take what you came for. Both
are set BEFORE the entry, written down and handed on, so nobody has to decide
anything in the middle of a fast move. A stop is a plan, not a guarantee: a
gap or a fast market can fill past it. Day trading loses most people money,
and a neat plan does not change that.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan                          # trader/entry.json: midpoint stop, 2R target
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop or-mid --target 1R --write
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop atr:1.5 --offline NSECO.json # verified NSE/INR bars
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol NSECO --market NSE --currency INR \
  --entry 80 --or-high 79 --or-low 75 --date 2026-10-19
python3 "${CLAUDE_SKILL_DIR}/exit.py" show                          # the current trader/plan.json
```

For a manual plan, `--market NSE` and `--currency INR` are required and the
prices must be verified NSE values in rupees. Legacy entry files without
those fields are refused. Other flags: `--flat-by 15:25`, `--json`,
`--now "2026-10-19 10:15"` (IST),
`--entry PRICE` with a waiting entry.json to plan ahead, `--setup
level`, `--offline FILE` (a saved NSE/INR chart JSON for an ATR stop).

## What it reads and writes

| file | what |
| --- | --- |
| `trader/entry.json` | the trigger from trader-entry: symbol, entry price, time, bar, opening range |
| `trader/config.json` | `flat_by` (15:25 IST) and `min_reward_risk` (1.0: a note here, trader-risk enforces it) |
| Offline chart | only for an `atr:K` stop: must identify an NSE equity and INR; legacy Yahoo/US charts are refused |
| `trader/plan.json` | with `--write`: entry, stop and its rule, target and its R, risk a share, reward:risk, flat by. trader-timemachine, trader-budget and trader-alerts read it |

## Stops and targets

| stop | where it goes |
| --- | --- |
| `or-mid` | the opening-range midpoint (the default for an opening-range breakout) |
| `or-low` | the opening-range low: wider, so fewer shares for the same max loss |
| `price:X` | your price |
| `pct:X` | X percent under the entry |
| `atr:K` | K times the 14-bar ATR under the entry, on the session's bars up to the entry bar. With fewer than 14 bars by then it averages all of them and says so |

A level setup has no opening range to lean on, so it needs a stop you name.

- **Rounding.** The stop rounds AWAY from the entry to the cent (down, for a
  long). Risk = entry minus stop. Target = entry + R x risk, rounded half up
  to the cent. `2R` by default; `1R`, `1.5R` or `price:X` also work.
- **Refused, with the reason.** A stop at or above the entry. A target at or
  below it. A risk under 0.05% of the price: too tight to survive the
  spread, normal wiggle would stop you out. An entry.json that has not
  triggered (unless you give `--entry`). A short: v2 plans longs only.
- **Flat by.** 15:25 IST by default (or `flat_by` in the config). Out by
  then, win or lose, no overnight hold. Holiday and special-session closes
  are unknown because no NSE calendar is installed. An entry at or after the
  flat-by time is refused.

## Steps

1. Run it right after `/trader-entry` triggers. Before that, `--entry PRICE`
   plans ahead at the level you expect.
2. Use the default stop for an opening-range breakout unless the user names
   another. A level setup needs one: ask.
3. Run `exit.py plan --write`. Read back the entry, the stop and its rule,
   the target and its rule, the risk a share, reward:risk and flat by.
4. If it refuses, say the reason and the fix (a wider stop, a farther
   target). Never loosen anything on your own.
5. Say once that the stop is a plan, not a guarantee.
6. Hand off to `/trader-budget` only after its entry, stop and target have been supplied or
   verified as NSE prices in INR. The legacy Yahoo/US examples are not valid
   NSE inputs. A resulting proposal remains a local paper simulation; ask the
   user for a clear yes before recording its simulated fill.

## Example: the reel

Legacy TSLA fixture, Monday 2026-10-19. The entry is 364.18 at 10:00 AM (the
09:55 bar, bar 8) and the opening range is 354.47 to 362.18. `exit.py plan --stop
or-mid --target 1R --write`:

```
Exit plan: TSLA long, Mon 2026-10-19, opening-range breakout on 5-minute bars
  Entry         $364.18 at 10:00 AM (bar 8)
  Stop          $358.32  opening-range midpoint: ($362.18 + $354.47) / 2 = $358.325, rounded down
  Target        $370.04  1R (one times the risk)
  Risk a share  $5.86 (1.61% of the entry)
  Reward:risk   1.0
  Flat by       15:25 IST, win or lose: no overnight hold
```

The default 2R target would be 364.18 + 2 x 5.86 = 375.90. trader-budget then
sizes it: a $50 max loss per trade buys floor(50 / 5.86) = 8 shares.

## Rules

- The stop and the target are set before the entry, never after.
- Never move a stop further from the entry once the trade is on.
- Plain numbers only: entry, stop, target, risk a share, reward:risk. It
  never prints a P&L or a return.
- Nothing here promises winning trades or money. A 1R target is not a
  prediction that the price gets there.
- Long side only. v2 plans longs only.

## What it never does

It never places an order, never sizes a position, never widens a stop to
make a plan pass, and never calls a stop a guarantee.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading only. Live trading is disabled by the NSE market profile and must not be enabled.
- Legacy Yahoo/US price examples are not NSE quotes. Require verified NSE
  inputs in INR before creating a paper sizing proposal.
- Paper execution is local-only; this skill cannot call a broker or an
  external order-placement tool.
- Live trading, margin, short selling, options, futures and F&O are disabled.

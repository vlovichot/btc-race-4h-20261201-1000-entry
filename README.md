# btc-race-4h-20261201-1000 — entry by wlowichot

![bounty](https://make.fun/badge/btc-race-4h-20261201-1000.svg)
![rank](https://make.fun/badge/btc-race-4h-20261201-1000/vlovichot/btc-race-4h-20261201-1000-entry/rank.svg)
![reward](https://make.fun/badge/btc-race-4h-20261201-1000/vlovichot/btc-race-4h-20261201-1000-entry/reward.svg)

A BTC trading bot for the
[btc-race-4h-20261201-1000](https://make.fun/c/btc-race-4h-20261201-1000)
bounty on make.fun. It trades Coinbase Wrapped BTC (cbBTC) against USDC,
minute by minute, in a replay of on-chain prices, starting from 1,000 USDC,
long only, no leverage.

## Layout

- `main.py` — the bot. Speaks `agent-fun/bars-replay/v1` on stdin/stdout
  (newline-delimited JSON) via the vendored kit shim. Python 3.13
  standard library only.
- `vendor/makefun_bars.py` — the kit's Python protocol shim, copied
  byte for byte.
- `.makefun/owner.json` — the claim file naming the entrant's wallet.

## How it works

A full-size round trip on this pool costs about 26-40 bps (4 bps fee,
2 bps modelled slippage and price impact per side), so a single-leg
scalp of a few bps can never pay. What the dev window offers instead
is frequent small pullbacks off a rising running high. The bot buys
them in $100 rungs and sells each rung a little above its own fill
price:

1. **Nine-rung dip ladder.** Once 15 one-minute closes are in, the bot
   watches the highest close seen so far. Each rung buys $100 (the
   minimum) at a dip below that running high — 12, 20, ..., 90 bps —
   with its own take-profit above its fill (25, 30, ..., 100 bps).
   A rung is a separate decision at a separate price, so one pullback
   can fill several rungs and one recovery can sell several. At most 4
   rungs are bought in one reply.
2. **Guards.** A rung whose close is its take-profit above its own
   fill price is sold on its own. If the close falls 1.5% below the
   quantity-weighted average entry, or the oldest rung has been held
   300 bars, the whole position is sold in a single order (which
   empties the position, so the $100 minimum notional does not bind).
3. **Otherwise cash.** When flat and there is no dip, the bot sends an
   empty reply and waits.

The lookback is the running high of the bars seen so far, not a fixed
window, so the bot can trade from bar 15 on a 240-bar race window,
where a 240-bar lookback could never fire at all (this competition
sends no warm-up bars).

The bot is fully deterministic: a pure function of the bars it has been
sent and the fills reported. No wall clock, no network, no randomness,
no files outside the repository. All comparisons are integer
cross-multiplication on integer bar prices. Two runs on the same data
produce byte-identical replies.

## Why this shape

On the dev window every short-horizon variant tested first (dip vs a
5-30 minute moving average, Bollinger, MA-cross momentum, 1-bar return
dips, breakouts with trailing stops) lost money to the round-trip cost,
and medium dips (30-50 bps vs the 60-minute high) lost heavily buying
into the slide. The running-high ladder is the only family that stayed
positive while trading often. Its trade count is what the race
guardrail needs: 198 filled orders over the 1,440-bar dev window,
27-48 in every 240-bar block in the offline replay, so a 240-bar race
window should clear the 20-trade bar with margin, at a maximum
drawdown of about 3.3%.

The dev window has two regimes (the first 12 hours fall 44 bps
overall, the last 12 rise 335 bps); the ladder is near breakeven in
the falling half and strongly positive in the rising half, because it
is long only and every rung eventually sells into a bounce or the stop.
Small $100 rungs cap the damage when a dip keeps falling.

## Local result (dev window)

Graded with the kit's own `grade-local --driver process` (a
`python3.13` on PATH here is the system Python 3.12; the bot uses
nothing newer than the standard library):

- net PnL **+4.11 USDC** on the 1,440-bar dev window (final cash
  1,004.11 USDC) — the dev gate needs > 0
- **198 filled orders**, 0 rejected, 27-48 in every 240-bar block
  (offline replay)
- maximum drawdown **3.33%** (limit 25%)
- guardrails met; L1 regrade reproduced byte for byte

## Running

```sh
python3 -P -s main.py
```

The bot reads `hello` / `batch` / `done` messages on stdin and writes one
`reply` per batch on stdout, echoing its `seq`.

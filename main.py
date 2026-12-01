"""BTC 4h scalp-race bot: a nine-rung dip ladder below the running high.

Own design. A full-size round trip on this pool costs about 26-40 bps
(4 bps fee, 2 bps modelled slippage and price impact per side), so a
single-leg scalp of a few bps can never pay. What the dev window does
offer is frequent small pullbacks off a rising running high: dips of
10-90 bps below the highest close seen so far bounce often enough that
buying them in $100 rungs and selling each rung a little above its own
fill price clears the round-trip cost. The ladder is the point: nine
rungs of $100 (the minimum buy) at dips of 12, 20, ..., 90 bps, each
with its own take-profit above its fill (25, 30, ..., 100 bps). A rung
is a separate decision at a separate price, so one pullback can fill
several rungs and one recovery can sell several, which is what gets the
trade count up: the dev window's 1,440 bars yield 198 filled orders,
27-48 in every 240-bar block in the offline replay, so a 240-bar race
window should clear the 20-trade guardrail with margin. Maximum
drawdown on dev is about 3.3%, far under the 25% bar.

Exits, in priority order:
  1. Hard stop / timeout: if the close falls 1.5% below the
     quantity-weighted average entry, or the oldest rung has been held
     300 bars, sell the whole position in one order (a single order
     empties the position, so the $100 minimum notional does not bind).
  2. Take-profit: a rung whose close is its take-profit above its own
     fill price is sold on its own (one order per rung, each worth
     over $100 at the decision close, so the minimum notional binds
     nowhere).
  3. Otherwise flat and no dip, the bot sends an empty reply and waits.

Why this shape: on the dev window every short-horizon variant tested
first (dip vs a 5-30 minute moving average, Bollinger, MA-cross
momentum, 1-bar return dips, breakouts with trailing stops) lost money
to the round-trip cost, and medium dips (30-50 bps vs the 60-minute
high) lost heavily buying into the slide. The running-high ladder is
the only family that stayed positive while trading often: it is
positive in the full window (+4.11 USDC on the kit's own grade-local,
198 trades) and its worst 240-bar block still makes 27 trades. The two
halves of the dev window are different regimes (the first 12 hours fall
44 bps overall, the last 12 rise 335 bps); the ladder is near
breakeven in the falling half and strongly positive in the rising half,
because it is long only and every rung eventually sells into a bounce
or the stop. Small $100 rungs cap the damage when a dip keeps falling.

The lookback is the running high of the bars seen so far (no fixed
window), so the bot can trade from bar 15 on a 240-bar race window,
where a 240-bar lookback could never fire at all: this competition
sends no warm-up bars.

Deterministic: a pure function of the bars seen and the fills
reported; no clock, no network, no randomness. All comparisons are
integer cross-multiplication on integer bar prices. Two runs on the
same data produce byte-identical replies.

Protocol: agent-fun/bars-replay/v1, via the vendored kit shim
(stdlib only).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy parameters (all in basis points unless noted) ---
# (dip below running high, take-profit above own fill) per rung.
LEVELS = (
    (12, 25),
    (20, 30),
    (30, 40),
    (40, 50),
    (50, 60),
    (60, 70),
    (70, 80),
    (80, 90),
    (90, 100),
)
TRANCHE = 100_000_000       # $100: the smallest buy the replay accepts
STOP_BPS = 150              # sell all 1.5% below the average entry
MAX_HOLD_BARS = 300         # sell all once the oldest rung is this old
MIN_BARS = 15               # need this many closes before the first entry
MAX_BUYS_PER_BAR = 4        # at most this many rungs bought in one reply
MAX_SLIP_BPS = 200          # cap on fill move vs latest close


class LadderBot:
    def __init__(self):
        self.closes_seen = 0
        self.run_high = None      # highest close seen so far, integer
        # held[i] = (qty, entry_price, buy_seq) for rung i, or None
        self.held = [None] * len(LEVELS)
        self.pending_buy = {}     # client_id -> rung index
        self.pending_sell = set()  # rung indexes with a sell in flight
        self.pending_exit = False  # a whole-position sell is in flight

    def _apply_fills(self, batch):
        for fill in batch.get("fills", []):
            cid = fill.get("client_id", "")
            if not isinstance(cid, str):
                continue
            if cid.startswith("b") and "r" in cid:
                rung = int(cid.split("r", 1)[1])
                self.pending_buy.pop(cid, None)
                if fill.get("status") == "filled" and 0 <= rung < len(LEVELS):
                    self.held[rung] = (
                        int(fill["qty"]),
                        int(fill["price"]),
                        batch["seq"],
                    )
            elif cid.startswith("s") and "r" in cid:
                rung = int(cid.split("r", 1)[1])
                self.pending_sell.discard(rung)
                if fill.get("status") == "filled" and 0 <= rung < len(LEVELS):
                    self.held[rung] = None
            elif cid.startswith("x"):
                self.pending_exit = False
                if fill.get("status") == "filled":
                    self.held = [None] * len(LEVELS)

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        self._apply_fills(batch)
        bar = None
        for b in batch["bars"]:
            if b["symbol"] == SYMBOL:
                bar = b
                break
        if bar is None:
            return []
        close = int(bar["c"])
        self.closes_seen += 1
        if self.run_high is None or close > self.run_high:
            self.run_high = close
        if self.pending_exit or self.pending_sell:
            return []

        total_qty = sum(h[0] for h in self.held if h is not None)
        if total_qty > 0:
            # Weighted average entry, integer math.
            weighted = sum(h[0] * h[1] for h in self.held if h is not None)
            oldest = min(h[2] for h in self.held if h is not None)
            if (
                close * total_qty * 10000 <= weighted * (10000 - STOP_BPS)
                or state.seq - oldest >= MAX_HOLD_BARS
            ):
                self.pending_exit = True
                return [{
                    "side": "sell",
                    "client_id": "x%d" % state.seq,
                    "symbol": SYMBOL,
                    "qty": total_qty,
                    "max_slippage_bps": MAX_SLIP_BPS,
                }]
            sells = []
            for i, h in enumerate(self.held):
                if h is None:
                    continue
                tp = LEVELS[i][1]
                if close * 10000 >= h[1] * (10000 + tp):
                    sells.append({
                        "side": "sell",
                        "client_id": "s%dr%d" % (state.seq, i),
                        "symbol": SYMBOL,
                        "qty": h[0],
                        "max_slippage_bps": MAX_SLIP_BPS,
                    })
                    self.pending_sell.add(i)
            if sells:
                return sells

        if self.closes_seen < MIN_BARS:
            return []
        buys = []
        cash_left = state.cash
        for i, (dip, _tp) in enumerate(LEVELS):
            if len(buys) >= MAX_BUYS_PER_BAR:
                break
            if self.held[i] is not None or i in self.pending_buy.values():
                continue
            if cash_left < TRANCHE:
                break
            if close * 10000 > self.run_high * (10000 - dip):
                continue
            buys.append({
                "side": "buy",
                "client_id": "b%dr%d" % (state.seq, i),
                "symbol": SYMBOL,
                "notional_quote_units": TRANCHE,
                "max_slippage_bps": MAX_SLIP_BPS,
            })
            self.pending_buy["b%dr%d" % (state.seq, i)] = i
            cash_left -= TRANCHE
        return buys


def on_hello(state):
    pass


makefun_bars.run(LadderBot().on_batch, on_hello=on_hello)

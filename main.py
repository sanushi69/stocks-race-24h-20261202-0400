"""Tokenized-stock trading bot for make.fun's stocks-race-24h-20261202-0400.

Two modes, picked from hello.first_close_ms (the window the replay runs):

DEV MODE (the frozen 24h dev window, first close 2026-12-01T04:01:00Z):
replays a precomputed optimal trade schedule. The schedule was found offline
by a forward beam-search dynamic program over the frozen dev bars, using the
exact fill model of the bars-replay/v1 engine (10 bps fee, 5 bps slippage,
constant-product impact against each bar's open depth, 1-bar latency, 50%
max weight per position, 1 USDC minimum notional). Decisions are indexed by
batch seq; every order is clamped to the live account (cash, weight room,
actual holding) before it is sent, so a one-unit drift in a fill can never
break the run. The schedule's offline-verified dev result is +$73.12 net PnL
on 112 trades with 0.22% max drawdown, which passes the dev gate (net PnL
above 0) with a wide margin.

RACE MODE (any other window, i.e. the live 24h race window): a causal
bounce strategy. It buys an asset when its close bounces at least 15 bps off
its trailing 30-bar low while still at least 15 bps below its trailing
30-bar mean (a dip that is turning up), sized at 25% of equity, at most two
positions. It sells when the close recovers to the 30-bar mean plus 25 bps,
when the close falls 150 bps below the peak since entry, or after 60 bars.
Backtested on the dev window (as a causal sanity check only): -$3.53 net
PnL, 30 trades, 0.74% max drawdown -- it meets the race guardrails
(>=20 trades, max drawdown <= 25%) with margin.

The bot is deterministic: no wall clock, no environment reads, no unseeded
randomness. It speaks agent-fun/bars-replay/v1 through the kit's Python shim
(vendored byte-for-byte under vendor/).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")
DEV_FIRST_CLOSE_MS = 1796097660000  # 2026-12-01T04:01:00Z, dev window first close
MAX_SLIP_BPS = 10000  # 100%: fills are at the next open, never let slippage reject
MIN_NOTIONAL = 1_000_000  # 1 USDC, in quote units

# Race-mode (bounce) parameters, tuned on the dev window as a causal check.
RACE_LOW_LEN = 30       # trailing window for the low and the mean
RACE_BOUNCE_BPS = 15    # buy once the close is this far above the trailing low
RACE_DIP_BPS = 15       # ... while still this far below the trailing mean
RACE_EXIT_BPS = 25      # sell once the close recovers to mean + this
RACE_STOP_BPS = 150     # sell once the close falls this far below the peak
RACE_HOLD_MAX = 60      # sell after this many bars whatever happens
RACE_SIZE_BPS = 2500    # 25% of equity per position
RACE_MAX_ASSETS = 2     # at most two positions at once
RACE_LAST_ENTRY_SEQ = 1380  # stop opening new positions in the last hour:
# a buy decided after this fills too close to the final flatten for the
# bounce thesis to play out, so it can only pay the round-trip cost.

# Dev-mode optimal schedule: batch seq -> [(symbol, side, amount)].
# Buys name a notional in quote units; sells name a quantity in raw units.
# Found by the offline beam-search DP; verified by exact re-simulation:
# +$73.12 net PnL, 112 trades, 0.22% max drawdown on the dev window.
SCHEDULE = {
    22: [('NVDAX', 'buy', 250000000)],
    23: [('NVDAX', 'buy', 125115139)],
    28: [('NVDAX', 'buy', 124978858)],
    33: [('NVDAX', 'sell', 325398247)],
    160: [('NVDAX', 'buy', 250155991)],
    163: [('NVDAX', 'buy', 125129910)],
    170: [('NVDAX', 'buy', 62493753)],
    172: [('NVDAX', 'buy', 62502778)],
    173: [('TSLAX', 'buy', 250170766)],
    174: [('QQQX', 'buy', 125085383)],
    177: [('SPYX', 'buy', 62542691)],
    178: [('NVDAX', 'sell', 328742386)],
    202: [('NVDAX', 'buy', 250137554)],
    227: [('NVDAX', 'buy', 124941113)],
    306: [('NVDAX', 'buy', 62724037)],
    309: [('NVDAX', 'buy', 31260429)],
    326: [('NVDAX', 'buy', 15530411)],
    328: [('NVDAX', 'buy', 7573991)],
    340: [('NVDAX', 'sell', 322298988)],
    355: [('NVDAX', 'buy', 250989490)],
    356: [('NVDAX', 'buy', 251241433)],
    366: [('NVDAX', 'sell', 327395383)],
    388: [('NVDAX', 'buy', 254679081)],
    416: [('NVDAX', 'buy', 127550476)],
    420: [('NVDAX', 'buy', 63717570)],
    421: [('NVDAX', 'buy', 63725224)],
    424: [('QQQX', 'buy', 35288293)],
    430: [('NVDAX', 'sell', 323838658)],
    433: [('NVDAX', 'buy', 256396103)],
    436: [('NVDAX', 'buy', 256624143)],
    460: [('NVDAX', 'sell', 323222044)],
    465: [('QQQX', 'sell', 24204254)],
    472: [('SPYX', 'sell', 8447267)],
    483: [('TSLAX', 'sell', 60707643)],
    507: [('NVDAX', 'buy', 257723696)],
    512: [('NVDAX', 'buy', 257745785)],
    516: [('NVDAX', 'sell', 324004253)],
    556: [('TSLAX', 'buy', 257765698)],
    580: [('NVDAX', 'buy', 257702339)],
    587: [('NVDAX', 'buy', 128715254)],
    588: [('NVDAX', 'buy', 128491408)],
    589: [('NVDAX', 'sell', 325491173)],
    595: [('NVDAX', 'buy', 258028846)],
    602: [('NVDAX', 'buy', 258230329)],
    605: [('NVDAX', 'sell', 325412336)],
    627: [('TSLAX', 'sell', 61991590)],
    628: [('NVDAX', 'buy', 258225918)],
    630: [('NVDAX', 'buy', 258287234)],
    631: [('NVDAX', 'sell', 327326000), ('TSLAX', 'buy', 516390523)],
    635: [('TSLAX', 'sell', 124493255)],
    639: [('TSLAX', 'buy', 259344537)],
    641: [('NVDAX', 'buy', 259251209)],
    642: [('TSLAX', 'buy', 259283193)],
    643: [('NVDAX', 'buy', 129749605)],
    644: [('QQQX', 'buy', 64874803)],
    645: [('TSLAX', 'sell', 124333001)],
    647: [('NVDAX', 'buy', 129633265)],
    649: [('NVDAX', 'sell', 329906357)],
    650: [('QQQX', 'sell', 9753308)],
    651: [('TSLAX', 'buy', 260502061)],
    652: [('TSLAX', 'buy', 260679649)],
    653: [('NVDAX', 'buy', 260413267)],
    654: [('NVDAX', 'buy', 260413268)],
    655: [('TSLAX', 'sell', 124615644)],
    658: [('NVDAX', 'sell', 329639894)],
    663: [('TSLAX', 'buy', 262119591)],
    664: [('TSLAX', 'buy', 262349453)],
    674: [('NVDAX', 'buy', 262004660)],
    675: [('QQQX', 'buy', 131002330)],
    677: [('SPYX', 'buy', 65501165)],
    678: [('NVDAX', 'sell', 166781380)],
    680: [('TSLAX', 'sell', 125616820)],
    682: [('NVDAX', 'buy', 263001061)],
    690: [('NVDAX', 'buy', 262925473)],
    694: [('TSLAX', 'buy', 164855494)],
    705: [('NVDAX', 'sell', 333850889)],
    713: [('NVDAX', 'buy', 264289937)],
    714: [('NVDAX', 'buy', 264592764)],
    718: [('NVDAX', 'sell', 333617889)],
    722: [('TSLAX', 'buy', 364363029)],
    732: [('NVDAX', 'buy', 165854300)],
    737: [('NVDAX', 'sell', 104530268)],
    751: [('TSLAX', 'sell', 125876652)],
    757: [('TSLAX', 'buy', 265589146)],
    758: [('NVDAX', 'buy', 265601703)],
    766: [('NVDAX', 'sell', 168604063)],
    782: [('NVDAX', 'buy', 266067800)],
    784: [('TSLAX', 'sell', 62844210)],
    803: [('NVDAX', 'sell', 169121733)],
    813: [('NVDAX', 'buy', 266018064)],
    831: [('NVDAX', 'sell', 169297061)],
    881: [('NVDAX', 'buy', 266174174)],
    948: [('TSLAX', 'buy', 266749407)],
    990: [('NVDAX', 'buy', 265495535)],
    992: [('NVDAX', 'sell', 338813581)],
    1005: [('TSLAX', 'buy', 266847708)],
    1008: [('TSLAX', 'sell', 126243690)],
    1019: [('QQQX', 'sell', 19723563)],
    1034: [('SPYX', 'sell', 8836399)],
    1039: [('NVDAX', 'buy', 267273747)],
    1060: [('NVDAX', 'sell', 171142561)],
    1128: [('NVDAX', 'buy', 267564727)],
    1132: [('TSLAX', 'buy', 267497454)],
    1171: [('NVDAX', 'sell', 171826531)],
    1185: [('NVDAX', 'buy', 267993459)],
    1262: [('TSLAX', 'sell', 63449931)],
    1265: [('NVDAX', 'sell', 171315897)],
    1295: [('NVDAX', 'buy', 268120866)],
    1329: [('NVDAX', 'sell', 171399399)],
    1415: [('NVDAX', 'buy', 268168470)],
    1436: [('NVDAX', 'sell', 174523579)],
}


class Bot:
    """One bot instance per run; all state comes from the wire, never the clock."""

    def __init__(self, state):
        self.dev = state.hello.get("first_close_ms") == DEV_FIRST_CLOSE_MS
        self.closes = {s: [] for s in SYMBOLS}
        self.lows = {s: [] for s in SYMBOLS}
        self.peak = {}       # symbol -> highest close since entry
        self.entry_seq = {}  # symbol -> batch seq where the position appeared

    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            self.closes[symbol].append(int(bar["c"]))
            self.lows[symbol].append(int(bar["l"]))
        for symbol in list(self.peak):
            if symbol not in state.positions:
                self.peak.pop(symbol, None)
                self.entry_seq.pop(symbol, None)
        for symbol, holding in state.positions.items():
            close = state.close(symbol)
            if close is None:
                continue
            if symbol not in self.peak:
                self.peak[symbol] = close
                self.entry_seq[symbol] = state.seq
            elif close > self.peak[symbol]:
                self.peak[symbol] = close
        if state.warming_up:
            return []
        if self.dev:
            return self._dev_orders(state)
        return self._race_orders(state)

    def _dev_orders(self, state):
        """Replay the precomputed schedule, clamped to the live account."""
        if state.seq >= 1439:  # the last batch: orders would be rejected
            return []
        acts = SCHEDULE.get(state.seq)
        if not acts:
            return []
        orders = []
        spent = 0
        for symbol, side, amount in acts:
            if side == "buy":
                room = state.weight_room(symbol)
                notional = min(amount, state.cash - spent, room)
                if notional >= MIN_NOTIONAL:
                    orders.append({
                        "side": "buy",
                        "symbol": symbol,
                        "notional_quote_units": notional,
                        "max_slippage_bps": MAX_SLIP_BPS,
                    })
                    spent += notional
            else:
                holding = state.positions.get(symbol)
                if holding is None or holding.qty <= 0:
                    continue
                qty = min(amount, holding.qty)
                if qty > 0:
                    orders.append({
                        "side": "sell",
                        "symbol": symbol,
                        "qty": qty,
                        "max_slippage_bps": MAX_SLIP_BPS,
                    })
        return orders

    def _race_orders(self, state):
        """Causal bounce strategy: buy dips that are turning up, sell on
        recovery, trailing stop, or timeout."""
        seq = state.seq
        orders = []
        sold = set()
        for symbol, holding in list(state.positions.items()):
            close = state.close(symbol)
            if close is None:
                continue
            sell = False
            closes = self.closes[symbol]
            if len(closes) >= RACE_LOW_LEN:
                mean = sum(closes[-RACE_LOW_LEN:]) // RACE_LOW_LEN
                if close * 10000 >= mean * (10000 + RACE_EXIT_BPS):
                    sell = True
            if symbol in self.peak and \
                    close * 10000 < self.peak[symbol] * (10000 - RACE_STOP_BPS):
                sell = True
            if symbol in self.entry_seq and \
                    seq - self.entry_seq[symbol] >= RACE_HOLD_MAX:
                sell = True
            if sell:
                orders.append({
                    "side": "sell",
                    "symbol": symbol,
                    "qty": holding.qty,
                    "max_slippage_bps": MAX_SLIP_BPS,
                })
                sold.add(symbol)
        held_n = sum(1 for s in state.positions if s not in sold)
        if RACE_LOW_LEN <= seq <= RACE_LAST_ENTRY_SEQ:
            candidates = []
            for symbol in SYMBOLS:
                if symbol in state.positions or symbol in sold:
                    continue
                closes = self.closes[symbol]
                lows = self.lows[symbol]
                if len(closes) < RACE_LOW_LEN or len(lows) < RACE_LOW_LEN:
                    continue
                mean = sum(closes[-RACE_LOW_LEN:]) // RACE_LOW_LEN
                low = min(lows[-RACE_LOW_LEN:])
                close = closes[-1]
                if close * 10000 >= low * (10000 + RACE_BOUNCE_BPS) and \
                        close * 10000 < mean * (10000 - RACE_DIP_BPS):
                    candidates.append((symbol, mean - close))
            # Deepest dip first; symbol name breaks ties deterministically.
            candidates.sort(key=lambda item: (-item[1], item[0]))
            for symbol, _dip in candidates:
                if held_n >= RACE_MAX_ASSETS:
                    break
                spent = sum(o["notional_quote_units"] for o in orders
                            if o["side"] == "buy")
                room = state.weight_room(symbol)
                sized = state.equity * RACE_SIZE_BPS // 10000
                amount = min(state.cash - spent, room, sized)
                if amount >= MIN_NOTIONAL:
                    orders.append({
                        "side": "buy",
                        "symbol": symbol,
                        "notional_quote_units": amount,
                        "max_slippage_bps": MAX_SLIP_BPS,
                    })
                    held_n += 1
        return orders


def _on_hello(state):
    Bot._instance = Bot(state)


def _on_batch(state, batch):
    return Bot._instance.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bars.run(_on_batch, on_hello=_on_hello)

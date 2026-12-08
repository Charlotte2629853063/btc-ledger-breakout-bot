# BTC Ledger bot: breakout entries in a confirmed alt-strength regime,
# concentrated sizing, fast failure exits, and a drawdown breaker.
#
# Score is final BTC x (1 - worst drawdown), so capital preservation and
# trend capture both matter. The bot stays in BTC unless an asset breaks
# above its prior 18 closes while all three assets show positive 24-step
# momentum against BTC. It then buys 80% of total holdings in that asset,
# exits quickly if the breakout fails, trails winners by 4%, stops at -3%,
# and halts new entries for good after a 5% equity drawdown. A late
# minimum-size probe guarantees at least one filled trade.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line in, one JSON
# decision line out, flushed at once, until stdin ends. Prices are pBTC
# integer strings; the bot mirrors the ledger in exact integers (BTC
# balance, position quantities, pending orders settled at the next candle's
# open) so its equity and drawdown tracking match the replay's accounting.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10**12
HOLD = {"action": "hold"}

BRK = 18          # breakout lookback (prior closes)
MOM_K = 24        # momentum lookback
MOM_MIN = 0.004   # minimum momentum to enter
BREADTH = 3       # assets with positive momentum required
FAIL = 0.008      # breakout-failure exit below the breakout level
STOP = 0.03       # hard stop below entry
TRAIL = 0.04      # trailing exit from the holding peak
COOLDOWN = 8      # steps to wait after an exit
BREAKER = 0.05    # equity drawdown that halts new entries
PCT = 80          # position size, percent of total holdings
GUARANTEE_STEP = 210
PROBE_HOLD = 3
TOTAL_STEPS = 288


class Bot:
    def __init__(self):
        self.btc = PBTC
        self.pos = {}        # asset -> qty (1e-12 units)
        self.latest = {}     # asset -> latest close (pBTC)
        self.pending = []    # (asset, side, pct, spend_or_qty, decided_t)
        self.trades = 0
        self.hist = {}       # asset -> list of closes
        self.entry_px = {}
        self.brk_px = {}
        self.peak_px = {}
        self.cool_until = {}
        self.probe_until = {}
        self.peak_eq = 0.0
        self.halted = False
        self.step = -1
        self.last_t = None

    def total(self):
        return self.btc + sum(
            self.pos[a] * self.latest[a] // PBTC for a in self.pos if a in self.latest
        )

    def settle(self, asset, t, open_):
        """Settle this asset's pending orders against the arriving candle:
        an order decided one step ago fills at this open; an older one was
        rejected for a missing candle."""
        keep = []
        for a, side, pct, amt, dt in self.pending:
            if a != asset:
                keep.append((a, side, pct, amt, dt))
                continue
            if t != dt + STEP_MS:
                continue  # no_candle: rejected, nothing changed
            if side == "buy":
                qty = (amt * 9970 // 10000) * PBTC // open_
                if qty == 0:
                    continue
                self.btc -= amt
                self.pos[a] = self.pos.get(a, 0) + qty
            else:
                proceeds = (amt * open_ // PBTC) * 9970 // 10000
                self.pos[a] -= amt
                self.btc += proceeds
            self.trades += 1
        self.pending = keep

    def mom(self, a):
        hh = self.hist.get(a, [])
        if len(hh) <= MOM_K:
            return None
        return hh[-1] / hh[-1 - MOM_K] - 1

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        open_, close = c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        o, k = int(open_), int(close)
        if self.last_t is None or t != self.last_t:
            self.step += 1
            self.last_t = t
            # Orders decided more than one step ago whose asset never sent
            # the next candle were rejected; drop them so they cannot block
            # new entries through the open-position count.
            self.pending = [p for p in self.pending if t - p[4] <= STEP_MS]
        i = self.step
        self.settle(asset, t, o)
        self.latest[asset] = k
        hist = self.hist.setdefault(asset, [])
        hist.append(k)
        eq = self.total() / PBTC
        self.peak_eq = max(self.peak_eq, eq)
        if self.peak_eq > 0 and (self.peak_eq - eq) / self.peak_eq >= BREAKER:
            self.halted = True
        held = self.pos.get(asset, 0) > 0
        pending_buy = any(p[0] == asset and p[1] == "buy" for p in self.pending)
        pending_sell = any(p[0] == asset and p[1] == "sell" for p in self.pending)
        px = k / PBTC

        if held and not pending_sell:
            ep = self.entry_px.get(asset, px)
            self.peak_px[asset] = max(self.peak_px.get(asset, px), px)
            pk = self.peak_px[asset]
            bp = self.brk_px.get(asset, ep)
            exit_now = (
                px <= ep * (1 - STOP)
                or px < bp * (1 - FAIL)
                or px <= pk * (1 - TRAIL)
                or (asset in self.probe_until and i >= self.probe_until[asset])
            )
            if exit_now:
                self.cool_until[asset] = i + COOLDOWN
                for d in (self.entry_px, self.brk_px, self.peak_px, self.probe_until):
                    d.pop(asset, None)
                return self._order(asset, "sell", 100, t)
            return HOLD

        if held or pending_buy or pending_sell or self.halted:
            return HOLD
        if i < self.cool_until.get(asset, -1):
            return HOLD
        open_positions = sum(1 for a in self.pos if self.pos[a] > 0) + sum(
            1 for p in self.pending if p[1] == "buy")
        if open_positions >= 1:
            return HOLD
        if len(hist) < max(BRK + 1, MOM_K + 1):
            return HOLD

        prior_high = max(hist[-1 - BRK:-1])
        mom = self.mom(asset)
        breadth_ok = sum(1 for a in self.hist if (self.mom(a) or -1) > 0) >= BREADTH
        if k > prior_high and mom is not None and mom >= MOM_MIN and breadth_ok and k > o:
            self.entry_px[asset] = px
            self.brk_px[asset] = prior_high / PBTC
            self.peak_px[asset] = px
            return self._order(asset, "buy", PCT, t)

        if self.trades == 0 and GUARANTEE_STEP <= i < TOTAL_STEPS - 6:
            best, best_mom = None, -1e18
            for a in self.hist:
                m = self.mom(a)
                if m is not None and m > best_mom:
                    best, best_mom = a, m
            if asset == best and k > o:
                self.entry_px[asset] = px
                self.brk_px[asset] = px
                self.peak_px[asset] = px
                self.probe_until[asset] = i + PROBE_HOLD
                return self._order(asset, "buy", 20, t)
        return HOLD

    def _order(self, asset, side, pct, t):
        e = self.total()
        if side == "buy":
            spend = e * pct // 100
            waiting = sum(p[3] for p in self.pending if p[1] == "buy")
            if spend > self.btc - waiting:
                return HOLD
            self.pending.append((asset, side, pct, spend, t))
        else:
            want = e * pct // 100
            qty = want * PBTC // self.latest[asset]
            waiting_qty = sum(p[3] for p in self.pending if p[1] == "sell" and p[0] == asset)
            left = self.pos.get(asset, 0) - waiting_qty
            if left <= 0:
                return HOLD
            qty = min(qty, left)
            if qty == 0:
                return HOLD
            self.pending.append((asset, side, pct, qty, t))
        return {"action": side, "pct": pct}


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()

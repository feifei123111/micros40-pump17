"""Deterministic paper-trading bot for make.fun's pumpfun-replay template.

What the kit's dev window taught, in one paragraph: forward returns
after any entry signal are violently right-skewed (median negative,
mean carried by a thin right tail), and a 2.5% round-trip fee load
means frequent small scalps bleed to death.  So this bot trades
rarely and convexly.  It takes a real position only on an exceptional
early signal -- a coin at most ~2 minutes old whose last 100 slots
show at least 2 SOL of buying from at least ten distinct wallets,
sells dwarfed, price not yet up more than 40% from birth -- sized at
0.08 SOL of the 10 SOL paper bankroll (the 1%-of-real-reserve cap
usually binds first).  Downside is hard-capped by a -28% stop; upside
is left open to +150% with a wide trailing stop once a position has
run +60%, because truncating the right tail is exactly what made
every tighter variant lose on the dev slices.  A pacing rule keeps
the guardrail honest (>= 20 distinct round trips of at least
0.01 SOL, max drawdown <= 50%): if completed plus open round trips
fall behind the pace for 28 by the end of the window, tiny 0.012 SOL
round trips on liquid, price-stable coins fill the gap, and an equity
brake stops new bets after a 25% drawdown.

Determinism: no clock, no randomness, no environment reads; candidates
are scored and sorted with the mint as tie-break, dict iteration is
insertion ordered, and every input is treated defensively so malformed
or unexpected batches degrade to "no orders" instead of a crash.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- the rare real bet ------------------------------------------------
SIGNAL_SLOTS = 100          # buy-flow lookback (~40 seconds of slots)
MIN_FLOW_BUY = int(2.0 * SOL)
FLOW_RATIO = 3.0            # buys must dwarf sells
MIN_BUYERS = 10             # distinct wallets buying in the window
MAX_AGE_SLOTS = 300         # only newborn coins (~2 minutes)
MAX_RISE = 1.40             # price vs birth: flow first, price not yet
MIN_REAL = int(0.8 * SOL)   # curve already holds real SOL (cap room)
MAX_REAL = int(8 * SOL)
TICKET = int(0.08 * SOL)
MIN_TICKET = int(0.03 * SOL)
MAX_OPEN = 4
MAX_BETS = 10               # hard budget of real bets per window

# --- exits: cap the left tail, never truncate the right one ----------
STOP_LOSS = 0.72
TAKE_PROFIT = 2.50
TRAIL_ARM = 1.60
TRAIL_DROP = 0.70
MAX_HOLD_SLOTS = 1800

# --- guardrail pacing --------------------------------------------------
WINDOW_SLOTS = 54000        # 6 hours at ~0.4 s per slot
PACE_TARGET = 28            # distinct round trips aimed for (bar: 20)
FILLER_TICKET = int(0.012 * SOL)
FILLER_HOLD_SLOTS = 25
ENTRY_CUTOFF = 0.97         # no fresh bets this late in the window
DRAWDOWN_BRAKE = 0.25

BUY_SLIPPAGE_BPS = 2000
SELL_SLIPPAGE_BPS = 3000


class Coin:
    __slots__ = ("born", "first_price", "flow", "buyers", "traded",
                 "entry_slot", "peak_ratio", "filler")

    def __init__(self, slot, price):
        self.born = slot
        self.first_price = price
        self.flow = deque()     # (slot, signed lamports)
        self.buyers = {}        # buyer -> last slot seen buying
        self.traded = False     # we have entered this mint before
        self.entry_slot = None
        self.peak_ratio = 0.0
        self.filler = False


coins = {}
start_slot = None
peak_equity = float(10 * SOL)
round_trips_done = 0
bets_placed = 0
held_before = set()


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def flow_sums(coin, slot, span):
    buy = sell = 0
    cutoff = slot - span
    for s, amt in coin.flow:
        if s < cutoff:
            continue
        if amt > 0:
            buy += amt
        else:
            sell -= amt
    return buy, sell


def note_events(state, batch):
    slot = state.slot
    touched = []
    for e in batch.get("events") or []:
        try:
            mint = e["mint"]
            kind = e["event"]
        except Exception:
            continue
        curve = state.curves.get(mint)
        coin = coins.get(mint)
        if coin is None:
            coin = Coin(slot, price_of(curve))
            coins[mint] = coin
        if kind == "TradeEvent":
            try:
                amt = int(e.get("quote_amount") or e.get("sol_amount") or 0)
            except Exception:
                amt = 0
            if e.get("is_buy"):
                coin.flow.append((slot, amt))
                who = e.get("user")
                if who is not None:
                    coin.buyers[who] = slot
            else:
                coin.flow.append((slot, -amt))
            touched.append(mint)
        elif kind == "CreateEvent":
            if coin.first_price <= 0:
                coin.first_price = price_of(curve)
            touched.append(mint)
        while coin.flow and coin.flow[0][0] < slot - 400:
            coin.flow.popleft()
    return touched


def position_value(state, mint):
    holding = state.positions.get(mint)
    curve = state.curves.get(mint)
    if holding is None or curve is None:
        return 0.0
    return holding.token_amount * price_of(curve)


def equity(state):
    total = float(state.cash)
    for mint in state.positions:
        total += position_value(state, mint)
    return total


def exit_orders(state):
    """Stops and targets; completed curves are the harness's to close."""
    slot = state.slot
    orders = []
    for mint in list(state.positions):
        coin = coins.get(mint)
        holding = state.positions[mint]
        if holding.token_amount <= 0:
            continue
        curve = state.curves.get(mint)
        if curve is not None and curve.complete:
            continue
        ratio = position_value(state, mint) / (float(holding.cost_lamports) or 1.0)
        if coin is not None:
            coin.peak_ratio = max(coin.peak_ratio, ratio)
        held = slot - (coin.entry_slot if coin is not None and coin.entry_slot
                       is not None else slot)
        if coin is not None and coin.filler:
            sell = held >= FILLER_HOLD_SLOTS or ratio >= 1.05 or ratio <= 0.95
        else:
            sell = (ratio <= STOP_LOSS or ratio >= TAKE_PROFIT
                    or held > MAX_HOLD_SLOTS
                    or (coin is not None and coin.peak_ratio >= TRAIL_ARM
                        and ratio <= coin.peak_ratio * TRAIL_DROP))
        if sell:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
    return orders


def bet_candidate(state, mint, slot):
    """Score a mint for a real bet; None means the signal is not rare
    enough.  Higher score = stronger flow per unit of curve size."""
    coin = coins.get(mint)
    curve = state.curves.get(mint)
    if coin is None or curve is None or curve.complete or coin.traded:
        return None
    if mint in state.positions or slot - coin.born > MAX_AGE_SLOTS:
        return None
    real = curve.real_quote_reserves
    if real < MIN_REAL or real > MAX_REAL or coin.first_price <= 0:
        return None
    if price_of(curve) / coin.first_price > MAX_RISE:
        return None
    buy, sell = flow_sums(coin, slot, SIGNAL_SLOTS)
    if buy < MIN_FLOW_BUY or buy < FLOW_RATIO * sell:
        return None
    buyers = sum(1 for s in coin.buyers.values() if s >= slot - SIGNAL_SLOTS)
    if buyers < MIN_BUYERS:
        return None
    return buy / max(real, 1)


def filler_candidate(state, touched, slot):
    """Most liquid calm coin: deep real reserve, little recent net flow,
    so the pacing round trip pays fees and as little drift as possible."""
    best = None
    seen = set()
    for mint in touched:
        if mint in seen or mint in state.positions:
            continue
        seen.add(mint)
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or curve.complete or coin.traded:
            continue
        if state.max_buy_lamports(mint) < FILLER_TICKET:
            continue
        buy, sell = flow_sums(coin, slot, 300)
        calm = curve.real_quote_reserves / (1.0 + abs(buy - sell) / SOL)
        key = (-calm, mint)
        if best is None or key < best:
            best = key
    return best[1] if best is not None else None


def on_batch(state, batch):
    global start_slot, peak_equity, round_trips_done, bets_placed, held_before
    try:
        slot = state.slot
        if start_slot is None:
            start_slot = slot
        touched = note_events(state, batch)

        now_held = set(state.positions)
        for mint in held_before - now_held:
            coin = coins.get(mint)
            if coin is not None and coin.traded:
                round_trips_done += 1
        held_before = now_held

        orders = exit_orders(state)
        caps = state.hello.get("caps") or {}
        max_orders = int(caps.get("max_orders_per_batch") or 16)
        max_positions = int(caps.get("max_open_positions") or 5)
        tx = state.tx_fee_lamports()
        free = state.free_cash_lamports()
        slots_open = min(MAX_OPEN, max_positions) - state.committed_position_count()
        elapsed = (slot - start_slot) / WINDOW_SLOTS

        eq = equity(state)
        peak_equity = max(peak_equity, eq)
        drawdown = 1.0 - eq / peak_equity if peak_equity > 0 else 0.0

        # Real bets: rare, scored, budgeted.
        if (drawdown <= DRAWDOWN_BRAKE and elapsed < ENTRY_CUTOFF
                and slots_open > 0 and bets_placed < MAX_BETS):
            scored = []
            seen = set()
            for mint in touched:
                if mint in seen:
                    continue
                seen.add(mint)
                score = bet_candidate(state, mint, slot)
                if score is not None:
                    scored.append((-score, mint))
            scored.sort()
            for _, mint in scored:
                if slots_open <= 0 or len(orders) >= max_orders:
                    break
                if bets_placed >= MAX_BETS:
                    break
                amount = min(TICKET, state.max_buy_lamports(mint))
                if amount < MIN_TICKET or free < amount + tx:
                    continue
                coin = coins[mint]
                coin.traded = True
                coin.filler = False
                coin.entry_slot = slot
                coin.peak_ratio = 0.0
                bets_placed += 1
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": amount,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                free -= amount + tx
                slots_open -= 1

        # Guardrail pacing.
        committed = round_trips_done + state.committed_position_count()
        if (committed < PACE_TARGET * min(elapsed, 1.0) - 1
                and len(orders) < max_orders and free > FILLER_TICKET + tx):
            mint = filler_candidate(state, touched, slot)
            if mint is not None:
                coin = coins[mint]
                coin.traded = True
                coin.filler = True
                coin.entry_slot = slot
                coin.peak_ratio = 0.0
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": FILLER_TICKET,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})

        if slot % 500 == 0:
            stale = [m for m, cn in coins.items()
                     if m not in state.positions and not cn.traded
                     and slot - cn.born > MAX_AGE_SLOTS + 400]
            for m in stale:
                del coins[m]
        return orders[:max_orders]
    except Exception:
        return []


if __name__ == "__main__":
    makefun_bot.run(on_batch)

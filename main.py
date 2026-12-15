"""Solana hourly bars bot for make.fun's free 72h net-PnL sprint.

Interface: agent-fun/bars-replay/v1 via the kit SDK shim vendored at
vendor/makefun_bars.py (byte for byte). Python 3.13, standard library
only, deterministic: no network, no clock, no randomness, no model call.
Orders decided on bar k fill at bar k+1's open (1-bar latency), paying
fee + slippage + constant-product impact, so the strategy trades rarely
and only on moves large compared with the ~25 bps one-way cost.

Strategy (three sleeves, long only, max 25% weight per symbol):

1. Core (15% of equity): on the first tradable batch, an equal slice of
   every priced symbol. This keeps some upside participation if the
   window simply rips (the buy-and-hold baseline must be beaten, and a
   pure-cash book cannot beat it in an up window) and banks the trade
   count guardrail (>= 8 trades) without churn.
2. Dip sleeve (the main engine): hourly crypto bars mean-revert far
   more than they trend at this horizon -- on the kit's frozen dev
   window the correlation between trailing and forward returns is
   strongly negative at every lookback tested, and momentum rotation
   variants all lost to buy-and-hold after costs. So buy weakness: a
   symbol down at least 3.5% over the trailing 12 bars is bought up to
   the 25% weight cap (deepest first, at most 4 dip sleeves at once),
   then sold on +4% take-profit, -6% stop, or after 36 bars, whichever
   comes first, with a 6-bar cooldown before re-entry. Only the dip
   sleeve's own quantity (tracked from fills) is sold; the core slice
   of the same symbol stays.
3. Trend sleeve: only if the whole universe is in a strong uptrend
   (median 24-bar return above +6%, checked every 12 bars) does the
   book rotate into the top-3 24-bar leaders at up to 25% each --
   the one regime where dip-buying alone cannot keep up with
   buy-and-hold. In every weaker regime this sleeve never fires.

Slippage caps bound the fill move from the decision close: 150 bps on
buys (a gap up ruins a dip entry's price), 300 bps on sells (exits are
retried next bar while their reason holds, rather than dumped into a
liquidity gap).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

CORE_FRACTION = 0.15          # of equity, split equally over priced symbols
DIP_LOOKBACK = 12             # bars
DIP_ENTRY = -0.035            # trailing return at or below this triggers a buy
DIP_TAKE_PROFIT = 0.04        # vs the sleeve's fill price
DIP_STOP = -0.06
DIP_MAX_HOLD = 36             # bars from the decision bar
DIP_COOLDOWN = 6              # bars before the same symbol can dip again
DIP_MAX_SLEEVES = 4
TARGET_WEIGHT = 0.25          # per symbol, the caps.max_weight_bps ceiling
MIN_BUY_FRACTION = 0.02       # of equity; smaller top-ups are not worth the fees
MAX_IMPACT_BPS = 60           # skip a buy whose pool impact alone exceeds this
BUY_SLIPPAGE_BPS = 150
SELL_SLIPPAGE_BPS = 300
TREND_LOOKBACK = 24           # bars, for the strong-uptrend regime check
TREND_MEDIAN_MIN = 0.06       # median universe return above this = strong trend
TREND_CHECK_EVERY = 12        # bars between regime checks
TREND_TOP = 3                 # leaders held by the trend sleeve

# Per-symbol close history by batch seq: {symbol: {seq: close_int}}.
closes = {}
# Dip sleeves by symbol: {"qty": int|None while the buy is pending,
# "px": fill price int, "since": decision seq, "exiting": bool}.
sleeves = {}
pending_dip = {}              # client_id -> symbol, for buys awaiting a fill
cooldown_until = {}           # symbol -> first seq it may dip again
core_done = False
trend_want = None             # leaders to buy next bar, after trend sells fill
order_counter = 0


def next_client_id(tag, symbol, seq):
    global order_counter
    order_counter += 1
    return f"{tag}-{symbol.lower()}-{seq}-{order_counter}"


def trailing_return(symbol, seq, lookback):
    """Close-to-close return over `lookback` bars, or None without both bars."""
    hist = closes.get(symbol, {})
    now = hist.get(seq)
    then = hist.get(seq - lookback)
    if not now or not then:
        return None
    return now / then - 1.0


def record_batch(state, batch):
    for bar in batch["bars"]:
        closes.setdefault(bar["symbol"], {})[batch["seq"]] = int(bar["c"])
    # Fold fills into sleeve bookkeeping: a dip buy's exact quantity and
    # price come from its fill; a rejected buy frees the sleeve slot.
    for fill in batch["fills"]:
        symbol = pending_dip.pop(fill["client_id"], None)
        if symbol is None:
            continue
        sleeve = sleeves.get(symbol)
        if sleeve is None:
            continue
        if fill["status"] == "filled":
            sleeve["qty"] = int(fill["qty"])
            sleeve["px"] = int(fill["price"])
        else:
            del sleeves[symbol]
            cooldown_until[symbol] = batch["seq"] + 2


def held_value(state, symbol):
    holding = state.positions.get(symbol)
    return state.value(symbol, holding.qty) if holding else 0


def buy_order(state, symbol, notional, seq, tag):
    return {
        "side": "buy",
        "client_id": next_client_id(tag, symbol, seq),
        "symbol": symbol,
        "notional_quote_units": notional,
        "max_slippage_bps": BUY_SLIPPAGE_BPS,
    }


def core_orders(state, seq):
    priced = [s["symbol"] for s in state.hello["symbols"] if state.close(s["symbol"]) is not None]
    if not priced:
        return []
    budget = int(state.equity * CORE_FRACTION)
    slice_units = budget // len(priced)
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    if slice_units < min_notional:
        return []
    return [buy_order(state, symbol, slice_units, seq, "core") for symbol in priced]


def dip_exit_orders(state, seq):
    """Sell sleeves that hit take-profit / stop / max-hold (retry while exiting)."""
    orders = []
    for symbol in sorted(sleeves):
        sleeve = sleeves[symbol]
        if sleeve["qty"] is None:
            continue  # buy not filled yet; nothing to sell
        close = state.close(symbol)
        if close is None:
            continue
        gain = close / sleeve["px"] - 1.0 if sleeve["px"] else 0.0
        reason = (
            gain >= DIP_TAKE_PROFIT
            or gain <= DIP_STOP
            or seq - sleeve["since"] >= DIP_MAX_HOLD
        )
        if not (reason or sleeve["exiting"]):
            continue
        holding = state.positions.get(symbol)
        qty = min(sleeve["qty"], holding.qty) if holding else 0
        if qty <= 0:
            # Position already gone (e.g. flattened): drop the sleeve.
            del sleeves[symbol]
            cooldown_until[symbol] = seq + DIP_COOLDOWN
            continue
        sleeve["exiting"] = True
        orders.append({
            "side": "sell",
            "client_id": next_client_id("dipx", symbol, seq),
            "symbol": symbol,
            "qty": qty,
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        })
    return orders


def confirm_dip_exits(state, batch):
    """A filled dip-exit sell (client_id prefix dipx-) closes its sleeve."""
    for fill in batch["fills"]:
        if not fill["client_id"].startswith("dipx-"):
            continue
        if fill["status"] == "filled" and fill["symbol"] in sleeves:
            del sleeves[fill["symbol"]]
            cooldown_until[fill["symbol"]] = batch["seq"] + DIP_COOLDOWN


def dip_entry_orders(state, seq):
    if seq < DIP_LOOKBACK or len(sleeves) >= DIP_MAX_SLEEVES:
        return []
    candidates = []
    for entry in state.hello["symbols"]:
        symbol = entry["symbol"]
        if symbol in sleeves or seq < cooldown_until.get(symbol, 0):
            continue
        ret = trailing_return(symbol, seq, DIP_LOOKBACK)
        if ret is not None and ret <= DIP_ENTRY:
            candidates.append((ret, symbol))
    candidates.sort()  # deepest dip first; symbol breaks ties deterministically
    orders = []
    cash = state.cash
    for _ret, symbol in candidates[: DIP_MAX_SLEEVES - len(sleeves)]:
        room = int(state.equity * TARGET_WEIGHT) - held_value(state, symbol)
        notional = min(room, state.weight_room(symbol), cash)
        if notional < state.equity * MIN_BUY_FRACTION:
            continue
        impact = state.impact_bps(symbol, notional)
        if impact is not None and impact > MAX_IMPACT_BPS:
            continue
        order = buy_order(state, symbol, notional, seq, "dip")
        pending_dip[order["client_id"]] = symbol
        sleeves[symbol] = {"qty": None, "px": state.close(symbol), "since": seq, "exiting": False}
        orders.append(order)
        cash -= notional
    return orders


def trend_orders(state, seq):
    """Strong-uptrend rotation: top leaders at up to TARGET_WEIGHT each.

    Fires only when the median symbol is up more than TREND_MEDIAN_MIN
    over TREND_LOOKBACK bars. Held symbols outside the leaders (dip
    sleeves excepted -- they keep their own exits) are sold whole, and
    the leader buys go out on the next bar once proceeds are in cash.
    Returns None when the regime check does not fire this bar.
    """
    global trend_want
    if trend_want is not None:
        want, trend_want = trend_want, None
        orders = []
        cash = state.cash
        for symbol in want:
            room = int(state.equity * TARGET_WEIGHT) - held_value(state, symbol)
            notional = min(room, state.weight_room(symbol), cash)
            if notional < state.equity * MIN_BUY_FRACTION:
                continue
            impact = state.impact_bps(symbol, notional)
            if impact is not None and impact > MAX_IMPACT_BPS:
                continue
            orders.append(buy_order(state, symbol, notional, seq, "trend"))
            cash -= notional
        return orders
    if seq < TREND_LOOKBACK or seq % TREND_CHECK_EVERY != 0:
        return None
    ranked = []
    for entry in state.hello["symbols"]:
        symbol = entry["symbol"]
        ret = trailing_return(symbol, seq, TREND_LOOKBACK)
        if ret is not None:
            ranked.append((ret, symbol))
    if len(ranked) < TREND_TOP:
        return None
    returns = sorted(ret for ret, _symbol in ranked)
    median = returns[len(returns) // 2]
    if median <= TREND_MEDIAN_MIN:
        return None
    ranked.sort(key=lambda item: (-item[0], item[1]))
    want = [symbol for ret, symbol in ranked[:TREND_TOP] if ret > 0]
    sells = []
    for symbol in sorted(state.positions):
        if symbol in want or symbol in sleeves:
            continue
        sells.append({
            "side": "sell",
            "client_id": next_client_id("trendx", symbol, seq),
            "symbol": symbol,
            "qty": state.positions[symbol].qty,
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        })
    if sells:
        trend_want = want
        return sells
    trend_want = want
    return trend_orders(state, seq)


def on_batch(state, batch):
    global core_done
    seq = batch["seq"]
    record_batch(state, batch)
    confirm_dip_exits(state, batch)
    if state.warming_up:
        return []
    if not core_done:
        orders = core_orders(state, seq)
        # Retry on the next bar if nothing was priced yet, but never let
        # a missing core block the dip sleeve once its lookback is ready.
        if orders or seq >= DIP_LOOKBACK:
            core_done = True
        return orders
    exits = dip_exit_orders(state, seq)
    if exits:
        # Sell proceeds land at the next open and cannot fund this
        # reply's buys, so entries wait for the next bar.
        return exits
    trend = trend_orders(state, seq)
    if trend is not None:
        return trend
    return dip_entry_orders(state, seq)


if __name__ == "__main__":
    makefun_bars.run(on_batch)

import pandas as pd
from pybit.unified_trading import HTTP
import time
from datetime import datetime
import numpy as np
import telebot
import os
import sys


# ========== Bybit API tokens ==========import pandas as pd
from pybit.unified_trading import HTTP
import time
from datetime import datetime
import numpy as np
import telebot


# ========== Bybit API tokens ==========
API_KEY = 'XOT2sklYFvNGEFAakK'
API_SECRET = 'vPUEhp2jsfIDJSgIq7I3fgOzy9rbCEXml8OE'

# ========== Telegram API tokens ==========
TELEGRAM_BOT_TOKEN = '8968569374:AAGW76iTBj-dcA6hmQ3EgkO5pwbExNAuijA'
TELEGRAM_CHAT_ID = '5650732610'

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
session = HTTP(api_key=API_KEY, api_secret=API_SECRET)

# ========== Symbol & timeframe ==========
symbol = 'SOLUSDT'
timeframe_entry = '60'     # 1H   — EMA + trend alignment (Bybit: 60 = 1 hour)
timeframe_trend  = '240'   # 4H   — SuperTrend + MACD (Bybit: 240 = 4 hours)

# ========== Position size ==========
qty = 1 # base entry qty (USDT)

# ========== EMA params (1H) ==========
ema_fast = 25
ema_slow = 50

# ========== SuperTrend params (4H) ==========
st_lookback   = 10
st_multiplier = 3

# ========== MACD params (4H) ==========
macd_fast   = 12
macd_slow   = 26
macd_signal = 9

# ========== Take-profit (% PnL) ==========
take_profit_pct = 4.0

# ========== Stop-loss (% PnL) ==========
stop_loss_pct = -30.0

# ========== State ==========
position          = None
entry_price       = None

# Anti-reentry: after a position closes (TP/SL), block signals in the same direction
# until the opposite signal fires.
last_closed_side  = None   # 'LONG' or 'SHORT' or None

prev_long_signal  = False
prev_short_signal = False
first_iteration   = True


# ╔═══════════════════════════════════════════════════════════╗
# ║                       DATA FETCH                         ║
# ╚═══════════════════════════════════════════════════════════╝

def get_kline(interval: str, limit: int = 200) -> pd.DataFrame | None:
    """Fetch klines for a given Bybit interval."""
    resp = session.get_kline(
        category="linear", symbol=symbol,
        interval=interval, limit=limit
    )
    if not resp or 'result' not in resp or 'list' not in resp['result']:
        print(f"Error: No data for interval {interval}")
        return None
    df = pd.DataFrame(resp['result']['list'], columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume', 'turnover'
    ])
    df = df[::-1].reset_index(drop=True)
    df['timestamp'] = pd.to_datetime(df['timestamp'].astype(int), unit='ms')
    for c in ['open', 'high', 'low', 'close', 'volume']:
        df[c] = df[c].astype(float)
    return df


# ╔═══════════════════════════════════════════════════════════╗
# ║                   POSITION / PnL                         ║
# ╚═══════════════════════════════════════════════════════════╝

def get_current_position() -> str | None:
    try:
        resp = session.get_positions(category="linear", symbol=symbol)
        for pos in resp.get('result', {}).get('list', []):
            if float(pos.get('size', 0)) > 0:
                return 'LONG' if pos['side'] == 'Buy' else 'SHORT'
        return None
    except Exception as e:
        print(f"Position check error: {e}")
        return None


def get_entry_price() -> float | None:
    try:
        resp = session.get_positions(category="linear", symbol=symbol)
        for pos in resp.get('result', {}).get('list', []):
            if float(pos.get('size', 0)) > 0:
                return float(pos.get('avgPrice', 0))
        return None
    except Exception as e:
        print(f"Entry price error: {e}")
        return None


def get_unrealized_pnl_percentage() -> float:
    try:
        resp = session.get_positions(category="linear", symbol=symbol, settleCoin="USDT")
        if resp.get("retCode") != 0:
            print(f"PnL API error: {resp.get('retMsg')}")
            return 0.0
        positions = resp.get("result", {}).get("list", [])
        if not positions:
            return 0.0
        for pos in positions:
            size = float(pos.get("size", 0))
            if size == 0:
                continue
            upnl = float(pos.get("unrealisedPnl", 0))
            pval = float(pos.get("positionValue", 0))
            if pval > 0:
                return (upnl / pval) * 1000
        return 0.0
    except Exception as e:
        print(f"PnL error: {e}")
        return 0.0


# ╔═══════════════════════════════════════════════════════════╗
# ║                      TRADE EXEC                          ║
# ╚═══════════════════════════════════════════════════════════╝

def _base_params(reduce_only: bool = False) -> dict:
    p = {
        "category": "linear",
        "symbol": symbol,
        "orderType": "Market",
        "qty": str(qty),
        "timeInForce": "GTC",
    }
    if reduce_only:
        p["reduceOnly"] = True
    return p


def execute_trade(signal: str):
    global position
    side = "Buy" if signal == 'BUY' else "Sell"
    side_name = 'LONG' if signal == 'BUY' else 'SHORT'
    print(f"{datetime.now()} - ENTER {side_name}  qty={qty}")
    session.place_order(**_base_params(), side=side)
    position = side_name


def close_position(signal: str):
    """Close the *opposite* position.  signal='SELL' → close LONG; signal='BUY' → close SHORT."""
    side = "Sell" if signal == 'SELL' else "Buy"
    closing = 'LONG' if signal == 'SELL' else 'SHORT'
    print(f"{datetime.now()} - CLOSE {closing}  qty={qty}")
    session.place_order(**_base_params(reduce_only=True), side=side)


def close_full_position():
    """Close the entire current position at market."""
    side = "Sell" if position == 'LONG' else "Buy"
    print(f"{datetime.now()} - TAKE PROFIT — closing full {position} position")
    session.place_order(**_base_params(reduce_only=True), side=side)


# ╔═══════════════════════════════════════════════════════════╗
# ║                    INDICATORS                            ║
# ╚═══════════════════════════════════════════════════════════╝

def add_ema(df: pd.DataFrame, fast: int = ema_fast, slow: int = ema_slow) -> pd.DataFrame:
    df['ema_fast'] = df['close'].ewm(span=fast, adjust=False).mean()
    df['ema_slow'] = df['close'].ewm(span=slow, adjust=False).mean()
    return df


def ema_trend_is_up(df: pd.DataFrame) -> bool:
    """EMA fast > EMA slow on the last bar?"""
    return df['ema_fast'].iloc[-1] > df['ema_slow'].iloc[-1]


def calculate_supertrend(high, low, close,
                         lookback: int = st_lookback,
                         multiplier: int = st_multiplier):
    """Returns (supertrend_series, uptrend_series, downtrend_series)."""
    high  = pd.Series(high).astype(float)
    low   = pd.Series(low).astype(float)
    close = pd.Series(close).astype(float)

    tr1 = high - low
    tr2 = abs(high - close.shift(1))
    tr3 = abs(low  - close.shift(1))
    tr  = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.ewm(span=lookback, adjust=False).mean()

    hl_avg      = (high + low) / 2
    upper_band  = hl_avg + multiplier * atr
    lower_band  = hl_avg - multiplier * atr

    final_upper = pd.Series(index=upper_band.index, dtype=float)
    final_lower = pd.Series(index=lower_band.index, dtype=float)

    for i in range(len(final_upper)):
        if i == 0:
            final_upper.iloc[i] = upper_band.iloc[i]
            final_lower.iloc[i] = lower_band.iloc[i]
        else:
            final_upper.iloc[i] = (
                upper_band.iloc[i]
                if (upper_band.iloc[i] < final_upper.iloc[i-1]) or
                   (close.iloc[i-1] > final_upper.iloc[i-1])
                else final_upper.iloc[i-1]
            )
            final_lower.iloc[i] = (
                lower_band.iloc[i]
                if (lower_band.iloc[i] > final_lower.iloc[i-1]) or
                   (close.iloc[i-1] < final_lower.iloc[i-1])
                else final_lower.iloc[i-1]
            )

    supertrend = pd.Series(index=close.index, dtype=float)
    for i in range(len(supertrend)):
        if i == 0:
            supertrend.iloc[i] = final_upper.iloc[i]
        elif supertrend.iloc[i-1] == final_upper.iloc[i-1]:
            supertrend.iloc[i] = (
                final_lower.iloc[i] if close.iloc[i] > final_upper.iloc[i]
                else final_upper.iloc[i]
            )
        elif supertrend.iloc[i-1] == final_lower.iloc[i-1]:
            supertrend.iloc[i] = (
                final_upper.iloc[i] if close.iloc[i] < final_lower.iloc[i]
                else final_lower.iloc[i]
            )
        else:
            supertrend.iloc[i] = supertrend.iloc[i-1]

    uptrend   = pd.Series(np.where(close > supertrend, supertrend, np.nan), index=close.index)
    downtrend = pd.Series(np.where(close < supertrend, supertrend, np.nan), index=close.index)
    return supertrend, uptrend, downtrend


def supertrend_is_green(df: pd.DataFrame) -> bool:
    return df['close'].iloc[-1] > df['supertrend'].iloc[-1]


def add_macd(df: pd.DataFrame,
             fast: int = macd_fast,
             slow: int = macd_slow,
             signal: int = macd_signal) -> pd.DataFrame:
    """Add MACD line, signal line, and histogram to the dataframe."""
    ema_f = df['close'].ewm(span=fast, adjust=False).mean()
    ema_s = df['close'].ewm(span=slow, adjust=False).mean()
    df['macd_line']   = ema_f - ema_s
    df['macd_signal'] = df['macd_line'].ewm(span=signal, adjust=False).mean()
    df['macd_hist']   = df['macd_line'] - df['macd_signal']
    return df


def macd_is_bullish(df: pd.DataFrame) -> bool:
    """MACD line > signal line → bullish (LONG bias)."""
    return df['macd_line'].iloc[-1] > df['macd_signal'].iloc[-1]


# ╔═══════════════════════════════════════════════════════════╗
# ║                    TELEGRAM ALERT                        ║
# ╚═══════════════════════════════════════════════════════════╝

def send_telegram_alert(df_1h, df_4h):
    try:
        msg = (
            f"📊 *Trade Signal*\n"
            f"Time: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
            f"Symbol: *{symbol}*\n"
            f"Position: `{position}`\n"
            f"Price: `{df_1h['close'].iloc[-1]:.5f}`\n"
            f"1H EMA{ema_fast}: `{df_1h['ema_fast'].iloc[-1]:.5f}`\n"
            f"1H EMA{ema_slow}: `{df_1h['ema_slow'].iloc[-1]:.5f}`\n"
            f"4H SuperTrend: `{'GREEN' if supertrend_is_green(df_4h) else 'RED'}`\n"
            f"4H MACD line: `{df_4h['macd_line'].iloc[-1]:.5f}`\n"
            f"4H MACD signal: `{df_4h['macd_signal'].iloc[-1]:.5f}`\n"
        )
        bot.send_message(TELEGRAM_CHAT_ID, msg, parse_mode='Markdown')
    except Exception as e:
        print(f"Telegram send error: {e}")


# ╔═══════════════════════════════════════════════════════════╗
# ║                    MAIN LOOP                             ║
# ╚═══════════════════════════════════════════════════════════╝

def main_loop():
    global position, entry_price
    global prev_long_signal, prev_short_signal, first_iteration, last_closed_side

    position = get_current_position()
    print(f"Initial position: {position}")
    if position:
        entry_price = get_entry_price()
        print(f"Initial entry price: {entry_price}")

    prev_long_signal  = False
    prev_short_signal = False
    first_iteration   = True
    last_closed_side  = None  # reset on restart

    while True:
        try:
            # ── Fetch both timeframes ──
            df_1h = get_kline(timeframe_entry, limit=200)
            df_4h = get_kline(timeframe_trend, limit=200)

            if df_1h is None or df_4h is None:
                time.sleep(5)
                continue

            # ── 1H: EMA ──
            df_1h = add_ema(df_1h, ema_fast, ema_slow)
            ema_up = ema_trend_is_up(df_1h)  # EMA25 > EMA50 on 1H

            # ── 4H: SuperTrend + MACD ──
            df_4h['supertrend'], _, _ = calculate_supertrend(
                df_4h['high'], df_4h['low'], df_4h['close'],
                st_lookback, st_multiplier
            )
            st_green = supertrend_is_green(df_4h)

            df_4h = add_macd(df_4h)
            macd_bull = macd_is_bullish(df_4h)  # MACD line > signal line

            # ── Composite signal ──
            # LONG:  1H EMA trend up  +  4H SuperTrend GREEN  +  4H MACD bullish
            # SHORT: 1H EMA trend down + 4H SuperTrend RED    +  4H MACD bearish
            long_signal  =     ema_up and     st_green and     macd_bull
            short_signal = not ema_up and not st_green and not macd_bull

            # ── Detect new signal transition ──
            if first_iteration:
                prev_long_signal  = long_signal
                prev_short_signal = short_signal
                new_long_transition  = False
                new_short_transition = False
                print(f"Startup sync: LONG={long_signal} SHORT={short_signal}. "
                      f"(1H EMA up={ema_up}, 4H ST green={st_green}, 4H MACD bull={macd_bull})")
                first_iteration = False
            else:
                new_long_transition  = long_signal  and not prev_long_signal
                new_short_transition = short_signal and not prev_short_signal
                prev_long_signal  = long_signal
                prev_short_signal = short_signal

            pnl = get_unrealized_pnl_percentage() or 0.0

            if position and entry_price is None:
                entry_price = get_entry_price()

            # ═══════════════ STOP LOSS ═══════════════
            if position and pnl <= stop_loss_pct:
                side_before_close = position
                print(f"{datetime.now()} - STOP LOSS  PnL={pnl:.2f}%")
                close_position('SELL' if position == 'LONG' else 'BUY')
                position         = None
                entry_price      = None
                last_closed_side = side_before_close
                print(f"  → Anti-reentry: blocking {last_closed_side} signals "
                      f"until opposite signal appears.")
                send_telegram_alert(df_1h, df_4h)
                time.sleep(5)
                continue

            # ═══════════════ TAKE PROFIT ═══════════════
            if position and pnl >= take_profit_pct:
                side_before_close = position
                print(f"{datetime.now()} - TAKE PROFIT  PnL={pnl:.2f}%  → closing full position")
                close_full_position()
                position         = None
                entry_price      = None
                last_closed_side = side_before_close
                print(f"  → Anti-reentry: blocking {last_closed_side} signals "
                      f"until opposite signal appears.")
                send_telegram_alert(df_1h, df_4h)
                time.sleep(5)
                continue

            # ═══════════════ LONG ENTRY ═══════════════
            if position != 'LONG' and new_long_transition:
                if last_closed_side == 'LONG':
                    print(f"  → Signal LONG ignored: last closed was LONG, "
                          f"waiting for SHORT signal first.")
                else:
                    if position == 'SHORT':
                        close_position('BUY')
                    execute_trade('BUY')
                    entry_price      = get_entry_price()
                    last_closed_side = None   # reset: we entered the opposite side
                    send_telegram_alert(df_1h, df_4h)

            # ═══════════════ SHORT ENTRY ═══════════════
            if position != 'SHORT' and new_short_transition:
                if last_closed_side == 'SHORT':
                    print(f"  → Signal SHORT ignored: last closed was SHORT, "
                          f"waiting for LONG signal first.")
                else:
                    if position == 'LONG':
                        close_position('SELL')
                    execute_trade('SELL')
                    entry_price      = get_entry_price()
                    last_closed_side = None   # reset: we entered the opposite side
                    send_telegram_alert(df_1h, df_4h)

            # ═══════════════ STATUS PRINT ═══════════════
            print(f"\n{datetime.now()}")
            print(f"Symbol: {symbol}")
            print(f"Position: {position}")
            print(f"Entry price: {entry_price}")
            print(f"PnL: {pnl:.2f}%")
            print(f"1H Close: {df_1h['close'].iloc[-1]:.5f}  |  "
                  f"EMA{ema_fast}: {df_1h['ema_fast'].iloc[-1]:.5f}  |  "
                  f"EMA{ema_slow}: {df_1h['ema_slow'].iloc[-1]:.5f}  |  "
                  f"EMA-up: {ema_up}")
            print(f"4H Close: {df_4h['close'].iloc[-1]:.5f}  |  "
                  f"ST: {'GREEN' if st_green else 'RED'}  |  "
                  f"MACD line: {df_4h['macd_line'].iloc[-1]:.5f}  |  "
                  f"MACD sig: {df_4h['macd_signal'].iloc[-1]:.5f}  |  "
                  f"MACD bull: {macd_bull}")
            print(f"Composite: LONG={long_signal} SHORT={short_signal}  |  "
                  f"New: LONG={new_long_transition} SHORT={new_short_transition}")
            print(f"Blocked side (anti-reentry): {last_closed_side}")

            time.sleep(5)

        except KeyboardInterrupt:
            print("Strategy stopped by user")
            break
        except Exception as e:
            print(f"Main loop error: {e}")
            time.sleep(1)


if __name__ == "__main__":
    try:
        print("Testing connection...")
        balance = session.get_wallet_balance(accountType="UNIFIED")
        print("Balance check successful!")
        print("Available balance:", balance['result']['list'][0]['coin'][0]['availableToWithdraw'])
        main_loop()
    except Exception as e:
        print(f"Init failed: {e}")
API_KEY = 'XOT2sklYFvNGEFAakK'
API_SECRET = 'vPUEhp2jsfIDJSgIq7I3fgOzy9rbCEXml8OE'

# ========== Telegram API tokens ==========
TELEGRAM_BOT_TOKEN = '8968569374:AAGW76iTBj-dcA6hmQ3EgkO5pwbExNAuijA'
TELEGRAM_CHAT_ID = '5650732610'

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
session = HTTP(api_key=API_KEY, api_secret=API_SECRET)

# ========== Symbol & timeframe ==========
symbol = 'SOLUSDT'
timeframe_entry = '60'     # 1H   — EMA + trend alignment (Bybit: 60 = 1 hour)
timeframe_trend  = '240'   # 4H   — SuperTrend + MACD (Bybit: 240 = 4 hours)

# ========== Position size ==========
qty = 2  # base entry qty (USDT)

# ========== EMA params (1H) ==========
ema_fast = 25
ema_slow = 50

# ========== SuperTrend params (4H) ==========
st_lookback   = 10
st_multiplier = 3

# ========== MACD params (4H) ==========
macd_fast   = 12
macd_slow   = 26
macd_signal = 9

# ========== Take-profit ladder thresholds (% PnL) ==========
TP1_PCT = 4.0    # first partial TP qty
TP2_PCT = 8.0    # second partial TP qty
TP3_PCT = 12.0    # final TP qty

# ========== Stop-loss (% PnL) ==========
stop_loss_pct = -90.0

# ========== State ==========
position          = None
status            = None
entry_price       = None
breakeven_active  = False

# Anti-reentry: after a position closes (TP/SL/BE/partial to zero),
# block signals in the same direction until the opposite signal fires.
last_closed_side  = None   # 'LONG' or 'SHORT' or None

prev_long_signal  = False
prev_short_signal = False
first_iteration   = True


# ╔═══════════════════════════════════════════════════════════╗
# ║                       DATA FETCH                         ║
# ╚═══════════════════════════════════════════════════════════╝

def get_kline(interval: str, limit: int = 200) -> pd.DataFrame | None:
    """Fetch klines for a given Bybit interval."""
    resp = session.get_kline(
        category="linear", symbol=symbol,
        interval=interval, limit=limit
    )
    if not resp or 'result' not in resp or 'list' not in resp['result']:
        print(f"Error: No data for interval {interval}")
        return None
    df = pd.DataFrame(resp['result']['list'], columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume', 'turnover'
    ])
    df = df[::-1].reset_index(drop=True)
    df['timestamp'] = pd.to_datetime(df['timestamp'].astype(int), unit='ms')
    for c in ['open', 'high', 'low', 'close', 'volume']:
        df[c] = df[c].astype(float)
    return df


# ╔═══════════════════════════════════════════════════════════╗
# ║                   POSITION / PnL                         ║
# ╚═══════════════════════════════════════════════════════════╝

def get_current_position() -> str | None:
    try:
        resp = session.get_positions(category="linear", symbol=symbol)
        for pos in resp.get('result', {}).get('list', []):
            if float(pos.get('size', 0)) > 0:
                return 'LONG' if pos['side'] == 'Buy' else 'SHORT'
        return None
    except Exception as e:
        print(f"Position check error: {e}")
        return None


def get_position_size() -> float:
    try:
        resp = session.get_positions(category="linear", symbol=symbol)
        for pos in resp.get('result', {}).get('list', []):
            size = float(pos.get('size', 0))
            if size > 0:
                return size
        return 0.0
    except Exception as e:
        print(f"Position size error: {e}")
        return 0.0


def get_entry_price() -> float | None:
    try:
        resp = session.get_positions(category="linear", symbol=symbol)
        for pos in resp.get('result', {}).get('list', []):
            if float(pos.get('size', 0)) > 0:
                return float(pos.get('avgPrice', 0))
        return None
    except Exception as e:
        print(f"Entry price error: {e}")
        return None


def get_unrealized_pnl_percentage() -> float:
    try:
        resp = session.get_positions(category="linear", symbol=symbol, settleCoin="USDT")
        if resp.get("retCode") != 0:
            print(f"PnL API error: {resp.get('retMsg')}")
            return 0.0
        positions = resp.get("result", {}).get("list", [])
        if not positions:
            return 0.0
        for pos in positions:
            size = float(pos.get("size", 0))
            if size == 0:
                continue
            upnl = float(pos.get("unrealisedPnl", 0))
            pval = float(pos.get("positionValue", 0))
            if pval > 0:
                return (upnl / pval) * 1000
        return 0.0
    except Exception as e:
        print(f"PnL error: {e}")
        return 0.0


# ╔═══════════════════════════════════════════════════════════╗
# ║                      TRADE EXEC                          ║
# ╚═══════════════════════════════════════════════════════════╝

def _base_params(reduce_only: bool = False) -> dict:
    p = {
        "category": "linear",
        "symbol": symbol,
        "orderType": "Market",
        "qty": str(qty),
        "timeInForce": "GTC",
    }
    if reduce_only:
        p["reduceOnly"] = True
    return p


def execute_trade(signal: str):
    global position
    side = "Buy" if signal == 'BUY' else "Sell"
    side_name = 'LONG' if signal == 'BUY' else 'SHORT'
    print(f"{datetime.now()} - ENTER {side_name}  qty={qty}")
    session.place_order(**_base_params(), side=side)
    position = side_name


def close_position(signal: str):
    """Close the *opposite* position.  signal='SELL' → close LONG; signal='BUY' → close SHORT."""
    side = "Sell" if signal == 'SELL' else "Buy"
    closing = 'LONG' if signal == 'SELL' else 'SHORT'
    print(f"{datetime.now()} - CLOSE {closing}  qty={qty}")
    session.place_order(**_base_params(reduce_only=True), side=side)


def partial_tp(qty_tp: float, label: str = "TP"):
    """Take profit on a portion of the open position."""
    side = "Sell" if position == 'LONG' else "Buy"
    print(f"{datetime.now()} - {label}  qty={qty_tp}")
    params = _base_params(reduce_only=True)
    params["qty"] = str(qty_tp)
    session.place_order(**params, side=side)


# ╔═══════════════════════════════════════════════════════════╗
# ║                    INDICATORS                            ║
# ╚═══════════════════════════════════════════════════════════╝

def add_ema(df: pd.DataFrame, fast: int = ema_fast, slow: int = ema_slow) -> pd.DataFrame:
    df['ema_fast'] = df['close'].ewm(span=fast, adjust=False).mean()
    df['ema_slow'] = df['close'].ewm(span=slow, adjust=False).mean()
    return df


def ema_trend_is_up(df: pd.DataFrame) -> bool:
    """EMA fast > EMA slow on the last bar?"""
    return df['ema_fast'].iloc[-1] > df['ema_slow'].iloc[-1]


def calculate_supertrend(high, low, close,
                         lookback: int = st_lookback,
                         multiplier: int = st_multiplier):
    """Returns (supertrend_series, uptrend_series, downtrend_series)."""
    high  = pd.Series(high).astype(float)
    low   = pd.Series(low).astype(float)
    close = pd.Series(close).astype(float)

    tr1 = high - low
    tr2 = abs(high - close.shift(1))
    tr3 = abs(low  - close.shift(1))
    tr  = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.ewm(span=lookback, adjust=False).mean()

    hl_avg      = (high + low) / 2
    upper_band  = hl_avg + multiplier * atr
    lower_band  = hl_avg - multiplier * atr

    final_upper = pd.Series(index=upper_band.index, dtype=float)
    final_lower = pd.Series(index=lower_band.index, dtype=float)

    for i in range(len(final_upper)):
        if i == 0:
            final_upper.iloc[i] = upper_band.iloc[i]
            final_lower.iloc[i] = lower_band.iloc[i]
        else:
            final_upper.iloc[i] = (
                upper_band.iloc[i]
                if (upper_band.iloc[i] < final_upper.iloc[i-1]) or
                   (close.iloc[i-1] > final_upper.iloc[i-1])
                else final_upper.iloc[i-1]
            )
            final_lower.iloc[i] = (
                lower_band.iloc[i]
                if (lower_band.iloc[i] > final_lower.iloc[i-1]) or
                   (close.iloc[i-1] < final_lower.iloc[i-1])
                else final_lower.iloc[i-1]
            )

    supertrend = pd.Series(index=close.index, dtype=float)
    for i in range(len(supertrend)):
        if i == 0:
            supertrend.iloc[i] = final_upper.iloc[i]
        elif supertrend.iloc[i-1] == final_upper.iloc[i-1]:
            supertrend.iloc[i] = (
                final_lower.iloc[i] if close.iloc[i] > final_upper.iloc[i]
                else final_upper.iloc[i]
            )
        elif supertrend.iloc[i-1] == final_lower.iloc[i-1]:
            supertrend.iloc[i] = (
                final_upper.iloc[i] if close.iloc[i] < final_lower.iloc[i]
                else final_lower.iloc[i]
            )
        else:
            supertrend.iloc[i] = supertrend.iloc[i-1]

    uptrend   = pd.Series(np.where(close > supertrend, supertrend, np.nan), index=close.index)
    downtrend = pd.Series(np.where(close < supertrend, supertrend, np.nan), index=close.index)
    return supertrend, uptrend, downtrend


def supertrend_is_green(df: pd.DataFrame) -> bool:
    return df['close'].iloc[-1] > df['supertrend'].iloc[-1]


def add_macd(df: pd.DataFrame,
             fast: int = macd_fast,
             slow: int = macd_slow,
             signal: int = macd_signal) -> pd.DataFrame:
    """Add MACD line, signal line, and histogram to the dataframe."""
    ema_f = df['close'].ewm(span=fast, adjust=False).mean()
    ema_s = df['close'].ewm(span=slow, adjust=False).mean()
    df['macd_line']   = ema_f - ema_s
    df['macd_signal'] = df['macd_line'].ewm(span=signal, adjust=False).mean()
    df['macd_hist']   = df['macd_line'] - df['macd_signal']
    return df


def macd_is_bullish(df: pd.DataFrame) -> bool:
    """MACD line > signal line → bullish (LONG bias)."""
    return df['macd_line'].iloc[-1] > df['macd_signal'].iloc[-1]


# ╔═══════════════════════════════════════════════════════════╗
# ║                    TELEGRAM ALERT                        ║
# ╚═══════════════════════════════════════════════════════════╝

def send_telegram_alert(df_1h, df_4h):
    try:
        msg = (
            f"📊 *Trade Signal*\n"
            f"Time: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
            f"Symbol: *{symbol}*\n"
            f"Position: `{position}`\n"
            f"Price: `{df_1h['close'].iloc[-1]:.5f}`\n"
            f"1H EMA{ema_fast}: `{df_1h['ema_fast'].iloc[-1]:.5f}`\n"
            f"1H EMA{ema_slow}: `{df_1h['ema_slow'].iloc[-1]:.5f}`\n"
            f"4H SuperTrend: `{'GREEN' if supertrend_is_green(df_4h) else 'RED'}`\n"
            f"4H MACD line: `{df_4h['macd_line'].iloc[-1]:.5f}`\n"
            f"4H MACD signal: `{df_4h['macd_signal'].iloc[-1]:.5f}`\n"
        )
        bot.send_message(TELEGRAM_CHAT_ID, msg, parse_mode='Markdown')
    except Exception as e:
        print(f"Telegram send error: {e}")


# ╔═══════════════════════════════════════════════════════════╗
# ║                    MAIN LOOP                             ║
# ╚═══════════════════════════════════════════════════════════╝

def main_loop():
    global position, status, entry_price, breakeven_active
    global prev_long_signal, prev_short_signal, first_iteration, last_closed_side

    position = get_current_position()
    print(f"Initial position: {position}")
    if position:
        entry_price = get_entry_price()
        print(f"Initial entry price: {entry_price}")

    prev_long_signal  = False
    prev_short_signal = False
    first_iteration   = True
    last_closed_side  = None  # reset on restart

    while True:
        try:
            # ── Fetch both timeframes ──
            df_1h = get_kline(timeframe_entry, limit=200)
            df_4h = get_kline(timeframe_trend, limit=200)

            if df_1h is None or df_4h is None:
                time.sleep(5)
                continue

            # ── 1H: EMA ──
            df_1h = add_ema(df_1h, ema_fast, ema_slow)
            ema_up = ema_trend_is_up(df_1h)  # EMA25 > EMA50 on 1H

            # ── 4H: SuperTrend + MACD ──
            df_4h['supertrend'], _, _ = calculate_supertrend(
                df_4h['high'], df_4h['low'], df_4h['close'],
                st_lookback, st_multiplier
            )
            st_green = supertrend_is_green(df_4h)

            df_4h = add_macd(df_4h)
            macd_bull = macd_is_bullish(df_4h)  # MACD line > signal line

            # ── Composite signal ──
            # LONG:  1H EMA trend up  +  4H SuperTrend GREEN  +  4H MACD bullish
            # SHORT: 1H EMA trend down + 4H SuperTrend RED    +  4H MACD bearish
            long_signal  =     ema_up and     st_green and     macd_bull
            short_signal = not ema_up and not st_green and not macd_bull

            # ── Detect new signal transition ──
            if first_iteration:
                prev_long_signal  = long_signal
                prev_short_signal = short_signal
                new_long_transition  = False
                new_short_transition = False
                print(f"Startup sync: LONG={long_signal} SHORT={short_signal}. "
                      f"(1H EMA up={ema_up}, 4H ST green={st_green}, 4H MACD bull={macd_bull})")
                first_iteration = False
            else:
                new_long_transition  = long_signal  and not prev_long_signal
                new_short_transition = short_signal and not prev_short_signal
                prev_long_signal  = long_signal
                prev_short_signal = short_signal

            pnl = get_unrealized_pnl_percentage() or 0.0

            if position and entry_price is None:
                entry_price = get_entry_price()

            # ═══════════════ BREAKEVEN STOP ═══════════════
            if breakeven_active and position and entry_price:
                current_price = df_1h['close'].iloc[-1]
                hit_be = (
                    (position == 'LONG'  and current_price <= entry_price) or
                    (position == 'SHORT' and current_price >= entry_price)
                )
                if hit_be:
                    side_before_close = position   # LONG or SHORT
                    remaining = get_position_size()
                    print(f"{datetime.now()} - BREAKEVEN STOP @ {current_price:.5f} "
                          f"(entry {entry_price:.5f}, remaining {remaining})")
                    if remaining > 0:
                        partial_tp(remaining, "BE-STOP")
                    breakeven_active = False
                    entry_price      = None
                    status           = None
                    position         = None
                    last_closed_side = side_before_close
                    print(f"  → Anti-reentry: blocking {last_closed_side} signals "
                          f"until opposite signal appears.")
                    send_telegram_alert(df_1h, df_4h)
                    time.sleep(5)
                    continue

            # ═══════════════ STOP LOSS ═══════════════
            if position and pnl <= stop_loss_pct:
                side_before_close = position
                print(f"{datetime.now()} - STOP LOSS  PnL={pnl:.2f}%")
                close_position('SELL' if position == 'LONG' else 'BUY')
                position         = None
                breakeven_active = False
                entry_price      = None
                status           = None
                last_closed_side = side_before_close
                print(f"  → Anti-reentry: blocking {last_closed_side} signals "
                      f"until opposite signal appears.")
                send_telegram_alert(df_1h, df_4h)
                time.sleep(5)
                continue

            # ═══════════════ LONG ENTRY ═══════════════
            if position != 'LONG' and new_long_transition:
                if last_closed_side == 'LONG':
                    print(f"  → Signal LONG ignored: last closed was LONG, "
                          f"waiting for SHORT signal first.")
                else:
                    if position == 'SHORT':
                        close_position('BUY')
                    execute_trade('BUY')
                    status           = None
                    breakeven_active = False
                    entry_price      = get_entry_price()
                    last_closed_side = None   # reset: we entered the opposite side
                    send_telegram_alert(df_1h, df_4h)

            # ═══════════════ LONG TP LADDER ═══════════════
            elif position == 'LONG':
                if status is None and pnl >= TP1_PCT:
                    partial_tp(1.2, "TP1")
                    status = 'FIRST_TP'
                    if entry_price is None:
                        entry_price = get_entry_price()
                elif status == 'FIRST_TP' and pnl >= TP2_PCT:
                    partial_tp(0.6, "TP2")
                    status = 'SECOND_TP'
                    if entry_price is None:
                        entry_price = get_entry_price()
                    breakeven_active = True
                elif status == 'SECOND_TP' and pnl >= TP3_PCT:
                    partial_tp(0.2, "TP3-FINAL")
                    status           = None
                    breakeven_active = False
                    entry_price      = None
                    position         = None
                    last_closed_side = 'LONG'
                    print(f"  → Anti-reentry: blocking LONG signals "
                          f"until SHORT signal appears.")

            # ═══════════════ SHORT ENTRY ═══════════════
            if position != 'SHORT' and new_short_transition:
                if last_closed_side == 'SHORT':
                    print(f"  → Signal SHORT ignored: last closed was SHORT, "
                          f"waiting for LONG signal first.")
                else:
                    if position == 'LONG':
                        close_position('SELL')
                    execute_trade('SELL')
                    status           = None
                    breakeven_active = False
                    entry_price      = get_entry_price()
                    last_closed_side = None   # reset: we entered the opposite side
                    send_telegram_alert(df_1h, df_4h)

            # ═══════════════ SHORT TP LADDER ═══════════════
            elif position == 'SHORT':
                if status is None and pnl >= TP1_PCT:
                    partial_tp(1.2, "TP1")
                    status = 'FIRST_TP'
                    if entry_price is None:
                        entry_price = get_entry_price()
                elif status == 'FIRST_TP' and pnl >= TP2_PCT:
                    partial_tp(0.6, "TP2")
                    status = 'SECOND_TP'
                    if entry_price is None:
                        entry_price = get_entry_price()
                    breakeven_active = True
                elif status == 'SECOND_TP' and pnl >= TP3_PCT:
                    partial_tp(0.2, "TP3-FINAL")
                    status           = None
                    breakeven_active = False
                    entry_price      = None
                    position         = None
                    last_closed_side = 'SHORT'
                    print(f"  → Anti-reentry: blocking SHORT signals "
                          f"until LONG signal appears.")

            # ═══════════════ STATUS PRINT ═══════════════
            print(f"\n{datetime.now()}")
            print(f"Symbol: {symbol}")
            print(f"Position: {position}  |  Status: {status}")
            print(f"Entry price: {entry_price}  |  Breakeven: {breakeven_active}")
            print(f"PnL: {pnl:.2f}%")
            print(f"1H Close: {df_1h['close'].iloc[-1]:.5f}  |  "
                  f"EMA{ema_fast}: {df_1h['ema_fast'].iloc[-1]:.5f}  |  "
                  f"EMA{ema_slow}: {df_1h['ema_slow'].iloc[-1]:.5f}  |  "
                  f"EMA-up: {ema_up}")
            print(f"4H Close: {df_4h['close'].iloc[-1]:.5f}  |  "
                  f"ST: {'GREEN' if st_green else 'RED'}  |  "
                  f"MACD line: {df_4h['macd_line'].iloc[-1]:.5f}  |  "
                  f"MACD sig: {df_4h['macd_signal'].iloc[-1]:.5f}  |  "
                  f"MACD bull: {macd_bull}")
            print(f"Composite: LONG={long_signal} SHORT={short_signal}  |  "
                  f"New: LONG={new_long_transition} SHORT={new_short_transition}")
            print(f"Blocked side (anti-reentry): {last_closed_side}")

            time.sleep(5)

        except KeyboardInterrupt:
            print("Strategy stopped by user")
            break
        except Exception as e:
            print(f"Main loop error: {e}")
            time.sleep(1)


if __name__ == "__main__":
    try:
        print("Testing connection...")
        balance = session.get_wallet_balance(accountType="UNIFIED")
        print("Balance check successful!")
        print("Available balance:", balance['result']['list'][0]['coin'][0]['availableToWithdraw'])
        main_loop()
    except Exception as e:
        print(f"Init failed: {e}")
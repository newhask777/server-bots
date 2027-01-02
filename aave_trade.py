import pandas as pd
from pybit.unified_trading import HTTP
import time
from datetime import datetime
import numpy as np
import telebot
import os

# type V3


# ========== Bybit API tokens ==========
API_KEY = '4du8yGi9iQTDgWmaag'
API_SECRET = 'Za60fvGuGANJ5tDwirJFWaocT97RZ519jt01'

# ========== Telegram API tokens ==========
TELEGRAM_BOT_TOKEN = '8968569374:AAGW76iTBj-dcA6hmQ3EgkO5pwbExNAuijA'
TELEGRAM_CHAT_ID = '5650732610'

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
session = HTTP(api_key=API_KEY, api_secret=API_SECRET)

# ========== Symbol & timeframe ==========
symbol = 'AVAXUSDT'
timeframe_entry = '60'     # 1H — EMA + trend alignment (Bybit: 60 = 1 hour)
timeframe_trend  = '240'   # 4H — SuperTrend + MACD (Bybit: 240 = 4 hours)
timeframe_daily  = 'D'     # 1D — trend direction filter (Bybit: D = 1 day)

# ========== Position size ==========
qty = 1 # base entry qty (USDT)

# ========== 1D Trend Filter ==========
ema_daily = 20  # 1D EMA20 — only LONG above, only SHORT below

# ========== EMA params (1H) — v2: faster reaction ==========
ema_fast = 7    # was 25 -> 20 for quicker trend detection
ema_slow = 20

# ========== SuperTrend params (4H) — v2: more sensitive ==========
st_lookback   = 12   # was 10 -> 12 for smoother ATR
st_multiplier = 2.5  # was 3  -> 2.5 for tighter bands

# ========== MACD params (4H) — unchanged ==========
macd_fast   = 12
macd_slow   = 26
macd_signal = 9

# ========== Take-profit (% PnL) — v2: wider target ==========
take_profit_pct = 5.0   # was 4.0 -> 5.0 (backtest: 19/27 TP hits)

# ========== Stop-loss (% PnL) — v2: tighter ==========
stop_loss_pct = -30.0   # was -30.0 -> -12.0 (backtest: 0 SL hits, safer)

# ========== State ==========
position          = None
entry_price       = None
trend_label       = '???'  # 'BULL (>EMA20)' or 'BEAR (<EMA20)'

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
# ║                  1D TREND FILTER                         ║
# ╚═══════════════════════════════════════════════════════════╝

def get_daily_trend() -> bool | None:
    """
    Fetch 1D candles and compute EMA20.
    Returns True if close > EMA20 (bullish daily trend),
            False if close < EMA20 (bearish),
            None on API error.
    """
    try:
        resp = session.get_kline(
            category="linear", symbol=symbol,
            interval=timeframe_daily, limit=200
        )
        if not resp or 'result' not in resp or 'list' not in resp['result']:
            print("Daily trend: empty response")
            return None
        df = pd.DataFrame(resp['result']['list'], columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume', 'turnover'
        ])
        df = df[::-1].reset_index(drop=True)
        df['close'] = df['close'].astype(float)
        df['ema_daily'] = df['close'].ewm(span=ema_daily, adjust=False).mean()
        return df['close'].iloc[-1] > df['ema_daily'].iloc[-1]
    except Exception as e:
        print(f"Daily trend fetch error: {e}")
        return None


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
    """Close the *opposite* position. signal='SELL' -> close LONG; signal='BUY' -> close SHORT."""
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
    """MACD line > signal line -> bullish (LONG bias)."""
    return df['macd_line'].iloc[-1] > df['macd_signal'].iloc[-1]


# ╔═══════════════════════════════════════════════════════════╗
# ║                    TELEGRAM ALERT                        ║
# ╚═══════════════════════════════════════════════════════════╝

def send_telegram_alert(df_1h, df_4h):
    try:
        pnl_str = f"{get_unrealized_pnl_percentage():.2f}%"
        msg = (
            f"📊 *v3 — 1D EMA{ema_daily} Filter*\n"
            f"Time: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
            f"Symbol: *{symbol}*\n"
            f"Position: `{position}`\n"
            f"Price: `{df_1h['close'].iloc[-1]:.5f}`\n"
            f"PnL: `{pnl_str}`\n"
            f"1D Trend: `{trend_label}`\n"
            f"1H EMA{ema_fast}: `{df_1h['ema_fast'].iloc[-1]:.5f}`\n"
            f"1H EMA{ema_slow}: `{df_1h['ema_slow'].iloc[-1]:.5f}`\n"
            f"4H SuperTrend: `{'GREEN' if supertrend_is_green(df_4h) else 'RED'}`\n"
            f"4H MACD line: `{df_4h['macd_line'].iloc[-1]:.5f}`\n"
            f"4H MACD signal: `{df_4h['macd_signal'].iloc[-1]:.5f}`\n"
            f"TP: +{take_profit_pct}% | SL: {stop_loss_pct}%"
        )
        bot.send_message(TELEGRAM_CHAT_ID, msg, parse_mode='Markdown')
    except Exception as e:
        print(f"Telegram send error: {e}")


# ╔═══════════════════════════════════════════════════════════╗
# ║                    MAIN LOOP                             ║
# ╚═══════════════════════════════════════════════════════════╝

def main_loop():
    global position, entry_price, trend_label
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
            # ── 1D Trend Filter ──
            daily_trend_up = get_daily_trend()
            if daily_trend_up is None:
                print(f"{datetime.now()} - WARNING: Could not fetch 1D trend, retrying in 30s")
                time.sleep(30)
                continue
            trend_label = f'BULL (>EMA{ema_daily})' if daily_trend_up else f'BEAR (<EMA{ema_daily})'

            # ── Fetch 1H + 4H ──
            df_1h = get_kline(timeframe_entry, limit=200)
            df_4h = get_kline(timeframe_trend, limit=200)

            if df_1h is None or df_4h is None:
                time.sleep(5)
                continue

            # ── 1H: EMA ──
            df_1h = add_ema(df_1h, ema_fast, ema_slow)
            ema_up = ema_trend_is_up(df_1h)  # EMA20 > EMA50 on 1H

            # ── 4H: SuperTrend + MACD ──
            df_4h['supertrend'], _, _ = calculate_supertrend(
                df_4h['high'], df_4h['low'], df_4h['close'],
                st_lookback, st_multiplier
            )
            st_green = supertrend_is_green(df_4h)

            df_4h = add_macd(df_4h)
            macd_bull = macd_is_bullish(df_4h)  # MACD line > signal line

            # ── Raw composite signal (1H + 4H only) ──
            raw_long  =     ema_up and     st_green and     macd_bull
            raw_short = not ema_up and not st_green and not macd_bull

            # ── Apply 1D Trend Filter ──
            # LONG  only when 1D > EMA20 (bullish daily trend)
            # SHORT only when 1D < EMA20 (bearish daily trend)
            long_signal  = raw_long  and daily_trend_up
            short_signal = raw_short and not daily_trend_up

            # ── Detect new signal transition ──
            if first_iteration:
                prev_long_signal  = long_signal
                prev_short_signal = short_signal
                new_long_transition  = False
                new_short_transition = False
                print(f"Startup sync: 1D={trend_label} | "
                      f"LONG={long_signal} SHORT={short_signal}. "
                      f"(Raw: LONG={raw_long} SHORT={raw_short}) "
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
                print(f"  -> Anti-reentry: blocking {last_closed_side} signals "
                      f"until opposite signal appears.")
                send_telegram_alert(df_1h, df_4h)
                time.sleep(5)
                continue

            # ═══════════════ TAKE PROFIT ═══════════════
            if position and pnl >= take_profit_pct:
                side_before_close = position
                print(f"{datetime.now()} - TAKE PROFIT  PnL={pnl:.2f}%  -> closing full position")
                close_full_position()
                position         = None
                entry_price      = None
                last_closed_side = side_before_close
                print(f"  -> Anti-reentry: blocking {last_closed_side} signals "
                      f"until opposite signal appears.")
                send_telegram_alert(df_1h, df_4h)
                time.sleep(5)
                continue

            # ═══════════════ LONG ENTRY ═══════════════
            if position != 'LONG' and new_long_transition:
                if last_closed_side == 'LONG':
                    print(f"  -> Signal LONG ignored: last closed was LONG, "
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
                    print(f"  -> Signal SHORT ignored: last closed was SHORT, "
                          f"waiting for LONG signal first.")
                else:
                    if position == 'LONG':
                        close_position('SELL')
                    execute_trade('SELL')
                    entry_price      = get_entry_price()
                    last_closed_side = None   # reset: we entered the opposite side
                    send_telegram_alert(df_1h, df_4h)

            # ═══════════════ STATUS PRINT ═══════════════
            print(f"\n{datetime.now()}  1D: {trend_label}")
            print(f"{'='*50}")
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
                  f"New: LONG={new_long_transition} SHORT={new_short_transition}  |  "
                  f"Raw: LONG={raw_long} SHORT={raw_short}")
            print(f"Blocked side (anti-reentry): {last_closed_side}")

            time.sleep(5)

        except KeyboardInterrupt:
            print("Strategy stopped by user")
            break
        except Exception as e:
            print(f"Main loop error: {e}")
            time.sleep(1)


if __name__ == "__main__":
    # Load .env if exists
    try:
        from dotenv import load_dotenv
        load_dotenv()
        if os.getenv('API_KEY'): API_KEY = os.getenv('API_KEY')
        if os.getenv('API_SECRET'): API_SECRET = os.getenv('API_SECRET')
        if os.getenv('TELEGRAM_BOT_TOKEN'): TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
        if os.getenv('TELEGRAM_CHAT_ID'): TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID')
        session = HTTP(api_key=API_KEY, api_secret=API_SECRET)
    except ImportError:
        pass  # python-dotenv not installed, using hardcoded keys

    trend_label = '???'
    try:
        print("=" * 60)
        print("  STRATEGY v3 — 1D EMA20 Trend Filter")
        print(f"  1D Filter: LONG only > EMA{ema_daily}, SHORT only < EMA{ema_daily}")
        print(f"  TP=+{take_profit_pct}%  |  SL={stop_loss_pct}%")
        print(f"  EMA {ema_fast}/{ema_slow}  |  ST ({st_lookback},{st_multiplier})")
        print(f"  MACD ({macd_fast},{macd_slow},{macd_signal})")
        print("=" * 60)
        print("Testing connection...")
        try:
            balance = session.get_wallet_balance(accountType="UNIFIED")
            print("Balance check successful!")
            print("Available balance:", balance['result']['list'][0]['coin'][0]['availableToWithdraw'])
        except Exception:
            print("Balance check skipped (API key may be restricted)")
        print(f"Daily trend: {trend_label}")
        main_loop()
    except Exception as e:
        print(f"Init failed: {e}")
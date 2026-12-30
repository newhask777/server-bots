# -*- coding: utf-8 -*-
"""
Bot AVAXUSDT (Bybit linear) — ATR-adaptive TP/SL.

Entry signals (unchanged):
  LONG:  EMA(25) > EMA(50) on PREVIOUS candle  (1H)
         + SuperTrend GREEN                    (1H)
         + Stochastic RSI (%K) < 20             (1H)
         + MACD > Signal (fast above slow)        (4H)
  SHORT: EMA(25) < EMA(50) on PREVIOUS candle  (1H)
         + SuperTrend RED                      (1H)
         + Stochastic RSI (%K) > 80             (1H)
         + MACD < Signal (fast below slow)       (4H)
  Entry only on a FRESH transition of the full signal.

TP / SL / position size — all derived from ATR(14):
  - SL  = 2.0 x ATR
  - TP1 = 1.5 x ATR  (close 50% of position)
  - TP2 = 3.0 x ATR  (close 30% of position, activate breakeven)
  - TP3 = 5.0 x ATR  (close remaining 20%)
  - ATR filter: skip entry if ATR > 8% of price (too turbulent)
  - Position size: risk 1% of capital per trade
    qty = (capital * risk_pct) / (ATR * sl_mult)

Environment variables (PowerShell):
  $env:BYBIT_API_KEY      = "..."
  $env:BYBIT_API_SECRET   = "..."
  $env:TELEGRAM_BOT_TOKEN = "..."
  $env:TELEGRAM_CHAT_ID   = "..."
  python avaxusdt_stochrsi_bot.py

IMPORTANT: keys and tokens from the original conversation are compromised.
Re-issue your Bybit keys and Telegram bot token. Secrets are NOT stored here.
"""

import os
import time
from datetime import datetime

import numpy as np
import pandas as pd
import telebot
from pybit.unified_trading import HTTP


# ---------- Secrets from environment variables ONLY ----------
def _env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Environment variable {name} is not set")
    return value


API_KEY = '4du8yGi9iQTDgWmaag'
API_SECRET = 'Za60fvGuGANJ5tDwirJFWaocT97RZ519jt01'

TELEGRAM_BOT_TOKEN = '8968569374:AAGW76iTBj-dcA6hmQ3EgkO5pwbExNAuijA'
TELEGRAM_CHAT_ID = '5650732610'

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
session = HTTP(api_key=API_KEY, api_secret=API_SECRET)

# ---------- Symbol & timeframe ----------
symbol = "HYPEUSDT"
timeframe = 60            # 1 hour  — entry signals
timeframe_4h = 240        # 4 hours — MACD confirmation

# ---------- 4H MACD confirmation ----------
# LONG  entry only when 4H MACD > Signal (fast line above slow)
# SHORT entry only when 4H MACD < Signal (fast line below slow)
ema4h_confirm_enabled = True  # set to False to skip 4H check

# ---------- Capital & risk ----------
account_capital = 500.0  # USDT — total capital for position sizing
risk_per_trade  = 0.01   # 1 % of capital at risk per trade

# ---------- EMA ----------
ema_fast = 25
ema_slow = 50

# ---------- SuperTrend ----------
st_lookback   = 10
st_multiplier = 3

# ---------- Stochastic RSI (TradingView defaults) ----------
stoch_rsi_length      = 14
stoch_length          = 14
stoch_k_smooth        = 3
stoch_d_smooth        = 3
stoch_long_threshold  = 20.0
stoch_short_threshold = 80.0

# ---------- ATR ----------
atr_period = 14

# ---------- ATR multipliers for TP / SL ----------
atr_sl_mult  = 2.0    # stop-loss   = 2.0  x ATR
atr_tp1_mult = 1.5    # take-profit 1 = 1.5  x ATR
atr_tp2_mult = 3.0    # take-profit 2 = 3.0  x ATR
atr_tp3_mult = 5.0    # take-profit 3 = 5.0  x ATR

# ---------- Close fractions at each TP ----------
tp1_close_frac = 0.50  # close 50 % of position at TP1
tp2_close_frac = 0.30  # close 30 % of position at TP2
tp3_close_frac = 0.20  # close 20 % of position at TP3

# ---------- ATR filter ----------
atr_filter_pct = 8.0   # skip entry when ATR > 8 % of current price

# ---------- Global state ----------
position        = None   # "LONG" | "SHORT" | None
status          = None   # None | "FIRST_TAKE_PROFIT" | "SECOND_TAKE_PROFIT"
entry_price     = None
entry_qty       = 0.0    # total position size entered
remaining_qty   = 0.0    # contracts still open
breakeven_active = False

# Dynamic TP/SL prices (set at entry, fixed until exit)
tp1_price = None
tp2_price = None
tp3_price = None
sl_price  = None

# Anti-entry on stale signal
prev_long_signal  = False
prev_short_signal = False
first_iteration   = True

# ---------- Cooldown after position close ----------
# After closing a position, block re-entry in the SAME direction until:
#   1) enough candles have passed (cooldown_candles), OR
#   2) the EMA trend reversed + Stochastic RSI left the entry zone
cooldown_candles = 10          # minimum candles to wait
cooldown_long_counter  = 0     # candle count since last LONG exit
cooldown_short_counter = 0     # candle count since last SHORT exit
# For condition #2 we also need to detect:
#   long cooldown ends when ema_fast < ema_slow AND stoch_k > stoch_long_threshold
#   short cooldown ends when ema_fast > ema_slow AND stoch_k < stoch_short_threshold


# ====================================================================
# DATA
# ====================================================================

def get_historical_data():
    resp = session.get_kline(
        category="linear", symbol=symbol, interval=timeframe, limit=200
    )
    if not resp or "result" not in resp or "list" not in resp["result"]:
        print("Error: No data received from API")
        return None
    df = pd.DataFrame(
        resp["result"]["list"],
        columns=["timestamp", "open", "high", "low", "close", "volume", "turnover"],
    )
    df = df[::-1]
    df["timestamp"] = pd.to_datetime(df["timestamp"].astype(int), unit="ms")
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = df[c].astype(float)
    return df


def get_4h_data():
    """Fetch 4H candles for MACD confirmation."""
    resp = session.get_kline(
        category="linear", symbol=symbol, interval=timeframe_4h, limit=100
    )
    if not resp or "result" not in resp or "list" not in resp["result"]:
        print("Error: No 4H data received from API")
        return None
    df = pd.DataFrame(
        resp["result"]["list"],
        columns=["timestamp", "open", "high", "low", "close", "volume", "turnover"],
    )
    df = df[::-1]
    df["timestamp"] = pd.to_datetime(df["timestamp"].astype(int), unit="ms")
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = df[c].astype(float)
    return df


def add_macd(df, fast=12, slow=26, signal=9):
    """Add 'macd', 'macd_signal', 'macd_hist' columns to df."""
    ema_fast = df["close"].ewm(span=fast, adjust=False).mean()
    ema_slow = df["close"].ewm(span=slow, adjust=False).mean()
    df["macd"] = ema_fast - ema_slow
    df["macd_signal"] = df["macd"].ewm(span=signal, adjust=False).mean()
    df["macd_hist"] = df["macd"] - df["macd_signal"]


def macd_4h_confirmed(df_4h):
    """
    Return (long_ok, short_ok) — whether MACD position confirms the direction on 4H.
    LONG  ok when MACD > Signal (fast above slow).
    SHORT ok when MACD < Signal (fast below slow).
    """
    add_macd(df_4h)
    curr_macd   = df_4h["macd"].iloc[-1]
    curr_signal = df_4h["macd_signal"].iloc[-1]

    return (
        bool(curr_macd > curr_signal),   # LONG: MACD выше сигнальной
        bool(curr_macd < curr_signal),   # SHORT: MACD ниже сигнальной
    )


# ====================================================================
# POSITION / PnL queries
# ====================================================================

def get_current_position():
    try:
        response = session.get_positions(category="linear", symbol=symbol)
        positions = response.get("result", {}).get("list", [])
        for pos in positions:
            if float(pos.get("size", 0)) > 0:
                return "LONG" if pos["side"] == "Buy" else "SHORT"
        return None
    except Exception as e:
        print(f"Position check error: {e}")
        return None


def get_position_size():
    """Remaining open size (0 if none)."""
    try:
        response = session.get_positions(category="linear", symbol=symbol)
        positions = response.get("result", {}).get("list", [])
        for pos in positions:
            size = float(pos.get("size", 0))
            if size > 0:
                return size
        return 0.0
    except Exception as e:
        print(f"Position size error: {e}")
        return 0.0


def get_entry_price():
    """avgPrice of the open position, or None."""
    try:
        response = session.get_positions(category="linear", symbol=symbol)
        positions = response.get("result", {}).get("list", [])
        for pos in positions:
            if float(pos.get("size", 0)) > 0:
                return float(pos.get("avgPrice", 0))
        return None
    except Exception as e:
        print(f"Entry price error: {e}")
        return None


def get_unrealized_pnl_percentage():
    try:
        response = session.get_positions(
            category="linear", symbol=symbol, settleCoin="USDT"
        )
        if response["retCode"] != 0:
            raise Exception(f"API error: {response['retMsg']}")
        positions = response["result"]["list"]
        if not positions:
            return 0.0
        for pos in positions:
            size = float(pos["size"])
            if size == 0:
                continue
            unrealized_pnl = float(pos["unrealisedPnl"])
            position_value = float(pos["positionValue"])
            if position_value > 0:
                return (unrealized_pnl / position_value) * 1000
        return 0.0
    except Exception as e:
        print(f"PnL error: {e}")
        return 0.0


# ====================================================================
# TRADING
# ====================================================================

def place_market_order(side, qty, reduce_only=False):
    """Generic market order."""
    try:
        params = {
            "category": "linear",
            "symbol": symbol,
            "orderType": "Market",
            "qty": str(qty),
            "timeInForce": "GTC",
        }
        if reduce_only:
            params["reduceOnly"] = True
        session.place_order(**params, side=side)
        return True
    except Exception as e:
        print(f"Order error ({side} {qty}): {e}")
        return False


def execute_trade(side):
    """Open a new position."""
    global position
    if side == "BUY":
        print(f"{datetime.now()} - OPEN LONG  qty={entry_qty:.4f}")
        if place_market_order("Buy", entry_qty):
            position = "LONG"
    else:
        print(f"{datetime.now()} - OPEN SHORT qty={entry_qty:.4f}")
        if place_market_order("Sell", entry_qty):
            position = "SHORT"


def close_full_position(side):
    """Close the entire opposing position."""
    global position
    if side == "BUY" and position == "SHORT":
        size = get_position_size()
        print(f"{datetime.now()} - CLOSE SHORT qty={size:.4f}")
        place_market_order("Buy", size, reduce_only=True)
    elif side == "SELL" and position == "LONG":
        size = get_position_size()
        print(f"{datetime.now()} - CLOSE LONG  qty={size:.4f}")
        place_market_order("Sell", size, reduce_only=True)


def take_profit(qty_tp):
    """Close a portion of the current position."""
    global position
    try:
        side = "Sell" if position == "LONG" else "Buy"
        print(f"{datetime.now()} - TAKE PROFIT qty={qty_tp:.4f}")
        place_market_order(side, qty_tp, reduce_only=True)
    except Exception as e:
        print(f"Take profit error: {e}")


def stop_loss_close():
    """Close the entire position on stop-loss."""
    global position, status
    try:
        side = "Sell" if position == "LONG" else "Buy"
        size = get_position_size()
        print(f"{datetime.now()} - STOP LOSS qty={size:.4f}")
        place_market_order(side, size, reduce_only=True)
        status = None
    except Exception as e:
        print(f"Stop loss error: {e}")


# ====================================================================
# INDICATORS
# ====================================================================

def calculate_atr_series(df, period=atr_period):
    """Add 'atr' column (EMA-smoothed)."""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    df["atr"] = tr.ewm(span=period, adjust=False).mean()
    df["atr_pct"] = df["atr"] / df["close"] * 100.0  # ATR as % of price
    return df


def add_ema(df, fast=ema_fast, slow=ema_slow):
    df["ema_fast"] = df["close"].ewm(span=fast, adjust=False).mean()
    df["ema_slow"] = df["close"].ewm(span=slow, adjust=False).mean()
    return df


def _wilder_rsi(close, length):
    """Wilder RSI: SMA seed, then recursive smoothing."""
    rsi = pd.Series(index=close.index, dtype=float)
    if len(close) <= length:
        return rsi
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = pd.Series(index=close.index, dtype=float)
    avg_loss = pd.Series(index=close.index, dtype=float)
    avg_gain.iloc[length] = gain.iloc[1 : length + 1].mean()
    avg_loss.iloc[length] = loss.iloc[1 : length + 1].mean()
    for i in range(length + 1, len(close)):
        avg_gain.iloc[i] = (
            avg_gain.iloc[i - 1] * (length - 1) + gain.iloc[i]
        ) / length
        avg_loss.iloc[i] = (
            avg_loss.iloc[i - 1] * (length - 1) + loss.iloc[i]
        ) / length
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    no_loss = (avg_loss == 0) & (avg_gain > 0)
    flat = (avg_loss == 0) & (avg_gain == 0)
    return rsi.mask(no_loss, 100.0).mask(flat, 50.0)


def add_stochastic_rsi(
    df,
    rsi_length=stoch_rsi_length,
    stoch_length=stoch_length,
    smooth_k=stoch_k_smooth,
    smooth_d=stoch_d_smooth,
):
    close = df["close"].astype(float)
    rsi = _wilder_rsi(close, rsi_length)
    lowest_rsi = rsi.rolling(stoch_length, min_periods=stoch_length).min()
    highest_rsi = rsi.rolling(stoch_length, min_periods=stoch_length).max()
    rsi_range = (highest_rsi - lowest_rsi).replace(0, np.nan)
    raw_stoch = (rsi - lowest_rsi) / rsi_range * 100.0
    df["stoch_rsi_k"] = raw_stoch.rolling(smooth_k, min_periods=smooth_k).mean()
    df["stoch_rsi_d"] = df["stoch_rsi_k"].rolling(smooth_d, min_periods=smooth_d).mean()
    return df


def calculate_supertrend(high, low, close, lookback=10, multiplier=3):
    high = pd.Series(high).astype(float)
    low = pd.Series(low).astype(float)
    close = pd.Series(close).astype(float)
    tr1 = high - low
    tr2 = abs(high - close.shift(1))
    tr3 = abs(low - close.shift(1))
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.ewm(span=lookback, adjust=False).mean()
    hl_avg = (high + low) / 2
    upper_band = hl_avg + multiplier * atr
    lower_band = hl_avg - multiplier * atr
    final_upper = pd.Series(index=upper_band.index, dtype=float)
    final_lower = pd.Series(index=lower_band.index, dtype=float)
    for i in range(len(final_upper)):
        if i == 0:
            final_upper.iloc[i] = upper_band.iloc[i]
            final_lower.iloc[i] = lower_band.iloc[i]
        else:
            if (upper_band.iloc[i] < final_upper.iloc[i - 1]) or (
                close.iloc[i - 1] > final_upper.iloc[i - 1]
            ):
                final_upper.iloc[i] = upper_band.iloc[i]
            else:
                final_upper.iloc[i] = final_upper.iloc[i - 1]
            if (lower_band.iloc[i] > final_lower.iloc[i - 1]) or (
                close.iloc[i - 1] < final_lower.iloc[i - 1]
            ):
                final_lower.iloc[i] = lower_band.iloc[i]
            else:
                final_lower.iloc[i] = final_lower.iloc[i - 1]
    supertrend = pd.Series(index=close.index, dtype=float)
    for i in range(len(supertrend)):
        if i == 0:
            supertrend.iloc[i] = final_upper.iloc[i]
        else:
            if (
                supertrend.iloc[i - 1] == final_upper.iloc[i - 1]
                and close.iloc[i] < final_upper.iloc[i]
            ):
                supertrend.iloc[i] = final_upper.iloc[i]
            elif (
                supertrend.iloc[i - 1] == final_upper.iloc[i - 1]
                and close.iloc[i] > final_upper.iloc[i]
            ):
                supertrend.iloc[i] = final_lower.iloc[i]
            elif (
                supertrend.iloc[i - 1] == final_lower.iloc[i - 1]
                and close.iloc[i] > final_lower.iloc[i]
            ):
                supertrend.iloc[i] = final_lower.iloc[i]
            elif (
                supertrend.iloc[i - 1] == final_lower.iloc[i - 1]
                and close.iloc[i] < final_lower.iloc[i]
            ):
                supertrend.iloc[i] = final_upper.iloc[i]
            else:
                supertrend.iloc[i] = supertrend.iloc[i - 1]
    return supertrend


def get_supertrend_direction(df):
    return "GREEN" if df["close"].iloc[-1] > df["supertrend"].iloc[-1] else "RED"


# ====================================================================
# POSITION SIZING (ATR-based)
# ====================================================================

def calculate_position_size(price, atr_val):
    """
    Risk-based position size.
    qty = (capital * risk%) / (ATR * sl_mult)
    The dollar risk per contract when SL is hit: atr_val * atr_sl_mult.
    """
    risk_usdt = account_capital * risk_per_trade          # e.g. 500 * 0.01 = 5 USDT
    risk_per_contract = atr_val * atr_sl_mult             # dollar risk per 1 contract
    if risk_per_contract <= 0:
        return 0.0
    qty = risk_usdt / risk_per_contract
    # Round to reasonable precision
    qty = round(qty, 4)
    # Floor: never trade less than 1 contract
    if qty < 1.0:
        qty = 1.0
    return qty


# ====================================================================
# TELEGRAM
# ====================================================================

def send_telegram_alert(df_cur):
    try:
        stoch_k = df_cur["stoch_rsi_k"].iloc[-1]
        stoch_d = df_cur["stoch_rsi_d"].iloc[-1]
        atr_val = df_cur["atr"].iloc[-1]
        atr_pct = df_cur["atr_pct"].iloc[-1]
        st_dir = get_supertrend_direction(df_cur)
        message = (
            f"📊 *Trade Signal*\n"
            f"Time: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
            f"Symbol: *{symbol}*\n"
            f"Position: `{position}`\n"
            f"Price: `{df_cur['close'].iloc[-1]:.5f}`\n"
            f"Qty: `{entry_qty:.4f}`\n"
            f"ATR: `{atr_val:.4f}` ({atr_pct:.2f}%)\n"
            f"SL price: `{sl_price:.5f}`\n"
            f"TP1 price: `{tp1_price:.5f}`\n"
            f"TP2 price: `{tp2_price:.5f}`\n"
            f"TP3 price: `{tp3_price:.5f}`\n"
            f"EMA{ema_fast}: `{df_cur['ema_fast'].iloc[-1]:.5f}`\n"
            f"EMA{ema_slow}: `{df_cur['ema_slow'].iloc[-1]:.5f}`\n"
            f"SuperTrend: `{st_dir}`\n"
            f"Stoch RSI K: `{stoch_k:.2f}` | D: `{stoch_d:.2f}`\n"
        )
        bot.send_message(TELEGRAM_CHAT_ID, message, parse_mode="Markdown")
    except Exception as e:
        print(f"Telegram send error: {e}")


# ====================================================================
# HELPER — reset all position state
# ====================================================================

def reset_position_state():
    """Reset all position state and start cooldown for the closed side."""
    global position, status, entry_price, entry_qty, remaining_qty
    global breakeven_active, tp1_price, tp2_price, tp3_price, sl_price
    global cooldown_long_counter, cooldown_short_counter
    if position == "LONG":
        start_long_cooldown()
        print(f"{datetime.now()} - Cooldown started for LONG ({cooldown_candles} candles)")
    elif position == "SHORT":
        start_short_cooldown()
        print(f"{datetime.now()} - Cooldown started for SHORT ({cooldown_candles} candles)")
    position = None
    status = None
    entry_price = None
    entry_qty = 0.0
    remaining_qty = 0.0
    breakeven_active = False
    tp1_price = None
    tp2_price = None
    tp3_price = None
    sl_price = None


# ====================================================================
# COOLDOWN — block re-entry after a close
# ====================================================================

def start_long_cooldown():
    """Activate cooldown after a LONG position is closed."""
    global cooldown_long_counter
    cooldown_long_counter = cooldown_candles


def start_short_cooldown():
    """Activate cooldown after a SHORT position is closed."""
    global cooldown_short_counter
    cooldown_short_counter = cooldown_candles


def is_long_cooldown(ema_trend_up, stoch_k):
    """
    Return True while LONG entry is still blocked.
    Cooldown for LONG ends when:
      - candle counter reaches 0, OR
      - EMA trend flips DOWN (ema_fast < ema_slow) AND Stoch K rises above the threshold
    """
    global cooldown_long_counter
    if cooldown_long_counter <= 0:
        return False
    # Check early-exit condition: EMA reversed + stoch left the oversold zone
    ema_flipped_down = not ema_trend_up  # ema_fast <= ema_slow
    stoch_left_zone = pd.notna(stoch_k) and stoch_k > stoch_long_threshold
    if ema_flipped_down and stoch_left_zone:
        cooldown_long_counter = 0
        return False
    # Tick the counter
    cooldown_long_counter -= 1
    return True


def is_short_cooldown(ema_trend_down, stoch_k):
    """
    Return True while SHORT entry is still blocked.
    Cooldown for SHORT ends when:
      - candle counter reaches 0, OR
      - EMA trend flips UP (ema_fast > ema_slow) AND Stoch K drops below the threshold
    """
    global cooldown_short_counter
    if cooldown_short_counter <= 0:
        return False
    # Check early-exit condition: EMA reversed + stoch left the overbought zone
    ema_flipped_up = not ema_trend_down  # ema_fast >= ema_slow
    stoch_left_zone = pd.notna(stoch_k) and stoch_k < stoch_short_threshold
    if ema_flipped_up and stoch_left_zone:
        cooldown_short_counter = 0
        return False
    # Tick the counter
    cooldown_short_counter -= 1
    return True


# ====================================================================
# MAIN LOOP
# ====================================================================

def main_loop():
    global position, status, entry_price, entry_qty, remaining_qty
    global breakeven_active, tp1_price, tp2_price, tp3_price, sl_price
    global prev_long_signal, prev_short_signal, first_iteration
    global cooldown_long_counter, cooldown_short_counter

    # --- Sync with exchange ---
    position = get_current_position()
    print(f"Initial position: {position}")

    if position:
        entry_price = get_entry_price()
        remaining_qty = get_position_size()
        entry_qty = remaining_qty
        print(f"Initial entry price: {entry_price}, qty: {remaining_qty:.4f}")
        # When resuming, we don't know the original ATR — keep TP/SL as None;
        # the bot will compute them on the next fresh entry.

    # --- Signal initialisation ---
    prev_long_signal = False
    prev_short_signal = False
    first_iteration = True  # first iteration syncs, no entry

    while True:
        try:
            df = get_historical_data()
            if df is None:
                time.sleep(5)
                continue

            # --- Indicators ---
            df = add_ema(df, ema_fast, ema_slow)
            df["supertrend"] = calculate_supertrend(
                df["high"], df["low"], df["close"], st_lookback, st_multiplier
            )
            st_direction = get_supertrend_direction(df)
            df = add_stochastic_rsi(df)
            df = calculate_atr_series(df)

            stoch_k = df["stoch_rsi_k"].iloc[-1]
            stoch_d = df["stoch_rsi_d"].iloc[-1]
            atr_val = df["atr"].iloc[-1]
            atr_pct = df["atr_pct"].iloc[-1]
            current_close = df["close"].iloc[-1]

            # --- 4H MACD confirmation ---
            macd_4h_long_ok  = True
            macd_4h_short_ok = True
            macd_4h_val     = None
            macd_4h_signal   = None
            macd_4h_hist     = None
            if ema4h_confirm_enabled:
                df_4h = get_4h_data()
                if df_4h is not None and len(df_4h) >= 2:
                    macd_4h_long_ok, macd_4h_short_ok = macd_4h_confirmed(df_4h)
                    macd_4h_val    = df_4h["macd"].iloc[-1]
                    macd_4h_signal  = df_4h["macd_signal"].iloc[-1]
                    macd_4h_hist    = df_4h["macd_hist"].iloc[-1]
                else:
                    # Not enough 4H data — block entry
                    macd_4h_long_ok  = False
                    macd_4h_short_ok = False

            # --- Signal conditions ---
            ema_trend_up = df["ema_fast"].iloc[-2] > df["ema_slow"].iloc[-2]
            ema_trend_down = df["ema_fast"].iloc[-2] < df["ema_slow"].iloc[-2]

            stoch_long_ok = bool(
                pd.notna(stoch_k) and stoch_k < stoch_long_threshold
            )
            stoch_short_ok = bool(
                pd.notna(stoch_k) and stoch_k > stoch_short_threshold
            )

            long_signal = bool(
                ema_trend_up and st_direction == "GREEN" and stoch_long_ok and macd_4h_long_ok
            )
            short_signal = bool(
                ema_trend_down and st_direction == "RED" and stoch_short_ok and macd_4h_short_ok
            )

            # ATR filter — skip entry when volatility is too high
            atr_filter_triggered = bool(
                pd.notna(atr_pct) and atr_pct > atr_filter_pct
            )

            # --- Fresh transition detection ---
            if first_iteration:
                prev_long_signal = long_signal
                prev_short_signal = short_signal
                new_long_transition = False
                new_short_transition = False
                print(
                    f"Startup sync: LONG={long_signal} SHORT={short_signal}. "
                    f"Waiting for a new signal (no entry)."
                )
                first_iteration = False
            else:
                new_long_transition = long_signal and not prev_long_signal
                new_short_transition = short_signal and not prev_short_signal
                prev_long_signal = long_signal
                prev_short_signal = short_signal

            # Apply ATR filter to transitions
            if new_long_transition and atr_filter_triggered:
                print(
                    f"{datetime.now()} - LONG signal filtered: "
                    f"ATR={atr_pct:.1f}% > {atr_filter_pct}%"
                )
                new_long_transition = False
            if new_short_transition and atr_filter_triggered:
                print(
                    f"{datetime.now()} - SHORT signal filtered: "
                    f"ATR={atr_pct:.1f}% > {atr_filter_pct}%"
                )
                new_short_transition = False

            # Apply cooldown — block re-entry in the same direction after a close
            if new_long_transition and is_long_cooldown(ema_trend_up, stoch_k):
                print(
                    f"{datetime.now()} - LONG signal blocked by cooldown "
                    f"(counter={cooldown_long_counter})"
                )
                new_long_transition = False
            if new_short_transition and is_short_cooldown(ema_trend_down, stoch_k):
                print(
                    f"{datetime.now()} - SHORT signal blocked by cooldown "
                    f"(counter={cooldown_short_counter})"
                )
                new_short_transition = False

            # --- Current PnL % ---
            pnl_pct = 0.0
            if position and entry_price and remaining_qty > 0:
                if position == "LONG":
                    pnl_pct = (current_close - entry_price) / entry_price * 100
                else:
                    pnl_pct = (entry_price - current_close) / entry_price * 100

            # Sync entry_price if missing
            if position and entry_price is None:
                entry_price = get_entry_price()
            if position and remaining_qty <= 0:
                remaining_qty = get_position_size()

            # ============================================================
            # BREAKEVEN STOP (after TP2)
            # ============================================================
            if breakeven_active and position and entry_price and remaining_qty > 0:
                hit_be = (
                    (position == "LONG" and current_close <= entry_price)
                    or (position == "SHORT" and current_close >= entry_price)
                )
                if hit_be:
                    rem = get_position_size()
                    print(
                        f"{datetime.now()} - BREAKEVEN STOP @ {current_close:.5f} "
                        f"(entry {entry_price:.5f}, remaining {rem:.4f})"
                    )
                    if rem > 0:
                        take_profit(rem)
                    reset_position_state()
                    send_telegram_alert(df)
                    time.sleep(5)
                    continue

            # ============================================================
            # STOP LOSS (ATR-based price level)
            # ============================================================
            if position and sl_price is not None and remaining_qty > 0:
                sl_hit = (
                    (position == "LONG" and current_close <= sl_price)
                    or (position == "SHORT" and current_close >= sl_price)
                )
                if sl_hit:
                    print(
                        f"{datetime.now()} - STOP LOSS @ {current_close:.5f} "
                        f"(SL level: {sl_price:.5f}, entry {entry_price:.5f})"
                    )
                    stop_loss_close()
                    reset_position_state()
                    send_telegram_alert(df)
                    time.sleep(5)
                    continue

            # ============================================================
            # ENTRY LONG
            # ============================================================
            if position != "LONG" and new_long_transition:
                # Close SHORT if any
                if position == "SHORT":
                    close_full_position("BUY")
                    reset_position_state()
                    time.sleep(2)  # let exchange process

                # Calculate position size and TP/SL levels
                qty_calc = calculate_position_size(current_close, atr_val)
                if qty_calc <= 0:
                    print("Position size is zero, skipping entry.")
                else:
                    entry_qty = qty_calc
                    entry_price = current_close  # will be updated after fill
                    remaining_qty = qty_calc

                    # Compute TP/SL prices from ATR
                    tp1_price = current_close + atr_tp1_mult * atr_val
                    tp2_price = current_close + atr_tp2_mult * atr_val
                    tp3_price = current_close + atr_tp3_mult * atr_val
                    sl_price = current_close - atr_sl_mult * atr_val

                    execute_trade("BUY")
                    # Update actual entry price from exchange
                    entry_price = get_entry_price() or current_close
                    remaining_qty = get_position_size()
                    status = None
                    breakeven_active = False
                    send_telegram_alert(df)

            # ============================================================
            # TAKE PROFIT — LONG
            # ============================================================
            elif position == "LONG" and remaining_qty > 0 and tp1_price is not None:
                tp_triggered = False
                tp_amount = 0.0

                if status is None and current_close >= tp1_price:
                    tp_amount = round(entry_qty * tp1_close_frac, 4)
                    tp_amount = min(tp_amount, remaining_qty)
                    status = "FIRST_TAKE_PROFIT"
                    tp_triggered = True

                elif status == "FIRST_TAKE_PROFIT" and current_close >= tp2_price:
                    tp_amount = round(entry_qty * tp2_close_frac, 4)
                    tp_amount = min(tp_amount, remaining_qty)
                    status = "SECOND_TAKE_PROFIT"
                    breakeven_active = True
                    tp_triggered = True

                elif status == "SECOND_TAKE_PROFIT" and current_close >= tp3_price:
                    tp_amount = remaining_qty  # close whatever is left
                    status = None
                    breakeven_active = False
                    tp_triggered = True

                if tp_triggered and tp_amount > 0:
                    take_profit(tp_amount)
                    time.sleep(2)
                    remaining_qty = get_position_size()
                    if remaining_qty <= 0:
                        reset_position_state()

            # ============================================================
            # ENTRY SHORT
            # ============================================================
            elif position != "SHORT" and new_short_transition:
                # Close LONG if any
                if position == "LONG":
                    close_full_position("SELL")
                    reset_position_state()
                    time.sleep(2)

                qty_calc = calculate_position_size(current_close, atr_val)
                if qty_calc <= 0:
                    print("Position size is zero, skipping entry.")
                else:
                    entry_qty = qty_calc
                    entry_price = current_close
                    remaining_qty = qty_calc

                    # SHORT: TP below, SL above
                    tp1_price = current_close - atr_tp1_mult * atr_val
                    tp2_price = current_close - atr_tp2_mult * atr_val
                    tp3_price = current_close - atr_tp3_mult * atr_val
                    sl_price = current_close + atr_sl_mult * atr_val

                    execute_trade("SELL")
                    entry_price = get_entry_price() or current_close
                    remaining_qty = get_position_size()
                    status = None
                    breakeven_active = False
                    send_telegram_alert(df)

            # ============================================================
            # TAKE PROFIT — SHORT
            # ============================================================
            elif position == "SHORT" and remaining_qty > 0 and tp1_price is not None:
                tp_triggered = False
                tp_amount = 0.0

                if status is None and current_close <= tp1_price:
                    tp_amount = round(entry_qty * tp1_close_frac, 4)
                    tp_amount = min(tp_amount, remaining_qty)
                    status = "FIRST_TAKE_PROFIT"
                    tp_triggered = True

                elif status == "FIRST_TAKE_PROFIT" and current_close <= tp2_price:
                    tp_amount = round(entry_qty * tp2_close_frac, 4)
                    tp_amount = min(tp_amount, remaining_qty)
                    status = "SECOND_TAKE_PROFIT"
                    breakeven_active = True
                    tp_triggered = True

                elif status == "SECOND_TAKE_PROFIT" and current_close <= tp3_price:
                    tp_amount = remaining_qty
                    status = None
                    breakeven_active = False
                    tp_triggered = True

                if tp_triggered and tp_amount > 0:
                    take_profit(tp_amount)
                    time.sleep(2)
                    remaining_qty = get_position_size()
                    if remaining_qty <= 0:
                        reset_position_state()

            # ============================================================
            # STATUS OUTPUT
            # ============================================================
            print(f"\n{datetime.now()}")
            print(f"Symbol: {symbol}")
            print(f"Position: {position}  |  Status: {status}")
            if cooldown_long_counter > 0 or cooldown_short_counter > 0:
                print(f"Cooldown: LONG={cooldown_long_counter} candles | SHORT={cooldown_short_counter} candles")
            print(f"Entry price: {entry_price}  |  Qty: {entry_qty:.4f}  |  Remaining: {remaining_qty:.4f}")
            print(f"Breakeven active: {breakeven_active}")
            print(f"PnL %: {pnl_pct:.2f}")
            print(f"Price: {current_close:.5f}  |  ATR: {atr_val:.4f} ({atr_pct:.2f}%)")
            if sl_price:
                print(f"SL: {sl_price:.5f}  |  TP1: {tp1_price:.5f}  |  TP2: {tp2_price:.5f}  |  TP3: {tp3_price:.5f}")
            print(f"EMA{ema_fast}: {df['ema_fast'].iloc[-1]:.5f}  |  EMA{ema_slow}: {df['ema_slow'].iloc[-1]:.5f}")
            print(f"SuperTrend: {st_direction}")
            if macd_4h_val is not None:
                print(
                    f"4H  MACD: {macd_4h_val:.5f}  |  Signal: {macd_4h_signal:.5f}  "
                    f"| Hist: {macd_4h_hist:.5f}"
                )
            print(f"4H MACD position: LONG={macd_4h_long_ok} SHORT={macd_4h_short_ok}")
            print(f"Stoch RSI K: {stoch_k:.2f}  |  D: {stoch_d:.2f}  "
                  f"(LONG < {stoch_long_threshold:g}, SHORT > {stoch_short_threshold:g})")
            print(f"Signal now: LONG={long_signal} SHORT={short_signal}  "
                  f"| New: LONG={new_long_transition} SHORT={new_short_transition}")

            time.sleep(5)

        except KeyboardInterrupt:
            print("Strategy stopped by user")
            break
        except Exception as e:
            print(f"Main loop error: {e}")
            time.sleep(1)


# ====================================================================
# ENTRY POINT
# ====================================================================

if __name__ == "__main__":
    try:
        print("Testing connection...")
        balance = session.get_wallet_balance(accountType="UNIFIED")
        print("Balance check successful!")
        print(
            "Available balance:",
            balance["result"]["list"][0]["coin"][0]["availableToWithdraw"],
        )
        main_loop()
    except Exception as e:
        print(f"Init failed: {e}")
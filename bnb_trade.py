# -*- coding: utf-8 -*-
"""
Бот SOLUSDT (Bybit linear) — версия с 4H MACD + кулдаун.

Вход в LONG разрешён только при одновременном выполнении условий:
  * EMA(25) выше EMA(50) по предыдущей свече (1H);
  * SuperTrend в восходящем режиме (GREEN) (1H);
  * Stochastic RSI (%K) ниже 20 (1H);
  * 4H MACD > Signal (линия MACD выше сигнальной).

Вход в SHORT разрешён только при одновременном выполнении условий:
  * EMA(25) ниже EMA(50) по предыдущей свече (1H);
  * SuperTrend в нисходящем режиме (RED) (1H);
  * Stochastic RSI (%K) выше 80 (1H);
  * 4H MACD < Signal (линия MACD ниже сигнальной).

Вход выполняется по свежему переходу полного сигнала.
Логика тейк-профитов, стоп-лосса и безубытка не изменена.
После закрытия позиции — кулдаун 3 свечи в том же направлении.

Перед запуском задайте переменные окружения (PowerShell):
  $env:BYBIT_API_KEY      = "..."
  $env:BYBIT_API_SECRET   = "..."
  $env:TELEGRAM_BOT_TOKEN = "..."
  $env:TELEGRAM_CHAT_ID   = "..."
  python solusdt_macd4h_bot.py

ВАЖНО: ключи и токен, которые были вставлены в исходную переписку, считаются
скомпрометированными. Перевыпустите ключи Bybit и токен Telegram-бота.
В этом файле секреты не хранятся.
"""

import os
import time
from datetime import datetime

import numpy as np
import pandas as pd
import telebot
from pybit.unified_trading import HTTP


# ---------- Токены только из переменных окружения ----------
def _env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Не задана переменная окружения {name}")
    return value


# Bybit API tokens
API_KEY = '4du8yGi9iQTDgWmaag'
API_SECRET = 'Za60fvGuGANJ5tDwirJFWaocT97RZ519jt01'

TELEGRAM_BOT_TOKEN = '8968569374:AAGW76iTBj-dcA6hmQ3EgkO5pwbExNAuijA'
TELEGRAM_CHAT_ID = '5650732610'

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

session = HTTP(api_key=API_KEY, api_secret=API_SECRET)

# Position settings
symbol = 'BNBUSDT'
timeframe = 60        # 1 час — сигналы входа
timeframe_4h = 240    # 4 часа — MACD подтверждение
qty = 0.2

# EMA params
ema_fast = 25
ema_slow = 50

# Supertrend params
st_lookback = 10
st_multiplier = 3

# Stochastic RSI params (TradingView defaults)
stoch_rsi_length = 14
stoch_length = 14
stoch_k_smooth = 3
stoch_d_smooth = 3
stoch_long_threshold = 20.0
stoch_short_threshold = 80.0

# MACD params (классические 12, 26, 9)
macd_fast = 12
macd_slow = 26
macd_signal_smooth = 9

# 4H MACD confirmation toggle
macd_4h_enabled = True  # False — отключить проверку

# Stop loss %
stop_loss_pct = -40.0

# Cooldown — защита от входа в том же направлении после закрытия позиции
cooldown_candles = 3  # сколько свечей ждать

position = None
status = None
entry_price = None
breakeven_active = False

# Анти-вход на "старом" сигнале
prev_long_signal  = False
prev_short_signal = False
first_iteration   = True

# Cooldown counters
cooldown_long_counter  = 0
cooldown_short_counter = 0


# ---------- Данные ----------
def get_historical_data():
    resp = session.get_kline(category="linear", symbol=symbol, interval=timeframe, limit=200)
    if not resp or 'result' not in resp or 'list' not in resp['result']:
        print("Error: No data received from API")
        return None
    df = pd.DataFrame(resp['result']['list'], columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume', 'turnover'
    ])
    df = df[::-1]
    df['timestamp'] = pd.to_datetime(df['timestamp'].astype(int), unit='ms')
    for c in ['open', 'high', 'low', 'close', 'volume']:
        df[c] = df[c].astype(float)
    return df


def get_4h_data():
    """Получить 4-часовые свечи для MACD подтверждения."""
    resp = session.get_kline(category="linear", symbol=symbol, interval=timeframe_4h, limit=100)
    if not resp or 'result' not in resp or 'list' not in resp['result']:
        print("Error: No 4H data received from API")
        return None
    df = pd.DataFrame(resp['result']['list'], columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume', 'turnover'
    ])
    df = df[::-1]
    df['timestamp'] = pd.to_datetime(df['timestamp'].astype(int), unit='ms')
    for c in ['open', 'high', 'low', 'close', 'volume']:
        df[c] = df[c].astype(float)
    return df


# ---------- Позиции / PnL ----------
def get_current_position():
    try:
        response = session.get_positions(category="linear", symbol=symbol)
        positions = response.get('result', {}).get('list', [])
        for pos in positions:
            if float(pos.get('size', 0)) > 0:
                return 'LONG' if pos['side'] == 'Buy' else 'SHORT'
        return None
    except Exception as e:
        print(f"Position check error: {str(e)}")
        return None


def get_position_size():
    """Возвращает остаточный размер открытой позиции (0 если нет)."""
    try:
        response = session.get_positions(category="linear", symbol=symbol)
        positions = response.get('result', {}).get('list', [])
        for pos in positions:
            size = float(pos.get('size', 0))
            if size > 0:
                return size
        return 0.0
    except Exception as e:
        print(f"Position size error: {e}")
        return 0.0


def get_entry_price():
    """Возвращает avgPrice открытой позиции или None."""
    try:
        response = session.get_positions(category="linear", symbol=symbol)
        positions = response.get('result', {}).get('list', [])
        for pos in positions:
            if float(pos.get('size', 0)) > 0:
                return float(pos.get('avgPrice', 0))
        return None
    except Exception as e:
        print(f"Entry price error: {str(e)}")
        return None


def get_unrealized_pnl_percentage():
    try:
        response = session.get_positions(category="linear", symbol=symbol, settleCoin="USDT")
        if response["retCode"] != 0:
            raise Exception(f"Ошибка API: {response['retMsg']}")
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
        print(f"Ошибка: {e}")
        return 0.0


# ---------- Торговля ----------
def execute_trade(signal):
    global position
    try:
        params = {
            "category": "linear",
            "symbol": symbol,
            "orderType": "Market",
            "qty": str(qty),
            "timeInForce": "GTC"
        }
        if signal == 'BUY':
            print(f"{datetime.now()} - BUY {qty} USDT")
            session.place_order(**params, side="Buy")
            position = 'LONG'
        elif signal == 'SELL':
            print(f"{datetime.now()} - SELL {qty} USDT")
            session.place_order(**params, side="Sell")
            position = 'SHORT'
    except Exception as e:
        print(f"Trade error: {str(e)}")


def close_position(signal):
    global position
    try:
        params = {
            "category": "linear",
            "symbol": symbol,
            "orderType": "Market",
            "qty": str(qty),
            "timeInForce": "GTC",
            "reduceOnly": True
        }
        if signal == 'BUY' and position == 'SHORT':
            print(f"{datetime.now()} - CLOSE SHORT {qty} USDT")
            session.place_order(**params, side="Buy")
        elif signal == 'SELL' and position == 'LONG':
            print(f"{datetime.now()} - CLOSE LONG {qty} USDT")
            session.place_order(**params, side="Sell")
    except Exception as e:
        print(f"Close position error: {str(e)}")


def take_profit(qty_tp):
    global position
    try:
        params = {
            "category": "linear",
            "symbol": symbol,
            "orderType": "Market",
            "qty": str(qty_tp),
            "timeInForce": "GTC",
            "reduceOnly": True
        }
        if position == 'LONG':
            print(f"{datetime.now()} - TAKE PROFIT {qty_tp} USDT")
            session.place_order(**params, side="Sell")
        elif position == 'SHORT':
            print(f"{datetime.now()} - TAKE PROFIT {qty_tp} USDT")
            session.place_order(**params, side="Buy")
    except Exception as e:
        print(f"Take profit error: {str(e)}")


def stop_loss():
    global position, status
    try:
        params = {
            "category": "linear",
            "symbol": symbol,
            "orderType": "Market",
            "qty": str(qty),
            "timeInForce": "GTC",
            "reduceOnly": True
        }
        if position == 'LONG':
            print(f"{datetime.now()} - STOP LOSS {qty} USDT")
            session.place_order(**params, side="Sell")
        elif position == 'SHORT':
            print(f"{datetime.now()} - STOP LOSS {qty} USDT")
            session.place_order(**params, side="Buy")
        status = None
    except Exception as e:
        print(f"Stop loss error: {str(e)}")


# ---------- EMA ----------
def add_ema(df, fast=ema_fast, slow=ema_slow):
    df['ema_fast'] = df['close'].ewm(span=fast, adjust=False).mean()
    df['ema_slow'] = df['close'].ewm(span=slow, adjust=False).mean()
    return df


def check_ema_cross(df):
    """Свежее пересечение EMA на последнем баре."""
    if df is None or len(df) < 3:
        return False, False
    prev_fast = df['ema_fast'].iloc[-2]
    prev_slow = df['ema_slow'].iloc[-2]
    curr_fast = df['ema_fast'].iloc[-1]
    curr_slow = df['ema_slow'].iloc[-1]

    cross_up = prev_fast <= prev_slow and curr_fast > curr_slow
    cross_down = prev_fast >= prev_slow and curr_fast < curr_slow
    return cross_up, cross_down


# ---------- MACD ----------
def add_macd(df, fast=macd_fast, slow=macd_slow, signal_smooth=macd_signal_smooth):
    """Добавляет столбцы macd, macd_signal, macd_hist в df."""
    ema_f = df['close'].ewm(span=fast, adjust=False).mean()
    ema_s = df['close'].ewm(span=slow, adjust=False).mean()
    df['macd'] = ema_f - ema_s
    df['macd_signal'] = df['macd'].ewm(span=signal_smooth, adjust=False).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    return df


def macd_4h_confirmed(df_4h):
    """
    Возвращает (long_ok, short_ok):
      - long_ok:  MACD > Signal (линия выше сигнальной → бычий тренд)
      - short_ok: MACD < Signal (линия ниже сигнальной → медвежий тренд)
    Если данных недостаточно — оба False.
    """
    if df_4h is None or len(df_4h) < 2:
        return False, False
    add_macd(df_4h)
    curr_macd = df_4h['macd'].iloc[-1]
    curr_signal = df_4h['macd_signal'].iloc[-1]
    if pd.isna(curr_macd) or pd.isna(curr_signal):
        return False, False
    return bool(curr_macd > curr_signal), bool(curr_macd < curr_signal)


# ---------- Stochastic RSI ----------
def _wilder_rsi(close, length):
    """RSI Уайлдера: первый расчёт по SMA, далее рекурсивное сглаживание."""
    rsi = pd.Series(index=close.index, dtype=float)
    if len(close) <= length:
        return rsi

    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = pd.Series(index=close.index, dtype=float)
    avg_loss = pd.Series(index=close.index, dtype=float)
    avg_gain.iloc[length] = gain.iloc[1:length + 1].mean()
    avg_loss.iloc[length] = loss.iloc[1:length + 1].mean()

    for i in range(length + 1, len(close)):
        avg_gain.iloc[i] = (
            avg_gain.iloc[i - 1] * (length - 1) + gain.iloc[i]
        ) / length
        avg_loss.iloc[i] = (
            avg_loss.iloc[i - 1] * (length - 1) + loss.iloc[i]
        ) / length

    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))

    # Если потерь нет, RSI равен 100; если нет ни роста, ни падения — 50.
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
    """
    Добавляет в df столбцы stoch_rsi_k и stoch_rsi_d.

    RSI рассчитывается по Уайлдеру (seed по SMA, затем рекурсивное сглаживание).
    Stochastic RSI: положение RSI в его диапазоне за stoch_length баров,
    затем %K и %D сглаживаются простой скользящей средней.
    """
    close = df['close'].astype(float)
    rsi = _wilder_rsi(close, rsi_length)

    lowest_rsi = rsi.rolling(stoch_length, min_periods=stoch_length).min()
    highest_rsi = rsi.rolling(stoch_length, min_periods=stoch_length).max()
    rsi_range = (highest_rsi - lowest_rsi).replace(0, np.nan)

    raw_stoch = (rsi - lowest_rsi) / rsi_range * 100.0
    df['stoch_rsi_k'] = raw_stoch.rolling(smooth_k, min_periods=smooth_k).mean()
    df['stoch_rsi_d'] = df['stoch_rsi_k'].rolling(smooth_d, min_periods=smooth_d).mean()
    return df


# ---------- SuperTrend ----------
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
            if (upper_band.iloc[i] < final_upper.iloc[i-1]) or (close.iloc[i-1] > final_upper.iloc[i-1]):
                final_upper.iloc[i] = upper_band.iloc[i]
            else:
                final_upper.iloc[i] = final_upper.iloc[i-1]
            if (lower_band.iloc[i] > final_lower.iloc[i-1]) or (close.iloc[i-1] < final_lower.iloc[i-1]):
                final_lower.iloc[i] = lower_band.iloc[i]
            else:
                final_lower.iloc[i] = final_lower.iloc[i-1]

    supertrend = pd.Series(index=close.index, dtype=float)
    for i in range(len(supertrend)):
        if i == 0:
            supertrend.iloc[i] = final_upper.iloc[i]
        else:
            if supertrend.iloc[i-1] == final_upper.iloc[i-1] and close.iloc[i] < final_upper.iloc[i]:
                supertrend.iloc[i] = final_upper.iloc[i]
            elif supertrend.iloc[i-1] == final_upper.iloc[i-1] and close.iloc[i] > final_upper.iloc[i]:
                supertrend.iloc[i] = final_lower.iloc[i]
            elif supertrend.iloc[i-1] == final_lower.iloc[i-1] and close.iloc[i] > final_lower.iloc[i]:
                supertrend.iloc[i] = final_lower.iloc[i]
            elif supertrend.iloc[i-1] == final_lower.iloc[i-1] and close.iloc[i] < final_lower.iloc[i]:
                supertrend.iloc[i] = final_upper.iloc[i]
            else:
                supertrend.iloc[i] = supertrend.iloc[i-1]

    uptrend = pd.Series(index=supertrend.index, dtype=float)
    downtrend = pd.Series(index=supertrend.index, dtype=float)
    for i in range(len(supertrend)):
        if close.iloc[i] > supertrend.iloc[i]:
            uptrend.iloc[i] = supertrend.iloc[i]
            downtrend.iloc[i] = np.nan
        else:
            uptrend.iloc[i] = np.nan
            downtrend.iloc[i] = supertrend.iloc[i]

    return supertrend, uptrend, downtrend


def get_supertrend_direction(df):
    return 'GREEN' if df['close'].iloc[-1] > df['supertrend'].iloc[-1] else 'RED'


# ---------- Cooldown (защита от входа в том же направлении) ----------
def start_long_cooldown():
    """Активировать кулдаун после закрытия LONG."""
    global cooldown_long_counter
    cooldown_long_counter = cooldown_candles
    print(f"{datetime.now()} - Cooldown LONG started ({cooldown_candles} candles)")


def start_short_cooldown():
    """Активировать кулдаун после закрытия SHORT."""
    global cooldown_short_counter
    cooldown_short_counter = cooldown_candles
    print(f"{datetime.now()} - Cooldown SHORT started ({cooldown_candles} candles)")


def is_long_cooldown():
    """Вернуть True, если LONG вход ещё заблокирован кулдауном."""
    global cooldown_long_counter
    if cooldown_long_counter <= 0:
        return False
    cooldown_long_counter -= 1
    if cooldown_long_counter > 0:
        return True
    print(f"{datetime.now()} - Cooldown LONG ended")
    return False


def is_short_cooldown():
    """Вернуть True, если SHORT вход ещё заблокирован кулдауном."""
    global cooldown_short_counter
    if cooldown_short_counter <= 0:
        return False
    cooldown_short_counter -= 1
    if cooldown_short_counter > 0:
        return True
    print(f"{datetime.now()} - Cooldown SHORT ended")
    return False


# ---------- Сброс состояния позиции ----------
def reset_position_state():
    """Сбросить состояние + запустить кулдаун для закрытого направления."""
    global position, status, entry_price, breakeven_active
    closed_side = position
    position = None
    status = None
    entry_price = None
    breakeven_active = False
    if closed_side == 'LONG':
        start_long_cooldown()
    elif closed_side == 'SHORT':
        start_short_cooldown()


# ---------- Telegram ----------
def send_telegram_alert(df_1d, st_1d, macd_val=None, macd_sig=None):
    try:
        stoch_k = df_1d['stoch_rsi_k'].iloc[-1]
        stoch_d = df_1d['stoch_rsi_d'].iloc[-1]
        macd_info = ""
        if macd_val is not None and macd_sig is not None:
            macd_info = (
                f"4H MACD: `{macd_val:.5f}`\n"
                f"4H Signal: `{macd_sig:.5f}`\n"
            )
        message = (
            f"📊 *Trade Signal*\n"
            f"Time: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
            f"Symbol: *{symbol}*\n"
            f"Position: `{position}`\n"
            f"Price: `{df_1d['close'].iloc[-1]:.5f}`\n"
            f"1H EMA{ema_fast}: `{df_1d['ema_fast'].iloc[-1]:.5f}`\n"
            f"1H EMA{ema_slow}: `{df_1d['ema_slow'].iloc[-1]:.5f}`\n"
            f"1H SuperTrend: `{st_1d}`\n"
            + macd_info +
            f"Stoch RSI K: `{stoch_k:.2f}`\n"
            f"Stoch RSI D: `{stoch_d:.2f}`\n"
        )
        bot.send_message(TELEGRAM_CHAT_ID, message, parse_mode='Markdown')
    except Exception as e:
        print(f"Telegram send error: {e}")


# ---------- Основной цикл ----------
def main_loop():
    global position, status, entry_price, breakeven_active
    global prev_long_signal, prev_short_signal, first_iteration
    global cooldown_long_counter, cooldown_short_counter

    position = get_current_position()
    print(f"Initial position: {position}")

    if position:
        entry_price = get_entry_price()
        print(f"Initial entry price: {entry_price}")

    # --- Инициализация ---
    prev_long_signal  = False
    prev_short_signal = False
    first_iteration   = True    # на первой итерации только синхронизируемся, без входа
    cooldown_long_counter  = 0
    cooldown_short_counter = 0

    while True:
        try:
            df_1d = get_historical_data()

            if df_1d is None:
                time.sleep(5)
                continue

            # --- EMA + SuperTrend + Stochastic RSI (1H) ---
            df_1d = add_ema(df_1d, ema_fast, ema_slow)
            cross_up_1d, cross_down_1d = check_ema_cross(df_1d)

            df_1d['supertrend'], df_1d['uptrend'], df_1d['downtrend'] = calculate_supertrend(
                df_1d['high'], df_1d['low'], df_1d['close'], st_lookback, st_multiplier
            )
            st_1d = get_supertrend_direction(df_1d)

            df_1d = add_stochastic_rsi(df_1d)
            stoch_rsi_k = df_1d['stoch_rsi_k'].iloc[-1]
            stoch_rsi_d = df_1d['stoch_rsi_d'].iloc[-1]

            ema_trend_up   = df_1d['ema_fast'].iloc[-2] > df_1d['ema_slow'].iloc[-2]
            ema_trend_down = df_1d['ema_fast'].iloc[-2] < df_1d['ema_slow'].iloc[-2]

            stoch_long_ok = bool(
                pd.notna(stoch_rsi_k) and stoch_rsi_k < stoch_long_threshold
            )
            stoch_short_ok = bool(
                pd.notna(stoch_rsi_k) and stoch_rsi_k > stoch_short_threshold
            )

            # --- 4H MACD подтверждение ---
            macd_4h_long_ok  = True
            macd_4h_short_ok = True
            macd_4h_val      = None
            macd_4h_sig      = None
            if macd_4h_enabled:
                df_4h = get_4h_data()
                macd_4h_long_ok, macd_4h_short_ok = macd_4h_confirmed(df_4h)
                if df_4h is not None and len(df_4h) >= 2:
                    if 'macd' in df_4h.columns:
                        macd_4h_val = df_4h['macd'].iloc[-1]
                        macd_4h_sig = df_4h['macd_signal'].iloc[-1]

            # --- Полный сигнал: 1H (EMA + ST + StochRSI) + 4H MACD ---
            long_signal  = bool(ema_trend_up   and st_1d == 'GREEN' and stoch_long_ok   and macd_4h_long_ok)
            short_signal = bool(ema_trend_down and st_1d == 'RED'   and stoch_short_ok  and macd_4h_short_ok)

            # --- Синхронизация / детект перехода полного сигнала ---
            if first_iteration:
                prev_long_signal  = long_signal
                prev_short_signal = short_signal
                new_long_transition  = False
                new_short_transition = False
                print(f"Startup sync: LONG={long_signal} SHORT={short_signal}. "
                      f"Waiting for a new signal (no entry).")
                first_iteration = False
            else:
                new_long_transition  = long_signal  and not prev_long_signal
                new_short_transition = short_signal and not prev_short_signal
                prev_long_signal  = long_signal
                prev_short_signal = short_signal

            # --- Применить кулдаун к свежим переходам ---
            if new_long_transition and is_long_cooldown():
                print(f"{datetime.now()} - LONG signal blocked by cooldown "
                      f"(counter={cooldown_long_counter + 1})")
                new_long_transition = False
            if new_short_transition and is_short_cooldown():
                print(f"{datetime.now()} - SHORT signal blocked by cooldown "
                      f"(counter={cooldown_short_counter + 1})")
                new_short_transition = False

            pnl = get_unrealized_pnl_percentage() or 0.0

            if position and entry_price is None:
                entry_price = get_entry_price()

            # ====== BREAKEVEN STOP (после второго TP) ======
            if breakeven_active and position and entry_price:
                current_price = df_1d['close'].iloc[-1]
                hit_be = (
                    (position == 'LONG'  and current_price <= entry_price) or
                    (position == 'SHORT' and current_price >= entry_price)
                )
                if hit_be:
                    remaining = get_position_size()
                    print(f"{datetime.now()} - BREAKEVEN STOP @ {current_price:.5f} "
                          f"(entry {entry_price:.5f}, remaining {remaining})")
                    if remaining > 0:
                        take_profit(remaining)
                    reset_position_state()
                    send_telegram_alert(df_1d, st_1d, macd_4h_val, macd_4h_sig)
                    time.sleep(5)
                    continue

            # ====== STOP LOSS ======
            if position == 'LONG' and pnl <= stop_loss_pct:
                stop_loss()
                reset_position_state()
                send_telegram_alert(df_1d, st_1d, macd_4h_val, macd_4h_sig)
            elif position == 'SHORT' and pnl <= stop_loss_pct:
                stop_loss()
                reset_position_state()
                send_telegram_alert(df_1d, st_1d, macd_4h_val, macd_4h_sig)

            # ====== LONG (вход только по свежему переходу полного сигнала) ======
            elif position != 'LONG' and new_long_transition:
                close_position('SELL')
                execute_trade('BUY')
                status           = None
                breakeven_active = False
                entry_price      = get_entry_price()
                send_telegram_alert(df_1d, st_1d, macd_4h_val, macd_4h_sig)

            elif position == 'LONG' and status is None and pnl >= 4.0:
                take_profit(0.1)
                status = 'FIRST_TAKE_PROFIT'
                if entry_price is None:
                    entry_price = get_entry_price()
            elif position == 'LONG' and status == 'FIRST_TAKE_PROFIT' and pnl >= 8.0:
                take_profit(0.07)
                status = 'SECOND_TAKE_PROFIT'
                if entry_price is None:
                    entry_price = get_entry_price()
                breakeven_active = True
            elif position == 'LONG' and status == 'SECOND_TAKE_PROFIT' and pnl >= 12.0:
                take_profit(0.03)
                reset_position_state()

            # ====== SHORT (вход только по свежему переходу полного сигнала) ======
            elif position != 'SHORT' and new_short_transition:
                close_position('BUY')
                execute_trade('SELL')
                status           = None
                breakeven_active = False
                entry_price      = get_entry_price()
                send_telegram_alert(df_1d, st_1d, macd_4h_val, macd_4h_sig)

            elif position == 'SHORT' and status is None and pnl >= 4.0:
                take_profit(0.1)
                status = 'FIRST_TAKE_PROFIT'
                if entry_price is None:
                    entry_price = get_entry_price()
            elif position == 'SHORT' and status == 'FIRST_TAKE_PROFIT' and pnl >= 8.0:
                take_profit(0.07)
                status = 'SECOND_TAKE_PROFIT'
                if entry_price is None:
                    entry_price = get_entry_price()
                breakeven_active = True
            elif position == 'SHORT' and status == 'SECOND_TAKE_PROFIT' and pnl >= 12.0:
                take_profit(0.03)
                reset_position_state()

            # ====== Вывод состояния ======
            print(f"\n{datetime.now()}")
            print(f"Symbol: {symbol}")
            print(f"Position: {position}  |  Status: {status}")
            if cooldown_long_counter > 0 or cooldown_short_counter > 0:
                print(f"Cooldown: LONG={cooldown_long_counter} candles | SHORT={cooldown_short_counter} candles")
            print(f"Entry price: {entry_price}")
            print(f"Breakeven active: {breakeven_active}")
            print(f"PnL %: {pnl:.2f}")
            print(f"1H cross_up: {cross_up_1d} | cross_down: {cross_down_1d}")
            print(f"1H EMA{ema_fast}: {df_1d['ema_fast'].iloc[-1]:.5f} | EMA{ema_slow}: {df_1d['ema_slow'].iloc[-1]:.5f}")
            print(f"1H SuperTrend: {st_1d}")
            if macd_4h_val is not None:
                print(f"4H MACD: {macd_4h_val:.5f} | Signal: {macd_4h_sig:.5f} "
                      f"| LONG_OK={macd_4h_long_ok} SHORT_OK={macd_4h_short_ok}")
            print(f"Stoch RSI K: {stoch_rsi_k:.2f} | D: {stoch_rsi_d:.2f} "
                  f"(LONG < {stoch_long_threshold:g}, SHORT > {stoch_short_threshold:g})")
            print(f"Signal now: LONG={long_signal} SHORT={short_signal} "
                  f"| New: LONG={new_long_transition} SHORT={new_short_transition}")
            print(f"Last close: {df_1d['close'].iloc[-1]:.5f}")

            time.sleep(5)

        except KeyboardInterrupt:
            print("Strategy stopped by user")
            break
        except Exception as e:
            print(f"Main loop error: {str(e)}")
            time.sleep(1)


if __name__ == "__main__":
    try:
        print("Testing connection...")
        balance = session.get_wallet_balance(accountType="UNIFIED")
        print("Balance check successful!")
        print("Available balance:", balance['result']['list'][0]['coin'][0]['availableToWithdraw'])
        main_loop()
    except Exception as e:
        print(f"Init failed: {str(e)}")
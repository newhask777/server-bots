import pandas as pd
from bingx import BingXClient          # или из bingx.client, в зависимости от версии SDK
import time
from datetime import datetime
import numpy as np
import telebot


# ---------- BingX API ----------
API_KEY = "cq7QAED7Bett5ILy5lbTFMR1AeZStVMu26QhVsbbmZMZETAQYoKNHfaDkJoMqEVEN6prZXiBFnmOyrFz7fBA"
API_SECRET = "FzC3UgjsHXwMsA4hevPRZvz0rU2YXk5EZcl9uksBLuucVFaI3ERd6tvuRUg7s7THjpAUualq31KoUa3abkCw"

# Для демо-счёта:
# client = BingXClient(API_KEY, API_SECRET, base_url="https://open-api-vst.bingx.com")
client = BingXClient(API_KEY, API_SECRET)

# ---------- Telegram ----------
TELEGRAM_BOT_TOKEN = "8968569374:AAGW76iTBj-dcA6hmQ3EgkO5pwbExNAuijA"
TELEGRAM_CHAT_ID = "5650732610"
bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

# ---------- Настройки ----------
symbol = "SOL-USDT"        # BingX использует дефис
qty = 0.5

ema_fast = 25
ema_slow = 50

macd_fast = 12
macd_slow = 26
macd_signal = 9

st_lookback = 10
st_multiplier = 3

stop_loss_pct = -40.0

position = None
status = None


# ---------- Данные ----------
def get_historical_data(interval="1h", limit=200):
    """interval: '1h' или '4h'"""
    raw = client.market().get_klines(symbol, interval, limit)
    if not raw:
        print("Error: no klines from BingX")
        return None
    # BingX возвращает список списков: [open_time, open, high, low, close, volume, ...]
    df = pd.DataFrame(raw, columns=[
        "timestamp", "open", "high", "low", "close", "volume",
        "close_time", "quote_volume"
    ][:len(raw[0])])          # подстраховка по числу колонок
    df["timestamp"] = pd.to_datetime(df["timestamp"].astype(int), unit="ms")
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = df[c].astype(float)
    return df[["timestamp", "open", "high", "low", "close", "volume"]]


def get_historical_data_1h():
    return get_historical_data("1h", 200)


def get_historical_data_4h():
    return get_historical_data("4h", 200)


# ---------- Позиции / PnL ----------
def get_current_position():
    try:
        positions = client.account().get_positions(symbol=symbol)
        for pos in positions:
            amt = float(pos.get("positionAmt", 0))
            if amt > 0:
                return "LONG"
            elif amt < 0:
                return "SHORT"
        return None
    except Exception as e:
        print(f"Position check error: {e}")
        return None


def get_unrealized_pnl_percentage():
    try:
        positions = client.account().get_positions(symbol=symbol)
        for pos in positions:
            amt = float(pos.get("positionAmt", 0))
            if amt == 0:
                continue
            unrealized = float(pos.get("unrealizedProfit", 0))
            notional = abs(float(pos.get("positionAmt", 0))) * float(pos.get("markPrice", 0))
            if notional > 0:
                return (unrealized / notional) * 1000
        return 0.0
    except Exception as e:
        print(f"PnL error: {e}")
        return 0.0


# ---------- Торговля ----------
def execute_trade(signal):
    global position
    try:
        side = "BUY" if signal == "BUY" else "SELL"
        position_side = "LONG" if signal == "BUY" else "SHORT"
        client.trade().create_order({
            "symbol": symbol,
            "side": side,
            "positionSide": position_side,
            "type": "MARKET",
            "quantity": qty
        })
        position = position_side
        print(f"{datetime.now()} - {signal} {qty}")
    except Exception as e:
        print(f"Trade error: {e}")


def close_position(signal):
    global position
    try:
        if signal == "BUY" and position == "SHORT":
            side = "BUY"
        elif signal == "SELL" and position == "LONG":
            side = "SELL"
        else:
            return
        client.trade().create_order({
            "symbol": symbol,
            "side": side,
            "type": "MARKET",
            "quantity": qty,
            "reduceOnly": True
        })
        print(f"{datetime.now()} - CLOSE {position}")
    except Exception as e:
        print(f"Close error: {e}")


def take_profit(qty_tp):
    global position
    try:
        side = "SELL" if position == "LONG" else "BUY"
        client.trade().create_order({
            "symbol": symbol,
            "side": side,
            "type": "MARKET",
            "quantity": qty_tp,
            "reduceOnly": True
        })
        print(f"{datetime.now()} - TAKE PROFIT {qty_tp}")
    except Exception as e:
        print(f"Take profit error: {e}")


def stop_loss():
    global position, status
    try:
        side = "SELL" if position == "LONG" else "BUY"
        client.trade().create_order({
            "symbol": symbol,
            "side": side,
            "type": "MARKET",
            "quantity": qty,
            "reduceOnly": True
        })
        status = None
        print(f"{datetime.now()} - STOP LOSS")
    except Exception as e:
        print(f"Stop loss error: {e}")


# ---------- EMA (1H) ----------
def add_ema(df, fast=ema_fast, slow=ema_slow):
    df["ema_fast"] = df["close"].ewm(span=fast, adjust=False).mean()
    df["ema_slow"] = df["close"].ewm(span=slow, adjust=False).mean()
    return df


def check_ema_cross(df):
    if df is None or len(df) < 3:
        return False, False
    pf, ps = df["ema_fast"].iloc[-2], df["ema_slow"].iloc[-2]
    cf, cs = df["ema_fast"].iloc[-1], df["ema_slow"].iloc[-1]
    return (pf <= ps and cf > cs), (pf >= ps and cf < cs)


# ---------- MACD (4H) ----------
def calculate_macd(df, fast=macd_fast, slow=macd_slow, signal=macd_signal):
    df["EMA12"] = df["close"].ewm(span=fast, adjust=False).mean()
    df["EMA26"] = df["close"].ewm(span=slow, adjust=False).mean()
    df["MACD"] = df["EMA12"] - df["EMA26"]
    df["Signal"] = df["MACD"].ewm(span=signal, adjust=False).mean()
    df["Hist"] = df["MACD"] - df["Signal"]
    return df


def get_macd_state(df):
    if df is None or len(df) < 2:
        return None
    return "BULL" if df["MACD"].iloc[-1] > df["Signal"].iloc[-1] else "BEAR"


def check_macd_cross(df):
    if df is None or len(df) < 3:
        return False, False
    pm, ps = df["MACD"].iloc[-2], df["Signal"].iloc[-2]
    cm, cs = df["MACD"].iloc[-1], df["Signal"].iloc[-1]
    return (pm <= ps and cm > cs), (pm >= ps and cm < cs)


# ---------- SuperTrend (1H) ----------
def calculate_supertrend(high, low, close, lookback=10, multiplier=3):
    high, low, close = pd.Series(high).astype(float), pd.Series(low).astype(float), pd.Series(close).astype(float)
    tr = pd.concat([high - low, abs(high - close.shift(1)), abs(low - close.shift(1))], axis=1).max(axis=1)
    atr = tr.ewm(span=lookback, adjust=False).mean()
    hl_avg = (high + low) / 2
    upper = hl_avg + multiplier * atr
    lower = hl_avg - multiplier * atr

    fu = pd.Series(index=upper.index, dtype=float)
    fl = pd.Series(index=lower.index, dtype=float)
    for i in range(len(fu)):
        if i == 0:
            fu.iloc[i], fl.iloc[i] = upper.iloc[i], lower.iloc[i]
        else:
            fu.iloc[i] = upper.iloc[i] if (upper.iloc[i] < fu.iloc[i-1] or close.iloc[i-1] > fu.iloc[i-1]) else fu.iloc[i-1]
            fl.iloc[i] = lower.iloc[i] if (lower.iloc[i] > fl.iloc[i-1] or close.iloc[i-1] < fl.iloc[i-1]) else fl.iloc[i-1]

    st = pd.Series(index=close.index, dtype=float)
    for i in range(len(st)):
        if i == 0:
            st.iloc[i] = fu.iloc[i]
        else:
            if st.iloc[i-1] == fu.iloc[i-1] and close.iloc[i] < fu.iloc[i]:
                st.iloc[i] = fu.iloc[i]
            elif st.iloc[i-1] == fu.iloc[i-1] and close.iloc[i] > fu.iloc[i]:
                st.iloc[i] = fl.iloc[i]
            elif st.iloc[i-1] == fl.iloc[i-1] and close.iloc[i] > fl.iloc[i]:
                st.iloc[i] = fl.iloc[i]
            elif st.iloc[i-1] == fl.iloc[i-1] and close.iloc[i] < fl.iloc[i]:
                st.iloc[i] = fu.iloc[i]
            else:
                st.iloc[i] = st.iloc[i-1]

    uptrend = pd.Series(index=st.index, dtype=float)
    downtrend = pd.Series(index=st.index, dtype=float)
    for i in range(len(st)):
        if close.iloc[i] > st.iloc[i]:
            uptrend.iloc[i], downtrend.iloc[i] = st.iloc[i], np.nan
        else:
            uptrend.iloc[i], downtrend.iloc[i] = np.nan, st.iloc[i]
    return st, uptrend, downtrend


def get_supertrend_direction(df):
    return "GREEN" if df["close"].iloc[-1] > df["supertrend"].iloc[-1] else "RED"


# ---------- Telegram ----------
def send_telegram_alert(df_1h, df_4h, st_1h, macd_state):
    try:
        msg = (
            f"📊 *Trade Signal*\n"
            f"Time: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
            f"Symbol: *{symbol}*\n"
            f"Position: `{position}`\n"
            f"Price: `{df_1h['close'].iloc[-1]:.5f}`\n"
            f"1H SuperTrend: `{st_1h}`\n"
            f"4H MACD state: `{macd_state}`\n"
        )
        bot.send_message(TELEGRAM_CHAT_ID, msg, parse_mode="Markdown")
    except Exception as e:
        print(f"Telegram error: {e}")


def send_telegram_alert_signal(cross):
    try:
        msg = (
            f"📊 *Trade Signal*\n"
            f"Time: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
            f"Symbol: *{symbol}*\n"
            f"4H MACD: `{cross}`\n"
        )
        bot.send_message(TELEGRAM_CHAT_ID, msg, parse_mode="Markdown")
    except Exception as e:
        print(f"Telegram error: {e}")


# ---------- Основной цикл ----------
def main_loop():
    global position, status
    position = get_current_position()
    print(f"Initial position: {position}")

    while True:
        try:
            df_1h = get_historical_data_1h()
            df_4h = get_historical_data_4h()
            if df_1h is None or df_4h is None:
                time.sleep(5)
                continue

            df_1h = add_ema(df_1h)
            cross_up_1h, cross_down_1h = check_ema_cross(df_1h)

            df_1h["supertrend"], df_1h["uptrend"], df_1h["downtrend"] = calculate_supertrend(
                df_1h["high"], df_1h["low"], df_1h["close"], st_lookback, st_multiplier
            )
            st_1h = get_supertrend_direction(df_1h)

            df_4h = calculate_macd(df_4h)
            macd_state = get_macd_state(df_4h)
            macd_cross_up, macd_cross_down = check_macd_cross(df_4h)

            if macd_cross_up:
                send_telegram_alert_signal("MACD CROSS UP")
            elif macd_cross_down:
                send_telegram_alert_signal("MACD CROSS DOWN")

            ema_trend_up = df_1h["ema_fast"].iloc[-2] > df_1h["ema_slow"].iloc[-2]
            ema_trend_down = df_1h["ema_fast"].iloc[-2] < df_1h["ema_slow"].iloc[-2]

            pnl = get_unrealized_pnl_percentage() or 0.0

            # STOP LOSS
            if position in ("LONG", "SHORT") and pnl <= stop_loss_pct:
                stop_loss()
                send_telegram_alert(df_1h, df_4h, st_1h, macd_state)

            # LONG
            elif (position != "LONG" and ema_trend_up and st_1h == "GREEN" and macd_state == "BULL"):
                close_position("SELL")
                execute_trade("BUY")
                status = None
                send_telegram_alert(df_1h, df_4h, st_1h, macd_state)

            elif position == "LONG" and status is None and pnl >= 4.0:
                take_profit(0.3)
                status = "FIRST_TAKE_PROFIT"
            elif position == "LONG" and status == "FIRST_TAKE_PROFIT" and pnl >= 8.0:
                take_profit(0.1)
                status = "SECOND_TAKE_PROFIT"
            elif position == "LONG" and status == "SECOND_TAKE_PROFIT" and pnl >= 12.0:
                take_profit(0.1)
                status = None

            # SHORT
            elif (position != "SHORT" and ema_trend_down and st_1h == "RED" and macd_state == "BEAR"):
                close_position("BUY")
                execute_trade("SELL")
                status = None
                send_telegram_alert(df_1h, df_4h, st_1h, macd_state)

            elif position == "SHORT" and status is None and pnl >= 4.0:
                take_profit(0.3)
                status = "FIRST_TAKE_PROFIT"
            elif position == "SHORT" and status == "FIRST_TAKE_PROFIT" and pnl >= 8.0:
                take_profit(0.1)
                status = "SECOND_TAKE_PROFIT"
            elif position == "SHORT" and status == "SECOND_TAKE_PROFIT" and pnl >= 12.0:
                take_profit(0.1)
                status = None

            print(f"\n{datetime.now()} | {symbol} | pos={position} | PnL={pnl:.2f}")
            print(f"1H EMA{ema_fast}={df_1h['ema_fast'].iloc[-1]:.5f} EMA{ema_slow}={df_1h['ema_slow'].iloc[-1]:.5f} ST={st_1h}")
            print(f"4H MACD={df_4h['MACD'].iloc[-1]:.5f} Signal={df_4h['Signal'].iloc[-1]:.5f} state={macd_state}")

            time.sleep(5)

        except KeyboardInterrupt:
            print("Stopped by user")
            break
        except Exception as e:
            print(f"Main loop error: {e}")
            time.sleep(1)


if __name__ == "__main__":
    try:
        print("Testing BingX connection...")
        balance = client.account().get_balance()
        print("Balance check OK:", balance)
        main_loop()
    except Exception as e:
        print(f"Init failed: {e}")
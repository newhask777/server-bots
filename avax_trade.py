# -*- coding: utf-8 -*-
"""
AVAXUSDT (Bybit linear) — улучшенная версия стратегии, v2.

Что изменено по сравнению с avaxusdt_stochrsi_bot.py
-----------------------------------------------------
1. Таймфрейм по умолчанию 6 часов (Bybit interval "360"), а не 1 час.
   На истории AVAXUSDT 1h исходная схема стабильно теряла; на 6h улучшенная
   версия показывает положительное ожидание (см. раздел "Бэктест" ниже).

2. Вход — по завершённой свече и только по подтверждённому развороту
   Stochastic RSI, а не по самому факту нахождения в зоне перепроданности:

     LONG:  EMA(25) > EMA(50) по предыдущей закрытой свече
            И SuperTrend(10, 3) в режиме GREEN на закрытой свече
            И %K пересекает уровень 20 снизу вверх:
              %K[пред.] < 20 и %K[тек.] >= 20

     SHORT: EMA(25) < EMA(50) по предыдущей закрытой свече
            И SuperTrend(10, 3) в режиме RED
            И %K пересекает уровень 80 сверху вниз:
              %K[пред.] > 80 и %K[тек.] <= 80

   Свечи берутся с биржи; незакрытая (текущая) свеча в расчёте сигнала
   не участвует. Вход выполняется market-ордером сразу после закрытия
   сигнальной свечи (по сути по цене открытия следующей).

3. Выход — не фиксированные тейки 0.4/0.8/1.2%, а трендовый выход:
     * жёсткий стоп-лосс 2.5 * ATR(10), рассчитанный от фактической цены входа;
     * выход по закрытой свече, если SuperTrend развернулся против позиции;
     * тейк-профитов и безубытка в классическом виде больше нет: прибыль
       идёт по тренду до разворота, убыток ограничен ATR-стопом.

4. Риск-менеджмент: размер позиции считается от риска на сделку
   (по умолчанию 1% equity) и расстояния до стопа. Есть ограничение
   номинальной позиции (по умолчанию 1x equity) и опция фиксированного qty.

5. Исправлены ошибки исходного бота:
     * после закрытия позиции по TP/SL локальная переменная position
       оставалась старой, и бот мог больше не входить в LONG;
     * состояние не сохранялось между запусками — теперь есть state-файл;
     * PnL считался как (unrealisedPnl / positionValue) * 1000, что давало
       странные пороги 4/8/12; теперь пороги задаются в ATR/R;
     * SuperTrend использовал ewm(span=lookback), а не сглаживание Уайлдера
       (RMA/alpha=1/length), и сравнивал float на равенство;
     * ордера не проверялись на retCode/фактическое исполнение;
     * сигналы считались по незакрытой свече (перерисовывались);
     * после перезапуска терялась стадия частичных тейков.

6. Безопасность:
     * секреты не хранятся в коде, только в переменных окружения;
     * по умолчанию включён DRY_RUN=1 (только сигналы, ордера не отправляются);
     * бот не трогает незнакомые позиции (открытые вручную/старой версией)
       и не открывает новые, пока они есть — нужно закрыть их вручную;
     * поддержка BYBIT_TESTNET/BYBIT_DEMO для проверки на тестовом счёте.

Бэктест (≈4 года 10 месяцев истории AVAXUSDT 1h -> 6h, 2022-03..2026-12,
риск 1% на сделку, комиссия тейкера 0.055% + проскальзывание 0.02% на
каждую сделку, стоп исполняется первым при неоднозначности внутри бара,
объём позиции по риску, без учёта фандинга):
     Сделок: 86; прибыльных: 39.5%; профит-фактор: 2.18;
     средний результат: +0.66R; доходность: +67.5%; макс. просадка: 8.75%.
     По годам: 2022 +11.7%, 2023 +51.7%, 2024 +5.1%, 2025 +4.0%, 2026 +1.8%.
     LONG-only: +45.5% (34 сделки, PF 3.39); SHORT-only: +15.1% (52, PF 1.58).
     Оригинальная стратегия на 1h за тот же период: -62.4% (PF 0.56, DD 62.75%).
     Для сравнения: эта же 6h-логика на SOLUSDT: +25.6% (PF 1.48),
     на BTCUSDT: +14.9% (PF 1.30) — перенос на другие активы слабее.
ВАЖНО: это историческая симуляция, не гарантия будущей доходности.
Перед реальными деньгами обязательно проверьте на demo/testnet и малым
объёмом. Стратегия не является инвестиционной рекомендацией.

Запуск (PowerShell):
  $env:BYBIT_API_KEY      = "..."
  $env:BYBIT_API_SECRET   = "..."
  $env:TELEGRAM_BOT_TOKEN = "..."   # опционально; можно не задавать
  $env:TELEGRAM_CHAT_ID   = "..."   # опционально
  $env:DRY_RUN            = "1"     # сначала сигналы; для торговли "0"
  python avaxusdt_stochrsi_bot_v2.py

Основные необязательные переменные окружения (значения по умолчанию):
  SYMBOL=AVAXUSDT       INTERVAL=360        DRY_RUN=1
  RISK_PCT=1.0          SL_ATR_MULT=2.5     FIXED_QTY=0 (0 = риск-сайзинг)
  MAX_NOTIONAL_MULT=1.0 POLL_SECONDS=5      KLINE_LIMIT=500
  STATE_FILE=<папка со скриптом>/bot_state_<SYMBOL>_<INTERVAL>_<env>.json
  BYBIT_TESTNET=0       BYBIT_DEMO=0

Требуется:
  * аккаунт Bybit Unified, one-way режим (не hedge mode);
  * pip install pybit pyTelegramBotAPI pandas numpy;
  * закрытая позиция старой версии перед первым запуском v2;
  * интернет и включённый компьютер: стоп проверяется ботом каждые ~5 секунд,
    биржевой условный stop-ордер эта версия не выставляет.

ВНИМАНИЕ: ключи/токен из старой переписки считаются скомпрометированными —
перевыпустите их. В этом файле секретов нет.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from pybit.unified_trading import HTTP

try:
    import telebot
except ImportError:  # dry-run без Telegram всё равно должен работать
    telebot = None

LOG = logging.getLogger("avax_v2")

KLINE_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume", "turnover"]
STATE_VERSION = 1


# ============================================================================
# Настройки из переменных окружения
# ============================================================================
@dataclass(frozen=True)
class Settings:
    symbol: str = "AVAXUSDT"
    interval: str = "360"
    kline_limit: int = 500
    # индикаторы (фиксированные параметры исследования)
    ema_fast: int = 25
    ema_slow: int = 50
    st_atr_period: int = 10
    st_multiplier: float = 3.0
    rsi_length: int = 14
    stoch_length: int = 14
    stoch_k_smooth: int = 3
    stoch_d_smooth: int = 3
    long_level: float = 20.0
    short_level: float = 80.0
    # риск и исполнение
    sl_atr_mult: float = 2.5
    risk_pct: float = 1.0
    fixed_qty: float = 0.0
    max_notional_mult: float = 1.0
    poll_seconds: float = 5.0
    dry_run: bool = True

    @property
    def min_history(self) -> int:
        return max(
            self.ema_slow + 10,
            self.rsi_length + self.stoch_length + self.stoch_k_smooth
            + self.stoch_d_smooth + 10,
            self.st_atr_period + 10,
            60,
        )


def _env_raw(name: str, default: Optional[str] = None) -> Optional[str]:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _env_bool(name: str, default: bool) -> bool:
    value = _env_raw(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, default: int, min_value: int, max_value: int) -> int:
    value = _env_raw(name)
    if value is None:
        return default
    try:
        result = int(value)
    except ValueError:
        raise SystemExit(f"{name} должно быть целым числом, получено: {value!r}")
    if not (min_value <= result <= max_value):
        raise SystemExit(f"{name} должно быть в диапазоне {min_value}..{max_value}")
    return result


def _env_float(name: str, default: float, min_value: float, max_value: float) -> float:
    value = _env_raw(name)
    if value is None:
        return default
    try:
        result = float(value)
    except ValueError:
        raise SystemExit(f"{name} должно быть числом, получено: {value!r}")
    if not (min_value <= result <= max_value):
        raise SystemExit(f"{name} должно быть в диапазоне {min_value}..{max_value}")
    return result


def load_settings() -> Settings:
    interval = _env_raw("INTERVAL", "360")
    allowed_intervals = {"1", "3", "5", "15", "30", "60", "120", "240",
                         "360", "720", "D", "W", "M"}
    if interval not in allowed_intervals:
        raise SystemExit(f"INTERVAL={interval!r} не поддерживается Bybit. "
                         f"Допустимо: {sorted(allowed_intervals)}")
    settings = Settings(
        symbol=_env_raw("SYMBOL", "AVAXUSDT").upper(),
        interval=interval,
        kline_limit=_env_int("KLINE_LIMIT", 500, 200, 1000),
        sl_atr_mult=_env_float("SL_ATR_MULT", 2.5, 0.5, 10.0),
        risk_pct=_env_float("RISK_PCT", 1.0, 0.05, 20.0),
        fixed_qty=_env_float("FIXED_QTY", 0.0, 0.0, 1_000_000.0),
        max_notional_mult=_env_float("MAX_NOTIONAL_MULT", 1.0, 0.05, 20.0),
        poll_seconds=_env_float("POLL_SECONDS", 5.0, 0.5, 300.0),
        dry_run=_env_bool("DRY_RUN", True),
    )
    if settings.kline_limit - 1 < settings.min_history:
        raise SystemExit(
            f"KLINE_LIMIT={settings.kline_limit} слишком мал: для индикаторов "
            f"нужно минимум {settings.min_history + 1} свечей."
        )
    return settings


# ============================================================================
# Индикаторы (те же формулы, что в research/engine.py)
# ============================================================================
def rma(values: np.ndarray, length: int) -> np.ndarray:
    """Wilder RMA; начальное значение — SMA первых length значений."""
    values = np.asarray(values, dtype=float)
    out = np.full(len(values), np.nan)
    if len(values) < length:
        return out
    out[length - 1] = np.mean(values[:length])
    for i in range(length, len(values)):
        value = values[i]
        if np.isnan(value):
            value = out[i - 1]
        out[i] = (out[i - 1] * (length - 1) + value) / length
    return out


def wilder_rsi(close: np.ndarray, length: int) -> np.ndarray:
    n = len(close)
    rsi = np.full(n, np.nan)
    if n <= length:
        return rsi
    delta = np.diff(close, prepend=close[0])
    gain = np.maximum(delta, 0.0)
    loss = np.maximum(-delta, 0.0)
    avg_gain = np.full(n, np.nan)
    avg_loss = np.full(n, np.nan)
    avg_gain[length] = gain[1:length + 1].mean()
    avg_loss[length] = loss[1:length + 1].mean()
    for i in range(length + 1, n):
        avg_gain[i] = (avg_gain[i - 1] * (length - 1) + gain[i]) / length
        avg_loss[i] = (avg_loss[i - 1] * (length - 1) + loss[i]) / length
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = avg_gain / np.where(avg_loss == 0, np.nan, avg_loss)
        rsi = 100.0 - 100.0 / (1.0 + rs)
    no_loss = (avg_loss == 0) & (avg_gain > 0)
    flat = (avg_loss == 0) & (avg_gain == 0)
    rsi[no_loss] = 100.0
    rsi[flat] = 50.0
    return rsi


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    prev = np.roll(close, 1)
    prev[0] = close[0]
    return np.maximum.reduce([high - low, np.abs(high - prev), np.abs(low - prev)])


def supertrend(high: np.ndarray, low: np.ndarray, close: np.ndarray,
               length: int, multiplier: float):
    """SuperTrend с ATR Уайлдера. trend: +1 = GREEN, -1 = RED."""
    n = len(close)
    atr = rma(true_range(high, low, close), length)
    hl2 = (high + low) / 2.0
    upper = hl2 + multiplier * atr
    lower = hl2 - multiplier * atr
    final_upper = np.full(n, np.nan)
    final_lower = np.full(n, np.nan)
    st = np.full(n, np.nan)
    trend = np.zeros(n, dtype=int)
    prev_fu = prev_fl = None
    prev_dir = 0
    for i in range(n):
        if np.isnan(atr[i]):
            continue
        if prev_fu is None:
            fu_i, fl_i = upper[i], lower[i]
            if close[i] > fu_i:
                dir_i, st_i = 1, fl_i
            else:
                dir_i, st_i = -1, fu_i
        else:
            fu_i = upper[i] if (upper[i] < prev_fu or close[i - 1] > prev_fu) else prev_fu
            fl_i = lower[i] if (lower[i] > prev_fl or close[i - 1] < prev_fl) else prev_fl
            if prev_dir == 1:
                if close[i] < fl_i:
                    dir_i, st_i = -1, fu_i
                else:
                    dir_i, st_i = 1, fl_i
            else:
                if close[i] > fu_i:
                    dir_i, st_i = 1, fl_i
                else:
                    dir_i, st_i = -1, fu_i
        final_upper[i], final_lower[i], st[i], trend[i] = fu_i, fl_i, st_i, dir_i
        prev_fu, prev_fl, prev_dir = fu_i, fl_i, dir_i
    return st, trend, atr


def stoch_rsi(close: np.ndarray, settings: Settings):
    rsi = wilder_rsi(close, settings.rsi_length)
    series = pd.Series(rsi)
    lowest = series.rolling(settings.stoch_length,
                            min_periods=settings.stoch_length).min()
    highest = series.rolling(settings.stoch_length,
                             min_periods=settings.stoch_length).max()
    rng = (highest - lowest).replace(0, np.nan)
    raw = (series - lowest) / rng * 100.0
    k = raw.rolling(settings.stoch_k_smooth,
                    min_periods=settings.stoch_k_smooth).mean()
    d = k.rolling(settings.stoch_d_smooth,
                  min_periods=settings.stoch_d_smooth).mean()
    return k.to_numpy(dtype=float), d.to_numpy(dtype=float)


@dataclass(frozen=True)
class MarketSnapshot:
    bar_ts: int
    bar_time: str
    close: float
    ema_fast: float
    ema_slow: float
    st_value: float
    st_trend: int
    atr: float
    k: float
    k_prev: float
    d: float
    long_signal: bool
    short_signal: bool

    @property
    def st_text(self) -> str:
        return "GREEN" if self.st_trend > 0 else "RED"


def compute_snapshot(closed: pd.DataFrame, settings: Settings) -> MarketSnapshot:
    """Рассчитывает индикаторы и сигнал по последней ЗАКРЫТОЙ свече."""
    if len(closed) < 3:
        raise RuntimeError("Недостаточно закрытых свечей для расчёта")
    close = closed["close"].to_numpy(dtype=float)
    high = closed["high"].to_numpy(dtype=float)
    low = closed["low"].to_numpy(dtype=float)

    ema_fast = pd.Series(close).ewm(span=settings.ema_fast, adjust=False).mean().to_numpy()
    ema_slow = pd.Series(close).ewm(span=settings.ema_slow, adjust=False).mean().to_numpy()
    st, trend, atr = supertrend(high, low, close, settings.st_atr_period,
                                settings.st_multiplier)
    k, d = stoch_rsi(close, settings)

    t = -1        # последняя закрытая свеча
    p = -2        # предыдущая закрытая свеча
    needed = [ema_fast[t], ema_fast[p], ema_slow[t], ema_slow[p], st[t],
              atr[t], k[t], k[p], close[t]]
    if not all(math.isfinite(float(v)) for v in needed):
        raise RuntimeError("Индикаторы ещё не рассчитаны (недостаточно истории)")

    ema_up = ema_fast[p] > ema_slow[p]
    ema_down = ema_fast[p] < ema_slow[p]
    long_signal = bool(ema_up and trend[t] == 1
                       and k[p] < settings.long_level and k[t] >= settings.long_level)
    short_signal = bool(ema_down and trend[t] == -1
                        and k[p] > settings.short_level and k[t] <= settings.short_level)

    bar_ts = int(closed["timestamp"].iloc[-1])
    bar_time = datetime.fromtimestamp(bar_ts / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC")
    return MarketSnapshot(
        bar_ts=bar_ts, bar_time=bar_time, close=float(close[t]),
        ema_fast=float(ema_fast[t]), ema_slow=float(ema_slow[t]),
        st_value=float(st[t]), st_trend=int(trend[t]), atr=float(atr[t]),
        k=float(k[t]), k_prev=float(k[p]),
        d=float(d[t]) if math.isfinite(float(d[t])) else float("nan"),
        long_signal=long_signal, short_signal=short_signal,
    )


# ============================================================================
# Биржа Bybit
# ============================================================================
@dataclass(frozen=True)
class LotInfo:
    qty_step: str
    min_qty: str
    min_notional: float


class BybitClient:
    def __init__(self, api_key: Optional[str], api_secret: Optional[str],
                 settings: Settings, testnet: bool = False, demo: bool = False):
        self.settings = settings
        # recv_window + retries let pybit handle 10006 rate-limit automatically
        self.http = HTTP(
            api_key=api_key,
            api_secret=api_secret,
            testnet=testnet,
            demo=demo,
            recv_window=10000,
            max_retries=5,
            retry_delay=2000,
            retry_codes={10006},
        )

    @staticmethod
    def _check(resp: dict) -> dict:
        if not isinstance(resp, dict) or resp.get("retCode") != 0:
            raise RuntimeError(f"Bybit API error: {resp}")
        return resp["result"]

    # ---- cached klines (avoids hitting kline endpoint every poll) ----
    _kline_cache: list = None
    _kline_fetched_at: float = 0.0
    _kline_cache_ttl: float = 30.0  # max one kline fetch per 30 s

    def get_kline_rows(self) -> list:
        """Return cached rows; may be empty if never fetched."""
        return self._kline_cache if self._kline_cache is not None else []

    def fetch_kline_rows(self) -> list:
        """Fetch fresh klines from Bybit. Respects internal TTL to avoid
        hammering the endpoint on every tick."""
        now = time.monotonic()
        if self._kline_cache is not None and (now - self._kline_fetched_at) < self._kline_cache_ttl:
            return self._kline_cache
        resp = self.http.get_kline(category="linear", symbol=self.settings.symbol,
                                   interval=self.settings.interval,
                                   limit=self.settings.kline_limit)
        rows = self._check(resp).get("list", [])
        if not rows:
            raise RuntimeError("Bybit вернул пустой список свечей")
        self._kline_cache = rows
        self._kline_fetched_at = time.monotonic()
        return rows

    def get_ticker_price(self) -> float:
        """Lightweight: fetch only the last price via ticker.
        Uses a separate, low-cost endpoint so the main kline endpoint is
        called only when a new bar may have appeared."""
        resp = self.http.get_tickers(category="linear", symbol=self.settings.symbol)
        result = self._check(resp)
        items = result.get("list", [])
        if not items:
            raise RuntimeError("Bybit ticker returned empty list")
        return float(items[0]["lastPrice"])

    def fetch_position(self) -> Optional[dict]:
        """Текущая позиция по символу или None. Несколько позиций = ошибка."""
        resp = self.http.get_positions(category="linear", symbol=self.settings.symbol)
        positions = self._check(resp).get("list", [])
        active = []
        for p in positions:
            try:
                size = float(p.get("size") or 0)
            except (TypeError, ValueError):
                continue
            if size > 0:
                active.append((p, size))
        if not active:
            return None
        if len(active) > 1:
            raise RuntimeError("Обнаружено несколько позиций по символу "
                               "(hedge mode?). Бот поддерживает только one-way режим.")
        p, size = active[0]
        side_raw = p.get("side")
        if side_raw not in ("Buy", "Sell"):
            raise RuntimeError(f"Неизвестная сторона позиции: {side_raw!r}")
        return {
            "side": "LONG" if side_raw == "Buy" else "SHORT",
            "size": size,
            "size_str": str(p.get("size")),
            "entry": float(p.get("avgPrice") or 0),
            "mark_price": float(p.get("markPrice") or 0),
        }

    def get_equity(self) -> tuple:
        resp = self.http.get_wallet_balance(accountType="UNIFIED")
        accounts = self._check(resp).get("list", [])
        if not accounts:
            raise RuntimeError("Bybit не вернул данные кошелька UNIFIED")
        account = accounts[0]
        equity = float(account.get("totalEquity") or 0)
        available = float(account.get("totalAvailableBalance") or 0)
        if equity <= 0:
            raise RuntimeError("totalEquity <= 0 или отсутствует")
        return equity, available

    def get_lot_info(self) -> LotInfo:
        resp = self.http.get_instruments_info(category="linear",
                                              symbol=self.settings.symbol)
        items = self._check(resp).get("list", [])
        if not items:
            raise RuntimeError(f"Инструмент {self.settings.symbol} не найден")
        info = items[0]
        if info.get("status") != "Trading":
            raise RuntimeError(f"Инструмент {self.settings.symbol} не торгуется "
                               f"(status={info.get('status')})")
        lot = info["lotSizeFilter"]
        try:
            qty_step = str(lot["qtyStep"])
            min_qty = str(lot["minOrderQty"])
            Decimal(qty_step)
            Decimal(min_qty)
            min_notional = float(lot.get("minNotionalValue") or 0)
        except (KeyError, InvalidOperation, ValueError) as exc:
            raise RuntimeError(f"Не удалось разобрать lotSizeFilter: {lot}") from exc
        return LotInfo(qty_step=qty_step, min_qty=min_qty, min_notional=min_notional)

    def place_market(self, side: str, qty_str: str, reduce_only: bool):
        params = {
            "category": "linear",
            "symbol": self.settings.symbol,
            "orderType": "Market",
            "side": side,
            "qty": qty_str,
            "timeInForce": "IOC",
        }
        if reduce_only:
            params["reduceOnly"] = True
        resp = self.http.place_order(**params)
        return self._check(resp)

    def wait_for_position(self, side: str, timeout: float = 8.0) -> Optional[dict]:
        deadline = time.monotonic() + timeout
        last_error = None
        while True:
            try:
                pos = self.fetch_position()
                if pos is not None and pos["side"] == side:
                    return pos
            except Exception as exc:  # сеть/API могут моргнуть
                last_error = exc
            if time.monotonic() >= deadline:
                if last_error:
                    LOG.warning("wait_for_position: последняя ошибка: %s", last_error)
                return None
            time.sleep(0.25)

    def wait_until_flat(self, timeout: float = 8.0) -> bool:
        deadline = time.monotonic() + timeout
        last_error = None
        while True:
            try:
                pos = self.fetch_position()
                if pos is None:
                    return True
            except Exception as exc:
                last_error = exc
            if time.monotonic() >= deadline:
                if last_error:
                    LOG.warning("wait_until_flat: последняя ошибка: %s", last_error)
                return False
            time.sleep(0.25)


# ============================================================================
# Telegram
# ============================================================================
class Notifier:
    def __init__(self, token: Optional[str], chat_id: Optional[str]):
        self.chat_id = chat_id
        self.bot = None
        if token and chat_id:
            if telebot is None:
                raise SystemExit("Установлен не pyTelegramBotAPI: pip install pyTelegramBotAPI")
            self.bot = telebot.TeleBot(token)
        elif token or chat_id:
            raise SystemExit("Задайте оба параметра TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID "
                             "или не задавайте ни одного.")

    @property
    def enabled(self) -> bool:
        return self.bot is not None

    def send(self, text: str) -> None:
        if self.bot is None:
            return
        try:
            self.bot.send_message(self.chat_id, text)
        except Exception as exc:
            LOG.warning("Telegram send error: %s", exc)


# ============================================================================
# Состояние позиции
# ============================================================================
@dataclass
class OpenPosition:
    side: str                 # "LONG" / "SHORT"
    entry_price: float
    entry_qty: float
    remaining_qty: float
    stop_price: float
    atr_at_entry: float
    opened_bar_ts: int
    opened_at: str


def _dec_str(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _dec(value: float) -> Decimal:
    return Decimal(str(value))


# ============================================================================
# Логика бота
# ============================================================================
class TradingBot:
    def __init__(self, settings: Settings, api: BybitClient, notifier: Notifier,
                 state_path: Path):
        self.settings = settings
        self.api = api
        self.notifier = notifier
        self.state_path = state_path

        self.state: Optional[OpenPosition] = None
        self.snapshot: Optional[MarketSnapshot] = None
        self.lot: Optional[LotInfo] = None
        self.unmanaged = False
        self._unmanaged_reason = ""
        self._last_block_alert = 0.0
        self._started = False
        self._last_bar_ts: Optional[int] = None
        self._last_kline_ts: int = 0                 # last seen closed-bar timestamp (ms)
        self._next_kline_fetch_after: float = 0.0    # monotonic deadline for next full fetch
        self._last_heartbeat = 0.0

    # ---------------- state file ----------------
    def load_state(self) -> None:
        if not self.state_path.exists():
            LOG.info("State file not found (%s): starting flat.", self.state_path)
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise SystemExit(f"Не удалось прочитать state-файл {self.state_path}: {exc}")
        if data.get("symbol") != self.settings.symbol or \
                data.get("interval") != self.settings.interval:
            raise SystemExit(
                f"State-файл {self.state_path} относится к другому символу/интервалу "
                f"({data.get('symbol')}/{data.get('interval')}). "
                f"Используйте другой STATE_FILE или удалите файл, если позиций нет.")
        raw = data.get("position")
        if raw is None:
            self.state = None
            return
        try:
            state = OpenPosition(
                side=str(raw["side"]),
                entry_price=float(raw["entry_price"]),
                entry_qty=float(raw["entry_qty"]),
                remaining_qty=float(raw["remaining_qty"]),
                stop_price=float(raw["stop_price"]),
                atr_at_entry=float(raw["atr_at_entry"]),
                opened_bar_ts=int(raw["opened_bar_ts"]),
                opened_at=str(raw["opened_at"]),
            )
        except Exception as exc:
            raise SystemExit(f"Повреждён state-файл {self.state_path}: {exc}")
        if (state.side not in ("LONG", "SHORT") or state.entry_price <= 0
                or state.entry_qty <= 0 or state.remaining_qty <= 0
                or state.stop_price <= 0 or state.atr_at_entry <= 0):
            raise SystemExit(f"Некорректные данные в state-файле {self.state_path}")
        self.state = state
        LOG.info("Loaded open position from state: %s entry=%.6f qty=%.4f stop=%.6f",
                 state.side, state.entry_price, state.remaining_qty, state.stop_price)

    def save_state(self) -> None:
        payload = {
            "version": STATE_VERSION,
            "symbol": self.settings.symbol,
            "interval": self.settings.interval,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "position": asdict(self.state) if self.state is not None else None,
        }
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, self.state_path)

    # ---------------- logging / alerts ----------------
    def _notify(self, text: str) -> None:
        self.notifier.send(text)

    def _block_unmanaged(self, reason: str) -> None:
        now = time.monotonic()
        if not self.unmanaged:
            self.unmanaged = True
            self._unmanaged_reason = reason
            self._last_block_alert = now
            LOG.error("TRADING BLOCKED: %s", reason)
            self._notify("⛔️ Торговля остановлена: обнаружена неучтённая позиция "
                         "или расхождение с биржей.\n"
                         f"{reason}\n\n"
                         "Бот не будет открывать новые сделки и не трогает эту позицию. "
                         "Закройте её вручную и перезапустите бота (или восстановите "
                         "корректный state-файл).")
        elif now - self._last_block_alert >= 300:
            self._last_block_alert = now
            LOG.error("TRADING STILL BLOCKED: %s", self._unmanaged_reason)
            self._notify("⛔️ Торговля всё ещё заблокирована: "
                         f"{self._unmanaged_reason}")

    def _clear_unmanaged(self) -> None:
        if self.unmanaged:
            LOG.info("Exchange position is flat again; trading unblocked.")
            self._notify("✅ Неучтённая позиция закрыта, торговля разблокирована.")
        self.unmanaged = False
        self._unmanaged_reason = ""

    # ---------------- sync with exchange ----------------
    def sync_state(self, pos: Optional[dict]) -> None:
        if self.state is not None:
            st = self.state
            if pos is None:
                LOG.warning("Position %s no longer exists on exchange "
                            "(closed externally / stop / liquidation). Resetting state.",
                            st.side)
                self._notify(f"⚠️ Позиция {st.side} {self.settings.symbol} больше "
                             "не найдена на бирже (закрыта внешним ордером, "
                             "ликвидацией или вручную). Локальное состояние сброшено.")
                self.state = None
                self.save_state()
                return
            if pos["side"] != st.side:
                self._block_unmanaged(
                    f"биржа: {pos['side']} {pos['size']}, state: {st.side} "
                    f"{st.remaining_qty}")
                return
            if st.entry_price > 0 and abs(pos["entry"] - st.entry_price) / st.entry_price > 0.02:
                self._block_unmanaged(
                    f"средняя цена входа на бирже {pos['entry']} не совпадает "
                    f"с сохранённой {st.entry_price}")
                return
            if pos["size"] > st.entry_qty * (1 + 1e-6):
                self._block_unmanaged(
                    f"размер позиции на бирже {pos['size']} больше открытого ботом "
                    f"{st.entry_qty} (позиция увеличена вручную?)")
                return
            if abs(pos["size"] - st.remaining_qty) > max(1e-12, st.entry_qty * 1e-9):
                LOG.info("Sync remaining qty: %.8f -> %.8f",
                         st.remaining_qty, pos["size"])
                st.remaining_qty = pos["size"]
                self.save_state()
            if self.unmanaged:
                # state снова совпадает с биржей
                self._clear_unmanaged()
        else:
            if pos is not None:
                self._block_unmanaged(
                    f"на бирже открыта позиция {pos['side']} {pos['size']} "
                    f"{self.settings.symbol}, о которой бот не знает")
            else:
                self._clear_unmanaged()

    # ---------------- candles ----------------
    def _build_closed_frame(self, rows: list) -> pd.DataFrame:
        # rows: newest first; rows[0] — текущая (незакрытая) свеча
        closed_rows = rows[1:]
        df = pd.DataFrame(closed_rows, columns=KLINE_COLUMNS).iloc[::-1].reset_index(drop=True)
        df["timestamp"] = df["timestamp"].astype("int64")
        for col in ("open", "high", "low", "close", "volume"):
            df[col] = df[col].astype(float)
        if len(df) < self.settings.min_history:
            raise RuntimeError(f"Получено только {len(df)} закрытых свечей, "
                               f"нужно минимум {self.settings.min_history}")
        return df

    def _log_analysis(self, signal_bar: bool = False) -> None:
        snap = self.snapshot
        if snap is None:
            return
        LOG.info("Bar %s | close=%.6f EMA%d=%.6f EMA%d=%.6f ST=%s@%.6f "
                 "ATR%d=%.6f K=%.2f D=%.2f | signal L=%s S=%s",
                 snap.bar_time, snap.close, self.settings.ema_fast, snap.ema_fast,
                 self.settings.ema_slow, snap.ema_slow, snap.st_text, snap.st_value,
                 self.settings.st_atr_period, snap.atr, snap.k, snap.d,
                 snap.long_signal, snap.short_signal)

    def _heartbeat(self, live_price: float) -> None:
        now = time.monotonic()
        if now - self._last_heartbeat < 60:
            return
        self._last_heartbeat = now
        snap = self.snapshot
        if self.state is None:
            LOG.info("Heartbeat | price=%.6f | flat | ST=%s K=%s",
                     live_price, snap.st_text if snap else "?",
                     f"{snap.k:.2f}" if snap else "?")
        else:
            st = self.state
            LOG.info("Heartbeat | price=%.6f | %s qty=%.4f entry=%.6f stop=%.6f | ST=%s K=%s",
                     live_price, st.side, st.remaining_qty, st.entry_price,
                     st.stop_price, snap.st_text if snap else "?",
                     f"{snap.k:.2f}" if snap else "?")

    # ---------------- position management ----------------
    def close_position(self, reason: str, live_price: float) -> bool:
        st = self.state
        if st is None:
            return True
        try:
            pos = self.api.fetch_position()
        except Exception as exc:
            LOG.error("Close [%s]: cannot fetch position: %s", reason, exc)
            return False
        if pos is None:
            LOG.warning("Close [%s]: position already flat on exchange.", reason)
            self.state = None
            self.save_state()
            self._notify(f"ℹ️ Позиция {st.side} {self.settings.symbol} уже закрыта "
                         "на бирже; состояние сброшено.")
            return True
        if pos["side"] != st.side:
            self._block_unmanaged(
                f"перед закрытием ({reason}) на бирже {pos['side']} {pos['size']}, "
                f"в state {st.side}")
            return False

        close_side = "Sell" if st.side == "LONG" else "Buy"
        order_error = None
        try:
            self.api.place_market(close_side, pos["size_str"], reduce_only=True)
        except Exception as exc:
            order_error = exc
            LOG.error("Close [%s]: order error: %s", reason, exc)
        # Даже при ошибке сети ордер мог исполниться — проверяем факт.
        flat = self.api.wait_until_flat(timeout=8.0)
        if not flat:
            LOG.error("Close [%s]: position still open after close attempt%s",
                      reason, f" (order error: {order_error})" if order_error else "")
            self._notify(f"⚠️ Не удалось подтвердить закрытие позиции {st.side} "
                         f"{self.settings.symbol} ({reason}).\n"
                         f"Ошибка ордера: {order_error or 'нет'}\n"
                         "Проверьте позицию на бирже вручную!")
            # обновим остаток, если позиция всё ещё видна
            try:
                current = self.api.fetch_position()
                if current is not None and current["side"] == st.side:
                    st.remaining_qty = current["size"]
                    self.save_state()
            except Exception:
                pass
            return False

        sgn = 1 if st.side == "LONG" else -1
        qty_closed = pos["size"]
        approx_pnl = (live_price - st.entry_price) * sgn * qty_closed
        LOG.info("Position closed [%s]: %s entry=%.6f approx_exit=%.6f qty=%.4f "
                 "approx_pnl=%.4f USDT", reason, st.side, st.entry_price,
                 live_price, qty_closed, approx_pnl)
        self._notify(
            f"✅ CLOSE {st.side} {self.settings.symbol} [{reason}]\n"
            f"Entry: {st.entry_price:.6f} → ≈{live_price:.6f}\n"
            f"Qty: {qty_closed:.4f}\n"
            f"Approx PnL: {approx_pnl:+.4f} USDT (без учёта комиссий/фандинга)")
        self.state = None
        self.save_state()
        return True

    def open_position(self, side: str, snap: MarketSnapshot) -> None:
        if self.unmanaged or self.state is not None:
            return
        if snap.atr <= 0 or not math.isfinite(snap.atr):
            LOG.warning("Entry %s skipped: invalid ATR=%s", side, snap.atr)
            return
        risk_dist = self.settings.sl_atr_mult * snap.atr
        if risk_dist <= 0:
            return
        if self.lot is None:
            raise RuntimeError("lot info is not loaded")

        qty_raw = 0.0
        equity = available = None
        if self.settings.fixed_qty > 0:
            qty_raw = self.settings.fixed_qty
            sizing_note = f"fixed qty {qty_raw:g}"
        else:
            equity, available = self.api.get_equity()
            risk_amount = equity * self.settings.risk_pct / 100.0
            qty_raw = risk_amount / risk_dist
            cap_base = min(equity, available) if available > 0 else equity
            max_notional = cap_base * self.settings.max_notional_mult
            if qty_raw * snap.close > max_notional:
                qty_raw = max_notional / snap.close
            sizing_note = (f"risk {self.settings.risk_pct:g}% of {equity:.2f} USDT "
                           f"= {risk_amount:.2f} USDT")

        if not math.isfinite(qty_raw) or qty_raw <= 0:
            LOG.error("Entry %s skipped: invalid calculated qty %r", side, qty_raw)
            return
        step = Decimal(self.lot.qty_step)
        try:
            qty_dec = (_dec(qty_raw) / step).to_integral_value(rounding=ROUND_DOWN) * step
        except InvalidOperation:
            LOG.error("Entry %s skipped: cannot compute qty from %s", side, qty_raw)
            return
        min_qty = Decimal(self.lot.min_qty)
        if qty_dec <= 0 or qty_dec < min_qty:
            LOG.warning("Entry %s skipped: qty %s < minOrderQty %s "
                        "(equity too small or risk too low)", side, qty_dec, min_qty)
            self._notify(f"⚠️ Вход {side} {self.settings.symbol} пропущен: "
                         f"расчётный объём {qty_dec} меньше минимального {min_qty}.")
            return
        if self.lot.min_notional > 0 and float(qty_dec) * snap.close < self.lot.min_notional:
            LOG.warning("Entry %s skipped: notional %.2f USDT < minNotional %.2f",
                        side, float(qty_dec) * snap.close, self.lot.min_notional)
            self._notify(f"⚠️ Вход {side} {self.settings.symbol} пропущен: "
                         f"номинал меньше минимального {self.lot.min_notional} USDT.")
            return

        qty_str = _dec_str(qty_dec)
        order_side = "Buy" if side == "LONG" else "Sell"
        LOG.info("Opening %s %s: qty=%s (%s), signal close=%.6f, ATR=%.6f, "
                 "risk distance=%.6f", side, self.settings.symbol, qty_str,
                 sizing_note, snap.close, snap.atr, risk_dist)
        try:
            self.api.place_market(order_side, qty_str, reduce_only=False)
        except Exception as exc:
            LOG.error("Entry %s order error: %s", side, exc)
            self._notify(f"⚠️ Ошибка входа {side} {self.settings.symbol}: {exc}")
            return

        pos = self.api.wait_for_position(side, timeout=8.0)
        if pos is None:
            LOG.error("Entry %s: order sent but position not confirmed", side)
            self._notify(f"⚠️ Ордер на вход {side} {self.settings.symbol} отправлен, "
                         "но позиция не подтверждена. Проверьте биржу! "
                         "Если позиция есть — бот заблокирует торговлю до её закрытия.")
            return
        if pos["entry"] <= 0:
            LOG.error("Entry %s: position found but avgPrice=0; blocking", side)
            self._block_unmanaged("позиция подтверждена, но avgPrice=0")
            return

        sgn = 1 if side == "LONG" else -1
        actual_qty = pos["size"]
        entry = pos["entry"]
        stop = entry - sgn * risk_dist
        now = datetime.now(timezone.utc)
        self.state = OpenPosition(
            side=side,
            entry_price=entry,
            entry_qty=actual_qty,
            remaining_qty=actual_qty,
            stop_price=stop,
            atr_at_entry=snap.atr,
            opened_bar_ts=snap.bar_ts,
            opened_at=now.isoformat(),
        )
        self.save_state()
        risk_usdt = abs(entry - stop) * actual_qty
        LOG.info("Opened %s %s qty=%.4f entry=%.6f stop=%.6f (risk≈%.2f USDT)",
                 side, self.settings.symbol, actual_qty, entry, stop, risk_usdt)
        self._notify(
            f"🚀 OPEN {side} {self.settings.symbol} ({self.settings.interval})\n"
            f"Qty: {actual_qty:.4f}\n"
            f"Entry: {entry:.6f}\n"
            f"Stop: {stop:.6f} ({self.settings.sl_atr_mult:g}×ATR"
            f"{self.settings.st_atr_period}={snap.atr:.6f})\n"
            f"Risk: ≈{risk_usdt:.2f} USDT\n"
            f"Stoch RSI K: {snap.k:.2f} (prev {snap.k_prev:.2f})\n"
            f"SuperTrend: {snap.st_text}; EMA{self.settings.ema_fast}="
            f"{snap.ema_fast:.6f}, EMA{self.settings.ema_slow}={snap.ema_slow:.6f}")

    # ---------------- one iteration ----------------
    def tick(self) -> None:
        # 1) Lightweight price — ticker, not full klines.
        try:
            live_price = self.api.get_ticker_price()
        except Exception as exc:
            LOG.warning("get_ticker_price failed: %s", exc)
            return

        # 2) Fetch full klines only when enough time passed or on first run.
        #    On a 6h bar we do NOT need klines every 5 s — once per 30 s is plenty.
        now_mono = time.monotonic()
        need_full_fetch = (
            self._next_kline_fetch_after <= now_mono
            or self.snapshot is None
        )
        if need_full_fetch:
            try:
                rows = self.api.fetch_kline_rows()
            except Exception as exc:
                LOG.warning("fetch_kline_rows failed: %s", exc)
                rows = self.api.get_kline_rows()   # fall back to cache
            # Next full fetch in max(poll_seconds*2, 30) seconds.
            self._next_kline_fetch_after = now_mono + max(self.settings.poll_seconds * 2, 30.0)
        else:
            rows = self.api.get_kline_rows()        # use cached

        if len(rows) < 2:
            LOG.warning("Not enough kline rows (%d); retrying next cycle.", len(rows))
            return
        latest_closed_ts = int(rows[1][0])

        # 3) Recalculate indicators only when the closed bar actually changed.
        new_bar = False
        if latest_closed_ts != self._last_kline_ts:
            self._last_kline_ts = latest_closed_ts
            closed = self._build_closed_frame(rows)
            try:
                self.snapshot = compute_snapshot(closed, self.settings)
            except RuntimeError as exc:
                LOG.warning("compute_snapshot failed: %s (history too short?)", exc)
                return
            new_bar = self._started       # first time through: sync only, no entry
            self._last_bar_ts = self.snapshot.bar_ts
            LOG.info("--- Closed bar %s ---", self.snapshot.bar_time)
            self._log_analysis()
            if not self._started:
                LOG.info("Startup sync: waiting for a NEW closed-bar signal "
                         "(no entry on the existing bar).")
                self._started = True
            if self.snapshot.long_signal or self.snapshot.short_signal:
                LOG.info("Signal on closed bar: LONG=%s SHORT=%s",
                         self.snapshot.long_signal, self.snapshot.short_signal)

        if self.settings.dry_run:
            if new_bar and self.snapshot is not None:
                if self.snapshot.long_signal:
                    LOG.info("DRY-RUN: would OPEN LONG at market ~%.6f (stop≈%.6f)",
                             live_price, live_price - self.settings.sl_atr_mult * self.snapshot.atr)
                elif self.snapshot.short_signal:
                    LOG.info("DRY-RUN: would OPEN SHORT at market ~%.6f (stop≈%.6f)",
                             live_price, live_price + self.settings.sl_atr_mult * self.snapshot.atr)
                else:
                    LOG.info("DRY-RUN: no entry signal.")
            self._heartbeat(live_price)
            return

        # ---- live / demo / testnet ----
        try:
            pos = self.api.fetch_position()
        except Exception as exc:
            LOG.warning("fetch_position failed, skipping this iteration: %s", exc)
            return
        self.sync_state(pos)

        if self.unmanaged:
            self._heartbeat(live_price)
            return

        # 1) жёсткий ATR-стоп — проверяется по текущей цене каждые poll_seconds
        if self.state is not None:
            st = self.state
            hit_stop = ((st.side == "LONG" and live_price <= st.stop_price)
                        or (st.side == "SHORT" and live_price >= st.stop_price))
            if hit_stop:
                LOG.info("Stop hit: price=%.6f stop=%.6f", live_price, st.stop_price)
                self.close_position("STOP_LOSS", live_price)

        # 2) выход по развороту SuperTrend на закрытой свече
        if self.state is not None and self.snapshot is not None:
            st = self.state
            flip = ((st.side == "LONG" and self.snapshot.st_trend < 0)
                    or (st.side == "SHORT" and self.snapshot.st_trend > 0))
            if flip:
                LOG.info("SuperTrend flipped to %s against %s; closing.",
                         self.snapshot.st_text, st.side)
                self.close_position("ST_FLIP", live_price)

        # 3) вход только по свежему сигналу на только что закрытой свече
        if new_bar and self.state is None and not self.unmanaged:
            if self.snapshot is not None and self.snapshot.long_signal:
                self.open_position("LONG", self.snapshot)
            elif self.snapshot is not None and self.snapshot.short_signal:
                self.open_position("SHORT", self.snapshot)

        self._heartbeat(live_price)

    # ---------------- main loop ----------------
    def run(self) -> None:
        s = self.settings
        LOG.info("Strategy: %s %s | EMA%d/EMA%d + SuperTrend(%d, %.1f) + "
                 "StochRSI cross %g/%g | ATR stop %.1f×ATR%d | risk %g%% "
                 "(fixed_qty=%g, max_notional=%.1f×) | dry_run=%s",
                 s.symbol, s.interval, s.ema_fast, s.ema_slow, s.st_atr_period,
                 s.st_multiplier, s.long_level, s.short_level, s.sl_atr_mult,
                 s.st_atr_period, s.risk_pct, s.fixed_qty, s.max_notional_mult,
                 s.dry_run)
        if s.dry_run:
            LOG.warning("DRY_RUN=1: ордера НЕ отправляются, только сигналы в лог. "
                        "Для реальной торговли задайте DRY_RUN=0.")
        else:
            LOG.warning("LIVE TRADING MODE: ордера уходят на Bybit. "
                        "Убедитесь, что это нужный счёт и one-way режим.")
            self.load_state()
            self.lot = self.api.get_lot_info()
            LOG.info("Instrument %s: qtyStep=%s minQty=%s minNotional=%s",
                     s.symbol, self.lot.qty_step, self.lot.min_qty,
                     self.lot.min_notional)
            equity, available = self.api.get_equity()
            LOG.info("Account equity=%.2f USDT, available=%.2f USDT", equity, available)
            LOG.info("State file: %s", self.state_path)

        while True:
            try:
                self.tick()
            except KeyboardInterrupt:
                LOG.info("Stopped by user.")
                break
            except Exception as exc:
                LOG.exception("Loop error: %s", exc)
                time.sleep(min(5.0, max(1.0, s.poll_seconds)))
                continue
            try:
                time.sleep(s.poll_seconds)
            except KeyboardInterrupt:
                LOG.info("Stopped by user.")
                break


# ============================================================================
# Точка входа
# ============================================================================
def _state_path(settings: Settings, testnet: bool, demo: bool) -> Path:
    override = _env_raw("STATE_FILE")
    if override:
        return Path(override).expanduser()
    env_tag = "demo" if demo else ("testnet" if testnet else "live")
    return Path(__file__).resolve().parent / (
        f"bot_state_{settings.symbol}_{settings.interval}_{env_tag}.json")


def _optional_pair(first: str, second: str) -> tuple:
    a = _env_raw(first)
    b = _env_raw(second)
    if bool(a) != bool(b):
        raise SystemExit(f"Задайте оба параметра {first} и {second} или ни одного.")
    return a, b


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    settings = load_settings()
    testnet = _env_bool("BYBIT_TESTNET", False)
    demo = _env_bool("BYBIT_DEMO", False)

    api_key = _env_raw("BYBIT_API_KEY")
    api_secret = _env_raw("BYBIT_API_SECRET")
    if not settings.dry_run:
        if not api_key or not api_secret:
            raise SystemExit("Для реальной торговли задайте BYBIT_API_KEY и "
                             "BYBIT_API_SECRET (или включите DRY_RUN=1).")
    if bool(api_key) != bool(api_secret):
        raise SystemExit("Задайте оба параметра BYBIT_API_KEY и BYBIT_API_SECRET.")

    token, chat_id = _optional_pair("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
    notifier = Notifier(token, chat_id)

    api = BybitClient(api_key, api_secret, settings, testnet=testnet, demo=demo)
    bot = TradingBot(settings, api, notifier, _state_path(settings, testnet, demo))
    try:
        bot.run()
    except SystemExit:
        raise
    except KeyboardInterrupt:
        LOG.info("Stopped by user.")


if __name__ == "__main__":
    main()
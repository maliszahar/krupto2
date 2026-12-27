"""«Книжкові» правила напряму (LAB-001): патерни свічок, рівні, обсяг, великі гравці.

Кожне правило — причинна функція над колонками OHLCV: сигнал на барі i
бачить лише бари 0..i (префіксна стабільність зафіксована тестами).
Сигнали: +1 угору, -1 униз, None — правилу немає що сказати на цьому
барі. Це не «мудрість книг» як обіцянка: кожне правило далі чесно
міряється в лабораторії (lab.py) на виконання з комісією, поряд із
ML-моделями, на однаковому віртуальному бюджеті.
"""
from __future__ import annotations

import math


def _series(columns: dict, name: str) -> list[float]:
    values: list[float] = []
    for i, value in enumerate(columns.get(name) or []):
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"Колонка {name}: нечислове значення у рядку {i}.")
        if not math.isfinite(number):
            raise ValueError(f"Колонка {name}: нескінченне значення у рядку {i}.")
        values.append(number)
    return values


def _ohlcv(columns: dict):
    opens = _series(columns, "open")
    highs = _series(columns, "high")
    lows = _series(columns, "low")
    closes = _series(columns, "close")
    volumes = _series(columns, "volume")
    n = len(closes)
    if not (len(opens) == len(highs) == len(lows) == len(volumes) == n):
        raise ValueError("Колонки OHLCV різної довжини — правила не рахуються.")
    return opens, highs, lows, closes, volumes


def _prior_volume_z(volumes: list[float], window: int) -> list[float | None]:
    """z обʼєму бара i відносно попередніх `window` барів (без самого i)."""
    n = len(volumes)
    out: list[float | None] = [None] * n
    prefix = [0.0]
    prefix2 = [0.0]
    for value in volumes:
        prefix.append(prefix[-1] + value)
        prefix2.append(prefix2[-1] + value * value)
    for i in range(window, n):
        lo = i - window
        total = prefix[i] - prefix[lo]
        total2 = prefix2[i] - prefix2[lo]
        mean = total / window
        var = total2 / window - mean * mean
        if var <= 0:
            continue
        out[i] = (volumes[i] - mean) / math.sqrt(var)
    return out


def candle_pattern_signals(columns: dict) -> list[int | None]:
    """Поглинання, молот і падаюча зірка на барі i (за баром i-1 теж)."""
    opens, highs, lows, closes, _volumes = _ohlcv(columns)
    n = len(closes)
    out: list[int | None] = [None] * n
    for i in range(1, n):
        body = closes[i] - opens[i]
        prev_body = closes[i - 1] - opens[i - 1]
        # Поглинання: тіло поточного бару накриває тіло попереднього.
        if prev_body < 0 < body and closes[i] >= opens[i - 1] and opens[i] <= closes[i - 1]:
            out[i] = 1
            continue
        if prev_body > 0 > body and closes[i] <= opens[i - 1] and opens[i] >= closes[i - 1]:
            out[i] = -1
            continue
        if body == 0:
            continue
        up_wick = highs[i] - max(opens[i], closes[i])
        dn_wick = min(opens[i], closes[i]) - lows[i]
        if dn_wick >= 2 * abs(body) and up_wick <= abs(body):
            out[i] = 1  # молот: довга нижня тінь — відштовхування віднизу
        elif up_wick >= 2 * abs(body) and dn_wick <= abs(body):
            out[i] = -1  # падаюча зірка: довга верхня тінь — відмова відгори
    return out


def support_resistance_signals(columns: dict, window: int = 50) -> list[int | None]:
    """Відскок від підтримки / відмова від опору за попередніми барами.

    Рівні — min low / max high попередніх `window` барів (поточного бар
    в рівні не входить: рівень відомий до його закриття, без підглядання).
    Торкання зони рівня підтверджується закриттям у бік відскоку.
    """
    opens, highs, lows, closes, _volumes = _ohlcv(columns)
    n = len(closes)
    out: list[int | None] = [None] * n
    ranges = [highs[i] - lows[i] for i in range(n)]
    prefix = [0.0]
    for value in ranges:
        prefix.append(prefix[-1] + value)
    for i in range(window, n):
        support = min(lows[i - window:i])
        resistance = max(highs[i - window:i])
        if resistance <= support:
            continue
        atr = (prefix[i] - prefix[i - 14]) / 14 if i >= 14 else ranges[i]
        if atr <= 0:
            continue
        tol = 0.25 * atr
        if lows[i] <= support + tol and closes[i] > support and closes[i] > opens[i]:
            out[i] = 1
        elif highs[i] >= resistance - tol and closes[i] < resistance and closes[i] < opens[i]:
            out[i] = -1
    return out


def volume_breakout_signals(columns: dict, window: int = 20,
                            z_min: float = 1.0) -> list[int | None]:
    """Пробій попередніх max/min лише з підтвердженням обсягом (z ≥ z_min)."""
    _opens, highs, lows, closes, volumes = _ohlcv(columns)
    n = len(closes)
    out: list[int | None] = [None] * n
    z_scores = _prior_volume_z(volumes, window)
    for i in range(window, n):
        z_value = z_scores[i]
        if z_value is None or z_value < z_min:
            continue
        if closes[i] > max(highs[i - window:i]):
            out[i] = 1
        elif closes[i] < min(lows[i - window:i]):
            out[i] = -1
    return out


def whale_flow_signals(columns: dict, window: int = 20, lookback: int = 5,
                       z_min: float = 1.5) -> list[int | None]:
    """Проксі поведінки великих гравців за аномально великими обсягами.

    Бари з z обʼєму ≥ z_min за останні `lookback` барів: сумарний
    знакований обʼєм (напрям тіла свічки × обсяг) задає напрям. Це
    проксі за свічковими даними, а не книга ордерів — чесно названо
    «великі гравці (проксі)» в інтерфейсі.
    """
    opens, _highs, _lows, closes, volumes = _ohlcv(columns)
    n = len(closes)
    out: list[int | None] = [None] * n
    z_scores = _prior_volume_z(volumes, window)
    for i in range(n):
        flow = 0.0
        seen_big = False
        for j in range(max(0, i - lookback + 1), i + 1):
            z_value = z_scores[j]
            if z_value is None or z_value < z_min:
                continue
            seen_big = True
            if closes[j] > opens[j]:
                flow += volumes[j]
            elif closes[j] < opens[j]:
                flow -= volumes[j]
        if not seen_big or flow == 0:
            continue
        out[i] = 1 if flow > 0 else -1
    return out


def book_signals(columns: dict) -> dict[str, list[int | None]]:
    """Усі чотири книжкові правила одним викликом (LAB-001)."""
    return {
        "sr_bounce": support_resistance_signals(columns),
        "candle_pattern": candle_pattern_signals(columns),
        "volume_breakout": volume_breakout_signals(columns),
        "whale_flow": whale_flow_signals(columns),
    }

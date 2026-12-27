"""LAB-001 (0.2.64): causal book-rule signals (patterns, S/R, volume, whale proxy).

Every rule is pinned on (a) synthetic textbook shapes and (b) prefix
causality: truncating the series must not change earlier signals.
"""
import math

from backend.app.book_rules import (
    book_signals, candle_pattern_signals, support_resistance_signals,
    volume_breakout_signals, whale_flow_signals,
)


def _columns(opens, highs, lows, closes, volumes=None):
    n = len(closes)
    return {
        "open": list(opens), "high": list(highs), "low": list(lows),
        "close": list(closes), "volume": list(volumes or [10.0] * n),
    }


def _truncate(columns, count):
    return {name: values[:count] for name, values in columns.items()}


def test_engulfing_patterns():
    columns = _columns(
        opens=[100.0, 98.8, 100.4],
        highs=[100.5, 100.6, 100.8],
        lows=[98.5, 98.6, 98.2],
        closes=[99.0, 100.2, 98.6],
    )
    signals = candle_pattern_signals(columns)
    assert signals[0] is None
    assert signals[1] == 1   # bullish engulfing
    assert signals[2] == -1  # bearish engulfing


def test_hammer_and_shooting_star():
    hammer = _columns(
        opens=[100.0, 100.0], highs=[100.2, 100.8],
        lows=[99.8, 98.0], closes=[100.1, 100.5],
    )
    assert candle_pattern_signals(hammer)[1] == 1
    star = _columns(
        opens=[100.0, 100.0], highs=[100.2, 102.5],
        lows=[99.8, 99.2], closes=[100.1, 99.5],
    )
    assert candle_pattern_signals(star)[1] == -1


def test_support_bounce_after_window():
    opens, highs, lows, closes = [], [], [], []
    for i in range(55):
        close = 101.0 + (i % 2) * 0.5
        opens.append(101.0)
        closes.append(close)
        highs.append(close + 0.3)
        lows.append(100.0)
    # бар 55: торкнувся підтримки 100 і закрився вгору — відскок
    opens.append(100.6)
    closes.append(101.2)
    highs.append(101.4)
    lows.append(100.05)
    signals = support_resistance_signals(_columns(opens, highs, lows, closes))
    assert signals[10] is None  # вікно ще не набралося
    assert signals[55] == 1


def _breakout_columns(breakout_volume):
    opens, highs, lows, closes, volumes = [], [], [], [], []
    for i in range(30):
        close = 100.0 + i * 0.04
        opens.append(close - 0.02)
        closes.append(close)
        highs.append(close + 0.1)
        lows.append(close - 0.1)
        volumes.append(10.0 if i % 2 == 0 else 20.0)
    opens.append(101.5)
    closes.append(103.0)
    highs.append(103.2)
    lows.append(101.4)
    volumes.append(breakout_volume)
    return _columns(opens, highs, lows, closes, volumes)


def test_volume_breakout_needs_volume_confirmation():
    loud = volume_breakout_signals(_breakout_columns(200.0))
    assert loud[30] == 1
    quiet = volume_breakout_signals(_breakout_columns(15.0))
    assert quiet[30] is None  # той самий пробій без обсягу — правила немає


def test_whale_flow_follows_big_volume_direction():
    columns = _breakout_columns(200.0)
    # два великі бичачі бари перед хвостом
    columns["open"][28] = 100.9
    columns["close"][28] = 101.3
    columns["volume"][28] = 300.0
    columns["open"][29] = 101.3
    columns["close"][29] = 101.8
    columns["volume"][29] = 300.0
    signals = whale_flow_signals(columns)
    assert signals[30] == 1
    calm = whale_flow_signals(_breakout_columns(15.0))
    assert all(value is None for value in calm[:31])


def _trending_columns(n=200):
    opens, highs, lows, closes, volumes = [], [], [], [], []
    price = 100.0
    for i in range(n):
        wave = 0.4 * math.sin(i / 15.0)
        open_ = price
        close = open_ + 0.05 + wave - 0.4 * math.sin((i - 1) / 15.0)
        opens.append(open_)
        closes.append(close)
        highs.append(max(open_, close) * 1.001)
        lows.append(min(open_, close) * 0.999)
        volumes.append(100.0 + (400.0 if i % 29 == 0 else (i % 7) * 5.0))
        price = close
    return _columns(opens, highs, lows, closes, volumes)


def test_book_rules_are_prefix_causal():
    columns = _trending_columns()
    cut = 120
    truncated = _truncate(columns, cut)
    for name, full in book_signals(columns).items():
        prefix = book_signals(truncated)[name]
        assert full[:cut] == prefix, name

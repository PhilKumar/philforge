"""30-Nov-2026: the feed was dead 09:15-10:30, and the live frame kept that hole.

The broker's bars for the hole were already in the remembered context, but
merge_indicator_context returned any multi-day frame untouched, so EMA_20_5m
read 132 points low.
"""

import numpy as np
import pandas as pd

from engine.indicators import compute_dynamic_indicators, merge_indicator_context


def _bars(days=("2026-11-26", "2026-11-27", "2026-11-30")):
    idx = pd.DatetimeIndex([])
    for d in days:
        idx = idx.append(pd.date_range(f"{d} 09:15", periods=375, freq="1min"))
    close = 25600 + 0.5 * np.arange(len(idx))
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 0}, index=idx)


def _split():
    full = _bars()[lambda d: d.index <= "2026-11-30 10:43"]
    hole = (full.index >= "2026-11-30 09:15") & (full.index < "2026-11-30 10:31")
    return full, full[~hole]


def _ema(df):
    out = compute_dynamic_indicators(
        df,
        ["EMA_20_5m"],
        default_timeframe_minutes=5,
        source_timeframe_minutes=1,
        execution_timeframe_minutes=5,
    )
    return float(out.at[pd.Timestamp("2026-11-30 10:35"), "EMA_20_5m"])


def test_a_hole_in_a_multi_day_frame_is_filled_from_the_context():
    full, frame = _split()
    assert abs(_ema(frame) - _ema(full)) > 20  # the hole really does matter
    merged = merge_indicator_context(frame, full, max_rows=1500)
    assert list(merged.index) == list(full.index)
    assert abs(_ema(merged) - _ema(full)) < 0.01


def test_the_feeds_own_bars_win_and_nothing_is_added_outside_the_frame():
    full, frame = _split()
    context = full.copy()
    context["close"] = context["close"] + 500
    later = full.tail(1).copy()
    later.index = [pd.Timestamp("2026-11-30 10:44")]
    after_hours = full.tail(1).copy()
    after_hours.index = [pd.Timestamp("2026-11-27 18:00")]
    context = pd.concat([context, later, after_hours])
    merged = merge_indicator_context(frame, context, max_rows=1500)
    pd.testing.assert_series_equal(merged.loc[frame.index, "close"], frame["close"])
    assert merged.index.max() == frame.index.max()
    assert pd.Timestamp("2026-11-27 18:00") not in merged.index


def test_a_whole_frame_is_returned_unchanged():
    full, _ = _split()
    pd.testing.assert_frame_equal(merge_indicator_context(full, full), full, check_freq=False)

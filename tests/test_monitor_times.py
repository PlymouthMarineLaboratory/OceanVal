"""The times of the simulation monitor's rows (oceanval.monitor_times), on
made-up rows: no model output is read."""

import pandas as pd

from oceanval import monitor_times


def series(years):
    """A monthly series of years years, from 2000."""
    rows = []
    for number in range(12 * years):
        year, month = 2000 + number // 12, number % 12 + 1
        rows.append({
            "file": f"{year}/{month:02d}/sim_1m_{year}{month:02d}_grid_T.nc",
            "step": 0,
            "time": f"{year:04d}-{month:02d}-16T00:00:00",
            "mean": 10.0, "min": 0.0, "max": 20.0, "cells": 1000, "nonfinite": 0,
        })
    return pd.DataFrame(rows)


def test_a_date_no_real_calendar_has():
    assert monitor_times.parts_of("2000-02-30T12:00:00") == (2000, 2, 30, 12)
    assert monitor_times.date_of("2000-02-30T12:00:00") == "30 February 2000"


def test_times_are_put_in_order_whatever_order_they_were_read_in():
    frame = series(2).sample(frac=1, random_state=3)

    ordered = monitor_times.with_times(frame)

    assert list(ordered["time"]) == sorted(frame["time"])
    assert list(ordered["when"]) == sorted(ordered["when"])


def test_a_time_in_two_files_is_kept_once():
    frame = series(1)
    again = frame.iloc[[3]].assign(file="zz_later_file.nc", mean=99.0)

    ordered = monitor_times.with_times(pd.concat([frame, again], ignore_index=True))

    assert len(ordered) == 12
    assert float(ordered.loc[ordered["time"] == frame["time"].iloc[3], "mean"].iloc[0]) == 99.0


def test_no_rows():
    ordered = monitor_times.with_times(series(0))

    assert len(ordered) == 0 and {"year", "month", "when"} <= set(ordered.columns)

"""Whether a variable of the simulation monitor looks to be running away
(oceanval.monitor_checks), on made-up series: no model output is read."""

import math

import numpy as np
import pandas as pd
import pytest

from oceanval import monitor_checks as checks


def series(years=6, start=2000, mean=None, low=None, high=None, cells=1000, nonfinite=None):
    """A monthly series of years years: a seasonal cycle of the surface mean
    (10 +/- 2), a minimum near 0 and a maximum near 20, unless given as
    functions of (the months since the start, the month of the year)."""
    rows = []
    for number in range(12 * years):
        year, month = start + number // 12, number % 12 + 1
        season = math.cos(2 * math.pi * (month - 1) / 12)
        rows.append({
            "file": f"{year}/{month:02d}/sim_1m_{year}{month:02d}_grid_T.nc",
            "step": 0,
            "time": f"{year:04d}-{month:02d}-16T00:00:00",
            "mean": 10 - 2 * season if mean is None else mean(number, month),
            "min": 0.5 + 0.4 * season if low is None else low(number, month),
            "max": 20 - 1.5 * season if high is None else high(number, month),
            "cells": cells(number) if callable(cells) else cells,
            "nonfinite": 0 if nonfinite is None else nonfinite(number),
        })
    return pd.DataFrame(rows)


def levels(found):
    return {finding["check"]: finding["level"] for finding in found["findings"]}


class TestASoundRun:
    def test_a_seasonal_cycle_is_ok(self):
        found = checks.assess(series(), "temperature", "degC", (-2.5, 40.0))

        assert found["status"] == checks.OK
        assert found["findings"] == []
        assert set(found["checks"].values()) == {checks.OK}
        assert (found["steps"], found["first"], found["latest"]) == (72, "2000-01-16T00:00:00", "2005-12-16T00:00:00")

    def test_years_that_differ_a_little_are_ok(self):
        rng = np.random.default_rng(1)
        noise = rng.normal(0, 0.3, 12 * 20)
        found = checks.assess(
            series(
                20,
                mean=lambda n, m: 10 - 2 * math.cos(2 * math.pi * (m - 1) / 12) + noise[n],
                high=lambda n, m: 20 + 3 * noise[n],
                low=lambda n, m: 0.5 + noise[n] / 2,
            )
        )

        assert found["status"] == checks.OK

    def test_a_mean_that_wandered_and_came_back_is_not_drifting(self):
        found = checks.assess(series(10, mean=lambda n, m: 10 + 6 * math.sin(math.pi * n / 119)))

        assert checks.DRIFT not in levels(found)

    def test_nothing_read_yet(self):
        found = checks.assess(pd.DataFrame(columns=["file", "step", "time", "mean", "min", "max", "cells", "nonfinite"]))

        assert found["status"] == checks.WAITING
        assert found["steps"] == 0 and found["latest"] is None


class TestTooLittleOutput:
    def test_the_extremes_need_two_years(self):
        found = checks.assess(series(1, high=lambda n, m: 20 + 100 * n))

        assert found["checks"][checks.EXTREMES] == checks.NEEDS_MORE
        assert found["status"] == checks.OK

    def test_the_drift_needs_three_complete_years(self):
        found = checks.assess(series(2, mean=lambda n, m: 10 + n))

        assert found["checks"][checks.DRIFT] == checks.NEEDS_MORE

    def test_a_year_with_months_missing_is_not_a_year(self):
        frame = series(3, mean=lambda n, m: 10 + n)
        frame = frame[~frame["time"].str.startswith("2001-06")]

        assert checks.assess(frame)["checks"][checks.DRIFT] == checks.NEEDS_MORE

    def test_a_variable_oceanval_does_not_know_has_no_limits(self):
        found = checks.assess(series(low=lambda n, m: -500.0))

        assert "none known" in found["checks"][checks.LIMITS_CHECK]


class TestCellsOfNoValueThroughout:
    def test_the_same_cells_at_every_time_step_are_not_running_away(self):
        # a missing value the files do not declare (eORCA1's sea surface height), or land written as NaN
        found = checks.assess(series(nonfinite=lambda n: 2918))

        assert found["status"] == checks.OK and not found["findings"]
        assert found["checks"][checks.NOT_FINITE] == "2,918 cells at every time step, taken as missing"


class TestWhatIsNoLongerSeen:
    def test_bad_values_in_the_first_file_only_are_worth_a_look(self):
        # eORCA1's first monthly file has 1e34 in 2,918 cells of its sea surface height, and no file after it
        found = checks.assess(series(nonfinite=lambda n: 2918 if n == 0 else 0))

        assert found["status"] == checks.WATCH
        finding = found["findings"][0]
        assert finding["check"] == checks.NOT_FINITE and finding["level"] == checks.WATCH
        assert finding["text"].endswith("in 1 of 72 time steps. Not since 16 January 2000.")

    def test_bad_values_within_the_last_year_are_running_away(self):
        found = checks.assess(series(nonfinite=lambda n: 5 if n == 61 else 0))

        assert found["status"] == checks.RUNNING_AWAY
        assert "Not since" not in found["findings"][0]["text"]

    def test_a_limit_passed_long_ago_is_worth_a_look(self):
        found = checks.assess(series(high=lambda n, m: 80.0 if n == 3 else 20.0), preset="temperature")

        limits = [finding for finding in found["findings"] if finding["check"] == checks.LIMITS_CHECK]
        assert [finding["level"] for finding in limits] == [checks.WATCH]
        assert "Not since 16 April 2000." in limits[0]["text"]


class TestRunningAway:
    def test_values_that_are_not_finite(self):
        found = checks.assess(series(nonfinite=lambda n: 7 if n >= 30 else 0))

        assert found["status"] == checks.RUNNING_AWAY
        finding = found["findings"][0]
        assert finding["check"] == checks.NOT_FINITE and finding["since"] == "2002-07-16"
        assert "7 cells" in finding["text"]

    def test_more_cells_not_finite_than_every_time_step_has(self):
        # 40 cells of land written as NaN throughout, then 3 more
        found = checks.assess(series(nonfinite=lambda n: 43 if n >= 30 else 40))

        assert found["status"] == checks.RUNNING_AWAY
        finding = found["findings"][0]
        assert finding["check"] == checks.NOT_FINITE and finding["since"] == "2002-07-16"
        assert "3 cells at most, besides the 40 at every time step" in finding["text"]

    def test_a_temperature_no_sea_has(self):
        found = checks.assess(series(high=lambda n, m: 20 if n < 40 else 75.0), "temperature", "degC")

        assert levels(found)[checks.LIMITS_CHECK] == checks.RUNNING_AWAY
        assert "16 May 2003" in found["findings"][0]["text"]

    def test_what_sound_runs_hold_is_within_the_limits(self):
        """A model with no sea ice gets well below freezing in its shallowest cells in winter
        (COMFORT AMM7: -7.8), and a shallow cell in summer well above the open sea (SE-NEMO: 41.2)."""
        cold = series(low=lambda n, m: -7.8 if m in (12, 1) else 0.5)
        warm = series(high=lambda n, m: 41.2 if m == 8 else 20.0)

        assert checks.assess(cold, "temperature", "degC")["status"] == checks.OK
        assert checks.assess(warm, "temperature", "degC")["status"] == checks.OK
        assert checks.LIMITS["temperature"] == (-15.0, 60.0)

    def test_oxygen_below_zero_is_not_looked_at(self):
        """ERSEM's oxygen is below zero where there is none (a debt): -14.6 of 1161 at the most in COMFORT AMM7."""
        anoxic = series(mean=lambda n, m: 280.0, low=lambda n, m: -14.6 if m == 8 else 0.0, high=lambda n, m: 1161.0)

        assert checks.assess(anoxic, "oxygen", "mmol O_2/m^3")["status"] == checks.OK
        assert checks.assess(anoxic, "o2sat", "%")["status"] == checks.OK
        # as much below zero would be looked at in a nutrient
        assert levels(checks.assess(anoxic, "nitrate", "mmol/m3"))[checks.LIMITS_CHECK] == checks.WATCH

    def test_a_temperature_in_kelvin_is_not_too_warm(self):
        kelvin = series(
            mean=lambda n, m: 283.0, low=lambda n, m: 271.5, high=lambda n, m: 300.0,
        )

        assert checks.assess(kelvin, "temperature", "K")["status"] == checks.OK
        assert levels(checks.assess(kelvin, "temperature", "degC"))[checks.LIMITS_CHECK] == checks.RUNNING_AWAY

    def test_a_concentration_well_below_zero(self):
        found = checks.assess(series(low=lambda n, m: 0.0 if n < 50 else -9.0), "nitrate", "mmol/m3")

        assert levels(found)[checks.LIMITS_CHECK] == checks.RUNNING_AWAY

    def test_a_small_undershoot_of_a_concentration_is_let_through(self):
        found = checks.assess(series(low=lambda n, m: -0.05), "nitrate", "mmol/m3")

        assert found["status"] == checks.OK

    def test_a_concentration_a_little_below_zero_is_watched(self):
        found = checks.assess(series(low=lambda n, m: -0.6), "nitrate", "mmol/m3")

        assert levels(found)[checks.LIMITS_CHECK] == checks.WATCH

    def test_sea_ice_concentration_as_a_fraction_and_as_a_percentage(self):
        fraction = series(mean=lambda n, m: 0.2, low=lambda n, m: 0.0, high=lambda n, m: 1.0)
        percent = series(mean=lambda n, m: 20.0, low=lambda n, m: 0.0, high=lambda n, m: 100.0)

        assert checks.assess(fraction, "siconc", "1")["status"] == checks.OK
        assert checks.assess(percent, "siconc", "%")["status"] == checks.OK
        assert checks.assess(percent, "siconc", "")["status"] == checks.OK
        too_much = series(mean=lambda n, m: 0.2, low=lambda n, m: 0.0, high=lambda n, m: 1.0 if n < 30 else 1.4)
        assert levels(checks.assess(too_much, "siconc", "1"))[checks.LIMITS_CHECK] == checks.RUNNING_AWAY

    def test_a_maximum_that_explodes(self):
        found = checks.assess(series(high=lambda n, m: 20 if n < 40 else 20 * 1.5 ** (n - 40)))

        assert levels(found)[checks.EXTREMES] == checks.RUNNING_AWAY
        finding = next(one for one in found["findings"] if one["check"] == checks.EXTREMES)
        assert finding["text"].startswith("Maximum")

    def test_a_minimum_that_plunges(self):
        found = checks.assess(series(low=lambda n, m: 0.5 if n < 40 else 0.5 - 30 * (n - 39)))

        assert levels(found)[checks.EXTREMES] == checks.RUNNING_AWAY
        finding = next(one for one in found["findings"] if one["check"] == checks.EXTREMES)
        assert finding["text"].startswith("Minimum")

    def test_a_mean_that_leaves_its_seasonal_cycle_behind(self):
        """4 a year on a seasonal cycle of 4: far beyond it after six years"""
        found = checks.assess(series(mean=lambda n, m: 10 - 2 * math.cos(2 * math.pi * (m - 1) / 12) + n / 3))

        assert levels(found)[checks.DRIFT] == checks.RUNNING_AWAY
        assert "risen" in next(one for one in found["findings"] if one["check"] == checks.DRIFT)["text"]

    def test_no_cell_has_a_value_any_more(self):
        found = checks.assess(series(cells=lambda n: 1000 if n < 20 else 0))

        assert levels(found)[checks.CELLS] == checks.RUNNING_AWAY


class TestWorthALook:
    def test_a_new_maximum_somewhat_beyond_the_first_years(self):
        """The first year's range is about 20: 45 is more than one range above its maximum, less than five"""
        found = checks.assess(series(high=lambda n, m: 20 if n < 40 else 45.0))

        assert levels(found)[checks.EXTREMES] == checks.WATCH
        assert found["status"] == checks.WATCH

    def test_a_slow_drift(self):
        """1 a year on a seasonal cycle of 4: more than one cycle after six years, less than three"""
        found = checks.assess(series(mean=lambda n, m: 10 - 2 * math.cos(2 * math.pi * (m - 1) / 12) + n / 12))

        assert levels(found)[checks.DRIFT] == checks.WATCH
        finding = next(one for one in found["findings"] if one["check"] == checks.DRIFT)
        assert finding["since"] is not None

    def test_a_falling_mean(self):
        found = checks.assess(series(mean=lambda n, m: 30 - 2 * math.cos(2 * math.pi * (m - 1) / 12) - n / 12))

        assert "fallen" in next(one for one in found["findings"] if one["check"] == checks.DRIFT)["text"]

    def test_fewer_cells_with_values_than_in_the_first_year(self):
        found = checks.assess(series(cells=lambda n: 1000 if n < 30 else 900))

        assert levels(found)[checks.CELLS] == checks.WATCH

    def test_cells_that_come_and_go_from_the_start_are_not_a_sign(self):
        """Sea ice written only where there is ice"""
        found = checks.assess(series(cells=lambda n: 1000 - 300 * (n % 12)))

        assert checks.CELLS not in levels(found)

    def test_the_worst_finding_comes_first(self):
        found = checks.assess(
            series(high=lambda n, m: 20 if n < 40 else 45.0, nonfinite=lambda n: 1 if n > 60 else 0)
        )

        assert found["status"] == checks.RUNNING_AWAY
        assert [one["level"] for one in found["findings"]] == [checks.RUNNING_AWAY, checks.WATCH]


class TestTheTimes:
    def test_a_date_no_real_calendar_has(self):
        assert checks.parts_of("2000-02-30T12:00:00") == (2000, 2, 30, 12)

    def test_times_are_put_in_order_whatever_order_they_were_read_in(self):
        frame = series(2).sample(frac=1, random_state=3)

        ordered = checks.with_times(frame)

        assert list(ordered["time"]) == sorted(frame["time"])

    def test_a_time_in_two_files_is_kept_once(self):
        frame = series(1)
        again = frame.iloc[[3]].assign(file="zz_later_file.nc", mean=99.0)

        ordered = checks.with_times(pd.concat([frame, again], ignore_index=True))

        assert len(ordered) == 12
        assert float(ordered.loc[ordered["time"] == frame["time"].iloc[3], "mean"].iloc[0]) == 99.0

    def test_daily_output_is_averaged_a_month_at_a_time(self):
        rows = []
        for year in (2000, 2001, 2002):
            for month in range(1, 13):
                for day in (1, 11, 21):
                    rows.append({
                        "file": "f.nc", "step": len(rows), "time": f"{year}-{month:02d}-{day:02d}T12:00:00",
                        "mean": float(month), "min": 0.0, "max": 1.0, "cells": 10, "nonfinite": 0,
                    })

        years = checks.annual_means(checks.with_times(pd.DataFrame(rows)))

        assert list(years["year"]) == [2000, 2001, 2002]
        assert list(years["mean"]) == pytest.approx([6.5] * 3)
        assert list(years["cycle"]) == pytest.approx([11.0] * 3)


class TestCredibleBounds:
    """The extremes against the bounds a model should keep within (see
    oceanval.monitor_bounds): by more than a tenth of their range is Watch, by
    more than the whole range Running away. The series' minimum is 0.1 to 0.9
    and its maximum 18.5 to 21.5."""

    def test_within_them_is_ok(self):
        found = checks.assess(series(), bounds=(0.0, 21.5))

        assert levels(found) == {}
        assert found["checks"][checks.BOUNDS_CHECK] == checks.OK

    def test_a_little_beyond_them_is_let_through(self):
        # the maximum, 21.5, is 1 above 20.5, a twentieth of the range
        found = checks.assess(series(), bounds=(0.0, 20.5))

        assert checks.BOUNDS_CHECK not in levels(found)

    def test_beyond_them_by_more_than_a_tenth_of_their_range_is_watched(self):
        # 21.5 is 3.5 above 18, a fifth of the range
        found = checks.assess(series(high=lambda n, m: 21.5 if n == 70 else 15.0), bounds=(0.0, 18.0))

        finding = next(one for one in found["findings"] if one["check"] == checks.BOUNDS_CHECK)
        assert finding["level"] == checks.WATCH
        assert finding["text"].startswith("Maximum above the credible bound of 18 by more than 10% of the bounds’ range (0 to 18)")
        assert "21.5 at the most" in finding["text"]

    def test_beyond_them_by_more_than_their_range_is_running_away(self):
        found = checks.assess(series(low=lambda n, m: -30.0 if n == 70 else 0.5), bounds=(0.0, 20.5))

        finding = next(one for one in found["findings"] if one["check"] == checks.BOUNDS_CHECK)
        assert finding["level"] == checks.RUNNING_AWAY
        assert finding["text"].startswith("Minimum below the credible bound of 0 by more than the bounds’ range")
        assert found["status"] == checks.RUNNING_AWAY

    def test_running_away_long_ago_is_watched(self):
        """Not seen for over a year of output: the simulation is not running away now"""
        found = checks.assess(series(low=lambda n, m: -30.0 if n == 2 else 0.5), bounds=(0.0, 20.5))

        finding = next(one for one in found["findings"] if one["check"] == checks.BOUNDS_CHECK)
        assert finding["level"] == checks.WATCH
        assert "Not since" in finding["text"]

    def test_without_bounds_they_are_not_checked(self):
        found = checks.assess(series(high=lambda n, m: 1e6))

        assert checks.BOUNDS_CHECK not in levels(found)
        assert found["checks"][checks.BOUNDS_CHECK] == "none given"

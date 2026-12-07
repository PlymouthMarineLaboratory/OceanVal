"""The depth bins point matchups through the water column are summarised in
(oceanval.depths), which validate() takes as depth_bins."""

import math

import pytest

from oceanval import depths
from oceanval.depths import bin_depth, check_depth_bins, depth_labels, depth_ranges_text


def test_the_default_bins_are_oceanvals_own():
    assert depth_labels(check_depth_bins(None)) == [
        "0-10m", "10-30m", "30-60m", "60-100m", "100-150m",
        "150-300m", "300-600m", "600-1000m", ">1000m",
    ]


@pytest.mark.parametrize(
    "depth, label",
    [
        (0, "0-10m"),
        (-1, "0-10m"),
        (10, "0-10m"),
        (10.01, "10-30m"),
        (1000, "600-1000m"),
        (1000.5, ">1000m"),
        (5000, ">1000m"),
        (math.nan, None),
    ],
)
def test_the_default_bins_bin_depths_as_they_always_have(depth, label):
    assert bin_depth(depth, depths.DEFAULT_DEPTH_BINS) == label


def test_depths_in_a_gap_or_outside_every_bin_are_in_none():
    bins = check_depth_bins([[5, 20], [50, 100]])

    assert bin_depth(0, bins) is None
    assert bin_depth(5, bins) == "5-20m"
    assert bin_depth(30, bins) is None
    assert bin_depth(50, bins) is None
    assert bin_depth(50.5, bins) == "50-100m"
    assert bin_depth(101, bins) is None


def test_the_bins_are_sorted_and_labelled():
    bins = check_depth_bins([[200, None], [0, 20.0], (20, 200)])

    assert bins == [(0, 20), (20, 200), (200, None)]
    assert depth_labels(bins) == ["0-20m", "20-200m", ">200m"]
    assert depth_labels(check_depth_bins([[0, 2.5], [2.5, 7.25]])) == ["0-2.5m", "2.5-7.25m"]


@pytest.mark.parametrize(
    "bins, problem",
    [
        ([], "at least one bin"),
        ("0-10", "list of [min, max] pairs"),
        ([[0, 10, 20]], "list of [min, max] pairs"),
        ([[None, 10]], "needs a min"),
        ([["0", 10]], "must be a number"),
        ([[True, 10]], "must be a number"),
        ([[0, math.inf]], "finite"),
        ([[-5, 10]], "0 or more"),
        ([[10, 10]], "deeper than its min, not 10-10m"),
        ([[0, None], [10, 20]], "only the deepest bin can have no max"),
        ([[0, 20], [10, 30]], "0-20m and 10-30m overlap"),
        ([[0, 20], [0, 20]], "overlap"),
    ],
)
def test_bins_that_cannot_be_used_are_refused(bins, problem):
    with pytest.raises(ValueError, match="depth_bins"):
        check_depth_bins(bins)
    with pytest.raises(ValueError) as error:
        check_depth_bins(bins)
    assert problem in str(error.value)


def test_the_caption_lists_the_bins():
    assert depth_ranges_text(depth_labels(depths.DEFAULT_DEPTH_BINS)) == (
        "The depth ranges are 0-10m, 10-30m, 30-60m, 60-100m, 100-150m, "
        "150-300m, 300-600m, 600-1000m, and >1000m."
    )
    assert depth_ranges_text(["0-20m", ">20m"]) == "The depth ranges are 0-20m and >20m."
    assert depth_ranges_text([">0m"]) == "The depth range is >0m."


class TestMapDepths:
    """validate's map_depths: the depths gridded matchups through the water column are mapped at."""

    def test_none_is_the_defaults_and_false_is_none(self):
        assert depths.check_map_depths(None) is None
        assert depths.check_map_depths(False) is False
        assert depths.map_depths_for("oxygen", None) == [200, 500]
        assert depths.map_depths_for("nitrate", None) == [500]
        assert depths.map_depths_for("oxygen", False) == []

    def test_a_list_is_sorted_once_each_and_used_for_every_variable(self):
        assert depths.check_map_depths([1000, 200, 200.0]) == [200, 1000]
        assert depths.map_depths_for("oxygen", [50]) == [50]

    def test_a_dict_gives_each_variable_its_own_and_the_rest_their_defaults(self):
        checked = depths.check_map_depths({"Oxygen": [1000, 200, 200], "temperature": [], "nitrate": False})
        assert checked == {"oxygen": [200, 1000], "temperature": [], "nitrate": []}
        # the matchups' variables are not case sensitive
        assert depths.map_depths_for("OXYGEN", checked) == [200, 1000]
        # an empty list maps the variable at no depth
        assert depths.map_depths_for("temperature", checked) == []
        # a variable not named keeps its defaults
        assert depths.map_depths_for("aou", checked) == [200, 500]
        assert depths.map_depths_for("silicate", checked) == [500]
        assert depths.map_depths_for("silicate", {}) == [500]

    def test_the_defaults_are_the_window_s(self):
        assert depths.MAP_DEPTH_DEFAULTS["oxygen"] == depths.map_depths_for("oxygen", None)
        assert depths.MAP_DEPTH_DEFAULTS["o2sat"] == [200, 500]
        assert depths.MAP_DEPTH_DEFAULTS["*"] == depths.map_depths_for("anything", None)

    @pytest.mark.parametrize("value", [
        "200", {"a": 1}, [], [-5], ["deep"], 7,
        {"oxygen": ["deep"]}, {"oxygen": [-1]}, {"oxygen": "200"}, {3: [200]}, {" ": [200]}, [float("nan")],
    ])
    def test_what_cannot_be_used_is_refused(self, value):
        with pytest.raises(ValueError):
            depths.check_map_depths(value)

    def test_a_depth_is_mapped_only_between_the_levels(self):
        # maps at depth are interpolated between two levels, never extrapolated
        levels = [3.0, 9.4, 23.3, 102.8, 454.1]
        assert depths.within_levels(levels, 20)
        assert depths.within_levels(levels, 23.3)  # on a level
        assert depths.within_levels(levels, 3.0) and depths.within_levels(levels, 454.1)
        assert not depths.within_levels(levels, 500)  # below the deepest
        assert not depths.within_levels(levels, 2)  # above the shallowest
        assert not depths.within_levels([], 20)
        assert not depths.within_levels([float("nan")], 20)


class TestTableLevels:
    """The levels of the gridded page's table of statistics at each depth: at most
    ten, from the surface to the deepest level with data."""

    # GLODAPv2's 33 standard depths, to 5500 m
    GLODAP = [0, 10, 20, 30, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500, 600, 700, 800, 900, 1000,
              1100, 1200, 1300, 1400, 1500, 1750, 2000, 2500, 3000, 3500, 4000, 4500, 5000, 5500]
    # the World Ocean Atlas's standard depths, as far as 800 m
    WOA_TO_800 = (list(range(0, 100, 5)) + list(range(100, 500, 25)) + list(range(500, 801, 50)))
    # a shelf sea's levels, to 200 m
    SHELF = [0, 5, 10, 20, 30, 50, 75, 100, 150, 200]

    def test_a_deep_dataset_has_ten_levels_from_the_surface_to_the_deepest(self):
        assert depths.table_levels(self.GLODAP) == [0, 10, 20, 50, 100, 200, 500, 1000, 2000, 5500]

    def test_a_dataset_to_800_m_stops_at_its_deepest_level(self):
        assert depths.table_levels(self.WOA_TO_800) == [0, 10, 25, 50, 100, 200, 500, 800]

    def test_a_shelf_sea_has_fewer(self):
        assert depths.table_levels(self.SHELF) == [0, 10, 20, 50, 100, 200]

    def test_never_more_than_ten_and_always_the_deepest(self):
        levels = [x * 7.3 + 1.2 for x in range(500)]
        chosen = depths.table_levels(levels)
        assert len(chosen) <= 10
        assert chosen[0] == levels[0] and chosen[-1] == levels[-1]
        assert chosen == sorted(set(chosen))

    def test_nothing_or_one_level(self):
        assert depths.table_levels([]) == []
        assert depths.table_levels([float("nan"), 4.0]) == [4.0]

"""release_figures.csv: which report figures a release of OceanVal has."""

import pytest

from oceanval import app, option_profiles, release_figures, report_items


def _figures_in(monkeypatch, *left_out):
    """Every figure row of the csv set to Y, but those of left_out, set to N: the
    tests set the rows themselves, so they hold whichever way the csv is set."""
    table = {name: (kind, "N" if name in left_out else "Y") for name, (kind, _) in release_figures._table().items()}
    monkeypatch.setattr(release_figures, "_table", lambda: table)


@pytest.fixture
def staged(monkeypatch):
    """Leave out one figure, as an N in the csv does."""
    _figures_in(monkeypatch, "iron_sampling")
    # its page's figures offered, whatever the csv's iron row says
    monkeypatch.setattr(release_figures, "_variables", lambda: {})
    return "iron_sampling"


class TestTheFile:
    def test_it_has_a_row_for_every_figure_and_nothing_wrong(self):
        assert release_figures.problems() == []

    def test_every_figure_but_the_old_ones_is_once_in_the_file(self):
        assert set(release_figures._table()) == set(report_items.ids()) - set(release_figures.ALWAYS)

    def test_the_old_figures_are_in_the_catalogue(self):
        assert set(release_figures.ALWAYS) <= set(report_items.ids())

    def test_released_and_not_released_are_every_figure(self):
        assert release_figures.in_release() | set(release_figures.not_released()) == set(report_items.ids())


class TestAFigureNotInRelease:
    def test_it_is_not_offered_by_the_window(self, staged):
        assert staged in release_figures.not_released()
        matchup = {"kind": "point", "variable": "iron", "source": "geotraces", "layer": "all"}
        assert staged not in option_profiles.items_for(matchup)
        assert "iron_profiles" in option_profiles.items_for(matchup)

    def test_it_is_left_out_of_what_validate_draws(self, staged):
        assert app._with_unreleased(None) == [staged]
        assert staged in app._with_unreleased(["clim_map"])
        assert staged in app._with_unreleased({"chl/x": ["clim_map"]})["*"]

    def test_nothing_is_added_when_all_are_in_release(self, monkeypatch):
        # every figure and variable in the release, whatever the csv's rows say
        _figures_in(monkeypatch)
        monkeypatch.setattr(release_figures, "_variables", lambda: {})
        assert app._with_unreleased(None) is None


class TestAFigureInRelease:
    def test_the_window_marks_it_in_development(self):
        assert app.REPORT_ITEMS
        for item in app.REPORT_ITEMS:
            assert item["in_development"] == (item["id"] not in release_figures.ALWAYS)

    def test_the_old_figures_are_always_offered_and_never_amber(self, staged):
        shown = {item["id"]: item for item in app.REPORT_ITEMS}
        for name in release_figures.ALWAYS:
            assert name in shown and not shown[name]["in_development"]
        assert app._with_unreleased(None) == [staged]


def test_a_concise_report_leaves_out_every_figure_added_since_the_first_release():
    from oceanval import release_figures, report_items

    left_out = release_figures.detailed_only()
    # but those of a page that is new since, which would otherwise be empty
    assert set(left_out) == (
        set(report_items.ids()) - set(release_figures.ALWAYS) - set(release_figures.CONCISE_NEW_PAGES)
    ) | set(release_figures.DETAILED_ONLY)
    assert "strat_locations_map" in left_out
    # the stratification page's but its map, and dissolved iron's own figures
    assert set(release_figures.CONCISE_NEW_PAGES) == {
        item.id for item in report_items.ITEMS if "stratification" in item.when or "iron" in item.when
    } - {"strat_locations_map"}
    # none of the figures the report always had is among them, but those out of development
    # that are the detailed report's alone, such as the density scatter
    assert set(left_out) & set(release_figures.ALWAYS) == set(release_figures.DETAILED_ONLY)
    assert "density_scatter" in left_out


@pytest.mark.parametrize(
    "name", ["density_scatter", "mean_profiles", "transect_map", "transect_surface", "transect_section",
             "global_totals", "depth_maps", "zonal_lines", "hovmoller_clim", "regional_cycle", "peak_month", "regional_map", "regional_table",
             "zonal_sections", "depth_level_table", "hovmoller_years", "global_series"]
)
def test_it_is_out_of_development_but_only_in_the_detailed_report(name):
    assert name in release_figures.ALWAYS
    assert name not in release_figures._table()
    assert name not in release_figures.in_development()
    assert name in release_figures.detailed_only()
    assert set(release_figures.DETAILED_ONLY) <= set(release_figures.ALWAYS)


@pytest.mark.parametrize("name, label", [
    ("mean_profiles", "Mean vertical profiles"),
    ("transect_map", "Transect maps"),
    ("transect_surface", "Monthly surface climatologies on transects"),
    ("transect_section", "Vertical profile along transects"),
])
def test_the_released_figures_have_their_new_names(name, label):
    assert report_items.BY_ID[name].label == label


# the variable rows of release_figures.csv: stratification and dissolved iron, each hidden by setting it to N.
# Each test sets the flags itself, so they hold whichever way the csv is set


class Case:
    def __init__(self, variable, prefix, matchup, domain, global_model, mapping, recipe, written):
        self.variable, self.prefix, self.matchup = variable, prefix, matchup
        self.domain, self.global_model, self.recipe, self.written = domain, global_model, recipe, written
        self._mapping = mapping

    def mapping(self):
        from oceanval.create_recipes import RECIPE_VARIABLES

        mapping = {variable: None for variable in RECIPE_VARIABLES}
        mapping.update(self._mapping)
        return mapping

    def selection(self):
        from oceanval.create_recipes import default_selection

        return default_selection(self.mapping(), self.domain, global_model=self.global_model)

    def script(self):
        from oceanval.create_recipes import build_recipe_script

        return build_recipe_script("/sim", 0, self.mapping(), domain=self.domain, settings={"thickness": "e3t"},
                                   global_model=self.global_model)


CASES = {
    # stratification, from ICES casts on the North-West European Shelf (temperature and salinity give it)
    "stratification": Case(
        "stratification", "strat_", {"kind": "point", "variable": "stratification", "source": "ices", "layer": "all"},
        "nwes", None, {"temperature": "votemper", "salinity": "vosaline"}, ("stratification", "ices"),
        '"stratification"',
    ),
    # dissolved iron, from GEOTRACES, offered to a global model only
    "iron": Case(
        "iron", "iron_", {"kind": "point", "variable": "iron", "source": "geotraces", "layer": "all"},
        "global", True, {"temperature": "thetao", "salinity": "so", "iron": "dfe"}, ("iron", "geotraces"), '"iron"',
    ),
}


@pytest.fixture(params=sorted(CASES))
def case(request):
    return CASES[request.param]


def _set(monkeypatch, **flags):
    """The variable rows as flags gives them, every other one Y, and every figure row Y."""
    _figures_in(monkeypatch)
    rows = {name: "Y" for name in CASES}
    rows.update(flags)
    monkeypatch.setattr(release_figures, "_variables", lambda: rows)


@pytest.fixture
def hidden(monkeypatch, case):
    """case's variable set to N, as its variable row of the csv does."""
    _set(monkeypatch, **{case.variable: "N"})
    return case


@pytest.fixture
def shown(monkeypatch, case):
    _set(monkeypatch)
    return case


class TestTheVariableRows:
    def test_stratification_and_iron_have_one_each(self):
        assert set(release_figures._variables()) == set(CASES)
        assert set(release_figures._variables().values()) <= {"Y", "N"}

    def test_the_figure_rows_leave_them_out(self):
        assert not set(CASES) & set(release_figures._table())

    def test_a_wrong_row_is_found(self, monkeypatch):
        monkeypatch.setattr(release_figures, "_variables", lambda: {"nonsense": "Y", "stratification": "maybe"})
        found = release_figures.problems()
        assert "nonsense is not a variable of the catalogues" in found
        assert any("stratification: In release must be Y or N" in x for x in found)


class TestAVariableInTheRelease:
    def test_its_page_figures_are_offered(self, shown):
        own = {item.id for item in report_items.ITEMS if shown.variable in item.when}
        assert own and own <= release_figures.in_release()
        assert own <= set(option_profiles.items_for(shown.matchup))

    def test_it_is_ticked_and_written(self, shown):
        assert shown.recipe in shown.selection()
        assert shown.written in shown.script()

    def test_the_simulation_scan_finds_it(self, shown):
        from oceanval.create_recipes import voted_mapping, with_derived

        # stratification from the model's temperature, iron from its own variable
        assert voted_mapping([(with_derived(shown.mapping()), set())]).get(shown.variable) is not None


class TestAHiddenVariable:
    def test_it_is_hidden_and_the_file_is_still_right(self, hidden):
        assert release_figures.hidden_variables() == {hidden.variable}
        assert release_figures.problems() == []

    def test_its_page_figures_are_not_offered(self, hidden):
        own = {item.id for item in report_items.ITEMS if hidden.variable in item.when}
        assert not own & release_figures.in_release()
        assert not any(item.startswith(hidden.prefix) for item in option_profiles.items_for(hidden.matchup))
        # nor drawn by the window's validate
        assert own <= set(app._with_unreleased(None))

    def test_no_window_offers_it(self, hidden):
        from oceanval.create_recipes import (
            POINT_RECIPE_CATALOGUE, gridded_catalogue, hidden_variables, point_catalogue, recipe_variables,
        )

        assert hidden.variable not in recipe_variables()
        assert not any(e["variable"] == hidden.variable for e in point_catalogue() + gridded_catalogue())
        assert hidden.variable in hidden_variables(hidden.domain, hidden.global_model)
        # but it is hidden, not taken out: a script naming its recipes still finds them
        assert any(e["variable"] == hidden.variable for e in POINT_RECIPE_CATALOGUE)

    def test_it_is_not_ticked_or_written(self, hidden):
        selection = hidden.selection()
        assert any(variable == "temperature" for variable, _ in selection)
        assert not any(variable == hidden.variable for variable, _ in selection)
        script = hidden.script()
        assert hidden.written not in script
        assert '"temperature"' in script

    def test_the_simulation_scan_leaves_it_out(self, hidden):
        # each stream's mapping has every variable of the catalogues, a hidden one too
        from oceanval.create_recipes import voted_mapping, with_derived

        found = voted_mapping([(with_derived(hidden.mapping()), set())])
        assert hidden.variable not in found
        assert found["temperature"] == hidden.mapping()["temperature"]

    def test_the_info_panel_does_not_list_it(self, hidden):
        assert not any(row["name"] == hidden.variable for row in app.builtin_datasets())

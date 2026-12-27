"""The model type step (oceanval.model_types): physics-only or coupled with
biogeochemistry, asked at the start of Analyze and of the matchups, and what a
physics-only model is not offered."""

import os

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from oceanval import analysis, analysis_forms, model_types, recipes_gui, variable_identify
from oceanval.app import App
from oceanval.create_recipes import POINT_RECIPE_CATALOGUE, RECIPE_CATALOGUE, RECIPE_VARIABLES, released
from simulations import write_analysis_simulation, write_simulation
from test_app import SETUP_FORM, get_json, leftover_dir, post, wait_for  # noqa: F401 (leftover_dir is autouse)


@pytest.fixture
def app(tmp_path):
    app = App(cwd=str(tmp_path))
    app.start()
    yield app
    app.close()


# ---- the classification ----


def test_every_built_in_variable_is_physics_or_biogeochemistry():
    """A new built-in dataset's variable must be put in one or the other."""
    variables = {entry["variable"] for entry in RECIPE_CATALOGUE + POINT_RECIPE_CATALOGUE} | set(RECIPE_VARIABLES)
    assert variables <= model_types.PHYSICS_VARIABLES | model_types.BIOGEOCHEMISTRY_VARIABLES
    assert not model_types.PHYSICS_VARIABLES & model_types.BIOGEOCHEMISTRY_VARIABLES
    # the physics presets are not recipe variables: no matchup is made of them
    assert not set(model_types.ANALYSIS_PHYSICS) & variables


def test_what_a_physics_only_model_is_offered():
    for variable in ("temperature", "salinity", "stratification", "ssh", "a_variable_of_my_own"):
        assert model_types.shown(variable, model_types.PHYSICS)
    # an ocean general circulation model carries no oxygen without biogeochemistry
    for variable in ("oxygen", "chlorophyll", "nitrate", "ph", "kd490"):
        assert not model_types.shown(variable, model_types.PHYSICS)
    for variable in ("oxygen", "temperature", "ssh"):
        assert model_types.shown(variable, model_types.BIOGEOCHEMISTRY)
        assert model_types.shown(variable, None)
    assert not model_types.analysis_shown("phenology", model_types.PHYSICS)
    assert not model_types.analysis_shown("community", model_types.PHYSICS)
    assert model_types.analysis_shown("climatology", model_types.PHYSICS)
    assert model_types.analysis_shown("phenology", model_types.BIOGEOCHEMISTRY)


# ---- the physics presets ----


def _contents(**variables):
    """nctoolkit-like contents: {name: (long_name, units)}."""
    return pd.DataFrame(
        {
            "variable": list(variables),
            "long_name": [x[0] for x in variables.values()],
            "unit": [x[1] for x in variables.values()],
        }
    )


@pytest.mark.parametrize(
    "variable, name, units",
    [
        ("ssh", "zos", "m"),
        ("ssh", "sossheig", "m"),
        ("mld", "mlotst", "m"),
        ("mld", "mldr10_1", "m"),
        ("siconc", "siconc", "%"),
        ("sithick", "sithick", "m"),
        # a velocity is per second and a heat flux per area, which other variables may not be
        ("uo", "uo", "m s-1"),
        ("vo", "vomecrty", "m/s"),
        ("hfds", "hfds", "W m-2"),
    ],
)
def test_the_physics_are_found_by_their_model_names(variable, name, units):
    contents = _contents(**{name: ("", units), "other": ("something else", "1")})
    assert variable_identify.identify(variable, contents)[0] == name


@pytest.mark.parametrize("variable, name", [("ssh", "zeta"), ("uo", "u"), ("vo", "v")])
def test_fvcom_s_physics_are_found_by_its_names_in_its_output_only(variable, name):
    # as FVCOM writes them: zeta on the mesh's nodes, u and v on its elements
    contents = _contents(
        zeta=("Water Surface Elevation", "meters"),
        u=("Eastward Water Velocity", "meters s-1"),
        v=("Northward Water Velocity", "meters s-1"),
    )
    assert variable_identify.identify(variable, contents, fvcom=True) == (name, "the names FVCOM gives its variables")
    # other output may give u and v to other things (its currents' vertical means), so they are not guessed there
    assert variable_identify.identify(variable, contents) == (None, None)


def test_the_physics_are_found_by_their_standard_names():
    contents = _contents(height=("", "m"), other=("", "m"))
    found = variable_identify.identify("ssh", contents, {"height": "sea_surface_height_above_geoid"})
    assert found[0] == "height"


def test_cmip6_surface_temperature_and_salinity_are_found():
    contents = _contents(tos=("", "degC"), sos=("", "0.001"))
    assert variable_identify.identify("temperature", contents)[0] == "tos"
    assert variable_identify.identify("salinity", contents)[0] == "sos"


def write_cmip6_physics(folder):
    """A year of a physics-only CMIP6 ocean model's monthly output, in one file."""
    os.makedirs(folder, exist_ok=True)
    lats, lons, depths = [10.0, 11.0], [20.0, 21.0, 22.0], [5.0, 15.0]
    times = pd.date_range("2000-01-15", periods=12, freq="MS") + pd.Timedelta(days=14)
    full = np.ones((12, 2, 2, 3), dtype="f4")
    surface = np.ones((12, 2, 3), dtype="f4")
    xr.Dataset(
        {
            "thetao": (("time", "lev", "lat", "lon"), full, {"long_name": "Sea Water Potential Temperature", "units": "degC"}),
            "so": (("time", "lev", "lat", "lon"), full, {"long_name": "Sea Water Salinity", "units": "0.001"}),
            "uo": (("time", "lev", "lat", "lon"), full, {"long_name": "Sea Water X Velocity", "units": "m s-1"}),
            "zos": (("time", "lat", "lon"), surface, {"long_name": "Sea Surface Height Above Geoid", "units": "m"}),
            "mlotst": (("time", "lat", "lon"), surface, {"long_name": "Ocean Mixed Layer Thickness Defined by Sigma T", "units": "m"}),
            "siconc": (("time", "lat", "lon"), surface, {"long_name": "Sea-Ice Area Percentage", "units": "%"}),
            "hfds": (("time", "lat", "lon"), surface, {"long_name": "Downward Heat Flux at Sea Water Surface", "units": "W m-2"}),
        },
        coords={
            "time": times,
            "lev": ("lev", depths, {"units": "m", "positive": "down", "axis": "Z"}),
            "lat": ("lat", lats, {"units": "degrees_north", "standard_name": "latitude"}),
            "lon": ("lon", lons, {"units": "degrees_east", "standard_name": "longitude"}),
        },
    ).to_netcdf(os.path.join(folder, "Omon_model_2000.nc"))


def test_the_presets_of_a_physics_only_model(tmp_path):
    write_cmip6_physics(str(tmp_path / "sim"))
    found = analysis.streams(str(tmp_path / "sim"), 0)
    rows = analysis_forms.presets(found, str(tmp_path))
    physics = {row["name"]: row["model_variable"] for row in analysis_forms.shown_presets(rows, model_types.PHYSICS)}
    assert physics == {
        "Temperature": "thetao",
        "Salinity": "so",
        "Sea surface height": "zos",
        "Mixed layer depth": "mlotst",
        "Sea-ice concentration": "siconc",
        "Sea-ice thickness": None,
        "Zonal current": "uo",
        "Meridional current": None,
        "Net surface heat flux": "hfds",
    }
    # a coupled model is offered everything, the physics presets too
    coupled = {row["name"] for row in analysis_forms.shown_presets(rows, model_types.BIOGEOCHEMISTRY)}
    assert {"Chlorophyll", "Oxygen", "Sea surface height"} <= coupled
    assert len(coupled) == len(rows)


# ---- the recipes window ----


def test_the_recipes_window_of_a_physics_only_model_has_its_physics():
    mapping = {variable: None for variable in RECIPE_VARIABLES}
    mapping["temperature"] = "thetao"
    shown = [row["variable"] for row in recipes_gui.recipe_rows(mapping, "nwes", model_type=model_types.PHYSICS)]
    # stratification unless release_figures.csv hides it
    physics = ["salinity", "siconc", "stratification", "temperature"]
    assert sorted(shown) == [variable for variable in physics if released(variable)]
    everything = [row["variable"] for row in recipes_gui.recipe_rows(mapping, "nwes", model_type=model_types.BIOGEOCHEMISTRY)]
    assert {"oxygen", "chlorophyll", "temperature"} <= set(everything)
    assert everything == [row["variable"] for row in recipes_gui.recipe_rows(mapping, "nwes")]


def test_the_users_own_data_is_shown_for_a_physics_only_model():
    """Own data is matched up whatever the window says, so its row stays."""
    own = {"gridded": [], "point": [{"name": "chlorophyll", "source": "mine", "obs_path": "x.csv", "model_variable": "chl"}]}
    rows = recipes_gui.recipe_rows({"chlorophyll": "chl"}, "nwes", own_data=own, model_type=model_types.PHYSICS)
    assert "chlorophyll" in [row["variable"] for row in rows]


# ---- the step ----


def test_analyze_asks_the_model_type_first(app):
    assert post(app, "/api/choose", {"action": "analyze_menu"})[0] == 200
    state = get_json(app, "/api/state")[1]
    assert state["view"] == "model_type" and state["model_type"] is None
    # nothing but the two answers
    assert post(app, "/api/model_type", {"kind": "neither"})[0] != 200
    assert app.view == "model_type"
    assert post(app, "/api/model_type", {"kind": "physics"})[0] == 200
    state = get_json(app, "/api/state")[1]
    assert state["view"] == "analyze_menu" and state["model_type"] == "physics"
    # Back keeps the answer, and goes on to the landing page
    assert post(app, "/api/back")[0] == 200
    assert app.view == "model_type" and app.model_type == "physics"
    assert post(app, "/api/back")[0] == 200
    assert app.view == "home"
    # Restart forgets it
    post(app, "/api/choose", {"action": "analyze_menu"})
    assert post(app, "/api/restart_all")[0] == 200
    assert app.view == "home" and app.model_type is None


@pytest.mark.parametrize("action", ["matchup", "matchup_validate"])
def test_the_matchups_ask_the_model_type_first(app, action):
    post(app, "/api/choose", {"action": "validate_menu"})
    assert post(app, "/api/choose", {"action": action})[0] == 200
    assert app.view == "model_type"
    assert post(app, "/api/model_type", {"kind": "biogeochemistry"})[0] == 200
    assert app.view == "setup"
    post(app, "/api/back")
    assert app.view == "model_type"
    post(app, "/api/back")
    assert app.view == "start"


@pytest.mark.parametrize("action, view", [("validate", "validate"), ("compare", "compare"), ("register", "register_kind")])
def test_what_reads_no_model_output_does_not_ask(app, action, view):
    post(app, "/api/choose", {"action": "validate_menu"})
    assert post(app, "/api/choose", {"action": action})[0] == 200
    assert app.view == view


def test_becoming_physics_only_unchooses_the_plankton_analyses(app):
    post(app, "/api/choose", {"action": "analyze_menu"})
    post(app, "/api/model_type", {"kind": "biogeochemistry"})
    # as if chosen for the coupled model
    app.analyze_chosen["phenology"] = {"rows": {"Chlorophyll": {}}}
    app.analyze_chosen["climatology"] = {"rows": {"Temperature": {}}}
    app.analyze_community = {"rows": [], "types": {}}
    post(app, "/api/back")
    assert post(app, "/api/model_type", {"kind": "physics"})[0] == 200
    assert app.analyze_chosen["phenology"] is None and app.analyze_community is None
    assert app.analyze_chosen["climatology"] == {"rows": {"Temperature": {}}}


def test_a_physics_only_analysis_has_no_plankton(app, tmp_path):
    write_analysis_simulation(str(tmp_path / "sim"))
    post(app, "/api/choose", {"action": "analyze_menu"})
    post(app, "/api/model_type", {"kind": "physics"})
    assert post(app, "/api/choose", {"action": "analyze"})[0] == 200
    form = dict(app.analyze_setup_form, simdir="sim", ndown="1")
    assert post(app, "/api/setup", {"form": form}) == (200, {"ok": True})
    wait_for(lambda: app.analyze_found["status"] != "reading")
    names = [preset["name"] for preset in get_json(app, "/api/state")[1]["analyze"]["presets"]]
    assert "Temperature" in names and "Sea surface height" in names
    assert "Chlorophyll" not in names and "Oxygen" not in names
    # the community composition sent anyway is not taken
    rows = [{"name": "Temperature", "model_variable": "thetao"}]
    community = {"rows": [{"name": "Diatoms", "model_variable": "P1_Chl"}, {"name": "Nano", "model_variable": "P2_Chl"}]}
    assert post(app, "/api/analyze_variables", {"rows": rows, "community": community}) == (200, {"ok": True})
    assert app.analyze_community is None
    wait_for(lambda: app.analyze_check is not None and app.analyze_check.status != "running")
    assert post(app, "/api/analyze_files") == (200, {"ok": True})
    # nor is the phenology
    status, reply = post(app, "/api/analyze_option", {"kind": "phenology", "form": {"rows": {}}})
    assert status == 400 and "physics-only" in reply["error"]


def test_the_recipes_window_of_a_physics_only_matchup(app, tmp_path):
    """The window the matchups open is of the physics only."""
    write_simulation(tmp_path / "sim", tracers=True)
    post(app, "/api/choose", {"action": "validate_menu"})
    post(app, "/api/choose", {"action": "matchup"})
    post(app, "/api/model_type", {"kind": "physics"})
    assert post(app, "/api/setup", {"form": SETUP_FORM})[0] == 200
    post(app, "/api/own_data", {"answer": False})
    wait_for(lambda: app.view == "recipes")
    variables = {row["variable"] for row in app.recipes_page.rows}
    assert "temperature" in variables
    assert not variables & model_types.BIOGEOCHEMISTRY_VARIABLES


def test_the_model_type_in_a_browser(browser, tmp_path):
    """Two tiles with a title each, which grow on hover, and the answer given
    before marked when the step is reached again."""
    app = App(cwd=str(tmp_path))
    url = app.start()
    errors = []
    try:
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.wait_for_selector("#view-home:not([hidden])")
        page.click("#home-analyze")
        page.wait_for_selector("#view-model-type:not([hidden])")
        assert page.inner_text("#view-model-type h2") == "Which type of model are you working with?"
        titles = page.locator("#view-model-type .choice__title").all_inner_texts()
        assert titles == ["Physics-only model", "Coupled biogeochemistry model"]
        # no subtext (the user's wish, 2026-11-30)
        assert page.locator("#view-model-type .choice__text").count() == 0
        assert page.is_hidden("#model-physics .choice__tag") and page.is_hidden("#model-bgc .choice__tag")
        page.hover("#model-bgc")
        page.wait_for_function(
            "() => getComputedStyle(document.querySelector('#model-bgc')).transform.startsWith('matrix(1.032')"
        )
        page.click("#model-physics")
        page.wait_for_selector("#view-analyze-menu:not([hidden])")
        page.click("#back-open")
        page.wait_for_selector("#view-model-type:not([hidden])")
        assert page.is_visible("#model-physics .choice__tag") and page.is_hidden("#model-bgc .choice__tag")
        assert "is-chosen" in page.get_attribute("#model-physics", "class")
        assert not errors
    finally:
        app.close()

"""Every static map OceanVal draws has land, all in one colour, map_land.LAND (the
user's rule, 2026-12-28): the templates' maps are checked in test_report_templates.py."""

import ast
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pytest
from matplotlib.colors import to_hex

from oceanval import analysis_plots, map_land, mesh_maps, plotnine_figures, transects
from oceanval.map_land import LAND

PACKAGE = Path(map_land.__file__).parent


@pytest.fixture(autouse=True)
def closed():
    yield
    plt.close("all")


def _name(node):
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def _calls():
    """(file, line, call) of every call in the package."""
    for path in sorted(PACKAGE.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call):
                yield path.name, node.lineno, node


def test_the_colour():
    assert LAND == "#b3b3b3"
    assert transects.LAND == plotnine_figures.LAND == mesh_maps.LAND == analysis_plots.LAND == LAND


def test_every_nctoolkit_map_asks_for_the_land():
    found = 0
    for file, line, call in _calls():
        if _name(call.func) not in ("pub_plot", "panel_plot"):
            continue
        found += 1
        given = {k.arg: k.value for k in call.keywords}
        assert "land" in given and _name(given["land"]) == "LAND", (file, line)
    assert found >= 4


@pytest.mark.parametrize("function", ["ds.pub_plot", "nc.panel_plot", "    ds_region.pub_plot", "ds_month.pub_plot"])
def test_every_script_that_draws_a_map_gives_it_the_land(function):
    assert f"land='{LAND}'" in analysis_plots._call(function, {"var": "sst"}).replace('"', "'")


@pytest.mark.parametrize("function", ["mesh_plot", "mesh_panel_plot", "plt.subplots"])
def test_other_calls_are_left_as_they_are(function):
    # (the mesh maps draw their own land)
    assert "land" not in analysis_plots._call(function, {"ncol": 2})


def test_land_drawn_with_cartopy_has_the_colour():
    found = 0
    for file, line, call in _calls():
        if _name(call.func) != "add_feature":
            continue
        feature = ast.unparse(call.args[0])
        if "LAND" not in feature and "'land'" not in feature:
            continue
        found += 1
        assert ast.unparse({k.arg: k.value for k in call.keywords}["facecolor"]) == "LAND", (file, line)
    assert found >= 3


def test_the_land_of_a_point_map_and_of_a_transect():
    [layer] = plotnine_figures._land_layer([-5.0, 5.0], [50.0, 58.0])
    assert layer.aes_params["fill"] == LAND
    assert "facecolor=LAND" in Path(transects.__file__).read_text()


def test_no_other_grey_is_given_to_the_land():
    for path in [*PACKAGE.glob("*.py"), *(PACKAGE / "data").glob("*.ipynb"), *(PACKAGE / "data").glob("*.pytemplate")]:
        assert not re.search(r"""\bland\\?["']?\s*[:=]\s*\\?["'](#|light|gr[ae]y)""", path.read_text()), path.name


def test_a_section_s_map_in_the_app_has_the_colour():
    css = (PACKAGE / "data" / "gui.css").read_text()
    assert re.search(r"--land: (#\w+);", css).group(1) == LAND


def test_the_land_stands_apart_from_the_colour_scales():
    from test_community import oklab

    # (its least distance: 16 from viridis, 7 from RdBu_r; light grey, before, had 4 from RdBu_r)
    for name, least in (("viridis", 12), ("RdBu_r", 6)):
        colours = [to_hex(c) for c in plt.get_cmap(name)(np.linspace(0, 1, 64))]
        assert min(100 * np.linalg.norm(oklab(c) - oklab(LAND)) for c in colours) >= least

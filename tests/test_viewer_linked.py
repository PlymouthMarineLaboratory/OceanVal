"""The viewer's maps moving together, in a browser (LinkedMaps in oceanval_app.html): the shared column, what goes with
what, the difference and its numbers, and the swipe. Skipped where Chromium is not installed."""

import os
import re

import numpy as np
import pytest
import xarray as xr
from test_app import leftover_dir  # noqa: F401 (autouse)
from test_viewer_browser import page  # noqa: F401 (a fixture)

DAYS = np.array([15.5, 45.0, 74.5, 105.0])


def model(folder, name="thetao", offset=0.0, months=(0, 1, 2), shift=0.0, depths=(0, 10, 100), depth_units="m", units="degC",
          step=2.0, lon=(-20, 10), land=None):
    """A directory of one file: name is the longitude + 10 a month + a tenth of the depth in metres + offset, on a
    regular grid, monthly from January 1990, stamped shift days later."""
    os.makedirs(folder, exist_ok=True)
    lons, lats = np.arange(lon[0] + step / 2, lon[1], step), np.arange(40 + step / 2, 60, step)
    metres = np.array(depths, dtype="float64") * (0.01 if depth_units == "centimeters" else 1)
    x = np.where(lons > 180, lons - 360, lons)
    values = (x[None, None, None, :] + 10 * np.array(months)[:, None, None, None] + metres[None, :, None, None] / 10 + offset
              + np.zeros((len(months), len(depths), lats.size, lons.size)))
    values[:, :, :3, :3] = 1e20 if land is None else land
    xr.Dataset(
        {name: (("time", "lev", "lat", "lon"), values, {"units": units, "long_name": "Potential temperature"})},
        coords={
            "time": ("time", DAYS[list(months)] + shift, {"units": "days since 1990-01-01", "calendar": "noleap"}),
            "lev": ("lev", np.array(depths, dtype="float64"), {"units": depth_units, "positive": "down", "axis": "Z"}),
            "lat": ("lat", lats, {"units": "degrees_north", "standard_name": "latitude"}),
            "lon": ("lon", lons, {"units": "degrees_east", "standard_name": "longitude"}),
        },
    ).to_netcdf(os.path.join(folder, "model.nc"), encoding={name: {"_FillValue": 1e20 if land is None else None}})
    return str(folder)


def part(number, name):
    return f"[data-panel='{number}'] [data-vw={name}]"


def _open(tab, app, *folders):
    for number, folder in enumerate(folders, 1):
        if number > 1:
            tab.click("#vw-add")
        tab.wait_for_selector(f"[data-panel='{number}'] #vw-setup-pop:not([hidden])")
        tab.fill("#f-simdir", folder)
        tab.wait_for_function("() => !document.getElementById('vw-apply').disabled", timeout=30000)
        tab.click("#vw-apply")
        tab.wait_for_selector(f"{part(number, 'body')}:not([hidden])", timeout=60000)
        for _ in range(300):
            slot = app.viewers[number]
            if slot.catalogue.times_complete and slot.times is None:
                break
            tab.wait_for_timeout(50)


def _settled(tab):
    """Waits until every map asked for is drawn."""
    tab.wait_for_timeout(200)
    tab.wait_for_function("() => [...document.querySelectorAll('[data-vw=plot-busy], [data-diff=plot-busy]')].every((one) => one.hidden)", timeout=30000)
    tab.wait_for_timeout(250)


def _choose(tab, name="thetao", inside="[data-panel='1']"):
    tab.click(f"{inside} [data-vw=list] li[data-name={name}] .vw-list__name")
    _settled(tab)


def _link(tab, view=None):
    if not tab.is_checked("#vw-linked"):
        tab.check("#vw-linked")
        _settled(tab)
    if view:
        tab.click(f"#vw-link-views [data-view={view}]")
        _settled(tab)


def _maps(tab):
    """What is on show in each map's box, by its panel's number (0: the difference): its ranges, colour limits, and where
    its frame is on the screen."""
    found = tab.evaluate("""() => Object.fromEntries(Object.values(Bokeh.index).filter((v) => v.model && v.model.type === "Figure").map((view) => {
        let node = view.el;
        while (node && !(node.matches && node.matches(".vw-panel"))) node = node.parentNode || node.host;
        if (!node || !node.offsetParent) return null;
        const m = view.model, all = m.renderers.map((r) => r.glyph && r.glyph.color_mapper).filter(Boolean), out = view.el.getBoundingClientRect(), f = view.frame.bbox;
        return [node.dataset.panel || "0", { range: [m.x_range.start, m.x_range.end, m.y_range.start, m.y_range.end],
          clim: [all[0].low, all[0].high], frame: [out.left + f.left, out.top + f.top, f.width, f.height],
          cross: m.document.get_model_by_name("vw-cross").data.x.length }];
      }).filter(Boolean))""")
    return {int(number): one for number, one in found.items()}


def _over(tab, number, lon, lat):
    """The place of the screen a longitude and latitude of a map is."""
    one = _maps(tab)[number]
    (x0, x1, y0, y1), (left, top, width, height) = one["range"], one["frame"]
    return left + (lon - x0) / (x1 - x0) * width, top + (y1 - lat) / (y1 - y0) * height


def _stats(tab):
    tab.wait_for_function("() => document.getElementById('vw-read-stats').textContent.startsWith('In the area')", timeout=30000)
    return tab.inner_text("#vw-read-stats")


def _values(tab, number, lon, lat, wanted):
    x, y = _over(tab, number, lon, lat)
    tab.mouse.move(x - 3, y)
    tab.mouse.move(x, y)
    tab.wait_for_function("(text) => document.getElementById('vw-read-values').textContent.includes(text)", arg=wanted, timeout=10000)


def test_one_column_steers_every_map_and_goes_back(page, tmp_path):
    tab, app = page
    # the second is stamped earlier in each month, has its depths in centimetres, longitudes of 0 to 360, and no March
    one = model(tmp_path / "one")
    two = model(tmp_path / "two", offset=273.15 + 2, units="K", months=(0, 1), shift=-3, depth_units="centimeters",
                depths=(0, 1000, 10000), lon=(340, 370))
    _open(tab, app, one, two)
    assert tab.is_visible("#vw-link") and not tab.is_checked("#vw-linked") and tab.is_hidden("#vw-link-views")
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab)
    # one column, beside both maps
    assert tab.locator("[data-vw=search]:visible").count() == 1
    assert tab.locator("#vw-shared-side [data-vw=search]").is_visible()
    # each simulation's missing value is still its own
    assert tab.locator("#vw-shared-side .vw-missing > .g-label").all_text_contents() == ["Set to missing value in one", "Set to missing value in two"]
    assert tab.is_hidden(part(1, "open-tab"))
    maps = _maps(tab)
    assert maps[1]["range"] == pytest.approx(maps[2]["range"]) and maps[1]["clim"] == maps[2]["clim"]
    assert maps[1]["clim"] == pytest.approx([-19, 19], abs=0.01)
    assert tab.inner_text("#vw-read-notes") == "two is converted from K to degC."
    # the same time and depth
    side = "#vw-shared-side "
    tab.click(side + "[data-vw=next]")
    _settled(tab)
    tab.select_option(side + "[data-vw=level]", "2")
    _settled(tab)
    assert tab.inner_text(part(1, "at")) == "1990-02-15 00:00:00 · 100 m"
    assert tab.inner_text(part(2, "at")) == "1990-02-12 00:00:00 · 10000 centimeters"
    # the pointer reads both, with a cross on the other
    _values(tab, 1, 1, 51, "one 21, two 23")
    assert tab.inner_text("#vw-read-values").startswith("1°E, 5")
    assert (_maps(tab)[1]["cross"], _maps(tab)[2]["cross"]) == (0, 1)
    # the arrow keys, and a month the second has not
    tab.keyboard.press("ArrowRight")
    _settled(tab)
    assert "two has no output for March 1990." in tab.inner_text(part(2, "plot-empty"))
    assert sorted(_maps(tab)) == [1]
    tab.keyboard.press("ArrowLeft")
    _settled(tab)
    # a zoom of one is every map's, and stays when the time changes
    x, y = _over(tab, 2, 0, 50)
    tab.mouse.move(x, y)
    tab.mouse.wheel(0, -400)
    tab.wait_for_timeout(500)
    zoomed = _maps(tab)
    assert zoomed[1]["range"] == pytest.approx(zoomed[2]["range"]) and zoomed[1]["range"][1] - zoomed[1]["range"][0] < 28
    tab.click(side + "[data-vw=prev]")
    _settled(tab)
    assert _maps(tab)[2]["range"] == pytest.approx(zoomed[1]["range"])
    # a click finds the cell of the second's own grid
    x, y = _over(tab, 2, 1, 51)
    tab.mouse.click(x, y)
    tab.wait_for_selector("#spot-dialog:not([hidden])", timeout=30000)
    assert "1°E, 51°N" in tab.inner_text("#spot-dialog")
    tab.keyboard.press("Escape")
    # fixed colours are both's
    tab.click(side + "[data-vw=scale-fixed]")
    tab.fill(side + "[data-vw=vmin]", "0")
    tab.fill(side + "[data-vw=vmax]", "5")
    tab.wait_for_timeout(600)
    _settled(tab)
    assert _maps(tab)[1]["clim"] == _maps(tab)[2]["clim"] == [0, 5]
    # each its own column again, going on from there
    tab.uncheck("#vw-linked")
    _settled(tab)
    assert tab.locator("[data-panel='1'] [data-vw=search]").is_visible() and tab.locator("[data-panel='2'] [data-vw=search]").is_visible()
    for number in (1, 2):
        assert tab.locator(f"[data-panel='{number}'] .vw-missing").count() == 1
        assert tab.locator(f"[data-panel='{number}'] .vw-missing > .g-label").text_content() == "Set to missing value"
        assert tab.locator(f"{part(number, 'list')} li.is-chosen").count() == 1
    assert _maps(tab)[2]["clim"][0] > 200
    assert tab.is_hidden("#vw-shared-side") and tab.is_hidden("#vw-read")


def test_the_difference_and_its_numbers(page, tmp_path):
    tab, app = page
    # the difference is 3 west of Greenwich, and with the wrong name of the variable, which is asked
    one, two = model(tmp_path / "one"), model(tmp_path / "two", name="votemper", offset=-3, step=1.0)
    _open(tab, app, one, two)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab, "difference")
    assert "Which variable of two is thetao?" in tab.inner_text("#vw-link-asks")
    assert "which variable of two is thetao" in tab.inner_text("#vw-diff")
    tab.select_option("#vw-link-asks select", "votemper")
    _settled(tab)
    assert sorted(_maps(tab)) == [0, 1, 2]
    assert _stats(tab) == "In the area shown: mean difference +3.00 °C, RMSD 3.00 °C"
    assert "two is put on one's grid, the coarser of the two." in tab.inner_text("#vw-read-notes")
    assert tab.inner_text("#vw-diff [data-diff=title]") == "one minus two"
    _values(tab, 0, 1, 51, "difference 3")
    # its colours are its own
    before = _maps(tab)[1]["clim"]
    tab.fill("#vw-diff-limit", "8")
    tab.wait_for_timeout(600)
    _settled(tab)
    assert _maps(tab)[0]["clim"] == [-8, 8] and _maps(tab)[1]["clim"] == before
    # a missing value of the second alone: the numbers and the map follow, and only its own value is set
    boxes = tab.locator("#vw-shared-side [data-vw=mv-from]")
    assert boxes.count() == 2
    boxes.nth(1).fill("-22")
    tab.locator("#vw-shared-side [data-vw=mv-to]").nth(1).fill("-3.4")
    tab.locator("#vw-shared-side [data-vw=mv-to]").nth(1).press("Enter")
    tab.wait_for_timeout(300)
    _settled(tab)
    assert app.viewers[2].missing == [(-22.0, -3.4)] and app.viewers[1].missing == []
    _values(tab, 1, -9, 55, "two no value")


def test_the_numbers_are_of_the_area_shown(page, tmp_path):
    tab, app = page
    one = model(tmp_path / "one")
    # differs by twice the longitude
    two = model(tmp_path / "two")
    path = os.path.join(two, "model.nc")
    with xr.open_dataset(path, decode_times=False) as ds:
        turned = ds.load().copy()
    turned["thetao"] = turned["thetao"] - 2 * turned["lon"]
    turned.to_netcdf(path + ".new")
    os.replace(path + ".new", path)
    _open(tab, app, one, two)
    _choose(tab)
    _link(tab, "difference")
    whole = _stats(tab)
    x, y = _over(tab, 0, 8, 50)
    tab.mouse.move(x, y)
    tab.mouse.wheel(0, -350)
    tab.wait_for_function("(old) => { const now = document.getElementById('vw-read-stats').textContent; return now.startsWith('In') && now !== old; }", arg=whole, timeout=20000)
    west, east, _, _ = _maps(tab)[0]["range"]
    cells = np.arange(-19, 10, 2.0)
    shown = cells[(cells >= west) & (cells <= east)]
    mean = float(re.search(r"difference \+?([−\d.]+)", _stats(tab)).group(1).replace("−", "-"))
    assert mean == pytest.approx(2 * shown.mean(), abs=0.02)
    # closer than a cell there is no mean, and it is said why
    x, y = _over(tab, 0, 8, 50)
    tab.mouse.move(x, y)
    tab.mouse.wheel(0, -900)
    tab.wait_for_function("() => document.getElementById('vw-read-stats').textContent.startsWith('No cell')", timeout=20000)
    west, east, _, _ = _maps(tab)[0]["range"]
    # Play moves them together, on one scale of all the times
    tab.click("#vw-shared-side [data-vw=play]")
    tab.wait_for_function("() => document.querySelector('#vw-shared-side [data-vw=step]').value === '2'", timeout=30000)
    tab.click("#vw-shared-side [data-vw=play]")
    _settled(tab)
    now = _maps(tab)
    assert now[1]["clim"] == now[2]["clim"] and now[1]["range"] == pytest.approx([west, east, *now[1]["range"][2:]])
    assert tab.inner_text(part(1, "at")).split("-")[1] == tab.inner_text(part(2, "at")).split("-")[1]


def test_swipe(page, tmp_path):
    tab, app = page
    _open(tab, app, model(tmp_path / "one"), model(tmp_path / "two", offset=5))
    _choose(tab)
    _link(tab, "swipe")
    maps = _maps(tab)
    # one on the other, exactly
    assert maps[1]["frame"] == pytest.approx(maps[2]["frame"], abs=1)
    left, top, width, height = maps[1]["frame"]
    bar = tab.locator("#vw-swipe-bar").bounding_box()
    assert bar["x"] + 10 == pytest.approx(left + width / 2, abs=1.5) and bar["height"] == pytest.approx(height, abs=1.5)
    tab.mouse.move(bar["x"] + 10, top + 20)
    tab.mouse.down()
    tab.mouse.move(left + width * 0.25, top + 20, steps=4)
    tab.mouse.up()
    assert tab.get_attribute("#vw-swipe-bar", "aria-valuenow") == "25"
    step = tab.input_value("#vw-shared-side [data-vw=step]")
    for key, share in (("ArrowRight", "27"), ("Home", "0"), ("End", "100")):
        tab.keyboard.press(key)
        assert tab.get_attribute("#vw-swipe-bar", "aria-valuenow") == share
    # those keys do not move the time
    assert tab.input_value("#vw-shared-side [data-vw=step]") == step
    tab.keyboard.press("Home")
    # what is uncovered is what a click is of
    tab.mouse.click(left + width * 0.6, top + height * 0.4)
    tab.wait_for_selector("#spot-dialog:not([hidden])", timeout=30000)
    tab.keyboard.press("Escape")
    assert tab.evaluate("() => document.querySelector(\"[data-panel='2'] [data-vw=plot-wrap]\").style.clipPath").startswith("inset(")
    tab.click("#vw-link-views [data-view=side]")
    _settled(tab)
    assert tab.evaluate("() => document.querySelector(\"[data-panel='2'] [data-vw=plot-wrap]\").style.clipPath") == ""


def test_three_simulations_and_the_lead_removed(page, tmp_path):
    tab, app = page
    _open(tab, app, *(model(tmp_path / name, offset=offset) for name, offset in (("a", 0), ("b", 1), ("c", 5))))
    _choose(tab, inside="[data-panel='3']")
    _link(tab)
    # the panel last used leads
    assert sorted(_maps(tab)) == [1, 2, 3]
    assert tab.is_hidden("#vw-link-pair")
    _link(tab, "difference")
    assert tab.is_visible("#vw-link-pair") and "+" not in _stats(tab) and "−1.00" in _stats(tab)
    # c less a: choosing what the other is swaps them
    tab.select_option("#vw-link-one", "3")
    _settled(tab)
    tab.select_option("#vw-link-two", "1")
    _settled(tab)
    assert "+5.00" in _stats(tab) and tab.is_hidden("[data-panel='2']")
    tab.select_option("#vw-link-one", "1")
    _settled(tab)
    assert (tab.input_value("#vw-link-one"), tab.input_value("#vw-link-two")) == ("1", "3")
    assert "−5.00" in _stats(tab)
    # the lead goes: another takes over, with a column to steer by
    tab.click("[data-panel='3'] [data-vw=remove]")
    tab.wait_for_selector("[data-panel='3']", state="detached")
    _settled(tab)
    assert tab.locator("#vw-shared-side [data-vw=search]").is_visible() and tab.locator("[data-vw=search]").count() == 2
    assert "−1.00" in _stats(tab)
    # and with one left there is nothing to link
    tab.click("[data-panel='2'] [data-vw=remove]")
    tab.wait_for_selector("[data-panel='2']", state="detached")
    tab.wait_for_selector("#vw-link", state="hidden")
    _settled(tab)
    assert tab.locator("[data-panel='1'] [data-vw=search]").is_visible() and sorted(_maps(tab)) == [1]
    # and nothing is left behind by Back
    tab.click("#back-open")
    tab.wait_for_selector("#home-viewer", state="visible")


def test_other_time_resolutions_have_no_difference(page, tmp_path):
    from viewer_simulations import regular_file

    tab, app = page
    os.makedirs(tmp_path / "daily")
    regular_file(str(tmp_path / "daily" / "model.nc"))
    with xr.open_dataset(tmp_path / "daily" / "model.nc", decode_times=False) as ds:
        ds = ds.load().assign_coords(time=("time", [14.0, 15.0, 16.0], ds.time.attrs))
    ds.to_netcdf(tmp_path / "daily" / "model.nc2")
    os.replace(tmp_path / "daily" / "model.nc2", tmp_path / "daily" / "model.nc")
    _open(tab, app, model(tmp_path / "monthly", name="sst", units="K"), str(tmp_path / "daily"))
    _choose(tab, "sst")
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab, "difference")
    # the nearest day is shown, but not subtracted
    assert tab.inner_text(part(2, "at")).startswith("1990-01-1")
    assert "monthly is monthly and daily is daily, so there is no difference to map." in tab.inner_text("#vw-diff")
    assert tab.inner_text("#vw-read-stats") == ""

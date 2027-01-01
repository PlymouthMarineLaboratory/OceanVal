"""The viewer's maps moving together, in a browser (LinkedMaps in oceanval_app.html): the shared column, what goes with
what, the difference and its numbers, and the swipe. Skipped where Chromium is not installed."""

import os
import re
import threading

import numpy as np
import pytest
import xarray as xr
from test_app import leftover_dir  # noqa: F401 (autouse)
from test_viewer_browser import page  # noqa: F401 (a fixture)
from viewer_pages import add_files

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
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
            add_files(tab, number)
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


def _link(tab, view=None, same=True):
    """Has the maps move together, as the question that is then asked is answered."""
    if not tab.is_checked("#vw-linked"):
        tab.check("#vw-linked")
        tab.click(f"#vw-same [data-same={'yes' if same else 'no'}]")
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
        // (the next one is drawn out of sight behind the one shown)
        let holder = view.el;
        while (holder && holder !== node) { if (holder.classList && holder.classList.contains("is-back")) return null; holder = holder.parentNode || holder.host; }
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


def _difference(tab, lon=1, lat=51):
    """The difference at a place, as is said where the pointer is on the map of it (to 3 figures)."""
    tab.mouse.move(2, 2)
    tab.wait_for_function("() => !document.getElementById('vw-read-values').textContent", timeout=10000)
    x, y = _over(tab, 0, lon, lat)
    tab.mouse.move(x - 3, y)
    tab.mouse.move(x, y)
    tab.wait_for_function("() => /difference [+−\\d]/.test(document.getElementById('vw-read-values').textContent)", timeout=30000)
    return float(re.search(r"difference (−?[\d.]+)", tab.inner_text("#vw-read-values"))[1].replace("−", "-"))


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


def test_the_difference_and_its_values(page, tmp_path):
    tab, app = page
    # the difference is 3 west of Greenwich, and with the wrong name of the variable, which is asked
    one, two = model(tmp_path / "one"), model(tmp_path / "two", name="votemper", offset=-3, step=1.0)
    _open(tab, app, one, two)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab, "difference")
    assert "Which variable of two is thetao?" in tab.inner_text("#vw-link-asks")
    assert "which variable of two is thetao" in tab.inner_text("#vw-diff")
    # there is no difference to say anything of
    assert tab.inner_text("#vw-read-how") == ""
    tab.select_option("#vw-link-asks select", "votemper")
    _settled(tab)
    assert sorted(_maps(tab)) == [0, 1, 2]
    # no statistics: how good a simulation is belongs in validate
    assert "RMSD" not in tab.inner_text("#vw-read") and "mean" not in tab.inner_text("#vw-read")
    assert tab.inner_text("#vw-read-how") == (
        "two is regridded to one's grid, the coarser of the two, by bilinear interpolation. "
        "The difference is then one minus two. Each map is on its own grid."
    )
    assert "regridded" not in tab.inner_text("#vw-read-notes")
    assert tab.inner_text("#vw-diff [data-diff=title]") == "one minus two"
    _values(tab, 0, 1, 51, "difference 3")
    # its colours are its own
    before = _maps(tab)[1]["clim"]
    tab.fill("#vw-diff-limit", "8")
    tab.wait_for_timeout(600)
    _settled(tab)
    assert _maps(tab)[0]["clim"] == [-8, 8] and _maps(tab)[1]["clim"] == before
    # a missing value of the second alone: the map follows, and only its own value is set
    boxes = tab.locator("#vw-shared-side [data-vw=mv-from]")
    assert boxes.count() == 2
    boxes.nth(1).fill("-22")
    tab.locator("#vw-shared-side [data-vw=mv-to]").nth(1).fill("-3.4")
    tab.locator("#vw-shared-side [data-vw=mv-to]").nth(1).press("Enter")
    tab.wait_for_timeout(300)
    _settled(tab)
    assert app.viewers[2].missing == [(-22.0, -3.4)] and app.viewers[1].missing == []
    _values(tab, 1, -9, 55, "two no value")


def test_played_zoomed_in_on_a_difference(page, tmp_path):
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
    for place in (-9, 5):
        # (between the centres of the cells, of 2 degrees, the value is that of the one it is in)
        assert _difference(tab, place, 51) == pytest.approx(2 * place, rel=0.006)
    whole = _maps(tab)[0]["range"]
    x, y = _over(tab, 0, 8, 50)
    tab.mouse.move(x, y)
    tab.mouse.wheel(0, -1250)
    _settled(tab)
    west, east, _, _ = _maps(tab)[0]["range"]
    assert east - west < 0.8 * (whole[1] - whole[0])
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


OWN_GRIDS = "Each map is on its own grid. Nothing is regridded."


def test_how_the_maps_are_made_is_said(page, tmp_path):
    tab, app = page
    _open(tab, app, model(tmp_path / "one"), model(tmp_path / "two", offset=5), model(tmp_path / "fine", step=1.0))
    how = lambda: tab.inner_text("#vw-read-how")  # noqa: E731
    _link(tab)
    # no variable is chosen, so there are no maps
    assert how() == ""
    _choose(tab, inside="#vw-shared-side")
    assert how() == OWN_GRIDS
    _link(tab, "difference")
    assert how() == "Both maps are on the same grid, so nothing is regridded."
    # of another pair, nothing is said until its difference is there
    assert tab.evaluate("""() => {
        const box = document.getElementById("vw-link-two");
        box.value = "3";
        box.dispatchEvent(new Event("change"));
        return document.getElementById("vw-read-how").textContent;
    }""") == ""
    _settled(tab)
    assert how().startswith("fine is regridded to one's grid, the coarser of the two, by bilinear interpolation.")
    # at once: nothing regridded is on show
    tab.click("#vw-link-views [data-view=swipe]")
    assert how() == OWN_GRIDS
    _settled(tab)
    assert how() == OWN_GRIDS


def test_three_simulations_and_the_lead_removed(page, tmp_path):
    tab, app = page
    _open(tab, app, *(model(tmp_path / name, offset=offset) for name, offset in (("a", 0), ("b", 1), ("c", 5))))
    _choose(tab, inside="[data-panel='3']")
    _link(tab)
    # the panel last used leads
    assert sorted(_maps(tab)) == [1, 2, 3]
    assert tab.is_hidden("#vw-link-pair")
    _link(tab, "difference")
    assert tab.is_visible("#vw-link-pair") and _difference(tab) == -1
    # c less a: choosing what the other is swaps them
    tab.select_option("#vw-link-one", "3")
    _settled(tab)
    tab.select_option("#vw-link-two", "1")
    _settled(tab)
    assert _difference(tab) == 5 and tab.is_hidden("[data-panel='2']")
    tab.select_option("#vw-link-one", "1")
    _settled(tab)
    assert (tab.input_value("#vw-link-one"), tab.input_value("#vw-link-two")) == ("1", "3")
    assert _difference(tab) == -5
    # the lead goes: another takes over, with a column to steer by
    tab.click("[data-panel='3'] [data-vw=remove]")
    tab.wait_for_selector("[data-panel='3']", state="detached")
    _settled(tab)
    assert tab.locator("#vw-shared-side [data-vw=search]").is_visible() and tab.locator("[data-vw=search]").count() == 2
    assert _difference(tab) == -1
    # and with one left there is nothing to link
    tab.click("[data-panel='2'] [data-vw=remove]")
    tab.wait_for_selector("[data-panel='2']", state="detached")
    tab.wait_for_selector("#vw-link", state="hidden")
    _settled(tab)
    assert tab.locator("[data-panel='1'] [data-vw=search]").is_visible() and sorted(_maps(tab)) == [1]
    # and nothing is left behind by Back
    tab.click("#back-open")
    tab.wait_for_selector("#menu-viewer", state="visible")


# ---- whose variables are listed, and what must be answered ----
def _several(folder, *names, files=("model.nc",), **how):
    """A directory whose files have a variable of each of names, each of them its place in names warmer than the first."""
    for file in files:
        parts = []
        for at, name in enumerate(names):
            model(folder, name=name, offset=at, **how)
            with xr.open_dataset(os.path.join(folder, "model.nc"), decode_times=False) as ds:
                parts.append(ds.load())
        os.remove(os.path.join(folder, "model.nc"))
        xr.merge(parts).to_netcdf(os.path.join(folder, f"made_{file}"))
    for file in files:
        os.replace(os.path.join(folder, f"made_{file}"), os.path.join(folder, file))
    return str(folder)


def _asked(tab):
    """What is asked, and of each question's drop-down: what is chosen, whether it is boxed in red, and its border."""
    tab.wait_for_timeout(100)
    return tab.evaluate("""() => [...document.querySelectorAll("#vw-link-asks:not([hidden]) label")].map((one) => {
        const box = one.querySelector("select"), style = getComputedStyle(box), probe = document.createElement("i");
        probe.style.color = "var(--red)";
        document.body.append(probe);
        const red = style.borderTopColor === getComputedStyle(probe).color;
        probe.remove();
        return [one.querySelector(".g-label").textContent, box.value, box.classList.contains("is-needed") && red ? style.borderTopWidth : ""];
      })""")


def _listed(tab):
    """Whose variables are listed, which they are, and those marked."""
    assert tab.locator("#vw-shared-side [data-vw=list]:visible").count() == 1
    names = tab.locator("#vw-shared-side [data-vw=list] li")
    return (tab.evaluate("() => document.getElementById('vw-link-list').selectedOptions[0].textContent"),
            names.evaluate_all("(all) => all.map((one) => one.dataset.name)"),
            names.evaluate_all("(all) => all.filter((one) => one.classList.contains('is-chosen')).map((one) => one.dataset.name)"))


def _of(tab, number):
    """What the heading of a map says that it is of."""
    return tab.inner_text(f"[data-panel='{number}'] .vw-panel__at")


def _list(tab, name):
    tab.select_option("#vw-link-list", label=name)
    tab.wait_for_timeout(100)


def _figures(tab):
    return tab.evaluate("() => Object.values(Bokeh.index).map((view) => view.model.id).sort()")


SHARED = "#vw-shared-side"


def test_whose_variables_are_listed(page, tmp_path):
    tab, app = page
    one, two = _several(tmp_path / "one", "thetao", "so", "uo"), _several(tmp_path / "two", "votemper", "so")
    _open(tab, app, one, two)
    _choose(tab)
    # by itself a panel's list has its own heading
    assert tab.locator(f"{part(1, 'finder')} > .vw-head").is_visible() and tab.is_hidden("#vw-link-list")
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab)
    assert tab.inner_text("#vw-link-whose .vw-head").lower() == "variables of" and tab.is_hidden(f"{SHARED} [data-vw=finder] > .vw-head")
    # with the tip of the list's own
    tab.hover("#vw-link-whose .vw-tip")
    assert tab.evaluate("() => getComputedStyle(document.querySelector('#vw-link-whose .vw-tip'), '::after').display") == "block"
    assert tab.get_attribute("#vw-link-whose .vw-tip", "data-tip") == tab.get_attribute(f"{part(2, 'finder')} > .vw-tip", "data-tip")
    assert tab.locator("#vw-link-list option").all_text_contents() == ["one", "two"]
    assert _listed(tab) == ("one", ["so", "thetao", "uo"], ["thetao"])
    # what must be answered is in bold red, under the list, until it is
    assert _asked(tab) == [["Which variable of two is thetao?", "", "4px"]]
    assert tab.evaluate("() => document.getElementById('vw-link-asks').previousElementSibling.dataset.vw") == "picker"
    assert (_of(tab, 1), _of(tab, 2)) == ("thetao · 1990-01-16 12:00:00 · 0 m", "")
    tab.click(f"{SHARED} [data-vw=next]")
    _settled(tab)
    tab.select_option("#vw-link-asks select", "votemper")
    _settled(tab)
    assert _asked(tab) == [["Which variable of two is thetao?", "votemper", ""]]
    assert (_of(tab, 1), _of(tab, 2)) == ("thetao · 1990-02-15 00:00:00 · 0 m", "votemper · 1990-02-15 00:00:00 · 0 m")
    # the other's list, with the variable its map is of; no map is drawn again, and the drop-down keeps the keyboard
    drawn = _figures(tab)
    tab.focus("#vw-link-list")
    _list(tab, "two")
    assert _listed(tab) == ("two", ["so", "votemper"], ["votemper"])
    assert tab.evaluate("() => document.activeElement.id") == "vw-link-list"
    tab.wait_for_timeout(500)
    assert _figures(tab) == drawn
    # whose the units are is said, as they are not those of the list
    assert "Simulation\none" in tab.inner_text(f"{SHARED} [data-vw=info]")
    # one that both have is on both maps, at the time they were at
    _choose(tab, "so", SHARED)
    assert _listed(tab) == ("two", ["so", "votemper"], ["so"]) and _asked(tab) == []
    assert (_of(tab, 1), _of(tab, 2)) == ("so · 1990-02-15 00:00:00 · 0 m",) * 2
    # what was said is known the other way about
    _choose(tab, "votemper", SHARED)
    assert (_of(tab, 1), _of(tab, 2)) == ("thetao · 1990-02-15 00:00:00 · 0 m", "votemper · 1990-02-15 00:00:00 · 0 m")
    assert _listed(tab)[2] == ["votemper"] and _asked(tab) == [["Which variable of two is thetao?", "votemper", ""]]
    # nothing chosen is nothing on either map
    tab.click(f"{SHARED} [data-vw=clear]")
    _settled(tab)
    assert _maps(tab) == {} and _listed(tab)[2] == [] and (_of(tab, 1), _of(tab, 2)) == ("", "")
    # each has its own list back, and its heading
    _choose(tab, "so", SHARED)
    tab.uncheck("#vw-linked")
    _settled(tab)
    for number, names in ((1, ["so", "thetao", "uo"]), (2, ["so", "votemper"])):
        inside = tab.locator(f"{part(number, 'side-body')} > :first-child [data-vw=list] li")
        assert inside.evaluate_all("(all) => all.map((one) => one.dataset.name)") == names
        assert tab.locator(f"{part(number, 'finder')} > .vw-head").is_visible()
        assert tab.locator(f"{part(number, 'list')} li.is-chosen").get_attribute("data-name") == "so"
    assert tab.is_hidden("#vw-link-list") and tab.locator(".vw-panel__at:visible").count() == 0


def test_choosing_from_the_list_of_the_other(page, tmp_path):
    tab, app = page
    one, two = _several(tmp_path / "one", "thetao", "uo", "so"), _several(tmp_path / "two", "votemper", "vomecrty", "so")
    _open(tab, app, one, two)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab)
    tab.click(f"{SHARED} [data-vw=next]")
    tab.select_option(f"{SHARED} [data-vw=level]", "2")
    _settled(tab)
    # it answers what is being asked: the maps stay where they are
    _list(tab, "two")
    assert _listed(tab)[2] == []
    _choose(tab, "vomecrty", SHARED)
    assert (_of(tab, 1), _of(tab, 2)) == ("thetao · 1990-02-15 00:00:00 · 100 m", "vomecrty · 1990-02-15 00:00:00 · 100 m")
    # an answer that was wrong is put right, and forgotten
    tab.select_option("#vw-link-asks select", "votemper")
    _settled(tab)
    assert _listed(tab) == ("two", ["so", "vomecrty", "votemper"], ["votemper"])
    # one that only it has: the first is asked for its own, in red, and the time and depth are as they were
    tab.fill(f"{SHARED} [data-vw=search]", "vomec")
    tab.keyboard.press("Enter")
    _settled(tab)
    assert _asked(tab) == [["Which variable of one is vomecrty?", "", "4px"]]
    assert tab.evaluate("() => document.activeElement.dataset.vw") == "search" and tab.input_value(f"{SHARED} [data-vw=search]") == "vomec"
    tab.fill(f"{SHARED} [data-vw=search]", "")
    assert _listed(tab) == ("two", ["so", "vomecrty", "votemper"], ["vomecrty"])
    assert (_of(tab, 1), _of(tab, 2)) == ("", "vomecrty · 1990-02-15 00:00:00 · 100 m")
    tab.select_option("#vw-link-asks select", "uo")
    _settled(tab)
    assert (_of(tab, 1), _of(tab, 2)) == ("uo · 1990-02-15 00:00:00 · 100 m", "vomecrty · 1990-02-15 00:00:00 · 100 m")
    # both are known from the list of either now
    _choose(tab, "votemper", SHARED)
    assert _of(tab, 1).startswith("thetao ·") and _of(tab, 2).startswith("votemper ·")
    _list(tab, "one")
    assert _listed(tab) == ("one", ["so", "thetao", "uo"], ["thetao"])
    _choose(tab, "uo", SHARED)
    assert _of(tab, 1).startswith("uo ·") and _of(tab, 2).startswith("vomecrty ·")
    assert all(red == "" for _, _, red in _asked(tab))
    # a sum is named in full, and those of the one without them cannot be told
    tab.click(f"{SHARED} li[data-name=so] .vw-pm")
    _settled(tab)
    assert _of(tab, 1).startswith("uo + so ·") and _of(tab, 2) == "" and _listed(tab)[2] == ["so", "uo"]
    assert "two does not have all of uo, so." in tab.inner_text(part(2, "plot-empty"))


def test_which_file_type_is_asked_in_red(page, tmp_path):
    tab, app = page
    # the second has the variable in two file types, alike in everything but their names
    one, two = _several(tmp_path / "one", "thetao"), _several(tmp_path / "two", "thetao", "vomecrty", files=("means.nc", "snapshots.nc"))
    _open(tab, app, one, two)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab)
    question = [["Which file type of two?", "", "4px"]]
    assert _asked(tab) == question
    # of the one that leads it is asked as in a panel by itself, with its name, and also in red
    _list(tab, "two")
    _choose(tab, "vomecrty", SHARED)
    streams = f"{SHARED} [data-vw=streams]"
    assert tab.inner_text(f"{streams} .vw-head").lower() == "file type of two" and "Which do you want?" in tab.inner_text(streams)
    assert tab.locator(f"{streams}.needs-answer").count() == 1 and _maps(tab) == {}
    tab.click(f"{streams} label.ptr-mode >> nth=0")
    _settled(tab)
    assert tab.locator(f"{streams}.needs-answer").count() == 0 and sorted(_maps(tab)) == [2]
    assert _asked(tab) == [["Which variable of one is vomecrty?", "", "4px"]]
    # and its drop-down is plain once it is given
    tab.uncheck("#vw-linked")
    _settled(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab)
    assert _listed(tab)[0] == "one" and _asked(tab) == question
    tab.select_option("#vw-link-asks select", index=2)
    _settled(tab)
    assert _asked(tab)[0][2] == "" and sorted(_maps(tab)) == [1, 2]


def test_the_simulation_listed_is_one_on_show(page, tmp_path):
    tab, app = page
    _open(tab, app, *(_several(tmp_path / name, "thetao", f"only_{name}") for name in "abc"))
    _choose(tab, inside="[data-panel='3']")
    _link(tab)
    assert _listed(tab) == ("c", ["only_c", "thetao"], ["thetao"])
    assert tab.locator("#vw-link-list option").all_text_contents() == ["a", "b", "c"]
    # its map is not on show in the difference of the others
    _link(tab, "difference")
    assert _listed(tab) == ("a", ["only_a", "thetao"], ["thetao"])
    assert tab.locator("#vw-link-list option").all_text_contents() == ["a", "b"]
    _list(tab, "b")
    # the listed one goes, and then the one that leads
    tab.click("[data-panel='2'] [data-vw=remove]")
    tab.wait_for_selector("[data-panel='2']", state="detached")
    _settled(tab)
    assert _listed(tab) == ("c", ["only_c", "thetao"], ["thetao"])
    assert tab.locator("[data-vw=search]").count() == 2 and tab.locator("#vw-link-list option").all_text_contents() == ["a", "c"]
    _list(tab, "a")
    tab.click("[data-panel='3'] [data-vw=remove]")
    tab.wait_for_selector("[data-panel='3']", state="detached")
    tab.wait_for_selector("#vw-link", state="hidden")
    _settled(tab)
    names = tab.locator(f"{part(1, 'list')} li").evaluate_all("(all) => all.map((one) => one.dataset.name)")
    assert names == ["only_a", "thetao"] and tab.locator(f"{part(1, 'finder')} > .vw-head").is_visible()


def test_a_single_year_is_listed_while_the_other_steers(page, tmp_path):
    from test_viewer_linked_point import dated

    tab, app = page
    one, long = dated(tmp_path / "one", ("1995-01-01", "1995-12-20", "MS"), offset=2), dated(tmp_path / "long", ("2000-01-01", "2002-12-20", "MS"))
    _open(tab, app, one, long)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab)
    # the times are those of the one with several years, but the list has not changed under the user's hand
    assert _listed(tab) == ("one", ["thetao"], ["thetao"])
    assert tab.inner_text(f"{SHARED} [data-vw=when]").startswith("2000-01") and "Simulation\nlong" in tab.inner_text(f"{SHARED} [data-vw=info]")
    _list(tab, "long")
    assert _listed(tab) == ("long", ["thetao"], ["thetao"]) and "Simulation" not in tab.inner_text(f"{SHARED} [data-vw=info]")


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


# ---- a click on linked maps plots every simulation ----

def _plotted(tab):
    """What the pop-out's figure has: {name of a part: its data} of the lines and cells, with the panels' axes under "axes"."""
    return tab.evaluate("""() => {
      const found = { axes: {} }, box = document.querySelector("#spot-fig:not(.is-back), #spot-fig-b:not(.is-back)");
      // (Bokeh keeps the documents of figures that are gone: these are the ones on show)
      const roots = [...new Set([...Bokeh.index].filter((view) => view.el.isConnected && view.el.closest("#spot-fig, #spot-fig-b")).map((view) => view.model))];
      for (const root of box ? roots : []) for (const model of root.references()) {
        const name = model.name || "";
        if (model.type === "ColumnDataSource" && name.startsWith("pt-")) {
          found[name] = Object.fromEntries(Object.entries(model.data).map(([key, values]) => [key, [...values].map((value) => (Number.isNaN(value) ? null : value))]));
        }
        if (model.type === "Figure" && name.startsWith("panel ")) found.axes[name] = [model.x_range.start, model.x_range.end];
      }
      return found;
    }""")


def _read(tab):
    """Waits until all of a plot is read and drawn."""
    tab.wait_for_function("() => document.getElementById('spot-reading').hidden && document.getElementById('spot-wait').hidden", timeout=30000)
    tab.wait_for_timeout(300)


def _at(tab, number, lon=1, lat=51):
    x, y = _over(tab, number, lon, lat)
    tab.mouse.click(x, y)
    tab.wait_for_selector("#spot-dialog:not([hidden])", timeout=30000)
    tab.wait_for_selector("#spot-choices .choice", state="visible", timeout=30000)


def _rings(tab):
    """How many rings there are on each map on show."""
    return tab.evaluate("""() => [...Bokeh.index].filter((view) => view.model.type === "Figure" && view.el.isConnected && view.el.closest(".vw-panel, #vw-diff"))
      .map((view) => view.model.document.get_model_by_name("vw-mark")).filter(Boolean).map((mark) => mark.data.x.length)""")


def test_a_click_on_any_map_plots_every_simulation(page, tmp_path):
    tab, app = page
    # at 1°E the first is 1 + 10 a month + a tenth of the depth, and the second 5 more; its last month is April
    one = model(tmp_path / "one", months=(0, 1, 2, 3))
    two = model(tmp_path / "two", offset=5 + 273.15, units="K", months=(1, 2, 3), depths=(0, 12, 100))
    _open(tab, app, one, two)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab, "difference")
    # the second has no output for January, and is in the plots all the same
    assert "two has no output for January 1990." in tab.inner_text(part(2, "plot-empty"))
    _at(tab, 1)
    assert tab.locator("#spot-choices .choice").evaluate_all("(all) => all.map((one) => one.dataset.kind)") == [
        "series", "profile", "meanprofile", "depths", "section"]
    tab.click("#spot-choices [data-kind=series]")
    _read(tab)
    drawn = _plotted(tab)
    assert drawn["pt-drawn-1"]["y"] == pytest.approx([1, 11, 21, 31]) and drawn["pt-drawn-2"]["y"] == pytest.approx([16, 26, 36], abs=1e-3)
    assert "two is converted from K to degC." in tab.inner_text("#spot-note")
    # another depth is each one's nearest
    tab.select_option("#spot-level", "1")
    _read(tab)
    drawn = _plotted(tab)
    assert drawn["pt-drawn-1"]["y"] == pytest.approx([2, 12, 22, 32]) and drawn["pt-drawn-2"]["y"] == pytest.approx([17.2, 27.2, 37.2], abs=1e-3)
    tab.click("#spot-close")
    # one time: the second is not there in January, and is from February on
    tab.click("#spot-choices [data-kind=profile]")
    _read(tab)
    assert "pt-drawn-2" not in _plotted(tab) and "two has no output for January 1990." in tab.inner_text("#spot-note")
    tab.click("#spot-later")
    _read(tab)
    drawn = _plotted(tab)
    assert drawn["pt-drawn-1"]["x"] == pytest.approx([11, 12, 21]) and drawn["pt-drawn-2"]["x"] == pytest.approx([16, 17.2, 26], abs=1e-3)
    assert drawn["pt-drawn-2"]["y"] == pytest.approx([0, 12, 100])
    tab.keyboard.press("Escape")
    assert tab.is_hidden("#spot-dialog") and set(_rings(tab)) == {0}
    # the maps now at February: a click on the difference, and on the second's map, does the same
    tab.click("#vw-shared-side [data-vw=next]")
    _settled(tab)
    for number in (0, 2):
        _at(tab, number)
        # a ring on each of the three
        assert sorted(_rings(tab))[-3:] == [1, 1, 1]
        tab.click("#spot-choices [data-kind=section]")
        _read(tab)
        drawn = _plotted(tab)
        assert set(drawn["axes"]) == {"panel 1", "panel 2", "panel difference"}
        # 10 m of the first is a tenth of 2 m from the second's 12
        less = drawn["pt-cells-difference"]["value"]
        assert len(less) == 9 and sorted(less) == pytest.approx([-5.2] * 3 + [-5] * 6, abs=2e-3) or sorted(less) == pytest.approx([-5] * 9, abs=2e-3)
        tab.keyboard.press("Escape")
    # unlinked, a click is of one again, and unlinking closes what was open
    _at(tab, 1)
    tab.evaluate("() => { const box = document.getElementById('vw-linked'); box.checked = false; box.dispatchEvent(new Event('change', { bubbles: true })); }")
    tab.wait_for_selector("#spot-dialog", state="hidden")
    _settled(tab)
    assert set(_rings(tab)) == {0}
    _at(tab, 2)
    tab.click("#spot-choices [data-kind=series]")
    _read(tab)
    assert not [name for name in _plotted(tab) if name.startswith("pt-drawn-")]


def test_a_plot_of_lines_can_be_a_panel_for_each(page, tmp_path):
    tab, app = page
    _open(tab, app, model(tmp_path / "one"), model(tmp_path / "two", offset=5))
    _choose(tab)
    _at(tab, 1)
    tab.click("#spot-choices [data-kind=series]")
    _read(tab)
    # (there is one map)
    assert tab.is_hidden("#spot-panels")
    tab.keyboard.press("Escape")
    _link(tab)
    _at(tab, 1)
    assert tab.is_hidden("#spot-panels")
    pressed = lambda: tab.locator("#spot-panels [aria-pressed=true]").all_text_contents()
    tab.click("#spot-choices [data-kind=series]")
    _read(tab)
    one = _plotted(tab)
    assert pressed() == ["One plot"] and one["axes"] == {}
    tab.click("#spot-panels [data-panels=yes]")
    _read(tab)
    tab.wait_for_timeout(300)
    each = _plotted(tab)
    assert pressed() == ["Panels"] and list(each["axes"]) == ["panel 1", "panel 2"]
    assert [each[f"pt-drawn-{key}-{key}"]["y"] for key in "12"] == [one[f"pt-drawn-{key}"]["y"] for key in "12"]
    # it is so for the next plot, has no part in a heatmap, and is as it was after that, and in the next pop-out
    for kind, axes in (("profile", 2), ("section", 2), ("meanprofile", 2)):
        tab.click("#spot-close")
        tab.click(f"#spot-choices [data-kind={kind}]")
        _read(tab)
        assert tab.is_visible("#spot-panels") == (kind != "section") and len(_plotted(tab)["axes"]) == (3 if kind == "section" else axes)
    tab.keyboard.press("Escape")
    _at(tab, 2)
    tab.click("#spot-choices [data-kind=series]")
    _read(tab)
    assert pressed() == ["Panels"] and len(_plotted(tab)["axes"]) == 2
    tab.click("#spot-panels [data-panels=no]")
    _read(tab)
    tab.wait_for_timeout(300)
    assert _plotted(tab)["axes"] == {} and pressed() == ["One plot"]


def test_the_panels_of_a_plot_zoom_together_and_stay(page, tmp_path):
    tab, app = page
    _open(tab, app, model(tmp_path / "one"), model(tmp_path / "two", offset=5))
    _choose(tab)
    _link(tab)
    _at(tab, 1)
    tab.click("#spot-choices [data-kind=depths]")
    _read(tab)
    tab.locator("#spot-levels li").nth(1).click()
    tab.wait_for_timeout(300)
    _read(tab)
    drawn = _plotted(tab)
    assert set(drawn["axes"]) == {"panel 0 m", "panel 10 m"}
    assert drawn["pt-drawn-2-1"]["y"] == pytest.approx([7, 17, 27])
    before = drawn["axes"]["panel 0 m"]
    box = tab.locator("#spot-card").bounding_box()
    tab.mouse.move(box["x"] + box["width"] * 0.6, box["y"] + box["height"] * 0.35)
    tab.mouse.wheel(0, -300)
    tab.wait_for_timeout(500)
    zoomed = _plotted(tab)["axes"]
    assert zoomed["panel 0 m"] == zoomed["panel 10 m"] != before
    assert zoomed["panel 0 m"][1] - zoomed["panel 0 m"][0] < before[1] - before[0]
    # a third depth is another panel, with the times as they were zoomed
    tab.locator("#spot-levels li").nth(2).click()
    tab.wait_for_timeout(300)
    _read(tab)
    after = _plotted(tab)["axes"]
    assert set(after) == {"panel 0 m", "panel 10 m", "panel 100 m"}
    assert all(one == pytest.approx(zoomed["panel 0 m"]) for one in after.values())


def test_the_only_values_of_simulations_with_long_names(page, tmp_path):
    """A single value of each has its name above it, however long, inside the pop-out."""
    tab, app = page
    names = ["France-LOCEAN_IRD-NEMO_PISCES_APECOSM_ORCA2", "France-LSCE_IRD-NEMO_PISCES_eORCA1_Pacific"]
    one, two = (model(tmp_path / name, months=(0,), depths=(0,), offset=5 * at) for at, name in enumerate(names))
    _open(tab, app, one, two)
    _choose(tab)
    _link(tab)
    x, y = _over(tab, 1, 1, 51)
    tab.mouse.click(x, y)
    tab.wait_for_selector("#spot-value dd", state="visible", timeout=30000)
    assert tab.locator("#spot-value dt").all_text_contents() == names
    assert [text.split()[0] for text in tab.locator("#spot-value dd").all_text_contents()] == ["1", "6"]
    assert tab.evaluate("""() => { const card = document.getElementById("spot-card").getBoundingClientRect();
      return [...document.querySelectorAll("#spot-value dt, #spot-value dd")].every((one) => one.scrollWidth <= one.clientWidth && one.getBoundingClientRect().right <= card.right); }""")


# ---- one with a single year, or months and no years, goes with the others by the month ----

@pytest.mark.parametrize("no_year", [False, True])
def test_a_single_year_is_matched_by_the_month(page, tmp_path, no_year):
    from test_viewer_linked_point import column, dated

    tab, app = page
    one = dated(tmp_path / "one", None, months=range(1, 13), offset=2) if no_year else dated(tmp_path / "one", ("1995-01-01", "1995-12-20", "MS"), offset=2)
    long = dated(tmp_path / "long", ("2000-01-01", "2002-12-20", "MS"))
    theirs, ours = {(when if no_year else when[1]): values for when, values in column(one).items()}, column(long)
    said = f"one has {'months but no years, so they' if no_year else 'one year only (1995), so its months'} are matched with every year of long."
    # the one with a single year is opened first, and is at March
    _open(tab, app, one, long)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    for _ in range(2):
        tab.click(part(1, "next"))
    _settled(tab)
    _link(tab, "difference")
    # the one with several steers, from its first March
    side = "#vw-shared-side "
    assert tab.locator("#vw-shared-side li.is-chosen").count() == 1
    named = "March" if no_year else "1995-03-01"
    assert tab.inner_text(part(2, "at")).startswith("2000-03-01") and tab.inner_text(part(1, "at")).startswith(named)
    assert tab.inner_text("#vw-read-notes") == said
    assert _difference(tab) == pytest.approx(float(theirs[3][0] - ours[2000, 3, 1][0]), rel=0.006)
    # a year on, it is still March's, and the slider reaches every month of every year
    for _ in range(13):
        tab.click(side + "[data-vw=next]")
    _settled(tab)
    assert tab.inner_text(part(2, "at")).startswith("2001-04-01") and tab.inner_text(part(1, "at")).startswith("April" if no_year else "1995-04-01")
    assert _difference(tab) == pytest.approx(float(theirs[4][0] - ours[2001, 4, 1][0]), rel=0.006)
    # the plots have it in every year
    _at(tab, 0)
    kinds = tab.locator("#spot-choices .choice").evaluate_all("(all) => all.map((one) => one.dataset.kind)")
    assert kinds == ["series", "seasonal", "monthyear", "profile", "meanprofile", "depths", "section"]
    tab.click("#spot-choices [data-kind=series]")
    _read(tab)
    drawn = _plotted(tab)
    assert drawn["pt-drawn-1"]["y"] == pytest.approx([float(theirs[month][0]) for _ in range(3) for month in range(1, 13)], rel=1e-5)
    assert drawn["pt-drawn-1"]["x"][0] < drawn["pt-drawn-2"]["x"][12] and said in tab.inner_text("#spot-note")
    tab.click("#spot-close")
    # and the profile of its April, then of its May
    tab.click("#spot-choices [data-kind=profile]")
    _read(tab)
    assert _plotted(tab)["pt-drawn-1"]["x"] == pytest.approx([float(value) for value in theirs[4]], rel=1e-5)
    tab.click("#spot-later")
    tab.wait_for_timeout(600)
    _read(tab)
    assert _plotted(tab)["pt-drawn-1"]["x"] == pytest.approx([float(value) for value in theirs[5]], rel=1e-5)
    tab.click("#spot-close")
    tab.keyboard.press("Escape")
    # the animation has it in every frame, on one scale
    tab.click("#vw-link-views [data-view=side]")
    _settled(tab)
    tab.click(side + "[data-vw=play]")
    tab.wait_for_timeout(2500)
    tab.click(side + "[data-vw=play]")
    _settled(tab)
    month = int(tab.inner_text(part(2, "at"))[5:7])
    assert tab.inner_text(part(1, "at")).startswith(MONTHS[month - 1] if no_year else f"1995-{month:02d}-01")
    # each its own again
    tab.uncheck("#vw-linked")
    _settled(tab)
    assert tab.locator(f"{part(1, 'list')} li.is-chosen").count() == 1 and tab.locator(f"{part(2, 'list')} li.is-chosen").count() == 1


def test_a_year_that_both_have_is_compared_with_itself(page, tmp_path):
    from test_viewer_linked_point import dated

    tab, app = page
    _open(tab, app, dated(tmp_path / "one", ("2001-01-01", "2001-12-20", "MS"), offset=2), dated(tmp_path / "long", ("2000-01-01", "2002-12-20", "MS")))
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab, "difference")
    # the first still steers, and nothing is said of months
    assert tab.inner_text(part(1, "at")).startswith("2001-01-01") and tab.inner_text(part(2, "at")).startswith("2001-01-01")
    assert tab.inner_text("#vw-read-notes") == "" and tab.locator("[data-panel='1'] [data-vw=search]").count() == 0
    tab.locator("[data-panel='2']").dispatch_event("pointerdown")
    tab.uncheck("#vw-linked")
    _settled(tab)
    _link(tab, "difference")
    tab.locator("#vw-shared-side [data-vw=step]").fill("0")
    _settled(tab)
    assert "one has no output for January 2000." in tab.inner_text(part(1, "plot-empty"))


def test_days_and_a_year_of_months(page, tmp_path):
    from test_viewer_linked_point import column, dated

    tab, app = page
    long = dated(tmp_path / "long", ("2003-02-01", "2004-03-05", "D"))
    one = dated(tmp_path / "one", ("1995-01-01", "1995-12-20", "MS"), offset=2)
    days = dated(tmp_path / "days", ("1997-01-01", "1997-12-31", "D"), offset=3)
    _open(tab, app, long, one, days)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab, "difference")
    ours, theirs = column(long), column(one)
    said = "one has one year only (1995), so its months are matched with every year of long. long is daily, so each of its times is beside a whole month of one."
    assert tab.inner_text("#vw-read-notes") == said
    assert _difference(tab) == pytest.approx(float(ours[2003, 2, 1][0] - theirs[1995, 2, 1][0]), rel=0.006)
    # what is said of the maps' times is of a plot of one time too, and not of one of them all
    _at(tab, 1)
    for kind, whole in (("series", False), ("profile", True)):
        tab.click(f"#spot-choices [data-kind={kind}]")
        _read(tab)
        assert tab.inner_text("#spot-note").startswith(said if whole else said[: said.index(" long is daily")]) and ("long is daily" in tab.inner_text("#spot-note")) == whole
        tab.click("#spot-close")
    tab.keyboard.press("Escape")
    # 29 February of 2004 is beside the 28th of a year of days that has none
    at = list(ours).index((2004, 2, 29))
    tab.click("#vw-link-views [data-view=side]")
    _settled(tab)
    tab.locator("#vw-shared-side [data-vw=step]").fill(str(at))
    tab.wait_for_timeout(400)
    _settled(tab)
    assert [tab.inner_text(part(number, "at"))[:10] for number in (1, 2, 3)] == ["2004-02-29", "1995-02-01", "1997-02-28"]


def test_two_runs_of_several_years_stay_as_they_were(page, tmp_path):
    from test_viewer_linked_point import dated

    tab, app = page
    _open(tab, app, dated(tmp_path / "one", ("1980-01-01", "1982-12-20", "MS")), dated(tmp_path / "two", ("2000-01-01", "2002-12-20", "MS")))
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab, "difference")
    assert "two has no output for January 1980." in tab.inner_text(part(2, "plot-empty")) and tab.inner_text("#vw-read-notes") == ""


def test_a_single_month_beside_two_and_a_click_on_each_map(page, tmp_path):
    from test_viewer_linked_point import column, dated

    tab, app = page
    long, two = dated(tmp_path / "long", ("2000-01-01", "2002-12-20", "MS")), dated(tmp_path / "two", ("2001-01-01", "2003-12-20", "MS"), offset=1)
    march = dated(tmp_path / "march", ("1995-03-01", "1995-03-02", "MS"), offset=2)
    said = "march has only March 1995, so it is matched with every March of long."
    _open(tab, app, long, march, two)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab)
    # January: it has nothing for it, and the third, of several years, is compared as its own year is
    assert tab.inner_text("#vw-read-notes") == said
    assert "march has no output for January." in tab.inner_text(part(2, "plot-empty")) and "two has no output for January 2000." in tab.inner_text(part(3, "plot-empty"))
    for _ in range(14):
        tab.click("#vw-shared-side [data-vw=next]")
    _settled(tab)
    assert [tab.inner_text(part(number, "at"))[:10] for number in (1, 2, 3)] == ["2001-03-01", "1995-03-01", "2001-03-01"]
    ours, theirs = column(long), column(march)
    # a click on each of the maps, then on the difference and what is uncovered in a swipe
    for view, numbers in (("side", (1, 2, 3)), ("difference", (0, 1, 2)), ("swipe", (1,))):
        tab.click(f"#vw-link-views [data-view={view}]")
        _settled(tab)
        if view == "difference":
            assert _difference(tab) == pytest.approx(float(ours[2001, 3, 1][0] - theirs[1995, 3, 1][0]), rel=0.006)
        if view == "swipe":
            assert _maps(tab)[1]["frame"] == pytest.approx(_maps(tab)[2]["frame"], abs=1)
        for number in numbers:
            _at(tab, number)
            tab.click("#spot-choices [data-kind=series]")
            _read(tab)
            drawn = _plotted(tab)
            seen = [value for value in drawn["pt-drawn-2"]["y"] if value is not None]
            # every March of the years 2000 to 2002, and of 2003 with the third simulation there
            assert seen == pytest.approx([float(theirs[1995, 3, 1][0])] * (4 if view == "side" else 3), rel=1e-5), (view, number)
            assert said in tab.inner_text("#spot-note"), (view, number)
            tab.keyboard.press("Escape")


def test_a_single_year_whose_times_are_still_being_read(page, tmp_path, monkeypatch):
    """A file a month: until all are read it is not known to be of one year, and then it is matched."""
    from test_viewer_linked_point import column, dated

    from oceanval import viewer_catalogue

    tab, app = page
    long, one = dated(tmp_path / "long", ("2000-01-01", "2002-12-20", "MS")), dated(tmp_path / "one", ("1995-01-01", "1995-12-20", "MS"), offset=2)
    ours, theirs = column(long), column(one)
    with xr.open_dataset(os.path.join(one, "model.nc"), decode_times=False) as ds:
        for month in range(12):
            ds.isel(time=[month]).to_netcdf(os.path.join(one, f"model_{month + 1:02d}.nc"))
    os.remove(os.path.join(one, "model.nc"))
    go, waiting, read = threading.Event(), threading.Event(), viewer_catalogue._read_times

    def slowly(paths, *given, **named):
        if len(paths) == 12:
            waiting.set()
            assert go.wait(60)
        return read(paths, *given, **named)

    _open(tab, app, long)
    _choose(tab)
    monkeypatch.setattr(viewer_catalogue, "_read_times", slowly)
    try:
        add_files(tab, 2)
        tab.fill("#f-simdir", one)
        tab.wait_for_function("() => !document.getElementById('vw-apply').disabled", timeout=30000)
        tab.click("#vw-apply")
        tab.wait_for_selector(f"{part(2, 'body')}:not([hidden])", timeout=60000)
        assert waiting.wait(30) and not app.viewers[2].catalogue.times_complete
        tab.locator("[data-panel='1']").dispatch_event("pointerdown")
        _link(tab, "difference")
        assert "one year only" not in tab.inner_text("#vw-read-notes")
    finally:
        go.set()
    tab.wait_for_function("() => document.getElementById('vw-read-notes').innerText.includes('one year only')", timeout=30000)
    _settled(tab)
    assert tab.inner_text("#vw-read-notes") == "one has one year only (1995), so its months are matched with every year of long."
    assert _difference(tab) == pytest.approx(float(ours[2000, 1, 1][0] - theirs[1995, 1, 1][0]), rel=0.006)
    # played through a year's end, every map is of its own month
    tab.locator("#vw-shared-side [data-vw=step]").fill("10")
    tab.wait_for_timeout(400)
    _settled(tab)
    tab.click("#vw-shared-side [data-vw=play]")
    tab.wait_for_function("() => Number(document.querySelector('#vw-shared-side [data-vw=step]').value) >= 14", timeout=60000)
    tab.click("#vw-shared-side [data-vw=play]")
    _settled(tab)
    first, second = (tab.inner_text(part(number, "at"))[:10] for number in (1, 2))
    assert first[:4] == "2001" and second == f"1995{first[4:]}"



# ---- colours of the area shown ----
def _go(tab, number, west, east, south, north):
    """Puts a map where it is asked for, as a zoom would, and waits for its colours."""
    tab.evaluate("""([number, west, east, south, north]) => {
        const view = Object.values(Bokeh.index).filter((v) => v.model && v.model.type === "Figure").find((v) => {
          let node = v.el;
          while (node && !(node.matches && node.matches(".vw-panel"))) node = node.parentNode || node.host;
          return node && node.offsetParent && (node.dataset.panel || "0") === String(number);
        });
        view.model.x_range.setv({ start: west, end: east });
        view.model.y_range.setv({ start: south, end: north });
    }""", [number, west, east, south, north])
    tab.wait_for_timeout(700)


def _cells(folder, box, month=0, name="thetao", convert=0.0):
    """The least and greatest xarray has at the surface of the cells any of which is in a box."""
    west, east, south, north = box
    with xr.open_dataset(os.path.join(str(folder), "model.nc"), decode_times=False) as ds:
        data = ds[name].isel(time=month, lev=0)
        half = float(ds["lat"][1] - ds["lat"][0]) / 2
        lon = (data["lon"] + 180) % 360 - 180
        shown = data.where((lon + half > west) & (lon - half < east) & (data["lat"] + half > south) & (data["lat"] - half < north))
        return [float(shown.min()) + convert, float(shown.max()) + convert]


def _palette(tab):
    """The first colour of the only map there is."""
    return tab.evaluate("""() => String(Object.values(Bokeh.index).find((v) => v.model && v.model.type === "Figure")
        .model.right.find((one) => one.type === "ColorBar").color_mapper.palette[0])""")


BOX = [-9.5, -3.5, 50.5, 54.5]


def test_the_colours_of_linked_maps_follow_the_area(page, tmp_path):
    tab, app = page
    one = model(tmp_path / "one", offset=30)
    # in kelvin, on longitudes of 0 to 360 and a finer grid: 5 degrees warmer
    two = model(tmp_path / "two", offset=35 + 273.15, units="K", lon=(340, 370), step=1.0)
    _open(tab, app, one, two)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab, "difference")
    whole = _maps(tab)
    _go(tab, 1, *BOX)
    a, b = _cells(one, BOX), _cells(two, BOX, convert=-273.15)
    maps = _maps(tab)
    assert maps[1]["range"] == pytest.approx(BOX) and maps[2]["range"] == pytest.approx(BOX)
    assert maps[1]["clim"] == maps[2]["clim"] == pytest.approx([min(a[0], b[0]), max(a[1], b[1])], abs=1e-6)
    assert maps[1]["clim"] != whole[1]["clim"]
    # the difference is about 0, to the largest shown
    low, high = maps[0]["clim"]
    assert low == -high and high == pytest.approx(5, abs=0.6)
    assert f"({float(f'{high:.3g}'):g})" in tab.get_attribute("#vw-diff-limit", "placeholder")
    # the next time is fitted to the same area
    tab.click("#vw-shared-side [data-vw=next]")
    _settled(tab)
    a, b = _cells(one, BOX, 1), _cells(two, BOX, 1, convert=-273.15)
    assert _maps(tab)[2]["clim"] == pytest.approx([min(a[0], b[0]), max(a[1], b[1])], abs=1e-6)
    # land alone keeps what there was
    kept = _maps(tab)
    _go(tab, 1, -19.5, -17.5, 40.5, 42.5)
    assert [_maps(tab)[n]["clim"] for n in (0, 1, 2)] == [kept[n]["clim"] for n in (0, 1, 2)]
    # side by side, and swiped, the same; a largest difference that is typed stays
    tab.click("#vw-link-views [data-view=swipe]")
    _settled(tab)
    _go(tab, 1, *BOX)
    assert _maps(tab)[1]["clim"] == pytest.approx([min(a[0], b[0]), max(a[1], b[1])], abs=1e-6)
    assert _maps(tab)[1]["frame"] == pytest.approx(_maps(tab)[2]["frame"], abs=1)
    tab.click("#vw-link-views [data-view=difference]")
    _settled(tab)
    tab.fill("#vw-diff-limit", "8")
    tab.wait_for_timeout(600)
    _settled(tab)
    _go(tab, 1, -5, 5, 50, 58)
    assert _maps(tab)[0]["clim"] == [-8, 8]


def test_linked_maps_open_on_the_colours_of_the_area_they_share(page, tmp_path):
    tab, app = page
    one, two = model(tmp_path / "one", offset=30), model(tmp_path / "two", offset=30, lon=(-6, 4), step=1.0)
    _open(tab, app, one, two)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab)
    a, b = _cells(one, [-6, 4, 40, 60]), _cells(two, [-6, 4, 40, 60])
    assert _maps(tab)[1]["clim"] == _maps(tab)[2]["clim"] == pytest.approx([min(a[0], b[0]), max(a[1], b[1])])


def test_the_colours_of_one_map_follow_the_area(page, tmp_path):
    tab, app = page
    folder = model(tmp_path / "one")
    _open(tab, app, folder)
    _choose(tab)
    # values either side of 0 are red and blue about it, until those shown are on one side only
    assert _maps(tab)[1]["clim"] == [-19, 19]
    diverging, start = _palette(tab), _maps(tab)[1]["range"]
    box = [2.5, 8.5, 50, 56]
    asked = []
    tab.on("request", lambda request: asked.append(request.url) if "api/viewer/plot" in request.url else None)
    _go(tab, 1, *box)
    assert _maps(tab)[1]["clim"] == pytest.approx(_cells(folder, box)) and _palette(tab) != diverging
    assert not asked
    _go(tab, 1, *start)
    assert _maps(tab)[1]["clim"] == [-19, 19] and _palette(tab) == diverging
    # a logarithmic scale is of the positive values alone
    tab.check("[data-vw=log]")
    _settled(tab)
    assert _maps(tab)[1]["clim"] == pytest.approx([1, 9])
    _go(tab, 1, *box)
    assert _maps(tab)[1]["clim"] == pytest.approx(_cells(folder, box))
    tab.uncheck("[data-vw=log]")
    _settled(tab)
    # a limit typed stays, and the other follows
    tab.click("[data-vw=scale-fixed]")
    tab.fill("[data-vw=vmin]", "1")
    tab.wait_for_timeout(600)
    _settled(tab)
    assert _maps(tab)[1]["clim"] == pytest.approx([1, _cells(folder, box)[1]])
    tab.fill("[data-vw=vmax]", "40")
    tab.wait_for_timeout(600)
    _settled(tab)
    _go(tab, 1, *start)
    assert _maps(tab)[1]["clim"] == [1, 40]
    tab.click("[data-vw=scale-auto]")
    _settled(tab)
    # a colour map picked stays
    tab.select_option("[data-vw=cmap]", "plasma")
    _settled(tab)
    picked = _palette(tab)
    _go(tab, 1, *box)
    assert _palette(tab) == picked and _maps(tab)[1]["clim"] == pytest.approx(_cells(folder, box))


def test_an_animation_has_the_colours_of_the_area(page, tmp_path):
    tab, app = page
    one, two = model(tmp_path / "one", offset=30), model(tmp_path / "two", offset=33)
    _open(tab, app, one, two)
    _choose(tab)
    tab.locator("[data-panel='1']").dispatch_event("pointerdown")
    _link(tab)
    run = lambda box: [min(_cells(one, box, month)[0] for month in range(3)), max(_cells(two, box, month)[1] for month in range(3))]  # noqa: E731
    _go(tab, 1, *BOX)
    asked = []
    tab.on("request", lambda request: asked.append(request.url) if "viewer/linked?" in request.url else None)
    play = "#vw-shared-side [data-vw=play]"
    tab.click(play)
    tab.wait_for_function("() => document.querySelector('#vw-shared-side [data-vw=step]').value === '2'", timeout=30000)
    assert _maps(tab)[1]["clim"] == _maps(tab)[2]["clim"] == pytest.approx(run(BOX))
    # and so is each one as it comes on show
    seen = tab.evaluate("""async () => {
        const seen = new Set(), until = performance.now() + 2000;
        while (performance.now() < until) {
          let views = [];
          try { views = Object.values(Bokeh.index); } catch (error) { /* a figure is being added */ }
          for (const view of views) {
            let node = view.el;
            while (node && !(node.classList && node.classList.contains("is-back"))) node = node.parentNode || node.host;
            const bar = view.model && view.model.right && view.model.right.find((one) => one.type === "ColorBar");
            if (!node && bar) seen.add(`${bar.color_mapper.low} ${bar.color_mapper.high}`);
          }
          await new Promise(requestAnimationFrame);
        }
        return [...seen];
    }""")
    assert [[float(end) for end in one.split()] for one in seen] == [pytest.approx(run(BOX))]
    # moved while it plays: it goes on, to the scale of the new area, with the frames it has
    tab.wait_for_timeout(1500)
    before, other = len(asked), [0.5, 5.5, 46.5, 51.5]
    _go(tab, 1, *other)
    tab.wait_for_timeout(1500)
    assert tab.get_attribute(play, "aria-pressed") == "true" and len(asked) == before
    assert _maps(tab)[1]["clim"] == _maps(tab)[2]["clim"] == pytest.approx(run(other))
    tab.click(play)
    _settled(tab)
    # and it is kept once it stops, for the area shown
    _go(tab, 1, *BOX)
    tab.wait_for_timeout(500)
    assert _maps(tab)[1]["clim"] == pytest.approx(run(BOX))


def test_the_page_makes_limits_as_the_server_does(page):
    from oceanval.viewer_plots import colour_limits

    tab, _ = page
    text = tab.evaluate("() => [...document.scripts].map((one) => one.textContent).join('\\n')")
    made = re.search(r"  function colourLimits\(.*?\n  }\n", text, re.S).group(0)
    values = [[-1, 3], [-1.8, 31], [-4.6, 5500], [-3000, 1e-6], [1, 3], [2, 2], [0, 0], [-2, -2], [-5, -1], [0, 4], []]
    typed = [(None, None), (0.5, None), (None, 2.5), (0.5, 2.5), (10, None), (None, -10)]
    for ends in values:
        for low, high in typed:
            for log in (False, True):
                (vmin, vmax), diverging = colour_limits(ends, low, high, log)
                got = tab.evaluate(f"([ends, low, high, log]) => {{ {made} return colourLimits(ends, low, high, log); }}", [ends, low, high, log])
                assert got == {"low": pytest.approx(vmin), "high": pytest.approx(vmax), "diverging": diverging}, (ends, low, high, log)

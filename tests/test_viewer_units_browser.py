"""The Change units pop-out of the viewer's panels, in a browser (see oceanval.viewer_units). Skipped where Chromium is not
installed."""

import pytest
from test_app import leftover_dir  # noqa: F401 (autouse)
from test_viewer_browser import page  # noqa: F401 (a fixture)
from test_viewer_linked import _choose, _link, _maps, _open, _settled, _values, model, part

DIALOG = "#vw-units-dialog"


def _boxes(tab, number):
    return [tab.input_value(f"#vw-units-body input[data-units-key='{number}'][data-units-box={box}]") for box in ("multiplier", "adder")]


def _pop_out(tab, number=1):
    tab.click(part(number, "units-change") if tab.is_visible(part(number, "units-change")) else "#vw-shared-side [data-vw=units-change]")
    tab.wait_for_selector(f"{DIALOG}:not([hidden])")
    tab.wait_for_selector("#vw-units-body input")


def _show_in(tab, units):
    tab.fill("#vw-units-show", units)
    tab.wait_for_function("(units) => [...document.querySelectorAll('#vw-units-body tr:first-child td:nth-child(3)')].every((one) => one.innerText === units)", arg=units)


def _apply(tab):
    tab.click("#vw-units-apply")
    tab.wait_for_selector(DIALOG, state="hidden")
    _settled(tab)


def test_a_panels_units_are_changed_and_put_back(page, tmp_path):
    tab, app = page
    # the longitude + 30, and 10 more a month, in kelvin (never below 0 °C: the scale of values either side of 0 is even about it)
    _open(tab, app, model(tmp_path / "one", offset=273.15 + 30, units="K"))
    assert tab.is_hidden(part(1, "units"))
    _choose(tab)
    before = _maps(tab)[1]["clim"]
    assert tab.inner_text(f"{part(1, 'info')} [data-units]") == "K"
    _pop_out(tab)
    assert tab.input_value("#vw-units-show") == "K" and _boxes(tab, 1) == ["", ""] and tab.is_hidden("#vw-units-undo")
    _show_in(tab, "degC")
    # OceanVal's own number, in bold
    assert _boxes(tab, 1) == ["", "-273.15"] and tab.locator("#vw-units-body .is-oceanval[data-units-box=adder]").count() == 1
    _apply(tab)
    assert _maps(tab)[1]["clim"] == pytest.approx([one - 273.15 for one in before], abs=0.01)
    assert tab.inner_text(f"{part(1, 'info')} [data-units]") == "°C (in the files: K)"
    # as it was left, and back
    _pop_out(tab)
    assert tab.input_value("#vw-units-show") == "degC" and _boxes(tab, 1) == ["", "-273.15"]
    tab.click("#vw-units-undo")
    tab.wait_for_selector(DIALOG, state="hidden")
    _settled(tab)
    assert _maps(tab)[1]["clim"] == pytest.approx(before) and tab.inner_text(f"{part(1, 'info')} [data-units]") == "K"


def test_units_that_cannot_be_told_ask_for_the_numbers(page, tmp_path):
    tab, app = page
    _open(tab, app, model(tmp_path / "one"))
    _choose(tab)
    before = _maps(tab)[1]["clim"]
    _pop_out(tab)
    _show_in(tab, "apples")
    assert tab.locator("#vw-units-body input.is-needed").count() == 2
    # with no numbers the map stays as it is, and the panel says so
    _apply(tab)
    assert _maps(tab)[1]["clim"] == before
    assert "which cannot be converted to apples" in tab.inner_text(part(1, "units-doubt"))
    _pop_out(tab)
    tab.fill("#vw-units-body input[data-units-box=multiplier]", "0")
    tab.click("#vw-units-apply")
    tab.wait_for_selector("#vw-units-body input.is-invalid")
    assert "not 0" in tab.inner_text("#vw-units-body .units__error")
    tab.fill("#vw-units-body input[data-units-box=multiplier]", "2")
    _apply(tab)
    assert _maps(tab)[1]["clim"] == pytest.approx([2 * one for one in before]) and tab.inner_text(part(1, "units-doubt")) == ""
    # Escape leaves it as it was
    _pop_out(tab)
    _show_in(tab, "pears")
    tab.keyboard.press("Escape")
    assert tab.is_hidden(DIALOG) and app.viewers[1].units.chosen == {"thetao": "apples"}


def test_every_map_that_moves_together_is_in_it(page, tmp_path):
    tab, app = page
    _open(tab, app, model(tmp_path / "one"), model(tmp_path / "two", offset=273.15 + 2, units="K"))
    _choose(tab)
    _link(tab)
    _pop_out(tab)
    assert tab.locator("#vw-units-body tr[data-units-row] strong").all_text_contents() == ["one", "two"]
    assert _boxes(tab, 2) == ["", "-273.15"]
    tab.keyboard.press("Escape")
    _values(tab, 1, 1, 51, "one 1, two 3 (°C)")
    # the units of the first are everyone's
    _pop_out(tab)
    _show_in(tab, "K")
    assert _boxes(tab, 1) == ["", "273.15"] and _boxes(tab, 2) == ["", ""]
    _apply(tab)
    _values(tab, 1, 1, 51, "one 274, two 276 (K)")
    _pop_out(tab)
    tab.fill("#vw-units-body input[data-units-key='2'][data-units-box=adder]", "10")
    _apply(tab)
    _values(tab, 2, 1, 51, "one 274, two 286 (K)")
    assert "two is shown as its value + 10, as you set." in tab.inner_text("#vw-read-notes")

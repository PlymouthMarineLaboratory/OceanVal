"""Light or dark: the button at the top right of the OceanVal window (the user's choice, 2026-12-24).

Light is the default. The choice is kept in the home .oceanvalrc's settings as "appearance", for every window, and a page
is drawn in it from the start (data-theme="dark" on <html>, set by recipes_gui.render_page). A "theme" left in a file
from the window's old colour themes changes nothing."""

import json
import re
import urllib.error
import urllib.parse
import urllib.request

import pytest

from oceanval import recipes_gui, user_settings
from oceanval.app import App
from oceanval.recipes_gui import RecipePage, recipe_rows


def _dark(html):
    return re.search(r'<html lang="en"[^>]*data-theme="dark"', html) is not None


class TestSetting:
    def test_light_is_the_default(self, oceanvalrc):
        assert user_settings.load()["appearance"] == "light"

    def test_dark_is_kept_with_the_other_settings(self, oceanvalrc):
        oceanvalrc.write_text(json.dumps({"settings": {"data_store_use": "fallback"}}))
        assert user_settings.save({"appearance": "dark"})["appearance"] == "dark"
        assert json.loads(oceanvalrc.read_text())["settings"] == {"data_store_use": "fallback", "appearance": "dark"}
        assert user_settings.load()["data_store_use"] == "fallback"

    @pytest.mark.parametrize("value", ["blue", "Dark", "", None, True])
    def test_anything_but_light_or_dark_is_refused(self, oceanvalrc, value):
        with pytest.raises(ValueError):
            user_settings.save({"appearance": value})
        assert not oceanvalrc.exists()

    def test_a_value_that_cannot_be_used_is_read_as_light(self, oceanvalrc):
        oceanvalrc.write_text(json.dumps({"settings": {"appearance": "silver"}}))
        assert user_settings.load()["appearance"] == "light"

    def test_a_theme_left_from_the_old_colour_themes_does_not_make_it_dark(self, oceanvalrc):
        oceanvalrc.write_text(json.dumps({"settings": {"theme": "dark"}}))
        assert user_settings.load()["appearance"] == "light"
        assert not _dark(recipes_gui.render_page("oceanval_app.html", {}))


class TestPage:
    @pytest.mark.parametrize("template", ["oceanval_app.html", "create_recipes_gui.html"])
    def test_a_page_is_light_unless_dark_is_chosen(self, oceanvalrc, template):
        assert not _dark(recipes_gui.render_page(template, {}))
        user_settings.save({"appearance": "dark"})
        assert _dark(recipes_gui.render_page(template, {}))

    def test_every_colour_has_a_dark_value(self):
        # a colour token added to :root without a dark value would stay light in a dark window
        css = (recipes_gui.importlib.resources.files("oceanval") / "data" / "gui.css").read_text()
        light = re.search(r":root \{(.*?)\n\}", css, re.S).group(1)
        dark = re.search(r'html\[data-theme="dark"\] \{(.*?)\n\}', css, re.S).group(1)
        colours = {
            name for name, value in re.findall(r"(--[a-z0-9-]+):\s*([^;]+);", light)
            if re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", value) and not value.lstrip().startswith("url(")
        }
        # the terminal pictures are a terminal's own colours, the same light or dark
        colours = {name for name in colours if not name.startswith("--term-")}
        missing = colours - set(re.findall(r"(--[a-z0-9-]+):", dark))
        assert missing == set()


def _post(url, path, body, token):
    parts = urllib.parse.urlsplit(url)
    request = urllib.request.Request(
        f"{parts.scheme}://{parts.netloc}{path}",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "X-OceanVal-Token": token},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


@pytest.fixture
def recipes_page():
    page = RecipePage(recipe_rows({"temperature": "thetao"}, "nwes"), {"thetao"},
                      {"simdir": "/sim", "domain": "nwes", "out": "/out/matchup.py"}, lambda *chosen: "/out/matchup.py")
    page.start()
    yield page
    page.close()


class TestRecipesWindow:
    """create_recipes() on its own, with a server of its own, keeps the choice too."""

    def test_the_choice_is_saved(self, recipes_page, oceanvalrc):
        status, reply = _post(recipes_page.url, "/appearance", {"appearance": "dark"}, recipes_page.token)
        assert (status, reply["ok"], reply["settings"]["appearance"]) == (200, True, "dark")
        assert user_settings.load()["appearance"] == "dark"

    def test_a_choice_that_cannot_be_used_is_refused(self, recipes_page, oceanvalrc):
        status, reply = _post(recipes_page.url, "/appearance", {"appearance": "purple"}, recipes_page.token)
        assert status == 400 and not reply["ok"]
        assert not oceanvalrc.exists()

    def test_the_choice_needs_the_token(self, recipes_page, oceanvalrc):
        assert _post(recipes_page.url, "/appearance", {"appearance": "dark"}, "wrong")[0] == 403
        assert not oceanvalrc.exists()


@pytest.fixture
def app(tmp_path):
    app = App(cwd=str(tmp_path))
    app.leftovers_asked = True
    yield app
    app.close()


def _saved(page, oceanvalrc, value):
    """Waits for the button's choice to reach the settings file (the page saves it after the click)."""
    for _ in range(100):
        if oceanvalrc.exists() and json.loads(oceanvalrc.read_text()).get("settings", {}).get("appearance") == value:
            return True
        page.wait_for_timeout(100)
    return False


def _theme(page):
    return page.evaluate("document.documentElement.dataset.theme || 'light'")


class TestButton:
    def test_the_button_switches_and_the_choice_is_kept(self, browser, app, oceanvalrc):
        url = app.start()
        page = browser.new_page(viewport={"width": 1300, "height": 900})
        other = browser.new_page(viewport={"width": 1300, "height": 900})
        errors = []
        for tab in (page, other):
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.goto(url)
            tab.wait_for_selector("#view-home:not([hidden])")
        try:
            button = page.locator("#appearance-toggle")
            # light at first: a grey pill (it is pressed), at the top right, saying where it goes
            assert _theme(page) == "light"
            assert button.inner_text() == "Dark"
            assert "btn--ghost" in button.get_attribute("class")
            box, masthead = button.bounding_box(), page.locator(".masthead .wrap").bounding_box()
            assert box["x"] + box["width"] > masthead["x"] + masthead["width"] - 60
            assert box["y"] < masthead["y"] + masthead["height"]

            button.click()
            assert _theme(page) == "dark"
            assert button.inner_text() == "Light"
            # kept for every window, and an open tab follows
            assert _saved(page, oceanvalrc, "dark")
            other.wait_for_function("document.documentElement.dataset.theme === 'dark'", timeout=10000)
            assert other.locator("#appearance-toggle").inner_text() == "Light"
            # a page opened afresh is dark from the start
            page.reload()
            page.wait_for_selector("#view-home:not([hidden])")
            assert _theme(page) == "dark"
            # light text on the charcoal page
            colours = page.evaluate("""() => {
                const style = getComputedStyle(document.body);
                return [style.color, style.backgroundColor];
            }""")
            assert colours == ["rgb(236, 236, 238)", "rgb(30, 30, 32)"]

            page.locator("#appearance-toggle").click()
            assert _theme(page) == "light"
            assert page.locator("#appearance-toggle").inner_text() == "Dark"
            assert _saved(page, oceanvalrc, "light")
            assert errors == []
        finally:
            page.close()
            other.close()

    def test_the_next_session_opens_as_the_last_one_was_left(self, browser, tmp_path, oceanvalrc):
        # the user's rule (2026-12-24): dark chosen in one session, the next oceanval starts dark, and light likewise
        for value in ("dark", "light"):
            first = App(cwd=str(tmp_path)); first.leftovers_asked = True
            page = browser.new_page()
            try:
                page.goto(first.start())
                page.wait_for_selector("#view-home:not([hidden])")
                if _theme(page) != value:
                    page.click("#appearance-toggle")
                assert _saved(page, oceanvalrc, value)
            finally:
                page.close()
                first.close()
            following = App(cwd=str(tmp_path)); following.leftovers_asked = True
            page = browser.new_page()
            try:
                page.goto(following.start())
                page.wait_for_selector("#view-home:not([hidden])")
                assert _theme(page) == value
                assert page.locator("#appearance-toggle").inner_text() == ("Light" if value == "dark" else "Dark")
            finally:
                page.close()
                following.close()

    def test_the_recipes_window_has_the_button(self, browser, recipes_page, oceanvalrc):
        page = browser.new_page(viewport={"width": 1300, "height": 900})
        try:
            page.goto(recipes_page.url)
            page.wait_for_selector("#appearance-toggle")
            page.click("#appearance-toggle")
            assert _theme(page) == "dark"
            assert page.locator("#appearance-toggle").inner_text() == "Light"
            assert _saved(page, oceanvalrc, "dark")
        finally:
            page.close()

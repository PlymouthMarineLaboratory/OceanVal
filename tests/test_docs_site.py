"""What the website (docs-site/) tells search engines, and the links between its pages.

The files are only read: no server, browser or network.
"""

import html
import json
import os
import re

import pytest

SITE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs-site")
BASE = "https://plymouthmarinelaboratory.github.io/OceanVal/"

# old addresses, which only send the reader to app.html
STUBS = ("browser.html", "quickstart.html")

if not os.path.isdir(SITE):
    pytest.skip("docs-site is not present", allow_module_level=True)

PAGES = {}
for _name in sorted(os.listdir(SITE)):
    if _name.endswith(".html"):
        with open(os.path.join(SITE, _name), encoding="utf-8") as _file:
            PAGES[_name] = _file.read()
LIVE = tuple(name for name in PAGES if name not in STUBS)


def address(name):
    return BASE if name == "index.html" else BASE + name


def one(pattern, name):
    """The one match of `pattern` in a page: a second title or canonical is as wrong as none."""
    found = re.findall(pattern, PAGES[name])
    assert len(found) == 1, f"{name}: {len(found)} matches of {pattern}"
    return html.unescape(found[0])


def title(name):
    return one(r"<title>([^<]*)</title>", name)


def description(name):
    return one(r'<meta name="description" content="([^"]*)">', name)


class TestHeads:
    @pytest.mark.parametrize("name", LIVE)
    def test_title_and_description_fit_in_a_search_result(self, name):
        assert "OceanVal" in title(name)
        assert len(title(name)) <= 65
        assert 100 <= len(description(name)) <= 165

    def test_no_two_pages_share_a_title_or_description(self):
        for read in (title, description):
            assert len({read(name) for name in LIVE}) == len(LIVE)

    @pytest.mark.parametrize("name", LIVE)
    def test_canonical_and_link_preview_match_the_page(self, name):
        assert one(r'<link rel="canonical" href="([^"]*)">', name) == address(name)
        assert one(r'<meta property="og:url" content="([^"]*)">', name) == address(name)
        assert one(r'<meta property="og:title" content="([^"]*)">', name) == title(name)
        assert one(r'<meta property="og:description" content="([^"]*)">', name) == description(name)

    @pytest.mark.parametrize("name", LIVE)
    def test_the_preview_image_is_on_the_site(self, name):
        image = one(r'<meta property="og:image" content="([^"]*)">', name)
        assert image.startswith(BASE)
        assert os.path.exists(os.path.join(SITE, image[len(BASE):]))

    @pytest.mark.parametrize("name", LIVE)
    def test_one_main_heading(self, name):
        assert len(re.findall(r"<h1[ >]", PAGES[name])) == 1

    @pytest.mark.parametrize("name", tuple(PAGES))
    def test_no_page_is_hidden_from_search(self, name):
        assert "noindex" not in PAGES[name]

    @pytest.mark.parametrize("name", STUBS)
    def test_an_old_address_names_the_page_it_moved_to(self, name):
        assert one(r'<link rel="canonical" href="([^"]*)">', name) == BASE + "app.html"
        assert '<meta http-equiv="refresh" content="0; url=app.html">' in PAGES[name]


class TestSite:
    def test_the_sitemap_lists_the_live_pages(self):
        with open(os.path.join(SITE, "sitemap.xml"), encoding="utf-8") as file:
            listed = re.findall(r"<loc>([^<]*)</loc>", file.read())
        assert sorted(listed) == sorted(address(name) for name in LIVE)

    def test_the_home_page_is_verified_with_google(self):
        assert one(r'<meta name="google-site-verification" content="([^"]*)" />', "index.html")

    def test_the_structured_data_describes_the_home_page(self):
        found = re.findall(
            r'<script type="application/ld\+json">(.*?)</script>', PAGES["index.html"], re.S
        )
        assert len(found) == 1
        data = json.loads(found[0])
        assert data["name"] == "OceanVal"
        assert data["url"] == BASE
        assert data["description"] == description("index.html")


@pytest.mark.parametrize("name", tuple(PAGES))
def test_links_go_to_a_page_and_section_that_exist(name):
    broken = []
    for link in sorted(set(re.findall(r'(?:href|src|poster)="([^"]+)"', PAGES[name]))):
        if re.match(r"[a-z]+:|//", link):
            continue
        path, _, section = html.unescape(link).partition("#")
        path = path.partition("?")[0] or name
        if not os.path.exists(os.path.join(SITE, path)):
            broken.append(link)
        elif section and path in PAGES and f'id="{section}"' not in PAGES[path]:
            broken.append(link)
    assert not broken

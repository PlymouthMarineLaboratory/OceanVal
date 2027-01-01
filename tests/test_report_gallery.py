"""A report's Report view and Gallery view (oceanval.report_gallery): a tile for
each figure and table, opened with its caption in a pop-out, in the reports of
validate() and of analyze() and compare_simulations(), whose gallery is grouped
by the options picked."""

import os

import pytest

from oceanval import report_gallery

# a page as nbconvert writes it: a section of two figures (one of two images, one captioned without a
# gallery title), a section of one table, and an image with no caption
PAGE = """<!doctype html><html><head><title>t</title>{head}</head>
<body class="jp-Notebook"><aside class="oceanval-sidebar"><div class="oceanval-nav-sections"></div></aside><main>
<div class="jp-Cell"><div class="jp-OutputArea-child"><h1>Nitrate validation</h1></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><h2>Maps¶</h2></div></div>
<div class="jp-OutputArea-child"><img src="data:image/png;base64,{pixel}"></div>
<div class="jp-OutputArea-child"><img src="data:image/png;base64,{pixel}"></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><p><strong>Figure 1</strong>: The maps.<span class="ov-gallery-title" data-title="Annual maps"></span></p></div></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><img src="data:image/png;base64,{pixel}"></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><p><strong>Figure 2</strong>: Bias of the model. A positive bias is too high.</p></div></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><h2>Statistics</h2></div></div>
<div class="jp-OutputArea-child"><table><tr><td>0.5</td></tr></table></div>
<div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><p><strong>Table 1</strong>: The numbers.<span class="ov-gallery-title" data-title="Statistics &amp; more"></span></p></div></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><img src="data:image/png;base64,{pixel}"></div></div>
</main></body></html>"""
PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


@pytest.fixture
def pages(tmp_path):
    for name in ("one", "two"):
        (tmp_path / f"{name}.html").write_text(
            PAGE.format(head=report_gallery.style() + report_gallery.script(), pixel=PIXEL)
        )
    return tmp_path


def test_the_two_views_in_a_browser(browser, pages):
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(f"file://{pages / 'one.html'}")
        switch = page.locator(".oceanval-sidebar .ov-view-switch button")
        assert switch.all_text_contents() == ["Report view", "Gallery view"]
        # Gallery view first, as nothing has been chosen
        assert switch.nth(1).get_attribute("aria-pressed") == "true"
        assert page.is_visible("#ov-gallery") and not page.locator("main > .jp-Cell img").first.is_visible()
        # Report view is the page as it is
        switch.nth(0).click()
        assert switch.nth(0).get_attribute("aria-pressed") == "true"
        assert page.is_hidden("#ov-gallery") and page.locator("main > .jp-Cell img").first.is_visible()
        switch.nth(1).click()
        # a tile for each figure and table with a caption, under the title, titled by its gallery title
        # or else its caption's first sentence
        assert page.is_visible("#ov-gallery") and page.is_visible("h1")
        tiles = page.locator(".ov-tile")
        assert tiles.locator(".ov-tile__label").all_text_contents() == ["Figure 1", "Figure 2", "Table 1"]
        assert tiles.locator(".ov-tile__title").all_text_contents() == ["Annual maps", "Bias of the model", "Statistics & more"]
        assert tiles.nth(0).locator("img").count() == 1 and tiles.nth(2).locator("svg").count() == 1
        assert not page.locator("main > .jp-Cell img").first.is_visible()
        # the section of two is a coloured group, its question once before its tiles; the lone table is not
        groups = page.locator(".ov-group")
        assert groups.count() == 1
        assert groups.locator(".ov-group__title").text_content() == "Maps"
        assert groups.locator(".ov-tile__label").all_text_contents() == ["Figure 1", "Figure 2"]
        assert page.locator("#ov-gallery > .ov-tile .ov-tile__label").all_text_contents() == ["Table 1"]
        # no row leaves a gap: in the gallery and in each group, every row's last tile reaches the right edge
        for width in (1400, 1000, 760):
            page.set_viewport_size({"width": width, "height": 900})
            short_rows = page.evaluate("""() => {
              const short = [];
              for (const box of document.querySelectorAll('#ov-gallery, .ov-group__tiles')) {
                const right = box.getBoundingClientRect().right
                  - parseFloat(getComputedStyle(box).paddingRight) - parseFloat(getComputedStyle(box).borderRightWidth);
                const rows = {};
                for (const child of box.children) {
                  const r = child.getBoundingClientRect();
                  rows[Math.round(r.top)] = Math.max(rows[Math.round(r.top)] || 0, r.right);
                }
                for (const end of Object.values(rows)) if (Math.abs(end - right) > 1) short.push([box.id || box.className, end, right]);
              }
              return short;
            }""")
            assert short_rows == [], (width, short_rows)
        colour = tiles.nth(0).evaluate("t => getComputedStyle(t).borderTopColor")
        assert colour == "rgb(15, 124, 124)"
        assert tiles.nth(2).evaluate("t => getComputedStyle(t).borderTopColor") != colour
        # the pop-out: both images of the figure, its section, and its caption
        tiles.nth(0).click()
        assert page.text_content("#ov-dialog-title") == "Figure 1: Annual maps"
        assert page.text_content(".ov-dialog__section") == "Maps"
        assert page.locator(".ov-dialog__body img").count() == 2
        assert "The maps." in page.text_content(".ov-dialog__body")
        page.keyboard.press("Escape")
        assert page.locator(".ov-dialog").is_hidden()
        tiles.nth(2).click()
        assert page.text_content(".ov-dialog__body td") == "0.5"
        page.click(".ov-dialog__close")
        # the view chosen holds on the next page
        page.goto(f"file://{pages / 'two.html'}")
        assert page.is_visible("#ov-gallery")
        page.locator(".ov-view-switch button").nth(0).click()
        assert page.is_hidden("#ov-gallery")
        # Report view, once chosen, holds on the next page
        page.goto(f"file://{pages / 'one.html'}")
        assert page.is_hidden("#ov-gallery") and page.locator("main > .jp-Cell img").first.is_visible()
        assert errors == []
    finally:
        page.close()


def test_a_page_with_no_figures_opens_in_report_view(browser, tmp_path):
    # nothing chosen: a page with no figure or table has nothing for a gallery, so its text shows;
    # a chosen Gallery view is still kept
    text = PAGE.split("<div class=\"jp-Cell\"><div class=\"jp-OutputArea-child\"><div class=\"jp-RenderedMarkdown\"><h2>Maps")[0]
    head = report_gallery.style() + report_gallery.script()
    (tmp_path / "text.html").write_text(
        (text + "<div class=\"jp-Cell\"><p>Only words.</p></div></main></body></html>").format(head=head, pixel=PIXEL)
    )
    page = browser.new_page()
    try:
        page.goto(f"file://{tmp_path / 'text.html'}")
        assert page.locator(".ov-view-switch button").nth(0).get_attribute("aria-pressed") == "true"
        assert page.is_hidden("#ov-gallery") and page.is_visible("text=Only words.")
        page.locator(".ov-view-switch button").nth(1).click()
        page.goto(f"file://{tmp_path / 'text.html'}")
        assert page.is_visible("#ov-gallery")
    finally:
        page.close()


def test_a_tall_figure_scrolls_in_the_pop_out(browser, tmp_path):
    # a figure four times as tall as the window: the pop-out stays within the window, and its body scrolls to the caption
    import base64

    tall = base64.b64encode(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="4000"><rect width="1000" height="4000" fill="teal"/></svg>'
    ).decode()
    page_html = PAGE.format(head=report_gallery.style() + report_gallery.script(), pixel=PIXEL).replace(
        f"data:image/png;base64,{PIXEL}", f"data:image/svg+xml;base64,{tall}", 1
    )
    (tmp_path / "tall.html").write_text(page_html)
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    try:
        page.goto(f"file://{tmp_path / 'tall.html'}")
        page.locator(".ov-view-switch button").nth(1).click()
        page.locator(".ov-tile").nth(0).click()
        card = page.locator(".ov-dialog__card").bounding_box()
        assert card["y"] >= 0 and card["y"] + card["height"] <= 800
        assert page.is_visible(".ov-dialog__close")
        body = page.locator(".ov-dialog__body")
        assert body.evaluate("b => b.scrollHeight > b.clientHeight + 1000")
        # the page behind is still while it is open
        assert page.evaluate("getComputedStyle(document.body).overflow") == "hidden"
        caption = page.locator(".ov-dialog__caption")
        assert not caption.evaluate(
            "c => c.getBoundingClientRect().top < document.querySelector('.ov-dialog__body').getBoundingClientRect().bottom"
        )
        body.hover()
        for _ in range(30):
            page.mouse.wheel(0, 400)
        page.wait_for_function("(() => { const b = document.querySelector('.ov-dialog__body');"
                               " return b.scrollTop + b.clientHeight >= b.scrollHeight - 2; })()")
        assert caption.evaluate(
            "c => c.getBoundingClientRect().top < document.querySelector('.ov-dialog__body').getBoundingClientRect().bottom"
        )
        page.keyboard.press("Escape")
        assert page.evaluate("getComputedStyle(document.body).overflow") != "hidden"
    finally:
        page.close()


def _arrows_beside_the_card(page):
    # the previous arrow left of the card, the next right of it, both in the window and level with the card's middle
    card = page.locator(".ov-dialog__card").bounding_box()
    prev = page.locator(".ov-dialog__nav--prev").bounding_box()
    nxt = page.locator(".ov-dialog__nav--next").bounding_box()
    width = page.viewport_size["width"]
    assert 0 <= prev["x"] and prev["x"] + prev["width"] <= card["x"], (prev, card)
    assert card["x"] + card["width"] <= nxt["x"] and nxt["x"] + nxt["width"] <= width, (nxt, card)
    middle = card["y"] + card["height"] / 2
    for arrow in (prev, nxt):
        assert abs(arrow["y"] + arrow["height"] / 2 - middle) < 2, (arrow, card)


def test_the_pop_out_steps_through_the_figures(browser, pages):
    # an arrow either side of the pop-out, and the left and right keys, go through the figures and tables in the
    # order of the tiles, stopping (the arrow greyed) at the first and the last; "N of M" says where it is
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    prev, nxt = page.locator(".ov-dialog__nav--prev"), page.locator(".ov-dialog__nav--next")

    def shown():
        return page.text_content("#ov-dialog-title"), page.text_content(".ov-dialog__count")

    try:
        page.goto(f"file://{pages / 'one.html'}")
        tiles = page.locator(".ov-tile")
        tiles.nth(0).click()
        assert shown() == ("Figure 1: Annual maps", "1 of 3")
        assert prev.is_disabled() and nxt.is_enabled()
        _arrows_beside_the_card(page)
        nxt.click()
        assert shown() == ("Figure 2: Bias of the model", "2 of 3")
        assert page.text_content(".ov-dialog__section") == "Maps"
        assert prev.is_enabled() and nxt.is_enabled()
        # the last: the next arrow greyed, and the focus, which was on it, moves to the previous arrow
        nxt.click()
        assert shown() == ("Table 1: Statistics & more", "3 of 3")
        assert page.text_content(".ov-dialog__body td") == "0.5"
        assert nxt.is_disabled()
        assert page.evaluate("document.activeElement.classList.contains('ov-dialog__nav--prev')")
        page.keyboard.press("ArrowRight")
        assert shown() == ("Table 1: Statistics & more", "3 of 3")
        page.keyboard.press("ArrowLeft")
        assert shown() == ("Figure 2: Bias of the model", "2 of 3")
        prev.click()
        assert shown() == ("Figure 1: Annual maps", "1 of 3")
        assert prev.is_disabled()
        assert page.evaluate("document.activeElement.classList.contains('ov-dialog__nav--next')")
        # a narrower window: the card makes room for the arrows
        page.set_viewport_size({"width": 800, "height": 900})
        _arrows_beside_the_card(page)
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowRight")
        assert shown() == ("Table 1: Statistics & more", "3 of 3")
        # closed, the focus is on the tile of the one last shown
        page.keyboard.press("Escape")
        assert page.locator(".ov-dialog").is_hidden()
        assert page.evaluate("document.activeElement.querySelector('.ov-tile__label').textContent") == "Table 1"
        # a backdrop click still closes it
        tiles.nth(1).click()
        page.mouse.click(5, 5)
        assert page.locator(".ov-dialog").is_hidden()
        assert errors == []
    finally:
        page.close()


def test_a_wide_table_keeps_the_arrow_keys_to_scroll(browser, tmp_path):
    # the body of a wide table, once tabbed to, scrolls sideways by the keys instead of going to another figure
    (tmp_path / "wide.html").write_text(
        PAGE.format(head=report_gallery.style() + report_gallery.script(), pixel=PIXEL).replace(
            "<table>", '<table style="width:3000px">'
        )
    )
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    try:
        page.goto(f"file://{tmp_path / 'wide.html'}")
        page.locator(".ov-tile").nth(2).click()
        body = page.locator(".ov-dialog__body")
        body.focus()
        page.keyboard.press("ArrowRight")
        page.wait_for_function("document.querySelector('.ov-dialog__body').scrollLeft > 0")
        assert page.text_content("#ov-dialog-title") == "Table 1: Statistics & more"
        # the arrow buttons still step
        page.locator(".ov-dialog__nav--prev").click()
        assert page.text_content("#ov-dialog-title") == "Figure 2: Bias of the model"
    finally:
        page.close()


def test_a_page_of_one_figure_has_no_arrows(browser, tmp_path):
    (tmp_path / "single.html").write_text(
        """<!doctype html><html><head><title>t</title>{head}</head>
<body class="jp-Notebook"><aside class="oceanval-sidebar"></aside><main>
<div class="jp-Cell"><div class="jp-OutputArea-child"><h1>Nitrate validation</h1></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><img src="data:image/png;base64,{pixel}"></div>
<div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><p><strong>Figure 1</strong>: The map.</p></div></div></div>
</main></body></html>""".format(head=report_gallery.style() + report_gallery.script(), pixel=PIXEL)
    )
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    try:
        page.goto(f"file://{tmp_path / 'single.html'}")
        page.locator(".ov-view-switch button").nth(1).click()
        page.locator(".ov-tile").nth(0).click()
        assert page.text_content("#ov-dialog-title") == "Figure 1: The map"
        assert not page.locator(".ov-dialog__nav--prev").is_visible()
        assert not page.locator(".ov-dialog__nav--next").is_visible()
        assert page.locator(".ov-dialog__count").is_hidden()
        page.keyboard.press("ArrowRight")
        assert page.text_content("#ov-dialog-title") == "Figure 1: The map"
    finally:
        page.close()


# an analysis's page: each section is an option the user picked, its heading marked with the option's name as
# the oceanval window gives it (md(..., group=...)); an option of one figure, one of two, and a section of one
# figure that is not an option (as the community page's are)
ANALYSIS_PAGE = """<!doctype html><html><head><title>t</title>{head}</head>
<body class="jp-Notebook"><aside class="oceanval-sidebar"><div class="oceanval-nav-sections"></div></aside><main>
<div class="jp-Cell"><div class="jp-OutputArea-child"><h1>Chlorophyll</h1></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><h2 id="Long-term-time-series">Long-term time series<span class="ov-gallery-group" data-title="Long-term time series"></span>¶</h2></div></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><img src="data:image/png;base64,{pixel}"></div>
<div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><p><strong>Figure 1</strong>: Annual mean.<span class="ov-gallery-title" data-title="Surface: domain mean"></span></p></div></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><h2 id="Climatology">Climatology<span class="ov-gallery-group" data-title="Map climatologies"></span>¶</h2></div></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><h3>Surface</h3></div></div>
<div class="jp-OutputArea-child"><img src="data:image/png;base64,{pixel}"></div>
<div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><p><strong>Figure 2</strong>: Annual mean.<span class="ov-gallery-title" data-title="Surface: annual mean"></span></p></div></div>
<div class="jp-OutputArea-child"><img src="data:image/png;base64,{pixel}"></div>
<div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><p><strong>Figure 3</strong>: Monthly means.<span class="ov-gallery-title" data-title="Surface: monthly means"></span></p></div></div></div>
<div class="jp-Cell"><div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><h2>Mean seasonal cycle</h2></div></div>
<div class="jp-OutputArea-child"><img src="data:image/png;base64,{pixel}"></div>
<div class="jp-OutputArea-child"><div class="jp-RenderedMarkdown"><p><strong>Figure 4</strong>: The shares.<span class="ov-gallery-title" data-title="Shares through the year"></span></p></div></div></div>
</main></body></html>"""


def test_an_analysis_gallery_does_not_show_the_options_picked(browser, tmp_path):
    (tmp_path / "analysis.html").write_text(
        ANALYSIS_PAGE.format(head=report_gallery.style() + report_gallery.script(), pixel=PIXEL)
    )
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(f"file://{tmp_path / 'analysis.html'}")
        assert page.is_visible("#ov-gallery")
        # the options picked (Long-term time series, Map climatologies) are not shown: their figures are plain tiles,
        # each named by its own title; a section that is not an option is grouped as a validation report's is
        assert page.locator(".ov-group").count() == 0
        assert page.locator("#ov-gallery > .ov-tile .ov-tile__title").all_text_contents() == [
            "Surface: domain mean", "Surface: annual mean", "Surface: monthly means", "Shares through the year",
        ]
        assert "Map climatologies" not in page.inner_text("#ov-gallery")
        # nor does the pop-out name the option the figure is from
        page.locator("#ov-gallery > .ov-tile").nth(2).click()
        assert page.text_content("#ov-dialog-title") == "Figure 3: Surface: monthly means"
        assert page.is_hidden(".ov-dialog__section")
        page.keyboard.press("Escape")
        # Report view is the page as it is, its headings as they were written
        page.locator(".ov-view-switch button").nth(0).click()
        assert page.is_hidden("#ov-gallery")
        assert page.locator("main h2").first.text_content() == "Long-term time series¶"
        assert errors == []
    finally:
        page.close()


def test_only_gallery_true_adds_the_views(tmp_path):
    import nbformat

    import oceanval

    nbformat.write(nbformat.v4.new_notebook(cells=[nbformat.v4.new_markdown_cell("# A page")]), str(tmp_path / "page.ipynb"))
    pages = tmp_path / "notebooks"
    pages.mkdir()
    (tmp_path / "oceanval_wordmark.svg").write_text("<svg/>")
    for gallery in (True, False):
        (pages / "page.html").write_text("<html><head></head><body><main></main></body></html>")
        oceanval._write_offline_report_pages(str(tmp_path), [str(tmp_path / "page.ipynb")], gallery=gallery)
        assert ("ov-view-switch" in (pages / "page.html").read_text()) is gallery


def test_a_caption_carries_its_gallery_title_as_an_empty_marker():
    from oceanval.tidiers import md

    plain = md("**Figure 1**: Bias of CO2 in the model").data
    marked = md("**Figure 1**: Bias of CO2 in the model", gallery='Bias: "model" & obs').data
    assert marked == plain + '<span class="ov-gallery-title" data-title="Bias: &quot;model&quot; &amp; obs"></span>'
    assert md("Some text.").data == "Some text."


def test_an_options_heading_carries_its_name_as_an_empty_marker():
    from oceanval.tidiers import md

    assert md("## Climatology", group="Map climatologies").data == (
        '## Climatology<span class="ov-gallery-group" data-title="Map climatologies"></span>'
    )
    assert md("## Climatology").data == "## Climatology"


def _template_sources(notebooks):
    """The text of the notebooks (in oceanval/data), and of the chunks they use."""
    import json
    import re
    from importlib.resources import files

    data = files("oceanval").joinpath("data")
    sources = []
    chunks = set()
    for notebook in notebooks:
        text = data.joinpath(notebook).read_text()
        chunks.update(re.findall(r'"(chunk_[a-z]+)', text))
        sources += ["".join(cell["source"]) for cell in json.loads(text)["cells"]]
    sources += [data.joinpath(f"{chunk}.pytemplate").read_text() for chunk in sorted(chunks)]
    return sources


def _md_calls(source):
    """The text of each md(...) call in source, however many lines it takes."""
    import re

    calls = []
    for match in re.finditer(r"\bmd\(", source):
        depth, at = 1, match.end()
        while depth and at < len(source):
            depth += {"(": 1, ")": -1}.get(source[at], 0)
            at += 1
        calls.append(source[match.start():at])
    return calls


def _analysis_notebooks():
    from oceanval import analysis, sim_report

    notebooks = []
    for templates in (analysis.Templates(), sim_report.templates()):
        notebooks += [templates.overview, templates.template, *templates.pages.values()]
    return notebooks


@pytest.mark.parametrize("report", ["gridded", "analysis"])
def test_the_report_captions_have_gallery_titles(report):
    # every figure and table caption gives its tile a short title: those of a validation report's gridded
    # page, and those of the reports of analyze() and compare_simulations()
    import re

    notebooks = ["gridded_template.ipynb"] if report == "gridded" else _analysis_notebooks()
    sources = _template_sources(notebooks)
    calls = [call for source in sources for call in _md_calls(source)]
    captions = [call for call in calls if re.search(r"\"\*\*(Figure|Table) \{", call)]
    assert captions
    missing = [" ".join(call.split())[:90] for call in captions if "gallery=" not in call]
    assert missing == []
    if report == "gridded":
        assert any("md(regional_summary, gallery=" in source for source in sources)
    else:
        # a caption put together before md() is given its title too
        assert sum("md(text + regridded_text(drawn.regridded), gallery=" in source for source in sources) == 2


def test_each_analysis_option_is_named_as_the_window_names_it():
    # each option's section heading carries the name of its tile in the oceanval window, so the
    # gallery's groups are the options picked
    import re
    from importlib.resources import files

    from oceanval import analysis, sim_report

    app = files("oceanval").joinpath("data", "oceanval_app.html").read_text()
    titles = dict(re.findall(r'(\w+): "([^"]+)"', re.search(r"const KIND_TITLES = \{([^}]*)\}", app).group(1)))
    data = files("oceanval").joinpath("data")
    for chunks in (analysis.CHUNKS, sim_report.CHUNKS):
        assert set(chunks) <= set(titles)
        for kind, chunk in chunks.items():
            headings = re.findall(r'md\("## [^"]+"(?:, group="([^"]*)")?\)', data.joinpath(f"{chunk}.pytemplate").read_text())
            assert headings == [titles[kind]], (chunk, headings)


def test_a_page_to_be_read_opens_in_report_view(browser, pages):
    """Whichever view was chosen, which the other pages keep."""
    path = pages / "two.html"
    path.write_text(path.read_text().replace("<h1>", '<span class="ov-read-first"></span><h1>'))
    page = browser.new_page()
    try:
        page.goto(f"file://{pages / 'one.html'}")
        page.locator(".ov-view-switch button").nth(1).click()
        page.goto(f"file://{path}")
        assert page.is_hidden("#ov-gallery") and page.locator("main > .jp-Cell img").first.is_visible()
        page.goto(f"file://{pages / 'one.html'}")
        assert page.is_visible("#ov-gallery")
    finally:
        page.close()

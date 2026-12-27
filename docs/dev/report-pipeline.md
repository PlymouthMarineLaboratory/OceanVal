# Report pipeline

Moved out of `CLAUDE.md` to keep it short. The core rules stay there.

### Report pipeline

`validate()` and `compare()` don't render HTML directly — they build a **Jupyter Book**:

1. Notebook/chunk templates live in `oceanval/data/` (`*.ipynb`, `chunk_*.pytemplate`,
   `gridded_template.ipynb`, `point_template.ipynb`, `_config.yml`, `_toc.yml`).
2. `oceanval/chunkers.py` (`add_chunks`) and code in `__init__.py` assemble per-variable notebooks
   by string-substituting `chunk_*` placeholders (e.g. `chunk_point_surface`, `chunk_seasonal`)
   depending on what data/options are present, then use `jupytext` to sync `.py:percent` ⇄ `.ipynb`.
3. `_build_book()` in `__init__.py` runs the notebooks with `nbconvert` and writes each as an HTML
   page with the navigation (`_write_offline_report_pages`, which reads the book's `_toc.yml` captions)
   to produce the HTML report. OceanVal does not need jupyter-book (dropped from `requirements.txt` on
   2026-12-14, with nodejs, which only its MyST engine used) and never runs it; the `myst.yml` that
   `fix_toc` writes beside `_toc.yml` is read by nothing in OceanVal. Don't add jupyter-book checks. `_render_offline_report_pdfs`/
   `_render_offline_report_word` (pandoc-based, with custom python-docx post-processing in
   `_polish_word_report`) produce the optional PDF/Word exports.
4. **The HTML report is the baseline** — it's what users read day to day, and each HTML page is a
   standalone document numbering its own figures/tables from 1. PDF/Word are *derived* exports;
   changes to export code must leave HTML output (including figure/table numbering) unchanged.
   Only the *combined* PDF/Word documents (concatenating all notebooks) get chapter-prefixed
   numbering — per-page PDF/Word exports mirror their HTML page and still number from 1.
5. **Figures and analyses the user leaves out (`validate(omit=)`)** are named in `oceanval/report_items.py` (`ITEMS`, one id for
   each, unique across the gridded, point and summary pages; `check_omit`, `check_against`, `removed_for`). `validate()` and the
   interim report (`live.OPTIONS`, `LiveValidation.make_page`) give each page its ids through `_rewrite_notebook_source(removed=)`,
   which fills `the_removed_items` in `chunk_start.pytemplate`; the notebooks ask `wanted("id")` (or a `show_...` flag set from
   it). `compare()` and `analyze()` fill the placeholder with `[]`. Three rules: **a gated item takes its lead-in text, plot and
   caption out together** (the `i_figure`/`i_table` counters then renumber on their own); **a gated item never gates what another
   page reads** (`chunk_results`, the `temporals` files, the regionals csv, `*_depth_summary.csv`, and the point bias csv are
   written whatever is shown); and a section whose items are all left out loses its heading. A new
   figure needs an `Item`, a `wanted()` gate and a line in `tests/test_report_omit.py`; `tests/test_report_items.py` checks the
   catalogue and the notebooks agree.
   `oceanval/release_figures.csv` chooses which items a PyPI release has (Y/N per id): the window offers only the Y ones, in amber as in
   development, and leaves the N ones out of its reports; see [app-windows.md](app-windows.md).
6. **Statistics are worked out once, in `oceanval/skill.py`, and by nctoolkit** (the gap report's options 30–33; the user's rule,
   2026-11-14: every calculation on gridded data is nctoolkit's, never xarray or numpy). `sums(ds, log)` runs one CDO `expr` (area `gridarea(model)`, or `cos(clat())` weights if CDO cannot work areas out): the cells with both (`isMissval`), their area `w`, `w` times the model and the observation, and `w` times the squared deviations of each from its own area-weighted mean over the grid (`fldsum` inside the expr) and their product, the squared and absolute difference, then `spatial_sum()`, one row per time step and level, written in F64 (nctoolkit forgets `set_precision` at each run, so it is set for the last). The deviations are centred in CDO because E[x²] − E[x]² from raw sums lost the variance of a field whose spread is small next to its mean (r came out 1.0003). Only `stats_from_sums` is Python, pooling the rows (over months, or levels weighted by `layer_thickness`) with the spread of the rows' means added, into the means, population SDs, bias, pbias, MAE, RMSD, centred RMSD, r, nsd and crmsd/σo, so crmsd² = σo² + σm² − 2σoσm·r holds. CDO's `log10(0)` is −inf, so the log is `(x>0)?log10(x):missval(x)`; and `0*missing` is 0 in CDO's expr, so masks are ternaries (`skill.paired` masks a dataset for the figures). The tests check these numbers independently with xarray and xCDAT's area weights (`tests/test_skill.py`, `tests/test_report_statistics.py`). `LOG_VARIABLES` (chlorophyll, kd490; `is_log`) are also given on log10
   values (no pbias). The summary's bias and spatial tables (`file_stats` of the annual means), the gridded regional table (cell 21,
   `dataset_stats` of the climatology times each region's mask, written to `regionals/{source}_{variable}_regional_stats.csv` with
   `scale` linear/log10 and a "Full Domain" row when the region file has none), and `chunk_verticalstats` (`level_stats`, then
   `bin_stats` by `depth_bins`, written to `oceanval_results/{variable}_{source}_gridded_depth_summary.csv`, which the summary's depth
   tables read beside the point `*_depth_summary.csv`) all use it. Point matchups are csv tables, so the point page's log10 table uses
   `weighted_stats`/`log_stats` on its columns (pandas). `tidiers.df_display` drops " concentration" from a `Variable` column only if
   there is one.
7. **The built-in region sets are `oceanval/regions.py`** (`BUILT_IN`, `path`, `is_built_in`, `SOURCES` for the page's Data Sources):
   `nwes`, `global`, and `latbands`, `cmems`, `biomes`, the last three written by `scripts/make_region_files.py` on `global_subdomains.nc`'s
   1° grid, land masked with `TM_WORLD_BORDERS`. Every place that takes `subregions` (validate, live, analyze, compare_simulations, the
   windows' checks, `gridded_template` cell 18, `comparison_regional`) asks it, so a new set is a file and an entry there. The report item
   condition `depths` is a point all-layer matchup or a gridded vertical one (`itemApplies` in `oceanval_app.html`).
   **What a built-in variable and dataset can show is `oceanval/option_profiles.py`** (`PROFILES`, keyed `(kind, variable, source)`: depth, months,
   total, log, region), which `tests/test_option_profiles.py` checks against the catalogues, `totals.kind_of` and `skill.is_log`, and fails for a recipe
   with no entry. `annotate()` gives each matchup the window lists (`_report_matchups`, `matchups_found`) its `items` (the ids it can show or
   feed on the summary: `items_for`), its `options` (the report options it takes: `options_for`, which `overall_options` and `choose_matchups` use to
   put a hidden option back to its default), `default_sections` and `known`. The page shows an item only if some matchup of its page has it in `items`,
   and a report option only if some ticked matchup has it in `options`; the boxes that hang on what the user typed (subregions, transect) stay the
   page's. The user's own data has no profile, so it shows all its kind and layer allow. A new built-in recipe needs a `PROFILES` entry; a new report
   item needs its `when` conditions (`_holds` in `option_profiles.py` for those about the variable or dataset).
8. **The gridded page's figures from the gap report** (options 1, 3, 4, 8, 9, 13 and the peak month of 10) are chunks of their own, each
   with an item (`report_items`) and a heading of its own, so leaving a neighbour out never strands one: `chunk_density` (after
   `chunk_bias`), `chunk_peakmonth` (after `chunk_seasonal`, needs its `ds_ts` and 12 months), `chunk_zonal` (after the spatial table:
   `zonal_lines`, `hovmoller_clim`, `hovmoller_years`), and `chunk_profiles` and `chunk_depthmaps` (after `chunk_verticalstats`, whose
   `ds_levels` and `level_rows` the profiles use and then delete). Every value is nctoolkit's: `zonal_mean`/`zonpctl` (a curvilinear
   grid goes `to_latlon` first), `skill.paired` for the masks and log10, the peak month as `tmax` of `cmonth()` where the field equals
   its `tmax` (the last such month on a tie), its lag wrapped to -5..6 in `expr`, `vertical_interp(fixed=True)` for the maps at depth (missing set to -1e30 first, as `intlevel` otherwise fills a cell from the one level with a value) (`validate(map_depths=)`,
   a list for every variable or a dict by variable, an empty list for none of it, `depths.check_map_depths`/`map_depths_for`/`within_levels`, a level with no cell matched is skipped without a figure number).
   `oceanval/gridded_plots.py` only draws what they give it; the density scatter is the one figure that bins values (numpy, a time
   step at a time, the user's exception), and its numbers and line are `skill`'s. Files written whatever is shown:
   `oceanval_results/zonal_mean/zonalmean_{variable}_{source}.csv` (for compare) and `peak_month/peakmonth_{variable}_{source}.nc`.
   Axis labels take their unit as mathtext (`transects.unit_text`, `gridded_plots.mathtext_unit`), never `fix_unit`'s HTML. The point
   page's depth summary also writes `Model mean`/`Observation mean` (pandas) for `point_profiles`; the table on the page leaves them
   out. `tests/test_report_figures.py` checks the zonal means and the peak months against xarray, and every id against `omit`.
   **Sea ice's maps are of the poles** (`oceanval/polar_maps.py`, the user's request, 2026-11-30):
   - For a variable in `POLAR_VARIABLES` (`siconc`), the annual mean, bias, seasonal correlation and peak month maps are one
     `nc.panel_plot` each, with a panel for each pole: the Arctic north of 40°N and the Antarctic south of 55°S.
   - Each panel is the field cropped to its pole, so panel_plot picks the polar stereographic projection itself and the
     figure code needs no cartopy objects. A pole without data gets no panel.
   - `layout` gives `ncol`/`size` (about 4.5 × 4.6 in a map). Left alone, panel_plot makes a wide, short figure.
   - Captions end with `polar_maps.note`. The page drops "sea surface" for it: `layer`/`layer_long` are blanked in the
     template, and the title and the climatology heading are changed in `_gridded_notebook_text`.
   - The detailed report's monthly maps (`report_maps.seasonal_month_maps`) are still global.
   **The seasonal correlation leaves out flat cycles** (every variable): a cell whose climatology varies by less than
   1e-6 (standard deviation) in the model or the observations has no correlation, which CDO gives as -1.
   - The mask is 0 or missing and is added, never multiplied: CDO's `mul` takes 0 × missing as 0.
   - Units given as text "None"/"nan" by a file without units are written as nothing (`unit_display._absent`).
9. **Named sections** (the gap report's option 2) are `transects.SECTIONS` (`equator` 0°→360°E so the Pacific is in the middle,
   `pacific_155w`, `atlantic_25w`): straight transects with a `name`, so the extraction and drawing are the old ones.
   `check_transects` gives validate's (and live's) transect as None (the default: `default_sections` of the page's vertical file,
   `DEFAULT_SECTIONS` only if its longitudes `wraps_round`), False (`_gridded_notebook_text` drops `chunk_transect`) or a list.
   `chunk_transect` is one top-level loop over the list: `md()` only shows from a top-level loop (IPython's `ast_node_interactivity
   = "all"` prints expression statements in loops, not in functions), and `plt.show()` after each figure keeps them in order.
   A helper that returns its figure is called as `_fig = ...`, never as a bare statement: under `"all"` a bare call displays the figure once as the
   statement's value and again at `plt.show()` (`tests/test_figures_once.py` checks the chunks).
   `map_extent` is None for a line most of the way round the globe (`set_global`). Oxygen sections draw `OXYGEN_CONTOURS`
   (20, 60). The app's ticks `section_<name>` come first in the list, then the line of the user's own; none ticked passes nothing.
10. **compare()'s spatial page** (the gap report's options 6, 12, 13): `comparison_spatial` cell 7's loop, which already regrids each
    simulation's annual mean onto the mask every simulation has, takes `skill.dataset_stats` of it (log10 for `is_log`) before
    `cor_space` overwrites it, into `df_skill`, written to `compare_skill.csv` beside the notebooks. `oceanval/taylor.py` (the
    Cartesian sector of the original Taylor prototype, a colour per simulation, a number per variable) and `compare_plots.heatmap`
    (colour by rank within a variable) only draw. The zonal lines read each validation's `oceanval_results/zonal_mean` csvs;
    `gridded_plots.zonal_lines` takes `(lat, line)` for a simulation on a grid of its own. The best value of compare's tables is
    `<b>…</b>`: `df_display` returns a Styler, which renders HTML, so the old `x**` never showed bold.
11. **Totals** (the gap report's options 5 and 34, validate's part) are `oceanval/totals.py`: `sums` is one CDO expr (`gridarea`,
    or cos(latitude) times a degree square if CDO cannot) on the cells with both, then `spatial_sum`, per step and level; `factor`
    reads the matchup's units with `unit_conversion._parse` and pint (carbon's molar mass between moles and mass, seawater at 1025 kg
    m-3 for per kilogram); `inventory` weights the levels by `skill.layer_thickness`. `chunk_totals` (after `chunk_zonal`) writes
    `oceanval_results/totals/{variable}_{source}_totals.csv` for every flux or inventory matchup, and draws the flux's monthly total
    (`global_series`, `gridded_plots.total_series`); summary cell 23 is the table (`global_totals`). Both show the model and the
    observations only (2026-12-07: no published ranges in any report). `data/reference_totals.csv` holds only ranges quoted from a
    paper in `research/papers`, with the quote, the paper's file and its DOI; they are shown nowhere, and only set the units a
    total is given in (`totals.target_for`) and whether it is of carbon.
12. **analyze()'s totals** (`long_term={"NPP": {..., "total": True}}`, checked in `analysis.check_arguments`): `analysis_series.total_series`
    takes the layer's monthly means (in the lon/lat box), `totals.field_series` (nctoolkit) and the units' factor, a FLUX for the surface,
    bottom or vertical mean and an INVENTORY for the depth integral (the concentration's own units times the volume), and saves the yearly
    mean of the monthly totals as `{key}_{layer}_long_term_total.csv`, with `saved["total"]` in the info file; `analysis_plots.total_plot`
    draws it (the model alone, no published ranges), and `chunk_longterm` shows it. FVCOM output and units OceanVal cannot total get a note instead.
13. **validate()'s summary Taylor diagram** (`summary.ipynb` cells 6-8) is `taylor.figure`, the
    same drawing as compare()'s. Cell 6 builds one row per variable, labelled "Model" as there is one simulation, from `skill.file_stats`
    (the spatial table's nsd and r), and cell 7 draws it; a variable's colour is the same for every marker, as in compare().


## The figures plotnine draws (2026-11-17)

Every report figure is Python; OceanVal needs no R. The figures ggplot2 used to draw are plotnine's, in
`oceanval/plotnine_figures.py`, one function per figure taking the data frame the page made: the point page's
`locations_map`, `mean_map`, `bias_map` (with `capped_bias`, whose csv is written whatever is shown) and `scatter` (detailed: all
months and each month; concise: all together), `point_template.ipynb`'s `depth_locations_map`, the summary's `depth_matchup_map`,
the gridded page's `regional_cycles`, `zonal_sections` and `density_scatter` (the density scatters, 2026-11-17: `gridded_plots.density_panels` bins and works out the boxes' text and lines, plotnine's `facet_wrap` shares the axes so each axis title is given once, the box reads r, Bias, RMSD, N, and it still returns the matplotlib figure; `tests/test_density_panels.py`) (each region's model and observations, then their bias, stacked with
plotnine's composition; each colour bar is on the right as the maps' are, see below, and `zonal_height(n)` gives `max(2000, 450 × (regions + 1))` px for every set
of regions, the template's `zonal_height`), and `comparison_regional.ipynb`'s `comparison_cycles`. `show(plot, width, height)` draws at 72 dpi, so a size
in pixels is the page's. Units are `oceanval.unit_display.mathtext`. `tests/test_report_templates.py` fails if a template has
`%%R`, `rpy2` or `library(` again.

## Names and colour bars in the figures (2026-12-07, the user's rules)

**One name per variable on every colour bar and axis.** A WOA23 nitrate page called its variable "nitrate concentration" (the
recipe's lower-case `short_name`, on the scatter, zonal, profile and transect figures), "Nitrate concentration" (its `long_name`,
on the maps) and "pelagic nitrogen nutrient" (the ERSEM model file's own `long_name`, on the maps at fixed depths, which open the
matchup file and let nctoolkit label the bar). Now every figure label naming the variable comes from `oceanval/figure_labels.py`:
`name(variable, long_name)` is `user_recipes.FIGURE_NAMES`' name for a built-in variable (sentence case; "concentration" for the
nutrients, oxygen, iron and chlorophyll, "carbon biomass" for plankton and benthos, the carbon pools by their own names, never "sea
water"), unless the user gave a `long_name` of their own, which is used in sentence case, as is a variable of their own's. The
templates set `vv_figname` once (gridded, point and iron templates; `comparison_regional`/`comparison_spatial` per variable);
`label(text, unit)` writes "Name (units)" (units by `unit_display.mathtext`; "1", none and "unknown unit" left out), `inside`
gives the name within a label ("Observed nitrate concentration", "Spatial average pH": first letter lowered unless the first word
is an acronym or formula), `sentence` capitalises without making pH "PH" (`transects` uses it), and `typeset` writes chlorophyll's
*a* in italics and CO$_2$ (figures only, never a caption). Captions and text keep `short_name`/`long_name`. **Never label a figure
from `short_name`/`long_name`/`vv_name` directly, nor let nctoolkit label a bar from a file's `long_name`: give every
`pub_plot`/`panel_plot` of values `legend=figure_labels.label(...)`.** Every bias bar is "Model bias (units)". A new built-in
variable needs a `FIGURE_NAMES` entry (`tests/test_figure_labels.py` fails without one).

**A colour bar on the right is 80% as tall as the panels it belongs to, centred on them, its title on its right, rotated to read
from top to bottom.** Bars along the bottom are left alone. Matplotlib bars (nctoolkit's `pub_plot`, whose bar is the axes' height,
and `panel_plot`, whose shared bar is 80% of the grid's cells, not of the maps cartopy draws within them; `report_maps`' own) are
made so by `oceanval/colour_bars.py`'s `bars_right(fig)`: it runs and freezes the layout engine, measures the parents
(`cax._colorbar_info["parents"]`, `get_position(original=False)` after `apply_aspect`), places the bar and rotates its title
(`va="bottom"`), wrapped by `wrap_title` to the maps' height with the "(units)" kept whole; a bar already at 270° is skipped, so it
can run twice. `Figures.show()` runs it on every figure of the validation and comparison pages before the PNG is taken, and
`figure_code._code` writes it (`BARS_CODE`) into the script of every `pub_plot`/`panel_plot` figure after `land_below()`, so the
script still draws the page's figure pixel for pixel; `report_maps.seasonal_month_maps` and `bias_maps` call it themselves (their
scripts call them). plotnine's bars are drawn by plotnine, not matplotlib: `_bar_theme()` puts the title on the right
(`legend_title_position="right"`, `rotation=270`), and `plotnine_figures._drawn` (behind `sized`, `draw` and the window's
`report_examples._plotnine`) draws a copy first to measure each component's panels, then sets its `legend_key_height` to
`BAR_SHARE` (0.8) of their height and wraps its title along it, as plotnine gives a bar's length in points only (about 0.4 s more
for a big heat map; a figure with no such bar is drawn once). `tests/test_colour_bars.py`, `tests/test_plotnine_figures.py`.
Analyze and Compare simulations are not covered yet (the user's choice, 2026-12-07).

The zonal mean sections through the water column (`plotnine_figures.zonal_sections`, 2026-12-07) are sized by the sections drawn:
`zonal_height(n)` is `ZONAL_REGION_HEIGHT` (600 px at 1000 wide, each section wider than tall) for each, the full domain included,
worked out in the page from `df_zonals.region.nunique()` (it was a fixed 2000 px floor written in by `__init__`, which stretched the
full domain alone into tall strips). Each section is titled by its region only when regions were chosen; the full domain alone has
no title, and its caption and gallery title do not say "for each region".

## Units (2026-11-17)

`oceanval/unit_display.py` writes every unit: `html` (the text and tables; `tidiers.fix_unit` is it), `mathtext` (figure labels;
`gridded_plots.mathtext_unit`, `transects.unit_text`, `analysis_plots.unit_text` call it) and `plain`. It reads a unit as factors
(a divisor's power is negative, `m3`/`m^3`/`m**3`/`m-3` are powers, O2/CO2/NO3 have subscripts, `umol` is µmol), so
`mmol O2/m**3` is mmol O<sub>2</sub> m<sup>-3</sup> and `mmol/m3` keeps its space. A unit that has been written already is left as
it is. `md()` no longer edits units: a template writes a unit with `fix_unit` before putting it in text (`**3` in markdown is
bold). `tests/test_unit_display.py` checks every catalogue unit.

## Report view and Gallery view (2026-11-17)

`oceanval/report_gallery.py`'s style and script are put in the pages of `validate()`'s and `compare()`'s reports and validate's
interim report (`_write_offline_report_pages(gallery=True)`, from `_build_book_pages` and `live.py`), and, since 2026-12-03, of
`analyze()`'s and `compare_simulations()`'s (`analysis_report.InterimBook._bind`). In those two a section's `h2` carries an empty
`<span class="ov-gallery-group" data-title="Map climatologies">` (`md("## Climatology", group=...)`): the group is named by it,
the option's name in the window, and is a group **even with one figure** (the user's choice: the groups follow the options
picked); an unmarked section keeps the rule below. See [analyze.md](analyze.md).
The script adds **Report view | Gallery view** at the top of the sidebar (kept in `localStorage`; **Gallery view by default**, 2026-12-03, the user's choice, except that a page with no figure or table opens in Report view when nothing is saved, as its text would otherwise be hidden) and builds
the gallery from the page itself: a figure or table is every image (or table) in the `.jp-OutputArea-child`ren since the last caption
or `h2` before a caption (a `**Figure N**`/`**Table N**` paragraph); its tile is a thumbnail (a table icon) with its number and a
short title, and opens a pop-out with copies of them, the section's question and the caption. The short title is written by the
template: `md(caption, gallery="Bias: model minus observations")` (`oceanval/tidiers.py`) puts an **empty**
`<span class="ov-gallery-title" data-title=…>` after the caption, so nothing shows in the page, PDF or Word; a caption without one
falls back to its first sentence. Every gridded page caption has one, as has every caption of the analysis and comparison templates (`test_the_report_captions_have_gallery_titles` fails
for a new caption left without); titles leave out the variable, the page's own. A section (`h2`) with two or more figures/tables is
a group (2026-11-17, the user's choice): a full-width `.ov-group` block with the question as its `h3` and its tiles inside, coloured
from `GROUP_COLOURS` in turn (left bar, tint, tiles' top border); a section's lone figure is a plain tile with no heading.
**No row of tiles leaves a horizontal gap** (the user's rule, 2026-11-17): the gallery and each group's tiles are wrapping flex rows
whose tiles grow (`flex:1 1 250px`), so a row's last tile widens to the edge; never a fixed-column grid. The browser test checks
every row's end at three widths. Each figure is on the page once (a page opened from
disk cannot fetch fragments). PDF and Word are made from the page before this is added. `tests/test_report_gallery.py`.
The pop-out's card is capped at `calc(100vh - 48px)` and its body (`flex:1 1 auto; min-height:0; overflow:auto`, `tabindex=0`)
scrolls both ways, so a tall figure or wide table is all reachable while the heading and × stay put; `body.ov-dialog-open` stills the
page behind. Not `max-height:100%`: the overlay is a grid whose `auto` row grows to the content, so a percentage capped nothing.
**Previous and next** (2026-12-03, the user's choices): the overlay is a three-column grid (`auto minmax(0,1100px) auto`), the card
in the middle and a round arrow (`.ov-dialog__nav--prev`/`--next`) in the margin either side, **outside the card**, so they never
cover a figure and stay put while it scrolls; a narrower window narrows the card. They, and ←/→, step through the page's `found`
items, the tiles' order (tables too, across groups). They **stop at the ends**, the arrow `disabled` (greyed), never wrapping; if
the focused arrow is the one greyed, the focus moves to the other (or ×), never dropping to `<body>`. **"7 of 15"**
(`.ov-dialog__count`) sits beside the ×. A page of one item hides both (`ov-dialog--single`, `visibility:hidden` to keep the grid).
A wide table's body, once tabbed to, keeps ←/→ to scroll sideways. Escape returns the focus to the tile of the item last shown.
The arrows are direct children of the overlay, so a backdrop click (`event.target === dialog`) still closes it.

## Map of point matchups (2026-12-26)

`oceanval/matchup_map.py` writes one page, `matchup_map.html`, for every point matchup in a `validate()` report (the user's request),
concise or detailed, with no option. It is **not a notebook**, so PDF and Word, made from the notebooks, never have it.

- `validate()` saves the point matchups it made pages for, and `lon_lim`/`lat_lim`, as `oceanval_report/matchup_map.json`
  (`save_config`; no file, no page). `_build_book_pages` calls `_write_matchup_map` if it is there, so `rebuild()` makes the page
  too and `compare()` never does. `_write_offline_report_pages(map_page=)` gives it the sidebar (no gallery buttons), and the
  navigation links it in a section of its own, **Interactive maps** (`matchup_map.SECTION`), after the first (Summaries). If it
  fails, the report is built without it, with a warning. The interim report (`live.py`) does not have it.
- **The data are scripts** in `matchup_map_data/` beside the page, as a page opened from disk cannot `fetch`: `m01.js` (one a matchup:
  the Bokeh figures as `json_item`, and what there is at each location) calls `OceanValMap.index`, and `m01_0000.js`... (its rows,
  `ROWS_MOST` a file, a location never in two) call `OceanValMap.rows`. Each is loaded when first needed. Arrays are base64 of
  little-endian numbers (`packed`; `unpack` in the script). `bokeh.min.js` and `bokeh-gl.min.js` are copied there from the bokeh
  installed, which also made the `json_item`s, so the versions always match. `_zip_offline_report` takes the folder.
- **What a click shows** is worked out in Python (`_view`): `PROFILE` (some time has two or more depths), `SERIES` (several times,
  never more than one depth at once) or `VALUE` (nothing to plot: a click does nothing). Nothing is written below the map
  (the user's choice, 2026-12-26: it was not useful). A location is lon/lat to `PLACES` (4) decimals.
- **Months**: `views` gives that for all months and, if there is more than one, for each **calendar** month, whatever the year; what a
  click shows can differ between them. The colour scale (`bias_span`) is one for all of them.
- **Ticking months** (2026-12-27): the drop-down is tick boxes, any set of months. Too many sets to work out in Python, so
  `combine` in the script puts the ticked months' views together: the bias weighted by `n` (the values it is the mean of, not the
  rows: a cast can have none), times and rows summed (a time is of one month), depths as the union of each month's `levels`, and
  the line above the map written from `rows`, `first` and `last` (each location's years) and `where`. That line counts only the
  locations in the area the map shows (`inView`, at each change of its ranges, once a frame). The page keeps each matchup's ticks; the app carries the last
  ones to the next matchup (the `ov-months` event).
- **Stratification** has measures, not depths: the pop-out is the cast's temperature from `_profiles.csv.gz`, with its measures in a
  table, and the map is the bias of `dt`.
- `data/matchup_map.js` and `.css` are the page's script and style; the pop-out has `report_gallery`'s classes. The page is not made by
  nbconvert, so its style copies the font, sizes, weights and colour the other pages' text has (`matchup_map.FONT`, in the figures too;
  `tests/test_stratification_report.py` compares them with a page of the same report). The colour bar follows
  the rule above: Bokeh takes its height in pixels only, so the script sets it to 80% of the frame, and its title is the
  label of an axis with no ticks, as Bokeh's own colour bar title is on top (never hide an axis's numbers with a text size of 0:
  Safari ignores it and draws them at 10px). The map's axes write nothing past 180° or 90° (`OceanValMap.tick`), which a wide window
  shows. Bokeh takes two clicks in 0.3 s for a double one wherever they are, so the map listens for both `Tap` and `DoubleTap`.
  `OceanValMap.where` and `state` are for the tests (`tests/test_matchup_map.py`).
- **The app runs the same script** (View simulation output's existing validation, [tools-and-viewer.md](tools-and-viewer.md)), with `write_matchup` for
  the one matchup looked at. `OceanValMap.setup` says where its data are and what to do when the pop-out opens and closes, and that the location clicked has no ring (`ring`; the report has one), `pick` shows a matchup and
  `leave` lets go; the report calls none of them. The ids of the page (`ov-map-*`) are in both, so a change to them goes in `oceanval_app.html` too.

## Figure code (2026-11-17)

`validate(figure_code=True)` and `compare(figure_code=True)` (the window's required Yes/No "Do you want the report to contain
code to reproduce figures?" on the report options page and the compare page, `app.check_figure_code_box`; the tests start it as
"no", `conftest.figure_code_question_answered`) give each figure a **Copy code to reproduce figure** button. Unlike Analyze's
(`analysis_plots`, scripts that draw from the saved results), the code **redraws the figure from its data, saved when it was drawn**
(the user's choice): `oceanval/figure_code.py`'s `Figures`, made in `chunk_start` from `the_figure_code` (filled in per page by
`_figure_code_options`: on, `oceanval_results/figure_data/<page>` or `oceanval_comparison/figure_data/<page>`, and what the report
is; `None`, or not filled in at all as in the analysis templates, is off).

- **Every figure of the validation and comparison templates is one call through `figures`**:
  `_fig = figures.call(function, *args, **kwargs)` (an OceanVal drawing function, `nc.panel_plot`, or
  `plotnine_figures.sized` with the plot as `Of(plotnine_figures.x, ...)`) or `figures.method(ds, "pub_plot", ...)`, then
  `figures.show(i_figure)` where `plt.show()` was (`figures.show(number, fig=fig)` for a figure displayed later, as compare's bias
  and seasonality maps). **A new figure must be drawn the same way**; drawing that takes more than one call goes in a function first
  (`report_maps.seasonal_month_maps`, `report_maps.bias_maps`). Always assign the call (`_fig = `): a bare expression's value is
  shown again by the page (`ast_node_interactivity = "all"`), which is how the plotnine figures were each shown twice.
- `call` saves each argument when figure code is on (DataFrame/Series `.csv`, gzipped past 50,000 rows, with its index, dates,
  categories and text kept; arrays `.npy`, or written in for up to 24 numbers; xarray and `gridded_plots.Density` `.nc`; an
  nctoolkit DataSet's files copied, once for all the figures that draw it; colour maps and norms as code; anything else pickled), and
  writes the code that reads them back and makes the same call. `show` names the files `figure_<N>[_part<k>]_<argument>` and puts
  the PNG in `copy_block` (shared with Analyze). Off, nothing is saved and `show` is `plt.show()`, so the page is as it was.
- Keeping a figure's code never breaks the page: if it fails, the figure is shown without the button (`Figures.failures`). The report
  build drops error outputs, so a failure is only seen as a missing button: `tests/figure_code_checks.py` fails for a PNG figure
  without one, and runs every copied script in one fresh Python, each of which must draw its figure again pixel for pixel
  (`test_report_figures`, `test_report_compare`, `test_transect_report`, `test_report_totals`; `tests/test_figure_code.py` for the
  pieces).

### The stratification page

`_point_notebook_text` uses `stratification_template.ipynb` (edit the notebook; its figures go through `figures.call`) for the variable
`stratification`. Its items are `strat_*` (`when=("stratification",)`); every other point item has `"values"`, so neither page
shows the other's (`option_profiles._holds`, `itemApplies` in `oceanval_app.html`), and `depths` is false for it (no depth summary for
the summary page). A concise report keeps its figures but the map of the casts (`release_figures.CONCISE_NEW_PAGES`), or the page
would be empty. It writes `oceanval_results/stratification_<source>_statistics.csv` and `_agreement.csv`. Figures:
`plotnine_figures.stratification_cycle` and `stratification_scatter`. Test: `test_stratification_report.py`.

# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

OceanVal is a Python package that automates ocean model validation: it matches model output
against observational datasets (point and gridded), computes skill metrics, and generates a
Jupyter Book–based HTML validation report (with optional PDF/Word export). Core public API lives
in `oceanval/__init__.py`: `matchup()` (model↔obs matching), `validate()` (build the report),
`rebuild()`, `compare()` (multi-simulation comparison report), `analyze()` (a model-only
climatology/phenology/time-series report, no observations), `compare_simulations()` (the same for 2–5
simulations side by side), `monitor()` (follow a simulation while it runs: the surface mean, minimum and maximum of each
variable per time step, plotted in a report kept up to date; it judges nothing, the user does), `create_recipes()` (scaffold a
matchup script from model output), `add_gridded_comparison()`/`add_point_comparison()` (register
custom obs datasets), `deep_clean()`, `fix_toc()`.

## The app never runs on a phone

The OceanVal app (the `oceanval` command's browser windows: `oceanval_app.html`, `create_recipes_gui.html`, `gui.css`, `gui.js`) will
**never run on a phone** (the user's rule, 2026-11-04). Write no phone-specific code: no `<meta name="viewport">`, no phone-width
(≤640px) media queries or `matchMedia` layouts, no phone layouts, and no tests that set a phone-sized viewport (~390px) or check
that the page fits one. A narrowed desktop window is still handled (the 720px-and-wider rules, e.g. the grid's ≤860px sizes). The public docs
website (`docs-site/`, `docs/source/`) and the generated HTML report (its ≤720px sidebar) are read on any device and keep their own responsive CSS.

## Hover rule for tiles and buttons

In the OceanVal app's windows (`oceanval_app.html`, `create_recipes_gui.html`, `gui.css`), **every tile (`.choice`) and every
button (`.btn`, all variants) lifts 2px on hover and grows**: a tile 3.2% (`transform: translateY(-2px) scale(1.032)`, the user's
rule, 2026-12-26), a button 5% (`scale(1.05)`, 2026-11-11). A disabled button does not grow (`.btn:hover:not(:disabled)`), and the reduced-motion block turns the transition
off. A new tile or button class that is not built on `.btn`/`.choice` must follow the same rule. The variable rows of the gridded and point data selection tables (`#rows-gridded tr`, `#rows-point tr`) grow only 1% (lift 2px) (2026-11-13); their dataset chips do not grow, so nothing is scaled twice. Icon-only controls (info, gear,
pills, row remove ×) are not covered.

## Text is near-black

In the OceanVal app's windows (`gui.css`), **text is a near-black that reads well on the light grey background** (the user's
rule, 2026-12-24): `--ink` is `#1d1d1f`, and even the quieter text (`--muted`, `--muted-light`: ledes, help lines, captions,
table headers, placeholders) stays dark. Never colour text a light or blue grey on the light background.

## Light and dark

The OceanVal app's windows have a **light/dark button at the top right of the header** (the user's choice, 2026-12-24): a grey
pill (`.btn--ghost`, `#appearance-toggle`, made by `OceanValGUI.mountChrome`'s `appearance` in `gui.js`) reading **Dark** (a
moon) while light and **Light** (a sun) while dark. **Light is the default.** The choice is the setting `"appearance"`
(`user_settings`, kept in the home `.oceanvalrc`, not browser storage; not called `"theme"`, which the old, removed colour
themes left in some files and is ignored), **remembered from one session to the next**; `recipes_gui.render_page` sets
`data-theme="dark"` on `<html>` before the page is drawn, and other open app tabs follow it in `render`. The dark colours are
candidate 03, soft charcoal (`candidates/`), in the `html[data-theme="dark"]` block of `gui.css`: **every colour token in
`:root` needs a dark value there** (`tests/test_appearance.py` checks), and text on a filled colour uses `--on-accent`,
`--on-btn-ink` or `--toast-ink`, never `#fff`. Boxes inside boxes (the viewer's panels and pop-outs) are told apart in dark
by a step lighter per layer (`--layer-2/3/4`, rules scoped to `html[data-theme="dark"]`); light mode is left as it is there.
In dark, a hovered tile's (`.choice`) outline is twice as thick (2px: a 1px ring outside its 1px border, 2026-12-24).

## Buttons: black and grey pills

In the OceanVal app's windows (`gui.css`), **every `.btn` is a pill** (`border-radius: 999px`, the user's choice, 2026-12-18,
an Apple-style look): the main action (`.btn--primary`) is near-black (`--btn-ink`, black on hover), secondary buttons
(`.btn--ghost`, Browse… `[data-browse]`) are light grey (`--btn-grey`) with dark text, `.btn--text` is dark and underlined,
Delete (`.btn--danger`) is red text (`--btn-red`) on grey, and a disabled button fades to 35% opacity. No teal fills or
coloured shadows on buttons. A new button uses these classes rather than colours of its own.

## What is what: press, read, remove (icon-led)

In the OceanVal app's windows (`gui.css`, `oceanval_app.html`, `create_recipes_gui.html`), **only a filled pill (black or grey) can be
pressed, and it starts with an icon** (the user's choice, 2026-12-18, option 11 of `contenders/colour_11_icon-led.png`): `.btn::before`
draws an arrow, `.btn--primary` a play triangle, `.btn--danger` a cross (masks from `--ico-arrow/--ico-play/--ico-cross`); `.btn--text`
and buttons holding their own svg have none. **Anything you only read has no box and no fill**: a plain line starting with a round
green tick (`--ico-tick`, `--icon-green`: done, found, complete, "In bank" = `.btn.is-status`), a ringed i (a note) or a warning
triangle (`.group__line`, `line()` in `oceanval_app.html`). **A tag you can remove** (`.word-list__item`) is a white box with a thin
line, 8px corners, mono text and a ×. Never give a read-only count, badge or status a grey pill (`--btn-grey`): that grey means
"button". A new element picks one of the three roles; do not invent a fourth look.

## Required fields: bold red box

In the OceanVal app's windows (`oceanval_app.html`, `create_recipes_gui.html`, `gui.css`, `gui.js`), **a required question or box is
marked with a bold red box around it while it is still empty** (the user's convention, 2026-11-12). Two mechanisms exist:

- A box or fieldset that must be given: `OceanValGUI.syncRequired` (`gui.js`) outlines it in 4px `--red` (`is-needed`), and the
  "Required" tag is hidden (`.own-req`). Mark a new required box with a `.g-label.is-required` + `.own-req` tag, or `data-check-needed`.
- A required question whose answer is a Yes/No (e.g. "Do you want the report to contain code to reproduce figures?"): its row gets
  `needs-answer` until it is answered, boxed in 3px `--red` with a bold red label (`.yes-no-question.needs-answer` in `gui.css`).

- A tick that must be given (e.g. "confirm what is done with these matchups", "replace the analysis files"): put `data-check-needed`
  on the checkbox; while it is unticked and visible `syncRequired` marks it `is-needed`, and `.tick-label:has(input.tick.is-needed)`
  in `gui.css` boxes the whole row in 3px `--red` with bold red text. Word the label "Required: tick to …, or you cannot continue".

Do not confuse this with the red-and-bold convention for values OceanVal fills in (see the memory on OceanVal changes): a required
box is an empty box that the user must act on; filled-in values are shown red and bold once OceanVal has set them. Colours are tokens.

## Report figures: one name per variable, colour bars on the right

In the validate and compare reports (the user's rules, 2026-12-07): **every colour bar and axis names a variable by
`oceanval/figure_labels.py`** (`name`, `label`, `inside`), one name per built-in variable (`user_recipes.FIGURE_NAMES`), never
from `short_name`/`long_name` directly or a file's `long_name`; and **a colour bar on the right is 80% as tall as the panels it
belongs to, centred, its title on its right reading from top to bottom** (`oceanval/colour_bars.bars_right`, run by
`Figures.show()` and written into map scripts; plotnine's by `plotnine_figures._bar_theme` and `_drawn`). A new figure must follow
both. Details in [docs/dev/report-pipeline.md](docs/dev/report-pipeline.md).

## Land: one grey, on every static map

**Every static map has land, in `map_land.LAND` (`#b3b3b3`)** (the user's rules, 2026-12-28; the grey of the IPCC's CMIP6 sea surface
temperature maps, clear of both viridis and `RdBu_r`), as has the seabed of a transect's section. Never write a land colour of its own
in a figure, and never call `pub_plot`/`panel_plot` without `land` (nctoolkit then draws none): templates pass `land = LAND`, and
`analysis_plots._call` adds it to a script's maps. Only a mesh with coordinates in metres alone has no land.
`tests/test_land_colour.py` and `tests/test_report_templates.py` check.

## Environment setup

Conda is the supported environment (`oceanval.yml`) — `cdo`/`nco` are required and not pip-installable.
OceanVal needs no R (2026-11-17): every report figure is Python, plotnine where ggplot2 drew it
(`oceanval/plotnine_figures.py`):

```sh
conda env create -f oceanval.yml
conda activate oceanval
pip install .
```

Supported Python: 3.10–3.13.

## netCDF processing in code versus tests

Rule: always process model and observation netCDF files using nctoolkit. Testing needs to be as independent as possible. Use xarray for this, where possible.:w


## Running tests

**Use the `ov_testing` conda env for all oceanval testing** (2026-11-10, the user's rule): activate it with `conda activate ov_testing`, then run `python -m pytest`. It is `oceanval.yml` plus pytest, pytest-timeout, pytest-cov, playwright with Chromium, jupyter-book 2, pandoc, xcdat (the tests' own area weights, to check the statistics nctoolkit works out) and xroms (the tests' own depths and thicknesses of ROMS output; both CI workflows install the two), so the browser tests run instead of skipping and nothing needs borrowing from another env. oceanval itself is **not** installed in it: the scratch copy is what is imported (report tests that start kernels need `PYTHONPATH=<scratch copy>`). If playwright or Chromium go missing, fix them there (`pip install playwright && playwright install chromium`), not by symlinks.

**xroms is pinned with its xgcm, `xroms=0.6.2 xgcm=0.8.1`** (2027-01-01), here and in both workflows: it passes xgcm's `Grid` an argument that later versions refuse, and left alone conda takes xroms 0.6.1, which does not say so, and fails. They hold xcdat at 0.9.1. `tests/test_roms_xroms.py` is skipped without xroms, so a CI step checks that it works. Lift the pins together once xroms runs on a newer xgcm.

**Always `python -m pytest`, never bare `pytest`.** The bare `pytest` entry point resolves the
*installed* oceanval in site-packages rather than the repo copy, so tests silently run against
stale code.

**Never run the matchup/validate tests from the repo root.** Several fixtures and test bodies
`shutil.rmtree` the `oceanval_matchups/`, `oceanval_report/`, and `oceanval_results/` directories
in the current working directory — real gitignored output can live under those names at the repo
root. Copy `oceanval/ tests/ data/ setup.py pyproject.toml` into a scratch directory and run
`python -m pytest` from there instead.

```sh
python -m pytest tests/                     # full suite (matchup/validate set: ~4 min)
python -m pytest tests/test_gridded_failures.py   # ~1 min
python -m pytest tests/test_create_recipes.py -k some_test  # single test
```

Coverage config (`.coveragerc`) excludes `tests/` and `oceanval/fvcom.py` (undocumented).

CI (`.github/workflows/python-app.yml`) builds a micromamba env from `oceanval.yml` (the env users install) plus
the test-only extras in `create-args` (Python 3.13, the other nompi pins, pandoc, xcdat, xroms with its xgcm, pytest; and no jupyter-book, which a step checks), then `pip install .` and runs the tests as 20 jobs side by side (GitHub runs 20 at once), shared out by
`tests/ci_split.py`: every job collects the whole suite and `conftest.py`'s `pytest_collection_modifyitems` keeps its share
(`OCEANVAL_CI_GROUP=i/20`). The suite is cut into **units**, what must stay in one job because it shares a module fixture: a
file, unless `ci_split.SPLIT` cuts it by class, by parametrize case (the lazily drawn figure cases) or by test. The units are
packed, longest first, by their median times in `tests/ci_durations.json`; a new test's unit gets 60 s, so nothing needs adding
to the workflow. On Linux each job runs on `WORKERS` pytest-xdist workers (`--dist loadfile`, a file on one worker: xdist
3.8's `loadgroup` loses its groups under pytest 9); macOS runs one at a time. In a CI job, or under xdist, each test file runs
in a fresh temporary folder of links to the checkout (`conftest.own_folder_for_each_file`), so the tests writing cwd-relative
`oceanval_matchups` folders run side by side and none reads what another file left (whatever the packing puts it beside). Every
xdist worker collects the suite itself and xdist needs the same ids from each, so a test id must not depend on the process
(no temporary paths, no set order). Each job prints its 30 slowest tests (`--durations`) and
uploads every test's time as a junit artifact (`durations-linux-<job>`, `durations-macos-<job>`): refresh the times with
`gh run download <id> -p 'durations-linux-*' -D <folder>` for a few runs and `python tests/ci_split.py update <folder>...`, and
see the packing with `python -m pytest --collect-only -q tests | python tests/ci_split.py plan 20 3`. A unit far longer than
the rest sets a run's length: split its file (as `test_report_figures_concise.py` was from `test_report_figures.py`). A report
test that does not need the detailed report (`concise=False`) should use the default, concise, which is much quicker. **A figure test draws a figure once** (`test_sim_plots.draw` keeps each one drawn; every figure runs its script in a Python of its own, seconds each), and **two tests that would run the same `matchup()`/`analyze()`/`compare_simulations()` share one run** (a class/module fixture, or one test with both sets of checks). `.github/workflows/macos-app.yml`
runs the same split on `macos-latest` (Apple silicon, 90 minute limit per job, nightly), from the same `ci_durations.json`.

On macOS (see the fixes from a Mac, 2026-10-22): there is no `timeout` command (use pytest's
`--timeout`), no `os.sched_getaffinity` (`matchall._index_workers` falls back to `os.cpu_count()`;
tests patch it with `raising=False`), and the report notebooks' kernels import the *installed*
oceanval, so reinstall (`pip install --no-deps .`) before running report tests against changed code.
`_run_filtered` waits for the process, not the end of its pipe (`_OUTPUT_GRACE`): nctoolkit's Manager
servers in a kernel that died keep the pipe open, which hung the interim report's builder.
"resource_tracker: There appear to be 1 leaked semaphore objects" at quit is harmless (the tracker removes it): a
process that made a spawn-context Lock (tqdm's `create_mp_lock` does, in a forked process later killed) ended without its
finalizers. `OCEANVAL_TRACE_SEMAPHORES=<file> oceanval` records every semaphore made (`oceanval/semaphore_trace.py`), and
`python -m oceanval.semaphore_trace <file>` lists those never released, with the stack that made each.
Never put conda's `lib` on `DYLD_LIBRARY_PATH`: dyld swaps libraries by file name, so ImageIO's own `libPng.dylib`
became conda's libpng (the file system ignores case) and a report kernel inheriting it could die drawing a figure.

## Architecture

The detail of each area is in `docs/dev/`. Read the file for the area you are changing.

- **Report pipeline** (`validate()`, `compare()`, the Jupyter Book, HTML as the baseline): [docs/dev/report-pipeline.md](docs/dev/report-pipeline.md)
- **Matching and recipes** (`matchall.py`, `gridded.py`, `parsers.py`, `create_recipes.py`, the domain, the matchups' keys): [docs/dev/matching-and-recipes.md](docs/dev/matching-and-recipes.md)
- **Recipes of the user's own** (`.oceanvalrc`): [docs/dev/user-recipes.md](docs/dev/user-recipes.md)
- **What OceanVal remembers** (`.oceanvalcache`, the simulation bank): [docs/dev/cache-and-bank.md](docs/dev/cache-and-bank.md)
- **The data store** (`data_store.py`, Expand, the store view): [docs/dev/data-store.md](docs/dev/data-store.md)
- **File workers and `cdo sinfo` checks** (`file_workers.py`, `cdo_check.py`): [docs/dev/files-and-cdo.md](docs/dev/files-and-cdo.md)
- **Analyze** (`analysis.py`, FVCOM, transects, map changes): [docs/dev/analyze.md](docs/dev/analyze.md)
- **Compare simulations** (`sim_compare.py`, unify, domain mask, units): [docs/dev/compare-simulations.md](docs/dev/compare-simulations.md)
- **Simulation monitor** (`sim_monitor.py`, `monitor_read.py`, `monitor_times.py`, its cache, report and window steps): [docs/dev/monitor.md](docs/dev/monitor.md)
- **Compatibility checks, and view simulation output** (`compat_check.py`, `pattern_checks.py`, `viewer_*.py`): [docs/dev/tools-and-viewer.md](docs/dev/tools-and-viewer.md)
- **The `oceanval` command and its windows** (`app.py`, the pages, Back, Restart, Preferences): [docs/dev/app-windows.md](docs/dev/app-windows.md)

Rules that apply across the code:

1. **Model variables are read only by `oceanval/model_expr.py`.** Never `split("+")` a model variable. `tests/test_model_expr.py` checks it against CDO; `OceanValGUI.expression` in `gui.js` is a port, so change both.
2. **Import nctoolkit through `oceanval/quiet_nc.py`** (`from oceanval.quiet_nc import nc`).
3. **Ask every question through `oceanval/prompts.py`** (`ask`, `interactive`, `answered_by`). Never call `input()` or `isatty()` directly.
4. **Never `.load()` or read the whole values of a model file.** Model output is processed by nctoolkit/CDO, which streams it. xarray is for coordinates and small files OceanVal writes itself. There are two exceptions, which read values with h5py for speed, and nothing else may read model values that way: the simulation monitor's reader (`oceanval/monitor_read.py`, the user's choice, 2026-12-11), **one time step of one variable at a time, worked on a slab at a time**; and the viewer's plots of a location (`oceanval/viewer_point_read.py`, the user's choice, 2026-12-24), **one grid cell, by its indices**, of the variables, depths and times plotted (and what gives its cells' depths: for FVCOM, `zeta` at the cell's nodes; for ROMS and CROCO, `h`, `mask_rho` and `zeta` at the cell, or at the two or four a velocity is between, `oceanval/viewer_roms.py`; for NEMO, the thickness of its cells there, `oceanval/viewer_nemo.py`; for any other model, the depth, height or thickness of its cells there, or the bed and the sea surface, `oceanval/viewer_levels.py`).
5. **Before `topvalue`, `bottomvalue`, `vertical_mean` or `rolling_mean`, ask for `surface.finite_missing(ds)`** (`setmissval,1e20`). A NaN missing value breaks CDO 2.4.1 for those operators, and for regridding (`remapbil`/`remapnn` give nothing from a field with missing cells: `sim_unify._regrid` and `sim_fvcom` ask for it first). A new one must do the same (see [docs/dev/files-and-cdo.md](docs/dev/files-and-cdo.md)).
6. **Every window read of netCDF holds `oceanval.netcdf_lock.LOCK`.** CDO runs in its own process and needs no lock.
7. **Every typed box has `autocomplete="oceanval-none"` (never `off`: Chrome ignores it on boxes that look like address fields, e.g. "first") and a name starting `ov-search-` (Safari ignores `autocomplete` and offers the address book unless it takes the box for a search box; `unremembered()` in `gui.js` sets it), and every colour is a token** (`:root` in `data/gui.css`), never hex.
8. **Every user-visible change needs the three documentation surfaces**, listed below.
9. **Every vertical calculation on model output rests on `thickness`** (the user's rule, 2026-12-07): either `"z_level"` (the
   levels are depths, positive down; nctoolkit's `fixed=True`) or the cell thickness the user gives (a variable name or a file;
   its first time; surface first, inverted with the model when `matchall.is_z_up`). This covers water-column means and
   integrals, interpolation to observation depths, depth-range means (`depth_mean`), point and cast depths, and transect
   sections, in validate/matchup and in Analyze/Compare. Never default to either or infer the layers another way; if neither
   is given, raise (`matchall`'s `thick_check`, `analysis.require_thickness`). There are three exceptions: raw FVCOM, whose sigma
   layers' thickness open_fvcom works out; **ROMS** and CROCO (the user's choice, 2026-12-31), whose thickness `oceanval/roms.py`
   works out from the s levels (`Cs_w`, `hc`, `Vtransform`), `h` and `zeta` if it is left out, and says so, never guessing a
   piece that is missing (it raises, naming it); and **NEMO** (the user's choice, 2026-12-29), whose thickness (`e3t` and its other
   names) is found by `oceanval/nemo.py` if it is left out, and said ("OceanVal thinks this is NEMO output: using e3t as the cell
   thickness"). Never fill in `z_level` for NEMO: its levels' depths are nominal. A NEMO name or sign is written in `nemo.py` only.
10. **Be careful with GETM-style output** (the user's rule, 2026-12-07). GETM writes its **first level at the bottom**
   (positive up), on a vertical dimension with **no coordinate variable** (its heights are a 4D `zct` named in each variable's
   `coordinates`), with the thickness (`hnt`) varying in time. So: never assume level index 0 is the surface; anything that
   sums or counts from the top (cumulative depths, cell centres, depth-range weights, a transect's section, "first/last level")
   must invert the model and the thickness together (`matchall.is_z_up`, `invert_levels`); a mean or integral over the whole
   column does not care about order, but a depth or a depth range does. CDO's `topvalue`/`bottomvalue` read such an axis
   as it stands, so check the level they take; `_top_cell_depths` uses `vertical_min` of the depths for that reason. Every
   new vertical calculation gets a test on the `upside_down`/`getm_like` fixtures of `tests/test_matchups.py` (or the same
   files made the same way) giving the same answer as the right-way-up output.

### Network dependency for gridded recipes

Built-in gridded recipes point at remote THREDDS/data servers (NCEI for WOA23, oceancolour.org for
OCCCI, ICDC for NSBC). These are frequently unreachable/slow from development machines. When
testing code that registers recipes, pass `file_check=False` and expect registering the full
recipe set to take significant time even then; prefer `oceanval.parsers.find_recipe` directly
(pure, no network) to validate recipe arguments quickly.

### Documentation surfaces (keep in sync, they drift independently)

There are three places describing behavior, which must be updated together after any
user-facing change to the package:

1. **`docs-site/`** — the marketing/docs site deployed by `.github/workflows/pages.yml` to
   `PlymouthMarineLaboratory.github.io/OceanVal`. Plain static HTML, no build step or templating engine, so
   shared header/nav/footer markup is duplicated across all eleven `.html` files and must be
   edited in each if changed structurally. See `docs-site/README.md` for full details (version
   badge mechanics, the `archive/` snapshot system, page↔`.rst` mapping).
2. **`docs/source/*.rst`** — the Sphinx/Read the Docs source that `docs-site/`'s pages were
   originally redesigned from and roughly mirror 1:1 (e.g. `recipes.rst` ↔ `recipes.html`).
3. **`README.md`** (repo root) — usage examples/feature list.

**A new built-in dataset (a recipe in `RECIPE_CATALOGUE` or `POINT_RECIPE_CATALOGUE` in `oceanval/create_recipes.py`, and its
label in `recipes_gui.DATASET_LABELS`) goes on the website in the same change, by default, without being asked:** a row in
each table of `docs-site/datasets.html` (gridded or point; Region, Variable, Dataset, Years, Water column, Units, and the
click-to-expand text for a gridded one) and in `docs-site/recipes.html`, plus a sentence on how it is downloaded and treated
where it is not like the others. Take every cell from the catalogue (the app's `DISPLAY_NAMES`, `_COVERAGE`/`_POINT_COVERAGE`
years, `_has_vertical_option` for Water column, `_GRIDDED_UNITS`/`_POINT_UNITS`), never from memory, so the page says what the
app says. `tests/test_units.py` checks both pages against the catalogue and fails for a dataset left off.

**Tracked counts:** the home page (`docs-site/index.html`, the "Validate up to 24 variables using gridded and point datasets" feature line) states how many variables OceanVal can validate. This is counted from the catalogues: the variables are the distinct `variable` values across `RECIPE_CATALOGUE` and `POINT_RECIPE_CATALOGUE`, leaving out `stratification`, which is worked out from temperature and salinity and is not a variable of its own (the user's rule, 2026-11-18): 24 (sea-ice concentration, `siconc`, added 2026-11-30; dissolved iron, `iron`, released 2026-12-09). Whenever a built-in dataset or variable is added or removed, update that line in the same change. The archived pages under `docs-site/archive/` are not updated.

Don't hand-edit generated pieces: `docs-site/archive/`, the
`<!-- OCEANVAL_VERSION_HISTORY_START/END -->` block in `version-history.html`, and each page's
`#oceanval-docs-version` badge — all are maintained automatically (see `docs-site/README.md` and
`claude_updates.md`, which has the full prompt/checklist for post-change doc sync plus specific
pitfalls to avoid, e.g. `.gitignore`'s `/oceanval_*` rule must stay root-anchored).

## Known environment quirks (re-verify before relying on these)

- `weasyprint` may be present but broken (version/tinycss2 mismatch) in some installs, causing
  `validate(pdf=True)` to warn and silently skip PDF generation rather than error.
- Report-output changes (PDF/Word/HTML) are best verified by actually rendering and visually
  inspecting the artifact (rasterize PDFs, screenshot HTML with a headless browser using a virtual
  time budget for MathJax, etc.) rather than reasoning from code — these bugs tend to be purely
  visual.


## Random design principles for the app

- Minimalist
- If there is a user entry box, let the text in the box speak for itself. It should tell users what to do. No need for extra stuff.
- Always make it clear to users things are happening when they are happening. Default to rotating circles, progress trackers or X/N trackers.
- Be consistent with plotting. Where possible, use nctoolkit for gridded maps, plotnine for scatter/line/heatmaps.


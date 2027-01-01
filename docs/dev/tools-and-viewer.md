# Tools & checks and view simulation output

Moved out of `CLAUDE.md` to keep it short. The core rules stay there.

### The compatibility check (`oceanval/compat_check.py`)

- **There is no page of its own any more** (removed 2026-11-09: the output step's per-pattern checks, `pattern_checks.py`, do the job). Tools & info has three tiles
  (`#view-help`: bank, data store, Preferences, About; two by two). `compat_check` is the engine `pattern_checks` runs for each file pattern.
- A grid of six questions per file, each with a turning circle (`gridMark`, the matchup grid's marks plus `warning`; `COMPAT_MARKS` in the page), then a tick,
  a warning or a cross, and a message under it. `compat_check.ROWS`: `cdo` (`cdo sinfo` runs and finds a variable on a grid; a crash is
  `cdo_check`'s wording), `regrid` (the first time step at the surface, to 360x180 by `bil` and `nn`; one failing is a warning, with
  `explain()`'s sentence; **a generic grid says in words it cannot be regridded**), `mean` (`analysis_series.robust_spatial_mean`: no cell
  areas is a warning), `time` (`time_stamps._read`/`_evidence`: dates, resolution, calendar, end-stamped times), `interactive` (the viewer's
  own `viewer_plots.map_plot` of `viewer_catalogue`) and `climatology` (Analyze's `pub_plot` map of the
  surface's mean over the file's first 12 steps, a PNG). Only the sea surface is used (`surface_level` of the catalogue).
- **Everything runs in a child process** (`Compat`, run as `compat_check.main`; killed by `cancel` and by `STEP_TIMEOUT`
  without news): CDO can crash and nctoolkit's pools can hang. Its events are `MARKER` lines on stdout. **The variable is asked first when the file has more than one**
  unless `variable=` is given (status `choose`; the child waits on stdin, and nobody is timed while they choose).
- **FVCOM is told first** (`fvcom.is_fvcom`): it should be compatible, CDO cannot read it (OceanVal opens it with nctoolkit's `open_fvcom`), so `cdo`, `regrid` and `mean` are
  skipped; `time`, `interactive` and `climatology` are made, the climatology drawn on the mesh (`compat_check._fvcom_climatology`, `mesh_maps`) from the surface layer.

### View simulation output (`oceanval/viewer_*.py`)

- Ported from the standalone ncviewer (2026-10-28): **netCDF files** (`#menu-viewer`, `data-action="viewer"`, `viewer_app.VIEWER`) on the page the
  landing page's first tile opens (`#home-viewer`, `data-action="viewer_menu"`, since 2026-12-27; Tools & checks is last); the landing page's six tiles are 3 x 2 (`.choices.is-side`). Mixin
  `viewer_app.ViewerSteps` of `App`. **Up to four simulations are shown side by side (2026-11-10, the user's redesign).** The tile opens the
  viewer page at once (`App.view == "viewer"` for the whole action; there is no setup page and `viewer_scanning` is no longer a view):
  each simulation is a panel, a `viewer_app.ViewerSlot` kept in `App.viewers {1..VIEWERS_MOST: slot}` (`slot.view`
  is `setup` → `viewer_scanning` → `viewer`; the catalogue, missing values, scan, times, the reading counter `reading`, the missing-value
  guess and the search it kept are the slot's own). `_viewer_current(slot, number)` is how a thread knows it is still wanted (the panel is
  still there and nothing was dropped). **Every viewer endpoint takes `viewer=<panel number>`** (`_viewer_slot_of`: none means panel 1;
  nothing read is "Nothing has been read yet."); `/api/setup` takes it as `form["viewer"]`; `/api/viewer/add` (the lowest number free, up to
  four) and `/api/viewer/remove` (not panel 1) are steps. Opening or setting up one panel never closes another. Back drops every
  slot (`_viewer_drop_all`) and keeps each form in `App.viewer_kept` (the forms the page sends as `forms {number: form}` win, they are the
  boxes not applied) for the next `choose` to start from (`_viewer_enter`: panel 1 and each kept panel, their readings not kept); Restart
  clears both. **The times of the files are read one panel's at a time** (`_viewer_turn`, a Lock waited for in `_viewer_their_turn`
  while still wanted; each reading starts processes of its own) and **maps are drawn one at a time** (`_viewer_drawing` around
  `map_plot`: geoviews keeps state between maps). `state.viewer` is `{panels: [slot.state()], most, coast}`.
  **The panel's box is the shared setup form, moved into a pop-out** (`#vw-setup-pop`, one instance: `openSetup(number)` moves
  `#setup-error` and `#setup-form` into it under the panel asked, `closeSetup` moves them back into `#view-setup`; a draft of what was
  typed and not applied is kept per panel in `panelDrafts`). So the directories-down
  logic, `depthBox`, "Finding files", the recent-directories arrow and the `restart` Skip box are OceanVal's own (`fillSetup` fills from the
  panel's form or draft, `setupForm()` sends `viewer`, `refreshSetup` enables `#vw-apply`, `submitSetup` closes the box on success;
  `simulationOnly()` hides the domain/years as for Analyze); only
  the missing value is the panel's own, set in the **Map options** box (`mv-from`/`mv-to`, the bottom of the box; one From and one optional To, the user's rule, 2026-10-30; `viewer_app.parse_missing` takes the JSON rows, sent by `api/viewer/set_missing`). The setup page has no missing value box (removed 2026-11-11). **The server applies the guess** (`viewer_missing.guess`, asked by the setup page's `askMissingGuess` through `/api/viewer/missing` once files are found, and kept by `_viewer_guess_thread`): `_apply_guess` puts it in the panel when the guess is for the panel's simulation (`ViewerSlot.missing_key`, `_guess_key`) and the user has not typed a value (`missing_source == "user"`), with `missing_source` `found` (amber) or `ersem` (assumed). `state()` gives `missing_looking` for the spinner line "Attempting to identify missing value range". Continue keeps the panel's own value only for the same simulation. Typing in a box drops the colour at once. The map is drawn again when the server changes the value. `simulation_paths`. The missing value search (`viewer_missing.guess(keep=)`) keeps the `Catalogue` it read as `_viewer_scanned = (key, catalogue)`
  and `_viewer_setup` takes it over (`_viewer_taken`, key = simdir, ndown, split exclude, split require) instead of scanning again; `_viewer_drop` closes
  one nobody took. The scanning page therefore says only "Reading the variables of each file type: n of m". `viewer_times.load_cache` stats by threads.
  **`viewer_catalogue._lonlat` must read through `ds.variables[...]`, never `ds[...]`** (a DataArray each time made it quadratic: a 335-variable NEMO
  restart took 36 s, a whole scan 82 s); `tests/test_viewer_catalogue.py::TestAFileOfManyVariables` fails on it.
- Maps: `viewer_plots.map_plot` (hvplot → Bokeh json_item; holoviews/hvplot/bokeh imported only when a map is drawn, a test
  checks) and `viewer_mesh` (FVCOM Mesh/Raster, numpy only, apart from `oceanval/fvcom.py`). GET `/api/viewer/catalogue`,
  `/api/viewer/plot`, `/api/viewer/limits`, `/bokeh.min.js` (the installed BokehJS, loaded by the page only once the viewer
  opens, `ensureBokeh`). **A map keeps its true proportions**: `viewer_plots._render` adds `item["aspect"]`
  (`frame_aspect`: the frame's height/width from the figure's ranges, a degree of longitude being cos(mid latitude) of
  one of latitude; metres as they are; None for grid indices, which fill the box). The axes are hidden (`xaxis=None, yaxis=None` in `map_plot`: no labels, numbers or ticks; the labels stay in the json, `visible` false), and the colour bar has `clabel=""`. The page's `fitFigure` sets the
    figure `fixed` with `frame_width`/`frame_height` as large as fit the panel's plot box (what is round the frame measured from
  the laid-out figure; `invalidate_layout`, as a new frame size alone is not laid out), again on resize
  (a `ResizeObserver` for each panel); box zoom has `match_aspect`. **The page's JS block "View simulation output" is the `ViewerPanel` class,
  one per panel**: the panel's markup is `<template id="vw-panel-tpl">`, its elements found by `this.$("name")` (`data-vw="name"`, so no ids
  but the two figure containers' `vw-<n>-plot`, which Bokeh embeds by id), its variables, time, colours, years, animation, frames and figures
  its own, the arrow keys going to the panel last used (`activePanel`). `renderViewers()` reconciles the panels with `state.viewer.panels`;
  `enterView` disposes them on leaving. The figure helpers `figures`/`aspects`/`release`/`fitFigure`/`fitAndSettle` after the block are the
  shared ones of the other windows' maps (Compare, the domain mask, the report's pattern maps), not the viewer's.
  **Layout** (`.vw-panels[data-count]`): one panel fills the window with the dashed `+` beside it; two fill its height side by side with the
  `+` bar under them; three and four are 2 x 2 and the `+` goes at four. An empty panel's box opens by itself in its middle, for a new panel or an emptied one
  (`.is-empty`, `wantsBox`, set in `ViewerPanel.update` and acted on in `renderViewers`, which `openSetup` serves). It has no close button:
  it closes when a simulation is given, the panel is removed, or Back is used, and the **+** is hidden while any panel is empty. A loaded panel
  has no button to change its simulation (Back, or × and a new panel). **The variable column** is a container-query grid (`@container
  (min-width: 520px)`) with a draggable divider (`.vw-split`: pointer capture, arrow keys, Home/End, double-click resets; 40 px to 55 % of the
  panel, `SIDE_*` constants; the contents hide below `SIDE_USABLE`; the width is kept per panel number in `localStorage`
  `oceanval-vw-side-<n>`). The depth is filled in from the folders' layout by `useProbe`, with no pop-out (removed 2026-11-10). A panel with its box is `z-index: 20`, and the `.picker` dialogs (25) open over it. The box has no outside-click or Escape
  handler now; the drop-downs' lists are on the body.
- **2-D lon/lat are never a quadmesh** (the user's choice, 2026-12-29: Bokeh draws one as a polygon a cell, with a pale line round each), but for
  a strip one cell wide or a grid whose raster cannot be made. Where they are of a regular grid (NEMO's AMM7) `viewer_plots._on_axes` puts
  them on 1-D axes, and the map is an image of the cells themselves (`AxisCells`). No map is smoothed.
- **Nor are uneven 1-D axes**: `_evened` first asks if they are even but for the file's rounding (within `AXIS_TOLERANCE` of a cell: HYCOM's, CIOPS's),
  and the map is then of the cells themselves, no more than `MAX_EVENED` (HYCOM took longer than its mesh had with `MAX_PIXELS`); if not (Mercator latitudes), `viewer_plots.spread`, always the last step (after `moved_to`), makes an image whose
  pixels take the cell they are in (`viewer_cells.even_pixels`, `PixelCells`; more than `ENOUGH` pixels along an axis only if a cell would have none, as twice the pixels take twice as long). Only a strip one cell wide is a mesh.
- **Colours**: `colour_limits` is symmetric about 0 only if the lesser side reaches `SLIGHT` (1%) as far as the other (AMM15's depths, 3 cells of 1.3 million
  above the sea, were red and blue).
- **The automatic scale is of the area shown** (the user's choice, 2026-12-29: simulation maps, linked or not; a matchup's and the data store's keep theirs).
  The page sets it, with nothing asked of the server: `valuesShown` reads the pixels in the figure's ranges, `colourLimits` is a port of `colour_limits`
  (change both; a test compares them), `paintMap` sets the mapper, before a new map is shown (`MapFigures.draw`'s `before`) and `RECOLOUR` ms after a move.
  Linked maps wait for each other (`arrived`), as their scale is of all of them. With no colour map picked the reply has the two `palettes` to change between.
  Nothing in the area: the last scale stays. A strip one cell wide is no image and keeps the server's limits. Play's scale is of the run in the area
  (`/api/viewer/limits` and `/linked/limits` with `box`: `Catalogue.ends`, `viewer_plots.values_in`), is not in the frames' requests, and is renewed behind them after a zoom (`renewScale`).
- **Grids drawn on a raster** (`oceanval/viewer_grid.py`, `viewer_plots.cells_image`/`needs_raster`): an unstructured grid (one horizontal
  dim with 1-D lon/lat on it, `about["cells"]`, which `mappable` accepts: ICON, FESOM) and every other one with 2-D lon/lat (rotated, uneven,
  with a seam, |Δlon| > 180, or a north fold) are drawn as an image on a regular lon-lat grid: each pixel takes the
  nearest cell (scipy cKDTree on the sphere) within its radius (the farthest row/column neighbour; an unstructured cell's 4th nearest),
  cells piled more than twice at one place (fill coordinates: NEMO's land processors, CESM's at -1, -1) left out, the two of a fold sharing
  the larger radius. Global maps are -180..180 (geoviews refuses a global 0..360 image). Its coastline is `coastline_overlay` (an `hv.Path`
  in the map's axes, as FVCOM's), never hvplot's `coastline=`: once a map past 180° is drawn, geoviews' shared coastline refuses every
  later one. `Raster._fill` gives its nearest cell to a pixel that is in none by the radii but holds a cell's centre,
  or is a hole one pixel wide (coastal meshes: STOFS). A grid with over `LAYERED` (2%) of its cells turned over (a ROMS grid whose land is squashed over its sea,
  CBOFS: 7%; tripolar ones are under 0.3%) has only its cells with values placed (`of_values`, kept for the last mask), each sized by its neighbours with values:
  as the nearest 16 can all be land. `raster_for` keeps the last `KEPT` rasters. Its tests are not in git (the user's rule, 2026-11-01: they would
  bloat the repo): the gitignored `test_cmip6/` (`python -m pytest test_cmip6` from the repo root, never in CI) tests every one of
  the 33 grids of the CMIP6 models by a small piece of it (`test_cmip6/grids/`, `grids.json` lists each grid's models, made by
  `test_cmip6/make_grid_files.py`) and every model whole from the gitignored `cmip6/{model}/` (the smallest
  `tos_Omon_*_gn_*` file of each non lat-lon model from ESGF, `cmip6/inventory.csv`).
- **Models that say where their cells are in a way of their own** (`oceanval/viewer_places.py`, 2026-12-29; `tests/test_viewer_places.py`). `viewer_catalogue.open_dataset`
  gives every file opened what it lacks (`with_places`), so `_lonlat` finds it: radians are put in degrees (MPAS, ICON), and a UGRID mesh's
  node/face/edge coordinates are on the variables that are on them, turned into lon/lat by pyproj if in metres and the file names a projection
  (`_projection`: `epsg`, `EPSG_code`, WKT, proj4). Added coordinates have the attribute `ADDED`, and `about["placed"]` says so: `viewer_compare._selectable` is
  then False, as CDO would not find them in the file. `about["faces"]` (`meshes_in`) is the mesh a variable is on: `Catalogue.mesh_under` (which gives FVCOM's too, and is what a
  map is drawn with, never `mesh`) makes a `FaceMesh`, the cells cut into triangles, drawn by `viewer_mesh.Raster` as FVCOM's (`viewer_plots.faces_image`, `viewer_cells.FaceCells`). By
  their centres (`viewer_grid.Raster`) long, thin cells left gaps (Delft3D-FM's Western Scheldt). One that goes round the globe has cells across the map's edge, so it is drawn by its
  centres. With no projection the axes are `"metres"` (SCHISM: `about["lon"]` is None). **Tiles**: lon/lat along three dims (MITgcm's LLC90) are all `about["horizontal"]` (`_in_tiles`: not
  if they are the same in each, as along an ensemble's members), and compared stacked into one dim. **A grid in another file**: `scan` looks for one only if some variable has no places
  (`_grids_beside`: the first file of each file type, and files beside it whose names match `_GRID_FILE`), by the names of the dims, or by their sizes in order if none
  fits; it is kept in `Catalogue.grids`. Lon and lat that are each called the other are put right (an archive of FESOM's).
  MOM6's 1-D `xh`/`yh`, "nominal" in their long names, are up to 6° from the cells (NWA12), so `about["nominal"]` looks for the grid file as well (by the names of the dims only), and
  without one the page says so (`viewer_plots.NOMINAL`, sent as the map's `warning`: its other notes are not on the page). 1-D axes in plain "deg" that only a long name calls longitude or latitude are taken as such (`_in_words`: IMARPE's ROMS). **A rotated pole or a projection**: `rlon`/`rlat` (`grid_longitude`, `projection_x_coordinate`, or "rotated" in the long name: `on_a_projection`) are never lon/lat, as the coastline
  was then in the wrong place (MET Norway's wave models); 2-D lon/lat on the same dims are used though the variable does not name them, or they are worked out from the grid mapping (`_from_projections`, pyproj). Values over `ABSURD` (1e29) are missing though no `_FillValue` says so, in the map and in the plots of a cell.
- **Levels with no depths** (a vertical dim with no 1-D variable, as GETM's `z`/`zi`, written bottom first) are named
  "0 (bottom)" … "29 (surface)" when `viewer_catalogue._ends` can tell: from a vertical coordinate of the variable
  (`coordinates`/coords spanning the dim, `positive`/`standard_name`; GETM's `zct_av`, with -1e20 on land) or else from
  the wet cells of its first and last level (z-levels); else bare indices. Only a strided slice of the first time step
  is read. `surface_level` is where the page's level starts. A coordinate that only numbers the levels (`viewer_levels.numbers_only`: 1..N, `model_level_number`, units `level`, a density) is no depth, and its numbers are the labels. Levels with depths of their own open at the one nearest the surface, whichever end that is (MOHID's is the last).
- **Times** (2026-12-24, the user's rule: every time CF allows is shown): `cf_times.py` is OceanVal's own reading of units and calendars, used by
  `viewer_times.py` in place of cftime, which refuses `months since` in most calendars (WOA23), weeks and a file's own calendar, and misreads some
  time zones. It gives what cftime does wherever cftime reads a time rightly. **A month is the calendar's, as CDO's**, not UDUNITS' twelfth of a year (a time
  before the date it is counted from can differ from CDO's by up to a day, as CDO rounds towards that date). Both files are loaded by path (`_beside`) and import nothing of OceanVal.
  - `viewer_times.file_times` gives the file's time axis, with `others` for variables on another one; `viewer_catalogue._streams` makes a file type
    for each. `about["time_dims"]` can be several (a forecast's runs and lead times: a step is the last of them quickest), and `about["timed"]` says
    whether a variable changes from step to step, which one with no such dimension does where each file is a time.
  - Steps with no dates (`has_times` false) have `undated`: what they are (`title`) and their numbers (`values`). They are called by their month,
    season, run or number, or by their file, stay in the files' order, and are never compared as dates: use `viewer_times.order` and the page's `stepAt`.
  - `READER` is raised when more is read of a file's times, so that what `~/.oceanvaltimes` has is read again.
  - Matchup reads model times with `file_times` too, and shares `~/.oceanvaltimes` (`matchall.index_times`, see
    matching-and-recipes.md, "The model's times"): a change to what `file_times` gives changes validation's dates.
- **Delft3D** (checked on the ten runs of `delft3d/`, 2026-12-31): Delft3D 4's `KMAXOUT(_RESTR)` are numbers into `SIG_LYR`/`SIG_INTF` or, for its z layers, `ZK_LYR`/`ZK` (`viewer_levels._delft3d`); `U1`/`V1` use `DPU0`/`DPV0` (`_beside`); its z layers hold an unmarked -999, which `viewer_missing._delft3d` looks for. Delft3D-FM's sigma formula names `mesh2d_waterdepth`, which has the tide in it already (`Source.whole`), older ones the bed's height (`bedlevel`), and what is on edges is at the mean of its cells (`Source.link`).
- **A location's depths are in m** (the user's rule, 2026-12-31): `viewer_point.profile_about` converts an axis in cm, km or "meters" as `CellData` is made; one with no units, or of pressure, is left as it is.
- **Plots of a location** (2026-12-24, the user's design): a click on a map opens `#spot-dialog`, a pop-out with the plots of the cell under the
  pointer. **The exact cell is read, never a regridded one or the nearest** (the user's rule), and only it. If several plots are possible it asks
  which (the × of a plot goes back to asking, `leaveSpotView`/`otherSpotPlots`, and the × there closes the pop-out; Escape and a click outside close it from anywhere); one opens by itself; with none it gives the value; no data is a toast. The ring on the map goes when the pop-out closes (`clearMark`). Five modules, each small and with one job:
  - `viewer_cells.py`: which cell a point of the map is. One class for each way `viewer_plots` draws (`AxisCells`, `QuadCells`, `RasterCells`,
    `MeshCells`), each undoing the drawing with no search and no file opened; `axes` says what the drawing's axes are ("lonlat", "metres" or
    None), which also decides the coastline. What is slow to work out of a grid is kept by `viewer_grid.kept_for`. `draw_map` returns it beside the item (`map_plot` is the old
    three), and the panel's `Points` keeps those of the last `MAPS_KEPT` maps by number (`"drawn"` in the reply of `/api/viewer/plot`).
  - `viewer_point.py`: which plots there can be (`PLOTS`, one record for each, which the page is sent too: a new plot's texts, times and depths go there; `CellData.look` and `plots`: a click reads one value and one beside it in depth), what has
    been read of a cell (`CellData`, kept for the last `CELLS_KEPT`, so another plot or depth reads only what it lacks), how far it is
    (`State`) and the reading (`Job`, one for each page and panel). `Points` is `ViewerSlot.points`; `_viewer_drop` closes it.
  - `viewer_point_read.py`: the reader, a script run in a process of its own (as `viewer_times`; `CellReading`), **the second exception to
    rule 4 of CLAUDE.md**. h5py by index, in steps of whole blocks where they are compressed or no larger than `BLOCK_SMALL`; of a large uncompressed block only the
    values are read, with HDF5's block cache off. netCDF4 for netCDF-3, web addresses and compressions h5py lacks (asked on opening). It starts alone and shares the files out to workers only if the rest would take over `POOL_FROM` seconds.
  - `viewer_point_plots.py`: the figures, `bokeh.plotting` (not plotnine: they are interactive, as the maps are). bokeh is imported by the first
    one drawn. `NUMBER` is how numbers are written on the axes and in the tooltips.
  - **It fills in as it is read** (the user's rule): files go in the order of their names, which is that of their times, and
    `State.drawn` shows each depth only as far as the reading has got without a hole. The page polls `/api/viewer/point/plot`; the first figure is embedded, and later ones
    only give it their numbers (`refillSpot`: `parts` names the models, those called `pt-…`; `layout` says whether they fit), so it keeps its zoom and does not
    flicker. `.spot__ring` fills with the share read, and turns while there is nothing to count (the app's spinner's own style rules). Time plots do not wait for the times of
    every file (`catalogue.steps_known`); the axis then grows. `/api/viewer/point/close` stops a reading, and one nobody asks after for
    `FORGOTTEN` seconds stops itself.
  - **Moving about in it** (the user's rules): from plot to plot by round arrows outside the card, ←/→ and "4 of 7" (`renderSpotPlace`), stopping at
    the ends, as the report's Gallery view does (`report-pipeline.md`); there is no way back to the list. A profile's time has `‹` `›` buttons and
    no keys, as those are the plots'. The plots of one depth (`depths` is "one" in `PLOTS`) share a drop-down of the depths with data, which are looked for after the
    plot is drawn. Both are the pop-out's own (the page's `spot.step`, `spot.when` and `spot.level`) and never move the map: what there is to plot is judged by the click. A
    profile is read in the window's process if that is quick (`read_profile`), about 0.1 s a step, and its axis is of all that has been read (`CellData.span`).
  - **Which depths have data** is found by halving (`find_depths`), as a model's go from the surface to the sea bed. A mean of observations (the World Ocean
    Atlas's `n_mn`) can have gaps and a value below them: for a plot of every depth the levels past those found are looked at too, where that unpacks no
    more than `PAST_BYTES`, and wherever the plot has a gap in it (`gaps`, `past_gaps`).
  - Colours, log scale, missing values, sums and Select years follow the map. The heatmaps' limits start as the map's and are then the pop-out's own
    (`ViewerPanel.spotScales`, by variables, file type and plot): they never change the map.
  - Depths have the surface on top whichever way the file has them (`about["level_positive"]`, None for levels with no depths, which are
    only numbered). **FVCOM's layers are at real depths in these plots** (the user's choice, 2026-12-29), though the map's Select depth numbers them, as a
    layer's depth differs from place to place: `siglay` (a layer's middle; `siglev` for a variable on the edges) x (`h` + `zeta`), below the sea surface, at a
    profile's own time, and on average over the times plotted elsewhere (`CellData._about`, in `State.about`; None for any other output). It has to be fast:
    `viewer_mesh.Layers` reads the layers and `h` once, with the mesh, and `zeta` comes in the answers of the values (`viewer_point_read`'s `"beside"`), from the same
    opening of the file and in one request for an element's three nodes, about 0.7 ms a time. With no `zeta` the plot says that the depths are of the water at rest;
    with no `h`, or no water, the layers keep their numbers. **NEMO's cells are at real depths too** (the user's choice, 2026-12-29), as its levels' own (`deptht`)
    are nominal: the middle of each cell is the thickness (`e3t`) above it and half its own (`viewer_nemo.Cells`; a variable on W is on the cells' edges). What NEMO
    output is, and which variable is the thickness, are told by `oceanval/nemo.py` alone, from the headers: by name and description (`signs`, `thickness`; the names by
    NEMO version, and those refused, such as `O3_c_e3t`, are in `tests/test_nemo.py`). `viewer_nemo.source` looks in the variable's file, then another file type on the
    same grid (its file at the nearest time), then a file beside the output (`mesh_mask.nc`, `domain_cfg.nc`, `e3t.nc`; old meshes' partial steps, `e3t_ps`). Every cell of
    a column stretches by the same ratio, so a column is read once and then only the top cell's `e3t` at each time, `"beside"` the values if it is in their file; the
    ratio is checked at two other times, and if it does not hold (z-tilde) columns are read. Nothing of it is read on the click (`find_depths`). `CellData.notes` says
    when only `e3t_0`, or nothing, was found, and the info panel has "Model: NEMO" and "Cell thickness". **ROMS's and CROCO's levels are at real depths too**
    (the user's request, 2026-12-31), by `viewer_roms.py`. Their s (`s_rho`, -1 at the bed to 0) is no depth: `viewer_roms.surface_end` tells s and sigma (by `roms.is_roms`, or
    CF's standard name of any model's) and `describe_variables` then gives numbered levels, bottom first, with no units and no `level_positive`, so that neither an axis nor the matching
    of depths (`levelOf`, `in_metres`) can take it for metres; before, it did, and the map opened at the bottom. `described` reads, at the scan, the s levels alone (`Found`, kept as the stream's
    `"roms"`; `share` lends one file type what another on the same grid says), with `roms.py`'s own finding of the pieces, so that the viewer and matchups agree. Either `Vtransform` puts a level at a
    share of `h` + `zeta` (`Stretch.shares`), so the mean depth over some times is its share of the mean water, and `viewer_roms.Column` is used as `viewer_mesh.Column` is: `h` and `mask_rho` are read once,
    when the first plot is (`load`, never on the click and never holding `CellData.changed`), and `zeta` comes `"beside"` the values. A velocity is between two cells (four for psi), told by the sizes of its
    grid: the mean of their depths, or the one that is sea. Shares that are not in order from the surface to the bed are refused. With a piece missing (`not_found`) the levels keep their numbers and a note names it;
    the info panel has "Model: ROMS" and "Level depths". `Times` keeps the file's calendar: a 30 February is placed as far through its month as it is in the file's. **Any other model's levels** are at real depths where the files say how deep they are (the user's request, 2026-12-31),
    by `viewer_levels.py`, never for FVCOM, ROMS or NEMO (`_ruled`). A `Source` is a depth or height on the levels (which of the two, and which end is the surface, by its values: `_runs`), a cell
    thickness (only if the surface's end is known), or a CF formula (`_FORMULAS`, with Delft3D-FM's `ocean_sigma_z_coordinate` and Delft3D 4's `KMAXOUT_RESTR`). `describe_variables` keeps the best one that
    fits a variable's own dimensions and times as `deep`, and what a variable says itself as `gives`, for those of another file type at the same times (SCHISM's `zCoordinates`: `beside` then has `files`).
    `viewer_levels.Column` is used as `viewer_roms.Column` is, but reads a value for every level beside each time. Levels below the bed go on past the last, so all are in order. Heights are not corrected for the
    sea surface. GETM is told by its `long_name` "general vertical coordinates" to be bed first. With none of these: `NOT_FOUND`. `tests/test_viewer_levels.py` has each model's layout, and GETM's upside down.
- Tests: `tests/test_viewer_*.py` (simulations in `tests/viewer_simulations.py`, fixture `viewer_simulation`), spread over the CI groups.
  `test_viewer_app.py` reaches a panel as `app.viewers[n]` (`_view(app, sim, panel=n)`, `_wait_for(app, view, panel=n)`); `test_viewer_browser.py`
  drives the page by `[data-panel="n"] [data-vw="name"]`.

- **Open in another tab (2026-11-10).** A panel's `open-tab` button opens the page's own address with `?mirror=<panel>` (`MIRROR` in
  `oceanval_app.html`): that tab (`body.is-mirror`) shows only that panel, with no Back/Restart/+/×, and the server needs nothing new
  (a slot is already shared by every page). The tabs follow each other over `BroadcastChannel("oceanval-viewer")`:
  `ViewerPanel.broadcast` sends `{panel, pick, playing}` after any input/change/click/keydown in the panel when it differs from the last
  snapshot sent or received (so no echo), leaving `step` out while playing (each tab plays its own frames); `applyMirror` sets `pick`,
  redraws and starts or stops Play, held in `mirrorPending` until the catalogue is loaded. A new tab sends `hello` and the other answers.
  Zoom is not mirrored. When the panel's slot goes (Back/Restart), `#mirror-closed` covers the page.

- **Every panel, the first included, asks what to show** (2027-01-01, the user's choice): two equal buttons, **netCDF files** and **Observational datastore** (`data-vw="choose"`; `ViewerSlot.source` is None until one is
  pressed, then `netcdf` or `store`, by `/api/viewer/source`). The setup box has a Back to them (`#vw-setup-back`). Tests press the button with `tests/viewer_pages.py`.
- **A dataset of the data store in a panel** (`oceanval/viewer_store.py`, 2027-01-01) is a `viewer_catalogue.Catalogue` like any other (`PanelCatalogue`, made from a `store_viewer.StoredGrid`), so maps, animations, clicks, units,
  linking and differences are the viewer's own code. It has one variable in one stream of every time held, on one grid over all the areas held (`_axis`; `field` puts a time's values in their place, empty elsewhere). Its
  variable is `placed`, so a difference uses `field`, not CDO on the file, which would miss what `put_right` does to sea ice; `field` must keep the units and `standard_name` of its lat and lon, or CDO finds "generic grids".
  `Reached` says which file has which time, area and depths, for a click. Steps without the depth chosen are left out of an animation (`levels_at`).
  - Opening is `/api/viewer/store_open` (`viewer`, `key`): a dataset's name, never a path, and the store is only read. `store_remove` closes the panels that show what goes. Back keeps each panel's source and dataset.
  - In the page a store panel has the lists of the datastore's page in place of the search box (`data-vw="dataset"`; `storeLists`, `fillHeldFirst`, `showHeld`, `openStoreExpand` take elements or ids). `isStore`, `renderStage`, `stored`, `openDataset`,
    `keepDataset`/`takeDataset` (the time, depth and colours kept when a dataset is read again after Expand).
- **Units** (`oceanval/viewer_units.py`, 2027-01-01, the user's choice: validate's approach, in every panel). `PanelUnits` is the panel's own (`slot.units`): the units chosen of each variable, and the numbers typed for a variable and target. `alone(about, label)` is the
  `Conversion` of a panel by itself, `to(target, about, label)` into another map's. OceanVal converts first (`unit_conversion.suggest`), typed numbers win, and missing values are applied before either. Every route that gives values goes through the `Conversion`
  (map, limits, value under the pointer, click, plots, difference), so a new one must too. A dataset's is worked out from its catalogue units and OceanVal's name for the variable, not the units displayed.
  The pop-out is `openUnits`, with a row for each map while they move together, the one whose units they are in first.

- **Maps moving together** (2026-12-26, the user's choices: one shared column while linked; all are linked, two are compared). The page's `LinkedMaps`
  (the one `linked`) and the server's `viewer_linked.LinkedSteps` (a base of `ViewerSteps`) and `viewer_compare.py` (no window code).
  - **One panel leads** (`linked.lead`): its variable column is *moved* to `#vw-shared-side`, so its controls and listeners are used as they are. Hence a
    panel finds its parts by `this.parts`, kept when it is made, never by a query of its root. Its `requestPlot`, `fetchFrame` and `ensureScale` ask
    `/api/viewer/linked` for every map in one reply; a follower's `requestPlot` goes to the lead. `giveBack` returns all that was lent (columns, missing
    value boxes, titles) and must be called before a panel goes (`linked.leaving`). Unlinking goes on from where the maps were (`lend`).
  - **Are the variables the same?** (`#vw-same`, 2027-01-01, the user's choice) is always asked when the box is ticked, and linking starts on the answer (`saySame`; `linked.same`, null until then).
    - **Yes**: what each panel shows goes with what the lead does (`pairUp`, kept in `said`), so nothing is asked of a dataset, nor of two simulations each already on a variable. If the lead's variable or a dataset changes so that a dataset's pairing is
      not known (`unsaid`), the question is red again and that map waits.
    - **No**: every request has `same=0`. Side by side only; each panel keeps its own variable, file type, units and colours (`goesAlong`, `coloursOf`, `paintOwn`), and only the place, time and depth are shared (`lend`). The server makes each `Side` with
      `units.alone` and replies with limits for each map (`_linked_apart`; `each` of `/linked/limits`). The shared column has the listed panel's picker, units and options (`list`, `sendListsHome`).
  - **Datasets in linked maps**: a simulation leads if any has a map (`best`), but one with several years takes over (`handOver`). The units are a simulation's even so: `units_of` names the map they are of (`unitsFrom`), if not the lead. A store panel counts as one of the maps
    while it is read or has nothing held (`loaded`), so `panel.catalogue` can be null.
  - **Whose variables are listed** (`linked.listed`, 2026-12-30, the user's choice) is not who leads: it is changed only by the drop-down `#vw-link-list` ("Variables of"), or when its map is no longer on
    show (`render`), and `handOver` leaves it be. `list` puts the panel's `picker` (search box and list) in the lead's column, and the lead's in the listed panel's, out of sight; `sendListsHome` undoes it.
    A follower's list marks `namesOf(panel)`, never its `pick`, which is stale while its map has a problem. What is picked in it goes to `chose`: the lead maps it if it has it (so the time, units and
    longitudes stay); else it is the answer to what was being asked of that panel; else the panel leads (`passTo`). An `answer` about a variable is kept both ways in `said`.
    What must be answered is boxed in red: the questions in `#vw-link-asks` by `data-check-needed`, the file type (linked or not) by `needs-answer` on the panel's `streams`.
  - **`MapFigures`** is the two stacked figures of a box (drawing, fitting, letting go); `ViewerPanel` extends it, and the difference is one by itself.
  - **What goes with what is worked out in the page** (`match`: `asks` for the variable and file type, `stepOf`, `levelOf`). Times are matched by the text of
    their month, day or year (`TIME_PARTS`), never by `stepAt`, which pairs the wrong month where two models stamp months on different days. A time a run lacks is said,
    not replaced. Depths are matched by the nearest, in metres (CESM's are in centimetres), never interpolated.
    Numbered levels (`level_labels`) go by their number from the surface, and only with numbered ones: beside depths, only the surface has a match.
  - **The difference** is on the coarser grid (`viewer_compare.spacing`), by nctoolkit, with `finite_missing` before regridding; `Differences` keeps the
    last few. One is worked out at a time (`_working`). A map CDO cannot select (`_by_cdo`: CDO 2.6 takes months with no years for no time, 2027-01-01) is the viewer's own slice (`Catalogue.field`), as it is for layouts CDO does not know. **No statistics of it are shown** (mean difference, RMSD: the user's choice, 2027-01-01): they belong in validate, and cost time at every zoom.
  - **How the maps were made** is always said, in `#vw-read-how` above them (`renderHow`, 2026-12-30, the user's choice): on their own grids, or for a difference `Difference.note` ("" on one grid,
    which the page words; the matchup viewer shows none). It is empty until the difference of the pair picked is there. `#vw-read-notes` has only units and times.
  - **Longitudes**: `viewer_plots.moved_to` puts a map about the lead's middle longitude, and its cells become `viewer_cells.MovedCells`, so a click still finds
    the file's own cell. The page sends `centre` back with a click, for a map whose cells are no longer kept.
  - `Points.value_at` gives the value under the pointer from the last `VALUES_KEPT` maps drawn. The layers `vw-mark` (the ring) and `vw-cross` are in every viewer map.
  - A swipe is two panels in one grid cell, the upper with no background and its plot clipped (`clip-path`, which also cuts off its pointer events).
  - **A click plots every simulation shown** (2026-12-29, the user's choices: a line for each; heatmaps as a panel for each and their difference; a panel per depth; averages
    over the years they share; a click on the difference does the same). While linked, `ViewerPanel.clicked` hands over to `LinkedMaps.clicked`, which owns the pop-out as `MatchupMaps`
    does; `spotAsked` sends the maps with every request. The server is `viewer_linked_point.py` (routes `/api/viewer/linked/point`, `/plot`, `/close`), the figures
    `viewer_point_together.py`, which also draws a matchup's model and observations.
    - A plot over time has each simulation whether or not it has output at the time of the maps ("absent": its cell is found with another step); only the depth profile needs that time.
    - The page's levels are nominal, so depths are matched again on the server (`matched`), at the depths each has there (`CellData.known`: FVCOM's layers, NEMO's cells). The list is
      that of the simulation `ref`: the lead, unless it has no data there.
    - Times of a difference are paired by `same_times`, a port of the page's `stepOf`: change both. Finer depths are interpolated to the coarser's (`at_depths_of`); nothing else is ever interpolated.
    - The panels' figures are named `panel …`, not `pt-…`: the page refills everything named `pt-`. It keeps the zoom of each by its name (`spotFigures`).
    - Heatmaps share one time axis unless more than half of it would be empty in all (`_panel_ranges`: control runs centuries apart), when each has its own.
    - With nothing to plot, "value" is a list, a name and a value for each, on rows of their own in the pop-out.
    - **One plot or panels** (2027-01-01, the user's choice): `#spot-panels` at the top of the pop-out, for plots of lines of several maps, sends `panels=1`. `_groups` then gives a figure for each, and `_panels` puts them on one axis of values
      (one `DataRange1d` of all that is drawn). Of several depths each simulation's panel has a line for each (`_several_apart`). Variables that are not the same are always so, with style's `own`: units, scale and colours each, no limits and no difference.
    - Names are directories', and long: `fitted` cuts what they share and then their middles. Values whose units cannot be converted are drawn with their own units in the legend, and have no difference.
    - **A single year is matched by the month** (2026-12-29, the user's choices: only with no year in common, repeated in every year of the others, on the maps and the plots).
      `LinkedMaps.byMonth(panel)` alone decides, from whole records (not the years typed), and gives the sentence that says so, which goes with the simulation as `"by_month"`; the
      server never decides again. The one with several years leads (`handOver`). `stepInYear` picks the map's step: by month and day if both are daily, else by month; 29 February goes with 28.
      In the plots `in_every_year` gives a `Model` with its times and values set in each year of the others (nothing more is read), so lines, panels and `same_times` work as they are.
      A year both have is compared as itself, a climatology's stamped year included. Months of no year are `"months"` in a stream (`viewer_times._steps`: a variable named month, or units of
      months with whole numbers 1 to 12); bare numbers, and ROMS's seconds of a repeating year, are not known. A difference of daily and monthly output is allowed only here.
    - Checked on 2026-12-29 with every netCDF file on the user's Mac (`netcdf_data/`, CMIP6, FVCOM, NEMO and others), each with a copy of itself and with other models.
  - Tests: `tests/test_viewer_compare.py` (xarray and numpy check it), `test_viewer_linked_app.py` and `test_viewer_linked_point.py` (HTTP), `test_viewer_linked.py` (browser); of units `test_viewer_units.py` and `test_viewer_units_browser.py`; of datasets in a panel `test_viewer_store.py` and `test_viewer_store_browser.py`.

- `viewer_remove` (`/api/viewer/remove`): panel 1's × empties it (a fresh `ViewerSlot(1)`, which has its two buttons again); panels 2–4 are removed. Panel 1's × shows only while there is something in it.

### View simulation output: an existing validation (`oceanval/matchup_viewer.py`, 2026-12-27)

The user's design, in place of interactive gridded maps in the report, which would have been hundreds of MB: the app has a server, so it reads the matchups as they are looked at.
Mixin `MatchupSteps` of `App`.

- **Views**: `home` → `viewer_menu` → `matchups_menu` (where the matchups are, looked up by `api/matchups` as it is typed, and two tiles, disabled when there are none of the
  kind) → `matchup_maps` (gridded) or `matchup_points`. Back is one step at a time and lets go of what was open; what was chosen is kept in the page. `App.matchups_dir` is the directory.
- **Gridded** (`GriddedMatchup`): the matchup's surface file and its `_vertical.nc` file are two streams of one `viewer_catalogue` catalogue, and `model` and `observation` two variables of it.
  The surface (`SURFACE`, level -1) comes from the surface file, so the maps agree with the report's; the depths from the other. The two files can be cut to different parts of the grid,
  so a cell of one is found in the other by its place (`Catalogue.nearest`, `SAME_PLACE`). At most `KEPT` matchups are open; one whose files have changed is opened again.
- **Units**: the values of a matchup are already in one unit, but the `units` attributes of its two variables can differ. Both are given the definitions' unit after the scan, so that
  nothing is ever converted. A climatology's years are placeholders, so its times are named by month (`time_words`).
- **Maps**: all three (model, observations, difference) are always shown (the user's choice, 2026-12-27: no side by side option). They are drawn by `LinkedSteps._linked_maps` and `_linked_difference`, which `viewer_linked` calls too. In the page, `MovingMaps` is the base of `LinkedMaps` (simulations) and `MatchupMaps`,
  and has the linked zoom, the cross (simulations only: `crossed` is false for a matchup, the user's choice, 2026-12-27), and the values; `MatchupMap` is a map's box. Its boxes are put on the page when it is first opened, as the viewer's are found by the same `data-vw`.
  A logarithmic scale keeps a lower limit above 0 as given (`viewer_plots.draw_map`), so that both maps have the same.
- **One scale for all times** (`GriddedMatchup.scale`) is of every time, or of `SCALE_TIMES` evenly spaced ones when there are more.
- **A click** is `viewer_point.Points`/`CellData` for each of the two, drawn on one figure by `viewer_point_together.draw` in the report's colours (`plotnine_figures.LINES`). The pop-out is the viewer's (`#spot-dialog`),
  asked for at `spot.panel.pointPath`. A click on the difference map (`of=difference`) has one plot, the bias over time (`draw_bias`: `series`, or `seasonal` for a climatology), never logarithmic.
- **Point**: `matchup_map.write_matchup` writes the matchup's scripts to a temporary folder, removed when the page is left, and `data/matchup_map.js` draws them. (The validation report had a page with this map, removed 2026-12-27, as this one made it redundant.) A matchup is given
  a new name each time (`m01`, `m02`...), as the page keeps the data it has loaded by name. Only the names written are served (`/api/matchup/points/file`).
  - **The data are scripts**: `m01.js` (the Bokeh figures as `json_item`, and what there is at each location) calls `OceanValMap.index`, and `m01_0000.js`... (its rows, `ROWS_MOST` a file, a location
    never in two) call `OceanValMap.rows`. Each is loaded when first needed. Arrays are base64 of little-endian numbers (`packed`; `unpack` in the script).
  - **What a click shows** is worked out in Python (`_view`): `PROFILE` (some time has two or more depths), `SERIES` (several times, never more than one depth at once) or `VALUE` (nothing to plot: a click
    does nothing). A location is lon/lat to `PLACES` (4) decimals.
  - **Months**: `views` gives that for all months and, if there is more than one, for each **calendar** month, whatever the year. The colour scale (`bias_span`) is one for all of them. Too many sets can be
    ticked to work out in Python, so `combine` in the script puts the ticked months' views together: the bias weighted by `n` (the values it is the mean of, not the rows: a cast can have none), times and rows
    summed (a time is of one month), depths as the union of each month's `levels`. The line above the map is written from `rows`, `first` and `last` (each location's years) and `where`, and counts only the
    locations in the area the map shows (`inView`, at each change of its ranges, once a frame). The page carries the last ticks to the next matchup (the `ov-months` event).
  - **Stratification** has measures, not depths: the pop-out is the cast's temperature from `_profiles.csv.gz`, with its measures in a table, and the map is the bias of `dt`.
  - **Bokeh**: it takes a colour bar's height in pixels only, so the script sets it to 80% of the frame, and the bar's title is the label of an axis with no ticks, as Bokeh's own is on top (never hide an axis's
    numbers with a text size of 0: Safari ignores it and draws them at 10px). The map's axes write nothing past 180° or 90° (`OceanValMap.tick`), which a wide window shows. Bokeh takes two clicks in 0.3 s for
    a double one wherever they are, so the map listens for both `Tap` and `DoubleTap`. `OceanValMap.where` and `state` are for the tests.
- **Save matchups** (point): `OceanValMap.selection` gives the ticked months and the longitudes and latitudes the map
  shows, and `/api/matchup/points/save` writes the csv's rows within them (`matchup_map.selected`, which compares the rounded coordinates the map draws). The name is
  asked by the folder browser in a save mode (`DESCRIBE["save-matchups"]`, `save`), which starts in the directory `oceanval` was run from with no name. `.csv` is added, a
  file there is only written over once ticked, and nothing is written inside an `oceanval_matchups` folder.
- Tests: `tests/test_matchup_viewer.py` (HTTP, checked with xarray and the values the files were made of: `tests/matchup_files.py`), `test_matchup_viewer_browser.py`.

### View the observational datastore: its maps (`oceanval/store_viewer.py`, 2026-12-27)

The data store's own maps, largely the same as an existing validation's. Mixin `StoreSteps` of `App`; what is held of each dataset is `store_view`'s ([data-store.md](data-store.md)).

- **Views**: `home` → `datastore` → `store_maps` or `store_points`, which use the existing validation's sections (`#view-matchup-maps`, `#view-matchup-points`) in a store mode: `MAPS_OF` in the page has the
  endpoints (`api/store/...`), the maps there are and the words of each, and `enter(of)` changes between them. The lists have what is held first (`fillHeldFirst`, two `optgroup`s).
- **It only looks, and only at the store.** A request names a dataset (`nitrate/woa23`, `temperature/woa23/2005-2014` for a decade), never a path; the files are `data_store.pieces`' of the saved folder.
  Nothing in the store is written, locked or removed, nothing is downloaded, and a csv is refused inside it.
- **`StoredGrid`: the files of a dataset need not have the same area, or depths.** They are grouped into `Part`s (one box, one set of levels, so one grid), each a stream of one catalogue, and the parts' times are
  put in one order (`Time`). Each map is drawn from its own file, but every one in the frame of all the area held (`viewer_plots.draw_map(frame=)`, the coastline too), its longitudes on one convention, so the
  map does not move as the time does; `said_of` says which area the time is held for. The colour scale is of every part (`scale`).
- **A click** finds the cell by its place in every part that has it (`cell`, one for each), and their readings are joined (`_joined`) with a gap where a time does not have the place. The mean profile is of the
  times with the water column.
- **What is shown is what a validation uses**: only the recipe's variable, climatologies by month, GLODAP's own depths, and sea ice as `sea_ice.prepare` has it (`SeaIce`, through `Catalogue.put_right`): open water is
  0 where OISST's mask is in the store, and `OPEN_WATER` says so where it is not.
- **Point**: `matchup_map.write_observations` is `write_matchup` without a model (`alone` in the index, read by `data/matchup_map.js`): viridis, of the mean of each location's values. The map opens on the
  mean of all depths (`ALL_DEPTHS`: From 0, To empty; the user's choice, 2026-12-27).
- **From and To** (the user's choice, 2026-12-27) are the depths of both point maps, the store's and a validation's water-column matchup's: the `depths` of the request, `[from, to]`, null for no limit, both ends
  included (`matchup_viewer.depths_asked`, `matchup_map.between_depths`). The map is of the casts with a value there, coloured by the mean of the values (or biases) there, which are what is counted and saved; a click
  still plots the whole cast. Its extent is that of every depth, so it does not move as they change. The reply's `depths` is null where there are none to choose. The last `POINT_MAPS` maps written are kept.
- **The colour scale** of the store's point map (2026-12-27): `write_observations` writes a regular and a logarithmic scale, each with a colour bar, one of them hidden, and their own limits in the index's `scales`. The page
  changes between them and sets their ends (`OceanValMap.colours`), with nothing read again; `matchupPoints.colour` keeps the choice until the variable changes. A bias has one scale.
- ICES's exports go through `ices`' own reading, so its failed values are left out.
- The viewer's panels show a dataset too, from the same `StoredGrid` (`viewer_store.py`, above).
- Tests: `tests/test_store_viewer.py` and `test_store_viewer_browser.py`, on the made-up store of `tests/store_files.py`.

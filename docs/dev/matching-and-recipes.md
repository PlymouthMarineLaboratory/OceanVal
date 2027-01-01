# Matching and recipes

Moved out of `CLAUDE.md` to keep it short. The core rules stay there.

### Matching and recipes

- **nctoolkit is imported through `oceanval/quiet_nc.py`** (`from oceanval.quiet_nc import nc`), which silences its import warnings and output (errors still raise); the report templates do the same. Scripts that must stand alone (`analysis_plots.NC_IMPORT`) wrap the import in `warnings.catch_warnings()` instead. `tests/test_quiet_nc.py` fails on a direct import.

- **A model variable is one name, a sum (`a+b`) or a formula in CDO's `expr` (`a+2*b`), and `oceanval/model_expr.py` is the one
  place it is read** (the user's design, 2026-11-09): never `split("+")` a model variable. `parse` (raises `ExpressionError(message, start,
  end)`) gives `text` (no spaces), `names`, `kind` (`NAME`/`SUM`/`FORMULA`) and `tree`; `names`/`kind`/`normalise`/`tidied` never raise
  (what cannot be parsed is read as names joined by `+`, as before); `problem(text)` is the check; `cdo_operator(target, text)` is the
  quoted `-expr,'t=...;'` nctoolkit's shell needs; `describe` is "Sum of a, b" / "Expression based on a, b". A text with no operator,
  bracket, comma or space is one variable whatever its name. The grammar is CDO 2.4/2.6's, found by probing CDO (precedence loosest
  first: `?:` (nested needs brackets, none unbracketed in a function's arguments, one needs a variable), `&& ||`, all comparisons at one
  level, `+ -`, `* /`, unary `- !`, `^` right-assoc); `FUNCTIONS` are element-wise only, `REFUSED` (statistics over grid/levels, level
  selection, grid/time functions) say why. `evaluate(tree, values)` is it in numpy as CDO works it out (missing in, missing out, but
  `0*missing` is 0; domain errors are missing); since raw FVCOM output is opened by nctoolkit's `open_fvcom`, CDO works
  formulas out for it too, and nothing in the package calls `evaluate`.
  `tests/test_model_expr.py` checks random formulas against CDO itself and **`OceanValGUI.expression` in `gui.js`, a port of the
  parser** (its tables are `model_expr.tables()`, put in by `render_page` for `/*__OCEANVAL_EXPR_TABLES__*/`), so change both
  together. Where it is applied: point matchups `-expr,'total=...'` (was `sum_all`), gridded sums after the monthly means as before but
  a FORMULA per time step in `gridded.model_dataset(formula=, target=)` (the mean of a product is not the product of the means),
  Analyze/Compare at the end of `analysis._model_data` (`row["formula"]`). The point cache keeps each matchup's normalised model
  variable (an entry of another, or of none, is not used). A formula's units are its first variable's: `units._check` and
  `sim_compare_forms.unit_rows` give status `formula` (`unit_conversion.formula`), and the units steps show the row in amber with a
  Formula tag (`unitsFormula`, `tr.is-formula`) and its boxes outlined in red until filled (as an `unknown` row's are; see app-windows.md,
  `data-check-needed`); Compare always shows a formula's row, except for raw FVCOM on its mesh (`formulas=False`).
- **A name with a `-` in it (`siconc-t`) is told from a subtraction by the output's names** (the user's design, 2026-12-30). CDO's `expr`
  has no quoting and reads it as `siconc - t`, without a word if both are there. `parse(text, available)` looks at every way of taking
  the names in `available` whole: one whose variables are all there is it; two raise `AmbiguousError` (never a guess), whose message gives
  both spellings (`"a-b"` in double quotes, `(a)-b`); none, and the longest names are taken whole, so what is missing can be said.
  Without `available` a `-` is a minus, as before: **pass `available` wherever the output's names are known** (`parse_among(text, outputs)`
  for several kinds of files: a reading needs its names in one kind), once, and hand on the result's `text`, not what was typed. `text`
  has such names in double quotes, so it reads the same with no `available`: it is what `row["read_as"]`, a monitor row's and the
  matchup mapping's `model_variable` hold. Scripts, boxes and saved choices keep what was typed (`kept`, `written`: quotes only where
  needed), and **anything a person reads goes through `shown`** (no quotes). `row["parts"]` are the files' own names.
  **CDO**: `select`, `chname`, `subset` and `rename` take `siconc-t` as it is, so a variable on its own keeps its name, and the h5py readers
  need it. Only `expr` does not: `cdo_operator` renames it as the file is read (`-expr,'total=siconc_t__ov*100;' -chname,siconc-t,siconc_t__ov`),
  and back again when the variables are kept (`aexpr`). The `__ov` (and a number if needed) keeps it apart from a `siconc_t`. Never write
  a formula for `expr` any other way. `_QUOTABLE` are the characters both CDO and nctoolkit's `rename` take (`.` `-` `@` `%` `:` `=`, a digit
  first); `+` and accents fail in nctoolkit's `rename`, `*` and `?` are CDO's wildcards, spaces, commas and brackets split its arguments:
  refused, with "Rename it in the files". `tests/test_hyphen_names.py` checks each part of OceanVal on such files.
- **Units parser** (`unit_conversion.suggest`, shared by validate and Compare): units are read word by word against `_UNITS`, with pint doing
  the arithmetic. Time units are `s`/`min`/`h`/`d`/`month`/`yr` (no prefix on `min`/`h`/`d`/`month`: `_NO_PREFIX`); a year is pint's 365.25 days
  and the note says so (`_parse` marks `time:long`/`time:short`, `_suggest` turns a year meeting a shorter time into the `year length`
  assumption). A mass per area per time (`_KINDS`) is turned into moles by `_MASS_PARTNERS`, as a mass per volume is; for `co2flux` a label `C`
  or `CO2` names the moles (`_SUBSTANCES`) and an unlabelled mass is taken as carbon (CMIP6's `fgco2`), said in the note. `_flux_sign` only
  **warns** where the model's `co2flux` is positive out of the ocean (`_flux_direction` reads long_name, standard_name and `positive`, which
  `units._description` includes); the built-in observations are positive into the ocean, and a negative multiplier is the user's to type.
  In a `multi` `variableBox` the search is the name under the caret (`nameAt`; `*`/`?` are the formula's, not wildcards; a sum keeps
  the part between `+`s), a click inserts where the formula waits for a value, a formula's names cannot be taken out by -/× (edit it),
  and `.vars__expr` under the box says "Sum of ..."/"Expression based on ..." (unknown names marked) or marks the wrong part once typing
  pauses (`EXPR_PAUSE`; the message only with `explain`, the own data box: elsewhere the page's row check says it).
- `oceanval/matchall.py` (`matchup`) and `oceanval/gridded.py` (`gridded_matchup`) do the actual
  model↔observation matching for point and gridded data respectively; `oceanval/fvcom.py` tells raw FVCOM
  output apart and opens it (below).
- `oceanval/parsers.py` defines `Validator` (the `definitions` singleton, exposed as
  `add_point_comparison`/`add_gridded_comparison`) — a dynamic attribute-tracking object recipes
  register themselves onto — and `find_recipe`, which builds obs-source URLs without touching the
  network (useful for validating recipe arguments offline).
- **`gridded._crop_to_model_data` finds the matchup's extent on a horizontal mask** (any time or level with a model value), never with
  `to_dataframe()`: a table of a 3D model against a 3D observation is their outer product (140 GiB for vertical WOA23 oxygen, 2026-11-16).
- **Built-in gridded observations come five ways**: over THREDDS (`thredds=True`: WOA23, NSBC, OCCCI, COBE2, OISST; CDO
  reads whole global fields over OPeNDAP and `gridded.py` crops them afterwards), as a plain file (GLODAP), built into a
  file (`obs_convert`), or **cut on an ERDDAP server** (`oceanval/erddap.py`, CoralTemp, 0.05°): a fine global product is
  too large to crop afterwards (~100 MB a global month), so `erddap.fetch` asks griddap for the model's box (rounded out by
  `data_store.snap`) a year at a time as `.nc` (the current year ends at `(last)`, as a time past the axis is a 404; 503 is
  retried). Such a recipe is `thredds=False` and is known by its griddap address (`erddap.dataset_of(obs_path)`), with no
  flag of its own in the comparison. It is never thinned (the user's choice, 2026-11-12): global models use OISST/COBE2.
  **`only_domain`** (the user's rule, 2026-11-27): a catalogue key naming the one domain a gridded dataset is offered for (OSTIA's is `"nwes"`); `recipe_rows` passes it on and the window's `outOfDomain` hides it for any other domain, like the shelf's datasets (revealed by "Show hidden datasets"). The info box's note says the Copernicus Marine login is required.
  Or **cut by Copernicus Marine** (`oceanval/cmems.py`, OSTIA, daily 0.05°, 2026-11-25): it has no OPeNDAP, so
  `cmems.fetch` asks the `copernicusmarine` toolbox's `subset` for the box a month at a time, as netCDF3 (CDO 2.6
  misreads netCDF4 string attributes: calendar "p", year 30), and makes each month a monthly mean in degC at once
  (`cmems.monthly_mean`), deleting the days. The toolbox is optional (not in the requirements) and its own login is
  used (`copernicusmarine login` or the env vars; `cmems.check_login`); neither is asked for before the matchup, as a
  failed remote gridded matchup is recorded and retried like any other. `gridded._server_cut` and
  `data_store.server_cut` route a source to `erddap` or `cmems`, which share an interface (`DATASETS`, `dataset_of`,
  `years`, `fetch`): a new server-cut source adds a module of the same shape to both tuples.
- **A global NEMO ORCA grid loses its two halo columns before it is regridded** (`gridded._orca_halo`/`_without_orca_halo`,
  2026-11-30). On eORCA025 the first column repeats the last but one, and with it CDO left the cells beside it with no model
  value: a 0.5° column at 72.6°E was empty in every matchup of SE-NEMO, for every variable.
  - The grid counts as ORCA when, in 9 rows in 10, its first column equals its last but one and its second equals its last.
    Rows of land NEMO did not compute have -1 longitudes.
  - Dropping it is a CDO `selindexbox`. A regular synthetic grid does not show the gap, so the fix was checked on SE-NEMO itself.
- **A depth mean of gridded observations** (`depth_mean`, COPEPOD's 0–200 m) is weighted by each cell's thickness within the
  depths (`gridded.depth_weights`, used by `mean_over_depths`). The thickness is found by `_thickness_name` (2026-12-01): the
  variable with levels and the most dimensions that is not a coordinate's cell bounds. A NEMO thickness file cut by CDO lists
  `nav_lon_bnds` (y, x, nvertex) before `thkcello`. The first variable of 3+ dimensions, which was taken before, was those
  bounds, and CDO could not read the weights it made, so every depth mean on XIOS-written NEMO output failed. The test NEMO
  files have no such bounds (`tests/test_depth_weights.py` makes one).
  Output whose surface is at the bottom (GETM's, `session_info["invert"]`) is inverted before `mean_over_depths`, as the thickness
  was (2026-12-07: it was not, so the bottom cells got the top cells' weights). On `z_level` output the weights are each level's layer
  (`oceanval/z_levels.py`: halfway between levels, the surface for the first, the last as thick as the gap above, as
  `skill.layer_thickness`) within the range, a CDO `expr` of `clev` (`z_levels.range_weights_expr`), through the same weighted sum:
  it used to keep the levels inside the range and `vertmean` them, so a layer the range cuts counted whole or not at all.
- **Sea-ice concentration (`siconc`, 2026-11-30)** has three recipes, all fractions (units `1`):
  - COBE2's and OISST's `icec.mon.mean.nc` are read like their SST: same THREDDS server, their own `DOWNLOADS` file.
  - Two observation fixes are asked for by the recipe (`obs_open_water`, `obs_max`, set only for OceanVal's own data) and
    applied by `sea_ice.prepare` in `gridded_matchup` straight after `obs_multiplier`/`obs_adder`, whatever way `ds_obs` came:
    - OISST leaves open water empty, so empty sea cells become 0 from OISST's `lsmask.oisst.nc`, fetched once through the
      store as an `oisst` piece of variable `lsmask`. The mask is **added** (0 sea, missing land), never multiplied: CDO's
      `mul` takes 0 × missing as 0.
    - COBE2 has values up to 1.05, so they are capped at 1 (`setrtoc`).
  - **NSIDC CDR v6** (`nsidc`) is built (`obs_convert.nsidc`, `NSIDC_URL`):
    - Each region's monthly aggregate (`sic_ps[ns]25_<YYYYMM>-<YYYYMM>_v06r00.nc`, found from the folder listing) is downloaded.
      Its lat/lon sit in a group CDO skips, so CDO builds the grid from the `crs` polar stereographic projection.
    - Flags above 1 (2.51 pole hole … 2.54 land) are made missing. The data is put on a global 0.25° grid **conservatively**:
      bilinear loses every coastal cell (Arctic March extent 13.8 against the Sea Ice Index's 15.1 M km²).
    - The regions are combined with `ensemble_max`, which skips missing; units are set by `ncatted`, as CDO writes "1" as a number.
  - Identification: `_candidate_long_names` has a `siconc` rule, because `plain()` drops anything with "ice" in it. It takes
    "ice … fraction/concentration/percentage/cover" and not per-category fields (SI3's `siconcat` is on an `ncatice` axis that
    looks like levels), masks (`simsk15`), melt ponds, snow or fluxes.
  - The units step reads a fraction or a percentage (`unit_conversion._ICE_SCALES`) and converts between them for `siconc`
    only: the general rule against ratio conversions stays.
  - COBE2's ice ends in 2019, so `create_recipes._VARIABLE_COVERAGE` overrides the recipe's coverage, and `store_view._ranges` is
    keyed by (variable, recipe).
- **User point data** (`obs_path`) is one csv file or a directory of csv files, whichever `parsers.point_files` finds: a file is used as
  it is (whatever its name, and not filtered by `exclude`), a directory gives its `*.csv`, not those below it. Registration (`add_point_comparison`),
  `matchall.point_match`, `recipe_checks.inspect_point`, `own_data.check_entry` and the window's wording all use it, so a new place that
  reads `obs_path` must too. **Longitudes above 180 in the csv are made `lon - 360` as the files are read** (`read_csv_simyears`, and the range
  `inspect_point` reports), before `lon_lim` and the matching: nctoolkit's `match_points` does not wrap.
- **`mm_match` runs `match_points` with `MAX_REMAPS=1`** (`matchall._one_remap`, 2026-12-10): CDO works the remapping weights out
  again for each level whose land mask differs and by default keeps every set, 7.7 GB (bilinear) and 7.6 GB (nearest neighbour)
  for one day of eORCA025's 75 levels, against 0.8 GB with one set, values identical. `match_points` remaps one time step at a
  time, so one variable costs no time; two (stratification's fallback, T and S) work the second's weights out again (66 s a day
  against 32 s, 1.3 GB against 8.1 GB), kept because memory is what stops a run. Gridded matchups' remaps (many time steps of a
  field) are not given it: there one set would work each level's weights out again for every time step.
  `tests/test_point_matchups.py::TestRemapWeights` checks it is set while the points are matched and changes no value.
- **Gridded time series are matched month by month** (`climatology=False`, observations of more than one time): `gridded.common_times` finds
  the time steps of each side whose (year, month) the other lacks and `ds_obs`/`ds_model` `drop(time=...)` them (listed in `end_messages` by
  `describe_months`; nothing in common is an error), then the two are merged by year and month (`paired`, never `set_year(2000)`). Years with
  only some months are kept, the model's too (`year_options` narrows the model's years only for a climatology). The report makes every annual
  mean from the monthly climatology (`tmean("month")` then `tmean()`, the vertical profiles too), so a year with months missing does not skew
  it; when a month of `matchup_dict.pkl`'s `months` never matched, `gridded_template.ipynb`'s `annual_note` names the months in each annual caption.
  The seasonal and regional sections need only more than one month (`_gridded_seasonal`, the template's `n_times < 2`; they go together, as the
  regional cells use `chunk_seasonal`'s `ds_ts`), and with fewer than 12 their captions say which months (`months_note`, `cor_note`).
- **User gridded data** (`obs_path`): a directory is searched recursively for `.nc` files by `parsers.gridded_files` (nctoolkit's `glob` on
  `dir/**/*.nc`; a path with a wildcard is expanded by `glob.glob`, never `nc.glob`, and the matchup gets that list); `recipe_checks._disk`, `own_data.check_entry`, `add_gridded_comparison` and `gridded.py` (`_obs_files`) all use it. The own data
  step's gridded model variable box uses `variableBox(keepSearch)` like Analyze's rows.
- **NEMO's thickness is found if it is left out** (the user's choice, 2026-12-29): `matchup()` asks `nemo.look` of one file of each file type it sampled
  (`raw_options`) and the folders above, prints "OceanVal thinks this is NEMO output: using e3t as the cell thickness", and goes on as if it had been given; for any other
  model it still stops. The recipes window is told the same by `create_recipes._look_for_nemo` (`context["nemo_note"]`, `["nemo_thickness"]`), which fills in `#s-thickness`.
  `thickness_in(path)` reads a thickness file: NEMO's can have other variables in it, and a mesh file's (`mesh_mask.nc`, `domain_cfg.nc`) is a copy made with nco of the
  thickness alone, at its first time, with its longitudes and latitudes, and **without the cells below the sea bed** (`tmask`, else `bottom_level`/`mbathy`), which would
  otherwise count as water. A level's number is its place, not the value the file has for it, which can be a depth (`nemo._level_numbers`). `is_z_up` takes NEMO's first level as the surface when the file does not say (no `positive`, or no vertical coordinate), unless its depths run the
  other way (`nemo.bottom_first`). `tests/test_nemo_thickness.py`.
- **ROMS's thickness is worked out if it is left out** (the user's choice, 2026-12-31; `oceanval/roms.py`), asked for wherever NEMO's is (`nemo.look(...) or
  roms.look(...)`). `roms.look` gives `roms.Found`: the path of the file, or what it lacks. `thickness_in` of a ROMS file is `roms.thickness_dataset`: ROMS's
  Hz from `s_w`, `Cs_w`, `hc`, `Vtransform` (variables or CROCO's header), `h` (in the file or a grid file beside it) and `zeta` at the first time, by CDO's `expr`.
  In that `expr` (`nemo.on_levels`): `clev` and `clevidx` both give a level's **value**; missing * 0 is 0, so land is kept missing by `T-T`; a number for each level times a 2D
  field gives one level only. The bottom is always first (`roms.bottom_first`), whatever the file says or leaves out. `tests/test_roms_levels.py`.
  The window shows a map of what the layers add up to (`depth_map.py`, [app-windows.md](app-windows.md)).
- **Found by matching 40 real ROMS files with themselves** (2026-12-31; `roms/roms_checks.pdf`). nctoolkit 1.4.0's own faults, each worked round and each so for any model:
  - `match_points(depths=)` drops (1.4.0 only; 1.4.1 on does not) a level with the very value of another unless the vertical axis has "depth" in its name (`_call_levels_depth` renames it, FVCOM's `lev` too), and
    uses the first time alone of several of a date (`_one_time_a_date` averages them first). Kept matchups that can have either are made again (`_was_matched_wrong`).
  - `match_points(depths=)` also gave (1.4.0 only) the top cell's value for any depth where the model has a 64-bit value but no depths, as for a velocity beside
    land: `_match_above_top_cell` leaves such observations out. A kept matchup is not made again for this alone (NEMO's `depthu`; its output is mostly of 32 bits).
  - `vertical_interp(thickness=)` puts the top cell at 0 m, not at its middle, so gridded matchups through depth use `gridded._to_depths`. That also puts the depths on
    ROMS's velocity points (`roms.on_points_of`, which Analyze uses too).
  - A dataset + a mask is CDO's `yearadd` when each year has one time, and stops (`gridded._only_where_both`).
  - CDO reads only the first five names of a `coordinates` attribute (`extent._CDO_NAMES`): xarray writes six for ROMS, and the latitude was lost.
  - Gridded observations on the model's own grid are matched cell for cell (`gridded._same_cells`), not interpolated or cropped.
- **Raw FVCOM output** (the user's design, 2026-11-13: nctoolkit 1.4.0's `open_fvcom`) is found from its files, never said:
  `fvcom.is_fvcom` (the mesh: `node`, `nele` and `nv`, from the header) in `parsers.generate_mapping`, which sets `session_info["fvcom"]`
  (reset to False at the start of each `matchup`). It is then opened by `fvcom.open_model(paths, names, thickness=)` - nctoolkit's
  `open_fvcom` with **only the variables needed** (open_fvcom converts every value it opens; the layer thickness, `fvcom.THICKNESS`, only when
  depths or a water column need it) - and is ordinary nctoolkit output on its own mesh: point matchups `match_points` straight onto the
  observations (nctoolkit regrids FVCOM to the points with weights on the mesh, bilinear in each triangle), gridded ones `regrid` onto the
  observations' grid, and through the water column `vertical_interp`/`vertical_mean(depth_range=)` with the thickness of the layers
  (`gridded.model_dataset(fvcom=)` keeps it: `selection` + `THICKNESS`, a formula by `aexpr` then `selname`; the variable renamed `model` is found by
  name). The **cell thickness for point depths** is that of the layers at the first time of the first file (`fvcom.thickness_dataset`,
  `matchall._fvcom_layered_file`), through `_thickness_and_depths` as NEMO's `e3t` is, so `ds_depths` and `_top_cell_depths` work as for any
  model (the latter by nearest neighbour for FVCOM, as nctoolkit takes FVCOM's depths at the points); `thickness=` is ignored, with a warning.
  The model's units and box (point recipes) come from the header (`fvcom_contents`, `fvcom_extent`). `matchup(fvcom=, fvcom_res=,
  fvcom_min_depth=, fvcom_max_depth=, fvcom_dz=)` are gone: `matchall._check_removed` (`**removed`) says so; `create_recipes` writes no
  `fvcom=True`, and the recipes window has no FVCOM boxes (an empty column keeps its layout). Forked `mm_match` workers call `open_fvcom`
  safely with `nc.options(parallel=True)` (set before forking; without it their temp files' names collide). Tests: `tests/test_fvcom.py`.
- **The maps of the point pages** (plotnine, `oceanval/plotnine_figures.py`: `chunk_point.pytemplate`'s three, `point_template.ipynb`,
  `summary.ipynb`) draw the land first (`geom_map`) and the points above it. The land is Natural Earth's, clipped to 1° beyond the points:
  1:10m when they are no more than 50 degrees apart either way (a lake, which a world map has too little detail for), else 1:50m, with
  Natural Earth's lakes taken out of it (they are water). Without Natural Earth (cartopy downloads it once) the bundled
  `TM_WORLD_BORDERS` is used (`pyplots.world_map`). `tests/test_plotnine_figures.py` draws each figure once.
- **The land of the gridded maps** (nctoolkit `pub_plot`/`panel_plot`) is Natural Earth's, which takes in the lakes and which
  nctoolkit draws over the data, so a model of Lake Erie came out all land. `oceanval/map_land.land_below()` puts the land
  beneath the data and draws Natural Earth's lakes over it as water (no lakes, if cartopy cannot download them). Every
  map call in the templates is followed by `land_below()` (imported in `chunk_start`; `tests/test_report_templates.py` checks),
  and every Analyze/Compare script that draws one writes it out (`map_land.LAND_CODE`) and calls it last (`analysis_plots._code`).
- **The land's colour is `map_land.LAND`** (`#b3b3b3`, the user's choice, 2026-12-28), on every map: the templates pass `land = LAND`
  (imported in `chunk_start`), `analysis_plots._call` adds it to every `pub_plot`/`panel_plot` of a script, and the plotnine, mesh,
  transect, region and Bokeh maps use it, as do the backgrounds of transect sections (the seabed). `--land` in `gui.css` is the same
  in light mode. nctoolkit draws no land unless asked, so a map without it is a fault. A mesh whose coordinates are only metres
  (raw FVCOM) cannot have any. `analysis_community.COLOURS` must stand apart from it. `tests/test_land_colour.py`.
- **The domain (global or `nwes`) is never asked** (the user's rule, 2026-11-06; the setup page's "What spatial coverage..." question and the form's
  `domain` key are gone). `create_recipes(domain=None)` calls `oceanval/domain_detect.detect`: `nwes` when more than 80% (`SHARE`) of the cells
  with values of one level of one time step of the model lie inside the `FullDomain` ("Full Domain") variable of `data/nwes_subdomains.nc`, else `global`
  (anything unreadable too; it never raises). As `domain_mask` does it, nctoolkit puts the shelf on the model's grid (`nn`, `domain_mask._no_extrapolation`
  so a global model is not stretched over) and multiplies; raw FVCOM is looked up node by node. An explicit `domain=` is still honoured.
  The file read is the first that holds the mapping's first model variable (`_file_with`; NEMO lists its daily `grid_T` before the tracers),
  else the first file and its biggest field (`extent.field_of`, which never takes the cells' areas, `cell_area`/`area`/`standard_name`
  `cell_area`, and of two fields as big takes the one with more dimensions: cut to one level and time step, SENEMO's `cell_area` was
  as big as its temperature, has a value on land too, and made a global ORCA025 run `nwes`, 2026-12-04). `domain_detect.is_global`
  (global-only datasets: dissolved iron) reads the same file: the cells with values reach 45°S and 45°N and span 300° of longitude
  (360 less the widest gap, so a coarse grid is not short of it). Tests'
  autouse `domain_global` fixture makes `detect` return `global` (mark a test `real_domain`, or patch `detect`, for another).
- **The ICES point recipes are the "European" datasets** (the user's rule, 2026-11-11): their catalogue region is `European` (tag `EUR`, tooltip
  "European and neighbouring seas"), not "Northwest European Shelf" (NSBC keeps that, tag `NWES`). The domain key stays `nwes`:
  `create_recipes.POINT_DOMAIN_REGIONS` maps it to `European` for the point catalogue (`default_selection`, the script's point sections), and the
  window's `context["regions"]` lists both so both kinds of chip are marked as the domain's. The `ices` recipe key, `source="ICES"` and the
  acknowledgements are unchanged.
- **The World Ocean Database bottle data** (`wod`, 2026-12-09, the user's choice: bottle files only, the eight BGC variables
  `wod.VARIABLES`, temperature and salinity left to EN4/ICES): a global point source (`matchall.POINT_SOURCES["wod"]`,
  `parsers.WOD_VARIABLES`, `find_recipe`'s `wod_variable`, recipe dict `kind="wod"`), read for the model's box a year at a time
  by byte ranges (see the data store notes). Units are the files' own (`wod.UNITS`): nutrients and oxygen µmol/kg (WOD's per-litre
  values divided by 1.025), chlorophyll µg/l, alkalinity µmol/l, DIC mmol/l, pH none ("pH units"). QC keeps flag 0 of the value,
  its depth and the cast's profile flag (where the variable has one; tCO2 has none). It is opt-in (`OPT_IN_POINT_RECIPES`): it
  overlaps GLODAPv3 and, in Europe, ICES (82% of WOD's 1990 NW shelf nitrate stations were ICES's), and has few bottle data after 2017.
  **A year that cannot be read never stops the run** (2026-12-11, the user's design): `wod.download_point_data(..., ask=)`
  (matchall passes `matchup()`'s `ask` for a WOD comparison) reads again only the missing years while the user answers y to
  `_question` (through `prompts.ask`, `details={"kind": "wod_years", "labels": ...}`: the window's buttons say "Try again" /
  "Continue without …"); with no one to ask it goes on with a loud warning. A year gone without goes in `wod._gone_without`
  (cleared by `clear_kept`, so per run): later matchups still ask NCEI for it, but not the user. The frame's
  `attrs["missing_years"]` goes into `matchup_dict.pkl` (`_save_point_matchup(missing_years=)`), the report page says so
  (`wod.report_text`, in `point_template.ipynb`), and `matchall._wod_missing_years` makes the matchup again in the next run.
- `oceanval/create_recipes.py` scans model output directories, maps model variables to
  observational variables via netCDF `long_name` matching, and writes out a matchup script with
  live/commented recipe blocks for built-in datasets (WOA23, NSBC, OCCCI, GLODAP, Hansell, ...).
  The variables the recipes window lists ("What is the simulation variable name?", and the own data steps' pickers:
  `_variable_long_names` → `_long_names_in`) are read by `viewer_catalogue.file_variables` (2026-12-24), the reader
  Analyze uses too: those the viewer lists, so no bounds, `crs` or coordinates (WOA23 gave 18 names; it now gives its nine).
  **`doc` and `poc` ignore the rates named after them**: `_candidate_long_names` drops long_names with a process word (loss,
  uptake, production, release, remineralisation, scavenging, grazing, depth, integrated, ...), and `variable_identify.fitting`
  drops those with flux or per-area units. `poc` finds ERSEM's carbon by `pom`/`particulate organic carbon` and refuses a
  `POC` that is the object of a process ("loss to POC", "uptake of POC"; "concentration of POC" is fine), so
  `R4_c+R6_c+R8_c` is found and `Z4_fZIRPc` ("mesozooplankton loss to POC") is not. Both sum several matches unless
  exactly one is a "total". Tested on the COMFORT `ptrc` files' long_names in `tests/test_create_recipes.py`.
  **The plankton groups** (`mesozooplankton`, `microzooplankton`, `diatoms`, `picophytoplankton`, `bacteria`,
  `create_recipes._PLANKTON_TERMS`) are the group's carbon: no chlorophyll, process word or "of/to/from" (ERSEM's
  "mesozooplankton predation of bacteria carbon" is a rate), so `P1_c`, `P3_c`, `B1_c`, `Z5_c`, `Z4_c`.
  **ERSEM, BFM and NEMO-PISCES are identified by long_names alone** (2026-12-11, the user's rule: nothing model-specific
  in the rules; `variable_identify.MODEL_NAMES` stays a last resort). `tests/test_identify_models.py` holds what each writes,
  taken from the models (`tests/identify_contents/`: real ERSEM AMM7 headers with what OceanVal found in them before,
  `ersem_expected.json`, which must not change; BFM's layouts of three configurations; NEMO 4.2.0/4.2.2/5's
  `field_def_nemo-pisces.xml` ptrc_T and diad_T for PISCES and PISCES-QUOTA; raw ogstm), each file mapped and then voted on,
  and asserts `found_by is None` (long_names, not the table). What made them work, all wording and units:
  - **Units say what is measured** (`variable_identify.constituent`: "mg C/m3" carbon, "mg Chl/m3" chlorophyll, "mmol eq/m3"
    equivalents, ...). BFM gives every part of a group its member's name (P1c, P1n, P1p, P1l are all "Diatoms"; O3c and
    O3h, the alkalinity, are both "Dissolved Inorganic Carbon"), so a long_name several variables share is searched as
    long_name + constituent (`qualified_long_names`; `contents_mapping` keeps the written one as `written_long_name`).
    ERSEM's long_names are never shared, so are untouched. `units_fit` refuses units naming another constituent
    (`MEASURED`: dic/doc/poc/mesozooplankton carbon, nitrate nitrogen, ...), units of an amount with no "per" (`is_amount`,
    BFM's "Total Mass in Pelagic", g Si) and, now for **every** variable (`fitting` was a list of some), flux or per-area
    units (PISCES's diad_T "Export of Silicate", mol/m2/s).
  - **Quotas and ratios are never the quantity** (`_RATIO`: "Quotum PIC/POC in Phytoplankton" was BFM's poc).
  - **Several matches** (`_one_or_all`): one written long_name in one constituent is one quantity in different units
    (BFM's DIC, umol/kg, and O3c, mg C/m3): the first by name. Several mesozooplankton groups' carbon (BFM's Z3c, Z4c) are
    summed. Chlorophyll drops a bare total beside the types' ("Chlorophyll-a", BFM's Chla, `_bare_chlorophyll`), as it
    drops "total" ones.
  - Wordings: PISCES's "Dissolved inorganic Concentration" (dic), "Dissolved organic Concentration" (doc), "Small/Big
    organic carbon Concentration" (poc), "chlorophyl"/"Chl" (chlorophyll), "PH" (pH as a word in any case), "DIC flux" on a
    2-D field (co2flux); silicate leaves out what plankton or particles hold ("Diatoms Silicate", "Sinking biogenic
    Silicate"); iron leaves out an oxidation state ("Iron III"), ligands, plankton's iron ("Nano iron") and no longer
    "ratio", which matched inside every "concentration"; dic leaves out the carbonate system's other quantities (FABM-BFM's
    "dissolved inorganic carbon alkalinity [umol/kg]") and prefers a single "total"; pco2 prefers the partial pressure to
    the fugacity; alkalinity, if no long_name names it, is a variable in equivalents (BFM's O3h).
  - **The vote** (`voted_mapping`) breaks a tie by the water column, then by the stream holding more recipe variables
    (PISCES's ptrc_T over its diad_T, whose "Bioavailable iron" would otherwise win alphabetically), then by name.
  - **Raw ogstm** (OGS's BFM, `ave.<date>.<var>.nc`): its long_name is the variable's own name, with no units and **no
    time variable** (dates only in `DateStart`/`Date__End` and the file name; CDO reads every time as 0000-00-00). Only
    `MODEL_NAMES["BFM"]` identifies it (the user's choice), and as each file holds one variable a sum is never found
    (chlorophyll is BFM's `Chla` or OGS's aggregate `P_l`; no doc or mesozooplankton). **Matchups cannot read it yet**:
    giving each file its date needs a decision (see the conversation of 2026-12-11), so it is not on the user-facing pages.
  - Known: PISCES chlorophyll is in mg/m3 but NEMO 4.2.0 and 5 label it `gChl/m3`, so the units step suggests ×0.001.
- `oceanval/pyplots.py` holds the plotting functions (maps, scatter, Taylor diagrams, seasonal
  grids, etc.) used inside the generated notebooks.
- **Earlier matchups**: `matchup()` never removes matchups from `out_dir`. It records the ones each run made or kept
  in `oceanval_matchups/last_matchup.json` (`selection.save_last_run`, from `matchall._Told.made`; removed by
  `forget_last_run` once the matchups are confirmed, so a run that does not finish leaves none). `validate(previous=)`
  is True (all), False (`selection.last_run` only) or a list of earlier ones as `variables` takes them;
  `matchup(overwrite=)` also takes such a list (`selection.picks`). **A matchup's key is `variable/source` for a gridded one and `variable/source/layer` for a point one** (`selection.key`; layer `surface`/`all`/`bottom`, `selection.LAYERS`), as one point variable and source can be on disk at both layers from different runs: the Validate ticks and the output step's grid have a row for each layer, and `variables`/`previous`/`overwrite` entries of `variable/source` still pick every layer, `variable/source/layer` one (`selection.wanted`/`picks`/`_matches` take the matchup's `layer`; a gridded matchup never matches a 3-part entry). A new place that picks matchups must pass the layer. **In the window, where the matchups are saved is asked
  once the matchups are confirmed**: the run starts after the units step from a draft of the script in a folder of the
  app's own (`App._draft_script`; `out_dir` = that folder, `cores=1`), and `matchup` writes nothing in `out_dir` before
  the answer to "Are you happy with these matchups?" (the `oceanval_matchups` folder and `model_bathymetry.nc` are made
  after it). Yes is held while view `output` (after `point_time_res`, if asked; `/api/output` → `output_continue`,
  `check_output`; boxes `output_form`: `out_dir`, `unused`, `existing_confirmed`, `out`, and for Match up only `cores`,
  the missing values and the spatial subset) and then, to validate too, `report_options` ("One last thing...", which
  asks the **cores**, `check_cores`, then the **missing values**, `#v-group-missing`, and its subset boxes are then
  matchup's, not validate's: `_checked_report` pops `lon_lim`/`lat_lim` from the report) are answered: the recipes
  window asks none of these in the app (`#settings-more` hidden). `app.check_matchup_boxes` checks the subset and
  missing values (`recipes_gui.check_limits`/`check_missing`); **the value is
  suggested** (2026-12-30), as in Analyze: as the matchups are asked about, `App._new_missing_look` runs `missing_probe.probe` in a
  thread on the first variable matched up (`missing_look_at`; not sea ice, whose 0 is open water), `state.missing_look` is
  `{looking, value}` for the question held (dropped with the pattern checks by `_drop_model_check`, so a guess for matchups since
  left is not used), and `suggestMissing` puts it in the `f-`/`v-missing_*` boxes in amber (`is-found`), until the user types in or
  clears one (`missing_set` in both forms, kept on Back; `App.setup` empties them for another simulation). Nothing waits on the
  search. With none found (one time step in all is not enough to tell), a NEMO-ERSEM simulation (`state.nemo_ersem`) gets
  0–0 in the ordinary style, with no colour or note. `App._yes` sends `out_dir`, `overwrite`, `cores`, `lon_lim`/`lat_lim` and
  `as_missing` (`_run_output`) with yes, which `matchup` applies (`_full_out_dir`, `_checked_overwrite`,
  `_checked_cores`, `_checked_limits`, `_checked_missing`; the thickness, read before the question, is worked out again
  by `_thickness_and_depths` from `thickness_selected` when `as_missing` changes). The script is written
  under its chosen name from the output step on (`_keep_in_script(out=)`, `create_recipes`' `write(out=)`). Back:
  `report_options` → `output` → `point_time_res`/the matchups question → (Back from the run) the units step.
  **The script's name starts as the first free one in the directory worked in**: `matchup.py`, else `matchup1.py`,
  `matchup2.py`... (`app.free_name(cwd, stem)`, used by `default_output_form(cwd)`, `analysis_forms.default_setup_form` for
  `analysis.py`, `sim_compare_forms.default_output_form` for `simulation_comparison.py`; made with the form, so Restart sees a script
  an earlier run wrote). "This file already exists, and will be replaced" is shown only for a name the user typed (form `out_typed`,
  set by the box's input event, kept for Back, in `analyze`'s `analyzeOutput.typed`). The old "There are matchups here already"
  line under the directory box is gone, as the grid says it (the folder browser's still says `has_matchups`).
  The output step's grid, "What do you want to do with existing matchups?", has a row per "variable/source" (point: "variable/source/layer")
  (`app.matchups_asked_about`, each with `made`: whether this run matches it up, from the question's
  `details["matchups"]`, kept in `output_made`; the probe marks the rows while the view is `output`): per row one of
  two, Use and Replace if the run makes it, or Ignore if not (left out of the report); **a row the run makes starts on
  Replace and any other on Use** (the user's rule, 2026-10-30; until the user picks something, form `existing_chosen` is False and
  `unused` is not looked at, in `check_output` and the page's `existingChoice`; `chooseExisting` makes `unused` the user's own
  and sets it); a row the run does not make is listed only with a report to follow. Radios with the tick look; a column only for an option some
  row has; a lone radio at the top of each column chooses it for every row that has it. **Only a used matchup is kept
  as it is** (form `unused`; `check_output` gives overwrite = those replaced, of those made, previous = those used,
  all → True, none → False). A confirmation tick under the grid (`existing_confirmed`) is required, as users may not
  notice what every row starts on; it is reset when the list shown changes.
  `previous` is never passed to the interim report
  (`live.NOT_INTERIM`), and `_checked_report` adds the earlier keys to `variables` when some of the run's are unticked.
  Analyze's own rule is about an analysis in the output directory (`oceanval_analysis`, which `analyze()` replaces whole): the options step's
  last page (`#ao-replace_analysis`, shown when the probe's `out_dir_has_analysis`) and `analysis_forms.check_output` (`replace_analysis`, checked by
  `analyze_run`) require a tick to replace it **and** a named directory (an empty `out_dir` box means the cwd and is refused,
  `NAME_THE_DIRECTORY`); the tick is reset when `out_dir` is edited. Compare simulations has the same rule for `oceanval_simulation_comparison`
  (which `compare_simulations()` replaces whole), with the same box and key (`replace_analysis`, its label switched; probe
  `out_dir_has_comparison`): `sim_compare_forms.check_output` is `analysis_forms.check_output(folder=sim_compare.FOLDER)` with its own
  `NAME_THE_DIRECTORY`.
  **Where the output is saved (`out_dir`, the script's `out`) is asked last, for Analyze and Compare**, as page 3 of the options step, not by
  the setup page or the simulations step: `check_setup`/`check_sims` leave it out, and `analyze_run(form=)` takes it and checks it
  (`analysis_forms.check_output`, `sim_compare_forms.check_output`; the boxes are kept in `analyze_setup_form` / `sc_output_form` and shown in
  `state["analyze"]["output"]`). Validate and Matchup ask it once the matchups are confirmed (above).

- **The recipes window is two pages** (`create_recipes_gui.html`, client-side, `showPage`; `page` is sent and kept for Back by
  `app.recipes_choices`/`recipes_restore`, the first page in a window made afresh): **Gridded data selection** (`#page-gridded`, the
  rows with gridded datasets, recipes or own) and **Point data selection** (`#page-point`, the rows with point ones, and a
  last column "Gridded data selected", `chosenCell`). NEMO, ROMS and FVCOM output has a page before them (`#page-model`: see "The map of the
  total depth" in [app-windows.md](app-windows.md)). A row on both has a simulation variable box on each (`row.dom.views`).
  No meta strip (the simulation path is not shown). A row with a dataset ticked on the page (or the user's own data) is tinted `--teal-50` with a teal left edge (`tr.is-selected`, set in `update(row)`). **The Environmental variable column (both pages) and the Info panel's
  Built-in datasets tables show `user_recipes.DISPLAY_NAMES`** ("Nitrate concentration in sea water", row `display`,
  `user_recipes.display_name`; user recipes keep their title); everything else, the report included, keeps `title`/`VARIABLE_LABELS`. The standalone `create_recipes()` window keeps its other settings
  (subset, missing values, output, file filters, cores, report options) in `#settings-more` under page 2's table.
  **Every ticked dataset needs its From/To** (`optionErrors`, `is-required` red; `outsideOutput` compares any years with the output's: partly outside is an amber warning on the dataset and in the years groups, none in the output is an error that blocks Continue); OceanVal fills the boxes not typed in
  (`dataset.typed`, `fill`/`filledValue`, red and bold `is-oceanval`): point datasets from **What years do you want to
  validate?** (`point_start`/`point_end`, required when a point dataset is ticked) and **Match point observations by**
  (no "Global setting" option; written only when typed, `sentOptions`), climatologies from **What simulation years do you
  want to use for climatologies?** (`clim_start`/`clim_end` → `settings["clim_years"]`), else the years create_recipes was
  given (standalone; the app fills none). Matchup's `start`/`end` are worked out by the page
  (`matchupYears`: the span of the ticked datasets' years). WOA23 temperature/salinity (`decadal`) need years inside one
  `_WOA23_PERIODS` decade: filled years that fit none are an error on the dataset (the `#woa-dialog` is gone; the server
  still takes `woa23_start`/`woa23_end` → `settings["woa_years"]`). Each built-in gridded source has an **i**
  (`coverageInfo`, from `create_recipes._COVERAGE` → the catalogue's `coverage`: years covered, a note and a link). Ticking Vertical (`buildOptions`' change handler) with `#s-thickness` blank calls `askThickness`: a `.picker` pop-out with its own `#thickness-ask-input` (`variableBox` over `thicknessChoices()`, z_level first, one pick). Save sets the top box and fires its `input`, so the `FIELDS` listener stores it as usual; Cancel, Escape or a click outside leave Vertical ticked and the box empty. `thicknessProblem` is the check Save and `settingErrors` share.


### The model's times (read as the viewer reads them)

- **Every model time is read by `viewer_times.file_times`/`cf_times`** (2026-12-24, the user's choice), not xarray or cftime,
  which refuse forms CF allows: WOA23 used as model output dates its months in `months since 1965-01-01` (standard calendar),
  which xarray cannot decode. `matchall._read_times` (used by `index_times`, `_file_times`/`get_time_res` and so Analyze's
  `stream_time_res`) turns the viewer's ISO dates into year/month/day (`_viewer_times`, along the dimension `index_times` found);
  nctoolkit is the last resort, for a file with no dates or a missing time (matchup picks steps by their place in the file,
  `time_index = cumcount`, and the viewer leaves such a step out). `_TIMES_WORKER` loads `viewer_times.py` by path, so its
  workers import no xarray; a worker only reads, and its file is turned into dates in the parent.
- **`index_times` shares the viewer's cache, `~/.oceanvaltimes`** (`OCEANVALTIMES`): a file the viewer has shown, or matchup has
  read before, unchanged since (size, mtime, `READER`), is not read again, and what is read is saved. It is keyed by absolute path.
- **The other readers on the way**: `_vertical_coordinates`/`_header_levels` (so `is_z_up`) open with `decode_times=False` and
  give metpy no time units (pint cannot parse `months since …`: a coordinate with ` since ` in its units is marked `axis="T"`
  instead); `time_stamps._read` decodes by `viewer_times.decode` into `cftime.datetime`s (cftime only where that gives nothing);
  `output_years._years` by `cf_times.decode` (`RULE` 3, so years kept by the old rule are read again).
- **Tests**: `tests/test_model_times.py` (every form, workers, the cache, WOA23 as a simulation matched up without CDO).

### Files still being written (`unfinished.py`)

- **The file a running simulation is still writing is left out** (the user's request and decisions, 2026-12-11), so a run
  can be validated, analysed or compared while it is going: `matchup`/`analyze`/`compare_simulations(skip_unfinished=True)`,
  the default, and the window always. It is the one exception to "files are never left out unasked" (app-windows.md).
- **Only the last file of each stream is looked at** (`unfinished.split`: grouped by `create_recipes._file_pattern`, the
  greatest path of each group), as a run writes one file of a stream at a time, in date order. That is one `stat` and one
  64-byte read a stream (12 ms for COMFORT's 4,093 files in 18 streams, warm; ~1.5 s on cold NFS), and a run copied in a
  moment ago loses only its last file of each stream, not all of them. `unfinished.is_unfinished`: left out when it cannot
  be stat'ed, changed less than `quiet()` (an hour, `QUIET`) ago, or `_closed` is False. `_closed` reads the HDF5
  superblock (v0/1: size of offsets at byte 13, base and end-of-file addresses from byte 24, 28 for v1; v2/3: byte 9, from
  byte 12, and flag bit 0 at byte 11 is open for writing): closed is `base + end == size`, as HDF5 sets the file's length to
  that address when it closes it (all 171 closed NEMO files checked matched; a file netCDF4 has open does not, even straight
  after `sync()`, with HDF5 2.2), and one that stops inside its superblock is False. Anything else is `None`, the hour
  alone: classic netCDF, and an empty or broken file, which an hour old is broken rather than being written and is left
  for the `cdo sinfo` check to report (the bank's and layout tests use such files).
- **The visualizer checks nothing when 10 files or fewer are found** (`unfinished.FEW`, the user's choice, 2026-12-29: a file
  just downloaded was not shown): neither the hour nor the header, so every file is listed. The count is before the file
  filters. `split(few=)` and `simulation_paths(few=)` are 0 everywhere else; `viewer_catalogue.viewer_paths` gives `FEW`, and so
  does the window's `_simulation_listing` while the action is `VIEWER` (`_listing_key`, so its listing is not reused by Validate).
- **Decided once, at the start**: `simulation_paths(skip_unfinished=True)` (its glob is `simulation_listing`) leaves them out
  of everything that lists through it. `matchup` lists the folder in six places, so `matchall._freeze_files` lists it once
  after the file filters are checked and `unfinished.freeze` keeps the files that are not left out (`session_info["usable"]`,
  keyed by `sim_dir`, so a set left by a failed run filters no other folder); `_usable`/`unfinished.usable` is applied right
  after every glob of model files (`get_time_res`, `_files_found`, `extract_variable_mapping`'s directory, which another is
  tried for when it holds a file left out, the first-file loop, `match_point_layer`, `gridded_matchup`). A file the model
  writes during the run is not read either (it would have no times in `times_dict`). Analyze/Compare list once in
  `analysis.locate_rows` and each row keeps its files. The window's `_simulation_listing` keeps what it left out
  (`left_out`) with the listing; `probe` names those the filters would use (`unfinished`), shown in amber under the count
  (`unfinishedLine`, `.group__line.is-unfinished`, Validate/Analyze/View setup and each Compare row).
- **Tests**: `tests/conftest.py` sets `OCEANVAL_UNFINISHED_SECONDS=0` (`unfinished.QUIET_ENV`), as fixtures write
  simulations just before reading them; the header check stays on. `tests/test_unfinished.py` sets the hour back.

### Stratification (`strat_match.py`, `stratification.py`, `en4.py`)

A point variable of its own (recipes `{"stratification": "ices"|"en4"}`), always through the water column and by year, month and
day. `strat_match.add_reused` (called in `matchup` after the comparisons are listed) adds the temperature and salinity
all-depths comparisons of its source if they were not asked for; one asked for and matched the same way (vertical, by day, same
years and model variable) is given by stratification and skipped (`reused_made`), and one matched otherwise is matched on its
own. `strat_match.first` puts stratification first. In `point_match`: `_strat_cells` gives each cast's top cell centre, bottom
cell centre and water depth (wet cells: temperature and salinity given **and not exactly 0**, as COMFORT's AMM7 writes its dummy
51st level as 0 with a thickness; the least depth of the column, the greatest depth of a wet cell and the sum of the wet cells'
thickness; on z-levels the shallowest level, the deepest wet level and `_z_water_depth`). **They come from the casts' own columns**
(`_column_cells`, 2026-12-10): `grid_cells.first_columns` cuts the first time step of the model (after `as_missing`, inverted with
it), of `ds_depths` and of the thickness at the cells `remapnn` gives the places (so the same cells the values are matched at), and
numpy works them out. Over the whole grid (`_wet_cells`' `expr`, then `vertical_max`/`vertical_sum` and `remapnn` of the fields)
CDO held 9 GB for eORCA025's T and S, as `expr` keeps every input, intermediate and output as a whole 3D double field. Where the
columns cannot be cut (`grid_cells.Unsupported`, and always for FVCOM) it prints why and uses `_top_cell_depths(nearest=True)` and
`_bottom_cell_depths` (`_wet_cells`, `_bottom_fields`, `_bottom_at`), which stay for that and for `_match_above_top_cell`. Then
`with_cell_rows` adds a row at each cast's top and bottom cell centres (role column) and clips cast depths inside them.
`mm_match(salinity_variable=)` reads both in one `cdo_operator_many` and matches **by nearest neighbour**: bilinear needs all four
corners, which lost deep samples and the bottom cell wherever the sea bed shelves. **It matches by the index of the cells, not by
`match_points`** (`grid_cells.py`, 2026-12-10): `match_points`' CDO `remapnn` works its weights out again for each level whose land
mask differs and keeps every set (7 GB and over 30 s a day for eORCA025's 75 levels), and before it the time steps were written
out whole (32 GB for a month of T and S). remapnn gives a point the value of the nearest cell whatever its mask, missing where
that cell is, and never treats a point as outside a regional grid; so `grid_cells.Grid` lists the cells' coordinates in CDO's
order (`setgridtype,unstructured` of the variable's first level and time), each place's cell is **asked of `remapnn` itself**,
of a field of the cells' numbers (one level, one mask: under a second), because EN4's positions are often exactly between
two cells (160.875 W between quarter-degree columns) and a k-d tree broke such ties otherwise than CDO, whose choice also gives
the cast's top and bottom cells; a mask made by CDO's `input` on that grid (a thousand values a line: `input` stops reading a line of millions) goes to
`reducegrid` in the same command as `surface.choose`'s select, and `Cut.match` interpolates each column to the observed depths
as nctoolkit's `interp` did (`grid_cells.interpolate`: float64, `interp1d`'s order of operations, missing outside the levels:
`max_extrap=0`), at each date's first time step. eORCA025's month of T and S: 2.6 GB and about 6 s a day. Anything it cannot do
(`grid_cells.Unsupported`: coordinates not found, a mask that does not keep the cells asked for, depths on another grid) is
found before the file is read, and `mm_match` then uses `match_points`, printing why; FVCOM and the surface never take it.
`tests/test_grid_cells.py` checks the cell chosen against CDO's remapnn (regular and curvilinear, places outside the grid and
exactly between cells), the
interpolation against nctoolkit's, `first_columns` on files with and without times, and EN4 stratification matchups (casts,
profiles, measures and the water depths the thinning asked for, at the casts, on land, outside the grid and between cells)
against those of `match_points` and the whole grid's fields (`Cut` and `first_columns` refused) on s-levels, z-levels, upside
down and GETM-like. `_stratification_matchup` writes the measures
csv, `_profiles.csv.gz` and `_casts.csv.gz` (not `.csv`, which the report would take for matchups) and the reused temperature and
salinity matchups (`_save_point_matchup`). Tests: `test_strat_match.py` on the made-up model of `tests/strat_model.py`.

### Thinning EN4's profiles (`thinning.py`, `en4.py`)

EN4's profiles are thinned **as each monthly file is read** (the user's design, 2026-12-10), so a year is never held as rows:
all of 2010 is 357,549 profiles of 29.9 million levels (1.9 GB as a table), and the defaults leave 64,966 profiles of 3.4 million
levels for a global ORCA025 model. `add_point_comparison(thinning=)`, EN4 recipes only (kept in the comparison dict; None/True
the defaults, False none; `thinning.check`): `cell` (1°), `max_profiles` in each cell **in each month of each year** (5),
`coverage` (0.8: the deepest sample at least this share of **min(the model's water depth there, 2000 m)**, with 3 samples and
one within 10 m of the surface; 0 asks nothing) and `levels` (True: the sample nearest each World Ocean Atlas standard depth,
as measured, with the shallowest and deepest always kept). The cap is per month so that a month's file can be thinned on its
own. `thinning.choose` puts a cell's profiles in one order, with nothing random: **those whose temperature and salinity both
cover the column first**, then spread over the days (each day's best before any day's second, so a mooring cannot fill a
cell), then the greater share, more samples, earlier time, position. As those with salinity come first, what a matchup that
needs salinity is given is the general choice less the profiles without it (`WITH_SALINITY`, `salinity_needed`): temperature,
salinity and stratification share one read. For stratification, `salinity_needed` is true when the mixed layer depth
definition needs salinity and the model's salinity is given (the user's rule: profiles without salinity are left out only
then). A surface matchup (`layer == "surface"`) asks only for a sample in the top 5 m and is given only those levels.
The model's water depth comes from `matchall._water_depth_lookup`: the water columns nearest the places (`_column_cells`, as
stratification's own bottom cells are), **once a year for every place of the year** (`en4.read_zip` reads the months' positions
first, `_month_places`: each lookup finds the cells on the model's grid, so one a month was most of the read); where the
columns cannot be cut out, `_bottom_fields` made once and `_bottom_at` looked up by nearest neighbour. It rests on `thickness`, and a test on the
`upside_down`/`getm_like` fixtures checks it is the same whichever way up. `matchup` tells EN4 every use of the run first
(`en4.expect`), so a year's zip is read once for all of them (its zip is kept only while a use that needs the water depth is
still to come), and what is kept of a year is pickled in the temp folder, not held in `_kept`. The thinning is written in
`matchup_dict.pkl` (`thinning`); a matchup that says another is made again (`_thinning_kept`; one that does not say is kept),
and `mm_match`'s cache key carries it (`cache_tag`). `strat_match._same` compares it, and `add_reused` gives stratification's to
the temperature and salinity comparisons it adds, so with a density mixed layer depth those hold only the profiles with salinity.
**`en4._rows_of` reads a variable whole and picks the rows in numpy**: `variable[index, :]` with a list of rows took minutes a
month for the whole ocean (netCDF reads each run of rows on its own, unpacking a chunk each time), against under a second.
**`point_match` gives each worker only its own file's rows** (`_rows_of_file`), for every point source: all of them were sent
to every worker before. In the window, the line under EN4's years says what is kept and Change opens `#thinning-dialog`
(`askThinning`; `dataset.thinning`, sent with the dataset's options, checked by `recipes_gui.check_thinning`, written only where
it is not the default, kept for Back by `app._dataset_options`). The report's point and stratification pages say how the profiles
were thinned under their titles (`thinning.report_text`, from `matchup_dict.pkl`'s `thinning` and `salinity_needed`, the latter
set by `_stratification_matchup` for its own matchup and those it gives when profiles without salinity were left out).

- **Why a matchup was not made** (2026-12-30): every way out of `point_match` without a matchup adds to `reasons`, and `_Told.not_made(...,
  reason, error)` puts "No matchup was made for X (source): why" in `end_messages` (`end_message`, which also tells the window at once: news of
  kind `message`; `matchups_finished` carries them all). A worker's error comes back from `mm_match` as a `_NotMatched` (text: not every exception
  survives pickling), and a matchup that raises is recorded and the others go on. `matchup` raises at the very end, only if an error stopped at
  least one and nothing was made; finding no observations is not an error. The app shows them under the grid (`#run-messages`,
  `renderRunMessages`) and in the cross's tooltip. A csv there from before is told by its modification time: it is not "made", and is said to be the old one.

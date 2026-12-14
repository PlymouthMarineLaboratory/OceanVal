# Simulation monitor

The landing page's fifth tile, and `oceanval.monitor()`: it follows a simulation **while it runs**, to show that it is not
running away. For each variable chosen (every preset the simulation holds, to start with) it keeps, per time step, the
**mean of the surface, every cell counting the same** (no cell areas: the user wanted a quick number, 2026-12-11) and the
**minimum and maximum over every level and cell**; checks them; builds a report with a summary of what looks to be running
away; and keeps going, reading each output file once the simulation has finished writing it.

| Module | What it holds |
|---|---|
| `oceanval/monitor_read.py` | reading one file: the numbers of each time step of each variable |
| `oceanval/sim_monitor.py` | `monitor()`: finding the files, the cache, the workers, the loop (`_Monitor`) |
| `oceanval/monitor_checks.py` | whether a series looks to be running away (pure pandas, reads no model output) |
| `oceanval/monitor_bounds.py` | the credible bounds: literature values, their sources, the model variables recognised, unit conversion |
| `oceanval/monitor_plots.py`, `monitor_report.py`, `data/monitor_summary.ipynb`, `data/monitor_bounds.ipynb`, `data/monitor_template.ipynb` | the report |
| `oceanval/monitor_forms.py`, `monitor_app.py` (`MonitorSteps`) | the window's steps |

The module is `sim_monitor.py`, not `monitor.py`: `oceanval.monitor` is the function, which would hide a module of that name.

## Reading (`monitor_read.py`): the one exception to "model output is nctoolkit's"

`CLAUDE.md` rule 4 and the netCDF rule leave model output to nctoolkit and CDO. **The monitor reads values itself, with h5py
(netCDF4 for a classic netCDF file), one time step of one variable at a time** (the user's choice, 2026-12-11, on timings of
h5py, netCDF4, xarray, CDO, NCO and nctoolkit, cold, on AMM7 and SE-NEMO). XIOS writes each time step of a variable as one
compressed chunk holding every level, so the surface cannot be had without decompressing the step, and one read gives the
surface mean and the extremes together where CDO needs a pass for each. Decompression is one thread per process, so the
speed comes from processes: one task per file, shared over `cores` forked workers (`imap_unordered`).

The rule's point is kept, and must be:

- **A worker holds one time step of one variable as the file stores it** (of each part, for a sum or a formula), and what
  is worked out from it is made a slab at a time (`SLAB_CELLS` cells, `_slabs`, `_tally`). Never read a whole variable, and
  never make a 64-bit copy of a whole step. Measured: 1.5 to 2 time steps per worker for one variable (HDF5 keeps its own
  decompressed copy), 164 MB for a worker on an AMM7 daily file with 16 variables. Before the slabs, and before
  `model_expr.evaluate` let go of its arrays (its inner function refers to itself, so they waited for the garbage
  collector), a worker on a sum reached 14 GB.
- `sim_monitor.memory_for`/`workers_for` start fewer workers than `cores` when the machine's free memory would not hold them.
- **The report is run in one kernel** (`monitor_report._execute`, nbclient with a kernel kept for every page, `%reset`
  between them), not a kernel per page as nbconvert starts: four at once took 1.6 GB every time the report was brought up
  to date, one takes 0.56 GB and is quicker (12 s against 19 s for five pages). Each page's kernel client is stopped
  after it runs: nbclient leaves open a client it made for a kernel it was given (some ten open files and a thread a
  page, every build), which ran a monitor out of open files ("Too many open files", 2026-12-11).
- Sums and formulas go through `model_expr.tree`/`evaluate` (rule 1).
- The surface (rule 10): `surface_plan` decides once per set of files, from `surface.first_level_is_surface` and
  `matchall.is_z_up`: the first level where it is the surface, else the top value of each column from the surface end. The
  minimum and maximum do not care about the order. `tests/test_monitor_read.py` checks GETM-like and upside-down files
  give the right-way-up answer.
- **Values of `HUGE` (1e19) or more in size are not values**: a missing value the file does not declare, or a number that
  has blown up. They are left out of the numbers and counted with the values that are not finite (eORCA1's first monthly
  file has 1e34 in 2,918 cells of `zos`, whose `_FillValue` is 1e20).

**Raw FVCOM output** (2026-12-14) is read the same way, on its mesh, with no nctoolkit (`open_fvcom` would convert every
value): h5py reads a time step of a variable on its nodes or elements as it reads NEMO's (aqua_v16: one chunk of 24
layers × 39,318 nodes a step, 0.06 to 0.75 s cold on NFS), and every node or element counts the same in the mean, as cells
do. What is FVCOM's own:

- The surface: FVCOM's `siglay`/`siglev` coordinate is 2-D (`siglay(siglay, node)`, positive up, about −0.02 at the
  surface to −0.98), so `_surface_end` compares the means of its first and last levels. Raw FVCOM output with no sigma
  coordinate (`_is_raw_fvcom`: on `node`/`nele`, with `nv`) has its first layer at the surface, as FVCOM writes it.
  `tests/test_monitor_read.py::TestRawFVCOMOutput` checks it upside down too.
- The times: FVCOM's `time` is 32-bit (a few minutes out for hourly output), so `_fvcom_days` reads `Itime` + `Itime2`.
- **Drying nodes** (the user's choice, 2026-12-14): FVCOM-ERSEM writes its fill (−2e20) at a dry node, and a mean over
  a time a node was partly dry has the fill averaged into it (aqua_v16: 15 nodes of 3 m on the Brittany coast, means of
  −7e17 to −1.3e19 in `O3_fair`, `O2_AOU`, `O2_eO2mO2`, which made three variables "running away"). In raw FVCOM output a
  value of the sign of a declared fill of `HUGE` or more and at least `FILL_SHARE` (1e-9) of its size is left out as
  missing (`_valid(..., averaged=True)`): not a cell with a value, not counted as not finite. A fill of a size a value
  can have (−999) is not shared, and output that is not raw FVCOM is not touched.
  `tests/test_monitor_read.py::TestFVCOMDryingNodes`.
- A sum or formula must have its parts on the same part of the mesh and the same levels (`sim_monitor.same_place_on_mesh`,
  at `locate`).
- The rows the window starts with (`analysis_forms.presets`) include FVCOM's sea surface height (`zeta`, nodes) and
  currents (`u`, `v`, elements), found by FVCOM's names in raw FVCOM output only (2026-12-14, see analyze.md's physics
  presets); they take the ssh/uo/vo bounds, whose units FVCOM's "meters"/"meters s-1" are. aqua_v16: `u`/`v` are 24
  layers × 75,473 elements a step. `tests/test_monitor.py::TestRawFVCOMOutput::test_the_rows_it_starts_with_are_read_with_their_presets`.

**0 is a value in raw FVCOM output**, FVCOM-ERSEM included (the user's choice, 2026-12-14: its mesh is all water, and
aqua_v16 has real zeros of `P1_Chl`): `ersem_output` leaves FVCOM streams out, and the window fills 0 only for NEMO-ERSEM
files (`monitor_app._monitor_ersem`).

## What is kept, and what is read again

`<out_dir>/oceanval_monitor/` (never wiped by a new run: a monitor started again carries on):

- `cache/<key>.csv`: `file, step, time, mean, min, max, cells, nonfinite`, a row per time step.
- `cache/files.json`: per variable its definition (model variable, set of files, how the surface is read, what is missing)
  and each file's size and modification time. A file that changed is read again, a variable defined another way is read
  again whole, a file that could not be read is not tried again until it changes, and another simulation's cache is not
  used. `RULE` is for a change in what the numbers mean in a released version.
- `monitor.json` (what the report reads: settings, state, each variable's status, findings and bounds), `report/`, `report.html`.

**Missing values**: the files' own, plus `as_missing`. Left out, **0 is treated as missing in NEMO-ERSEM output** (the
user's rule, 2026-12-11: ERSEM writes 0 on land and below the sea bed, so its minima would all be 0, and validate and
Analyze assume the same): `locate` sets it when `ersem_output(found)` (`recipes_gui.is_likely_nemo_ersem` over the
variable names of the streams that are not raw FVCOM), and `monitor()` says so. It is part of each variable's definition, so it changes what is cached.

A variable is read from the **coarsest set of files holding it** (monthly means, where there are any) unless `files` names
another (`choose_stream`; a set with far fewer files than the others, a single leftover file, is passed over:
`_main_streams`). Files still being written are left out (`oceanval/unfinished.py`, with a shorter quiet time, `SETTLE`,
for a netCDF-4 file whose header says it is closed).

The loop (`_Monitor.look`, then `time.sleep(interval)`): list the files, read the finished ones not in the cache, save
every `SAVE_EVERY` seconds, redo the checks, tell the window (`prompts.tell`, kind `"monitor"`), rebuild the report (at
most every `REPORT_EVERY` seconds while catching up). SIGTERM and Ctrl+C end it with the cache whole and the report's
banner saying it has stopped (`_stopped_cleanly`; a second signal while stopping is ignored).

What it costs (2026-12-11, NFS, 6 cores): AMM7's biogeochemistry presets are only in daily `ptrc_T` files of 13 GB a month,
about 110 s per simulated month for all 22 presets; eORCA1's monthly physics, 49 years, 6 variables: 10 minutes on 3 cores.

## The checks (`monitor_checks.py`)

On the cached series only. Each gives a finding (`level`, `check`, `text`, `since`, `last`) or none, and a variable is as
bad as its worst: `ok`, `watch` ("worth a look"), `running_away`, or `waiting` (nothing read yet). The thresholds are the
constants at the top of the module; the summary's "The checks" text is written from them.

- **Values that are not finite** (NaN, infinity, or `HUGE`): running away, for cells beyond those every time step has. The
  same number at every time step (land written as NaN, a second missing value) is a note, not a finding.
- **Cells with values**: none at all is running away; fewer than in the first year (by `CELLS_WATCH`) is worth a look.
- **Physical limits**, for the presets (`LIMITS`, `NOT_NEGATIVE`, sea-ice fraction): running away.
- **New extremes**: a minimum or maximum beyond the first year's range by `EXTREME_WATCH`/`EXTREME_RUNNING_AWAY` times it,
  from `EXTREMES_FROM_YEARS` of output.
- **Drift of the surface mean**: the annual mean against the first year's, in units of the seasonal cycle, with most
  year-on-year changes one way, from `DRIFT_FROM_YEARS` complete years.
- **Something last seen more than `STILL_YEARS` of output ago is worth a look, not running away** (`_settled`): a first file
  with bad values in it, a shock as the run began.

Set on runs known to be sound so that those come out clean: eORCA1 (49 years of monthly physics: all OK, bar the first
file's `zos`, worth a look), SE-NEMO (monthly temperature, salinity and sea surface height) and COMFORT AMM7 (22 presets,
daily, 1981 to 1984). AMM7 is why the temperature's limits are as wide as they are (no sea ice: -7.8 °C in a shallow
cell in winter) and why oxygen is not among the variables that cannot be below zero (ERSEM's oxygen debt).

## Credible bounds (`monitor_bounds.py`)

The user's request (2026-12-11): compare each minimum and maximum with **what a model should produce, from the literature
as far as possible**, in the model's units, the user's own for variables without, drawn as horizontal lines, and flagged when
well outside. Their choices: the bounds are of the **open ocean and shelf seas, coastal waters included, estuaries left
out**; the physical limits (`LIMITS`) are **kept** as well; flagging is **graded**; the bounds are listed **in the window and
the report**.

- `QUANTITIES[q]`: `low`, `high`, `units` (the source's), `sources` (keys of `REFERENCES`, short names in `SHORT`), `how`
  (said on the bounds page) and `as` (what `unit_conversion` converts it as). The values: the Argo QC manuals' global
  range tests (temperature, salinity, oxygen, chlorophyll); the 0.1st to 99.9th percentiles of the observations OceanVal
  validates against, from the data store (ICES bottle samples with salinity 18 or more, the polyhaline-and-above water of
  the Venice system; GLODAPv3; SOCAT; OC-CCI Kd490; the Hansell DOM compilation; GEOTRACES iron); the extremes of papers
  and surveys (MAREDAT's plankton maxima, the 1986 North Sea Benthos Survey, the Bay of Fundy's tides, Pentland Firth tidal
  streams, multi-year ice thickness, Gulf Stream heat loss, the solar constant). The mixed layer depth has none: no source
  that could be checked was found. Never guess a bound: leave it out and the user can give one.
- `NAMES` maps model variables (ERSEM's FABM names, MEDUSA's, the usual physics names) to quantities, and `PARTS` those
  that are a part of one (`P1_Chl`…, `CHD`, `CHN` of chlorophyll; `R1_c`… of DOC; `R4_c`… of POC; `Y2_c`, `Y3_c` of
  macrobenthos). `quantity_of(preset, model_variable)`: the preset first, then one model variable, or a sum (through
  `model_expr.tree`) of one quantity or parts of one, which takes the total's bounds. A formula, a sum of two quantities,
  a rate, or a nitrogen or phosphorus pool gets none. The names were read from COMFORT AMM7, the COMFORT MIZER run,
  `aqua_v16_trawl` (FVCOM-ERSEM) and eORCA1 (MEDUSA); the presets themselves were not changed.
- `conversion(q, model_units, description)`: `unit_conversion.suggest` (per kg and per m³ at 1025 kg/m³, mass and moles,
  prefixes, K) plus what it does not read (lengths, speeds, heat flux, fraction and percent, pCO2 as `1e-6`, pH, Ω and
  salinity scales). Units it cannot convert give no bounds (`usable` is None) and say so.
- `monitor(bounds={name: (low, high) or None})` replaces them (`check_given` before anything is read); `attach_bounds`
  puts each row's in `monitor.json` with its origin (`literature`, `own`, `off`). A change of bounds redoes the checks but
  reads nothing again.
- The check (`monitor_checks._bounds`): beyond a bound by more than `BOUNDS_WATCH` (0.1) of `high - low` is worth a look,
  by more than `BOUNDS_RUNNING_AWAY` (1.0) running away, `_settled` as the others; no bounds is the note "none given".
- Drawn as solid `BOUND_COLOUR` lines (`monitor_plots.bounds_drawn`, `overview_bounds`): the upper on the maximum's
  panels, the lower on the minimum's, in the summary's Figures 2 and 3 and on each variable's page. The **Credible bounds**
  page (`000_credible_bounds`, `data/monitor_bounds.ipynb`) follows the summary: a table of the bounds, where each comes
  from (the source's values and units, the conversion) and the references, numbered.
- Calibrated on COMFORT AMM7, daily, 1985, with zeros missing. Ten variables come out running away on this sound run:
  nitrate (432), pCO2 (2519), the CO2 flux (−394) and DIC (1136) in river and estuary cells, and pico-, bacterial and
  mesozooplankton carbon above MAREDAT's open-ocean maxima. **The user chose to keep the bounds as they are**
  (2026-12-11): do not widen them, or lower the check's level, to quiet a sound estuarine run.

## The report (`monitor_report.py`)

Analyze's book machinery (`analysis._fill_notebook`, `_finish_notebooks`, `oceanval._notebooks_to_html`,
`_write_offline_report_pages` with a banner) and templates of its own (ordinary notebooks, each cell with an id). `build(folder, info,
keys)` runs the summary and the pages of the variables with new rows (every page the first time in a process), then
`bind` writes the navigation and the banner ("brought up to date at …, with the simulation's output to …", or that the
monitor has stopped). Pages read `monitor.json` and the cache, never model output. Figures are plotnine
(`monitor_plots.py`); captions say what is drawn. The summary has the table of what the checks found, then small panels
of every variable's surface mean, and of its maximum and its minimum (`overview_plot(entries, frames, column)`; the
user asked for the minimum and maximum plots in the summary, 2026-12-11); a variable's page has its surface mean, its
minimum and maximum, and the checks.

## The window (`monitor_app.py`, `monitor_forms.py`)

`home` → `setup` (the shared simulation page, as Analyze's: `simulationOnly()` in the page) → `monitor_variables` →
`monitor_bounds` → `monitor_options` → `running` (or `script_saved`). The monitor shares Analyze's read of the simulation
(`analyze_setup_form`, `analyze_found`, `_read_simulation`), so it is an owner of that state (`_analyze_owner`), then reads
the time resolution of each set of files (`_monitor_resolutions`) for the Files lists.

- **Variables**: a row per preset the simulation holds, filled in by OceanVal (bold); each row has a **Files to read** list
  of the sets of files holding its model variable, the coarsest first and chosen (`/api/monitor_streams` as the model
  variable is typed). `monitor_forms.check_rows` checks the rows without reading a file; `sim_monitor.locate` does the rest
  as the run starts.
- **Bounds**: a row per variable (`monitor_forms.bounds_rows`, from the units the simulation's read already has, no file
  read): Variable, Model units, Lowest, Highest (the literature's in bold, `is-oceanval`, while unchanged), Where from (the
  sources' short names, each with an i that opens the full reference in the example pop-out; what the source says; the
  conversion). Empty boxes are optional for a variable without bounds; emptying OceanVal's means none. The required tick
  beside Continue ("Required: tick to confirm these bounds and their units, or you cannot continue", `data-check-needed`)
  is checked on the server too, and any edit takes it off. `check_bounds` gives `monitor()` only what is not OceanVal's:
  the user's own and `None` for emptied ones, written into the script. Back keeps the boxes, for a variable still read from
  the same model variable in the same units.
- **Options**: cores (required, no default), what is treated as missing (the model's value is looked for,
  `missing_probe`, amber when found; 0 for NEMO-ERSEM output when none is found; Start waits for the search), minutes between looks for new files, the directory, and
  the script's name. The page probes the directory (`out_dir_has_monitor`: a monitor there is carried on from).
- **Running**: the script the window wrote calls `oceanval.monitor()` (`app_child` kind `monitor`). The page shows the
  command that runs it without the window, the report's link as soon as there is one (`/monitor/<token>/…`,
  `report_root("monitor")`), and a grid (`renderMonitorGrid`): Variable, Files read, Output to, Status, What the checks
  found. The run's status stays `running` while it watches, so closing the browser leaves it going. Stop ends it; the
  finished view says what is kept.
- **History**: the last page ends with the required Yes/No every piece of work has (`historyQuestion`, prefix `mo`;
  `history_forms.MONITOR`, the fifth of `user_cache.HISTORY_KINDS`). A Yes becomes `monitor(name=...)`, which keeps the
  monitor as soon as it has a report, as it never ends by itself. `history_forms.overwritten` is always empty for a
  monitor: started again in the same directory it carries on, so nothing is replaced and nothing is asked. View previous
  work has a fifth tile, **Simulation monitors** (`#history-monitor`), laid out three across then two.

## Tests

`tests/test_monitor_bounds.py` (every bound has a range and sources; the ERSEM, MEDUSA and physics names; sums of
parts; conversions), `tests/test_monitor_read.py` (the numbers against numpy/xarray, missing values, sums, netCDF-3, GETM-like files, slabs,
memory), `tests/test_monitor_checks.py` (made-up series), `tests/test_monitor.py` (the cache, nothing read twice, files
still being written, the loop, being stopped, workers and memory), `tests/test_monitor_report.py` (the figures, a built
report, bringing it up to date), `tests/test_monitor_forms.py` (the boxes, the Files lists, the history question, the
script), `tests/test_monitor_app.py` (the window's steps over HTTP; one run from the window through to Stop, which is
the only test that runs the script; and browser tests of the pages, whose run is a `Run` that is never started and is
told the monitor's news by hand), `tests/test_model_expr.py::TestItKeepsNothing`.

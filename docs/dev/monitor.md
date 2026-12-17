# Simulation monitor

The landing page's fifth tile, and `oceanval.monitor()`: it follows a simulation **while it runs**. For each variable
chosen (every preset the simulation holds, to start with) it keeps, per time step, the **mean of the surface, every cell
counting the same** (no cell areas: the user wanted a quick number, 2026-12-11) and the **minimum and maximum over every
level and cell**; plots them through time in a report; and keeps going, reading each output file once the simulation has
finished writing it.

**It judges nothing** (the user's rule, 2026-12-15): there are no credible bounds from observations or the literature, no
checks of whether the run is running away, no statuses (OK / Watch / Running away), and no physical-limit lines. They were
built (2026-12-11, `monitor_bounds.py`, `monitor_checks.py`) and removed as confusing: users judge the run from the
figures. Do not add them back. The counts of cells with values and of values that are not finite stay in the cache CSV
only; the report does not show them (the user's choice, 2026-12-15).

| Module | What it holds |
|---|---|
| `oceanval/monitor_read.py` | reading one file: the numbers of each time step of each variable |
| `oceanval/sim_monitor.py` | `monitor()`: finding the files, the cache, the workers, the loop (`_Monitor`) |
| `oceanval/monitor_times.py` | the times of the cached rows: putting them in order, as years with a fraction, as dates (any calendar) |
| `oceanval/monitor_plots.py`, `monitor_report.py`, `data/monitor_summary.ipynb`, `data/monitor_template.ipynb` | the report |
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
  −7e17 to −1.3e19 in `O3_fair`, `O2_AOU`, `O2_eO2mO2`, which spoilt the means of three variables). In raw FVCOM output a
  value of the sign of a declared fill of `HUGE` or more and at least `FILL_SHARE` (1e-9) of its size is left out as
  missing (`_valid(..., averaged=True)`): not a cell with a value, not counted as not finite. A fill of a size a value
  can have (−999) is not shared, and output that is not raw FVCOM is not touched.
  `tests/test_monitor_read.py::TestFVCOMDryingNodes`.
- A sum or formula must have its parts on the same part of the mesh and the same levels (`sim_monitor.same_place_on_mesh`,
  at `locate`).
- The rows the window starts with (`analysis_forms.presets`) include FVCOM's sea surface height (`zeta`, nodes) and
  currents (`u`, `v`, elements), found by FVCOM's names in raw FVCOM output only (2026-12-14, see analyze.md's physics
  presets). aqua_v16: `u`/`v` are 24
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
- `monitor.json` (what the report reads: settings, state, and each variable's files read, `steps`, `first` and `latest`), `report/`, `report.html`.

**Missing values**: the files' own, plus `as_missing`. Left out, **0 is treated as missing in NEMO-ERSEM output** (the
user's rule, 2026-12-11: ERSEM writes 0 on land and below the sea bed, so its minima would all be 0, and validate and
Analyze assume the same): `locate` sets it when `ersem_output(found)` (`recipes_gui.is_likely_nemo_ersem` over the
variable names of the streams that are not raw FVCOM), and `monitor()` says so. It is part of each variable's definition, so it changes what is cached.

A variable is read from the **coarsest set of files holding it** (monthly means, where there are any) unless `files` names
another (`choose_stream`; a set with far fewer files than the others, a single leftover file, is passed over:
`_main_streams`). Files still being written are left out (`oceanval/unfinished.py`, with a shorter quiet time, `SETTLE`,
for a netCDF-4 file whose header says it is closed).

The loop (`_Monitor.look`, then `time.sleep(interval)`): list the files, read the finished ones not in the cache, save
every `SAVE_EVERY` seconds, tell the window (`prompts.tell`, kind `"monitor"`), rebuild the report (at
most every `REPORT_EVERY` seconds while catching up). SIGTERM and Ctrl+C end it with the cache whole and the report's
banner saying it has stopped (`_stopped_cleanly`; a second signal while stopping is ignored).

What it costs (2026-12-11, NFS, 6 cores): AMM7's biogeochemistry presets are only in daily `ptrc_T` files of 13 GB a month,
about 110 s per simulated month for all 22 presets; eORCA1's monthly physics, 49 years, 6 variables: 10 minutes on 3 cores.

## The report (`monitor_report.py`)

Analyze's book machinery (`analysis._fill_notebook`, `_finish_notebooks`, `oceanval._notebooks_to_html`,
`_write_offline_report_pages` with a banner) and templates of its own (ordinary notebooks, each cell with an id). `build(folder, info,
keys)` runs the summary and the pages of the variables with new rows (every page the first time in a process), then
`bind` writes the navigation and the banner ("brought up to date at …, with the simulation's output to …", or that the
monitor has stopped). Pages read `monitor.json` and the cache, never model output. Figures are plotnine
(`monitor_plots.py`), every line one colour; captions say what is drawn. The summary has a table of each variable's
output date and time steps, in the order given, then small panels of every variable's surface mean, and of its maximum
and its minimum (`overview_plot(entries, frames, column)`; the user asked for the minimum and maximum plots in the
summary, 2026-12-11), then the output read; a variable's page has its surface mean (with a 12-month running mean from two
years of output) and its minimum and maximum. A page left from an older monitor (`000_credible_bounds`) is removed by
`build`'s clean-up of pages it does not make.

## The window (`monitor_app.py`, `monitor_forms.py`)

`home` → `setup` (the shared simulation page, as Analyze's: `simulationOnly()` in the page) → `monitor_variables` →
`monitor_options` → `running` (or `script_saved`). The monitor shares Analyze's read of the simulation
(`analyze_setup_form`, `analyze_found`, `_read_simulation`), so it is an owner of that state (`_analyze_owner`), then reads
the time resolution of each set of files (`_monitor_resolutions`) for the Files lists.

- **Variables**: a row per preset the simulation holds, filled in by OceanVal (bold); each row has a **Files that will be monitored** list
  of the sets of files holding its model variable, the coarsest first and chosen (`/api/monitor_streams` as the model
  variable is typed). A row is added at the bottom with **Add a new variable** (there is no + on a row; × removes one). A model variable entered with the **Environmental variable** empty fills it in (a preset's name, else the long name, with the variable in brackets if another row has that name); the name follows the model box until the user edits it, and a sum or formula is not named. `monitor_forms.check_rows` checks the rows without reading a file; `sim_monitor.locate` does the rest
  as the run starts.
- **Options**: cores (required, no default), what is treated as missing (the model's value is looked for,
  `missing_probe`, amber when found; 0 for NEMO-ERSEM output when none is found; Start waits for the search), minutes between looks for new files, the directory, and
  the script's name. The page probes the directory (`out_dir_has_monitor`: a monitor there is carried on from).
- **Running**: the script the window wrote calls `oceanval.monitor()` (`app_child` kind `monitor`). The page shows the
  command that runs it without the window, the report's link as soon as there is one (`/monitor/<token>/…`,
  `report_root("monitor")`), and a grid (`renderMonitorGrid`): Variable, Files read, Output to, in the order given. The run's status stays `running` while it watches, so closing the browser leaves it going. Stop ends it; the
  finished view says what is kept.
- **History**: the last page ends with the required Yes/No every piece of work has (`historyQuestion`, prefix `mo`;
  `history_forms.MONITOR`, the fifth of `user_cache.HISTORY_KINDS`). A Yes becomes `monitor(name=...)`, which keeps the
  monitor as soon as it has a report, as it never ends by itself. `history_forms.overwritten` is always empty for a
  monitor: started again in the same directory it carries on, so nothing is replaced and nothing is asked. View previous
  work has a fifth tile, **Simulation monitors** (`#history-monitor`), laid out three across then two.

## Tests

`tests/test_monitor_times.py` (the times, in any calendar, in order, kept once), `tests/test_monitor_read.py` (the numbers against numpy/xarray, missing values, sums, netCDF-3, GETM-like files, slabs,
memory), `tests/test_monitor.py` (the cache, nothing read twice, files
still being written, the loop, being stopped, workers and memory), `tests/test_monitor_report.py` (the figures, a built
report that judges nothing, bringing it up to date), `tests/test_monitor_forms.py` (the boxes, the Files lists, the history question, the
script), `tests/test_monitor_app.py` (the window's steps over HTTP; one run from the window through to Stop, which is
the only test that runs the script; and browser tests of the pages, whose run is a `Run` that is never started and is
told the monitor's news by hand), `tests/test_model_expr.py::TestItKeepsNothing`.

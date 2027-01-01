# File workers and cdo sinfo checks

Moved out of `CLAUDE.md` to keep it short. The core rules stay there.

### How many workers read the simulation's files (`oceanval/file_workers.py`)

- Every read of what is in a simulation's files (times, years, `cdo sinfo`, sizes, modification times) uses `file_workers.workers()`:
  **min(6, half the cores this process may use), at least 1** (the user's rule, 2026-11-05). It imports nothing of OceanVal, as the scripts run
  by path (`output_years`, `viewer_times`) cannot use it: the parent passes the count in the request (`output_years.Reading`), and
  `viewer_times.default_cores` has its own copy of the rule (`tests/test_viewer_times.py` checks they agree). Used by `output_years.Reading`,
  `viewer_times`, `cdo_check._workers`, `matchall._index_workers` (an explicit `workers=` still wins).
- HDF5/netCDF reads stay in spawn pools or worker subprocesses (h5py holds a global lock, so threads would not run in parallel).
  Only thread-safe waiting work uses threads: `file_workers.stat_all` (`os.stat` of every file by a `ThreadPoolExecutor`, with `stopped=`),
  used by `output_years.signature`, `model_check.save_times_index`/`load_times_index` and the bank's size sum. A new loop of `os.stat`/`getsize`
  over a simulation's files must use it.

### Starting a process from the window's own (`oceanval/processes.py`)

- **What the window's process starts is started with `processes.Popen`, never `subprocess.Popen`** (2026-12-29;
  `tests/test_processes.py` checks the modules that do). On macOS `subprocess` forks, and the forked copy first runs what libraries have
  registered with `pthread_atfork`: PROJ's closes `proj.db`, which waits for ever for SQLite's memory lock if another thread was in
  SQLite at the fork. The copy never gets to CDO and `Popen()` never returns, so no timeout helps. `processes.Popen` takes the same
  arguments (`shell=True` too) and calls macOS's `posix_spawn` with its flags for a session of its own (Stop and Cancel use `os.killpg`), a
  directory and closed files. `pass_fds`, `preexec_fn` and the like are left to `subprocess`, which forks. Off macOS it **is**
  `subprocess.Popen` (Linux uses `vfork`, which runs no such handlers).
- **nctoolkit's own CDO calls do not fork either** (2026-12-29): on macOS `quiet_nc.py`, once nctoolkit is imported, gives each of its
  modules that holds `subprocess` (12 in 1.4.0) `processes.as_subprocess()`, a copy whose `Popen` is `processes.Popen` and whose `run` and
  other functions use it, with `subprocess`'s own constants and exceptions. The installed nctoolkit and the global `subprocess` are not
  changed, and off macOS nothing is. So import nctoolkit through `quiet_nc`; a figure's script or a notebook that imports it itself still
  forks. A module nctoolkit only imports later would be missed: `TestNctoolkit` checks every file of its that imports `subprocess`.
  A function that imports `subprocess` itself (1.4.2's `mp_adders.probe`, which `match_points` calls) is made again with an import
  that gives it the same copy (`_give_functions`, 2027-01-01).
- Still forking in the window's process: `recipes_gui._open_in_vscode`, and what nctoolkit starts as it is imported (its Manager
  servers, `cdo --operators`), but only as the window opens, before PROJ is used.
  nctoolkit's pools fork as well, but only with more than one core, which the window's process never sets. Its `os.system` calls (`split`,
  `distgrid`) do not: macOS's `system()` runs no fork handlers.
- To test for it: register libc's `pause` with `pthread_atfork` in a process of its own, so that every fork hangs (`TestNoFork`).

### `cdo sinfo` on every model file (`oceanval/cdo_check.py`)

- `cdo sinfo file.nc` must never segfault; a file it crashes on means OceanVal **cannot work with the data** (everything reads model files
  with CDO) and that the data may not be CF-compliant. Once the files are identified, `cdo_check.Check` (a thread plus up to 4 workers, a
  killable process group per file, 300 s a file) runs it on **all** of them and keeps `results` per path (`ok`/`segfault`/`error`/`unknown`;
  a missing `cdo`, a timeout or a CDO error that is not a crash is never a fault). `cdo_check.message` is the one wording: how many files, the
  CF-compliance warning and https://anaconda.org/conda-forge/cdo (try another CDO version).
- **Not a warning: it blocks.** Python API: `cdo_check.start(paths)` where `matchup()` has its files (`_files_found`), `analysis.locate_rows` (so
  `analyze()` and `compare_simulations()`), then `cdo_check.require(check)` raises `ValueError` before any work (matchup: after the time_shift
  question; locate_rows: before its other problems). `start` returns None when `news_marker()` is set (the window checked already), when the
  files are none, or when `cdo_check.ENABLED` is False (the tests' autouse `no_cdo_check` fixture; mark a test `cdo_check` and use `fake_cdo`
  to turn it on).
- Window: `App._start_cdo_check(simulations)` (Validate/Match up `setup`, Analyze `_analyze_setup`, Compare `simcompare_sims`, Viewer `_viewer_setup`;
  a no-op for the same files), `_cdo_fault` on the first segfault (and again when all are looked at): stops a run going, cancels the recipes
  window (whose heartbeat answers `blocked`, so `gui.js` goes to the main page), and `start_run` refuses while `_cdo_failed` is set.
  `state()["cdo_check"]` shows the pop-out `#cdo-failed` (`renderCdoFailed`): modal, above every other pop-out, **no Escape, backdrop or
  Back; Start again (`/api/restart_all`) is the only way on** (`reset` and `quit` drop the check).
- **A crash whose cause is known** (`cdo_check.mending`, 2027-01-01): CDO 2.6.5's `sinfo` crashes when the first five names of a `coordinates`
  attribute have the longitudes and not the latitudes, or the other way round (2.4.1 and 2.5.0 do not; its other operators do not). The message and
  the pop-out (`#cdo-failed-mend`) then give the `ncatted` command that puts a file right.
- **CI has the newest CDO** (2.6.5), and a variable named as a dimension of its file stops it opening the file ("HDF error"): `analysis.variable_key`
  puts `v_` before such names (`analysis.COORDINATES`, given to the page). Test a change to what CDO reads with the newest version too.
- **A variable CDO cannot read** (`cdo_check.unreadable(path, names)`, 2026-12-31): the header has it, and the viewer draws it, but CDO skips it
  (time not first, over 4 dimensions, some meshes) or cannot open the file (a coordinate of text). It asks `cdo -s showname` (the header only, kept
  per file) and returns a sentence with the reason, from the dimensions, and an NCO command where one puts it right; every command is run in
  `tests/test_cdo_unreadable.py`, so add none that is not. Used by `matchall._why_cdo_cannot` (when a variable was not found), `analysis.locate_rows`
  (before the times are read; so Compare too), `model_check.check` and `compat_check._cdo`. OceanVal reorders nothing itself (the user's
  choice). **Never refuse in doubt**: no cdo, a crash, a timeout, or a name CDO leaves out without saying "skipped" gives None. Never ask it of raw
  FVCOM output, or while holding `netcdf_lock.LOCK`.
- **A grid file beside the output** (`oceanval/grid_beside.py`, the user's choice, 2026-12-30): positions in `ocean_static.nc`, a `mesh_mask` or
  a bathymetry file are read by matchup, Analyze, Compare and the compatibility check, as the viewer does. `extent.grid_file` asks
  `grid_beside.find` when the output has no positions, only nominal ones or the same in every cell, and `extent.place` puts what it finds on the
  dataset with `setgrid`, straight after the select, so all that follows is at the true places.
  - *Which file*: the nearest folder first, up to the simulation's directory (`grid_beside.simulation(sim_dir)`: call it wherever that is
    known). Files named as a grid's (`viewer_places.GRID_FILE`) before one of each other type. Surest first: the pair the variable's `coordinates`
    names; the same dimension names and sizes; the same sizes in the same order (never where the output has nominal axes). It must be of
    the variable's point (`point_of`: t, u, v, f): a velocity is never given the middles.
  - *Several that differ* (more than a tenth of a cell in over 1% of cells): `Ambiguous`, naming them, as `extent.NoPlaces`. The viewer draws the
    likeliest; a matchup at the wrong places looks right, so it is refused.
  - *The user approves it* (the user's rule, 2026-12-31): the file-check pages of Analyze and Validate name each grid file used
    (`extent.grids_beside`) and need a tick before Continue (`renderGrids` in `oceanval_app.html`); the server refuses without it
    (`grid_beside.not_approved`). Analyze's list is the `"grids"` event of `model_check` (first, so it does not wait for the dates), Validate's is
    in the question's details, and `matchup` prints it just before asking. The check is made again after Back if it found a grid file or a
    file's folder has changed (`_grids_may_differ`). Compare simulations and the monitor do not ask yet.
- **ROMS output** (`oceanval/roms.py`, the user's rule, 2026-12-31): told apart by its dimensions (`xi_rho`, `eta_rho`) or its header (`type`,
  `source`, `model` naming ROMS or CROCO). The variable its time is read from, as `viewer_times.file_times` reads it, and its first date are
  shown and approved exactly as a grid file is (`renderRoms`, `"roms"` in the same event and question details, `roms.not_approved`), and
  said by `matchup()` and `analyze()`. Its cell thickness is worked out (see matching-and-recipes.md).
- **Output with no dates** (steps with no time, no time dimension, or a time in "second" alone, which CDO takes to be in the year 0 or 26) is refused by `matchall._read_times`,
  which says so; it was said to have no observations "from 2000 to 26".
- **nctoolkit's `match_points` gives dates only if the time's name starts with "time"**, so `ocean_time` came back without year, month and day,
  and each observation was paired with the mean of every day matched. `matchall._with_dates` works them out from the time column, and raises if it
  cannot: never let matched values go on without the dates the observations are matched by. A cached matchup without them is made again.
  - *Nominal axes and no grid file*: `matchup` refuses (its answer is a comparison of places, silently wrong); Analyze warns, as its
    means and maps of the model alone need them only roughly, and gives no stations.
  - *Positions missing over land* are carried on from the nearest cells (`filled`): CDO 2.4.1 regrids wrongly from a grid with some missing.
  - *Kept matchups*: `matchup_dict["grid"]` is `extent.grid_signature`, the file's name, the pair and a hash of the positions (not its date).
    `extent.grid_kept` has one made again if it changes; the point cache's key has it too. `extent.grid_text` is the report's sentence.
  - *Matchups of before there was a "grid"* (2026-12-30): `extent.moved` works out what the old code had, from one slice: CDO's own cells after a plain
    select against those `grid_file` gives (0.01 degrees; or any NaN), and, for gridded ones, the limits by the first coordinates with "lon"/"lat"
    in their names, if those are not the ones used now (a degree). Only if they moved are they made again; if they did not, `grid_kept` writes `"grid": ""` in the record, so it is looked at once (13 minutes for a mesh of 12 million cells). What could not be told is not written. Never widen this lightly: users
    have expensive matchups of ordinary grids, which must be kept (all 95 readable ordinary files of the test collection are). If one
    cannot be made again as nothing says where the cells are, `extent.stale` says not to use the one there.

# The data store

Moved out of `CLAUDE.md` to keep it short. The core rules stay there.

### The data store (`oceanval/data_store.py`)

- A folder set in Preferences (`user_settings` `"data_store"`, `"data_store_use"`: `"always"` |
  `"fallback"`) keeping downloaded **built-in** observations for later matchups; every
  `matchup()` uses it (`data_store=False` opts out). Only comparisons with `builtin` set (the
  recipe key, kept by `add_gridded_comparison` only when the recipe's own data is used) and ICES
  recipes go in it, never user data.
- Everything lives in `<folder>/oceanval_datastore/`. Its safety rules, keep them:
  **every write, removal and mkdir goes through `_guard`** (path as written and realpath must be
  inside that folder); only files named as OceanVal names pieces (`PIECE_NAME`, uuid hex) are
  ever used or removed, whatever the index says, and links never; an existing
  `oceanval_datastore` with content is only used if it has the `MARKER` file or an index; the
  store is refused inside a folder OceanVal empties (`CLEARED_FOLDERS`: oceanval_report,
  _results, _interim_report, _comparison, _matchups, _analysis); folders are made one level at a time, and
  the chosen folder is never created. Replaced pieces are "retired" in the index and removed by
  `_tidy` a day later (another run may be reading them). `tests/test_data_store.py`'s
  `TestNothingOfYoursIsRemoved` records every remove/move to check this.
- Pieces in `oceanval_data_store.json`: gridded = one server file (COBE2, OISST, CoralTemp, OSTIA: one year) × variable ×
  box (model extent snapped out to whole degrees, whole globe at ≥90% area, union on widening) ×
  levels (`top` only for WOA23 surface); ICES = dataset code × year × box, raw export rows.
  Hooked in at `gridded.py` before `_open_obs` and in `ices.download_point_data`.
  Preferences' **Run a check on the data store** button (`data_store.check`, endpoints
  `/api/data_store_check` and `/data_store_check`) only reports, via `check_reply`: it never
  writes, removes, makes or locks anything (a test fails if it does).
  COBE2's and OISST's THREDDS server (PSL) rate limits (HTTP 429): `data_store.download_instead` swaps in the
  plain file download (`DOWNLOADS`, {dataset: {thredds address: file address}}: each has an SST file and a sea-ice
  `icec` file) when it turns requests away or fails, with or without a store. NSIDC's sea ice (`nsidc`) is built
  into one file (`obs_convert.nsidc`) and kept whole (`store_expand.WHOLE`); OISST's land mask for its sea ice is
  an `oisst` piece of variable `lsmask`, which no row of the store view shows.
  CoralTemp and OSTIA (`BY_YEAR`) are not read over THREDDS: `_gridded_by_year` asks the module
  `server_cut(dataset)` gives (`erddap`, or `cmems` for OSTIA's monthly means) for its years and the box (cut on
  the server, a request a year for CoralTemp, a month for OSTIA); neither has a `DOWNLOADS` fallback.
- **ICES downloads** (`ices.py`): ICES takes about 5 s a year of ICE and 16 s a year of CTD to prepare an export, and works through
  exports asked for at once largely one after another (measured 2026-11-13: eight 1-year CTD exports at once 171 s, one 8-year
  export 72 s). So years are cut into chunks (`CHUNK_YEARS`: CTD 4, others 10) and asked for in waves of `PARALLEL_JOBS` (2) **for
  progress and recovery, not speed**: `data_store.ices(waves=...)` keeps each wave as it arrives (`on_piece` shows progress, a
  failure keeps what was done), and Expand downloads all ICES datasets in one call. Without a store, years downloaded are kept
  in a temp folder for the run (`ices._kept`, cleared by `data_store.start`), so variables from the same dataset share them.
  ICES's `parameterGroups` criterion (group = `codeP02` of `/api/Parameters`) cuts the download about 6x but is not used: store
  pieces hold every parameter and the server time did not fall.
- **World Ocean Database bottle data** (`wod.py`, 2026-12-09): NCEI keeps WOD as one netCDF file a year per instrument
  (`wod_osd_<year>.nc` for bottles, up to 680 MB, global). Its variables are contiguous and uncompressed and NCEI sends byte
  ranges, so only the model's box is read: the year's index (per-cast lon/lat/time/row sizes and each 1-D variable's byte
  offset, `dset.id.get_offset()`) through h5py on `wod.RemoteFile` (256 KB blocks: 1-4 s, 1-6 MB; netCDF-C's `#mode=bytes`
  took 81 s), then the casts' runs of values, depths and flags with plain Range GETs (`_ByBytes`, 8 at once, runs within 64 KB
  joined; no lock held while waiting). A server without ranges, or a chunked/compressed variable, downloads the year whole
  (`read_local`, h5py slicing). Pieces: `kind="wod"`, `dataset="wod"`, variable x year x snapped box, the rows kept
  (`POINT_COLUMNS`), by `data_store.wod`, which shares `_by_year` with `data_store.ices`. `wod.download_years` reads a year's
  file once for every variable asked for in it. A year without a file (404: no bottle data, e.g. 2026) is an empty piece.
  WOD is `LIVE` (NCEI rewrites past years' files as data arrive). Bottle data almost stop after 2017 (the 2020-2025 files
  are 1-2 MB), so the recipe is opt-in (`OPT_IN_POINT_RECIPES`), as EN4 is.
  **A year the server will not send** (2026-12-11, the user's design): every request (HEAD, range GET, whole-file `fetch`)
  goes through `wod._retried` (`ATTEMPTS` tries, waits doubling from `RETRY_WAIT`, only for `_worth_retrying`: 5xx/429 by
  `server_trouble.answer_of`, connection errors, short reads; never a 404). `download_years` gives each request `{year: rows
  or that year's exception}`, never a whole-run exception, and once `GIVE_UP_AFTER` years in a row fail that way the rest
  of the pass get the same error without being asked for. `_by_year(failed=)` (only `wod` passes it; ICES's whole-request
  exceptions are unchanged) keeps the years read, takes a failed year from a stored piece if there is one (`_fallen_back`),
  else puts it in `failed` and counts it (`counts[key]["failed"]`, `on_piece(..., "failed")`, Expand's "N could not be
  downloaded").

- **EN4** (`data_store.en4`, `en4.py`; the user's choice, 2026-12-27): **kept only when asked for in Expand; a matchup reads the years held and never adds one**, as a
  year is up to 0.9 GB. A year is two pieces of kind `en4`, box `GLOBAL`: `profiles`, the Met Office's zip as it is (the only `.zip` `PIECE_NAME` allows), as thinning depends on
  the user's options and the model's water depth; and `map`, a csv.gz thinned by `thinning.DEFAULTS` with no water depth, for the viewer. It is held once both are there
  (`en4_years`). `en4._year_rows` reads the stored zip in place (`en4_zip`): **its path never goes in `en4._zips`, whose files are deleted**. In "fallback" it is downloaded, and the
  stored zip used if that fails. Years are 1900 to the last full year (`store_view.en4_years`), so EN4 can be Complete; a zip without 12 months is not kept. After
  `EN4_GIVE_UP_AFTER` years fail in a row the rest are not asked for, and a full disk stops the job. The point map (`store_viewer._en4_points`) reads only the years asked for, the
  last at first. Edit lists it once, and a year goes with both files. Picking it in the form opens Fetch only part (`sxShowYears`). Tests: `tests/test_store_en4.py`.

### The data store page and Expand (`oceanval/store_view.py`, `store_expand.py`)

- **View the observational datastore** (the landing page's fourth tile, bottom left, `#home-datastore`, view `datastore`, 2026-12-27; it replaced "View the data store", two tables in Tools & info): two tiles,
  **Gridded data** and **Point data**, with how many datasets are complete, partial and not downloaded, and the size of the files downloaded for each (the reply's `bytes`), then the maps (`store_viewer.py`, see [tools-and-viewer.md](tools-and-viewer.md)). A panel of the simulation viewer shows a gridded dataset with the same lists and Expand (`viewer_store.py`, same page).
  `POST /api/data_store_view` (`App.view_data_store`, `store_view.view`) has a row for every built-in dataset the store keeps, but not stratification
  (`WORKED_OUT`: it is worked out from temperature and salinity, though Expand still offers it). `view` only looks (`data_store.pieces`: read-only, nothing written or locked).
  A row's `state` is `empty`, `partial` or `complete`; `missing` is what is lacking in sentences, `periods` and `missing_periods` the years, decades or months held and not (`store_view.periods` says what a
  dataset is made of), `pieces` the ids of what it is made of (the page draws a
  dataset again when its row changes, so a wider area must change the row).
  **`view` opens no stored file** (2026-12-27: reading every dataset's area took 2 s of a new session, and the tiles do not show it). `POST /api/data_store_area` (`App.view_data_store_area`, `store_view.area`) reads the
  area of the one dataset on show: `extent`, and `areas`, that of each time where they differ. The page asks once for each `pieces` (`areaOf`), with a turning circle until it comes.
  **The extent is read from the stored files themselves** (`_box_of_file`: netCDF lon/lat, ICES csv columns; longitudes above 180 wrapped), never the index's `box`,
  which is what was asked for (NSBC's file is lon -15..13, the index says -20..13). A file under a netCDF read holds `netcdf_lock.LOCK`. The folder is the one saved in the settings,
  never one the request names.
- **Expand** (any built-in dataset; a button on each dataset's page opens the form with that dataset fixed, **Add to the datastore** below the two tiles picks several with +/- buttons):
  **the defaults fetch everything, and nothing has to be entered** (the user's rule, 2026-12-27): an empty box is no limit (`check`: `years` None or `[first, None]`, `lon_lim` None, `levels` `all`), and never fill the form
  from what is held, as that asks for what is there already and adds nothing. **Fetch only part** (`#sx-part`) opens the years (year-based datasets, and the decades of WOA23 temperature/salinity), lon-lat extent (not those kept whole)
  and water column Yes/No (WOA23 only: `all`/`top`). `years_of` turns the years asked for into each dataset's own, from `store_view.periods`, so that everything is what makes it Complete (ICES and WOD: 1900 to this year).
  `size_of` estimates what is still to be fetched from the grid (`_GRID`) or, for a dataset with pieces held, from those; it is said beside the button with the free space (`/api/store_expand_size`), and only a request of more than twice
  the free space is refused, as it is rough. **What is large is saved as it goes**: CoralTemp and OSTIA a year at a time (`_gridded_jobs`: `data_store.gridded` saves nothing until every year of a call is there), WOD `WOD_YEARS` at a time
  (`waves`), so a stop or a failure keeps what was done. A dataset's page shows its own latest job (`[data-own-job]`).
  `store_expand.check` validates the form, `store_expand.run` fetches **with the arguments a matchup gives**, through `data_store.gridded(..., store_only=True, on_piece=)` and
  `data_store.ices(..., store_only=True, on_piece=)` (nothing opened or read back; they return counts; a callback that raises never stops the work), with the use mode forced to
  "always" (what is held is not downloaded again; `data_store.wod` for WOD, one item for every WOD variable), so areas widen, levels replace only as a matchup's do, and `top` never downgrades `all`. It runs in a killable child (`app_child expand <json>`,
  news by `prompts.tell` `{"kind": "expand", ...}`), **in the background and one job at a time** (`App._store_jobs`, `state()["store_expand"]["jobs"]`, routes
  `/api/store_expand`, `_cancel`, `_clear`): a circle turns beside the button (and on the datasets' pages, `[data-adding]`) while any is queued/working, the open page is read again when one ends, the form closes on submit so another can be asked for, a working job
  counts in `_busy()` (closing the browser does not kill it), Restart and quit stop every job (`_drop_store_expand`), and what was downloaded stays. Tests: `tests/test_store_expand.py`.
- **Edit the datastore** (`oceanval/store_edit.py`, `data_store.remove`, below Add to the datastore, 2026-12-27): lists what is held and removes it, whole or a
  year at a time (decades for WOA23 temperature/salinity; `periods` empty where only the whole can go). `held` groups the index's pieces, so one of no current dataset is listed too; ICES is a row per
  export (CTD, ICE), as a file serves several variables; OISST's `lsmask` is not listed beside its sea ice and goes with the last of it. **Files are deleted at once** (the user's choice), not retired for a day.
  Safety, keep it: the page sends **piece ids only**, never a path, and the folder is the one in the settings; `remove` refuses a root that is a link or not OceanVal's (`_is_ours`), or an
  index it cannot read; `_remove` is the store's only delete, and checks `_guard` **and then `_in_a_datastore`**, which on purpose shares nothing with it (the path as written and its real path must be in an
  `oceanval_datastore` folder); only `PIECE_NAME` files that no other entry is of; never `rmtree` or `rmdir`. The index is written first, with the files as `retired` at time 0, so that if it is cut short `_tidy`
  finishes it. `App.store_remove` refuses while `_busy()`, and holds `_store_removal`, which `start_run` and `_store_expand_next` wait for (never take it with `self._lock` held).
  Tests: `TestRemove` in `tests/test_data_store.py`, `tests/test_store_edit.py`.
- **Complete** (the user's design, 2026-11-13): a dataset the store holds all of says **Complete** (a green tick, read and not pressed) and has no
  Expand, and one whose years are all held says so (`all years`, `all decades` for WOA23 temperature/salinity, `all months` for WOA23's monthly climatologies) in what is held. `store_view._stored` works it out from the index alone (no file read; `store_view.complete` is the same for the server): each unit (a server file,
  `url` from `data_store.pieces`; or a year, for `BY_YEAR`) must be held, by a piece whose `box` contains the dataset's domain (`data_store.GLOBAL`, or
  `data_store.DOMAINS` for NSBC, its grid's outer cell centres) and, for WOA23, with `levels == "all"`. A 1° global fetch is `box == GLOBAL` (`_widen`). Units:
  `find_recipe`'s files (every decade's for WOA23 T/S; OCCCI's 1998-2024 list), or for `BY_YEAR` every year of the catalogue `range`, an open end being
  **last year** (`_last_full_year`; the year now is never kept), from 1982 for OISST (`_FIRST_KEPT`: 1981 has 4 months). Kept-whole datasets (GLODAPv3, Hansell,
  and the plain files SOCAT, MPI-SOM, COPEPOD, GLODAP) are complete once held. **ICES and WOD are never complete** (`LIVE`: past years keep gaining data). Complete rows are
  "complete" and cannot be picked in Add to the datastore, and `App.store_expand` refuses a request of complete datasets alone.
- **Complete means no download, for any model area** (2026-11-16, a global model re-downloaded NSBC that the page called Complete): the lookup
  (`gridded`'s `_covering`) needs the held piece's box to contain the model's box, but the page needs only the dataset's `DOMAINS`. So `gridded` cuts the
  model's box to the dataset's domain first (`within_domain`; a box not over the domain at all is the domain), and a global model, or one partly outside NSBC, is
  served by a piece that has the domain. A new dataset with a limited area needs an entry in `DOMAINS`. `tests/test_data_store.py`'s
  `TestCompleteMeansNothingIsDownloaded` holds every gridded recipe in the catalogue as the page counts it complete and checks five model areas take it from the store.
- **`snap` is forgiving at the globe's edge, and says when the store is bypassed**: a coordinate within `EDGE_TOLERANCE` (1e-3 degrees) past ±180/±90
  (float32 gives 90.000008) is the edge. A box `snap` still cannot keep (NaN, a degree out) makes `gridded` and `ices` skip the store, and `bypassed` says so once
  in a banner, as the data is then downloaded and not kept.


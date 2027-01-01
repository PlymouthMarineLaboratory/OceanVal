# The oceanval command and its browser windows

Moved out of `CLAUDE.md` to keep it short. The core rules stay there.

### The `oceanval` command and its browser windows

- **No CDO, no window** (the user's rule, 2026-12-24): `main()` stops with `NO_CDO` (`sys.exit`, status 1) when `shutil.which("cdo")`
  finds none, after the arguments are read (so `--help` works) and before anything starts. Without CDO nctoolkit gives every
  file an empty variable list, so a matchup failed at "Identifying files that meet criteria" with no reason given.
  `tests/test_app.py::test_the_command_stops_with_a_message_when_cdo_is_not_installed`.
- `oceanval/app.py` is the `oceanval`/`OceanVal` console script (also `python -m oceanval`; `setup.py` defines
  `OceanVal` only where file names are case sensitive, as on macOS/Windows the two are one file and pip
  failed to upgrade over them): a
  127.0.0.1 server with a token, whose page (`data/oceanval_app.html`) opens on a landing
  page (view `home`, six tiles, three by two (`.choices.is-side`): View simulation output (action and view `viewer_menu`: two tiles, **netCDF files** = `viewer` and **Existing validation** = `matchups_menu`, see [tools-and-viewer.md](tools-and-viewer.md)), Analyze simulations, Validate, View the observational datastore (bottom left, action and view `datastore`: two tiles, `store_maps` and `store_points`, see [data-store.md](data-store.md); `App.open_store`), Simulation monitor (action `monitor`, see [monitor.md](monitor.md)), Tools & checks (see above)) - Analyze simulations (action `analyze_menu`, view `analyze_menu`: two tiles with no subtitles, **Analyze one simulation** = `analyze` and **Analyze and compare up to 5 simulations** = `simcompare` (see above); Back from either's first step returns to that menu, and from the menu to `home`) and Validate, which leads to the validation page
  (view `start`) for choosing matchup+validate / matchup only / validate, the simulation (live-checked via `/api/probe`),
  the create_recipes window, and a progress panel for the run (its console is shown only if the run fails).
- **The model type step** (view `model_type`, the user's design, 2026-11-30): "Which type of model are you working with?", two
  title-only tiles (`#model-physics`, `#model-bgc`, the own data question's layout; the user asked for no subtext), posted to
  `/api/model_type` → `App.choose_model_type`. It comes after the landing page's Analyze tile (then `analyze_menu`) and after
  Validate's two matchup tiles (then `setup`), never for validate-existing, compare or register (`_model_type_for` says which,
  for Back: `model_type` → `home` or `start`; `analyze_menu` and a matchup's `setup` → `model_type`). `App.model_type`
  (`state.model_type`) is kept until Restart, shown as "Your answer before" on Back. What it changes is in
  `oceanval/model_types.py`: for `"physics"`, `recipe_rows(model_type=)` (via `_create_recipes(model_type=)` and the window's
  context) drops the variables of biogeochemistry, but one the user's own data is for; `analysis_forms.shown_presets` filters
  the presets as the page state is sent (so a type changed with Back needs no re-read); the phenology and community tiles and
  `#av-community` are hidden, `analyze_option`/`_community_section` refuse them, and `_drop_biogeochemistry` unchooses them
  when the answer becomes physics. A new built-in variable must be put in `PHYSICS_VARIABLES` or `BIOGEOCHEMISTRY_VARIABLES`
  (`tests/test_model_types.py` fails otherwise).
- **Whether a browser is opened** is `recipes_gui._can_open_browser`: `OCEANVAL_BROWSER` 1/0 decides if set; else `BROWSER` (VS Code's
  helper) opens; **over SSH nothing else does**, as `DISPLAY` is then an X11 forward (MobaXterm sets one) and the browser would open on the
  remote machine; else a display, macOS or Windows. `oceanval --no-browser` sets `OCEANVAL_BROWSER=0` in `os.environ`, so `app_child`
  (which reads the same function for the reports it opens) obeys it. When none is opened the link and `remote_hint` (`ssh -L`) are printed.
- **Files are never left out unasked**, except the last file of a stream that a running simulation is still writing (2026-12-11,
  see matching-and-recipes.md, "Files still being written"). No code drops a file for having "restart" in its name: `create_recipes.simulation_paths`
  (Analyze, Compare, the window's live check and the output years), `_has_nc`, `model_check` and `matchall` leave that to `exclude`/`require`.
  **Every window's Skip file names containing list starts with `restart` and `spinup`** (the user's rule, 2026-11-10, reversing the
  2026-10-30 empty start): Validate, Analyze and View (`default_setup_form`), each Compare row (`sim_compare_forms.blank_sim`), the bank
  pop-out (`#bank-exclude`, when the simulation has no info yet) and the recipes window (`recipes_gui.default_form`). The words are removed
  with the × beside them. The Python API is unchanged: `matchup(exclude=[])` and `analyze(exclude=None)` still skip nothing by default, so
  `"restart"` must not be added to an `exclude` default there. `tests/test_app.py::test_the_files_skipped_start_as_they_should_in_a_browser` checks the windows. A Compare row is unused when all its boxes are empty (`sim_compare_forms.row_is_blank`, `scRowEmpty`).
- **The live check names the files still being written** (`probe`'s `unfinished`, kept with the listing by `_simulation_listing`),
  in amber under the file count (`unfinishedLine`); the counts are without them. No control: `skip_unfinished=False` in a script reads them.
  The visualizer leaves none out when 10 files or fewer are found (`unfinished.FEW`, 2026-12-29).
- **The live file check shows "Finding files"** (a spinner, `.is-finding`) from the edit of the directory, depth or filter boxes until the
  `/api/probe` answer is in: `probePending` in `askProbe` (the badge `#ndown-found`, Validate/Matchup/Analyze) and `scSims.pending[n]` in
  `scAskProbe` (`#sc-m-n`). The check's number is taken at the edit, so an earlier answer still on its way is dropped, and the last count is not
  shown meanwhile. Any new probed box must go through these.
- **Closing the browser quits the command, but a quiet window never stops a run** (the user's rule, 2026-10-25: Safari froze
  a tab in the background and the Analyze run was killed). `App._watch` drops a page silent for `PAGE_TIMEOUT` (15 s), or
  `HIDDEN_PAGE_TIMEOUT` (30 min) for one that said its tab is hidden (`OceanValGUI.tellVisibility`, a keepalive POST to
  `/api/visibility` on `visibilitychange` → `App.page_visibility`); **a closing tab says it is hidden first** (Chromium), so `tellVisibility` also posts `closing` on `pagehide`
  (not when `persisted`), which `page_visibility` gives only `CLOSING_PAGE_TIMEOUT` (4 s) and which a later "hidden" does not undo
  (without it, closing the browser left the command running for 30 min); with every page gone it quits only when not `_busy()`
  (status `starting`/`running`, which `_run_finished` keeps through a matchup's hand-over to its report run), otherwise it
  prints the window's link to the terminal once and quits when the run is over. `poll()` skips its 150 ms wait while hidden.
- **Masking part of the domain** (`oceanval/domain_mask.py`): `matchup(domain_mask=path)` (in `MATCHUP_SETTINGS`), a netCDF file of
  one variable at one time step (and level), 1 in the cells wanted, 0 or missing elsewhere (`inspect` refuses anything else, before any
  work). Once the matchups are confirmed `keep` writes it cleaned (1 and missing, explicit `_FillValue`) as
  `oceanval_matchups/domain_mask.nc` → `session_info["domain_mask"] = {"path", "method": "nn"}`, applied by
  `domain_mask.mask_gridded` (`ds * mask`, after regridding to the mask with crop to its cells, skipped if already on its grid) so the
  matchups end on the file's grid, and `domain_mask.mask_points` (nearest neighbour always, `REMAP_EXTRAPOLATE=off` so a point beyond the mask's grid is dropped, then merged on lon/lat rounded to 5 decimals). In the window it is asked with the other matchup boxes (`#v-group-domain-mask`, `#row-f-domain-mask`; boxes `domain_mask` "yes"/"no", **No to start**, and `domain_mask_path`),
  checked and drawn as it is typed (`domainMaskQuestion` in the page, `POST /api/domain_mask` → `App.domain_mask_map`), and
  `check_domain_mask` puts the user's own file into `matchup` (so into `_run_output` and the script; None for No).
- create_recipes runs in a thread of the app; `recipes_gui.hosted_by(app)` makes its window
  one of the app's pages (`/recipes/`) instead of a server of its own. Matchup/validate run in a
  separate process (`oceanval/app_child.py`) whose stdout is the console.
- **The years a validation can choose** come from the files' time axes, never names (`oceanval/output_years.py`):
  `App.probe` (validate actions, view `setup`) starts `App._read_output_years`, an `output_years.Reading` that runs
  the module **as a script by path** (`python -I`, importing no OceanVal: the package import takes 2.6 s) and keeps the
  answer in `.oceanvalcache` (`user_cache.output_years`, stamped with `output_years.RULE` + the files' count/size/mtime;
  bump `RULE` when the answer for the same files changes). Only the main output counts: streams with at least
  `max(2, largest/10)` files (all, if every stream is one file); a post-processed one-off running past the output
  (1985–2022 beside 1981–2017 in the user's MIZER run) is left out unread. Per counted stream: first/last by natural name
  order and by mtime, then 30 random files as a check, a full read if one is outside. h5py reads only the time variable
  (4x faster than netCDF4, which reads every variable's metadata on open; netCDF4 for netCDF-3), shared over a spawn pool
  of 4 only when run as the script (a worker of `oceanval.output_years` would import the package). `show_recipes`
  waits for it (`OUTPUT_YEARS_WAIT`) and passes `context["output_years"]`: the recipes window's First/Last boxes get
  those years as their list (`withChoices`) and placeholders; any year can still be typed (the years found can be
  wrong), one outside them is only warned about. The setup page shows no years for validate; the `preparing` view
  is a centred box ("Finding key information about your simulation", `renderPrepare`) with no page title, whose
  tracker says "Found output for the years …" once read. The same box, with only "Identifying files that meet criteria. Please wait!",
  is the `running` view while matchup finds the files (`run.identifying`, no question yet): no page title, text or code.
- **The grid of the matchups** (`#progress-grid`, `renderMatchupGrid`): matchup tells the window of each matchup through
  `prompts.tell` (nothing at a terminal; `app_child.PROGRESS_MARKER` lines, which `Run._take` passes to `App._matchup_news`,
  never the console): `matchall._matchups_news` lists them first, then `matchall._Told` says each is `matching`/`made`/`not_made`
  (gridded through `gridded_matchup(on_matching=, on_failed=)`), keyed by `live.matchup_key`, then `matchups_finished`.
  The interim report's `status.json` gives each page by the same key (`included`, `building_key`, `added`, `failed`).
  `state()["run"]["progress"]` is kept through the report run after it. **The grid is timed**: a Time column beside Matchup (counting
  up while it is `matching`, its time as it ended after, blank for one told `made` without being started) and a "Time elapsed" row
  under it (the matchup run plus the report run, not the wait between them). The times are taken by `App._matchup_news` as the news
  arrives (`started`/`took`/`banked`/`since` on `matchup_progress`; `_run_finished` stops the clock, `start_run` of the validate run
  resumes it), never in the child; `App._clock` is the one clock (tests patch it, never `time.monotonic`). The page is sent seconds as of
  each state (`item["seconds"]`, `progress["elapsed"]`/`["running"]`) and counts on from there itself (`setClock`/`tickClocks`,
  `performance.now()`), as a state is only sent when something changes. The run's output (`#run`) is shown **only when a
  run fails** (the user's rule), and **the command that runs (`python analysis.py`) is never shown**: not as a label on the
  progress panel or the output's header, nor echoed as `$ ...` in the console (the user's rule: it is of no interest to them;
  `start_run`'s `label` is kept but not displayed). Only the two pages that tell the user how to run a script they chose
  to save, not run, show one (the window's script-saved view, create_recipes' "Script written" page); the interim report's card (`#interim`) is above the grid. **Model extraction** (the column
  before Matchup, which still covers the whole matchup) is how many of a matchup's model files have been read, news
  `{"kind": "extraction", key, total, done, finished}` (`cdo_watch.news`; `App._matchup_news` keeps counts from going down and clears
  them when a matchup is started again). Point matchups count in their own loop over the files (`_Told.files`, at most a count a second,
  but always the first and last). A gridded matchup's files are all read in nctoolkit (`ds_model.merge("time")`), which says nothing,
  so `_Told.reading` (`gridded_matchup(reading=)`) runs **`oceanval/cdo_watch.py`**, a process of its own, run as a script by path
  and importing no OceanVal code. Every 0.5 s it lists the matchup's descendant processes (psutil) and counts the files whose CDO run
  has been seen and has ended: never more than were read, and files read faster than that may be missed until the end. It writes its
  counts straight to the shared stdout, one `os.write` per line. It is not a thread because nctoolkit forks its pool meanwhile. It runs
  only in a window (`prompts.news_marker()`, which `told_by(teller, marker)` sets in `app_child`). Do not count them by patching
  nctoolkit's tqdm, by running the files in batches, or by a callback in nctoolkit (the user ruled these out as unreliable, or as changing
  too much). **Observation extraction** (between Model extraction and Matchup) says only whether a matchup's
  observations are being read or downloaded, or have been, with no count (the user's choice): news `{"kind": "observations", key,
  state: "reading" | "read"}` from `_Told.observing`/`observed`. A point matchup's span is the making of its dataframe in
  `point_match` (the ICES download or the csv files, then the year/month/day clean-up), before its model files; a gridded
  matchup's is `gridded_matchup(on_observing=, on_observed=)`, from "Read in the monthly observational data" (after the model's
  `merge`) to the `ds_obs.run()` after the observations' merge, before they are cut to the surface and regridded. At ≤860px the
  grid is made smaller so every column stays in sight. **A data server that is down** (`oceanval/server_trouble.py`): `answer_of` finds a 5xx/429 in an error (urllib/requests
  status, or the server's HTML page CDO gives back, e.g. NOAA's `<title>503 Service Unavailable</title>`); `gridded.record_gridded_failure`
  (and matchall around the ICES download) tells the window news `{"kind": "server_trouble", key, title, host, server, status, reason}`
  as the matchup fails. `App._server_trouble_news` keeps it by host in `App.server_trouble` (`state()["run"]["server_trouble"]`; a
  matchup made later is taken off, kept through the report run like the grid), and the page shows it in `#server-trouble`, the top of the
  footer `#bar`, rendered on every state (`renderServerTrouble`, not in `renderBar`'s cache); × hides it until it changes. Note that `str.splitlines()` splits at the markers' `\x1e`. In the app the recipes window does not ask for the cores
  (its box is hidden, `show_recipes` sets `form["cores"] = "1"` for the draft): they are asked, with no default, on the
  report options ("One last thing...") or, for Match up only, on the output step.
- A multiprocessing Manager is made with `matchall._manager()`, when it is needed, never at import: its server is a
  process of its own that only its parent stops, so one made by a window that crashed ran for ever (`_manager`'s server
  exits once its parent is gone). `matchall.session_warnings` is made by `_session_warnings()` before a pool is forked.
- Every question OceanVal asks goes through `oceanval/prompts.py` (`ask`, `interactive`,
  `answered_by`) — never call `input()`/`isatty()` directly, or the window can't answer it. In
  the child process a question is a `QUESTION_MARKER` line on stdout, answered on stdin.
- **Back is an arrow at the top, left of Restart** (the user's design, 2026-11-05; `#back-open`, `mountChrome(back=)` and `OceanValGUI.setBack` in
  `data/gui.js`; in the recipes window too, where it stands for the footer's `#cancel` while hosted by the app, which hides that button; the
  standalone `create_recipes()` window keeps its Cancel and has no arrow). **No view has a Back button in the bottom bar any more**: `renderBar` makes
  each view's Back with `backTo(handler, props)`, which registers it for the arrow (keeping each handler and what it sends as before), and a view that
  registers none leaves the arrow **greyed out** (a real `disabled`), the first page's too. A new step with a Back must call `backTo`. The bar is hidden
  where Back was its only button. **The header is sticky** (`.masthead`), and `--masthead-h` (kept by `keepMastheadHeight`) is its height: anything else
  that sticks to the top of the page sits below it (`.vw-side`, the recipes table's head). Tests click `#back-open`.
- **Restart** (the circular arrow beside Back, `mountChrome(restart=)` in `data/gui.js`, in the recipes window too) asks in a small pop-out
  to the right of the button (`#restart-confirm`: no text, only the Cancel and Restart buttons, Cancel the default; a clear layer,
  no backdrop, so a click outside closes it), then posts `/api/restart_all` →
  `App.reset`, which goes to `home` from **any** view with everything entered forgotten (forms, own data, recipes/units state, the run,
  the draft script folder, Analyze/Compare state); the page then reloads, so its own objects are fresh. Kept: `settings`, `leftovers`,
  `.oceanvalrc` recipes, `.oceanvalcache`, `version`. A run is stopped, and threads of the steps still going (`_prepare`,
  `_recipes_window`, `_units_step`, `_ask_in_window`, the Analyze/Compare reads) find theirs is over by `App._reset_count` or by their
  generation counters, which `reset` bumps: **a new thread that sets `view` after waiting must check them**. **Start again**
  (the button on `finished`/`script_saved`) is the same: it posts `/api/restart_all` and reloads, so nothing of the run just
  finished is kept (the user's rule, 2026-10-25; there is no separate `restart()`).
- **Light or dark** (the user's choice, 2026-12-24; the rule is in CLAUDE.md): `mountChrome({appearance: {save}})` puts the
  grey pill `#appearance-toggle` in the header before `.meta` (`mountAppearance` in `gui.js`; `setAppearance` flips
  `data-theme` and the label). It changes the page at once and then saves; a save that fails puts the page back and says so in
  a toast. The app saves with `POST api/settings {"settings": {"appearance": ...}}` (the `create_recipes` page hosted by the
  app with `../api/settings`); the standalone `create_recipes()` window, which has no settings of its own, with `POST
  /appearance` on its own server (`recipes_gui._Handler`). The app page's `render` takes the appearance from
  `state.user_settings.values`, so every open tab follows, but not while its own save is in flight (`savingAppearance`), so
  an older state cannot flip it back. Pages are drawn dark from the start by `recipes_gui.render_page`, which reads the
  setting, so a new session opens as the last one was left.
- **Preferences and About are pages of Tools & checks** (the user's design, 2026-11-05: the gear and the **i** are gone from the header, in the standalone `create_recipes()` window too, whose `/settings`/`/data_store_check` handlers and
  `user_settings`/`datasets` state went with them; `OceanValGUI.mountChrome` is only Back and Restart). They are Tools & info's second and third tiles (`#help-preferences`, `#help-about`; Tools & info has three tiles in a row since the data store's went to the landing page, 2026-12-27: bank, Preferences, About, the layout `#view-help .choices.is-four` has in `oceanval_app.html`; View previous work, the fifth, was taken out with the history of work on 2026-12-23), views `preferences` and `about` (`App.choose`, valid only from `help`, and `preferences` from `datastore` too, when no store is set; Back → where it was opened from, `_preferences_from`; sections `#view-preferences`, `#view-about`, filled by `fillPreferences`/`fillAbout` in `enterView`). **Preferences**:
  Apply saves (`POST api/settings`, a toast, the page stays) and Back leaves unsaved changes; the data store check is `api/data_store_check`. **There is no demo** (removed on the user's request, 2026-11-06: the Validate page's Try a demo tile, its views, `/api/demo_*`, `check_output(demo_dir=)`, `out_dir_is_demo` and its tests): `user_settings.RETIRED` names `show_demo`, which `load()` ignores and `save()` takes out of the file; never bring a demo or its setting back without asking. **About** shows the version as `oceanval.__version__`, which is the
  installed package's metadata and so comes from `setup.py`'s `version=`. Never type the number in the page or app.py.
  Its dataset table (`app.BUILTIN_DATASETS`, gridded and point together, `#info-datasets`) is built from the built-in catalogues, not the user's recipes. Columns: Variable, Type (Gridded/Point), Region, Dataset, Water-column, Units. `fillAbout` sorts it by variable (gridded before point within one); each variable's rows share a band (`is-band-a`/`is-band-b`, the second on `--bg-alt`), and the band alternates from one variable to the next; the first row of each variable has a solid 2px line above it (`is-group-start`) (the user's request, 2026-11-16).
  It ends with a credit (`.info__credit`): the PML logo and "Developed by the Environmental Intelligence group at Plymouth Marine Laboratory" (as the website's footer), then "Released under the GNU GPLv3 license." and a GPLv3 badge. The logo is a `data:` URI that `recipes_gui.render_page` puts in for `__OCEANVAL_PML_LOGO__` in `gui.js` (`OceanValGUI.PML_LOGO`, set as the `<img>`'s `src`).
- **The browser never offers what was typed before** (the user's rule, 2026-10-30): every typed box has `autocomplete="oceanval-none"` (Chrome ignores `off` on boxes that look like address or name fields: the viewer's "first" box offered saved addresses, 2026-11-11; `el()` in `gui.js` defaults it),
  in the markup and, for boxes the pages make later, by the guard at the end of `data/gui.js` (`forget`, a `MutationObserver`
  and `focusin`). Never `chrome-off`, which Chrome ignores. Only the simulation directories are remembered, by OceanVal
  itself (`.oceanvalcache`). Chrome's list of earlier entries is keyed on the box's `name` (a list of old years appeared under
  "Last year", 2026-11-11), so every typed box is also given a name that is new on each page load (`unremembered()` in
  `gui.js`, called from `el()` and `forget()`; it replaces the fixed `name=` of the markup, and radios/checkboxes keep theirs
  as they group). Never read a typed box by its `name`. That name always starts `ov-search-`: Safari ignores `autocomplete` and
  offers the address book (Contacts AutoFill) in boxes whose label, id or placeholder holds words such as "address", "name" or
  "first" (the viewer's "…file path or web address…" box, 2026-12-23), but never in a box it takes for a search box, which
  "search" in the name makes it. `tests/test_no_browser_memory.py` checks both windows.
- **A box that must be given is outlined in red while it is empty** (the user's rule, 2026-10-31; the red outline replaced the visible Required
  tags, eeab79f): the tags (`.own-req`, `.year-required`) stay in the markup, hidden by `gui.css`, so `syncRequired` still finds the boxes they ask
  for. `OceanValGUI.syncRequired` (`gui.js`; on input/change/click, DOM mutations and a 300 ms interval, as a script's `.value =` fires no event)
  adds `is-needed` (a 4px `--red` border, `fieldset.is-needed` an outline) to each such box while it is empty and takes it off once it is filled; it
  also toggles `is-satisfied` on the tag (and its `.own-field`) and `is-filled` on the boxes of the Analyze pop-outs and own-data fields; the page's
  own `hidden`/`is-required` are untouched. Only `syncRequired` writes `is-needed`: a page that adds it itself loses it on the next sync. The outline
  is only a cue and blocks nothing.
  The box is found from the tag (`data-required-for` ids, the label's `for`, the one box in its label/row/field, a legend's fieldset); a tag
  in a table head covers the columns it spans (`data-required-tick`: each ticked row has a layer; `data-required-any`: some row is ticked;
  otherwise every ticked row has the boxes filled). A new Required tag needs no code if it sits in the label/row/legend of its box.
  A box with **`data-check-needed`** needs no tag: it is outlined the same way while empty. The units step sets it on the Multiply by and Add
  boxes of a row OceanVal could not check (`check.status` `unknown`, or `formula`, whose units it only assumes; `unitsRow`), so the user has to look
  at it and type a number (1 and 0 if the units are the same). The confirm tick still gates Continue; the outline does not.
- **A choice among boxes must be unmistakable**: the chosen one is filled with the accent colour (or tinted, with a thick
  accent border), bold and a little bigger. Radio rows (`.ptr-mode`, `.prefs__use`, `.reg-where label`) are
  styled together at the end of `data/gui.css`; `.segmented` (the domain picker), `.choice.is-chosen` and the
  existing matchups' ticks are in `oceanval_app.html`. A new pick-one control must use or extend these, with tokens only.
- **The window's pop-out words** (the user's rule, 2026-11-06): the Analyze pop-outs have a one-sentence intro each (`KIND_INTROS`, the static
  intros of `#phen-dialog`/`#chg-dialog`/`#trans-dialog`), no "Marked Required is what has to be given" legend and no "Tick at least one"
  (the layer columns' tag is just "Required"; Confirm stays disabled until a variable is ticked, with no message). The compatibility check's
  page is one paragraph. "Only file names are checked, not directories." is said nowhere in the window.
- **The file filters** (the user's rules, 2026-11-10): every "Skip file names containing" and "Only include file names containing" pair is a word list, built by `OceanValGUI.wordFilters(host)` from `<div class="word-filters" data-skip="ID" data-only="ID">` (`buildWordFilters()` builds every host at load). The store inputs keep their ids (`#f-exclude`, `#sc-exclude_1..5`, `#review-exclude`, `#bank-exclude`, the recipes window's `#s-exclude`; `#s-require` etc.): a hidden input holding the words separated by spaces, written by the list. Words are typed and added with Enter, and each shows below with an × to remove it. Every window's Skip list starts with `restart` and `spinup` (`app.default_setup_form`, `sim_compare_forms.blank_sim`, `recipes_gui.default_form`); a new filter pair must use `wordFilters`, not a text box. Compare's
  filters are always shown (no "Only use some of the files" expander). **View the files in a random subdirectory** is a button
  (`.btn--sample`) right of the file count in the `.ndown-row` (setup page `#view-files`, bank info `#bank-info-view`), and
  `App.sample_files(exclude=, require=)` lists only the files the filters let through (`filtered_out` when none do). The viewer's
  THREDDS tick (`#row-f-thredds`, `refreshThredds`) is shown only while the simulation box holds a web address. Every Browse… button
  (`[data-browse]`) is a grey pill like any secondary button (`gui.css`).
- **The map of the total depth** (the user's request, 2026-12-31; `oceanval/depth_map.py`): how OceanVal has the cell
  thickness (NEMO's, found; ROMS and CROCO's and raw FVCOM's, worked out) is said on **a page of its own** (the user's choice, 2026-12-31: not at the top of
  another page), with a map of the depth that gives drawn on it, to be checked. It is the first page of Analyze's and Compare's options step (`#ao-page-0`,
  `analyzePage.number` 0, `modelNote()`), before the analyses, and the first of the recipes window (`page-model`), before the gridded datasets. Other output
  has no such page, and output whose thickness was not found has the page with no map. Continue does not wait for the map, and coming back from the run or the
  units is to the page left, not to it. A pop-out's thickness box still has the sentence under it, with no map. ROMS's is `roms.total_depth`, the layers matchups use added up (so a wrong layer shows); FVCOM's is `fvcom.total_depth`, `h` + `zeta`
  on its mesh. Both are at the file's first time, and say so if there is no `zeta`.
  NEMO's (2026-12-31) is `nemo.total_depth`, the thickness found added up over the cells of water alone, as `e3t` can have values on land and below the
  sea bed (AMM7's does): a mesh file's own mask, else `nemo.water_in`, the output's salinity or temperature (missing or exactly 0, as `matchall._wet_cells`
  has it), else another variable (missing only: a nitrate of 0 is water). There is none for a thickness of the user's own.
  `depth_map.sources` gives the file of each simulation (kept in `analyze_depths`, the recipes window's `context["depth_map"]`), so **the
  page never sends a path**: `POST /api/analyze_depth_map` sends a simulation's name, `recipes/depth_map` nothing. The map is made in a
  process of its own, as nctoolkit reads netCDF there without the window's lock, and is kept until its file changes. `OceanValGUI.depthMapPanel`
  (`gui.js`) draws it for both, and is closed when the page is left; the recipes window loads Bokeh from `/bokeh.min.js` only for it.
  `tests/test_depth_map.py`.
- **The "directories down" boxes** (`#f-ndown`, shared by Matchup, Validate and Analyze, and `#sc-ndown_1`..`5` of Compare
  simulations) are `depthBox`es: `withChoices` boxes whose arrow lists 0 to 5 ("0 in the directory itself", "1 directory
  down", ...), and any whole number, 0 or more, can still be typed. A new box asking for a depth must be made with `depthBox`.
  A list wider than its box is moved in from the window's edge, and a blank box has none of its list chosen.
  **A blank box is filled from the folders' layout** (`create_recipes.folder_layout`, in `/api/probe`'s `layout`: `{pattern, ndown}`
  whatever depth is typed): a year directory with all of `01`..`12` and `.nc` files (`YYYY/MM/**.nc`, 2), the twelve months in the
  directory (`MM/*.nc`, 1), or no subdirectories and `.nc` files (`*.nc`, 0). It is only a few `scandir`s (NFS). The fill is bold
  (`is-detected` on a `.is-depth` box: ordinary colours, never amber, the user's rule, 2026-10-31). No pop-out tells it (the pop-out was
  removed, 2026-11-10, on every window: Visualize, Analyze, Validate, Compare simulations and the bank). `autoNdown` (setup) and `scSims.auto[n]`
  (Compare) say whether the value is OceanVal's; typing or picking sets the flag off and the value is the user's for good, and a directory without
  a layout empties a value OceanVal filled. The tests' `browser` fixture dismisses the Validate intro on every page
  (`DISMISS_POP_OUTS`) unless the test sets `window.__keepValidateIntro`. The probe is asked again once it fills, to count the files.
- Both windows inline `data/gui.css` and `data/gui.js` (shared look and helpers, including
  `OceanValGUI.variableBox`, the box that opens the pop-out of the model's variables) via
  `recipes_gui.render_page`. The browser tests (`browser` fixture in `tests/conftest.py`) skip
  where playwright/Chromium is missing, as in CI (`pip install playwright && python -m playwright install chromium` runs them).


## The report's contents (`view-validate`, after the options)

The report options (`validate` and `report_options`, `#validate-form`) are the first of several pages of one view (`reportPage.index`,
`reportPages()`, `renderReportPage` in `oceanval_app.html`; Back steps back through them through `backTo`, and an answer on the two questions goes straight on to the next page (no Continue there; No to customizing is the last page, so its button builds the report), and a page of the view
has the view's bar): **"How detailed do you want the validation report to be?"** (`#v-page-customize`, three `.choice` tiles: Concise, `concise=True`, the
report from before the newer figures (`release_figures.detailed_only`); Detailed (`customize` "no"), `concise=False`, every figure; Customize ("yes"). Concise and Detailed are the last page), then, with Customize, **"Do you want to customize the output variable by variable?"**
(`#v-page-each`), then boxes (`#v-page-items`): one page for every dataset (`omit_all`, a list) or one for each ticked matchup and then
the summary (`omit_each`, by matchup key and `"summary"`). The catalogue is `report_items.as_json()`, sent as `state.validate.report_items`;
each box is a `.choice.report-item` with its place in the report at its left (`.report-item__num`, 1… in each group, in `report_items.ITEMS`
order, which is the page's order), a `.report-item__remove` (× at the top right, which becomes "+" and greys the box out) and a
`.report-item__example` (a picture, bottom right) that opens `#figure-dialog` with an example drawn from made-up data:
`GET /api/validate/example?item=` → `oceanval/report_examples.example` (the report's own plotting code on arrays made in memory, nothing
on disk; drawn once per session, one at a time under its `_LOCK`; `tests/test_report_examples.py` draws each once). **Map it**
(`#v-subregions-map`, shown once a set is chosen or a file's path typed) opens the same pop-out with `GET /api/regions/map` →
`App.regions_map` → `regions.panel_map` (the file read whole with xarray under `netcdf_lock.LOCK`, drawn with cartopy: nctoolkit's
`panel_plot` took 16 s).
**The required questions first (2026-12-07).** When the cores are asked (`coresAsked()`: report_options before matching), `reportPages()` starts with a `required` page: the same `#validate-form`, its `data-part` set by `renderReportPage` to `required` (`.part-required`: cores, figure code) or `rest` (`.part-rest`: missing values, `#v-options`, domain mask); the CSS hides the other part. Continue on it waits on those two only; a server error on one of them returns to it (`reportErrors`). Tests: `pick_cores` goes on past it.
**Pages after the options (2026-12-07).** `reportPages()` puts, between the options and "How detailed…", only those that apply:
`depth_bins` (`#v-page-depth-bins`, a ticked point matchup through the water column, not stratification: `option_profiles.options_for`;
before matching, `state.report.vertical`), `map_depths` (`#v-page-map-depths`, a row per gridded variable through the water column,
`report.map_depth_variables` before matching) and `transects` (`#v-page-transects`, any ticked gridded matchup). `#v-none-selected`
("None selected", left of Continue) shows on the last two when nothing will be drawn. **Maps at depth**: `form.map_depths` is
`{variable: [depth as typed]}`, each added with Enter as the word lists are; `check_map_depths_rows` passes only rows changed from
`depths.MAP_DEPTH_DEFAULTS`, an empty row as `[]`; **Remove all depths** empties them, and the `depth_maps` tile is then not offered.
**Transects**: `form.sections` (None until changed: validate's default, the Equator and 155°W for a global run through the water column;
else the keys ticked) and `form.transects` (rows of four boxes). `check_transect_rows` checks each row as `check_transect_boxes` did
(`errors["transects"] = "Transect N: …"`) and gives `[*sections, *{"start","end"}]`, `False` for none, or None for the default. The
named sections are offered only for a global run (`report.global_model` from `domain_detect.is_global` before matching;
`matchups_global` for made matchups: a gridded file's longitudes go round). Their maps are SVG drawn in the page (`sectionMapSvg`, no
server call), the land one `<path id="smap-land">` inlined from `data/land_path.txt` (`scripts/make_land_path.py`; no coastlines);
**Map it** draws the user's own lines with cartopy (`GET /api/transects/map?lines=` → `App.transect_map` → `transects.plot_lines`).
Both questions are required: the server's `check_customize` refuses them unanswered (`DEFAULT_CUSTOMIZE`, which the tests' autouse fixture
`customize_question_answered` sets to "no"; mark a test `customize_question` to meet it empty), and `.report-question.needs-answer` boxes them
in red. `concise=True` leaves out `release_figures.detailed_only()` (every figure not in `release_figures.ALWAYS`) through `report_items.with_ids`, in `validate()` and the interim report (`live.py`). Which boxes a page has comes from what the server says each matchup can show (`items`, from `oceanval/option_profiles.py`: a built-in variable and
dataset know their months, total and depth) and the options typed (`itemApplies`); a seasonal box says it needs more than one month only for the
user's own data, whose months are not known until matched up. The box of many years (`hovmoller_years`, condition `series`) is only for a
matchup of more than one year (`option_profiles._many_years`): by the `years` matchup's question gives a gridded matchup
(`matchall`: the run's start and end within the dataset's own), or else by the time steps of its surface file (`times`, read from the header by `annotate`;
more than 12, as `chunk_zonal` asks); if neither is known it is shown. The report options page likewise shows a group (subregions, fixed scale) or a page of
its own (depth bins, maps at depth, transects) only if a ticked matchup's `options` has it.
**Staging a release: `oceanval/release_figures.csv`** (Kind, Figure name = the item id, In release Y/N; one row per `report_items.ITEMS`
id, checked by `release_figures.problems()` and `tests/test_release_figures.py`). An N figure is not offered (`REPORT_ITEMS` in `app.py` and
`option_profiles.items_for` leave it out) and `app._with_unreleased` adds it to the `omit` the window gives `validate()`, so it is not drawn;
`validate(omit=)` called from a script is unchanged. A Y figure is sent with `in_development: true`: its card is amber (`.report-item.is-dev`,
`--amber`/`--amber-bg`) with an "In development" tag and a note above the cards. To release a figure for good, take its row out of the csv and add its id to
`release_figures.ALWAYS` (and to `DETAILED_ONLY` if the concise report should still leave it out, as for `density_scatter`,
`mean_profiles`, the three transect figures, `global_totals`, `depth_maps`, `zonal_lines`, `hovmoller_clim`, `regional_cycle`, `peak_month`, `regional_map`, `regional_table`, `zonal_sections`, `depth_level_table`, `hovmoller_years` and `global_series`).
A row of Kind `variable` (`variable,stratification,Y`, `variable,iron,Y`) stages a whole variable of the catalogues
(`release_figures._variables`, `hidden_variables`). Set to N, the variable is hidden: `create_recipes.released` is false
for it, so `recipe_variables`, `gridded_catalogue`/`point_catalogue`, `point_offered`, `default_selection` and the script
writer leave it out (no window row, nothing ticked, nothing written, not even commented out), `hidden_variables(domain)`
includes it, the Info panel (`app.builtin_datasets`) does not list it, and `in_release()` drops the figures whose
`report_items` condition is the variable (the stratification page, dissolved iron's three figures). It is hidden, not disabled: the raw catalogues
(`RECIPE_CATALOGUE`, `POINT_RECIPE_CATALOGUE`, `RECIPE_VARIABLES`) keep it, so a script naming its recipes still runs, and
the docs and `tests/test_units.py` are not affected.
Tests: `test_customizing_the_output_*_in_a_browser`, `TestValidateChecks`, `tests/test_report_omit.py`, `tests/test_release_figures.py`.

## Required ticks

A tick the user must give (`f-existing_confirmed`, `ao-replace_analysis`) carries `data-check-needed`, so `OceanValGUI.syncRequired`
marks it `is-needed` until it is ticked; `gui.css` boxes the row in bold red, and its label begins "Required: tick to …, or you cannot continue".

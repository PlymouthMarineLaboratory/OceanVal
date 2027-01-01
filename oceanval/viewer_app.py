"""The oceanval window's View simulation output steps, which oceanval.app.App
takes on.

The viewer page (App.view "viewer") shows up to VIEWERS_MOST simulations side
by side, each in a panel (ViewerSlot) with its own setup box: the simulation
(as Analyze's: the same directories-down box, filled in from the folders'
layout, and file filters) and the numbers to treat as missing. A panel goes
through these states (ViewerSlot.view):

    "setup"             no simulation read yet, or being set up again
    "viewer_scanning"   the variables of each file type being read (see
                        oceanval.viewer_catalogue.scan)
    "viewer"            the viewer: the variables, searched, mapped one at a
                        time or summed, at the time, level and colours chosen,
                        while the times of the files are read in the
                        background, in a process of their own

Panel 1 is there from the start; "add" and "remove" (not 1) add and remove the
others. Each asks first what it is to show (ViewerSlot.source): netCDF
files, by its setup box, or a gridded dataset of the observational
datastore (see oceanval.viewer_store), which is named by its key and only read. The landing page's tile asks first what to view (App.view "viewer_menu"):
netCDF files, which is this, or an existing validation (oceanval.matchup_viewer).
Back goes from the viewer to that question, stopping every reading
and keeping each panel's form, for the viewer to start from as it was left.
Nothing is written but the cache of the files' times (see oceanval.viewer_times).

The page asks for each map (/api/viewer/plot), the colour scale of an
animation (/api/viewer/limits) and what the files hold
(/api/viewer/catalogue) as it needs them, each for its panel (a "viewer"
number in the query), and is drawn by BokehJS, which the window serves
(/bokeh.min.js), so that nothing is loaded from elsewhere.

A click on a map asks which plots there can be of the cell under it
(/api/viewer/point), and the page then asks for the one chosen, again and
again until all of it has been read (/api/viewer/point/plot), or says that it
is no longer wanted (/api/viewer/point/close): see oceanval.viewer_point.
"""

import functools
import importlib.util
import json
import math
import os
import threading
import time
import traceback

from oceanval import user_cache, viewer_catalogue, viewer_cells, viewer_linked, viewer_point, viewer_units
from oceanval.viewer_linked_point import LinkedPointSteps

# what a panel can show (ViewerSlot.source): a simulation, or a dataset of the observational datastore
NETCDF, STORE = "netcdf", "store"
# the action of these steps, which the netCDF files tile of the page before them chooses
VIEWER = "viewer"
# the least time, in seconds, between telling the page how many files' times have been read
TIMES_NEWS = 0.5
# the most simulations the viewer shows at once, side by side, each in a panel (see ViewerSlot)
VIEWERS_MOST = 4
# how long, in seconds, a panel waits for its turn to read the times of its files before looking again
TURN_WAIT = 0.2


def default_setup_form():
    """The setup page's boxes for viewing, as they start: the simulation
    step's, and the numbers to treat as missing, as the page's JSON rows of
    [from, to] (see parse_missing)."""
    from oceanval.app import default_setup_form as setup_form

    # the common words for files that are not the output: they start in the Skip list, and can be removed
    return dict(setup_form(), exclude="restart spinup", missing="", thredds="")


def check_setup(form, cwd, find=None):
    """The setup page's boxes as (arguments, errors), as
    oceanval.app.check_setup gives them, without the domain and the years,
    which viewing has no use for, and with "missing", the ranges to treat as
    missing (see parse_missing). A directory with no files to look at is an
    error on the directories down.

    find(arguments), if given, says what the simulation's files are, in place
    of walking its directories: the window passes the live check's listing
    (app.App._simulation_files), which has them already. The files used are
    put in arguments["files"], so the caller need not find them a third
    time."""
    from oceanval.app import _form
    from oceanval.app import check_setup as check
    from oceanval.app import _path

    form = _form(form, default_setup_form())
    # a file is used as it is: checked as its directory, with no directories down
    url = viewer_catalogue.is_url(form["simdir"])
    path = form["simdir"] if url else _path(form["simdir"], cwd) if form["simdir"] else ""
    is_file = bool(path) and (url or os.path.isfile(path))
    # a web address is used as it is, as a file is: checked as the working directory, with none down
    shared = dict(form, simdir=cwd if url else os.path.dirname(path), ndown="0") if is_file else form
    arguments, errors = check(dict(shared, start="0", end="0"), cwd)
    if is_file:
        arguments["simdir"] = path
    elif form["thredds"]:
        errors["simdir"] = "A THREDDS address must start with https:// and end in .nc."
    for name in ("start", "end"):
        arguments.pop(name, None)
        errors.pop(name, None)
    try:
        arguments["missing"] = parse_missing(form["missing"])
    except ValueError as error:
        errors["missing"] = str(error)
    if not errors:
        arguments["files"] = (find or _walk_for)(arguments)
        if not arguments["files"]:
            errors["ndown"] = "There are no netCDF files there to look at."
    return arguments, errors


def _walk_for(arguments):
    """The simulation's files, by walking its directories: what check_setup
    does without a find of its own."""
    return viewer_catalogue.viewer_paths(
        arguments["simdir"], arguments["ndown"], arguments["exclude"], arguments["require"]
    )


def _file_types(paths):
    """How many kinds of file paths hold (see create_recipes._file_pattern),
    which is how many the variables are read from. String work only."""
    from oceanval.create_recipes import _file_pattern

    return len({_file_pattern(path) for path in paths})


def _guess_key(arguments):
    """The simulation a missing value search is of (see viewer_missing_guess),
    from check_setup's arguments: the same words, however they were spaced in
    the boxes, so a reading of these very files is recognised."""
    return (
        arguments["simdir"], int(arguments["ndown"] or 0),
        tuple(arguments["exclude"] or ()), tuple(arguments["require"] or ()),
    )


def parse_names(text):
    """The variables to map, from the page's JSON list of names. Raises
    ValueError, in words for the user, for anything else."""
    try:
        names = json.loads(text or "[]")
        assert isinstance(names, list) and all(isinstance(name, str) for name in names)
    except (ValueError, AssertionError):
        raise ValueError("The variables could not be read.") from None
    return names


def parse_missing(text):
    """The numbers the user says are missing, from the page's JSON: rows of
    [from, to], each a number as text, and to empty for a single number.
    Returns [(low, high), ...]. Rows with nothing in them are ignored.
    Raises ValueError, in words for the user, for anything else."""
    if not text:
        return []
    try:
        rows = json.loads(text)
        assert isinstance(rows, list)
    except (ValueError, AssertionError):
        raise ValueError("The missing values could not be read.") from None
    ranges = []
    for number, row in enumerate(rows, 1):
        parts = [str(part).strip() for part in (list(row) + ["", ""])[:2]]
        if not any(parts):
            continue
        values = []
        for part in parts:
            if part == "":
                values.append(None)
                continue
            try:
                value = float(part)
            except ValueError:
                value = float("nan")
            if not math.isfinite(value):
                raise ValueError(f"Missing value {number}: {part!r} is not a number.")
            values.append(value)
        if values[0] is None:
            raise ValueError(f"Missing value {number}: fill in From, not only To.")
        ranges.append((values[0], values[0] if values[1] is None else values[1]))
    return ranges


def parse_cell(text, about):
    """The cell of the grid the page asks about ({dimension: index}, as JSON),
    of a variable (its about). Raises ValueError, in words for the user, for
    anything else."""
    sizes = dict(zip(about["dims"], about["shape"]))
    try:
        cell = {str(dim): int(index) for dim, index in json.loads(text or "").items()}
        assert cell and all(0 <= index < sizes[dim] for dim, index in cell.items())
    except (ValueError, AssertionError, AttributeError, KeyError, TypeError):
        raise ValueError("The location could not be read.") from None
    return cell


def _number(text):
    try:
        return float(text) if text not in (None, "") else None
    except ValueError:
        return None


def _whole(text):
    """A whole number as text, or None."""
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _answered(reply):
    """What a panel answers the page with: reply(self, slot, found, query), of the panel the query names and what has been
    read of its simulation (a Catalogue), or what went wrong, in words."""
    @functools.wraps(reply)
    def answered(self, query):
        slot = self._viewer_slot_of(query.get("viewer"))
        found = slot.catalogue if slot is not None else None
        if found is None:
            return {"ok": False, "error": "Nothing has been read yet."}
        try:
            return reply(self, slot, found, query)
        except ValueError as error:
            # said in words for the user
            return {"ok": False, "error": str(error)}
        except Exception as error:  # noqa: BLE001 - told to the page
            traceback.print_exc()
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
    return answered


def _installed(*names):
    try:
        return all(importlib.util.find_spec(name) is not None for name in names)
    except (ImportError, ValueError):
        return False


def bokeh_js():
    """The path of BokehJS of the bokeh installed, served to the page so it
    needs no internet."""
    from bokeh.util import paths

    # bokehjsdir before bokeh 3.4
    folder = paths.bokehjs_path() if hasattr(paths, "bokehjs_path") else paths.bokehjsdir()
    return os.path.join(str(folder), "js", "bokeh.min.js")


class ViewerSlot:
    """One panel of the viewer: the simulation it shows, the setup it was
    given, and what is read of its files. The App keeps the panels by their
    numbers (see ViewerSteps._init_viewer)."""

    def __init__(self, number, form=None, source=None, dataset=None):
        self.number = number
        # what it shows, NETCDF or STORE, once the user has said (None: not yet)
        self.source = source
        # the dataset shown, by its key (see store_viewer.StoredGrid), and what the panel is called then
        self.dataset = dataset
        self.title = ""
        # "setup" until the simulation is read (and while it is set up again),
        # then "viewer_scanning", then "viewer"
        self.view = "setup"
        self.form = form if form is not None else default_setup_form()
        # what went wrong reading the simulation, for the panel's setup box
        self.error = None
        # the numbers the user says are missing, as (low, high) ranges, and where they came from: None,
        # "found" or "ersem" (the guess, see _apply_guess), or "user" (typed in Map options, which keeps them)
        self.missing = []
        self.missing_source = None
        # the simulation (see _guess_key) the missing value is for: a new one starts with the guess again
        self.missing_key = None
        # how far the variables are being read: {"phase", "done", "total"}
        self.scan = None
        self.catalogue = None
        # how many catalogues have been read, which the page asks for again when it changes
        self.catalogue_number = 0
        # how far the times of the files not read at first are being read,
        # {"done", "total"} (or "error"), None when they are all in; and how
        # many times they have all come in
        self.times = None
        self.times_number = 0
        # bumped whenever what is being read is no longer wanted: a thread
        # reading for an earlier number gives up
        self.reading = 0
        # the guess at the missing value (see viewer_missing_guess): the
        # simulation asked about, whether it is still being looked for, and
        # the answer. guess_number says which is wanted
        self.guess = None
        self.guess_number = 0
        # what that search read of the output, as (the simulation, the
        # Catalogue), for Continue to carry on with rather than read again
        # (see ViewerSteps._viewer_taken). Closed by _viewer_drop if not taken
        self.scanned = None
        # what is kept for the clicks on the panel's map (see oceanval.viewer_point)
        self.points = viewer_point.Points()
        # what the user said of the units its variables are shown in
        self.units = viewer_units.PanelUnits()

    def state(self):
        return {
            "id": self.number,
            "view": self.view,
            "source": self.source,
            "dataset": self.dataset,
            "title": self.title,
            "form": self.form,
            "error": self.error,
            "scan": dict(self.scan) if self.scan else None,
            "catalogue_number": self.catalogue_number if self.catalogue else None,
            "times": dict(self.times) if self.times else None,
            "times_number": self.times_number,
            "missing_source": self.missing_source,
            "missing_looking": self.missing_looking(),
            "units_number": self.units.number,
        }

    def missing_looking(self):
        """Whether the guess at the missing value is still being looked for for this panel's simulation."""
        return bool(
            self.guess and self.guess["status"] == "reading" and self.guess["key"] == self.missing_key
            and self.missing_source != "user"
        )


def _panel_number(value):
    """The panel a request names, 1 to VIEWERS_MOST, or None."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= VIEWERS_MOST else None


class ViewerSteps(LinkedPointSteps):
    """The View simulation output steps of oceanval.app.App: its lock,
    _notify, view, action and the rest are the App's own. The viewer's
    panels (ViewerSlot) are kept in self.viewers by number."""

    def _init_viewer(self):
        # the panels, {number: ViewerSlot}: panel 1 is always there, and no more than VIEWERS_MOST
        self.viewers = {}
        # the forms of the panels Back left, by number, for the viewer to start from as it was left: each with the panel's
        # "source" and "dataset"
        self.viewer_kept = {}
        # one panel's times are read at a time: each reading starts processes of its own
        self._viewer_turn = threading.Lock()
        # one map is drawn at a time: geoviews keeps state of its own between maps
        self._viewer_drawing = threading.Lock()
        self._init_linked()

    def _viewer_state(self):
        return {
            "panels": [self.viewers[number].state() for number in sorted(self.viewers)],
            "most": VIEWERS_MOST,
            # coastlines need cartopy only, on a grid as on an FVCOM mesh (viewer_plots.coastline_overlay)
            "coast": _installed("cartopy", "shapely"),
        }

    def _viewer_enter(self):
        """Show the viewer: panel 1, and each panel Back kept, with its form as
        it was left (not its reading, which is done again). Called with the
        lock held."""
        numbers = sorted({1, *self.viewer_kept})[:VIEWERS_MOST]
        self.viewers = {}
        for number in numbers:
            kept = dict(self.viewer_kept.get(number) or {})
            source, dataset = kept.pop("source", None), kept.pop("dataset", None)
            self.viewers[number] = ViewerSlot(number, kept or None, source, dataset)
        self.viewer_kept = {}

    def _viewer_slot_of(self, value):
        """The panel a request names by its number (panel 1 if it names none), or None."""
        number = _panel_number(1 if value in (None, "") else value)
        return self.viewers.get(number) if number is not None else None

    def _viewer_drop(self, slot):
        """Stop whatever is being read for a panel, and let go of its files:
        returns the catalogue, which the caller closes once it has let go of
        the lock. Called with the lock held."""
        slot.reading += 1
        # a guess at the missing value still going gives up: its answer is not
        # wanted any more, and it holds the netCDF lock the reading below needs
        slot.guess_number += 1
        slot.guess = None
        # what that search read and nobody took over with (see _viewer_taken)
        scanned, slot.scanned = slot.scanned, None
        if scanned is not None:
            scanned[1].close()
        catalogue, slot.catalogue = slot.catalogue, None
        if catalogue is not None:
            catalogue.stop_times()
        # the plots of its cells being read, too
        slot.points.close()
        slot.scan = None
        slot.times = None
        return catalogue

    def _viewer_drop_all(self):
        """Stop every panel's reading and let go of their files. Called with
        the lock held; returns the catalogues, which the caller closes."""
        self._linked_drop()
        dropped = [self._viewer_drop(slot) for slot in self.viewers.values()]
        return [catalogue for catalogue in dropped if catalogue is not None]

    def _viewer_current(self, slot, number):
        """Whether a thread reading for slot, under number, is still wanted:
        the panel is still there, and nothing has been dropped since."""
        return (
            number == slot.reading and self.viewers.get(slot.number) is slot and not self.closed.is_set()
        )

    # ---- the panels ----

    def viewer_add(self):
        """A new panel, with the lowest number free, up to VIEWERS_MOST. The
        steps' reply is whether it was added."""
        with self._lock:
            if self.action != VIEWER or self.view != "viewer" or len(self.viewers) >= VIEWERS_MOST:
                return False
            number = next(n for n in range(1, VIEWERS_MOST + 1) if n not in self.viewers)
            self.viewers[number] = ViewerSlot(number)
            self._notify()
            return True

    def viewer_remove(self, value):
        """Remove a panel, letting go of its simulation. Panel 1 is not
        removed: with a simulation or a dataset it is emptied, as a fresh
        viewer starts (it asks what it is to show again). The steps' reply is
        whether it was removed or emptied."""
        number = _panel_number(value)
        with self._lock:
            if number is None or number not in self.viewers or self.view != "viewer":
                return False
            if number == 1:
                if self.viewers[1].view == "setup" and self.viewers[1].source != STORE:
                    return False
                old = self._viewer_drop(self.viewers[1])
                self.viewers[1] = ViewerSlot(1)
            else:
                old = self._viewer_drop(self.viewers.pop(number))
            self._notify()
        # outside the lock: it waits for any file being read
        if old is not None:
            old.close()
        return True

    # ---- a dataset of the observational datastore in a panel (see oceanval.viewer_store) ----

    def viewer_source(self, value, source):
        """What a panel is to show (NETCDF or STORE), or None to be asked again. Not of one that has a simulation. The steps'
        reply is whether it was done."""
        with self._lock:
            slot = self._viewer_slot_of(value)
            if (
                slot is None or self.view != "viewer" or source not in (None, NETCDF, STORE)
                or (slot.source == NETCDF and slot.view != "setup")
            ):
                return False
            old = self._viewer_drop(slot)
            slot.source, slot.view, slot.error, slot.dataset, slot.title = source, "setup", None, None, ""
            self._notify()
        if old is not None:
            old.close()
        return True

    def viewer_store_open(self, value, key):
        """Show a gridded dataset of the store in a panel, by its key: what the store holds of it is read afresh, in a thread,
        as it can have more than it had. The steps' reply is whether there is such a panel."""
        key = str(key or "")
        with self._lock:
            slot = self._viewer_slot_of(value)
            if slot is None or slot.source != STORE or self.view != "viewer":
                return False
            old = self._viewer_drop(slot)
            if str(slot.dataset or "").split("/")[:2] != key.split("/")[:2]:
                slot.units = viewer_units.PanelUnits()
            slot.dataset, slot.error, slot.view = key, None, "viewer_scanning"
            number = slot.reading
            self._notify()
        if old is not None:
            old.close()
        threading.Thread(target=self._viewer_store_read, args=(slot, number, key), name="oceanval-viewer-store", daemon=True).start()
        return True

    def _viewer_store_read(self, slot, number, key):
        """Open the dataset for a panel."""
        from oceanval import viewer_store

        found = error = None
        title = ""
        try:
            title = viewer_store.title_of(self._store_row("gridded", key)[0])
            grid = self._store_grid(key)
            found = viewer_store.PanelCatalogue(grid)
            title = viewer_store.title_of(grid.row, grid)
        except ValueError as problem:
            # (nothing of it is held)
            error = str(problem)
        except Exception as problem:  # noqa: BLE001 - told to the page
            traceback.print_exc()
            error = f"The observations could not be read: {problem}"
        with self._lock:
            wanted = self._viewer_current(slot, number)
            if wanted:
                slot.title, slot.error = title, error
                slot.catalogue = found
                slot.view = "setup" if found is None else "viewer"
                if found is not None:
                    slot.dataset = grid.key
                    slot.catalogue_number += 1
                self._notify()
        if not wanted and found is not None:
            found.close()

    def _viewer_store_drop(self):
        """Let go of the files of every dataset of the store: called with the lock held; returns the catalogues, which the
        caller closes."""
        dropped = []
        for slot in self.viewers.values():
            if slot.source == STORE:
                dropped.append(self._viewer_drop(slot))
                slot.view = "setup"
        return [catalogue for catalogue in dropped if catalogue is not None]

    # ---- the setup box of a panel ----

    def _viewer_form(self, form):
        from oceanval.app import _form

        return _form(form, default_setup_form())

    def _viewer_setup(self, form):
        """Continue from a panel's setup box: read the variables of each file
        type, in a thread, then show the panel's simulation. Nothing here
        looks for the files again: they come from the live check's listing,
        and when the missing value search has already read them (the usual
        way), its reading is taken over rather than done a second time."""
        form = form if isinstance(form, dict) else {}
        with self._lock:
            if self.view != "viewer":
                return 409, {"ok": False, "error": "This step is over."}
            slot = self._viewer_slot_of(form.get("viewer"))
            if slot is None:
                return 409, {"ok": False, "error": "That panel is not there."}
            slot.source, slot.dataset, slot.title = NETCDF, None, ""
            previous_key, previous_text = slot.missing_key, slot.form.get("missing", "")
            slot.form = self._viewer_form(form)
            arguments, errors = check_setup(slot.form, self.cwd, find=self._found_files)
            if errors:
                self._notify()
                return 400, {"ok": False, "errors": errors}
            # the missing value is the panel's own for the same simulation; for another, the guess starts again
            key = _guess_key(arguments)
            if key == previous_key:
                slot.form = dict(slot.form, missing=previous_text)
            else:
                # the setup box has no missing value boxes, but the page sends the panel's form as it was, with
                # the missing value of the simulation it showed before: that is not for this one. Only a panel
                # with no simulation yet, whose form Back kept (typed in its Map options), starts with its own
                typed = slot.form.get("missing", "") if previous_key is None else ""
                slot.missing_key = key
                slot.units = viewer_units.PanelUnits()
                if typed:
                    self._set_missing(slot, typed, "user")
                else:
                    self._set_missing(slot, "", None)
                    self._apply_guess(slot)
            # a guess made already for this simulation is kept; one still going is dropped below, as it holds the
            # netCDF lock the reading needs, and the panel's own reading makes it instead (see _viewer_read)
            guess = slot.guess
            guessed = guess is not None and guess["status"] == "done" and guess["key"] == key
            # taken before _viewer_drop, which closes a reading nobody is carrying on with
            scanned = self._viewer_taken(slot, arguments)
            old = self._viewer_drop(slot)
            number = slot.reading
            guess_number = None
            if guessed:
                slot.guess = guess
            elif slot.missing_source is None:
                slot.guess_number += 1
                guess_number = slot.guess_number
                slot.guess = {"key": key, "status": "reading", "answer": {"value": None, "ersem": False}}
            self._start_cdo_check([arguments])
            slot.error = None
            # the files are known, so the only reading left is the variables of each file type
            slot.scan = {"phase": "variables", "done": 0, "total": _file_types(arguments["files"])}
            slot.view = "viewer_scanning"
            self._notify()
        if old is not None:
            old.close()
        threading.Thread(
            target=self._viewer_read, args=(slot, number, arguments, scanned, guess_number),
            name="oceanval-viewer", daemon=True,
        ).start()
        return 200, {"ok": True}

    def _found_files(self, arguments):
        """The simulation's files, from the listing the live check made
        however long ago (see app.App._simulation_files): what check_setup
        decides "There are no netCDF files there to look at." by, and what the
        reading below is given."""
        return self._simulation_files(
            arguments["simdir"], arguments["ndown"],
            arguments["exclude"], arguments["require"], kept=None,
        )

    def _viewer_taken(self, slot, arguments):
        """The reading the missing value search did for this panel, if it is
        of this very simulation, taken over so it is not done again (see
        _viewer_guess_thread). Called with the lock held; what is left behind
        is closed by _viewer_drop."""
        scanned, slot.scanned = slot.scanned, None
        if scanned is None:
            return None
        key, catalogue = scanned
        if key == _guess_key(arguments):
            return catalogue
        catalogue.close()
        return None

    def _viewer_read(self, slot, number, arguments, scanned=None, guess_number=None):
        """Read what the files hold: the variables of each file type and the
        times of its first file, then the times of the other files, in the
        background, while the panel is used.

        scanned, if given, is that reading already done by the missing value
        search (see _viewer_taken), and is used as it is. guess_number, if
        given, is the guess at the missing value that Apply dropped before it
        had finished: it is made here, from this reading, once the panel shows
        the simulation."""

        def progress(**news):
            with self._lock:
                if self._viewer_current(slot, number):
                    slot.scan = news
                    self._notify()

        filters = {key: " ".join(arguments[key] or ()) for key in ("exclude", "require")}
        found = None
        try:
            # the missing value search read these very files already: carry on with it
            found = scanned if scanned is not None else viewer_catalogue.scan(
                arguments["simdir"], arguments["ndown"], **filters,
                progress=progress, stopped=lambda: not self._viewer_current(slot, number), wait=False,
                paths=arguments["files"],
            )
        except viewer_catalogue.Stopped:
            return
        except Exception as error:  # noqa: BLE001 - told to the page
            traceback.print_exc()
            with self._lock:
                if self._viewer_current(slot, number):
                    slot.view = "setup"
                    slot.scan = None
                    slot.error = f"The files could not be read: {error}"
                    self._notify()
            return
        with self._lock:
            if not self._viewer_current(slot, number):
                kept = False
            else:
                kept = True
                slot.catalogue = found
                slot.catalogue_number += 1
                slot.view = "viewer"
                slot.scan = None
                slot.times = None if found.times_complete else {
                    "done": 0, "total": len(found.files()),
                }
                self._notify()
        if not kept:
            found.close()
            return
        # listed in the simulation box's "Used before" from now on, as an analysed or matched up one is
        user_cache.record_sim_dir(arguments["simdir"])
        if guess_number is not None:
            self._viewer_guess_from(slot, number, guess_number, found)
        if found.times_complete:
            return
        # the page is told how far it has got, a few times a second, and when they are all in
        last = [0.0]

        def times_progress(done, total):
            with self._lock:
                if not self._viewer_current(slot, number):
                    return
                slot.times = {"done": done, "total": total}
                now = time.monotonic()
                if done >= total or now - last[0] >= TIMES_NEWS:
                    last[0] = now
                    self._notify()

        if not self._viewer_their_turn(slot, number):
            return
        try:
            found.read_times(times_progress, stopped=lambda: not self._viewer_current(slot, number))
        except viewer_catalogue.Stopped:
            return
        except Exception as error:  # noqa: BLE001 - told to the page
            traceback.print_exc()
            with self._lock:
                if self._viewer_current(slot, number):
                    slot.times = {
                        "done": 0, "total": 0, "error": f"The times of the files could not be read: {error}",
                    }
                    self._notify()
            return
        finally:
            self._viewer_turn.release()
        with self._lock:
            if self._viewer_current(slot, number):
                slot.times = None
                slot.times_number += 1
                self._notify()

    def _viewer_their_turn(self, slot, number):
        """Wait for this panel's turn to read the times of its files: one
        panel's at a time, as each reading starts processes of its own. Returns
        whether it is the panel's turn, and False (holding nothing) once the
        reading is no longer wanted."""
        while not self._viewer_turn.acquire(timeout=TURN_WAIT):
            if not self._viewer_current(slot, number):
                return False
        return True

    def _viewer_back(self, sent):
        """Back from the viewer to what is viewed: every panel's reading is
        stopped, and each panel's form is kept for the viewer to start from as
        it was left. The forms the page sent (its unapplied boxes, by panel
        number) are kept where given. Called with the lock held; returns the
        catalogues to close, and whether it went."""
        if self.view != "viewer":
            return [], False
        drafts = sent.get("forms") if isinstance(sent.get("forms"), dict) else {}
        for number, slot in self.viewers.items():
            draft = drafts.get(str(number))
            kept = self._viewer_form(draft) if isinstance(draft, dict) else dict(slot.form)
            # the missing value only if the user typed it (in Map options): one OceanVal found is looked for again,
            # and the setup box the page sends has no missing value boxes, so what it holds is the panel's
            kept["missing"] = slot.form.get("missing", "") if slot.missing_source == "user" else ""
            self.viewer_kept[number] = dict(kept, source=slot.source, dataset=slot.dataset)
        old = self._viewer_drop_all()
        self.viewers = {}
        self.view = "viewer_menu"
        self._notify()
        return old, True

    # ---- the viewer ----

    def viewer_summary(self, query=None):
        slot = self._viewer_slot_of((query or {}).get("viewer"))
        found = slot.catalogue if slot is not None else None
        if found is None:
            return {"ok": False, "error": "Nothing has been read yet."}
        return {"ok": True, "number": slot.catalogue_number, **found.summary()}

    def viewer_missing_guess(self, query):
        """What a panel's missing value rows could start with for the
        simulation as typed in (see oceanval.viewer_missing.guess):
        {"status": "reading" | "done", "value", "ersem"}.

        The guess is made in a thread, not here: it opens a file of each file
        type, so holding the request (and oceanval.netcdf_lock.LOCK) for it
        would stall the rest of the window. The page asks again while the
        status is "reading". The answer is kept, as the page asks again
        whenever a box is edited, and a guess the user has moved on from gives
        up (see guess_number, bumped by _viewer_drop).

        What it reads of the output is kept too, for Continue to carry on with
        (see _viewer_taken): it is the very reading the panel needs."""
        from oceanval.app import _path

        slot = self._viewer_slot_of(query.get("viewer"))
        if slot is None:
            return {"status": "done", "value": None, "ersem": False}
        text = query.get("simdir", "").strip()
        simdir = text if viewer_catalogue.is_url(text) else _path(text, self.cwd) if text else ""
        try:
            # a file has no directories down
            ndown = 0 if viewer_catalogue.is_url(simdir) or os.path.isfile(simdir) else int(query.get("ndown", ""))
            assert ndown >= 0 and simdir
        except (ValueError, AssertionError):
            return {"status": "done", "value": None, "ersem": False}
        exclude, require = query.get("exclude", ""), query.get("require", "")
        # the same words however they were spaced, so Continue recognises this reading
        key = (simdir, ndown, tuple(exclude.split()), tuple(require.split()))
        with self._lock:
            guess = slot.guess
            if guess is not None and guess["key"] == key:
                return {"status": guess["status"], **guess["answer"]}
            slot.guess_number += 1
            number = slot.guess_number
            slot.guess = {
                "key": key, "status": "reading", "answer": {"value": None, "ersem": False},
            }
            threading.Thread(
                target=self._viewer_guess_thread, args=(slot, number, key),
                name="oceanval-viewer-missing", daemon=True,
            ).start()
            return {"status": "reading", "value": None, "ersem": False}

    def _viewer_guess_thread(self, slot, number, key):
        """Look for the missing value of the simulation key names, giving up
        if it is no longer the one asked about (see viewer_missing_guess)."""
        from oceanval import viewer_missing

        simdir, ndown, exclude, require = key
        wanted = lambda: number == slot.guess_number and self.viewers.get(slot.number) is slot  # noqa: E731
        answer = viewer_missing.guess(
            simdir, ndown, " ".join(exclude), " ".join(require),
            stopped=lambda: not wanted(),
            keep=lambda catalogue: self._viewer_keep(slot, number, key, catalogue),
            # the files the live check found, however long ago, not the directories walked again
            paths=self._simulation_files(simdir, ndown, exclude, require, kept=None) or None,
        )
        with self._lock:
            if not wanted() or self.closed.is_set():
                return
            slot.guess = {"key": key, "status": "done", "answer": answer}
            self._apply_guess(slot)
            self._notify()

    def _viewer_guess_from(self, slot, number, guess_number, found):
        """The guess at the missing value, from the panel's own reading (see _viewer_read), while the panel says it
        is looking for it."""
        from oceanval import viewer_missing

        wanted = lambda: guess_number == slot.guess_number and self._viewer_current(slot, number)  # noqa: E731
        answer = viewer_missing.guess_from(found, stopped=lambda: not wanted())
        with self._lock:
            if not wanted():
                return
            slot.guess = dict(slot.guess, status="done", answer=answer)
            self._apply_guess(slot)
            self._notify()

    def _viewer_keep(self, slot, number, key, catalogue):
        """Keep what a missing value search read, for Continue to carry on
        with. Returns whether it was taken: if it was not, the search closes
        it. Anything kept and not taken is closed by _viewer_drop."""
        with self._lock:
            if (
                number != slot.guess_number or self.closed.is_set()
                or self.viewers.get(slot.number) is not slot
            ):
                return False
            older, slot.scanned = slot.scanned, (key, catalogue)
        if older is not None:
            older[1].close()
        return True

    @_answered
    def viewer_plot(self, slot, found, query):
        """The map the page asks for: {"ok", "item" (a Bokeh json_item),
        "notes", "clim" (the colour scale's limits), "when", "file", "drawn" (its number, for a click on it: see
        viewer_point), "units_said" (what its values are in: see viewer_units.Conversion.reply)}."""
        stream = query.get("stream", "0")
        step, level = int(query.get("step") or 0), int(query.get("level") or 0)
        names = parse_names(query.get("vars"))
        about = found.combined(stream, names)
        convert = slot.units.alone(about, viewer_linked._title(slot))
        data, when = found.field(stream, names, step, level, slot.missing)
        reply = self._viewer_map(slot, found, stream, step, about, convert.apply(data), when, query)
        reply["units_said"] = convert.reply(about)
        reply["said"] = found.notes(step, level)
        if not query.get("cmap"):
            from oceanval import viewer_plots

            reply["palettes"] = viewer_plots.palettes()
        return reply

    def _viewer_map(self, slot, found, stream, step, about, data, when, query, centre=None, keep=False, frame=None):
        """The reply of viewer_plot for a slice read (see Catalogue.field) of a panel's simulation. centre: the longitude
        the map's are moved to be about (viewer_plots.moved_to). keep: its values too, for Points.value_at. frame: the area
        it shows, if not its own (viewer_plots.draw_map)."""
        from oceanval import viewer_plots

        name = about["name"]
        n_missing = data.attrs.get("n_missing", 0)
        with self._viewer_drawing:
            item, notes, clim, cells = viewer_plots.draw_map(
                data, about, name, mark=True,
                cmap=query.get("cmap") or None,
                vmin=_number(query.get("vmin")),
                vmax=_number(query.get("vmax")),
                log=query.get("log") == "1",
                coast=query.get("coast") == "1",
                mesh=found.mesh_under(stream, about),
                centre=centre, frame=frame,
            )
        if about["units_differ"]:
            notes.append(
                f"The units differ ({', '.join(u or 'none' for u in about['units_differ'])}), so the sum may not mean anything."
            )
        if n_missing and not data.notnull().any():
            notes.append("Every cell is missing, so there is nothing to show. Check the missing values.")
        record = found.streams[int(stream)]
        _, index, _ = record["steps"][min(max(step, 0), len(record["steps"]) - 1)]
        # said to the user: the coastline they asked for is not all there, or the cells are not where they should be
        warning = next((note for note in notes if note.startswith((viewer_plots.COAST_FAILED, viewer_plots.NOMINAL))), None)
        return {
            "ok": True, "item": item, "notes": notes, "clim": clim, "when": when, "n_missing": n_missing,
            "warning": warning, "drawn": slot.points.drew(cells, data if keep else None),
            "file": viewer_catalogue.relative(record["files"][index], found.simdir),
        }

    # ---- a click on a map (see oceanval.viewer_point) ----

    def _viewer_want(self, data, query):
        """The plot of a cell the page asks for (viewer_point.Want), with what it says is chosen: a time (its step,
        and when it is), a depth, the steps of the years, and the depths of a plot of several."""
        levels = data.about["levels"]
        depths = {_whole(level) for level in query.get("depths", "").split(",")}
        return viewer_point.Want(
            query.get("kind") or "series", data.shown(_whole(query.get("step")) or 0, query.get("when")),
            min(max(_whole(query.get("level")) or 0, 0), levels - 1),
            _whole(query.get("first")), _whole(query.get("last")),
            tuple(sorted(level for level in depths if level is not None and 0 <= level < levels))[:viewer_point.DEPTHS_MOST],
        )

    def _viewer_cell(self, slot, found, stream, names, query):
        """The cell at x and y of a panel's map (the query's, with the number of the map, "drawn", its "step" and "level", and the
        "centre" it is about): (where the cells of the map are, the cell, where the ring round it goes), or None if there is
        none."""
        from oceanval import viewer_plots

        x, y = _number(query.get("x")), _number(query.get("y"))
        if x is None or y is None:
            return None
        cells = slot.points.cells_of(_whole(query.get("drawn")))
        if cells is None:
            # a map drawn too long ago for its cells to be kept: laid out again
            about = found.combined(stream, names)
            data, _ = found.field(stream, names, _whole(query.get("step")) or 0, _whole(query.get("level")) or 0, slot.missing)
            cells = viewer_plots.cells_of(
                data, about, about["name"], found.mesh_under(stream, about), _number(query.get("centre")),
            )
        cell = cells.at(x, y)
        if cell is None:
            return None
        # (the others know it themselves)
        kind = getattr(cells, "inner", cells)
        lon, lat = found.position(stream, names, cell) if isinstance(kind, viewer_cells.RasterCells) else (None, None)
        return cells, cell, cells.centre(cell, lon, lat)

    @_answered
    def viewer_point(self, slot, found, query):
        """What a click at x and y of a panel's map finds: {"ok", "found": False, "text"} where there is no data, or
        {"ok", "found": True, "cell" ({dimension: index}, which the page asks for its plots with), "mark" (where the
        map has it), "place" (where it is, in words), "title", "units", "plots" (those there can be: their "kind" and what
        else viewer_point.Plot has), "value" (the one there is, in words, if there is nothing to plot), "depths_most" (how
        many a plot of several can have), "pending" (whether there may be more once the times of all the files are read)}."""
        nothing = {"ok": True, "found": False, "text": "There is no data there."}
        stream, names = query.get("stream", "0"), parse_names(query.get("vars"))
        about = found.combined(stream, names)
        clicked = self._viewer_cell(slot, found, stream, names, query)
        if clicked is None:
            return nothing
        cells, cell, mark = clicked
        data = slot.points.data(found, stream, names, cell, slot.missing)
        want = self._viewer_want(data, query)
        look = data.look(want)
        if look is None:
            return nothing
        convert = slot.units.alone(about, viewer_linked._title(slot))
        pending = data.pending()
        if pending:
            data.read_ends()
        return {
            "ok": True, "found": True, "cell": cell, "mark": mark,
            "place": viewer_point.place_text(cells, cell, *mark),
            "title": about["long_name"] or about["name"], "units": convert.units,
            "plots": viewer_point.offered(data.plots(want)),
            "value": viewer_point.value_text(convert.apply(look.value), convert.units),
            "depths_most": viewer_point.DEPTHS_MOST, "pending": pending,
        }

    @_answered
    def viewer_point_plot(self, slot, found, query):
        """A plot of a cell at the time and depth asked for (which can be others than the click's, by which the page was
        told the plots there are), from what has been read of it so far, its reading started by the first of these requests:
        {"ok", "complete" (whether it is all there will be), "item" (a Bokeh json_item, None while there is nothing to
        draw, or nothing has been read since "seen") with "parts", "layout", "clim" and "notes" (see
        viewer_point_plots.draw), "seen" (what the page sends back as such), "done", "total", "unit" and
        "share" (see viewer_point.State.progress), "error" (what went wrong), "took" (how long drawing it did, in
        seconds), and for a plot of one depth or several "depths" (those with data, "level" and "text": once they are
        known) and, for several, "chosen"}."""
        from oceanval import viewer_point_plots

        stream, names, page = query.get("stream", "0"), parse_names(query.get("vars")), query.get("page", "")
        about = found.combined(stream, names)
        data = slot.points.data(found, stream, names, parse_cell(query.get("cell"), about), slot.missing)
        want = self._viewer_want(data, query)
        if want.kind not in viewer_point.PLOTS:
            return {"ok": False, "error": "There is nothing to plot there."}
        state, complete, error = slot.points.follow(page, data, want)
        if slot.catalogue is not found:
            # the panel let go of the simulation meanwhile, and of its readings before this one started
            slot.points.close(page)
            return {"ok": False, "error": "Nothing has been read yet."}
        seen = f"{state.version}"
        reply = {
            "ok": True, "complete": complete, "seen": seen, "error": error, "item": None, "notes": [], "clim": None,
            **state.progress(),
        }
        # (state.levels: they can have been found since the state was)
        if about["levels"] > 1 and data.depths is not None and want.plot.depths != "all" and state.levels is not None:
            at = state.about or about
            if want.plot.depths == "some":
                reply["chosen"] = viewer_point.from_surface(at, state.levels)
            reply["depths"] = [
                {"level": level, "text": viewer_point.depth_text(at, level)}
                for level in viewer_point.from_surface(at, range(data.depths[0], data.depths[1] + 1))
            ]
        if query.get("seen") == seen and not complete:
            return reply
        slots = json.loads(query.get("colours") or "{}")
        convert = slot.units.alone(about, viewer_linked._title(slot))
        shown = state._replace(values=convert.apply(state.values), about=convert.shown(state.about or data.about))
        began = time.perf_counter()
        with self._viewer_drawing:
            made = viewer_point_plots.draw(shown, viewer_point.Drawn(shown.about, convert.reach(data.span())), {
                "cmap": query.get("cmap") or "", "log": query.get("log") == "1",
                "vmin": _number(query.get("vmin")), "vmax": _number(query.get("vmax")),
                "colours": {int(level): int(slot) for level, slot in slots.items()},
            })
        reply.update(made or {}, took=time.perf_counter() - began)
        # (of the depths, where they are of any)
        if made and (want.plot.depths != "one" or data.still):
            reply["notes"] = [*reply["notes"], *data.notes()]
        if data.failed and complete:
            count = len(data.failed)
            reply["notes"] = [*reply["notes"], f"{count:,} file{'s' if count > 1 else ''} could not be read."]
        return reply

    def viewer_point_close(self, value, page):
        """The plot a page shows of a panel is no longer wanted: its reading is stopped. The steps' reply is whether
        there is such a panel."""
        slot = self._viewer_slot_of(value)
        if slot is None:
            return False
        slot.points.close(str(page or ""))
        return True

    def _set_missing(self, slot, text, source):
        """Put a panel's missing value in place: the JSON rows of the setup box (see parse_missing), and where
        it came from. Called with the lock held."""
        slot.missing = parse_missing(text)
        slot.form = dict(slot.form, missing=text)
        slot.missing_source = source

    def _apply_guess(self, slot):
        """Put the guess at the missing value (see viewer_missing_guess) in the panel, once the guess is for the
        panel's simulation and the user has not typed a value of their own. Called with the lock held."""
        guess = slot.guess
        if slot.missing_source == "user" or slot.missing_key is None or guess is None:
            return
        if guess["status"] != "done" or guess["key"] != slot.missing_key:
            return
        answer = guess["answer"]
        if answer["value"] is not None:
            self._set_missing(slot, json.dumps([[answer["value"], answer["value"]]]), "found")
        elif answer["ersem"]:
            self._set_missing(slot, json.dumps([["0", "0"]]), "ersem")

    def viewer_set_missing(self, number, text):
        """A panel's missing value, set from its Map options box: the JSON
        rows of the setup box (see parse_missing). The panel's setup box
        shows it too. Returns {"ok"}, or {"ok": False, "error"} in words."""
        with self._lock:
            slot = self._viewer_slot_of(number)
            if slot is None:
                return {"ok": False, "error": "That panel is not there."}
            text = text if isinstance(text, str) else ""
            try:
                parse_missing(text)
            except ValueError as error:
                return {"ok": False, "error": str(error)}
            self._set_missing(slot, text, "user")
            self._notify()
        return {"ok": True}

    # ---- the units of the maps (see oceanval.viewer_units) ----

    def _viewer_units_of(self, maps):
        """What the Change units pop-out is of, the map that leads first: [(the panel, what is known of its variable, what it
        is put in the units of, what it is called)]. maps is as the page sends the linked maps (a map alone is one of them)."""
        rows = []
        for asked in maps if isinstance(maps, list) else []:
            slot = self._viewer_slot_of(asked.get("viewer"))
            catalogue = slot.catalogue if slot is not None else None
            if catalogue is None:
                raise ValueError("One of the maps is no longer there.")
            about = catalogue.combined(asked.get("stream") or 0, asked.get("vars"))
            rows.append([slot, about, None, str(asked.get("label") or viewer_linked._title(slot))])
        if not rows:
            raise ValueError("There is nothing to map.")
        slot, about, _, label = rows[0]
        rows[0][2] = slot.units.wanted(about)
        for row in rows[1:]:
            row[2] = slot.units.alone(about, label).shown(about)
        return [tuple(row) for row in rows]

    def viewer_units(self, query):
        """The rows of the Change units pop-out (viewer_units.PanelUnits.row), by panel, the map that leads first. "units", if
        given, are those typed in it, not applied yet: what OceanVal makes of them."""
        try:
            rows = self._viewer_units_of(json.loads(query.get("maps") or "[]"))
            text = query.get("units")
            if text is not None:
                trying = viewer_units.PanelUnits()
                trying.typed = dict(rows[0][0].units.typed)
                trying.choose(rows[0][1], text)
                wanted = trying.wanted(rows[0][1])
                shown = trying.to(wanted, rows[0][1], rows[0][3]).shown(rows[0][1])
                rows = [(slot, about, shown if at else wanted, label) for at, (slot, about, _, label) in enumerate(rows)]
            return {"ok": True, "rows": [
                {"viewer": slot.number, **slot.units.row(wanted, about, label)} for slot, about, wanted, label in rows
            ]}
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            return {"ok": False, "error": str(error.args[0]) if error.args else "That cannot be done now."}

    def viewer_set_units(self, maps, text, conversions, reset=False):
        """What the Change units pop-out holds, applied: the units that the first of maps (see _viewer_units_of) is shown in,
        text, and the boxes of each, {panel number: {"multiplier", "adder"}}. reset: every one of them as OceanVal has it. Returns
        {"ok"}, or {"ok": False, "error"} or "errors" ({panel number: in words}), with nothing changed."""
        boxes = conversions if isinstance(conversions, dict) else {}
        with self._lock:
            kept = {}
            try:
                rows = self._viewer_units_of(maps)
                kept = {slot: (dict(slot.units.chosen), dict(slot.units.typed)) for slot, *_ in rows}
                if reset:
                    for slot, about, _, _ in rows:
                        slot.units.forget(about)
                else:
                    rows[0][0].units.choose(rows[0][1], text)
                    errors = {}
                    for at in range(len(rows)):
                        # (what the others are put in is known once the first's numbers are)
                        slot, about, wanted, label = self._viewer_units_of(maps)[at]
                        try:
                            slot.units.type(wanted, about, label, boxes.get(str(slot.number)))
                        except ValueError as error:
                            errors[str(slot.number)] = str(error)
                    if errors:
                        self._units_back_to(kept)
                        return {"ok": False, "errors": errors}
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                self._units_back_to(kept)
                return {"ok": False, "error": str(error.args[0]) if error.args else "That cannot be done now."}
            for slot in kept:
                slot.units.number += 1
            self._notify()
        return {"ok": True}

    @staticmethod
    def _units_back_to(kept):
        for slot, (chosen, typed) in kept.items():
            slot.units.chosen, slot.units.typed = chosen, typed

    @_answered
    def viewer_limits(self, slot, found, query):
        """The range of the variable (or sum) over the whole run, or the years
        chosen, so an animation can keep one colour scale
        (viewer_linked.limits_reply). "box": in the area shown only."""
        names = parse_names(query.get("vars"))
        about = found.combined(query.get("stream", "0"), names)
        box = json.loads(query.get("box") or "null")
        ends = found.ends(
            query.get("stream", "0"), names, int(query.get("level") or 0), slot.missing,
            first=int(query.get("first") or 0), last=int(query["last"]) if query.get("last") else None, box=box,
            convert=slot.units.alone(about, viewer_linked._title(slot)).apply,
        )
        return viewer_linked.limits_reply(ends, query.get("log") == "1", box)

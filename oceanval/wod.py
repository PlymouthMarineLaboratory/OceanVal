"""World Ocean Database (WOD) bottle data: nutrients, oxygen, chlorophyll and
the carbonate system of the global ocean, from NOAA's National Centers for
Environmental Information (NCEI).

NCEI keeps the whole of WOD as one netCDF file a year for each kind of
instrument, at SITE<year>/wod_<instrument>_<year>.nc. Only the bottle files
("osd": bottles, low resolution CTD and plankton tows) are read, as the
nutrients, pH, alkalinity and dissolved inorganic carbon are only there. The
files are of the whole ocean, up to 680 MB a year, and almost stop after 2017
(a year's file has a few hundred casts since 2020), as bottle data reach WOD
years after they are taken.

The files are CF "contiguous ragged arrays": each cast has a position, a time
and a number of levels, and each variable's values follow one another, cast
after cast. Their variables are stored contiguously and uncompressed, and
NCEI's server sends any byte range of a file, so the model's area is read
without the rest of the file: each year's per-cast arrays first (its index,
read with h5py through RemoteFile, about 1 to 6 MB), then, for the casts in
the area, the runs of values, depths and flags they need, with plain HTTP
Range requests. Where a server will not send a range, or a file's variables
are not stored that way, the year's file is downloaded whole and read here.

CDO cannot read ragged arrays, so the files are read with h5py, not
nctoolkit, as oceanval.en4 reads EN4's with netCDF4.

A value is kept when it is there (not the file's _FillValue), its WOD flag
and its depth's are 0 (accepted), its cast's WOD profile flag for the
variable is 0 (accepted, where the file has one) and its cast has a date.
The units are the files': see UNITS.

Without a data store, each year's rows of a variable are read once per
process for each area.

A request the server fails in a way that may not last (it is busy: 5xx or
429, or the connection failed) is made again a few times. A year that still
cannot be read does not stop the matchup: the user is told which years were
read and asked whether to try the rest again or go on without them (see
download_point_data). A matchup made without some years says so in its
record (missing_years), its report page says so (report_text) and the next
matchup run makes it again.
"""

import atexit
import io
import os
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from oceanval import prompts, server_trouble

SITE = "https://www.ncei.noaa.gov/data/oceans/ncei/wod/"
# the address said to be failing when a download does, for the window
API_BASE = SITE
# the files read: bottle data
INSTRUMENT = "osd"
FIRST_YEAR = 1900
TIMEOUT = 120
# the reads of the index are in blocks of this many bytes, kept as they are read
BLOCK = 256 * 1024
# runs of values closer than this many bytes are read as one
MAX_GAP = 64 * 1024
# how many ranges of a file are read at once
WORKERS = 8
# how many times a request is made before giving up, and the first wait between
# tries, in seconds, doubled after each (see _retried)
ATTEMPTS = 4
RETRY_WAIT = 2
# once this many years in a row could not be read because the server did not
# answer, the rest of those asked for are not: it is down
GIVE_UP_AFTER = 3

POINT_COLUMNS = ["lon", "lat", "year", "month", "day", "depth", "observation"]

# OceanVal's variable: the variable in WOD's files
VARIABLES = {
    "oxygen": "Oxygen",
    "nitrate": "Nitrate",
    "phosphate": "Phosphate",
    "silicate": "Silicate",
    "chlorophyll": "Chlorophyll",
    "ph": "pH",
    "alkalinity": "Alkalinity",
    "dic": "tCO2",
}
# their units as the files give them (pH has none)
UNITS = {
    "oxygen": "umol/kg",
    "nitrate": "umol/kg",
    "phosphate": "umol/kg",
    "silicate": "umol/kg",
    "chlorophyll": "ugram/l",
    "ph": None,
    "alkalinity": "umol/l",
    "dic": "mmol/l",
}

# the time of each cast is in days since then
TIME_BASE = np.datetime64("1770-01-01", "D")
# the depth of each level, and its flag
DEPTH, DEPTH_FLAG, DEPTH_ROWS = "z", "z_WODflag", "z_row_size"


def url(year, instrument=INSTRUMENT):
    """The address of a year's file."""
    return f"{SITE}{int(year)}/wod_{instrument}_{int(year)}.nc"


class NoRanges(Exception):
    """The server sent the whole file, not the bytes asked for."""


class NotContiguous(Exception):
    """A variable of the file is not stored in one piece, uncompressed, so it
    cannot be read by its bytes."""


def _session():
    import requests

    session = requests.Session()
    session.headers["User-Agent"] = "oceanval"
    return session


def _worth_retrying(error):
    """Whether a request that failed with error may work if it is made again:
    the server answered that it is in trouble (5xx, or 429: see
    oceanval.server_trouble), or the connection failed, timed out or was cut
    short. Any other answer (404, say) is the same the next time."""
    import requests

    if isinstance(error, requests.HTTPError):
        return server_trouble.answer_of(error) is not None
    # requests' own errors are OSErrors too
    return isinstance(error, OSError)


def _retried(call):
    """call(), made again while it fails in a way that may not last (see
    _worth_retrying), after a wait that doubles each time, up to ATTEMPTS
    times in all. The last failure is raised."""
    for attempt in range(ATTEMPTS):
        try:
            return call()
        except Exception as error:
            if attempt == ATTEMPTS - 1 or not _worth_retrying(error):
                raise
            time.sleep(RETRY_WAIT * 2 ** attempt)
    raise AssertionError("not reached")


def _range(session, address, start, stop):
    """Bytes start to stop (not included) of the file at address."""

    def one():
        response = session.get(address, headers={"Range": f"bytes={start}-{stop - 1}"}, timeout=TIMEOUT)
        response.raise_for_status()
        if response.status_code != 206:
            raise NoRanges(f"{address} sent the whole file, not bytes {start} to {stop}")
        if len(response.content) != stop - start:
            raise OSError(f"{address} sent {len(response.content)} bytes, not the {stop - start} asked for")
        return response.content

    return _retried(one)


class RemoteFile(io.RawIOBase):
    """A file on a server, read by byte ranges in BLOCK-sized blocks, each
    kept once read, so that h5py can read the file's index without the rest."""

    def __init__(self, address, size, session=None, block=BLOCK):
        self.address, self.size, self.block = address, int(size), block
        self.session = session or _session()
        self.pos = 0
        self.blocks = {}
        # what stopped a read: h5py says only that it could not read the file
        self.error = None

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        if whence == io.SEEK_SET:
            self.pos = offset
        elif whence == io.SEEK_CUR:
            self.pos += offset
        else:
            self.pos = self.size + offset
        return self.pos

    def _block(self, i):
        if i not in self.blocks:
            start = i * self.block
            try:
                self.blocks[i] = _range(self.session, self.address, start, min(start + self.block, self.size))
            except Exception as error:
                self.error = error
                raise
        return self.blocks[i]

    def readinto(self, buffer):
        n = min(len(buffer), self.size - self.pos)
        if n <= 0:
            return 0
        out = memoryview(buffer).cast("B")
        done = 0
        while done < n:
            i, offset = divmod(self.pos + done, self.block)
            data = self._block(i)
            take = min(n - done, len(data) - offset)
            out[done:done + take] = data[offset:offset + take]
            done += take
        self.pos += n
        return n


def _contiguous(dataset):
    """The byte offset of an h5py dataset stored in one piece, uncompressed;
    None if it is not."""
    if dataset.chunks is not None or dataset.compression is not None:
        return None
    return dataset.id.get_offset()


def _cast_days(time_days, date, time_fill):
    """The day of each cast, from its time (days since 1770) or, where that is
    missing, its date (YYYYMMDD); NaT where neither is."""
    time_days = np.asarray(time_days, dtype=float)
    good = np.isfinite(time_days)
    if time_fill is not None:
        good &= time_days != float(time_fill)
    days = np.full(len(time_days), np.datetime64("NaT", "D"), dtype="datetime64[D]")
    days[good] = TIME_BASE + np.floor(time_days[good]).astype("timedelta64[D]")
    if date is not None:
        date = np.asarray(date)
        missing = ~good & (date > 0)
        if missing.any():
            text = pd.Series(date[missing]).astype("int64").astype(str)
            days[missing] = pd.to_datetime(text, format="%Y%m%d", errors="coerce").to_numpy().astype("datetime64[D]")
    return days


def _attribute(dataset, name):
    value = dataset.attrs.get(name)
    if isinstance(value, bytes):
        return value.decode()
    if isinstance(value, np.ndarray) and value.size == 1:
        return value.item()
    return value


def read_index(handle, variables, by_bytes=True):
    """What a year's file says of its casts, as a dict: their lon, lat, day and
    number of levels, and for each of variables (OceanVal's names) that it has,
    each cast's number of values ("rows"), its profile flag (None where the
    file has none) and the value's _FillValue. "datasets" has, for the depths,
    their flags and each variable's values and flags, (byte offset, dtype,
    length): the offset None unless by_bytes. handle is an open h5py.File. A
    variable stored otherwise raises NotContiguous when by_bytes."""
    f = handle
    lon = np.asarray(f["lon"][:], dtype=float)
    index = {
        "lon": np.where(lon > 180, lon - 360, lon),
        "lat": np.asarray(f["lat"][:], dtype=float),
        "day": _cast_days(f["time"][:], f["date"][:] if "date" in f else None, _attribute(f["time"], "_FillValue")),
        "levels": np.asarray(f[DEPTH_ROWS][:], dtype=np.int64),
        "rows": {},
        "profile_flag": {},
        "fill": {},
        "datasets": {},
    }

    def keep(name):
        dataset = f[name]
        offset = _contiguous(dataset) if by_bytes else None
        if by_bytes and offset is None and dataset.shape[0] > 0:
            raise NotContiguous(f"{name} is not stored in one uncompressed piece")
        index["datasets"][name] = (offset, dataset.dtype, int(dataset.shape[0]))

    keep(DEPTH)
    keep(DEPTH_FLAG)
    for variable in variables:
        name = VARIABLES[variable]
        if name not in f:
            continue
        keep(name)
        keep(f"{name}_WODflag")
        index["rows"][variable] = np.asarray(f[f"{name}_row_size"][:], dtype=np.int64)
        flag = f"{name}_WODprofileflag"
        index["profile_flag"][variable] = np.asarray(f[flag][:]) if flag in f else None
        index["fill"][variable] = _attribute(f[name], "_FillValue")
    # a missing row size (0 is its _FillValue) is no rows
    index["levels"] = np.where(index["levels"] < 0, 0, index["levels"])
    for variable, rows in index["rows"].items():
        index["rows"][variable] = np.where(rows < 0, 0, rows)
    return index


def merge_runs(first, counts, max_gap):
    """The ranges [first, first + count) of items, in order, as runs (start,
    stop), joining those no more than max_gap items apart."""
    keep = np.asarray(counts) > 0
    first, counts = np.asarray(first)[keep], np.asarray(counts)[keep]
    runs = []
    for start, count in zip(first.tolist(), counts.tolist()):
        if runs and start - runs[-1][1] <= max_gap:
            runs[-1][1] = max(runs[-1][1], start + count)
        else:
            runs.append([start, start + count])
    return [tuple(x) for x in runs]


def _gather(pieces, first, counts):
    """The items of each cast (first[i], counts[i] of them), in order, from
    {run start: the run's items}."""
    starts = np.array(sorted(pieces))
    out = []
    for start, count in zip(np.asarray(first).tolist(), np.asarray(counts).tolist()):
        if count <= 0:
            continue
        key = int(starts[np.searchsorted(starts, start, side="right") - 1])
        out.append(pieces[key][start - key:start - key + count])
    if not out:
        return np.array([])
    return np.concatenate(out)


class _ByBytes:
    """Reads runs of a file's variables by their bytes, with HTTP Range
    requests, several at once."""

    def __init__(self, address, index):
        self.address, self.index = address, index
        self._sessions = {}
        self._lock = threading.Lock()

    def _get(self, start, stop):
        key = threading.get_ident()
        with self._lock:
            session = self._sessions.setdefault(key, _session())
        return _range(session, self.address, start, stop)

    def read(self, name, runs):
        offset, dtype, _ = self.index["datasets"][name]
        size = dtype.itemsize

        def one(run):
            start, stop = run
            data = self._get(offset + start * size, offset + stop * size)
            return start, np.frombuffer(data, dtype=dtype)

        if len(runs) <= 1:
            return dict(one(run) for run in runs)
        with ThreadPoolExecutor(min(WORKERS, len(runs))) as pool:
            return dict(pool.map(one, runs))


class _ByH5py:
    """Reads runs of a file's variables with h5py (a file downloaded whole)."""

    def __init__(self, handle):
        self.handle = handle

    def read(self, name, runs):
        from oceanval.netcdf_lock import LOCK

        with LOCK:
            return {start: np.asarray(self.handle[name][start:stop]) for start, stop in runs}


def box_rows(index, reader, variables, lon_lim, lat_lim, max_gap=MAX_GAP):
    """The values of variables (OceanVal's names) in the box lon_lim x lat_lim
    (edges in) that pass quality control, as {variable: dataframe of
    POINT_COLUMNS}, from a year's index (read_index) and a reader of its runs
    of values (reader.read(name, runs) gives {run start: items})."""
    lon, lat = index["lon"], index["lat"]
    inside = (
        (lon >= float(lon_lim[0])) & (lon <= float(lon_lim[1]))
        & (lat >= float(lat_lim[0])) & (lat <= float(lat_lim[1]))
        & ~np.isnat(index["day"])
    )
    levels = index["levels"]
    level_first = np.concatenate([[0], np.cumsum(levels)])[:-1]
    found = {}
    wanted = {}
    for variable in variables:
        rows = index["rows"].get(variable)
        if rows is None:
            continue
        casts = np.flatnonzero(inside & (rows > 0))
        if len(casts) == 0:
            continue
        # a variable's values are those of its cast's levels, one for one
        casts = casts[rows[casts] == levels[casts]]
        wanted[variable] = casts
    if not wanted:
        return {variable: pd.DataFrame(columns=POINT_COLUMNS) for variable in variables}

    # the depths and their flags once, for the casts of every variable
    every = np.unique(np.concatenate(list(wanted.values())))
    depth_size = index["datasets"][DEPTH][1].itemsize
    depth_runs = merge_runs(level_first[every], levels[every], max_gap // depth_size)
    depth_pieces = reader.read(DEPTH, depth_runs)
    flag_pieces = reader.read(DEPTH_FLAG, depth_runs)

    for variable, casts in wanted.items():
        name = VARIABLES[variable]
        rows = index["rows"][variable]
        first = np.concatenate([[0], np.cumsum(rows)])[:-1]
        size = index["datasets"][name][1].itemsize
        runs = merge_runs(first[casts], rows[casts], max_gap // size)
        values = _gather(reader.read(name, runs), first[casts], rows[casts]).astype(float)
        flags = _gather(reader.read(f"{name}_WODflag", runs), first[casts], rows[casts])
        depths = _gather(depth_pieces, level_first[casts], levels[casts]).astype(float)
        depth_flags = _gather(flag_pieces, level_first[casts], levels[casts])
        cast = np.repeat(casts, rows[casts])

        fill = index["fill"].get(variable)
        good = np.isfinite(values) & np.isfinite(depths) & (depths >= 0)
        if fill is not None:
            good &= values != np.float32(fill)
        good &= (flags == 0) & (depth_flags == 0)
        profile = index["profile_flag"].get(variable)
        if profile is not None:
            good &= np.asarray(profile)[cast] == 0
        cast = cast[good]
        days = pd.DatetimeIndex(index["day"][cast])
        found[variable] = pd.DataFrame(
            {
                "lon": lon[cast],
                "lat": lat[cast],
                "year": days.year.astype(int),
                "month": days.month.astype(int),
                "day": days.day.astype(int),
                "depth": depths[good],
                "observation": values[good],
            }
        )
    return {variable: found.get(variable, pd.DataFrame(columns=POINT_COLUMNS)) for variable in variables}


def _size(address, session):
    """The size of the file at address and whether its server sends ranges;
    None if there is no such file (a year without bottle data)."""

    def one():
        response = session.head(address, timeout=TIMEOUT, allow_redirects=True)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return int(response.headers["Content-Length"]), response.headers.get("Accept-Ranges") == "bytes"

    return _retried(one)


def fetch(address, path):
    """Download a whole file to path, showing the MB downloaded. A download
    that fails is started again (see _retried)."""
    from tqdm import tqdm

    def one():
        with _session().get(address, stream=True, timeout=TIMEOUT) as response:
            response.raise_for_status()
            total = int(response.headers.get("content-length", 0)) or None
            with open(path, "wb") as out, tqdm(
                total=total, unit="B", unit_scale=True, desc=os.path.basename(address), leave=False
            ) as bar:
                for chunk in response.iter_content(chunk_size=1 << 20):
                    out.write(chunk)
                    bar.update(len(chunk))

    _retried(one)


def read_local(path, variables, lon_lim, lat_lim):
    """box_rows for a file on disk."""
    import h5py

    from oceanval.netcdf_lock import LOCK

    with LOCK:
        handle = h5py.File(path, "r")
    try:
        with LOCK:
            index = read_index(handle, variables, by_bytes=False)
        return box_rows(index, _ByH5py(handle), variables, lon_lim, lat_lim)
    finally:
        with LOCK:
            handle.close()


def year_rows(year, variables, lon_lim, lat_lim):
    """A year's values of variables in the box, as box_rows gives them: read
    by their bytes where the server allows it, else from the whole file."""
    import h5py

    from oceanval.netcdf_lock import LOCK

    address = url(year)
    session = _session()
    found = _size(address, session)
    if found is None:
        return {variable: pd.DataFrame(columns=POINT_COLUMNS) for variable in variables}
    size, ranges = found
    if ranges:
        remote = RemoteFile(address, size, session)
        try:
            try:
                with LOCK, h5py.File(remote, "r") as handle:
                    index = read_index(handle, variables)
            except (NoRanges, NotContiguous):
                raise
            except Exception as error:
                # h5py's own error hides what the server did
                if remote.error is not None:
                    raise remote.error from error
                raise
            return box_rows(index, _ByBytes(address, index), variables, lon_lim, lat_lim)
        except (NoRanges, NotContiguous) as error:
            print(f"WOD {year}: {error}; the whole file is downloaded instead")
    folder = tempfile.mkdtemp(prefix="oceanval_wod_")
    try:
        path = os.path.join(folder, os.path.basename(address))
        print(f"Downloading the WOD bottle file for {year} whole ({size / 1e6:.0f} MB, the whole ocean)")
        fetch(address, path)
        return read_local(path, variables, lon_lim, lat_lim)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def download_years(wanted):
    """The data store's download: wanted is [(variable, first_year, last_year,
    box)], box (west, east, south, north). Returns, in order, for each, {year:
    its rows, or the exception that stopped that year}. A year read is read
    once, for all of the variables asked for in it. Once GIVE_UP_AFTER years
    in a row could not be read because the server did not answer (see
    _worth_retrying), the rest are not asked for: each has the last one's
    error."""
    by_year = {}
    for variable, first, last, box in wanted:
        for year in range(int(first), int(last) + 1):
            by_year.setdefault((year, tuple(box)), set()).add(variable)
    pairs = sorted(by_year.items())
    rows, errors = {}, {}
    in_a_row, down = 0, None
    for n, ((year, box), variables) in enumerate(pairs):
        if down is not None:
            for variable in variables:
                errors[(variable, year, box)] = down
            continue
        try:
            got = year_rows(year, sorted(variables), box[:2], box[2:])
        except Exception as error:
            print(f"WOD {year} could not be read: {_why(error)}")
            for variable in variables:
                errors[(variable, year, box)] = error
            in_a_row = in_a_row + 1 if _worth_retrying(error) else 0
            if in_a_row >= GIVE_UP_AFTER and n + 1 < len(pairs):
                down = error
                print(f"WOD: {GIVE_UP_AFTER} years in a row could not be read, so the other "
                      f"{len(pairs) - n - 1} are not asked for")
            continue
        in_a_row = 0
        for variable, df in got.items():
            rows[(variable, year, box)] = df
        print(f"WOD: {n + 1}/{len(pairs)} years read")
    results = []
    for variable, first, last, box in wanted:
        found = {}
        for year in range(int(first), int(last) + 1):
            key = (variable, year, tuple(box))
            found[year] = errors[key] if key in errors else rows[key]
        results.append(found)
    return results


# the rows read in this run without a data store, as {(variable, year, box): their rows}
_kept = {}
_kept_lock = threading.Lock()
# the years the user chose to go without in this run: a later matchup still
# asks the server for them, but goes on without them if it fails again,
# without asking (see download_point_data)
_gone_without = set()


def clear_kept():
    """Forget the years read, and those gone without (a new run, or a test)."""
    _kept.clear()
    _gone_without.clear()


atexit.register(clear_kept)


def _in_box(df, lon_lim, lat_lim):
    if len(df) == 0:
        return df
    inside = (
        (df["lon"] >= float(lon_lim[0])) & (df["lon"] <= float(lon_lim[1]))
        & (df["lat"] >= float(lat_lim[0])) & (df["lat"] <= float(lat_lim[1]))
    )
    return df.loc[inside].reset_index(drop=True)


def _runs(years):
    """Years in runs of consecutive ones, as (first, last)."""
    runs = []
    for year in sorted(int(x) for x in years):
        if runs and year == runs[-1][1] + 1:
            runs[-1][1] = year
        else:
            runs.append([year, year])
    return [tuple(x) for x in runs]


def _said(years):
    """Years as they are said: 1975-1978, 1980."""
    return ", ".join(f"{first}" if first == last else f"{first}-{last}" for first, last in _runs(years))


def _why(error):
    """Why a year could not be read, in a few words: what the server answered,
    if it is in trouble, else the error."""
    answer = server_trouble.answer_of(error)
    if answer is None:
        text = " ".join(f"{type(error).__name__}: {error}".split())
        return text if len(text) <= 200 else text[:197] + "..."
    host = server_trouble.host_of(SITE)
    server = server_trouble.server_of(host)
    who = f"{server}'s server ({host})" if server != host else f"the server {host}"
    return f"{who} answered HTTP {answer['status']} {answer['reason']}"


def _groups(failed):
    """The years that failed ({year: error}) grouped by why (_why), in order of
    their first year, as (why, years, one of their errors)."""
    groups = {}
    for year in sorted(failed):
        why = _why(failed[year])
        groups.setdefault(why, ([], failed[year]))[0].append(year)
    return [(why, years, error) for why, (years, error) in groups.items()]


def _without_store(variable, years, lon_lim, lat_lim):
    """A variable's rows of each year in the box, as a list of frames, read
    once a process for each box (_kept), and the years that could not be read,
    {year: error}. Those are not kept, so they are asked for again."""
    box = tuple(float(x) for x in (*lon_lim, *lat_lim))
    failed = {}
    with _kept_lock:
        todo = [x for x in years if (variable, x, box) not in _kept]
        if todo:
            asked = [(variable, first, last, box) for first, last in _runs(todo)]
            for result in download_years(asked):
                for year, got in result.items():
                    if isinstance(got, BaseException):
                        failed[year] = got
                    else:
                        _kept[(variable, year, box)] = got
        frames = [_kept[(variable, x, box)] for x in years if (variable, x, box) in _kept]
    return frames, failed


def _read(variable, years, lon_lim, lat_lim):
    """A variable's frames of the years in the box, by way of the data store if
    there is one, and the years that could not be read, {year: error}."""
    from oceanval import data_store

    failed = {}
    stored = data_store.wod([variable], years[0], years[-1], lon_lim, lat_lim, download_years, failed=failed)
    if stored is None:
        return _without_store(variable, years, lon_lim, lat_lim)
    return stored[variable], {year: error for (_, year), error in failed.items()}


def _question(variable, years, failed):
    """What the user is asked of the years that could not be read."""
    missing = sorted(failed)
    read = [x for x in years if x not in failed]
    if read:
        lines = [f"WOD {variable}: {len(read)} of {len(years)} years read ({_said(read)})."]
    else:
        lines = [f"WOD {variable}: no year could be read."]
    for why, group, error in _groups(failed):
        answer = server_trouble.answer_of(error)
        if answer is None:
            said = f"{why}."
        elif answer["status"] == 429:
            said = f"{why}: it is limiting how fast it can be read from."
        else:
            said = f"{why}: a problem at its end, not with your simulation."
        lines.append(f"Not read: {_said(group)}. {said[0].upper()}{said[1:]}")
    them = str(missing[0]) if len(missing) == 1 else f"these {len(missing)} years"
    lines.append(f"Try {them} again? (y/n) ")
    return "\n".join(lines)


def _try_again(variable, years, failed):
    """Ask whether to read the years that could not be read ({year: error})
    again: True to, False to go on without them."""
    missing = sorted(failed)
    labels = {
        "y": "Try again",
        "n": f"Continue without {missing[0]}" if len(missing) == 1 else "Continue without them",
    }
    question = _question(variable, years, failed)
    while True:
        try:
            answer = prompts.ask(question, ("y", "n"), details={"kind": "wod_years", "labels": labels})
        except EOFError:
            return False
        answer = str(answer).strip().lower()
        if answer.startswith("y"):
            return True
        if answer.startswith("n"):
            return False
        print("Please answer y or n")


def _went_without(variable, failed, asked):
    """Say that the matchup of variable goes on without the years that could
    not be read ({year: error}): at the end of the run, and, if no one could be
    asked, loudly now."""
    from oceanval.session import session_info

    missing = sorted(failed)
    _gone_without.update(missing)
    groups = _groups(failed)
    if len(groups) == 1:
        why = f": {groups[0][0]}"
    else:
        why = " (" + "; ".join(f"{_said(years)}: {reason}" for reason, years, _ in groups) + ")"
    it = "it" if len(missing) == 1 else "them"
    message = (
        f"WOD {variable} was matched up without {_said(missing)}{why}. The next matchup run tries {it} again."
    )
    if asked:
        print(f"Going on without WOD {variable} for {_said(missing)}")
    else:
        from oceanval.utils import loud_warning

        loud_warning(
            f"WOD {variable.upper()} IS WITHOUT {_said(missing)}",
            [f"Not read: {_said(years)}. {reason[0].upper()}{reason[1:]}." for reason, years, _ in groups]
            + ["", "The other years were read, and are matched up."],
        )
    messages = session_info.setdefault("end_messages", [])
    if message not in messages:
        messages.append(message)


def report_text(record):
    """What a report page says of the years of the World Ocean Database left out
    of its matchup, from the record of the matchup (matchup_dict.pkl); None if
    none were."""
    years = (record or {}).get("missing_years")
    if not years:
        return None
    one = len(years) == 1
    return (
        f"The World Ocean Database's {'file' if one else 'files'} for {_said(years)} could not be downloaded "
        f"when this matchup was made, so {'that year is' if one else 'those years are'} not compared."
    )


def download_point_data(recipe, start_year, end_year, lon_lim, lat_lim, ask=False):
    """The WOD bottle values of recipe["variable"] in the years and box that
    pass quality control, as ices.download_point_data gives ICES's
    (POINT_COLUMNS).

    A year the server will not send (see _retried) does not stop it. If ask
    (matchup's own) and anyone can be asked (prompts.interactive), the user is
    told which years were read and asked whether to try the rest again, as
    often as they like, or to go on without them; else it goes on without
    them. A year the user chose to go without for an earlier matchup of the
    run is asked for again, but not asked about. The years gone without are
    the frame's attrs["missing_years"]."""
    variable = recipe["variable"]
    if variable not in VARIABLES:
        raise ValueError(f"WOD has no {variable}: it has {', '.join(VARIABLES)}")
    start_year = max(int(start_year), FIRST_YEAR)
    if start_year > int(end_year):
        df = pd.DataFrame(columns=POINT_COLUMNS)
        df.attrs["missing_years"] = []
        return df
    years = list(range(start_year, int(end_year) + 1))
    print(f"Reading WOD bottle {variable} for {years[0]}-{years[-1]}, lon {tuple(lon_lim)}, lat {tuple(lat_lim)}")
    frames, failed = _read(variable, years, lon_lim, lat_lim)
    can_ask = bool(ask) and prompts.interactive()
    while failed and can_ask and not set(failed) <= _gone_without:
        if not _try_again(variable, years, failed):
            break
        # what was read is taken from the store, or kept: only these are asked for again
        frames, failed = _read(variable, years, lon_lim, lat_lim)
    if failed:
        _went_without(variable, failed, asked=can_ask)
    frames = [x for x in frames if len(x) > 0]
    if not frames:
        df = pd.DataFrame(columns=POINT_COLUMNS)
    else:
        df = _in_box(pd.concat(frames, ignore_index=True), lon_lim, lat_lim).loc[:, POINT_COLUMNS]
    df.attrs["missing_years"] = sorted(failed)
    print(f"{len(df)} WOD {variable} observations passed quality control")
    return df

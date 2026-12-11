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
# how many times a range is asked for before giving up, and the wait between
ATTEMPTS = 3
RETRY_WAIT = 2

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


def _range(session, address, start, stop):
    """Bytes start to stop (not included) of the file at address."""
    import requests

    for attempt in range(ATTEMPTS):
        try:
            response = session.get(address, headers={"Range": f"bytes={start}-{stop - 1}"}, timeout=TIMEOUT)
            response.raise_for_status()
            if response.status_code != 206:
                raise NoRanges(f"{address} sent the whole file, not bytes {start} to {stop}")
            if len(response.content) != stop - start:
                raise OSError(f"{address} sent {len(response.content)} bytes, not the {stop - start} asked for")
            return response.content
        except (requests.ConnectionError, requests.Timeout, OSError) as error:
            if isinstance(error, requests.HTTPError) or attempt == ATTEMPTS - 1:
                raise
            time.sleep(RETRY_WAIT * (attempt + 1))
    raise AssertionError("not reached")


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
    response = session.head(address, timeout=TIMEOUT, allow_redirects=True)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return int(response.headers["Content-Length"]), response.headers.get("Accept-Ranges") == "bytes"


def fetch(address, path):
    """Download a whole file to path, showing the MB downloaded."""
    from tqdm import tqdm

    with _session().get(address, stream=True, timeout=TIMEOUT) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length", 0)) or None
        with open(path, "wb") as out, tqdm(
            total=total, unit="B", unit_scale=True, desc=os.path.basename(address), leave=False
        ) as bar:
            for chunk in response.iter_content(chunk_size=1 << 20):
                out.write(chunk)
                bar.update(len(chunk))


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
    box)], box (west, east, south, north). Returns, in order, {year: rows} for
    each, or the exception that stopped it. A year read is read once, for all
    of the variables asked for in it."""
    by_year = {}
    for variable, first, last, box in wanted:
        for year in range(int(first), int(last) + 1):
            by_year.setdefault((year, tuple(box)), set()).add(variable)
    rows, errors = {}, {}
    for n, ((year, box), variables) in enumerate(sorted(by_year.items())):
        try:
            got = year_rows(year, sorted(variables), box[:2], box[2:])
        except Exception as error:
            for variable in variables:
                errors[(variable, year, box)] = error
            continue
        for variable, df in got.items():
            rows[(variable, year, box)] = df
        print(f"WOD: {n + 1}/{len(by_year)} years read")
    results = []
    for variable, first, last, box in wanted:
        years = range(int(first), int(last) + 1)
        failed = [errors[(variable, x, tuple(box))] for x in years if (variable, x, tuple(box)) in errors]
        if failed:
            results.append(failed[0])
        else:
            results.append({x: rows[(variable, x, tuple(box))] for x in years})
    return results


# the rows read in this run without a data store, as {(variable, year, box): their rows}
_kept = {}
_kept_lock = threading.Lock()


def clear_kept():
    """Forget the years read (a new run, or a test)."""
    _kept.clear()


atexit.register(clear_kept)


def _in_box(df, lon_lim, lat_lim):
    if len(df) == 0:
        return df
    inside = (
        (df["lon"] >= float(lon_lim[0])) & (df["lon"] <= float(lon_lim[1]))
        & (df["lat"] >= float(lat_lim[0])) & (df["lat"] <= float(lat_lim[1]))
    )
    return df.loc[inside].reset_index(drop=True)


def _without_store(variable, years, lon_lim, lat_lim):
    box = tuple(float(x) for x in (*lon_lim, *lat_lim))
    frames = []
    for n, year in enumerate(years):
        with _kept_lock:
            if (variable, year, box) not in _kept:
                _kept[(variable, year, box)] = year_rows(year, [variable], lon_lim, lat_lim)[variable]
            frames.append(_kept[(variable, year, box)])
        print(f"WOD {variable}: {n + 1}/{len(years)} years read")
    return frames


def download_point_data(recipe, start_year, end_year, lon_lim, lat_lim):
    """The WOD bottle values of recipe["variable"] in the years and box that
    pass quality control, as ices.download_point_data gives ICES's
    (POINT_COLUMNS)."""
    from oceanval import data_store

    variable = recipe["variable"]
    if variable not in VARIABLES:
        raise ValueError(f"WOD has no {variable}: it has {', '.join(VARIABLES)}")
    start_year = max(int(start_year), FIRST_YEAR)
    if start_year > int(end_year):
        return pd.DataFrame(columns=POINT_COLUMNS)
    years = list(range(start_year, int(end_year) + 1))
    print(f"Reading WOD bottle {variable} for {years[0]}-{years[-1]}, lon {tuple(lon_lim)}, lat {tuple(lat_lim)}")
    stored = data_store.wod([variable], years[0], years[-1], lon_lim, lat_lim, download_years)
    if stored is not None:
        frames = stored[variable]
    else:
        frames = _without_store(variable, years, lon_lim, lat_lim)
    frames = [x for x in frames if len(x) > 0]
    if not frames:
        df = pd.DataFrame(columns=POINT_COLUMNS)
    else:
        df = _in_box(pd.concat(frames, ignore_index=True), lon_lim, lat_lim).loc[:, POINT_COLUMNS]
    print(f"{len(df)} WOD {variable} observations passed quality control")
    return df

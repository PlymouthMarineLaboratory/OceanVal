"""Dissolved iron (dFe): point observations from water samples, from two sources merged
into one table, for validating global biogeochemistry models.

- The GEOTRACES Intermediate Data Product 2025 (IDP2025): GEOTRACES Intermediate Data
  Product Group (2025), NERC EDS British Oceanographic Data Centre,
  doi:10.5285/42c92148-8d03-8be6-e063-7086abc09f0c. Full-depth sections, 2005-2021,
  intercalibrated between laboratories and quality flagged.
- The Tagliabue et al. compilation (June 2015 version): Tagliabue et al. (2012),
  Biogeosciences 9, 2333-2349, doi:10.5194/bg-9-2333-2012, updated to 2015 and kept by BODC.
  Cruises from 1978 to 2014, the older Moore & Braucher (2008) compilation included.

There is no gridded field of dissolved iron made from observations alone, so iron is
validated against these samples. They are sparse: a model is matched by calendar month
(see oceanval.parsers.GEOTRACES_POINT_TIME_RES), and only a global model is offered them.

GEOTRACES IDP2025 comes from BODC's Published Data Library in three calls: one asks for
the package to be made, one asks whether it is ready (and gives the file's name, new for
each request), one downloads it. The package, of every IDP2025 product, is a 260 MB zip;
the seawater netCDF inside it (4,094 stations x 698 samples) is read and the rest thrown
away. A value is kept when its SeaDataNet flag, stored as an ASCII code, is 1 (good),
2 (probably good) or 6 (below detection: the value given is the detection limit, and half
of it is used). Its nmol/kg are made nmol/l with the potential density at 0 dbar (TEOS-10,
by gsw) of the sample's CTD temperature and salinity, as a Boussinesq model's volume
concentrations are; where either is missing, the median density of samples at the same
depths is used.

The Tagliabue compilation is one 1.8 MB workbook at a fixed address, streamed with the
reader of oceanval.hansell (openpyxl is not a dependency). It has no quality flags. A
missing value (-999) is left out, and so is a value without a month (-99), as iron is
matched by month.

When a cast is in both, GEOTRACES's is kept: a Tagliabue station is left out when a
GEOTRACES station is within 15 km of it in the same year and month. Values above 10 nM
(hydrothermal plumes and coastal waters, which a global model cannot resolve) are left
out, as Somes et al. (2021) did.

The rows have no day: Tagliabue gives none, and iron is matched by month. Each says which
source it is from, which matching drops, as it drops the year: both are kept beside the
matchups (save_sampling) for the page's figure of when the observations were taken.

With a data store (see oceanval.data_store), only the merged table (about 3 MB) is kept
in it, as the two sources are first downloaded, so they are downloaded once. Without
one, they are downloaded once per process.
"""

import json
import os
import shutil
import tempfile
import threading
import time
import urllib.request
import zipfile

import gsw
import numpy as np
import pandas as pd

from oceanval import data_store
from oceanval.netcdf_lock import LOCK

POINT_COLUMNS = ["lon", "lat", "year", "month", "depth", "observation"]
# and each value's source (SOURCES), kept for the page's figure of when the values were taken
COLUMNS = POINT_COLUMNS + ["source"]
SOURCES = ("Tagliabue 2015", "GEOTRACES IDP2025")
# what the year and the source of the observations a matchup was offered are kept in, beside it:
# iron is matched by month, so its matchups have neither (see save_sampling)
SAMPLING_COLUMNS = ["lon", "lat", "year", "month", "depth", "source"]

# GEOTRACES IDP2025, by BODC's Published Data Library
GEOTRACES_UUID = "42c92148-8d03-8be6-e063-7086abc09f0c"
GEOTRACES_DOI = f"10.5285/{GEOTRACES_UUID}"
PDL = "https://www.bodc.ac.uk/data/published_data_library"
GEOTRACES_URL = f"{PDL}/catalogue/{GEOTRACES_DOI}"
PREPARE_URL = f"{PDL}/api/download/prepare/{GEOTRACES_UUID}"
CHECK_URL = f"{PDL}/api/download/check/{GEOTRACES_UUID}"
PACKAGE_URL = f"{PDL}/catalogue/10.5285/123/" + "{filename}"
# the seawater product inside the package: a zip holding one netCDF
SEAWATER_ZIP = "seawater/netcdf/GEOTRACES_IDP2025_Seawater.zip"
# how long BODC is given to make the package, and how often it is asked
READY_WAIT = 900
READY_EVERY = 5

# the Tagliabue et al. compilation, June 2015
TAGLIABUE_URL = (
    "https://www.bodc.ac.uk/geotraces/data/historical/documents/tagliabue_fe_database_jun2015_public.xlsx"
)

# the address the merged table is said to come from (its first source)
API_BASE = GEOTRACES_URL
TIMEOUT = 900

# the netCDF's variables
FE = "Fe_D_CONC"
FE_FLAG = "Fe_D_CONC_qc"
DEPTH = "DEPTH"
TEMPERATURE = "CTDTMP_UP_T_VALUE_SENSOR"
SALINITY = "CTDSAL_UP_D_CONC_SENSOR"
# SeaDataNet flags as ASCII codes: "1" good, "2" probably good, "6" below detection
GOOD_FLAGS = (ord("1"), ord("2"))
BELOW_DETECTION = ord("6")
# when GEOTRACES's dates are counted from
GEOTRACES_EPOCH = "2005-01-01"

# a Tagliabue station within this of a GEOTRACES station of the same year and month is the same cast
SAME_CAST_KM = 15.0
# values above this (nmol/l) are left out
MAX_NM = 10.0
# the density used where a sample's own cannot be worked out, and none of its depths can
RHO_DEFAULT = 1027.0
# the depth bands (m) whose median density is used for a sample without temperature or salinity
DENSITY_BANDS = [-1, 100, 500, 1000, 2000, 3000, 4000, 7000]

# the variables, as the sources name them
VARIABLES = {"iron": "dFe"}
# the years of the merged table
YEARS = {"iron": (1978, 2021)}
UNITS = {"iron": "nmol/l"}

# what has been read without a store, by process, so a run downloads the files once
_read = {}
_lock = threading.Lock()


def _request(url, body=None):
    """A request of url, a POST of an empty JSON body when body is given (BODC
    answers a POST without one with HTTP 411)."""
    headers = {"User-Agent": "oceanval"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        return urllib.request.Request(url, data=body, headers=headers, method="POST")
    return urllib.request.Request(url, headers=headers)


def _post(url):
    """The JSON BODC answers an empty POST to url with."""
    with urllib.request.urlopen(_request(url, b"{}"), timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _fetch(url, path):
    """Download url to path."""
    with urllib.request.urlopen(_request(url), timeout=TIMEOUT) as response, open(path, "wb") as out:
        shutil.copyfileobj(response, out, 1 << 20)


def _package_name(wait=READY_WAIT, every=READY_EVERY):
    """Ask BODC to make the IDP2025 package, and the name of its file once it is ready."""
    _post(PREPARE_URL)
    waited = 0
    while True:
        answer = _post(CHECK_URL)
        if answer.get("status") == "ready" and answer.get("filename"):
            return answer["filename"]
        if waited >= wait:
            raise RuntimeError(f"BODC did not make the GEOTRACES IDP2025 package ready within {wait} s")
        time.sleep(every)
        waited += every


def _seawater_netcdf(package, folder):
    """The seawater netCDF taken out of the IDP2025 package at path package, into folder."""
    with zipfile.ZipFile(package) as outer:
        inner_path = outer.extract(SEAWATER_ZIP, folder)
    with zipfile.ZipFile(inner_path) as inner:
        names = [x for x in inner.namelist() if x.endswith(".nc")]
        if not names:
            raise ValueError(f"{SEAWATER_ZIP} in the GEOTRACES IDP2025 package holds no netCDF")
        path = inner.extract(names[0], folder)
    os.remove(inner_path)
    return path


def _density(depth, lat, lon, temperature, salinity):
    """The potential density (kg/m3, at 0 dbar) of samples, by TEOS-10, with the median of
    the samples at the same depths where temperature or salinity is missing."""
    pressure = gsw.p_from_z(-depth, lat)
    absolute = gsw.SA_from_SP(salinity, pressure, lon, lat)
    conservative = gsw.CT_from_t(absolute, temperature, pressure)
    rho = pd.Series(gsw.rho(absolute, conservative, 0), dtype=float)
    band = pd.cut(pd.Series(depth), DENSITY_BANDS)
    rho = rho.fillna(rho.groupby(band, observed=False).transform("median"))
    return rho.fillna(RHO_DEFAULT).to_numpy(float)


def read_geotraces(path):
    """The good dissolved iron of the IDP2025 seawater netCDF at path, in nmol/l, as a
    DataFrame of POINT_COLUMNS and "station" (the cast, for finding duplicates)."""
    import xarray as xr

    # a station x sample table, not a grid, which CDO cannot read: xarray reads the few
    # variables needed whole (it is an observation file of 64 MB)
    with LOCK:
        with xr.open_dataset(path, decode_times=False) as ds:
            fe = ds[FE].values.astype(float)
            flag = ds[FE_FLAG].values
            depth = ds[DEPTH].values.astype(float)
            temperature = ds[TEMPERATURE].values.astype(float)
            salinity = ds[SALINITY].values.astype(float)
            lon = ds["longitude"].values.astype(float)
            lat = ds["latitude"].values.astype(float)
            days = ds["date_time"].values.astype(float)
    flag = np.nan_to_num(np.asarray(flag, dtype=float), nan=-1).astype(int)
    stations, samples = fe.shape
    station = np.repeat(np.arange(stations)[:, None], samples, axis=1)
    keep = (
        np.isfinite(fe) & np.isfinite(depth) & (depth >= 0)
        & np.isin(flag, GOOD_FLAGS + (BELOW_DETECTION,))
    )
    station = station[keep]
    lon, lat, days = lon[station], lat[station], days[station]
    placed = np.isfinite(lon) & np.isfinite(lat) & np.isfinite(days)
    station, lon, lat, days = station[placed], lon[placed], lat[placed], days[placed]
    fe, flag, depth = fe[keep][placed], flag[keep][placed], depth[keep][placed]
    temperature, salinity = temperature[keep][placed], salinity[keep][placed]
    rho = _density(depth, lat, lon, temperature, salinity)
    value = fe * rho / 1000.0
    # below detection: the value given is the detection limit
    value = np.where(flag == BELOW_DETECTION, 0.5 * value, value)
    when = pd.to_datetime(GEOTRACES_EPOCH) + pd.to_timedelta(days, unit="D")
    return pd.DataFrame({
        "lon": lon,
        "lat": lat,
        "year": when.year.to_numpy(int),
        "month": when.month.to_numpy(int),
        "depth": depth,
        "observation": value,
        "station": station.astype(str),
    })


def read_tagliabue(path):
    """The dissolved iron of the Tagliabue et al. 2015 workbook at path, in nmol/l, as a
    DataFrame of POINT_COLUMNS and "station"."""
    from oceanval.hansell import _rows

    rows = _rows(path)
    names = ["month", "year", "lon", "lat", "depth", "observation"]
    records = []
    header_found = False
    for row in rows:
        if not header_found:
            # the rows of notes above the header, whose first cell is "month"
            header_found = str(row.get(0, "")).strip().lower() == "month"
            continue
        records.append([row.get(i, np.nan) for i in range(len(names))])
    if not header_found:
        raise ValueError("the Tagliabue et al. workbook has no header row starting 'month'")
    df = pd.DataFrame.from_records(records, columns=names).apply(pd.to_numeric, errors="coerce")
    keep = (
        df["observation"].notna() & (df["observation"] >= 0)
        & df["month"].between(1, 12) & df["year"].between(1900, 2100)
        & df["lat"].between(-90, 90) & df["lon"].between(-180, 360)
        & df["depth"].notna() & (df["depth"] >= 0)
    )
    df = df[keep].reset_index(drop=True)
    df["year"] = df["year"].astype(int)
    df["month"] = df["month"].astype(int)
    # a cast: its position and month
    df["station"] = (
        df["lat"].round(2).astype(str) + "_" + df["lon"].round(2).astype(str)
        + "_" + df["year"].astype(str) + "_" + df["month"].astype(str)
    )
    return df


def _xyz(lat, lon):
    """Points on the sphere, in km, for distances between them."""
    la, lo = np.radians(lat), np.radians(lon)
    return np.c_[np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)] * 6371.0


def merge(geotraces, tagliabue):
    """The two sources as one DataFrame of COLUMNS: a Tagliabue station within
    SAME_CAST_KM of a GEOTRACES one of the same year and month left out, exact duplicates
    and values above MAX_NM too, and longitudes made -180 to 180."""
    from scipy.spatial import cKDTree

    tagliabue = tagliabue.copy()
    dropped = set()
    for (year, month), group in tagliabue.groupby(["year", "month"]):
        same = geotraces[(geotraces["year"] == year) & (geotraces["month"] == month)]
        if same.empty:
            continue
        casts = same.drop_duplicates("station")
        tree = cKDTree(_xyz(casts["lat"].to_numpy(), casts["lon"].to_numpy()))
        ours = group.drop_duplicates("station")
        distance, _ = tree.query(_xyz(ours["lat"].to_numpy(), ours["lon"].to_numpy()))
        dropped |= set(ours["station"].to_numpy()[distance <= SAME_CAST_KM])
    tagliabue = tagliabue[~tagliabue["station"].isin(dropped)]
    df = pd.concat(
        [geotraces[POINT_COLUMNS].assign(source=SOURCES[1]), tagliabue[POINT_COLUMNS].assign(source=SOURCES[0])],
        ignore_index=True,
    )
    df["lon"] = ((df["lon"] + 180) % 360) - 180
    df = df[df["observation"] <= MAX_NM]
    return df.drop_duplicates(subset=POINT_COLUMNS).reset_index(drop=True)[COLUMNS]


def download_all(variables=None):
    """Download both sources and merge them, the files removed after. Returns
    ({"iron": DataFrame}, url). The download callback of data_store.geotraces."""
    folder = tempfile.mkdtemp(prefix="oceanval_iron_")
    try:
        print("Downloading the Tagliabue et al. dissolved iron compilation (2 MB)")
        workbook = os.path.join(folder, "tagliabue.xlsx")
        _fetch(TAGLIABUE_URL, workbook)
        tagliabue = read_tagliabue(workbook)
        print("Asking BODC for the GEOTRACES IDP2025 package")
        filename = _package_name()
        print("Downloading the GEOTRACES IDP2025 package (260 MB)")
        package = os.path.join(folder, "idp2025.zip")
        _fetch(PACKAGE_URL.format(filename=filename), package)
        netcdf = _seawater_netcdf(package, folder)
        os.remove(package)
        geotraces = read_geotraces(netcdf)
        return {"iron": merge(geotraces, tagliabue)}, GEOTRACES_URL
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _cut(df, start_year, end_year, lon_lim, lat_lim):
    """The rows of df in the years and the box (None for no limit)."""
    keep = (df["year"] >= start_year) & (df["year"] <= end_year)
    if lon_lim is not None:
        keep &= (df["lon"] >= lon_lim[0]) & (df["lon"] <= lon_lim[1])
    if lat_lim is not None:
        keep &= (df["lat"] >= lat_lim[0]) & (df["lat"] <= lat_lim[1])
    return df[keep].reset_index(drop=True)


def _without_store(variable):
    """The variable's rows, downloaded once per process when there is no store."""
    with _lock:
        if variable not in _read:
            frames, _ = download_all()
            _read.update(frames)
        return _read[variable]


def sampling_path(out):
    """Where the year and source of the observations of the matchup out (its csv) are kept:
    not a .csv, which the report would take for a matchup."""
    return out.replace(".csv", "_sampling.csv.gz")


def save_sampling(df, out):
    """Keep the year and the source of the observations df (download_point_data's) that the
    matchup out (its csv) was offered, beside it (sampling_path), and return df without its
    source, as matching takes it."""
    if "source" not in df.columns:
        return df
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    df[[x for x in SAMPLING_COLUMNS if x in df.columns]].to_csv(sampling_path(out), index=False)
    return df.drop(columns="source")


def download_point_data(recipe, start_year, end_year, lon_lim, lat_lim):
    """A geotraces recipe's observations for the years and box, as ices.download_point_data
    gives ICES's, with each value's source (see save_sampling). recipe is the dict
    add_point_comparison keeps, with its "variable"."""
    variable = recipe["variable"]
    if start_year > end_year:
        return pd.DataFrame(columns=COLUMNS)
    stored = data_store.geotraces([variable], download_all)
    df = stored[variable] if stored is not None else _without_store(variable)
    df = _cut(df, start_year, end_year, lon_lim, lat_lim)
    print(f"{len(df)} dissolved iron observations (GEOTRACES IDP2025 and Tagliabue et al.) passed quality control")
    return df

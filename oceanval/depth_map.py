"""The map of the total depth of the water in NEMO, ROMS and FVCOM output, for the user to check.

OceanVal finds the thickness of the cells of NEMO output (oceanval.nemo), and works out that of the others itself
(oceanval.roms, oceanval.fvcom), and says so where a simulation is validated or analyzed. A thickness that is wrong gives
wrong depths everywhere, and cannot be seen in a line of text, so beside that line is a button for this map: the thickness of
the cells of each water column added up, which has to be the depth of the sea there.

- NEMO: the sum of the thickness found (nemo.total_depth), at the first time of the file, of the cells of water alone: a file
  can have one on land and below the sea bed too, where the output has no values.
- ROMS: the sum of the layers as matchups and analyses have them (roms.total_depth), at the first time of the file.
- FVCOM: h + zeta at the first time, which its sigma layers share out (fvcom.total_depth), on its own mesh.

The map is made in a process of its own (main), as netCDF is read there by nctoolkit too, which knows nothing of the lock the
window's reads hold (oceanval.netcdf_lock), and is kept until its file changes. The page draws it with OceanValGUI.depthMap
(data/gui.js).
"""

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import traceback
from typing import NamedTuple

from oceanval import nemo, netcdf_lock, processes, roms

# what the hover box calls the values
NAME = "Total depth (m)"
MARKER = "\x1eoceanval-depth-map "
# the seconds a map can take
TIMEOUT = 600
# how many maps are kept
KEPT = 8

FVCOM_NOTE = (
    "This is FVCOM output, so OceanVal works out its cell thickness from its sigma levels, bathymetry (h) and surface "
    "elevation (zeta)."
)


class Source(NamedTuple):
    """The file the total depth of a simulation is worked out from, the model it is of ("nemo", "roms" or "fvcom": raw FVCOM
    output), and for NEMO what says which cells are water (nemo.Water), if anything does."""

    path: str
    model: str
    water: tuple | None = None


def fvcom_source(paths):
    """The Source of raw FVCOM output, from one file of each of its file types: the first with h, and one with zeta before one
    with none. None if none has h."""
    import netCDF4

    without = None
    for path in dict.fromkeys(str(path) for path in paths):
        try:
            with netcdf_lock.LOCK, netCDF4.Dataset(path) as data:
                names = set(data.variables)
        except OSError:
            continue
        if {"h", "nv"} <= names:
            if "zeta" in names:
                return Source(path, "fvcom")
            without = without or Source(path, "fvcom")
    return without


def source(found, paths=(), fvcom_paths=()):
    """The Source of a simulation, or None if it has none: found is what there is of NEMO or ROMS in it (nemo.Found,
    roms.Found or None), paths files of it, and fvcom_paths those of its variables that are raw FVCOM output."""
    if isinstance(found, roms.Found) and found.thickness:
        return Source(found.thickness, "roms")
    if isinstance(found, nemo.Found):
        with netcdf_lock.LOCK:
            made = nemo.total_depth_from(found, paths)
        return made and Source(made[0], "nemo", made[1])
    return fvcom_source(fvcom_paths) if fvcom_paths else None


def sources(placed, found, streams=None):
    """{name of a simulation: its Source}, of those with one: placed is {name: its variables' rows (see
    analysis.locate_rows)}, found {name: what there is of NEMO or ROMS in it} and streams {name: its file types}."""
    each = {}
    for name, rows in placed.items():
        firsts = [row["files"][0] for row in rows if row.get("files")]
        firsts += [stream["files"][0] for stream in (streams or {}).get(name) or ()]
        meshes = [row["files"][0] for row in rows if row.get("fvcom") and row.get("files")]
        each[name] = source(found.get(name), firsts, meshes)
    return {name: one for name, one in each.items() if one is not None}


# ---- in the process that makes the map ----


def in_words(value):
    """A depth, in metres: to 10 cm where it is shallow."""
    return f"{value:,.0f}" if abs(value) >= 100 else f"{value:.1f}"


def make(which):
    """The map of the total depth of a Source (see the module): {"item" (a Bokeh json_item), "notes", "words"}."""
    import numpy as np
    import xarray as xr

    from oceanval import fvcom as fvcom_mod
    from oceanval import viewer_catalogue, viewer_mesh, viewer_plots

    path, fvcom = which.path, which.model == "fvcom"
    if which.model == "nemo":
        ds, at_rest = nemo.total_depth(path, which.water)
    else:
        ds, at_rest = (fvcom_mod if fvcom else roms).total_depth(path)
    mesh = None
    with netcdf_lock.LOCK:
        with xr.open_dataset(ds[0], decode_times=False) as data:
            depth = data[roms.TOTAL_DEPTH].squeeze(drop=True).load()
        if fvcom:
            # its places are the mesh's own
            mesh = viewer_mesh.Mesh.read(path)
            depth = xr.DataArray(depth.values.ravel(), dims=("node",))
            about = {"mesh": "node", "horizontal": ["node"], "lon": None, "lat": None}
        else:
            about = viewer_catalogue.describe_variables(depth.to_dataset(name=roms.TOTAL_DEPTH), None)[roms.TOTAL_DEPTH]
    values = depth.values[np.isfinite(depth.values)]
    if not values.size:
        raise ValueError("No cell has a depth.")
    low, high = float(values.min()), float(values.max())
    # the depths' own limits, if they are below 0 somewhere: map_plot would make the colours symmetric about it
    limits = {"vmin": low, "vmax": high} if low < 0 < high else {}
    item, notes, _ = viewer_plots.map_plot(
        depth, about, NAME, cmap="viridis", coast=viewer_plots.has_geoviews(), mesh=mesh, **limits
    )
    # (a thickness at rest is of no time)
    when = "" if which.model == "nemo" and at_rest else ", at the first time"
    words = f"From {in_words(low)} to {in_words(high)} m deep{when} in {os.path.basename(path)}"
    words += ", with the sea surface at rest." if at_rest else "."
    if low < 0:
        words += " Below 0, the sea bed is above the sea surface."
    return {"item": item, "notes": notes, "words": words}


def main():
    """What the process runs: the request is JSON on standard input, and the reply on standard output, after MARKER."""
    request = json.loads(sys.stdin.read())
    out = sys.__stdout__
    try:
        reply = make(Source(**request))
    except Exception as error:  # noqa: BLE001 - told to the page
        traceback.print_exc()
        reply = {"error": " ".join(str(error).split())[:400] or type(error).__name__}
    out.write(MARKER + json.dumps(reply) + "\n")
    out.flush()


# ---- in the window ----


def _made(which):
    """The reply of a process of its own for the Source which."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = f"import sys; sys.path.insert(0, {root!r}); from oceanval.depth_map import main; main()"
    process = processes.Popen(
        [sys.executable, "-u", "-c", code], env=dict(os.environ, MPLBACKEND="Agg"), stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        start_new_session=True,
    )
    try:
        said, _ = process.communicate(json.dumps(which._asdict()), timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        return {"error": f"It took more than {TIMEOUT // 60} minutes."}
    # (not by splitlines, which ends a line at the marker's own first character)
    _, _, answer = said.partition(MARKER)
    with contextlib.suppress(ValueError):
        return json.JSONDecoder().raw_decode(answer)[0]
    print(said[-2000:], file=sys.stderr)
    return {"error": "The process that makes it stopped."}


_kept = {}
_lock = threading.Lock()


def reply(which):
    """(the HTTP status, the page's reply) for the Source which: {"ok", "item", "notes", "words"}, or {"ok": False, "error"}.
    A map is made once, and one at a time."""
    if which is None:
        return 409, {"ok": False, "error": "This step is over."}
    which = Source(*which)
    which = which._replace(water=which.water and tuple(which.water))
    with _lock:
        try:
            seen = os.stat(which.path)
        except OSError:
            return 200, {"ok": False, "error": f"{which.path} cannot be read."}
        key = (*which, seen.st_mtime_ns, seen.st_size)
        if key not in _kept:
            made = _made(which)
            if "error" in made:
                return 200, {"ok": False, "error": f"The total depth could not be worked out: {made['error']}"}
            while len(_kept) >= KEPT:
                del _kept[next(iter(_kept))]
            _kept[key] = made
        return 200, {"ok": True, **_kept[key]}

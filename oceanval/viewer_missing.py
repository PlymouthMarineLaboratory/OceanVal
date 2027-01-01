"""What the viewer's setup page assumes to be missing values, before the
output is read in full: the value many cells of the model data share in every
file (see oceanval.missing_probe, which Analyze uses), or, for a NEMO-ERSEM
simulation, 0. The page puts the answer in its missing value rows to be
checked; nothing here is applied until Continue is pressed with the rows as
they are.
"""

import numpy as np

from oceanval import missing_probe, viewer_catalogue
from oceanval.netcdf_lock import LOCK

# what Delft3D 4 writes in the layers of its z grid that are below the bed or above the water, which its files do not say
DELFT3D = -999.0


def guess(simdir, ndown, exclude="", require="", stopped=lambda: False, keep=None, paths=None):
    """{"value": the value many cells share, as a string as a box holds it, or
    None, "ersem": whether the variables are those of a NEMO-ERSEM simulation}
    for the output ndown directories below simdir that pass the file filters
    (words separated by spaces, as scan takes them). It looks at the first
    variable that can be mapped, in the first file type that has one. It
    never raises.

    stopped() is asked whether the answer is still wanted, between the file
    types read and before the files are looked at: a guess the user has moved
    on from gives up rather than hold oceanval.netcdf_lock.LOCK, which the
    viewer's own reading of the output needs.

    paths, if given, are the simulation's files, found already, so its
    directories are not walked again (see viewer_catalogue.scan).

    keep(catalogue), if given, is offered what was read of the output: the
    window keeps it for Continue to carry on with, as it is the very reading
    the viewer needs (see viewer_app._viewer_taken). Whatever keep does not
    take is closed here, so no reading is ever left open by mistake.
    """
    nothing = {"value": None, "ersem": False}
    try:
        found = viewer_catalogue.scan(
            simdir, ndown, exclude, require, stopped=stopped, wait=False, paths=paths
        )
    except Exception:  # noqa: BLE001 - no files, or unreadable ones, are told by the page's own check
        return nothing
    taken = False
    try:
        answer = guess_from(found, stopped)
        # offered only once the reading is whole, and only if it is still wanted
        taken = bool(keep is not None and not stopped() and keep(found))
        return answer
    except Exception:  # noqa: BLE001 - a guess must not stop the page
        return nothing
    finally:
        if not taken:
            found.close()


def guess_from(found, stopped=lambda: False):
    """The guess (see guess) from output read already: a viewer_catalogue
    scan, which is left open. The viewer's own reading uses it when the
    search was dropped before it had finished (see
    viewer_app._viewer_read). It never raises."""
    nothing = {"value": None, "ersem": False}
    try:
        from oceanval.recipes_gui import is_likely_nemo_ersem

        names = sorted({name for stream in found.streams for name in stream["variables"]})
        value = _delft3d(found, stopped)
        for stream in found.streams if value is None else ():
            name = next((name for name, about in stream["variables"].items() if viewer_catalogue.mappable(about)), None)
            if name:
                if stopped():
                    return nothing
                value = missing_probe.probe(stream["files"], name)
                break
        return {"value": value, "ersem": bool(is_likely_nemo_ersem(names))}
    except Exception:  # noqa: BLE001 - a guess must not stop the page
        return nothing


def _delft3d(found, stopped):
    """"-999" if the output is Delft3D 4's and has it, unmarked, in the first or the last layer of a variable at its first time,
    else None. Only those two layers are read."""
    for stream in found.streams:
        for name, about in stream["variables"].items():
            if not str(about["vertical"]).lower().startswith("kmaxout") or about["levels"] < 2 or not about["horizontal"]:
                continue
            if stopped():
                return None
            with LOCK, viewer_catalogue.open_dataset(stream["files"][0]) as ds:
                variable = ds[name]
                if {"_FillValue", "missing_value"} & {*variable.attrs, *variable.encoding}:
                    return None
                rest = {dim: 0 for dim in variable.dims if dim not in (*about["horizontal"], about["vertical"])}
                ends = variable.isel({**rest, about["vertical"]: [0, -1]}).values
            return f"{DELFT3D:g}" if (np.asarray(ends) == DELFT3D).any() else None
    return None

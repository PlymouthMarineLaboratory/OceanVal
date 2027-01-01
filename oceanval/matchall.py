import contextlib
import copy
import functools
import traceback
from collections import namedtuple
import gc
import json
import queue
import sys
import threading
import time
from oceanval.quiet_nc import nc
import re
import importlib
import glob
import subprocess
import platform
if platform.system() == "Linux":
    import multiprocessing as mp
    from multiprocessing.managers import SyncManager
else:
    import multiprocess as mp
    from multiprocess.managers import SyncManager
import pathlib
import os
import numpy as np
import pandas as pd
import string
import tempfile
import random
import warnings
import pickle
import shutil
import xarray as xr
import oceanval.parsers as parsers
from oceanval.session import session_info
from oceanval.parsers import Validator, definitions, point_files
from tqdm import tqdm
from oceanval.utils import extension_of_directory
from oceanval import cdo_check, file_workers, unfinished
from oceanval import domain_mask as domain_mask_mod
from oceanval.parsers import generate_mapping
from oceanval.gridded import gridded_matchup, retry_failed_gridded, _lonlat_bounds
from oceanval.fvcom import fvcom_times, is_fvcom
from oceanval import fvcom as fvcom_mod
from oceanval import data_store as obs_store
from oceanval import cdo_watch
from oceanval import viewer_times
from oceanval import extent
from oceanval import grid_beside
from oceanval import grid_cells
from oceanval import glodap
from oceanval import hansell
from oceanval import iron
from oceanval import nsbs
from oceanval import ices
from oceanval import en4
from oceanval import thinning as thinning_mod
from oceanval import wod
from oceanval import strat_match
from oceanval import stratification
from oceanval import live
from oceanval import surface
from oceanval import model_check
from oceanval import model_expr
from oceanval import nemo
from oceanval import netcdf_lock
from oceanval import prompts
from oceanval import roms
from oceanval import selection
from oceanval import server_trouble
from oceanval import time_res
from oceanval import time_stamps
from oceanval import user_cache
from oceanval import viewer_catalogue

# the module that downloads each built-in point source, by the "kind" of the
# recipe dict add_point_comparison keeps
POINT_SOURCES = {
    "ices": ices, "glodapv3": glodap, "hansell": hansell, "nsbs": nsbs, "en4": en4, "geotraces": iron, "wod": wod,
}


def climatological(point_time_res):
    """Whether point observations are matched without their year (Month, or
    Month and day): then every year of the observations is used, whatever the
    years of the simulation or of the dataset's start and end."""
    return "year" not in point_time_res


def recipe_years(recipe, variable, start, end):
    """The years of a built-in point source to download: its whole record
    (its coverage in the recipe catalogue; ICES from 1900 to this year), for
    observations matched without their year. start and end if no record is
    known."""
    # not "from oceanval import create_recipes": that name is the function
    from oceanval.create_recipes import POINT_RECIPE_CATALOGUE

    kind = recipe.get("kind", "ices")
    if kind == "ices":
        return 1900, max(end, time.localtime().tm_year)
    for entry in POINT_RECIPE_CATALOGUE:
        if entry["recipe"] == kind and entry["variable"] == recipe.get("variable", variable):
            first, last = entry.get("coverage", {}).get("range") or (None, None)
            if first is not None:
                return first, (last if last is not None else max(end, time.localtime().tm_year))
    return start, end


def read_point(ff, nrows = None):
    try:
        df = pd.read_csv(ff, nrows=nrows)   
        return df
    except:
        pass 
    compressions = ['infer', 'gzip', 'bz2', 'zip', 'xz']
    for compression in compressions: 
        try:
            df = pd.read_csv(ff, compression = compression, nrows=nrows)   
            return df
        except:
            pass
    raise ValueError(f"Could not read file {ff} with any of the following compression types: {compressions}. Error: {e}")



def _axis_name(da, axis):
    """The name of da's longitude, latitude or time coordinate, or None if it has none"""
    try:
        for x in da.metpy.coordinates(axis):
            return x.name
    except AttributeError:
        return None


def _vertical_coordinates(ff, var):
    """
    The names of the coordinates of var in ff that are neither horizontal
    nor time. The file's header is read only: xarray opens lazily, so the
    coordinates are read but not the variable's values, whatever the length
    of the run.
    """
    # times are not decoded: xarray refuses some that CF allows (months since 1965 in WOA23)
    with xr.open_dataset(ff, decode_times=False) as ds:
        for name in ds[var].coords:
            attrs = ds.coords[name].attrs
            if " since " in str(attrs.get("units", "")):
                # times, which metpy would read as units of their own (pint cannot)
                attrs.pop("units")
                attrs["axis"] = "T"
        horizontal = [_axis_name(ds[var], axis) for axis in ["longitude", "latitude", "time"]]
        coords = [x for x in list(ds[var].coords) if x not in horizontal]
        coords = [x for x in coords if "time" not in x.lower()]
        # ROMS and CROCO files can have variables of the numbers of their rows and columns (xi_rho and eta_rho) too
        return [roms.LEVELS] if roms.LEVELS in coords else coords


def _header_levels(ff, variable):
    """
    The levels of variable in ff, sorted, read from its vertical coordinate
    (a 1D coordinate, so only its values are read, not the variable's).
    Returns None if the levels cannot be read this way, so the caller can
    ask nctoolkit instead.
    """
    try:
        coords = _vertical_coordinates(ff, variable)
        if len(coords) != 1:
            return None
        with xr.open_dataset(ff, decode_times=False) as ds:
            z = ds[coords[0]]
            if z.ndim != 1:
                return None
            return sorted(set(float(x) for x in z.values))
    except Exception:
        return None


def is_z_up(ff, variable=None):
    """
    Whether the first vertical level of variable (the file's first variable
    if None) is at the bottom, as its vertical coordinate's positive
    attribute says: True for "up", False for "down". The variable can have
    a time dimension or not, as a static cell thickness has none. NEMO output
    whose levels do not say has the surface first, as NEMO writes it, unless
    their depths run the other way (nemo.bottom_first), and ROMS output has the
    bottom first (roms.bottom_first).
    """
    import netCDF4 as nc4

    try:
        if variable is None:
            var = nc.open_data(ff, checks=False).variables[0]
        else:
            var = variable
        coords = _vertical_coordinates(ff, var)
    except Exception:
        found = None if variable is None else nemo.bottom_first(ff, variable)
        if found is None and variable is not None:
            found = roms.bottom_first(ff, variable)
        if found is not None:
            return found
        raise ValueError(
            f"Could not read the vertical axis of {variable or 'the first variable'} in {ff}."
        )

    said = None
    if len(coords) == 1:
        with nc4.Dataset(ff) as ds:
            said = getattr(ds.variables[coords[0]], "positive", None)
    if said not in ("up", "down"):
        # (NEMO without XIOS writes "unknown")
        found = nemo.bottom_first(ff, var)
        if found is None:
            found = roms.bottom_first(ff, var)
        if found is not None:
            return found

    if len(coords) == 0:
        raise ValueError(
            f"{var} in {ff} has no vertical coordinate, so OceanVal cannot tell whether "
            "its first level is the surface."
        )
    if len(coords) > 1:
        raise ValueError(
            f"{var} in {ff} has more than one possible vertical coordinate "
            f"({', '.join(coords)}), so OceanVal cannot tell whether its first level is the surface."
        )
    if said is None:
        raise ValueError(
            f"The vertical coordinate {coords[0]} of {var} in {ff} has no positive "
            "attribute, so OceanVal cannot tell whether its first level is the surface. "
            'Add one: "down" if depths increase downwards, as in NEMO, e.g. '
            f"ncatted -a positive,{coords[0]},c,c,down {ff}"
        )
    return said != "down"


def _levels_are_heights(ff, variable):
    """
    Whether the vertical levels of variable in ff are heights, i.e. its
    vertical coordinate is positive up or has negative values, not the
    depths, positive down, that matching on z-levels needs. Levels whose
    direction cannot be read are taken as depths.
    """
    levels = _header_levels(ff, variable)
    if levels is None:
        with warnings.catch_warnings(record=True):
            ds = nc.open_data(ff, checks=False)
            ds.subset(variables=variable)
            levels = ds.levels
    if len(levels) < 2:
        return False
    if min(levels) < 0:
        return True
    try:
        return is_z_up(ff, variable)
    except ValueError:
        return False


def _thickness_from_file(path):
    """
    The name of the thickness variable in a thickness file: its only
    variable, or the one with cell_thickness in its name.
    """
    import netCDF4 as nc4

    variables = nc.open_data(path, checks=False).variables
    # CDO, which OceanVal uses, leaves out a 4D variable whose first
    # dimension is not a time axis, as e3t_0(t, z, y, x) in NEMO mesh files
    with nc4.Dataset(path) as ds:
        skipped = [name for name, x in ds.variables.items() if x.ndim == 4 and name not in variables]
    if len(skipped) > 0:
        raise ValueError(
            f"{', '.join(skipped)} in {path} cannot be read by CDO, which OceanVal uses: it is "
            "4D and its first dimension is not a time axis, as e3t_0(t, z, y, x) is in NEMO "
            "mesh files. Give a file with only the thickness in it, without that dimension, "
            f"e.g. made with: ncks -v {skipped[0]} {path} thickness_4d.nc && ncwa -a t thickness_4d.nc thickness.nc"
        )
    if len(variables) == 1:
        return variables[0]
    named = [x for x in variables if "cell_thickness" in x]
    if len(named) == 1:
        return named[0]
    raise ValueError(
        f"The thickness file {path} has more than one variable ({', '.join(variables)}), so "
        "OceanVal cannot tell which is the cell thickness. Give a file with only the thickness "
        f"in it, e.g. made with: ncks -v e3t {path} thickness.nc"
    )


def thickness_in(path):
    """
    (a file CDO can read, the name of the cell thickness in it) for a thickness
    file: the one given, its variable as _thickness_from_file tells it. A file
    of NEMO's with other variables in it (output, or a mesh_mask.nc or
    domain_cfg.nc) has it by what its variables are called and described as
    (see oceanval.nemo), and if CDO leaves it out (see _thickness_from_file),
    or it does not say where its cells are or has them below the sea bed too,
    as in a mesh file, the file is a copy with it alone, of the water, at its
    first time, kept as long as this Python runs. A file of ROMS output has none:
    the file is of what is worked out from it (see oceanval.roms).
    """
    if (path, roms.THICKNESS) not in _cut_down and roms.works_out(path):
        ds = roms.thickness_dataset(path)
        nc.session.append_safe(ds[0])
        _cut_down[path, roms.THICKNESS] = ds
    if (path, roms.THICKNESS) in _cut_down:
        return _cut_down[path, roms.THICKNESS][0], roms.THICKNESS
    found = nemo.thickness_of(path)
    try:
        name = _thickness_from_file(path)
        if found is None or "cell_thickness" in name:
            return path, name
    except ValueError:
        if found is None:
            raise
    placed, places, time, water = nemo.whereabouts(path, found.name)
    if placed and water is None and found.name in nc.open_data(path, checks=False).variables:
        return path, found.name
    if (path, found.name) not in _cut_down:
        ds = nc.open_data(path, checks=False)
        first = f"-d {time},0 " if time else ""
        ds.nco_command(f"ncks -C {first}-v {','.join([found.name, *places, *(water[1] if water else [])])}")
        if time:
            # a time CDO may not know as one
            ds.nco_command(f"ncwa -a {time}")
        if len(places) > 1:
            lon, lat = places[:2]
            ds.nco_command(
                f"ncatted -a coordinates,{found.name},o,c,'{lon} {lat}' "
                f"-a units,{lon},o,c,degrees_east -a units,{lat},o,c,degrees_north"
            )
        if water:
            ds.cdo_command(f"expr,'{found.name}={found.name}*({water[0]})'")
            ds.as_missing(0)
        ds.run()
        nc.session.append_safe(ds[0])
        _cut_down[path, found.name] = ds
    return _cut_down[path, found.name][0], found.name


# (path, variable) -> the copy of a mesh file made by thickness_in
_cut_down = {}


def _thickness_and_depths(ds_selected, as_missing, invert):
    """The model's cell thickness, from ds_selected, its selected variable,
    with as_missing set missing, as (bathymetry, thickness, depths): the
    thickness as it is in the files, for the bathymetry, the thickness with
    the sea surface at the top (inverted, if invert), and the depth of the
    middle of each cell. ds_selected is not changed."""
    ds_thickness = ds_selected.copy()
    if as_missing is not None:
        ds_thickness.as_missing(as_missing)
    ds_thickness.run()
    bathymetry = ds_thickness.copy()
    if invert:
        ds_thickness.invert_levels()
        ds_thickness.run()
    ds_thickness_sim = ds_thickness.copy()

    ds_depths = ds_thickness.copy()
    ds_depths.vertical_cumsum()
    ds_thickness / 2
    ds_depths - ds_thickness
    ds_depths.run()
    ds_depths.rename({ds_depths.variables[0]: "depth"})
    ds_depths.run()
    return bathymetry, ds_thickness_sim, ds_depths


def _thickness_levels(ds_thickness, thickness, label):
    """
    The selection of thickness from ds_thickness, as long as it has more
    than one level: an empty selection would leave CDO waiting for ever
    """
    contents = ds_thickness.contents
    var_sel = contents.loc[(contents.variable == thickness) & (contents.nlevels > 1)].variable
    if len(var_sel) == 0:
        raise ValueError(
            f"The thickness, {label}, has only one vertical level as CDO reads it, so it "
            "cannot be the cell thickness."
        )
    return list(var_sel)


def _thickness_file(paths, thickness):
    """
    The first of paths with a variable named exactly thickness. Only the
    exact name will do: model output can have other variables with it in
    their names, such as ERSEM's depth integrated trends (O3_c_e3t).
    """
    similar = set()
    for ff in paths:
        print("Checking file for thickness: " + ff)
        # do this quietly
        with warnings.catch_warnings(record=True):
            variables = nc.open_data(ff, checks=False).variables
        if thickness in variables:
            return ff
        similar.update(x for x in variables if thickness in x)
    message = f"No variable named {thickness} was found in the simulation output."
    if len(similar) > 0:
        message += f" Variables with {thickness} in their names: {', '.join(sorted(similar))}."
    message += " Give the exact name of the cell thickness variable as thickness, or a thickness file."
    raise ValueError(message)


def _fvcom_layered_file(all_df, comparisons):
    """An FVCOM file and a variable in it, of the first of comparisons
    ((variable, source)), whose model variable's first name is it."""
    for vv, source in comparisons:
        rows = all_df.loc[all_df.variable == vv].dropna(subset=["model_variable", "example_file"])
        if len(rows) > 0:
            return rows.example_file.iloc[0], model_expr.names(rows.model_variable.iloc[0])[0]
    raise ValueError("Unable to find a file of the FVCOM output to work out the depths of its sigma layers from")


def _check_water_column_variables(comparisons, all_df):
    """
    Stop if a comparison through the water column has a model variable with
    only one vertical level, such as a sea surface temperature: matched at
    depth it gives nothing, without saying why.

    comparisons is a list of (variable, source), all_df the mapping of each
    variable to its model variable and an example file.
    """
    for vv, source in comparisons:
        rows = all_df.loc[all_df.variable == vv].dropna(subset=["model_variable", "example_file"])
        if len(rows) == 0:
            continue
        name = model_expr.names(rows.model_variable.iloc[0])[0]
        ff = rows.example_file.iloc[0]
        with warnings.catch_warnings(record=True):
            contents = nc.open_data(ff, checks=False).contents
        nlevels = contents.loc[contents.variable == name].nlevels
        if len(nlevels) > 0 and int(nlevels.iloc[0]) == 1:
            depths = definitions[vv].gridded_comparisons.get(source, {}).get("depth_mean")
            if depths:
                raise ValueError(
                    f"{name} in {os.path.basename(ff)} has only one vertical level, so {vv} ({source}), "
                    f"which is a mean over {depths[0]:g}-{depths[1]:g} m, cannot be matched. Give the model's "
                    "3D variable as model_variable."
                )
            raise ValueError(
                f"{name} in {os.path.basename(ff)} has only one vertical level, so {vv} ({source}) "
                "cannot be matched through the water column. Give the model's 3D variable as "
                "model_variable, or set vertical=False."
            )


def _checked_cores(cores):
    """matchup's cores, checked: the default, 6, is cut to the system's."""
    if cores == 6:
        if cores > os.cpu_count():
            cores = os.cpu_count()
            print(
                f"Setting cores to {cores} as this is the number of cores available on your system"
            )
    # error for cores < 1
    if cores < 1:
        raise ValueError("cores must be a positive integer")
    return cores


def _checked_limits(lon_lim, lat_lim):
    """matchup's lon_lim and lat_lim, checked: both None, or both lists of
    two numbers."""
    if lon_lim is None and lat_lim is None:
        return None, None
    if lon_lim is None or lat_lim is None:
        raise TypeError("lon_lim and lat_lim must be lists")
    if len(lon_lim) != 2 or len(lat_lim) != 2:
        raise ValueError(
            "lon_lim and lat_lim must be lists of two floats, e.g. [-18, 9] and [42, 63]"
        )
    return list(lon_lim), list(lat_lim)


def _checked_missing(as_missing):
    """matchup's as_missing, checked: None, a number, or a list of them."""
    if as_missing is None:
        return None
    if isinstance(as_missing, list):
        for am in as_missing:
            if not isinstance(am, (int, float)):
                raise TypeError("as_missing list elements must be float or int")
    elif not isinstance(as_missing, (int, float)):
        raise TypeError("as_missing must be a float, int, list or None")
    return as_missing


def _model_box(path, model_variable):
    """The model's extent, ([lon_min, lon_max], [lat_min, lat_max]), from the
    cells of its first file that have values (see oceanval.extent): NEMO puts
    the cells of the land processors it leaves out at lon -1, lat -1, so the
    whole grid can be far larger than its domain. The whole grid if they can
    not be told."""
    if session_info.get("fvcom", False):
        # raw FVCOM output, which CDO cannot read: the extent of the nodes of its mesh
        return fvcom_mod.fvcom_extent(path)
    found_names = model_expr.names(str(model_variable))
    name = found_names[0] if found_names else None
    found = extent.of_file(path, name, session_info.get("as_missing"))
    if found is None:
        lon_min, lon_max, lat_min, lat_max = _lonlat_bounds(nc.open_data(path, checks=False))
    else:
        lon_min, lon_max, lat_min, lat_max = extent.box(*found)
    return [lon_min, lon_max], [lat_min, lat_max]


def _checked_overwrite(overwrite):
    """matchup's overwrite, checked: True, False, or a list of variables or
    "variable/source"."""
    if not isinstance(overwrite, bool):
        if not isinstance(overwrite, (list, tuple)):
            raise TypeError('overwrite must be a boolean, or a list of variables or "variable/source"')
        # none of them
        overwrite = selection.check_variables(overwrite, name="overwrite") if overwrite else False
    return overwrite


def _full_out_dir(out_dir):
    """matchup's out_dir, checked, as a full path."""
    if not isinstance(out_dir, str):
        raise TypeError("out_dir must be a string")
    return os.path.abspath(os.path.expanduser(out_dir))


def _saved_titles(out_dir):
    """The report's names of the variables matched up in out_dir before."""
    ff = out_dir + "oceanval_matchups/short_titles.pkl"
    if os.path.exists(ff):
        with open(ff, "rb") as f:
            return pickle.load(f)
    return dict()


# matchup arguments for raw FVCOM output that are no longer needed: it is found
# from its files, and nctoolkit's open_fvcom matches it up on its own mesh
REMOVED_FVCOM = ("fvcom", "fvcom_res", "fvcom_min_depth", "fvcom_max_depth", "fvcom_dz")


def _check_removed(removed):
    """Stop for keyword arguments matchup does not take, saying what to do
    for those it took for FVCOM output (REMOVED_FVCOM)."""
    gone = [x for x in removed if x in REMOVED_FVCOM]
    if gone:
        raise TypeError(
            f"matchup no longer takes {', '.join(gone)}: raw FVCOM output is found from its files and "
            "matched up on its own mesh, so nothing needs to be said about it. Remove "
            f"{'it' if len(gone) == 1 else 'them'} from the matchup call."
        )
    if removed:
        raise TypeError(f"matchup() got an unexpected keyword argument '{next(iter(removed))}'")


def _exit_with(parent):
    """Run in a Manager's server process: exit once parent, the process that
    started it, is gone. A crash or SIGKILL of the parent runs no atexit, so
    nothing else would stop the server, which would run for ever.

    The server's own parent is not always parent: with the forkserver start
    method (the default from Python 3.14) it is the forkserver process, which
    itself exits when parent does. So watch the parent this process has now,
    not parent's pid (taking that one made the server exit at once, and
    matchup() fail with an EOFError)."""
    watched = os.getppid()

    def watch():
        while os.getppid() == watched:
            time.sleep(1)
        os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


def _manager():
    """A started multiprocessing Manager whose server exits with this process
    (see _exit_with). Every Manager is made with this, when it is needed,
    never at import."""
    manager = SyncManager()
    manager.start(initializer=_exit_with, initargs=(os.getpid(),))
    return manager


class _Told:
    """Tells the oceanval window of each matchup as it is started, made or
    not (see oceanval.prompts.tell), how many of its model files have been
    read and whether its observations have been, for its grid of them, and
    the interim report's builder, if there is one, of those made. At a
    terminal nothing is told."""

    def __init__(self, builder):
        self.builder = builder
        # those made or kept, as (kind, variable, source, layer), for the
        # record of the run (see selection.save_last_run)
        self.made_keys = []
        # when each matchup's count of files read was last told
        self.counted = {}
        # what is said of the matchups not made, and what went wrong with those an error stopped
        self.reasons = []
        self.errors = []

    def _clock(self):
        """The time the counts of files read are spaced by, in seconds."""
        return time.monotonic()

    def files(self, kind, variable, source, total, done, layer=None, finished=False):
        """Tell how many of the total model files of a matchup have been read,
        done (None while it is not known), at most every cdo_watch.EVERY
        seconds, but always the first count, of none, and the last, finished,
        when all have been. A matchup with no files to read has no count."""
        if total == 0:
            return
        key = live.matchup_key(kind, variable, source, layer)
        now = self._clock()
        if done and not finished and now - self.counted.get(key, float("-inf")) < cdo_watch.EVERY:
            return
        self.counted[key] = now
        prompts.tell(cdo_watch.news(key, total, done, finished))

    @contextlib.contextmanager
    def reading(self, kind, variable, source, paths, layer=None):
        """Tell how many of paths, a matchup's model files, have been read
        while the block reads them all at once in nctoolkit, which says
        nothing of them itself (see oceanval.cdo_watch), and that all have
        been once it is over."""
        self.files(kind, variable, source, len(paths), None, layer)
        with cdo_watch.watching(paths, live.matchup_key(kind, variable, source, layer)):
            yield
        self.files(kind, variable, source, len(paths), len(paths), layer, finished=True)

    @staticmethod
    def _observations(state, kind, variable, source, layer):
        key = live.matchup_key(kind, variable, source, layer)
        prompts.tell({"kind": "observations", "key": key, "state": state})

    def observing(self, kind, variable, source, layer=None):
        """Tell that a matchup's observations are being read or downloaded."""
        self._observations("reading", kind, variable, source, layer)

    def observed(self, kind, variable, source, layer=None):
        """Tell that a matchup's observations have been read."""
        self._observations("read", kind, variable, source, layer)

    @staticmethod
    def _tell(state, kind, variable, source, layer, **more):
        key = live.matchup_key(kind, variable, source, layer)
        prompts.tell({"kind": "matchup", "key": key, "state": state, **more})

    def matching(self, kind, variable, source, layer=None):
        self._tell("matching", kind, variable, source, layer)

    def made(self, kind, variable, source, layer=None):
        if (kind, variable, source, layer) not in self.made_keys:
            self.made_keys.append((kind, variable, source, layer))
        self._tell("made", kind, variable, source, layer)
        if self.builder is not None:
            self.builder.matched(kind, variable, source, layer)

    def not_made(self, kind, variable, source, layer=None, reason=None, error=None):
        """Tell that a matchup was not made, and, if a reason is given, say it
        with the messages at the end. error is the exception that stopped
        it, if one did: it is not that there was nothing to match."""
        self._tell("not_made", kind, variable, source, layer, **({"reason": reason} if reason else {}))
        if error is not None:
            self.errors.append(error)
        if reason:
            self.reasons.append(not_made_text(variable, source, layer, reason))
            end_message(self.reasons[-1])


def not_made_text(variable, source, layer, reason):
    """What is said of a matchup that was not made."""
    where = {"surface": ", surface", "all": ", all depths"}.get(layer, "")
    return f"No matchup was made for {variable} ({source}{where}): {_sentence(reason)}"


def _sentence(text):
    text = str(text).strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


# those said by the matchup running, which do not stand for the next one in the session
_of_this_run = []


def end_message(text, warn=True):
    """Keep text for the important messages at the end of the matchup, and
    tell the oceanval window of it now: as a warning, or only something to know."""
    if text not in session_info["end_messages"]:
        session_info["end_messages"].append(text)
        _of_this_run.append(text)
        prompts.tell({"kind": "message", "text": text, "warn": bool(warn)})


# a model file mm_match could not match, why, in words for the user, and whether it is that nothing says where its cells are
_NotMatched = namedtuple("_NotMatched", "path why error nowhere")


def _placed_here(path, model_variable):
    """Whether CDO is told where the model file's cells are, as it would not find them itself (extent.grid_file)."""
    try:
        return extent.grid_file(path, model_expr.names(model_variable)[0]) is not None
    except Exception:  # noqa: BLE001 - what is wrong is said when the file is matched up
        return False


class _FileNotMatched(ValueError):
    """What stopped a model file being matched, which was told from the worker as text."""


def _why_not_matched(error, path, model_variable):
    """(why a model file could not be matched with observations, whether it is
    that nothing says where its cells are), from the exception that stopped it.
    The places are looked for first, as what CDO says without them is no help."""
    if isinstance(error, extent.NoPlaces):
        return str(error), True
    if not session_info.get("fvcom", False):
        try:
            nowhere = extent.no_places_reason(path, model_expr.names(model_variable)[0])
        except Exception:  # noqa: BLE001 - what stopped it is said instead
            nowhere = None
        if nowhere is not None:
            return nowhere, True
    said = " ".join(str(error).split()) or type(error).__name__
    return f"{os.path.basename(path)} could not be matched ({said[:300]})", False


def _times_span(frame):
    """The first and last of a data frame's years, months and days, those it has, in words."""
    columns = [x for x in ("year", "month", "day") if x in frame.columns]
    if not columns or len(frame) == 0:
        return ""
    rows = frame.loc[:, columns].drop_duplicates().sort_values(columns).astype(int)
    first, last = (
        "-".join(f"{value:04d}" if name == "year" else f"{value:02d}" for name, value in zip(columns, rows.iloc[at]))
        for at in (0, -1)
    )
    if columns[0] == "month":
        # a month, or a day of one, of no year
        first, last = (f"{'day' if 'day' in columns else 'month'} {each}" for each in (first, last))
    return first if first == last else f"{first} to {last}"


def _find_grids(rows, files, fvcom):
    """Find where the cells of each variable of rows (the mapping's: variable,
    model_variable and pattern) are, from the first of its files (files, by pattern), and keep it
    in session_info["grids"], as extent.grid_signature gives it, for the matchups to be made and kept by. Returns
    what is said of each grid file beside the output that is used (oceanval.grid_beside): here, and with the messages at the end."""
    session_info["grids"] = {}
    # the file looked at and the variable's name in it, to tell if a matchup of before had its cells elsewhere (extent.moved)
    session_info["grid_files"] = {}
    said = []
    if fvcom:
        return said
    for row in rows.dropna(subset=["model_variable", "pattern"]).itertuples():
        paths = files.get(row.pattern) or []
        if not paths:
            continue
        name = model_expr.names(row.model_variable)[0]
        session_info["grid_files"][row.variable] = (paths[0], name)
        try:
            beside = extent.grid_beside_of(paths[0], name)
            if beside is not None:
                # just before the question that approves it, though it may have been said already
                said.append(grid_beside.tell(beside, name, extent.only_nominal_own(paths[0], name), again=True))
            session_info["grids"][row.variable] = extent.grid_signature(paths[0], name)
        except Exception:  # noqa: BLE001 - a file that cannot be read is said when it is matched up
            continue
    return said


def _matchups_news(items, titles, builder):
    """The matchups to make, as (kind, variable, source, layer) in the order
    they are made, as the oceanval window's grid shows them: each with
    whether the interim report has a page for it."""
    included = set()
    if builder is not None and builder.process is not None:
        included = {
            live.matchup_key(m["kind"], m["variable"], m["source"], m["layer"])
            for m in builder.expected
        }
    rows = []
    for kind, variable, source, layer in items:
        key = live.matchup_key(kind, variable, source, layer)
        name = source.upper()
        if kind == "point":
            name += " point data (surface)" if layer == "surface" else " point data (all depths)"
        rows.append(
            {
                "key": key,
                "variable": variable,
                "title": titles.get(variable) or variable.title(),
                "source": name,
                "report": key in included,
            }
        )
    return {"kind": "matchups", "items": rows}


# the warnings of a matchup and its workers (see _session_warnings)
session_warnings = None


def _session_warnings():
    """The list the warnings of a matchup and its workers are kept in, a
    Manager's, made the first time it is asked for, which is before a pool is
    forked, so the workers share it."""
    global session_warnings
    if session_warnings is None:
        session_warnings = _manager().list()
    return session_warnings

nc.options(progress=False)


@contextlib.contextmanager
def _one_remap():
    """
    Let CDO keep one set of remapping weights while it runs (MAX_REMAPS=1),
    and restore the environment after. CDO works the weights out again for
    each level whose land mask differs from the last, as an ocean model's
    levels do, and by default keeps every set: for NEMO's eORCA025 (75
    levels) one day's temperature remapped to EN4's places took 7.7 GB
    bilinearly and 7.6 GB by nearest neighbour, against 0.8 GB with one set,
    with the same values. match_points remaps one time step at a time, so of
    one variable no set is worked out twice either way. Of two (stratification's
    temperature and salinity, where the casts' columns cannot be cut out) the
    second's are worked out again: on eORCA025, 1.3 GB and 66 s a day against
    8.1 GB and 32 s; memory is what stops a run, so it is one set then too.
    nctoolkit's CDO processes are started with the environment as it is when
    they are.
    """
    before = os.environ.get("MAX_REMAPS")
    os.environ["MAX_REMAPS"] = "1"
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("MAX_REMAPS", None)
        else:
            os.environ["MAX_REMAPS"] = before


# how far below the centre of the top cell an observation above it is
# matched, keeping it inside the model's depths despite rounding (the depths
# are float32), as nctoolkit does not extrapolate past them (max_extrap=0)
TOP_CELL_OFFSET = 1e-4


def _top_cell_depths(locs, ds_depths, path, model_variable, nearest=False):
    """
    The depth of the centre of the model's top cell at each lon/lat of locs,
    as a dataframe of lon, lat and top_depth, or as one number for output on
    z-levels (ds_depths is None), whose depths are the file's levels.
    Returns None if it cannot be worked out.
    """
    if ds_depths is None:
        levels = _file_levels(path, model_variable)
        if len(levels) < 2:
            return None
        return float(min(levels))
    ds = nc.open_data(ds_depths[0], checks=False)
    # the depths are surface first, so the top cell's is the smallest. CDO's
    # topvalue cannot be used: on an axis without levels it knows, such as
    # GETM's, it takes the last level, which is the bottom once inverted
    ds.vertical_min()
    # the depths of raw FVCOM output are on its mesh, which CDO only regrids by nearest
    # neighbour: as nctoolkit's match_points takes FVCOM's depths at the points
    method = "nn" if session_info.get("fvcom", False) or nearest else "bil"
    try:
        top = ds.match_points(locs.loc[:, ["lon", "lat"]].drop_duplicates(), quiet=True, regrid=method)
    except ValueError:
        # no location is in the sea
        return None
    if top is None:
        return None
    return (
        top.loc[:, ["lon", "lat", "depth"]]
        .drop_duplicates(["lon", "lat"])
        .rename(columns={"depth": "top_depth"})
        .astype({"top_depth": "float64"})
    )


def _file_levels(path, model_variable):
    """The vertical levels of model_variable in path, sorted: from the header
    if it says, else as CDO reads them."""
    names = model_expr.names(model_variable)
    header = [_header_levels(path, name) for name in names]
    if all(x is not None for x in header):
        return sorted(set().union(*header))
    ds = nc.open_data(path, checks=False)
    ds.subset(variables=names)
    return sorted(ds.levels)


def _wet_cells(path, model_variable, salinity_variable=None):
    """The sea cells of the model at the first time of path, surface first:
    a dataset of wet, 1 where model_variable (the first variable in it) and
    salinity_variable are given and not exactly 0, and missing elsewhere.
    Some models write the cells under the sea bed as 0, not missing, as
    NEMO's last level of COMFORT's AMM7, whose thickness is not 0: a cell
    whose temperature and salinity are exactly 0 is not water. The missing
    value is found by isMissval: CDO's setmissval first makes it miss them."""
    t = model_expr.names(model_variable)[0]
    s = model_expr.names(salinity_variable)[0] if salinity_variable else None
    names = [t] + ([s] if s is not None and s != t else [])
    # a formula of their own, with the names as model_expr writes them (siconc-t in quotes)
    in_t, in_s = model_expr.sum_of([t]), model_expr.sum_of([s or t])
    ds = nc.open_data(path, checks=False)
    ds.subset(time=0, variables=names)
    extent.place(ds, t)
    if session_info["as_missing"] is not None:
        ds.as_missing(session_info["as_missing"])
    if session_info["invert"]:
        ds.invert_levels()
    if len(names) == 1:
        formula = f"isMissval({in_t})?0:({in_t}!=0)"
    else:
        formula = f"(isMissval({in_t})||isMissval({in_s}))?0:(({in_t}!=0)&&({in_s}!=0))"
    ds.cdo_command(model_expr.cdo_operator("wet", formula))
    ds.cdo_command("-setctomiss,0")
    ds.run()
    return ds


def _bottom_fields(ds_depths, path, model_variable, salinity_variable=None):
    """
    The model's bottom cells as fields, to be looked up at any places
    (_bottom_at): the depth of the centre of each column's bottom cell and
    its water depth (the sum of the thicknesses of its cells). ds_depths is
    the cells' centre depths (None for output on z-levels, whose depths are
    the file's levels: the water depth is then the bottom level's depth and
    half the gap to the level above). The cells are those in which the
    model's temperature (and salinity) is given, at the first time of path.
    Returns None if they cannot be worked out.
    """
    fvcom = bool(session_info.get("fvcom", False))
    if ds_depths is None:
        levels = _file_levels(path, model_variable)
        if len(levels) < 2:
            return None
        ds = _wet_cells(path, model_variable, salinity_variable)
        ds.cdo_command("-expr,'bottom_depth=clev(wet)*wet'")
        ds.vertical_max()
        return {"bottom": ds, "levels": levels}
    depths = nc.open_data(ds_depths[0], checks=False)
    thickness = nc.open_data(session_info["ds_thickness"], checks=False)
    # raw FVCOM output, which CDO cannot read, is wet in every sigma layer
    if not fvcom:
        wet = _wet_cells(path, model_variable, salinity_variable)
        depths.multiply(wet)
        thickness.multiply(wet)
    depths.vertical_max()
    depths.rename({depths.variables[0]: "bottom_depth"})
    thickness.vertical_sum()
    thickness.rename({thickness.variables[0]: "water_depth"})
    return {"bottom": depths, "water": thickness}


def _z_water_depth(bottom, levels):
    """The water depth of columns on z-levels whose deepest wet level is at
    the depths bottom (NaN where there is none): that depth and half the gap
    to the level above (levels, the file's, sorted), as the bottom cell
    reaches halfway to the next level down."""
    bottom = np.asarray(bottom, dtype=float)
    levels = np.asarray(levels, dtype=float)
    if len(bottom) == 0:
        return bottom
    # the level matched is that nearest the depth found
    index = np.abs(np.nan_to_num(bottom)[:, None] - levels[None, :]).argmin(axis=1)
    above = np.where(index > 0, levels[np.maximum(index - 1, 0)], 0.0)
    return bottom + (bottom - above) / 2


def _bottom_at(fields, locs):
    """
    The depth of the centre of the model's bottom cell, and the water depth,
    at each lon/lat of locs, from the fields of _bottom_fields: a dataframe
    of lon, lat, bottom_depth and water_depth, each cast's own water column,
    nearest it, whose values are matched too. None if they cannot be found.
    match_points works the fields out the first time and leaves them as they
    are, so they can be looked up again.
    """
    if fields is None:
        return None
    places = locs.loc[:, ["lon", "lat"]].drop_duplicates()
    method = "nn"
    try:
        if "levels" in fields:
            found = fields["bottom"].match_points(places, quiet=True, regrid=method)
            if found is None:
                return None
            found = found.loc[:, ["lon", "lat", "bottom_depth"]].dropna().astype({"bottom_depth": "float64"})
            found = found.assign(water_depth=_z_water_depth(found.bottom_depth.to_numpy(), fields["levels"]))
            return found.drop_duplicates(["lon", "lat"])
        bottom = fields["bottom"].match_points(places, quiet=True, regrid=method)
        water = fields["water"].match_points(places, quiet=True, regrid=method)
    except ValueError:
        # no location is in the sea
        return None
    if bottom is None or water is None:
        return None
    bottom = bottom.loc[:, ["lon", "lat", "bottom_depth"]].drop_duplicates(["lon", "lat"])
    water = water.loc[:, ["lon", "lat", "water_depth"]].drop_duplicates(["lon", "lat"])
    return bottom.merge(water, on=["lon", "lat"]).dropna().astype({"bottom_depth": "float64", "water_depth": "float64"})


def _bottom_cell_depths(locs, ds_depths, path, model_variable, salinity_variable=None):
    """
    The depth of the centre of the model's bottom cell, and the water depth
    (the sum of the thicknesses of its cells), at each lon/lat of locs, as a
    dataframe of lon, lat, bottom_depth and water_depth (see
    oceanval.strat_match and _bottom_fields). Returns None if it cannot be
    worked out.
    """
    try:
        fields = _bottom_fields(ds_depths, path, model_variable, salinity_variable)
    except ValueError:
        return None
    return _bottom_at(fields, locs)


def _column_cells(lon, lat, ds_depths, path, model_variable, salinity_variable=None):
    """
    The depth of the centre of the model's top cell and of its bottom cell,
    and the water depth, at each lon and lat: those of the water column of
    the cell nearest each (the cell CDO's remapnn gives it, as the casts'
    values are matched at, oceanval.grid_cells), at the first time of path.
    The columns are cut out of the files and worked out here, the same as
    _top_cell_depths(nearest=True) and _bottom_fields give them from the
    whole grid (where CDO's expr held about 9 GB for NEMO's eORCA025).

    A dataframe of lon, lat, top_depth, bottom_depth and water_depth, a row
    for each place, NaN where the model has no sea. The wet cells are those
    of _wet_cells (after as_missing, inverted with the model); ds_depths
    is the cells' centre depths (None for output on z-levels, whose top is
    the shallowest level, bottom the deepest wet level and water depth that
    of _z_water_depth). Raises grid_cells.Unsupported where the columns
    cannot be cut out (FVCOM's mesh, a grid CDO cannot read, depths on
    another grid).
    """
    if session_info.get("fvcom", False):
        raise grid_cells.Unsupported("FVCOM's mesh is not a grid CDO reduces")
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    columns = ["lon", "lat", "top_depth", "bottom_depth", "water_depth"]
    if len(lon) == 0:
        return pd.DataFrame({x: pd.Series(dtype="float64") for x in columns})
    t = model_expr.names(model_variable)[0]
    s = model_expr.names(salinity_variable)[0] if salinity_variable else None
    names = [t] + ([s] if s is not None and s != t else [])

    def setup(ds):
        if session_info["as_missing"] is not None:
            ds.as_missing(session_info["as_missing"])
        if session_info["invert"]:
            ds.invert_levels()

    more = [] if ds_depths is None else [ds_depths[0], session_info["ds_thickness"]]
    _, values, levels, others = grid_cells.first_columns(path, names, lon, lat, setup, more)
    # as _wet_cells: given, and not exactly 0
    wet = np.ones(values[t].shape, dtype=bool)
    for name in names:
        wet &= np.isfinite(values[name]) & (values[name] != 0)
    found = pd.DataFrame({"lon": lon, "lat": lat})
    with warnings.catch_warnings():
        # the columns without sea are all NaN
        warnings.simplefilter("ignore", RuntimeWarning)
        if ds_depths is None:
            if levels is None or len(levels) != wet.shape[1]:
                raise grid_cells.Unsupported("the levels have no depths")
            file_levels = _file_levels(path, model_variable)
            # as clev(wet)*wet and vertical_max
            bottom = np.nanmax(np.where(wet, levels[None, :], np.nan), axis=1)
            return found.assign(
                top_depth=float(min(file_levels)),
                bottom_depth=bottom,
                water_depth=_z_water_depth(bottom, file_levels),
            )
        depths, thickness = others
        if depths.shape != wet.shape or thickness.shape != wet.shape:
            raise grid_cells.Unsupported("the depths of the cells have other levels than the model")
        # as vertical_min of the depths, and vertical_max and vertical_sum of the wet cells'
        top = np.nanmin(depths.astype(float), axis=1)
        bottom = np.nanmax(np.where(wet, depths, np.nan).astype(float), axis=1)
        given = wet & np.isfinite(thickness)
        water = np.where(given, thickness, 0).astype(float).sum(axis=1)
        if np.issubdtype(thickness.dtype, np.floating):
            # CDO writes the sum in the thickness's own precision
            water = water.astype(thickness.dtype).astype(float)
        water = np.where(given.any(axis=1), water, np.nan)
    return found.assign(top_depth=top, bottom_depth=bottom, water_depth=water)


def _strat_cells(locs, ds_depths, path, model_variable, salinity_variable=None):
    """
    The model's top and bottom cells at the casts' places (lon and lat of
    locs), as (top, bottom) as _top_cell_depths(nearest=True) and
    _bottom_cell_depths give them (see oceanval.strat_match.cells), from the
    casts' own water columns (_column_cells), or from the whole grid where
    those cannot be cut out. (None, None) on z-levels with one level.
    """
    if ds_depths is None and len(_file_levels(path, model_variable)) < 2:
        return None, None
    places = locs.loc[:, ["lon", "lat"]].drop_duplicates().reset_index(drop=True)
    try:
        found = _column_cells(places.lon, places.lat, ds_depths, path, model_variable, salinity_variable)
    except grid_cells.Unsupported as why:
        print(f"The model's top and bottom cells at the casts are found from the whole grid ({why})")
        return (
            _top_cell_depths(locs, ds_depths, path, model_variable, nearest=True),
            _bottom_cell_depths(locs, ds_depths, path, model_variable, salinity_variable),
        )
    if ds_depths is None:
        top = float(min(_file_levels(path, model_variable)))
    else:
        top = found.loc[:, ["lon", "lat", "top_depth"]].astype({"top_depth": "float64"})
    bottom = (
        found.loc[:, ["lon", "lat", "bottom_depth", "water_depth"]]
        .dropna()
        .astype({"bottom_depth": "float64", "water_depth": "float64"})
    )
    return top, bottom


def _water_depth_lookup(ds_depths, path, model_variable):
    """
    A function giving the model's water depth at arrays of lon and lat, for
    thinning profiles by how much of the water column they cover
    (oceanval.thinning): that of the water column nearest each, as a
    stratification matchup's is (NaN where none is found), or None from it
    if the model's bottom cells cannot be worked out. Each call cuts out the
    columns of its places (_column_cells); if they cannot be, the bottom
    cells are worked out over the whole grid the first time, and looked up
    each time after.
    """
    fields = []

    def water_depth(lon, lat):
        places = pd.DataFrame({"lon": np.asarray(lon, dtype=float), "lat": np.asarray(lat, dtype=float)})
        if not fields:
            if ds_depths is None and len(_file_levels(path, model_variable)) < 2:
                return None
            try:
                found = _column_cells(places.lon, places.lat, ds_depths, path, model_variable)
                # as _bottom_at, which leaves out a place without a bottom cell
                return found.water_depth.where(found.bottom_depth.notna()).to_numpy()
            except grid_cells.Unsupported as why:
                print(f"The model's water depth at the profiles is found from the whole grid ({why})")
                try:
                    fields.append(_bottom_fields(ds_depths, path, model_variable))
                except ValueError:
                    fields.append(None)
        if fields[0] is None:
            return None
        found = _bottom_at(fields[0], places)
        if found is None:
            return np.full(len(places), np.nan)
        return places.merge(found.loc[:, ["lon", "lat", "water_depth"]], on=["lon", "lat"], how="left").water_depth.to_numpy()

    return water_depth


def _en4_thinning(comparison):
    """How the profiles of an EN4 comparison are thinned (the options of
    oceanval.thinning.check), or None: not thinned, or not EN4's."""
    if (comparison.get("recipe") or {}).get("kind") != "en4":
        return None
    return comparison.get("thinning")


def _thinning_kept(out, comparison):
    """Whether the EN4 matchup out (its csv), made already, is of profiles
    thinned as is now asked. One that does not say how (made before EN4 was
    thinned) is kept."""
    if (comparison.get("recipe") or {}).get("kind") != "en4":
        return True
    try:
        with open(os.path.join(os.path.dirname(out), "matchup_dict.pkl"), "rb") as f:
            the_dict = pickle.load(f)
    except (OSError, EOFError, pickle.UnpicklingError):
        return True
    if "thinning" not in the_dict:
        return True
    return thinning_mod.key(the_dict["thinning"]) == thinning_mod.key(comparison.get("thinning"))


def _wod_missing_years(out, comparison):
    """The years the WOD matchup out (its csv), made already, was made
    without, as the server would not send them (see oceanval.wod): [] if
    none, or if it is not WOD's."""
    if (comparison.get("recipe") or {}).get("kind") != "wod":
        return []
    try:
        with open(os.path.join(os.path.dirname(out), "matchup_dict.pkl"), "rb") as f:
            the_dict = pickle.load(f)
    except (OSError, EOFError, pickle.UnpicklingError):
        return []
    return list(the_dict.get("missing_years") or [])


def _rows_of_file(df, df_times, ff):
    """The observations df that the model file ff has the times of (df_times:
    each file's times, with its path), which are all a worker reading that
    file needs: sending every worker them all took a copy of the lot for
    each. Observations with no time (matched whatever the date) go whole."""
    keys = [x for x in ["year", "month", "day"] if x in df.columns and x in df_times.columns]
    if len(keys) == 0:
        return df
    times = df_times.loc[df_times.path == ff, keys].drop_duplicates()
    return df.merge(times, on=keys, how="inner")


def _match_above_top_cell(df, top):
    """
    Observations shallower than the centre of the model's top cell, as at
    0 m, are in the top cell, but nctoolkit only interpolates between cell
    centres. So they are matched just below the top cell's centre. The depth
    observed is kept as obs_depth, to be put back once matched.

    Those where the model has no depths are left out. A velocity can have a
    value beside land where the thickness, which is on other points, has none,
    and nctoolkit 1.4.0's match_points then gave the top cell's, whatever the
    depth observed, if the values were of 64 bits.
    """
    if isinstance(top, pd.DataFrame):
        top_depth = pd.Series(
            df.loc[:, ["lon", "lat"]].merge(top, how="left").top_depth.values,
            index=df.index,
        )
        df, top_depth = df.loc[top_depth.notna()], top_depth.dropna()
    else:
        top_depth = pd.Series(top, index=df.index)
    above = df.depth < top_depth
    return df.assign(
        obs_depth=df.depth,
        depth=df.depth.where(~above, top_depth + TOP_CELL_OFFSET),
    )


def _surface_is_first_level(path, model_variable):
    """Whether the surface of model_variable can be read from the first vertical
    level of the files like path (see oceanval.surface), as it is for a variable
    with levels whose first is the surface, and whether CDO is given a small
    chunk cache while it is (surface.small_cache_helps). Says which it is."""
    names = model_expr.names(model_variable)
    try:
        with warnings.catch_warnings(record=True):
            contents = nc.open_data(path, checks=False).contents
        nlevels = {name: int(contents.query("variable == @name").nlevels.iloc[0]) for name in names}
    except Exception:
        return False, False
    if nlevels[names[0]] < 2:
        return False, False
    found, why = surface.first_level_is_surface(path, names, nlevels)
    small_cache = found and surface.small_cache_helps(path, names, nlevels)
    print(f"{model_expr.shown(model_variable)}: {surface.how_read(found, why, small_cache)}")
    return found, small_cache


def _model_unit(path, model_variable):
    """The unit of the first variable of model_variable in path."""
    if session_info.get("fvcom", False):
        # raw FVCOM output, which CDO cannot read: from its header
        contents = fvcom_mod.fvcom_contents(path)
    else:
        contents = nc.open_data(path, checks=False).contents
    # the names there tell one with a "-" in it from a subtraction
    the_variable = model_expr.names(model_variable, list(contents.variable))[0]
    return list(contents.query("variable == @the_variable").unit)[0]


def _save_point_matchup(out, variable, model_variable, comparison, point_time_res, path, model_unit=None,
                        salinity_needed=False, missing_years=None):
    """Save beside the point matchup out (its csv) the definitions, with the
    model's unit (that of model_variable in path, if not given), and its
    matchup_dict.pkl: the years it is of, how it was matched and the model
    variable. salinity_needed if thinned profiles without salinity were left
    out (stratification's, when its mixed layer depth needs it). missing_years
    are the years of a WOD comparison that could not be read, and were gone
    without (see oceanval.wod)."""
    import dill

    definitions[variable].model_unit = model_unit if model_unit is not None else _model_unit(path, model_variable)
    with open(out.replace(".csv", "_definitions.pkl"), "wb") as f:
        dill.dump(definitions, file=f)

    point_start, point_end = comparison.get("start", -5000), comparison.get("end", 10000)
    min_year = max(session_info["min_year"], point_start)
    max_year = min(session_info["max_year"], point_end)
    the_dict = {
        "start": min_year,
        "end": max_year,
        "point_time_res": point_time_res,
        # as the simulation's files name it, for the report
        "model_variable": model_expr.shown(model_variable),
        "time_shift": session_info["time_shift"],
        # the grid file its cells' places were read from, if any (see oceanval.grid_beside)
        "grid": session_info["grids"].get(variable, ""),
    }
    if variable == strat_match.STRATIFICATION:
        the_dict["mld"] = _stratification_mld()
    if (comparison.get("recipe") or {}).get("kind") == "en4":
        # how its profiles were thinned (oceanval.thinning), None if they were not
        the_dict["thinning"] = comparison.get("thinning")
        the_dict["salinity_needed"] = bool(salinity_needed) and comparison.get("thinning") is not None
    if (comparison.get("recipe") or {}).get("kind") == "wod":
        # said on its report page, and the matchup is made again by the next run
        the_dict["missing_years"] = sorted(int(x) for x in missing_years or [])
    with open(out.replace(os.path.basename(out), "matchup_dict.pkl"), "wb") as f:
        pickle.dump(the_dict, f)


def _stratification_mld():
    """The mixed layer depth definition of the stratification comparison
    (oceanval.stratification.MLD_DEFINITIONS)."""
    return getattr(definitions[strat_match.STRATIFICATION], "mld", None) or stratification.DEFAULT_MLD


def _stratification_mld_kept(out, source):
    """Whether the stratification matchup out (its csv), made already, has
    the mixed layer depth by the definition now chosen: if it was made by
    another, its mixed layer depths are worked out again from the profiles
    and casts saved beside it, with no matching. False, saying so, if those
    are not there, so it must be matched again."""
    import dill

    mld = _stratification_mld()
    folder = os.path.dirname(out)
    try:
        with open(os.path.join(folder, "matchup_dict.pkl"), "rb") as f:
            the_dict = pickle.load(f)
    except (OSError, EOFError, pickle.UnpicklingError):
        the_dict = {}
    # a matchup made before there was a choice has the first definition
    made_by = the_dict.get("mld", stratification.EARLIER_MLD)
    if made_by == mld:
        return True
    label = stratification.MLD_DEFINITIONS[mld]["label"]
    profile_path, casts_path = strat_match.profile_path(out), strat_match.casts_path(out)
    if not (os.path.exists(profile_path) and os.path.exists(casts_path)):
        print(f"The stratification ({source}) matchup has another mixed layer depth, so it is made again")
        return False
    old = pd.read_csv(out)
    measures = stratification.measures(pd.read_csv(profile_path), pd.read_csv(casts_path), mld)
    # the other measures do not depend on it: only the mixed layer depths change
    kept = old.loc[old.measure != "mld"]
    found = measures.loc[measures.measure == "mld", old.columns]
    pd.concat([kept, found], ignore_index=True).to_csv(out, index=False)
    the_dict["mld"] = mld
    with open(os.path.join(folder, "matchup_dict.pkl"), "wb") as f:
        pickle.dump(the_dict, f)
    saved_path = out.replace(".csv", "_definitions.pkl")
    if os.path.exists(saved_path):
        with open(saved_path, "rb") as f:
            saved = dill.load(f)
        saved[strat_match.STRATIFICATION].mld = mld
        with open(saved_path, "wb") as f:
            dill.dump(saved, file=f)
    print(f"The stratification ({source}) matchup's mixed layer depths were worked out again: {label}")
    return True


def _stratification_salinity(path):
    """The model's salinity for stratification, if every variable of it is
    in path (the files of its temperature), else None, saying so."""
    salinity_variable = getattr(definitions[strat_match.STRATIFICATION], "salinity_variable", None)
    if salinity_variable is None:
        print("No salinity was given for stratification, so the potential energy anomaly of temperature and salinity and the mixed layer depth are left out")
        return None
    if session_info.get("fvcom", False):
        variables = list(fvcom_mod.fvcom_contents(path).variable)
    else:
        variables = nc.open_data(path, checks=False).variables
    # a name with a "-" in it is told from a subtraction by the names in the file
    salinity_variable = model_expr.parse(salinity_variable, variables).text
    missing = [x for x in model_expr.names(salinity_variable) if x not in variables]
    if missing:
        print(
            f"The salinity for stratification ({', '.join(missing)}) is not in the files of its temperature, "
            "so the potential energy anomaly of temperature and salinity and the mixed layer depth are left out"
        )
        return None
    return salinity_variable


def _stratification_matchup(matched, rows, places, out, source, model_variable, comparison, point_time_res, path,
                            lon_lim, lat_lim, reused):
    """Write the stratification matchup out (its csv: the measures of each
    cast, see oceanval.stratification) from the model's values matched at
    rows (strat_match.with_cell_rows) of the cells places, with its profiles
    and casts beside it, and the temperature and salinity matchups through
    the water column of source it gives (reused, from strat_match.add_reused).
    Returns the variables of those written, or None if nothing was."""
    profiles, casts, kelvin = strat_match.split(matched, rows, places)

    def keep(frame):
        if lon_lim is not None:
            frame = frame.query(f"lon > {lon_lim[0]} and lon < {lon_lim[1]}")
        if lat_lim is not None:
            frame = frame.query(f"lat > {lat_lim[0]} and lat < {lat_lim[1]}")
        # only those in the domain mask's cells of 1
        return domain_mask_mod.mask_points(frame, session_info["domain_mask"]).reset_index(drop=True)

    profiles, casts = keep(profiles), keep(casts)
    mld = _stratification_mld()
    measures = stratification.measures(profiles, casts, mld)
    if len(measures) == 0:
        print(f"No casts of {source} could be compared with the model for stratification")
        return None
    os.makedirs(os.path.dirname(out), exist_ok=True)
    measures.to_csv(out, index=False)
    profiles.to_csv(strat_match.profile_path(out), index=False)
    casts.to_csv(strat_match.casts_path(out), index=False)
    print(f"Stratification: {measures.groupby(stratification.cast_keys(measures)).ngroups} casts of {source} compared with the model")
    print(f"Stratification: the mixed layer depth is {stratification.MLD_DEFINITIONS[mld]['label']}")
    # the casts observed without salinity (with no model salinity, none has a
    # mixed layer depth by density, which _stratification_salinity has said)
    if stratification.MLD_DEFINITIONS[mld]["salinity"] and "model_salinity" in profiles.columns:
        keys = stratification.cast_keys(measures)
        compared = profiles.merge(measures.loc[:, keys].drop_duplicates(), on=keys)
        no_salinity = stratification.casts_without_salinity(compared)
        if no_salinity > 0:
            print(f"Stratification: {no_salinity} casts of {source} have no salinity, so no mixed layer depth")
    unit = _model_unit(path, model_variable)
    # thinned profiles without salinity were left out before matching (point_match's salinity_needed)
    needed = stratification.MLD_DEFINITIONS[mld]["salinity"] and "model_salinity" in profiles.columns
    _save_point_matchup(
        out, strat_match.STRATIFICATION, model_variable, comparison, point_time_res, path, model_unit=unit,
        salinity_needed=needed,
    )

    written = []
    frames = strat_match.reused_frames(profiles, kelvin)
    for name in [name for (name, from_source) in reused if from_source == source]:
        frame = frames.get(name)
        if frame is None or len(frame) == 0:
            continue
        name_out = f"{session_info['out_dir']}/oceanval_matchups/point/all/{name}/{source}/{source}_all_{name}.csv"
        os.makedirs(os.path.dirname(name_out), exist_ok=True)
        frame.to_csv(name_out, index=False)
        name_model = definitions[name].model_variable
        _save_point_matchup(
            name_out, name, name_model, definitions[name].point_comparisons[source], point_time_res, path,
            model_unit=unit if name == "temperature" else None, salinity_needed=needed,
        )
        written.append(name)
    return written


DATE_COLUMNS = ("year", "month", "day")


def _lacks_dates(found, places):
    """Whether values matched at places (data frames) lost the dates the places are matched by."""
    return any(x in places.columns and x not in found.columns for x in DATE_COLUMNS)


def _with_dates(found, places):
    """found, what match_points gave for places, with the year, month and day of
    each value. nctoolkit gives them only if the name of the model's time starts with
    "time": ROMS calls it ocean_time, and without its dates each observation was
    paired with the mean of every day matched. Raises ValueError if they cannot be told."""
    if len(found) == 0 or not _lacks_dates(found, places):
        return found
    times = [
        x for x in found.columns
        if x not in ("lon", "lat", "depth") and all(hasattr(found[x].iloc[0], each) for each in DATE_COLUMNS)
    ]
    if len(times) == 1:
        return found.assign(**{x: [getattr(when, x) for when in found[times[0]]] for x in DATE_COLUMNS})
    asked = places.loc[:, [x for x in DATE_COLUMNS if x in places.columns]].drop_duplicates()
    if len(asked) == 1:
        # one date was matched, so every value is of it
        return found.assign(**{x: asked[x].iloc[0] for x in asked.columns})
    raise ValueError("the dates of the model's values cannot be read, so they cannot be paired with the observations' dates")


def _one_time_a_date(ds, dates):
    """Average ds, a model on its levels, over the times of each date it is matched by, the columns dates of the
    observations (all its times, if none). nctoolkit (1.4.0)'s match_points, given the depths of the levels, uses the first
    of them alone: the first hour of a day of hourly output, or the first day of a month."""
    if dates:
        ds.tmean(dates)
    else:
        ds.tmean()
    ds.run()


def _levels_axis(path, model_variable):
    """(name, size) of the vertical dimension of a model variable (of the first, of a formula) in a file, or None."""
    with xr.open_dataset(path, decode_times=False) as data:
        for name in model_expr.names(model_variable):
            if name in data.variables and data[name].ndim > 2:
                axis = str(data[name].dims[-3])
                return axis, data.sizes[axis]
    return None


def _was_matched_wrong(path, model_variable, times, dates, fvcom=False):
    """Whether a matchup through depth kept by an earlier version of OceanVal can have the values of other depths or of the
    first time alone (see _call_levels_depth and _one_time_a_date). times: those of the file, by year, month and day."""
    if len(times) > len(times.loc[:, dates].drop_duplicates() if dates else times.head(1)):
        return True
    if fvcom:
        # (its layers are called lev once it is opened; see oceanval.fvcom)
        return True
    try:
        axis = _levels_axis(path, model_variable)
    except Exception:  # noqa: BLE001 - what cannot be read is found out when it is matched
        return False
    return axis is not None and axis[1] > 1 and "depth" not in axis[0]


def _call_levels_depth(ds, fvcom=False):
    """Call the vertical axis of ds, a model on its levels, "depth_level", if its name does not have depth in it. nctoolkit
    (1.4.0)'s match_points keeps the levels of a water column apart by such a column only: of ROMS's s_rho, or a lev, it
    drops a level with the very value of another, as in well mixed water or where there is no nutrient, and those left are
    given the depths of others. The cells of FVCOM's mesh are along one dimension, not two."""
    cells = 1 if fvcom else 2
    with xr.open_dataset(ds[0], decode_times=False) as data:
        axis = next((data[name].dims[-cells - 1] for name in ds.variables if name in data and data[name].ndim > cells), None)
        if axis is None or "depth" in str(axis) or data.sizes[axis] < 2:
            return
        count = data.sizes[axis]
    with tempfile.NamedTemporaryFile("w", suffix=".txt", prefix="oceanval_levels_") as axis_file:
        axis_file.write(f"zaxistype = generic\nname = depth_level\nsize = {count}\nlevels = {' '.join(map(str, range(1, count + 1)))}\n")
        axis_file.flush()
        ds.cdo_command(f"setzaxis,{axis_file.name}")
        ds.run()


def mm_match(
    ff, model_variable, df, df_times, ds_depths, variable, df_all, layer=None, surface_fast=False, small_cache=False,
    salinity_variable=None, cache_tag=None,
):
    """
    Parameters
    -------------
    ff: str
        Path to file
    model_variable: str
        Variable name in the simulation
    df: pd.DataFrame
        Dataframe of observational data
    df_times: pd.DataFrame
        Dataframe of observational data 
    ds_depths: list
        Depths to match
    salinity_variable: str
        For stratification: the model's salinity, matched in the same pass
        as model_variable, its temperature. The two are then worked out as
        strat_match.TEMPERATURE and strat_match.SALINITY.
    cache_tag: str
        What else a cached matchup of ff must be of to be used: how the
        observations were thinned, as another thinning is of other profiles.

    Returns None, or a _NotMatched if ff could not be matched.
    """


    # the cache holds matchups of unshifted times only, as it does not say
    # how the times were shifted
    use_cache = session_info["cache"] and not session_info.get("time_shift")
    # a matchup is kept for its model variable: one of another sum or formula is not used
    cached_as = model_expr.normalise(model_variable)
    if salinity_variable is not None:
        cached_as = f"{cached_as}|{model_expr.normalise(salinity_variable)}"
    if cache_tag is not None:
        cached_as = f"{cached_as}|{cache_tag}"
    # nor one with the cells where another grid file puts them, or a file with none does
    grid = session_info.get("grids", {}).get(variable)
    if grid:
        cached_as = f"{cached_as}|grid:{grid}"
    elif use_cache and not session_info.get("fvcom", False) and _placed_here(ff, model_variable):
        # nor one of before OceanVal placed such cells itself
        cached_as = f"{cached_as}|placed"

    dates = [x for x in DATE_COLUMNS if x in df.columns]
    if use_cache and ds_depths is not None and _was_matched_wrong(
        ff, model_variable, df_times.query("path == @ff"), dates, bool(session_info.get("fvcom", False))
    ):
        cached_as = f"{cached_as}|by time and level"

    if use_cache:
        try:
            ff_read = (
                session_info["cache_mapping"]
                .query("path == @ff & layer == @layer & variable == @variable & model_variable == @cached_as")
                .output
            )
            for kept in ff_read.values:
                with open(kept, "rb") as f:
                    df_ff = pickle.load(f)
                # one kept before the dates of ROMS output were read has none: it is made again
                if not _lacks_dates(df_ff, df):
                    df_all.append(df_ff)
                    return None
        except:
            pass

    df_ff = None

    if ds_depths is not None:
        nc.session.append_safe(ds_depths[0])
    try:
        with warnings.catch_warnings(record=True) as w:
            var_match = model_expr.names(model_variable)
            if salinity_variable is not None:
                var_match += [x for x in model_expr.names(salinity_variable) if x not in var_match]
            # raw FVCOM output is opened by nctoolkit's open_fvcom (see oceanval.fvcom)
            fvcom = bool(session_info.get("fvcom", False))
            ds = fvcom_mod.open_model(ff, var_match, fvcom=fvcom)

            valid_locs = ["lon", "lat", "year", "month", "day", "depth"]
            valid_locs = [x for x in valid_locs if x in df.columns]

            valid_times = (
                "year" in df.columns or "month" in df.columns or "day" in df.columns
            )

            if valid_times:
                df_locs = (
                    df_times.query("path == @ff")
                    .merge(df)
                    .loc[:, valid_locs]
                    .drop_duplicates()
                    .reset_index(drop=True)
                )
            else:
                df_locs = df.loc[:, valid_locs]

            # df_times only has the times in the years asked for
            ff_times = df_times.query("path == @ff")
            if valid_times:
                ff_times = ff_times.merge(df_locs)
            ff_indices = sorted(set(int(x) for x in ff_times.time_index))

            if len(ff_indices) == 0:
                return None

            ds1 = nc.open_data(ds[0], checks=False)
            ds_contents = ds1.contents
            the_var = var_match[0]
            more_than_one_level = list(ds_contents.query("variable == @the_var").nlevels)[0] > 1
            fast = bool(surface_fast) and layer == "surface" and more_than_one_level

            # stratification compares each cast with the model's water column
            # nearest it (see oceanval.strat_match), as FVCOM's always is
            nearest = salinity_variable is not None or variable == strat_match.STRATIFICATION
            regrid = {"regrid": "nn"} if nearest else {}

            def prepare(ds, cut=None):
                """Read in ds what is matched: the variables, at the time steps of
                the observations, the right way up, with the model's times shifted
                and its missing values set; then queue its renaming or formula.
                cut (oceanval.grid_cells.Cut) keeps only the columns it found."""
                # one select of the variables and the time steps wanted (and, for the surface, its
                # first level), so that CDO reads only those: selname and seltimestep read every
                # time step of every level and drop what is not wanted (see oceanval.surface).
                # FVCOM's layer thickness is not opened: the depths are ds_depths
                surface.choose(ds, var_match, fast, ff_indices)
                if cut is not None:
                    # only the columns nearest the casts, cut out as the file is read
                    ds.cdo_command(cut.command)

                if more_than_one_level:
                    if layer == "surface":
                        if not fast:
                            surface.finite_missing(ds)
                            ds.cdo_command("topvalue")
                    else:
                        if session_info["invert"]:
                            ds.invert_levels()
                # times that mark the end of the period each mean covers (see
                # oceanval.time_stamps), shifted as the times index was, so that
                # match_points finds the dates the index gives
                if session_info.get("time_shift"):
                    ds.shift(days=session_info["time_shift"])
                if session_info["as_missing"] is not None:
                    ds.as_missing(session_info["as_missing"])
                # match_points remaps the model to the observations
                surface.finite_missing(ds)
                with surface.chunk_cache(fast and bool(small_cache)):
                    ds.run()

                if salinity_variable is not None:
                    # the temperature and the salinity of stratification, named so they are told apart
                    ds.cdo_command(
                        model_expr.cdo_operator_many(
                            [(strat_match.TEMPERATURE, model_variable), (strat_match.SALINITY, salinity_variable)]
                        )
                    )
                elif model_expr.kind(model_variable) != model_expr.NAME:
                    # the sum, or the formula, of the variables (see oceanval.model_expr), each
                    # taken to its layer first, as nctoolkit's sum_all added them
                    ds.cdo_command(model_expr.cdo_operator("total", model_variable))

            the_dict = {"model_variable": model_variable}
            session_info["adhoc"] = copy.deepcopy(the_dict)

            # the nearest columns are cut out of the file by the index of their cells
            # (oceanval.grid_cells): match_points' remapnn takes far more memory and
            # time where each level has a land mask of its own. If they cannot be,
            # match_points matches them
            df_ff = None
            matched = False
            if nearest and not fvcom and more_than_one_level and layer != "surface" and len(df_locs) > 0:
                cut = None
                try:
                    cut = grid_cells.Cut(ff, the_var, df_locs, None if ds_depths is None else ds_depths[0])
                    ds_cut = fvcom_mod.open_model(ff, var_match, fvcom=False)
                    prepare(ds_cut, cut)
                    ds_cut.run()
                    df_ff = cut.match(ds_cut[0], ds_cut.variables, df_locs)
                    ds = ds_cut
                    matched = True
                except grid_cells.Unsupported as why:
                    print(f"The casts are matched with {os.path.basename(ff)} by remapping ({why})")
                finally:
                    if cut is not None:
                        cut.close()

            if not matched:
                prepare(ds)
                if len(df_locs) > 0:
                    ds.run()
                    if ds_depths is not None:
                        if len(ff_indices) > len(ff_times.loc[:, dates].drop_duplicates() if dates else [0]):
                            _one_time_a_date(ds, dates)
                        _call_levels_depth(ds, fvcom)
                    with _one_remap():
                        if ds_depths is not None:
                            df_ff = ds.match_points(
                                df_locs, depths=ds_depths, quiet=True, max_extrap=0, **regrid
                            )
                        else:
                            df_ff = ds.match_points(
                                df_locs, quiet=True, max_extrap=0, **regrid
                            )

            if len(df_locs) > 0:
                if df_ff is not None:
                    df_ff = _with_dates(df_ff.dropna().reset_index(drop=True), df_locs)

                if df_ff is not None:
                    valid_vars = ["lon", "lat", "year", "month", "day", "depth"]
                    for vv in ds.variables:
                        valid_vars.append(vv)
                    valid_vars = [x for x in valid_vars if x in df_ff.columns]
                    df_ff = df_ff.loc[:, valid_vars]
                    # add this to the cache if necessary
                    if use_cache:
                        cache_dir = session_info["cache_dir"]
                        if cache_dir is not None:
                            # create a random string
                            random_string = "".join(
                                random.choices(
                                    string.ascii_lowercase + string.digits, k=10
                                )
                            )
                            cache_file = (
                                cache_dir
                                + "output/"
                                + "/matchup_"
                                + layer
                                + "_"
                                + variable
                                + "_"
                                + random_string
                                + ".pkl"
                            )
                            if not os.path.exists(cache_dir + "/output"):
                                os.makedirs(cache_dir + "/output")
                            with open(cache_file, "wb") as f:
                                pickle.dump(df_ff, f)
                            # add a mapping to session_info["cache_files"]
                            # add to session_info["cache_dir"] + "/mappings"
                            mapping_file = (
                                cache_dir
                                + "/mappings/mapping_"
                                + layer
                                + "_"
                                + variable
                                + "_"
                                + random_string
                                + ".pkl"
                            )
                            if not os.path.exists(cache_dir + "/mappings"):
                                os.makedirs(cache_dir + "/mappings")
                            # dump ff
                            with open(mapping_file, "wb") as f:
                                output_dir = {ff: cache_file, "model_variable": cached_as}
                                pickle.dump(output_dir, f)

                    df_all.append(df_ff)
            else:
                return None
        if df_ff is not None:
            for ww in w:
                if str(ww.message) not in _session_warnings():
                    _session_warnings().append(str(ww.message))

    except Exception as e:
        why, nowhere = _why_not_matched(e, ff, model_variable)
        print(f"{os.path.basename(ff)}: {why}")
        # as text: a worker's exception need not survive being sent back
        return _NotMatched(ff, why, f"{type(e).__name__}: {e}", nowhere)

example_files = dict()


def _freeze_files(sim_dir, n_dirs_down, exclude=(), require=None, skip_unfinished=True):
    """List the simulation's files once, when matchup starts, and keep them as
    the only ones it may read (see _usable). With skip_unfinished, those still
    being written by a simulation that is running are left out (see
    oceanval.unfinished), and named if the file filters would use them.
    A file the simulation writes after this is not read either."""
    from oceanval.create_recipes import filter_paths, simulation_listing

    listing = simulation_listing(sim_dir, n_dirs_down)
    kept, left_out = unfinished.split(listing) if skip_unfinished else (listing, [])
    unfinished.freeze(sim_dir, kept)
    unfinished.tell(filter_paths(left_out, exclude, require))


def _usable(paths):
    """Those of paths that matchup may read (see unfinished.usable)."""
    return unfinished.usable(paths)


def _stream_files(paths, example, strict_names, exclude=(), require=None):
    """The files in paths that belong to one output stream, whose example
    file is example: those the file filters keep and, with strict_names, whose
    names are as long as the example's. A "*" in a pattern also matches the
    words that tell a stream's sibling apart, as in grid_T_globmean_*.nc beside
    grid_T_*.nc, and only the length of the name does."""
    for req in require or ():
        paths = [x for x in paths if f"{req}" in os.path.basename(x)]
    for exc in exclude or ():
        paths = [x for x in paths if f"{exc}" not in os.path.basename(x)]
    if strict_names and example is not None:
        len_example = len(os.path.basename(example))
        paths = [x for x in paths if len(os.path.basename(x)) == len_example]
    return paths


def get_time_res(x, folder=None, exclude=()):
    """
    Get the time resolution of the netCDF files

    Parameters
    -------------
    x : str
        The extension of the file
    folder : str
        The folder containing the netCDF files
    exclude : list
        Words that leave out the files whose names have them, as matchup's
        exclude does

    Returns
    -------------
    res : str
        The time resolution of the netCDF files: "monthly", or "1d", "2d",
        ... for output every so many days (see oceanval.time_res.label)

    """

    final_extension = extension_of_directory(folder)

    if final_extension[0] == "/":
        final_extension = final_extension[1:]

    wild_card = final_extension + x
    wild_card = wild_card.replace("**", "*")
    # replace double stars with 1
    wild_card = wild_card.replace("**", "*")

    wild_card = os.path.basename(wild_card)
    paths = _usable(sorted(str(y) for y in pathlib.Path(folder).glob(wild_card)))
    # the files matchup reads for the pattern, and no others
    paths = _stream_files(
        paths,
        example_files.get(x),
        session_info.get("strict_names", True),
        exclude,
        session_info.get("require"),
    ) or paths

    # output with one time in each file says nothing about its resolution
    # alone, so the times of the next files are added to it. A file with the
    # times of one already read is another output of the same period, not
    # later times of this one
    df_times = []
    read = []
    for path in paths[:6]:
        times = _file_times(path)
        dates = list(zip(times.year, times.month, times.day))
        if dates in read:
            continue
        read.append(dates)
        df_times.append(times)
        if len(pd.concat(df_times)) > 1 or len(read) >= 3:
            break
    df_times = pd.concat(df_times).reset_index(drop=True)

    return time_res.label(df_times)


def _file_times(path):
    """The year, month and day of each time in one file."""
    if session_info.get("fvcom", False):
        return fvcom_times(path)
    return _read_times(path, False, None)


# index_times reads files in this process until this many have been read, or
# this many seconds have passed. If the rest would then take more than
# _PARALLEL_FROM seconds, at the rate seen, it is shared out to worker
# processes: starting them costs a couple of seconds, so a few files are not
_INDEX_HEAD = (20, 1.5)
_PARALLEL_FROM = 5.0

# What each worker process runs. It imports only xarray, as importing
# oceanval takes seconds and hundreds of MB. It reads a JSON request from each
# line of stdin and answers with a line starting @@ (importing can print other
# things). Processes are used because threads cannot read netCDF files at the
# same time (xarray and netCDF4 share a lock), and they are started afresh
# rather than forked, as forked workers have deadlocked on netCDF files.
_TIMES_WORKER = r"""
import importlib.util
import json
import sys

# oceanval/viewer_times.py, by its path (argv[1]): it imports nothing of OceanVal
spec = importlib.util.spec_from_file_location("viewer_times", sys.argv[1])
viewer_times = importlib.util.module_from_spec(spec)
spec.loader.exec_module(viewer_times)


def times_of(path, fvcom):
    if fvcom:
        import xarray as xr

        # as oceanval.fvcom.fvcom_times
        with xr.open_dataset(path, drop_variables=["siglay", "siglev"], decode_times=False) as ds:
            time = xr.decode_cf(ds[["time"]]).time.dt
            return {"times": [time.year.values.astype(int).tolist(),
                              time.month.values.astype(int).tolist(),
                              time.day.values.astype(int).tolist()]}
    return {"read": viewer_times.file_times(path)}


for line in sys.stdin:
    request = json.loads(line)
    try:
        reply = times_of(request["path"], request["fvcom"])
    except Exception as error:
        reply = {"error": f"{type(error).__name__}: {error}"}
    sys.stdout.write("@@" + json.dumps(reply) + "\n")
    sys.stdout.flush()
"""


def _index_workers(workers=None):
    """How many worker processes index_times may use: workers if given,
    otherwise file_workers.workers() (at most 6, and half the cores this
    process may use). This is not matchup's cores option, which limits the
    heavy nctoolkit work; reading the times needs little memory."""
    if workers is not None:
        return max(int(workers), 0)
    return file_workers.workers()


def _viewer_times(read, time_name):
    """The year, month and day of each time in what viewer_times.file_times
    read of a file, along the dimension time_name (the file's main time axis
    if None or not one of its), or None if it has no dates for every step in
    order: then the times are read by nctoolkit. The viewer's reading knows
    every form of time CF allows (oceanval.cf_times), where xarray and cftime
    refuse some (months since 1965 in the World Ocean Atlas)."""
    if not read or read.get("error"):
        return None
    one = viewer_times.axis(read, [time_name]) if time_name else read
    times = one.get("times") or []
    # a missing time leaves its step out, and matchup selects steps by position
    if not times or one.get("index") != list(range(len(times))):
        return None
    year, month, day = viewer_times.parts(times)[:, :3].T
    return pd.DataFrame({"year": year.astype(int), "month": month.astype(int), "day": day.astype(int)})


def _read_times(ff, fvcom, time_name, read=None):
    """The year, month and day of each time in one model output file, read as
    the viewer reads them (read: viewer_times.file_times(ff), if already
    read), or by nctoolkit where that gives no dates."""
    if fvcom:
        return fvcom_times(ff)
    read = viewer_times.file_times(ff) if read is None else read
    found = _viewer_times(read, time_name)
    if found is not None:
        return found
    ds = nc.open_data(ff, checks=False)
    ds_times = ds.times
    # what has no dates, as a time in units of "second" alone, CDO takes to be in the year 0 or so, and nctoolkit can give the
    # numbers of the steps. (Where no time was found at all, there are no labels or they are only "numbered", and what
    # nctoolkit gives is all there is to go by.)
    undated = bool(read) and bool(read.get("labels")) and not read.get("times") and not read.get("numbered")
    if undated or len(ds_times) == 0 or any("-" not in str(x) or str(x).startswith("0000-00-00") for x in ds_times):
        raise ValueError(
            f"The output in {ff} has no dates, so it cannot be matched with observations. It needs a time dimension and variable, "
            'with units such as "days since 2000-01-01".'
        )
    try:
        years = [int(x.year) for x in ds_times]
        months = [int(x.month) for x in ds_times]
        days = [int(x.day) for x in ds_times]
    except AttributeError:
        years = [int(str(x).split("T")[0].split("-")[0]) for x in ds_times]
        months = [int(str(x).split("T")[0].split("-")[1]) for x in ds_times]
        days = [int(str(x).split("T")[0].split("-")[2]) for x in ds_times]
    return pd.DataFrame({"year": years, "month": months, "day": days})


def _read_times_in_workers(paths, fvcom, time_name, count, done):
    """Read the times of paths in count worker processes (see
    _TIMES_WORKER), calling done(path, DataFrame, read) for each as it is
    read, from the thread of its worker (read: what viewer_times.file_times
    read of it, or None for FVCOM). Files a worker could not read, or that
    were left when it stopped, are not passed to done."""
    jobs = queue.Queue()
    for ff in paths:
        jobs.put(ff)

    def drive(process):
        try:
            while True:
                try:
                    ff = jobs.get_nowait()
                except queue.Empty:
                    return
                process.stdin.write(
                    json.dumps({"path": ff, "fvcom": fvcom}) + "\n"
                )
                process.stdin.flush()
                reply = None
                for line in process.stdout:
                    if line.startswith("@@"):
                        reply = json.loads(line[2:])
                        break
                if reply is None:
                    # the worker has gone
                    return
                if "times" in reply:
                    year, month, day = reply["times"]
                    done(ff, pd.DataFrame({"year": year, "month": month, "day": day}), None)
                elif "read" in reply:
                    # what has no dates is read by nctoolkit, which is no worker's
                    found = _viewer_times(reply["read"], time_name)
                    if found is not None:
                        done(ff, found, reply["read"])
        except (OSError, ValueError):
            return

    processes = []
    threads = []
    try:
        for _ in range(count):
            try:
                processes.append(
                    subprocess.Popen(
                        [sys.executable, "-c", _TIMES_WORKER, viewer_times.__file__],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        encoding="utf-8",
                    )
                )
            except OSError:
                break
        for process in processes:
            thread = threading.Thread(target=drive, args=(process,), daemon=True)
            thread.start()
            threads.append(thread)
        for thread in threads:
            thread.join()
    finally:
        for process in processes:
            with contextlib.suppress(OSError):
                process.stdin.close()
        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process.stdout.close()


def index_times(paths, fvcom=False, times=None, progress=None, workers=None):
    """The year, month and day of each time in each model output file in
    paths, as {path: DataFrame with year, month and day columns}.

    Files already in times (a dict of the same, which is added to and
    returned) are not read again. The name of the
    time dimension comes from the first file read. progress(done, total) is
    called as each file is read, if given; otherwise a bar is shown.

    Many files are read in worker processes, as many as the cores this
    process may use, or workers if given (0 or 1 reads them all here).

    The times are read as the viewer reads them (viewer_times), and kept in
    its cache (~/.oceanvaltimes): a file the viewer has shown, or matchup has
    read before and that has not changed since, is not read again.
    """
    times = dict() if times is None else times
    todo = [ff for ff in dict.fromkeys(paths) if ff not in times]
    if len(todo) == 0:
        return times

    time_name = None
    if not fvcom:
        # times are not decoded: only the name of their dimension is wanted
        with xr.open_dataset(todo[0], decode_times=False) as ds:
            # (None, for the file's main time axis, if no dimension is called that: some have time(t), as the Met Office's NEMO)
            time_name = next((x for x in ds.dims if "time" in str(x)), None)

    total = len(todo)
    found = dict()
    # what viewer_times read of each file, for its cache
    reads = dict()
    lock = threading.Lock()
    bar = tqdm(total=total, disable=progress is not None)

    def done(ff, df, read=None):
        with lock:
            found[ff] = df
            if read is not None:
                reads[os.path.abspath(ff)] = read
            bar.update(1)
            if progress is not None:
                progress(len(found), total)

    def read_here(ff):
        if fvcom:
            done(ff, _read_times(ff, fvcom, time_name))
            return
        read = viewer_times.file_times(ff)
        done(ff, _read_times(ff, fvcom, time_name, read), read)

    try:
        if not fvcom:
            # the cache is by absolute path, as the viewer keeps it
            absolute = {os.path.abspath(ff): ff for ff in todo}
            for path, read in viewer_times.load_cache(list(absolute)).items():
                df = _viewer_times(read, time_name)
                if df is not None:
                    done(absolute[path], df)
            todo_left = [ff for ff in todo if ff not in found]
        else:
            todo_left = todo
        count = _index_workers(workers)
        head_files, head_seconds = _INDEX_HEAD
        started = time.monotonic()
        position = 0
        parallel = False
        while position < len(todo_left):
            read_here(todo_left[position])
            position += 1
            elapsed = time.monotonic() - started
            left = len(todo_left) - position
            if count > 1 and left > 0 and (position >= head_files or elapsed >= head_seconds):
                # at the rate seen, is the rest worth sharing out?
                if elapsed / position * left >= _PARALLEL_FROM:
                    parallel = True
                break
        rest = todo_left[position:]
        if parallel:
            _read_times_in_workers(rest, fvcom, time_name, min(count, len(rest)), done)
        # all of them, if not shared out, and otherwise what a worker could
        # not read, or had no dates for, which is read here
        for ff in rest:
            if ff not in found:
                read_here(ff)
    finally:
        bar.close()
        if reads:
            viewer_times.save_cache(reads)

    for ff in todo:
        times[ff] = found[ff]
    return times


random_files = []
raw_options = []


def _files_found(sim_dir, patterns, exclude, require, strict_names):
    """The model output files matchup reads for each file pattern: those
    matching it that the file filters keep, sorted."""
    final_extension = extension_of_directory(sim_dir)
    found = dict()
    for pattern in patterns:
        paths = _stream_files(
            _usable(glob.glob(sim_dir + final_extension + pattern)),
            example_files[pattern] if strict_names else None,
            strict_names,
            exclude,
            require,
        )
        found[pattern] = sorted(x for x in paths)
    return found


def _why_cdo_cannot(variables):
    """Raise a ValueError saying why CDO cannot read the model variables of
    variables (of definitions), none of which was found, if they are in the
    headers of the files just searched (random_files). Files that do not
    have them, and what CDO reads, are passed over. A file CDO crashes on is
    said first: nothing is found in one, and the check of every file
    (cdo_check.start) is of those something was found in."""
    if session_info.get("fvcom", False):
        return
    from oceanval.create_recipes import _file_pattern

    problems = []
    headers = {}
    # one file of each type
    searched = list({_file_pattern(ff): ff for ff in random_files}.values())
    if searched:
        cdo_check.require(cdo_check.Check(searched).start())
    for vv in variables:
        for ff in searched:
            if ff not in headers:
                with netcdf_lock.LOCK:
                    headers[ff] = viewer_catalogue.file_variables(ff) or {}
            try:
                names = model_expr.names(definitions[vv].model_variable, list(headers[ff]))
            except ValueError:
                continue
            if not names or any(name not in headers[ff] for name in names):
                continue
            why = cdo_check.unreadable(ff, names)
            if why is not None:
                problems.append(f"{vv}: {why}")
                break
    if problems:
        raise ValueError("\n".join(problems))


def extract_variable_mapping(folder, exclude=[], n_check=None):
    """
    Find paths to netCDF files
    Parameters
    -------------
    folder : str
        The folder containing the netCDF files
    exclude : list
        List of strings to exclude

    Returns
    -------------
    all_df : pd.DataFrame
        A DataFrame containing the paths to the netCDF files
    """

    # the files of this simulation only: kept from an earlier matchup in the
    # session, its files were searched for the cell thickness too, and one of
    # another simulation holding it could be used
    raw_options.clear()
    random_files.clear()

    n = 0
    while True:

        levels = session_info["levels_down"]

        new_directory = folder + "/"
        if levels > 0:
            for i in range(levels + 1):
                dir_glob = glob.glob(new_directory + "/**")
                # randomize dir_glob

                random.shuffle(dir_glob)
                for x in dir_glob:
                    # figure out if the the base directory is an integer
                    try:
                        if levels != 0:
                            y = int(os.path.basename(x))
                        new_directory = x + "/"
                    except:
                        pass
        options = glob.glob(new_directory + "/**.nc")
        usable = _usable(options)
        # a directory with a file still being written may lack that file's
        # stream, so another is tried first (see _freeze_files)
        if len(usable) < len(options) and levels > 0 and n < 100:
            n += 1
            continue
        options = usable
        # if n_check is not None and an integer, limit options to n_check
        if n_check is not None and isinstance(n_check, int):
            options = random.sample(options, min(n_check, len(options)))

        if len([x for x in options if ".nc" in x]) > 0:
            break

        n += 1

        if n > 10* 10000:
            raise ValueError("Unable to find any netCDF files in the provided directory. Check n_dirs_down arg and simulation directory structure.")

    all_df = []
    print("********************************")
    print("Parsing model information from netCDF files")

    for x in options:
        raw_options.append(x)
    # randomize raw_options
    random.shuffle(raw_options)
    # remove any files from options if parts of exclude are in them
    for exc in exclude:
        options = [x for x in options if f"{exc}" not in os.path.basename(x)]
    
    # handle required
    if session_info["require"] is not None:
        for req in session_info["require"]:
            options = [x for x in options if f"{req}" in os.path.basename(x)]

    print("Searching through files in a random directory to identify variable mappings")
    # randomize options
    for ff in tqdm(options):
        random_files.append(ff)
        ds = nc.open_data(ff, checks=False)
        stop = True
        try:
            ds_dict = generate_mapping(ds)
            stop = False
        except model_expr.AmbiguousError:
            # a-b, in a file with a variable of that name and an a and a b
            raise
        # output error and ff
        except:
            pass
        if stop:
            continue

        ds_vars = ds.variables

        if len([x for x in ds_dict.values() if x is not None]) > 0:
            new_name = ""
            for x in os.path.basename(ff).split("_"):
                try:
                    y = int(x)
                    if len(new_name) > 0:
                        new_name = new_name + "_**"
                    else:
                        new_name = new_name + "**"
                except:
                    if len(new_name) > 0:
                        new_name = new_name + "_" + x
                    else:
                        new_name = x
            # replace integers in new_name with **

            new_dict = dict()
            for key in ds_dict:
                if ds_dict[key] is not None:
                    #new_dict[ds_dict[key]] = [key]
                    new_dict[key] = [ds_dict[key]]
            # new_name. Replace numbers between _ with **

            # replace integers with 4 or more digits with **
            new_name = re.sub(r"\d{4,}", "**", new_name)
            # replace strings of the form _12. with _**.
            new_name = re.sub(r"\d{2,}", "**", new_name)
            example_files[new_name] = ff

            all_df.append(
                pd.DataFrame.from_dict(new_dict).melt().assign(pattern=new_name)
            )
    
    try: 
        all_df = pd.concat(all_df).reset_index(drop=True)
    except ValueError:
        # nothing to join: no file has any of them, as far as CDO can tell
        _why_cdo_cannot(definitions.keys)
        raise ValueError("No netCDF files found with any of the model variables.") from None
    #  rename variable-value, and value-variable
    all_df = all_df.rename(columns={"variable": "value", "value": "variable"}) 


    # a-b read as a variable of that name in some files, and as a minus b in others
    for vv, rows in all_df.groupby("value"):
        if rows.variable.nunique() > 1:
            both = [name for text in rows.variable.unique() for name in model_expr.names(text)]
            try:
                model_expr.parse(definitions[vv].model_variable, both)
            except model_expr.AmbiguousError as error:
                raise model_expr.AmbiguousError(f"The model variable for {vv}: {error.message}") from None

    patterns = set(all_df.pattern)
    resolution_dict = dict()
    for folder in patterns:
        resolution_dict[folder] = get_time_res(folder, new_directory, exclude)
    all_df["time_res"] = [resolution_dict[x] for x in all_df.pattern]

    # the finest output holding each variable
    all_df = (
        all_df.sort_values("time_res", key=lambda x: x.map(time_res.sort_key), kind="stable")
        .groupby("value")
        .head(1)
        .reset_index(drop=True)
    )
    all_df = all_df.rename(columns={"variable": "model_variable"})
    all_df = all_df.rename(columns={"value": "variable"})
    all_df = all_df.loc[:, ["variable", "model_variable", "pattern", "time_res"]]

    # add example file column
    all_df["example_file"] = [
        example_files[x] for x in all_df.pattern
    ]

    return all_df


# matchup's default number of cores: 6, or the system's if it has fewer
DEFAULT_CORES = min(6, os.cpu_count() or 6)


def _stops_live_validation(function):
    """matchup, stopping the interim report it started (see oceanval.live)
    if it does not get to finish it: an error, or Ctrl+C."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        finally:
            live.abandon()

    return wrapper


def _restores_nctoolkit_options(function):
    """matchup, putting nctoolkit's cores and parallel options back as they
    were when it ends, however it ends. matchup sets them for its own work,
    and nctoolkit would otherwise go on using them for anything else in the
    session: with more than one core, it runs NCO, and CDO on multi-file
    datasets, in pools of its own."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        before = {name: nc.session_info[name] for name in ("cores", "parallel")}
        try:
            return function(*args, **kwargs)
        finally:
            for name, value in before.items():
                if nc.session_info[name] != value:
                    nc.options(**{name: value})

    return wrapper


@_stops_live_validation
@_restores_nctoolkit_options
def matchup(
    sim_dir=None,
    start=None,
    end=None,
    lon_lim=None,
    lat_lim=None,
    cores=DEFAULT_CORES,
    thickness=None,
    n_dirs_down=2,
    point_time_res=["year", "month", "day"],
    overwrite=False,
    ask=True,
    out_dir="",
    exclude=[],
    require = None,
    cache=False,
    n_check=None,
    as_missing=None,
    strict_names = True,
    live_validation = None,
    time_shift = None,
    data_store = None,
    domain_mask = None,
    skip_unfinished = True,
    **removed,
):
    """
    Match up model with observational data

    Parameters
    -------------

    sim_dir : str
        Folder containing model output
    start : int
        Start year. First year of the simulations to matchup.
        This must be supplied
    end : int
        End year. Final year of the simulations to matchup.
        This must be supplied
    lon_lim : list
        List of two floats, which must be provided. The first is the minimum longitude, the second is the maximum longitude. Default is None.
    lat_lim : list
        List of two float. Default is None, so no spatial subsetting will occur. The first is the minimum latitude, the second is the maximum latitude. Default is None.
    cores : int
        Number of cores to use for parallel extraction and matchups of data.
        Default is 6, or the system cores if less than 6.
        If you use a large number of cores you may run into RAM issues, so keep an eye on things.
        nctoolkit's own cores option is put back as it was once matchup finishes.
    thickness : str
        The cell thickness, as the name of the thickness variable in the model output or the path to a thickness file,
        or "z_level" for output on fixed depth levels. It must be given whenever a matchup needs the water column: a vertical
        gridded comparison, a gridded depth mean (depth_mean) or point observations through the water column; matchup raises otherwise.
        For NEMO output it can be left out: OceanVal finds it (e3t, or its other names; see oceanval.nemo) and says which it uses.
        So it can for ROMS and CROCO output, whose thickness is worked out from its s levels (see oceanval.roms).
        A name must be the variable's exact name in the model output, e.g. "e3t": a variable that only has it in its name, such as O3_c_e3t, is not used.
        A thickness file must hold only the thickness variable (or one with cell_thickness in its name), unless it is NEMO's (its output, or a mesh_mask.nc
        or domain_cfg.nc). The thickness can have a time dimension or not, and its vertical coordinate needs a positive attribute ("down" or "up"), to tell
        whether its first level is the surface; NEMO's is taken to be if it does not say.
        With "z_level", the model's levels must be depths (positive down); output on heights (positive up) needs the cell thickness instead.
        Raw FVCOM output needs none: it is found from its files, and the thickness of its sigma layers is worked out
        from them by nctoolkit's open_fvcom, so thickness is ignored for it.
    n_dirs_down : int
        Number of levels down to look for netCDF files. Default is 2, ie. the files are of the format ``*/*/*.nc``.
    point_time_res : list or str
        Which of "year", "month" and "day" point observations are matched to the model by. Default is ['year', 'month', 'day'].
        Leave out "year" to compare the observations climatologically, and "day" for monthly model output.
        Without "year", observations from every year are used (not only those in the simulation's years or the dataset's start and end); the model is still limited to its years.
        A point_time_res given to add_point_comparison is used for that dataset instead.
    overwrite : bool or list
        If True, existing matched data will be overwritten. Default is False, which keeps any matchup this run would make that is in out_dir already, and uses it as it is, so running a script again after a failure carries on where it stopped.
        A list overwrites only the existing matchups it picks, each entry a variable, for all its sources, or "variable/source", for one, as validate's variables takes them, e.g. ["temperature/COBE2"]: the others are kept.
        Matchups of variables or sources this run does not match up are left in out_dir either way (see validate's previous).
    ask : bool
        If True, the user will be asked if they are happy with the matchups. Default is True.
    out_dir : str
        Path to output directory. Default is "", so the output will be saved in the current directory.
        Nothing is written in it until the matchups are confirmed. The oceanval window chooses out_dir,
        overwrite and cores along with that answer.
    exclude : list
        List of strings to exclude. This is useful if you have files in the directory that you do not want to include in the matchup.
    require : list
        List of strings to require. This is useful if you want to only include files that have certain strings in their names. Defaults to None, so there are no requirements.
    skip_unfinished : bool
        If True (the default), files still being written by a simulation that is running are left out, so a run
        can be validated while it is going. Only the last file of each output stream is checked: it is left out if
        it changed in the last hour, or if it is a netCDF-4 file that has not been closed. The files used are
        those there when matchup starts. Set to False to read every file.
    cache : bool
        If True, caching will be used to speed up future matchups. Default is False.
    n_check : int
        Number of files to check when extracting variable mappings. Default is None, so all files will be checked.
    as_missing : float or list
        Value(s) to treat as missing in the model data. Default is None.
    strict_names : bool
        If True, variable names must match exactly those in the definitions. Default is True.
    live_validation : bool or dict
        Build an interim validation report, HTML only, as the matchups are made: each matchup's
        page is added as soon as the matchup is made, and the summary is run again, so the
        results can be looked at long before the last matchup is made. True builds it with
        validate's defaults. A dict gives validate's report options: out_dir, lon_lim, lat_lim,
        subregions, fixed_scale, concise, omit and transect (pdf, word and zip are for validate's
        full report).
        It is built in oceanval_interim_report, in out_dir (matchup's, unless the dict gives
        another), and matchup waits for it to be finished before returning. Build the full
        report with validate afterwards, as usual. Default is None, no interim report.
    time_shift : int
        Number of days to shift every model time by before matching up, e.g. -1 for output that
        dates each time mean at the end of the period it covers (00:00 on 1 February for a
        January mean): shifted back a day, each mean falls in the period it covers.
        Default is None: matchup checks whether the times of time means look like the ends of
        their periods and, if so, asks whether to shift them back a day (with ask=False it only
        says so, and leaves them as they are). 0 leaves the times as they are, without checking.
    data_store : None or False
        Whether to use your data store, the folder set in the oceanval window's Preferences
        where the built-in observational data downloaded (WOA23, OCCCI, NSBC, COBE2, OISST, CoralTemp, OSTIA, NSIDC, GLODAP and
        ICES) is kept for later matchups, used as the Preferences say. Your own data is never
        kept in it. Default is None, to use it if one is set; False does not use it for this run.
    domain_mask : str
        Match up only part of the domain: the path of a netCDF file with a single variable at a
        single time step, 1 in the cells wanted and 0 or missing elsewhere. It is copied, as 1
        and missing, to oceanval_matchups/domain_mask.nc. Gridded matchups put the model's monthly
        means on the file's grid by nearest neighbour and keep only the cells of 1; point matchups keep only the locations that are in a
        cell of 1, by nearest neighbour. Default is None, the whole domain.

    Returns
    -------------
    None
    Data will be stored in the matched directory.

  """
  # check if the sim_dir exists
    if sim_dir is None:
        raise ValueError("Please provide a sim_dir directory")
    if not os.path.exists(sim_dir):
        raise ValueError(f"{sim_dir} does not exist")
    # convert sim_dir to hard path
    if sim_dir is not None:
        sim_dir = os.path.abspath(sim_dir)

    if start is None:
        raise ValueError("Please provide a start year")
    if isinstance(start, int) is False:
        raise TypeError("Start must be an integer")

    if end is None:
        raise ValueError("Please provide an end year")
    if isinstance(end, int) is False:
        raise TypeError("End must be an integer")

    # check lon_lim and lat_lim are lists
    lon_lim, lat_lim = _checked_limits(lon_lim, lat_lim)

    # add this info to session_info
    session_info["lon_lim"] = lon_lim
    session_info["lat_lim"] = lat_lim

    cores = _checked_cores(cores)
    nc.options(cores=cores)
    session_info["cores"] = cores

    # kept in the matchups folder, and said so in session_info, once the matchups are confirmed
    domain_mask = domain_mask_mod.check(domain_mask)
    session_info["domain_mask"] = None

    _check_removed(removed)
    # raw FVCOM output is found from its files (see oceanval.fvcom.is_fvcom), once they are listed
    session_info["fvcom"] = False

    if thickness is not None:
        if isinstance(thickness, str):
            # if it ends with .nc check it exists
            if thickness.endswith(".nc"):
                if not os.path.exists(thickness):
                    raise FileNotFoundError(f"{thickness} does not exist")
    if thickness == "z-level":
        thickness = "z_level"
    if thickness == "z level":
        thickness = "z_level"
    if thickness == "z_level":
        session_info["z_level"] = True
    else:
        session_info["z_level"] = False

    # check n_dirs_down is an integer
    if not isinstance(n_dirs_down, int):
        raise TypeError("n_dirs_down must be an integer")
    if n_dirs_down < 0:
        raise ValueError("n_dirs_down must be a positive integer")
    session_info["levels_down"] = n_dirs_down

    if isinstance(point_time_res, str):
        point_time_res = [point_time_res]
    if isinstance(point_time_res, list) is False:
        raise TypeError("point_time_res must be a list or a string")
    session_info["point_time_res"] = copy.deepcopy(point_time_res)

    overwrite = _checked_overwrite(overwrite)
    session_info["overwrite"] = overwrite

    if not isinstance(ask, bool):
        raise TypeError("ask must be a boolean")

    # where the built-in observations downloaded are kept, if anywhere
    obs_store.start(obs_store.config(data_store))

    out_dir = _full_out_dir(out_dir)
    # add out_dir to session_info
    session_info["out_dir"] = out_dir + "/"

    # the interim report, built as the matchups are made (see oceanval.live)
    live_options = live.check_options(live_validation, out_dir)


    # check if exclude is a list or str
    if not isinstance(exclude, list):
        if isinstance(exclude, str):
            exclude = [exclude]
        else:
            raise TypeError("exclude must be a list or a string")
    # need to check each item in exclude is a string
    for ex in exclude:
        if not isinstance(ex, str):
            raise TypeError("each item in exclude must be a string")

    if require is not None:
        if isinstance(require, str):
            require = [require]
        if not isinstance(require, list):
            raise TypeError("require must be a list or a string")
        # need to check each item in require is a string
        for rq in require:
            if not isinstance(rq, str):
                raise TypeError("each item in require must be a string")

    session_info["require"] = require

    # the files still being written by a simulation that is running are left
    # out, and those there now are the only ones read (see _freeze_files)
    if not isinstance(skip_unfinished, bool):
        raise TypeError("skip_unfinished must be a boolean")
    _freeze_files(sim_dir, n_dirs_down, exclude, require, skip_unfinished)


    # check cache is a boolean
    if not isinstance(cache, bool):
        raise TypeError("cache must be a boolean")

    # check n_check is None or an integer
    if n_check is not None:
        if not isinstance(n_check, int):
            raise TypeError("n_check must be an integer")
    # ensure n_check is positive
        if n_check < 1:
            raise ValueError("n_check must be a positive integer")

    # check as_missing is None, float or list
    session_info["as_missing"] = as_missing = _checked_missing(as_missing)

    # check strict_names is a boolean
    if not isinstance(strict_names, bool):
        raise TypeError("strict_names must be a boolean")
    session_info["strict_names"] = strict_names

    if not time_stamps.valid(time_shift):
        raise TypeError("time_shift must be a whole number of days, or None")
    # until the times have been checked, nothing is shifted
    session_info["time_shift"] = 0

    gridded = []

    point = dict()
    point["all"] = []
    point["surface"] = []

    if len(definitions.keys) == 0:
        raise ValueError("You do not appear to have asked for any variables to be validated!")
    # each source of a variable is its own comparison, so these hold
    # (variable, source) pairs
    for key in definitions.keys:
        for source, comparison in definitions[key].point_comparisons.items():
            if comparison["vertical"]:
                point["all"].append((key, source))
            else:
                point["surface"].append((key, source))
        # do the same for gridded
        for source in definitions[key].gridded_comparisons:
            gridded.append((key, source))
    # the temperature and salinity matchups through the water column that a
    # stratification matchup gives too, added if not asked for (see
    # oceanval.strat_match), and those it wrote in this run
    reused = strat_match.add_reused(definitions, point["all"], session_info["point_time_res"])
    reused_made = set()
    # what the run asks of EN4's profiles, so that each year's zip is read once for all of it
    en4.expect(
        [
            (_en4_thinning(definitions[vv].point_comparisons[source]), layer == "surface")
            for layer in ("all", "surface")
            for vv, source in point[layer]
            if (definitions[vv].point_comparisons[source].get("recipe") or {}).get("kind") == "en4"
        ]
    )

    # if cache is True, create a cache directory in out_dir
    if cache:
        cache_dir = out_dir + "/.cache_oceanval/"
        if not os.path.exists(cache_dir):
            os.makedirs(cache_dir)
        session_info["cache_dir"] = cache_dir
        session_info["cache"] = True
        # create a mappings directory in cache_dir
        mappings_dir = cache_dir + "/mappings/"
        if not os.path.exists(mappings_dir):
            os.makedirs(mappings_dir)
        # list files in mappings_dir
        paths = glob.glob(mappings_dir + "/*.pkl")
        mapping_df = []
        for ff in paths:
            with open(ff, "rb") as f:
                output_dir = pickle.load(f)
            ff_path = list(output_dir.keys())[0]
            ff_output = list(output_dir.values())[0]
            # None for a matchup cached before the model variable was kept, which is not used
            ff_model_variable = output_dir.get("model_variable")
            ff_layer = os.path.basename(ff).split("_")[1]
            ff_variable = os.path.basename(ff).split("_")[2]
            mapping_df.append(
                pd.DataFrame(
                    {
                        "variable": [ff_variable],
                        "layer": [ff_layer],
                        "path": [ff_path],
                        "output": [ff_output],
                        "model_variable": [ff_model_variable],
                    }
                )
            )
        if len(mapping_df) > 0:
            mapping_df = pd.concat(mapping_df).reset_index(drop=True)
        session_info["cache_mapping"] = mapping_df

    else:
        session_info["cache_dir"] = None
        session_info["cache"] = False

    ds_depths = None


    session_info["short_title"] = _saved_titles(session_info["out_dir"]) | session_info["short_title"]

    sim_start = -1000
    sim_end = 10000

    if end is not None:
        sim_end = end

    if start is not None:
        sim_start = start

    # check validity of variables chosen

    # a grid file in sim_dir is found for the files in the directories below it too
    grid_beside.simulation(sim_dir)
    session_info["grids"], session_info["grid_files"] = {}, {}
    # what an earlier matchup in this session said of its own matchups
    session_info["end_messages"][:] = [text for text in session_info["end_messages"] if text not in _of_this_run]
    _of_this_run.clear()

    all_vars = definitions.keys

    all_df = extract_variable_mapping(sim_dir, exclude=exclude, n_check=n_check)
    # check if any model_variable is None
    var_found = list(all_df.variable.unique())
    missing = ",".join([x for x in all_vars if x not in var_found])
    # 
    if len(missing) > 0:
        _why_cdo_cannot([x for x in all_vars if x not in var_found])
        error = f"The model variables specified do not appear to be in the simulation output for the following: {missing}. Please check the model_variable names and try again."
        raise ValueError(error)

    # raw FVCOM output, which generate_mapping found from the files' mesh (see
    # oceanval.fvcom.is_fvcom): nctoolkit's open_fvcom opens it, on its own mesh
    fvcom = bool(session_info.get("fvcom", False))
    if fvcom and thickness is not None:
        warnings.warn("thickness is ignored for raw FVCOM output: the thickness of its sigma layers is worked out from its files")
    if fvcom:
        thickness = None
        session_info["z_level"] = False

    # add in anything that is missing

    missing_df = pd.DataFrame({"variable": all_vars}).assign(
        model_variable=None, pattern=None, time_res=None
    )

    all_df = (
        pd.concat([all_df, missing_df])
        .groupby("variable")
        .head(1)
        .reset_index(drop=True)
        )
    # check if the variables are in all_df

    pattern = all_df.reset_index(drop=True).iloc[0, :].pattern

    final_extension = extension_of_directory(sim_dir)

    if final_extension[0] == "/":
        final_extension = final_extension[1:]

    wild_card = final_extension + pattern
    wild_card = wild_card.replace("**", "*")
    for x in pathlib.Path(sim_dir).glob(wild_card):
        if not _usable([x]):
            continue
        path = x
        # convert to string
        path = str(path)
        break

    try:
        ds = nc.open_data(path, checks=False)
    except:
        raise ValueError("Problems finding files. Check n_dirs_down arg")

    # check length of lon_lim and lat_lim
    if session_info["lon_lim"] is not None:
        if len(session_info["lon_lim"]) != 2 or len(session_info["lat_lim"]) != 2:
            raise ValueError(
                "lon_lim and lat_lim must be lists of two floats, e.g. [-18, 9] and [42, 63]"
            )


    vars_available = list(
        all_df
        # drop rows where pattern is None
        .dropna()
        # get all variables
        .variable
    )
    # check variables chosen are valid

    remove = []

    gridded = [x for x in gridded if x[0] in vars_available]
    for key in point.keys():
        point[key] = [x for x in point[key] if x[0] in vars_available]
    gridded_vertical = [
        x for x in gridded if definitions[x[0]].gridded_comparisons[x[1]]["vertical"]
    ]
    # observations that are a mean over some depths need the model's water column too
    gridded_depth_mean = [
        x for x in gridded if definitions[x[0]].gridded_comparisons[x[1]].get("depth_mean")
    ]
    gridded_surface = [x for x in gridded if x not in gridded_vertical]

    var_chosen = [vv for vv, source in gridded + point["all"] + point["surface"]]
    var_chosen = list(set(var_chosen))

    # nothing is written in out_dir until the matchups are confirmed: the oceanval
    # window chooses out_dir along with yes. The thickness's bathymetry is kept until then
    bathymetry = None
    # the thickness before its missing values are set, if it is needed
    thickness_selected = None

    invert_thickness = False
    point_all = point["all"] + point["surface"]

    # go through variables in definitions
    thick_check = False
    for vv, source in gridded:
        # identifical if vertical_gridded is True
        if definitions[vv].gridded_comparisons[source]["vertical"]:
            thick_check = True
        if definitions[vv].gridded_comparisons[source].get("depth_mean"):
            thick_check = True
    if len(point["all"]) > 0:
        thick_check = True

    # FVCOM output is regridded onto depths later
    if thick_check and not fvcom:
        _check_water_column_variables(gridded_vertical + gridded_depth_mean + point["all"], all_df)

    if session_info["z_level"]:
        # on z-levels the model's levels are matched as depths, so they
        # cannot be heights. FVCOM output is regridded onto depths
        if thick_check and not fvcom:
            vertical = [
                vv for vv, source in gridded
                if definitions[vv].gridded_comparisons[source]["vertical"]
                or definitions[vv].gridded_comparisons[source].get("depth_mean")
            ]
            vertical += [vv for vv, source in point["all"]]
            read_as = dict(zip(all_df.variable, all_df.model_variable))
            for model_variable in dict.fromkeys(read_as.get(vv) or definitions[vv].model_variable for vv in vertical):
                name = model_expr.names(model_variable)[0]
                files = list(all_df.loc[all_df.model_variable == model_variable].example_file)
                ff = files[0] if len(files) > 0 else next(
                    (x for x in raw_options if name in nc.open_data(x, checks=False).variables), None
                )
                if ff is not None and _levels_are_heights(ff, name):
                    raise ValueError(
                        f"The vertical levels of {name} in {ff} are heights (positive up), but "
                        'with thickness="z_level" OceanVal matches observations by depth, positive '
                        "down. Give the cell thickness as thickness instead, or use output on depth levels."
                    )
        thick_check = False

    nemo_found = None
    if thick_check and not fvcom and thickness is None:
        from oceanval.create_recipes import _file_pattern, filter_paths

        # one file of each file type that was looked at
        looked = filter_paths(sorted(raw_options), exclude, session_info["require"])
        looked = list({_file_pattern(path): path for path in looked}.values())
        nemo_found = nemo.look(
            looked, folders=[*dict.fromkeys(os.path.dirname(path) for path in raw_options), sim_dir], anywhere=True,
        ) or roms.look(looked)
        if nemo_found is not None and nemo_found.thickness:
            print(nemo_found.using())
            thickness = nemo_found.thickness

    if thick_check:
        print("Sorting out thickness")
        ds_depths = False
        with warnings.catch_warnings(record=True) as w:
            # extract the thickness dataset
            cell_thickness_found = False
            if fvcom:
                # the thickness of the sigma layers, which nctoolkit's open_fvcom works out,
                # is the cell thickness, at the first time of a file of a variable through
                # the water column
                ff, name = _fvcom_layered_file(
                    all_df, gridded_vertical + gridded_depth_mean + point["all"]
                )
                ds_thickness = fvcom_mod.thickness_dataset(ff, name)
                thickness = fvcom_mod.THICKNESS
                thickness_label = f"the thickness of the sigma layers of {name} in {ff}"
                cell_thickness_found = True
            elif thickness is not None and os.path.exists(thickness):
                thickness_path, thickness_variable = thickness_in(thickness)
                ds_thickness = nc.open_data(thickness_path, checks=False)
                invert_thickness = is_z_up(ds_thickness[0], thickness_variable)
                thickness_name = thickness_variable
                ds_thickness.rename({thickness_variable: "cell_thickness"})
                thickness_label = f"{thickness_variable} in {thickness}"
                cell_thickness_found = True
                thickness = "cell_thickness"
            else:
                print(
                    "Vertical thickness is required for your matchups, but they are not supplied"
                )
                print("Searching through simulation output to find it")
                if thickness is None:
                    raise ValueError(
                        "Please provide the name of the thickness variable"
                        + ("" if nemo_found is None else f". {nemo_found.sentence()}")
                    )
                ff = _thickness_file(raw_options, thickness)
                ds_thickness = nc.open_data(ff, checks=False)
                thickness_name = thickness
                thickness_label = f"{thickness} in {ff}"
                cell_thickness_found = True
                invert_thickness = is_z_up(ff, thickness)

            if not cell_thickness_found:
                raise ValueError("Unable to find cell_thickness")

            # where its cells are, if CDO would not find them: the depths are matched by place
            if not fvcom:
                extent.place(ds_thickness, thickness_name)
            # only the variable of exactly this name, not others with it in
            # their names
            if os.path.exists(thickness) == False:
                if len(ds_thickness.times) > 0:
                    ds_thickness.subset(time=0, variables=thickness)
                else:
                    ds_thickness.subset(variables=thickness)
            ds_thickness.run()
            var_sel = _thickness_levels(ds_thickness, thickness, thickness_label)
            ds_thickness.subset(variables=var_sel)
            ds_thickness.run()
            print(f"Thickness variable is {ds_thickness.variables[0]} ({thickness_label})")
            # as it is before its missing values are set, for the oceanval
            # window, which gives them along with yes
            thickness_selected = ds_thickness

            if invert_thickness:
                if ask:
                    # user check
                    x = prompts.ask(
                        "The thickness data appears to have the sea surface at the bottom (i.e. increasing depth values down. DO NOT PROCEED IF THIS IS A NEMO SIMULATION. Is this correct? (y/n) ",
                        ("y", "n"),
                    )
                    if x.lower() == "n":
                        return None
                else:
                    print("###### Inverting thickness automatically")
                    print(
                        "The thickness data appears to have the sea surface at the bottom (i.e. increasing depth values down. This has been inverted automatically."
                    )
                    print("##########################################################################")

            # the bathymetry is written in out_dir once the matchups are confirmed
            bathymetry, ds_thickness_sim, ds_depths = _thickness_and_depths(
                thickness_selected, session_info["as_missing"], invert_thickness
            )

        for ww in w:
            if str(ww.message) not in _session_warnings():
                _session_warnings().append(str(ww.message))
        if ds_depths is False:
            raise ValueError(
                "You have asked for variables that require the specification of thickness"
            )
        print("Thickness is sorted out")

        ds_depths.run()
    if ds_depths is not None:
        session_info["ds_depths"] = ds_depths[0]
        session_info["ds_thickness"] = ds_thickness_sim[0]
    else:
        session_info["ds_depths"] = thickness
        session_info["ds_thickness"] = None 

    session_info["invert"] = invert_thickness

    # add the global checker here
    # sort all_df alphabetically by variable
    all_df = all_df.sort_values("variable").reset_index(drop=True)
    gridded.sort()

    chosen = all_df.query("variable in @var_chosen").dropna()
    files = _files_found(
        sim_dir, sorted(set(chosen.pattern)), exclude, session_info["require"], strict_names
    )
    # the files are looked at by CDO while the times are checked
    cdo_checked = cdo_check.start(path for found in files.values() for path in found)

    # time means whose times look like the end of the period each covers are
    # asked about before the matchups are shown, so that the files and dates
    # shown with them are those matched up (see oceanval.time_stamps). The
    # times are only shifted if the user says so, here or in their matchup
    # call. Raw FVCOM output is not checked
    if time_shift is None:
        time_shift = 0
        rows = [] if fvcom else time_stamps.check_rows(
            chosen, files, {vv: definitions[vv].short_title for vv in var_chosen}
        )
        if rows and ask:
            print(time_stamps.warning(rows))
            time_shift = time_stamps.ask(rows, prompts.ask)
            if time_shift:
                print(f"Add time_shift={time_shift} to your matchup call to keep this next time.")
            else:
                print("Add time_shift=0 to your matchup call to leave the times without checking next time.")
            print("******************************")
        elif rows:
            print(time_stamps.warning(rows, asked=False))
            print("******************************")
            session_info["end_messages"].append(time_stamps.end_message(rows))
    session_info["time_shift"] = time_shift
    cdo_check.require(cdo_checked)
    if time_shift:
        print(f"The model's times are shifted {time_stamps.describe(time_shift)} before matching up")

    print("Variables that will be matched up")
    print("******************************")
    if len(gridded) > 0:
        print(
            f"The following variables will be matched up with gridded surface data: {', '.join(f'{vv} ({source})' for vv, source in gridded)}"
        )

    print("******************************")
    print(f"** Inferred mapping of model variable names from {sim_dir}")

    all_df_print = copy.deepcopy(all_df).reset_index(drop=True)

    # new tidied variable
    new_variable = []
    for i in range(len(all_df_print)):
        if all_df.variable[i] in var_chosen:
            if all_df.pattern[i] is not None:
                new_variable.append(all_df.variable[i] + "**")
            else:
                new_variable.append(all_df.variable[i])
        else:
            new_variable.append(all_df.variable[i])
    all_df_print["variable"] = new_variable
    all_df_print = all_df_print.sort_values("variable")
    # move variable with ** in it to the top of the data frame
    all_df_print = all_df_print.sort_values(
        by="variable", key=lambda x: x.str.replace(r".*\*\*", "", regex=True)
    )
    all_df_print = all_df_print.reset_index(drop=True)
    # add a new row with --- in it after variables with ** in them
    new_row = pd.DataFrame(
        {"variable": ["---"], "model_variable": ["---"], "pattern": ["---"], "time_res": ["---"]}
    )
    all_df_print = pd.concat([all_df_print, new_row], ignore_index=True)
    all_df_print = all_df_print.sort_values(
        by="variable", key=lambda x: x.str.replace(r".*\*\*", "", regex=True)
    )
    all_df_print = all_df_print.reset_index(drop=True)

    # the names as the files have them
    all_df_print["model_variable"] = [
        x if x is None else model_expr.shown(x) for x in all_df_print.model_variable
    ]
    print(all_df_print.to_string(index=False))

    observations = dict()
    # each dataset, with the years of the run it is matched up for, its own
    # start and end within the run's: the window lists each variable once for
    # each of these, with the files in them and their dates (see
    # oceanval.model_check.year_groups)
    datasets = dict()

    def own_years(comparison):
        start, end = comparison.get("start"), comparison.get("end")
        return [
            sim_start if start is None else max(sim_start, int(start)),
            sim_end if end is None else min(sim_end, int(end)),
        ]

    def gridded_years(kind, vv, source):
        # {"years": [first, last]} of a gridded matchup (start and end are always given)
        if kind != "gridded":
            return {}
        first, last = own_years(definitions[vv].gridded_comparisons[source])
        return {"years": [int(first), int(last)]}

    for vv, source in gridded:
        observations.setdefault(vv, []).append(source)
        datasets.setdefault(vv, []).append(
            {"source": source, "gridded": True,
             "years": own_years(definitions[vv].gridded_comparisons[source])}
        )
    for vv, source in point["all"] + point["surface"]:
        observations.setdefault(vv, []).append(f"{source} (point)")
        dataset = {"source": f"{source} (point)", "gridded": False,
                   "years": own_years(definitions[vv].point_comparisons[source])}
        # a point dataset matched up at the surface and through the water column
        if dataset not in datasets.setdefault(vv, []):
            datasets[vv].append(dataset)
    # the matchups to make, as (kind, variable, source, layer), in the order
    # they are made
    items = (
        [("gridded", vv, source, None) for vv, source in gridded_surface]
        + [("point", vv, source, "surface") for vv, source in point["surface"]]
        + [("gridded", vv, source, None) for vv, source in gridded_vertical]
        + [("point", vv, source, "all") for vv, source in point["all"]]
    )
    # what the oceanval window shows in place of the table printed above
    details = {
        "kind": "matchups",
        "sim_dir": sim_dir,
        "years": [sim_start, sim_end],
        # how the times of the files are read, for the window's check of
        # their dates (see oceanval.model_check), and the days they are
        # shifted by, so that it shows the dates matched up
        "fvcom": bool(fvcom),
        "time_shift": time_shift,
        "rows": [
            {
                "variable": row.variable,
                "title": definitions[row.variable].short_title,
                "model_variable": model_expr.shown(row.model_variable),
                # the variables it is made of, named as the files name them
                "parts": model_expr.names(row.model_variable),
                "pattern": row.pattern,
                "observations": observations.get(row.variable, []),
                "groups": model_check.year_groups(
                    datasets.get(row.variable, []), [sim_start, sim_end]
                ),
                "files": len(files[row.pattern]),
                "time_res": row.time_res,
            }
            for row in chosen.itertuples()
        ],
        "files": {
            pattern: [os.path.relpath(path, sim_dir) for path in paths]
            for pattern, paths in files.items()
        },
        # each matchup, which the window lists to choose those the report validates;
        # a gridded one with the years it is matched up for, so
        # the window offers the figures of many years only for more than one
        # (oceanval.option_profiles)
        "matchups": [
            {
                "kind": kind,
                "variable": vv,
                "source": source,
                "layer": layer,
                "vertical": layer == "all" or (vv, source) in gridded_vertical,
                "title": definitions[vv].short_title,
                "key": selection.key(vv, source, layer),
                **gridded_years(kind, vv, source),
            }
            for kind, vv, source, layer in items
        ],
    }

    # point datasets matched by day against output coarser than daily, which
    # the window asks about once the matchups are right (see oceanval.time_res)
    time_res_rows = time_res.check_rows(
        point["all"] + point["surface"],
        dict(zip(chosen.variable, chosen.time_res)),
        lambda vv, source: definitions[vv].point_comparisons[source],
        session_info["point_time_res"],
        {vv: definitions[vv].short_title for vv in var_chosen},
    )
    if time_res_rows:
        details["point_time_res"] = {
            "default": list(session_info["point_time_res"]),
            "rows": time_res_rows,
        }

    # the grid files the cells' places are read from, which the answer approves
    chosen_rows = all_df.loc[all_df.variable.isin(var_chosen)]
    read_from = [
        (files[row.pattern][0], model_expr.names(row.model_variable)[0])
        for row in chosen_rows.dropna(subset=["model_variable", "pattern"]).itertuples()
        if files.get(row.pattern)
    ]
    grid_sentences = _find_grids(chosen_rows, files, fvcom)
    details["grids"] = [] if fvcom else extent.grids_beside(read_from, sim_dir)
    # and the variable the time of ROMS output is read from
    details["roms"] = [] if fvcom else roms.times_read(read_from)
    for time_read in details["roms"]:
        print(roms.sentence(time_read))

    question = "Are you happy with these matchups? (y/n) "
    if ask:
        x = prompts.ask(question, ("y", "n"), details=details)
    else:
        print("Are you happy with these matchups? Y/N")
        x = "y"

    if x.lower() not in ["y", "n"]:
        print("Provide Y or N")
        x = prompts.ask(question, ("y", "n"), details=details)

    if x.lower() == "n":
        print("Please adjust your variable names and try again")
        return None

    # the matchups are confirmed, so the simulation is one to offer again
    user_cache.record_sim_dir(sim_dir)

    # in the oceanval window, where the matchups go, which of those there already
    # are made again, and the cores are chosen along with yes (see oceanval.app)
    given = getattr(x, "settings", {})
    if "out_dir" in given:
        out_dir = _full_out_dir(given["out_dir"])
        session_info["out_dir"] = out_dir + "/"
        session_info["short_title"] = _saved_titles(session_info["out_dir"]) | session_info["short_title"]
    if "overwrite" in given:
        overwrite = session_info["overwrite"] = _checked_overwrite(given["overwrite"])
    if "cores" in given:
        cores = session_info["cores"] = _checked_cores(given["cores"])
        nc.options(cores=cores)
    # the spatial subset and the missing values, which the window asks along
    # with the cores: nothing before this has used them, but the thickness
    if "lon_lim" in given or "lat_lim" in given:
        lon_lim, lat_lim = _checked_limits(given.get("lon_lim"), given.get("lat_lim"))
        session_info["lon_lim"], session_info["lat_lim"] = lon_lim, lat_lim
    if "domain_mask" in given:
        # the window's domain mask (see oceanval.app.check_domain_mask)
        domain_mask = domain_mask_mod.check(given["domain_mask"])
    if "as_missing" in given:
        as_missing = _checked_missing(given["as_missing"])
        if as_missing != session_info["as_missing"]:
            session_info["as_missing"] = as_missing
            if thickness_selected is not None:
                bathymetry, ds_thickness_sim, ds_depths = _thickness_and_depths(
                    thickness_selected, as_missing, invert_thickness
                )
                session_info["ds_depths"] = ds_depths[0]
                session_info["ds_thickness"] = ds_thickness_sim[0]

    os.makedirs(session_info["out_dir"] + "oceanval_matchups", exist_ok=True)
    session_info["domain_mask"] = domain_mask_mod.keep(domain_mask, session_info["out_dir"] + "oceanval_matchups")
    ff_bath = session_info["out_dir"] + "oceanval_matchups/model_bathymetry.nc"
    if bathymetry is not None and not os.path.exists(ff_bath):
        bathymetry.vertical_sum()
        bathymetry.to_nc(ff_bath, zip=True)

    if time_res_rows:
        print(time_res.warning(time_res_rows))
        choice = getattr(x, "settings", {}).get("point_time_res")
        if choice is None and ask and not hasattr(x, "settings"):
            # at a terminal: the window chooses along with yes
            choice = time_res.ask_at_terminal(time_res_rows, prompts.ask)
        choice = time_res.clean_choice(choice, time_res_rows)
        changed = time_res.apply(choice, time_res_rows, session_info, definitions)
        for line in changed:
            print(line)
        if not changed:
            print("point_time_res is unchanged.")
        elif not hasattr(x, "settings"):
            print("Change point_time_res in your matchup script to keep this next time.")
        print("******************************")

    # in the oceanval window, the report's options are chosen along with yes,
    # and the interim report is built with them
    chosen = getattr(x, "settings", {}).get("live_validation")
    if chosen is not None:
        live_options = live.check_options(chosen, out_dir)
    builder = None
    if live_options is not None:
        # with one variable and source, the interim report would be the full
        # report built twice, so validate() is left to build it
        wanted = {
            (vv, source)
            for _, vv, source, layer in items
            if selection.wanted(live_options["variables"], vv, source, layer)
        }
        if len(wanted) > 1:
            builder = live.LiveValidation(
                live_options,
                out_dir,
                items,
                session_info["short_title"],
            )
            builder.start()
        else:
            print("Only one variable and source is matched up, so no interim report is built.")
    # the last run's record is this run's once it has finished
    selection.forget_last_run(session_info["out_dir"] + "oceanval_matchups")
    told = _Told(builder)
    prompts.tell(_matchups_news(items, session_info["short_title"], builder))
    for sentence in grid_sentences + [roms.sentence(each) for each in details["roms"]]:
        end_message(sentence, warn=False)

    out = session_info["out_dir"] + "/oceanval_matchups/mapping.csv"
    # check directory exists for out
    out_folder = os.path.dirname(out)
    if not os.path.exists(out_folder):
        os.makedirs(out_folder)

    df_out = all_df.drop(columns="time_res").dropna().reset_index(drop=True)
    final_extension = extension_of_directory(sim_dir)
    df_out["pattern"] = [sim_dir + final_extension + x for x in df_out.pattern]
    df_out["model_variable"] = [model_expr.shown(x) for x in df_out.model_variable]
    df_out.to_csv(out, index=False)
    # restrict all_df to only variables chosen
    all_df = all_df.query("variable in @var_chosen").reset_index(drop=True)

    final_extension = extension_of_directory(sim_dir)

    # combine all variables into a list
    all_vars = [vv for vv, source in gridded + point["all"] + point["surface"]]
    all_vars = list(set(all_vars))

    df_variables = all_df.query("variable in @all_vars").reset_index(drop=True)
    # remove rows where model_variable is None
    df_variables = df_variables.dropna().reset_index(drop=True)

    patterns = list(set(df_variables.pattern))

    times_dict = dict()
    # in the oceanval window, the check of the model output made before yes
    # has read the files' times already (see oceanval.model_check)
    times_index = getattr(x, "settings", {}).get("times_index")
    if times_index:
        listed = [path for pattern in patterns for path in files[pattern]]
        times_dict = model_check.load_times_index(times_index, listed)
        if times_dict:
            print(f"The times of {len(times_dict)} files were read when the model output was checked")

    print("*************************************")
    print("Indexing file time information")
    # the files listed with the question, for all the patterns at once, so
    # that they can be shared out between worker processes together
    index_times(
        [path for pattern in patterns for path in files[pattern]],
        fvcom=fvcom,
        times=times_dict,
    )
    if time_shift:
        # the dates every file's times are matched up by, in its pattern's calendar
        pattern_of = {path: pattern for pattern in patterns for path in files[pattern]}
        calendars = {
            pattern: time_stamps.calendar(files[pattern][0]) for pattern in patterns if files[pattern]
        }
        time_stamps.shift_index(
            times_dict, time_shift, lambda path: calendars.get(pattern_of.get(path), "standard")
        )

    # figure out the lon/lat extent in the model
    with warnings.catch_warnings(record=True) as w:
        lons = session_info["lon_lim"]
        lats = session_info["lat_lim"]

    all_df = all_df.dropna().reset_index(drop=True)
    df_mapping = all_df
    good_model_vars = [x for x in all_df.model_variable if x is not None]

    df_mapping = all_df

    point_all = point["all"] + point["surface"]
    point_announced = False

    def match_point_layer(key):
        """Match up the point observations of one layer, "surface" or "all"."""
        nonlocal point_announced
        if len(point[key]) == 0:
            return None
        if not point_announced:
            print("********************************")
            print("Matching up with observational point data")
            print("********************************")
            point_announced = True

        # if model_variable is None remove from all_df

        value = point[key]
        point_vars = value
        depths = copy.deepcopy(key)
        layer = depths

        # sorted, with stratification first: it gives temperature and salinity matchups
        point_vars[:] = strat_match.first(point_vars)

        for vv, source in point_vars:

            if (vv, source, layer) in reused_made:
                # written by the stratification matchup of its source, just now
                print(f"The {layer} {vv} ({source}) matchup was made with the stratification matchup")
                told.made("point", vv, source, layer)
                continue


            variable = vv

            out = f"{session_info['out_dir']}/oceanval_matchups/point/{layer}/{variable}/{source}/{source}_{layer}_{variable}.csv"
            csv = out

            # whether a matchup here already is made again, though not picked to be
            again = False
            # the csv there already, by when it was written: one left as it was is not of this run
            before = os.stat(csv).st_mtime_ns if os.path.exists(csv) else None
            # why it is not made, if it is not, and the exceptions that stopped it
            reasons, errors = [], []
            if os.path.exists(out) and not selection.picks(overwrite, variable, source, layer):
                if time_stamps.stored_time_shift(
                    os.path.join(os.path.dirname(out), "matchup_dict.pkl")
                ) != session_info["time_shift"]:
                    print(
                        f"The {layer} {vv} ({source}) matchup was made with the model's times "
                        "shifted differently, so it is made again"
                    )
                elif not extent.grid_kept(
                    os.path.join(os.path.dirname(out), "matchup_dict.pkl"), session_info["grids"].get(vv, ""),
                    *session_info["grid_files"].get(vv, ()),
                ):
                    print(
                        f"The {layer} {vv} ({source}) matchup was made with the model's cells in other places, "
                        "so it is made again"
                    )
                    again = True
                elif not _thinning_kept(out, definitions[variable].point_comparisons[source]):
                    print(
                        f"The {layer} {vv} ({source}) matchup was made with its profiles thinned "
                        "differently, so it is made again"
                    )
                    again = True
                elif gone := _wod_missing_years(out, definitions[variable].point_comparisons[source]):
                    print(
                        f"The {layer} {vv} ({source}) matchup was made without "
                        f"{', '.join(str(x) for x in gone)}, which could not be read, so it is made again"
                    )
                    again = True
                elif variable != strat_match.STRATIFICATION or _stratification_mld_kept(out, source):
                    # made already, and still in the report
                    told.made("point", vv, source, layer)
                    continue
                else:
                    again = True
            told.matching("point", vv, source, layer)

            all_df = df_mapping
            # not a query: it cannot see good_model_vars from in here
            all_df = all_df[all_df.model_variable.isin(good_model_vars)].reset_index(
                drop=True
            )

            all_df = all_df.dropna()
            all_df = all_df.query("variable == @vv").reset_index(drop=True)
            patterns = list(set(all_df.pattern))

            for pattern in patterns:
                final_extension = extension_of_directory(sim_dir)
                ensemble = _stream_files(
                    _usable(glob.glob(sim_dir + final_extension + pattern)),
                    example_files[pattern] if strict_names else None,
                    strict_names,
                    exclude,
                )

                df_times = []
                days = []
                for ff in ensemble:
                    df_ff = times_dict[ff]
                    df_times.append(
                        pd.DataFrame(
                            {
                                "month": df_ff.month,
                                "year": df_ff.year,
                                "day": df_ff.day,
                            }
                        ).assign(path=ff)
                    )
                df_times = pd.concat(df_times)

                # Idea: figure out if it is monthly or daily data
                # This might help speed things up

                sim_paths = list(set(df_times.path))
                sim_paths.sort()
                # write to the report

                min_year = df_times.year.min()
                max_year = df_times.year.max()
                session_info["min_year"] = min_year
                # factor in start
                session_info["min_year"] = max(session_info["min_year"], sim_start)
                session_info["max_year"] = max_year
                # factor in end
                session_info["max_year"] = min(session_info["max_year"], sim_end)

                def point_match(
                    variable, source, layer="all", ds_depths=None, df_times=None
                ):
                    with warnings.catch_warnings(record=True) as w:
                        point_variable = variable
                        model_variable = list(
                            all_df.query(
                                "variable == @point_variable"
                            ).model_variable
                        )[0]

                        comparison = definitions[variable].point_comparisons[source]

                        out = f"{session_info['out_dir']}/oceanval_matchups/point/{layer}/{variable}/{source}/{source}_{layer}_{variable}.csv"

                        # a comparison can set its own point_time_res, in
                        # place of the one given to matchup
                        point_time_res = copy.deepcopy(
                            comparison.get("point_time_res")
                            or session_info["point_time_res"]
                        )
                        # observations matched without their year are all
                        # used, whatever the years of the simulation
                        all_years = climatological(point_time_res)

                        # stratification: the casts' depths and the model's top and bottom cells, matched
                        # with the salinity in the same pass (see oceanval.strat_match)
                        strat = variable == strat_match.STRATIFICATION
                        strat_salinity = _stratification_salinity(sim_paths[0]) if strat else None
                        # how EN4's profiles are thinned (None: they are not, or it is another source)
                        thinned = _en4_thinning(comparison)

                        # the observations, for the oceanval window's grid
                        told.observing("point", variable, source, layer)
                        # the years of WOD that could not be read, gone without (oceanval.wod)
                        missing_years = []
                        if comparison["recipe"] is not None:
                            # recipes download the observations for the
                            # years and area being matched, instead of
                            # reading csvs from obs_path
                            if lon_lim is not None:
                                recipe_lon, recipe_lat = lon_lim, lat_lim
                            else:
                                recipe_lon, recipe_lat = _model_box(sim_paths[0], model_variable)
                            # which built-in point source (a recipe kept
                            # before there were two has no kind, and is ICES)
                            source_module = POINT_SOURCES[comparison["recipe"].get("kind", "ices")]
                            try:
                                download_start = max(session_info["min_year"], comparison["start"])
                                download_end = min(session_info["max_year"], comparison["end"])
                                if all_years:
                                    download_start, download_end = recipe_years(
                                        comparison["recipe"], variable, download_start, download_end
                                    )
                                extra = {}
                                if thinned is not None:
                                    # EN4's profiles are thinned as they are read (oceanval.thinning), those
                                    # of a matchup through the water column by the model's water depth
                                    extra = dict(
                                        thinning=thinned,
                                        layer=layer,
                                        water_depth=None if layer == "surface" else _water_depth_lookup(
                                            ds_depths, sim_paths[0], model_variable
                                        ),
                                        salinity_needed=strat
                                        and strat_salinity is not None
                                        and stratification.MLD_DEFINITIONS[_stratification_mld()]["salinity"],
                                    )
                                if comparison["recipe"].get("kind") == "wod":
                                    # a year its server will not send is asked about: tried again, or gone without
                                    extra["ask"] = ask
                                df = source_module.download_point_data(
                                    comparison["recipe"],
                                    download_start,
                                    download_end,
                                    recipe_lon,
                                    recipe_lat,
                                    **extra,
                                )
                                missing_years = list(df.attrs.get("missing_years") or [])
                                if comparison["recipe"].get("kind") == "geotraces":
                                    # matched by month, which drops the year, and the source is dropped
                                    # too: both are kept beside the matchup, for its page's figure of
                                    # when the observations were taken
                                    df = iron.save_sampling(domain_mask_mod.mask_points(df, session_info["domain_mask"]), out)
                            except Exception as error:
                                # the window says so at the bottom of its page
                                server_trouble.tell(
                                    error,
                                    source_module.API_BASE,
                                    live.matchup_key("point", variable, source, layer),
                                    f"{variable} ({source}, {layer})",
                                )
                                raise
                        else:
                            paths = point_files(comparison["obs_path"])

                            # a file that was named is always used
                            if not os.path.isfile(comparison["obs_path"]):
                                for exc in exclude:
                                    paths = [
                                        x
                                        for x in paths
                                        if f"{exc}" not in os.path.basename(x)
                                    ]

                            def read_csv_simyears(ff, layer = None):
                                df = read_point(ff)
                                # longitudes of 0 to 360 are made -180 to 180
                                if "lon" in df.columns:
                                    df = df.assign(
                                        lon=lambda x: x.lon.where(x.lon <= 180, x.lon - 360)
                                    )
                                min_year = session_info["min_year"]
                                max_year = session_info["max_year"]
                                if "year" in df.columns and not all_years:
                                    df = df.query(
                                        "year >= @min_year and year <= @max_year"
                                    ).reset_index(drop=True)
                                if layer == "surface":
                                    if "depth" in df.columns:
                                        df = df.query("depth <= 5").reset_index(
                                            drop=True
                                        )
                                        # drop depth
                                return df

                            df = pd.concat([read_csv_simyears(x, layer) for x in paths])
                        # ensure year is int
                        if "year" in df.columns:
                            df = df.assign(year=lambda x: x.year.astype(int))
                        if "year" in df.columns and not all_years:
                            # find point_start
                            point_start = comparison["start"]
                            point_end = comparison["end"]
                            df = df.query(
                                "year >= @point_start and year <= @point_end"
                            ).reset_index(drop=True)

                        if "source" in df.columns:
                            df = df.drop(columns=["source"])
                        # if it exists, coerce year to int
                        if "year" in df.columns:
                            df = df.assign(year=lambda x: x.year.astype(int))
                            # subset to
                        if "month" in df.columns:
                            df = df.assign(month=lambda x: x.month.astype(int))
                        if "day" in df.columns:
                            df = df.assign(day=lambda x: x.day.astype(int))
                        if layer == "surface":
                            if "depth" in df.columns:
                                df = df.query("depth <= 5").reset_index(drop=True)
                                # drop depth
                                df = df.drop(columns=["depth"])
                        told.observed("point", variable, source, layer)

                        for x in [
                            x
                            for x in ["year", "month", "day"]
                            if x not in point_time_res
                        ]:
                            if x in df.columns:
                                df = df.drop(columns=x)

                        # observations without a year would otherwise be
                        # matched with every year of the simulation, so only
                        # keep model times in the years asked for. Each
                        # time's position in its file is kept for subsetting
                        year_start = max(session_info["min_year"], comparison["start"])
                        year_end = min(session_info["max_year"], comparison["end"])
                        df_times = df_times.reset_index(drop=True)
                        df_times["time_index"] = df_times.groupby("path").cumcount()
                        df_times = df_times.query(
                            "year >= @year_start and year <= @year_end"
                        ).reset_index(drop=True)

                        sel_these = point_time_res
                        sel_these = [x for x in df.columns if x in sel_these]
                        if "year" in df.columns:
                            paths = list(
                                set(
                                    df.loc[:, sel_these]
                                    .drop_duplicates()
                                    .merge(df_times)
                                    .path
                                )
                            )
                        else:
                            paths = list(set(df_times.path))

                        if len(paths) == 0:
                            print(f"No matching times for {variable}")
                            if len(df) > 0:
                                of_model = df_times.loc[:, [x for x in ("year", "month", "day") if x in df.columns]]
                                reasons.append(
                                    f"none of its {len(df)} observations is at a time the model has output for (the "
                                    f"observations are of {_times_span(df)}, the model's output of {_times_span(of_model)})"
                                    if len(df_times) > 0
                                    else f"the model has no output from {year_start} to {year_end}"
                                )

                        manager = _manager()

                        df_times_new = copy.deepcopy(df_times)

                        valid_cols = [
                            "lon",
                            "lat",
                            "day",
                            "month",
                            "year",
                            "depth",
                            "observation",
                        ]
                        select_these = [x for x in df.columns if x in valid_cols]

                        if len(df) == 0:
                            print("No data for this variable")
                            reasons.append(
                                "there are no observations"
                                + (" in the top 5 m" if layer == "surface" else "")
                                + (" in the model's area" if comparison["recipe"] is not None else "")
                                + ("" if all_years else f" from {year_start} to {year_end}")
                            )
                            return None

                        if len(paths) > 0 and not fvcom:
                            # an error now, if the file does not say where its cells are (extent.NoPlaces): those of
                            # the reading of each file (mm_match) are only printed
                            extent.grid_file(paths[0], model_expr.names(model_variable)[0])

                        salinity_variable = None
                        if strat and len(paths) > 0:
                            salinity_variable = strat_salinity
                            top, bottom = _strat_cells(df, ds_depths, paths[0], model_variable, salinity_variable)
                            if top is None or bottom is None:
                                print("The model's top and bottom cells could not be found where the casts are")
                                reasons.append("the model's top and bottom cells could not be found where the casts are")
                                return False
                            places = strat_match.cells(df, top, bottom)
                            df = strat_match.with_cell_rows(df, places)
                            if len(df) == 0:
                                print("No cast is in the model's sea")
                                reasons.append("none of its casts is in the model's sea")
                                return False
                        elif layer == "all" and "depth" in df.columns and len(paths) > 0:
                            top = _top_cell_depths(df, ds_depths, paths[0], model_variable)
                            if top is not None:
                                df = _match_above_top_cell(df, top)

                        if "year" not in df.columns:
                            try:
                                point_time_res.remove("year")
                            except:
                                pass
                        if "month" not in df.columns:
                            try:
                                point_time_res.remove("month")
                            except:
                                pass
                        if "day" not in df.columns:
                            try:
                                point_time_res.remove("day")
                            except:
                                pass

                        df_all = manager.list()
                        # a matchup kept for a file (cache=True) is of the profiles of this thinning
                        cache_tag = None if thinned is None else f"thinning:{thinning_mod.key(thinned)}"

                        # whether the surface can be read from the first level alone (once for the variable,
                        # from the first file; not FVCOM's, which are on another vertical axis), and with
                        # a small chunk cache
                        surface_fast, small_cache = (
                            _surface_is_first_level(paths[0], model_variable)
                            if layer == "surface" and not fvcom and len(paths) > 0
                            else (False, False)
                        )

                        grid_setup = False

                        pbar = tqdm(total=len(paths), position=0, leave=True)
                        results = dict()
                        # the files that could not be matched (_NotMatched)
                        failed = []
                        # the files read, for the oceanval window's grid
                        told.files("point", variable, source, len(paths), 0, layer)

                        if cores > 1:
                            nc.options(parallel = True)
                            # made before the workers are forked, so they share it
                            _session_warnings()
                            pool = mp.Pool(cores)
                            try:
                                for ff in paths:

                                    temp = pool.apply_async(
                                        mm_match,
                                        [
                                            ff,
                                            model_variable,
                                            # only the observations at this file's times
                                            _rows_of_file(df, df_times_new, ff),
                                            df_times_new,
                                            ds_depths,
                                            point_variable,
                                            df_all,
                                            layer,
                                            surface_fast,
                                            small_cache,
                                            salinity_variable,
                                            cache_tag,
                                        ],
                                    )

                                    results[ff] = temp

                                for k, v in results.items():
                                    value = v.get()
                                    if value is not None:
                                        failed.append(value)
                                    pbar.update(1)
                                    told.files("point", variable, source, len(paths), pbar.n, layer)
                            finally:
                                # closed and joined, never terminated: the
                                # workers inherit nctoolkit's SIGTERM handler,
                                # which cleans up rather than stopping them,
                                # so terminating them would wait for ever
                                pool.close()
                                pool.join()
                                nc.options(parallel = False)
                        else:
                            for ff in paths:
                                value = mm_match(
                                    ff,
                                    model_variable,
                                    _rows_of_file(df, df_times_new, ff),
                                    df_times_new,
                                    ds_depths,
                                    point_variable,
                                    df_all,
                                    layer,
                                    surface_fast,
                                    small_cache,
                                    salinity_variable,
                                    cache_tag,
                                )
                                if value is not None:
                                    failed.append(value)
                                pbar.update(1)
                                told.files("point", variable, source, len(paths), pbar.n, layer)
                        told.files("point", variable, source, len(paths), len(paths), layer, finished=True)

                        df_all = list(df_all)
                        manager.shutdown()
                        df_all = [x for x in df_all if x is not None]
                        if failed:
                            errors.extend(
                                (extent.NoPlaces if each.nowhere else _FileNotMatched)(f"{each.path}: {each.error}")
                                for each in failed
                            )
                            first = _sentence(failed[0].why)
                            if any(len(x) > 0 for x in df_all):
                                end_message(
                                    f"The {layer} {variable} ({source}) matchup was made without {len(failed)} of "
                                    f"{len(paths)} model files: {first}"
                                )
                            else:
                                reasons.append(first)
                        if sum(len(x) for x in df_all) == 0 and not failed and not reasons:
                            reasons.append(
                                f"the model has no values where and when its {len(df)} observations are: they are "
                                "on the model's land, or outside its area"
                            )
                        # do nothing when there is no data
                        if len(df_all) == 0:
                            print(f"No data for {variable}")
                            time.sleep(1)
                            return False

                        df_all = pd.concat(df_all)

                        if strat:
                            written = _stratification_matchup(
                                df_all, df, places, out, source, model_variable, comparison, point_time_res,
                                paths[0], lon_lim, lat_lim, reused,
                            )
                            if written is None:
                                reasons.append("none of its casts could be compared with the model")
                                return False
                            reused_made.update((name, source, "all") for name in written)
                            return None

                        change_this = [
                            x
                            for x in df_all.columns
                            if x
                            not in [
                                "lon",
                                "lat",
                                "year",
                                "month",
                                "day",
                                "depth",
                                "observation",
                            ]
                        ][0]
                        #
                        df_all = df_all.rename(
                            columns={change_this: "model"}
                        ).merge(df)
                        # observations above the top cell were matched below
                        # it, so put back the depth they were observed at
                        if "obs_depth" in df_all.columns:
                            df_all = df_all.assign(depth=df_all.obs_depth).drop(
                                columns="obs_depth"
                            )
                        # add model to name column names with frac in them
                        df_all = df_all.dropna().reset_index(drop=True)
                        # fix the observations based on obs_unit_multiplier
                        multiplier = comparison["obs_multiplier"]
                        if multiplier != 1:
                            df_all = df_all.assign(
                                observation=lambda x: x.observation * multiplier
                            )
                        adder = comparison["obs_adder"]
                        if adder != 0:
                            df_all = df_all.assign(
                                observation=lambda x: x.observation + adder
                            )

                        grouping = copy.deepcopy(point_time_res)
                        grouping.append("lon")
                        grouping.append("lat")
                        grouping.append("depth")
                        grouping = [x for x in grouping if x in df_all.columns]
                        grouping = list(set(grouping))
                        df_all = df_all.dropna().reset_index(drop=True)
                        df_all = df_all.groupby(grouping).mean().reset_index()


                        n_matched = len(df_all)
                        # create directory for out if it does not exists
                        if not os.path.exists(os.path.dirname(out)):
                            os.makedirs(os.path.dirname(out))
                        if lon_lim is not None:
                            df_all = df_all.query(
                                f"lon > {lon_lim[0]} and lon < {lon_lim[1]}"
                            )
                        if lat_lim is not None:
                            df_all = df_all.query(
                                f"lat > {lat_lim[0]} and lat < {lat_lim[1]}"
                            )
                        # only those in the domain mask's cells of 1
                        df_all = domain_mask_mod.mask_points(df_all, session_info["domain_mask"])

                        if len(df_all) > 0:

                            if "year" not in point_time_res:
                                try:
                                    df_all = df_all.drop(columns="year")
                                except:
                                    pass
                            if "day" not in point_time_res:
                                try:
                                    df_all = df_all.drop(columns="day")
                                except:
                                    pass
                            if "month" not in point_time_res:
                                try:
                                    df_all = df_all.drop(columns="month")
                                except:
                                    pass
                            # special handling of temperature
                            if variable == "temperature":
                                max_model = df_all.model.max()
                                max_obs = df_all.observation.max()
                                if max_model > 100 and max_obs < 100:
                                    df_all = df_all.assign(
                                        observation=lambda x: x.observation + 273.15
                                    )   
                                if max_obs > 100 and max_model < 100:
                                    df_all = df_all.assign(
                                        observation=lambda x: x.observation - 273.15
                                    )

                            df_all.to_csv(out, index=False)
                            _save_point_matchup(
                                out, variable, model_variable, comparison, point_time_res, paths[0],
                                missing_years=missing_years,
                            )

                            return None
                        else:
                            print(f"No data for {variable}")
                            if n_matched > 0:
                                inside = [
                                    what for what, given in (
                                        ("lon_lim and lat_lim", lon_lim is not None or lat_lim is not None),
                                        ("the domain mask", session_info["domain_mask"] is not None),
                                    ) if given
                                ]
                                reasons.append(
                                    f"none of its {n_matched} matched observations is inside {' and '.join(inside)}"
                                )
                            time.sleep(1)
                            return False

                vv_variable = definitions[vv].long_name

                out = glob.glob(
                    session_info["out_dir"]
                    + "/"
                    + f"oceanval_matchups/point/{key}/{vv}/{source}/{source}_{key}_{vv}.csv"
                )

                if len(out) > 0:
                    # unless it was made with the model's times shifted
                    # differently, said above
                    if not again and not selection.picks(session_info["overwrite"], vv, source, key) and time_stamps.stored_time_shift(
                        out[0].replace(os.path.basename(out[0]), "matchup_dict.pkl")
                    ) == session_info["time_shift"]:
                        continue

                print(
                    f"Matching up model output of {key} {vv_variable} with {source} in-situ observational data"
                )

                try:
                    point_match(
                        vv, source, ds_depths=ds_depths, df_times=df_times, layer=key
                    )
                except Exception as error:
                    # the other matchups are still made: this one is said to have failed at the end, and
                    # is raised then if nothing was made
                    traceback.print_exc()
                    reasons.append(
                        str(error) if isinstance(error, extent.NoPlaces)
                        else f"{type(error).__name__}: {' '.join(str(error).split())[:300]}"
                    )
                    errors.append(error)

                output_warnings = []
                for ww in _session_warnings():
                    if ww is not None:
                        if ww in output_warnings:
                            continue
                        if "CDO found more than one time variable" in ww:
                            continue
                        if "coordinates variable time" in ww:
                            continue
                        output_warnings.append(str(ww))

                if len(output_warnings) > 0:
                    output_warnings = list(set(output_warnings))
                    print(f"Warnings for {vv_variable}")
                    for ww in output_warnings:
                        warnings.warn(message=ww)
                # empty session warnings

            if os.path.exists(csv) and os.stat(csv).st_mtime_ns != before:
                told.made("point", vv, source, layer)
            elif os.path.exists(csv) and not reasons:
                told.made("point", vv, source, layer)
            else:
                reason = " ".join(_sentence(each) for each in dict.fromkeys(reasons)) or "there was nothing to match"
                if before is not None and errors and all(isinstance(each, extent.NoPlaces) for each in errors):
                    reason = f"{_sentence(reason)} {extent.stale(os.path.dirname(csv))}"
                elif before is not None:
                    reason = f"{_sentence(reason)} The one made before is still in {os.path.dirname(csv)}, as it was"
                told.not_made("point", vv, source, layer, reason, errors[0] if errors else None)
        while session_warnings is not None and len(session_warnings) > 0:
            session_warnings.pop()

    gridded_args = dict(
        df_mapping=df_mapping,
        folder=sim_dir,
        exclude=exclude,
        sim_start=sim_start,
        sim_end=sim_end,
        lon_lim=lon_lim,
        lat_lim=lat_lim,
        times_dict=times_dict,
        example_files=example_files,
        on_matched=told.made,
        on_matching=told.matching,
        on_failed=told.not_made,
        reading=told.reading,
        on_observing=told.observing,
        on_observed=told.observed,
    )

    # the quick matchups first, so there are results to look at early: the
    # non-vertical ones, gridded then point, and then the vertical ones
    gridded_matchup(var_choice=gridded_surface, **gridded_args)
    match_point_layer("surface")
    gridded_matchup(var_choice=gridded_vertical, reset_failures=False, **gridded_args)
    match_point_layer("all")

    retry_failed_gridded(ask=ask, **gridded_args)
    # anything not made by now is not made
    messages = [str(text) for text in session_info["end_messages"]]
    prompts.tell({"kind": "matchups_finished", **({"messages": messages} if messages else {})})

    if len(session_info["end_messages"]) > 0:
        print("########################################")
        print("########################################")
        print("Important messages about matchups:")
        print("*" * 30)
        # write this info to a md report

        for x in session_info["end_messages"]:
            print(x)
        print("########################################")
        print("########################################")

    # store definitions as a pickle
    ff = session_info["out_dir"] + "oceanval_matchups/definitions.pkl"
    if os.path.exists(ff):
        os.remove(ff)
    import dill

    dill.dump(definitions, file=open(ff, "wb"))

    # output short titles
    ff = session_info["out_dir"] + "oceanval_matchups/short_titles.pkl"
    short_titles = session_info["short_title"]
    with open(ff, "wb") as f:
        pickle.dump(short_titles, f)
    
    # now add to the list of variables matched up
    ff = session_info["out_dir"] + "oceanval_matchups/variables_matched.pkl"
    if os.path.exists(ff):
        with open(ff, "rb") as f:
            variables_matched = pickle.load(f)
    else:
        variables_matched = []
    for vv in list(df_mapping.variable):
        if vv not in variables_matched:
            variables_matched.append(vv)
    with open(ff, "wb") as f:
        pickle.dump(variables_matched, f)

    # which of the matchups here this run made or kept, for validate(previous=False)
    selection.save_last_run(session_info["out_dir"] + "oceanval_matchups", told.made_keys)

    if fvcom:
        session_info["fvcom"] = False

    if builder is not None:
        builder.finish()

    # a run that made nothing, as something went wrong, has failed: one with nothing to match has not
    if not told.made_keys and told.errors:
        error = told.errors[0]
        if isinstance(error, (extent.NoPlaces, _FileNotMatched)) or len(told.errors) > 1:
            kind = extent.NoPlaces if all(isinstance(each, extent.NoPlaces) for each in told.errors) else ValueError
            raise kind("No matchups were made. " + " ".join(told.reasons)) from error
        raise error



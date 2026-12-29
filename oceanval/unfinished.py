"""Model output files still being written by a simulation that is running.

A running model has one file of each output stream open: XIOS appending its
records, or the run script copying the period just finished into its archive.
Such a file cannot be read safely (CDO and xarray fail on it, or read part of a
period), so OceanVal leaves it out, which lets it validate a run that is still
going.

The check is quick: it reads no data. A stream is the files whose names differ
only in their dates (create_recipes._file_pattern), and only the last file of
each stream can still be being written, so that file alone is looked at: one
stat and one read of its first 64 bytes. It is left out when

- it changed less than an hour ago (quiet()), or
- it is netCDF-4 (HDF5) and its superblock does not say it ends where it does.
  HDF5 sets a file's length to the end-of-file address in its superblock when it
  closes it, and writes that address again only when it flushes, so a file still
  open, half copied or left by a run that crashed is longer or shorter than it
  says. This catches a file left open for hours by a slow run, with no time to
  wait.

The decision is made once when a run starts (freeze and usable, for matchup's
many listings; analyze keeps the files it lists once), so a file the model
makes while OceanVal runs is not used either.
"""

import os
import time

from oceanval.session import session_info

# how long ago (seconds) the last file of a stream must have changed to be used
QUIET = 3600
# overrides QUIET, in seconds (the tests set 0: their files are written just before they are read)
QUIET_ENV = "OCEANVAL_UNFINISHED_SECONDS"
# the visualizer looks at none of the files, and leaves none out, when no more than this many are found
FEW = 10
# how many of the files left out are named
NAMED = 5

_HDF5 = b"\x89HDF\r\n\x1a\n"


def quiet():
    """How long ago, in seconds, the last file of a stream must have changed to
    be used: QUIET_ENV from the environment if it is set, else QUIET."""
    value = os.environ.get(QUIET_ENV, "").strip()
    if value:
        try:
            return float(value)
        except ValueError:
            pass
    return QUIET


def _address(header, start, size):
    """The little-endian address of size bytes at start in header."""
    return int.from_bytes(header[start : start + size], "little")


def _closed(path, size):
    """Whether path, of size bytes, is closed, from its first 64 bytes:
    for netCDF-4 (HDF5), whether its superblock says it ends at size (and, in a
    version 2 or 3 superblock, that it is not marked open for writing), False
    if the file stops inside the superblock. None for anything else (netCDF-3,
    whose header does not say, or a file that is empty or not netCDF at all,
    which is broken rather than being written once it is an hour old, and is
    left for the checks that say so)."""
    try:
        with open(path, "rb") as opened:
            header = opened.read(64)
    except OSError:
        return False
    if header[:8] != _HDF5:
        return None
    if len(header) < 48:
        return False
    version = header[8]
    if version in (0, 1):
        offsets = header[13]
        start = 24 if version == 0 else 28
        base = _address(header, start, offsets)
        end = _address(header, start + 2 * offsets, offsets)
    elif version in (2, 3):
        offsets = header[9]
        if header[11] & 1:
            return False
        base = _address(header, 12, offsets)
        end = _address(header, 12 + 2 * offsets, offsets)
    else:
        return None
    return base + end == size


def is_unfinished(path, now=None):
    """Whether path is still being written: it cannot be found, changed less
    than quiet() seconds ago (or in the future), or its netCDF-4 header does
    not say it is closed (see _closed)."""
    now = time.time() if now is None else now
    try:
        info = os.stat(path)
    except OSError:
        return True
    if now - info.st_mtime < quiet():
        return True
    return _closed(path, info.st_size) is False


def split(paths, now=None, few=0):
    """(kept, left_out): paths without the files still being written, in the
    order given, and those files, sorted. Only the last file of each stream (the
    files whose names differ only in their dates, see create_recipes._file_pattern)
    is looked at, as only it can still be being written. With few or fewer paths
    none is looked at and all are kept (the visualizer gives FEW: a few files are
    ones picked to be looked at, and are often just made)."""
    if len(paths) <= few:
        return list(paths), []
    from oceanval.create_recipes import _file_pattern

    now = time.time() if now is None else now
    last = {}
    for path in paths:
        stream = _file_pattern(path)
        if stream not in last or path > last[stream]:
            last[stream] = path
    left_out = sorted(path for path in last.values() if is_unfinished(path, now))
    if not left_out:
        return list(paths), []
    gone = set(left_out)
    return [path for path in paths if path not in gone], left_out


def told(left_out):
    """The line that says which files are left out as still being written, or
    None if none are."""
    if not left_out:
        return None
    names = [os.path.basename(path) for path in left_out]
    shown = ", ".join(names[:NAMED])
    if len(names) > NAMED:
        shown += f" and {len(names) - NAMED} more"
    count = len(names)
    return f"{count} file{'' if count == 1 else 's'} still being written {'is' if count == 1 else 'are'} left out: {shown}"


def tell(left_out):
    """Print which files are left out as still being written, if any."""
    line = told(left_out)
    if line is not None:
        print(line)


def freeze(sim_dir, paths):
    """Keep paths, files of the simulation in sim_dir listed when a matchup
    starts, as the only ones of that simulation it may read (see usable)."""
    session_info["usable"] = (
        os.path.normpath(sim_dir),
        frozenset(os.path.normpath(str(path)) for path in paths),
    )


def usable(paths):
    """Those of paths (strings, or pathlib paths, given back as strings) that
    the matchup running may read: the files of its simulation kept by freeze.
    Paths outside that simulation's directory, and every path when no matchup
    has started, are kept, as what is kept is of one simulation only."""
    frozen = session_info.get("usable")
    paths = [str(path) for path in paths]
    if frozen is None:
        return paths
    root, kept = frozen
    inside = root.rstrip(os.sep) + os.sep
    return [
        path
        for path in paths
        if os.path.normpath(path) in kept or not os.path.normpath(path).startswith(inside)
    ]

"""One grid cell of a simulation's output, read straight from the files, for the
plots the viewer opens when its map is clicked (see oceanval.viewer_point).

Only the cell is read: h5py is asked for its values by their indices, of the
variables, depths and times wanted and nothing else (no coordinates, no other
variables, no slice of the map), as netCDF4 and xarray read every variable's
metadata when they open a file. A compressed file is stored in blocks, and
reading one value unpacks its whole block, so what is asked for goes by those
blocks: a long file's times are read in steps of whole blocks, so that none is
unpacked twice, and the cell's other depths in the same blocks, which cost
nothing more, are sent back too. Of large blocks that are not compressed only
the values themselves are read. netCDF-3 files,
web addresses and compressions h5py does not know are read by netCDF4, with the
same indices.

The files are read in the order they are given, and each part is answered as
it is read, so that a plot can fill in while the rest is read. This process
reads them itself at first; if the rest would take it more than POOL_FROM
seconds, worker processes share it out, still in order.

Run as a script in a process of its own (see viewer_point.CellReading), which
can be stopped when the plot is closed. It imports nothing of OceanVal, as
importing the package takes seconds, and so its workers can be started with
spawn. It reads a request as JSON on stdin and answers with RESULT_MARKER lines
on stdout.

A request is {"spec", "files", "workers"}. The spec is what every file shares:
"names" the variables, "axes" what each of their dimensions is, in order ("t"
the times, "z" the depths, or the cell's index along it), "time_name" the
variable the dates are read from, None if there is none, and "time_attributes"
those of its attributes that say what its numbers mean. Where two of the
dimensions are times (a forecast's runs and lead times), those of the second are
next to each other: a file of 3 by 4 has 12. "beside", if given, is another
variable to read at the same times, in the same opening of the file, which
takes far less than one of its own ({"name", "axes": as those of the others, an
index, or some of them, rising, along each dimension but the times}: what says how
deep the levels are, FVCOM's zeta at the nodes of the cell, ROMS's at the cell or
those round it, or the thickness of NEMO's top cell); a file that has none is answered without. Each of
the files is {"file": its
number, "path", "start", "stop": the times wanted (stop None: all of them, and
the answer then has the file's time axis), "levels": the depths wanted}, and, where
the cell is not at the same place in each of them, "axes", its own.
"""

import base64
import json
import math
import os
import sys
import time

import numpy as np

try:
    import h5py
except ImportError:  # pragma: no cover
    h5py = None

RESULT_MARKER = "@@viewer_point@@"
# a long file's times are read in steps of about this many seconds, each answered as it is read
PIECE_SECONDS = 0.15
# the files are shared out to worker processes once this process alone would need longer than this
POOL_FROM = 1.0
# about how long workers take to start, during which this process reads on
POOL_START = 0.5
# a worker is given files enough for about this long at a time
TASK_SECONDS = 0.05
# the cell's other depths in the same blocks are kept while a piece holds no more values than this
FREE_VALUES = 200_000
# a block of this many bytes takes hardly longer to read than one value of it, which has to be found on the disk too
BLOCK_SMALL = 2**18
# the attributes of a variable that say what its stored numbers mean
ATTRIBUTES = ("_FillValue", "missing_value", "scale_factor", "add_offset", "_Unsigned")


# ---- one file ----

def _plain(value):
    """An attribute's value as JSON holds it: a number, a text, or a list of them."""
    if isinstance(value, np.ndarray):
        value = value.ravel()
        return _plain(value[0]) if value.size == 1 else [_plain(item) for item in value]
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value if isinstance(value, (str, int, float)) else str(value)


def _attributes(found):
    """{name: [dtype, value]} of attributes, their types kept, as a fill value is compared in the type of the data."""
    kept = {}
    for name, value in found.items():
        number = isinstance(value, (np.ndarray, np.generic)) and value.dtype.kind in "iuf"
        kept[name] = [value.dtype.str if number else None, _plain(value)]
    return kept


class _H5File:
    """A netCDF-4 file, through h5py."""

    def __init__(self, path):
        self.handle = h5py.File(path, "r")

    def _key(self, name):
        """What HDF5 calls a variable, or None if there is none: the second is netCDF-4's own name for one named after a
        dimension it is not the coordinate of."""
        keys = (name, f"_nc4_non_coord_{name}")
        return next((key for key in keys if self.handle.get(key, getclass=True) is h5py.Dataset), None)

    def _filters(self, key):
        """The filters (compression, mostly) of a variable's blocks."""
        made = self.handle[key].id.get_create_plist()
        return [made.get_filter(number)[0] for number in range(made.get_nfilters())]

    def readable(self, names):
        """Whether h5py knows how all of the variables are compressed: netCDF4 may have a plugin it has not."""
        return all(h5py.h5z.filter_avail(code) for key in map(self._key, names) if key for code in self._filters(key))

    def whole(self, name):
        """Whether the blocks of a variable are read whole: one that is compressed has to be, and a small one may as well."""
        key = self._key(name)
        found = self.handle[key]
        return bool(self._filters(key)) or math.prod(found.chunks or ()) * found.dtype.itemsize <= BLOCK_SMALL

    def variable(self, name):
        key = self._key(name)
        if key is None:
            raise ValueError(f"It has no {name}.")
        if self.whole(name):
            return self.handle[key]
        # HDF5 reads the whole of a block for one value of it, to keep it, unless it has nowhere to. (It passes over this
        # while the variable is open some other way, so nothing here holds it)
        access = h5py.h5p.create(h5py.h5p.DATASET_ACCESS)
        access.set_chunk_cache(0, 0, 1.0)
        return h5py.Dataset(h5py.h5d.open(self.handle.id, key.encode(), access))

    def chunks(self, variable):
        return variable.chunks

    def attributes(self, variable, names):
        return _attributes({name: variable.attrs[name] for name in names if name in variable.attrs})

    def close(self):
        self.handle.close()


class _NC4File:
    """Any other file netCDF4 opens: netCDF-3, or a web address."""

    def __init__(self, path):
        import netCDF4

        self.handle = netCDF4.Dataset(path)

    def variable(self, name):
        if name not in self.handle.variables:
            raise ValueError(f"It has no {name}.")
        found = self.handle.variables[name]
        # the numbers as they are stored: what they mean is worked out as the map's are (viewer_point.decoded)
        found.set_auto_maskandscale(False)
        return found

    def chunks(self, variable):
        try:
            chunks = variable.chunking()
        except Exception:  # noqa: BLE001 - a web address says nothing of them
            return None
        return tuple(chunks) if isinstance(chunks, (list, tuple)) else None

    def whole(self, name):
        # (a file with blocks is read here only if they are compressed)
        return True

    def attributes(self, variable, names):
        return _attributes({name: variable.getncattr(name) for name in names if name in variable.ncattrs()})

    def close(self):
        self.handle.close()


def is_address(path):
    return str(path).lower().startswith(("http://", "https://"))


def opened(path, names):
    """The file at path, open to read some variables of it: through h5py if it can read them all, or else netCDF4."""
    if h5py is not None and not is_address(path):
        try:
            file = _H5File(path)
        except OSError:
            # not HDF5
            return _NC4File(path)
        if file.readable(names):
            return file
        file.close()
    return _NC4File(path)


def _levels_read(levels, chunk, size, rows):
    """The depths to read for the depths wanted: those, and the others in the same blocks (each chunk depths)."""
    if chunk <= 1:
        return levels
    mates = [
        level for block in sorted({level // chunk for level in levels})
        for level in range(block * chunk, min((block + 1) * chunk, size))
    ]
    return mates if len(mates) * max(1, rows) <= FREE_VALUES else levels


def run_of(places):
    """Some indices, rising, as a file is asked for them: a slice where they are next to each other, as one place is read
    quicker so, and several of a block in one request, or it is unpacked for each."""
    return slice(places[0], places[-1] + 1) if places[-1] - places[0] + 1 == len(places) else places


def _packed(values):
    """An array as JSON holds it, unpacked by viewer_point."""
    return [values.dtype.str, base64.b64encode(np.ascontiguousarray(values).tobytes()).decode("ascii")]


def _spec_of(file, spec):
    """The spec a file of a request is read by: with its own axes, if it has any."""
    return dict(spec, axes=file["axes"]) if "axes" in file else spec


class Cell:
    """The cell of one open file (see the module's account of a request)."""

    def __init__(self, path, spec):
        self.path = path
        self.spec = spec
        # the file of what is read beside it, where that is another
        self.other = None
        beside = None if (spec.get("beside") or {}).get("files") else (spec.get("beside") or {}).get("name")
        self.file = opened(path, [*spec["names"], *filter(None, [spec["time_name"], beside])])
        try:
            self._find()
        except BaseException:
            self.close()
            raise

    def _find(self):
        axes = self.spec["axes"]
        self.variables = [self.file.variable(name) for name in self.spec["names"]]
        for name, variable in zip(self.spec["names"], self.variables):
            if len(variable.shape) != len(axes) or any(
                isinstance(axis, int) and axis >= size for axis, size in zip(axes, variable.shape)
            ):
                raise ValueError(f"{name} has other dimensions there.")
        shape = self.variables[0].shape
        times = [number for number, axis in enumerate(axes) if axis == "t"]
        self.time_sizes = [int(shape[axis]) for axis in times]
        self.time_axis = times[-1] if times else None
        self.level_axis = axes.index("z") if "z" in axes else None
        # a variable that does not change in time is one row, and one with no depths one level
        self.rows = math.prod(self.time_sizes)
        self.levels = int(shape[self.level_axis]) if self.level_axis is not None else 1
        self.chunks = [self.file.chunks(variable) for variable in self.variables]
        self.whole = any(self.file.whole(name) for name in self.spec["names"])
        self.beside = self._find_beside(self.spec.get("beside"))

    def _find_beside(self, asked):
        """The variable read beside the others, and what is read of it but for the times, or None if there is none of the same
        times."""
        if not asked:
            return None
        file = self.file
        try:
            if asked.get("files"):
                # in a file of its own, for each of the variable's
                file = self.other = opened(asked["files"][self.path], [asked["name"]])
            variable = file.variable(asked["name"])
        except (ValueError, OSError, KeyError):
            return None
        axes, shape = asked["axes"], variable.shape
        if len(shape) != len(axes) or [int(size) for axis, size in zip(axes, shape) if axis == "t"] != self.time_sizes:
            return None
        places = [axis if axis == "t" or isinstance(axis, list) else [axis] for axis in axes]
        if any(some != "t" and some[-1] >= size for some, size in zip(places, shape)):
            return None
        return variable, [some if some == "t" else run_of(some) for some in places], file

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.file.close()
        if self.other is not None:
            self.other.close()

    def _block(self, axis):
        """The most a block of any of the variables holds along an axis: 1 where they are not stored in blocks."""
        if axis is None:
            return 1
        return max([int(chunks[axis]) for chunks in self.chunks if chunks] or [1])

    def rows_a_block(self):
        return max(1, min(self._block(self.time_axis), self.rows))

    def levels_a_block(self):
        return max(1, min(self._block(self.level_axis), self.levels))

    def block_bytes(self):
        """The memory a block takes unpacked, 0 where they are not stored in blocks."""
        return max([
            math.prod(chunks) * variable.dtype.itemsize
            for chunks, variable in zip(self.chunks, self.variables) if chunks
        ] or [0])

    def read(self, start, stop, levels):
        """The answer for the times start to stop (indices in the file) at the depths wanted."""
        try:
            return self._read(start, stop, levels)
        except OSError:
            if not isinstance(self.file, _H5File):
                raise
            # netCDF4 may be able to
            other = _NC4File(self.path)
            self.close()
            self.other = None
            self.file = other
            self._find()
            return self._read(start, stop, levels)

    def _read(self, start, stop, levels):
        stop = max(start, min(stop, self.rows))
        wanted = [level for level in levels if level < self.levels]
        if not wanted:
            raise ValueError("It has fewer depths.")
        taken = wanted
        if self.whole:
            taken = _levels_read(wanted, self._block(self.level_axis), self.levels, stop - start)
        # one run of depths is one slice of the file
        run = taken[-1] - taken[0] + 1 == len(taken)
        depths = slice(taken[0], taken[-1] + 1) if run else taken
        values, attributes = [], []
        for variable in self.variables:
            parts = []
            for times in self._times(start, stop):
                times = iter(times)
                got = np.asarray(variable[tuple(
                    next(times) if axis == "t" else depths if axis == "z" else axis for axis in self.spec["axes"]
                )])
                # what is left is the times and the depths, in the variable's own order
                if self.time_axis is not None and self.level_axis is not None and self.level_axis < self.time_axis:
                    got = got.T
                parts.append(got.reshape(-1, len(taken)))
            values.append(_packed(np.concatenate(parts) if parts else np.empty((0, len(taken)), variable.dtype)))
            attributes.append(self.file.attributes(variable, ATTRIBUTES))
        answer = {
            "start": start, "stop": stop, "rows": self.rows, "levels": taken, "values": values, "attributes": attributes,
        }
        if self.beside is not None:
            variable, places, file = self.beside
            parts = [
                np.asarray(variable[tuple(next(times) if some == "t" else some for some in places)])
                for times in map(iter, self._times(start, stop))
            ]
            answer["beside"] = {
                "values": _packed(np.concatenate([part.reshape(-1) for part in parts]) if parts else np.empty(0, variable.dtype)),
                "attributes": file.attributes(variable, ATTRIBUTES),
            }
        return answer

    def _times(self, start, stop):
        """The indices along each dimension of times that are the times start to stop: a slice of the last of them, for
        each place along those before it."""
        if len(self.time_sizes) < 2:
            return [(slice(start, stop),)]
        *before, size = self.time_sizes
        return [
            (*(int(at) for at in np.unravel_index(place, before)), slice(max(start - place * size, 0), min(stop - place * size, size)))
            for place in range(start // max(size, 1), -(-stop // max(size, 1)))
        ]

    def times(self):
        """The file's time axis, as it is stored."""
        variable = self.file.variable(self.spec["time_name"])
        return {
            "values": _packed(np.asarray(variable[...]).ravel()),
            "attributes": self.file.attributes(variable, self.spec["time_attributes"]),
        }


def _answer(cell, file, start, stop):
    """The answer for the times start to stop of an open file."""
    answer = cell.read(start, stop, file["levels"])
    if file["stop"] is None and start == 0 and cell.spec["time_name"]:
        answer["times"] = cell.times()
    return {"file": file["file"], **answer}


def _failed(file, error):
    return {"file": file["file"], "error": str(error) or type(error).__name__}


def read_piece(file, spec, start=None, stop=None):
    """The answer for the times start to stop of a file (by default those wanted of it), with an "error" if it could
    not be read. Never raises."""
    try:
        with Cell(file["path"], _spec_of(file, spec)) as cell:
            if start is None:
                start, stop = file["start"], cell.rows if file["stop"] is None else file["stop"]
            return _answer(cell, file, start, stop)
    except Exception as error:  # noqa: BLE001 - a file that cannot be read is told of, and the rest are read
        return _failed(file, error)


# ---- the files of a request ----

def _rows_of(file, usual):
    """How many times are wanted of a file: the usual number, where that is not known."""
    return usual if file["stop"] is None else file["stop"] - file["start"]


def _step(at, stop, block, rows):
    """Where a step of about rows times from at ends: at the end of a block of block times, or at stop."""
    return min(stop, (at // block) * block + max(1, round(rows / block)) * block)


def _memory():
    """The memory the blocks being unpacked may take: a quarter of the machine's."""
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 4
    except (AttributeError, ValueError, OSError):  # pragma: no cover
        return 1.5e9


def read_files(files, spec, workers=1):
    """The answers for each of files in turn, as they are read. Those after the first few are read by workers
    processes when there is much to read and this file is run as a script (a worker of this module imported as
    oceanval.viewer_point_read would import all of OceanVal)."""
    # since when, and how many times have been read in it, for how long each takes: not counting the first answer,
    # which waits for netCDF4 to be imported and the disk to start, unless it alone is long
    began = time.perf_counter()
    rows_read = answers = 0
    # what is left after the file being read: the times where they are known, and the files where they are not
    known = sum(_rows_of(file, 0) for file in files)
    unknown = sum(file["stop"] is None for file in files)
    pooling = __name__ == "__main__" and workers > 1
    for number, file in enumerate(files):
        known -= _rows_of(file, 0)
        unknown -= file["stop"] is None
        try:
            with Cell(file["path"], _spec_of(file, spec)) as cell:
                start = file["start"]
                stop = cell.rows if file["stop"] is None else min(file["stop"], cell.rows)
                block = rows = cell.rows_a_block()
                at = start
                while True:
                    after = _step(at, stop, block, rows)
                    piece_began = time.perf_counter()
                    yield _answer(cell, file, at, after)
                    now = time.perf_counter()
                    answers += 1
                    rows_read += max(1, after - at)
                    # the next step is as long as fits PIECE_SECONDS
                    rows = max(1, after - at) * min(4, PIECE_SECONDS / max(now - piece_began, 1e-6))
                    at = after
                    each = (now - began) / rows_read
                    left = stop - at + known + unknown * max(1, stop - start)
                    if answers == 1 and now - began < POOL_FROM:
                        began, rows_read = now, 0
                    elif pooling and left * each > POOL_FROM and not is_address(file["path"]):
                        rest = [(file, at, stop)] if at < stop else []
                        rest += [(other, None, None) for other in files[number + 1:]]
                        break
                    if at >= stop:
                        rest = None
                        break
                size = cell.block_bytes()
        except Exception as error:  # noqa: BLE001 - told of, and the rest are read
            yield _failed(file, error)
            continue
        if rest is not None:
            if size:
                workers = max(1, min(workers, int(_memory() // (2 * size))))
            yield from _shared(rest, spec, workers, block, each, max(1, stop - start))
            return


def _shared(rest, spec, workers, block, each, usual):
    """The answers for the pieces in rest (a file, and the times start to stop of it, or None), by worker processes,
    this process reading the first of them while the workers start. each is how long a time takes to read, block the
    times in a block, and usual how many times a file has."""
    import concurrent.futures
    import multiprocessing

    # long files are cut into steps of about PIECE_SECONDS
    size = PIECE_SECONDS / each
    pieces = []
    for file, start, stop in rest:
        if start is None and (file["stop"] is None or _rows_of(file, usual) < 2 * size):
            pieces.append((file, None, None, each * _rows_of(file, usual)))
            continue
        at, stop = (file["start"], file["stop"]) if start is None else (start, stop)
        while at < stop:
            after = _step(at, stop, block, size)
            pieces.append((file, at, after, each * (after - at)))
            at = after
    # the first of them are this process's own, and the rest go in tasks of about TASK_SECONDS
    mine, spent = [], 0.0
    while len(mine) < len(pieces) and spent < POOL_START:
        spent += pieces[len(mine)][3]
        mine.append(pieces[len(mine)])
    tasks, spent = [[]], 0.0
    for piece in pieces[len(mine):]:
        if spent >= TASK_SECONDS:
            tasks.append([])
            spent = 0.0
        tasks[-1].append(piece)
        spent += piece[3]
    pool = None
    if workers > 1 and len(tasks) > 1:
        try:
            pool = concurrent.futures.ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"))
        except Exception:  # noqa: BLE001 - read here instead
            pass
    if pool is None:
        yield from _read_task(pieces, spec)
        return
    with pool:
        waiting = {pool.submit(_read_task_whole, task, spec): task for task in tasks}

        def of(future):
            task = waiting.pop(future)
            try:
                return future.result()
            except Exception:  # noqa: BLE001 - a worker that died (out of memory): its files are read here
                return _read_task(task, spec)

        for answer in _read_task(mine, spec):
            yield answer
            for future in [future for future in waiting if future.done()]:
                yield from of(future)
        for future in concurrent.futures.as_completed(list(waiting)):
            yield from of(future)


def _read_task(pieces, spec):
    for file, start, stop, _ in pieces:
        yield read_piece(file, spec, start, stop)


def _read_task_whole(pieces, spec):
    return list(_read_task(pieces, spec))


def main():
    try:
        request = json.load(sys.stdin)
        files, spec, workers = request["files"], request["spec"], int(request.get("workers") or 1)
    except Exception:  # noqa: BLE001 - nothing to read
        return
    for answer in read_files(files, spec, workers):
        sys.stdout.write(RESULT_MARKER + json.dumps(answer) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()

"""How the CI jobs share the test suite out between them.

The tests are cut into units: what has to run in one job (a module fixture that runs matchup() or validate() is paid
for once by the job that runs its tests). A file is one unit, unless SPLIT cuts it further. Each unit's time, the
median of some CI runs' junit files, is in ci_durations.json; a unit not in it (a new test) is given DEFAULT seconds.
The units are packed, the longest first, each into the job it lengthens least (a job's time being the longest of
its files' shares, as pytest-xdist's --dist loadfile runs a file on one worker, or all of it shared between its
workers, whichever is longer), so every job works out the same packing from the same collection, and each job
runs its longest units first.

    OCEANVAL_CI_GROUP=3/20 OCEANVAL_CI_WORKERS=3 python -m pytest -n 3 --dist loadfile tests

runs the third of 20 jobs (conftest.py's pytest_collection_modifyitems deselects the rest). To refresh the times
from runs' junit artifacts (gh run download <id> -p 'durations-linux-*' -D <folder>, one folder per run):

    python tests/ci_split.py update <folder> [<folder> ...]

and to see the packing a collection gives:

    python -m pytest --collect-only -q tests | python tests/ci_split.py plan 20 3
"""

import json
import os
import statistics
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
DURATIONS = os.path.join(HERE, "ci_durations.json")
DEFAULT = 60.0

# how a file is cut into units: "case" a unit per class, per first part of a parametrize id (the figure tests'
# lazily drawn cases) and one for the file's other tests; "class" a unit per class and one for the module's own
# functions; "test" a unit per test function (its parametrizations together). Any other file is one unit.
SPLIT = {
    "tests/test_sim_plots.py": "case",
    "tests/test_analysis_plots.py": "case",
    "tests/test_sim_compare.py": "class",
    "tests/test_matchups.py": "class",
    "tests/test_gridded_matchups.py": "class",
    "tests/test_live_validation.py": "class",
    "tests/test_community.py": "class",
    "tests/test_analysis_report.py": "test",
    "tests/test_app.py": "test",
    "tests/test_sim_compare_app.py": "test",
    "tests/test_analysis_app.py": "test",
}

def unit_of(nodeid):
    """The unit of the test with this pytest node id."""
    path, *rest = nodeid.split("::")
    mode = SPLIT.get(path)
    if not mode or not rest:
        return path
    classes, function = rest[:-1], rest[-1]
    name, _, param = function.partition("[")
    if mode == "test":
        return "::".join([path, *classes, name])
    if classes:
        return f"{path}::{classes[0]}"
    if mode == "case" and param:
        return f"{path}[{param.rstrip(']').split('-')[0]}]"
    return path


def load(path=DURATIONS):
    """The seconds of each unit, from ci_durations.json (none if it is missing)."""
    try:
        with open(path) as file:
            return {key: float(value) for key, value in json.load(file)["units"].items()}
    except FileNotFoundError:
        return {}


def unit_times(nodeids, durations):
    """{unit: seconds} for the units of these tests, DEFAULT for a unit with no time."""
    return {unit: durations.get(unit, DEFAULT) for unit in {unit_of(nodeid) for nodeid in nodeids}}


def file_of(unit):
    """The test file a unit is of."""
    return unit.split("::")[0].split("[")[0]


def _estimate(files, total, workers):
    """A job's time: the longest of its files' shares (pytest-xdist's --dist loadfile runs a file's tests on one
    worker), or all of it shared between its workers, whichever is longer."""
    return max(max(files.values(), default=0.0), total / workers)


def pack(units, jobs, workers=1):
    """{unit: job number, 1 to jobs}: the longest unit first, each into the job it lengthens least (then the job
    with least in it, then the lowest number), so the longest units each have a job of their own and the same
    units always give the same packing."""
    files, total = [{} for _ in range(jobs)], [0.0] * jobs
    packed = {}

    def adding(j, unit):
        share = dict(files[j])
        share[file_of(unit)] = share.get(file_of(unit), 0.0) + units[unit]
        return share

    for unit in sorted(units, key=lambda unit: (-units[unit], unit)):
        job = min(range(jobs), key=lambda j: (_estimate(adding(j, unit), total[j] + units[unit], workers), total[j], j))
        files[job] = adding(job, unit)
        total[job] += units[unit]
        packed[unit] = job + 1
    return packed


def job_seconds(units, packed, jobs, workers=1):
    """Each job's estimated time, as pack() works it out."""
    out = []
    for job in range(1, jobs + 1):
        files = {}
        for unit in units:
            if packed[unit] == job:
                files[file_of(unit)] = files.get(file_of(unit), 0.0) + units[unit]
        out.append(_estimate(files, sum(files.values()), workers))
    return out


def parse_group(value):
    """(job, jobs) from OCEANVAL_CI_GROUP's 'i/N'."""
    job, jobs = (int(x) for x in value.split("/"))
    if not 1 <= job <= jobs:
        raise ValueError(f"OCEANVAL_CI_GROUP={value}: the job must be 1 to {jobs}")
    return job, jobs


def junit_nodeids(path):
    """(node id, seconds) of each test in a junit file written by pytest from the repository's root."""
    for case in ET.parse(path).getroot().iter("testcase"):
        parts = case.get("classname", "").split(".")
        module = next((i for i, part in enumerate(parts) if part.startswith("test_")), None)
        if module is None:
            continue
        nodeid = "::".join(["/".join(parts[: module + 1]) + ".py", *parts[module + 1:], case.get("name", "")])
        yield nodeid, float(case.get("time") or 0)


def run_units(folder):
    """{unit: seconds} summed over the tests of every junit file under one run's folder."""
    units = {}
    for root, _, files in os.walk(folder):
        for name in files:
            if name.endswith(".xml"):
                for nodeid, seconds in junit_nodeids(os.path.join(root, name)):
                    unit = unit_of(nodeid)
                    units[unit] = units.get(unit, 0.0) + seconds
    return units


def update(folders, path=DURATIONS):
    """Write each unit's median time over these runs' folders to ci_durations.json."""
    runs = [run_units(folder) for folder in folders]
    keys = sorted(set().union(*runs))
    units = {key: round(statistics.median(run[key] for run in runs if key in run), 1) for key in keys}
    with open(path, "w") as file:
        json.dump({"default": DEFAULT, "units": units}, file, indent=1, sort_keys=True)
        file.write("\n")
    return units


def main(argv):
    if argv[:1] == ["update"] and len(argv) > 1:
        units = update(argv[1:])
        print(f"{len(units)} units, {sum(units.values()) / 60:.0f} minutes, written to {DURATIONS}")
    elif argv[:1] == ["plan"]:
        jobs = int(argv[1]) if len(argv) > 1 else 20
        workers = int(argv[2]) if len(argv) > 2 else 1
        nodeids = [line.strip() for line in sys.stdin if "::" in line]
        units = unit_times(nodeids, load())
        packed = pack(units, jobs, workers)
        for job, seconds in enumerate(job_seconds(units, packed, jobs, workers), start=1):
            mine = sorted((u for u in units if packed[u] == job), key=lambda u: -units[u])
            print(f"job {job:2d}: {seconds:6.0f} s  {len(mine)} units, the longest {mine[0]} ({units[mine[0]]:.0f} s)"
                  if mine else f"job {job:2d}: nothing")
        print(f"{len(nodeids)} tests, {len(units)} units, {sum(units.values()) / 60:.0f} minutes in all")
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Starting a process on macOS without fork (oceanval.processes)."""

import os
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
import time
import types

import numpy as np
import pytest
import xarray as xr

import oceanval
from oceanval import processes, quiet_nc
from oceanval.quiet_nc import nc

on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="only macOS starts processes another way")

# the modules whose processes are started by the window's own
WINDOW = ("app", "cdo_check", "compat_check", "model_check", "output_years", "recipe_checks", "viewer_times")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(oceanval.__file__)))


def python(code, *args, **kwargs):
    return processes.Popen(
        [sys.executable, "-c", code, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kwargs
    )


def in_a_process_of_its_own(code, *args):
    """What code prints, a line each, and what it says went wrong."""
    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code), *args], capture_output=True, text=True, timeout=120,
        env=dict(os.environ, PYTHONPATH=ROOT),
    )
    return done.stdout.splitlines(), done.stderr


def gone(pid, seconds=10):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


class TestNoFork:
    @on_a_mac
    def test_a_check_ends_when_what_is_run_after_a_fork_never_does(self, tmp_path, fake_cdo):
        # PROJ's wait for a lock no thread holds (see oceanval.processes), made certain: a forked copy waits for ever
        paths = [str(tmp_path / name) for name in ("a.nc", "b.nc", "c.nc")]
        for path in paths:
            open(path, "w").close()
        lines, err = in_a_process_of_its_own(
            """
            import ctypes, os, subprocess, sys, threading
            import psutil
            from oceanval import cdo_check

            libc = ctypes.CDLL(None)
            assert libc.pthread_atfork(None, None, libc.pause) == 0
            check = cdo_check.Check(sys.argv[1:]).start()
            ended = check.wait(20)
            print("check", ended, sorted(result["status"] for result in check.results.values()), flush=True)
            # and a process started by fork does wait
            forked = threading.Thread(target=subprocess.Popen, args=(["true"],), daemon=True)
            forked.start()
            forked.join(2)
            print("fork", forked.is_alive(), flush=True)
            for child in psutil.Process().children():
                child.kill()
            os._exit(0)
            """,
            *paths,
        )
        assert lines[-2:] == ["check True ['ok', 'ok', 'ok']", "fork True"], err

    @on_a_mac
    def test_the_viewer_reads_times_when_what_is_run_after_a_fork_never_does(self, tmp_path):
        path = str(tmp_path / "a.nc")
        times = xr.Dataset({"x": ("time", [1.0, 2.0])}, {"time": ("time", [0, 1], {"units": "days since 2000-01-01"})})
        times.to_netcdf(path)
        lines, err = in_a_process_of_its_own(
            """
            import ctypes, os, sys, threading
            from oceanval import viewer_times

            libc = ctypes.CDLL(None)
            assert libc.pthread_atfork(None, None, libc.pause) == 0
            found = {}
            reading = threading.Thread(
                target=lambda: viewer_times.Reading(workers=1).run(sys.argv[1:], found.__setitem__), daemon=True
            )
            reading.start()
            reading.join(30)
            print(reading.is_alive(), [len(each["times"]) for each in found.values()], flush=True)
            os._exit(0)
            """,
            path,
        )
        assert lines[-1:] == ["False [2]"], err

    @pytest.mark.skipif(sys.platform == "darwin", reason="macOS has its own")
    def test_anywhere_else_it_is_that_of_subprocess(self):
        assert processes.Popen is subprocess.Popen

    @pytest.mark.parametrize("module", WINDOW)
    def test_the_window_starts_nothing_with_subprocess(self, module):
        with open(os.path.join(os.path.dirname(oceanval.__file__), f"{module}.py"), encoding="utf-8") as source:
            assert not re.search(r"(?<!\w)subprocess\.Popen\(", source.read())


@pytest.fixture
def simulation(tmp_path):
    path = str(tmp_path / "simulation.nc")
    xr.Dataset(
        {"a": (("time", "lat", "lon"), np.arange(24.0).reshape(2, 3, 4), {"units": "1"})},
        {
            "time": ("time", [0, 1], {"units": "days since 2000-01-01"}),
            "lat": ("lat", [0.0, 1, 2], {"units": "degrees_north"}),
            "lon": ("lon", [0.0, 1, 2, 3], {"units": "degrees_east"}),
        },
    ).to_netcdf(path)
    return path


class TestNctoolkit:
    """nctoolkit's own calls of CDO, which oceanval.quiet_nc has start without fork."""

    @on_a_mac
    def test_it_ends_when_what_is_run_after_a_fork_never_does(self, simulation):
        lines, err = in_a_process_of_its_own(
            """
            import ctypes, os, sys, threading
            import psutil
            from oceanval.quiet_nc import nc

            def use():
                ds = nc.open_data(sys.argv[1])
                print("variables", ds.variables, flush=True)
                ds.cdo_command("addc,1")
                ds.run()
                print("largest", float(ds.to_xarray()["a"].max()), flush=True)

            libc = ctypes.CDLL(None)
            assert libc.pthread_atfork(None, None, libc.pause) == 0
            thread = threading.Thread(target=use, daemon=True)
            thread.start()
            thread.join(30)
            print("ended", not thread.is_alive(), flush=True)
            for child in psutil.Process().children():
                child.kill()
            os._exit(0)
            """,
            simulation,
        )
        assert lines[-3:] == ["variables ['a']", "largest 24.0", "ended True"], err

    @on_a_mac
    def test_every_module_that_starts_a_process_has_it(self):
        folder = os.path.dirname(nc.__file__)
        starts, inside = [], []
        for name in sorted(os.listdir(folder)):
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as source:
                    text = source.read()
                # what would start one some other way (os.system does not fork on macOS)
                assert not re.search(r"^\s*from subprocess|os\.(popen|fork|spawn)\w*\(", text, re.M), name
                if re.search(r"^import subprocess", text, re.M):
                    starts.append(name[:-3])
                if re.search(r"^\s+import subprocess", text, re.M):
                    inside.append(name[:-3])
        assert "runners" in starts
        # (nctoolkit 1.4.2 imports it in a function of mp_adders)
        for name in inside:
            module = sys.modules[f"nctoolkit.{name}"]
            own = [each for each in vars(module).values() if isinstance(each, types.FunctionType)
                   and each.__module__ in (module.__name__, None) and "subprocess" in each.__code__.co_names]
            assert own, name
            for function in own:
                given = function.__builtins__["__import__"]("subprocess")
                assert given.Popen is processes.Popen, (name, function.__name__)
        for name in starts:
            given = sys.modules[f"nctoolkit.{name}"].subprocess
            assert given.Popen is processes.Popen and vars(given) is given.run.__globals__, name
        # and what everything else has is Python's
        assert subprocess.Popen is not processes.Popen and subprocess.run.__globals__ is vars(subprocess)

    def test_nothing_is_replaced_anywhere_else(self):
        # on a Mac, quiet_nc is told that it is not on one
        lines, err = in_a_process_of_its_own(
            """
            import importlib.util, subprocess, sys
            import nctoolkit

            sys.platform = "linux"
            spec = importlib.util.spec_from_file_location("quiet_nc", sys.argv[1])
            spec.loader.exec_module(importlib.util.module_from_spec(spec))
            held = [
                module.subprocess for name, module in sys.modules.items()
                if name.startswith("nctoolkit.") and hasattr(module, "subprocess")
            ]
            print(len(held) > 0, all(each is subprocess for each in held), "oceanval.processes" in sys.modules)
            """,
            os.path.join(ROOT, "oceanval", "quiet_nc.py"),
        )
        assert lines[-1:] == ["True True False"], err

    def test_what_cdo_says_went_wrong_is_raised(self, simulation):
        ds = nc.open_data(simulation)
        ds.cdo_command("nosuchoperator")
        with pytest.raises(ValueError, match="nosuchoperator"):
            ds.run()

    def test_stopping_a_run_kills_cdo_and_what_it_started(self, simulation, tmp_path, monkeypatch):
        folder = tmp_path / "slow_cdo"
        folder.mkdir()
        pids = folder / "pids"
        cdo = folder / "cdo"
        # slow once: nctoolkit runs a CDO that failed again, which fails here
        cdo.write_text(
            "#!/bin/sh\n"
            f'[ -e "{pids}" ] && exit 1\n'
            'case "$*" in\n'
            f'*addc*) sleep 60 & echo $$ $! > "{pids}.part"; mv "{pids}.part" "{pids}"; wait;;\n'
            f'*) exec "{shutil.which("cdo")}" "$@";;\n'
            "esac\n"
        )
        cdo.chmod(0o755)
        ds = nc.open_data(simulation)
        ds.cdo_command("addc,1")
        monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
        raised = []

        def run():
            try:
                ds.run()
            except ValueError as error:
                raised.append(error)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        deadline = time.time() + 30
        while not pids.exists() and time.time() < deadline:
            time.sleep(0.05)
        started = [int(pid) for pid in pids.read_text().split()]
        nc.kill_active_cdo()
        thread.join(20)
        assert not thread.is_alive() and len(raised) == 1
        assert len(started) == 2 and all(gone(pid) for pid in started)


class TestAsSubprocess:
    """subprocess, but for its Popen."""

    def test_what_its_functions_start_is_started_with_this_popen(self, monkeypatch):
        used = []

        class Popen(processes.Popen):
            def __init__(self, *args, **kwargs):
                used.append(args[0])
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(processes, "Popen", Popen)
        given = processes.as_subprocess()
        done = given.run("echo out; echo err >&2; exit 3", shell=True, stdout=given.PIPE, stderr=given.PIPE)
        assert (done.returncode, done.stdout, done.stderr) == (3, b"out\n", b"err\n")
        assert given.check_output(["echo", "a"], text=True) == "a\n" and given.getoutput("echo b") == "b"
        assert used == ["echo out; echo err >&2; exit 3", ["echo", "a"], "echo b"]

    def test_its_constants_and_exceptions_are_those_of_subprocess(self):
        given = processes.as_subprocess()
        for name in ("PIPE", "STDOUT", "DEVNULL", "CompletedProcess", "CalledProcessError", "TimeoutExpired"):
            assert getattr(given, name) is getattr(subprocess, name)
        with pytest.raises(subprocess.CalledProcessError):
            given.run("exit 1", shell=True, check=True)
        with pytest.raises(subprocess.TimeoutExpired):
            given.run(["sleep", "30"], timeout=0.2)


class TestPopen:
    """What subprocess.Popen does with the same arguments."""

    @pytest.mark.parametrize(
        "args, options",
        [
            ("echo $0 'a b' | tr a-z A-Z; exit 3", {}),
            (b"echo bytes", {}),
            (["echo $0 $1", "first", "second"], {}),
            ("echo $0 $BASH", {"executable": "/bin/bash"}),
            ("no_such_program", {}),
        ],
    )
    def test_a_command_for_the_shell(self, args, options):
        ends = []
        for Popen in (processes.Popen, subprocess.Popen):
            process = Popen(args, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options)
            ends.append((process.communicate(), process.returncode, process.args))
        assert ends[0] == ends[1] and ends[0][0][0]

    def test_a_path_is_not_a_command_for_the_shell(self, tmp_path):
        with pytest.raises(TypeError, match="shell"):
            processes.Popen(tmp_path, shell=True)

    def test_killing_the_shells_group_kills_what_it_started(self):
        process = processes.Popen(
            "sleep 60 & echo $!; wait", shell=True, stdout=subprocess.PIPE, text=True, start_new_session=True
        )
        started = int(process.stdout.readline())
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        assert process.returncode == -signal.SIGKILL and gone(started)

    def test_it_has_a_session_of_its_own_from_the_start(self):
        process = python("import time; time.sleep(30)", start_new_session=True)
        try:
            assert os.getpgid(process.pid) == os.getsid(process.pid) == process.pid
        finally:
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        assert process.returncode == -signal.SIGKILL

    def test_it_is_in_this_ones_session_if_not_asked(self):
        process = python("import os; print(os.getsid(0))")
        assert process.communicate()[0].strip() == str(os.getsid(0))

    def test_killing_its_group_kills_what_it_started(self):
        code = "import subprocess, time; print(subprocess.Popen(['sleep', '60']).pid, flush=True); time.sleep(60)"
        process = python(code, start_new_session=True)
        started = int(process.stdout.readline())
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        assert gone(started)

    def test_its_directory_variables_arguments_and_pipes(self, tmp_path):
        code = "import os, sys; print(os.getcwd(), os.environ['OV_TEST'], sys.argv[1:], sys.stdin.read())"
        process = python(
            code, "é", "a b", cwd=tmp_path, env=dict(os.environ, OV_TEST="ü 1"), stdin=subprocess.PIPE, encoding="utf-8"
        )
        out, err = process.communicate("asked")
        assert out.strip() == f"{os.path.realpath(tmp_path)} ü 1 ['é', 'a b'] asked", err

    def test_stderr_can_go_with_stdout(self):
        process = processes.Popen(
            ["/bin/sh", "-c", "echo out; echo err >&2"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True,
        )
        assert process.communicate() == ("out\nerr\n", None)

    def test_a_file_open_here_is_not_open_there(self, tmp_path):
        # as the netCDF library's are, which are not closed when a program is run
        fd = os.open(tmp_path / "open.txt", os.O_CREAT | os.O_RDONLY)
        try:
            os.set_inheritable(fd, True)
            code = "import os, sys\ntry: os.fstat(int(sys.argv[1]))\nexcept OSError: print('closed')"
            assert python(code, str(fd)).communicate()[0].strip() == "closed"
        finally:
            os.close(fd)

    def test_the_signals_python_ignores_are_not_ignored_there(self):
        process = processes.Popen(["/bin/sh", "-c", "kill -PIPE $$; echo ignored"], stdout=subprocess.PIPE)
        assert process.communicate()[0] == b"" and process.returncode == -signal.SIGPIPE

    def test_a_program_is_looked_for_on_the_path(self, tmp_path):
        program = tmp_path / "ov_program"
        program.write_text("#!/bin/sh\necho found\n")
        program.chmod(0o755)
        env = dict(os.environ, PATH=os.pathsep.join(["/no/such/folder", str(tmp_path), os.environ["PATH"]]))
        process = processes.Popen(["ov_program"], env=env, stdout=subprocess.PIPE)
        assert process.communicate()[0] == b"found\n"
        with pytest.raises(FileNotFoundError, match="ov_program"):
            processes.Popen(["ov_program"], stdout=subprocess.PIPE)

    def test_a_program_or_directory_that_cannot_be_used(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="/no/such/folder"):
            python("pass", cwd="/no/such/folder")
        (tmp_path / "text").write_text("x")
        with pytest.raises(PermissionError, match="text"):
            processes.Popen([str(tmp_path / "text")])


def test_a_function_that_imports_subprocess_itself_is_given_the_other():
    """As nctoolkit 1.4.2's mp_adders.probe does, with a function in it that runs the command."""
    module = types.ModuleType("nctoolkit.made_up")
    exec(  # noqa: S102
        "def probe(data, *, variables=None):\n"
        "    'What it does.'\n"
        "    import os.path, subprocess\n"
        "    def run():\n"
        "        return subprocess\n"
        "    return run(), os.path.basename(data), variables\n"
        "def other(data):\n"
        "    return probe(data, variables=1)\n",
        vars(module),
    )
    before, other = module.probe, module.other
    given = processes.as_subprocess()
    quiet_nc._give_functions(module, given)
    assert module.other is other and module.probe is not before and module.probe.__doc__ == "What it does."
    assert module.other("a/b.nc") == (given, "b.nc", 1)
    assert module.probe("a/b.nc") == (given, "b.nc", None)
    # nothing else has changed
    import subprocess as real
    assert real is not given and before("a/b.nc")[0] is real

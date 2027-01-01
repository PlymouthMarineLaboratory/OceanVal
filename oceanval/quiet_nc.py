"""Import nctoolkit without its warnings or printed output.

Every module imports it as ``from oceanval.quiet_nc import nc``. An error in the
import is never hidden: whatever was printed is replayed and the error raised.

On macOS nctoolkit is also given another subprocess, so that CDO is started
without fork(), which can hang (see oceanval.processes).
"""

import builtins
import contextlib
import io
import subprocess
import sys
import types
import warnings

_out = io.StringIO()
_err = io.StringIO()

try:
    with warnings.catch_warnings(), contextlib.redirect_stdout(_out), contextlib.redirect_stderr(_err):
        warnings.simplefilter("ignore")
        import nctoolkit as nc
except BaseException:
    sys.stdout.write(_out.getvalue())
    sys.stderr.write(_err.getvalue())
    raise


def _start_cdo_without_fork():
    """Give nctoolkit's modules processes.as_subprocess() for their subprocess.
    What nctoolkit starts as it is imported has been started by then: that is
    before any thread of the window's."""
    from oceanval import processes

    without_fork = processes.as_subprocess()
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] != "nctoolkit":
            continue
        if getattr(module, "subprocess", None) is subprocess:
            module.subprocess = without_fork
        else:
            _give_functions(module, without_fork)


def _give_functions(module, without_fork):
    """Give without_fork to the functions of module that import subprocess themselves, as those of the module have it
    (nctoolkit 1.4.2's mp_adders.probe, which match_points calls): each is made again, with an import of its own."""
    importing = [
        function for function in vars(module).values()
        if isinstance(function, types.FunctionType) and function.__globals__ is vars(module)
        and "subprocess" in function.__code__.co_names
    ]
    if not importing:
        return

    def imported(name, *rest):
        return without_fork if name == "subprocess" else builtins.__import__(name, *rest)

    # (the functions there are already keep the builtins they were made with)
    vars(module)["__builtins__"] = {**vars(builtins), "__import__": imported}
    for function in importing:
        again = types.FunctionType(
            function.__code__, vars(module), function.__name__, function.__defaults__, function.__closure__
        )
        again.__kwdefaults__, again.__doc__ = function.__kwdefaults__, function.__doc__
        setattr(module, function.__name__, again)


if sys.platform == "darwin":
    _start_cdo_without_fork()

"""Import nctoolkit without its warnings or printed output.

Every module imports it as ``from oceanval.quiet_nc import nc``. An error in the
import is never hidden: whatever was printed is replayed and the error raised.

On macOS nctoolkit is also given another subprocess, so that CDO is started
without fork(), which can hang (see oceanval.processes).
"""

import contextlib
import io
import subprocess
import sys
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
    modules = [
        module for name, module in list(sys.modules.items())
        if name.partition(".")[0] == "nctoolkit" and getattr(module, "subprocess", None) is subprocess
    ]
    if modules:
        from oceanval import processes

        without_fork = processes.as_subprocess()
        for module in modules:
            module.subprocess = without_fork


if sys.platform == "darwin":
    _start_cdo_without_fork()

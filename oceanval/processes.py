"""Start a process on macOS without fork().

subprocess forks this process and starts the program from the copy. On macOS
the copy first runs what libraries have asked to be run after a fork
(pthread_atfork), and PROJ asks for its database to be closed: if another
thread was using SQLite at that moment, the copy waits for ever for a lock held
by a thread it does not have. It never gets to the program, and Popen never
returns, whatever timeout its caller has.

posix_spawn makes the new process without a copy, so none of that is run.
subprocess uses it only for a process with no directory or session of its own
that is left this process's open files, so it is called here, with macOS's own
flags for those three.

What the window's process starts is started with this Popen, which takes what
subprocess.Popen takes (what is not handled here, as pass_fds or preexec_fn, is
left to subprocess, which forks). Anywhere but on macOS it is subprocess.Popen:
on Linux Python uses vfork, which runs nothing in the copy.

nctoolkit starts CDO with subprocess, so oceanval.quiet_nc gives it as_subprocess().
"""

import os
import signal
import subprocess
import sys
import types

Popen = subprocess.Popen

if sys.platform == "darwin":
    import ctypes
    import errno

    _libc = ctypes.CDLL(None)

    # of sys/spawn.h
    _SETSIGDEF = 0x0004
    _SETSID = 0x0400
    # only the files the new process is given are open in it
    _CLOEXEC_DEFAULT = 0x4000

    def _checked(code):
        if code != 0:
            raise OSError(code, os.strerror(code))

    def _is_open(fd):
        try:
            os.fstat(fd)
        except OSError:
            return False
        return True

    def _strings(values):
        return (ctypes.c_char_p * (len(values) + 1))(*values, None)

    def _spawn(paths, args, environment, cwd, standard, session, restore_signals):
        """The pid of the first of paths that can be run. standard is its
        stdin, stdout and stderr (-1 for this process's own)."""
        actions, attributes, pid = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_int()
        _checked(_libc.posix_spawn_file_actions_init(ctypes.byref(actions)))
        _checked(_libc.posix_spawnattr_init(ctypes.byref(attributes)))
        try:
            if cwd is not None:
                _checked(_libc.posix_spawn_file_actions_addchdir_np(ctypes.byref(actions), os.fsencode(cwd)))
            for number, fd in enumerate(standard):
                if fd != -1:
                    _checked(_libc.posix_spawn_file_actions_adddup2(ctypes.byref(actions), fd, number))
                elif _is_open(number):
                    _checked(_libc.posix_spawn_file_actions_addinherit_np(ctypes.byref(actions), number))
            flags = _CLOEXEC_DEFAULT
            if session:
                flags |= _SETSID
            if restore_signals:
                # those Python ignores, as subprocess does
                flags |= _SETSIGDEF
                ignored = ctypes.c_uint32(sum(1 << (number - 1) for number in (signal.SIGPIPE, signal.SIGXFSZ)))
                _checked(_libc.posix_spawnattr_setsigdefault(ctypes.byref(attributes), ctypes.byref(ignored)))
            _checked(_libc.posix_spawnattr_setflags(ctypes.byref(attributes), ctypes.c_short(flags)))
            arguments, variables = _strings(args), _strings(environment)
            failed = None
            for path in paths:
                code = _libc.posix_spawn(
                    ctypes.byref(pid), path, ctypes.byref(actions), ctypes.byref(attributes), arguments, variables
                )
                if code == 0:
                    return pid.value
                # as a shell does, say why one that is there could not be run
                if failed is None and code not in (errno.ENOENT, errno.ENOTDIR):
                    failed = code
            failed = failed or errno.ENOENT
            missing = cwd if cwd is not None and not os.path.isdir(cwd) else os.fsdecode(args[0])
            raise OSError(failed, os.strerror(failed), missing)
        finally:
            _libc.posix_spawn_file_actions_destroy(ctypes.byref(actions))
            _libc.posix_spawnattr_destroy(ctypes.byref(attributes))

    class Popen(subprocess.Popen):
        # called by subprocess.Popen once it has made the pipes (its arguments
        # are the same in Python 3.10 to 3.14, but process_group is from 3.11)
        def _execute_child(
            self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env, startupinfo, creationflags, shell,
            p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, restore_signals, gid, gids, uid, umask,
            start_new_session, *process_group,
        ):
            standard = (p2cread, c2pwrite, errwrite)
            if (
                preexec_fn is not None or not close_fds or pass_fds or umask >= 0
                # an error, which subprocess raises
                or (shell and isinstance(args, os.PathLike))
                or any(who is not None for who in (gid, gids, uid))
                or any(group != -1 for group in process_group)
                # this process has no stdin, stdout or stderr, so a pipe has its number
                or any(0 <= fd <= 2 for fd in standard)
            ):
                return super()._execute_child(
                    args, executable, preexec_fn, close_fds, pass_fds, cwd, env, startupinfo, creationflags, shell,
                    p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, restore_signals, gid, gids, uid, umask,
                    start_new_session, *process_group,
                )
            args = [args] if isinstance(args, (str, bytes, os.PathLike)) else list(args)
            if shell:
                args = [executable or "/bin/sh", "-c", *args]
            executable = args[0] if executable is None else executable
            sys.audit("subprocess.Popen", executable, args, cwd, env)
            name = os.fsencode(executable)
            if os.path.dirname(name):
                paths = [name]
            else:
                paths = [os.path.join(os.fsencode(folder), name) for folder in os.get_exec_path(env)]
            environment = [
                os.fsencode(key) + b"=" + os.fsencode(value)
                for key, value in (os.environ if env is None else env).items()
            ]
            self.pid = _spawn(
                paths, [os.fsencode(arg) for arg in args], environment, cwd, standard, start_new_session, restore_signals
            )
            self._child_created = True
            self._close_pipe_fds(p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite)


def as_subprocess():
    """A copy of subprocess whose Popen is the one here, and whose functions
    (run, check_output and so on) use it. Its constants and exceptions are
    subprocess's own, and subprocess itself is left as it is."""
    copy = types.ModuleType("subprocess")
    names = vars(copy)
    names.update(vars(subprocess), Popen=Popen)
    for name, value in vars(subprocess).items():
        # a function looks Popen up where it was defined, so it is made again here
        if isinstance(value, types.FunctionType) and value.__globals__ is vars(subprocess):
            names[name] = types.FunctionType(value.__code__, names, name, value.__defaults__, value.__closure__)
            names[name].__kwdefaults__ = value.__kwdefaults__
    return copy

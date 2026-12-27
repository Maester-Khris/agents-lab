"""Runs inside the sandbox: `python3 -I -c SOURCE NONCE UID FILTER_HEX COMMAND`. Standard library only.

stdout gets "NONCE start", the command's own output, then "\\nNONCE end CODE". COMMAND runs with `sh -c`, as user UID if
the sandbox started us as root, under per-process limits and the keyring filter. What it leaves running is ended. If the
command cannot be set up, stderr gets "NONCE refused <why>" and there is no end line. Exit code 0 either way.
"""
import ctypes
import os
import resource
import signal
import sys
import time

LIMITS = ((resource.RLIMIT_AS, 2 << 30), (resource.RLIMIT_NPROC, 256), (resource.RLIMIT_FSIZE, 256 << 20))
SECCOMP_CALL = {"x86_64": 317, "aarch64": 277}
SET_CHILD_SUBREAPER, SET_NO_NEW_PRIVS, SET_MODE_FILTER = 36, 38, 1
ENV = {"HOME": "/tmp", "PATH": "/usr/local/bin:/usr/bin:/bin"}


class Program(ctypes.Structure):  # struct sock_fprog
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_char_p)]


def write(descriptor, text):
    data = text.encode("utf-8", "replace")
    while data:
        data = data[os.write(descriptor, data):]


def check(result, what):
    if result != 0:
        raise OSError(ctypes.get_errno(), what)


def step(name, action, *args):
    try:
        action(*args)
    except OSError as err:
        raise OSError(err.errno, f"{name}: {err.strerror}") from None


def run_command(libc, uid, filter_hex, command):
    """In the child: give up what the command must not have, then become the command."""
    os.setsid()
    os.umask(0)  # or the harness, another user, could not touch what the command makes
    if os.getuid() == 0 and uid != 0:
        try:
            os.setgroups([])
        except PermissionError:  # a user namespace may forbid it
            pass
        step("setgid", os.setgid, uid)
        step("setuid", os.setuid, uid)
    for kind, limit in LIMITS:
        hard = resource.getrlimit(kind)[1]
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        resource.setrlimit(kind, (limit, limit))
    for number in (signal.SIGPIPE, signal.SIGXFSZ):  # Python ignores both, and an ignored signal survives execve
        signal.signal(number, signal.SIG_DFL)
    zero = ctypes.c_ulong(0)
    check(libc.prctl(SET_NO_NEW_PRIVS, ctypes.c_ulong(1), zero, zero, zero), "no_new_privs")
    code = bytes.fromhex(filter_hex)
    program = Program(len(code) // 8, code)
    check(libc.syscall(ctypes.c_long(SECCOMP_CALL[os.uname().machine]), ctypes.c_ulong(SET_MODE_FILTER), zero,
                       ctypes.byref(program)), "seccomp")
    os.execve("/bin/sh", ["sh", "-c", command], ENV)


def left_over(uid, child):
    """Processes the command left behind: our descendants and its session; as root, everything of its user."""
    table = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as file:
                state, parent, _, session = file.read().rsplit(b")", 1)[1].split()[:4]
            with open(f"/proc/{name}/status", "rb") as file:
                owner = next(int(line.split()[1]) for line in file if line.startswith(b"Uid:"))
        except (OSError, ValueError, StopIteration):
            continue
        if state != b"Z":
            table[int(name)] = (int(parent), int(session), owner)

    me, by_user = os.getpid(), os.getuid() == 0 and uid != 0
    spared, above = {1, me}, os.getppid()  # never what we came from: ending it could end the sandbox
    while above in table and above not in spared:
        spared.add(above)
        above = table[above][0]
    found = []
    for pid, (parent, session, owner) in table.items():
        seen = set()
        while parent in table and parent != me and parent not in seen:
            seen.add(parent)
            parent = table[parent][0]
        if pid not in spared and (parent == me or session == child or by_user and owner == uid):
            found.append(pid)
    return found


def end_left_over(uid, child):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        found = left_over(uid, child)
        if not found:
            return
        for number in (signal.SIGSTOP, signal.SIGKILL):  # stopped first, so that a fork loop cannot outrun us
            for pid in found:
                try:
                    os.kill(pid, number)
                except (ProcessLookupError, PermissionError):
                    pass
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            pass
        time.sleep(0.01)


def main():
    nonce = sys.argv[1]
    write(1, f"{nonce} start\n")
    try:
        uid, filter_hex, command = int(sys.argv[2]), sys.argv[3], sys.argv[4]
        libc = ctypes.CDLL(None, use_errno=True)
        # So that a process that left its session is still found under us. Not every kernel has this: then it is missed.
        libc.prctl(SET_CHILD_SUBREAPER, ctypes.c_ulong(1), ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0))
        refused, report = os.pipe()  # not inherited past execve
        child = os.fork()
    except BaseException as err:
        write(2, f"{nonce} refused {type(err).__name__}: {err}\n")
        return
    if child == 0:
        try:
            run_command(libc, uid, filter_hex, command)
        except BaseException as err:
            write(2, f"{nonce} refused {type(err).__name__}: {err}\n")
            os.write(report, b"x")
        os._exit(70)
    os.close(report)
    status = os.waitpid(child, 0)[1]
    end_left_over(uid, child)
    if os.read(refused, 1):
        return
    code = os.waitstatus_to_exitcode(status)
    write(1, f"\n{nonce} end {code if code >= 0 else 128 - code}\n")


if __name__ == "__main__":
    main()

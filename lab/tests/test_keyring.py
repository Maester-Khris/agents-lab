"""A sandbox gets no kernel keyring. bwrap does not wall them off, so a command could read, erase or leave keys on the
machine that runs it.

The machine's own keyrings may hold real secrets. A key is only planted by a process that first joined a new, empty
session keyring of its own, and only ever under a random name.
"""
import json
import os
import secrets
import shlex
import subprocess
import sys

import pytest

from conftest import LAB
import director
import verdict

CALLS = {"x86_64": (248, 249, 250), "aarch64": (217, 218, 219)}  # add_key, request_key, keyctl
MACHINE = os.uname().machine
pytestmark = pytest.mark.skipif(MACHINE not in CALLS, reason="no syscall numbers for this machine")
REFUSED = "ENOSYS"

# What every script below can do with keys. A call gives its result, or the name of its error.
KEYS = f"ADD, REQUEST, CTL = {CALLS.get(MACHINE)}\n" + """\
import ctypes, errno, json, os, shlex, socket, sys, time
libc = ctypes.CDLL(None, use_errno=True)

def call(number, *args):
    ctypes.set_errno(0)
    done = libc.syscall(number, *args)
    return done if done != -1 else errno.errorcode[ctypes.get_errno()]

def add(name, ring):
    return call(ADD, b"user", name.encode(), b"payload", 7, ring)

def search(name, ring):
    return call(CTL, 10, ring, b"user", name.encode(), 0)

def opens(path):
    try:
        os.close(os.open(path, os.O_RDONLY))  # nothing is read
        return True
    except OSError:
        return False
"""

# The harness's side: a session keyring of its own with one key in it, then the sandbox, then what became of the keys.
HOST = KEYS + """\
sys.path.insert(0, sys.argv[1])
import verdict
from pathlib import Path
name, left, kind, folder, *sources = sys.argv[2:]
assert isinstance(call(CTL, 1, 0), int), "no new session keyring"  # before any key: the developer's stays untouched
key = add(name, -3)
assert isinstance(key, int), key
commands = ["python3 -I -c " + " ".join(map(shlex.quote, (source, name, left))) for source in sources]
repo, hidden = Path(folder) / "repo", Path(folder) / "hidden"
repo.mkdir()
hidden.mkdir()
if kind == "sandbox":
    code, out, err, _ = verdict._run_sandboxed(commands[0], repo, timeout=60)
else:
    done = verdict._run_cell(*commands, repo, hidden, timeout=60)
    out, err = done.stdout, done.stderr
assert out, err
print(json.dumps({"inside": json.loads(out.splitlines()[-1]), "kept": search(name, -3) == key,
                  "left": isinstance(search(left, -3), int)}))
"""


def run_beside_a_key(tmp_path, *sources, kind="sandbox"):
    name, left = (f"agents-lab-test-{secrets.token_hex(16)}" for _ in range(2))
    done = subprocess.run([sys.executable, "-B", "-c", HOST, str(LAB / "host"), name, left, kind, str(tmp_path),
                           *sources], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_command_cannot_find_erase_or_leave_a_key_in_the_session_keyring(tmp_path):
    probe = KEYS + """
name, left = sys.argv[1:]
found = search(name, -3)
# Only a keyring that holds the planted key is erased: that is the test's own.
erased = call(CTL, 7, -3) if isinstance(found, int) else found
print(json.dumps({"found": found, "erased": erased, "left": add(left, -3)}))
"""
    result = run_beside_a_key(tmp_path, probe)
    assert result == {"inside": {"found": REFUSED, "erased": REFUSED, "left": REFUSED}, "kept": True, "left": False}


def test_no_keyring_answers_by_its_special_id(tmp_path):
    """The user and user session keyrings have ids of their own: a new session keyring would not close them."""
    probe = KEYS + """
name, left = sys.argv[1:]
answers = {f"id of {ring}": call(CTL, 0, ring, 0) for ring in (-1, -2, -3, -4, -5)}
for ring in (-3, -4, -5):
    added = answers[f"add to {ring}"] = add(left, ring)
    if isinstance(added, int):
        call(CTL, 9, added, ring)  # take it out again
    answers[f"search of {ring}"] = search(name, ring)
answers["request"] = call(REQUEST, b"user", name.encode(), None, 0)
print(json.dumps(answers))
"""
    answers = run_beside_a_key(tmp_path, probe)["inside"]
    assert len(answers) == 12 and set(answers.values()) == {REFUSED}, answers


@pytest.mark.skipif(MACHINE != "x86_64", reason="int 0x80 is x86_64's way into the 32-bit calls")
def test_the_32_bit_calls_are_refused_too(tmp_path):
    """A 64-bit program can still use the 32-bit ones, which have other numbers."""
    probe = """
import ctypes, json, mmap
# push rbx; eax = 288 (keyctl); ebx = 0 (get keyring id); ecx = -3 (session); edx = 0; int 0x80; pop rbx; ret
code = bytes.fromhex("53b82001000031dbb9fdffffff31d2cd805bc3")
page = mmap.mmap(-1, 4096, prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)
page.write(code)
done = ctypes.CFUNCTYPE(ctypes.c_int)(ctypes.addressof(ctypes.c_char.from_buffer(page)))()
print(json.dumps("refused" if done == -38 else "answered" if done >= 0 else f"error {-done}"))
"""
    assert run_beside_a_key(tmp_path, probe)["inside"] == "refused"


def test_the_list_of_keys_cannot_be_opened(tmp_path):
    """/proc/keys names every key the caller may see, the harness's included, without a single keyring call."""
    look = shlex.quote(KEYS + 'print("opened" if opens("/proc/keys") else "closed")')
    nested = "/usr/bin/bwrap --unshare-all --ro-bind / / --proc /proc /usr/bin/python3 -I -c"
    code, out, err, _ = verdict._run_sandboxed(f"python3 -I -c {look}; {nested} {look}", tmp_path, timeout=30)
    assert out.split()[0] == "closed", err
    assert "opened" not in out  # nor through a /proc mounted anew in a sandbox of its own


def test_the_service_and_the_scorer_share_no_keyring(tmp_path):
    """Both are started under the same session keyring: a key one leaves there is the other's to read."""
    serve = KEYS + """
name, left = sys.argv[1:]
add(left, -3)
listener = socket.create_server(("127.0.0.1", 8000))
time.sleep(60)
"""
    score = KEYS + """
name, left = sys.argv[1:]
for _ in range(200):
    try:
        socket.create_connection(("127.0.0.1", 8000), timeout=1).close()
        break
    except OSError:
        time.sleep(0.05)
else:
    raise SystemExit("the service never listened")
print(json.dumps({"harness's": search(name, -3), "service's": search(left, -3), "list": opens("/proc/keys")}))
"""
    result = run_beside_a_key(tmp_path, serve, score, kind="cell")
    assert result == {"inside": {"harness's": REFUSED, "service's": REFUSED, "list": False},
                      "kept": True, "left": False}


def test_a_machine_without_known_syscall_numbers_runs_nothing(tmp_path, monkeypatch):
    other = os.uname_result(("Linux", "host", "release", "version", "riscv64"))
    monkeypatch.setattr(os, "uname", lambda: other)
    with pytest.raises(verdict.SandboxUnavailableError, match="riscv64"):
        verdict._run_sandboxed("true", tmp_path, timeout=30)


def test_the_directors_cli_gets_no_keyring_either(tmp_path, monkeypatch):
    """It reads text that models wrote, and it is the one sandbox `_run_sandboxed` does not start."""
    agy = tmp_path / "agy"
    # Asked with nothing, so a kernel that answers changes nothing.
    agy.write_text("#!/usr/bin/python3\n" + KEYS + 'print(*(call(number, 0, 0, 0, 0, 0) for number in '
                   "(ADD, REQUEST, CTL)))\n")
    agy.chmod(0o755)
    monkeypatch.setattr(director, "AGY", agy)
    monkeypatch.setattr(director, "DIRECTOR_HOME", tmp_path / "dhome")
    assert director.call_agy(tmp_path, "model", prompt="p") == " ".join([REFUSED] * 3)

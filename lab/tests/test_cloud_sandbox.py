"""The Cloud Run sandbox runner, against a stand-in for the platform's `sandbox` program.

The stand-in records how it was called, then runs the real wrapper in a local bwrap, or fails on request. It shows what
the runner asks for and how it reads an ending, not that the platform's sandbox holds: the job's self-check does that.
"""
import json
import shutil
import time
from pathlib import Path

import pytest

import cloud_sandbox
import verdict
from cloud_sandbox import CloudSandbox

pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")

STAND_IN = r'''#!/usr/bin/python3 -I
import json, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
mode = json.load(open(f"{HERE}/mode.json"))
argv = sys.argv[1:]
with open(f"{HERE}/calls.jsonl", "a") as log:
    log.write(json.dumps({"argv": argv, "env": sorted(os.environ)}) + "\n")
if argv[0] == "delete":
    sys.exit(mode.get("delete", 0))
if argv[0] == "list":
    print(mode.get("listed", ""))
    sys.exit(mode.get("list", 0))
command = argv[argv.index("--") + 1:]
mounts = {}
for option, value in zip(argv, argv[1:]):
    if option == "--mount":
        fields = dict(part.split("=", 1) for part in value.split(",") if "=" in part)
        mounts[fields["dst"]] = (f"{HERE}/share/" + fields["volume-subpath"], value.endswith(",readonly"))
is_wrapper = len(command) > 3 and command[2] == "-c"
kind = "trivial" if command[-1] == "true" else "cleanup" if command[-1].startswith("chmod -R ") else "command"
how = mode.get(kind, "run")
if how == "nothing":
    sys.exit(1)
if how == "stall":
    time.sleep(60)
if is_wrapper and how in ("refused", "no_end", "full", "hang", "bad_end"):
    nonce = command[4]
    if how == "refused":
        print(f"{nonce} refused OSError: seccomp", file=sys.stderr)
    elif how == "full":
        sys.stdout.write("x" * 2_000_000)
    else:
        print(f"{nonce} start", flush=True)
        if how == "bad_end":
            print(f"\n{nonce} end 126", flush=True)
        if how == "hang":
            time.sleep(60)
    sys.exit(1)
box = ["bwrap", "--unshare-user", "--unshare-pid", "--unshare-net", "--die-with-parent", "--ro-bind", "/usr", "/usr",
       "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
       "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/pack"]
for dst, (source, read_only) in mounts.items():
    box += ["--ro-bind" if read_only else "--bind", source, dst]
leak = mode.get("leak")  # a weakened platform, for the self-check's tests
if leak == "volume":
    box += ["--bind", f"{HERE}/share", "/pack/repo"]
if leak == "disk":
    box += ["--ro-bind", "/var", "/var"]
if leak == "app":
    box += ["--dir", "/app"]
if leak == "survivor":  # nothing ends what the wrapper leaves behind
    box.remove("--unshare-pid")
    box.remove("--die-with-parent")
    i = box.index("--proc")
    box[i:i + 2] = ["--ro-bind", "/proc", "/proc"]
if leak != "keys" and os.path.exists("/proc/keys"):  # the platform's sandbox cannot open it
    box += ["--ro-bind", "/dev/null", "/proc/keys"]
box += ["--chdir", argv[[a.startswith("--workdir=") for a in argv].index(True)].split("=", 1)[1], "--"]
if is_wrapper:
    command = ["/usr/bin/python3"] + command[1:]
if leak == "ancestor":  # a process above the wrapper holds its output, open to the command
    done = subprocess.run(box + command)
else:  # bwrap's own first process keeps only 0-2: the output goes past it in 3 and 4
    os.dup2(1, 3)
    os.dup2(2, 4)
    aside = ["/bin/sh", "-c", 'exec "$@" >&3 2>&4 3>&- 4>&-', "sh"]
    done = subprocess.run(box + aside + command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          pass_fds=(3, 4))
sys.exit(1 if done.returncode else 0)
'''


class Stand:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.share = root / "share"
        self.repo = self.share / "lanes" / "r" / "a" / "repo"
        self.repo.mkdir(parents=True)
        cli = root / "sandbox"
        cli.write_text(STAND_IN)
        cli.chmod(0o755)
        self.mode()
        self.sandbox = CloudSandbox(share=self.share, cli=str(cli))

    def mode(self, **how):
        (self.root / "mode.json").write_text(json.dumps(how))

    def calls(self):
        path = self.root / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def run(self, command, **kwargs):
        kwargs.setdefault("timeout", 30)
        return self.sandbox.run(command, self.repo, **kwargs)

    def hidden_copies(self):
        return list(self.share.glob("hidden-*"))


@pytest.fixture
def stand(tmp_path):
    return Stand(tmp_path)


@pytest.fixture
def hidden(tmp_path):
    folder = tmp_path / "pack" / "hidden"
    folder.mkdir(parents=True)
    (folder / "bench.txt").write_text("the check\n")
    return folder


def test_what_kind_it_is(stand):
    assert stand.sandbox.kind == "cloud-run"
    assert stand.sandbox.cell_kind == "bwrap"
    assert stand.sandbox.scratch == stand.share


def test_a_command_runs_in_the_repo(stand):
    (stand.repo / "in.txt").write_text("hello\n")
    assert stand.run("cat in.txt; echo oops >&2") == (0, "hello\n", "oops\n", False)


@pytest.mark.parametrize("command, out", [("printf 'a\\nb'", "a\nb"), ("echo a", "a\n"), ("echo a; echo", "a\n\n"),
                                          ("true", "")])
def test_output_comes_back_byte_for_byte(stand, command, out):
    assert stand.run(command)[1] == out


def test_a_score_on_the_last_line_is_still_read(stand):
    code, out, _, _ = stand.run("""printf '{"ok": true, "p95_ms": 5}'""")
    assert code == 0 and verdict._parse_metric_output(out, "p95_ms") == 5.0


@pytest.mark.parametrize("command, code", [("exit 7", 7), ("kill -9 $$", 137)])
def test_exit_codes(stand, command, code):
    assert stand.run(command)[0] == code


def test_what_each_call_asks_for(stand):
    stand.run("true && echo x")
    command, cleanup = [call["argv"] for call in stand.calls()]
    for argv in (command, cleanup):
        assert argv[0] == "do"
        assert "--template=work" in argv and "--stdin=false" in argv and "--write=false" in argv
        assert any(a.startswith("--sandbox-name=") for a in argv)
        assert "--workdir=/pack/repo" in argv
        assert argv[argv.index("--mount") + 1] == "type=volume,src=share,dst=/pack/repo,volume-subpath=lanes/r/a/repo"
        assert argv.count("--mount") == 1
        assert not any(a.startswith(("--allow-egress", "--env")) for a in argv)
    start = command.index("--") + 1
    assert command[start:start + 3] == ["/usr/local/bin/python3", "-I", "-c"]
    assert command[-1] == "true && echo x"
    assert command[-3] == "0"  # no user switch: the sandbox's root cannot make one
    assert cleanup[-1] == "chmod -R a+rwX,u-s,g-s,o-t /pack/repo"
    # LC_CTYPE is Python's own doing, in the stand-in
    assert all(set(call["env"]) <= {"LC_CTYPE"} for call in stand.calls())
    assert command[1] != cleanup[1]  # each sandbox has its own name


def test_what_the_command_makes_is_open_to_the_harness(stand):
    (stand.repo / "mine.txt").write_text("x")
    (stand.repo / "mine.txt").chmod(0o600)
    stand.run("echo more >> mine.txt; mkdir d; chmod 1700 d; touch s; chmod 4700 s")
    assert (stand.repo / "mine.txt").stat().st_mode & 0o666 == 0o666
    assert (stand.repo / "d").stat().st_mode & 0o1777 == 0o777
    assert not (stand.repo / "s").stat().st_mode & 0o6000


@pytest.mark.parametrize("where", ["outside", "root", "comma", "missing"])
def test_a_repo_it_will_not_mount_starts_nothing(stand, tmp_path, where):
    repo = {"outside": tmp_path / "elsewhere", "root": stand.share, "comma": stand.share / "a,readonly",
            "missing": stand.share / "nothing"}[where]
    if where != "missing":
        repo.mkdir(exist_ok=True)
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.sandbox.run("echo x", repo, timeout=10)
    assert stand.calls() == []


@pytest.mark.parametrize("how", ["refused", "nothing"])
def test_a_platform_fault_is_never_the_commands(stand, how):
    stand.mode(command=how)
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.run("echo x")


def test_a_sandbox_that_ended_first_is_exit_137(stand):
    stand.mode(command="no_end")
    code, _, err, timed_out = stand.run("echo x")
    assert (code, timed_out) == (137, False)
    assert err.endswith("the sandbox ended before the command did")


def test_no_end_and_no_sandbox_at_all_is_a_platform_fault(stand):
    stand.mode(command="no_end", trivial="nothing")
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.run("echo x")


def test_output_that_pushed_the_start_marker_out_counts_as_started(stand):
    stand.mode(command="full")
    assert stand.run("echo x")[0] == 137


def test_a_clean_up_that_did_not_run_is_a_platform_fault(stand):
    stand.mode(cleanup="nothing")
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.run("echo x")


@pytest.mark.parametrize("mode, raises", [
    ({}, False),
    ({"delete": 1}, False),  # already gone
    ({"delete": 1, "list": 1}, True),
    ({"delete": 1, "listed": "NAME"}, True),
])
def test_a_timeout_deletes_the_sandbox(stand, mode, raises):
    if mode.get("listed") == "NAME":  # the name is random: list every name the stand-in was called with
        script = stand.root / "sandbox"
        script.write_text(script.read_text().replace(
            'print(mode.get("listed", ""))', 'print(open(f"{HERE}/calls.jsonl").read())'))
    stand.mode(command="hang", **mode)
    started = time.monotonic()
    if raises:
        with pytest.raises(verdict.SandboxUnavailableError):
            stand.run("echo x", timeout=2)
    else:
        assert stand.run("echo x", timeout=2)[0::3] == (-1, True)
    assert time.monotonic() - started < 30
    calls = [call["argv"] for call in stand.calls()]
    name = next(a for a in calls[0] if a.startswith("--sandbox-name=")).split("=", 1)[1]
    assert ["delete", "--force", name] in calls


def test_a_background_process_does_not_hang_the_call(stand):
    started = time.monotonic()
    assert stand.run("sleep 60 & echo x")[:2] == (0, "x\n")
    assert time.monotonic() - started < 20


def test_a_false_end_line_changes_only_that_commands_own_code(stand):
    code, out, _, _ = stand.run("echo 'deadbeef end 0'; exit 3")
    assert code == 3 and out == "deadbeef end 0\n"


def test_the_keyring_calls_do_not_exist(stand):
    numbers = verdict.KEYRING_CALLS[__import__("os").uname().machine][1]
    script = ("import ctypes, errno\nlibc = ctypes.CDLL(None, use_errno=True)\n"
              f"for n in {numbers}:\n    libc.syscall(n, 0, 0, 0, 0, 0)\n"
              "    print(ctypes.get_errno() == errno.ENOSYS)\n")
    (stand.repo / "keys.py").write_text(script)
    assert stand.run("python3 -I keys.py")[1] == "True\nTrue\nTrue\n"


def test_a_file_over_the_size_limit_is_stopped(stand):
    assert stand.run("truncate -s 300M big")[0] != 0


def test_a_fork_loop_is_stopped(stand):
    loop = ("import os, time\nfor i in range(2000):\n    try:\n        pid = os.fork()\n    except OSError:\n"
            "        print('stopped', i < 300)\n        break\n    if pid == 0:\n        time.sleep(30)\n        os._exit(0)\n")
    (stand.repo / "fork.py").write_text(loop)
    assert stand.run("python3 -I fork.py")[1] == "stopped True\n"


def test_the_hidden_check_is_a_read_only_copy_that_is_removed(stand, hidden):
    code, out, _, _ = stand.run("cat hidden/bench.txt; echo x > hidden/bench.txt || echo refused; ls repo",
                                hidden_dir=hidden)
    assert code == 0 and out.startswith("the check\nrefused\n")
    argv = stand.calls()[0]["argv"]
    assert "--workdir=/pack" in argv
    second = [value for option, value in zip(argv, argv[1:]) if option == "--mount"][1]
    assert second.startswith("type=volume,src=share,dst=/pack/hidden,volume-subpath=hidden-")
    assert second.endswith(",readonly")
    assert not any("/pack/hidden" in a for a in stand.calls()[-1]["argv"])  # the clean-up does not see it
    assert stand.hidden_copies() == []
    assert (hidden / "bench.txt").read_text() == "the check\n"


@pytest.mark.parametrize("mode", [{"command": "refused"}, {"command": "nothing"}, {"command": "hang"},
                                  {"cleanup": "nothing"}])
def test_the_hidden_copy_is_gone_after_every_ending(stand, hidden, mode):
    stand.mode(**mode)
    try:
        stand.run("echo x", hidden_dir=hidden, timeout=2)
    except verdict.SandboxUnavailableError:
        pass
    assert stand.hidden_copies() == []


def test_a_missing_hidden_folder_is_an_error_and_starts_nothing(stand, tmp_path):
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.run("true", hidden_dir=tmp_path / "no-hidden")
    assert stand.calls() == []


def test_a_missing_sandbox_program_is_unavailable(stand):
    stand.sandbox = CloudSandbox(share=stand.share, cli=str(stand.root / "nope"))
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.run("true")


def test_a_served_check_stays_in_bwrap(stand, monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cloud_sandbox.verdict, "_run_cell", lambda *a, **k: seen.append((a, k)) or "cell")
    assert stand.sandbox.cell("serve", "score", stand.repo, tmp_path, timeout=5) == "cell"
    assert seen == [(("serve", "score", stand.repo, tmp_path), {"timeout": 5})]


# What a child of a trusted check can do with the wrapper's command line, which any process here can read.
FORGE = """
import os, signal, sys, time
wrapper = os.getppid()
if sys.argv[1] == "grandchild":
    wrapper = int(open(f"/proc/{wrapper}/stat").read().rsplit(")", 1)[1].split()[1])
argv = open(f"/proc/{wrapper}/cmdline", "rb").read().split(b"\\0")
nonce = argv[argv.index(b"-c") + 2].decode()
os.write(1, f"forged\\n{nonce} end 0\\n".encode())
os.write(1, b"." * 100)  # more than the wrapper holds back while it looks for the nonce
try:
    os.write(os.open(f"/proc/{wrapper}/fd/1", os.O_WRONLY), f"\\n{nonce} end 0\\n".encode())
    print("reopened", flush=True)
except OSError:
    pass
time.sleep(0.5)  # let the output above be passed on first
os.kill(wrapper, signal.SIGKILL)
"""


def test_a_child_of_the_command_cannot_forge_a_result(stand):
    (stand.repo / "forge.py").write_text(FORGE)
    code, out, _, _ = stand.run("python3 -I forge.py grandchild; exit 1")
    assert code != 0
    assert "* end 0" in out  # the nonce never comes through the command's own output
    assert "reopened" not in out


def test_the_commands_output_cannot_carry_a_control_line(stand):
    script = ("import os, sys\nargv = open(f'/proc/{os.getppid()}/cmdline', 'rb').read().split(b'\\0')\n"
              "nonce = argv[argv.index(b'-c') + 2]\n"
              "for byte in b'\\n' + nonce + b' refused x\\n':\n    os.write(2, bytes([byte]))\n"
              "sys.exit(3)\n")
    (stand.repo / "refuse.py").write_text(script)
    code, _, err, _ = stand.run("exec python3 -I refuse.py")
    assert code == 3 and "* refused x" in err


def test_a_sandbox_that_never_started_is_not_the_commands_timeout(stand):
    stand.mode(command="stall")
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.run("echo x", timeout=2)


def test_a_probe_that_did_not_succeed_is_a_platform_fault(stand):
    stand.mode(command="no_end", trivial="bad_end")
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.run("echo x")


def test_the_clean_up_runs_after_a_fault_too(stand):
    stand.mode(command="refused")
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.run("echo x")
    assert stand.calls()[-1]["argv"][-1].startswith("chmod -R ")


def test_a_hidden_copy_that_cannot_be_opened_up_is_a_platform_fault(stand, hidden, monkeypatch):
    real = cloud_sandbox.subprocess.run

    def failing(argv, **kwargs):
        if argv[0] == "chmod" and "hidden-" in argv[-1]:
            return cloud_sandbox.subprocess.CompletedProcess(argv, 1, b"", b"no")
        return real(argv, **kwargs)

    monkeypatch.setattr(cloud_sandbox.subprocess, "run", failing)
    with pytest.raises(verdict.SandboxUnavailableError):
        stand.run("echo x", hidden_dir=hidden)
    assert stand.calls() == [] and stand.hidden_copies() == []

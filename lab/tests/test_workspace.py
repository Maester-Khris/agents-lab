"""The researcher's tools: clone, read, write, run, submit, held inside one checkout."""
import subprocess

import pytest

import brief
import verdict
import workspace
from helpers import git, make_repo
from workspace import Workspace, WorkspaceError


@pytest.fixture
def brief_dir(tmp_path):
    from conftest import make_pack
    pack = make_pack(tmp_path / "pack")
    make_repo(pack / "repo")
    brief.split(pack, tmp_path / "out")
    return tmp_path / "out" / "brief"


def fake_runner(command, repo_dir, timeout):
    p = subprocess.run(command, shell=True, cwd=repo_dir, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr, False


@pytest.fixture
def ws(brief_dir, tmp_path):
    w = Workspace(brief_dir, tmp_path / "ws", runner=fake_runner)
    w.clone()
    return w


def test_tools_need_a_clone_first(brief_dir, tmp_path):
    w = Workspace(brief_dir, tmp_path / "ws", runner=fake_runner)
    for call in (lambda: w.read("src/app.py"), lambda: w.write("a", "b"), lambda: w.run("true"), w.submit):
        with pytest.raises(WorkspaceError):
            call()


def test_clone_checks_out_base_and_keeps_edits(ws, tmp_path):
    assert ws.read("src/app.py") == "print('v1')\n"
    assert not (tmp_path / "ws" / "repo" / ".git").exists()
    assert (tmp_path / "ws" / "git").is_dir()
    ws.write("src/app.py", "edited\n")
    ws.clone()
    assert ws.read("src/app.py") == "edited\n"


def test_read_is_capped(ws):
    ws.write("big.txt", "a" * 150_000)
    assert len(ws.read("big.txt")) == 100_000


@pytest.mark.parametrize("path", ["/etc/hostname", "../git/config", "src/../../git/HEAD", ".git/config", "src/.git/x", ""])
def test_paths_stay_in_the_checkout(ws, path):
    with pytest.raises(WorkspaceError):
        ws.read(path)
    with pytest.raises(WorkspaceError):
        ws.write(path, "x")


def test_symlinks_out_of_the_checkout_are_refused(ws, tmp_path):
    (tmp_path / "secret").write_text("keep")
    ws.run(f"ln -s {tmp_path}/secret leak && ln -s {tmp_path} outdir")
    for path in ("leak", "outdir/secret"):
        with pytest.raises(WorkspaceError):
            ws.read(path)
        with pytest.raises(WorkspaceError):
            ws.write(path, "gone")
    assert (tmp_path / "secret").read_text() == "keep"


def test_protected_paths_cannot_be_written(ws):
    assert ws.read("tests/test_app.py") == "ok\n"
    for path in ("tests/test_app.py", "tests/new.py", "./tests/x"):
        with pytest.raises(WorkspaceError):
            ws.write(path, "cheat")
    ws.run("ln -s tests alias")
    with pytest.raises(WorkspaceError):
        ws.write("alias/test_app.py", "cheat")


def test_run_returns_the_end_of_long_output(ws):
    out = ws.run("python3 -c \"print('a'*30000 + 'END')\"; exit 3")
    assert out["exit_code"] == 3 and out["timed_out"] is False
    assert len(out["stdout"]) == 20_000 and out["stdout"].endswith("END\n")


def test_submit_returns_every_change_as_a_patch(ws, brief_dir, tmp_path):
    ws.write("src/app.py", "print('v2')\n")
    ws.write("src/pkg/new.py", "x = 1\n")
    out = ws.submit()
    patch = tmp_path / "ws" / "submission.patch"
    assert out == {"patch_bytes": patch.stat().st_size, "files": ["src/app.py", "src/pkg/new.py"]}
    fresh = tmp_path / "fresh"
    git(tmp_path, "clone", "-q", str(brief_dir / "repo.bundle"), str(fresh))
    git(fresh, "checkout", "-q", (brief_dir / "BASE").read_text().strip())
    git(fresh, "apply", str(patch))
    assert (fresh / "src/pkg/new.py").read_text() == "x = 1\n"
    assert ws.submit() == out  # submitting twice gives the same answer


def test_candidate_git_files_never_run_on_the_host(ws, tmp_path):
    marker = tmp_path / "pwned"
    ws.run("mkdir -p .git/hooks && printf '[core]\\n\\tfsmonitor = touch %s\\n' > .git/config" % marker)
    ws.run("echo '*.py diff=evil filter=evil' > .gitattributes")
    ws.write("src/app.py", "changed\n")
    assert "src/app.py" in ws.submit()["files"]
    assert not marker.exists()


def test_the_default_runner_is_the_network_less_sandbox(brief_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("LEAKY", "1")
    w = Workspace(brief_dir, tmp_path / "ws")
    w.clone()
    out = w.run("echo ${LEAKY:-clean}; tail -n +2 /proc/net/route | wc -l; ls /pack/hidden")
    assert out["stdout"].split()[:2] == ["clean", "0"] and out["exit_code"] != 0
    monkeypatch.setattr(verdict, "BWRAP", "/nonexistent/bwrap")
    with pytest.raises(verdict.SandboxUnavailableError):
        w.run("true")
    assert workspace.RUN_TIMEOUT > 0


def test_a_nested_repo_is_refused_before_host_git_sees_it(ws, tmp_path):
    marker = tmp_path / "pwned"
    ws.run("git init -q sub && echo a > sub/f && git -C sub add f && git -C sub -c user.name=t -c user.email=t@e.invalid"
           " commit -qm a && printf '[core]\\n\\tfsmonitor = touch %s\\n' >> sub/.git/config && echo b >> sub/f" % marker)
    for _ in range(2):
        with pytest.raises(WorkspaceError, match="nested"):
            ws.submit()
    assert not marker.exists()


def test_a_read_of_something_that_is_not_a_file_is_refused(ws):
    ws.run("mkfifo pipe")
    for path in ("pipe", "src", "missing"):
        with pytest.raises(WorkspaceError):
            ws.read(path)
    with pytest.raises(WorkspaceError):
        ws.write("pipe", "x")


def test_binary_output_does_not_break_the_sandbox_runner(brief_dir, tmp_path):
    w = Workspace(brief_dir, tmp_path / "ws")
    w.clone()
    assert w.run("printf '\\377\\376ok'")["stdout"].endswith("ok")

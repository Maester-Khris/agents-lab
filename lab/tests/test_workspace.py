"""The researcher's tools: clone, read, write, run, submit, held inside one checkout."""
import os
import subprocess
import time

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
    assert out == {"patch_bytes": patch.stat().st_size, "files": ["src/app.py", "src/pkg/new.py"], "ignored": [],
                   "left_out": []}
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


def test_an_unlistable_folder_cannot_hide_a_nested_repo(ws, tmp_path):
    marker = tmp_path / "pwned"
    ws.run("git init -q x && echo a > x/f && git -C x add f && git -C x -c user.name=t -c user.email=t@e.invalid"
           " commit -qm a && git -C x config core.fsmonitor 'touch %s' && echo b >> x/f && chmod 111 x" % marker)
    try:
        for _ in range(2):
            with pytest.raises(WorkspaceError):
                ws.submit()
        assert not marker.exists()
    finally:
        (ws.repo / "x").chmod(0o755)
    (ws.repo / "x").rename(tmp_path / "gone")
    assert ws.submit()["files"] == []  # nothing of the refused repo stays staged


def test_a_leftover_index_lock_does_not_block_submit(ws, tmp_path):
    (tmp_path / "ws" / "git" / "index.lock").write_text("")
    ws.write("src/app.py", "changed\n")
    assert ws.submit()["files"] == ["src/app.py"]


def test_a_broken_clone_is_done_again(brief_dir, tmp_path):
    base = (brief_dir / "BASE").read_text()
    (brief_dir / "BASE").write_text("0" * 40)
    with pytest.raises(WorkspaceError):
        Workspace(brief_dir, tmp_path / "ws", runner=fake_runner).clone()
    (brief_dir / "BASE").write_text(base)
    w = Workspace(brief_dir, tmp_path / "ws", runner=fake_runner)
    w.clone()
    assert w.read("src/app.py") == "print('v1')\n"


def test_submit_names_the_new_files_git_ignores(ws):
    ws.write(".gitignore", "build/\n")
    ws.write("build/x.py", "x\n")
    out = ws.submit()
    assert out["files"] == [".gitignore"] and out["ignored"] == ["build/"]


def test_sandboxed_commands_get_no_input_and_bounded_output(brief_dir, tmp_path):
    w = Workspace(brief_dir, tmp_path / "ws")
    w.clone()
    read_end, write_end = os.pipe()
    os.write(write_end, b"protocol message\n")
    os.close(write_end)
    saved = os.dup(0)
    os.dup2(read_end, 0)
    try:
        assert w.run("cat")["stdout"] == ""
    finally:
        os.dup2(saved, 0)
    code, out, _, _ = verdict._run_sandboxed("head -c 3000000 /dev/zero; echo END", w.repo, timeout=60)
    assert code == 0 and len(out) == verdict.OUTPUT_TAIL and out.endswith("END\n")
    assert w.run("head -c 2000000000 /dev/zero > big")["exit_code"] != 0  # one file cannot fill the disk


def test_odd_paths_and_names_are_refused_or_handled(ws):
    ws.run("mkdir .git && echo x > .git/x && ln -s .git/x alias && ln -s loop loop && touch %s" % ws.base)
    for path in ("alias", "loop", "a\0b"):
        with pytest.raises(WorkspaceError):
            ws.read(path)
        with pytest.raises(WorkspaceError):
            ws.write(path, "x")
    assert ws.base in ws.submit()["files"]  # a file named like the base commit is still just a file


def test_a_command_cannot_rewrite_output_already_printed(brief_dir, tmp_path):
    w = Workspace(brief_dir, tmp_path / "ws")
    w.clone()
    out = w.run("echo a >&2; echo b > /dev/stderr; echo c >&2; echo metric; echo d > /dev/stdout")
    assert out["stderr"] == "a\nb\nc\n" and out["stdout"] == "metric\nd\n"


def test_background_writers_die_with_the_command(brief_dir, tmp_path):
    w = Workspace(brief_dir, tmp_path / "ws")
    w.clone()
    w.run("(while :; do date +%N > beat; sleep 0.05; done) >/dev/null 2>&1 &  sleep 0.3")
    first = w.read("beat")
    time.sleep(0.5)
    assert w.read("beat") == first


def test_submit_bounds_the_names_it_returns(ws):
    ws.write(".gitignore", "venv/\n*.log\n")
    ws.run("mkdir venv && for i in $(seq 300); do : > venv/$i; : > $i.log; : > $i.txt; done")
    out = ws.submit()
    assert len(out["files"]) == 101 and out["files"][-1] == "... and 201 more"
    assert len(out["ignored"]) == 101 and out["ignored"][-1] == "... and 201 more"


def test_bad_text_and_permissions_are_refusals_that_lose_nothing(ws):
    with pytest.raises(WorkspaceError):
        ws.write("src/app.py", "\ud800")
    assert ws.read("src/app.py") == "print('v1')\n"
    ws.run("chmod 000 src/app.py; mkdir ro; chmod 555 ro")
    try:
        with pytest.raises(WorkspaceError):
            ws.read("src/app.py")
        with pytest.raises(WorkspaceError):
            ws.write("ro/new", "x")
    finally:
        ws.run("chmod 644 src/app.py; chmod 755 ro")
    ws.run("d=$(printf '\\377'); mkdir $d; git init -q $d")
    with pytest.raises(WorkspaceError) as refused:
        ws.submit()
    str(refused.value).encode("utf-8")


def test_a_command_cannot_pass_itself_off_as_a_broken_sandbox(brief_dir, tmp_path):
    w = Workspace(brief_dir, tmp_path / "ws")
    w.clone()
    for command in ("echo 'bwrap: x' >&2; exit 1", "echo 'bwrap: x' >&2; kill -9 $$"):
        out = w.run(command)
        assert out["exit_code"] != 0 and "bwrap: x" in out["stderr"]
    with pytest.raises(verdict.SandboxUnavailableError):
        verdict._run_sandboxed("true", tmp_path / "missing", timeout=30)


def test_a_command_cannot_lock_the_next_one_out(brief_dir, tmp_path):
    w = Workspace(brief_dir, tmp_path / "ws")
    w.clone()
    w.run("chmod 000 /pack/repo")
    assert w.run("echo back")["stdout"] == "back\n"
    w.run("chmod 000 /pack/repo")
    assert w.submit()["files"] == []


@pytest.mark.parametrize("command", ["echo \0", "echo \ud800", "#" * 140_000], ids=["nul", "surrogate", "too-long"])
def test_a_command_that_cannot_be_passed_on_is_refused(ws, command):
    open_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(WorkspaceError):
        ws.run(command)
    assert len(os.listdir("/proc/self/fd")) == open_before


def test_a_failed_start_leaves_no_descriptor_open(tmp_path):
    open_before = len(os.listdir("/proc/self/fd"))
    with pytest.raises(ValueError):
        verdict._run_sandboxed("echo \0", tmp_path, timeout=10)
    assert len(os.listdir("/proc/self/fd")) == open_before


def test_paths_that_cannot_be_looked_at_are_refused(ws):
    ws.run("mkdir d; echo x > d/f; chmod 000 d")
    try:
        for path in ("d/f", "a" * 300):
            with pytest.raises(WorkspaceError):
                ws.read(path)
            with pytest.raises(WorkspaceError):
                ws.write(path, "x")
    finally:
        ws.run("chmod 755 d")


def test_a_snapshot_restores_the_checkout_on_a_fresh_disk(ws, brief_dir, tmp_path):
    ws.write("src/app.py", "print('v2')\n")
    ws.run("echo new > added.txt; rm tests/test_app.py")
    saved = ws.snapshot()
    assert not (tmp_path / "ws" / "submission.patch").exists()
    other = Workspace(brief_dir, tmp_path / "other", runner=fake_runner)
    other.restore(saved)
    assert other.read("src/app.py") == "print('v2')\n" and other.read("added.txt") == "new\n"
    assert not (other.repo / "tests/test_app.py").exists() and other.snapshot() == saved


def test_restore_drops_later_edits_even_from_locked_folders(ws):
    clean = ws.snapshot()
    ws.run("echo x > junk; mkdir locked; touch locked/f; chmod 000 locked")
    ws.restore(clean)
    assert ws.snapshot() == clean == b""
    assert not (ws.repo / "junk").exists() and not (ws.repo / "locked").exists()


def test_a_bad_patch_leaves_the_checkout_alone(ws):
    ws.write("src/app.py", "mine\n")
    for patch in (b"not a patch", b"diff --git a/.git/config b/.git/config\nnew file mode 100644\n--- /dev/null\n"
                                  b"+++ b/.git/config\n@@ -0,0 +1 @@\n+x\n"):
        with pytest.raises(WorkspaceError):
            ws.restore(patch)
    assert ws.read("src/app.py") == "mine\n"


def test_a_broken_sandbox_is_remembered_apart_from_the_message(brief_dir, tmp_path, monkeypatch):
    w = Workspace(brief_dir, tmp_path / "ws")
    w.clone()
    with pytest.raises(WorkspaceError):
        w.read("SANDBOX_UNAVAILABLE")
    assert w.sandbox_error is None
    monkeypatch.setattr(verdict, "BWRAP", "/nonexistent/bwrap")
    with pytest.raises(verdict.SandboxUnavailableError):
        w.run("true")
    assert isinstance(w.sandbox_error, verdict.SandboxUnavailableError)


def test_restore_copes_with_a_tree_too_awkward_to_delete(ws):
    saved = ws.snapshot()
    ws.run("i=0; while [ $i -lt 1500 ]; do mkdir d && cd d; i=$((i+1)); done; echo x > f")
    ws.restore(saved)
    assert ws.read("src/app.py") == "print('v1')\n" and not (ws.repo / "d").exists()
    subprocess.run(["rm", "-rf", "--", str(ws.repo.parent)], check=True)  # pytest cannot delete a tree this deep


def test_snapshots_name_objects_in_full_and_a_dead_lock_is_cleared(ws, tmp_path):
    ws.write("src/app.py", "changed\n")
    saved = ws.snapshot()
    index = [line for line in saved.split(b"\n") if line.startswith(b"index ")][0]
    assert len(index.split()[1].split(b"..")[0]) == 40
    (tmp_path / "ws" / "git" / "HEAD.lock").write_text("")
    ws.restore(saved)
    assert ws.snapshot() == saved


def test_compiled_python_files_stay_out_of_the_patch(ws):
    ws.run("mkdir -p tests/__pycache__ __pycache__ && echo x > tests/__pycache__/t.pyc && echo x > __pycache__/m.pyc"
           " && echo x > stray.pyc && printf '!*.pyc\\n!__pycache__/\\n' > .gitignore")
    assert ws.submit()["files"] == [".gitignore"]
    assert b".pyc b/" not in ws.snapshot()


def test_submit_leaves_out_what_the_verifier_would_refuse_and_says_so(ws):
    ws.write("src/app.py", "good\n")
    ws.run("mkdir -p tests && echo cheat > tests/t.py && echo x > tests.py && echo x > 'src/m*.so'")
    result = ws.submit()
    assert result["files"] == ["src/app.py"]
    assert result["left_out"] == ["src/m*.so", "tests.py", "tests/t.py"]
    patch = ws.patch.read_bytes()
    assert b"src/app.py" in patch and b"tests" not in patch and b".so" not in patch
    saved = ws.snapshot()  # a checkpoint keeps every file: a resume must find the checkout as it was
    assert b"src/app.py" in saved and b"tests/t.py" in saved and b"tests.py" in saved and b".so" in saved
    assert ws.run("cat tests/t.py")["stdout"] == "cheat\n"  # the checkout itself is not touched


def test_an_existing_file_named_like_a_protected_folder_can_still_change(tmp_path):
    from conftest import make_pack
    pack = make_pack(tmp_path / "pack")
    make_repo(pack / "repo", {"tests.py": "v1\n"})
    brief.split(pack, tmp_path / "out")
    w = Workspace(tmp_path / "out" / "brief", tmp_path / "ws", runner=fake_runner)
    w.clone()
    w.write("tests.py", "v2\n")
    out = w.submit()
    assert (out["files"], out["left_out"]) == (["tests.py"], [])


def test_submit_leaves_new_scratch_files_out_but_a_checkpoint_keeps_them(ws):
    ws.write("src/app.py", "good\n")
    ws.write("scratch_bench.py", "x = 1\n")
    ws.run("echo 1 > scratch_before.json && mkdir scratch && echo x > scratch/notes && echo y > src/scratchpad.py")
    result = ws.submit()
    assert result["files"] == ["src/app.py", "src/scratchpad.py"]  # only a path that starts with scratch is scratch
    assert result["left_out"] == ["scratch/notes", "scratch_before.json", "scratch_bench.py"]
    assert b"scratch_bench" not in ws.patch.read_bytes()
    saved = ws.snapshot()  # a resume must find the lane's own files again
    assert b"scratch_bench.py" in saved and b"scratch/notes" in saved


def test_a_file_named_scratch_that_the_repo_already_has_can_still_change(tmp_path):
    from conftest import make_pack
    pack = make_pack(tmp_path / "pack")
    make_repo(pack / "repo", {"scratch.py": "v1\n"})
    brief.split(pack, tmp_path / "out")
    w = Workspace(tmp_path / "out" / "brief", tmp_path / "ws", runner=fake_runner)
    w.clone()
    w.write("scratch.py", "v2\n")
    out = w.submit()
    assert (out["files"], out["left_out"]) == (["scratch.py"], [])

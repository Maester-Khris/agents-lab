"""Coding agents commit under their own no-reply identity, never a personal address."""
import os
import subprocess

from conftest import LAB
from helpers import make_repo

NAME = "Mr. Khris-agents"
EMAIL = "99334316+Maester-Khris@users.noreply.github.com"


def test_a_commit_in_the_agent_workspace_uses_the_agent_identity(tmp_path):
    ref, work = tmp_path / "ref", tmp_path / "work"
    ref.mkdir()
    src = tmp_path / "src"
    base = make_repo(src)
    subprocess.run(["git", "-C", str(src), "bundle", "create", str(ref / "repo.bundle"), "HEAD", "--all"],
                   capture_output=True, check=True)
    # no global or inherited identity: only what the script sets counts
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(WORK=str(work), REF=str(ref), RESULTS=str(tmp_path / "none"), BASE=base,
               GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["sh", str(LAB / "job/pod/init-workspace.sh")], env=env, capture_output=True, check=True)
    repo = str(work / "repo")
    subprocess.run(["git", "-C", repo, "commit", "-q", "--allow-empty", "-m", "x"], env=env, check=True)
    ids = subprocess.run(["git", "-C", repo, "log", "-1", "--format=%an|%ae|%cn|%ce"], env=env,
                         capture_output=True, text=True, check=True).stdout.strip()
    assert ids == f"{NAME}|{EMAIL}|{NAME}|{EMAIL}"

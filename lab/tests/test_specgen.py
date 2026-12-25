"""SPEC.md and START.md are generated from the task pack; the hidden final check never appears in them."""
import json
import re
import subprocess
import sys

import pytest

from conftest import LAB, make_pack
from helpers import banned

sys.path.insert(0, str(LAB / "job/wrapper"))
import specgen  # noqa: E402
from taskpack import load  # noqa: E402

TEMPLATES = LAB / "job/templates"


def pack(tmp_path, **spec):
    root = make_pack(tmp_path / "pack")
    data = json.loads((root / "task.json").read_text())
    data["protected"] = ["tests/", "bench/runner.py"]
    data["check"]["dev"] = {"command": "python3 bench.py --quick"}
    data.update(spec)
    (root / "task.json").write_text(json.dumps(data))
    return load(root)


def test_the_real_templates_exist_and_have_no_leftover_placeholders(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    written = specgen.render_files(pack(tmp_path), TEMPLATES, out)
    assert sorted(p.name for p in written) == ["SPEC.md", "START.md"]
    for path in written:
        # only shell variables the pod really sets may remain; every template field must be filled
        assert set(re.findall(r"\$\{?([A-Za-z_]+)", path.read_text())) <= {"LANE", "RUN_MINUTES"}, path.name


def test_spec_states_the_goal_lanes_protected_paths_and_checks(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    specgen.render_files(pack(tmp_path), TEMPLATES, out)
    spec = (out / "SPEC.md").read_text()
    assert "Make the demo service faster." in spec
    assert "alpha" in spec and "Brief for the alpha lane." in spec and "Brief for the beta lane." in spec
    assert "tests/" in spec and "bench/runner.py" in spec
    assert "python3 bench.py --quick" in spec
    assert "p95_ms" in spec and "lower" in spec.lower()
    for n in range(1, 8):
        assert f"## {n}." in spec  # the seven report sections the report gate requires


def test_the_hidden_final_check_never_reaches_the_agents_documents(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    specgen.render_files(pack(tmp_path), TEMPLATES, out)
    for name in ("SPEC.md", "START.md"):
        text = (out / name).read_text()
        assert "python hidden/bench.py" not in text and "bench.py\n" not in text.replace("--quick", "")
        assert "HIDDEN FINAL CHECK" not in text


def test_the_service_the_final_check_starts_never_reaches_the_agents_documents(tmp_path):
    p = pack(tmp_path, check={"final": {"command": "x", "metric": "p95_ms", "direction": "down",
                                        "serve": "python app.py --port 8123"}})
    out = tmp_path / "out"
    out.mkdir()
    specgen.render_files(p, TEMPLATES, out)
    for name in ("SPEC.md", "START.md"):
        assert "8123" not in (out / name).read_text()


def test_direction_up_reads_higher(tmp_path):
    p = pack(tmp_path, check={"final": {"command": "x", "metric": "rps", "direction": "up"}})
    out = tmp_path / "out"
    out.mkdir()
    specgen.render_files(p, TEMPLATES, out)
    spec = (out / "SPEC.md").read_text()
    assert "rps" in spec and "higher" in spec.lower()


def test_a_pack_without_a_dev_check_says_so(tmp_path):
    root = make_pack(tmp_path / "bare")
    out = tmp_path / "out"
    out.mkdir()
    specgen.render_files(load(root), TEMPLATES, out)
    assert "no dev check" in (out / "SPEC.md").read_text().lower()


def test_an_unknown_placeholder_in_a_template_is_an_error(tmp_path):
    templates = tmp_path / "t"
    templates.mkdir()
    (templates / "SPEC.md").write_text("Goal: $goal and $nonsense")
    (templates / "START.md").write_text("x")
    with pytest.raises(specgen.SpecError, match="nonsense"):
        specgen.render_files(pack(tmp_path), templates, tmp_path)


def test_start_names_the_research_loop(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    specgen.render_files(pack(tmp_path), TEMPLATES, out)
    start = (out / "START.md").read_text()
    for want in ("SPEC.md", "ledger.py", "finding.py", "inbox", "REPORT.md", "progress.md", "job.py", "check_report.py",
                 "$LANE", "python3 bench.py --quick"):
        assert want in start, want


def test_no_application_words_in_templates_or_rules():
    for path in (*TEMPLATES.glob("*.md"), LAB / "job/pod/rules.md"):
        text = path.read_text().lower()
        for word in banned("templates"):
            assert word not in text, (path.name, word)


def test_rules_name_the_loop_and_its_limits():
    rules = (LAB / "job/pod/rules.md").read_text()
    for want in ("ledger.py", "inbox", "REPORT.md", "progress.md", "STATUS: BLOCKED", "DIRECTOR REVIEW"):
        assert want in rules, want
    assert "$RUN_MINUTES" in rules or "RUN_MINUTES" in rules


def test_the_generator_runs_as_a_command(tmp_path):
    root = make_pack(tmp_path / "pack")
    out = tmp_path / "out"
    out.mkdir()
    done = subprocess.run([sys.executable, str(LAB / "job/wrapper/specgen.py"), str(root), str(TEMPLATES), str(out)],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert (out / "SPEC.md").is_file() and (out / "START.md").is_file()
    bad = subprocess.run([sys.executable, str(LAB / "job/wrapper/specgen.py"), str(tmp_path / "nope"), str(TEMPLATES),
                          str(out)], capture_output=True, text=True)
    assert bad.returncode == 1

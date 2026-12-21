"""The agents must be told the flags the ledger needs, or every verdict is recorded as inconclusive."""
import sys

import pytest

from conftest import LAB

sys.path.insert(0, str(LAB / "job/pod"))
import ledger  # noqa: E402


@pytest.mark.parametrize("rel", ["templates/START.md", "pod/rules.md"])
def test_the_verdict_command_names_the_flags_and_minimums(rel):
    text = (LAB / "job" / rel).read_text()
    line = next(line for line in text.splitlines() if "supported|refuted|inconclusive" in line)
    assert "--sample-n" in line and "--draws" in line
    assert f"at least {ledger.MIN_SAMPLE_N} samples" in line
    assert f"at least {ledger.MIN_DRAWS} draws" in line

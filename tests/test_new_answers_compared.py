"""A plain run on results with new answers, too few of them marked to re-check: it said "Your
eval wrote new answers, so there's nothing to compare." and then compared the grades on the
questions in both results. The marks are what can't compare; the grades still can. Synthetic
rows only; no test calls an AI."""

from __future__ import annotations

import pytest

from judgekeeper import background
from tests.test_front import flat, run
from tests.test_regrade_files import COLUMNS, _row, _write, project


@pytest.fixture
def third(tmp_path, monkeypatch):
    """60 answers, every one marked; then third.csv: 30 of the questions, 20 with new answers,
    and a few grades the other way."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    project(tmp_path)
    rows = []
    for i in range(30):
        r = _row(i, 5)
        if i % 3:
            r["output"] += " (again)"
        if i < 8 and r["verdict"] == ("fail" if "BAD" in r["output"] else "pass"):
            r["verdict"] = {"pass": "fail", "fail": "pass"}[r["verdict"]]
        rows.append(r)
    _write(tmp_path / "third.csv", rows, COLUMNS)
    yield tmp_path
    background.stop(tmp_path / ".judgekeeper")


def test_new_answers_never_say_nothing_to_compare_before_a_comparison(third, capsys):
    _, out, err = run(capsys, "third.csv", "--no-browser", "--port", "0")
    said = flat(out + err)
    assert "questions in both results: fixed 0, broke" in said, said
    assert "nothing to compare" not in said, said
    assert "Your eval wrote new answers, and your marks are on the old ones." in said, said
    assert said.index("your marks are on the old ones") < said.index("questions in both"), said
    assert said.count("Next:") == 1, said

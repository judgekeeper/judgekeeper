"""A run that compares results says one Next: line. When what it compared has a Next of its
own (two setups, or worse), that one; the paragraph that says a new starting point comes
before the run's Next, never after it."""

import shutil

from judgekeeper import before_after
from tests.test_compare_after_check import N, _checked, _flat, _lenient, _row, _run, _write
from tests.test_front import next_lines


def _graded(here, monkeypatch, model: str, verdict=_lenient, name: str = "results.csv"):
    monkeypatch.chdir(here)
    monkeypatch.delenv("CI", raising=False)
    rows = [{**_row(i), "verdict": verdict(i)} for i in range(N)]
    _write(here / name, rows, False, model)
    return rows


def _said(capsys, *argv) -> tuple[int, str]:
    code, out = _run(capsys, *argv, "--no-browser", "--port", "0")
    _run(capsys, "--stop")
    return code, out


def test_before_with_two_setups_says_one_next(tmp_path, monkeypatch, capsys):
    _graded(tmp_path, monkeypatch, "judge-a", name="other.csv")
    _graded(tmp_path, monkeypatch, "judge-b")
    code, out = _said(capsys, "results.csv", "--before", "other.csv")
    assert code == 3, out
    nexts = next_lines(out)
    assert nexts == [before_after.OTHER_SETUP_NEXT], nexts
    assert before_after.OTHER_SETUP in _flat(out), out


def test_a_worse_change_says_one_next(tmp_path, monkeypatch, capsys):
    rows = _graded(tmp_path, monkeypatch, "judge-a")
    _said(capsys)  # the results read: the next run compares with them
    passed = [r for r in rows if r["verdict"] == "pass"][:12]
    for r in passed:  # the agent now gets 12 answers wrong
        r["output"] += " Or not."
        r["verdict"] = "fail"
    _write(tmp_path / "results.csv", rows, False, "judge-a")
    code, out = _said(capsys)
    assert code == 1 and "Your change made it worse." in _flat(out), out
    assert next_lines(out) == [before_after.NEXT_WORSE], next_lines(out)


def test_a_new_starting_point_comes_before_the_next_line(tmp_path, monkeypatch, capsys):
    """After `check` took on another LLM-as-a-judge, the plain run's RESTARTED paragraph."""
    _checked(tmp_path, monkeypatch, capsys, True, models=("judge-old", "judge-new"))
    code, out = _said(capsys)
    assert code == 0, out
    lines = out.rstrip("\n").splitlines()
    restarted = next(i for i, line in enumerate(lines)
                     if line.startswith(before_after.RESTARTED[:40]))
    at = [i for i, line in enumerate(lines) if line.startswith("Next:")]
    assert len(at) == 1 and restarted < at[0], out
    assert all(line.strip() for line in lines[at[0]:]), out  # the Next paragraph ends it


def test_a_copy_compared_says_one_next(tmp_path, monkeypatch, capsys):
    """A guard: two files of one setup, nothing changed: one Next line, the run's own."""
    _graded(tmp_path, monkeypatch, "judge-a")
    shutil.copy2(tmp_path / "results.csv", tmp_path / "old.csv")
    code, out = _said(capsys, "results.csv", "--before", "old.csv")
    assert code == 0, out
    assert len(next_lines(out)) == 1, out

"""A run that compares results says one Next: line. When what it compared has a Next of its
own (two setups, or worse), that one; the paragraph that says a new starting point comes
before the run's Next, never after it."""

import shutil

from judgekeeper import before_after
from tests.test_compare_after_check import N, _checked, _flat, _lenient, _row, _run, _write
from tests.test_front import assert_one_next_at_the_end, next_lines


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


def test_a_run_that_keeps_nothing_still_says_the_rest(tmp_path, monkeypatch, capsys):
    """Another LLM-as-a-judge, and a question CI can't ask: nothing is kept, so only the
    starting-point sentence goes. The rest of RESTARTED and the run's held Next still print."""
    from tests.test_starting_point_only_when_saved import _results
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    _results(tmp_path / "results.csv")
    labels = [["input", "output", "label"], *[
        [f"What is {i} plus {i}?", f"It is {2 * i}.", "pass" if i % 2 == 0 else "fail"]
        for i in range(1, 81)]]
    (tmp_path / "labels.csv").write_text("\n".join(",".join(r) for r in labels) + "\n",
                                         encoding="utf-8")
    code, _ = _said(capsys, "results.csv", "--labels", "labels.csv", "--judge-model", "judge-a")
    assert code == 0
    last = (tmp_path / ".judgekeeper" / before_after.FILE).read_bytes()
    _results(tmp_path / "results.csv", output="response")  # a question: save how to read it?
    code, out = _said(capsys, "results.csv", "--judge-model", "judge-b")
    said = _flat(out)
    assert code == 3, out
    assert before_after.RESTARTED.replace(before_after.STARTING_POINT, "") in said, out
    assert before_after.STARTING_POINT.strip() not in said, out
    held = assert_one_next_at_the_end(out)  # the run's own, held until after the comparison
    assert held.startswith("Next: run `judgekeeper results.csv --judge-model judge-b") \
        and held.endswith("--yes` to say yes."), held
    assert said.index("nothing to compare yet.") < said.index(_flat(held)), out
    assert (tmp_path / ".judgekeeper" / before_after.FILE).read_bytes() == last

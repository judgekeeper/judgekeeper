"""A run that stopped at a question it can't ask in CI said "This run is the new starting
point." but kept nothing, and the run that answered it said so again. A run that keeps
nothing now leaves that sentence out; the run that keeps the results says it."""

import csv

from judgekeeper import before_after
from tests.test_compare_after_check import _flat, _run

STARTING = "This run is the new starting point."


def _results(path, output: str = "output", flipped: int = 0) -> None:
    """id,input,<output>,verdict, 80 answers; `flipped`: that many grades turned over."""
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "input", output, "verdict"])
        for i in range(1, 81):
            v = (i % 2 == 0) != (i <= flipped)
            w.writerow([f"q{i:03}", f"What is {i} plus {i}?", f"It is {2 * i}.",
                        "pass" if v else "fail"])


def _said(capsys, *argv) -> tuple[int, str]:
    code, out = _run(capsys, *argv, "--no-browser", "--port", "0")
    _run(capsys, "--stop")
    return code, _flat(out)


def test_a_run_stopped_at_a_question_does_not_say_it_is_the_starting_point(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    _results(tmp_path / "results.csv")
    with (tmp_path / "labels.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["input", "output", "label"], *[
            [f"What is {i} plus {i}?", f"It is {2 * i}.", "pass" if i % 2 == 0 else "fail"]
            for i in range(1, 81)]])
    assert _said(capsys, "results.csv", "--labels", "labels.csv")[0] == 0
    last = (tmp_path / ".judgekeeper" / before_after.FILE).read_bytes()
    _results(tmp_path / "results.csv", output="response", flipped=10)
    code, said = _said(capsys, "results.csv")
    assert code == 3 and "Only the grades changed since the last results" in said, said
    assert STARTING not in said, said
    assert (tmp_path / ".judgekeeper" / before_after.FILE).read_bytes() == last
    code, said = _said(capsys, "results.csv", "--yes")
    assert code == 0 and said.count(STARTING) == 1, said

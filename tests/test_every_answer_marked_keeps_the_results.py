"""A plain run compares the newest results with the ones read last here, however many marks
there are. A run that found every answer marked but too few of one kind ended without keeping
the results it read, so the next run compared nothing: 10 answers that broke passed a CI gate
(exit 0). Only that end keeps them: a file it can't read, a --before that compares nothing and
a question left unanswered still leave last-graded.json as it was."""

import csv

import pytest

from judgekeeper import before_after, front
from judgekeeper.start import EXIT_QUESTION, Stop
from judgekeeper.start_label import StartSession, Workspace
from tests.test_compare_after_check import WORSE, _flat, _run

BROKE = "fixed 0, broke 10"


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    return tmp_path


def _results(path, n: int = 80, broken: int = 0, stricter: int = 0) -> None:
    """n answers, the odd ones graded Pass. `broken`: that many passing answers get wrong text
    and Fail. `stricter`: that many passing answers Fail with the same text."""
    rows, k = [], 0
    for i in range(1, n + 1):
        out, v = f"Answer {i}: item {i * 7} ships in {i % 4 + 1} days.", "pass" if i % 2 else "fail"
        if v == "pass" and k < broken + stricter:
            out, v, k = out + (" Wrong item, sorry." if k < broken else ""), "fail", k + 1
        rows.append([f"Question {i}: when does item {i * 7} ship?", out, v])
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["input", "output", "verdict"])
        w.writerows(rows)


def _labels(here, marked: int, fails: int) -> None:
    """labels.csv: the first `marked` answers, the first `fails` of them Fail."""
    with (here / "results.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))[:marked]
    with (here / "labels.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["input", "output", "label"])
        w.writerows([r["input"], r["output"], "fail" if j < fails else "pass"]
                    for j, r in enumerate(rows))


def _said(capsys, *argv) -> tuple[int, str]:
    code, out = _run(capsys, *argv, "--no-browser", "--port", "0")
    _run(capsys, "--stop")
    return code, _flat(out)


def _last(here) -> bytes:
    return (here / ".judgekeeper" / before_after.FILE).read_bytes()


def _broke_ten(here, capsys) -> None:
    _results(here / "results.csv", broken=10)
    code, out = _said(capsys, "results.csv")
    assert code == 1 and BROKE in out and WORSE in out, out


@pytest.mark.parametrize("again", [False, True], ids=["then-broke", "plain-then-broke"])
def test_a_change_after_labels_mark_every_answer_is_compared(here, capsys, again):
    """--labels marks all 80 (70 Pass, 10 Fail: too few Fail for a result); `again`: a plain
    run with nothing changed comes between."""
    _results(here / "results.csv")
    _labels(here, 80, 10)
    out = _said(capsys, "results.csv", "--labels", "labels.csv")[1]
    assert "marked every answer" in out and front.NOT_ENOUGH not in out, out
    if again:
        _said(capsys, "results.csv")
    _broke_ten(here, capsys)


@pytest.mark.parametrize("again", [False, True], ids=["then-broke", "plain-then-broke"])
def test_a_change_after_the_page_marks_every_answer_is_compared(here, capsys, again):
    _results(here / "results.csv")
    _said(capsys, "results.csv")
    session = StartSession(Workspace(here))
    for j, item in enumerate(session.items):
        session.update({"id": item["id"], "label": "fail" if j < 10 else "pass", "seconds": 4})
    if again:
        out = _said(capsys, "results.csv")[1]
        assert "marked every answer" in out, out
    _broke_ten(here, capsys)


@pytest.mark.parametrize(("n", "marked", "fails"), [(80, 60, 10), (40, 40, 20)],
                         ids=["60-of-80", "40-of-40-enough"])
def test_a_change_after_labels_on_some_or_enough_is_compared(here, capsys, n, marked, fails):
    _results(here / "results.csv", n)
    _labels(here, marked, fails)
    _said(capsys, "results.csv", "--labels", "labels.csv")
    _results(here / "results.csv", n, broken=10)
    code, out = _said(capsys, "results.csv")
    assert code == 1 and BROKE in out and WORSE in out, out


def _every_marked(here, capsys) -> None:
    _results(here / "results.csv")
    _labels(here, 80, 10)
    _said(capsys, "results.csv", "--labels", "labels.csv")


def test_a_before_it_can_t_read_keeps_the_last_results(here, capsys):
    _every_marked(here, capsys)
    last = _last(here)
    code, out = _said(capsys, "results.csv", "--before", "missing.csv")
    assert code == 2, out
    assert _last(here) == last


def test_a_before_graded_otherwise_keeps_the_last_results(here, capsys):
    """strict.csv: the same answers, 10 of them graded Fail now: only the grades changed."""
    _every_marked(here, capsys)
    last = _last(here)
    _results(here / "strict.csv", stricter=10)
    code, out = _said(capsys, "strict.csv", "--before", "results.csv")
    assert code == 3 and before_after.ONLY_GRADES_BEFORE in out, out
    assert _last(here) == last


def test_a_before_after_every_answer_is_marked_is_compared(here, capsys):
    _every_marked(here, capsys)
    _results(here / "new.csv", broken=10)
    code, out = _said(capsys, "new.csv", "--before", "results.csv")
    assert code == 1 and BROKE in out and WORSE in out, out


@pytest.mark.parametrize("stop", ["usage", "question", "nothing-left"])
def test_only_the_every_marked_end_keeps_what_was_read(here, capsys, monkeypatch, stop):
    """A run that stops after reading the results, for any other reason: a usage error (2), a
    question it can't ask in CI (3), or a Next: line with nothing to do (0)."""
    def graded(talk, *args):
        if stop == "usage":
            raise Stop(2)
        raise talk.stop(EXIT_QUESTION, "answer it in a terminal." if stop == "question"
                        else "nothing, for now.")

    monkeypatch.setattr(front, "_graded", graded)
    _results(here / "results.csv")
    _said(capsys, "results.csv")
    assert not (here / ".judgekeeper" / before_after.FILE).exists()

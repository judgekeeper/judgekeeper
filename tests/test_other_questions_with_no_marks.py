"""A results file written again with other questions said it "now holds other questions than
the answers you marked" when nothing was marked yet. With no marks it now says "than the
answers read before"; with marks it says it as before."""

import csv

from judgekeeper.cli import main
from judgekeeper.start_label import StartSession, Workspace


def _results(path, suffix: str = "") -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["input", "output", "verdict"])
        w.writerows([f"Question {i}: what is {i} plus {i}?{suffix}", f"{i} plus {i} is {2 * i}.",
                     "pass" if i % 2 else "fail"] for i in range(1, 81))


def _said(capsys) -> tuple[int, str]:
    capsys.readouterr()
    code = main(["results.csv", "--no-browser", "--port", "0"])
    main(["--stop"])
    return code, " ".join("".join(capsys.readouterr()).split())


def _rewritten(tmp_path, monkeypatch, capsys, marked: int) -> str:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    _results(tmp_path / "results.csv")
    assert _said(capsys)[0] == 0
    session = StartSession(Workspace(tmp_path))
    for item in session.items[:marked]:
        session.update({"id": item["id"], "label": "pass", "seconds": 4})
    _results(tmp_path / "results.csv", " Answer in words.")
    code, said = _said(capsys)
    assert code == 3, said
    return said


def test_other_questions_with_nothing_marked_say_the_answers_read_before(tmp_path, monkeypatch,
                                                                         capsys):
    said = _rewritten(tmp_path, monkeypatch, capsys, 0)
    assert ("results.csv now holds other questions than the answers read before, so it looks "
            "like another eval.") in said, said
    assert "answers you marked" not in said, said


def test_other_questions_after_marks_say_the_answers_you_marked(tmp_path, monkeypatch, capsys):
    said = _rewritten(tmp_path, monkeypatch, capsys, 3)
    assert ("results.csv now holds other questions than the answers you marked, so it looks "
            "like another eval.") in said, said

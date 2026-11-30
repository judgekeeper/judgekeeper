"""`judgekeeper --labels export.json` in a folder that holds the answers (results.csv, no
grade) and the Label Studio export: the export was taken for the folder's results, so the
answers were not read ("No eval results ... Reading the project folder above it"). The file
--labels names is the labels, never the results: the folder's answers are read, as
`judgekeeper results.csv --labels export.json` reads them. Synthetic files only."""

from __future__ import annotations

import csv

import pytest

from tests.label_studio_projects import export, kinds
from tests.test_front import flat, run

N = 80


@pytest.fixture
def here(tmp_path, monkeypatch):
    project = tmp_path / "p"
    (project / ".git").mkdir(parents=True)  # the project: nothing above it is read
    monkeypatch.chdir(project)
    monkeypatch.setenv("CI", "true")
    export(project / "export.json", kinds(48, 32), [None] * N)
    return project


def _answers(path, graded: bool) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["input", "output", *(["verdict"] if graded else [])])
        for i in range(N):
            w.writerow([f"Question {i}?", f"Answer {i}.", *(["pass" if i % 3 else "fail"]
                                                            if graded else [])])


@pytest.mark.parametrize("graded", [False, True])
def test_labels_beside_the_answers_read_the_answers(here, capsys, graded):
    _answers(here / "results.csv", graded)
    _, out, err = run(capsys, "--labels", "export.json", "--no-browser", "--port", "0")
    said = flat(out + err)
    assert "results.csv" in said and "Added 80 marks from export.json" in said, said
    assert "No eval results" not in said and "holds no predictions" not in said, said
    run(capsys, "--stop")


def test_a_plain_run_still_says_the_export_holds_no_check(here, capsys):
    _answers(here / "results.csv", graded=False)
    _, out, err = run(capsys, "--no-browser", "--port", "0")
    said = flat(out + err)
    assert ("export.json holds labels from the people marking, but it holds no predictions, so "
            "there is no check in it to measure.") in said, said

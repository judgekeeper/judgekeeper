"""`judgekeeper --labels labels.csv`, no results file named: the labels file, newer than the
results and with its own columns, was said to be a results file under other column names that
"was not read", and then its marks were added. It is the file given with --labels, so it is
never named so. Synthetic rows only; no test calls an AI."""

from __future__ import annotations

import os

import pytest

from judgekeeper import background
from tests.test_front import flat, run
from tests.test_regrade_files import COLUMNS, _bad, _row, _write


def test_the_labels_file_given_is_never_a_file_not_read(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    rows = [_row(i, 5) for i in range(80)]
    _write(tmp_path / "results.csv", rows, COLUMNS)
    os.utime(tmp_path / "results.csv", (1, 1))
    labels = [{"input": r["input"], "output": r["output"],
               "label": "fail" if _bad(i) else "pass"} for i, r in enumerate(rows)]
    _write(tmp_path / "labels.csv", labels, ("input", "output", "label"))
    _, out, err = run(capsys, "--labels", "labels.csv", "--no-browser", "--port", "0")
    said = flat(out + err)
    background.stop(tmp_path / ".judgekeeper")
    assert "Added 80 marks from labels.csv" in said, said
    assert "labels.csv is newer than" not in said and "was not read" not in said, said


def test_a_newer_file_under_other_names_is_named_on_a_later_run(tmp_path, monkeypatch, capsys):
    """After marking began, a newer results-v2.csv with `response` for its answers was never
    named: only the first run (Find) said such a file was not read."""
    from tests.test_regrade_files import project

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    project(tmp_path)  # results.csv, every answer marked
    rows = [{**_row(i, 5), "response": f"Answer {i}, again."} for i in range(60)]
    _write(tmp_path / "results-v2.csv", rows, ("input", "response", "verdict", "reason"))
    later = os.path.getmtime(tmp_path / "results.csv") + 5
    os.utime(tmp_path / "results-v2.csv", (later, later))
    _, out, err = run(capsys, "--no-browser", "--port", "0")
    said = flat(out + err)
    background.stop(tmp_path / ".judgekeeper")
    assert ("results-v2.csv is newer than results.csv but has other column names "
            in said), said
    assert "so it was not read. To read it, run `judgekeeper results-v2.csv" in said, said


def _labelled(tmp_path, monkeypatch, capsys) -> None:
    """results.csv with ids; mylabels.csv beside it, newer, with the ids, the question, the
    answer as `response` and `human_label` (a file that looks like results under other
    names); `--labels mylabels.csv`, then the page closed."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    rows = [{**_row(i, 5), "id": f"q{i:03d}"} for i in range(80)]
    _write(tmp_path / "results.csv", rows, ("id", *COLUMNS))
    os.utime(tmp_path / "results.csv", (1, 1))
    labels = [{"id": r["id"], "input": r["input"], "response": r["output"],
               "human_label": "fail" if _bad(i) else "pass"} for i, r in enumerate(rows)]
    _write(tmp_path / "mylabels.csv", labels, ("id", "input", "response", "human_label"))
    _, out, err = run(capsys, "--labels", "mylabels.csv", "--no-browser", "--port", "0")
    run(capsys, "--stop")
    assert "Added 80 marks from mylabels.csv" in flat(out + err), out + err


@pytest.mark.parametrize("command", [[], ["mark"]])
def test_the_labels_file_given_once_is_not_named_on_later_runs(tmp_path, monkeypatch, capsys,
                                                                command):
    _labelled(tmp_path, monkeypatch, capsys)
    for _ in range(2):
        _, out, err = run(capsys, *command, "--no-browser", "--port", "0")
        run(capsys, "--stop")
        said = flat(out + err)
        assert "mylabels.csv is newer" not in said and "was not read" not in said, said
    background.stop(tmp_path / ".judgekeeper")


def test_a_results_file_under_other_names_is_still_named_after_labels(tmp_path, monkeypatch,
                                                                      capsys):
    _labelled(tmp_path, monkeypatch, capsys)
    rows = [{**_row(i, 5), "id": f"q{i:03d}", "response": f"Answer {i}, again."}
            for i in range(80)]
    _write(tmp_path / "results-v2.csv", rows, ("id", "input", "response", "verdict"))
    _, out, err = run(capsys, "--no-browser", "--port", "0")
    run(capsys, "--stop")
    background.stop(tmp_path / ".judgekeeper")
    said = flat(out + err)
    assert ("results-v2.csv is newer than results.csv but has other column names "
            in said), said
    assert "mylabels.csv is newer" not in said, said

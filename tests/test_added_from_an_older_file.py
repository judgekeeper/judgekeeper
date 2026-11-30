"""A run on a results file named by path that is not the newest beside it: its new answers
were said to be in "your newest results". They are in the file named, so the line names it.
Synthetic rows only; no test calls an AI."""

from __future__ import annotations

import os

from judgekeeper import background
from tests.test_front import flat, run
from tests.test_regrade_files import COLUMNS, _row, _write, project


def test_new_answers_in_an_older_file_named_say_that_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    project(tmp_path)  # results.csv: 60 answers, every one marked
    _write(tmp_path / "older.csv", [_row(i, 5) for i in range(65)], COLUMNS)
    os.utime(tmp_path / "older.csv", (1, 1))  # older than results.csv
    _, out, err = run(capsys, "older.csv", "--no-browser", "--port", "0")
    said = flat(out + err)
    background.stop(tmp_path / ".judgekeeper")
    assert "older.csv has 5 answers you haven't seen. They're added for marking." in said, said
    assert "Your newest results have" not in said, said

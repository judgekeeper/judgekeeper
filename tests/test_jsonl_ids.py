"""An id in a JSONL results file is text or a number. `true`, a list or an object was read
as the text "True" or "[1]" without a word: no one writes such an id, so no mark is saved
under one. A number reads as it always did, 1.0 as "1.0" (pandas writes whole ids so when the
column has a gap), so marks saved under those ids still match. Synthetic rows only; no test
calls an AI."""

from __future__ import annotations

import json

import pytest

from judgekeeper import table
from tests.test_front import flat, run


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    return tmp_path


def _results(folder, *odd) -> None:
    rows = [{"id": f"x{i}", "input": f"Question {i}?", "output": f"Answer {i}.",
             "verdict": "pass" if i % 2 else "fail"} for i in range(1, 41)]
    for k, value in enumerate(odd):
        rows[2 + k]["id"] = value
    (folder / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows),
                                          encoding="utf-8")


@pytest.mark.parametrize("odd", [True, False, [1], {"n": 1}])
def test_an_id_that_is_not_text_or_a_number_is_said_by_its_line(here, capsys, odd):
    _results(here, odd)
    code, out, err = run(capsys, "results.jsonl", "--no-browser", "--port", "0")
    said = flat(out + err)
    assert code == 2, said
    assert "results.jsonl: line 3: the id is not text or a number" in said, said
    assert "Answers:" not in said, said
    assert "Next: fix what the line above says, then run" in said, said


@pytest.mark.parametrize("fine", [7, "x3", None, "", 1.5, 1.0])
def test_text_a_number_or_no_id_is_read_as_before(here, fine):
    _results(here, fine)
    rows = table.read_table(here / "results.jsonl")
    assert len(rows) == 40 and rows[2]["id"] == fine


def test_ids_written_as_1_0_and_1_5_keep_the_ids_they_had(here, capsys):
    """A guard: these files work today, and the ids they read as are the ones marks keep."""
    _results(here, 1.0, 1.5, 2)
    rows = table.read_table(here / "results.jsonl")
    assert [table.sheet_id(r["id"]) for r in rows[2:5]] == ["1.0", "1.5", "2"]
    _, out, err = run(capsys, "results.jsonl", "--no-browser", "--port", "0")
    assert "Answers: 40 answers" in flat(out), flat(out + err)
    assert "not text" not in out + err

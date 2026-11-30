"""New answers that come with other grades from the same LLM-as-a-judge (the same judge_model,
graded again): they wait until a check, as said, but nothing says the LLM-as-a-judge changed:
its grades did. Synthetic rows only; no test calls an AI."""

from __future__ import annotations

import json
import os
import time

from judgekeeper import background
from judgekeeper.start_label import StartSession, Workspace
from tests.test_front import flat, run
from tests.test_regrade_files import _row, _write

COLUMNS = ("input", "output", "verdict", "judge_model")


def test_new_answers_from_the_same_judge_graded_again_wait_for_the_new_grades(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    rows = [_row(i, 5) | {"judge_model": "judge-a"} for i in range(60)]
    _write(tmp_path / "results.csv", rows, COLUMNS)
    run(capsys, "--no-browser", "--port", "0")
    ws = Workspace(tmp_path)
    session = StartSession(ws)
    pool = {r["id"]: r for r in map(json.loads, ws.pool.read_text(encoding="utf-8").splitlines())}
    for item in session.items:
        session.update({"id": item["id"], "seconds": 5,
                        "label": "fail" if "BAD" in pool[item["id"]]["output"] else "pass"})
    run(capsys, "--no-browser", "--port", "0")
    again = [dict(r) for r in rows]
    for r in again[:3]:  # the same judge, other grades on three marked answers
        r["verdict"] = {"pass": "fail", "fail": "pass"}[r["verdict"]]
    _write(tmp_path / "results.csv",
           again + [_row(i, 5) | {"judge_model": "judge-a"} for i in range(60, 69)], COLUMNS)
    later = time.time() + 2
    os.utime(tmp_path / "results.csv", (later, later))
    _, out, err = run(capsys, "--no-browser", "--port", "0")
    said = flat(out + err)
    background.stop(tmp_path / ".judgekeeper")
    assert ("9 new answers came with changed grades, so they wait until the new grades are "
            "checked.") in said, said
    assert said.endswith("Next: run `judgekeeper check` to check the new grades on your "
                         "marks."), said
    assert "changed LLM-as-a-judge" not in said, said

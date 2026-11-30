"""Picks left out (none for a run, or one that is not a step of it) are fixed in the picks, not
by marking or labelling more runs. With every number given, the Next line said "change your
agent-as-a-judge"; with a Label Studio export it always said "label more runs in Label Studio",
even with every run labelled. Synthetic data only."""

from __future__ import annotations

import json

from judgekeeper import steps
from tests.test_steps import (
    annotation,
    people_first,
    prediction,
    project,
    reviewer_first,
    run,
    save,
    task,
)
from tests.test_steps_marks import MARKS, marked_project
from tests.test_steps_recheck import here, write_picks  # noqa: F401

FIX_FILE = ("Next: some runs have no pick from your agent-as-a-judge, or a pick that is not a "
            "step of the run: fix them in {picks} and run `judgekeeper steps {runs} "
            "--reviewer {picks}`.")
FIX_EXPORT = ("Next: some runs have no pick from your agent-as-a-judge, or a pick that is not "
              "a step of the run: fix its predictions in Label Studio, export again and run "
              "`judgekeeper steps export.json`.")


def _last(out: str) -> str:
    return " ".join(out.rstrip().split("\n\n")[-1].split())


def test_a_pick_that_is_not_a_step_with_every_number_given_says_fix_the_picks(here):  # noqa: F811
    marked_project(here)
    write_picks(here, "g.jsonl", lambda i: 99 if i == 2 else reviewer_first(i))
    lines, _ = steps.numbers_from_marks(here / "runs.jsonl", here / MARKS, here / "g.jsonl")
    assert "  Left out: 0 with no pick from this agent-as-a-judge, 1 with a pick that is not a " \
           "step of the run." in lines, lines
    assert not any("Too few" in x for x in lines), lines
    assert lines[-1] == FIX_FILE.format(picks="g.jsonl", runs="runs.jsonl"), lines


def test_an_export_with_picks_missing_from_the_picks_file_says_fix_them(here, capsys):  # noqa: F811
    save(here, project())
    (here / "few.jsonl").write_text("".join(
        json.dumps({"id": f"r{i}", "first_wrong_step": reviewer_first(i), "model": "rv"}) + "\n"
        for i in range(14)), encoding="utf-8")
    code, out, err = run(capsys, "steps", "export.json", "--reviewer", "few.jsonl")
    assert code == 3, out + err
    assert "26 with no pick" in out, out
    assert _last(out) == FIX_FILE.format(picks="few.jsonl", runs="export.json"), out


def test_an_export_with_predictions_missing_says_fix_its_predictions(here, capsys):  # noqa: F811
    tasks = project()
    for t in tasks[::2]:
        t["predictions"] = []
    save(here, tasks)
    code, out, err = run(capsys, "steps", "export.json")
    assert code == 3, out
    assert "20 with no pick" in out, out + err
    assert _last(out) == FIX_EXPORT, out


def test_an_export_with_picks_that_are_not_steps_says_fix_its_predictions(here, capsys):  # noqa: F811
    tasks = project()
    for t in tasks[:18]:
        t["predictions"] = [prediction("reviewer-a", 99)]
    save(here, tasks)
    code, out, err = run(capsys, "steps", "export.json")
    assert code == 0, out
    assert "18 with a pick that is not a step" in out, out + err
    assert _last(out) == FIX_EXPORT, out


def test_an_export_with_runs_left_to_label_still_says_label_more(here, capsys):  # noqa: F811
    tasks = [task(i, [annotation(2, people_first(i))] if i < 10 else [],
                  [prediction("reviewer-a", reviewer_first(i))], run_id=f"r{i}")
             for i in range(40)]
    for t in tasks[:4]:
        t["predictions"] = []
    save(here, tasks)
    code, out, err = run(capsys, "steps", "export.json")
    assert code == 3, out + err
    assert _last(out).startswith("Next: label more runs in Label Studio"), out

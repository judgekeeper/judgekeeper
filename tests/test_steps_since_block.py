"""The "Since the last check" block of `judgekeeper steps` says only what is so. A name is
taken as a rename of one that was in the last check, never of an older one; numbers that did
not move are said once; fewer or more runs compared say so; "could be chance" needs a number
on both sides; picks that move from a Label Studio export to a picks file are no rename.
No number was wrong before. Synthetic data only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from judgekeeper import steps
from tests.test_steps import project, reviewer_first, run, save
from tests.test_steps_marks import MARKS, marked_project

CHANCE = "  A change smaller than the ranges above could be chance."


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(steps, "utc_now", lambda: "2026-11-29T10:00:00Z")  # one second
    marked_project(tmp_path)
    return tmp_path


def picks(here: Path, name: str, models, n: int = 40, pick=reviewer_first) -> str:
    (here / name).write_text("".join(
        json.dumps({"id": f"r{i}", "first_wrong_step": pick(i), "model": m}) + "\n"
        for m in models for i in range(n)), encoding="utf-8")
    return name


def check(here: Path, name: str, model: str | None = None) -> list[str]:
    lines, _ = steps.numbers_from_marks(here / "runs.jsonl", here / MARKS, here / name, model)
    return lines


def since(lines: list[str], who: str) -> list[str]:
    """`who`'s "Since the last check" block, [] when it has none."""
    at = next(k for k, x in enumerate(lines) if x.startswith(f'Agent-as-a-judge "{who}"'))
    end = next((k for k in range(at + 1, len(lines)) if lines[k].startswith(
        ("Agent-as-a-judge ", "Saved in")) or not lines[k]), len(lines))
    block = lines[at:end]
    start = next((k for k, x in enumerate(block) if x.startswith("Since the last check")), None)
    return [] if start is None else block[start:]


def test_a_new_name_beside_a_renamed_one_is_no_rename(here):
    check(here, picks(here, "a.jsonl", ["judge-A"]))
    check(here, picks(here, "b.jsonl", ["judge-B"]))  # judge-A renamed: compared with it
    lines = check(here, picks(here, "bc.jsonl", ["judge-B", "judge-C"]), "judge-C")
    assert since(lines, "judge-C") == [], lines
    assert not any('then "judge-A"' in x for x in lines), lines


def test_a_rename_right_after_another_one_in_the_same_second_says_then(here):
    check(here, picks(here, "a.jsonl", ["judge-A"]))
    check(here, picks(here, "b.jsonl", ["judge-B"], pick=lambda i: 0))
    lines = check(here, picks(here, "c.jsonl", ["judge-C"]))
    assert since(lines, "judge-C")[:1] == [
        'Since the last check (then "judge-B"), on the same marks:'], lines


def test_numbers_that_did_not_move_are_said_once(here):
    name = picks(here, "ab.jsonl", ["judge-A", "judge-B"])
    check(here, name)
    check(here, name, "judge-A")
    lines = check(here, name)
    assert since(lines, "judge-B") == [
        "Since the last check, on the same marks, no number changed."], lines
    assert not any(" -> " in x for x in lines), lines


def test_fewer_runs_compared_say_so(here):
    check(here, picks(here, "a.jsonl", ["judge-A"]))
    lines = check(here, picks(here, "a32.jsonl", ["judge-A"], n=32))
    block = since(lines, "judge-A")
    assert block[:2] == ["Since the last check, on the same marks:",
                         "  Runs compared: 40 -> 32."], lines


def test_too_few_now_is_never_called_a_change_that_could_be_chance(here):
    check(here, picks(here, "a.jsonl", ["judge-A"]))
    lines = check(here, picks(here, "a6.jsonl", ["judge-A"], n=6))
    block = since(lines, "judge-A")
    assert block and all(x.endswith("-> too few.") for x in block[2:]), lines
    assert CHANCE not in lines, lines


def test_a_picks_file_after_the_exports_own_picks_is_no_rename(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    save(tmp_path, project(model="judge-LS"))
    assert run(capsys, "steps", "export.json")[0] == 0
    (tmp_path / "picks.jsonl").write_text("".join(
        json.dumps({"id": f"r{i}", "first_wrong_step": 0, "model": "judge-A"}) + "\n"
        for i in range(40)), encoding="utf-8")
    code, out, err = run(capsys, "steps", "export.json", "--reviewer", "picks.jsonl")
    assert code == 0, out
    assert 'then "judge-LS"' not in out, out + err
    assert "Since the last check" not in out, out

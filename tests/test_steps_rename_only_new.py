"""A name that was in the last check is compared with its own numbers, never taken as a
rename of a name that left the picks file. Two agent-as-a-judges checked together, then
one of them alone with the same picks, said the one left was "then" the other and showed a
move that did not happen. Synthetic data only."""

from __future__ import annotations

import json
from pathlib import Path

from tests.test_steps import reviewer_first
from tests.test_steps_recheck import better
from tests.test_steps_since_block import check, here, since  # noqa: F401

SAME = "Since the last check, on the same marks, no number changed."


def picks(here: Path, name: str, by_model: dict, n: int = 40) -> str:  # noqa: F811
    (here / name).write_text("".join(
        json.dumps({"id": f"r{i}", "first_wrong_step": pick(i), "model": m}) + "\n"
        for m, pick in by_model.items() for i in range(n)), encoding="utf-8")
    return name


def test_a_name_in_the_last_check_keeps_its_own_numbers(here):  # noqa: F811
    check(here, picks(here, "both.jsonl", {"agent-v2": better, "agent-v3": reviewer_first}))
    lines = check(here, picks(here, "v2.jsonl", {"agent-v2": better}))
    assert since(lines, "agent-v2") == [SAME], lines
    assert not any("then " in x or " -> " in x for x in lines), lines


def test_the_other_name_kept_alone_keeps_its_own_numbers_too(here):  # noqa: F811
    check(here, picks(here, "both.jsonl", {"agent-v2": better, "agent-v3": reviewer_first}))
    lines = check(here, picks(here, "v3.jsonl", {"agent-v3": reviewer_first}))
    assert since(lines, "agent-v3") == [SAME], lines
    assert not any("then " in x or " -> " in x for x in lines), lines


def test_a_new_name_beside_one_kept_is_a_rename_of_the_one_that_left(here):  # noqa: F811
    check(here, picks(here, "both.jsonl", {"agent-v2": better, "agent-v3": reviewer_first}))
    lines = check(here, picks(here, "v2v9.jsonl", {"agent-v2": better,
                                                   "agent-v9": reviewer_first}))
    assert since(lines, "agent-v2") == [SAME], lines
    assert since(lines, "agent-v9") == [
        SAME.replace("check,", 'check (then "agent-v3"),')], lines


def test_a_real_rename_still_says_then(here):  # noqa: F811
    check(here, picks(here, "v2.jsonl", {"agent-v2": reviewer_first}))
    lines = check(here, picks(here, "v9.jsonl", {"agent-v9": better}))
    block = since(lines, "agent-v9")
    assert block[:1] == ['Since the last check (then "agent-v2"), on the same marks:'], lines
    assert any(" -> " in x for x in block), lines


def test_looking_again_at_one_name_still_says_nothing_new(here):  # noqa: F811
    name = picks(here, "v2.jsonl", {"agent-v2": better})
    check(here, name)
    lines = check(here, name)
    assert since(lines, "agent-v2") == [], lines

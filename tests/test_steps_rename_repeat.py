"""A check run again with nothing changed says the same "Since the last check" lines as the
run before it, a rename's too. After a rename (`then "agent-v2"`), the same command again
said nothing under the new name. Synthetic data only."""

from __future__ import annotations

import json

from tests.test_steps import reviewer_first
from tests.test_steps_recheck import better
from tests.test_steps_rename_only_new import SAME, picks
from tests.test_steps_since_block import check, here, since  # noqa: F401


def test_a_rename_run_again_says_the_same_lines(here):  # noqa: F811
    check(here, picks(here, "v2.jsonl", {"agent-v2": reviewer_first}))
    name = picks(here, "v9.jsonl", {"agent-v9": better})
    first = since(check(here, name), "agent-v9")
    assert first[:1] == ['Since the last check (then "agent-v2"), on the same marks:'], first
    again = check(here, name)
    assert since(again, "agent-v9") == first, again
    assert since(check(here, name), "agent-v9") == first


def test_a_rename_beside_a_kept_name_run_again_says_the_same_lines(here):  # noqa: F811
    check(here, picks(here, "both.jsonl", {"agent-v2": better, "agent-v3": reviewer_first}))
    name = picks(here, "v2v9.jsonl", {"agent-v2": better, "agent-v9": reviewer_first})
    check(here, name)
    lines = check(here, name)
    assert since(lines, "agent-v2") == [SAME], lines
    assert since(lines, "agent-v9") == [SAME.replace("check,", 'check (then "agent-v3"),')], lines


def test_a_second_rename_run_again_names_the_one_before_it(here):  # noqa: F811
    check(here, picks(here, "a.jsonl", {"judge-A": reviewer_first}))
    check(here, picks(here, "b.jsonl", {"judge-B": better}))
    name = picks(here, "c.jsonl", {"judge-C": reviewer_first})
    first = since(check(here, name), "judge-C")
    assert first[:1] == ['Since the last check (then "judge-B"), on the same marks:'], first
    assert since(check(here, name), "judge-C") == first


def test_a_renamed_judge_with_new_picks_is_compared_with_its_own_numbers(here):  # noqa: F811
    check(here, picks(here, "v2.jsonl", {"agent-v2": reviewer_first}))
    check(here, picks(here, "v9.jsonl", {"agent-v9": better}))
    lines = check(here, picks(here, "v9b.jsonl", {"agent-v9": reviewer_first}))
    block = since(lines, "agent-v9")
    assert block[:1] == ["Since the last check, on the same marks:"], lines


def _without_compared_with(folder) -> None:
    """result.json as judgekeeper 1.5.0 wrote it: no `compared_with`."""
    path = folder / ".judgekeeper" / "steps" / "result.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for r in data["reviewers"]:
        r.pop("compared_with", None)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_a_result_from_1_5_0_reads_with_no_wrong_block(here):  # noqa: F811
    check(here, picks(here, "v2.jsonl", {"agent-v2": reviewer_first}))
    name = picks(here, "v9.jsonl", {"agent-v9": better})
    check(here, name)
    _without_compared_with(here)
    lines = check(here, name)
    assert since(lines, "agent-v9") == [], lines  # as 1.5.0 said it: no lines, none wrong
    assert since(check(here, name), "agent-v9") == [], lines


def test_a_compared_with_name_no_longer_kept_gives_no_block(here):  # noqa: F811
    check(here, picks(here, "v2.jsonl", {"agent-v2": reviewer_first}))
    name = picks(here, "v9.jsonl", {"agent-v9": better})
    check(here, name)
    path = here / ".judgekeeper" / "steps" / "result.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["reviewers"][0]["compared_with"] = "agent-gone"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert since(check(here, name), "agent-v9") == []

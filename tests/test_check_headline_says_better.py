"""`check`'s first line said only "no drop bigger than 20 percentage points" while its table
said Better for a group (or both). It now says the group that rose, or "better" when both
did. The outcome (and the exit code) is the same."""

import pytest

from judgekeeper import check

N = 30
NO_DROP = ("Compared with before: no drop bigger than 20 percentage points for your new "
           "LLM-as-a-judge")


def _groups(passed: tuple[int, int], failed: tuple[int, int]) -> dict:
    """N marks of each kind; `passed`/`failed`: how many of them the old and the new judge got
    right."""
    def right(word, other, k, n):
        return {f"{k}{i}": word if i < n else other for i in range(N)}
    return check.groups(right("pass", "pass", "a", N) | right("fail", "fail", "b", N),
                        right("pass", "fail", "a", passed[0]) | right("fail", "pass", "b", failed[0]),
                        right("pass", "fail", "a", passed[1]) | right("fail", "pass", "b", failed[1]))


@pytest.mark.parametrize(("passed", "failed", "side"), [
    ((15, 29), (25, 25), "passed"), ((25, 25), (15, 29), "failed")])
def test_a_group_that_rose_is_said_beside_no_drop(passed, failed, side):
    g = _groups(passed, failed)
    assert check.outcome(g) == "no_drop"
    assert [x for x in check.table_lines(g) if x.endswith("Better")], check.table_lines(g)
    assert check.result_line(g) == f"{NO_DROP}, and it agrees with you more on the answers you {side}."


def test_both_groups_that_rose_say_better():
    g = _groups((15, 29), (15, 29))
    assert check.outcome(g) == "no_drop"
    assert check.result_line(g) == "Compared with before: better. Your new LLM-as-a-judge agrees with you more."


def test_no_group_that_rose_says_no_drop_as_before():
    assert check.result_line(_groups((25, 25), (25, 25))) == NO_DROP + "."

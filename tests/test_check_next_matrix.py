"""What `check` says after it compares a new LLM-as-a-judge, in every cell found: the result
before (good enough, needs work, too early to tell, or no result yet: too few marks) × the
result after × the direction (better or no big drop, not sure, worse with exit 0, worse with
exit 1). `check` said "Next: nothing to do" while the result needed work or was too early,
asked for marks or new questions where the plain run sent the person to `fix`, and said no
result line when the result stayed too early. Now, once it takes on the new LLM-as-a-judge,
it says the result when it changed or is not good enough yet, and the plain run's own Next
(front.result_next), so the two never disagree. Two kinds of cell differ on purpose:
- worse (held: the new LLM-as-a-judge is not taken on, the eval still runs it): "go back"
  stays, with no result line (the result is the old one's, unchanged);
- no result yet: the plain run opens the marking page itself and says to mark on it; `check`
  opens none, so it names `mark` for the same step.
Each cell's settings were found by running every mix in tests/check_cells.py; no cell for
"too early" to "needs work", or between no result and a result, turned up. Synthetic
promptfoo runs only; no test calls an AI."""

from __future__ import annotations

import pytest

from tests.check_cells import cell

WORDS = {"good enough": "your LLM-as-a-judge is good enough to use.",
         "needs work": "your LLM-as-a-judge needs work.",
         "too early": "too early to tell.", "no result": "too early to tell."}
GO_BACK = "Next: go back to your old LLM-as-a-judge, or try another change and run "
MARK = "Next: run `judgekeeper mark` to mark more answers."
ON_THE_PAGE = 'Next: mark answers on the page until a "See the numbers so far" link appears'

# before, after, direction, cell settings (P, F, old and new judge's wrong passes and fails,
# marks on each kind or all), a results file given to `check`
CELLS = [
    ('good enough', 'good enough', 'better', (24, 24, 0, 3, 0, 0, None, None), False),
    ('good enough', 'good enough', 'not sure', (24, 24, 1, 2, 1, 4, None, None), False),
    ('good enough', 'good enough', 'worse exit 0', (24, 24, 0, 0, 0, 3, None, None), False),
    ('good enough', 'good enough', 'worse exit 1', (24, 24, 0, 0, 0, 6, None, None), False),
    ('good enough', 'needs work', 'better', (24, 24, 1, 4, 1, 5, None, None), False),
    ('good enough', 'needs work', 'not sure', (24, 24, 2, 4, 4, 5, None, None), False),
    ('good enough', 'too early', 'better', (48, 32, 0, 0, 3, 0, 30, 22), False),
    ('needs work', 'good enough', 'better', (24, 24, 0, 6, 0, 0, None, None), False),
    ('needs work', 'good enough', 'not sure', (24, 24, 2, 5, 4, 1, None, None), False),
    ('needs work', 'needs work', 'better', (24, 24, 0, 10, 0, 6, None, None), False),
    ('needs work', 'needs work', 'not sure', (24, 24, 1, 5, 1, 7, None, None), False),
    ('needs work', 'needs work', 'worse exit 0', (24, 24, 0, 6, 0, 10, None, None), False),
    ('needs work', 'needs work', 'worse exit 1', (24, 24, 0, 6, 0, 14, None, None), False),
    ('needs work', 'too early', 'better', (24, 24, 6, 6, 0, 3, 30, 22), False),
    ('needs work', 'too early', 'not sure', (30, 30, 10, 3, 0, 6, 30, 22), False),
    ('too early', 'good enough', 'better', (24, 24, 3, 0, 0, 0, 30, 22), False),
    ('too early', 'too early', 'better', (24, 24, 3, 3, 0, 3, 30, 22), False),
    ('too early', 'too early', 'not sure', (30, 30, 3, 3, 0, 6, 30, 22), False),
    ('too early', 'too early', 'worse exit 0', (24, 24, 3, 0, 0, 3, 30, 22), False),
    ('too early', 'too early', 'worse exit 1', (24, 24, 3, 0, 0, 6, 30, 22), False),
    ('no result', 'no result', 'better', (24, 24, 0, 3, 0, 0, 22, 15), False),
    ('no result', 'no result', 'not sure', (24, 24, 0, 0, 0, 3, 22, 15), False),
    ('no result', 'no result', 'worse exit 0', (24, 24, 0, 0, 3, 0, 22, 15), False),
    ('no result', 'no result', 'worse exit 1', (24, 24, 0, 0, 0, 6, 22, 15), False),
    ('good enough', 'good enough', 'better', (24, 24, 0, 3, 0, 0, None, None), True),
    ('needs work', 'needs work', 'better', (24, 24, 0, 10, 0, 6, None, None), True),
    ('needs work', 'needs work', 'not sure', (24, 24, 1, 5, 1, 7, None, None), True),
    ('too early', 'too early', 'better', (24, 24, 3, 3, 0, 3, 30, 22), True),
    ('no result', 'no result', 'better', (24, 24, 0, 3, 0, 0, 22, 15), True),
    ('needs work', 'needs work', 'worse exit 1', (24, 24, 0, 6, 0, 14, None, None), True),
]


def _direction(r: dict) -> str:
    said = r["compared"] or ""
    if said.startswith("worse") or said.startswith("not sure") and r["exit"] == 1:
        return f"worse exit {r['exit']}"
    return "not sure" if said.startswith("not sure") else "better"


@pytest.mark.parametrize("before, after, direction, settings, given", CELLS,
                         ids=[f"{b} to {a}, {d}{', file' if g else ''}"
                              for b, a, d, _, g in CELLS])
def test_check_says_the_result_and_the_plain_runs_next(tmp_path, monkeypatch, before, after,
                                                       direction, settings, given):
    monkeypatch.chdir(tmp_path)
    r = cell(tmp_path, *settings, given=given)
    assert (r["before"], r["after"], _direction(r)) == (before, after, direction), r["check"]
    assert r["exit"] == (1 if direction == "worse exit 1" else 0), r["check"]
    if direction.startswith("worse"):  # held: the old LLM-as-a-judge's result, unchanged
        assert r["check_next"].startswith(GO_BACK), r["check"]
        assert r["result_line"] is None, r["check"]
        return
    if after != before or after != "good enough":
        assert r["result_line"] == f"Your result is now: {WORDS[after]}", r["check"]
    else:
        assert r["result_line"] is None, r["check"]
    if after == "no result":  # the plain run opens the page itself; check names it
        assert r["check_next"] == MARK, r["check"]
        assert r["plain_next"].startswith(ON_THE_PAGE), r["plain"]
    else:
        assert r["check_next"] == r["plain_next"], (r["check"], r["plain"])
    if after != "good enough":
        assert "nothing to do" not in r["check_next"], r["check"]

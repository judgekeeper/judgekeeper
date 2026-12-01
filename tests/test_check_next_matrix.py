"""What `check` says after it compares a new LLM-as-a-judge, in every cell found: the result
before (good enough, needs work, too early to tell, or no result yet: too few marks) × the
result after × the direction (better or no big drop, not sure, worse with exit 0, worse with
exit 1). `check` said "Next: nothing to do" while the result needed work or was too early,
asked for marks or new questions where the plain run sent the person to `fix`, and said no
result line when the result stayed too early. Now, once it takes on the new LLM-as-a-judge,
it says the result when it changed or is not good enough yet, and the plain run's own Next
(front.result_next), so the two never disagree. Three kinds of cell differ on purpose:
- worse (held: the new LLM-as-a-judge is not taken on, the eval still runs it): "go back"
  stays, with no result line (the result is the old one's, unchanged);
- no result yet: the plain run opens the marking page itself and says to mark on it; `check`
  opens none, so it names `mark` for the same step;
- "can't tell yet" (too few of the marked answers graded in the new results): nothing is
  taken on, and `check` ends with the steps to grade them (exit 3).
New results that cover only some of the marked answers made `check` ask for more marks or
more questions, or to grade the marked answers again, while the plain run said to grade all
the answers (the marks wait for those grades); with new answers, "nothing to do" while the
plain run said to mark them.
Each cell's settings were found by running every mix in tests/check_cells.py; no cell for
"too early" to "needs work", or from no result to a result, turned up. Synthetic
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
# marks on each kind or all), a results file given to `check`, and how much of the answers
# the new results cover (check_cells.COVER: all; only some, the rest left out; the rest with
# no grade, so marks wait for the new LLM-as-a-judge's grades; new answers too) and share
CELLS = [
    ('good enough', 'good enough', 'better', (24, 24, 0, 3, 0, 0, None, None), False, 'all', 100),
    ('good enough', 'good enough', 'not sure', (24, 24, 1, 2, 1, 4, None, None), False, 'all', 100),
    ('good enough', 'good enough', 'worse exit 0', (24, 24, 0, 0, 0, 3, None, None), False, 'all', 100),
    ('good enough', 'good enough', 'worse exit 1', (24, 24, 0, 0, 0, 6, None, None), False, 'all', 100),
    ('good enough', 'needs work', 'better', (24, 24, 1, 4, 1, 5, None, None), False, 'all', 100),
    ('good enough', 'needs work', 'not sure', (24, 24, 2, 4, 4, 5, None, None), False, 'all', 100),
    ('good enough', 'too early', 'better', (48, 32, 0, 0, 3, 0, 30, 22), False, 'all', 100),
    ('needs work', 'good enough', 'better', (24, 24, 0, 6, 0, 0, None, None), False, 'all', 100),
    ('needs work', 'good enough', 'not sure', (24, 24, 2, 5, 4, 1, None, None), False, 'all', 100),
    ('needs work', 'needs work', 'better', (24, 24, 0, 10, 0, 6, None, None), False, 'all', 100),
    ('needs work', 'needs work', 'not sure', (24, 24, 1, 5, 1, 7, None, None), False, 'all', 100),
    ('needs work', 'needs work', 'worse exit 0', (24, 24, 0, 6, 0, 10, None, None), False, 'all', 100),
    ('needs work', 'needs work', 'worse exit 1', (24, 24, 0, 6, 0, 14, None, None), False, 'all', 100),
    ('needs work', 'too early', 'better', (24, 24, 6, 6, 0, 3, 30, 22), False, 'all', 100),
    ('needs work', 'too early', 'not sure', (30, 30, 10, 3, 0, 6, 30, 22), False, 'all', 100),
    ('too early', 'good enough', 'better', (24, 24, 3, 0, 0, 0, 30, 22), False, 'all', 100),
    ('too early', 'too early', 'better', (24, 24, 3, 3, 0, 3, 30, 22), False, 'all', 100),
    ('too early', 'too early', 'not sure', (30, 30, 3, 3, 0, 6, 30, 22), False, 'all', 100),
    ('too early', 'too early', 'worse exit 0', (24, 24, 3, 0, 0, 3, 30, 22), False, 'all', 100),
    ('too early', 'too early', 'worse exit 1', (24, 24, 3, 0, 0, 6, 30, 22), False, 'all', 100),
    ('no result', 'no result', 'better', (24, 24, 0, 3, 0, 0, 22, 15), False, 'all', 100),
    ('no result', 'no result', 'not sure', (24, 24, 0, 0, 0, 3, 22, 15), False, 'all', 100),
    ('no result', 'no result', 'worse exit 0', (24, 24, 0, 0, 3, 0, 22, 15), False, 'all', 100),
    ('no result', 'no result', 'worse exit 1', (24, 24, 0, 0, 0, 6, 22, 15), False, 'all', 100),
    ('good enough', 'good enough', 'better', (24, 24, 0, 3, 0, 0, None, None), True, 'all', 100),
    ('needs work', 'needs work', 'better', (24, 24, 0, 10, 0, 6, None, None), True, 'all', 100),
    ('needs work', 'needs work', 'not sure', (24, 24, 1, 5, 1, 7, None, None), True, 'all', 100),
    ('too early', 'too early', 'better', (24, 24, 3, 3, 0, 3, 30, 22), True, 'all', 100),
    ('no result', 'no result', 'better', (24, 24, 0, 3, 0, 0, 22, 15), True, 'all', 100),
    ('needs work', 'needs work', 'worse exit 1', (24, 24, 0, 6, 0, 14, None, None), True, 'all', 100),
    ('good enough', 'good enough', 'better', (30, 30, 3, 3, 0, 0, None, None), False, 'new answers', 50),
    ('good enough', 'good enough', 'worse exit 0', (30, 30, 0, 0, 3, 3, None, None), False, 'new answers', 50),
    ('good enough', 'good enough', 'worse exit 1', (30, 30, 0, 0, 0, 8, None, None), False, 'new answers', 50),
    ('good enough', 'too early', 'better', (48, 32, 0, 0, 3, 0, 30, 22), True, 'new answers', 50),
    ('needs work', 'good enough', 'better', (30, 30, 0, 8, 0, 0, None, None), False, 'new answers', 50),
    ('needs work', 'needs work', 'better', (30, 30, 8, 8, 0, 8, None, None), False, 'new answers', 50),
    ('needs work', 'needs work', 'worse exit 0', (30, 30, 0, 8, 3, 3, None, None), False, 'new answers', 50),
    ('needs work', 'needs work', 'worse exit 1', (30, 30, 0, 8, 8, 0, None, None), False, 'new answers', 50),
    ('too early', 'good enough', 'better', (30, 30, 3, 3, 0, 0, 30, 22), False, 'new answers', 50),
    ('too early', 'too early', 'better', (30, 30, 8, 3, 0, 3, 30, 22), False, 'new answers', 50),
    ('too early', 'too early', 'worse exit 0', (30, 30, 3, 0, 0, 3, 30, 22), False, 'new answers', 50),
    ('too early', 'too early', 'worse exit 1', (30, 30, 3, 0, 3, 8, 30, 22), False, 'new answers', 50),
    ('no result', 'no result', 'better', (30, 30, 0, 8, 0, 0, 22, 15), False, 'new answers', 50),
    ('no result', 'no result', 'not sure', (30, 30, 3, 0, 0, 3, 22, 15), False, 'new answers', 50),
    ('no result', 'no result', 'worse exit 0', (30, 30, 0, 0, 3, 3, 22, 15), False, 'new answers', 50),
    ('no result', 'no result', 'worse exit 1', (30, 30, 0, 0, 0, 8, 22, 15), False, 'new answers', 50),
    ('good enough', 'good enough', 'better', (30, 30, 3, 3, 0, 0, None, None), False, 'no grade', 75),
    ('good enough', 'good enough', "can't tell", (30, 30, 0, 0, 0, 8, 30, 22), False, 'no grade', 50),
    ('good enough', 'good enough', 'worse exit 0', (30, 30, 0, 0, 3, 3, None, None), False, 'no grade', 75),
    ('good enough', 'good enough', 'worse exit 1', (30, 30, 0, 0, 0, 8, None, None), False, 'no grade', 50),
    ('good enough', 'too early', 'better', (48, 32, 8, 0, 0, 0, None, None), False, 'no grade', 50),
    ('good enough', 'too early', 'not sure', (48, 32, 8, 0, 3, 3, None, None), False, 'no grade', 50),
    ('good enough', 'no result', 'better', (30, 30, 3, 3, 0, 0, None, None), False, 'no grade', 50),
    ('good enough', 'no result', 'not sure', (30, 30, 0, 0, 3, 3, None, None), False, 'no grade', 50),
    ('needs work', 'good enough', 'better', (30, 30, 8, 8, 0, 0, None, None), False, 'no grade', 75),
    ('needs work', 'needs work', 'worse exit 0', (30, 30, 0, 8, 3, 3, None, None), False, 'no grade', 75),
    ('needs work', 'needs work', 'worse exit 1', (30, 30, 0, 8, 8, 0, None, None), False, 'no grade', 50),
    ('needs work', 'too early', 'better', (30, 30, 8, 8, 0, 8, None, None), False, 'no grade', 75),
    ('needs work', 'no result', 'better', (30, 30, 0, 8, 0, 0, None, None), False, 'no grade', 50),
    ('needs work', 'no result', 'not sure', (30, 30, 0, 8, 3, 3, None, None), False, 'no grade', 50),
    ('too early', 'good enough', 'better', (30, 30, 3, 3, 0, 0, 30, 22), False, 'no grade', 75),
    ('too early', 'too early', 'better', (30, 30, 8, 8, 0, 8, 30, 22), False, 'no grade', 75),
    ('too early', 'too early', "can't tell", (30, 30, 3, 0, 0, 3, 30, 22), False, 'no grade', 50),
    ('too early', 'too early', 'worse exit 0', (30, 30, 3, 0, 0, 3, 30, 22), False, 'no grade', 75),
    ('too early', 'too early', 'worse exit 1', (30, 30, 3, 0, 3, 8, 30, 22), False, 'no grade', 75),
    ('too early', 'no result', 'better', (30, 30, 8, 0, 0, 0, 30, 22), False, 'no grade', 75),
    ('too early', 'no result', 'not sure', (48, 32, 3, 3, 0, 8, 30, 22), False, 'no grade', 75),
    ('no result', 'no result', 'better', (30, 30, 0, 8, 0, 0, 30, 22), False, 'no grade', 75),
    ('no result', 'no result', "can't tell", (30, 30, 0, 0, 0, 8, 22, 15), False, 'no grade', 50),
    ('no result', 'no result', 'not sure', (48, 32, 0, 3, 3, 0, 30, 22), False, 'no grade', 75),
    ('no result', 'no result', 'worse exit 0', (30, 30, 0, 3, 3, 0, 30, 22), False, 'no grade', 75),
    ('no result', 'no result', 'worse exit 1', (30, 30, 0, 3, 8, 3, 30, 22), False, 'no grade', 75),
    ('good enough', 'good enough', 'better', (30, 30, 3, 3, 0, 0, None, None), False, 'some', 75),
    ('good enough', 'good enough', "can't tell", (30, 30, 0, 0, 0, 8, None, None), False, 'some', 30),
    ('good enough', 'good enough', 'worse exit 0', (30, 30, 0, 0, 3, 3, None, None), False, 'some', 75),
    ('good enough', 'good enough', 'worse exit 1', (30, 30, 0, 0, 0, 8, None, None), False, 'some', 50),
    ('good enough', 'too early', 'better', (48, 32, 8, 0, 0, 0, None, None), False, 'some', 50),
    ('good enough', 'too early', 'not sure', (48, 32, 8, 0, 3, 3, None, None), False, 'some', 50),
    ('good enough', 'no result', 'better', (30, 30, 3, 3, 0, 0, None, None), False, 'some', 50),
    ('good enough', 'no result', 'not sure', (30, 30, 0, 0, 3, 3, None, None), False, 'some', 50),
    ('needs work', 'good enough', 'better', (30, 30, 8, 8, 0, 0, None, None), False, 'some', 75),
    ('needs work', 'needs work', "can't tell", (30, 30, 0, 8, 0, 0, None, None), False, 'some', 30),
    ('needs work', 'needs work', 'worse exit 0', (30, 30, 0, 8, 3, 3, None, None), False, 'some', 75),
    ('needs work', 'needs work', 'worse exit 1', (30, 30, 0, 8, 8, 0, None, None), False, 'some', 50),
    ('needs work', 'too early', 'better', (30, 30, 8, 8, 0, 8, None, None), False, 'some', 75),
    ('needs work', 'no result', 'better', (30, 30, 0, 8, 0, 0, None, None), False, 'some', 50),
    ('needs work', 'no result', 'not sure', (30, 30, 0, 8, 3, 3, None, None), False, 'some', 50),
    ('too early', 'good enough', 'better', (30, 30, 3, 3, 0, 0, 30, 22), False, 'some', 75),
    ('too early', 'too early', 'better', (30, 30, 8, 8, 0, 8, 30, 22), False, 'some', 75),
    ('too early', 'too early', "can't tell", (30, 30, 3, 0, 0, 3, 30, 22), False, 'some', 30),
    ('too early', 'too early', 'worse exit 0', (30, 30, 3, 0, 0, 3, 30, 22), False, 'some', 75),
    ('too early', 'too early', 'worse exit 1', (30, 30, 3, 0, 3, 8, 30, 22), False, 'some', 75),
    ('too early', 'no result', 'better', (30, 30, 8, 0, 0, 0, 30, 22), False, 'some', 75),
    ('too early', 'no result', 'not sure', (48, 32, 3, 3, 0, 8, 30, 22), False, 'some', 75),
    ('no result', 'no result', 'better', (30, 30, 0, 8, 0, 0, 30, 22), False, 'some', 75),
    ('no result', 'no result', "can't tell", (30, 30, 0, 0, 0, 8, 22, 15), False, 'some', 30),
    ('no result', 'no result', 'not sure', (48, 32, 0, 3, 3, 0, 30, 22), False, 'some', 75),
    ('no result', 'no result', 'worse exit 0', (30, 30, 0, 3, 3, 0, 30, 22), False, 'some', 75),
    ('no result', 'no result', 'worse exit 1', (30, 30, 0, 3, 8, 3, 30, 22), False, 'some', 75),
]


def _direction(r: dict) -> str:
    said = r["compared"] or ""
    if said.startswith("worse") or said.startswith("not sure") and r["exit"] == 1:
        return f"worse exit {r['exit']}"
    if said.startswith("can't tell"):
        return "can't tell"
    return "not sure" if said.startswith("not sure") else "better"


@pytest.mark.parametrize("before, after, direction, settings, given, cover, share", CELLS,
                         ids=[f"{b} to {a}, {d}{', file' if g else ''}, {c} {s}"
                              for b, a, d, _, g, c, s in CELLS])
def test_check_says_the_result_and_the_plain_runs_next(tmp_path, monkeypatch, before, after,
                                                       direction, settings, given, cover, share):
    monkeypatch.chdir(tmp_path)
    r = cell(tmp_path, *settings, given=given, cover=cover, share=share)
    assert (r["before"], r["after"], _direction(r)) == (before, after, direction), r["check"]
    assert r["exit"] == {"worse exit 1": 1, "can't tell": 3}.get(direction, 0), r["check"]
    if direction.startswith("worse"):  # held: the old LLM-as-a-judge's result, unchanged
        assert r["check_next"].startswith(GO_BACK), r["check"]
        assert r["result_line"] is None, r["check"]
        return
    if direction == "can't tell":  # too few of the marked answers graded: nothing taken on
        assert r["check_next"] == "Next: follow the three steps above.", r["check"]
        assert r["result_line"] is None and after == before, r["check"]
        return
    if after != before or after != "good enough":
        assert r["result_line"] == f"Your result is now: {WORDS[after]}", r["check"]
    else:
        assert r["result_line"] is None, r["check"]
    if r["plain_next"].startswith(ON_THE_PAGE):  # no result yet: the plain run opens the
        assert after == "no result" and r["check_next"] == MARK, r["check"]  # page itself
    else:
        assert r["check_next"] == r["plain_next"], (r["check"], r["plain"])
    if after != "good enough":
        assert "nothing to do" not in r["check_next"], r["check"]

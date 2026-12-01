"""`check` that takes on a new LLM-as-a-judge whose result still needs work: it said "Next:
nothing to do" (and, when the result needed work before too, no "Your result is now" line),
while the next plain run said "needs work" and sent the person to `fix`. It now says the
result and sends them to `fix`, as the plain run does. A result good enough or too early to
tell keeps its own lines. No test calls an AI."""

from __future__ import annotations

import json

import pytest

from judgekeeper.start_label import Workspace
from tests.test_check_result_now import _checked, here  # noqa: F401
from tests.test_front import assert_one_next_at_the_end

FIX_NEXT = "Next: to improve your LLM-as-a-judge's rule, run `judgekeeper fix`."


def _levels(root) -> list:
    ws = Workspace(root)
    return [json.loads(x).get("verdict_level")
            for x in ws.history_jsonl.read_text(encoding="utf-8").splitlines()] + [
        json.loads(ws.result_json.read_text(encoding="utf-8"))["verdict_level"]]


@pytest.mark.parametrize("against, changed, before", [(9, 2, "not_gate"), (7, 1, "gate")],
                         ids=["needed-work-before", "good-enough-before"])
def test_a_result_that_needs_work_after_the_check_says_so_and_sends_to_fix(
        here, capsys, against, changed, before):  # noqa: F811
    out = _checked(here, capsys, size=30, marked=60, against=against, changed=changed)
    levels = _levels(here)
    assert levels[0] == before and levels[-1] == "not_gate", levels
    assert "Compared with before: no drop bigger than 20" in out, out
    assert out.count("Your result is now: your LLM-as-a-judge needs work.\n") == 1, out
    assert assert_one_next_at_the_end(out) == FIX_NEXT, out
    assert "nothing to do" not in out, out


def test_a_results_file_given_sends_to_fix_too(here, capsys):  # noqa: F811
    out = _checked(here, capsys, 30, 60, 9, 2, "results.json")
    assert "Your result is now: your LLM-as-a-judge needs work." in out, out
    assert assert_one_next_at_the_end(out) == FIX_NEXT, out


def test_the_plain_run_after_says_the_same_next_step(here, capsys):  # noqa: F811
    from tests.test_front import run

    _checked(here, capsys, size=30, marked=60, against=9, changed=2)
    _, out, _ = run(capsys, "--no-browser", "--port", "0")
    run(capsys, "--stop")
    assert "Result: your LLM-as-a-judge needs work." in out, out
    assert assert_one_next_at_the_end(out) == FIX_NEXT, out

"""`fix` on a DeepEval run of conversations said to make one test case for each row of
marked-answers.csv (`question` the input, `answer` the actual_output). Followed, the new run
held none of the marked answers ("None of the 36 answers kept aside is in this file"): a
conversation is matched as itself. It now says to run the same conversations again (the same
scenario and turns, new grades), which works. A run of plain test cases keeps its line.
Synthetic runs only; no test calls an AI."""

from __future__ import annotations

import json

import pytest

from judgekeeper import fix
from tests.test_conversation_shown_everywhere import _marked
from tests.test_deepeval_conversation_lines import deepeval_run  # noqa: F401
from tests.test_front import flat, run

PLAIN = "make one test case for each row of"
AGAIN = "run the same conversations again"


@pytest.mark.parametrize("scenario", [True, False], ids=["scenario", "turns"])
def test_fix_says_to_run_the_same_conversations_again(deepeval_run, capsys, tmp_path,  # noqa: F811
                                                      scenario):
    deepeval_run(scenario=scenario)
    _marked(tmp_path, capsys)
    _, out, err = run(capsys, "fix")
    said = flat(out + err)
    assert AGAIN in said and "(the same scenario and turns)" in said, said
    assert PLAIN not in said and "is the actual_output" not in said, said


def test_conversations_and_test_cases_say_both(deepeval_run, capsys, tmp_path):  # noqa: F811
    deepeval_run(cases=True)
    _marked(tmp_path, capsys)
    _, out, err = run(capsys, "fix")
    said = flat(out + err)
    assert PLAIN in said, said
    assert ("For a row whose `answer` lists a conversation's turns, run the same conversation "
            "again (the same scenario and turns) instead.") in said, said


def test_plain_test_cases_keep_their_line():
    assert fix.regrade_line("deepeval").startswith(f"DeepEval: {PLAIN} ")
    assert fix.regrade_line("deepeval", conversations="none") == fix.regrade_line("deepeval")


@pytest.mark.parametrize("scenario", [True, False], ids=["scenario", "turns"])
def test_following_the_line_finds_the_marked_conversations(deepeval_run, capsys, tmp_path,  # noqa: F811
                                                           scenario):
    deepeval_run(scenario=scenario)
    _marked(tmp_path, capsys)
    run(capsys, "fix")
    data = json.loads((tmp_path / ".deepeval" / ".latest_run_full.json").read_text(
        encoding="utf-8"))
    for chat in data["conversationalTestCases"]:  # the same conversations, new grades
        chat["success"] = not chat["success"] if chat["name"].endswith(("3", "7")) else \
            chat["success"]
        for m in chat["metricsData"]:
            m["success"] = chat["success"]
            m["score"] = 0.9 if chat["success"] else 0.1
    new = tmp_path / "test_run_20261201_100000.json"
    new.write_text(json.dumps(data), encoding="utf-8")
    code, out, err = run(capsys, "fix", new.name)
    said = flat(out + err)
    assert code != 3 and "None of the" not in said and "is in this file" not in said, said

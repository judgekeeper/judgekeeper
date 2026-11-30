"""What judgekeeper says it read from a DeepEval run of conversations: it said "each test case's
input" and "each test case's actual_output", though a conversation has neither: its turns (or
its scenario) are the question, and the conversation itself is the answer, as the answers page
shows it. Synthetic runs only; no test calls an AI."""

from __future__ import annotations

import json

import pytest

from judgekeeper import background
from tests.test_front import flat, run
from tests.test_import_deepeval import RESULTS


def _chat(i: int, scenario: bool) -> dict:
    return {"name": f"chat-{i}", "success": bool(i % 2), "runDuration": 1.0,
            **({"scenario": f"A user asks for refund {i}."} if scenario else {}),
            "turns": [{"role": "user", "content": f"refund {i} please"},
                      {"role": "assistant", "content": f"Refund {i} done."}],
            "metricsData": [{"name": "Conversation Completeness", "threshold": 0.5,
                             "success": bool(i % 2), "score": 0.9 if i % 2 else 0.1,
                             "reason": f"reason {i}", "evaluationModel": "gpt-4.1"}]}


@pytest.fixture
def deepeval_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")

    def write(scenario: bool = False, cases: bool = False):
        data = json.loads((RESULTS / "test_run_20260930_100000.json").read_text(encoding="utf-8"))
        if not cases:
            data["testCases"] = []
        for case in data["testCases"]:  # graded by the same LLM-as-a-judge as the chats
            case["metricsData"] = [_chat(0, False)["metricsData"][0]]
        data["conversationalTestCases"] = [_chat(i, scenario) for i in range(40)]
        (tmp_path / ".deepeval").mkdir(exist_ok=True)
        (tmp_path / ".deepeval" / ".latest_run_full.json").write_text(json.dumps(data),
                                                                      encoding="utf-8")
    yield write
    background.stop(tmp_path / ".judgekeeper")


@pytest.mark.parametrize("scenario, question", [(False, "each conversation's turns"),
                                                (True, "each conversation's scenario")])
def test_a_run_of_conversations_names_its_turns_and_the_conversation(deepeval_run, capsys,
                                                                     scenario, question):
    deepeval_run(scenario=scenario)
    _, out, err = run(capsys, "--no-browser", "--port", "0")
    said = flat(out + err)
    assert f"question {question} answer the conversation itself grade" in said, said
    assert "test case's" not in said, said


def test_test_cases_and_conversations_name_both(deepeval_run, capsys):
    deepeval_run(cases=True)
    _, out, err = run(capsys, "--no-browser", "--port", "0")
    said = flat(out + err)
    assert ("question each test case's input, or each conversation's turns answer each test "
            "case's actual_output, or the conversation itself grade") in said, said

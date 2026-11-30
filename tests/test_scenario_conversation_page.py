"""A DeepEval conversation with a `scenario`: its scenario is the question (and its id, as
before), and the answers page showed only that, over "(empty answer)", with no turn to judge.
Its turns now reach the page too, each under its role after the scenario, and the answer says
it is the conversation above, as a conversation with no scenario shows. Synthetic runs only."""

from __future__ import annotations

import json
import re

from judgekeeper import start_label
from tests.test_deepeval_conversation_lines import deepeval_run  # noqa: F401
from tests.test_front import run
from tests.test_mark_page_script import _data, _run


def test_a_scenario_conversation_brings_its_turns_to_the_page(deepeval_run, capsys, tmp_path):  # noqa: F811
    deepeval_run(scenario=True)
    run(capsys, "--no-browser", "--port", "0")
    state = start_label.StartSession(start_label.Workspace(tmp_path)).state()
    item = state["items"][0]
    i = int(re.fullmatch(r"A user asks for refund (\d+)\.", item["input"])[1])  # as before
    assert item["turns"] == [{"role": "user", "content": f"refund {i} please"},
                             {"role": "assistant", "content": f"Refund {i} done."}], item


def test_no_scenario_keeps_its_turns_in_the_question(deepeval_run, capsys, tmp_path):  # noqa: F811
    deepeval_run(scenario=False)
    run(capsys, "--no-browser", "--port", "0")
    item = start_label.StartSession(start_label.Workspace(tmp_path)).state()["items"][0]
    assert "turns" not in item and item["input"].startswith("["), item


def test_the_page_shows_the_scenario_then_each_turn_under_its_role():
    turns = [{"role": "user", "content": "I want a refund."},
             {"role": "assistant", "content": "Sure, it is on its way."}]
    item = {"id": "a0", "label": None, "skipped": False, "input": "A customer asks for a refund.",
            "output": "", "turns": turns}
    got = _run("""console.log(JSON.stringify({q: ids["q-text"].textContent,
        a: ids["a-text"].textContent}));""", data=_data(1, items=[item]))
    assert got["q"] == ("scenarioA customer asks for a refund.userI want a refund."
                        "assistantSure, it is on its way."), got
    assert got["a"] == "(the conversation above is the answer)", got
    # turns that are not a list of role and content: the scenario alone, as written
    odd = _run("""console.log(JSON.stringify({q: ids["q-text"].textContent}));""",
               data=_data(1, items=[{**item, "turns": [{"role": 1}]}]))
    assert odd["q"] == "A customer asks for a refund.", odd
    assert json.dumps(turns)  # plain JSON: what the page is sent

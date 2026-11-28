"""Runs files and Label Studio exports of odd shapes are read by the readers' own rules, never
stopped with "hit a problem it didn't expect": `tool_calls` that is not a list is no tool
calls (as the runs reader already checks it), `predictions` that is not a list is no
predictions (as `annotations` already is), and tool call arguments given as JSON text nested
too deep for the JSON reader are shown as the text they are."""

from __future__ import annotations

import json

import pytest

from tests.test_steps import run, task

UNEXPECTED = "didn't expect"
DEEP = "[" * 200_000 + "]" * 200_000


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _written(here, capsys, step: dict) -> tuple[int, str, list[str]]:
    steps = [{"role": "user", "content": "hi"}, step]
    (here / "runs.jsonl").write_text(json.dumps({"id": "a", "steps": steps}) + "\n",
                                     encoding="utf-8")
    code, out, err = run(capsys, "steps", "runs.jsonl")
    assert UNEXPECTED not in out + err, out + err
    if code != 0:
        return code, out + err, []
    written = here / ".judgekeeper/steps/label-these.json"
    tasks = json.loads(written.read_text(encoding="utf-8"))
    return code, out + err, [s["content"] for s in tasks[0]["data"]["steps"]]


@pytest.mark.parametrize("calls", [5, "search", {"name": "search"}, True])
def test_tool_calls_that_are_not_a_list_are_no_tool_calls(here, capsys, calls):
    code, said, shown = _written(here, capsys, {"role": "assistant", "content": "Looking.",
                                                "tool_calls": calls})
    assert code == 0, said
    assert shown[1] == "Looking."


@pytest.mark.parametrize("step", [
    {"role": "assistant", "content": [{"type": "tool_use", "name": "f", "input": DEEP}]},
    {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "f", "arguments": DEEP}}]},
], ids=["anthropic-input", "openai-arguments"])
def test_arguments_nested_too_deep_are_shown_as_their_text(here, capsys, step):
    code, said, shown = _written(here, capsys, step)
    assert code == 0, said
    assert shown[1] == f"Tool call: f({DEEP})"


def _export(here, predictions) -> None:
    tasks = [task(i, [], n_steps=4) for i in range(3)]
    for t in tasks:
        t["predictions"] = predictions
    (here / "export.json").write_text(json.dumps(tasks), encoding="utf-8")


@pytest.mark.parametrize("predictions", [5, "x", {"model_version": "m"}, True])
def test_predictions_that_are_not_a_list_are_no_predictions(here, capsys, predictions):
    _export(here, [])
    want = run(capsys, "steps", "export.json")
    _export(here, predictions)
    code, out, err = run(capsys, "steps", "export.json")
    assert UNEXPECTED not in out + err, out + err
    assert (code, out, err) == want

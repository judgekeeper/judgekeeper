"""A step whose role (or name) is there but is not text, such as a number, said the step "has
no role or name". It now says the role is not text, as the id's line does."""

import json

import pytest

from judgekeeper import steps


def _runs(tmp_path, step: dict):
    path = tmp_path / "runs.jsonl"
    path.write_text(json.dumps({"id": "r1", "steps": [{"role": "user", "content": "x"}, step]})
                    + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize(("step", "said"), [
    ({"role": 2, "content": "x"}, "a role"), ({"role": 0, "content": "x"}, "a role"),
    ({"role": ["tool"], "content": "x"}, "a role"), ({"name": 7, "content": "x"}, "a name")])
def test_a_role_that_is_not_text_says_so(tmp_path, step, said):
    with pytest.raises(steps.StepsError) as e:
        steps.read_runs(_runs(tmp_path, step))
    assert str(e.value) == f"Step 2 on line 1 of runs.jsonl has {said} that is not text."


@pytest.mark.parametrize("step", [{"content": "x"}, {"role": None, "content": "x"},
                                  {"role": "", "content": "x"}, {"role": "  ", "content": "x"}])
def test_a_step_with_no_role_still_says_it_has_none(tmp_path, step):
    with pytest.raises(steps.StepsError) as e:
        steps.read_runs(_runs(tmp_path, step))
    assert str(e.value) == "Step 2 on line 1 of runs.jsonl has no role or name."


def test_a_blank_role_with_a_name_still_reads_the_name(tmp_path):
    run, = steps.read_runs(_runs(tmp_path, {"role": "", "name": "search", "content": "x"}))
    assert run.steps[1]["role"] == "2. search"

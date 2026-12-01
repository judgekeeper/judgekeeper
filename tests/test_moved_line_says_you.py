"""check's line on whether the LLM-as-a-judge moved says "you" when the marks are yours (made
on the page or brought with --labels), as the table above it ("Agreed with you") does. It said
"the people marking", which stays for marks brought from Label Studio. Synthetic rows only; no
test calls an AI."""

from __future__ import annotations

import pytest

from judgekeeper import background, check
from tests.test_front import flat, run
from tests.test_regrade_files import COLUMNS, _row, _write, project


@pytest.fixture
def marked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    project(tmp_path)  # 60 answers, every one marked on the page
    yield tmp_path
    background.stop(tmp_path / ".judgekeeper")


def test_a_better_judge_on_your_own_marks_says_it_agrees_with_you(marked, capsys):
    rows = [_row(i, 10**6) | {"model": "gpt-4.1"} for i in range(60)]  # right on every one
    _write(marked / "new.csv", rows, COLUMNS)
    code, out, err = run(capsys, "check", "new.csv")
    said = flat(out + err)
    assert code == 0 and "Agreed with you:" in said, said
    assert ("Your LLM-as-a-judge now agrees with you more than before, on the 60 answers you "
            "marked.") in said, said
    assert "people marking" not in said, said


@pytest.mark.parametrize("kind", ["worse", "no_drop", "better"])
def test_each_moved_line_has_a_you_form(kind):
    assert "people" not in check.MOVED_YOURS[kind] and "you" in check.MOVED_YOURS[kind]
    assert "people marking" in check.MOVED[kind]
    assert "labels" not in " ".join(check.MOVED_YOURS.values())


def test_too_early_to_tell_says_marks_when_they_are_yours():
    """"These 40 labels" was said of the person's own marks too: they are marks; labels are
    what the people marking brought (Label Studio)."""
    from tests.test_label_studio_run import _g

    assert check.moved_line(_g(20, 20, 18), None, yours=True) == (
        "Too early to tell whether your LLM-as-a-judge moved. These 40 marks can't rule out a "
        "drop of up to 27 points.")
    assert "These 40 labels can't" in check.moved_line(_g(20, 20, 18), None)

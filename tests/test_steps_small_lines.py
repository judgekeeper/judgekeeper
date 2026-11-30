"""Small `judgekeeper steps` lines that pointed the wrong way. Synthetic data only."""

from __future__ import annotations

import json

import pytest

from judgekeeper.cli import main


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    rows = [{"id": f"r{i}", "task": f"Task {i}",
             "steps": [{"role": "user", "content": f"Ask {i}"},
                       {"role": "assistant", "content": f"Do {i}"}]} for i in range(4)]
    (tmp_path / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows),
                                         encoding="utf-8")
    return tmp_path


def _said(capsys, *argv) -> tuple[int, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out + err


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_the_import_file_given_to_steps_points_to_the_export(here, capsys):
    """`steps label-these.json` said to label the runs, export them and run `steps
    label-these.json` again: the file judgekeeper wrote, which never holds a label."""
    assert _said(capsys, "steps", "runs.jsonl")[0] == 0
    code, said = _said(capsys, "steps", ".judgekeeper/steps/label-these.json")
    assert code == 3, said
    assert "No first wrong step is labelled in label-these.json yet." in said, said
    flat = _flat(said)
    assert flat.count("Next:") == 1 and flat.endswith(
        "Next: label the runs in Label Studio (the first wrong step, 0 if all fine), export "
        "the project as JSON and run `judgekeeper steps EXPORT.json`."), said


@pytest.mark.parametrize(("block", "line"), [
    ({"type": "image", "source": {"type": "base64", "data": "iVBORw0KGgo" * 50}},
     "(image not shown)"),
    ({"type": "document", "source": {}}, "(document not shown)"),
    ({"type": "x" * 300}, "(a block not shown)"),
    ({"type": "sk-ant-api03-" + "a" * 40}, "(a block not shown)"),
    ({"source": {}}, "(a block not shown)"),
])
def test_a_block_judgekeeper_does_not_show_is_named_not_dropped(block, line):
    """An image (or any other block) in a step was left out without a word: the person
    marking it never knew the agent saw something there."""
    from judgekeeper import steps

    text = steps.step_text({"role": "user", "content": [{"type": "text", "text": "Look:"},
                                                          block]})
    assert text == f"Look:\n{line}"
    assert "iVBOR" not in text

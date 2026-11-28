"""The answers' .judgekeeper/marks.jsonl hard linked while the page is open: the page refuses
each mark, so `judgekeeper --stop` says the marks can't be saved and why, in the words the
steps page's --stop uses, never "Your marks are saved."."""

from __future__ import annotations

import os

import pytest

from judgekeeper import label, start, start_label
from tests.start_projects import promptfoo_project, split
from tests.test_cut_marks_line import _mark_some
from tests.test_front import run

LINKED = (".judgekeeper/marks.jsonl is linked to another file. judgekeeper does not write "
          "through links. Remove it, then try again.")


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _open_with_marks(here, capsys):
    promptfoo_project(here, split(20, 16))
    ws = start_label.prepare(start.find_judge(here), say=lambda line: None)
    _mark_some(ws, 5)
    run(capsys, "--no-browser")
    assert label.is_open(ws.dir)
    return ws


def test_stop_says_a_linked_marks_file_cannot_be_saved(here, capsys, pages):
    ws = _open_with_marks(here, capsys)
    os.link(ws.marks, here / "other.jsonl")
    code, out, _ = run(capsys, "--stop")
    said = " ".join(out.split())
    assert code == 0, out
    assert "Your marks are saved." not in said
    assert f"Closed the marking page. Marks can't be saved: {LINKED}" in said, out


def test_stop_says_marks_saved_when_they_are(here, capsys, pages):
    _open_with_marks(here, capsys)
    _, out, _ = run(capsys, "--stop")
    assert "Closed the marking page. Your marks are saved." in " ".join(out.split()), out

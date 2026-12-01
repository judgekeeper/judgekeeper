"""A steps marks.jsonl swapped for a link (a symlink) while its page is open: the page
refuses each mark and says why in judgekeeper's own words, as the answers page does, not that
the page isn't answering, and writes no traceback to its log; `steps --stop` says the marks
can't be saved and still closes the page. The link's own error names the steps command.
The answers page's `judgekeeper --stop` closes its page the same way."""

from __future__ import annotations

import json
import os
import sys

import pytest

from tests.test_front import flat
from tests.test_steps_hard_linked_marks import _mark, _page
from tests.test_steps_open import _run

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="symlinks need admin rights")

LINK = (".judgekeeper/steps/marks.jsonl is a link to another file. judgekeeper does not "
        "write through links. Remove it, then try again.")


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rows = [{"id": f"r{i}", "steps": [{"role": "user", "content": f"Ask {i}"},
                                      {"role": "assistant", "content": f"Do {i}"}]}
            for i in range(3)]
    (tmp_path / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows),
                                         encoding="utf-8")
    return tmp_path


def _swap_for_a_link(here, target_exists: bool):
    marks = here / ".judgekeeper/steps/marks.jsonl"
    marks.rename(here / "moved.jsonl")
    if target_exists:
        (here / "elsewhere.jsonl").write_text("", encoding="utf-8")
    os.symlink(here / "elsewhere.jsonl", marks)


@pytest.mark.parametrize("target_exists", [False, True])
def test_a_linked_marks_file_is_said_on_the_page_and_stop_closes_it(here, capsys, pages,
                                                                     target_exists):
    call, runs = _page(capsys)
    assert _mark(call, runs[0], 2)[0] == 200
    _swap_for_a_link(here, target_exists)
    status, body = _mark(call, runs[1], 1)
    assert status == 500 and body.get("error") == LINK, (status, body)
    log = here / ".judgekeeper/page.log"
    assert "Traceback" not in (log.read_text(encoding="utf-8") if log.exists() else "")
    code, out, err = _run(capsys, "steps", "--stop")
    said = flat(out + err)
    assert code == 0, said
    assert f"Closed the marking page. Marks can't be saved: {LINK}" in said, said
    assert "Your marks are saved." not in said
    assert not (here / ".judgekeeper/server.json").exists()


def test_the_link_error_names_the_steps_command(here, capsys):
    (here / ".judgekeeper/steps").mkdir(parents=True)
    os.symlink(here / "elsewhere.jsonl", here / ".judgekeeper/steps/marks.jsonl")
    code, out, err = _run(capsys, "steps", "runs.jsonl", "--no-browser", "--port", "0")
    said = flat(out + err)
    assert code == 2, said
    assert "is a link to another file" in said, said
    assert "then run `judgekeeper` again" not in said, said
    assert "Remove it, then run `judgekeeper steps` again." in said, said


@pytest.mark.parametrize("target_exists", [False, True])
def test_the_answers_stop_closes_the_page_with_a_linked_marks_file(tmp_path, monkeypatch,
                                                                    capsys, pages,
                                                                    target_exists):
    from judgekeeper import label
    from tests.test_front import run
    from tests.test_stop_linked_marks import _open_with_marks

    monkeypatch.chdir(tmp_path)
    ws = _open_with_marks(tmp_path, capsys)
    ws.marks.rename(tmp_path / "moved.jsonl")
    if target_exists:
        (tmp_path / "elsewhere.jsonl").write_text("", encoding="utf-8")
    os.symlink(tmp_path / "elsewhere.jsonl", ws.marks)
    code, out, err = run(capsys, "--stop")
    said = flat(out + err)
    assert code == 0, said
    assert ("Closed the marking page. Marks can't be saved: .judgekeeper/marks.jsonl is a link "
            "to another file. judgekeeper does not write through links. Remove it, then try "
            "again.") in said, said
    assert not label.is_open(ws.dir)

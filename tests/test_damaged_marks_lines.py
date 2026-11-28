"""Damaged lines in the answers' .judgekeeper/marks.jsonl (a byte that is not UTF-8, a NUL,
a line that is not JSON) are left out, and the run that reads the marks says which ones by
their line numbers, as the steps marks file does: with an LLM-as-a-judge's grades or none,
on a plain run and on `fix`."""

from __future__ import annotations

import pytest

from judgekeeper import marks, start, start_label
from tests.start_projects import promptfoo_project, split
from tests.test_answers_without_grades import mark, write_answers
from tests.test_cut_marks_line import _mark_some
from tests.test_front import flat, run

DAMAGED = b"caf\xe9\n" + b'{"id": "a\x00"}\n' + b"not json\n"


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _damage(path) -> str:
    """Three damaged lines added after the last one: what a run says of them."""
    data = path.read_bytes()
    first = data.count(b"\n") + 1
    path.write_bytes(data + DAMAGED)
    return (f"Lines {first}, {first + 1} and {first + 2} of .judgekeeper/marks.jsonl are not "
            "marks judgekeeper can read; they are left out.")


def test_the_reader_keeps_the_line_numbers_it_could_not_read(tmp_path):
    path = tmp_path / "marks.jsonl"
    path.write_bytes(b'{"marks": 1}\n\n' + DAMAGED + b'{"id": "x"}\n')
    m = marks.read(path)
    assert m.unreadable == 3 and m.unreadable_at == [3, 4, 5]
    assert marks.unreadable_line(m) == ("Lines 3, 4 and 5 of .judgekeeper/marks.jsonl are not "
                                        "marks judgekeeper can read; they are left out.")


def test_one_line_and_many_lines_are_said_as_the_steps_file_says_them(tmp_path):
    path = tmp_path / "marks.jsonl"
    path.write_bytes(b'{"marks": 1}\nnot json\n')
    assert marks.unreadable_line(marks.read(path)) == (
        "Line 2 of .judgekeeper/marks.jsonl is not a mark judgekeeper can read; it is left out.")
    path.write_bytes(b'{"marks": 1}\n' + b"not json\n" * 8)
    assert marks.unreadable_line(marks.read(path)) == (
        "Lines 2, 3, 4, 5, 6 and 3 more of .judgekeeper/marks.jsonl are not marks judgekeeper "
        "can read; they are left out.")


def test_with_grades_the_plain_run_and_fix_name_the_lines(here, capsys):
    promptfoo_project(here, split(20, 16))
    ws = start_label.prepare(start.find_judge(here), say=lambda line: None)
    _mark_some(ws, 36)
    said = _damage(ws.marks)
    code, out, _ = run(capsys, "--no-browser")
    assert code == 0, out
    assert flat(out).count(said) == 1, out
    _, out, _ = run(capsys, "fix")
    assert flat(out).count(said) == 1, out


def test_with_no_grades_the_result_and_fix_name_the_lines(here, capsys, pages):
    write_answers(here, 12)
    run(capsys, "--no-browser")
    mark(here, ["pass"] * 8 + ["fail"] * 4)
    said = _damage(start_label.Workspace(here).marks)
    code, out, _ = run(capsys, "--no-browser")
    assert code == 0, out
    assert "You passed 8 of 12 answers." in flat(out)
    assert flat(out).count(said) == 1, out
    _, out, _ = run(capsys, "fix")
    assert flat(out).count(said) == 1, out


def test_with_no_grades_the_marking_page_names_the_lines(here, capsys, pages):
    write_answers(here, 12)
    run(capsys, "--no-browser")
    mark(here, ["pass"] * 3)
    said = _damage(start_label.Workspace(here).marks)
    _, out, _ = run(capsys, "--no-browser")
    assert "You marked 3 answers so far" in flat(out), out
    assert flat(out).count(said) == 1, out


def test_a_whole_file_says_nothing(here, capsys, pages):
    write_answers(here, 12)
    run(capsys, "--no-browser")
    mark(here, ["pass"] * 8 + ["fail"] * 4)
    for argv in (["--no-browser"], ["fix"]):
        _, out, _ = run(capsys, *argv)
        assert "can read" not in out and "could not be read" not in out, out

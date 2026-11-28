"""Every run starts with judgekeeper's version line, errors too. Two did not: `steps` with no
file of the name given, and a link inside .judgekeeper/ that every command refuses before it
starts. Both now say it first, once."""

import json

import pytest

from judgekeeper import __version__
from judgekeeper.cli import main
from tests.test_links import _link, _victim

VERSION = f"judgekeeper {__version__}"


def _first_lines(capsys) -> list[str]:
    out, err = capsys.readouterr()
    return [x for x in (out + err).splitlines() if x.strip()]


def test_steps_with_no_such_file_says_the_version_first(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["steps", "missing.jsonl"]) == 2
    lines = _first_lines(capsys)
    assert lines[0] == VERSION and lines.count(VERSION) == 1, lines
    assert lines[1] == "error: There is no file named missing.jsonl here.", lines


@pytest.mark.parametrize("argv", [["results.csv"], ["steps", "runs.jsonl"]])
def test_a_link_in_the_project_folder_says_the_version_first(tmp_path, monkeypatch, capsys,
                                                             argv):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "results.csv").write_text("input,output\nq,a\n", encoding="utf-8")
    (tmp_path / "runs.jsonl").write_text(json.dumps(
        {"id": "r1", "steps": [{"role": "user", "content": "x"}]}) + "\n", encoding="utf-8")
    (tmp_path / ".judgekeeper").mkdir()
    _link(tmp_path / ".judgekeeper" / "marks.jsonl", _victim(tmp_path))
    assert main([*argv, "--no-browser", "--port", "0"]) == 2
    lines = _first_lines(capsys)
    assert lines[0] == VERSION and lines.count(VERSION) == 1, lines
    assert lines[1].startswith("error: .judgekeeper/marks.jsonl is a link"), lines

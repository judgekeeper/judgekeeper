"""`steps --reviewer` with no file of that name said "is not a file judgekeeper can read", and
its Next ran the same command again. It now says what a missing results file says: there is
no file of that name here, and to check the path."""

import json

from judgekeeper.cli import main


def _said(tmp_path, monkeypatch, capsys, *argv) -> tuple[int, str]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    (tmp_path / "runs.jsonl").write_text(json.dumps(
        {"id": "r1", "steps": [{"role": "user", "content": "hi"}]}) + "\n", encoding="utf-8")
    code = main(["steps", "runs.jsonl", *argv])
    return code, " ".join("".join(capsys.readouterr()).split())


def test_a_reviewer_file_that_is_not_there_says_so(tmp_path, monkeypatch, capsys):
    code, said = _said(tmp_path, monkeypatch, capsys, "--reviewer", "nope.jsonl")
    assert code == 2, said
    assert "There is no file named nope.jsonl here." in said, said
    assert "is not a file judgekeeper can read" not in said, said
    assert "Next: check the path, then run `" in said and "--reviewer nope.jsonl`." in said, said


def test_a_reviewer_that_is_a_folder_still_says_it_is_not_a_file(tmp_path, monkeypatch, capsys):
    (tmp_path / "picks").mkdir()
    code, said = _said(tmp_path, monkeypatch, capsys, "--reviewer", "picks")
    assert code == 2 and "picks is not a file judgekeeper can read." in said, said

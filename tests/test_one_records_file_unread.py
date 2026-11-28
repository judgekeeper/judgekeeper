"""With one records file and none of its lines readable, the error said "none of the records
files could be read", as if there were several. It now names the one file."""

from judgekeeper.cli import main
from tests.test_damaged_line_said_once import _records


def _said(tmp_path, monkeypatch, capsys, *argv) -> tuple[int, str]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    code = main([*argv, "--no-browser", "--port", "0"])
    main(["--stop"])
    return code, " ".join("".join(capsys.readouterr()).split())


def test_one_records_file_that_could_not_be_read_is_named(tmp_path, monkeypatch, capsys):
    _records(tmp_path / "results.jsonl", set(range(1, 41)))
    code, said = _said(tmp_path, monkeypatch, capsys, "results.jsonl")
    assert code == 2, said
    assert "error: results.jsonl could not be read" in said, said
    assert "none of the records files" not in said, said


def test_several_records_files_that_could_not_be_read_say_none_of_them(tmp_path, monkeypatch,
                                                                        capsys):
    for name in ("a.jsonl", "b.jsonl"):
        _records(tmp_path / name, set(range(1, 41)))
    code, said = _said(tmp_path, monkeypatch, capsys)
    assert code == 2, said
    assert "error: none of the records files could be read" in said, said

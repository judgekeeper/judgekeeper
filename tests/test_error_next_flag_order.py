"""An error's Next: line repeats the command as it was typed, so `--no-browser --port 0` came
back in that order, while every other line says `--port 0 --no-browser`. The two page flags
now come back in that one order, where the first of them was typed."""

import pytest

from judgekeeper.cli import again, main


@pytest.mark.parametrize(("typed", "said"), [
    (["missing.csv", "--no-browser", "--port", "0"], "missing.csv --port 0 --no-browser"),
    (["missing.csv", "--no-browser", "--port=0"], "missing.csv --port=0 --no-browser"),
    (["--no-browser", "missing.csv", "--port", "0"], "--port 0 --no-browser missing.csv"),
    (["missing.csv", "--port", "0", "--no-browser"], "missing.csv --port 0 --no-browser"),
    (["steps", "x.jsonl", "--no-browser"], "steps x.jsonl --no-browser"),
    (["x.csv", "--yes", "--no-browser", "--labels", "l.csv", "--port", "9"],
     "x.csv --yes --port 9 --no-browser --labels l.csv"),
])
def test_the_page_flags_come_back_port_first(typed, said):
    assert again(typed).split(" ", 1)[1] == said


@pytest.mark.parametrize("argv", [["missing.csv"], ["steps", "missing.jsonl"]])
def test_an_error_next_line_says_the_port_first(tmp_path, monkeypatch, capsys, argv):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    assert main([*argv, "--no-browser", "--port", "0"]) == 2
    said = " ".join("".join(capsys.readouterr()).split())
    assert f"{' '.join(argv)} --port 0 --no-browser`." in said, said

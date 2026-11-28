"""`fix` said to save the new grades "with its column names (`input`, `output`, `verdict`)",
but marked-answers.csv also carries the first file's own `id` column, which the new grades
need to name each question as the first file does. The line now names it too."""

import csv

import pytest

from judgekeeper.cli import main


def _project(here, with_id: bool) -> None:
    with (here / "results.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "input", "output", "verdict"] if with_id else
                   ["input", "output", "verdict"])
        for i in range(1, 81):
            row = [f"What is {i} plus {i}?", f"It is {2 * i}.", "pass" if i % 2 else "fail"]
            w.writerow([f"q{i:03}", *row] if with_id else row)
    with (here / "labels.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["input", "output", "label"])
        w.writerows([f"What is {i} plus {i}?", f"It is {2 * i}.",
                     "pass" if (i % 2) != (i % 7 == 0) else "fail"] for i in range(1, 81))


@pytest.mark.parametrize(("with_id", "names"), [
    (True, "(`input`, `output`, `verdict`, `id`)"), (False, "(`input`, `output`, `verdict`)")])
def test_fix_names_every_column_to_keep(tmp_path, monkeypatch, capsys, with_id, names):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    _project(tmp_path, with_id)
    main(["results.csv", "--labels", "labels.csv", "--no-browser", "--port", "0"])
    main(["--stop"])
    capsys.readouterr()
    main(["fix"])
    said = " ".join("".join(capsys.readouterr()).split())
    assert f"Save the new grades in a file like your first one, with its column names {names}." \
        in said, said

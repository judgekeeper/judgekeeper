"""`--before` takes a copy of an MLflow store under any name, and as an MLflow address
(`sqlite:///...`), as MLflow writes one. Only a copy named mlflow.db was read: another name
said the file was no results file judgekeeper can read, and the address was taken as a folder
named "sqlite:". A file that is no MLflow store is still refused. Synthetic store only."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from judgekeeper import find
from tests.test_front import flat, run


@pytest.fixture
def project(mlflow_store, tmp_path, monkeypatch):
    store = Path(mlflow_store.removeprefix("sqlite:///"))
    (tmp_path / "p" / ".git").mkdir(parents=True)
    shutil.copy2(store, tmp_path / "p" / "mlflow.db")
    shutil.copy2(store, tmp_path / "old.before.db")
    monkeypatch.chdir(tmp_path / "p")
    monkeypatch.setenv("CI", "true")
    return tmp_path


def _said(capsys, *argv):
    code, out, err = run(capsys, *argv, "--metric", "concise", "--no-browser", "--port", "0")
    return code, flat(out + err)


@pytest.mark.parametrize("before", ["../old.before.db", "sqlite:///../old.before.db"])
def test_a_copy_of_the_store_under_another_name_is_compared(project, capsys, before):
    _said(capsys)
    code, said = _said(capsys, "--before", before)
    assert code != 2, said
    assert "questions in both results" in said, said
    assert "is not a results file" not in said and "sqlite:" not in said, said


def test_a_store_under_another_name_is_read_as_mlflow(project):
    assert find.classify_file(project / "old.before.db") == "mlflow"


@pytest.mark.parametrize("make", ["sqlite", "text"])
def test_a_file_that_is_no_mlflow_store_is_still_refused(tmp_path, make):
    path = tmp_path / "notes.db"
    if make == "sqlite":
        con = sqlite3.connect(path)
        con.execute("create table notes (text)")
        con.commit()
        con.close()
    else:
        path.write_text("SQLite format 3 is how this line starts, but it is text.\n")
    assert find.classify_file(path) is None


def test_an_mlflow_address_names_its_file():
    assert find.store_file("sqlite:///../old.before.db") == "../old.before.db"
    assert find.store_file("sqlite:////tmp/x/mlflow.db") == "/tmp/x/mlflow.db"
    assert find.store_file("results.csv") == "results.csv"

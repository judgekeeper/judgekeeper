"""A steps marks.jsonl hard linked while its page is open (a file with a second name): the
page refuses each mark, rightly, and says why in judgekeeper's own words; `steps --stop`
then says the marks can't be saved, never "Your marks are saved."."""

from __future__ import annotations

import json
import os
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from tests.test_steps_open import _run

LINKED = (".judgekeeper/steps/marks.jsonl is linked to another file. judgekeeper does not "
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


def _page(capsys):
    _, out, _ = _run(capsys, "steps", "runs.jsonl", "--no-browser")
    link = re.search(r"http://127\.0\.0\.1:\d+/\?token=[\w-]+", out).group(0)
    base, token = link.split("/?token=")

    def call(path: str, body: dict | None = None) -> tuple[int, dict]:
        request = Request(f"{base}{path}?token={token}", method="POST" if body else "GET",
                          data=json.dumps(body).encode() if body else None,
                          headers={"Host": base.split("/")[2], "Origin": base,
                                   "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=5) as r:
                return r.status, json.loads(r.read())
        except HTTPError as e:
            return e.code, json.loads(e.read())

    runs = call("/state")[1]["runs"]
    return call, runs


def _mark(call, run, step) -> tuple[int, dict]:
    return call("/label", {"id": run["id"], "first_wrong_step": step, "was": None,
                           "seconds": 3, "steps_hash": run["steps_hash"]})


def test_a_hard_linked_marks_file_is_said_on_the_page_and_by_stop(here, capsys, pages,
                                                                   monkeypatch, tmp_path_factory):
    call, runs = _page(capsys)
    assert _mark(call, runs[0], 2)[0] == 200
    os.link(here / ".judgekeeper/steps/marks.jsonl", here / "other.jsonl")
    monkeypatch.chdir(tmp_path_factory.mktemp("elsewhere"))  # a page runs from the temp folder
    status, body = _mark(call, runs[1], 1)
    assert status == 500 and body["error"] == LINKED, body  # named from the project
    monkeypatch.chdir(here)
    code, out, _ = _run(capsys, "steps", "--stop")
    assert code == 0, out
    said = " ".join(out.split())
    assert "Your marks are saved." not in said
    assert f"Closed the marking page. Marks can't be saved: {LINKED}" in said, out


def test_marks_saved_are_said_saved(here, capsys, pages):
    call, runs = _page(capsys)
    assert _mark(call, runs[0], 2)[0] == 200
    _, out, _ = _run(capsys, "steps", "--stop")
    assert "Closed the marking page. Your marks are saved." in " ".join(out.split()), out

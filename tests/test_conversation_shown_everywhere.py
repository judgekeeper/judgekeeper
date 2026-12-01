"""A DeepEval conversation's turns wherever its answer is shown or written after marking: the
result page, report.html, `fix`'s marked-answers.csv and mistakes.md had an empty answer. They
now hold the conversation as "role: text" lines.
What the marks key on (the id, the question, the empty answer) stays as it was. Synthetic
runs only; no test calls an AI."""

from __future__ import annotations

import csv
import html
import re

import pytest

from judgekeeper import fix
from judgekeeper.start_label import StartSession, Workspace
from tests.test_deepeval_conversation_lines import deepeval_run  # noqa: F401
from tests.test_front import run

TURNS = [{"role": "user", "content": "I want a refund."},
         {"role": "assistant", "content": "Sure, it is on its way."}]


def _marked(tmp_path, capsys) -> Workspace:
    """Every answer marked, 5 the LLM-as-a-judge passed and 5 it failed the other way: always
    20 Pass and 20 Fail marks, so a result (and report.html) is there whatever the queue's
    seeded order."""
    run(capsys, "--no-browser", "--port", "0")
    ws = Workspace(tmp_path)
    session = StartSession(ws)
    groups = {q["id"]: q["group"] for q in ws.data()["queue"]}
    flipped = {g: 0 for g in ("pass", "fail")}
    for item in session.items:
        group = groups[item["id"]]
        other = {"pass": "fail", "fail": "pass"}[group]
        flip = flipped[group] < 5
        flipped[group] += flip
        session.update({"id": item["id"], "label": other if flip else group, "seconds": 6})
    code, out, _ = run(capsys)
    assert code == 0 and "Full report: .judgekeeper/report.html" in out, out
    return ws


def _number(raw: dict) -> int:
    return int(re.search(r"refund (\d+)", str(raw.get("input")) + str(raw.get("turns")))[1])


def _said(i: int) -> str:
    return f"user: refund {i} please\nassistant: Refund {i} done."


@pytest.mark.parametrize("scenario", [True, False], ids=["scenario", "turns"])
def test_the_result_page_and_report_show_the_conversation(deepeval_run, capsys, tmp_path,  # noqa: F811
                                                          scenario):
    deepeval_run(scenario=scenario)
    ws = _marked(tmp_path, capsys)
    section = fix.report_section(ws)
    assert section and section["mistakes"], section
    raws = StartSession(ws).raw
    for m in section["mistakes"]:
        assert m["answer"] == _said(_number(raws[m["id"]])), m
    page = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", ws.report_html.read_text(
        encoding="utf-8"))).split())
    assert "(empty answer)" not in page
    i = _number(raws[section["mistakes"][0]["id"]])
    assert f"user: refund {i} please assistant: Refund {i} done." in page


@pytest.mark.parametrize("scenario", [True, False], ids=["scenario", "turns"])
def test_fix_writes_the_conversation_as_the_answer(deepeval_run, capsys, tmp_path, scenario):  # noqa: F811
    deepeval_run(scenario=scenario)
    ws = _marked(tmp_path, capsys)
    fix.write_answers(ws, fix.Marks(ws))
    with (ws.dir / "fix" / "marked-answers.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["question", "answer"], rows[0]
    assert len(rows) == 41 and all(r[1] for r in rows[1:]), rows
    for question, answer in rows[1:]:
        i = int(re.search(r"refund (\d+)", answer)[1])
        assert answer == _said(i), answer
        if scenario:
            assert question == f"A user asks for refund {i}.", question


@pytest.mark.parametrize("scenario", [True, False], ids=["scenario", "turns"])
def test_what_the_marks_key_on_stays_the_same(deepeval_run, capsys, tmp_path, scenario):  # noqa: F811
    deepeval_run(scenario=scenario)
    ws = _marked(tmp_path, capsys)
    raws = StartSession(ws).raw
    assert all(r.get("output") == "" for r in raws.values()), raws
    if scenario:
        assert all(re.fullmatch(r"A user asks for refund \d+\.", r["input"]) for r in raws.values())
    else:
        assert all(str(r["input"]).startswith("[") for r in raws.values())
    _, out, _ = run(capsys)
    said = " ".join(out.split())
    counts = [int(n) for n in re.findall(r"You (?:passed|failed) (\d+) answers\.", said)]
    assert sum(counts) == 40, said  # every mark still counts
    assert "haven't seen" not in said, said


def test_an_answer_that_is_no_conversation_is_said_as_before():
    from judgekeeper.start_label import conversation_text

    assert conversation_text({"input": "Q?", "output": "A."}) is None
    assert conversation_text({"input": "[1, 2]", "output": ""}) is None
    assert conversation_text({"input": "S", "output": "", "turns": [{"role": 1}]}) is None
    assert conversation_text({"input": "S", "output": "", "turns": TURNS}) == (
        "user: I want a refund.\nassistant: Sure, it is on its way.")

"""A Label Studio export where people labelled answers that only partly overlap: user 1 the
first 60, user 2 the last 40, both the 20 between. "Answers labelled by each person" and the
check against each person counted only the 20 they shared (20 and 20; 40 for a person who
labelled all 80 beside one who labelled 40), though the reference says how many each person
labelled and the check "on the answers that person labelled". Each now counts that person's
own answers. How much the people agree is still on the answers they share, and the main
numbers (the check against the marks) don't move. Synthetic exports only; no test calls an
LLM."""

from __future__ import annotations

import json
import random

from judgekeeper import people
from judgekeeper.start_label import Workspace
from tests.label_studio_projects import task, write
from tests.test_people_run import PAGE, flat, here, run  # noqa: F401

N, FIRST, SECOND = 80, range(60), range(40, 80)
MAIN = ("tpr", "tnr", "kappa", "tpr_interval", "tnr_interval", "kappa_interval", "labels")


def _words(seed: int = 4):
    rng = random.Random(seed)
    truth = [rng.choice(["Pass", "Fail"]) for _ in range(N)]
    grade = [t if rng.random() < 0.8 else ("Pass" if t == "Fail" else "Fail") for t in truth]
    second = {i: truth[i] for i in SECOND}
    for i in (41, 47):  # two of the shared answers the two people disagree on
        second[i] = "Pass" if truth[i] == "Fail" else "Fail"
    return truth, grade, second


def _overlap(path) -> None:
    truth, grade, second = _words()
    write(path, [task(i, [*([(1, truth[i])] if i in FIRST else []),
                          *([(2, second[i])] if i in SECOND else [])], [("judge-v1", grade[i])],
                      data={"question": f"Question {i}?", "answer": f"Answer {i}."})
                 for i in range(N)])


def _same_marks_one_label_each(path) -> None:
    """The marks the overlap export gives (the shared answers they disagree on: none), each
    as one person's only label."""
    truth, grade, _ = _words()
    write(path, [task(i, [] if i in (41, 47) else [(1, truth[i])], [("judge-v1", grade[i])],
                      data={"question": f"Question {i}?", "answer": f"Answer {i}."})
                 for i in range(N)])


def _result(folder) -> dict:
    return json.loads(Workspace(folder).result_json.read_text(encoding="utf-8"))


def test_each_person_is_counted_on_their_own_answers(here, capsys):  # noqa: F811
    _overlap(here / "export.json")
    _, out = run(capsys, *PAGE)
    said = flat(out)
    assert "Answers labelled by each person: user 1 (60), user 2 (40)." in said, said
    assert "Your check against user 1, on 60 answers" in said, said
    assert "Your check against user 2, on 40 answers" in said, said
    block = _result(here)["people"]
    assert block["per_person"] == {"1": 60, "2": 40}, block
    assert {k: v["n"] for k, v in block["vs_check"].items()} == {"1": 60, "2": 40}, block


def test_how_much_they_agree_is_still_on_the_answers_they_share(here, capsys):  # noqa: F811
    _overlap(here / "export.json")
    run(capsys, *PAGE)
    block = _result(here)["people"]
    truth, _, second = _words()
    shared = [(i, who, (truth[i] if who == 1 else second[i]).lower())
              for i in sorted(set(FIRST) & set(SECOND)) for who in (1, 2)]
    alone = people.between([(f"a{i}", who, word) for i, who, word in shared])
    assert block["shared"] == alone["shared"] == 20, block
    assert block["value"] == alone["value"] and block["interval"] == alone["interval"], block
    assert block["answers"] == N, block


def test_the_main_numbers_do_not_move(here, tmp_path_factory, capsys, monkeypatch):  # noqa: F811
    _overlap(here / "export.json")
    run(capsys, *PAGE)
    other = tmp_path_factory.mktemp("one-label-each")
    monkeypatch.chdir(other)
    _same_marks_one_label_each(other / "export.json")
    run(capsys, *PAGE)
    run(capsys, "--stop")
    mine, theirs = _result(here), _result(other)
    assert {k: mine.get(k) for k in MAIN} == {k: theirs.get(k) for k in MAIN}, (mine, theirs)
    assert mine.get("tpr") is not None

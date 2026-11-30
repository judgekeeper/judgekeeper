"""`judgekeeper mark`: for marking more. It opens the page in every state except "something
must be asked" and "start over", and prints the count so far; the result is `judgekeeper`'s
(test_loop.py). Every row, without a terminal: the output, exactly one `Next:` paragraph at
the end, the exit code, and no answer text.

The page itself starts in the background (test_mark_background.py runs it as a real
process); here it is served in a thread (conftest.pages).
"""

from __future__ import annotations

import json
import threading

import pytest

from judgekeeper import __version__, background, label, marks, page, start, start_label
from judgekeeper.cli import main
from tests.start_projects import (
    answer,
    promptfoo_project,
    records_project,
    save_result,
    split,
    table_project,
)
from tests.test_front import assert_one_next_at_the_end, next_lines, run
from tests.test_screens import PATH  # which path, for promptfoo's results.json

TAG = " SECRET-7f3a"  # in every question and answer: a leak shows
OPEN = "The marking page is open in your browser."
NEXT_OPEN = 'Next: mark answers on the page until a "See the numbers so far" link appears, then click it.'
NEXT_LINK = NEXT_OPEN
NEXT_KEEP = NEXT_OPEN
NEXT_MORE = "Next: mark more answers, then run `judgekeeper` to see your updated result."
LINK = "Open this link in your browser to mark answers:"
COULD_NOT = ("Next: run `judgekeeper mark --wait` in your own terminal (it keeps the page open "
             "there).")
START_OVER = ("Start over with these results? Your old marks move to "
              ".judgekeeper/previous-<date>/.")
ADDED = "Your newest results have {n} answers you haven't seen. They're added for marking."


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _flat(out: str) -> str:
    return " ".join(out.split())


def _check(out: str, err: str = "") -> str:
    assert TAG.strip() not in out + err
    assert out.startswith(f"judgekeeper {__version__}\n\n"), out
    return assert_one_next_at_the_end(out)


def _click(ws, n=None, seconds=7):
    """The person marks the first n answers on the page, as the LLM-as-a-judge did."""
    session = start_label.StartSession(ws)
    groups = {q["id"]: q["group"] for q in ws.data()["queue"]}
    for item in session.items[:n]:
        session.update({"id": item["id"], "label": groups[item["id"]], "seconds": seconds})


# Something must be asked ------------------------------------------------------------------

def test_a_question_is_the_same_as_judgekeepers(here, capsys, pages):
    promptfoo_project(here, split(20, 16), tag=TAG)
    records_project(here, split(16, 16))
    code, out, err = run(capsys, "mark")
    assert code == 3
    assert "Saved results from more than one eval tool:" in out
    assert _check(out, err) == (
        "Next: choose which eval tool's results to check (records, promptfoo), then run "
        "`judgekeeper mark --tool records` or `judgekeeper mark --tool promptfoo`.")
    assert not (here / ".judgekeeper" / "marks.jsonl").exists()
    assert pages[0] == []


@pytest.mark.parametrize("argv", [[], ["mark"]])
def test_marking_started_reads_its_eval_tool_without_asking(here, capsys, pages, argv):
    """Two eval tools' results in the folder: the one marking started on is read again by a
    plain run, as `check` reads it."""
    promptfoo_project(here, split(20, 16))
    table_project(here, split(18, 18))
    code, out, _ = run(capsys, "--tool", "promptfoo", "--port", "0", "--no-browser")
    assert code == 0, out
    code, out, err = run(capsys, *argv, "--port", "0", "--no-browser")
    assert code == 0, out
    assert "Saved results from more than one eval tool" not in out and "--tool" not in out
    assert _check(out, err) == NEXT_OPEN
    assert start_label.Workspace(here).data()["tool"] == "promptfoo"


# No marking started -----------------------------------------------------------------------

def test_no_marking_started_opens_the_page(here, capsys, pages, no_browser):
    promptfoo_project(here, split(20, 16), tag=TAG)
    code, out, err = run(capsys, "mark")
    assert code == 0, out
    assert _check(out, err) == NEXT_OPEN
    assert out.splitlines()[2:] == [
        "Step 1 of 4: Read (mark your answers)",
        "",
        *PATH,
        "A result needs at least 15 Pass and 15 Fail marks from you. It",
        "also needs 20 marks on answers your LLM-as-a-judge passed and 20",
        "on answers it failed (or all of them, if there are fewer).",
        "",
        "Opening the marking page in your browser…",
        "The marking page is open in your browser. It shows the answers",
        "one at a time. Mark each one Pass or Fail, the way you want your",
        "LLM-as-a-judge to decide. Your LLM-as-a-judge's grade stays",
        "hidden.",
        "",
        'Next: mark answers on the page until a "See the numbers so far"',
        "link appears, then click it."]
    assert len(no_browser) == 1 and label.is_open(here / ".judgekeeper")
    ws = start_label.Workspace(here)
    assert marks.read(ws.marks).header["pool"] == {"pass": 20, "fail": 16}
    assert (ws.dir / "judge.json").is_file()
    assert not (ws.dir / "judge-check.json").exists()  # nothing to list: no file


def test_the_page_starts_with_the_commands_of_the_flags_given(here, capsys, pages):
    promptfoo_project(here, split(20, 16))
    records_project(here, split(16, 16))
    code, out, _ = run(capsys, "mark", "--tool", "promptfoo", "--port", "0", "--no-browser")
    assert code == 0, out
    settings = pages[0][0]
    assert settings["root"] == str(here.resolve())
    assert settings["port"] == 0
    # the page says how to come back to it: `judgekeeper mark`, with the flags given
    assert start.command_from(settings["flags"], "mark") == (
        "judgekeeper mark --tool promptfoo --port 0 --no-browser")
    assert _check(out) == NEXT_LINK.replace(
        "`judgekeeper`", "`judgekeeper --tool promptfoo --port 0 --no-browser`")


def test_too_few_answers_are_marked_anyway(here, capsys, pages):
    promptfoo_project(here, split(6, 4))
    code, out, _ = run(capsys, "mark")
    assert code == 3, out  # the page opens, and too few answers for a result exit 3
    assert "Step 1 of 4: Read (mark your answers)" in out and "You marked" not in out


def test_no_clear_verdict_means_nothing_to_mark(here, capsys, pages):
    promptfoo_project(here, [None] * 6)
    code, out, _ = run(capsys, "mark")
    assert code == 3
    assert "nothing to mark" in _flat(out)
    assert _check(out) == ("Next: fix your LLM-as-a-judge, run your eval again, then run "
                           "`judgekeeper mark`.")
    assert pages[0] == []


# Marking started --------------------------------------------------------------------------

def test_marking_started_shows_the_open_page_with_the_count(here, capsys, pages):
    promptfoo_project(here, split(20, 16), tag=TAG)
    run(capsys, "mark")
    started, _ = pages
    ws = start_label.Workspace(here)
    _click(ws, 10)  # the queue's first block of 10: 5 of the judge's passes, 5 of its fails
    code, out, err = run(capsys, "mark")
    assert code == 0
    assert len(started) == 1  # the open page is kept: its tab and link still work
    assert "You marked 10 answers so far: 5 Pass, 5 Fail." in out
    assert "That's not enough for a result yet." in out
    assert "The marking page is already running. The bar at the top" in " ".join(
        out.split())
    assert _check(out, err) == NEXT_KEEP


def test_a_closed_page_is_started_again(here, capsys, pages):
    promptfoo_project(here, split(20, 16))
    run(capsys, "mark")
    started, _ = pages
    ws = start_label.Workspace(here)
    _click(ws, 10)
    assert background.stop(ws.dir)
    code, out, _ = run(capsys, "mark")
    assert code == 0 and len(started) == 2
    assert "You marked 10 answers so far: 5 Pass, 5 Fail." in out


def test_enough_marks_open_the_page_and_leave_the_result_to_judgekeeper(here, capsys, pages):
    promptfoo_project(here, split(21, 21), tag=TAG)
    run(capsys, "mark")
    ws = start_label.Workspace(here)
    _click(ws, 41)  # enough (20 in each group), with 1 answer left to mark
    code, out, err = run(capsys, "mark")
    assert code == 0, out
    assert "Step 1 of 4: Read (more answers)" in out
    assert "You marked 41 answers so far: " in out and "not enough" not in out
    assert "Each new mark makes your numbers more precise." in _flat(out)
    assert "Your marks:" not in out and "Kappa" not in out
    assert _check(out, err) == NEXT_MORE
    assert len(pages[0]) == 1  # the open page, kept


def test_every_answer_marked_after_a_result_points_to_mark(here, capsys, pages):
    """With a result already made and every answer marked, `mark` points to running the eval
    on more questions, then `judgekeeper mark`: the new answers join as a batch."""
    promptfoo_project(here, split(20, 16))
    run(capsys, "mark")
    _click(start_label.Workspace(here))
    code, out, err = run(capsys)
    assert code == 0 and "Step 2 of 4: Measure" in out, out
    assert (here / ".judgekeeper" / "result.json").is_file()
    code, out, err = run(capsys, "mark")
    assert code == 0, out
    assert "You have marked all 36 answers." in out
    assert _check(out, err) == (
        "Next: run your eval on more questions, then run `judgekeeper mark`. New answers are "
        "added to the ones you marked.")
    assert "again to get new answers" not in out
    assert len(pages[0]) == 1  # the page still open from marking: no new one


def test_every_answer_marked_keeps_the_page_to_change_a_mark(here, capsys, pages):
    promptfoo_project(here, split(20, 16))
    run(capsys, "mark")
    _click(start_label.Workspace(here))
    code, out, err = run(capsys, "mark")
    assert code == 0, out
    assert "You have marked all 36 answers." in out
    assert "To change a mark, click it in the list." in " ".join(out.split()), out
    assert _check(out, err) == (  # new answers join as a batch once the eval ran again
        "Next: run your eval on more questions, then run `judgekeeper mark`. New answers are "
        "added to the ones you marked.")
    assert "run your eval again to get new answers" not in out
    assert len(pages[0]) == 1  # the page still open from marking


def test_every_answer_marked_on_a_judge_that_needs_work_points_to_fix(here, capsys, pages):
    """Its result says to run `fix`, and so does `mark` once every answer is marked: running
    the eval on more questions is not what the result asks for."""
    promptfoo_project(here, split(40, 40))
    run(capsys, "mark")
    ws = start_label.Workspace(here)
    session = start_label.StartSession(ws)
    groups = {q["id"]: q["group"] for q in ws.data()["queue"]}
    for k, item in enumerate(session.items):  # every third the other way
        group = groups[item["id"]]
        session.update({"id": item["id"], "seconds": 7,
                        "label": group if k % 3 else {"pass": "fail", "fail": "pass"}[group]})
    code, out, err = run(capsys)
    assert _check(out, err) == "Next: to improve your LLM-as-a-judge's rule, run `judgekeeper fix`."
    code, out, err = run(capsys, "mark")
    assert code == 0 and "You have marked all 80 answers." in out, out
    assert _check(out, err) == "Next: to improve your LLM-as-a-judge's rule, run `judgekeeper fix`."
    assert "run your eval on more questions" not in out, out


# Marks for another judge, or from an older judgekeeper: start over ------------------------

def test_a_new_eval_run_goes_on_with_the_marks(here, capsys, pages):
    promptfoo_project(here, split(20, 16), tag=TAG)
    run(capsys, "mark")
    ws = start_label.Workspace(here)
    _click(ws, 6)
    promptfoo_project(here, split(18, 18), tag=TAG,  # the same questions, new answers
                      outputs=[answer(i, " new" + TAG) for i in range(36)])
    code, out, err = run(capsys, "mark")
    assert code == 0, out
    assert START_OVER not in _flat(out)
    assert ADDED.format(n=36) in _flat(out)  # the new answers join as a second batch
    assert "You marked 6 answers so far: " in out
    assert marks.read(ws.marks).header["pool"] == {"pass": 20, "fail": 16}
    assert len(ws.data()["queue"]) == 72
    assert _check(out, err) == NEXT_KEEP


def test_another_judge_asks_to_start_over(here, capsys, pages):
    records_project(here, split(16, 16), name="helpfulness")
    records_project(here, split(16, 16), name="safety", pid=4102)
    assert run(capsys, "mark", "--metric", "helpfulness")[0] == 0
    _click(start_label.Workspace(here), 1)  # a mark to move
    code, out, err = run(capsys, "mark", "--metric", "safety")
    assert code == 3
    assert "Your marks are for another LLM-as-a-judge" in _flat(out) and "helpfulness" in out
    assert f"1. {START_OVER}" in _flat(out)
    assert _check(out, err) == (
        "Next: run `judgekeeper mark --metric safety` in a terminal to answer, or "
        "`judgekeeper mark --metric safety --yes` to say yes.")
    code, out, _ = run(capsys, "mark", "--metric", "safety", "--yes")
    assert code == 0, out
    ws = start_label.Workspace(here)
    previous = [p for p in ws.dir.iterdir() if p.name.startswith("previous-")]
    assert len(previous) == 1 and (previous[0] / "marks.jsonl").is_file()
    assert "You marked" not in out and "It shows the answers one at a time." in _flat(out)


def test_another_judge_with_no_marks_starts_over_without_asking(here, capsys, pages):
    """Nothing marked yet: nothing to lose, so no question (and no "your marks" line)."""
    records_project(here, split(16, 16), name="helpfulness")
    records_project(here, split(16, 16), name="safety", pid=4102)
    assert run(capsys, "mark", "--metric", "helpfulness")[0] == 0
    code, out, _ = run(capsys, "mark", "--metric", "safety")
    assert code == 0, out
    assert START_OVER not in _flat(out) and "Your marks are for another LLM-as-a-judge" not in out
    ws = start_label.Workspace(here)
    assert ws.data()["metric"] == "safety"
    assert len([p for p in ws.dir.iterdir() if p.name.startswith("previous-")]) == 1


def test_marks_from_0_2_are_never_used(here, capsys, pages):
    promptfoo_project(here, split(20, 16), tag=TAG)
    folder = here / ".judgekeeper"
    folder.mkdir()
    (folder / "labels.csv").write_text("id,input,output,human_label,notes\n", encoding="utf-8")
    code, out, err = run(capsys, "mark")
    assert code == 3
    assert ".judgekeeper/labels.csv holds marks from an older judgekeeper" in _flat(out)
    assert START_OVER in _flat(out)
    _check(out, err)
    assert (folder / "labels.csv").is_file() and not (folder / "marks.jsonl").exists()
    code, out, _ = run(capsys, "mark", "--yes")
    assert code == 0
    assert not (folder / "labels.csv").exists()
    assert any((p / "labels.csv").is_file() for p in folder.glob("previous-*"))


def test_start_over_now_is_asked_first(here, capsys, pages):
    promptfoo_project(here, split(20, 16))
    run(capsys, "mark")
    ws = start_label.Workspace(here)
    _click(ws, 4)
    code, out, _ = run(capsys, "mark", "--new")
    assert code == 3 and START_OVER in _flat(out)
    assert "`judgekeeper mark --new --yes`" in next_lines(out)[0]
    assert not list(ws.dir.glob("previous-*"))
    code, out, _ = run(capsys, "mark", "--new", "--yes")
    assert code == 0, out
    assert len(list(ws.dir.glob("previous-*"))) == 1
    assert "You marked" not in out
    assert label.is_open(ws.dir)  # the old page was closed, a new one opened


@pytest.mark.parametrize("argv", [["--new"], ["mark", "--new"], ["--new", "--yes"]])
def test_start_over_with_nothing_marked_moves_nothing(here, capsys, pages, argv):
    promptfoo_project(here, split(20, 16))
    run(capsys, "mark", "--port", "0", "--no-browser")
    ws = start_label.Workspace(here)

    def files():
        return {p.relative_to(ws.dir): p.read_bytes() for p in ws.dir.rglob("*")
                if p.is_file()}

    before = files()
    code, out, err = run(capsys, *argv, "--port", "0", "--no-browser")
    assert code == 0, out
    assert "You haven't marked any answers yet, so `--new` has nothing to move." in _flat(out)
    mark = " mark" if "mark" in argv else ""
    assert _check(out, err) == (f"Next: run `judgekeeper{mark} --port 0 --no-browser` to start "
                                "marking.")  # the page's flags kept, as every Next line does
    assert not list(ws.dir.glob("previous-*"))
    assert files() == before


# The page could not start -----------------------------------------------------------------

def test_a_page_that_cannot_start_is_said_in_one_line(here, capsys, pages):
    promptfoo_project(here, split(20, 16), tag=TAG)
    pages[1]["fail"] = True
    code, out, err = run(capsys, "mark")
    assert code == 3
    assert _check(out, err) == COULD_NOT
    said = out[:out.index("Next:")].splitlines()[2:]
    assert [line for line in said if line] == [
        "Step 1 of 4: Read (mark your answers)",
        *PATH[:-1],
        "A result needs at least 15 Pass and 15 Fail marks from you. It",
        "also needs 20 marks on answers your LLM-as-a-judge passed and 20",
        "on answers it failed (or all of them, if there are fewer).",
        ("The marking page could not start in the background (what went wrong is in "
         ".judgekeeper/page.log).")]


# --stop and --wait ------------------------------------------------------------------------

def test_stop_closes_the_open_page(here, capsys, pages):
    promptfoo_project(here, split(20, 16))
    run(capsys, "mark")
    folder = here / ".judgekeeper"
    assert label.is_open(folder)
    code, out, _ = run(capsys, "mark", "--stop")
    assert code == 0
    assert "Closed the marking page." in out and "marks are saved" not in out
    assert _check(out) == "Next: run `judgekeeper mark` when you want to continue."
    assert not label.is_open(folder)
    code, out, _ = run(capsys, "mark", "--stop")
    assert code == 0 and "No marking page is open." in out
    _check(out)


def _wait_in_a_thread(here, *argv):
    """`mark --wait` in a thread, once its own page is open (a page open before is replaced)."""
    done = {}
    folder = here / ".judgekeeper"
    before = label.read_lock(folder)
    thread = threading.Thread(target=lambda: done.update(code=main(["mark", "--wait",
                                                                    "--port", "0", *argv])),
                              daemon=True)
    thread.start()
    for _ in range(100):
        lock = label.read_lock(folder)
        if lock is not None and lock != before and label.is_open(folder):
            break
        thread.join(0.1)
    return thread, done


def test_wait_serves_the_page_in_this_process(here, capsys, pages, no_browser):
    promptfoo_project(here, split(20, 16))
    thread, done = _wait_in_a_thread(here)
    folder = here / ".judgekeeper"
    assert label.is_open(folder) and pages[0] == []  # served here, not in the background
    assert background.stop(folder)
    thread.join(timeout=10)
    assert done == {"code": 0}
    out = capsys.readouterr().out
    assert OPEN in out and len(no_browser) == 1
    assert "token=" not in out
    assert "The page stays open while this runs. To stop it: Ctrl-C." in out
    assert len(next_lines(out)) == 1


def test_wait_at_a_terminal_prints_the_link(here, capsys, pages, no_browser, monkeypatch):
    monkeypatch.setattr(page, "terminal", lambda: True)
    promptfoo_project(here, split(20, 16))
    thread, _ = _wait_in_a_thread(here)
    assert background.stop(here / ".judgekeeper")
    thread.join(timeout=10)
    out = capsys.readouterr().out
    assert f"{LINK}\n{no_browser[0]}\n" in out


def test_wait_replaces_an_open_page(here, capsys, pages):
    promptfoo_project(here, split(20, 16))
    run(capsys, "mark")
    first = pages[0][0]
    thread, done = _wait_in_a_thread(here)
    folder = here / ".judgekeeper"
    assert label.is_open(folder) and pages[0] == [first]
    assert background.stop(folder)
    thread.join(timeout=10)
    assert done == {"code": 0}


def test_mark_is_in_the_help(capsys):
    assert main(["--help"]) == 0
    assert "  mark " in capsys.readouterr().out


def test_the_marks_file_holds_no_text(here, capsys, pages):
    promptfoo_project(here, split(20, 16), tag=TAG)
    run(capsys, "mark")
    _click(start_label.Workspace(here))
    text = (here / ".judgekeeper" / "marks.jsonl").read_text(encoding="utf-8")
    assert TAG.strip() not in text
    assert all(json.loads(x) for x in text.splitlines())


def test_start_marks_on_the_same_file(here, capsys, pages):
    """A result made from marks.jsonl, as `judgekeeper` makes it."""
    promptfoo_project(here, split(20, 16))
    run(capsys, "mark")
    ws = start_label.Workspace(here)
    _click(ws)
    session = start_label.StartSession(ws)
    r = save_result(ws, session, say=lambda line: None)
    assert r["labels"] == {"correct": 20, "wrong": 16}
    assert start.ROUGH == 15


# Few fails: what step 2 says --------------------------------------------------------------

FEW_FAILS_FIND = "Your LLM-as-a-judge failed only 5 of 100 answers. That may mean it passes too much"
FINDING = "Finding 15 answers you mark Fail can take many marks."
FULL = ("Your LLM-as-a-judge failed only 5 of 100 answers, so finding 15 answers you mark Fail "
        "can take many marks.")


def test_few_fails_said_by_find_step_2_says_only_the_rest(here, capsys, pages, no_browser):
    promptfoo_project(here, split(95, 5), tag=TAG)
    code, out, _err = run(capsys)
    flat = _flat(out)
    assert code == 0, out
    assert FEW_FAILS_FIND in flat and FINDING in flat and FULL not in flat


def test_mark_with_no_find_says_the_whole_few_fails_line(here, capsys, pages, no_browser):
    promptfoo_project(here, split(95, 5), tag=TAG)
    code, out, _err = run(capsys, "mark")
    flat = _flat(out)
    assert code == 0, out
    assert FEW_FAILS_FIND not in flat and FULL in flat

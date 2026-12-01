"""`judgekeeper check [PATH]`: when the LLM-as-a-judge changed, re-test it on the person's marks.

Marks are tests for the LLM-as-a-judge. It is its whole setup (judge_setup.py), read from the
newest results (or the results file given as PATH), never from the eval config;
`.judgekeeper/judge.json` keeps the setup last checked, and `results-seen.json` lets a check
with nothing new read nothing again.

The new grades are the ones in the results: a marked answer is found by its exact text and
question (_free). judgekeeper never asks the LLM-as-a-judge itself; a marked answer the results
don't hold is counted, said once and left out. Per group (answers the person passed, and failed),
the paired change gives "Worse", "No drop bigger than 20 points", "Not sure" or "Better" (the
whole range a rise of more than 20 points), always with the worst drop the marks could hide
(targets.paired_verdict). Unless the check ends worse, the marks then test the new
LLM-as-a-judge (_adopt); a worse check stays open until it changes.

Exit 0 no drop over 20 points, 1 a drop over 20 points, 2 results it can't compare, 3 needs
the person.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from judgekeeper import (
    __version__,
    batches,
    find,
    grader_words,
    judge_check,
    judge_setup,
    marks,
    page,
    start,
    targets,
    weighted,
)
from judgekeeper.fingerprint import utc_now
from judgekeeper.records import RecordsError
from judgekeeper.redact import one_line, scrub, scrub_fingerprint, scrub_once, scrub_value
from judgekeeper.start_label import FOLDER, Workspace, every_marked, next_marks, out_of_reach
from judgekeeper.textio import (
    ANYWHERE,
    flush_stdout,
    held_lines,
    kept_at,
    kept_path,
    loads,
    make_private,
    old_hook,
    path_arg,
    percent,
    plural,
    points,
    program,
    program_in,
    quote_arg,
    runnable,
    said_next,
    wrap,
    write_replacing,
)

EXIT_OK, EXIT_WORSE, EXIT_USAGE, EXIT_NEEDS_YOU = 0, 1, 2, 3
VERDICTS = "verdicts"
SEEN = "results-seen.json"
LOCKFILES = ("package-lock.json", "uv.lock", "poetry.lock", "judgekeeper.toml")
WHOLE = 4_000_000  # bytes: a results file up to this size is hashed whole
ENDS = 64 * 1024  # bytes read from each end of a bigger one
MAX_ENTRIES = 20_000  # files in a results folder (an MLflow store) looked at, at most
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
GROUPS = (("passed", "pass", "Answers you passed"), ("failed", "fail", "Answers you failed"))
SAID = {"passed": "You passed", "failed": "You failed"}
NO_DROP = round(targets.NO_DROP_MARGIN * 100)
VERDICT_WORDS = {"worse": "Worse", "not_sure": "Not sure", "better": "Better",
                 "no_drop": f"No drop bigger than {NO_DROP} points"}
# The screen: the result first, then the table's outcome word per group
RESULT = {"worse": "Compared with before: worse. Your new LLM-as-a-judge agrees with you less.",
          "not_sure": ("Compared with before: not sure. These marks can't tell whether your new "
                       "LLM-as-a-judge agrees with you less."),
          "no_drop": (f"Compared with before: no drop bigger than {NO_DROP} percentage points "
                      "for your new LLM-as-a-judge.")}
# no drop, with the side that rose; both rose: better (result_line)
ROSE_ON = ", and it agrees with you more on the answers you {side}."
BOTH_ROSE = "Compared with before: better. Your new LLM-as-a-judge agrees with you more."
# worse, with the side or sides that dropped (result_line)
WORSE_ON = "Compared with before: worse. Your new LLM-as-a-judge agrees with you less on "
TABLE_WORDS = {"worse": "Worse", "not_sure": "Not sure", "no_drop": "No big drop",
               "better": "Better"}
BETTER_LINE = "Better: your new LLM-as-a-judge agrees with you more on this side."
TABLE_HEAD = ("Agreed with you:", "Old LLM-as-a-judge", "New LLM-as-a-judge")
COLUMNS = (24, 21, 21)  # the table's columns line up for 1- to 3-digit counts, within 80
SIDES = (("passed", "Pass", "pass"), ("failed", "Fail", "fail"))  # group, what you said

CONFIG_NEWER = ("Your LLM-as-a-judge's settings changed after your last eval run, so the grades "
                "judgekeeper has are out of date.")
LOCK_NEWER = ("Your eval tool was updated after your last eval run, so your newest results come "
              "from the old version. judgekeeper compared no grades.")
SAME = "Same model, same rule, same eval tool."
BACK_TO_CHECKED = "Your results are back to the grades your marks were checked with."
SAME_GRADES = "Same model, same grades on your marked answers, same eval tool."  # no rule
NEXT_NEW_ANSWERS = ("Next: run `{program}` to mark the new answers in your results, then run "
                    "`{command}` again.")
NOT_SET_UP = "You have not marked enough answers yet for a re-check."
# ...and how many there are and how many it needs, in Measure's words (front.NEEDS_EACH_KIND)
SO_FAR = "{so_far} so far: {p} Pass, {f} Fail."
NONE_MARKED = "You have not marked any answers yet."
NEEDS = "A re-check needs at least {n} Pass and {n} Fail marks from you."
KEPT_NAME = ("{name} is in {where}, so judgekeeper keeps only its name. Give its path again to "
             "check it next time.")
NAME_ONLY = {"theirs": "another person's home folder",
             "yours": "a folder whose path holds your user name"}
PICKS_WARNING = ("You've used these marks to choose {n}, so they may now make your "
                 "LLM-as-a-judge look better than it is.")
ONE_RUN = "One run, so a small change may be a coincidence."
# Did the check move? Said when its setup changed. Written for an LLM-as-a-judge: for another
# check grader_words.swap says "check" (links.said, _print).
MOVED = {
    "worse": ("Your LLM-as-a-judge moved: on the {n} answers labelled by the people marking, it "
              "agrees with them less than before."),
    "no_drop": ("Your LLM-as-a-judge did not get worse on the {n} answers labelled by the "
                "people marking. If your scores changed, look at the answers of your agent or "
                "chatbot first."),
    "better": ("Your LLM-as-a-judge now agrees with the people marking more than before, on the "
               "{n} answers they labelled."),
    "not_sure": ("Too early to tell whether your LLM-as-a-judge moved. These {n} labels can't "
                 "rule out a drop of up to {d} points."),
}
# The same when the marks are yours (the page, --labels), as the table says ("Agreed with you")
MOVED_YOURS = MOVED | {
    "not_sure": ("Too early to tell whether your LLM-as-a-judge moved. These {n} marks can't "
                 "rule out a drop of up to {d} points."),
    "worse": ("Your LLM-as-a-judge moved: on the {n} answers you marked, it agrees with you "
              "less than before."),
    "no_drop": ("Your LLM-as-a-judge did not get worse on the {n} answers you marked. If your "
                "scores changed, look at the answers of your agent or chatbot first."),
    "better": "Your LLM-as-a-judge now agrees with you more than before, on the {n} answers you marked.",
}
NONE_IN = ("None of your {n} is in your new results. judgekeeper matches a marked answer "
           "only when the question and the answer text are the same, word for word.")
NEXT_GIVEN = ("Next: run `{command} " + "<new results file>" + "`, or run `{command}` in your "
              "project folder to read the newest results.")
OWN_RESULTS = "your own results file"  # marks on a plain table, or a file read with a map
NEXT_STORE = "Next: run `{command} {store}`. It reads the newest run."
# The new MLflow run's scorer has another name: the same step from fix and check
NAMED_AGAIN = ("evaluate the same traces again with your LLM-as-a-judge under the name {name}, "
               "the one your marks test (`mlflow.genai.evaluate()`), then run "
               "`{command} {store}`. It reads the newest run.")
NONE_GRADED = ("None of your {n} has a grade in your new results: {e} {are} there with no "
               "decision from your LLM-as-a-judge{why}.")
NO_DECISION = "{e} of them {are} there with no decision from your LLM-as-a-judge{why}."
SUCH_AS_ERROR = " (such as an error)"  # only when one of them was an error
LEFT_OUT = "{k} of your {n} had no grade in your new results, so judgekeeper left {them} out."
BY_TEXT = ("It matches a marked answer only when the question and the answer text are the "
           "same, word for word.")
NOT_IN = f"{LEFT_OUT} {BY_TEXT}"  # BY_TEXT only when some of them were not found
NEWER = ("Newer {tool} results are in {file}, outside your saved choice. To check them: "
         "`{command} {file}`.")
CHANGED = ("Your new results ask {c} of those questions again with a different answer: your "
           "eval wrote new answers, and judgekeeper compares only the answers you marked.")
EARLIER = ("{k} of your marked answers {have} no grade from your old LLM-as-a-judge, so "
           "judgekeeper left {them} out of the table.")
TOO_FEW = ("Compared with before: can't tell yet. Your new results hold {p} of the answers you marked Pass and "
           "{f} you marked Fail. A re-check needs {need} of each.")
# A plain run on results `check` can't tell from (too_few_here): the marks still test the old
FEW_HERE = ("Your new results hold {p} of the answers you marked Pass and {f} you marked Fail. A "
            "re-check needs {need} of each, so this result has not changed.")
# Running the eval again makes new answers, which can't be compared: grade the marked ones
WROTE_NEW = "Your eval wrote new answers, so there's nothing to compare."
GRADE_MARKED = f"{WROTE_NEW} Grade the answers you marked instead:"  # before the steps
GRADE_SAME = "Grade the answers you marked:"  # too few, and none of them asked again
# The same on a plain run, whose grades can still be compared with the results before
WROTE_NEW_HERE = "Your eval wrote new answers, and your marks are on the old ones."
NEXT_NOT_MARKED = "Next: {regrade}. Or start over on your new answers with `{new}`."
NEXT_SAME = "Next: nothing to do. Run `{command}` again after you change your LLM-as-a-judge."
# A results file given: the next change makes new results, never this file again
NEXT_SAME_FILE = ("Next: nothing to do. After you change your LLM-as-a-judge again, run "
                  "`{command}`.")
NEW_RESULTS = "<new results file>"
# After a check took on the new judge: the result when it changed or is not good enough yet
RESULT_NOW = "Your result is now: {verdict}"
NEXT_NOT_SURE = "mark more answers with `{mark}`, then run `{command}` again."  # held
# after grades taken in (took_left): no change to say
NEXT_TOOK_EARLY = "your result is too early to tell. Mark more answers with `{mark}`."
NEXT_EVAL = "Next: run your eval again, then run `{command}`."
NEXT_RUN_EVAL = "Next: run your eval once, then run `{command}` again."
CHOOSE = f"they need a choice first, such as which results to read: run `{program()}` to make it"
NEXT_CHOOSE = f"Next: run `{program()}` to make that choice, then run `{{command}}` again."
NEXT_WORSE = "go back to {back}, or try another change and run `{command}` again."
# ...the same model and rule (in the results), graded again: there is no old one to go back to
NEXT_WORSE_SAME = ("the same model and rule gave different grades, so make your rule clearer. "
                   "Grade your marked answers again, then run `{command}`.")
# A judge whose results hold no rule (a table): it changes only where the eval keeps it
NEXT_WORSE_TABLE = "go back to your old LLM-as-a-judge or change its rule, {regrade}"
# ...and no model named either: the grades may have changed with the same one
NEXT_WORSE_UNNAMED = "change your LLM-as-a-judge's rule, or {regrade}"
MARKED_WITH = "the LLM-as-a-judge you marked with"
# A pass mark tried with --pass-if alone came out worse: the old one stays, nothing to grade
NEXT_MARK_STAYS = ("nothing to do. Your pass mark stays {rule}. To try another, run "
                   "`{check} --pass-if {other}`.")  # other: quoted (quote_arg)
# The marks test another judge now (taken on, or back to the marked one): the marking page,
# which showed the one before, closes (_close_page)
PAGE_CLOSED = ("Your marking page closed. It showed the LLM-as-a-judge from before this check. "
               "To open it for the LLM-as-a-judge in use now, run `{mark}`.")
PAGE_NO_ANSWER = ("Your marking page didn't answer, so it may still show a different "
                  "LLM-as-a-judge. To open it with this one, run `{stop}`, then `{mark}`.")
# ...the same model and rule, its new grades taken on: the page showed the older grades
PAGE_CLOSED_GRADES = ("Your marking page closed because it showed your older grades. To open "
                      "it with the new grades, run `{mark}`.")
PAGE_NO_ANSWER_GRADES = ("Your marking page didn't answer, so it may still show your older "
                         "grades. To open it with the new grades, run `{stop}`, then `{mark}`.")
SWITCHED = ("Your results now come from {new}, not {old}.",
            "judgekeeper can't compare LLM-as-a-judge results across two eval tools.")
NEXT_FRESH = "Next: run `{command}` to start fresh with {new}."
STEP = "Step 4 of 4: Re-check"


_n = plural  # textio.plural


def _pct(x: float | None) -> str:
    return "unknown" if x is None else percent(x)


def _day(stamp: str | None) -> str | None:
    """"12 Oct" for a UTC stamp, in local time."""
    try:
        made = datetime.strptime(stamp or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    local = find.local(made)
    return f"{local.day} {MONTHS[local.month - 1]}"


# What is there ----------------------------------------------------------------------------------

@dataclass
class State:
    ws: Workspace
    path: str
    data: dict  # start.json
    marks: dict[str, str]  # answer id -> "pass" or "fail"
    saved: dict  # judge.json (judge_setup.read)
    lines: list[str] = field(default_factory=list)  # what is said, in order
    pass_if: str | None = None  # `check --pass-if`: the pass mark to read the scores with

    @property
    def enough(self) -> bool:
        values = list(self.marks.values())
        n_pass, n_fail = values.count("pass"), values.count("fail")
        return min(n_pass, n_fail) >= targets.ROUGH


def _state(path: str) -> State | None:
    """What .judgekeeper/ holds, or None when marking never started there."""
    from judgekeeper.project import project_of as _project

    given = Path(path)
    if not given.exists():
        return None
    ws = Workspace(_project(given))
    if not ws.start.is_file():
        return None
    try:
        data = ws.data()
        saved = judge_setup.read(ws)
    except (OSError, ValueError):
        return None
    if saved is None or not isinstance(data, dict):
        return None
    counted = batches.counted_labels(data, marks.read(ws.marks).counted())  # not a new batch's
    return State(ws=ws, path=path, data=data, marks=counted, saved=saved)


def _newest(state: State):
    """The judge of the marks in the newest results (start.find_judge, with nothing asked),
    or the reason it can't be read, in one line."""
    data = state.data
    root = state.ws.root
    pm = data.get("pass_mark") or {}
    fp = data.get("fingerprint") or {}
    options = {"metric": data.get("metric"), "label_map": data.get("label_map"),
               "pass_if": state.pass_if or (pm.get("rule") if pm.get("source") == "pass_if"
                                            else None),
               "store": data.get("mlflow_store"), "experiment": data.get("experiment")}
    try:
        where = root
        if start._saved(root) is None:
            options["tool"] = data.get("tool")
            where = start.results_path(root, data)  # a file given by path: read there
        given = start.given_model(fp, root)
        try:
            found = start.find_judge(where, judge_model=given, talk=_ChoosingTalk(), **options)
        except start.StartError:
            if given is None:
                raise
            found = start.find_judge(where, talk=_ChoosingTalk(), **options)  # the results
            # name it now
        return (start.rebased(found, root) if where != root else found), None
    except _Choose as e:
        return None, _folder_choice(Path(root), data.get("tool"), e)
    except (start.StartError, start.Stop, RecordsError, OSError, ValueError) as e:
        tool = data.get("tool")
        if tool in find.TOOLS and not find.search(root).readable(tool):
            name = "" if tool == "table" else f"{find.NAMES.get(tool, tool)} "
            return None, f"judgekeeper finds no {name}results in this folder ({Path(root).name})"
        why = scrub(str(e)) if str(e) and not isinstance(e, start.Stop) else CHOOSE
        return None, (f"judgekeeper can't read your LLM-as-a-judge {data.get('metric')} in your "
                      f"newest results: {why}")


class FolderChoice(str):
    """_newest's why when the newest results are in more than one folder (start._choose_folder):
    `lines`, said as plain `judgekeeper` says them, and the Next line with a `check <file>`
    command for each folder's newest results."""

    lines: list[str]
    next_step: str


class _ChoosingTalk(start.Talk):
    """find_judge's talk for check: nothing said, nothing asked; a choice of folders is kept
    (FolderChoice)."""

    def __init__(self):
        super().__init__(quiet=True)

    def choose(self, title, options, flag_hint, ask="Which one?", flag=None, values=(),
               what=None, keep=0) -> int:
        if flag == "PATH":
            raise _Choose(title, list(options), list(values), what)
        return super().choose(title, options, flag_hint, ask, flag, values, what, keep)


class _Choose(Exception):
    def __init__(self, title: str, options: list[str], values: list[str], what: str | None):
        super().__init__(title)
        self.title, self.options, self.values, self.what = title, options, values, what


def _folder_choice(root: Path, tool: str | None, e: _Choose) -> FolderChoice:
    """The lines plain `judgekeeper` says for the choice `e`, with `check <file>` commands:
    each folder's newest results file (the value itself when it is a file)."""
    readable = sorted(find.search(root).readable(tool) if tool else [], key=lambda r: r.date(),
                      reverse=True)  # newest first, as start._locate orders them
    files = []
    for value in e.values:
        newest = next((r for r in readable if start._eval_folder(r) == value), None)
        files.append(newest.rel if newest is not None else value)
    commands = [f"`{program('check')} {runnable(f, labels=False)}`" for f in files]
    names = ", ".join(quote_arg(str(v)) for v in e.values)
    out = FolderChoice(e.title)
    out.lines = [e.title, *(f"  {o}" for o in e.options)]
    out.next_step = f"Next: choose {e.what} ({names}), then run {start.some(commands)}."
    return out


class OtherName(str):
    """read_given's why when the results name their LLM-as-a-judge otherwise: Fix's Next line
    then says the name to grade under."""


def _graded_again(path: Path) -> bool:
    """Whether `path` is marked-answers.csv graded again: its question and answer columns
    with a verdict column, read as a table (table.as_marked)."""
    from judgekeeper.table import as_marked

    return (path.suffix.lower() in find.TABLE_SUFFIXES
            and find.is_table(as_marked(find.table_columns(path))))


def read_given(state: State, path: Path):
    """The judge of the marks in the results file `path`, read as step 1 reads results (the
    same eval tool, the same LLM-as-a-judge): (found, None), or (None, why in one line) when
    it is another tool's, holds no such judge, or can't be read."""
    data = state.data
    pm = data.get("pass_mark") or {}
    fp = data.get("fingerprint") or {}
    tool, metric = data.get("tool"), data.get("metric")
    options = {"metric": metric, "label_map": data.get("label_map"),
               "pass_if": state.pass_if or (pm.get("rule") if pm.get("source") == "pass_if"
                                            else None),
               "judge_model": start.given_model(fp, state.ws.root),
               "experiment": data.get("experiment")}
    name = _results(tool)
    shown = Path(path).name
    try:
        kind = find.classify_file(Path(path))
        if kind is None and tool == "table" and _graded_again(Path(path)):
            kind = options["tool"] = "table"
    except (OSError, ValueError):
        kind = None
    if kind is not None and kind != tool and tool != "mapped":
        return None, _other_tool(shown, kind, tool)
    saved = start._saved(state.ws.root) if tool == "mapped" else None
    if saved is not None:  # read with the map judgekeeper.toml keeps, the file given
        from dataclasses import replace

        try:
            rel = Path(path).resolve().relative_to(Path(state.ws.root).resolve()).as_posix()
        except ValueError:
            return None, (f"{shown} is outside your project. judgekeeper reads results only "
                          "inside it.")
        options["saved"] = replace(saved, file=rel)
    where = state.ws.root if saved is not None else path
    try:
        try:
            found = start.find_judge(where, **options)
        except start.StartError:
            if options["judge_model"] is None:
                raise
            # a model given on an earlier run is only used while the results don't name one
            found = start.find_judge(where, **{**options, "judge_model": None})
    except start.StartError as e:
        err = scrub(str(e)).rstrip(".")
        why = (f"{err}, so judgekeeper can't read it." if err.startswith(f"{shown} ")
               else f"judgekeeper can't read {shown} as {name}: {err}.")
        return None, OtherName(why) if e.drop == "--metric" else why
    except (start.Stop, RecordsError, OSError, ValueError):
        return None, (f"judgekeeper can't read {shown} as {name} with your "
                      f"LLM-as-a-judge {metric}.")
    if saved is None:  # the project is where .judgekeeper/ is, not the file's folder
        found = start.rebased(found, state.ws.root)
    if found.tool != tool:
        return None, _other_tool(shown, found.tool, tool)
    if scrub(found.metric) != scrub(metric):  # start.json keeps it with keys hidden
        return None, OtherName(f"{shown} has no LLM-as-a-judge named {metric}, the one your "
                               "marks test.")
    return found, None


def _results(tool: str | None) -> str:
    """A tool's results as words: "promptfoo results", "a results file"."""
    return "a results file" if tool == "table" else \
        f"{find.NAMES.get(tool or '', tool)} results"


def _new_results(tool: str | None) -> str:
    """What NEXT_GIVEN asks for: "your new promptfoo results", "your new results file"."""
    if tool in ("table", "mapped"):
        return "your new results file"
    return f"your new {find.NAMES[tool]} results" if tool in find.NAMES else "your new results"


def _other_tool(shown: str, kind: str, tool: str | None) -> str:
    """`shown` holds `kind` results, while the marks are on `tool`'s."""
    held = f"is {_results(kind)}" if kind == "table" else f"holds {_results(kind)}"
    ours = OWN_RESULTS if tool in ("table", "mapped") else _results(tool)
    return (f"{shown} {held}, but your marks are on {ours}. judgekeeper compares an "
            "LLM-as-a-judge only within one eval tool.")


def _configs(found) -> list[Path]:
    """The files the judge comes from: promptfoo's config, Inspect's task file."""
    root = Path(found.root)
    if found.tool == "promptfoo":
        return [root / n for n in find.PROMPTFOO_CONFIGS]
    if found.tool == "inspect" and found.task_file:
        return [root / found.task_file]
    return []


def _newer(configs: list[Path], newest: Path) -> Path | None:
    """The first of `configs` that is newer than the results file `newest`."""
    try:
        results = newest.stat().st_mtime
    except OSError:
        return None
    for f in configs:
        try:
            if f.is_file() and f.stat().st_mtime > results:
                return f
        except OSError:
            continue
    return None


def _lock_newer(state: State, old: dict, new: dict, newest: Path | None) -> bool:
    """Whether the eval tool's version changed only in a lockfile written after the newest
    results: they were made by the old version, so they can't re-check the new one."""
    if old.get("tool_version") == new.get("tool_version") or new.get("version_from") != \
            "lockfile" or newest is None:
        return False
    root = Path(state.ws.root)
    locks = [root / n for n in LOCKFILES if n != "judgekeeper.toml"]
    locks += list(root.glob("requirements*.txt"))
    try:
        results = newest.stat().st_mtime
    except OSError:
        return False
    return any((st := judge_setup.lock_stat(f)) is not None and st.st_mtime > results
               for f in locks)


def _config_newer(found) -> Path | None:
    """The file the judge comes from, when it is newer than the newest results."""
    return _newer(_configs(found), found.results[0].path)


# The setup of the newest results, remembered -----------------------------------------------------

def _file_part(h, path: Path, st: os.stat_result) -> None:
    h.update(f"{st.st_size}\0".encode())
    try:
        with open(path, "rb") as f:
            if st.st_size <= WHOLE:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
                return
            h.update(f"{st.st_mtime_ns}\0".encode())
            h.update(f.read(ENDS))
            f.seek(-ENDS, os.SEEK_END)
            h.update(f.read(ENDS))
    except OSError:
        h.update(b"unreadable\0")


def files_signature(paths) -> str | None:
    """A hash of what `paths` hold now: a file up to WHOLE bytes by its content, a bigger one
    by its size, modified time and both ends; a folder (an MLflow store) by the name, size and
    modified time of everything in it. None when a folder holds more than MAX_ENTRIES."""
    h = hashlib.sha256()
    entries = 0
    for path in sorted({Path(p) for p in paths}, key=str):
        h.update(str(path).encode("utf-8", "surrogatepass") + b"\0")
        try:
            st = path.stat()
        except OSError:
            h.update(b"none\0")
            continue
        if not stat.S_ISDIR(st.st_mode):
            _file_part(h, path, st)
            continue
        for folder, dirs, files in os.walk(path):  # never follows a link
            dirs.sort()
            for name in sorted(dirs + files):
                entries += 1
                if entries > MAX_ENTRIES:
                    return None
                try:
                    st = os.lstat(os.path.join(folder, name))
                except OSError:
                    continue
                rel = os.path.relpath(os.path.join(folder, name), path)
                h.update(f"{rel}\0{st.st_size}\0{st.st_mtime_ns}\0".encode("utf-8",
                                                                         "surrogatepass"))
    return h.hexdigest()


def _key(state: State, read: list[str]) -> str | None:
    """What the setup of the newest results depends on, as one hash: the results judgekeeper
    finds and the ones it read last time, the lockfiles and judgekeeper.toml, how start.json
    says to read them, and judgekeeper's own version. None when it can't be told cheaply."""
    root = state.ws.root
    found = find.search(root)
    if found.stopped:
        return None
    paths = {str(r.path) for rs in found.results.values() for r in rs} | set(read)
    paths |= {str(root / n) for n in LOCKFILES} | {str(p) for p in root.glob("requirements*.txt")}
    paths |= {p + "-wal" for p in list(paths)}  # an SQLite store writes here first
    signature = files_signature(paths)
    if signature is None:
        return None
    data = state.data
    how = {k: data.get(k) for k in ("tool", "metric", "label_map", "pass_mark", "mlflow_store")}
    fp = data.get("fingerprint") or {}
    how["given"] = start.given_model(fp, state.ws.root)
    how["env"] = {v: os.environ.get(v) for v in (*find.RESULTS_VARS.values(),
                                                 "MLFLOW_TRACKING_URI")}
    text = json.dumps([__version__, how, signature], sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _seen(ws: Workspace) -> dict:
    try:
        data = loads((ws.dir / SEEN).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    ok = (isinstance(data, dict) and data.get("judgekeeper_version") == __version__
          and isinstance(data.get("setup"), dict) and isinstance(data.get("read"), list))
    return data if ok else {}


_from_root = kept_path  # results-seen.json's paths: from the project folder
_at_root = kept_at  # read back (an older file's whole path stays)


def _remember(state: State, found, setup: dict) -> None:
    """results-seen.json: the setup of the results just read, and what it depends on."""
    root = state.ws.root
    read = [str(r.path) for r in found.results]
    try:
        key = _key(state, read)
        if key is None:
            return
        path = state.ws.dir / SEEN
        marks._refuse_links(path)
        write_replacing(path, json.dumps({
            "judgekeeper_version": __version__, "key": key, "setup": setup,
            "setup_hash": judge_setup.hash_of(setup),
            "read": [scrub(_from_root(p, root)) for p in read],
            "newest": scrub(_from_root(found.results[0].path, root)),
            "configs": [scrub(_from_root(p, root)) for p in _configs(found)],
            "covered": False}, indent=2, ensure_ascii=False) + "\n")
    except (OSError, ValueError, marks.MarksError):
        pass  # the next check reads the results again


def _covered(ws: Workspace) -> None:
    """results-seen.json's results hold enough of the marked answers: the next check may
    trust it without reading them (until then it reads them, to say why not)."""
    seen = _seen(ws)
    if seen and not seen.get("covered"):
        try:
            path = ws.dir / SEEN
            marks._refuse_links(path)
            write_replacing(path, json.dumps({**seen, "covered": True}, indent=2,
                                             ensure_ascii=False) + "\n")
        except (OSError, ValueError, marks.MarksError):
            pass


@dataclass
class Now:
    """The judge in the newest results: its setup, its config when that is newer than the
    results, and the results themselves when they were read (None: remembered)."""
    setup: dict
    config: Path | None
    found: object | None = None
    newest: Path | None = None  # the newest results file (or store)
    read: list[Path] | None = None  # every results file found, newest first (remembered too)


def _now(state: State) -> tuple[Now | None, str | None]:
    """(the judge in the newest results, None), from results-seen.json when nothing it
    depends on changed; else read, and remembered. (None, why) when it can't be read."""
    seen = None if state.pass_if else _seen(state.ws)  # a pass mark given: read with it
    root = state.ws.root
    if seen and seen.get("covered"):
        try:
            same = _key(state, [_at_root(str(p), root) for p in seen["read"]]) == seen.get("key")
        except (OSError, ValueError, TypeError):
            same = False
        if same and isinstance(seen.get("newest"), str):
            configs = [Path(_at_root(str(p), root)) for p in seen.get("configs") or []]
            newest = Path(_at_root(seen["newest"], root))
            read = [Path(_at_root(str(p), root)) for p in seen["read"]]
            return Now(seen["setup"], _newer(configs, newest), newest=newest, read=read), None
    found, problem = _newest(state)
    if found is None:
        return None, problem
    setup = judge_setup.of(found)
    if not state.pass_if:  # the results as they read without it
        _remember(state, found, setup)
    return Now(setup, _config_newer(found), found, found.results[0].path,
               [r.path for r in found.results]), None


def _change_lines(old: dict, new: dict, changed: list[str], full: bool) -> list[str]:
    """What changed, first on the screen: a model change on its own line under its heading,
    so the two names can be read; any other change in one line."""
    if judge_setup.tool_only(old, new):
        line = f"Your eval tool changed: {judge_setup.tool_words(old, new)}."
        if full:
            line += " Your LLM-as-a-judge's rule and model are the same."
        return [line]
    if len(changed) == 1 and changed[0].startswith("model "):
        return ["Your LLM-as-a-judge's model changed:", f"  {changed[0][len('model '):]}"]
    return [f"Your LLM-as-a-judge changed: {', '.join(changed)}."]


def _command(state_or_path) -> str:
    path = state_or_path.path if isinstance(state_or_path, State) else state_or_path
    return " ".join((program("check"),
                     *([] if str(path) == "." else [runnable(str(path), labels=False)])))


IN_FILE = "checked_in_file"  # start.json: the judge taken on came in a results file given


def next_in_file(ws: Workspace) -> bool:
    """Whether the next change comes in a new results file (start.json's IN_FILE, which
    _adopt keeps): a plain `check` reads the file taken on again, so the Next line names
    `check <new results file>` (front.result_next)."""
    try:
        return ws.data().get(IN_FILE) is True
    except (OSError, ValueError, AttributeError):
        return False


def _new_file(state: State) -> bool:
    """Whether the next change comes in a new results file: a results file was given, not
    an MLflow store (mlruns/, mlflow.db), which takes the next run itself."""
    return given_results(state.path) and state.data.get("tool") != "mlflow"


def _next_change(state: State) -> str:
    """`check` for the next change: the same folder or store, or a new results file."""
    if _new_file(state):
        return f"{program('check')} {NEW_RESULTS}"
    return _command(state)


def next_as_plain(state: State, r: dict | None, found) -> tuple[list[str], str]:
    """What the plain run right after says as its Next step (front.result_next, the one
    place it is decided), with the lines before it, for the marks' result `r` as `check` left
    it (_from_marks: no verdict when too few marks count, some of them perhaps waiting for the
    new LLM-as-a-judge's grades), from `check`'s own commands: the same steps, run from here.
    The answers in the results (`found`) never marked are a batch the plain run adds for
    marking first (batches.add): they wait as its newer answers do."""
    from judgekeeper import batches, front

    if r is not None and (n := len(batches.new_answers(state.ws, found))):
        kept = r.get("batches") or {}
        r = {**r, "batches": {**kept, "waiting": (kept.get("waiting") or 0) + n}}

    mark = mark_here(state.ws)  # as the plain run names it: it reads the file taken on
    return front.result_next(state.ws, r, mark=mark, fix=_fix_command(state),
                             check=_command(state),
                             run=mark.replace(program("mark"), program(), 1))


def _fix_command(state: State) -> str:
    """`fix` for this project, as the plain run names it (front._fix_command): the folder when
    it is one other than this; given a results file, `fix` finds the project from here."""
    if given_results(state.path):
        return program("fix")
    return _command(state).replace(program("check"), program("fix"), 1)


def _next_same(state: State) -> str:
    """The Next line when nothing is to do until the LLM-as-a-judge changes again."""
    then = NEXT_SAME_FILE if _new_file(state) else NEXT_SAME
    return then.format(command=_next_change(state))


def _away(ws: Workspace) -> bool:
    """Whether this runs in a folder other than the project's."""
    try:
        return Path(ws.root).resolve() != Path.cwd().resolve()
    except OSError:
        return True


def _run_in(ws: Workspace, file: str, away: bool) -> str:
    """"run `judgekeeper check FILE`" for FILE named from the project folder; when this runs
    in another folder (`away`), "in your project folder, run ..." with the program named from
    there."""
    if away:
        return f"in your project folder, run `{program_in(ws.root, 'check')} {file}`"
    return f"run `{program('check')} {file}`"


def _here(ws: Workspace, subcommand: str = "") -> str:
    """program(subcommand), given the project folder when this runs in another folder: the
    command runs where it is printed."""
    if not _away(ws):
        return program(subcommand)
    return f"{program(subcommand)} {runnable(os.path.abspath(ws.root), labels=False)}"


# The paired test --------------------------------------------------------------------------------

def _old_verdicts(state: State, old: dict) -> dict[str, str]:
    """The old judge's (`old`, a setup) verdicts on the marked answers: the last check's for
    that setup, else start.json's: the grades of the judge judge.json keeps (_adopt), or for
    the judge the marks were made on the grades they were made on (`picked`). Never another
    judge's grade as this one's: a mark it never graded is left out."""
    data = state.data
    pool = {q["id"]: q["group"] for q in data.get("queue") or []}
    setup_hash = judge_setup.hash_of(old)
    if setup_hash != state.saved["setup_hash"]:
        marked = _marked_setup(state.ws)
        if marked is None or judge_setup.hash_of(marked) == setup_hash:
            picked = (data.get("picked") or {}).get("groups") or {}
            late = _batches_after_check(state.ws, data)  # graded by a judge taken on since
            batch = batches.of(data)
            pool.update(picked)
            pool = {i: g for i, g in pool.items() if batch.get(i, 1) not in late}
        else:  # a judge taken on after the marks began: only the grades it gave
            pool = {}
    else:  # never an earlier judge's grade as this one's
        for i in data.get("earlier_grades") or []:
            pool.pop(i, None)
    return {**pool, **_read_verdicts(state.ws, setup_hash)}


def _batches_after_check(ws: Workspace, data: dict) -> set[int]:
    """The batches of answers added after the first check since the marks began: the judge
    the marks were made on never graded them."""
    since = str((marks.read(ws.marks).header or {}).get("created_at") or "")
    first = next((str(x.get("time") or "") for x in _history(ws)
                  if str(x.get("time") or "") >= since), None)
    if first is None:
        return set()
    return {b["batch"] for b in data.get("batches") or []
            if isinstance(b, dict) and isinstance(b.get("batch"), int)
            and str(b.get("added_at") or "") > first}


def _picks(state: State) -> tuple[dict[str, tuple[int, str]], dict[tuple[int, str], int]]:
    """(the stratum each mark was picked from, the strata's sizes) (batches.strata): its batch
    and start.json's queue group, or the group a re-check kept (start_label.picked_numbers)."""
    return batches.strata(state.data)


def _rates(marked: dict[str, str], verdicts: dict[str, str], picked: dict,
           pool: dict) -> dict:
    """TPR and TNR of `verdicts` on the marks, re-weighted by the strata (or groups) they were
    picked from (weighted.general_strata): the numbers the report shows."""
    items = [(picked.get(i, v), marked[i], v) for i, v in verdicts.items() if i in marked]
    if not items or not sum(pool.values()):
        return {"tpr": None, "tnr": None}
    out = weighted.general_strata(items, pool, draws=200)
    return {"tpr": out["tpr"], "tnr": out["tnr"]}


def groups(marked: dict[str, str], old: dict[str, str], new: dict[str, str],
           picked: dict[str, str] | None = None, pool: dict[str, int] | None = None) -> dict:
    """Per group of marks (passed, failed): of the marks with an old and a new verdict, how
    many each judge got right, how many went from right to wrong and from wrong to right,
    the range on the paired change and its verdict (targets.paired_verdict); and each
    judge's re-weighted rate (`old_rate`, `new_rate`) when the pick groups and pool sizes are
    given."""
    both = [i for i in new if i in old and i in marked]
    rates = None
    if picked is not None and pool is not None:
        rates = (_rates(marked, {i: old[i] for i in both}, picked, pool),
                 _rates(marked, {i: new[i] for i in both}, picked, pool))
    out = {}
    for key, mark, _ in GROUPS:
        ids = [i for i in both if marked[i] == mark]
        n = len(ids)
        wrong = sum(old[i] == mark and new[i] != mark for i in ids)
        right = sum(old[i] != mark and new[i] == mark for i in ids)
        g = {"n": n, "old_right": sum(old[i] == mark for i in ids),
             "new_right": sum(new[i] == mark for i in ids),
             "old": sum(old[i] == mark for i in ids) / n if n else None,
             "new": sum(new[i] == mark for i in ids) / n if n else None,
             "now_wrong": wrong, "now_right": right, "verdict": "not tested"}
        if n:
            paired = targets.paired_verdict(right, wrong, n)
            if paired["verdict"] == "no_drop" and paired["low"] > targets.NO_DROP_MARGIN:
                paired["verdict"] = "better"  # the whole range is a rise of more than the margin
            g.update(verdict=paired["verdict"], change=paired["change"], low=paired["low"],
                     high=paired["high"], exit_worse=paired["exit_worse"])
        if rates is not None:
            rate = "tpr" if mark == "pass" else "tnr"
            g.update(old_rate=rates[0][rate], new_rate=rates[1][rate])
        out[key] = g
    return out


# After a rule change: marks made after it (they were not looked at to write it) ---------------

WRITTEN_FROM = ("This includes marks you looked at to write this rule, so it may read a few "
                "points high.")
# true of every pass-mark change, whoever picked it (fix tests one on the marks it shows)
WRITTEN_FROM_MARK = ("If you picked this pass mark by looking at your marks, this may read a few "
                     "points high.")
# `check --pass-if` on a judge whose pass mark is not read with --pass-if
NO_SCORES = ("--pass-if sets the pass mark for an LLM-as-a-judge that gives scores. Yours gives "
             "Pass or Fail, so run `{check}` without it.")
MARK_SET_IN = {  # where a pass mark not given with --pass-if is changed (start_fix.where_lines)
    "eval": "is set in your eval, so change it there, run your eval, then run `{check}`",
    "toml": "is set in judgekeeper.toml [start], so change pass_mark there, then run `{check}`"}
MARK_ELSEWHERE = "--pass-if is only for a pass mark you gave with --pass-if. Yours {where}."
NEXT_MARK_ELSEWHERE = "your pass mark {where}."  # a plain run given --pass-if for one of those


def mark_set_in(pm: dict, check: str) -> str:
    """MARK_SET_IN for start.json's pass mark `pm`: judgekeeper.toml [start] for a mapped
    file's saved mark, else the eval."""
    toml = pm.get("source") == "mapped" and not pm.get("key")
    return MARK_SET_IN["toml" if toml else "eval"].format(check=check)
AFTER_NONE = "{said}."
AFTER_MORE = " Mark more answers to see it on answers it was not written for."
AFTER_NUMBERS = 10  # of each kind: their numbers are shown
AFTER_HEADLINE = 15  # of each kind: they decide the verdict


def _checked_before(state: State, old: dict, new: dict) -> list[str]:
    """The times this same change was checked before (history.jsonl)."""
    pair = (judge_setup.hash_of(old), judge_setup.hash_of(new))
    return [str(x.get("time") or "") for x in _history(state.ws)
            if (judge_setup.hash_of(x.get("before") or {}),
                judge_setup.hash_of(x.get("after") or {})) == pair]


def _first_seen(state: State, old: dict, new: dict) -> str:
    """When this change was first checked, else now."""
    return min(_checked_before(state, old, new), default=utc_now())


def _made_after(state: State, since: str, tested: dict[str, str]) -> dict[str, str]:
    """The marks made after `since` that the new judge was tested on: {id: mark}."""
    last = marks.read(state.ws.marks).last
    return {i: m for i, m in state.marks.items()
            if i in tested and str((last.get(i) or {}).get("at") or "") > since}


def _after_lines(fresh: dict[str, str], tested: dict[str, str], picked: dict[str, str],
                 pool: dict[str, int], every: bool = False, more: bool | None = None) -> list[str]:
    """The new judge on the marks made after the change: none yet, how many so far, or (with
    AFTER_NUMBERS of each) its numbers with their ranges. `every`: every answer is marked, so
    none is left to mark; `more`: a mark would count (default: not `every`)."""
    from judgekeeper.report_page import why_no_range
    from judgekeeper.start_label import side_sentence

    kinds = list(fresh.values())
    n_pass, n_fail = kinds.count("pass"), kinds.count("fail")
    if min(n_pass, n_fail) < AFTER_NUMBERS:
        said = (f"{_n(len(fresh), 'mark')} made since this change so far" if fresh
                else "No marks made since this change" + ("" if every else " yet"))
        return [AFTER_NONE.format(said=said) + (AFTER_MORE if (not every if more is None
                                                               else more) else "")]
    items = [(picked.get(i, tested[i]), fresh[i], tested[i]) for i in fresh]
    out = weighted.general_strata(items, pool)
    return [f"On marks made after this change ({n_pass} Pass, {n_fail} Fail):",
            *(f"  {side_sentence(k, out[k], out[f'{k}_interval'], why_no_range(k, every, _sizes(pool)))}"
              for k in ("tpr", "tnr"))]


def written_from(old: dict, new: dict) -> str:
    """WRITTEN_FROM, or for a change of the pass mark alone (one `fix` picked), its words."""
    return WRITTEN_FROM_MARK if mark_changed(old, new) else WRITTEN_FROM


def mark_changed(old: dict, new: dict) -> bool:
    """Whether the pass mark changed and the rule did not."""
    return (old.get("rule_hash") == new.get("rule_hash")
            and (old.get("pass_mark") or {}).get("mark")
            != (new.get("pass_mark") or {}).get("mark"))


def written_from_lines(ws: Workspace, more: bool | None = None) -> list[str]:
    """What `check` says under its result after it took on a rule (or pass mark) `fix` tested
    on these marks: WRITTEN_FROM, then the new judge on the marks made since (_after_lines),
    worked out from the marks as they are now. [] when the judge now is not one such check
    took on. The result page, report.html and Measure say it under the verdict."""
    saved = judge_setup.read(ws)
    now = saved.get("setup_hash") if isinstance(saved, dict) else None
    checks = _history(ws)
    took = [x for x in checks if isinstance(x.get("after"), dict)
            and (x.get("from_fix") or judge_setup.mark_only(x.get("before") or {}, x["after"]))
            and judge_setup.hash_of(x["after"]) == now]
    if now is None or not took:
        return []
    pair = (judge_setup.hash_of(took[-1].get("before") or {}), now)
    since = min(str(x.get("time") or "") for x in checks
                if (judge_setup.hash_of(x.get("before") or {}),
                    judge_setup.hash_of(x.get("after") or {})) == pair)
    data = ws.data()
    m = marks.read(ws.marks)
    every = {i: v for i, v in m.counted().items() if v in ("pass", "fail")}
    marked = batches.graded(data, every)  # never a mark on an answer it has not graded
    tested = {q["id"]: q["group"] for q in data.get("queue") or [] if q["id"] in marked}
    fresh = {i: marked[i] for i in tested
             if str((m.last.get(i) or {}).get("at") or "") > since}
    picked, pool = batches.strata(data)
    never = set(data.get("earlier_grades") or ())  # a mark there only waits
    if more is None:  # `more`: False while no new mark can move the result (only_wait)
        more = any(q["id"] not in every and q["id"] not in never
                   for q in data.get("queue") or [])
    return [written_from(took[-1].get("before") or {}, took[-1]["after"]),
            *_after_lines(fresh, tested, picked, pool,
                          every=every_marked(ws) and len(marked) == len(every), more=more)]


# Marks on answers the judge now has never graded (batches.graded) ----------------------------

WAIT = ("{k} of your marks wait: your new LLM-as-a-judge has no Pass or Fail grade on those "
        "answers yet.")
WAIT_NEXT = "grade all your answers with your new LLM-as-a-judge, then {run}."
WAIT_COUNT = "To count them, " + WAIT_NEXT
NO_GRADE_LEFT = ("Your new LLM-as-a-judge has no Pass or Fail grade on the answers left to "
                 "mark, so a new mark can't count yet.")
WAIT_MORE = "To count new marks, first " + WAIT_NEXT
WAIT_GROUP = "To check those marks, " + WAIT_NEXT  # one group stuck (NO_GRADE_IN), none wait
# One group still needs page marks to check the imported marks, and every answer left there
# waits ({did}: the group, as the old LLM-as-a-judge graded it; {name}: where they came from)
NO_GRADE_IN = ("Your new LLM-as-a-judge has no Pass or Fail grade on the answers left that your "
               "old one {did}, so your marks from {name} can't be checked until it grades them.")


def no_grade_left(r: dict) -> str:
    """NO_GRADE_IN for the result's `wait_group` (start_label.stuck_groups), else
    NO_GRADE_LEFT."""
    from judgekeeper.labels import GROUP_DID, names

    group = r.get("wait_group")
    if group not in GROUP_DID:
        return NO_GRADE_LEFT
    return NO_GRADE_IN.format(did=GROUP_DID[group],
                              name=names((r.get("imported") or {}).get("from") or ["a file"]))


def wait_file(ws: Workspace) -> str:
    """What the `check` that counts the marks that wait is given, named from the project
    folder: the new results file (record()'s new file, as `fix` names it); the store for
    MLflow (it reads the newest run)."""
    from judgekeeper import fix

    tool = ws.data().get("tool")
    if tool == "records":
        return fix.NEW_RECORDS
    return (fix.mlflow_store(ws) if tool == "mlflow" else None) or fix.NEW_RESULTS


def wait_command(ws: Workspace) -> str:
    """That `check`, with the program as program() names it where this is called."""
    return f"{program('check')} {wait_file(ws)}"


def wait_run(ws: Workspace) -> str:
    """WAIT_NEXT's "run `...`" for the terminal: from another folder, "in your project folder,
    run ..." with the program named from there (_run_in)."""
    return _run_in(ws, wait_file(ws), _away(ws))


def wait_lines(ws: Workspace, k: int, only: bool = False,
               none_left: str = NO_GRADE_LEFT) -> list[str]:
    """What the marking page says while `k` marks wait: WAIT, then how to count them; with
    none waiting but `only` (no answer left to mark has the new judge's grade), `none_left`
    (no_grade_left), then how to mark more. A group no mark can move is named with the wait
    too."""
    run = f"run `{wait_command(ws)}`"
    group = none_left != NO_GRADE_LEFT and only
    if k:
        return [WAIT.format(k=k), *([none_left] if group else []), WAIT_COUNT.format(run=run)]
    return [none_left, (WAIT_GROUP if group else WAIT_MORE).format(run=run)] if only else []


def _markable_left(state: State, found) -> bool:
    """Whether an answer no one marked has a Pass or Fail grade in the new results `found`: a
    mark there counts; else a new mark could only wait."""
    graded = {a.id for a in found.pool.answers if a.verdict in ("pass", "fail")}
    return any(q["id"] not in state.marks and q["id"] in graded
               for q in state.data.get("queue") or [])


def outcome(g: dict) -> str | None:
    """The check's one result from the groups' verdicts: worse if either group is, else not
    sure if either is, else no drop bigger than NO_DROP; None when no group could be tested."""
    kinds = [g[key]["verdict"] for key, _, _ in SIDES]
    if "worse" in kinds:
        return "worse"
    if "not_sure" in kinds:
        return "not_sure"
    return "no_drop" if "no_drop" in kinds or "better" in kinds else None


def table_lines(g: dict) -> list[str]:
    """The small table: per group, how many of the person's marks the old and the new judge
    agreed with, and the group's outcome word; a group with no mark re-checked says so."""
    head, old, new = (grader_words.swap(x) for x in TABLE_HEAD)  # lined up as said
    lines = [f"{head:<{COLUMNS[0]}}{old:<{COLUMNS[1]}}{new}"]
    for key, said, _ in SIDES:
        x = g[key]
        lead = f"  When you said {said}"
        if not x["n"]:
            lines.append(f"{lead:<{COLUMNS[0]}}none could be re-checked")
            continue
        was, now = f"{x['old_right']} of {x['n']}", f"{x['new_right']} of {x['n']}"
        lines.append(f"{lead:<{COLUMNS[0]}}{was:<{COLUMNS[1]}}{now:<{COLUMNS[2]}}"
                     f"{TABLE_WORDS[x['verdict']]}")
    return lines


def expect_lines(g: dict, unit_said: bool = False) -> list[str]:
    """What to expect, one line per group whose outcome says something: for Worse, by about
    how much agreement drops in every 100 answers and the range; for no big drop, the most
    it could drop, or "no drop" when it didn't drop. For Not sure, the drop seen and the
    bigger one its marks can't rule out. A clear rise in both groups is said last. The unit is "percentage points" the
    first time on the screen (`unit_said`: the result line said it), "points" after."""
    out = []
    unit = ["points" if unit_said else "percentage points"]

    def pts(n: int) -> str:
        said, unit[0] = unit[0], "points"
        return _amount(n, said)
    for key, _, said in SIDES:
        x = g[key]
        if not x["n"]:
            continue
        lead = f"On answers you {said},"
        if x["verdict"] == "not_sure" and x["change"] < 0:
            out.append(f"{lead} agreement drops by about {pts(max(1, _points(x['change'])))}, though "
                       f"these marks can't rule out a drop of up to {pts(_worst(x['low']))}.")
        elif x["verdict"] == "not_sure":
            out.append(f"{lead} no drop, though these marks can't rule out a drop of up to "
                       f"{pts(_worst(x['low']))}.")
        elif x["verdict"] == "worse":
            out.append(f"{lead} agreement drops by about {pts(_points(x['change']))} "
                       f"(somewhere between {_points(x['high'])} and {_worst(x['low'])}).")
        elif x["low"] >= 0:
            out.append(f"{lead} no drop, even at the low end of the range.")
        elif x["change"] >= 0 and not _worst(x["low"]):  # a range end of 0 once rounded
            out.append(f"{lead} no drop.")
        elif x["change"] >= 0:  # no drop seen; the range can't rule one out
            out.append(f"{lead} no drop, though these marks can't rule out a drop of up to "
                       f"{pts(_worst(x['low']))}.")
        else:
            out.append(f"{lead} agreement drops by no more than {pts(_worst(x['low']))}.")
    if all(g[key]["n"] and g[key].get("low", 0) > 0 for key, _, _ in SIDES):
        out.append("Agreement rose in both groups.")
    dropped = [said for key, _, said in SIDES if g[key]["n"] and g[key]["verdict"] == "worse"]
    rose = [said for key, _, said in SIDES if g[key]["n"] and g[key]["verdict"] != "worse"
            and g[key]["new_right"] > g[key]["old_right"]]
    if dropped and rose:  # "worse" next to a group that improved: say what decides
        out.append(f"Agreement rose on answers you {rose[0]} but dropped on answers you "
                   f"{dropped[0]}, and a clear drop in either group makes the result worse.")
    return out


def _identity_moved(state: State, found) -> bool:
    """Whether the check's fingerprint identity (JudgeFingerprint.identity) is another than
    the one the marks were made against."""
    from judgekeeper.fingerprint import JudgeFingerprint

    try:
        was = JudgeFingerprint.from_dict(state.data.get("fingerprint") or {}).identity()
        now = JudgeFingerprint.from_dict(found.fingerprint or {}).identity()
    except ValueError:
        return False
    return was != now


def moved_line(g: dict, drop: int | None, yours: bool = False) -> str | None:
    """"Did your check move": its one line from the groups' verdicts (outcome), or None when
    fewer than ROUGH answers of either kind were compared. A group whose paired range is all
    above 0, with none worse or not sure, says it rose instead of "did not get worse".
    `yours`: the marks are the person's own (_yours), so it says "you" (MOVED_YOURS)."""
    if min(g[key]["n"] for key, _, _ in SIDES) < targets.ROUGH:
        return None
    kind = outcome(g)
    if kind == "no_drop" and any(g[key].get("low", 0) > 0 for key, _, _ in SIDES):
        kind = "better"  # a group's whole range is above 0: the rise is unlikely a coincidence
    if kind not in MOVED:
        return None
    if drop is None:  # none of the marks' sizes could see a drop: the widest range end
        drop = max(_worst(g[key]["low"]) for key, _, _ in SIDES)
    return (MOVED_YOURS if yours else MOVED)[kind].format(
        n=sum(g[key]["n"] for key, _, _ in SIDES), d=drop)


def _yours(ws: Workspace) -> bool:
    """Whether every mark that counts was made on the page or brought with --labels: none of
    them came from a Label Studio export, whose marks are other people's."""
    m = marks.read(ws.marks)
    return all(m.last[i]["by"] != marks.BY_LABEL_STUDIO for i in m.counted())


def result_line(g: dict) -> str | None:
    """The check's headline (RESULT); worse names the side or sides that dropped, with how
    many of its marks the new judge agrees with, and the old one did; no drop names the side
    that rose (BOTH_ROSE: both did)."""
    kind = outcome(g)
    worse = [(key, g[key]) for key, _, _ in SIDES if g[key]["n"] and g[key]["verdict"] == "worse"]
    rose = [key for key, _, _ in SIDES if g[key]["n"] and g[key]["verdict"] == "better"]
    if kind == "no_drop" and rose:  # the table says Better there: so does the first line
        return BOTH_ROSE if len(rose) == len(SIDES) else (
            RESULT[kind].removesuffix(".") + ROSE_ON.format(side=rose[0]))
    if kind != "worse" or not worse:
        return RESULT.get(kind) if kind else None
    def on(key, x):
        return f"the answers you {key}", f"{x['new_right']} of {x['n']}, down from {x['old_right']}"
    if len(worse) == 1:
        side, counts = on(*worse[0])
        return f"{WORSE_ON}{side}: {counts}."
    return WORSE_ON + " and on ".join("{} ({})".format(*on(*w)) for w in worse) + "."


def _say_result(said: Said, g: dict) -> bool:
    """The result line; True when it said the unit ("percentage points")."""
    line = result_line(g)
    if line:
        said.para(line)
        said.say()
    return bool(line) and "points" in line


def _say_table(said: Said, g: dict, unit_said: bool = False) -> bool:
    """The table and what to expect; True when the unit has been said on screen."""
    for line in table_lines(g):
        said.say(line)
    said.say()
    lines = expect_lines(g, unit_said)
    for line in lines:
        said.para(line)
    if lines:
        said.say()
    return unit_said or any("points" in line for line in lines)


def _points(x: float) -> int:
    return points(abs(x))


def _worst(low: float) -> int:
    """The far end of a drop's range in points, rounded up so it never reads smaller than
    it is (−20.1 is 21); the rounding to 6 places keeps float noise from adding a point."""
    return math.ceil(round(-low * 100, 6)) if low < 0 else 0


def _count(k: int) -> str:
    return str(k) if k else "none"


def _amount(n: int, unit: str) -> str:
    """`n` with its unit, "points" or "percentage points": "1 point", never "1 points"."""
    return f"{n} {unit.removesuffix('s') if n == 1 else unit}"


def paired_lines(g: dict, unit: str = "percentage points") -> list[str]:
    """The verdict on one group, in counts only (never which answers changed): how many went
    from right to wrong, and from wrong to right. `unit`: "points" once the screen said
    "percentage points"."""
    wrong, right = g["now_wrong"], g["now_right"]
    if g["verdict"] == "worse":
        went = f"{wrong} {'answer' if wrong == 1 else 'answers'} went"
        return [f"Worse: {went} from right to wrong, and {_count(right)} from wrong to right.",
                (f"That is about {_amount(_points(g['change']), unit)} lower (between "
                 f"{_points(g['high'])} and {_worst(g['low'])}).")]
    if g["verdict"] == "not_sure":
        return [(f"Not sure: {_count(wrong)} went from right to wrong, and {_count(right)} from "
                 f"wrong to right. It could be up to {_amount(_worst(g['low']), unit)} worse.")]
    if g["verdict"] == "better":
        went = f"{_count(wrong)} went from right to wrong, and {_count(right)} from wrong to right."
        return [BETTER_LINE, went]
    first = (f"No drop bigger than {NO_DROP} {unit}: {_count(wrong)} went from right to "
             f"wrong, {_count(right)} from wrong to right.")
    if g["low"] >= 0:
        return [first, "No drop, even at the low end of the range."]
    if not _worst(g["low"]):
        return [first]
    return [first, ("These marks can't rule out a drop of up to "
                    f"{_amount(_worst(g['low']), 'points')}.")]


def _group_lines(key: str, g: dict, unit: str = "percentage points") -> list[str]:
    """One group: how often the old and the new judge agreed with the person's marks, then
    the verdict on the change."""
    if not g["n"]:
        return [f"  {SAID[key]}:  none could be re-checked."]
    said = SAID[key].split()[1]  # "passed" or "failed"
    return [(f"  You {said} {g['n']} {'answer' if g['n'] == 1 else 'answers'}. Your old "
             f"LLM-as-a-judge agreed with you on {g['old_right']}, your new LLM-as-a-judge on "
             f"{g['new_right']}."),
            *(f"    {line}" for line in paired_lines(g, unit))]


# Saving -----------------------------------------------------------------------------------------

def _verdicts_path(ws: Workspace, setup_hash: str) -> Path:
    return ws.dir / VERDICTS / f"{setup_hash.removeprefix('sha256:')}.jsonl"


def _read_verdicts(ws: Workspace, setup_hash: str) -> dict[str, str]:
    try:
        text = _verdicts_path(ws, setup_hash).read_text(encoding="utf-8")
    except OSError:
        return {}
    out = {}
    for raw in text.splitlines()[1:]:
        try:
            line = loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict) and line.get("verdict") in ("pass", "fail"):
            out[str(line.get("id"))] = line["verdict"]
    return out


def _save_verdicts(ws: Workspace, setup: dict, found, verdicts: dict[str, str]) -> None:
    """verdicts/<hash>.jsonl: a header with the setup and the judge's fingerprint, then one
    {id, verdict} line per answer; no text."""
    setup_hash = judge_setup.hash_of(setup)
    merged = {**_read_verdicts(ws, setup_hash), **verdicts}
    path = _verdicts_path(ws, setup_hash)
    marks._refuse_links(path)
    make_private(path.parent)
    head = scrub_value({"setup": setup, "setup_hash": setup_hash,
                        "fingerprint": dict(found.fingerprint or {}, created_at=utc_now()),
                        "judgekeeper_version": __version__})
    lines = [head] + [{"id": scrub(i), "verdict": v} for i, v in merged.items()]
    write_replacing(path, "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines))


# check ------------------------------------------------------------------------------------------

@dataclass
class Said:
    """What check says, line by line: a Next: line, or any line over 80 columns, wrapped
    (textio.wrap) under its own indent."""
    lines: list[str] = field(default_factory=list)

    def say(self, text: str = "") -> None:
        text = one_line(text)
        if not text.startswith("Next:") and len(text) <= 80:
            self.lines.append(text)
        else:
            indent = text[:len(text) - len(text.lstrip())]
            for line in wrap(text.strip(), indent=indent):
                self._say(line)
        for line in held_lines(text):  # a name left out of the command above, as data
            self._say(one_line(line))

    def para(self, text: str) -> None:
        """A line of judgekeeper's own words, wrapped at the width of the rest (textio.wrap)
        under its own indent, however long it is."""
        text = one_line(text)
        indent = text[:len(text) - len(text.lstrip())]
        for line in wrap(text.strip(), indent=indent):
            self._say(line)
        for line in held_lines(text):
            self._say(one_line(line))

    def as_is(self, text: str) -> None:
        """A line said as plain `judgekeeper` says it: never wrapped."""
        text = one_line(text)
        self._say(text)
        for line in held_lines(text):
            self._say(one_line(line))

    def _say(self, line: str) -> None:
        self.lines.append(line)


def given_results(path: str) -> bool:
    """Whether the PATH given to `check` or `fix` holds the new results: a results file, or
    an MLflow folder store (`mlruns/`), read like a file (its newest run)."""
    return Path(path).is_file() or find.is_mlflow_folder(Path(path))


def no_such(path: str) -> str:
    """Nothing at the PATH given: by its name, in the folder it was looked for in, as a line
    names a path (shown_from_here, folder_words), else "here". A name with an extension is a
    file."""
    from judgekeeper.textio import (
        ANOTHER_DRIVE,
        folder_words,
        from_here,
        home_folder_shown,
        shown_from_here,
    )

    path = scrub(path)  # as the Next line shows it: split first, a URL's password is not known
    given = Path(path)
    name = given.name or path
    what = "file" if given.suffix else "file or folder"
    if not given.name or str(given.parent) in ("", "."):
        return f"There is no {what} named {name} here."
    shown = shown_from_here(given.parent)
    if given.anchor and from_here(str(given.parent), labels=False) in ANOTHER_DRIVE:
        # named from nowhere near here: in the home folder from it (`~/...`), else from the
        # top as typed, or its own name under it
        home = home_folder_shown(given.parent)
        if home is not None:
            return f"There is no {what} named {name} in {home}."
        sep = "\\" if "\\" in path else "/"
        top = path[:len(given.anchor)]
        if given.parent == given.parent.parent:  # the top itself
            return f"There is no {what} named {name} in {top}."
        if given.parent.parent != given.parent.parent.parent:  # not right under the top
            top += "\u2026" + sep
        return f"There is no {what} named {name} in {top}{given.parent.name}{sep}."
    folder = folder_words(shown)
    if folder == shown:  # a folder's name: with its separator, as the other lines end it
        sep = "\\" if "\\" in shown else "/"
        folder = shown.rstrip("/\\") + sep
    return f"There is no {what} named {name} in {folder}."


def path_problem(path: str) -> str | None:
    """Why the PATH given to `check` or `fix` is neither a results file nor a project folder,
    in one line: nothing there (or a link to nothing), a named pipe or a device, or a folder
    inside a project. None for "." and for anything it can read."""
    from judgekeeper.project import store_above
    from judgekeeper.textio import file_kind

    if path == "." or find.is_mlflow_folder(Path(path)):
        return None
    given = Path(path)
    name = given.name or path
    if not given.exists():
        return no_such(path)
    try:
        kind = file_kind(given.stat().st_mode)
    except OSError:
        return no_such(path)
    if kind == "folder" and store_above(given.resolve()) not in (None, given.resolve()):
        return (f"{name} is a folder inside your project, not a results file or your project "
                "folder.")
    if kind not in (None, "folder"):
        return f"{name} isn't a regular file: it is a {kind}."
    return None


def _not_set_up(path: str, state: State | None, said) -> int:
    """No marks to check with: where it looked, and where the marks are when a folder above
    holds them (check run from a folder inside the project, or in .judgekeeper/)."""
    from judgekeeper.project import project_of as _project

    given = Path(path)
    if not given.exists():
        said.say(no_such(path))
        said.say()
        said.say(f"Next: run `{program_in(ANYWHERE, 'check')}` in your project folder.")
        return EXIT_USAGE
    if state is not None:
        values = list(state.marks.values())
        so_far = (_n(len(values), 'mark')  # some came with --labels
                  if marks.imported(marks.read(state.ws.marks), ids=set(state.marks))
                  else f"You marked {_n(len(values), 'answer')}")
        said.say(NOT_SET_UP)
        reach = out_of_reach(state.ws)  # as the plain run: no mark left can bring a result
        counts = (SO_FAR.format(so_far=so_far, p=values.count("pass"), f=values.count("fail"))
                  if values else NONE_MARKED)
        said.para(counts + " " + NEEDS.format(n=targets.ROUGH) + (f" {reach}" if reach else ""))
        said.say()
        said.say("Next: " + next_marks(state.ws, mark_more_step(state.ws),
                                       need=math.inf if reach else 1))
        return EXIT_NEEDS_YOU
    from judgekeeper import front

    sessions = front.sessions_here(given)
    if sessions:
        where, step = front.go_to_words(sessions, program("check"))
        said.say(where)
        said.say()
        said.say(f"Next: {step}")
        return EXIT_NEEDS_YOU
    if given.is_file() and (owner := front._session_owning(given)) is not None:
        said.say(front._nested_line([owner], Path.cwd()))  # its own project's results
        said.say()
        said.say(f"Next: {front.run_there([owner], Path.cwd())}")
        return EXIT_NEEDS_YOU
    folder = _project(given)
    from judgekeeper import project

    apart = project.kept_apart(folder, given if given.is_file() else None)
    if apart is not None:  # by the rule every command keeps: their own marks, made there
        for line in own_marks_lines(folder, *apart):
            said.say(line)
        return EXIT_NEEDS_YOU
    above = next((p for p in folder.parents if Workspace(p).start.is_file()), None)
    this = f"this folder ({folder.name})" if folder.name else "this folder"  # / has no name
    if above is None:
        said.say(f"No marks in {this}.")
        said.say()
        said.say(f"Next: run `{program()}` to find your eval results and mark answers.")
        return EXIT_NEEDS_YOU
    where = os.path.relpath(above, given if given.is_dir() else given.parent)
    which = "the folder" if above == folder.parent else "a folder"
    said.say(f"No marks in {this}. Your marks are in {which} above it "
             f"({above.name}).")
    said.say()
    said.say(f"Next: run `{program('check')} {path_arg(where)}`.")
    return EXIT_NEEDS_YOU


def own_marks_lines(folder: Path, marked: Path, files: list[str]) -> list[str]:
    """check's lines for results in `folder` that get their own marks there, not those in
    `marked` (for `files`): where, and the run that makes them. A folder no line can send
    the person to by its name (in another person's home folder) is "that folder"."""
    from judgekeeper import front, textio

    here = folder.resolve() == Path.cwd().resolve()
    shown = textio.folder_from_here(folder)
    where = ("here" if here else "in that folder" if textio.cut_short(shown)
             else f"in {shown}/")
    first = (f"No marks for these results yet: they get their own marks {where}. "
             + (f"The marks in {textio.folder_from_here(marked)}/ are for {', '.join(files)}."
                if files else "")).strip()
    run = (f"`{program()}` here" if here else
           front.run_there([shown], Path.cwd()).removeprefix("run ").removesuffix("."))
    return [first, "", f"Next: run {run} to mark answers for them."]


def _tested_rule(state: State, found) -> str | None:
    """When the new judge's rule is one `judgekeeper fix` tested: the line that says so, with
    the day and the result of that test."""
    from judgekeeper.fix import RESULT_WORDS, shown_kind
    from judgekeeper.start_fix_rule import rule_text

    if not found.rule:
        return None
    now = " ".join(rule_text(found.rule, found.tool).split())
    folder = state.ws.dir / "rules"
    hashes = []
    for path in sorted(folder.glob("*.txt")) if folder.is_dir() else []:
        try:
            if " ".join(path.read_text(encoding="utf-8").split()) == now:
                hashes.append("sha256:" + path.stem)
        except OSError:
            continue
    tests = [x for x in _history_all(state.ws)
             if x.get("kind") == "fix" and x.get("rule_hash") in hashes]
    if not tests:
        return None
    day = _day(tests[-1].get("time"))
    last = tests[-1]
    result = RESULT_WORDS.get(shown_kind(str(last.get("verdict")), int(last.get("fixed") or 0),
                                         int(last.get("broke") or 0)), "")
    return (f"This is the rule you tested with `{program('fix')}`"
            f"{f' on {day}' if day else ''}{f' ({result})' if result else ''}.")


def _history_all(ws: Workspace) -> list[dict]:
    try:
        text = ws.history_jsonl.read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for raw in text.splitlines():
        try:
            line = loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict):
            out.append(line)
    return out


def _switched(state: State) -> str | None:
    """The eval tool whose results are here now, when the marks' tool has none: judges of two
    eval tools can't be compared."""
    search = find.search(state.ws.root)
    tools = [t for t in find.TOOLS if search.readable(t)]
    old = state.data.get("tool")
    return tools[0] if tools and old not in tools else None


def _no_change(state: State) -> str:
    """Since when the judge is the same: the last check, or the marks when none ran. After a
    check that kept the marks on the judge before it ("Worse"), the results are back to it."""
    checks = _history(state.ws)
    day = _day(checks[-1].get("time")) if checks else None
    if not checks:
        return "Your LLM-as-a-judge has not changed since you marked your answers."
    if any(isinstance(g, dict) and (g.get("verdict") == "worse" or g.get("exit_worse"))
           for g in (checks[-1].get("groups") or {}).values()):
        return BACK_TO_CHECKED
    return f"Your LLM-as-a-judge has not changed since your last check{f' ({day})' if day else ''}."


# How many changes the marks have helped pick -------------------------------------------------
# A pick: a `fix` test on these marks, or a check of a rule or pass-mark change `fix` tested
# (a change made by looking at the marks). A model change, a tool update, or a rule or pass mark
# changed without `fix` is not one. After PICKS_ASK picks, until PICK_MARKS marks are made after
# the last one, the marks may flatter the judge.

PICKS_ASK = 3
PICK_MARKS = 10
NEXT_NEW_MARKS = "run `{mark}` to mark {new}, then run `{command}` again."


def next_new_marks(mark: str, n: int, command: str) -> str:
    return NEXT_NEW_MARKS.format(mark=mark, new=_n(n, "new answer"), command=command)


def is_pick(line: dict) -> bool:
    """Whether a history.jsonl line is a pick (above). A check line from before `from_fix` was
    kept counts its rule or pass-mark change."""
    if line.get("kind") == "fix":
        return True
    changed = line.get("changed") or []
    return line.get("kind") == "check" and line.get("from_fix", True) is not False and any(
        c == "rule changed" or str(c).startswith("pass mark") for c in changed)


def rule_changed(changed: list[str]) -> bool:
    return is_pick({"kind": "check", "changed": changed})


def from_fix(ws: Workspace, old: dict, new: dict) -> bool:
    """Whether the change from `old` to `new` brings in a rule or a pass mark `fix` tested on
    these marks: one written by looking at them."""
    from judgekeeper import fix

    rule = new.get("rule_hash")
    if rule != old.get("rule_hash") and rule in {
            x.get("rule_hash") for x in _history_all(ws) if x.get("kind") == "fix"}:
        return True
    split = fix.shown_split(ws)[1]
    mark = (new.get("pass_mark") or {}).get("mark")
    return (mark != (old.get("pass_mark") or {}).get("mark") and split is not None
            and any(t.get("kind") == "pass mark" and t.get("new") == mark
                    for t in split.tests))


def _choice(line: dict, n: int) -> str:
    """What a pick chose: the LLM-as-a-judge setup it leads to (a fix test's setup, a check's
    "after"), so a fix test and the checks of that setup are one choice. A line without one
    (older history) is a choice of its own."""
    if line.get("kind") == "fix" and isinstance(line.get("setup_hash"), str):
        return line["setup_hash"]
    if line.get("kind") == "check" and isinstance(line.get("after"), dict):
        return judge_setup.hash_of(line["after"])
    return f"line {n}"


def picks(ws: Workspace, now: bool = False, setup: str | None = None) -> dict:
    """{"n": the distinct choices picked, "new_marks": marks made after the last, "ask":
    whether to ask for PICK_MARKS new marks}: counted from these marks on (marks.jsonl's start).
    `now`: this run is a pick too, of `setup` (its setup's hash) when given."""
    read = marks.read(ws.marks)
    since = str((read.header or {}).get("created_at") or "")
    first: dict[str, str] = {}  # each choice -> when it was first made
    for n, x in enumerate(_history_all(ws)):
        t = str(x.get("time") or "")
        if is_pick(x) and t >= since:
            first.setdefault(_choice(x, n), t)
    if now:
        first.setdefault(setup or "now", utc_now())
    times = list(first.values())
    last = max(times) if times else None
    made = sum(str(x.get("at") or "") > last for i, x in read.last.items()
               if i in read.counted()) if last else 0
    return {"n": len(times), "new_marks": made,
            "ask": len(times) >= PICKS_ASK and made < PICK_MARKS}


def picks_lines(p: dict, every: bool = False) -> list[str]:
    """With PICKS_ASK picks, the warning: the marks may now flatter the judge, and (unless
    `every` answer is marked: none is left) to mark new ones. Nothing before that: how many
    changes the marks picked is history.jsonl's to keep."""
    if not p["n"] or not p["ask"]:
        return []
    return [PICKS_WARNING.format(n=plural(p["n"], "change"))
            + ("" if every else " Mark some new answers.")]


def _history(ws: Workspace) -> list[dict]:
    try:
        text = ws.history_jsonl.read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for raw in text.splitlines():
        try:
            line = loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict) and line.get("kind") == "check":
            out.append(line)
    return out


_memo: dict[str, str] | None = None  # each text's _text, while texts_once() is on


@contextmanager
def texts_once():
    """Within it, each text is made ready for matching (_text) once: matching many marks
    asks for the same texts again and again, and scrubbing one takes time. Nothing is kept
    after it."""
    global _memo
    if _memo is not None:  # inside another: that one's
        yield
        return
    _memo = {}
    try:
        with scrub_once():  # and each text scrubbed once, for every other use too
            yield
    finally:
        _memo = None


def _text(value) -> str:
    """An answer's or a question's text as matched: scrubbed as pool.jsonl keeps it, with a
    spreadsheet's guard quote (table.guard_cell) and the line endings and the space at both
    ends left out."""
    memo = _memo
    if memo is None or not isinstance(value, str):
        return _text_now(value)
    hit = memo.get(value)
    if hit is None:
        hit = memo[value] = _text_now(value)
    return hit


def _text_now(value) -> str:
    from judgekeeper.start_label import display
    from judgekeeper.table import unguard_cell

    text = scrub(display(value)).replace("\r\n", "\n").strip()
    return unguard_cell(text).strip()


def _json_text(text: str) -> str:
    """`text` as promptfoo saves a value that is a JSON list or object: with no spaces between
    its parts, though the answer it graded keeps them. Any other text as it is."""
    if text[:1] not in ("{", "["):
        return text
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return text
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _questions(value) -> set[str]:
    """The texts a results row asks its question by: the whole, and each named value of a set
    of them (promptfoo's vars), since grading marked-answers.csv again puts the marked
    question in one of them (`question`)."""
    from judgekeeper.fix import plain_var

    texts = {_text(value)}
    if isinstance(value, dict):
        texts |= {_text(v) for v in value.values()} | {_text(plain_var(v))
                                                       for v in value.values()}
    return (texts | {_json_text(t) for t in texts}) - {""}


def _marked_question(value, output=None) -> tuple[str, ...]:
    """A marked answer's question as it is matched: its whole input, and as marked-answers.csv
    holds it (fix.question_text, of the answer `output`), which a regrade of that file asks.
    Never one value of a set of them: a persona, a document or an expected answer many
    questions share is no question."""
    from judgekeeper.fix import question_text

    texts = {_text(value), _text(question_text(value, output))}
    return tuple(sorted((texts | {_json_text(t) for t in texts}) - {""}))


def _rows(ws: Workspace) -> dict:
    """{id: row} of pool.jsonl: the marked answers' text."""
    from judgekeeper.fix import _pool_rows
    from judgekeeper.textio import read_cached

    try:
        return read_cached(ws.pool, _pool_rows)
    except (OSError, ValueError, KeyError):
        return {}


def _same_answer(a, row: dict) -> bool:
    """Whether the answer (or record) `a` is the marked answer pool.jsonl keeps as `row`: the
    same answer text, and the row's whole question asked (_marked_question). An answer with no
    question is only a marked answer with none: another question's answer may read the same.
    An empty answer is found by its question alone; with none, any empty answer reads the same."""
    text = _text(row.get("output"))
    asked, marked = _questions(a.input), set(_marked_question(row.get("input"), row.get("output")))
    return bool(text or marked) and _text(a.output) == text and (
        bool(asked & marked) if marked else not asked)


def _index(answers) -> dict[tuple[str, str | None], list]:
    """The answers by (answer text, each question text they ask), or (answer text, None) when
    they ask none: a marked answer is then found in a few lookups, never by a scan."""
    out: dict[tuple[str, str | None], list] = {}
    for a in answers:
        text = _text(a.output)
        for q in _questions(a.input) or {None}:
            out.setdefault((text, q), []).append(a)
    return out


def _candidates(index: dict, row: dict) -> list:
    """The answers in `index` (_index) that are the marked answer `row` (_same_answer), each
    once, in the results' order. An empty answer only with its question (_same_answer)."""
    text = _text(row.get("output"))
    questions = _marked_question(row.get("input"), row.get("output"))
    if not text and not questions:
        return []
    found = {}
    for q in questions or (None,):
        for a in index.get((text, q), []):
            found.setdefault(id(a), a)
    return list(found.values())


@texts_once()
def lookup(found, marked, ws: Workspace) -> tuple[dict, set[str]]:
    """({id: the new judge's answer} for the marked answers `marked` found in the results, the
    ids found there with different grades). For a judge whose results are many files, in
    every file of the newest judge. Found by the exact answer text, with the same question
    when the results hold one: by id only where that row holds them too (a table's own ids
    are often a new numbering). An answer found with different grades counts against the
    judge: the grade that disagrees with the mark (`marked` a dict of marks; a list of ids
    leaves such an answer out)."""
    newest = set(found.used) if found.tool in ("records", "mapped") else {found.used[0]}
    answers = [a for a in found.pool.answers if a.source in newest]
    repeat_of = {f"{key}#{k}": key for key, (n, _, _) in found.pool.split.items()
                 for k in range(2, n + 1)}  # build_pool's ids for the other grades
    by_id: dict[str, list] = {}
    for a in answers:
        by_id.setdefault(repeat_of.get(a.id, a.id), []).append(a)
    rows = _rows(ws)
    out, mixed = {}, set()

    def take(i, same):
        if len({a.verdict for a in same}) == 1:
            out[i] = same[0]
            return
        mark = marked.get(i) if isinstance(marked, dict) else None
        if mark is not None:
            out[i] = next(a for a in same if a.verdict != mark)
            mixed.add(i)

    # A repeat graded differently when it was marked was marked copy by copy, as Measure
    # counts it: each copy (run) is compared with the same copy in these results, alone. An
    # answer marked once that now has two grades still counts against the judge (take).
    try:
        queued = {q["id"] for q in ws.data().get("queue") or []}
    except (OSError, ValueError):
        queued = set()
    copied = {i.split("#")[0] for i in queued if "#" in i}
    own = {a.id: a for a in answers
           if repeat_of.get(a.id, a.id) in copied and a.id in queued}
    for i in marked:
        if i in own and _same_answer(own[i], rows.get(i) or {}):
            take(i, [own[i]])
            continue
        same = [a for a in by_id.get(i, []) if _same_answer(a, rows.get(i) or {})]
        if same:
            take(i, same)
    left = [i for i in marked if i not in out and i not in mixed]
    if not left:
        return out, mixed
    index = _index(answers)
    for i in left:
        same = _candidates(index, rows.get(i) or {})
        if same:
            take(i, same)
    return out, mixed


def no_decision(found, ids, ws: Workspace) -> list[str]:
    """Which of the marked answers `ids` are in the results with no decision from the judge
    (an error, an empty grade), found as lookup finds an answer by its text."""
    index = _index(r for _, r in found.pool.left.values())
    rows = _rows(ws)
    return [i for i in ids if _candidates(index, rows.get(i) or {})]


def _say_left_out(said, found, gone: list[str], ws: Workspace, total: int) -> None:
    """The marked answers `gone` (of `total`) with no grade in the new results: left out, how
    an answer is found when some of them were not, and how many are there with no decision."""
    k, e = len(gone), len(no_decision(found, gone, ws))
    line = LEFT_OUT.format(k=k, n=_n(total, "marked answer"), them="it" if k == 1 else "them")
    said.say(line if e == k else f"{line} {BY_TEXT}")
    if e:
        said.say(NO_DECISION.format(e=e, are=_are(e), why=no_decision_why(found, gone, ws)))


def no_decision_why(found, ids, ws: Workspace) -> str:
    """" (such as an error)" when one of the marked answers `ids` has no decision because the
    judge's call failed or its grade is the word error; else nothing: an empty grade may be
    one the eval tool counted as done."""
    kinds = {id(r): kind for kind, r in found.pool.left.values()}
    index = _index(r for _, r in found.pool.left.values())
    rows = _rows(ws)
    errors = (judge_check.ERROR, judge_check.ERROR_GRADE)
    return SUCH_AS_ERROR if any(kinds[id(a)] in errors for i in ids
                                for a in _candidates(index, rows.get(i) or {})) else ""


UNKNOWN = ("judgekeeper can't tell which of the grades in {file} mean Pass and which mean "
           "Fail: {words}. It never guesses.")
NEXT_UNKNOWN = ("grade each answer with the grade words your marked results use, then run "
                "`{command}` again.")


def unknown_grades(found, path: Path) -> str | None:
    """The line refusing results whose grades hold words judgekeeper can't read as Pass or
    Fail (as step 1 refuses them): never a guess, never left out without a word."""
    values = list(dict.fromkeys(found.pool.unmapped))
    if not values:
        return None
    words = sorted(scrub(start.shown_value(v)) for v in values if start.verdict_like(v))
    longer = len(values) - len(words)
    shown = ", ".join(words[:10])
    more = len(words[10:]) + longer
    if more:
        shown += f" and {more} more" if words else _n(more, "longer value")
    return UNKNOWN.format(file=Path(path).name, words=shown)


def _matched(found, marked, ws: Workspace) -> dict:
    """{id: the new judge's answer} for the marked answers found in the results (lookup)."""
    return lookup(found, marked, ws)[0]


def _free(found, marked, ws: Workspace) -> dict[str, str]:
    """The new judge's verdicts on the marked answers `marked` found in the results
    (lookup)."""
    return {i: a.verdict for i, a in _matched(found, marked, ws).items()}


MIXED = ("{k} {answers} got different grades in your new results. judgekeeper counts them "
         "against your LLM-as-a-judge.")
REPEATS = "{results} in your new results {were} counted once."


def mixed_line(k: int) -> str:
    return MIXED.format(k=k, answers="answer" if k == 1 else "answers")


def repeats_line(found) -> str | None:
    """How many repeats of an answer with the same grade the results held (counted once)."""
    k = found.pool.n_repeats if found is not None else 0
    return REPEATS.format(results=_n(k, "repeated result"),
                          were="was" if k == 1 else "were") if k else None


GRADES = "Your LLM-as-a-judge's grades changed on {k} of your marked answers."
# The same model and rule (both in the results), graded again: the grades still differ
SAME_RULE_GRADES = ("Same model and rule as before, yet {k} of your marked answers got a "
                    "different grade: your LLM-as-a-judge doesn't always grade the same answer "
                    "the same way.")
BACK = ("Your LLM-as-a-judge is back to the one you marked with ({model}). The result from "
        "your marks still stands.")
# A "back" to another file than the last check read: said on that check, then on the later
# ones of the same file (EARLIER_READ), the same each time
LAST_READ = "Your last check read {old}; this result is about {new} now."
EARLIER_READ = "An earlier check read {old}; this result is about {new} now."
ADDED = "You added {n} since your last check."


def grades_changed(ws: Workspace, found, ruled: bool = False) -> int:
    """For a judge whose results hold no rule (a table, say): on how many marked answers its
    grades in the newest results differ from the ones judge.json's judge gave. A rule changed
    in code shows only there; the new grades are in the file, so no AI call re-checks them.
    `ruled` (check): a judge whose results hold its rule too, the same model and rule graded
    again."""
    saved = judge_setup.read(ws)
    if saved is None or not ruled and (saved["setup"].get("rule_hash") is not None
                                       or found.rule is not None):
        return 0
    try:
        data = ws.data()
    except (OSError, ValueError):
        return 0
    marked = marks.read(ws.marks).counted()
    old = {**{q["id"]: q["group"] for q in data.get("queue") or []},
           **_read_verdicts(ws, saved["setup_hash"])}
    return sum(1 for i, v in _free(found, marked, ws).items() if i in old and old[i] != v)


def _added_since_check(state: State, new: dict | None) -> tuple[dict | None, list[str]]:
    """(the judge before the last check, the marks it did not re-check) when that check moved
    judge.json to `new`: marks made after it, or that its results did not hold."""
    if new is None or judge_setup.hash_of(new) != state.saved["setup_hash"]:
        return None, []
    last = next((x for x in reversed(_history(state.ws))
                 if judge_setup.hash_of(x.get("after") or {}) == state.saved["setup_hash"]),
                None)
    if last is None or not isinstance(last.get("before"), dict):
        return None, []
    before = last["before"]
    if not judge_setup.changes(before, new):
        return None, []
    tested = _read_verdicts(state.ws, state.saved["setup_hash"])
    return before, [i for i in state.marks if i not in tested]


def _made_since_last_check(state: State, ids: list[str]) -> int:
    """How many of the marks `ids` (not re-checked yet) were added since the last check: the
    marks there are now, less the ones it counted."""
    checks = _history(state.ws)
    if not ids or not checks:
        return 0
    before = checks[-1].get("marks")
    return min(len(ids), max(0, len(state.marks) - before)) if isinstance(before, int) else 0


def _adopt(ws: Workspace, found, tested: dict[str, str], in_file: bool = False) -> None:
    """After a check that is not "Worse", the marks test the new judge: start.json takes its
    grades (on the marks re-checked and the answers in the newest results), its rule, model
    and fingerprint, and pool-judge.jsonl its grades and reasons, so the result and `fix` are
    about the judge in the newest results. The groups the marks were picked from, and those
    groups' sizes, stay in `picked` (start_label.picked_numbers). The answers it has no grade
    on keep an earlier judge's: `earlier_grades` names them, and no comparison uses those.
    `in_file`: the new grades came in a results file given (_new_file), so the next change
    comes in a new one too (next_in_file)."""
    from judgekeeper.start_label import _write_json

    data = ws.data()
    queue = data.get("queue") or []
    newest = set(found.used) if found.tool in ("records", "mapped") else {found.used[0]}
    answers = {**{a.id: a for a in found.pool.answers if a.source in newest},
               **_matched(found, [q["id"] for q in queue], ws)}
    now = {**{i: a.verdict for i, a in answers.items()}, **tested}
    picked = data.get("picked") or {"pool": data.get("pool"),
                                    "groups": {q["id"]: q["group"] for q in queue}}
    for q in queue:  # a batch added since the last check: picked by the grades it has now
        picked["groups"].setdefault(q["id"], q["group"])
    earlier = sorted(q["id"] for q in queue if q["id"] not in now)
    queue = [{**q, "group": now.get(q["id"], q["group"])} for q in queue]
    kinds = [q["group"] for q in queue]
    data.pop("earlier_grades", None)
    if earlier:
        data["earlier_grades"] = earlier
    data.pop("results_left", None)  # back_to_marked's: about the judge before this one
    data.pop(IN_FILE, None)
    if in_file:
        data[IN_FILE] = True
    _marked_rule_kept(data)
    from judgekeeper import before_after

    data[before_after.REPLACED] = before_after.replaced(ws, data, found)  # before `given` moves
    if isinstance(data.get("given"), str) and data["given"] and found.tool != "mapped" \
            and found.results and found.results[0].path.is_file():
        data["given"] = found.results[0].rel  # a file named: plain runs read the one checked
    data.update(picked=picked, queue=queue, rule=found.rule, one_rule=found.one_rule,
                judge=found.judge, fingerprint=scrub_fingerprint(found.fingerprint),
                pass_mark=found.pass_mark, results_files=list(found.used),
                results_read=found.results[0].rel,  # from the project folder: where it was
                pool={**(data.get("pool") or {}), "pass": kinds.count("pass"),
                      "fail": kinds.count("fail")},
                checked_at=utc_now())
    _write_grades(ws, found, answers, now)
    _write_json(ws.start, data)
    from judgekeeper import before_after

    before_after.restart(ws)  # grades of another LLM-as-a-judge: no change of the answers


def _write_grades(ws: Workspace, found, answers: dict, now: dict[str, str]) -> None:
    """pool-judge.jsonl takes the grades `now` ({id: verdict}) of the judge in `found`: an
    answer in `answers` with its own score, reason and fingerprint; one found by its text
    alone with its verdict and no reason. Every other answer keeps its record."""
    from judgekeeper.fingerprint import JudgeFingerprint
    from judgekeeper.judgments import judgment_to_record, read_run, write_run
    from judgekeeper.runners.base import Judgment

    try:
        head, records = read_run(ws.pool_judge)
    except (OSError, ValueError):
        return
    if head is None:
        return
    given = found.fingerprint.get("model_source") is not None
    fp = JudgeFingerprint.from_dict(found.fingerprint)
    lines = []
    for i, rec in records.items():
        a = answers.get(i)
        if a is not None and i in now:
            rec = judgment_to_record(i, Judgment(verdict=a.verdict, raw_score=a.score,
                                                 rationale=a.reason),
                                     a.fingerprint.with_(model=found.fingerprint["model"])
                                     if given else a.fingerprint)
        elif i in now and now[i] != rec.get("verdict"):  # found by its text: no reason kept
            rec = judgment_to_record(i, Judgment(verdict=now[i], raw_score=None,
                                                 rationale=""), fp)
        lines.append(rec)
    write_run(ws.pool_judge, head.get("run", 1), head.get("anchors_sha256", ""), fp,
              lines, source=head.get("source"), normaliser=head.get("normaliser"))


def full(path: str, said: Said, pass_if: str | None = None) -> int:
    """`judgekeeper check [PATH]`: PATH a results file holds the new results; a folder (or
    none) is the project, read at its newest results. `pass_if`: read the scores with that
    pass mark instead of the one marking started with (one `fix` suggested, say)."""
    problem = path_problem(path)
    if problem:
        said.say(problem)
        said.say()
        said.say(f"Next: give `{program_in(ANYWHERE, 'check')}` your new results file, or run it "
                 "in your project folder.")
        return EXIT_USAGE
    from judgekeeper import no_grades, project

    if (stop := no_grades.no_judge_stop(path, "re-check")) is not None:
        said.para(stop[0])  # wrapped, as fix says it
        said.say()
        said.say(f"Next: {stop[1]}")
        return EXIT_NEEDS_YOU
    state = _state(path)
    if state is not None and Path(path).is_file() and (
            marked := project.other_eval(state.ws.root, Path(path))) is not None:
        line, step = project.other_eval_stop(Path(path), marked)  # never read as new results
        said.say(line)
        said.say()
        said.say(f"Next: {step}")
        return EXIT_NEEDS_YOU
    if state is None or not state.enough:
        return _not_set_up(path, state, said)
    if pass_if is not None:
        refused = _pass_if_refused(state)
        if refused:
            said.say(refused)
            return EXIT_USAGE
        state.pass_if = pass_if
    old = state.saved["setup"]
    if given_results(path):
        found, problem = read_given(state, Path(path))
        if found is None:
            said.say(problem)
            said.say()
            from judgekeeper.fix import mlflow_store

            store = mlflow_store(state.ws)
            if store and isinstance(problem, OtherName):
                said.say("Next: " + NAMED_AGAIN.format(
                    name=repr(scrub(state.data.get("metric") or "")), command=program("check"),
                    store=store))
                return EXIT_USAGE
            said.say(NEXT_STORE.format(command=program("check"), store=store) if store else
                     NEXT_GIVEN.format(results=_new_results(state.data.get("tool")),
                                       command=program_in(ANYWHERE, "check")))
            return EXIT_USAGE
        now = Now(judge_setup.of(found), None, found, found.results[0].path)
    else:
        now, problem = _now(state)
        kept = (last_read_file(state.ws, now.read or [now.newest])  # as a plain run asks
                if now is not None and now.newest else None)
        if kept is not None:  # newer than the results here, which the search finds
            return full(str(kept), said, pass_if)
    found, new = (now.found, now.setup) if now is not None else (None, None)
    before, added = _added_since_check(state, new) if now is not None else (None, [])
    no_rule = new is not None and new.get("rule_hash") is None  # its grades tell a change
    checks = _history(state.ws)
    moved = bool(checks) and new is not None and judge_setup.hash_of(
        checks[-1].get("after") or {}) != judge_setup.hash_of(new)  # back from the last check
    held = bool(checks) and new is not None and judge_setup.hash_of(
        checks[-1].get("after") or {}) == judge_setup.hash_of(new) and any(
        isinstance(g, dict) and g.get("exit_worse")
        for g in (checks[-1].get("groups") or {}).values())  # a held "Worse": said again
    if now is not None and found is None and (judge_setup.changes(old, new) or added or
                                               no_rule or moved or held):
        found, problem = _newest(state)  # remembered, but a re-check needs the answers
        new = judge_setup.of(found) if found is not None else new
    switched = _switched(state) if problem else None
    if switched:
        names = find.NAMES
        old_tool = state.data.get("tool")
        for line in SWITCHED:
            said.say(line.format(new=names.get(switched, switched),
                                 old=names.get(old_tool, old_tool)))
        said.say()
        said.say(NEXT_FRESH.format(command=_here(state.ws), new=names.get(switched, switched)))
        return EXIT_NEEDS_YOU
    if isinstance(problem, FolderChoice):  # as plain `judgekeeper` says it, with check's commands
        for line in problem.lines:
            said.as_is(line)
        said.say()
        said.say(problem.next_step)
        return EXIT_NEEDS_YOU
    if problem:
        said.say(problem if problem.endswith(".") else problem + ".")  # one stop
        said.say()
        then = NEXT_CHOOSE if problem.endswith(CHOOSE) else NEXT_RUN_EVAL  # as the line says
        said.say(then.format(command=_command(state)))
        return EXIT_NEEDS_YOU
    read = _read_line(state, path, now)
    if read:
        said.say(read)
        said.say()
    newer = None if given_results(path) or now is None else _newer_elsewhere(state, now.newest)
    if newer is not None:  # a note: the check reads what judgekeeper.toml says, as always
        tool = state.data.get("tool")
        said.say(NEWER.format(tool=find.NAMES.get(tool, tool), file=path_arg(newer),
                              command=program("check")))
        said.say()
    unknown = unknown_grades(found, found.results[0].path) if found is not None else None
    if unknown:
        said.say(unknown)
        said.say()
        said.say("Next: " + NEXT_UNKNOWN.format(command=_command(state)))
        return EXIT_NEEDS_YOU
    closed: list[str] = []  # the marking page's line, said after the "back" one
    back = (back_to_marked(state.ws, found, said.say, again=len(state.marks), closed=closed)
            if found is not None else None)
    if back is not None:  # "" when the marks never left this judge: nothing to say of it
        if back:
            said.say(back)
        for line in closed:  # a paragraph of its own
            said.say()
            said.say(line)
        if not (checks and checks[-1].get("trigger") == "back" and judge_setup.hash_of(
                checks[-1].get("after") or {}) == judge_setup.hash_of(new)):  # once in history
            marks.append(state.ws.history_jsonl, _history_line({
                "time": utc_now(), "kind": "check", "trigger": "back", "before": old,
                "after": new, "changed": ["back to the LLM-as-a-judge the marks were made on"],
                "marks": len(state.marks),
                "free": 0, "groups": {}}))
        _report(state.ws)  # no "Worse" from the other judge on it
        if back or closed:
            said.say()
        said.say(_next_same(state))
        return EXIT_OK
    changed = judge_setup.changes(old, new)
    if not changed and added:  # marks made since the last check: that change again
        old, changed = before, judge_setup.changes(before, new)
    grades = 0 if changed or found is None else grades_changed(state.ws, found, ruled=True)
    if not changed and not grades:
        if found is not None and _too_few(said, state, found):  # "no change" only on what
            return EXIT_NEEDS_YOU  # the results hold
        matched = lookup(found, state.marks, state.ws)[0] if found is not None else None
        held = len(matched) if matched is not None else None
        if held == len(state.marks) and not given_results(path):
            _covered(state.ws)
        if now.config is not None:  # one line per case, never "no change" with it
            said.say(CONFIG_NEWER)
            said.say()
            said.say(NEXT_EVAL.format(command=_command(state)))
        else:
            said.say(_no_change(state))
            said.say(SAME if new.get("rule_hash") else SAME_GRADES)
            took = take_new_grades(state.ws, found) if found is not None else None
            if took:  # a change for marking: answers left that a mark counts on now
                said.say(took)
                said.say()
                after = _saved_result(state.ws) or {}
                said.say("Next: " + (next_marks(state.ws, NEXT_TOOK_EARLY.format(
                    mark=mark_here(state.ws))) if after.get("verdict_level") in (
                        "check", "too_early") else _next_same(state).removeprefix("Next: ")))
                return EXIT_OK
            if held is not None and held < len(state.marks):  # most were run again: new text
                _say_left_out(said, found, [i for i in state.marks if i not in matched],
                              state.ws, len(state.marks))
                said.say()
                if batches.new_answers(state.ws, found):  # new answers came with them
                    said.say(NEXT_NEW_ANSWERS.format(program=_here(state.ws),
                                                     command=_command(state)))
                elif _say_steps(said, state):  # the rest of the marked ones: grade them again
                    from judgekeeper import fix

                    said.say()
                    said.say("Next: " + fix.FOLLOW_STEPS)
                else:
                    said.say("Next: " + regrade_marked(state, every=True, found=found))
                return EXIT_OK
            said.say()
            said.say(_next_same(state))
        return EXIT_OK

    for line in _change_lines(old, new, changed, full=True) if changed else [
            (SAME_RULE_GRADES if new.get("rule_hash") else GRADES).format(k=grades)]:
        said.say(line)
    new_marks = _made_since_last_check(state, added)
    if new_marks:  # only marks really made since; the others the last check could not test
        said.say(ADDED.format(n=_n(new_marks, "mark")))
    tested = _tested_rule(state, found) if found is not None and old.get("rule_hash") != \
        new.get("rule_hash") else None
    if tested:
        said.say(tested)
    if _lock_newer(state, old, new, found.results[0].path if found else now.newest):
        said.say(LOCK_NEWER)  # the results were made before the update: nothing compared
        said.say()
        said.say(NEXT_EVAL.format(command=_command(state)))
        return EXIT_NEEDS_YOU  # never a pass for a CI gate: nothing was compared
    matched, mixed = lookup(found, state.marks, state.ws)
    tested = {i: a.verdict for i, a in matched.items()}
    n, total = len(tested), len(state.marks)
    if _too_few(said, state, found, (matched, mixed)):  # never exit 1 on few
        return EXIT_NEEDS_YOU
    on = f"all {total} of your marks" if n == total else f"{n} of your {_n(total, 'mark')}"
    old_verdicts = _old_verdicts(state, old)
    picked, pool = _picks(state)
    g = groups(state.marks, old_verdicts, tested, picked, pool)
    pick = rule_changed(changed) and from_fix(state.ws, old, new)
    may_be_picked = pick or judge_setup.mark_only(old, new)  # a pass mark: maybe by looking
    fresh = (_made_after(state, _first_seen(state, old, new), tested) if may_be_picked
             else None)
    kinds = list(fresh.values()) if fresh is not None else []
    if min(kinds.count("pass"), kinds.count("fail")) >= AFTER_HEADLINE:
        g = groups(fresh, old_verdicts, tested, picked, pool)  # the headline now
        unit_said = _say_result(said, g)
        said.say(f"Re-checked on the {len(fresh)} marks you made after this change:")
        said.say()
        unit_said = _say_table(said, g, unit_said)
        said.say(f"On {on}:")
        said.say()
        _say_table(said, groups(state.marks, old_verdicts, tested, picked, pool), unit_said)
        said.say(written_from(old, new))
        said.say()
    else:
        unit_said = _say_result(said, g)
        if n < total:  # on every mark goes without saying
            said.say(f"Re-checked on {on}:")
            said.say()
        _say_table(said, g, unit_said)
        if fresh is not None:
            said.say(written_from(old, new))
            for line in _after_lines(fresh, tested, picked, pool,
                                     every=every_marked(state.ws),
                                     more=_markable_left(state, found)):
                said.para(line)
            said.say()
    left = sum(i in state.marks and i not in old_verdicts for i in tested)
    if left:  # graded before the last check took on the old judge (_adopt)
        said.say(EARLIER.format(k=left, have="has" if left == 1 else "have",
                                them="it" if left == 1 else "them"))
        said.say()
    said.say(ONE_RUN)
    said.say()
    drop = targets.smallest_drop(g["passed"]["n"], g["failed"]["n"], g["passed"]["old"],
                                 g["failed"]["old"])
    worse = [k for k in ("failed", "passed") if g[k]["verdict"] == "worse"]
    unsure = [k for k in ("failed", "passed") if g[k]["verdict"] == "not_sure"]
    if changed or _identity_moved(state, found):
        moved = moved_line(g, drop, yours=_yours(state.ws))
        if moved:
            said.para(moved)
            said.say()
    picked = picks(state.ws, now=pick, setup=judge_setup.hash_of(new))  # once per setup
    every = every_marked(state.ws)
    for line in picks_lines(picked, every):
        said.say(line)
    if picks_lines(picked):
        said.say()
    before = _saved_result(state.ws) or _from_marks(state.ws)  # marked on the page only
    held = any(g[k].get("exit_worse") for k in g)  # "Worse", or "Not sure" with a big drop
    big = any(g[k]["n"] and round(-g[k]["change"], 9) > targets.NO_DROP_MARGIN for k in g)
    new_rates = _new_rates(state.marks, tested, *_picks(state)) if worse else None

    flipped = [i for i in tested if i in old_verdicts and old_verdicts[i] != tested[i]]
    line = _history_line({
        "time": utc_now(), "kind": "check", "trigger": "by hand", "before": old, "after": new,
        "changed": changed or [f"grades changed on {_n(grades, 'marked answer')}"],
        "marks": total, "free": n, "groups": g,
        "smallest_drop": drop, "flipped": flipped, "from_fix": pick,
        "made_after_change": None if fresh is None else len(fresh),
        **({"new_rates": new_rates} if new_rates else {})})
    if not _same_as_last(state, line):
        marks.append(state.ws.history_jsonl, line)
    if not held or judge_setup.hash_of(old) != judge_setup.hash_of(new):
        _save_verdicts(state.ws, new, found, tested)  # a "Worse" of the same setup (a table's
        # new grades) keeps the old grades: the next check says worse again
    if not held:  # after "Worse" the old judge stays the reference until it comes back
        judge_setup.save(state.ws, new, found.metric)
        with page.one_at_a_time(state.ws.dir, said.say):  # two runs at once: one writes
            _adopt(state.ws, found, tested, in_file=_new_file(state))
        _refresh_mistakes(state.ws)
    _report(state.ws, adopted=not held, worse=worse_step(
        old, new, start.kept_check(state.path, state.ws.root), state.ws, kept=True)
            if worse else None)
    if not given_results(path):
        _covered(state.ws)
    taken = found.results[0].rel if _new_file(state) and found.results else None  # a file given
    if not held and _close_page(state.ws, said.say,  # last: every file is written. Its `mark`
                                grades=not judge_setup.changes(old, new)):  # is the plain
        # run's: the file taken on is the one it reads (_adopt's `given`)
        said.say()
    mark = mark_here(state.ws, taken)  # held: the file tried, marked as given
    # the Next line, from the pass mark in use now: one taken on above, or the one kept
    again = _command(state) + (f" --pass-if {quote_arg(state.pass_if)}" if held and state.pass_if
                               else "")  # a held one is re-checked with it, never the old
    then: str | None = None  # taken on: the plain run's own Next (below)
    if worse:  # not taken on, and the eval still runs it: go back
        then = "Next: " + worse_step(old, new, _next_change(state), state.ws,
                                     again=_command(state))
    elif held and (picked["ask"] or unsure) and n < total and every:  # "Not sure" with a big
        # drop, not taken on, on marks the results did not hold: more marks can't be made
        then = "Next: " + regrade_marked(state, every=True, found=found)
    elif picked["ask"]:  # these marks chose the changes (picks_lines): new ones measure it,
        # taken on or not, unless a new mark could only wait (below)
        need = PICK_MARKS - picked["new_marks"]
        then = "Next: " + next_marks(state.ws, next_new_marks(mark, need, again), need=need)
    elif held:  # "Not sure" with a big drop, not taken on: more marks settle it
        then = "Next: " + next_marks(state.ws, NEXT_NOT_SURE.format(mark=mark, command=again))
    after = _from_marks(state.ws) if not held else None  # the result the plain run shows
    level = (after or {}).get("verdict_level")
    if not held and (level != (before or {}).get("verdict_level") or level != "gate"):
        # taken on: the result, when it changed or is not good enough yet (none yet: too
        # early to tell, as the plain run says it)
        said.say(RESULT_NOW.format(verdict=_verdict_words(after if level else
                                                          {"verdict_level": "too_early"})))
        if after and after.get("written_from") and fresh is None:  # else said above
            said.say(written_from(old, new))
        said.say()
    if not held and picked["ask"] and (after or {}).get("only_wait"):
        then = None  # a new mark could only wait: the plain run's step, its grades first
    if then is None:  # taken on: the plain run's own Next, said the same way (next_as_plain)
        lines, step = next_as_plain(state, after, found)
        for line in lines:
            said.para(line)
            said.say()
        then = "Next: " + step
    said.say(then)
    return EXIT_WORSE if big else EXIT_OK  # exit 1 only on a drop over NO_DROP points


def _saved_result(ws: Workspace) -> dict | None:
    """result.json as saved, or None."""
    try:
        saved = loads(ws.result_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return saved if isinstance(saved, dict) else None


def _from_marks(ws: Workspace) -> dict | None:
    """The result the marks give now, worked out and not saved (start_label.compute): for
    marks made on the page only, which saved no result. None when it can't be worked out."""
    from judgekeeper.start_label import StartSession, compute

    try:
        return compute(ws, StartSession(ws))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _verdict_words(r: dict) -> str:
    """The result's verdict as one line goes on with it: "too early to tell.", "your
    LLM-as-a-judge needs work." (the Next line says how to mark more)."""
    from judgekeeper.start_label import VERDICTS, without_mark_more

    words = str(r.get("verdict") or VERDICTS.get(r.get("verdict_level")) or "")
    words = without_mark_more(words)
    return words[:1].lower() + words[1:]


def _read_line(state: State, path: str, now: Now | None) -> str | None:
    """The line that names the results the check reads: the file given, else the newest
    file read (for MLflow, the newest run in its store)."""
    if given_results(path):
        from judgekeeper import textio

        line = f"{_results_label(state, Path(path))}: {textio.line_path(path)}"
        why = textio.name_only_why(os.path.realpath(path))
        if Path(path).is_file() and why and not textio.found_again(path, state.ws.root):
            line += "\n" + KEPT_NAME.format(name=Path(path).name, where=NAME_ONLY[why])
        return line
    if now is None or now.newest is None:
        return None
    if state.data.get("tool") == "mlflow":
        from judgekeeper.fix import mlflow_store

        store = mlflow_store(state.ws)
        return f"New results: the newest run in {store}" if store else None
    root = Path(state.ws.root).resolve()
    newest = Path(now.newest).resolve()
    shown = (newest.relative_to(root).as_posix() if newest.is_relative_to(root)
             else textio.line_path(newest))
    return f"{_results_label(state, newest)}: {shown}"


def _results_label(state: State, path: Path) -> str:
    """"Results" for a file the marks were made from (start.json's results files), even
    graded again in place: it is not new; else "New results"."""
    try:
        base = start.results_path(state.ws.root, state.data)
        base = base if base.is_dir() else base.parent
        files = [base / f for f in state.data.get("results_files") or [] if isinstance(f, str)]
        if any(f.is_file() and os.path.samefile(f, path) for f in files):
            return "Results"
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return "New results"


def last_read_file(ws: Workspace, results: list[Path]) -> Path | None:
    """The file the last check read, when the marks test its LLM-as-a-judge (that check was
    not held) and it is not one of the `results` found here (newest first), which are older:
    those are no change to check. A plain run and a plain `check` keep it. None otherwise."""
    try:
        read = ws.data().get("results_read")
    except (OSError, ValueError, AttributeError):
        return None
    checks = _history(ws)
    if not isinstance(read, str) or not read or not checks or not results:
        return None
    last = checks[-1]
    if last.get("kind") != "check" or any(
            isinstance(g, dict) and g.get("exit_worse") for g in (last.get("groups") or {}).values()):
        return None
    from judgekeeper import textio

    path = Path(textio.kept_at(read, ws.root))
    try:
        if any(os.path.samefile(r, path) for r in results):
            return None
        if path.stat().st_mtime <= Path(results[0]).stat().st_mtime:
            return None
    except OSError:
        return None
    return path


def _newer_elsewhere(state: State, newest: Path | None) -> str | None:
    """With a saved choice (judgekeeper.toml), newer results of the same eval that it leaves
    out: the newest one's path from the project folder, else None. Newer by the date the
    reader goes by (find.Result.date); the same eval: the same eval tool, for Inspect AI the
    same task, for DeepEval a run that holds the same metric. Unknown is never the same."""
    tool = state.data.get("tool")
    if newest is None or tool not in ("promptfoo", "deepeval", "inspect"):
        return None
    root = Path(state.ws.root).resolve()
    try:
        if start._saved(root) is None:
            return None
        read = find.Result(tool, Path(newest).resolve(), "")
        after, task = read.date(), _task(read.path) if tool == "inspect" else None
        if tool == "inspect" and task is None:
            return None
        newer = [r for r in find.search(root).readable(tool)
                 if r.path.resolve() != read.path and r.date() > after
                 and _same_eval(tool, r.path, task, state.data.get("metric"))]
    except (start.StartError, OSError, ValueError):
        return None
    return max(newer, key=lambda r: r.date()).rel if newer else None


def _task(path: Path) -> str | None:
    """The task an Inspect AI log ran, or None."""
    from judgekeeper.readers.inspect_logs import eval_header

    try:
        task = eval_header(path).get("task")
    except (OSError, ValueError, KeyError, AttributeError):
        return None
    return task.strip() if isinstance(task, str) and task.strip() else None


def _same_eval(tool: str, path: Path, task: str | None, metric) -> bool:
    """Whether the results at `path` are of the same eval: for Inspect AI the task `task`, for
    DeepEval a run with the metric `metric`; promptfoo results are one eval."""
    if tool == "inspect":
        return _task(path) == task
    if tool == "deepeval":
        from judgekeeper.readers.deepeval import _load

        try:
            cases = _load(path).get("testCases") or []
            return any(isinstance(md, dict) and md.get("name") == metric
                       for case in cases if isinstance(case, dict)
                       for md in case.get("metricsData") or [])
        except (RecordsError, OSError, ValueError, AttributeError, TypeError):
            return False
    return True


def _too_few(said: Said, state: State, found, looked=None) -> bool:
    """Whether the results hold too few of the marked answers with a grade for a re-check
    (fewer than targets.ROUGH of each mark), said with why: not there, or there with no
    decision. Else the lines on the ones left out, before the result."""
    matched, mixed = looked or lookup(found, state.marks, state.ws)
    n, total = len(matched), len(state.marks)
    gone = [i for i in state.marks if i not in matched]
    e = len(no_decision(found, gone, state.ws)) if gone else 0
    kinds = [state.marks[i] for i in matched]
    few = min(kinds.count("pass"), kinds.count("fail")) < targets.ROUGH
    from judgekeeper import fix

    if not matched:
        said.say(NONE_GRADED.format(n=_n(total, "marked answer"), e=e, are=_are(e),
                                    why=no_decision_why(found, gone, state.ws)) if e
                 else NONE_IN.format(n=_n(total, "marked answer")))
        said.say()
        if not e:  # the eval wrote new answers: grade the marked ones instead
            steps = _steps(state)
            said.say(GRADE_MARKED if steps else WROTE_NEW)  # else the Next line says how
            if steps:
                for line in steps.split("\n"):
                    said.say(line)
                said.say()
                said.say("Next: " + fix.FOLLOW_STEPS.rstrip(".")
                         + f". Or start over on your new answers with `{_here(state.ws, '--new')}`.")
                return True
        answers = f"{fix.shown_folder(state.ws)}/{fix.FOLDER}/{fix.ANSWERS}"
        regrade = _regrade_answers(state.ws, answers, "your LLM-as-a-judge").rstrip(".")
        said.say(NEXT_NOT_MARKED.format(regrade=regrade, new=_here(state.ws, "--new")))
        return True
    if not few and looked is None:
        return False  # the check goes on, and says them there
    if n < total:
        _say_left_out(said, found, gone, state.ws, total)
    c = _asked_again(found, gone, state.ws) if gone else 0
    if c:
        said.say(CHANGED.format(c=c))
    if mixed:
        said.say(mixed_line(len(mixed)))
    if repeats_line(found):
        said.say(repeats_line(found))
    said.say()
    if few:
        said.say(TOO_FEW.format(p=kinds.count("pass"), f=kinds.count("fail"),
                                need=targets.ROUGH))
        said.say()
        lines, step = _few_step(state, c, found)
        for line in lines:
            said.say(line)
        said.say("Next: " + step)
    return few


def _few_step(state: State, asked: int, found=None) -> tuple[list[str], str]:
    """How to grade the marked answers again when the results hold too few of them: the
    lines before the Next line, and its step (without "Next: "). For promptfoo, the
    regrade.yaml steps; else the Next line says how. `asked`: how many marked questions the
    results ask again with another answer (_asked_again)."""
    from judgekeeper import fix

    steps = _steps(state)
    if steps:  # a ready config: change the grader in it
        return [GRADE_MARKED if asked else GRADE_SAME, *steps.split("\n"), ""], fix.FOLLOW_STEPS
    # new answers can't be compared; the Next line says how to grade them
    return [WROTE_NEW] if asked else [], regrade_marked(state, every=True, found=found)


def too_few_here(ws: Workspace, found) -> tuple[str, list[str], str] | None:
    """For a plain run on results whose LLM-as-a-judge changed: when they grade too few of
    the marks check counts for it to tell (_too_few), the line that says so and check's own
    step (_few_step: its lines, and the Next step). None otherwise."""
    data = ws.data()
    m = {i: v for i, v in batches.counted_labels(data, marks.read(ws.marks).counted()).items()
         if v in ("pass", "fail")}  # as check counts them (_state)
    if not m:
        return None
    matched = lookup(found, m, ws)[0]
    kinds = [m[i] for i in matched]
    if not matched or min(kinds.count("pass"), kinds.count("fail")) >= targets.ROUGH:
        return None
    state = State(ws=ws, path=".", data=data, marks=m, saved={})
    gone = [i for i in m if i not in matched]
    lines, step = _few_step(state, _asked_again(found, gone, ws) if gone else 0, found)
    lines = [WROTE_NEW_HERE + line.removeprefix(WROTE_NEW) if line.startswith(WROTE_NEW)
             else line for line in lines]  # the marks can't compare, the grades still can
    return (FEW_HERE.format(p=kinds.count("pass"), f=kinds.count("fail"), need=targets.ROUGH),
            lines, step)


def _steps(state: State) -> str | None:
    """For promptfoo, the three steps that grade the marked answers again with regrade.yaml
    (written if there is none); else None."""
    from judgekeeper import fix

    away = _away(state.ws)
    return fix.regrade_steps(state.ws, program_in(state.ws.root, "check") if away
                             else program("check"), "grader", away=away) \
        if state.data.get("tool") == "promptfoo" else None


def _say_steps(said: Said, state: State) -> bool:
    """_steps, said; whether they were."""
    steps = _steps(state)
    for line in steps.split("\n") if steps else ():
        said.say(line)
    return bool(steps)


def _asked_again(found, ids, ws: Workspace) -> int:
    """How many of the marked answers `ids` the results ask again with another answer: the
    marked question asked (_marked_question), a different answer text."""
    answers: dict[str, set[str]] = {}
    for a in found.pool.answers:
        for q in _questions(a.input):
            answers.setdefault(q, set()).add(_text(a.output))
    rows = _rows(ws)
    return sum(1 for i in ids if (row := rows.get(i)) and any(
        answers.get(q, set()) - {_text(row.get("output"))}
        for q in _marked_question(row.get("input"), row.get("output"))))


def regrade_marked(state: State, every: bool = False, found=None) -> str:
    """The way to new grades on the answers marked (without "Next: "): grade them again as
    the eval tool does, then `check` the new results. Running the eval again would make new
    answers, which can't be compared. `every`: the new results left some out, so it says to
    grade every one. `found`: the new results, whose rule and grader model Inspect's command
    gives again."""
    from judgekeeper import fix

    ws, tool = state.ws, state.data.get("tool")
    check = program("check")
    store = fix.mlflow_store(ws) if tool == "mlflow" else None
    if store:
        return (f"evaluate {'all ' if every else ''}the same traces again with your "
                f"LLM-as-a-judge as it is now "
                f"(`mlflow.genai.evaluate()`), then run `{check} {store}`. It reads the newest "
                f"run.")
    if tool == "inspect":
        log = quote_arg(fix.new_log(ws))
        now = fix.now_options(ws, found) if found is not None else {}
        command = fix.inspect_score(ws, log, now=now)
        then = _run_in(ws, log, _away(ws))
        held = fix.NOW_RULE["instructions"] in command  # the rule is not in the command
        if held and isinstance(now.get("rule"), str) and now["rule"].strip():
            # the rule is known, and -S can't take it: no command to fill in
            return (f"score your {'whole ' if every else ''}marked log again with your "
                    f"LLM-as-a-judge as it is now, with Inspect's score() in Python, saving "
                    f"it as `{log}`, as {fix.EVAL_TOOLS} shows, and then {then}.")
        note = f" {fix.NOT_IN_S}" if held else ""
        return (f"score your {'whole ' if every else ''}marked log again with your "
                f"LLM-as-a-judge as it is now: run `{command}` and then {then}.{note}")
    return _regrade_answers(ws, fix._file(ws, fix.ANSWERS), "your LLM-as-a-judge as it is now",
                            every)


def _regrade_answers(ws: Workspace, answers: str, judge: str, every: bool = False,
                     kept: bool = False) -> str:
    """Grade marked-answers.csv (shown as `answers`) again with `judge`, then `check` the new
    results; `fix` writes the file first when there is none. `every`: each answer in it.
    `kept`: for report.html, whose commands run in the project folder."""
    from judgekeeper import fix

    away = not kept and _away(ws)
    check = _run_in(ws, fix.NEW_RESULTS, away)
    if (fix._folder(ws) / fix.ANSWERS).is_file():
        return (f"grade {'every answer' if every else 'the answers'} in {answers} again with "
                f"{judge}, then {check}.")
    write = _here(ws, "fix") if away else program("fix")
    return (f"run `{write}` to write the answers you marked to {answers}, grade "
            f"{'every one' if every else 'them'} again with {judge}, then {check}.")


def _are(k: int) -> str:
    return "is" if k == 1 else "are"


def _new_rates(marked: dict[str, str], tested: dict[str, str], picked: dict[str, str],
               pool: dict[str, int]) -> dict:
    """The new judge's TPR and TNR on the marks it was tested on, each with its range, as the
    result's are worked out (weighted.general_strata): for report.html's Last check block."""
    items = [(picked[i], marked[i], v) for i, v in tested.items() if i in marked and i in picked]
    out = weighted.general_strata(items, pool)
    return {**{k: out[k] for k in ("tpr", "tpr_interval", "tnr", "tnr_interval")},
            "pool": _sizes(pool)}


def _sizes(pool: dict) -> dict[str, int]:
    """How many answers the judge passed and failed, from the strata's sizes."""
    return {g: sum(n for (_, k), n in pool.items() if k == g) for g in ("pass", "fail")}


def worse_step(old: dict, new: dict, command: str, ws: Workspace, kept: bool = False,
               again: str | None = None) -> str:
    """The next step after "Worse" (without "Next: "), the same in `check`, `judgekeeper` and
    report.html: go back to the old judge (or tool version), or change the judge. A judge
    whose results hold no rule then grades the same marked answers again: running the eval
    again would make new answers, which can't be compared. `kept`: for report.html, which
    names marked-answers.csv from the project folder, as `command` (start.kept_check) does.
    A pass mark tried with --pass-if alone: the old one stays, and `again` (default
    `command`), the check that reads these results, tries another."""
    pm = ws.data().get("pass_mark") or {}
    if (judge_setup.mark_only(old, new) and pm.get("source") == "pass_if"
            and isinstance(pm.get("rule"), str)):
        from judgekeeper.start_fix import _NUMBER

        other = re.sub(rf"(?<![\d.]){_NUMBER}\s*$", "N", pm["rule"])
        return NEXT_MARK_STAYS.format(rule=pm["rule"], check=again or command,
                                      other=quote_arg(other))
    if judge_setup.tool_only(old, new):
        tool = find.NAMES.get(new.get("tool"), new.get("tool"))
        return NEXT_WORSE.format(back=f"the old version of {tool} ({old.get('tool_version')})",
                                 command=command)
    if new.get("rule_hash") is None:
        from judgekeeper import fix

        folder = FOLDER if kept else fix.shown_folder(ws)
        answers = f"{folder}/{fix.FOLDER}/{fix.ANSWERS}"  # plain: report.html too
        if not (old.get("models") or new.get("models")):
            regrade = _regrade_answers(ws, answers, MARKED_WITH, kept=kept)
            if (fix._folder(ws) / fix.ANSWERS).is_file():
                regrade = (f"grade {answers} again with {MARKED_WITH}, then "
                           f"{_run_in(ws, fix.NEW_RESULTS, not kept and _away(ws))}.")
            return NEXT_WORSE_UNNAMED.format(regrade=regrade)
        return NEXT_WORSE_TABLE.format(regrade=_regrade_answers(ws, answers, "it", kept=kept))
    if not judge_setup.changes(old, new):  # the same model and rule, other grades
        return NEXT_WORSE_SAME.format(command=command)
    return NEXT_WORSE.format(back="your old LLM-as-a-judge", command=command)


def last_check(ws: Workspace) -> dict | None:
    """The last check when it found the new judge worse, as report.html says it at the top:
    the new judge's name and the lines the terminal gave for each group. None otherwise."""
    checks = _history(ws)
    last = checks[-1] if checks else {}
    g = last.get("groups") if isinstance(last.get("groups"), dict) else {}
    if not any(isinstance(x, dict) and x.get("verdict") == "worse" for x in g.values()):
        return None
    after = last.get("after") if isinstance(last.get("after"), dict) else {}
    names = [str(m) for m in after.get("models") or []]
    lines = []
    for key, _, _title in GROUPS:
        if isinstance(g.get(key), dict) and "n" in g[key]:
            try:
                unit = "points" if any("points" in x for x in lines) else "percentage points"
                lines.append(" ".join(x.strip() for x in _group_lines(key, g[key], unit)))
            except (KeyError, TypeError):
                continue
    rates = last.get("new_rates") if isinstance(last.get("new_rates"), dict) else {}
    if rates:
        from judgekeeper.front import estimate_lines

        pool = rates.get("pool") if isinstance(rates.get("pool"), dict) else None
        lines += [x.strip() for x in estimate_lines(rates, every_marked(ws), pool)[1:]]
    return {"judge": ", ".join(names) or None, "lines": lines}


def page_worse(ws: Workspace) -> str | None:
    """For the result page the marking page serves, which reads no results: the next step
    after the last check (worse_step, as report.html says it) when that check found the new
    judge worse, the marks still test the old one and none was made since. None otherwise."""
    checks = _history(ws)
    saved = judge_setup.read(ws)
    if not checks or saved is None or last_check(ws) is None:
        return None
    last = checks[-1]
    if judge_setup.hash_of(last.get("before") or {}) != saved["setup_hash"] \
            or not isinstance(last.get("after"), dict):
        return None
    read = marks.read(ws.marks)
    time = str(last.get("time") or "")
    if any(str(x.get("at") or "") > time for x in read.last.values()):
        return None
    return worse_step(last["before"], last["after"], start.kept_check(".", ws.root), ws,
                      kept=True)


def open_worse(ws: Workspace, found, held: bool = False) -> dict | None:
    """The last check, when it found the judge in the newest results (`found`) worse than the
    one the marks test, and no mark was made since: checking again says the same, so the next
    step is worse_step. `held`: any check that kept the marks on the judge before it ("Worse",
    or "Not sure" with a big drop), marks made since or not. For a judge whose results hold no
    rule (a table), only while its grades are the ones that check saw. None otherwise."""
    saved = judge_setup.read(ws)
    checks = _history(ws)
    if saved is None or not checks:
        return None
    last, now = checks[-1], judge_setup.of(found)
    if (judge_setup.hash_of(last.get("before") or {}) != saved["setup_hash"]
            or judge_setup.hash_of(last.get("after") or {}) != judge_setup.hash_of(now)):
        return None
    if not any(isinstance(g, dict) and (g.get("verdict") == "worse" or held and g.get("exit_worse"))
               for g in (last.get("groups") or {}).values()):
        return None
    read = marks.read(ws.marks)
    data = ws.data()
    counted = batches.counted_labels(data, read.counted())  # as check: not a waiting batch's
    time = str(last.get("time") or "")
    if not held and any(str((read.last.get(i) or {}).get("at") or "") > time for i in counted):
        return None
    if now.get("rule_hash") is None or judge_setup.hash_of(last["before"]) == \
            judge_setup.hash_of(now):  # a table, or graded again: the grades that check saw
        old = {**{q["id"]: q["group"] for q in data.get("queue") or []},
               **_read_verdicts(ws, saved["setup_hash"])}
        flips = sorted(i for i, v in _free(found, counted, ws).items()
                       if i in old and old[i] != v)
        if flips != sorted(last.get("flipped") or []):
            return None
    return {"before": last["before"], "after": now}


def _marked_setup(ws: Workspace) -> dict | None:
    """The judge the marks were made on: the one the first check since they began started
    from. None before any check."""
    since = str((marks.read(ws.marks).header or {}).get("created_at") or "")
    return next((x["before"] for x in _history(ws)
                 if str(x.get("time") or "") >= since and isinstance(x.get("before"), dict)),
                None)


def _held(checks: list[dict]) -> bool:
    """The last check (not a "back" one) kept the marks on the judge before it: "Worse", or
    "Not sure" with a big drop (exit_worse). Then they never left it."""
    last = next((c for c in reversed(checks) if c.get("trigger") != "back"), {})
    return any(isinstance(g, dict) and g.get("exit_worse")
               for g in (last.get("groups") or {}).values())


def _unchanged(ws: Workspace, graded: dict) -> dict:
    """The marked answers of `graded` ({id: answer}) that are the ones they were marked on
    (pool.jsonl): the same text and question (_same_answer), steps and outcome."""
    rows = _rows(ws)
    return {i: a for i, a in graded.items() if i in rows and _same_answer(a, rows[i])
            and all(rows[i].get(k) == a.agent.get(k) for k in ("trajectory", "outcome"))}


MARKED_ON, TAKEN_ON = "marked", "taken"  # judged_by: whose grades a file holds


def _setup_tells(ws: Workspace, found) -> bool:
    """`found` says who graded it (a model, rule or prompt in it), and that tells the judge the
    marks were made on from the one a check took on: their setups differ. The same model name
    in both, with no rule or prompt in the results (only the rule changed, as `fix` does),
    tells nothing."""
    from judgekeeper.before_after import _says_who

    if not _says_who(found):
        return False
    marked, saved = _marked_setup(ws), judge_setup.read(ws)
    return marked is None or saved is None or judge_setup.hash_of(marked) != saved["setup_hash"]


def judged_by(ws: Workspace, found) -> str | None:
    """Results that don't say who graded them (no model, rule or prompt in them, or one both
    judges share: _setup_tells), while a check's take-on of another judge's grades holds
    (start.json's `picked`): MARKED_ON when
    each marked answer in them that is unchanged has the grade the marks were made on,
    TAKEN_ON when each has the grade taken on, and one at least differs between the two.
    None when that can't be told: none differs, a mix of the two, or no take-on."""
    try:
        data = ws.data()
    except (OSError, ValueError, AttributeError):
        return None
    picked = data.get("picked")
    if not isinstance(picked, dict) or _setup_tells(ws, found):
        return None
    made_on = picked.get("groups") or {}
    taken = {q["id"]: q["group"] for q in data.get("queue") or [] if isinstance(q, dict)}
    graded = _unchanged(ws, lookup(found, list(marks.read(ws.marks).counted()), ws)[0])
    if not any(made_on.get(i) != taken.get(i) for i in graded):
        return None
    for who, groups in ((MARKED_ON, made_on), (TAKEN_ON, taken)):
        if all(a.verdict == groups.get(i) for i, a in graded.items()):
            return who
    return None


def on_marked_judge(ws: Workspace, found) -> bool:
    """While a check's take-on holds, whether `found` was graded by the LLM-as-a-judge the
    marks were made on: told by the grades of the marked answers when nothing in it says who
    graded it (judged_by), else by its setup, the one the marks were made on and not the one
    taken on (a judge_model column naming the model marked with)."""
    if judged_by(ws, found) == MARKED_ON:
        return True
    from judgekeeper.before_after import _says_who

    try:
        if not isinstance(ws.data().get("picked"), dict) or not _says_who(found):
            return False
    except (OSError, ValueError, AttributeError):
        return False
    marked, saved = _marked_setup(ws), judge_setup.read(ws)
    if marked is None or saved is None:
        return False
    now = judge_setup.hash_of(judge_setup.of(found))
    return now == judge_setup.hash_of(marked) and now != saved["setup_hash"]


def as_marked(ws: Workspace, found) -> Workspace | None:
    """While a check's take-on holds and `found` was graded by the LLM-as-a-judge the marks were
    made on (on_marked_judge): `ws` as going back to it (_restore) would make it, in memory
    only, so a --before measures that file without moving the marks (None otherwise)."""
    import copy

    try:
        data = ws.data()
    except (OSError, ValueError):
        return None
    picked = data.get("picked")
    if not isinstance(picked, dict) or not on_marked_judge(ws, found):
        return None
    groups = picked.get("groups") or {}
    data["queue"] = [{**q, "group": groups.get(q["id"], q["group"])} for q in data["queue"]]
    data["pool"] = picked.get("pool") or data.get("pool")
    for key in ("picked", "checked_at", "earlier_grades"):  # every grade is that judge's
        data.pop(key, None)
    data.update(rule=found.rule, one_rule=found.one_rule, judge=found.judge,
                fingerprint=scrub_fingerprint(found.fingerprint))
    seen = copy.copy(ws)
    seen.data = seen.cached_data = lambda: copy.deepcopy(data)
    seen.cached_strata = lambda: batches.strata(data)
    return seen


# A --before on the file the marks were made on, after a take-on (as_marked)
AS_MARKED = ("This result is about {file}, graded by the LLM-as-a-judge you marked with "
             "({model}). Your project still uses the one your last check took on.")


def as_marked_line(found, file: str) -> str:
    """AS_MARKED for `found`, named `file` here."""
    names = [re.split(r"[:/]", str(m))[-1] for m in judge_setup.of(found).get("models") or []]
    return AS_MARKED.format(file=file, model=", ".join(names) or "model not named")


def _back_by_grades(ws: Workspace, found) -> bool:
    """Back to the judge the marks were made on, told by the grades (judged_by)."""
    return judged_by(ws, found) == MARKED_ON


def back_to_marked(ws: Workspace, found, say, again: int | None = None,
                   closed: list[str] | None = None) -> str | None:
    """The judge in the newest results (`found`) is the one the marks were made on, and the
    last check was of another judge: the line that says so ("" when that check kept the
    marks on this judge, _held: they never left it, so there is nothing to say), else None. When that check moved
    the marks to the other judge, they test the judge they were made on again, with the grades
    they were made on (no AI call, _restore); after a "Worse", nothing was moved, and that
    "Worse" no longer applies (open_worse). Only for a judge that gives the marked answers the
    grades they were made on, for every tool: a table's judge too. With `again` (how many
    marks count now), the line also when the last check was that "back", with as many marks:
    the same results get the same answer. The line on the marking page it closes
    (_close_page) goes in `closed`, to say after this one; with no `closed`, nothing is said."""
    marked, saved, checks = _marked_setup(ws), judge_setup.read(ws), _history(ws)
    if marked is None or saved is None or not checks:
        return None
    now = judge_setup.of(found)
    by_grades = _back_by_grades(ws, found)  # nothing in the results says which judge
    last = checks[-1]
    to_now = judge_setup.hash_of(last.get("after") or {}) == judge_setup.hash_of(now)
    if not by_grades and (judge_setup.hash_of(now) != judge_setup.hash_of(marked)
                          or to_now and not (again is not None and last.get("trigger") == "back"
                                             and last.get("marks") == again)):
        return None
    data = ws.data()
    made_on = (data.get("picked") or {}).get("groups") or {
        q["id"]: q["group"] for q in data.get("queue") or []}
    graded = lookup(found, list(marks.read(ws.marks).counted()), ws)[0]
    if by_grades:  # only answers whose text is unchanged say which judge graded them
        graded = _unchanged(ws, graded)
    if not graded or any(a.verdict != made_on.get(i) for i, a in graded.items()):
        return None  # no marks (after --new): no result from them stands
    restored = by_grades or saved["setup_hash"] != judge_setup.hash_of(now)
    new = found.results[0].rel if found.results else None
    # the file the check the marks leave read (_adopt), kept to say on each "back" after
    left = data.get("results_read") if restored else data.get("results_left")
    left = left if isinstance(left, str) and left and new and left != new else None
    with page.one_at_a_time(ws.dir, say):  # two runs at once: one writes
        if restored:
            _restore(ws, found, now)
            if left:
                from judgekeeper.start_label import _write_json

                _write_json(ws.start, {**ws.data(), "results_left": left})
        # the marks' grades from this judge: the next change is compared with them
        _save_verdicts(ws, now, found, {i: a.verdict for i, a in graded.items()})
    if restored:
        _close_page(ws, closed.append if closed is not None else (lambda line: None), file=new)
    elif not left and _held(checks):
        return ""  # a check refused the other judge: the marks never left this one
    names = [re.split(r"[:/]", str(m))[-1] for m in now.get("models") or []]
    back = BACK.format(model=", ".join(names) or "model not named")
    if left:
        from judgekeeper import textio

        def shown(rel: str) -> str:
            return textio.line_path(Path(textio.kept_at(rel, ws.root)))

        # "last" only when the last check is the one that read it: not a "Worse" since
        last_read = restored and judge_setup.hash_of(last.get("after") or {}) == saved["setup_hash"]
        then = LAST_READ if last_read else EARLIER_READ
        back += " " + then.format(old=shown(left), new=shown(new))
    return back


# Results of the same judge grade answers it had not graded (earlier_grades): taken in
TOOK_LEFT = ("Your new results grade {k} {answers} that had no grade before. judgekeeper adds "
             "these grades, so your marks on those answers count now.")


def took_left(k: int) -> str:
    """TOOK_LEFT for `k` answers."""
    return TOOK_LEFT.format(k=k, answers="answer" if k == 1 else "answers")


def take_new_grades(ws: Workspace, found) -> str | None:
    """The judge the marks test now (unchanged in `found`) grades answers it had no grade on
    (earlier_grades): start.json takes them (take_grades) and the result is made again, so
    a mark there counts and a mark that waited is counted. The line that says so, else None."""
    try:
        earlier = list(ws.data().get("earlier_grades") or [])
    except (OSError, ValueError, AttributeError):
        return None
    answers = {i: a for i, a in _matched(found, earlier, ws).items()
               if a.verdict in ("pass", "fail")}
    grades = {i: a.verdict for i, a in answers.items()}
    if not grades:
        return None
    with page.one_at_a_time(ws.dir, lambda line: None):  # two runs at once: one writes
        take_grades(ws, found, answers)
        waited = {i: grades[i] for i in marks.read(ws.marks).counted() if i in grades}
        if waited:  # marks that waited: the next change is compared with these grades
            _save_verdicts(ws, judge_setup.of(found), found, waited)
    _report(ws, adopted=True)
    return took_left(len(grades))


def take_grades(ws: Workspace, found, answers: dict) -> None:
    """The judge the marks test now (in `found`) graded answers that had only an earlier
    judge's grade (`earlier_grades`): start.json keeps its grades on them from now on, and
    pool-judge.jsonl its records ({id: its answer} `answers`, _write_grades)."""
    from judgekeeper.start_label import _write_json

    grades = {i: a.verdict for i, a in answers.items()}
    _write_grades(ws, found, answers, grades)
    data = ws.data()
    data["queue"] = [{**q, "group": grades.get(q["id"], q["group"])}
                     for q in data.get("queue") or []]
    kinds = [q["group"] for q in data["queue"]]
    data["pool"] = {**(data.get("pool") or {}), "pass": kinds.count("pass"),
                    "fail": kinds.count("fail")}
    left = [i for i in data.get("earlier_grades") or [] if i not in grades]
    data.pop("earlier_grades", None)
    if left:
        data["earlier_grades"] = left
    _write_json(ws.start, data)


def _pass_if_refused(state: State) -> str | None:
    """Why `check --pass-if` can't read these results with it: grades that are no scores, or
    a pass mark the eval sets itself. None when the scores are read with --pass-if."""
    pm = state.data.get("pass_mark") or {}
    if pm.get("source") == "pass_if":
        return None
    check = _here(state.ws, "check")
    return (MARK_ELSEWHERE.format(where=mark_set_in(pm, check)) if pm
            else NO_SCORES.format(check=check))


def _close_page(ws: Workspace, say, file: str | None = None, grades: bool = False) -> bool:
    """The marks test another judge now: an open marking page would still show the one
    before, so it closes (as for a new batch), and the next `mark` (of the results `file`
    read, kept_path, when given) opens it fresh. Says so (PAGE_CLOSED), or that the page did
    not answer or is still there (PAGE_NO_ANSWER): never an error, as the check is written.
    `grades`: the same model and rule, new grades only (PAGE_CLOSED_GRADES). Whether it said a
    line."""
    from judgekeeper import background
    from judgekeeper.label import LabelError, is_open

    mark = mark_here(ws, file)
    try:
        if not is_open(ws.dir):
            return False
        closed = background.stop(ws.dir)
    except (LabelError, OSError):
        closed = False
    if closed:
        say((PAGE_CLOSED_GRADES if grades else PAGE_CLOSED).format(mark=mark))
    else:
        say((PAGE_NO_ANSWER_GRADES if grades else PAGE_NO_ANSWER).format(
            stop=_here(ws, "--stop"), mark=mark))
    return True


def mark_here(ws: Workspace, file: str | None = None) -> str:
    """`mark` for this project from here (of the results `file`, a path .judgekeeper/ keeps,
    when given): with its pass mark when it was given with --pass-if, which `mark` needs to
    read the scores. Every `mark` a line names is this."""
    from judgekeeper import textio

    base = (f"{program('mark')} {runnable(textio.kept_at(file, ws.root), labels=False)}" if file
            else _here(ws, "mark"))
    return base + _mark_flags(ws)


def _mark_flags(ws: Workspace) -> str:
    """The flags every `mark` a line names for this project carries (mark_here)."""
    pm = ws.data().get("pass_mark") or {}
    rule = pm.get("rule") if pm.get("source") == "pass_if" else None
    return (f" --pass-if {quote_arg(rule)}" if rule else "") + _page_flags(ws)


def mark_more_step(ws: Workspace) -> str:
    """The step, without "Next: ", to mark more answers: `mark` for this project from here,
    or, when its folder can't be named from here (in another person's home folder, say),
    `mark` run there, with no path to type."""
    from judgekeeper import textio

    if _away(ws) and runnable(os.path.abspath(ws.root), labels=False) in textio.ANOTHER_DRIVE:
        return (f"go to your project folder, then run `{program_in(ANYWHERE, 'mark')}"
                f"{_mark_flags(ws)}` there to mark more answers.")
    return f"run `{mark_here(ws)}` to mark more answers."


def _page_flags(ws: Workspace) -> str:
    """--port and --no-browser as the run that made the result was given them (result.json's
    flags), for a `mark` the terminal names: the page opens as it did before."""
    from judgekeeper import start

    flags = start.saved_flags((_saved_result(ws) or {}).get("flags"))
    words = start.repeated_flags(port=flags.get("port", start.DEFAULT_PORT),
                                 no_browser=flags.get("no_browser", False))
    return "".join(f" {w}" for w in words)


def _restore(ws: Workspace, found, setup: dict) -> None:
    """The marks test the judge they were made on again (`found`, its `setup`): start.json
    takes back the grades the marks were picked by, judge.json that judge, and the result is
    made again from them."""
    from judgekeeper.start_label import _write_json

    data = ws.data()
    picked = data.get("picked") or {}
    groups = picked.get("groups") or {q["id"]: q["group"] for q in data.get("queue") or []}
    _adopt(ws, found, {i: groups[i] for i in marks.read(ws.marks).counted() if i in groups})
    data = ws.data()
    data["queue"] = [{**q, "group": groups.get(q["id"], q["group"])} for q in data["queue"]]
    data["pool"] = picked.get("pool") or data.get("pool")
    for key in ("picked", "checked_at", "earlier_grades"):  # every grade is that judge's again
        data.pop(key, None)
    _write_json(ws.start, data)
    judge_setup.save(ws, setup, found.metric)
    _report(ws, adopted=True)


def _history_line(line: dict) -> dict:
    """`line` scrubbed for history.jsonl, its setups as judge.json keeps them
    (judge_setup.keys_hidden): they are compared with the setups read later."""
    out = scrub_value(line)
    out["before"], out["after"] = (judge_setup.keys_hidden(line[k]) for k in ("before", "after"))
    return out


def _same_as_last(state: State, line: dict) -> bool:
    """Whether the last check in history.jsonl is this one again (the same judges, the same
    result): a "Worse" that is still open is not a new check."""
    checks = _history(state.ws)
    if not checks:
        return False
    last = checks[-1]
    same = (judge_setup.hash_of(last.get("before") or {}) == judge_setup.hash_of(line["before"])
            and judge_setup.hash_of(last.get("after") or {}) == judge_setup.hash_of(line["after"]))
    return same and last.get("groups") == line["groups"]


def _refresh_mistakes(ws: Workspace) -> None:
    """fix/mistakes.md describes the judge the marks test now (fix.refresh_mistakes)."""
    from judgekeeper import fix

    try:
        fix.refresh_mistakes(ws)
    except (OSError, ValueError, KeyError):
        pass  # the next `fix` writes it


def _in_use(ws: Workspace, flags):
    """The result's flags (start.run_flags) with the file in use now: when they name a
    results file and the marks test the one start.json's `given` names (a check took it on,
    _adopt), that one. So every command made from them (--stop, fix, the result pages) reads
    the LLM-as-a-judge the marks test, never the one before it."""
    try:
        given = ws.data().get("given")
    except (OSError, ValueError, AttributeError):
        return flags
    path = flags.get("path") if isinstance(flags, dict) else None
    if isinstance(given, str) and given and isinstance(path, str) and path != given \
            and given_results(path):
        return {**flags, "path": given}
    return flags


def _report(ws: Workspace, adopted: bool = False, worse: str | None = None) -> None:
    """report.html again (when there is a result). `adopted`: the marks test the new judge
    now, so the result is made again from its grades (start_label.store_result): the report's
    counts, lists and kept-aside count all describe that one judge. `worse`: the next step
    after a "Worse" (worse_step)."""
    from judgekeeper.start_label import StartSession, store_result, write_report

    try:
        saved = loads(ws.result_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    try:
        if adopted and isinstance(saved, dict):
            flags = _in_use(ws, saved.get("flags"))
            pm = ws.data().get("pass_mark") or {}
            if isinstance(flags, dict) and flags.get("pass_if") and pm.get("source") == "pass_if":
                flags = {**flags, "pass_if": pm.get("rule")}  # its commands read with that mark
            store_result(ws, StartSession(ws), flags, redraw=True)
        else:
            write_report(ws, worse=worse)
    except OSError:
        pass  # the check is saved; the report catches up with the next result


# The command ------------------------------------------------------------------------------------

def _print(text: str = "") -> None:
    said_next(text)
    print(one_line(scrub(grader_words.swap(text))))
    flush_stdout()


class _Printed(Said):
    """Said as it goes, so the question is asked in its place among the lines."""

    def say(self, text: str = "") -> None:
        if not text.startswith("Next:") and len(one_line(text)) <= 80:
            _print(text)
            for line in held_lines(text):  # a name left out of the command above, as data
                _print(line)
        else:
            super().say(text)

    def _say(self, line: str) -> None:
        _print(line)


def run(path: str = ".", pass_if: str | None = None) -> int:
    """`judgekeeper check`. Returns the exit code."""
    _print(f"judgekeeper {__version__}")
    _print()
    hook = old_hook(path)
    if hook:
        for line in wrap(hook):
            _print(line)
        _print()
    _print(STEP)
    _print()
    return full(path, _Printed(), pass_if)


__all__ = ["full", "groups", "run"]


def _marked_rule_kept(data: dict) -> None:
    """start.json's rule as the one the marks were made with (fix.marked_rule), before a check
    puts the new judge's rule in its place: kept from the first such check on."""
    if "marked_rule" not in data and data.get("one_rule", True) and isinstance(
            data.get("rule"), str):
        data["marked_rule"] = data["rule"]

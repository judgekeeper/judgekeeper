"""Find the LLM-as-a-judge's saved results for `judgekeeper` and `mark`, and make the pool.

No AI call and no API key: everything comes from files the user's eval tool already saved
(see judgekeeper.find). judgekeeper never runs the user's app, eval or code; when there are
too few answers it prints the command that makes more, and the user runs it.

The pool is every answer with a clear pass or fail. A repeat of the same answer (input,
output and any agent steps) is read from the newest results file that has it: repeats with
the same grade count once, and repeats with different grades each count as an answer of
their own (build_pool). An answer with no real decision (judge_check) is left out, counted
and said.

Questions are asked only at a terminal. Without one, judgekeeper prints the question as the
flag that answers it and exits 3; `--yes` answers a yes/no question as that question
says (Talk.confirm's `with_yes`), but never picks between tools or judges.
"""

from __future__ import annotations

import json
import math
import operator
import os
import re
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

from judgekeeper import (
    find,
    grader_words,
    judge_check,
    keys,
    mapper,
    settings,
    table,
    targets,
    textio,
)
from judgekeeper.fingerprint import JudgeFingerprint
from judgekeeper.links import said
from judgekeeper.metrics import ERROR
from judgekeeper.normalise import Normaliser, UnmappedValue, parse_label_map
from judgekeeper.readers import (
    read_deepeval,
    read_inspect,
    read_label_studio,
    read_mlflow,
    read_promptfoo,
)
from judgekeeper.readers.inspect_logs import DEFAULT_PROMPT
from judgekeeper.readers.promptfoo import is_stripped_warning
from judgekeeper.records import (
    CODE,
    CUT_END,
    CUT_OFF,
    CUT_OFF_FROM,
    DEFAULT_NAME,
    HUMAN,
    LLM,
    NO_MARK,
    OLD_DEFAULT_NAME,
    WHOLE_ANSWER,
    Damaged,
    Mark,
    RecordList,
    RecordsError,
    ScoreRecord,
    _consensus,
    _verdict_value,
    damaged,
    derive_record_id,
    fingerprint_known,
    graded_rest,
    left_out_note,
    load_json,
    read_records,
)
from judgekeeper.redact import REDACTED, one_line, scrub
from judgekeeper.table import (
    KNOWN_COLUMNS,
    MORE_CELLS,
    _blank,
    as_marked_rows,
    cut_off,
    make_fingerprint,
    open_quote,
    read_table,
    sheet_id,
    wide_row_hint,
)
from judgekeeper.textio import (
    flush_stdout,
    held_lines,
    plural,
    quote_arg,
    quoted_name,
    read_utf8,
    shown_path,
    tick,
)

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_QUESTION = 3  # stopped at a question it cannot ask (no terminal); nothing went wrong

ROUGH = targets.ROUGH  # the label targets every command shares
MIN_POOL = 2 * ROUGH  # a rough check needs ROUGH of each
RUBRIC_WIDTH = 70  # characters of the rule's first line shown in the first block
GIVEN_BY_YOU = "given by you"
POINT_ME = "Point judgekeeper at the results: {program} path/to/results.json"
NEW_HERE = "Starting a new project here? Run `{command}`."  # after reading the folder above
# After "No saved X results found": what to run instead, never the command that just failed
TOOL_BELOW = "run `{command}` to check the {results} in {folder}/."
TOOL_OTHERS = "run `{command}` to read the results found here."  # {command}: without --tool
TOOL_ELSEWHERE = "run `{command}` in the folder that holds your {results}."
TOOL_PROJECT = "run `{command}` in {folder}/ to read the results found there."  # without --tool
TABLE_RESULTS = "CSV, TSV or JSONL results file"  # a table's results, in TOOL_* lines
RECORDS_ABOVE = ("Nothing to read here, but judgekeeper.record() saves your LLM-as-a-judge's "
                 "decisions at the project root: reading them in {root}.")
PAIRWISE = "These are A/B comparisons. judgekeeper handles pass/fail answers for now."
HUMAN_COLUMNS = ("human_label", "label")
FILE_READERS = {"promptfoo": read_promptfoo, "deepeval": read_deepeval, "inspect": read_inspect,
                "label-studio": read_label_studio}
_DESCRIPTION = re.compile(r"^description:[ \t]*(.*?)[ \t]*$", re.MULTILINE)
_YAML_BLOCK = re.compile(r"^[>|][+-]?$")  # a folded (>) or literal (|) block scalar


def yaml_description(text: str) -> str | None:
    """The top-level `description:` of a YAML config, with no YAML reader: a plain or quoted
    value, or a folded (`>-`) or literal (`|`) block, its lines joined with spaces."""
    m = _DESCRIPTION.search(text)
    if not m:
        return None
    value = m[1].strip()
    if _YAML_BLOCK.fullmatch(value):
        lines = []
        for line in text[m.end():].splitlines()[1:]:
            if line.strip() and not line.startswith((" ", "\t")):
                break
            lines.append(line.strip())
        value = " ".join(x for x in lines if x)
    elif len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value.strip() or None


def same_words(a: str | None, b: str | None) -> bool:
    """Two descriptions are the same when they differ only in spaces and line breaks."""
    return a is not None and b is not None and " ".join(a.split()) == " ".join(b.split())


class StartError(Exception):
    """`start` cannot go on: a usage error (exit 2). `next_step`: the words of its Next: line
    (cli.main), where {command} is the command as it was run, without the flag `drop`."""

    def __init__(self, message: str = "", next_step: str | None = None,
                 drop: str | None = None):
        super().__init__(message)
        self.next_step, self.drop = next_step, drop


class Stop(Exception):
    """`start` stops here, having said why. `ended`: the usual end of a run that read the
    results with nothing in doubt (every answer marked, a kind still short), so the results
    read are kept as the last ones read; any other stop keeps nothing."""

    def __init__(self, code: int, ended: bool = False):
        super().__init__(code)
        self.code = code
        self.ended = ended


def _interactive() -> bool:
    """Whether a person types the input at a terminal. On Windows the NUL device says it is a
    terminal too, so there the input must also be a console."""
    try:
        if not (sys.stdin and sys.stdin.isatty()):
            return False
    except (AttributeError, ValueError):
        return False
    return not textio.is_windows() or _console(sys.stdin)


def _console(stream) -> bool:
    """Whether `stream` is a Windows console; when Windows cannot say, it is not one."""
    try:
        import ctypes
        import msvcrt
    except ImportError:
        return False
    try:
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))  # a HANDLE is a pointer
        mode = ctypes.c_ulong()
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (AttributeError, OSError, ValueError, TypeError, ctypes.ArgumentError):
        return False


# The flags a printed "run this next" command repeats, in this order: (run's parameter,
# flag). --port and --no-browser follow them. Left out on purpose (NOT_REPEATED): --yes, which
# each hint adds when it needs it, and --new, --wait and --stop, which do one thing once.
REPEATED = (("tool", "--tool"), ("metric", "--metric"), ("experiment", "--experiment"),
            ("tracking_uri", "--tracking-uri"), ("pass_if", "--pass-if"), ("label_map", "--label-map"),
            ("judge_model", "--judge-model"))
NOT_REPEATED = frozenset({"new", "wait", "stop", "yes"})
DEFAULT_PORT = 8765


def repeated_flags(path: str | Path = ".", port: int = DEFAULT_PORT, no_browser: bool = False,
                   kept: bool = False, **values) -> tuple[str, ...]:
    """The words a printed command repeats: the path (unless this folder), each REPEATED flag
    that was given, then --port (unless the default) and --no-browser. A value that starts
    with "-" goes after its flag's "=" (`--metric=--yes`): argparse would read it as a flag.
    `kept`: for a command kept in a file or on the page (quote_arg)."""
    words = [] if str(path) == "." else [path_word(path, kept)]
    for name, flag in REPEATED:
        if values.get(name) is not None:
            value = quote_arg(str(values[name]), kept)
            words += ([f"{flag}={value}"] if str(values[name]).startswith("-")
                      else [flag, value])
    return (*words, *page_flags(port, no_browser))


def page_flags(port: int | None = DEFAULT_PORT, no_browser: bool = False) -> tuple[str, ...]:
    """How the run opened its page, as every printed command that opens it again repeats it:
    --port unless the default (0 too: any free port), then --no-browser when given. The one
    rule for Next: lines, the lines after --stop and the pages' "To come back" footers."""
    port_words = () if port is None or port == DEFAULT_PORT else ("--port", str(port))
    return (*port_words, *(("--no-browser",) if no_browser else ()))


def path_word(path: str | Path, kept: bool = False) -> str:
    """The path a command is given, as a printed command repeats it: one typed in full is
    said from here in a terminal (textio.runnable), never the whole path; one kept in a file
    or on the page (`kept`) is from the project folder already (front._flags_of). One typed
    from here through a top folder (textio.through_top) is said as a whole one is."""
    if not kept and os.path.isabs(str(path)):
        return textio.runnable(str(path), labels=False)
    if not kept and textio.through_top(path):
        return textio.runnable(os.path.abspath(path), labels=False)
    return textio.path_arg(path, kept)


def flag_word(flag: str, value: str) -> str:
    """`flag value` as a printed command says it, quoted (quote_arg): a value that starts with
    "-" after "=" (`--metric=--yes`), as repeated_flags does."""
    quoted = quote_arg(str(value))
    return f"{flag}={quoted}" if str(value).startswith("-") else f"{flag} {quoted}"


def _braces(text: str) -> str:
    """`text` in a Next: line that is formatted with {command}: its braces doubled."""
    return text.replace("{", "{{").replace("}", "}}")


def shown_name(name: str, quoted: bool = False) -> str:
    """A name read from a file (an LLM-as-a-judge, an experiment) in a line: quoted
    (quoted_name) when `quoted` or when it holds "Next:", so it never reads as a line
    judgekeeper says, and on one line (repr) when it holds a line break."""
    if any(c in name for c in "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"):
        return repr(name)
    return quoted_name(name) if quoted or "next:" in name.lower() else name


def run_flags(path: str | Path = ".", port: int = DEFAULT_PORT, no_browser: bool = False,
              **values) -> dict:
    """The path and the flags a printed command repeats (repeated_flags), as data: what
    result.json and the page keep, so each command they show is rebuilt (command_from)."""
    flags = {"path": str(path), "port": port, "no_browser": no_browser}
    flags.update({name: str(values[name]) for name, _ in REPEATED
                  if values.get(name) is not None})
    return flags


def saved_flags(flags) -> dict:
    """`flags` (run_flags) as read back from a file: only what run_flags writes, each of its
    kind and on one line; anything else is left out."""
    if not isinstance(flags, dict):
        return {}

    def ok(value) -> bool:
        return isinstance(value, str) and value.isprintable()

    port = flags.get("port")
    out = {"path": flags["path"]} if ok(flags.get("path")) else {}
    if isinstance(port, int) and not isinstance(port, bool) and 0 <= port <= 65535:
        out["port"] = port
    if flags.get("no_browser") is True:
        out["no_browser"] = True
    out.update({name: flags[name] for name, _ in REPEATED if ok(flags.get(name))})
    return out


def command_from(flags, subcommand: str = "", kept: bool = False) -> str:
    """textio.program(subcommand) and the flags `flags` keep (run_flags, checked by
    saved_flags), written again by repeated_flags: never a command's text read from a file."""
    return " ".join((textio.program(subcommand),
                     *repeated_flags(kept=kept, **saved_flags(flags))))


def saved_back(back) -> dict | None:
    """How to come back to a page as typed where it was started (front._back): the path as
    given there and the program as typed there, each one line of text; else None."""
    def ok(value) -> bool:
        return isinstance(value, str) and value.isprintable() and 0 < len(value) < 4096

    if isinstance(back, dict) and ok(back.get("path")) and ok(back.get("program")):
        return {"path": back["path"], "program": back["program"]}
    return None


def come_back(flags, back=None) -> str:
    """`judgekeeper mark` with the flags `flags` keep, as the page's footer says it: run in
    the project folder (command_from), with the program as typed where the page was started
    (`back`, saved_back) when known."""
    back = saved_back(back)
    if back is None:
        return command_from(flags, "mark", kept=True)
    words = repeated_flags(kept=True, **saved_flags(flags))
    return " ".join((f"{back['program']} mark", *words))


def kept_check(path, root) -> str:
    """`judgekeeper check` as report.html keeps it: the program named plainly
    (textio.plainly), with `path` from the project folder `root` (textio.kept_path) when it
    is not the project folder itself."""
    kept = "." if str(path) == "." else textio.kept_path(path, root)
    with textio.plainly():
        shown = textio.program("check")
    return " ".join((shown, *([] if kept == "." else [path_word(kept, True)])))


def kept_command(flags, subcommand: str = "") -> str:
    """command_from for a file in .judgekeeper/ or report.html: the program named plainly
    (textio.plainly), never by its path; the flags' path is from the project folder already
    (front._flags_of)."""
    with textio.plainly():
        return command_from(flags, subcommand, kept=True)


def held_values(flags) -> list[str]:
    """The values a kept command made from `flags` shows as NAME (quote_arg), in order: on
    Windows, each is said beside it as data."""
    flags = saved_flags(flags)
    values = [flags.get("path", "."), *(flags[name] for name, _ in REPEATED if name in flags)]
    return list(dict.fromkeys(v for v in values if v != "." and textio.held_back(v)))


def without_port(flags: tuple[str, ...]) -> tuple[str, ...]:
    """`flags` without --port and its value."""
    out, words = [], iter(flags)
    for word in words:
        if word == "--port":
            next(words, None)
        elif not word.startswith("--port="):
            out.append(word)
    return tuple(out)


class Talk:
    """What finding the judge says, and the questions it asks when there is a person to
    answer. `flags` (repeated_flags) are what every printed command repeats."""

    subcommand = ""  # every printed command starts with textio.program(subcommand)
    asks_everything = False  # without a terminal, ask instead of taking a default (front.py)
    given = False  # a PATH was given on the command line: that folder is the project
    read_in: str | None = None  # the folder above read (no PATH given), from here (_locate)

    def __init__(self, yes: bool = False, quiet: bool = False, flags: tuple[str, ...] = (),
                 path: str | Path = "."):
        self.yes = yes
        self.quiet = quiet
        self.flags = flags
        self.path = str(path)  # the path the person gave; flags[0] when it is not "." or
        # when "." was typed (given)
        self._blank = True  # the last line said was empty: never two in a row

    @property
    def program(self) -> str:
        """`judgekeeper`, or `uvx judgekeeper@<version>` when uvx started it."""
        return textio.program(self.subcommand)

    def command(self, *extra: str) -> str:
        """`judgekeeper` with the person's flags, then `extra`: run as printed, it gets
        past the question it answers. After a climb, one with --tool (it never climbs)
        names the folder read."""
        if self.read_in is not None and any(w.split("=", 1)[0] == "--tool" for w in extra):
            return self.command_in(textio.path_arg(self.read_in), *extra)
        return " ".join((self.program, *self._flags_for(extra), *extra))

    def command_at(self, where: str | Path, *extra: str) -> str:
        """`command`, with `where` (a path inside the folder the person gave) as the path,
        written with forward slashes on every system, as the lines that name it write it."""
        flags = self._flags_for(extra)
        given = flags[:1] == (path_word(self.path),) and (self.path != "." or self.given)
        flags = flags[1:] if given else flags
        path = Path(where) if self.path == "." else Path(self.path) / where
        if self.read_in is not None:  # a folder above read (a climb, a session): from here
            path = Path(self.read_in) / where
        return " ".join((self.program, textio.path_arg(path.as_posix()), *flags, *extra))

    def command_in(self, folder: str, *extra: str, away: bool = False) -> str:
        """`command` run on `folder` (written as it goes on the line, from the folder the
        command runs in) in place of the person's path, where the command takes its path;
        "" for none (the command run in that folder). `away`: another project's folder, so
        without --port (this run's page, or the one that took it, holds that port; the
        default moves to a free one)."""
        flags = self._flags_for(extra)
        if away:
            flags = without_port(flags)
        given = flags[:1] == (path_word(self.path),) and (self.path != "." or self.given)
        return " ".join((self.program, *([folder] if folder else []),
                         *(flags[1:] if given else flags), *extra))

    def _flags_for(self, extra: tuple[str, ...]) -> tuple[str, ...]:
        """The person's flags without those `extra` gives again (`--flag value` or
        `--flag=value`): argparse keeps only the last, so theirs would be lost anyway."""
        again = {w.split("=", 1)[0] for w in extra} & {flag for _, flag in REPEATED}
        path = 1 if self.flags[:1] == (path_word(self.path),) and (
            self.path != "." or self.given) else 0
        kept, words = list(self.flags[:path]), iter(self.flags[path:])
        for word in words:
            if word in again:
                next(words, None)  # its value
            elif word.split("=", 1)[0] not in again:
                kept.append(word)
        return tuple(kept)

    def say(self, text: str = "") -> None:
        if self.quiet or (not text and self._blank):
            return
        textio.said_next(text)
        try:  # stdout closed by the program reading it: the exit code stays the command's
            print(said(text))
            for line in held_lines(text):  # a name left out of the command above, as data
                print(said(line))
        except OSError:
            pass
        flush_stdout()  # piped or in the background, lines must not wait in a buffer
        self._blank = not text

    def choose(self, title: str, options: list[str], flag_hint: str,
               ask: str = "Which one?", flag: str | None = None, values=(),
               what: str | None = None, keep: int = 0) -> int:
        """The index of the option the person picks. Without a terminal: the hint, exit 3.
        `flag` (with `values`, one per option) answers it, and `what` says what is chosen;
        `judgekeeper` (front.py) words its Next: line from them. A choice of names (a name
        flag) shows the first LIST_LIMIT, and the last `keep` options, which are not names."""
        if not _interactive():
            for line in flag_hint.splitlines():
                self.say(line)
            raise Stop(EXIT_QUESTION)
        self.say(title)
        shown = list(range(len(options)))
        left = len(options) - keep - LIST_LIMIT
        if names_flag(flag) and left > 0:  # any other name is chosen with its flag
            shown = shown[:LIST_LIMIT] + shown[len(options) - keep:]
        for n, i in enumerate(shown, 1):
            self.say(f"  {n}. {options[i]}")
            if n == LIST_LIMIT and len(shown) < len(options):
                self.say(f"  {more(left)}: choose one of them with {flag} NAME")
        while True:
            answer = self._input(f"{ask} [1-{len(shown)}]: ")
            if answer.isdigit() and 1 <= int(answer) <= len(shown):
                return shown[int(answer) - 1]

    def confirm(self, question: str, default: bool, hint: str, with_yes: bool) -> bool:
        """Yes or no. Without a terminal, `--yes` answers `with_yes`; else the hint, exit 3."""
        if not _interactive():
            if self.yes:
                return with_yes
            self.say(hint)
            raise Stop(EXIT_QUESTION)
        while True:
            prompt = f"{question} {'[Y/n]' if default else '[y/N]'} ".lstrip()
            answer = self._input(prompt).lower()
            if not answer:
                return default
            if answer in ("y", "yes", "n", "no"):
                return answer.startswith("y")

    def ask(self, question: str, default: str) -> str | None:
        """A short text answer at a terminal (Enter takes `default`); None without one."""
        if not _interactive():
            return None
        return self._input(f"{question} [{default}] ") or default

    def ask_yes(self, question: str) -> bool:
        """A yes/no confirmation at a terminal, default yes; False without one."""
        if not _interactive():
            return False
        return self.confirm(question, default=True, hint=question, with_yes=False)

    def looking(self, root: Path) -> None:
        """Say which folder is searched."""
        self.say(f"Looking in {root} ...")
        self.say()

    def remember(self, flag: str, chosen: str, line: str | None = None) -> None:
        """After the person picks at "Which one?": the flag that picks it without asking."""
        self.say(line or f"(Next time: {flag} {quote_arg(chosen)})")

    def stop(self, code: int, next_step: str | None = None, as_given: bool = False) -> Stop:
        """The Stop to raise once the lines that say why were said. `next_step` is what
        `judgekeeper` (front.py) puts in its Next: line; `start` says its own. The code is
        always `code` here (`as_given` is for front.FrontTalk)."""
        return Stop(code)

    def _input(self, prompt: str) -> str:
        try:
            return input(one_line(prompt)).strip()
        except EOFError:
            raise Stop(EXIT_QUESTION) from None


# The pool --------------------------------------------------------------------------------

@dataclass
class Answer:
    id: str
    input: object
    output: object
    verdict: str  # pass or fail
    reason: str
    score: float | None
    fingerprint: JudgeFingerprint
    source: str
    agent: dict = field(default_factory=dict)  # trajectory, outcome, app_version: kept, not shown
    mark: Mark = NO_MARK  # what the reader learned about this verdict (records.Mark)
    pass_mark: float | None = None  # the pass mark `score` was held against, when known
    pass_op: str | None = None  # how: ">=", ">", "<=" or "<"; None when only the data can tell
    case: str | None = None  # the file's own test-case id, when it has one (_names_cases)
    turns: list | None = None  # a DeepEval conversation's turns, its scenario the question


@dataclass
class Pool:
    answers: list[Answer] = field(default_factory=list)
    unmapped: list = field(default_factory=list)
    n_unmapped: dict = field(default_factory=dict)  # how many verdicts had each unmapped value
    n_merged: int = 0
    n_repeats: int = 0  # repeats of an answer in one file with the same grade, counted once
    n_results: int = 0  # grades read for the chosen judge, repeats counted each
    repeat_sizes: set = field(default_factory=set)  # how many times each answer was graded
    n_human: int = 0
    # the human labels in the results that --labels uses: (answer id, value, name), named like
    # the judge or for the whole answer (records.WHOLE_ANSWER), and the words that read them
    # (the judge's own label map). Never Inspect AI's edited scores: it
    # keeps a person's label only when they change a score, so they are almost all disagreements
    humans: list = field(default_factory=list)
    # target id -> the ids of the answers it names (a label with only a target id finds its
    # answer here, in whichever records file the grade is); `left` ones too
    by_target: dict = field(default_factory=dict)
    # human labels for another criterion than the judge's: {name: how many}
    elsewhere: dict = field(default_factory=dict)
    sole: bool = False  # the grades hold one criterion name: a label with no name is its
    grade_names: list = field(default_factory=list)  # every criterion name the grades hold
    label_map: dict = field(default_factory=dict)
    # answers graded more than once with different grades, each repeat its own answer:
    # id -> (repeats, passes, fails)
    split: dict = field(default_factory=dict)
    left: dict = field(default_factory=dict)  # answer id: (judge_check kind, its record)
    left_from: dict = field(default_factory=dict)  # answer id left: (its file, Answer.case)
    unread: set = field(default_factory=set)  # answers whose grades no label map reads yet
    grader: str = LLM  # the kind of line the check is in (grader_of): LLM, or CODE
    # what each person said where two or more labelled an answer: (answer id, person, label)
    people: list = field(default_factory=list)
    # who labelled and when, by answer id (a Label Studio label): {"who", "labeled_at", ...}
    human_info: dict = field(default_factory=dict)

    @property
    def n_unclear(self) -> int:
        """Answers left out: no real decision from the judge."""
        return len(self.left)

    @property
    def n_pass(self) -> int:
        return sum(a.verdict == "pass" for a in self.answers)

    @property
    def n_fail(self) -> int:
        return sum(a.verdict == "fail" for a in self.answers)


def _known(evaluator: dict) -> dict:
    return fingerprint_known(evaluator)


def _identity(records: RecordList, metric: str, grader: str = LLM) -> frozenset:
    return frozenset(make_fingerprint(_known(r.evaluator)).identity() for r in records
                     if r.annotator_kind == grader and r.name == metric)


# The tools whose checks that are not an LLM-as-a-judge (a rule in code, an app's score, a
# Label Studio prediction: CODE lines) can be the check judgekeeper measures.
CODE_GRADED = ("label-studio", "records")


def grader_of(records, kind: str | None, metric: str | None = None) -> str:
    """The kind of line the check is in `records`: LLM, or CODE when `kind` takes code checks
    (CODE_GRADED) and the results hold no LLM-as-a-judge, or --metric names a CODE check."""
    if kind not in CODE_GRADED:
        return LLM
    llm = {r.name for r in records if r.annotator_kind == LLM}
    code = {r.name for r in records if r.annotator_kind == CODE}
    if code and (not llm or (metric is not None and metric in code and metric not in llm)):
        return CODE
    return LLM


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or math.isnan(value):
        return None
    return float(value)


def _mark_of(r: ScoreRecord, v, norm: Normaliser, threshold) -> tuple[float | None, str | None]:
    """The pass mark a verdict was made with, and how a score is held against it: --pass-if's
    rule, the pass mark judgekeeper.record() or a mapped file keeps with each verdict, or
    DeepEval's threshold (its direction left to the data)."""
    if norm.pass_if is not None and v.raw_score is not None:
        return norm.pass_if.threshold, norm.pass_if.op
    mark = _number(r.metadata.get("pass_mark"))
    if mark is not None:
        return mark, r.metadata.get("pass_op") or ">="
    return _number(threshold), None


def _names_cases(records: RecordList) -> bool:
    """Whether the file's own ids name its test cases (Answer.case), in any format: the reader
    kept them rather than making them from the text, and each id is one question in the file.
    Inspect AI's reader writes "None" for every sample with no id, which names nothing."""
    if records.ids_derived:
        return False
    questions: dict[str, set] = {}
    for r in records:
        if r.target_id:
            questions.setdefault(str(r.target_id), set()).add(derive_record_id(r.input, None))
    return all(len(q) == 1 for q in questions.values())


def build_pool(files: list[tuple[str, RecordList]], metric: str, norm: Normaliser,
               own_ids: bool = False, human_labels: bool = True, grader: str = LLM) -> Pool:
    """The pool from the judge `metric`'s verdicts in `files`, newest file first. An answer
    whose verdicts are all no real decision (the reader's mark, or nothing the normaliser can
    read) goes to `left` with its kind instead. An answer's id is made from its text, or with
    `own_ids` (a table, an own format) the file's own id when the reader kept it. Repeats of
    an answer with the same grade count once; with different grades, each repeat is its own
    answer (`split`): they are never merged into one grade silently. Human labels are
    counted; with `human_labels` they are also kept for --labels (Pool.humans). `grader`: the
    kind of line the check is in (LLM; CODE for a rule in code or a prediction, grader_of);
    people's lines (HUMAN) are never the check."""
    pool = Pool(label_map=dict(norm.label_map), grader=grader)
    chosen: dict[str, Answer] = {}
    pending: list[tuple[str, object, str]] = []  # (target id, value, name): labels with no text
    pool.grade_names = sorted({r.name for _, recs in files for r in recs
                               if r.annotator_kind == grader})
    pool.sole = pool.grade_names == [metric]
    for source, records in files:

        def own(r, records=records) -> bool:
            return bool(own_ids and not records.ids_derived and r.target_id)

        def key_of(r) -> str:
            # a line with only the file's own id and no text is its own answer, by its id
            return str(r.target_id) if own(r) or text_free(r) else derive_record_id(
                r.input, r.output, r.trajectory)

        cases = _names_cases(records)

        def named(r, cases=cases) -> bool:  # Answer.case: the id names the answer's test case
            return bool(r.target_id) and (cases or text_free(r))

        extra = records.per_metric.get(metric, {})
        threshold = None if extra.get("strict_mode") else extra.get("threshold")
        groups: dict[str, list] = {}
        for r in records:
            if r.annotator_kind == HUMAN:
                pool.n_human += 1
                if not human_labels:
                    continue
                value = _verdict_value(r, None)
                name = human_name(r.name, metric, pool.sole)
                if name is None:  # another criterion's, or another question's
                    if not _blank(value):
                        pool.elsewhere[r.name] = pool.elsewhere.get(r.name, 0) + 1
                elif not own(r) and text_free(r):  # its answer is in the grades, by target id
                    pending.append((str(r.target_id), value, name))
                else:
                    pool.humans.append((key_of(r), value, name))
                    if r.metadata.get("who") is not None:  # a Label Studio label
                        pool.human_info[key_of(r)] = {
                            k: v for k, v in (("who", r.metadata["who"]),
                                              ("labeled_at", r.created_at),
                                              ("seconds", r.metadata.get("seconds")),
                                              ("annotation", r.metadata.get("annotation")),
                                              ("earlier", r.metadata.get("earlier")))
                            if v is not None}
                continue
            if r.annotator_kind != grader or r.name != metric:
                continue
            v, kind = None, r.mark.problem
            if kind is None:
                try:
                    v = norm(_verdict_value(r, norm.pass_if))
                except UnmappedValue as e:
                    pool.unread.add(key_of(r))
                    if e.value not in pool.unmapped:
                        pool.unmapped.append(e.value)
                    key = repr(e.value)
                    pool.n_unmapped[key] = pool.n_unmapped.get(key, 0) + 1
                    continue
                if v.verdict == ERROR:
                    word = str(_verdict_value(r, norm.pass_if)).strip().lower()
                    kind = judge_check.ERROR_GRADE if word == ERROR else judge_check.EMPTY
            groups.setdefault(key_of(r), []).append((r, v, kind))
        for r in getattr(records, "ratings", ()) if human_labels else ():
            # what each person said, where two or more people labelled an answer: the numbers
            # on how much they agree (people.py), never a mark
            if human_name(r.name, metric, pool.sole) is not None:
                pool.people.append((key_of(r), r.metadata["who"], _verdict_value(r, None)))
        for key, seen in groups.items():
            for r, _, _ in seen:
                if r.target_id:
                    pool.by_target.setdefault(str(r.target_id), set()).add(key)
            judged = [(r, v) for r, v, kind in seen if kind is None]
            if key in chosen or key in pool.left:  # a newer file has this answer
                pool.n_merged += len(judged)
                continue
            if not judged:
                r = seen[0][0]
                pool.left[key] = (seen[0][2], r)
                pool.left_from[key] = (source, str(r.target_id) if named(r) else None)
                continue
            passes = sum(v.verdict == "pass" for _, v in judged)
            pool.n_results += len(judged)
            pool.repeat_sizes.add(len(judged))
            if passes in (0, len(judged)):  # the same grade every time: one answer
                pool.n_merged += len(judged) - 1
                pool.n_repeats += len(judged) - 1
                judged = judged[-1:]
            else:
                pool.split[key] = (len(judged), passes, len(judged) - passes)
            for n, (r, v) in enumerate(judged, 1):
                score = v.raw_score if v.raw_score is not None else _number(r.score)
                pass_mark, pass_op = _mark_of(r, v, norm, threshold)
                answer_id = key if n == 1 else f"{key}#{n}"
                chosen[answer_id] = Answer(
                    id=answer_id, input=r.input, output=r.output, verdict=v.verdict,
                    reason=v.rationale or r.explanation or "", score=score,
                    fingerprint=make_fingerprint(_known(r.evaluator), r.created_at),
                    source=source, agent=r.agent(), mark=r.mark, pass_mark=pass_mark,
                    pass_op=pass_op, case=str(r.target_id) if named(r) else None,
                    turns=r.metadata.get("turns") if r.mark.output_elsewhere else None)
    pool.answers = list(chosen.values())
    for target, value, name in pending:
        keys = pool.by_target.get(target, ())
        pool.humans.append((next(iter(keys)) if len(keys) == 1 else NO_TEXT_ID, value, name))
    return pool


NO_TEXT_ID = derive_record_id(None, None, None)  # the id of a label with no answer text


def human_name(name: str, metric: str, sole: bool) -> str | None:
    """The name a human label is kept under, or None when it is not for the judge `metric`:
    named like it, for the whole answer, or with no name (the default) when the grades hold
    only that one criterion (`sole`)."""
    if name in (metric, WHOLE_ANSWER):
        return name
    return metric if sole and name == DEFAULT_NAME else None


def text_free(r: ScoreRecord) -> bool:
    """A label that names its answer by `target_id` alone: no question, answer or steps, and an
    id the file gave."""
    return (r.target_id not in (None, NO_TEXT_ID) and _blank(r.input) and _blank(r.output)
            and not r.trajectory)


# Reading ---------------------------------------------------------------------------------

MADE_IDS = "The id column has blank or repeated ids, so judgekeeper made its own."


def _models_named(rows: list[dict], column: str) -> bool:
    """Every value in `column` (empty ones aside) names a model, and none is a grade."""
    values = [row.get(column) for row in rows if not _blank(row.get(column))]
    return bool(values) and all(mapper._model_like(v) and not mapper._verdict_value(v)
                                for v in values)


def model_column(rows: list[dict], columns) -> tuple[str | None, bool]:
    """The column that names the LLM-as-a-judge's model (judge_model, else model) and whether
    it names one (mapper.names_models, the rule a JSONL's judge_model field has too)."""
    column = next((c for c in ("judge_model", "model") if c in columns
                   and any(not _blank(row.get(c)) for row in rows)), None)
    return column, column is not None and mapper.names_models([row.get(column) for row in rows])


def read_results_table(path: Path, answers: bool = False) -> RecordList:
    """A plain table (input, output and a verdict column) as judge records; a human label
    column, when there is one, as human records (counted, not used). A `model` (or
    `judge_model`) column names the judge's model, an `app_version` column the app's, and a
    `score` column the score --pass-if reads in place of the verdict (with no verdict
    column, the score column is the grade). A quote that never
    closes stops it: the rows after it would be read as one cell; so does a file cut off
    inside a quote (table.cut_off)."""
    line = open_quote(path)
    if line is not None:
        raise StartError(f"line {line} of {path.name} has a quote that never closes, so the "
                         "rows after it can't be read.",
                         f"close the quote on line {line} of {path.name}, then run "
                         "`{command}`.")
    wide = wide_row_hint(path)
    if wide is not None:  # one row of two: the second one's answer would be lost
        line, hint = wide
        raise StartError(f"{path.name} {MORE_CELLS} (line {line}){hint}.",
                         f"fix line {line} of {path.name}, then run `{{command}}`.")
    if cut_off(path):  # its last row would be read as whole, with an empty grade
        cut = damaged(path, CUT_OFF_FROM, CUT_OFF)
        raise StartError(str(cut), cut.next_step)
    rows = as_marked_rows(read_table(path))  # marked-answers.csv graded again, too
    if not rows:  # a header and nothing under it
        raise StartError(f"{path.name} has no rows")
    ids = [None if _blank(row.get("id")) else sheet_id(row["id"]) for row in rows]
    own = "id" in rows[0] and None not in ids and len(set(ids)) == len(ids)
    columns = list(dict.fromkeys(k for row in rows for k in row))
    if "output_a" in columns and "output_b" in columns:
        raise StartError(PAIRWISE)
    verdicts = [c for c in find.VERDICT_COLUMNS if c in columns  # each one is a judge, but not
                and not (c == "judge" and _models_named(rows, c))]  # a "judge" column of names
    if verdicts:  # and a 0/1 column named for a judge (llm_judge), the judge-named first
        verdicts = mapper._judge_first(verdicts + [
            c for c in columns if c not in verdicts and c not in KNOWN_COLUMNS
            and mapper._judge_column((c,), [row.get(c) for row in rows])])
    verdicts = verdicts or find.grade_columns(columns)
    if not verdicts and answers and find.answers_only(path):  # no grade: the person marks each
        return _answers_only(rows)
    if not verdicts or "input" not in columns or "output" not in columns:
        raise StartError(f"{path.name} needs input, output and a verdict or score column; "
                         f"columns are: {', '.join(columns)}")
    header = path.suffix.lower() in (".csv", ".tsv")  # a CSV's first line names the columns
    for n, row in enumerate(rows, 1):  # a JSON object or list: no grade (CSV values are text)
        if any(isinstance(row.get(v), dict | list) for v in verdicts):
            raise StartError(f"line {n + header} of {path.name} has a verdict judgekeeper "
                             "can't read: an object or a list, not a grade.",
                             f"write a grade (pass or fail) in the verdict of line {n + header} "
                             f"of {path.name}, then run `{{command}}`.")
    human = next((c for c in HUMAN_COLUMNS if c in columns), None)
    records = RecordList(ids_derived=not own)
    model_at, named = model_column(rows, columns)
    if model_at and not named:  # "string_match": a rule's name, not a model's
        records.model_refused, model_at = model_at, None
    if "id" in columns and not own:
        records.per_metric = {v: {"warnings": [MADE_IDS]} for v in verdicts}
    # the columns that are not what a grade follows: the rest is (records.graded_rest)
    graded = {"id", "input", "output", "score", "reason", "app_version", model_at, human,
              *verdicts}  # the id names the question: not what it was answered
    for n, row in enumerate(rows, 1):
        textio.reading(n)
        content = {"target_id": ids[n - 1] if own else derive_record_id(row.get("input"),
                                                                        row.get("output")),
                   "input": row.get("input"), "output": row.get("output")}
        mark = Mark(graded_fields=graded_rest(row, graded))
        model = row.get(model_at) if model_at else None
        score = _number(mapper.number(row.get("score"))) if "score" in columns else None
        for verdict in verdicts:
            records.append(ScoreRecord(
                name=verdict, annotator_kind=LLM, score=score,
                label=None if _blank(row.get(verdict)) else row[verdict],
                explanation=None if _blank(row.get("reason")) else str(row["reason"]),
                evaluator={} if _blank(model) else {"model": str(model)},
                app_version=None if _blank(row.get("app_version")) else str(row["app_version"]),
                mark=mark, **content))
        if human and not _blank(row.get(human)):
            records.append(ScoreRecord(name=WHOLE_ANSWER, annotator_kind=HUMAN,
                                       label=row[human], **content))
    return records


def _answers_only(rows: list[dict]) -> RecordList:
    """A table's answers with no grade (find.is_answers_table): no judge records, and its
    answers as `answers` ({"id", "input", "output"}, with app_version when it has one), each
    once. An answer's id comes from its question and its text, never from an id column: a new
    answer under an old id is a new answer to mark, and an exact repeat counts once."""
    records = RecordList(ids_derived=True)
    answers: dict[str, dict] = {}
    for n, row in enumerate(rows, 1):
        textio.reading(n)
        key = derive_record_id(row.get("input"), row.get("output"))
        answer = {"id": str(key), "input": row.get("input"), "output": row.get("output")}
        if not _blank(row.get("app_version")):
            answer["app_version"] = str(row["app_version"])
        answers.setdefault(answer["id"], answer)
    records.answers = list(answers.values())
    records.repeats = len(rows) - len(answers)
    return records


@dataclass
class Loaded:
    """One results file (or one MLflow run), read."""

    label: str
    records: RecordList


# What a reader can meet in a damaged file that is not its own RecordsError
UNREADABLE = (RecursionError, OverflowError, UnicodeDecodeError, sqlite3.DatabaseError)


def unreadable(path: Path, tool: str) -> RecordsError:
    """A reader stopped on a damaged file: said in plain words, never the error's text. A
    table is saved again from whatever wrote it (CUT_OFF_FROM)."""
    source = CUT_OFF_FROM if tool == "table" else find.NAMES.get(tool, tool)
    return damaged(path, source, "is damaged: judgekeeper can't read it")


def usage_error(e: Exception, text: str | None = None) -> StartError:
    """A reader's error as a usage error, with its Next: line and the flag it leaves out
    when it has them."""
    return StartError(str(e) if text is None else text, getattr(e, "next_step", None),
                      getattr(e, "drop", None))


def _read(result: find.Result, answers: bool = False, metric: str | None = None) -> Loaded:
    """`result` read; `answers`: a table with no grade is read as answers to mark
    (read_results_table), not refused. `metric`: the question of a Label Studio export (or
    the version of its predictions) to check."""
    try:
        if result.tool == "table":
            records = read_results_table(result.path, answers)
        elif result.tool == "inspect":  # a sample that errored before it was scored, too
            records = read_inspect(result.path, with_errors=True)
        elif result.tool == "label-studio":
            records = _read_label_studio(result, metric)
        else:
            records = FILE_READERS[result.tool](result.path)
    except UNREADABLE:
        raise unreadable(result.path, result.tool) from None
    stripped = [w for w in records.warnings if is_stripped_warning(w)]
    if stripped:
        raise StartError(stripped[0])
    return Loaded(result.rel, records)


def _read_label_studio(result: find.Result, metric: str | None) -> RecordList:
    """A Label Studio export read; a file with several questions, or none to read as the
    answer, stops with what to run (a StartError, exit 2)."""
    from judgekeeper.readers.label_studio import NeedsMetric, NoAnswerKey

    try:
        return read_label_studio(result.path, metric)
    except NeedsMetric as e:
        names = [shown_name(n) for n in e.names]
        if e.asked is None:
            text = (f"{result.rel} has more than one question with choices: "
                    f"{some([repr(n) for n in names], last=',')}.")
        else:
            text = (f"{result.rel} has no question or version named {scrub(e.asked)!r}; the "
                    f"questions are: {some([repr(n) for n in names], last=',')}")
        raise StartError(text, f"run `{{command}} {_braces(flag_word('--metric', e.names[0]))}`.",
                         "--metric") from None
    except NoAnswerKey as e:
        if "steps" in e.keys:  # agent runs, for `steps`
            raise StartError(STEPS_EXPORT.format(file=result.rel), STEPS_EXPORT_NEXT.format(
                command=textio.program(f"steps {path_word(str(result.path))}"))) from None
        raise StartError(
            str(e).replace(str(result.path), result.rel),
            "name the answer `output`, `answer` or `response` in each task's data, then run "
            "`{command}`.") from None


def _readable(talk: Talk, results: list[find.Result], root: Path, answers: bool = False):
    """Each of `results` read (_read), newest first; one that can't be read is said and
    left out."""
    for r in results:
        try:
            yield _read(r, answers)
        except RecordsError as e:
            _note(talk, f"{_unread(e, r, root)} It is left out.")


def _unread(error: RecordsError, result: find.Result, root: Path) -> str:
    """Why `result` can't be read, in one line, by its path in the project, wherever it is
    met: a DeepEval file that only links to Confident AI; a promptfoo test with two judges of
    one name, with the config file it is in."""
    from judgekeeper.readers.deepeval import LINK_ONLY, LinkOnly
    from judgekeeper.readers.promptfoo import TwoJudges, two_judges

    if isinstance(error, LinkOnly):
        return LINK_ONLY.format(file=result.rel)
    if isinstance(error, TwoJudges):
        config = _config_named(root, result)
        default = error.default or _default_test_has(root / config, error.name)
        return two_judges(result.rel, error.test, error.name, f" in {config}", default)
    return str(error).replace(str(result.path), result.rel)  # never the full path


RECORDS_CAPPED = "Read the newest {n:,} records in {folder}; the older ones are left out."


def _only_labels(records: RecordList) -> bool:
    """A records file whose every line is a person's label (HUMAN): its grades are in another
    file, found by `target_id`."""
    return bool(records) and all(r.annotator_kind == HUMAN for r in records)


def _read_records(talk: Talk, results: list[find.Result]) -> list[Loaded]:
    """The records files judgekeeper.record() wrote, newest first, table.MAX_ROWS records in
    all (RECORDS_CAPPED said when that leaves some out). A file that cannot be read is left
    out, with how to see why; a last line cut short is left out too."""
    loaded, room, cut = [], table.MAX_ROWS, False
    for r in results:
        if room == 0:
            cut = True
            break
        try:
            try:
                records = read_records(r.path, cut_end_ok=True, bad_lines_ok=True)
            except UNREADABLE:
                raise unreadable(r.path, "records") from None
        except RecordsError as e:
            text = str(e).removeprefix(f"{r.path.name} is damaged: ").rstrip(".")
            if " damaged field (" in text and text.endswith(")"):  # why, inside these ( )
                text = text.replace(" damaged field (", " damaged field; ", 1)[:-1]
            where = text.split("; ", 1)[0]
            text = text[text.find("line "):] if "line " in where else text
            talk.say(f"  {_here(r)} could not be read ({text}), so it was left out.")
            continue
        if len(records) > room:
            del records[room:]
            cut = True
        room -= len(records)
        if CUT_END in records.notes:
            talk.say(f"  Note: the last line of {_here(r)} was cut short (the program stopped while "
                     "writing it) and was left out.")
        for warning in records.warnings:
            talk.say(f"  {warning}")
        loaded.append(Loaded(r.rel, records))
    if cut:
        here = Path(_here(results[0])).parent.as_posix()
        folder = _here(results[0]) if here == "." else f"{here}/"
        talk.say(f"  {RECORDS_CAPPED.format(n=table.MAX_ROWS, folder=folder)}")
    return loaded


def _here(result: find.Result) -> str:
    """A records file as a line names it: from where the command runs (shown_from_here)."""
    return textio.shown_from_here(result.path)


def given_model(fp: dict, root) -> str | None:
    """The model given with --judge-model when marking started (kept in the fingerprint), to
    use again on later reads; None once judgekeeper.toml reads the model from the file."""
    if fp.get("model_source") != GIVEN_BY_YOU:
        return None
    try:
        saved = _saved(Path(root))
    except StartError:
        saved = None
    if saved is not None and (saved.map or {}).get("model_key"):
        return None
    return fp.get("model")


def _saved(path: Path):
    """The [start] table of the project's judgekeeper.toml, when `path` is a folder."""
    if not path.is_dir():
        return None
    try:
        return settings.load(path.resolve())
    except settings.SettingsError as e:
        raise StartError(str(e)) from None


def _mapped_source(talk: Talk, root: Path, saved) -> tuple[Path, str, list, dict]:
    """The results file judgekeeper.toml maps: no search. Only a file inside the project, as
    for every other results file (find._inside): a judgekeeper.toml comes with the project."""
    path = root / saved.file
    inside = find._inside(root.resolve(), saved.file)
    if Path(saved.file).is_absolute() or ".." in Path(saved.file).parts or inside is None:
        raise StartError(f"{settings.FILE} names a file outside this project "
                         f"({one_line(saved.file)}); judgekeeper reads results only "
                         "inside the project.")
    if not path.is_file():
        raise StartError(f"{settings.FILE} says your LLM-as-a-judge's results are in {saved.file}, "
                         f"which is not there. Run {textio.program()} again to set it up.")
    talk.looking(root)
    return root, "mapped", [find.Result("mapped", path, saved.file, path.stat().st_size)], {}


def _read_mapped(result: find.Result, saved, judge_model: str | None = None) -> list[Loaded]:
    from judgekeeper.readers.mapped import read_mapped

    m = {**saved.map, "judge": saved.judge, "pass_mark": saved.pass_mark,
         "pass_op": saved.pass_op, "model": saved.model}
    if judge_model is not None:  # --judge-model wins over a model the file or the toml names
        m = {**m, "model_key": None, "model": None}
    try:
        read = read_mapped(result.path, m, label=result.rel)
    except UNREADABLE:
        raise unreadable(result.path, "your own tool") from None
    return [Loaded(label, records) for label, records in read]


def _where(result: find.Result) -> str:
    """The file, and when it was saved: find.Result.date, but for DeepEval and MLflow only the
    run's own time (a file's time can be when the project was copied), no date without one."""
    date = result.run_date() if result.tool in ("deepeval", "mlflow") else result.date()
    return result.rel if date is None else f"{result.rel}, saved {date:%Y-%m-%d %H:%M}"


def _folder_of(result: find.Result) -> str:
    parent = Path(result.rel).parent.as_posix()
    return result.rel if parent == "." else f"{parent}/"


EVAL_SKIPPED = ("Your newest Inspect AI log, {eval}, is a .eval log, which judgekeeper reads only "
                "with its Inspect extra, so it read {json}, an older one. To read the newest, "
                "{get}.")


def _get_extra(talk: Talk, extra: str) -> str:
    """How to get `extra` and read again with the same flags, as the end of a sentence: the
    uvx command that has it, else the install line and the command."""
    if textio.started_by_uvx():
        return "run `" + " ".join((textio.uvx_with(extra), *filter(None, [talk.subcommand]),
                                   *talk.flags)) + "`"
    return f"install the extra ({textio.install_extra(extra)}), then run `{talk.command()}` again"


def _needs_extra(talk: Talk, tool: str, where: str) -> Stop:
    """Reading `tool` needs an extra: started by uvx, the uvx command that has it (pip would
    not reach uvx's environment); else pip install, then the same command again."""
    extra = find.EXTRAS[tool]
    _note(talk, f"{find.NAMES[tool]} found ({where}). Reading {find.NAMES[tool]} results needs "
                f"judgekeeper's {extra} extra.")  # the command is in the Next: line, once
    if textio.started_by_uvx():
        command = " ".join((textio.uvx_with(extra), *filter(None, [talk.subcommand]),
                            *talk.flags))
        return talk.stop(EXIT_USAGE, f"run `{command}`.")
    install = textio.install_extra(extra)
    return talk.stop(EXIT_USAGE, f"add judgekeeper's {extra} extra ({install} in your "
                                 f"project's environment), then run `{talk.command()}` "
                                 "again.")


def _has(module: str) -> bool:
    try:
        __import__(module)
    except ImportError:
        return False
    return True


def _store_name(store: find.Result) -> str:
    return f"{store.rel}/" if store.path.is_dir() else store.rel


def _mlflow_runs(talk: Talk, store: find.Result, experiment: str | None,
                 metric: str | None = None) -> tuple[str, list[Loaded]]:
    """(experiment name, its runs newest first). An mlflow.db store is read through a
    temporary copy (mlflow_store.store_uri), never opened itself. `metric` (--metric) may name
    a judge whose assessments are only on spans. MLflow's own log lines are kept out."""
    from judgekeeper.readers import mlflow_store

    with mlflow_store.quiet():
        if not _has("mlflow"):
            raise _needs_extra(talk, "mlflow", _store_name(store))
        uri = mlflow_store.store_uri(store.path, say=talk.say)
        try:
            with _no_trash_left(store.path), \
                    mlflow_store.folder_store_allowed(uri, say=talk.say), \
                    mlflow_store.store_damage(uri):
                return _mlflow_experiment(talk, store, experiment, metric, uri)
        except mlflow_store.FolderUnusable as e:
            if any(w.split("=")[0] == "--tracking-uri" for w in talk.flags):
                raise  # the folder --tracking-uri named: name another one
            raise StartError(str(e), f"make {_store_name(store)} writable (MLflow adds an empty "
                             ".trash folder to it, which judgekeeper removes again), then run "
                             "`{command}`.") from None


_made_trash: list[Path] | None = None  # in trash_removed_at_end: the .trash folders MLflow made


@contextmanager
def trash_removed_at_end() -> Iterator[None]:
    """Around a command (and each find_judge): the `.trash` MLflow makes in a folder store it
    opens without one is removed when the outermost one ends, also after an error, so nothing
    is written outside .judgekeeper/. Not sooner: MLflow keeps the store it opened for the
    whole process, and fails once its .trash is gone."""
    global _made_trash
    if _made_trash is not None:
        yield
        return
    _made_trash = []
    try:
        yield
    finally:
        made, _made_trash = _made_trash, None
        for trash in made:
            try:
                trash.rmdir()
            except OSError:
                pass


@contextmanager
def _no_trash_left(path: Path) -> Iterator[None]:
    """MLflow may open the folder store `path` here: its .trash, if it has none yet, is
    removed when trash_removed_at_end ends."""
    with trash_removed_at_end():
        trash = path / ".trash"
        if path.is_dir() and not trash.exists() and trash not in _made_trash:
            _made_trash.append(trash)
        yield


OLD_EVALUATE = ("Your MLflow runs hold LLM-as-a-judge scores from mlflow.evaluate() ({names}). "
                "judgekeeper reads LLM-as-a-judge results from mlflow.genai.evaluate() and scorers "
                "(MLflow 3). Reading these older results isn't supported. To check this "
                "LLM-as-a-judge, run it with mlflow.genai.evaluate() and scorers, or save its "
                "verdicts as a CSV with input, output and verdict columns.")
OLD_EVALUATE_NEXT = ("run your LLM-as-a-judge with mlflow.genai.evaluate() and scorers, then run "
                     "`{command}` again; or save its verdicts as a CSV and run `{csv_command}`, "
                     "with PATH the path of your CSV.")
# The run metrics mlflow.evaluate() logs for a judged metric: faithfulness/v1/mean, ...
_OLD_METRIC = re.compile(r"(.+/v\d+)/(mean|variance|p90)")


def _old_evaluate(uri: str) -> list[str]:
    """The judged metrics mlflow.evaluate() (MLflow 2) logged in the store's runs, by name
    (faithfulness/v1); [] when there are none."""
    from mlflow import MlflowClient

    from judgekeeper.readers.mlflow_store import all_experiments

    client = MlflowClient(tracking_uri=uri)
    names = set()
    for exp in all_experiments(client):
        for run in client.search_runs([exp.experiment_id], max_results=100):
            names.update(m[1] for m in map(_OLD_METRIC.fullmatch, run.data.metrics) if m)
    return sorted(names)


def _no_experiment(experiment: str,stores: list[tuple[find.Result, list[str]]]) -> StartError:
    """--experiment names none of the experiments: say each store searched and its own."""
    where = [f"{_store_name(s)} (its experiments: {some(names, last=',') if names else 'none'})"
             for s, names in stores]
    return StartError(f"no MLflow experiment named {experiment!r} in {_or(where)}")


def _mlflow_experiment(talk: Talk, store: find.Result, experiment: str | None,
                       metric: str | None, uri: str) -> tuple[str, list[Loaded]]:
    from judgekeeper.readers.mlflow_store import (
        ArtifactServer,
        JudgeCallsFailed,
        StoreTooBig,
        TraceBytes,
        TracesMissing,
        all_experiments,
        experiments_with_traces,
        folder_problem,
        store_damage,
    )

    if experiment is not None:
        try:
            found = [(experiment, read_mlflow(experiment, tracking_uri=uri, metric=metric))]
        except (TracesMissing, JudgeCallsFailed, ArtifactServer, StoreTooBig) as e:
            raise usage_error(e) from None
        except RecordsError as e:
            if not str(e).startswith("no MLflow experiment named"):
                raise
            try:
                names = experiments_with_traces(uri)
            except StoreTooBig as too_many:
                raise usage_error(too_many) from None
            # A name that looks like a secret is saved hidden (start.json): the one experiment
            # whose name hides to it is read by its real name, which is never shown or saved
            real = [n for n in names if REDACTED in experiment and scrub(n) == experiment]
            if len(real) != 1:
                raise _no_experiment(experiment, [(store, names)]) from None
            try:
                found = [(experiment, read_mlflow(real[0], tracking_uri=uri, metric=metric))]
            except (TracesMissing, JudgeCallsFailed, ArtifactServer, StoreTooBig) as e:
                raise usage_error(e) from None
    else:
        from mlflow import MlflowClient

        found, missing, code_only = [], [], False
        budget = TraceBytes(uri)  # one for every experiment read here
        try:
            with store_damage(uri):
                experiments = all_experiments(MlflowClient(tracking_uri=uri))
            budget.ahead(experiments)  # a folder store's trace files, added up first
        except OSError as e:  # MLflow can't write its .trash there: that folder's problem
            raise folder_problem(e, uri) or e from None
        except StoreTooBig as e:
            raise usage_error(e) from None
        for exp in experiments:
            try:
                runs = read_mlflow(exp.name, tracking_uri=uri, metric=metric, budget=budget)
            except (TracesMissing, JudgeCallsFailed, ArtifactServer) as e:
                missing.append(e)
                continue
            except StoreTooBig as e:
                raise usage_error(e) from None
            except Damaged:
                raise
            except RecordsError:  # an experiment with no traces
                continue
            if any(r.annotator_kind == LLM for _, recs in runs for r in recs):
                found.append((exp.name, runs))
            elif any(r.annotator_kind == CODE for _, recs in runs for r in recs):
                code_only = True
        if not found and missing:
            raise usage_error(missing[0])
        old = [] if found else _old_evaluate(uri)
        if old:
            _note(talk, OLD_EVALUATE.format(names=", ".join(old)))
            raise talk.stop(EXIT_USAGE, OLD_EVALUATE_NEXT.format(
                command=talk.command(), csv_command=talk.command_at("PATH")))
        if not found:  # the same words as DeepEval's, and a real next step
            raise _no_judge(talk, "mlflow", [_store_name(store)], rules=code_only)
        if len(found) > 1:
            names = [name for name, _ in found]
            found = [found[talk.choose(
                "Several MLflow experiments have LLM-as-a-judge results:",
                [shown_name(n) for n in names],
                "Several MLflow experiments have LLM-as-a-judge results; choose one with "
                f"{_or([flag_word('--experiment', n) for n in names])}",
                flag="--experiment", values=names, what="which MLflow experiment to read")]]
            _next_time(talk, "--experiment", found[0][0])
    name, runs = found[0]
    for label, recs in runs:
        for note in recs.notes if label == "human assessments" else ():
            if not note.startswith(("Runs are MLflow runs", "MLflow does not save")):
                _note(talk, note)
    judged = [Loaded(label, recs) for label, recs in runs if label != "human assessments"]
    humans = [r for label, recs in runs if label == "human assessments" for r in recs
              if r.annotator_kind == HUMAN]
    judged.reverse()  # newest run first
    if judged:
        judged[0].records.extend(humans)  # counted in the pool's note, never used
    return name, judged


# Finding ---------------------------------------------------------------------------------

@dataclass
class Found:
    root: Path
    tool: str
    results: list[find.Result]  # the readable results of the chosen tool, newest first
    used: list[str]  # labels of the files (or MLflow runs) in the pool, newest first
    metric: str
    pool: Pool
    fingerprint: dict
    judge: str  # the judge, as the `LLM-as-a-judge:` line names it
    signs: dict
    rule: str | None = None  # the judge's whole rule, as its results file holds it
    description: str | None = None  # promptfoo's `config.description` of the newest results
    metrics: list[str] = field(default_factory=list)  # every judge in the newest results
    app_version: str | None = None  # the app's version in the pool, when the results say it
    store: str | None = None  # MLflow: the store read (mlflow.db, mlruns), inside `root`
    check: judge_check.Result | None = None  # did the judge actually judge?
    # The judge's pass mark, when every answer has a number score held against the same one
    # (pass_mark_of); None for a judge that gives no score or no pass mark
    pass_mark: dict | None = None
    # whether every verdict of the judge has the same rule (no rule per test)
    one_rule: bool = True
    task_file: str | None = None  # Inspect: the task file its newest log names
    rule_field: str | None = None  # Inspect: "instructions" or "template", the rule's field
    models: list[str] = field(default_factory=list)  # the judge's model(s), as the results say
    model_source: str | None = None  # None (the results), GIVEN_BY_YOU or judgekeeper.toml
    model_refused: str | None = None  # a model column that names no model (not read)
    experiment: str | None = None  # MLflow: the experiment read
    stopped: list[str] = field(default_factory=list)  # Inspect runs that stopped early; rows left out
    label_map: str | dict | None = None  # --label-map as given, kept in start.json
    # a results file (or MLflow store) given by path: where it is from `root`, kept in
    # start.json, so later runs without a path read it again (rebased)
    given: str | None = None
    warnings: list[str] = field(default_factory=list)  # the reader's, about this judge
    n_rules: int = 1  # how many rules the judge's verdicts have (one per test, say)
    reference: bool = False  # it compares each answer with its test's reference answer
    graded: bool = True  # False: answers with no grade (no_grades.py), the person marks each
    grader: str = LLM  # the kind of line the check is in (grader_of): LLM, or CODE
    grader_version: str | None = None  # a prediction's model version (a Label Studio export)


def rebased(found: Found, root: Path, folder: Path | None = None) -> Found:
    """`found` read from a results file (or MLflow store, or a `folder` in the project) given
    by path, with `root` as its project folder: .judgekeeper/ stays in the project, never next
    to the file. Each file is named from `root`, and `given` says where the file (or folder)
    is."""
    root = Path(root).resolve()

    def rel(path: Path) -> str:
        path = path.resolve()
        if path.is_relative_to(root):
            return path.relative_to(root).as_posix()
        return textio.kept_path(path, root)  # as start.json keeps it: never a user name

    results = [replace(r, rel=rel(r.path)) for r in found.results]
    given = rel(folder or found.results[0].path) if found.tool != "mapped" else None
    return replace(found, root=root, results=results, given=given)


def results_path(root: Path, data: dict) -> Path:
    """Where the results of the marks in `root` are read: the file (or MLflow store) given by
    path when marking started, while it is there; else the project folder."""
    given = data.get("given") if isinstance(data, dict) else None
    if isinstance(given, str) and given:
        path = Path(textio.kept_at(given, root))
        if path.exists():
            return path
    return Path(root)


PASS_OPS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt,
            "==": operator.eq}


def passes(score: float, op: str, mark: float) -> str:
    """The verdict a score gets against a pass mark."""
    return "pass" if PASS_OPS[op](score, mark) else "fail"


# --pass-if names a field, and the scores are plain numbers: the name is not used
PASS_IF_UNNAMED = ("--pass-if {rule}: your scores are plain numbers, so the name {name} is not "
                   "used; it reads as {plain}.")


def pass_mark_of(pool: Pool, tool: str, pass_if=None, key: str | None = None) -> dict | None:
    """{"mark", "op", "source", "follows"} when every answer has a number score and the same
    pass mark; `follows` says whether every verdict is the score held against it. The
    direction of a DeepEval threshold comes from the verdicts (some of its metrics pass a
    lower score); when they do not tell it, None. `source` is "pass_if" (with its "rule"),
    else the tool's name, such as "deepeval", "promptfoo", "records" or "mapped" (with the
    "key" a mapped file states it in)."""
    answers = pool.answers
    if not answers or any(a.score is None or a.pass_mark is None for a in answers):
        return None
    marks, ops = {a.pass_mark for a in answers}, {a.pass_op for a in answers}
    if len(marks) != 1 or len(ops) != 1:
        return None
    mark, op = marks.pop(), ops.pop()
    if op is None:
        fits = [o for o in (">=", "<=")
                if all(passes(a.score, o, mark) == a.verdict for a in answers)]
        if len(fits) > 1:
            return None
        op = fits[0] if fits else None
    elif op not in PASS_OPS:
        return None
    source = ("pass_if" if pass_if is not None else
              "deepeval" if tool == "deepeval" else tool)
    out = {"mark": mark, "op": op, "source": source,
           "follows": op is not None and all(passes(a.score, op, mark) == a.verdict
                                             for a in answers)}
    if pass_if is not None:
        out["rule"] = pass_if.text
    if key and source == "mapped":
        out["key"] = key
    return out


def _or(items: list[str]) -> str:
    """"a, b or c", each on one line (a name read from a file can't start a line)."""
    items = [one_line(x) for x in items]
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} or {items[-1]}"


LIST_LIMIT = 20  # names said at most in one list (metrics, an Inspect score's keys)


def more(n: int) -> str:
    """What stands for the names a list leaves out: "and 4,980 more"."""
    return f"and {n:,} more"


def names_flag(flag: str | None) -> bool:
    """A flag that takes a name (--metric, --experiment, --tool): its choice lists at most
    LIST_LIMIT names. A path, or a choice with no flag, shows every option."""
    return flag is not None and flag != "PATH"


def by_use(names: list[str], counts) -> list[str]:
    """`names` as they are; more than LIST_LIMIT, the most used first (`counts[name]`), so
    the main ones are among those listed."""
    return names if len(names) <= LIST_LIMIT else sorted(names, key=lambda n: -counts[n])


def some(items: list[str], last: str = "or", limit: int = LIST_LIMIT) -> str:
    """At most `limit` of `items`, then how many more: a results file can name thousands
    of judges, and a list must not push the Next: line off the screen."""
    if len(items) <= limit:
        return _or(items) if last == "or" else ", ".join(items)
    return f"{', '.join(items[:limit])} {more(len(items) - limit)}"


def _and(items: list[str]) -> str:
    """"a, b and c", each on one line."""
    items = [one_line(x) for x in items]
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


# Why a tool seen in the project has no results judgekeeper can read. "Run your eval" only
# where the tool's normal run writes the files judgekeeper reads.
NO_RESULTS = {
    "deepeval": ("but DeepEval saves results only when your tests run through deepeval test "
                 "run or evaluate(); calling a metric's measure() directly saves nothing."),
    "inspect": ("but it has no saved logs in this folder yet. Run your eval (inspect eval saves "
                "its logs in logs/), then run {program} again."),
    "mlflow": "but it has no saved LLM-as-a-judge assessments in this folder yet.",
}


def _nothing_found(talk: Talk, root: Path, signs: dict) -> None:
    from judgekeeper import own_format

    folder = textio.folder_words(shown_path(root))
    talk.say(f"No saved eval results found in {folder}. judgekeeper looked in "
             f"{find.looked(None if folder == 'this folder' else folder)}.")
    for tool, where in signs.items():
        talk.say(f"{find.NAMES[tool]} is used here ({where[0]}), "
                 + NO_RESULTS.get(tool, "but it has no saved results in this folder yet.")
                 .format(program=textio.program()))
    own = own_format.search(root)
    how = (f"turn it into a table with input, output and verdict columns (see "
           f"{own_format.OWN_FORMAT_URL}), or ask your coding agent with the prompt below.")
    if own is not None:
        setup = textio.program() + ("" if talk.path == "." else f" {path_word(talk.path)}")
        talk.say(f"{own.rel} looks like saved LLM-as-a-judge results in your own format.")
        talk.say(f"To use it as it is, run {setup}: it asks how to read it and saves that in "
                 "judgekeeper.toml.")
        talk.say(f"Or {how}")
    elif "deepeval" in signs:
        talk.say("If your LLM-as-a-judge saves its results in a format of its own: "
                 + how.replace("turn it into", "turn them into"))
    if own is not None or "deepeval" in signs:
        talk.say()
        talk.say("Paste this into your coding agent (Claude Code, Cursor or Codex):")
        talk.say()
        for line in own_format.agent_prompt().splitlines():
            talk.say(line)
        talk.say()
        talk.say("Or save your LLM-as-a-judge's decisions from now on with one "
                 f"judgekeeper.record() line where it runs: {own_format.RECORD_URL} shows the "
                 "line.")
    talk.say("judgekeeper reads the results that promptfoo, DeepEval, Inspect AI and "
             "MLflow save, or a CSV, TSV or JSONL file with input, output and verdict "
             "columns.")
    talk.say(POINT_ME.format(program=talk.program))


SAVE = "promptfoo eval -o promptfoo-results.json"
EXPORT = "promptfoo export eval <id> -o promptfoo-results.json"
LIST = "promptfoo list evals"


def _promptfoo_save(talk: Talk) -> None:
    """How to save promptfoo's results to a file: judgekeeper runs nothing itself."""
    for line in (
        "  Save your results to a file. Run your eval with -o:",
        "",
        f"    {SAVE}",
        "",
        "  or, for a run you already made, list your evals and export one by its id:",
        "",
        f"    {LIST}",
        f"    {EXPORT}",
        "",
        f"  Then run {talk.program} again.",
    ):
        talk.say(line)


def _export(talk: Talk, root: Path, config: str):
    """promptfoo found by its config, with its results only in promptfoo's own database: how
    to save them to a file, then stop. Nothing is run."""
    _misshapen(root)
    screens = getattr(talk, "screens", False)  # `judgekeeper`'s own words (front.FrontTalk)
    if screens:
        talk.para(f"Found promptfoo in this folder ({config}), but no saved results file yet. "
                  "promptfoo keeps its results in its own database.")
    else:
        talk.say(f"{tick()} Your eval tool: promptfoo ({config})")
        talk.say("  No promptfoo results file in this folder. promptfoo keeps them in its own "
                 "database.")
    if screens:
        talk.say()
        talk.para(f"Save them with `{SAVE}`, or list your evals with `{LIST}` and run "
                  f"`{EXPORT}`.")
        raise talk.stop(EXIT_OK, f"save your promptfoo results to a file as said above, then "
                                 f"run `{talk.command()}` again.")
    _promptfoo_save(talk)
    raise talk.stop(EXIT_OK, f"save your promptfoo results to a file as said above, then run "
                             f"`{talk.command()}` again.")


def _misshapen(root: Path) -> None:
    """A results file promptfoo would write beside its config that isn't one: named, never
    taken for no file at all."""
    from judgekeeper.readers.promptfoo import not_results, not_results_error

    for name in ("results.json", "promptfoo-results.json"):
        path = root / name
        if not path.is_file():
            continue
        why = not_results(load_json(path, "promptfoo"))  # Damaged when it isn't JSON
        if why:
            raise not_results_error(path, why)


def _read_above(root: Path, found: find.Search, tool: str | None,
                stay: bool = False) -> tuple[str, Path] | None:
    """("records" or "results", the project folder above `root`) when a run in `root` reads
    there: no results here, and record()'s records saved there (from any subfolder), or
    results in the project folder above (find.results_above) unless the run `stay`s. Results
    in a project below never count here: they only name it (results_above_past)."""
    available = [t for t in find.TOOLS
                 if any(find.owner(r.path, root) is None for r in found.readable(t))]
    if "records" not in available and (tool == "records" or tool is None and not available):
        above = find.records_above(root)
        if above is not None and kept_tool(above) in (None, "records"):  # else its session's
            return "records", above
    if stay:
        return None
    if not available and tool is None and not found.too_big() and not found.unreadable \
            and not any(how in find.LINKS for _, how in found.skipped):  # a linked results
        # file here is said, never read above by another path
        above = results_above_past(root)
        if above is not None:
            return "results", above
    return None


def kept_tool(folder: Path) -> str | None:
    """The eval tool of the session in `folder` (start.json's), when its results are still
    there and no judgekeeper.toml says how to read them: a run there reads with it."""
    try:
        tool = json.loads((folder / textio.WORKSPACE / "start.json").read_text(
            encoding="utf-8")).get("tool")
    except (OSError, ValueError, AttributeError):
        return None
    if tool not in find.TOOLS or _saved(folder) is not None:
        return None
    return tool if find.search(folder).readable(tool) else None


def results_above_past(root: Path) -> Path | None:
    """find.results_above, from a folder that may hold a project of its own below: then only
    a folder above with a session or a results file right in it is read. One whose results
    are all in folders of their own would only list them, so the run says what
    `judgekeeper .` says (the project below)."""
    above = find.results_above(root)
    if above is None or not find.projects_below(root):
        return above
    if (above / textio.WORKSPACE / "start.json").is_file():  # its session
        return above
    found = find.search(above)
    files = [r.path for rs in found.results.values() for r in rs] + \
        [path for path, _ in found.answers_only]
    return above if any(Path(f).resolve().parent == above.resolve() for f in files) else None


def reads_in(folder: Path, stay: bool = False) -> Path:
    """The folder a run in `folder` (no tool named) reads its results in, and so keeps its
    marks in: `folder`, or the project folder above it (_read_above; never for a run that
    `stay`s). --stop closes the page a run from `folder` opened."""
    root = Path(folder).resolve()
    seen = {root}
    while (above := _read_above(root, find.search(root), None, stay)) is not None:
        stay = False
        root = above[1].resolve()
        if root in seen:
            break
        seen.add(root)
    return root


STEPS_EXPORT = ("{file} is a Label Studio export of agent runs (its tasks hold steps), not of "
                "answers.")
STEPS_EXPORT_NEXT = ("to see how often your agent-as-a-judge agrees with the marks in it, run "
                     "`{command}`.")
ITS_COLUMNS = ". Its columns are {names}"  # a table judgekeeper can't read: what it holds
MOST_COLUMNS = 8  # columns named; more are counted


def _its_columns(path: Path) -> str:
    """ITS_COLUMNS for a CSV, TSV or JSONL file whose first line names columns, else "": the
    names as written (keys hidden, on one line), the first MOST_COLUMNS of them."""
    if path.suffix.lower() not in find.TABLE_SUFFIXES:
        return ""
    try:
        names = [scrub(one_line(n)) for n in find.table_columns(path) if str(n).strip()]
    except (OSError, ValueError):
        return ""
    if not names:
        return ""
    shown = names[:MOST_COLUMNS]
    if len(names) > MOST_COLUMNS:
        shown.append(f"{len(names) - MOST_COLUMNS} more")
    said = shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]
    return ITS_COLUMNS.format(names=said)


def _labels_file_apart(talk: Talk, found: find.Search) -> None:
    """A Label Studio export given with --labels holds the people's labels, never the results
    to check: it is not one of the files chosen from, though it lies in the project."""
    labels = getattr(talk, "labels", None)
    if not isinstance(labels, str) or labels.startswith("\0"):
        return
    try:
        apart = Path(labels).resolve()
        if find.classify_file(apart) != "label-studio":
            return
    except OSError:
        return
    for tool, results in found.results.items():
        found.results[tool] = [r for r in results if r.path.resolve() != apart]


def _locate(talk: Talk, path: Path, tool: str | None,
            only: list[str] | None = None) -> tuple[Path, str, list, dict]:
    """(project folder, tool, its readable results newest first, tool signs). `only` (paths
    from `path`): with no `tool`, the tools chosen from are those with one of these files."""
    if not path.exists():
        raise StartError(f"file or folder not found: {shown_path(path)}")
    if find.is_mlflow_folder(path) and tool in (None, "mlflow"):  # a store, like a file
        path = path.resolve()
        return path.parent, "mlflow", [find.Result("mlflow", path, path.name)], {}
    if path.is_file():
        _read_anyway(talk, path)
        kind = tool or find.classify_file(path)
        if kind is None and path.suffix.lower() in find.TABLE_SUFFIXES:
            read_utf8(path, StartError)  # not UTF-8 (a UTF-16 export): how to save it again
        if kind is None and find.is_promptfoo_table(path):
            raise table_output(path.name)
        if kind is None and find.title_row(path):
            raise title_row(path.name)
        if kind is None and path.suffix.lower() in find.EXCEL:
            raise StartError(EXCEL.format(file=path.name),
                             f"save {path.name} as CSV UTF-8, then run "
                             f"`{talk.command_in(textio.path_arg(path.with_suffix('.csv').name))}`.")
        if kind is None:
            raise StartError(f"{path.name} is not a results file judgekeeper can read "
                             "(promptfoo, DeepEval, Inspect AI, an MLflow store, or a table "
                             "with input, output and a verdict or score column)"
                             + _its_columns(path))
        path = path.resolve()
        return path.parent, kind, [find.Result(kind, path, path.name, path.stat().st_size)], {}
    root = path.resolve()
    talk.looking(root)
    found = find.search(root)
    _labels_file_apart(talk, found)
    _older_runs_apart(found, root, getattr(talk, "away", ""))
    if tool == "table":  # a file of answers with no grade counts, beside other results too
        find.answers_as_table(found, root)
    for note in found.notes:
        _note(talk, note)
    keys.said(found.notes)
    for big in found.too_big():
        talk.say(big.too_big_message(_anyway(talk, big)))
    available = [t for t in find.TOOLS if found.readable(t)]
    if found.unreadable and (available or found.too_big()):
        for rel, how in found.unreadable:
            if how == find.EXCEL_FOUND and getattr(talk, "held", None) is not None:
                talk.held.append(f"{rel} {how}.")  # said once the labels file is read
                continue
            _note(talk, f"{rel} {how}." if how == find.EXCEL_FOUND
                  else f"{rel} {how}, so it was left out.")
    above = _read_above(root, found, tool, talk.given)  # a PATH given never climbs
    if above is not None:  # the commands said from here on name it (Talk.read_in)
        talk.read_in = Path(os.path.relpath(above[1], Path.cwd())).as_posix()
    if above is not None and above[0] == "records":  # record() saves at the project root
        above_here = textio.folder_words(textio.shown_from_here(above[1]))  # never whole
        _note(talk, RECORDS_ABOVE.format(root=above_here))
        talk.say()
        return _locate(talk, above[1], tool)
    if above is not None:  # run from a subfolder (src/, say) of the project
        _note(talk, f"No eval results in {root.name}. Reading the project folder above it "
                    f"({above[1].name}). " + NEW_HERE.format(command=talk.command_in(".", away=True)))
        talk.say()
        return _locate(talk, above[1], tool or kept_tool(above[1]))  # as a run there reads
    if tool is not None:
        if tool not in available:
            if any(r.tool == tool for r in found.too_big()):
                raise _too_big(talk, found)
            if tool == "promptfoo" and "promptfoo" in found.signs:
                return _export(talk, root, found.signs["promptfoo"][0])
            raise StartError(f"No {_saved_words(tool)} found in "
                             f"{textio.folder_words(shown_path(root))}.",
                             **_tool_elsewhere(talk, found, tool, available))
        available = [tool]
    within = None  # the files chosen from, when only some
    if tool is None and only and any(r.rel in only for t in available
                                     for r in found.readable(t)):
        within = set(only)  # files in projects below are theirs: never chosen from here
        available = [t for t in available if any(r.rel in within for r in found.readable(t))]
    if not available:
        if found.too_big():  # said above, with how to read them anyway
            raise _too_big(talk, found)
        if found.unreadable:
            raise _unreadable(found)
        if found.skipped:
            raise _left_out(talk, root, found)
        if found.stopped:  # only when nothing was found: results found are what was asked
            talk.say(f"{found.stopped} {POINT_ME.format(program=talk.program)}")
        if "promptfoo" in found.signs:
            return _export(talk, root, found.signs["promptfoo"][0])
        _nothing_found(talk, root, found.signs)
        raise Stop(EXIT_USAGE)
    by_date = {t: sorted((r for r in found.readable(t) if within is None or r.rel in within),
                         key=lambda r: r.date(), reverse=True)
               for t in available}
    kind = available[0]
    if len(available) > 1:
        options = [f"{find.NAMES[t]} ({_where(by_date[t][0])})" for t in available]
        kind = available[talk.choose(
            "Saved results from more than one eval tool:", options,
            f"Several tools found; choose one with {_or([f'--tool {t}' for t in available])}",
            flag="--tool", values=available, what="which eval tool's results to check")]
        _next_time(talk, "--tool", kind)
    if (cut := _cut_short(found)) is not None:  # an older file is never read in silence
        talk.say(f"{cut} Newer results may be in a file it did not reach: to read them, run "
                 f"`{talk.command_at('PATH')}` with their file or folder.")
    if root.name == find.HIDDEN_KEPT:  # a .deepeval/ folder: its project is the one it is in
        root = root.parent
        return root, kind, [replace(r, rel=r.path.relative_to(root).as_posix())
                            for r in by_date[kind]], found.signs
    return root, kind, by_date[kind], found.signs


def _cut_short(found: find.Search) -> str | None:
    """The walk's limit that was reached, as a sentence about judgekeeper, or None."""
    if found.stopped:
        return f"judgekeeper {found.stopped[0].lower()}{found.stopped[1:]}"
    if found.json_left:
        return f"judgekeeper looked into the first {find.MAX_JSON:,} JSON files only."
    return None


def _eval_folder(result: find.Result) -> str | None:
    """The folder DeepEval saved a results file in (a .deepeval/ or results folder): one
    eval. None for a file under a name of its own (a run copied out), read with any. For
    Inspect AI, the folder a log is in (its logs/ folder)."""
    if result.tool == "inspect":
        return Path(result.rel).parent.as_posix()
    name = result.path.name
    if name in find.DEEPEVAL_COPIES or find.DEEPEVAL_RUN.fullmatch(name):
        return Path(result.rel).parent.as_posix()
    return None


def _link_only(result: find.Result) -> bool:
    from judgekeeper.readers.deepeval import is_link_only

    if result.size > 4096:  # a link-only file is a few lines
        return False
    try:
        return is_link_only(textio.read_json(result.path, ValueError))
    except (OSError, ValueError):
        return False


def _choose_folder(talk: Talk, results: list[find.Result], prefer: str | None,
                   kind: str = "deepeval") -> list:
    """DeepEval results (or Inspect AI logs) in more than one folder are separate evals,
    never one pool: the results of one folder, the last check's (`prefer`) or the one the
    person picks."""
    folders = list(dict.fromkeys(f for f in map(_eval_folder, results) if f))  # newest first
    if len(folders) < 2:
        return results
    what = "Inspect logs" if kind == "inspect" else "DeepEval results"
    if kind == "deepeval" and all(_link_only(r) for r in results):
        from judgekeeper.readers.deepeval import LinkOnly

        raise StartError(f"Each DeepEval results folder here ({', '.join(folders)}) only links "
                         "to Confident AI; your results aren't saved on this computer.",
                         LinkOnly.next_step)
    if prefer not in folders:
        newest = {f: next(r for r in results if _eval_folder(r) == f) for f in folders}
        shown = [f"{f}/ ({_where(newest[f])})" for f in folders]
        # the PATH that picks each: the project's own folder by its newest file, as "." is
        # every folder again
        paths = [f if f != "." else newest[f].rel for f in folders]
        commands = [talk.command_at(p) for p in paths]
        prefer = folders[talk.choose(
            f"{what} in more than one folder:", shown,
            f"{what} in more than one folder; choose one with {_or(commands)}",
            flag="PATH", values=paths, what=f"which {what} to check")]
        talk.remember("PATH", prefer, f"(Next time: {talk.command_at(prefer)})")
    return [r for r in results if _eval_folder(r) in (prefer, None)]


TITLE_ROW = "{file}: Row 2 looks like the header. Delete row 1 and run again."
EXCEL = "{file}: judgekeeper doesn't read Excel files. Save the sheet as CSV UTF-8 and run again."


def title_row(rel: str) -> Damaged:
    """A table whose first row is a title: row 2 is its header."""
    return Damaged(TITLE_ROW.format(file=rel),
                   f"delete row 1 of {rel}, then run `{{command}}` again.")


def table_output(rel: str) -> Damaged:
    """promptfoo's table output: each test's overall pass, never the judge's own decision."""
    return Damaged(f"{rel} {find.TABLE_OUTPUT}.",
                   "save the full results with `promptfoo eval -o results.json`, then run "
                   "`{command}` again.")


def _unreadable(found: find.Search) -> Damaged:
    """The results-like file judgekeeper found but could not read, when it found no other."""
    rel, how = found.unreadable[0]
    path = Path(found.root) / rel
    rel = textio.shown_in(path, found.root)  # from here, as File: names it
    if how == find.TABLE_OUTPUT:
        return table_output(rel)
    if how == find.TITLE_ROW:
        return title_row(rel)
    if how == find.EXCEL_FOUND:
        return Damaged(f"{rel} {how}.", f"save {rel} as CSV UTF-8, then run `{{command}}`.")
    if how == find.NO_ASSESSMENTS:
        return Damaged(f"{rel} {how}.", NO_JUDGE_NEXT)
    if how != "is empty":
        return Damaged(f"{rel} {how}.", f"give your user permission to read {rel}, then run "
                                        "`{command}` again.")
    return empty_file(rel, "promptfoo" in found.signs, path)


def empty_file(rel: str, promptfoo: bool = False, path: Path | None = None) -> Damaged:
    """`rel`, a results file with nothing in it, in the words of the website's free check
    ("This file is empty."), the file named. `path`: where it is, for the command that saves
    to it (a command never holds %USERPROFILE%, which PowerShell doesn't read)."""
    if promptfoo and rel.endswith(".json"):
        at = textio.runnable(str(path), labels=False) if path is not None else rel
        at = rel if at in textio.ANOTHER_DRIVE else at  # no way to say it from here: as named
        return Damaged(f"{rel} is empty, so judgekeeper can't read it.",
                       f"save your promptfoo results to it with `promptfoo eval -o {at}`, "
                       "then run `{command}` again.")
    return Damaged(f"{rel} is empty, so judgekeeper can't read it.",
                   f"save your results to {rel}, then run `{{command}}` again.")


def is_empty_file(path: Path) -> bool:
    """Whether the file at `path` holds nothing, or only a UTF-8 byte order mark."""
    try:
        with open(path, "rb") as f:
            return f.read(4) in (b"", b"\xef\xbb\xbf")
    except OSError:
        return False


def _saved_words(tool: str) -> str:
    """What --tool `tool` looks for, in words: "saved promptfoo results", "CSV, TSV or JSONL
    results file"."""
    return TABLE_RESULTS if tool == "table" else f"saved {results_of(tool)}"


def _left_out(talk: Talk, root: Path, found: find.Search) -> Stop:
    """Nothing found where judgekeeper looks, but results-like files elsewhere: name them
    and the command that reads the first (one in a project of its own below: that project's,
    as a run from here never reads its files)."""
    _note(talk, f"No eval results found where judgekeeper looks: {find.looked(root.name)}. It "
                "left out:")
    for rel, why in found.skipped[:5]:
        talk.say(f"  {rel} ({why})")
    if len(found.skipped) > 5:
        talk.say(f"  and {len(found.skipped) - 5} more")
    which = "that file holds" if len(found.skipped) == 1 else "one of these holds"
    readable = [(rel, why) for rel, why in found.skipped if why not in find.LINKS]
    if not readable:  # never a command that reads a link: it leads anywhere
        it = "it links" if len(found.skipped) == 1 else "they link"
        next_step = (f"if {which} your results, copy the file {it} to into your project in its "
                     f"place, then run `{talk.command()}` again.")
        if all(why == find.LINK_TO_NOTHING for _, why in found.skipped):  # nothing to copy
            one = len(found.skipped) == 1
            next_step = (f"point the {'link at a file that is' if one else 'links at files that are'}"
                         f" there, or save your results in {'its' if one else 'their'} place, "
                         f"then run `{talk.command()}` again.")
        if not getattr(talk, "screens", False):
            talk.say(f"Next: {next_step[0].upper()}{next_step[1:]}")
        return talk.stop(EXIT_USAGE, next_step)
    first, why = readable[0]
    holder = find.holder_below(Path(root) / first, root)
    holder = holder.relative_to(Path(root).resolve()).as_posix() if holder else None
    command = talk.command_in(path_word(holder), away=True) if holder else \
        talk.command_at(first)  # a project's own below: as another project's
    again = " again" if holder is None else ""
    if why == find.NOT_UTF8:  # running it as it is would only say to save it as UTF-8
        which = "that file holds" if len(found.skipped) == 1 else f"{first} holds"
        next_step = f"if {which} your results, save it as UTF-8, then run `{command}`{again}."
    else:
        next_step = f"if {which} your results, run `{command}`."
    if holder is not None:
        next_step = f"{next_step[:-1]}: it is in the project in {holder}/, which checks it."
    if not getattr(talk, "screens", False):
        talk.say(f"Next: {next_step[0].upper()}{next_step[1:]}")
    return talk.stop(EXIT_USAGE, next_step)


def results_of(tool: str) -> str:
    """A tool's results in words: "promptfoo results"; a table's, TABLE_RESULTS."""
    return TABLE_RESULTS if tool == "table" else f"{find.NAMES[tool]} results"


def _tool_elsewhere(talk, found: find.Search, tool: str, available: list[str]) -> dict:
    """StartError's Next line when --tool `tool` found nothing here: the project below that
    holds its results (found.nested), else the results found here (`available`), read
    without --tool (those of a project of its own below: in that project), else where to run
    it."""
    from judgekeeper import project

    results = results_of(tool)
    below, other = None, None  # `other`: results of `tool` that are another eval of a session
    for sub in found.nested:
        theirs = find.search(sub).results.get(tool, [])
        if any(project.other_eval(sub, r.path) is None for r in theirs):
            below = sub
            break
        if theirs and other is None:
            other = (sub, theirs[0].path)
    if below is None and other is not None:  # a command there would only stop: say why
        line, step = project.other_eval_stop(other[1], project.other_eval(*other))
        raise StartError(line, step.replace("{", "{{").replace("}", "}}"))  # next_step is a format
    if below is not None:
        rel = Path(os.path.relpath(below, Path.cwd())).as_posix()
        return {"next_step": TOOL_BELOW.format(command=talk.command_in(path_word(rel),
                                                                       away=True),
                                               results=results, folder=rel)}
    holders = [find.holder_below(r.path, found.root) for t in available
               for r in found.readable(t)]
    if None in holders:
        return {"next_step": TOOL_OTHERS, "drop": "--tool"}
    if holders:  # every one is a project's of its own below: read there
        rel = textio.folder_from_here(min(holders))
        command = textio.program_in(textio.folder_of(rel, Path.cwd())) + getattr(talk, "away", "")
        return {"next_step": TOOL_PROJECT.format(command=command, folder=rel)}
    return {"next_step": TOOL_ELSEWHERE.format(command=talk.command_in(""), results=results)}


def _too_big(talk: Talk, found: find.Search) -> Stop:
    big = found.too_big()[0]
    return talk.stop(EXIT_USAGE, f"to read {big.rel} anyway, {_anyway(talk, big)}.")


def _anyway(talk: Talk, big: find.Result) -> str:
    """"run `<command>`" that reads the file `big` anyway, where it runs: in the project of its
    own below that holds it (front.FrontTalk.run_there), else here."""
    there = getattr(talk, "run_there", None)
    return (there and there(big.rel, "--yes")) or f"run `{talk.command_at(big.rel, '--yes')}`"


def _read_anyway(talk: Talk, path: Path, given: tuple[str, ...] = ()) -> None:
    """A file named on the command line over find.MAX_BYTES: read only after a yes (at a
    terminal, or --yes without one), as a found one is. Asked before anything is read. A
    quiet talk (check and fix reading the marked results again) asks nothing. `given`: the
    words that name the file in the command, when the person's flags don't (--labels FILE)."""
    size = path.stat().st_size
    if size <= find.MAX_BYTES or talk.quiet:
        return
    said = f"{path.name} is {find.megabytes(size)}."
    anyway = f"to read {path.name} anyway, run `{talk.command(*given, '--yes')}`."
    if getattr(talk, "screens", False) and not _interactive() and not talk.yes:
        raise _stop_with(talk, said, anyway)
    if talk.confirm(f"{said} Read it anyway?", default=False, with_yes=True,
                    hint=f"{said} {anyway[0].upper()}{anyway[1:]}"):
        return
    raise _stop_with(talk, f"{path.name} was left alone.", anyway, EXIT_OK)


def results_description(result: find.Result) -> str | None:
    """The `config.description` of a promptfoo results file, or None."""
    try:
        data = json.loads(_text(result.path))
        theirs = (data.get("config") or {}).get("description")
    except (OSError, ValueError, AttributeError, RecursionError):
        return None
    return (theirs.strip() or None) if isinstance(theirs, str) else None


def _check_description(talk: Talk, root: Path, theirs: str | None,
                       result: find.Result, others: list[find.Result] = ()) -> None:
    """Ask before using promptfoo results whose description is in none of the project's
    promptfoo configs (when they have one), before anything is read. After No: the newest
    of `others` from this project, or how to name your own."""
    mine = _project_descriptions(root)
    if theirs is None or not mine or any(same_words(theirs, d) for d in mine):
        return
    said = (f'{result.rel} looks like it is from another project (its description is '
            f'"{theirs}", and no promptfoo config here has it).')
    own = f"`{talk.command_at('PATH')}` with the path of your own results file"
    question = f"{said} Use it anyway?"
    if getattr(talk, "screens", False) and not _interactive() and not talk.yes:
        raise _stop_with(talk, question, f"run `{talk.command('--yes')}` to use it anyway, or "
                                         f"{own}.")
    if talk.confirm(question, default=False, with_yes=False,
                    hint=f"{question} Run {textio.program()} in a terminal to answer, "
                         "or give judgekeeper the right results file."):
        return
    other = next((r for r in others if r.path != result.path
                  and results_description(r) in mine), None)
    if other is not None:
        raise _stop_with(talk, f"{result.rel} was left alone.",
                         f"run `{talk.command_at(other.rel)}` to read {other.rel}, the newest "
                         "results from this project.", EXIT_OK)
    raise _stop_with(talk, f"{result.rel} was left alone.", f"run {own}.", EXIT_OK)


# A promptfoo config: `prompts` and `providers` or `tests` at the top
_CONFIG_KEY = re.compile(r"^(prompts|providers|tests)\s*:", re.MULTILINE)
CONFIG_SUFFIXES = (".yaml", ".yml", ".json")
MAX_CONFIGS = 200  # files looked at for promptfoo configs


def _text(path: Path) -> str:
    """A project file's text, read only when it is a regular file (textio.read_regular): a
    named pipe is OSError, never waited for."""
    return textio.read_regular(path).decode("utf-8", errors="replace")


def _promptfoo_config(path: Path) -> tuple[bool, str | None]:
    """(whether `path` is a promptfoo config: named promptfooconfig.*, or with its keys; its
    top-level `description` or None). YAML by a line scan, no YAML reader."""
    try:
        if path.stat().st_size > find.HEAD_BYTES * 16:
            return False, None
        text = _text(path)
    except OSError:  # a named pipe too: never waited for
        return False, None
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            return False, None
        keys = set(data) if isinstance(data, dict) else set()
        value = data.get("description") if isinstance(data, dict) else None
    else:
        keys = {m[1] for m in _CONFIG_KEY.finditer(text)}
        value = yaml_description(text)
    named = path.name.lower() in find.PROMPTFOO_CONFIGS
    if not named and ("prompts" not in keys or not keys & {"providers", "tests"}):
        return False, None
    return True, (value.strip() or None if isinstance(value, str) else None)


def _project_descriptions(root: Path) -> set[str]:
    """The descriptions of every promptfoo config in the project (_promptfoo_configs)."""
    return {d for d in _promptfoo_configs(root).values() if d}


def _default_test_has(path: Path, name: str) -> bool:
    """Whether the promptfoo config at `path` gives defaultTest a judge named `name` (its type
    or metric): JSON read as JSON, YAML scanned line by line (no YAML parser)."""
    from judgekeeper.readers.promptfoo import _in_default

    try:
        text = _text(path)
    except OSError:
        return False
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        default = data.get("defaultTest")
        return isinstance(default, dict) and _in_default(default, name)
    lines = text.splitlines()
    value = re.compile(rf"""(?:type|metric)\s*:\s*['"]?{re.escape(name)}['"]?\s*(?:#.*)?$""")
    for i, line in enumerate(lines):
        head = re.match(r"(\s*)defaultTest\s*:", line)
        if not head:
            continue
        for more in lines[i + 1:]:
            if more.strip() and len(more) - len(more.lstrip()) <= len(head[1]):
                break
            if value.search(more):
                return True
    return False


def _config_named(root: Path, result: find.Result) -> str:
    """The promptfoo config `result` was made from, as a path in the project: the only one,
    else the one with its description, else the one in its folder; else promptfoo's own
    name for it, promptfooconfig.yaml."""
    configs = _promptfoo_configs(root)
    if len(configs) == 1:
        return next(iter(configs))
    theirs = results_description(result)
    same = [rel for rel, mine in configs.items() if theirs is not None and mine == theirs]
    folder = Path(result.rel).parent
    beside = [rel for rel in configs if Path(rel).parent == folder]
    return next((x[0] for x in (same, beside) if len(x) == 1), find.PROMPTFOO_CONFIGS[0])


def _promptfoo_configs(root: Path) -> dict[str, str | None]:
    """{path in the project: its description} for every promptfoo config, at most
    find.TABLE_DEPTH folders deep (the folders find skips are skipped, links never
    followed)."""
    found, looked, queue = {}, 0, [root]
    while queue and looked < MAX_CONFIGS:
        folder = queue.pop(0)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            path = Path(entry.path)
            what = find.kind(entry)  # a device, a pipe or a link: skipped
            if what == find.DIR:
                if find._walked(entry.name) and len(path.relative_to(root).parts) < \
                        find.TABLE_DEPTH:
                    queue.append(path)
            elif what == find.FILE and path.suffix.lower() in CONFIG_SUFFIXES and \
                    looked < MAX_CONFIGS:
                looked += 1
                config, description = _promptfoo_config(path)
                if config:
                    found[path.relative_to(root).as_posix()] = description
    return found


def config_description(path: Path) -> str | None:
    """The top-level `description:` of the promptfoo config at `path`: a line scan, no YAML."""
    if not path.is_file() or path.is_symlink():
        return None
    try:
        text = _text(path)
    except OSError:
        return None
    if path.suffix.lower() == ".json":
        try:
            value = json.loads(text).get("description")
        except (ValueError, AttributeError, RecursionError):
            return None
        return value.strip() if isinstance(value, str) else None
    return yaml_description(text)


def _judges(records, kind: str | None = None, grader: str = LLM) -> Counter:
    """How many answers each LLM judge in `records` graded, counted as the pool counts them:
    repeats of one answer with the same grade once, with different grades each. A DeepEval
    metric with no model (Exact Match, a check written in Python) is a rule in code, not a
    judge."""
    grades: dict[tuple, list] = {}
    for r in records:
        if r.annotator_kind == grader:
            key = (r.name, r.target_id if r.target_id and (
                not getattr(records, "ids_derived", True) or text_free(r))
                   else derive_record_id(r.input, r.output, r.trajectory))
            grades.setdefault(key, []).append(r.label)
    counts: Counter = Counter()
    for (name, _), labels in grades.items():
        counts[name] += len(labels) if len(set(labels)) > 1 else 1
    if kind == "deepeval":
        judged = {r.name for r in records
                  if r.annotator_kind == LLM and (r.evaluator or {}).get("model")}
        counts = Counter({n: c for n, c in counts.items() if n in judged})
    return counts


def _rules_in_code(records, kind: str | None) -> bool:
    """`records` hold checks, but each is a rule in code."""
    return any(r.annotator_kind == CODE for r in records) or (
        kind == "deepeval" and any(r.annotator_kind == LLM for r in records))


NO_JUDGE_NOUN = {"inspect": "Inspect logs", "table": "results tables"}
RULES_WORD = {"deepeval": "metrics", "inspect": "scorers", "mlflow": "scorers"}
NO_JUDGE_NEXT = "add an LLM-as-a-judge to your eval and run it once, then run `{command}` again."


def _run_has_no_cases(result: find.Result) -> bool:
    """A DeepEval run file that holds no test case at all."""
    cases = find._run_of(result.path)
    return cases is not None and not any(cases)


def _no_judge(talk: Talk, kind: str, files: list, rules: bool, empty: bool = False) -> Stop:
    """None of `files` (rels, newest first) holds an LLM judge's decisions: said once. A run
    with no test case at all (`empty`) is said as that: no judge was missing."""
    if empty:
        text = (f"{files[0]}: The run has no test cases." if len(files) == 1 else
                f"None of your {len(files)} runs has a test case.")
        return _stop_with(talk, text,
                          f"run your eval with its test cases, then run `{talk.command()}`.")
    if len(files) == 1:
        text = f"{files[0]} holds no decisions from an LLM-as-a-judge."
    else:
        noun = NO_JUDGE_NOUN.get(kind, f"{find.NAMES.get(kind, kind)} results files")
        text = f"None of your {len(files)} {noun} holds decisions from an LLM-as-a-judge."
    if rules:
        text += (f" These {RULES_WORD.get(kind, 'checks')} are rules in code, not an "
                 "LLM-as-a-judge. judgekeeper checks an LLM-as-a-judge.")
    return _stop_with(talk, text, NO_JUDGE_NEXT.format(command=talk.command()))


def _no_prediction(talk: Talk, result: find.Result, records: RecordList) -> Stop:
    """A Label Studio export with no predictions to check: said once, with the two ways on
    (export them in full, or give the results of the check with --labels)."""
    what = ("its predictions are saved as ids only, which Label Studio does unless you ask"
            if getattr(records, "prediction_ids", 0) else "it holds no predictions")
    has = ("labels from the people marking" if any(r.annotator_kind == HUMAN for r in records)
           else "no labels")
    text = f"{result.rel} holds {has}, but {what}, so there is no check in it to measure."
    given = textio.path_arg(result.rel)
    return _stop_with(talk, text, (
        "export it again with the predictions in full, not as ids, or give the results of "
        "the check you want to measure: "
        f"`{talk.program} <results> --labels {given}`."))


def _stop_with(talk: Talk, text: str, next_step: str, code: int = EXIT_USAGE) -> Stop:
    """Say `text`, then stop with `next_step` (`judgekeeper` says it in its Next: line)."""
    _note(talk, text)
    if not getattr(talk, "screens", False):
        talk.say(f"Next: {next_step}")
    return talk.stop(code, next_step)


def _older_runs_apart(found: find.Search, root: Path, away: str = "") -> None:
    """DeepEval's older run named by a note (find.NEWEST_RUN) that is another eval than the
    one marked in this project (project.other_eval): typing it stops, so the note gives the
    step that works, a folder of its own (find.NEWEST_RUN_APART)."""
    if not found.older_runs:
        return
    from judgekeeper import project

    store = project.project_of(root)
    for i, note in enumerate(found.notes):
        older = found.older_runs.get(note)
        if older is not None and project.other_eval(store, older[0]) is not None:
            found.notes[i] = find.NEWEST_RUN_APART.format(
                **older[1], program=project.program_anywhere() + away)


def _note(talk: Talk, text: str) -> None:
    """One line of the finder's, wrapped on `judgekeeper`'s screens."""
    getattr(talk, "para", talk.say)(text)


def _choose_metric(talk: Talk, newest: Loaded, metric: str | None,
                   prefer: str | None = None, kind: str | None = None,
                   grader: str = LLM) -> str:
    counts = _judges(newest.records, kind, grader)
    names = by_use(sorted(counts), counts)
    if not names:
        raise _no_judge(talk, kind, [newest.label], _rules_in_code(newest.records, kind))
    if metric is None and prefer in counts:
        return prefer
    if metric == OLD_DEFAULT_NAME and metric not in counts:  # the old default name: use the new one
        metric = DEFAULT_NAME
    if metric is not None and metric not in counts:  # a name start.json keeps with its keys
        # hidden: the one it stands for
        cleaned = [n for n in counts if scrub(n) == metric]
        metric = cleaned[0] if len(cleaned) == 1 else metric
    if metric is not None:
        if metric not in counts:  # keys hidden before repr(): it writes a hidden character
            # that splits one as \u, which scrub can then no longer join
            raise StartError(f"no LLM-as-a-judge named {scrub(metric)!r}; the names are: "
                             f"{some([repr(scrub(n)) for n in names], last=',')}",
                             f"run `{{command}} {_braces(flag_word('--metric', names[0]))}`.",
                             "--metric")
        return metric
    if len(names) == 1:
        return names[0]
    options = [f"{shown_name(n)} ({_plural(counts[n], 'answer', 'answers')})" for n in names]
    name = names[talk.choose(
        "These results hold more than one LLM-as-a-judge:", options,
        "Several LLM-as-a-judge metrics found; choose one with "
        f"{some([flag_word('--metric', n) for n in names])}",
        flag="--metric", values=names, what="which LLM-as-a-judge to check")]
    _next_time(talk, "--metric", name)
    return name


def _next_time(talk: Talk, flag: str, chosen: str) -> None:
    """After the person picks at "Which one?": the flag that picks it without asking."""
    talk.remember(flag, chosen)


def rule_text(prompt) -> str | None:
    """The judge's whole rule as text, or None.

    The prompt is as the reader keeps it: a promptfoo assertion value, DeepEval's
    "Criteria:" part, or Inspect's scorer options as JSON (instructions, else template).
    """
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    try:
        data = json.loads(prompt)
    except ValueError:
        data = None
    if isinstance(data, dict):
        texts = [data.get(k) for k in ("instructions", "template")]
        texts = [t for t in texts if isinstance(t, str)
                 and not t.startswith(DEFAULT_PROMPT.split("{")[0])]
        if not texts:
            return None
        prompt = texts[0]
    elif data is not None:
        return None
    text = prompt.strip()
    if text.startswith("Criteria:"):
        return _geval_rule(text)
    return text or None


GEVAL_PARTS = " \n \n"  # how DeepEval joins the parts of a GEval prompt (readers/deepeval.py)


def _geval_rule(text: str) -> str | None:
    """A GEval rule: its criteria, or, for a GEval built with evaluation steps and no
    criteria (saved as "None"), the steps, one numbered line each. Never "None"."""
    parts = {}
    for part in text.split(GEVAL_PARTS):
        for name in ("Criteria:", "Evaluation Steps:", "Rubric:"):
            if part.startswith(name):
                parts[name] = part[len(name):].strip()
    criteria = parts.get("Criteria:")
    if criteria and criteria != "None":
        return text[len("Criteria:"):].strip()
    steps = parts.get("Evaluation Steps:")
    if not steps or steps == "None":
        return None
    try:
        listed = json.loads(steps)
    except ValueError:
        return steps
    if not isinstance(listed, list):
        return steps
    listed = [" ".join(str(s).split()) for s in listed if str(s).strip()]
    return "\n".join(f"{n}. {s}" for n, s in enumerate(listed, 1)) or None


def rule_of(records) -> str | None:
    """The judge's whole rule: a record's `evaluator.rule` when it has one, else read from
    the first saved prompt (rule_text), without a GEval's steps its model wrote."""
    for r in records:
        rule = r.evaluator.get("rule")
        if isinstance(rule, str) and rule.strip():
            return rule.strip()
    prompts = [p for p in (r.evaluator.get("prompt") for r in records) if p]
    return rule_text(_written(prompts[0], prompts) if prompts else None)


def _written(prompt, prompts):
    """`prompt` without its GEval evaluation steps when DeepEval wrote them: a GEval given
    only criteria= writes them with its model for each answer and on every run, so they
    differ from answer to answer; steps the person gave are the same in every answer."""
    if not (isinstance(prompt, str) and prompt.strip().startswith("Criteria:")):
        return prompt
    parts = prompt.strip().split(GEVAL_PARTS)
    if parts[0][len("Criteria:"):].strip() in ("", "None"):  # the steps alone: the person's
        return prompt

    def steps(text):
        return next((p for p in str(text).strip().split(GEVAL_PARTS)
                     if p.startswith("Evaluation Steps:")), None)

    if len({steps(p) for p in prompts}) <= 1:
        return prompt
    return GEVAL_PARTS.join(p for p in parts if not p.startswith("Evaluation Steps:"))


def rubric_line(prompt) -> str | None:
    """The first line of the judge's rule (or of the rule in `prompt`), cut to
    RUBRIC_WIDTH, or None."""
    text = rule_text(prompt)
    if text is None:
        return None
    text = scrub(text)  # keys hidden before the cut: a key cut short is not known
    line = next(line.strip() for line in text.splitlines() if line.strip())
    line = re.sub(r"^1\.\s+", "", line)  # the first of numbered steps
    if len(line) <= RUBRIC_WIDTH:
        return line
    cut = line[:RUBRIC_WIDTH - 1]
    if " " in cut[RUBRIC_WIDTH // 2:]:  # at a word, unless that leaves too little
        cut = cut[:cut.rindex(" ")]
    return cut.rstrip(" ,;:") + "…"


def _judge_name(tool: str, metric: str, rubric: str | None, models: list[str],
                given: bool, file_name: str) -> str:
    model = ", ".join(models)
    if len(models) > 1:
        model = f"more than one model ({model})"
    with_model = f" with {model}{' (as you said)' if given else ''}" if models else ""
    if tool == "table":
        return f"{metric} in {file_name}{with_model}" if models else f"not named in {file_name}"
    quoted = f' "{rubric}"' if rubric else ""
    if models:
        return f"{metric}{quoted}{with_model}"
    if tool == "promptfoo":
        return "promptfoo's default grader (no model written in your config)"
    if tool == "records":
        return f"{metric}{quoted} (your records do not say which model: pass `judge=` to record())"
    return f"{metric}{quoted} (the results file does not say which model)"


def _check_name(kind: str, metric: str, version: str | None) -> str:
    """A check that is not an LLM-as-a-judge, as the `Check:` line names it."""
    if kind == "label-studio":
        return (f"{metric}, predictions of {version}" if version
                else f"{metric}, predictions in the export")
    return f"{metric}, a rule or score in your code"


def _hide_keys(root: Path, talk: Talk | None = None, results=()) -> None:
    """The keys in the project's .env files (and its promptfoo configs' `env:` blocks) hidden
    before anything is read or written, however the results were found (keys.hide_keys): the
    project's own folder, where .judgekeeper/ is, even for results named in a folder below it,
    the results' folder, and the folder of each results file found (`results`)."""
    from judgekeeper import project

    folder = root if root.is_dir() else root.parent
    found = (Path(r.path).parent for r in results)
    for where in dict.fromkeys((project.project_of(root), folder, *found)):
        keys.hide_keys(where, [where / rel for rel in _promptfoo_configs(where)])
    if talk is not None:
        for note in keys.unsaid():  # a .env not read (a link, or too big) the finder didn't say
            _note(talk, note)


def _one_eval(first, older, kind: str) -> bool:
    """Whether the older file read (`older`) is a round of the eval of the newest (`first`):
    it shares questions with it (project.shares_questions). Two evals are never one pool, the
    same LLM-as-a-judge or not: the other is named, never read (front._other_files). Records
    and MLflow runs are one store's, a mapped file's runs one file's; a file with no question
    to compare joins as before."""
    from judgekeeper import project

    if kind in ("records", "mlflow", "mapped"):
        return True
    rows = [(r.input, r.output) for r in older.records]
    if not rows or len(rows) >= table.MAX_ROWS:  # only the first rows read: can't tell
        return True
    held = [{"input": r.input, "output": r.output} for r in first.records]
    return project.shares_questions(held, rows) is not False


def _same_eval_only(path: Path, results: list, away: str = "") -> list:
    """`results` without another eval beside a file the marks were made on
    (project.other_eval): never read in their place. None left: why, in one line."""
    from judgekeeper import project

    store = project.project_of(path)
    kept = [r for r in results if project.other_eval(store, r.path) is None]
    if kept:
        return kept
    line, step = project.other_eval_stop(results[0].path, project.other_eval(
        store, results[0].path), away)
    raise StartError(line, step.replace("{", "{{").replace("}", "}}"))  # next_step is a format


def find_judge(path: str | Path = ".", tool: str | None = None, metric: str | None = None,
               experiment: str | None = None, pass_if: str | None = None,
               label_map: str | dict | None = None, judge_model: str | None = None,
               talk: Talk | None = None, prefer: str | None = None,
               tracking_uri: str | None = None, store: str | None = None,
               saved: settings.StartSettings | None = None,
               only: list[str] | None = None, answers: bool = False) -> Found:
    """Find the results, choose what to use, make the pool and name the judge.

    `talk` says each step and asks the questions; the default says nothing and, with no one
    to ask, stops (Stop) where a question would be needed. `prefer` (the judge of the last
    check) is chosen without asking when the newest results hold it among several; `store`
    (the MLflow store of the last check) likewise. `tracking_uri` names the MLflow store.
    `saved` stands in for judgekeeper.toml's [start] table (a map not saved yet). `only`
    (paths in the project) keeps to those results files: the ones the marks were made on.
    `answers`: a table with no grade is answers to mark (Found.graded False); else, as for
    `check`, it is refused (read_results_table).
    """
    talk = talk or Talk(quiet=True)
    if saved is None and tool is None and tracking_uri is None:
        saved = _saved(Path(path))
    if saved is not None and saved.source != "map":
        tool = saved.source
    if saved is not None and saved.judge not in (None, "*"):
        prefer = prefer or saved.judge
    if saved is not None and saved.source == "mlflow":  # the store and experiment asked once
        store, experiment = store or saved.file, experiment or saved.experiment
    if saved is not None and saved.source in ("deepeval", "inspect"):  # the folder asked once
        store = store or saved.file
    if tracking_uri is not None:
        root, kind, results, signs = _given_store(talk, Path(path), tracking_uri)
    elif saved is not None and saved.source == "map":
        root, kind, results, signs = _mapped_source(talk, Path(path).resolve(), saved)
    else:
        root, kind, results, signs = _locate(talk, Path(path), tool, only)
    _hide_keys(root, talk, results)
    if only:
        results = [r for r in results if r.rel in only] or results
    if Path(path).is_dir() and kind not in ("mlflow", "records") and results:
        results = _same_eval_only(Path(path), results, getattr(talk, "away", ""))
    name = None
    if kind == "mlflow":
        with trash_removed_at_end():
            results = _choose_store(talk, root, results, experiment, store)
            name, runs = _mlflow_runs(talk, results[0], experiment, metric)
    elif kind in ("deepeval", "inspect"):
        results = _choose_folder(talk, results, store, kind)
    newest = results[0]
    description = None
    grader = LLM  # the kind of line the check is in (grader_of)
    label_files: list[Loaded] = []  # records files with only labels, read with the others
    if kind == "mlflow":
        read_older = iter(runs[1:])
        first = runs[0] if runs else None
        if first is None:
            raise StartError(f"MLflow experiment {name!r} has no LLM-as-a-judge assessments")
    else:
        if kind == "inspect" and not _has("inspect_ai"):
            json_logs = [r for r in results if r.path.suffix.lower() != ".eval"]
            if not json_logs:
                raise _needs_extra(talk, "inspect", _folder_of(newest))
            if newest.path.suffix.lower() == ".eval":  # never read an older log in silence
                _note(talk, EVAL_SKIPPED.format(eval=newest.rel, json=json_logs[0].rel,
                                                get=_get_extra(talk, "inspect")))
                talk.say()
            results, newest = json_logs, json_logs[0]
        if kind in ("records", "mapped"):  # every file (or run) the newest judge wrote
            loaded = (_read_records(talk, results) if kind == "records"
                      else _read_mapped(results[0], saved, judge_model))
            if not loaded:  # the line above each one says why
                raise StartError("none of the records files could be read" if len(results) > 1
                                 else f"{_here(results[0])} could not be read")
            if kind == "records":  # a file of only labels is read with the grades beside it
                label_files = [x for x in loaded if _only_labels(x.records)]
                if len(label_files) < len(loaded):
                    loaded = [x for x in loaded if not _only_labels(x.records)]
                else:
                    label_files = []
            every = Loaded(_folder_of(newest), RecordList(r for x in loaded for r in x.records))
            grader = grader_of(every.records, kind, metric)
            metric = _choose_metric(talk, every, metric, prefer, grader=grader)
            loaded = [x for x in loaded
                      if any(r.annotator_kind == grader and r.name == metric
                             for r in x.records)]
            if not loaded:
                raise StartError(f"no LLM-as-a-judge named {metric!r} in {_folder_of(newest)}")
            if kind == "records":
                labels = [x.label for x in (*loaded, *label_files)]
                results = sorted((r for r in results if r.rel in labels),
                                 key=lambda r: labels.index(r.rel))
                newest = results[0]
            first, read_older = loaded[0], iter(loaded[1:])
        else:
            first, rest = None, list(results)
            unjudged, rules = [], True  # files with no judge's decisions (a smoke test, say)
            empty = True  # every one of them holds no test case at all
            while first is None:  # a file that can't be read never hides a good one beside it
                newest = rest.pop(0)
                try:
                    first = _read(newest, answers, metric)
                except RecordsError as e:
                    if not rest and not unjudged:
                        raise usage_error(e, _unread(e, newest, root)) from None
                    _note(talk, f"{_unread(e, newest, root)} It is left out.")
                    if not rest:
                        raise _no_judge(talk, kind, [r.rel for r in unjudged], rules,
                                        False) from None
                    continue
                if getattr(first.records, "answers", None) is not None:  # no grade in it
                    return _answers_found(root, newest, first, signs)
                grader = grader_of(first.records, kind, metric)
                if kind == "label-studio" and not _judges(first.records, kind, grader):
                    raise _no_prediction(talk, newest, first.records)
                if not _judges(first.records, kind, grader):
                    unjudged.append(newest)
                    rules = rules and _rules_in_code(first.records, kind)
                    empty = empty and kind == "deepeval" and _run_has_no_cases(newest)
                    if not rest:
                        raise _no_judge(talk, kind, [r.rel for r in unjudged], rules, empty)
                    first = None
            for r in unjudged[:3]:
                _note(talk, f"{r.rel} is left out: no LLM-as-a-judge in it.")
            if len(unjudged) > 3:
                more = len(unjudged) - 3
                _note(talk, f"{more} more {'file is' if more == 1 else 'files are'} left out: no "
                            f"LLM-as-a-judge in {'it' if more == 1 else 'them'}.")
            if unjudged:
                talk.say()
            if kind == "promptfoo":  # asked about the file read, never one left out
                description = results_description(newest)
                _check_description(talk, root, description, newest, results)
            results = [newest, *rest]
            read_older = _readable(talk, rest, root)
    if kind in ("records", "mapped"):
        metrics = sorted({r.name for r in every.records if r.annotator_kind == grader})
    else:
        metric = _choose_metric(talk, first, metric, prefer, kind, grader)
        metrics = sorted(_judges(first.records, kind, grader))

    norm = Normaliser(pass_if=pass_if,
                      label_map={**first.records.label_map, **parse_label_map(label_map)})
    used = [first]
    own_ids = kind in ("table", "mapped")
    humans = kind != "inspect"  # Pool.humans
    pool = build_pool([(x.label, x.records) for x in used], metric, norm, own_ids, humans,
                      grader)
    identity = _identity(first.records, metric, grader)
    for older in read_older:
        if len(pool.answers) >= MIN_POOL and kind != "records":
            break
        if _identity(older.records, metric, grader) == identity and _one_eval(
                first, older, kind):
            used.append(older)
            pool = build_pool([(x.label, x.records) for x in used], metric, norm, own_ids,
                              humans, grader)
    if label_files:
        used.extend(label_files)
        pool = build_pool([(x.label, x.records) for x in used], metric, norm, own_ids, humans,
                      grader)

    records = [r for x in used for r in x.records
               if r.annotator_kind == grader and r.name == metric]
    known, _ = _consensus([a.fingerprint for a in pool.answers]) if pool.answers else ({}, [])
    fingerprint = make_fingerprint(known).to_dict()
    models = sorted({str(r.evaluator["model"]) for r in records if r.evaluator.get("model")})
    model_source = None
    if judge_model is not None:
        if models:
            raise StartError(f"{Path(first.label).name} already names the LLM-as-a-judge's model "
                             f"({', '.join(models)}): drop --judge-model")
        model_source = GIVEN_BY_YOU
        fingerprint.update(model=judge_model, model_source=model_source)
        models = [judge_model]
    elif not models and saved is not None and saved.model:
        model_source = f"given in {settings.FILE}"
        fingerprint.update(model=saved.model, model_source=model_source)
        models = [saved.model]
    rule = rule_of(records)
    n_rules = len({k for k in (_rule_key(r, kind) for r in records) if k is not None})
    one_rule = n_rules <= 1
    rubric = rubric_line(rule)
    judge = _judge_name(kind, metric, rubric, models, judge_model is not None,
                        Path(newest.rel).name)
    grader_version = None
    if grader != LLM:  # a prediction's model version, a rule in code: named, never a model
        grader_version = ", ".join(sorted({str(r.evaluator["version"]) for r in records
                                           if r.evaluator.get("version")})) or None
        judge = _check_name(kind, metric, grader_version)
    versions = sorted({a.agent["app_version"] for a in pool.answers if "app_version" in a.agent})
    score_judge = (norm.pass_if is not None or kind == "deepeval"  # score and threshold
                   or (kind == "mapped" and (saved.map or {}).get("kind", "score") == "score")
                   or any((r.metadata or {}).get("pass_mark") is not None for r in records))
    key = (saved.map.get("pass_mark_key") if kind == "mapped" else None)
    rule_used = norm.pass_if
    unnamed = ([PASS_IF_UNNAMED.format(rule=rule_used.text, name=rule_used.name,
                                       plain=f"score{rule_used.op}{rule_used.threshold:g}")]
               if rule_used and rule_used.name not in (None, "score") and not norm.named
               and pool.answers else [])
    grader_words.use(grader)  # the words for what is checked, from here on
    return Found(root=root, tool=kind, results=results, used=[x.label for x in used],
                 metric=metric, pool=pool, grader=grader, grader_version=grader_version,
                 fingerprint=fingerprint, judge=judge, signs=signs,
                 rule=rule, description=description, metrics=metrics,
                 app_version=", ".join(versions) or None,
                 store=newest.rel if kind == "mlflow" else None,
                 check=judge_check.check(pool, kind, score_judge=score_judge),
                 pass_mark=pass_mark_of(pool, kind, norm.pass_if, key), one_rule=one_rule,
                 n_rules=n_rules, reference=bool(records) and all(
                     (r.metadata or {}).get("reference") for r in records),
                 task_file=_task_file(newest.path) if kind == "inspect" else None,
                 rule_field=(_inspect_field(records) if kind == "inspect" and rule else
                             _geval_field(records) if kind == "deepeval" and rule else None),
                 models=models, model_source=model_source, experiment=name,
                 model_refused=first.records.model_refused,
                 stopped=list(dict.fromkeys(n for x in used for n in x.records.notes))
                 + [n for x in used if (n := left_out_note(x.records, x.label))],
                 label_map=label_map or None,
                 warnings=[w for w in first.records.warnings if not is_stripped_warning(w)]
                 + list(first.records.per_metric.get(metric, {}).get("warnings") or [])
                 + unnamed)


def _answers_found(root: Path, result: find.Result, loaded: Loaded, signs: dict) -> Found:
    """The Found for a table of answers with no grade (_answers_only): every answer to mark,
    no LLM-as-a-judge, no verdict."""
    fingerprint = make_fingerprint({})
    answers = [Answer(id=a["id"], input=a["input"], output=a["output"], verdict=None,
                      reason="", score=None, fingerprint=fingerprint, source=loaded.label,
                      agent={k: a[k] for k in ("app_version",) if k in a})
               for a in loaded.records.answers]
    pool = Pool(answers=answers, n_merged=loaded.records.repeats,
                n_repeats=loaded.records.repeats)
    versions = sorted({a.agent["app_version"] for a in answers if "app_version" in a.agent})
    return Found(root=root, tool="table", results=[result], used=[loaded.label], metric=None,
                 pool=pool, fingerprint=fingerprint.to_dict(), judge="", signs=signs,
                 app_version=", ".join(versions) or None, graded=False)


def _rule_key(r, kind: str) -> str | None:
    """What makes two verdicts' rules the same: the rule (None for a verdict with none, such
    as a failed call); for a DeepEval GEval its criteria, since the steps DeepEval writes from
    them differ from answer to answer, or the steps the person wrote when it has none."""
    rule = rule_of([r])
    if rule is None or kind != "deepeval":
        return rule
    return rule.split(GEVAL_PARTS)[0].strip()


def _geval_field(records) -> str | None:
    """Which of GEval's options the rule is (_geval_rule): "criteria", or "evaluation_steps"
    for a GEval built with steps and no criteria; None when no saved prompt says."""
    for r in records:
        prompt = r.evaluator.get("prompt")
        if isinstance(prompt, str) and prompt.strip().startswith("Criteria:"):
            criteria = prompt.strip()[len("Criteria:"):].split(GEVAL_PARTS)[0].strip()
            return "criteria" if criteria and criteria != "None" else "evaluation_steps"
    return None


def _inspect_field(records) -> str:
    """Which of model_graded_qa's options the rule is (rule_text): its instructions, unless
    only its template was set."""
    prompt = next((r.evaluator.get("prompt") for r in records if r.evaluator.get("prompt")),
                  None)
    try:
        options = json.loads(prompt) if isinstance(prompt, str) else {}
    except ValueError:
        options = {}
    text = options.get("instructions") if isinstance(options, dict) else None
    default = isinstance(text, str) and text.startswith(DEFAULT_PROMPT.split("{")[0])
    return "instructions" if isinstance(text, str) and not default else "template"


def _task_file(path: Path) -> str | None:
    """The task file an Inspect log names, or None."""
    from judgekeeper.readers.inspect_logs import eval_header

    task = eval_header(path).get("task_file")
    return task.strip() if isinstance(task, str) and task.strip() else None


SERVERS = ("http://", "https://", "databricks")
NO_TRACKING_URI = ("--tracking-uri is empty: name your MLflow store, an mlflow.db file or an "
                   "mlruns/ folder")
NOT_A_STORE = ("{uri} is not an MLflow store: no experiment folder in it holds a meta.yaml. Name "
               "an mlflow.db file or an mlruns/ folder")
NOT_A_FILE = "{uri} is not an MLflow store: it is not a plain file (a pipe or a device)."
GIVE_STORE = ("run `{command} --tracking-uri PATH`, with PATH your MLflow folder (mlruns/) or "
              "mlflow.db.")  # never the --tracking-uri that was given: it named no store
TRACKING_SERVER = ("{uri} is a tracking server. judgekeeper reads a local MLflow store instead: "
                   "an mlflow.db file or an mlruns/ folder in your project.")


def _given_store(talk: Talk, path: Path, uri: str) -> tuple[Path, str, list, dict]:
    """--tracking-uri: the local MLflow store it names (mlflow.db, `sqlite:///...`, an
    mlruns/ folder or a `file:` address of one). A tracking server is not read."""
    from judgekeeper.readers.mlflow_store import folder_of

    text = str(uri)
    if not text.strip():
        raise StartError(NO_TRACKING_URI, GIVE_STORE, "--tracking-uri")
    if text.startswith(SERVERS):
        raise StartError(TRACKING_SERVER.format(uri=uri))
    if text.startswith("sqlite:///"):
        store = Path(text[len("sqlite:///"):])
    else:
        store = folder_of(text) or Path(text)
    if not store.exists():
        raise StartError(f"no MLflow store at {uri}", GIVE_STORE, "--tracking-uri")
    if store.is_dir() and not find.is_mlflow_folder(store):  # MLflow would read any folder
        raise StartError(NOT_A_STORE.format(uri=uri), GIVE_STORE, "--tracking-uri")
    if not store.is_dir() and not store.is_file():  # /dev/null, a pipe: MLflow would wait
        raise StartError(NOT_A_FILE.format(uri=uri), GIVE_STORE, "--tracking-uri")
    root = path.resolve() if path.is_dir() else path.resolve().parent
    store = store.resolve()
    rel = store.relative_to(root).as_posix() if store.is_relative_to(root) else str(store)
    talk.looking(root)
    return root, "mlflow", [find.Result("mlflow", store, rel)], {}


def _choose_store(talk: Talk, root: Path, stores: list, experiment: str | None,
                  prefer: str | None) -> list:
    """The MLflow store to read first, when the folder has several (mlflow.db and an
    mlruns/ folder, say): the last check's (`prefer`), the one MLFLOW_TRACKING_URI names,
    or the one that holds --experiment; else a question at a terminal, and without one the
    first (mlflow.db before a folder store, MLflow's own choice since 3.16; then the newest),
    naming how to read the other."""
    if len(stores) < 2:
        return stores

    def first(store):
        return [store, *[s for s in stores if s is not store]]

    named = find._tracking_store(root, os.environ.get("MLFLOW_TRACKING_URI"))
    for want in (root / prefer if prefer else None, named):
        hit = next((s for s in stores if want is not None and s.path == want.resolve()), None)
        if hit is not None:
            return first(hit)
    from judgekeeper.readers.mlflow_store import (
        StoreTooBig,
        experiments_with_traces,
        folder_store_allowed,
        quiet,
        store_damage,
        store_uri,
    )

    stores = sorted(stores, key=lambda s: (s.path.is_dir(), -s.date().timestamp()))
    with quiet():  # MLflow imported with its hint and usage tracking off
        has = _has("mlflow")
    if not has:  # the same screen as for one store: never a bare error
        raise _needs_extra(talk, "mlflow", _store_name(stores[0]))
    names = []
    for s in stores:
        uri = store_uri(s.path, say=talk.say)
        try:
            with _no_trash_left(s.path), quiet(), folder_store_allowed(uri, say=None), \
                    store_damage(uri):  # the folder setting is said when the store is read
                names.append(experiments_with_traces(uri))
        except StoreTooBig as e:
            raise usage_error(e) from None
    if experiment is not None:
        having = [s for s, n in zip(stores, names, strict=True) if experiment in n]
        if not having:
            raise _no_experiment(experiment, list(zip(stores, names, strict=True)))
        if len(having) == 1:
            return first(having[0])
        names = [n for s, n in zip(stores, names, strict=True) if s in having]
        stores = having
    shown = [f"{_store_name(s)} ({some(n, last=',') if n else 'no traces'})" for s, n in zip(
        stores, names, strict=True)]
    count = {2: "Two", 3: "Three"}.get(len(stores), str(len(stores)))
    title = f"{count} MLflow stores found: {_and(shown)}."
    if not _interactive() and not talk.asks_everything:
        talk.say(f"{title} Using {_store_name(stores[0])}.")
        others = [talk.command_at(s.rel) for s in stores[1:]]
        talk.say(f"For the other one: {others[0]}" if len(others) == 1
                 else f"For another one: {_or(others)}")
        return stores
    chosen = stores[talk.choose(f"{count} MLflow stores found:", shown, "", flag="PATH",
                                values=[s.rel for s in stores],
                                what="which MLflow store to read")]  # each said once: listed
    talk.remember("PATH", chosen.rel, f"(Next time: {talk.command_at(chosen.rel)})")
    return first(chosen)


# What `start` says after finding ---------------------------------------------------------

_plural = plural  # textio.plural


def _pass_mark_words(pm: dict) -> str:
    mark = f"{pm['mark']:g}"
    words = {">=": f"{mark} or more", ">": f"more than {mark}", "<=": f"{mark} or less",
             "<": f"less than {mark}"}
    return f"score {words[pm['op']]}" if pm.get("op") in words else f"score {mark}"


def pass_at(pm: dict) -> str:
    """"Pass at 0.6 or more": the pass mark, as the Read-from-your-file rows say it."""
    return "Pass at " + _pass_mark_words(pm).removeprefix("score ")


SENTENCE = re.compile(r"[.!?;:]")  # punctuation a grade word does not hold


def verdict_like(value) -> bool:
    """Whether a decision value looks like a grade word, so it may be shown: at most 3 words,
    under 30 characters, no sentence punctuation. Anything longer may be the judge's reason
    or an answer's text (a CSV quote that never closes puts them there)."""
    text = " ".join(str(value).split())
    return len(text) < 30 and len(text.split()) <= 3 and not SENTENCE.search(text)


def shown_value(value) -> str:
    """A decision value on one line; quoted when it holds a comma."""
    text = " ".join(str(value).split())
    return f'"{text}"' if "," in text else text


__all__ = ["Answer", "Found", "Pool", "StartError", "Talk", "build_pool", "find_judge"]

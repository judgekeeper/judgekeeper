"""`--labels [FILE]`: Pass/Fail labels people already have, used as their marks.

`--labels FILE` reads them from a CSV, TSV or JSONL file: an answer column (any name the
results reader takes: `output`, `answer`, `response`, ...), a label column (`label` or
`human_label`), and optionally the question (`input`, `question` or `query`) and an `id`. `--labels` alone uses the labels people gave that are already in the
results (start.Pool.humans). Asked for every time, never automatic.

A label counts only for an answer the LLM-as-a-judge graded Pass or Fail (the queue in
start.json), and for each repeat of it. A file's label finds its answer by id (with the same
answer text), else by the exact answer text (check's normalising: line endings, the space at
both ends, keys hidden, a spreadsheet's guard quote, accents written either way: Unicode NFC),
with the question when one is given (a question that finds none: by the answer text alone). Each label becomes one line of marks.jsonl
(marks.imported_line, "by": "file"); an answer that already has a mark keeps it. The words are
read as grades are (normalise.Normaliser), with the project's label map; a word the person
mapped to error is no decision, left out and counted; anything else stops before a line is
written.

Imported marks are checked against the page's: no coloured verdict until PAGE_MARKS page marks
in each of the LLM-as-a-judge's groups, or none left to mark there (still_needed); then, per
group, Fisher's exact test on the share marked Pass, imported against page marks, and a
warning when p < CHECK_LEVEL in either group (looks_off). Never a stop.
"""

from __future__ import annotations

import hashlib
import math
import os
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from judgekeeper import marks, textio
from judgekeeper.mapper import OUTPUT_WORDS, QUESTION_WORDS
from judgekeeper.normalise import ERROR, Normaliser, UnmappedValue, _numeric, parse_label_map
from judgekeeper.records import DEFAULT_NAME, derive_record_id
from judgekeeper.redact import scrub
from judgekeeper.textio import ANOTHER_DRIVE, from_here, is_link, path_arg, plural, runnable

IN_RESULTS = "\0results"  # --labels with no FILE (argparse's const): never a file's name
RESULTS_NAME = "your results"
ANSWER_COLUMNS = ("output", "answer")  # two of these in a file: which is meant can't be told
QUESTION_COLUMNS = ("input", "question")
ANSWER_NAMES = OUTPUT_WORDS  # the results reader's names, the first found taken
QUESTION_NAMES = QUESTION_WORDS  # never a prompt: it may hold a whole template
LABEL_COLUMNS = ("human_label", "label")  # start.HUMAN_COLUMNS
EXCEL = (".xlsx", ".xlsm", ".xls", ".xlsb", ".ods", ".numbers")
WORDS_SHOWN = 5
WORD_WIDTH = 40  # characters of a word shown
NO_MATCH, NOT_GRADED, MORE_THAN_ONE, BOTH = "no_match", "not_graded", "ambiguous", "both"
NO_QUESTION = "no_question"  # a label whose question no answer in the results has
NO_GRADE = "no_grade"  # a label in the results with no answer text: no graded line has its id
NO_DECISION = "no_decision"
NO_TEXT = derive_record_id(None, None)  # the id of a label with no answer text
BLANK = "blank"  # a row with an answer and an empty label cell
SKIPPED = (  # (reason, one, many): said in this order
    (NO_MATCH, "{n} doesn't match any answer in your results (the answer text must be the same)",
     "{n} don't match any answer in your results (the answer text must be the same)"),
    (NO_GRADE, "{n} label is for an answer that is not in your results",
     "{n} labels are for answers that are not in your results"),
    (NO_QUESTION, "{n} is for a question that is not in your results",
     "{n} are for questions that are not in your results"),
    (NOT_GRADED, "{n} is for an answer your LLM-as-a-judge didn't grade Pass or Fail",
     "{n} are for answers your LLM-as-a-judge didn't grade Pass or Fail"),
    (MORE_THAN_ONE, ("{n} matches more than one answer (add a question column to tell them "
                     "apart)"),
     "{n} match more than one answer (add a question column to tell them apart)"),
    (BOTH, "{n} is for an answer labelled both Pass and Fail",
     "{n} are for answers labelled both Pass and Fail"),
    (NO_DECISION, "{n} labelled no decision", "{n} labelled no decision"),
    (BLANK, "{n} is blank", "{n} are blank"))
WORDS_NEXT = "say what each one means, then run `{command}`."
WORD_MAP = '"WORD=pass,WORD=fail"'  # in its quotes: a placeholder (front._with_given_map)
ASSUMES = ("{k} of your marks came from {name}. The numbers assume those answers were picked at "
           "random and labelled without looking at your LLM-as-a-judge's grade.")
FOUND = "Found {n} in your results. To use them as your marks, run `{command}`."
# The check of imported marks against page marks (see the top)
PAGE_MARKS = 15  # page marks per group of the LLM-as-a-judge before a verdict, and the check
CHECK_LEVEL = 0.025  # 0.05 split over the two groups
GATE = "Mark at least {more} on the page to check the marks from {name}. Until then, it's too early to tell."
LOOKS_OFF = ("Your marks from {name} don't look like your marks on the page. Of the answers "
             "your LLM-as-a-judge {did}, you passed {x}% of those from {name} and {y}% of "
             "those you marked on the page. The numbers may be off.")
GROUP_DID = {"pass": "passed", "fail": "failed"}


class LabelsStop(Exception):
    """The labels can't be used as they are: `lines` say why; `next_step`, when there is one,
    is the Next: line. Nothing was written."""

    def __init__(self, lines: list[str], next_step: str | None = None):
        super().__init__(" ".join(lines))
        self.lines, self.next_step = lines, next_step


@dataclass(frozen=True)
class Label:
    """One label: its mark ("pass", "fail", or "error": a word the person mapped to no
    decision), and how it finds its answer: `key`, the answer id the results gave it (--labels
    alone), or a file's `id`, answer (`output`) and question (`input`)."""

    mark: str
    output: object = None
    input: object = None
    id: str | None = None
    key: str | None = None
    who: object = None  # Label Studio: the number it gives the person who labelled
    labeled_at: str | None = None  # Label Studio: when they did
    seconds: float | None = None  # Label Studio: how long they took
    annotation: int | None = None  # Label Studio: the number of the annotation
    # Label Studio: the labels of the same person this one replaced, oldest first, each
    # {"mark", "labeled_at", "seconds", "annotation"}
    earlier: tuple = ()
    # Label Studio, two or more people on one answer: what each said, (person, mark). A
    # `people_only` label is no mark: it only finds its answer, for how much people agree
    raters: tuple = ()
    people_only: bool = False


class Labels(list):
    """The labels read, and `notes`: what the file said about them (people who disagreed...),
    said once under Find."""

    def __init__(self, items=(), notes=None):
        super().__init__(items)
        self.notes = list(notes or [])


def _plain(command: Callable[..., str] | None) -> Callable[..., str]:
    return command or (lambda *extra: " ".join(("judgekeeper", *extra)))


def shown_name(source: str) -> str:
    """How a label's "from" is said: "your results", or the file's base name."""
    return RESULTS_NAME if source == marks.FROM_RESULTS else source


def names(sources) -> str:
    """"a.csv", "a.csv and b.csv", "a.csv, b.csv and c.csv"."""
    said = [shown_name(s) for s in sources]
    return said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"


def assumes_line(imported: dict | None) -> str | None:
    """The one line said wherever a result counts imported marks (marks.imported)."""
    if not imported or not imported.get("marks"):
        return None
    return ASSUMES.format(k=imported["marks"], name=names(imported.get("from") or ["a file"]))


def found_line(n: int, command: str) -> str:
    """The Find line when the results hold human labels and --labels was not given."""
    return FOUND.format(n=plural(n, "label", "labels"), command=command)


# The file ----------------------------------------------------------------------------------

def check_file(given: str, command: Callable[..., str] | None = None,
               command_in: Callable[..., str] | None = None) -> Path:
    """The labels file named `given`, before anything is found or written: a LabelsStop for a
    folder, an Excel file, a missing file, a link, or something that is not a file. The file
    is named by its base name, a folder from here; a Next line gives the path from here
    (textio.from_here). `command_in(folder, *extra)`: the command run on that folder."""
    from judgekeeper import find

    command = _plain(command)
    name = Path(given).name or given
    if not given.strip():
        raise LabelsStop([f"Give the labels file: {command('--labels', '<file>')}"])
    path = Path(given)
    try:
        folder = path.is_dir() and not is_link(path)
    except OSError:
        folder = False
    if folder:
        where = from_here(given, labels=False)
        lines = [(f"{name if where in ANOTHER_DRIVE else where} is a folder. Give the labels "
                  f"file instead: {command('--labels', '<file>')}")]
        if find.is_project(path) or _has_results(path):
            at = runnable(given, labels=False)  # `~/` outside the quotes; never %USERPROFILE%
            lines.append(f"To check that folder, put it first: "
                         f"{command_at(command, at, command_in)}")
        raise LabelsStop(lines)
    if path.suffix.lower() in EXCEL:
        csv_name = runnable(str(path.with_suffix(".csv")) if str(path.parent) != "."
                            else f"{path.stem}.csv", labels=True)
        raise LabelsStop([(f"judgekeeper can't read Excel files. Save {name} as CSV, then run "
                           f"`{command('--labels', csv_name)}`.")])
    if is_link(path):
        kind = "folder" if os.path.isdir(path) else "file"
        raise LabelsStop([(f"{name} is a link to another {kind}. judgekeeper does not read "
                           "labels through links. Give the file itself.")])
    if not path.exists():
        raise LabelsStop([(f"Can't find {name}. Check the name and folder, then run "
                           f"`{command('--labels', '<file>')}`.")])
    if not path.is_file():
        from judgekeeper.textio import not_a_file_message

        raise LabelsStop([not_a_file_message(path, "device or pipe")])
    return path


def command_at(command: Callable[..., str], folder: str,
               command_in: Callable[..., str] | None = None) -> str:
    """`judgekeeper [mark] FOLDER --labels <file>`: the folder as the project, where the
    command takes its path (`command_in`; without it, after the first word). `folder` is
    ready for the shell (textio.runnable)."""
    if command_in:
        return command_in(folder, "--labels", "<file>")
    words = command("--labels", "<file>").split(" ")
    return " ".join((words[0], folder, *words[1:]))


def _has_results(folder: Path) -> bool:
    from judgekeeper import find

    try:
        return any(find.search(folder).results.values())
    except (OSError, ValueError):
        return False


def _used(column) -> bool:
    """A column read_file may use: an id, question, answer or label."""
    return str(column).strip().lower() in (*ANSWER_NAMES, *QUESTION_NAMES, *LABEL_COLUMNS,
                                           "id")


def _column(columns, wanted: tuple[str, ...]) -> str | None:
    """The first column named one of `wanted`, case and the space at both ends ignored."""
    plain = {str(c).strip().lower(): c for c in reversed(list(columns))}
    return next((plain[w] for w in wanted if w in plain), None)


TWICE = "{file} has two {kind} columns ({a} and {b}). Keep one, then run `{command}`."


def _twice(path: Path, columns: list, command: Callable[..., str]) -> None:
    """A LabelsStop when two columns mean the same thing (`label` and `Label`, `output` and
    `answer`): which one is meant can't be told."""
    for kind, wanted in (("label", LABEL_COLUMNS), ("answer", ANSWER_COLUMNS),
                         ("question", QUESTION_COLUMNS), ("id", ("id",))):
        same = [c for c in columns if str(c).strip().lower() in wanted]
        if len(same) > 1:
            given = (runnable(str(path), labels=True) if str(path.parent) != "."
                     else path_arg(path.name))
            raise LabelsStop([TWICE.format(file=path.name, kind=kind, a=str(same[0]).strip(),
                                           b=str(same[1]).strip(),
                                           command=command("--labels", given))])


NEEDS = ("{file} needs an answer column (output or answer) and a label column (label or "
         "human_label).")


def read_file(path: Path, label_map: dict | None = None,
              mine: str | dict | None = None,
              command: Callable[..., str] | None = None,
              given: str | None = None, pool=None, metric: str | None = None) -> list[Label]:
    """The labels in the file at `path`. A LabelsStop when it can't be read as labels, lacks
    the columns, has two columns for the same thing (_twice; `command`: the command run),
    has no label in any cell, or holds a number or a word that isn't Pass or Fail
    (read_marks; `mine`: the person's own --label-map; `given`: the file as typed). A row with
    a blank label is kept with no mark (""), so the labels skipped add up (BLANK); one with no
    answer either is no label (an empty line). A JSONL file of records (`pool`, `metric`: the
    results' answers and the LLM-as-a-judge) is read as records: its labels name their answers
    by `target_id` (read_records_file)."""
    from judgekeeper import find

    if find.classify_file(path) == "label-studio":  # people's labels in Label Studio
        return read_label_studio_file(path, label_map, pool, metric, mine, command, given)
    if pool is not None and path.suffix.lower() in find.JSONL_SUFFIXES \
            and find.is_records(_first_columns(path)):
        return read_records_file(path, pool, metric, mine, command, given)
    from judgekeeper.table import MORE_CELLS, TableError, open_quote, read_kept, wide_row_hint
    from judgekeeper.table import written_header as header_of

    name = path.name
    if path.suffix.lower() not in find.TABLE_SUFFIXES:
        raise LabelsStop([(f"judgekeeper reads labels from a CSV, TSV or JSONL file; {name} is "
                           "none of these.")])
    again = f"Fix it, then run `{textio.program()}` again."  # the program as typed, as LINK
    try:
        line = open_quote(path) if path.suffix.lower() in (".csv", ".tsv") else None
        if line is not None:
            raise LabelsStop([f"{name} has a quote that never closes (line {line}). {again}"])
        wide = wide_row_hint(path)
        if wide is not None:  # the second row's answer and label would be lost
            raise LabelsStop([f"{name} {MORE_CELLS} (line {wide[0]}){wide[1]}. {again}"])
        rows = read_kept(path, _used)  # every row (the size question guards), its cells
        # used only: a big notes column is never held
    except TableError as e:
        raise LabelsStop([scrub(str(e))]) from None
    if not rows:
        raise LabelsStop([f"{name} has no labels."])
    columns = list(dict.fromkeys(c for row in rows for c in row))
    written = header_of(path) if path.suffix.lower() in (".csv", ".tsv") else []
    _twice(path, written or columns, _plain(command))  # as written: the same name twice too
    out_col, label_col = _column(columns, ANSWER_NAMES), _column(columns, LABEL_COLUMNS)
    if out_col is None or label_col is None:
        raise LabelsStop([NEEDS.format(file=name)])
    in_col, id_col = _column(columns, QUESTION_NAMES), _column(columns, ("id",))
    values = [row.get(label_col) for row in rows]
    read = read_marks(values, label_map, name, mine, given or path.name, command)
    if all(mark is None for mark in read):
        raise LabelsStop([f"Nothing added from {name}: every label cell is empty."])
    out = []
    for row, mark in zip(rows, read, strict=True):
        if mark is None:
            if not _blank(row.get(out_col)):  # skipped, and said so (_match)
                out.append(Label(mark="", output=None))
            continue
        given_id = row.get(id_col) if id_col else None
        out.append(Label(mark=mark, output=_scrubbed(row.get(out_col)),
                         input=_scrubbed(row.get(in_col)) if in_col else None,
                         id=None if _blank(given_id) else str(given_id)))
    return out


LS_QUESTIONS = ("{file} has more than one question with choices ({names}). judgekeeper uses "
                "the one named like the grade it checks, {metric}: rename one of them in your "
                "labeling setup, or export a project with one question.")


def read_label_studio_file(path: Path, label_map: dict | None, pool, metric: str | None,
                           mine: str | dict | None, command: Callable[..., str] | None,
                           given: str | None) -> Labels:
    """The people's labels in a Label Studio export (full JSON, JSON_MIN or CSV) as labels:
    each names its answer by the task's id (with the same answer text), else by its question
    and answer text (_match). With several questions, the one named like `metric`."""
    from judgekeeper.readers.label_studio import NeedsMetric, NoAnswerKey, read_label_studio
    from judgekeeper.records import HUMAN, RecordsError

    name = path.name
    try:
        try:
            records = read_label_studio(path)
        except NeedsMetric as e:
            if e.asked is not None or metric not in e.names:
                raise LabelsStop([LS_QUESTIONS.format(
                    file=name, names=", ".join(_word(n) for n in e.names),
                    metric=_word(metric or ""))]) from None
            records = read_label_studio(path, metric)
    except NoAnswerKey as e:
        raise LabelsStop([scrub(str(e)),
                          ("Name the answer `output`, `answer` or `response` in each task's "
                           "data, then run again.")]) from None
    except RecordsError as e:
        raise LabelsStop([scrub(str(e))]) from None
    people = [r for r in records if r.annotator_kind == HUMAN]
    if not people and not getattr(records, "ratings", None):
        raise LabelsStop([f"No labels in {name}.", *records.notes])
    rated = list(getattr(records, "ratings", ()))
    earlier = [e["word"] for r in people for e in r.metadata.get("earlier", ())]
    read = iter(read_marks([r.label for r in people] + earlier + [r.label for r in rated],
                           label_map, name, mine, given or name, command))
    marks_of = [next(read) for _ in people]
    then = {id(r): [_earlier(e, next(read)) for e in r.metadata.get("earlier", ())]
            for r in people}
    said = [next(read) for _ in rated]
    out = []
    for r, mark in zip(people, marks_of, strict=True):
        if mark is None:
            continue
        out.append(Label(mark=mark, output=_scrubbed(r.output), input=_scrubbed(r.input),
                         id=r.target_id, who=r.metadata.get("who"), labeled_at=r.created_at,
                         seconds=r.metadata.get("seconds"),
                         annotation=r.metadata.get("annotation"),
                         earlier=tuple(e for e in then[id(r)] if e)))
    by_task: dict[str, list] = {}
    for r, mark in zip(rated, said, strict=True):
        if mark in ("pass", "fail"):
            by_task.setdefault(r.target_id, []).append((r, mark))
    for task_id, given_by in by_task.items():
        first = given_by[0][0]
        out.append(Label(mark="", output=_scrubbed(first.output), input=_scrubbed(first.input),
                         id=task_id, people_only=True,
                         raters=tuple((r.metadata["who"], mark) for r, mark in given_by)))
    return Labels(out, records.notes)


def _earlier(e: dict, mark: str | None) -> dict | None:
    """A label a person replaced, as a Label keeps it; None for a word that is no Pass or Fail."""
    if mark not in ("pass", "fail"):
        return None
    return {"mark": mark, "labeled_at": e.get("at"), "seconds": e.get("seconds"),
            "annotation": e.get("annotation")}


def _first_columns(path: Path) -> list[str]:
    from judgekeeper import find

    try:
        return find.table_columns(path)
    except OSError:
        return []


def _scrubbed(value):
    """`value` with any key hidden, as the pool keeps its text (start_label._scrubbed)."""
    from judgekeeper.start_label import _scrubbed as scrubbed

    return scrubbed(value)


def _blank(value) -> bool:
    return value is None or isinstance(value, str) and not value.strip()


def _one_or_zero(value):
    """A number equal to 1 or 0 (`1.0`, `0.0`, as a spreadsheet or pandas writes them) as
    "1" or "0"; any other value as it is."""
    if isinstance(value, bool) or not _numeric(value):
        return value
    try:
        number = float(str(value).strip())
    except ValueError:
        return value
    return "1" if number == 1 else "0" if number == 0 else value


def read_marks(values: list, label_map: dict | None, name: str,
               mine: str | dict | None = None, given: str | None = None,
               command: Callable[..., str] | None = None) -> list[str | None]:
    """Each value as "pass" or "fail" (None when blank), read with `label_map` (the
    defaults: pass/fail, true/false, yes/no, correct/incorrect, right/wrong, 1/0, a number
    equal to 1 or 0 too), or "error"
    for a word the person's own map (`mine`, --label-map) says is no decision. A number (other
    than 1/0) or any other word: a LabelsStop that names up to WORDS_SHOWN of them and
    the command with --label-map, WORD in place of each (`given`: the labels file as typed,
    None for the labels in the results)."""
    norm = Normaliser(label_map=None)
    norm.label_map = {**norm.label_map, **(label_map or {})}
    no_decision = {k for k, v in parse_label_map(mine).items() if v == ERROR}
    out: list[str | None] = []
    numbers, words = [], []
    for value in values:
        if _blank(value):
            out.append(None)
            continue
        try:
            verdict = norm(_one_or_zero(value)).verdict
        except UnmappedValue:
            verdict = None
        if verdict in ("pass", "fail"):
            out.append(verdict)
            continue
        if verdict == ERROR and str(value).strip().lower() in no_decision:
            out.append(ERROR)
            continue
        out.append(None)
        if verdict is None and _numeric(value) and not isinstance(value, bool):
            numbers.append(value)
        else:
            words.append(value)
    if not numbers and not words:
        return out
    where = ("--labels",) if given is None else ("--labels", runnable(given, labels=True))
    say_what = WORDS_NEXT.format(command=_plain(command)(*where, "--label-map", WORD_MAP))
    if numbers:
        found = sorted({_word(n): float(n) for n in numbers}.items(), key=lambda kv: kv[1])
        shown = ", ".join(text for text, _ in found[:WORDS_SHOWN])
        raise LabelsStop([f"Labels must be Pass or Fail, or 1 and 0, not other numbers: {shown}."],
                         say_what)
    shown = ", ".join(sorted({_word(w) for w in words})[:WORDS_SHOWN])
    raise LabelsStop([f"Some labels in {name} aren't Pass or Fail: {shown}."], say_what)


def _word(value) -> str:
    text = " ".join(scrub(str(value)).split())
    return text if len(text) <= WORD_WIDTH else text[:WORD_WIDTH - 1] + "…"


# The labels in the results ---------------------------------------------------------------

def in_results(pool, metric: str | None = None, command: Callable[..., str] | None = None,
               mine: str | dict | None = None) -> list[Label]:
    """The human labels in the results (start.Pool.humans), one per answer and name: on an
    answer that has some named like the judge (`metric`), only those. A LabelsStop when there
    are none (or all are for another criterion: _elsewhere), or for a word that isn't Pass or
    Fail."""
    humans = list(pool.humans)
    if not humans and getattr(pool, "people", None):  # people who agree on no answer: numbers only
        return _read_humans(humans, pool, metric, RESULTS_NAME, mine, command)
    if not humans:
        if (line := _elsewhere(pool, metric)) is not None:
            raise LabelsStop([line])
        raise LabelsStop([("No Pass/Fail labels found in your results. To use labels from a "
                           f"file, run `{_plain(command)('--labels', '<file>')}`.")])
    return _read_humans(humans, pool, metric, RESULTS_NAME, mine, command)


def _read_humans(humans: list, pool, metric: str | None, name: str,
                 mine: str | dict | None, command: Callable[..., str] | None,
                 given: str | None = None) -> list[Label]:
    """`humans` ((answer id, value, name), as start.Pool.humans) as labels."""
    if metric is not None:
        named = {key for key, _, label_name in humans if label_name == metric}
        humans = [h for h in humans if h[0] not in named or h[2] == metric]
    info = {k: dict(v) for k, v in getattr(pool, "human_info", {}).items()}
    replaced = [(k, e) for k, v in info.items() for e in v.get("earlier", ())]
    rated = list(getattr(pool, "people", ()))
    read = iter(read_marks([value for _, value, _ in humans] + [e["word"] for _, e in replaced]
                           + [value for _, _, value in rated], pool.label_map, name, mine,
                           given, command))
    marks_of = [next(read) for _ in humans]
    then: dict[str, list] = {k: [] for k in info}
    for k, e in replaced:
        then[k].append(_earlier(e, next(read)))
    said = [next(read) for _ in rated]
    for k, v in info.items():
        if "earlier" in v:
            v["earlier"] = tuple(e for e in then[k] if e)
    out = [Label(mark=mark, key=key, **info.get(key, {}))
           for (key, _, _), mark in zip(humans, marks_of, strict=True) if mark is not None]
    by_answer: dict[str, list] = {}
    for (key, who, _), mark in zip(rated, said, strict=True):
        if mark in ("pass", "fail"):
            by_answer.setdefault(key, []).append((who, mark))
    out += [Label(mark="", key=key, people_only=True, raters=tuple(given_by))
            for key, given_by in by_answer.items()]
    return out


def _quoted(names) -> str:
    """"A", "A" and "B", "A", "B" and "C": the names, at most WORDS_SHOWN, then a count."""
    shown = [f'"{_word(name)}"' for name in sorted(names)]
    if len(shown) > WORDS_SHOWN:
        shown = [*shown[:WORDS_SHOWN], f"{len(shown) - WORDS_SHOWN} more"]
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"


def _elsewhere(pool, metric: str | None) -> str | None:
    """The line for labels that are not for the LLM-as-a-judge (exit 3): "Your 40 labels are
    for "Tone", but your LLM-as-a-judge grades "Safe wording", so none of them were added.";
    or, for labels with no name beside several named grades, that it can't tell which they
    are for. None when there are none, or the LLM-as-a-judge is not known."""
    counts = pool.elsewhere
    if not counts or metric is None:
        return None
    named = {name: k for name, k in counts.items() if name != DEFAULT_NAME}
    if named:
        n = sum(named.values())
        ending = "it was not added" if n == 1 else "none of them were added"
        return (f'Your {plural(n, "label", "labels")} {"is" if n == 1 else "are"} for '
                f'{_quoted(named)}, but your LLM-as-a-judge grades "{_word(metric)}", so '
                f"{ending}.")
    n = counts[DEFAULT_NAME]
    return (f'Your {plural(n, "label", "labels")} {"has" if n == 1 else "have"} no name, and '
            f"your LLM-as-a-judge grades {_quoted(pool.grade_names)}, so judgekeeper can't "
            f'tell which one {"it is" if n == 1 else "they are"} for. Give each label line '
            "the name of the grade it labels.")


def read_records_file(path: Path, pool, metric: str | None,
                      mine: str | dict | None = None,
                      command: Callable[..., str] | None = None,
                      given: str | None = None) -> list[Label]:
    """The labels in a records JSONL file (its HUMAN lines): each names its answer by
    `target_id` among the results' grades (start.Pool.by_target), or by its own question and
    answer when it holds them, as the results' labels do (start.build_pool). A LabelsStop when
    the file can't be read as records, or holds no label for the LLM-as-a-judge."""
    from judgekeeper import start
    from judgekeeper.records import HUMAN, RecordsError, read_records

    name = path.name
    try:
        records = read_records(path, cut_end_ok=True, bad_lines_ok=True)
    except start.UNREADABLE:
        raise LabelsStop([f"{name} could not be read as records."]) from None
    except RecordsError as e:
        raise LabelsStop([scrub(str(e))]) from None
    humans, elsewhere = [], {}
    for r in records:
        if r.annotator_kind != HUMAN:
            continue
        value = start._verdict_value(r, None)
        label_name = start.human_name(r.name, metric, pool.sole)
        if label_name is None:
            if not _blank(value):
                elsewhere[r.name] = elsewhere.get(r.name, 0) + 1
        elif start.text_free(r):
            keys = pool.by_target.get(str(r.target_id), ())
            humans.append((next(iter(keys)) if len(keys) == 1 else start.NO_TEXT_ID, value,
                           label_name))
        else:
            humans.append((derive_record_id(r.input, r.output, r.trajectory), value, label_name))
    if not humans:
        found = SimpleNamespace(elsewhere=elsewhere, grade_names=pool.grade_names)
        raise LabelsStop([_elsewhere(found, metric) or f"{name} has no labels."])
    return _read_humans(humans, pool, metric, name, mine, command, given)


# Matching ---------------------------------------------------------------------------------

@dataclass
class Plan:
    """What the labels give: {answer id: mark} in queue order, and the labels left out by
    reason (SKIPPED)."""

    marks: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    info: dict[str, dict] = field(default_factory=dict)  # answer id: who, labeled_at, ...
    # what each person said on an answer two or more people labelled: (answer id, person, mark)
    ratings: list[tuple[str, object, str]] = field(default_factory=list)

    def skip(self, reason: str, n: int = 1) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + n


def _nfc(value):
    """`value` with its accents written one way (Unicode NFC), to match by: text from a Mac
    tool may write é as e and an accent. Only for matching; the text kept is as it was."""
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, dict):
        return {k: _nfc(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_nfc(v) for v in value]
    return value


def _base(answer_id: str) -> str:
    """An answer's id without its repeat number (start.build_pool's `key#n`)."""
    head, _, n = answer_id.rpartition("#")
    return head if head and n.isdigit() else answer_id


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def left_kept(left: dict, kept: dict | None = None) -> dict:
    """The answers the judge gave no clear grade (start.Pool.left), as start.json keeps them
    with the pool, added to `kept`: their ids, and a short hash of each answer's text
    (check._text). Later results (a regrade of the marked answers) may not hold them."""
    from judgekeeper.check import _text

    kept = kept if isinstance(kept, dict) else {}
    ids = {i for i in kept.get("ids") or [] if isinstance(i, str)} | set(left)
    texts = {t for t in kept.get("texts") or [] if isinstance(t, str)} | {
        _digest(_text(_nfc(r.output))) for _, r in left.values()}
    return {"ids": sorted(ids), "texts": sorted(texts)}


def match(found_labels: list[Label], pool_rows: dict, queue: list[dict],
          left: dict | None = None, kept: dict | None = None) -> Plan:
    """Which answers of the queue the labels are for (_match), each text made ready for
    matching once (check.texts_once)."""
    from judgekeeper.check import texts_once

    with texts_once():
        return _match(found_labels, pool_rows, queue, left, kept)


def _match(found_labels: list[Label], pool_rows: dict, queue: list[dict],
           left: dict | None = None, kept: dict | None = None) -> Plan:
    """Which answers of the queue (`pool_rows`: pool.jsonl by id) the labels are for. `left`:
    the answers the judge gave no clear grade (start.Pool.left: id -> (kind, record)), and
    `kept` those start.json keeps (left_kept), to tell them from answers not in the
    results."""
    from judgekeeper.check import _candidates, _index, _text

    order = [q["id"] for q in queue if q["id"] in pool_rows]
    answers = [SimpleNamespace(id=i, input=_nfc(pool_rows[i].get("input")),
                               output=_nfc(pool_rows[i].get("output"))) for i in order]
    by_base: dict[str, list] = {}
    by_text: dict[str, list] = {}
    for a in answers:
        by_base.setdefault(_base(a.id), []).append(a)
        by_text.setdefault(_text(a.output), []).append(a)
    by_id = {_nfc(k): v for k, v in by_base.items()}
    index = _index(answers)
    left = left_kept(left or {}, kept)
    left_keys, left_text = set(left["ids"]), set(left["texts"])

    wanted: dict[str, set[str]] = {}
    targets_of: list[tuple[Label, list[str]]] = []
    plan = Plan()
    for label in found_labels:
        hits: list = []
        quiet = label.people_only  # finds its answer, and is no mark: nothing it skips is said

        def skip(reason: str, quiet=quiet) -> None:
            if not quiet:
                plan.skip(reason)

        if label.mark == ERROR:  # no decision, by the person's map
            plan.skip(NO_DECISION)
            continue
        if not label.mark and not quiet:  # a blank label cell (read_file)
            plan.skip(BLANK)
            continue
        if label.key is not None:  # from the results: its answer's own id
            hits = by_base.get(label.key, [])
            if not hits:
                skip(NOT_GRADED if label.key in left_keys
                     else NO_GRADE if label.key == NO_TEXT else NO_MATCH)
                continue
        else:
            output, question = _nfc(label.output), _nfc(label.input)
            text = _text(output)
            if label.id is not None:
                from judgekeeper.table import sheet_id

                hits = [a for a in by_id.get(_nfc(sheet_id(label.id)), [])
                        if not text or _text(a.output) == text]  # an empty cell: not given
            if not hits and not _blank(question):
                hits = _candidates(index, {"input": question, "output": output})
            if not hits:  # no question, or one that finds no answer: by the text alone
                hits = by_text.get(text, []) if text else []
                if len({_text(a.input) for a in hits}) > 1:
                    # a question that is none of theirs, and the same words in an answer the
                    # judge never graded: it is that answer's label
                    ungraded = not _blank(question) and _digest(text) in left_text
                    asked = _text(question) if not _blank(question) else None
                    unknown = asked is not None and asked not in {_text(a.input) for a in answers}
                    skip(NOT_GRADED if ungraded else NO_QUESTION if unknown
                         else MORE_THAN_ONE)
                    continue
            if not hits:
                skip(NOT_GRADED if text and _digest(text) in left_text else NO_MATCH)
                continue
        ids = list(dict.fromkeys(a.id for a in hits))
        if quiet:
            plan.ratings += [(i, who, mark) for i in ids for who, mark in label.raters]
            continue
        targets_of.append((label, ids))
        for i in ids:
            wanted.setdefault(i, set()).add(label.mark)
    both = {i for i, m in wanted.items() if len(m) > 1}
    for label, ids in targets_of:
        if both & set(ids):
            plan.skip(BOTH)
    plan.marks = {i: next(iter(wanted[i])) for i in order if i in wanted and i not in both}
    for label, ids in targets_of:
        given = {k: v for k, v in (("who", label.who), ("labeled_at", label.labeled_at),
                                   ("seconds", label.seconds), ("annotation", label.annotation),
                                   ("earlier", label.earlier or None)) if v is not None}
        for i in ids:
            if given and i in plan.marks:
                plan.info.setdefault(i, given)
    return plan


# Writing ----------------------------------------------------------------------------------

@dataclass
class Added:
    marks: int = 0
    passed: int = 0
    failed: int = 0
    kept: int = 0  # answers whose earlier, different mark was kept
    same: int = 0  # answers already marked as the label says


def add(ws, plan: Plan, source: str, by: str = marks.BY_FILE) -> Added:
    """The plan's marks as lines of marks.jsonl (one import, one sitting), only for answers
    with no mark that counts; an answer marked otherwise keeps its mark (counted in `kept`)."""
    from judgekeeper.start_label import begin_marks

    groups = {q["id"]: q["group"] for q in ws.data()["queue"]}
    if not ws.marks.is_file():
        begin_marks(ws)
    have = marks.read(ws.marks).counted()
    sitting = marks.new_import()
    lines, out = [], Added()
    for answer_id, mark in plan.marks.items():
        if answer_id in have:
            out.kept += have[answer_id] != mark
            out.same += have[answer_id] == mark
            continue
        info = dict(plan.info.get(answer_id, {}))
        before = None
        for e in info.pop("earlier", ()):  # a label the person replaced stays, in the line before
            lines.append(marks.imported_line(
                answer_id, e["mark"], groups.get(answer_id), sitting, source, by,
                who=info.get("who"), labeled_at=e["labeled_at"], seconds=e["seconds"],
                annotation=e["annotation"], supersedes=before))
            before = e["annotation"]
        lines.append(marks.imported_line(answer_id, mark, groups.get(answer_id), sitting,
                                         source, by, supersedes=before, **info))
        out.marks += 1
        out.passed += mark == "pass"
        out.failed += mark == "fail"
    marks.append_all(ws.marks, lines)
    return out


def keep_set(ws, plan: Plan, rows: dict, source: str) -> None:
    """Keep in marks.jsonl's header a hash of the label set an import brought (anchors'
    canonical hashing over each answer's input, output and label), under the file's name:
    a later export of the same labels is told by it."""
    from judgekeeper import anchors

    items = [{"id": i, "input": rows[i].get("input"), "output": rows[i].get("output"),
              "human_label": mark} for i, mark in plan.marks.items() if i in rows]
    if not items:
        return
    manifest = anchors.build_manifest(items)
    marks.update_header(ws.marks, "label_sets", {source: {
        "labels": manifest["item_count"], "distribution": manifest["label_distribution"],
        "sha256": manifest["sha256"]}})


def said(added: Added, plan: Plan, source: str) -> list[str]:
    """What the import says: the marks added, the labels skipped and why, and the earlier
    marks kept. Indented lines start with two spaces."""
    name = shown_name(source)
    if not added.marks and not added.kept and added.same:  # "Added 0 marks" would say nothing
        out = [f"Nothing new: the labels in {name} are already your marks."]
    elif not added.marks and added.kept:  # nor here: the Kept line says it
        out = []
    else:
        out = [(f"Added {plural(added.marks, 'mark', 'marks')} from {name} ({added.passed} "
                f"Pass, {added.failed} Fail).")]
    out += skipped_lines(plan)
    if added.kept:
        out.append(f"Kept your earlier mark on {plural(added.kept, 'answer', 'answers')} that "
                   f"{name} labels differently.")
    return out


def skipped_lines(plan: Plan) -> list[str]:
    """"Skipped N labels:" and a line per reason (SKIPPED), indented by two spaces."""
    n = sum(plan.skipped.values())
    if not n:
        return []
    out = [f"Skipped {plural(n, 'label', 'labels')}:"]
    for reason, one, many in SKIPPED:
        k = plan.skipped.get(reason, 0)
        if k:
            out.append("  " + (one if k == 1 else many).format(n=k))
    return out


def nothing_added(plan: Plan, source: str) -> LabelsStop | None:
    """The stop when the plan marks no answer: "No labels ... match" only when every label left
    out doesn't match; else "Nothing added" and why each was left out."""
    if plan.marks:
        return None
    if set(plan.skipped) - {BLANK} <= {NO_MATCH}:  # a blank one tells nothing
        return LabelsStop([(f"No labels in {shown_name(source)} match your results. Check that "
                            "the answer text is the same, word for word.")])
    return LabelsStop([f"Nothing added from {shown_name(source)}.", *skipped_lines(plan)])


# Imported marks against page marks -----------------------------------------------------------

def by_group(m: marks.Marks, ids, groups: dict[str, str]) -> dict:
    """{group: {"file": [Pass, Fail], "page": [Pass, Fail]}}: the marks that count among `ids`,
    per group of the LLM-as-a-judge (`groups`: answer id to its group), by how each was made
    (its last line: an imported answer marked again on the page is a page mark)."""
    out = {g: {"file": [0, 0], "page": [0, 0]} for g in ("pass", "fail")}
    for i, mark in m.counted().items():
        g = groups.get(i)
        if (ids is not None and i not in ids) or g not in out:
            continue
        by = "file" if m.last[i].get("by") in marks.IMPORTED_BY else "page"
        out[g][by][0 if mark == "pass" else 1] += 1
    return out


def still_needed(page: dict[str, int], left: dict[str, int]) -> int:
    """How many more page marks a coloured verdict needs: per group, up to PAGE_MARKS, never
    more than the answers left to mark there (none left: nothing needed)."""
    return sum(min(max(PAGE_MARKS - page.get(g, 0), 0), left.get(g, 0)) for g in ("pass", "fail"))


def gate_line(n: int, imported: dict | None) -> str | None:
    if not n or not imported:
        return None
    more = f"{n} more answer{'' if n == 1 else 's'}"
    return GATE.format(more=more, name=names(imported.get("from") or ["a file"]))


def fisher_p(a: int, b: int, c: int, d: int) -> float:
    """Fisher's exact test, two-sided, on the table [[a, b], [c, d]]: the chance of a table
    with the same margins at most as likely as this one."""
    row, col, n = a + b, a + c, a + b + c + d
    if not row or not col or row == n or col == n:
        return 1.0

    def chance(x: int) -> float:
        return math.comb(col, x) * math.comb(n - col, row - x) / math.comb(n, row)

    seen = chance(a)
    return min(1.0, sum(p for x in range(max(0, row + col - n), min(row, col) + 1)
                        if (p := chance(x)) <= seen * (1 + 1e-7)))


def looks_off(counts: dict) -> dict | None:
    """The group where imported and page marks differ most ({"group", "file": % marked Pass of
    the imported, "page": of the page marks}) when p < CHECK_LEVEL there; None otherwise, or
    while a group has under PAGE_MARKS page marks."""
    if any(sum(counts[g]["page"]) < PAGE_MARKS for g in ("pass", "fail")):
        return None
    found = None
    for g in ("pass", "fail"):
        (fp, ff), (pp, pf) = counts[g]["file"], counts[g]["page"]
        p = fisher_p(fp, ff, pp, pf)
        if p < CHECK_LEVEL and (found is None or p < found[0]):
            found = (p, {"group": g, "file": int(textio.percent(fp / (fp + ff))[:-1]),
                         "page": int(textio.percent(pp / (pp + pf))[:-1])})
    return found and found[1]


def looks_off_line(off: dict | None, imported: dict | None) -> str | None:
    if not off or not imported:
        return None
    name = names(imported.get("from") or ["a file"])
    return LOOKS_OFF.format(name=name, did=GROUP_DID[off["group"]], x=off["file"],
                            y=off["page"])

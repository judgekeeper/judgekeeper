"""Find the eval tool a project uses and the results it saved. Standard library only.

`search(root)` looks in one folder and nowhere else: never the home folder, never a tool's
own database. It reads only the environment variables that say where a tool saves results
(DEEPEVAL_RESULTS_FOLDER, INSPECT_LOG_DIR, MLFLOW_TRACKING_URI), and only when they point
inside the folder. The `.env` files and promptfoo configs it finds are read for one thing:
the credentials in them are hidden from then on (keys.hide_keys).

It skips hidden folders except `.deepeval` and `.judgekeeper/records/` (where `record()`
writes), never follows a link, looks in the known places first and then walks four folders
deep, and stops after MAX_FILES files or MAX_SECONDS seconds and says so. A file is read only
far enough to tell whether it holds results; a table, whole (table.problem), and one that
can't be read is left out and said in one note. Only regular files are read: a named pipe
named like results is skipped. A folder below that is a project of its own is not walked: its
results are its own (`nested`). Nothing is written.
"""

from __future__ import annotations

import csv
import io
import itertools
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from judgekeeper import keys, recorder, textio

TOOLS = ("records", "promptfoo", "deepeval", "inspect", "mlflow", "label-studio", "table")
NAMES = {"records": "judgekeeper.record()", "promptfoo": "promptfoo", "deepeval": "DeepEval",
         "inspect": "Inspect AI", "mlflow": "MLflow", "label-studio": "Label Studio",
         "table": "a CSV, TSV or JSONL file"}
EXTRAS = {"inspect": "inspect", "mlflow": "mlflow"}

MAX_FILES = 5000
MAX_SECONDS = 2
MAX_DEPTH = 4
MAX_BESIDE = 200  # files looked at beside the results file (other_names_beside)
MAX_JSON = 200
# Folders named like results: walked before the others in each folder, so the limits above
# are spent on them first (a data/ folder of JSON documents never hides evals/results.json)
RESULT_FOLDERS = frozenset({"evals", "runs", "results", "logs", "outputs", ".deepeval",
                            "mlruns"})
HEAD_BYTES = 64 * 1024
MAX_BYTES = 200 * 1000 * 1000
# A table found in a folder is read whole to check it only up to this size: one of 10 MB takes
# under half a second, however many cells it has. A bigger one is checked when it is read.
CHECK_BYTES = 10 * 1000 * 1000
TABLE_DEPTH = 2
DEEPER = 4  # nothing found: folders further down where results-like files are named

SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "site-packages",
                       "dist-packages", "__pycache__", ".judgekeeper"})
HIDDEN_KEPT = ".deepeval"
RECORDS_DIR = Path(".judgekeeper") / "records"  # where judgekeeper.record() writes
PROMPTFOO_CONFIGS = ("promptfooconfig.yaml", "promptfooconfig.yml", "promptfooconfig.json")
# DeepEval's hidden copies of its newest run, rewritten on every run: the full run, and the
# run under a "testRunData" key (deepeval/test_run/test_run.py, DeepEval 4.2).
DEEPEVAL_COPIES = (".latest_run_full.json", ".latest_test_run.json")
# A run DeepEval saved in its results folder: test_run_<date>_<time>.json, or before 3.9.9
# only <date>_<time>, with no .json (read when its content is a DeepEval run)
DEEPEVAL_RUN = re.compile(r"(?:test_run_)?(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?:\.json)?")
VERDICT_COLUMNS = ("verdict", "judge_verdict", "judge")
JSONL_SUFFIXES = (".jsonl", ".ndjson")  # one JSON object per line, under either name
AGENT_RUN_KEYS = frozenset({"id", "steps"})  # a line of agent runs (judgekeeper steps)
TABLE_SUFFIXES = (".csv", ".tsv", *JSONL_SUFFIXES)
RESULTS_VARS = {"deepeval": "DEEPEVAL_RESULTS_FOLDER", "inspect": "INSPECT_LOG_DIR"}
ENV_SIGNS = frozenset(RESULTS_VARS.values())  # a sign named after the variable that set it
INSPECT_SKIP = "logs.json"  # Inspect's listing of a log folder, not a log
INSPECT_MANIFESTS = (INSPECT_SKIP, "eval-set.json")  # Inspect's own files next to logs
DEEPEVAL_TEMP = ".temp_test_run_data.json"  # DeepEval's file while a run goes on, not results

_DEPENDENCY = {"deepeval": re.compile(r"(?<![\w-])deepeval(?![\w-])", re.IGNORECASE),
               "inspect": re.compile(r"(?<![\w-])inspect[-_]ai(?![\w-])", re.IGNORECASE)}
_CREATED = re.compile(rb'"created"\s*:\s*"([^"]{10,40})"')


def _clock() -> float:
    return time.monotonic()


def megabytes(size: int) -> str:
    return f"{size / 1_000_000:,.0f} MB"


@dataclass
class Result:
    """One saved results file (or an MLflow store) found in the folder."""

    tool: str
    path: Path
    rel: str  # the path inside the folder, with forward slashes, for showing
    size: int = 0
    _date: datetime | None = field(default=None, repr=False, compare=False)

    @property
    def too_big(self) -> bool:
        return self.tool != "mlflow" and self.size > MAX_BYTES

    def too_big_message(self, run: str) -> str:
        """Its size, and `run`: the words that run the command reading it anyway (and where)."""
        return f"{self.rel} is {megabytes(self.size)}. To read it anyway, {run}."

    def run_date(self) -> datetime | None:
        """The tool's own date for the results, when the file has one."""
        return _made_at(self)

    def date(self) -> datetime:
        """When the results were made: the tool's own date when the file has one, else the
        file's modified time. Always with a time zone."""
        if self._date is None:
            self._date = _made_at(self) or file_time(self.path.stat().st_mtime)
        return self._date


def local(moment: datetime) -> datetime:
    """`moment` in this computer's time zone (one with no zone is local time already). On
    Windows, local time near or before 1970 is unknown (localtime() takes no time before 1970,
    and Python looks a day back), and asking raises OSError: then it stays in UTC."""
    try:
        return moment.astimezone()
    except (OSError, OverflowError, ValueError):
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def file_time(stamp: float) -> datetime:
    """A time stamp (a file's modified time, say) as a local time: see local. One past what
    datetime holds is 1970."""
    try:
        moment = datetime.fromtimestamp(stamp, UTC)
    except (OSError, OverflowError, ValueError):
        moment = datetime.fromtimestamp(0, UTC)
    return local(moment)


@dataclass
class Search:
    root: Path
    results: dict[str, list[Result]] = field(default_factory=dict)
    signs: dict[str, list[str]] = field(default_factory=dict)  # tool -> configs, folders
    stopped: str | None = None  # why the walk stopped early, as a sentence
    notes: list[str] = field(default_factory=list)
    unreadable: list[tuple[str, str]] = field(default_factory=list)  # results-like: (rel, how)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # results-like, not looked in
    nested: list[Path] = field(default_factory=list)  # projects of their own, not walked
    judge_only: list[str] = field(default_factory=list)  # tables of verdicts with no answer text
    no_question: list[str] = field(default_factory=list)  # verdicts and answers, no question
    # (rel, why, path, size): left out when something else is found, else read and named
    bad_tables: list[tuple[str, str, Path, int]] = field(default_factory=list)
    # (path, size): answers with no grade (is_answers_table), read only when nothing else is
    answers_only: list[tuple[Path, int]] = field(default_factory=list)
    answers_read: bool = False  # those answers are the results: nothing else is anywhere
    json_left: int = 0  # JSON files past MAX_JSON, never looked into
    # (rel, columns): answers under other column names, no grade (other_answers): named only
    other_columns: list[tuple[str, list[str]]] = field(default_factory=list)
    # JSONL files of agent runs (`id` and `steps`, AGENT_RUN_KEYS): named only, for `steps`
    agent_runs: list[Path] = field(default_factory=list)
    # NEWEST_RUN note -> (the older run it names, the words it was made of)
    older_runs: dict[str, tuple[Path, dict[str, str]]] = field(default_factory=dict)

    def readable(self, tool: str) -> list[Result]:
        return [r for r in self.results.get(tool, []) if not r.too_big]

    def too_big(self) -> list[Result]:
        """The results over MAX_BYTES, never one in a project below (owner): only named."""
        return [r for rs in self.results.values() for r in rs
                if r.too_big and owner(r.path, self.root) is None]


# Reading as little as possible --------------------------------------------------------------

def _head(path: Path) -> bytes:
    with open(path, "rb") as f:
        return f.read(HEAD_BYTES)


_RESULTS_WORDS = re.compile(r"result|output|eval|judg|score|verdict", re.IGNORECASE)


def _results_like(path: Path) -> bool:
    """A file judgekeeper would read if it could: one whose name says results, or an
    Inspect .eval log (named by its date and task). Never Inspect's manifests."""
    suffix = path.suffix.lower()
    if suffix == ".eval":
        return True
    if path.name in INSPECT_MANIFESTS:
        return False
    return ((suffix == ".json" or suffix in TABLE_SUFFIXES)
            and bool(_RESULTS_WORDS.search(path.stem)))


# A Label Studio export: a list of tasks, each with `data` and its annotations or predictions
_LS_LIST = re.compile(r'\[\s*\{')
_LS_DATA = re.compile(r'"data"\s*:\s*\{')
_LS_RESULTS = re.compile(r'"(?:annotations|predictions)"\s*:\s*\[')
_LS_FLAT = re.compile(r'"annotator"\s*:')  # a JSON_MIN export: a row per annotation
_LS_FLAT_ID = re.compile(r'"annotation_id"\s*:')


def _label_studio_columns(columns) -> bool:
    """The columns of a Label Studio CSV export: an `annotator` and an `annotation_id`."""
    from judgekeeper.readers.label_studio import is_flat_columns

    return is_flat_columns(columns)


SNIFF_BYTES = 16 * 1024 * 1024  # how far into an export its first task's `data` is looked for
SNIFF_CHUNK = 64 * 1024
_LS_DATA_BYTES = re.compile(rb'"data"\s*:\s*\{')


def _json_head(path: Path) -> bytes:
    """The head of a JSON file, read on when it looks like a Label Studio export whose first
    task has not shown its `data` yet: Label Studio writes `annotations` before `data`, and with
    many people on a task `data` starts far into the file. Read on in chunks to the first
    `data` key, at most SNIFF_BYTES, never the whole file at once."""
    head = _head(path)
    text = head.decode("utf-8", errors="replace").lstrip("﻿ \t\r\n")
    if not (text.startswith("[") and _LS_LIST.match(text) and not _LS_DATA.search(text)
            and (_LS_RESULTS.search(text) or '"total_annotations"' in text)):
        return head
    out = bytearray(head)
    with open(path, "rb") as f:
        f.seek(len(head))
        while len(out) < SNIFF_BYTES:
            chunk = f.read(SNIFF_CHUNK)
            if not chunk:
                break
            start = max(len(out) - 64, 0)  # a key cut between two chunks
            out += chunk
            if _LS_DATA_BYTES.search(out, start):
                break
    return bytes(out)


def sniff_file(path: Path) -> str | None:
    """sniff_json of the head of the JSON file `path` (_json_head)."""
    return sniff_json(_json_head(path))


def sniff_json(head: bytes) -> str | None:
    """The tool that wrote a JSON file, from its first bytes, or None."""
    text = head.decode("utf-8", errors="replace").lstrip("﻿ \t\r\n")
    if text.startswith("["):
        if not _LS_LIST.match(text):
            return None
        full = _LS_DATA.search(text) and _LS_RESULTS.search(text)
        flat = _LS_FLAT.search(text) and _LS_FLAT_ID.search(text)
        return "label-studio" if full or flat else None
    if not text.startswith("{"):
        return None
    # Inspect first: its logs also have a "results" object (the scores) and "stats". An "eval"
    # that is not an object is still Inspect's, damaged, and its reader says so.
    if (re.search(r'"eval"\s*:', text) and re.search(r'"(status|samples)"\s*:', text)
            and not re.search(r'"(evalId|promptfooVersion)"\s*:', text)):
        return "inspect"
    if re.search(r'"results"\s*:\s*\{\s*"table"\s*:\s*\{\s*"head"\s*:', text):
        return PROMPTFOO_TABLE  # the table output inside a results object
    if re.search(r'"results"\s*:\s*\{', text) and re.search(
            r'"(evalId|promptfooVersion|prompts|stats)"\s*:', text):
        return "promptfoo"
    if re.search(r'"results"\s*:', text) and re.search(r'"(evalId|promptfooVersion)"\s*:', text):
        return "promptfoo"  # of the wrong shape: its reader says what is wrong
    if re.search(r'"(testCases|conversationalTestCases|testRunData)"\s*:', text):
        return "deepeval"
    if re.match(r'\{\s*"head"\s*:\s*\{', text) and re.search(r'"body"\s*:\s*\[', text):
        return PROMPTFOO_TABLE
    return None


PROMPTFOO_TABLE = "promptfoo-table"  # `promptfoo eval -o table.json`: no judge's decisions
TABLE_OUTPUT = "is promptfoo's table output, which doesn't keep the LLM-as-a-judge's own decisions"


def table_columns(path: Path) -> list[str]:
    """The column names of a CSV, TSV or JSONL file, from its first line only, judgekeeper's
    own written as it knows them (table.column_name: "Input " is input)."""
    from judgekeeper.table import _delimiter, column_name

    text = _head(path).decode("utf-8", errors="replace").removeprefix("﻿")
    first = re.split(r"\r\n|\r|\n", text, maxsplit=1)[0]  # a CR-only file too
    if path.suffix.lower() in JSONL_SUFFIXES and "\n" not in text:  # a first line over HEAD_BYTES
        with path.open("rb") as f:
            first = f.readline(MAX_BYTES).decode("utf-8", errors="replace")
        first = first.removeprefix("﻿").rstrip("\r\n")
    if path.suffix.lower() in JSONL_SUFFIXES:
        try:
            row = json.loads(first)
        except (ValueError, RecursionError):  # nested too deep: not a table, skipped
            return []
        return [column_name(c) for c in row] if isinstance(row, dict) else []
    try:
        return [column_name(c) for c in next(csv.reader(
            io.StringIO(first), delimiter=_delimiter(first, path.suffix.lower())), [])]
    except csv.Error:
        return []


def table_problem(path: Path, size: int, columns) -> str | None:
    """Why the table at `path` can't be read, or None: too many `columns` (its header), or
    table.problem when it is CHECK_BYTES or smaller."""
    from judgekeeper import table

    if len(columns) > table.MAX_COLUMNS:
        return f"has {len(columns):,} columns (judgekeeper reads up to {table.MAX_COLUMNS:,})"
    return None if size > CHECK_BYTES else table.problem(path)


def grade_columns(columns) -> list[str]:
    """A table's verdict columns; with none, its score column (read with --pass-if)."""
    verdicts = [c for c in VERDICT_COLUMNS if c in columns]
    return verdicts or (["score"] if "score" in columns else [])


def is_table(columns) -> bool:
    columns = set(columns)
    outputs = "output" in columns or {"output_a", "output_b"} <= columns
    return "input" in columns and outputs and bool(grade_columns(columns))


LABEL_COLUMNS = ("human_label", "label")  # start.HUMAN_COLUMNS: a person's labels


def answers_only(path: Path) -> bool:
    """Whether the table at `path` holds answers with no grade: its header is an answers
    table (is_answers_table), and in its first rows (mapper.SAMPLE_UNITS) no other part reads
    as an LLM-as-a-judge's verdict (mapper.guess: a correctness column of pass and fail, or
    scores nested in a JSONL line, are an own format's verdicts)."""
    from judgekeeper import mapper

    if not is_answers_table(table_columns(path)):
        return False
    try:
        mapper.guess(_first_units(path, mapper.SAMPLE_UNITS))
    except mapper.MapError as e:
        return str(e) == mapper.NO_VERDICTS
    return False


def other_names_beside(read: Path, limit: int = 3) -> list[tuple[str, list[str], bool]]:
    """The tables in the folder of the results file `read`, newer than it, that hold answers
    under other column names (a question column and an answer column, own_format's words): at
    most `limit`, newest first, as (name, columns, whether they have grades). judgekeeper
    reads none of them as results; a grade is as mapper.guess finds one. A table it does
    read, a file in a folder below and a table with no question or no answer are left out."""
    from judgekeeper import mapper, own_format

    read = Path(read)
    try:
        since = read.stat().st_mtime
        entries = sorted(os.scandir(read.parent), key=lambda e: e.name)[:MAX_BESIDE]
    except OSError:
        return []
    newer = []
    for entry in entries:
        path = Path(entry.path)
        if entry.name.startswith(".") or path == read or kind(entry) != FILE \
                or path.suffix.lower() not in TABLE_SUFFIXES:
            continue
        try:
            changed = entry.stat(follow_symlinks=False).st_mtime
        except OSError:
            continue
        if changed > since:
            newer.append((changed, path))
    out = []
    for _, path in sorted(newer, key=lambda x: x[0], reverse=True):
        try:
            columns = table_columns(path)
            if is_table(columns) or is_answers_table(columns) or is_records(columns) or \
                    not all(any(mapper._is(c, words) for c in columns)
                            for words in (own_format.INPUT_WORDS, own_format.OUTPUT_WORDS)):
                continue
            try:
                mapper.guess(_first_units(path, mapper.SAMPLE_UNITS))
                graded = True
            except mapper.MapError as e:
                if str(e) != mapper.NO_VERDICTS:
                    continue
                graded = False
        except (OSError, ValueError, RecursionError):
            continue
        out.append((path.name, columns, graded))
        if len(out) == limit:
            break
    return out


def other_answers(path: Path) -> bool:
    """Whether the table at `path` holds answers under other column names and no grade: a
    column named as a question and one named as an answer (own_format's words: question and
    answer, prompt and reply, ...), and in its first rows no LLM-as-a-judge's verdict
    (mapper.guess). Never read as answers: only named, so the person can rename them."""
    from judgekeeper import mapper, own_format

    columns = table_columns(path)
    if not all(any(mapper._is(c, words) for c in columns)
               for words in (own_format.INPUT_WORDS, own_format.OUTPUT_WORDS)):
        return False
    try:
        mapper.guess(_first_units(path, mapper.SAMPLE_UNITS))
    except mapper.MapError as e:
        return str(e) == mapper.NO_VERDICTS
    return False


def _first_units(path: Path, n: int) -> list:
    """The first `n` rows of a table (a CSV or TSV's values as text) or lines of a JSONL file
    (those that are JSON objects), read no further."""
    from judgekeeper.table import _delimiter

    out: list = []
    with path.open(encoding="utf-8", errors="replace", newline="") as f:
        if path.suffix.lower() in JSONL_SUFFIXES:
            for line in f:
                if len(out) >= n:
                    break
                try:
                    unit = json.loads(line.removeprefix("\ufeff"))
                except (ValueError, RecursionError):
                    continue
                if isinstance(unit, dict):
                    out.append(unit)
            return out
        first = f.readline().removeprefix("\ufeff")
        rows = csv.reader(itertools.chain([first], f),
                          delimiter=_delimiter(first, path.suffix.lower()))
        try:
            head = next(rows, [])
            for row in rows:
                if len(out) >= n:
                    break
                out.append(dict(zip(head, row, strict=False)))
        except csv.Error:
            pass
    return out


def is_answers_table(columns) -> bool:
    """A table of questions and answers with no grade: input and output, no verdict or
    score column (and not two answers to compare). The person marks each answer. A table with
    a label column is a labels file (--labels), not answers to mark."""
    columns = set(columns)
    return ({"input", "output"} <= columns and not grade_columns(columns)
            and not {"output_a", "output_b", *LABEL_COLUMNS} & columns
            and not is_records(columns))


_VERDICT_WORDS = frozenset({"verdict"})
_JUDGE_WORDS = frozenset({"judge", "llm", "grader"})
_DECISION_WORDS = frozenset({"pass", "score", "verdict", "label", "grade", "decision", "result"})
_ANSWER_WORDS = frozenset({"output", "answer", "response", "completion", "reply", "generation",
                           "text"})


def _column_words(column) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", str(column))}


def judge_table_without_answers(columns) -> bool:
    """A table of a judge's verdicts (verdict, judge_verdict, llm_judge_pass) with no column
    holding the answer text: nothing to show for marking."""
    words = [_column_words(c) for c in columns]
    verdicts = any(w & _VERDICT_WORDS or (w & _JUDGE_WORDS and w & _DECISION_WORDS)
                   for w in words)
    return verdicts and not any(w & _ANSWER_WORDS for w in words)


_QUESTION_WORDS = frozenset({"input", "prompt", "question", "query", "instruction", "message",
                             "request"})


def judge_table_without_questions(columns) -> bool:
    """A table of a judge's verdicts and the answers, with no column holding the question:
    the answers can't be shown for marking without what they answer."""
    words = [_column_words(c) for c in columns]
    verdicts = any(w & _VERDICT_WORDS or (w & _JUDGE_WORDS and w & _DECISION_WORDS)
                   for w in words)
    return (verdicts and any(w & _ANSWER_WORDS for w in words)
            and not any(w & _QUESTION_WORDS for w in words))


def title_row(path: Path) -> bool:
    """A CSV or TSV whose first row is a title, not the header: its second row reads as the
    header of a table."""
    from judgekeeper.table import _delimiter, column_name

    if path.suffix.lower() not in (".csv", ".tsv"):
        return False
    text = _head(path).decode("utf-8", errors="replace").removeprefix("﻿")
    lines = re.split(r"\r\n|\r|\n", text, maxsplit=2)
    if len(lines) < 3:
        return False
    try:
        second = next(csv.reader(io.StringIO(lines[1]),
                                 delimiter=_delimiter(lines[1], path.suffix.lower())), [])
    except csv.Error:
        return False
    return not is_table(table_columns(path)) and is_table([column_name(c) for c in second])


def is_records(columns) -> bool:
    """A file of judgekeeper records, as judgekeeper.record() writes them."""
    return "annotator_kind" in columns or "schema_version" in columns


NO_ASSESSMENTS = "holds no LLM-as-a-judge assessments"


def store_facts(path: Path) -> tuple[datetime | None, int | None]:
    """(when the newest run of an mlflow.db started, how many assessments it holds): read
    with sqlite3 alone, read-only, without MLflow. (None, None) when the file can't be read
    that way; an assessment count of None when the store is older than assessments, or when
    its runs hold mlflow.evaluate() judge metrics (MLflow 2: said by the reader)."""
    try:
        # an address built from the path as a URI would (as mlflow_store does): a `%2e%2e`, `#`
        # or `?` in a folder name is part of the name
        con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    except (sqlite3.Error, OSError, RuntimeError, ValueError):
        return None, None
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        newest, count = None, None
        if "runs" in tables:
            (ms,) = con.execute("select max(start_time) from runs").fetchone()
            if isinstance(ms, int | float):
                newest = file_time(ms / 1000)
        if "assessments" in tables:
            (count,) = con.execute("select count(*) from assessments").fetchone()
        if count == 0 and "metrics" in tables and con.execute(
                "select 1 from metrics where key like '%/v_/mean' limit 1").fetchone():
            count = None  # mlflow.evaluate() scores: the reader names them
        return newest, count
    except (sqlite3.Error, OSError, ValueError, OverflowError):
        return None, None
    finally:
        con.close()


SQLITE_HEAD = b"SQLite format 3\x00"
MLFLOW_TABLES = frozenset({"experiments", "runs"})  # what makes a SQLite file an MLflow store


def is_mlflow_store(path: Path) -> bool:
    """Whether the file `path`, under any name (a copy, `old.db`), is an MLflow SQLite store:
    a SQLite file with MLflow's experiments and runs tables, read as store_facts reads one
    (sqlite3 alone, read-only). mlflow.db is one by its name."""
    try:
        with path.open("rb") as f:
            if f.read(len(SQLITE_HEAD)) != SQLITE_HEAD:
                return False
        con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    except (sqlite3.Error, OSError, RuntimeError, ValueError):
        return False
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    except (sqlite3.Error, OSError, ValueError):
        return False
    finally:
        con.close()
    return MLFLOW_TABLES <= tables


def store_file(given: str) -> str:
    """The file an MLflow address names (`sqlite:///../old.db` is `../old.db`, as MLflow
    reads it); anything else as given."""
    return given.removeprefix("sqlite:///") if given.startswith("sqlite:///") else given


def is_mlflow_folder(path: Path) -> bool:
    """Whether `path` is an MLflow folder store (`mlruns/`): it holds an experiment folder
    with meta.yaml. Its name is not enough: with an `mlflow.db` store, MLflow keeps logged
    artifacts in `./mlruns/<experiment>/<run>/artifacts`, a folder of the same name with no
    meta.yaml, which is not a store (and `.trash` is made by reading one)."""
    if not path.is_dir():
        return False
    try:
        return any(d.is_dir() and d.name.isdigit() and (d / "meta.yaml").is_file()
                   for d in path.iterdir())
    except OSError:
        return False


def _mlflow_artifacts(path: Path) -> bool:
    """Whether `path` (a folder named mlruns/ that is no store) holds MLflow's logged
    artifacts: an experiment folder (a number). Else it is a plain folder, walked as logs/
    is, so a table saved in it is found."""
    try:
        return any(d.is_dir() and d.name.isdigit() for d in path.iterdir())
    except OSError:
        return True


def classify_file(path: Path) -> str | None:
    """The tool whose results `path` is, or None. For a file named on the command line."""
    suffix = path.suffix.lower()
    if suffix == ".eval":
        return "inspect"
    if path.name == "mlflow.db":
        return "mlflow"
    if suffix in JSONL_SUFFIXES and is_records(table_columns(path)):
        return "records"
    if suffix in TABLE_SUFFIXES:
        columns = table_columns(path)
        if suffix in (".csv", ".tsv") and _label_studio_columns(columns):
            return "label-studio"  # a person's labels, never a judge's verdicts
        return "table" if is_table(columns) or answers_only(path) else None
    if suffix == ".json":
        if DEEPEVAL_RUN.fullmatch(path.name) or path.name in DEEPEVAL_COPIES:
            return "deepeval"
        tool = sniff_file(path)
        return None if tool == PROMPTFOO_TABLE else tool
    if not suffix and DEEPEVAL_RUN.fullmatch(path.name) and sniff_json(_head(path)) == "deepeval":
        return "deepeval"  # DeepEval before 3.9.9: results/<date>_<time>
    if suffix not in (*TABLE_SUFFIXES, ".json") and is_mlflow_store(path):
        return "mlflow"  # a store under another name: a copy kept to compare with
    return None


def is_promptfoo_table(path: Path) -> bool:
    try:
        return path.suffix.lower() == ".json" and sniff_json(_head(path)) == PROMPTFOO_TABLE
    except OSError:
        return False


def _made_at(result: Result) -> datetime | None:
    try:
        if result.tool == "promptfoo":
            data = textio.read_json(result.path, ValueError)
            stamp = (data.get("metadata") or {}).get("evaluationCreatedAt")
            return _parse_date(stamp)
        if result.tool == "deepeval":
            m = DEEPEVAL_RUN.fullmatch(result.path.name)
            return local(datetime(*map(int, m.groups()))) if m else None
        if result.tool == "inspect" and result.path.suffix.lower() == ".json":
            m = _CREATED.search(_head(result.path))
            return _parse_date(m[1].decode("utf-8", errors="replace")) if m else None
        if result.tool == "mlflow" and result.path.is_file():  # the newest run, never the file
            return store_facts(result.path)[0]
    except (OSError, ValueError, AttributeError):
        return None
    return None


def _parse_date(text) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        return local(datetime.fromisoformat(text))
    except ValueError:
        return None


# The walk ------------------------------------------------------------------------------------

class _Stop(Exception):
    pass


class _Walk:
    def __init__(self, root: Path):
        self.root = root
        self.search = Search(root=root)
        self.project = is_project(root)  # a folder below that is a project is not walked
        self.files = 0
        self.json_sniffed = 0
        self.direct = False  # a file of the session's own: read whatever the limits
        self.seen_dirs: set[Path] = set()
        self.seen_files: set[Path] = set()
        self.started = _clock()
        self.edge: list[Path] = []  # folders one below MAX_DEPTH, not walked

    def skip(self, path: Path, why: str, rel: str | None = None) -> None:
        """A results-like file the walk does not read: said when nothing is found."""
        item = (rel or self.rel(path), why)
        if item not in self.search.skipped:
            self.search.skipped.append(item)

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def depth(self, path: Path) -> int:
        return len(path.relative_to(self.root).parts)

    def add(self, tool: str, path: Path, size: int = 0) -> None:
        found = self.search.results.setdefault(tool, [])
        if all(r.path != path for r in found):
            found.append(Result(tool, path, self.rel(path), size))

    def sign(self, tool: str, what: str) -> None:
        signs = self.search.signs.setdefault(tool, [])
        if what not in signs:
            signs.append(what)

    def tick(self) -> None:
        if self.files >= MAX_FILES:
            self.search.stopped = f"Stopped looking after {MAX_FILES:,} files."
            raise _Stop
        if _clock() - self.started > MAX_SECONDS:
            self.search.stopped = f"Stopped looking after {MAX_SECONDS} seconds."
            raise _Stop

    def file(self, entry: os.DirEntry) -> None:
        path = Path(entry.path)
        if path in self.seen_files:
            return
        self.tick()
        self.seen_files.add(path)
        self.files += 1
        try:
            size = entry.stat(follow_symlinks=False).st_size
            if size == 0 and _results_like(path):
                self.search.unreadable.append((self.rel(path), "is empty"))
                return
            self._classify(path, entry.name, size)
        except PermissionError:
            if _results_like(path):
                denied = "can't be read: permission denied"
                self.search.unreadable.append((self.rel(path), denied))
        except OSError:
            pass  # unreadable: not results

    def _classify(self, path: Path, name: str, size: int) -> None:
        lower = name.lower()
        suffix = path.suffix.lower()
        depth = 0 if self.direct else self.depth(path)
        if lower in PROMPTFOO_CONFIGS:
            self.sign("promptfoo", self.rel(path))
        elif lower == "pyproject.toml" or (lower.startswith("requirements")
                                           and suffix == ".txt"):
            if depth <= TABLE_DEPTH and size <= HEAD_BYTES * 16:
                text = path.read_text(encoding="utf-8", errors="replace")
                for tool, pattern in _DEPENDENCY.items():
                    if pattern.search(text):
                        self.sign(tool, self.rel(path))
        elif name == "mlflow.db":
            if store_facts(path)[1] == 0:  # no judge in it: never offered as a tool
                self.search.unreadable.append((self.rel(path), NO_ASSESSMENTS))
            else:
                self.add("mlflow", path, size)
        elif suffix == ".eval":
            self.add("inspect", path, size)
        elif (not suffix and DEEPEVAL_RUN.fullmatch(name)
              and sniff_json(_head(path)) == "deepeval"):  # DeepEval before 3.9.9
            self.add("deepeval", path, size)
        elif suffix == ".json":
            if DEEPEVAL_RUN.fullmatch(name) or name in DEEPEVAL_COPIES:
                self.add("deepeval", path, size)
            elif name in (*INSPECT_MANIFESTS, DEEPEVAL_TEMP):
                pass
            elif self.json_sniffed >= MAX_JSON and not self.direct:
                self.search.json_left += 1
            else:
                self.json_sniffed += 1
                tool = sniff_file(path)
                if tool == PROMPTFOO_TABLE:
                    self.search.unreadable.append((self.rel(path), TABLE_OUTPUT))
                elif tool:
                    self.add(tool, path, size)
        elif suffix in TABLE_SUFFIXES and depth <= TABLE_DEPTH:
            if _head(path)[:2] in (b"\xff\xfe", b"\xfe\xff"):  # UTF-16: not read, but said
                self.skip(path, NOT_UTF8)
                return
            columns = table_columns(path)
            if suffix in JSONL_SUFFIXES and is_records(columns):  # judgekeeper.record()'s format
                self.add("records", path, size)
            elif suffix in (".csv", ".tsv") and _label_studio_columns(columns):
                self.add("label-studio", path, size)  # never read as a table of verdicts
            elif is_table(columns):
                why = table_problem(path, size, columns)
                if why is None:
                    self.add("table", path, size)
                else:  # one bad table never stops the scan: left out, said in one note
                    self.search.bad_tables.append((self.rel(path), why, path, size))
            elif is_answers_table(columns) and answers_only(path):
                if table_problem(path, size, columns) is None:
                    self.search.answers_only.append((path, size))
            elif title_row(path):
                self.search.unreadable.append((self.rel(path), TITLE_ROW))
            elif judge_table_without_answers(columns):
                self.search.judge_only.append(self.rel(path))
            elif judge_table_without_questions(columns):
                self.search.no_question.append(self.rel(path))
            elif suffix in JSONL_SUFFIXES and AGENT_RUN_KEYS <= set(columns):
                self.search.agent_runs.append(path)
            elif other_answers(path):
                self.search.other_columns.append((self.rel(path), columns))
        elif suffix in TABLE_SUFFIXES and _results_like(path):  # deeper than tables are read
            columns = table_columns(path)
            if is_table(columns) or (suffix in JSONL_SUFFIXES and is_records(columns)):
                self.skip(path, _down(depth - 1))
            elif judge_table_without_answers(columns):
                self.search.judge_only.append(self.rel(path))
        elif suffix in EXCEL and depth <= TABLE_DEPTH:  # named, so the person saves it as CSV
            self.search.unreadable.append((self.rel(path), EXCEL_FOUND))

    def own(self, path: Path) -> None:
        """A results file the session in this folder was made on (start.json): looked at
        directly, whatever the walk's limits, so marking never loses its own file."""
        if any(r.path == path for found in self.search.results.values() for r in found):
            return
        self.seen_files.add(path)
        self.direct = True
        try:
            self._classify(path, path.name, path.stat().st_size)
        except OSError:
            pass
        finally:
            self.direct = False

    def folder(self, path: Path) -> None:
        """Walk `path` breadth first, at most MAX_DEPTH folders below the root, in each
        folder the ones named like results (RESULT_FOLDERS) first."""
        queue = [path]
        while queue:
            folder = queue.pop(0)
            if folder in self.seen_dirs:
                continue
            self.seen_dirs.add(folder)
            try:
                entries = sorted(os.scandir(folder),
                                 key=lambda e: (e.name.lower() not in RESULT_FOLDERS, e.name))
            except OSError:
                continue
            for entry in entries:
                try:
                    link = entry.is_symlink()
                    is_dir = not link and entry.is_dir(follow_symlinks=False)
                    is_file = not (link or is_dir) and entry.is_file(follow_symlinks=False)
                    if link and _results_like(Path(entry.path)):
                        if entry.is_file():
                            self.skip(Path(entry.path), LINK)
                        elif not os.path.exists(entry.path):  # nothing at its end
                            self.skip(Path(entry.path), LINK_TO_NOTHING)
                except OSError:  # it can't be told what it is (/dev/fd/3 from /): skipped
                    continue
                if link:
                    continue
                if is_dir:
                    sub = Path(entry.path)
                    if entry.name == HIDDEN_KEPT:
                        self.sign("deepeval", self.rel(sub) + "/")
                    if entry.name == "mlruns" and is_mlflow_folder(sub):
                        self.add("mlflow", sub)
                        self.sign("mlflow", self.rel(sub) + "/")
                    elif entry.name == "mlruns" and _mlflow_artifacts(sub):
                        pass  # mlflow.db's logged artifacts: MLflow's, never walked
                    elif walked(entry) and self.project and is_project(sub) \
                            and not _left_empty(sub):
                        if sub not in self.search.nested:
                            self.search.nested.append(sub)
                    elif walked(entry) and self.depth(sub) <= MAX_DEPTH:
                        queue.append(sub)
                    elif walked(entry):
                        self.edge.append(sub)
                elif is_file:
                    self.file(entry)
                else:
                    self.odd(entry)

    def odd(self, entry: os.DirEntry) -> None:
        """A named pipe, socket or device: never opened (a named pipe would wait forever),
        said in a note when it is named like results."""
        path = Path(entry.path)
        if _results_like(path):
            note = f"{self.rel(path)} {NOT_REGULAR}, so it was left out."
            if note not in self.search.notes:
                self.search.notes.append(note)


# judgekeeper's own output folders (an old report folder holds anchors.jsonl, which looks like a
# table, and the demo data). They are never "your LLM-as-a-judge" or "your own format".
OWN_FOLDERS = ("judgekeeper-report",)
OWN_PREFIXES = ("judgekeeper-demo",)
VENV_MARKER = "pyvenv.cfg"  # every Python virtual environment holds one, whatever its name


def _walked(name: str) -> bool:
    if name in SKIP_DIRS or name in OWN_FOLDERS or name.startswith(OWN_PREFIXES):
        return False
    return not name.startswith(".") or name == HIDDEN_KEPT


def is_venv(folder: Path) -> bool:
    """Whether `folder` is a virtual environment (by any name): it holds pyvenv.cfg."""
    try:
        return (folder / VENV_MARKER).is_file()
    except OSError:
        return False


def kind(entry: os.DirEntry) -> str | None:
    """DIR or FILE for a plain folder or file, never through a link; None for anything else
    (a link, a device, a pipe, a socket) and for an entry that can't be told what it is
    (/dev/fd/3 from /): every walk skips those."""
    try:
        if entry.is_symlink():
            return None
        if entry.is_dir(follow_symlinks=False):
            return DIR
        if entry.is_file(follow_symlinks=False):
            return FILE
    except OSError:
        pass
    return None


DIR, FILE = "dir", "file"


def walked(entry: os.DirEntry) -> bool:
    """Whether the walk goes into a folder: not skipped by name, and not a virtual
    environment."""
    return _walked(entry.name) and not is_venv(Path(entry.path))


def _inside(root: Path, value: str | None) -> Path | None:
    """`value` as a folder inside `root`, or None."""
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    try:
        path = path.resolve()
    except OSError:
        return None
    return path if path == root or root in path.parents else None


def _into_project_below(walk: _Walk, path: Path, var: str) -> bool:
    """Whether the folder or store `path` the variable `var` names is inside a project of its
    own below the folder searched (owner, that project too): that project's, never read
    here, only named."""
    project = owner(path / "x", walk.search.root)
    if project is None:
        return False
    rel = project.relative_to(walk.search.root).as_posix()
    walk.search.notes.append(f"{var} points into the project in {rel}/, so it was not read "
                             "here.")
    return True


def _tracking_store(root: Path, uri: str | None) -> Path | None:
    """The local store MLFLOW_TRACKING_URI names, when it is inside `root`."""
    if not uri:
        return None
    for prefix in ("sqlite:///", "file://", ""):
        if uri.startswith(prefix) and (prefix or "://" not in uri):
            path = _inside(root, uri[len(prefix):])
            return path if path is not None and path.exists() else None
    return None


def records_above(folder: str | Path) -> Path | None:
    """The project root above `folder` whose .judgekeeper/records/ holds files that
    judgekeeper.record() wrote, found by record()'s own rule (recorder.project_root), when that
    is not `folder` itself; else None. record() saves there from any subfolder. A folder on
    the way that holds a session (start.json or labels.csv) is nearer: it is read."""
    from judgekeeper.recorder import project_root
    from judgekeeper.start_label import Workspace

    folder = Path(folder).resolve()
    root = project_root(folder)
    if root == folder or any(Workspace(f).start.is_file() or Workspace(f).labels.is_file()
                             for f in (folder, *folder.parents) if f != root
                             and f.is_relative_to(root)):
        return None
    records = root / RECORDS_DIR
    try:
        if records.is_dir() and not records.is_symlink() and any(
                p.suffix in JSONL_SUFFIXES and p.is_file() for p in records.iterdir()):
            return root
    except OSError:
        return None
    return None


def _on_disk(root: Path, name: str) -> Path:
    """root/name as the disk spells it: Logs/ on a disk that ignores case, so it is walked
    once, by the name it has."""
    try:
        for entry in os.scandir(root):
            if entry.name.lower() == name.lower() and entry.name != name and \
                    os.path.samefile(entry.path, root / name):
                return Path(entry.path)
    except OSError:
        pass
    return root / name


def session_files(root: Path) -> list[Path]:
    """The results files the session in `root` was made on (its start.json), inside `root`
    and there now. Never one outside it or through a link."""
    try:
        data = json.loads((root / ".judgekeeper" / "start.json").read_text(encoding="utf-8"))
        rels = [f for f in data.get("results_files") or [] if isinstance(f, str)]
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):  # damaged: none
        return []
    out = []
    for rel in rels:
        path = root / rel
        try:
            if (not Path(rel).is_absolute() and ".." not in Path(rel).parts
                    and path.is_file() and not path.is_symlink()):
                out.append(path)
        except OSError:
            continue
    return out


# The files --labels names in this run (front.go): labels, never results, so a Label Studio
# export beside answers with no grade never stands in for them (_answers_alone)
labels_given: set[Path] = set()


def search(root: str | Path) -> Search:
    """Every tool sign and saved result in `root`; see the module docstring for the rules."""
    root = Path(root).resolve()
    walk = _Walk(root)
    known = [_on_disk(root, ".deepeval"), _on_disk(root, "logs")]
    for tool, var in RESULTS_VARS.items():
        value = os.environ.get(var)
        folder = _inside(root, value)
        if value and folder is None:
            walk.search.notes.append(f"{var} points outside this folder, so it was not read.")
        elif folder is not None and not _into_project_below(walk, folder, var):
            known.insert(0, folder)
            walk.sign(tool, var)
    store = _tracking_store(root, os.environ.get("MLFLOW_TRACKING_URI"))
    if store is not None and _into_project_below(walk, store, "MLFLOW_TRACKING_URI"):
        store = None
    records = root / RECORDS_DIR
    try:
        if records.is_dir() and not records.is_symlink():
            for entry in sorted(os.scandir(records), key=lambda e: e.name):
                if (entry.name.endswith(".jsonl") and not entry.is_symlink()
                        and entry.is_file(follow_symlinks=False)):
                    walk.add("records", Path(entry.path), entry.stat().st_size)
        if store is not None and store.is_file():
            walk.add("mlflow", store, store.stat().st_size)
        elif store is not None and is_mlflow_folder(store):  # its name is not enough
            walk.add("mlflow", store)
        for entry in sorted(os.scandir(root), key=lambda e: e.name):
            try:
                link = entry.is_symlink()
                is_file = not link and entry.is_file(follow_symlinks=False)
                odd = not (link or is_file) and not entry.is_dir(follow_symlinks=False)
            except OSError:  # it can't be told what it is (/dev/fd/3 from /): skipped
                continue
            if is_file:
                walk.file(entry)
            elif odd:
                walk.odd(entry)
        for folder in known:
            if folder.is_dir() and not folder.is_symlink():
                walk.folder(folder)
        walk.folder(root)
    except _Stop:
        pass
    for path in session_files(root):  # past the walk's limits: still looked at
        walk.own(path)
    # a file of a project below it can't read is that project's to say: never said here
    walk.search.unreadable = [(rel, how) for rel, how in walk.search.unreadable
                              if owner(root / rel, root) is None]
    walk.search.bad_tables = [b for b in walk.search.bad_tables if owner(b[2], root) is None]
    bad = walk.search.bad_tables
    if labels_given:  # the labels this run reads: not results to read
        for tool in list(walk.search.results):
            kept = [r for r in walk.search.results[tool] if r.path.resolve() not in labels_given]
            if kept:
                walk.search.results[tool] = kept
            else:
                del walk.search.results[tool]
    if walk.search.answers_only and _answers_alone(walk.search, root):
        for path, size in walk.search.answers_only:
            walk.add("table", path, size)
        walk.search.answers_read = True
    if bad and not any(walk.search.results.values()):  # all there is: read, so it is named
        for _, _, path, size in bad:
            walk.add("table", path, size)
    elif bad:
        rel, why = bad[0][:2]
        walk.search.notes.append(
            f"{rel} {why}, so it was left out." if len(bad) == 1 else
            f"{len(bad)} tables can't be read, so they were left out. The first, {rel}, {why}.")
    keys.hide_keys(root, [root / rel for rel in walk.search.signs.get("promptfoo", [])])
    walk.search.notes.extend(n for n in keys.notes() if n not in walk.search.notes)
    _prefer_saved_runs(walk.search)
    if not any(walk.search.results.values()) and walk.search.stopped is None:
        _look_deeper(walk)
        _look_above(walk)
    return walk.search


def answers_as_table(found: Search, root: Path) -> None:
    """--tool table asks for a table: the answers with no grade (answers_only) are read as
    one, also beside another tool's results (where _answers_alone leaves them out), never
    those of a project below (owner)."""
    root = Path(root).resolve()
    kept = [(path, size) for path, size in found.answers_only if owner(path, root) is None]
    if kept and not found.results.get("table"):
        found.results["table"] = [Result("table", path, path.relative_to(root).as_posix(), size)
                                  for path, size in kept]
        found.answers_read = True


def _answers_alone(found: Search, root: Path) -> bool:
    """Whether answers with no grade are all `root` has: no results or table that can't be
    read, no sign of any eval tool, nothing in a format of its own (own_format.search), no
    records above. A variable set in the shell (ENV_SIGNS) whose folder holds no results is
    no sign: it is set for every folder. Results or a tool's sign in a project below are its
    own (owner), never read here, so they never stop these answers being read. A file of
    questions and answers never takes the place of an LLM-as-a-judge's results here; with
    them, the folder is the project, so results in the project folder above are not read in
    their place."""
    from judgekeeper import own_format

    root = Path(root).resolve()
    return (not found.bad_tables
            and not any(owner(root / r.rel, root) is None
                        for rs in found.results.values() for r in rs)
            and not any(owner(root / sign.rstrip("/"), root) is None
                        for signs in found.signs.values() for sign in signs if "/" in sign)
            and not any("/" not in sign and sign not in ENV_SIGNS
                        for signs in found.signs.values() for sign in signs)
            and not _own_results(own_format.search(root)) and records_above(root) is None)


def owner(path: Path, root: Path) -> Path | None:
    """The project of its own below `root` that `path` (a file or folder found from `root`)
    belongs to: the first folder below `root` on the way to `path` that is a project
    (is_project, not _left_empty). None when it is `root`'s own. A run in `root` never reads such a file: it
    names that project."""
    root = Path(root).resolve()
    path = Path(os.path.abspath(path))
    for folder in reversed(path.parents):
        if folder == root or not folder.is_relative_to(root):
            continue
        if is_project(folder) and not _left_empty(folder):
            return folder
    return None


def holder_below(path: Path, root: Path) -> Path | None:
    """The nearest project of its own to `path` (a file found from `root`) below `root`: the
    one a run there reads it in (owner gives the first on the way down). None when it is
    `root`'s own."""
    root = Path(root).resolve()
    for folder in Path(os.path.abspath(path)).parents:
        if folder == root or not folder.is_relative_to(root):
            return None
        if is_project(folder) and not _left_empty(folder):
            return folder
    return None


def _own_results(own) -> bool:
    """Whether own_format.search found results in a format of its own: a table with a label
    column is a person's labels (--labels), not an LLM-as-a-judge's."""
    if own is None:
        return False
    if own.path.suffix.lower() in TABLE_SUFFIXES:
        return not set(LABEL_COLUMNS) & set(table_columns(own.path))
    return True


def holds_results(found: Search) -> bool:
    """Whether a search found results judgekeeper reads (or too big to read), answers with no
    grade not counted."""
    return not found.answers_read and (any(found.readable(t) for t in TOOLS)
                                       or bool(found.too_big()))


LINK = "a link: judgekeeper doesn't follow links"
LINK_TO_NOTHING = "a link to a file that is not there"
LINKS = (LINK, LINK_TO_NOTHING)
NOT_REGULAR = "is not a regular file (a named pipe or a device)"
ABOVE = "in the folder above"
NOT_UTF8 = "not saved as UTF-8"
TITLE_ROW = "has a title row above its header"
EXCEL = (".xlsx", ".xlsm", ".xls")
EXCEL_FOUND = "is an Excel file: save it as CSV UTF-8 to use it"  # a whole sentence
PROJECT_MARKERS = recorder.MARKERS  # and recorder.REQUIREMENTS: has_marker
CODE_SUFFIXES = (".py", ".js", ".ts")  # a folder with one of these holds code (holds_code)


def has_marker(folder: Path) -> bool:
    """Whether `folder` holds a project file (PROJECT_MARKERS or requirements*.txt), as
    record() takes a project root."""
    try:
        return recorder.marked(folder)
    except OSError:
        return False


def holds_code(folder: Path) -> bool:
    """Whether `folder` itself holds code: a .py, .js or .ts file, or a project file of
    pyproject.toml, package.json or requirements*.txt."""
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return False
    for entry in entries:
        name = entry.name.lower()
        if not (name.endswith(CODE_SUFFIXES) or name in ("pyproject.toml", "package.json")
                or name.startswith("requirements") and name.endswith(".txt")):
            continue
        try:
            if entry.is_file():
                return True
        except OSError:  # an entry that can't be told apart: not code
            continue
    return False


def is_project(folder: Path) -> bool:
    """Whether `folder` is a project's own: a project file (PROJECT_MARKERS) or its own
    `.judgekeeper/` holding something judgekeeper wrote (not only its .gitignore)."""
    try:
        return has_marker(folder) or _holds_own(folder / ".judgekeeper")
    except OSError:
        return False


def _holds_own(store: Path) -> bool:
    """Whether `store` (a .judgekeeper/) holds more than nothing or its .gitignore. One that
    can't be listed may: it still counts."""
    if not store.is_dir():
        return store.exists()
    try:
        return any(entry.name != ".gitignore" for entry in os.scandir(store))
    except OSError:
        return True


def _left_empty(folder: Path) -> bool:
    """Whether `folder` is a project only by a .judgekeeper/ every command passes over."""
    from judgekeeper import project

    return project.marks_above(folder) is not None


def nested_results(found: Search, answers: bool = False) -> list[str]:
    """The projects below the folder searched (`found.nested`) that hold results judgekeeper
    reads, by their path from it; one that holds none of its own, the projects inside it
    that do (a run there would only name them); `answers`: answers with no grade too (to
    name them)."""
    out = []
    for folder in found.nested:
        below = search(folder)
        rel = folder.relative_to(found.root).as_posix()
        if holds_results(below) or answers and below.answers_read:
            out.append(rel)
        else:
            out += [f"{rel}/{inner}" for inner in nested_results(below, answers)]
    return out


def projects_below(root: Path) -> list[Path]:
    """The projects of their own below `root` (is_project, not _left_empty), as the walk from
    a project finds them (Search.nested): at most MAX_DEPTH folders down, through the folders
    it walks, never inside one."""
    root = Path(root).resolve()
    out, queue = [], [root]
    while queue:
        folder = queue.pop(0)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            sub = Path(entry.path)
            if not walked(entry) or entry.name == "mlruns":
                continue
            if is_project(sub) and not _left_empty(sub):
                out.append(sub)
            elif len(sub.relative_to(root).parts) <= MAX_DEPTH:
                queue.append(sub)
    return out


def _down(n: int) -> str:
    return f"{n} folder down" if n == 1 else f"{n} folders down"


def looked(name: str | None = None) -> str:
    """How far the walk looks, said when nothing is found: the folder `name` (else "this
    folder") and the folders below it that it walks (a file in a folder MAX_DEPTH down is
    found, a CSV, TSV or JSONL file only TABLE_DEPTH - 1 down)."""
    where = "this folder and" if name is None else f"{name} and"
    after = "" if name is None else " from it"
    return (f"{where} up to {_down(MAX_DEPTH)}{after} (CSV, TSV and JSONL files: up to "
            f"{_down(TABLE_DEPTH - 1)})")


def _look_deeper(walk: _Walk) -> None:
    """Nothing found: name results-like files up to DEEPER folders below where the walk
    stopped, by their names only, within the walk's own limits."""
    queue, files, started = list(walk.edge), 0, _clock()
    while queue:
        folder = queue.pop(0)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if files >= MAX_FILES or _clock() - started > MAX_SECONDS:
                return
            what = kind(entry)
            path = Path(entry.path)
            if what == DIR:
                if walked(entry) and walk.depth(path) <= MAX_DEPTH + DEEPER:
                    queue.append(path)
            elif what == FILE:
                files += 1
                if _results_like(path) or entry.name == "mlflow.db":
                    walk.skip(path, _down(walk.depth(path) - 1))


def project_folder(folder: Path) -> Path | None:
    """The nearest folder above `folder` that looks like a project's own (PROJECT_MARKERS),
    below the home folder; None when there is none."""
    try:
        home = Path.home().resolve()
    except (RuntimeError, OSError):
        home = None
    for above in folder.parents:
        if above == home:
            return None
        if has_marker(above):
            return above
    return None


_ABOVE: set[Path] = set()  # the folders whose results_above is being worked out


def results_above(root: Path) -> Path | None:
    """The project folder above `root` when it holds results judgekeeper reads; never from a
    folder that is a project of its own (any PROJECT_MARKERS, or its own .judgekeeper/ that is
    not passed over: the folder above walks past it as a project below, so one project never
    reads another, and the two never ask each other)."""
    if has_marker(root) or holds_code(root):  # a folder with code is its own project
        return None
    if root in _ABOVE:  # asked again while working it out: _left_empty searches `root` too
        return None
    _ABOVE.add(root)
    try:
        if is_project(root) and not _left_empty(root):
            return None
        return _up_with_results(root)
    finally:
        _ABOVE.discard(root)


def above_with_results(root: Path) -> Path | None:
    """The project folder above `root` when it holds results judgekeeper reads, whatever
    `root` holds."""
    if root in _ABOVE:
        return None
    _ABOVE.add(root)
    try:
        return _up_with_results(root)
    finally:
        _ABOVE.discard(root)


def _up_with_results(root: Path) -> Path | None:
    """The nearest project above `root` (_project_above) when it has a project file
    (PROJECT_MARKERS) and holds results. Never one past it: a folder with code or its own
    .judgekeeper/ but no project file stops the climb and is never read from below (a shared
    folder with a script in it is no project of the folders below it)."""
    up = _project_above(root)
    return up if up is not None and has_marker(up) and holds_results(search(up)) else None


def _project_above(folder: Path) -> Path | None:
    """The nearest folder above `folder`, below the home folder, that is a project: a project
    file, code (holds_code), or its own .judgekeeper/ that is not passed over, each by its
    own entries."""
    try:
        home = Path.home().resolve()
    except (RuntimeError, OSError):
        home = None
    for above in folder.parents:
        if above == home:
            return None
        if has_marker(above) or holds_code(above) or is_project(above) \
                and not _left_empty(above):
            return above
    return None


def _look_above(walk: _Walk) -> None:
    """Nothing found and no project folder above: name results-like files in the folder
    just above."""
    root = walk.root
    if root.parent == root or project_folder(root) is not None:
        return
    try:
        if root.parent == Path.home().resolve():
            return
        entries = sorted(os.scandir(root.parent), key=lambda e: e.name)
    except (OSError, RuntimeError):
        return
    for entry in entries:
        path = Path(entry.path)
        if not entry.is_symlink() and entry.is_file() and _results_like(path):
            walk.skip(path, ABOVE, rel=f"../{entry.name}")


def _run_of(path: Path):
    """The test cases of a DeepEval run file, for comparing two files; None when unreadable."""
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError, RecursionError):
        return None
    if isinstance(data, dict) and isinstance(data.get("testRunData"), dict):
        data = data["testRunData"]
    if not isinstance(data, dict) or "testRunLink" in data and "testCases" not in data:
        return None  # not a run, or only the link to it on Confident AI
    return data.get("testCases"), data.get("conversationalTestCases")


NEWEST_RUN = ("Read DeepEval's newest run, {read} ({read_day}). {other} holds an older run "
              "({other_day}). To check it, run `{command}`.")
# the older run is another eval than the one marked (project.other_eval): that command stops
NEWEST_RUN_APART = ("Read DeepEval's newest run, {read} ({read_day}). {other} holds an older "
                    "run ({other_day}), with other questions. To check it, put it in a folder "
                    "of its own and run `{program}` there.")


def _day(result: Result) -> str:
    """"1 Oct", in local time."""
    day = local(result.date())
    return f"{day.day} {MONTHS[day.month - 1]}"


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _prefer_saved_runs(found: Search) -> None:
    """DeepEval's hidden copies (DEEPEVAL_COPIES) count once per folder: the full run when it
    is there (the other may hold only a link to the run on Confident AI), else the other. When
    a results folder holds `test_run_*.json` files too, the newest run by time is read, the
    copy or the results folder's, and a note names the other with both dates."""
    runs = found.results.get("deepeval", [])
    copies: dict[Path, Result] = {}
    for r in runs:
        if r.path.name in DEEPEVAL_COPIES:
            kept = copies.get(r.path.parent)
            if kept is None or r.path.name == DEEPEVAL_COPIES[0]:
                copies[r.path.parent] = r
    saved = [r for r in runs if DEEPEVAL_RUN.fullmatch(r.path.name)]
    if saved:
        newest = max(saved, key=lambda r: r.date())
        for copy in list(copies.values()):
            theirs, ours = _run_of(copy.path), _run_of(newest.path)
            if theirs is None or ours is None or theirs == ours:
                continue
            read, other = (copy, newest) if copy.date() > newest.date() else (newest, copy)
            words = {"read": read.rel, "read_day": _day(read), "other": other.rel,
                     "other_day": _day(other)}
            note = NEWEST_RUN.format(
                **words, command=f"{textio.program()} {textio.path_arg(other.rel)}")
            found.notes.append(note)
            found.older_runs[note] = (other.path, words)
            if read is copy:  # the results folder's runs are older: the copy is read alone
                runs = [r for r in runs if r not in saved]
                break
        else:
            copies = {}
    if "deepeval" in found.results:
        found.results["deepeval"] = [r for r in runs if r.path.name not in DEEPEVAL_COPIES
                                     or r in copies.values()]

"""Tables: the rows of a CSV, TSV or JSONL file as dicts, the ids derived from them, a judge
fingerprint from what is known, and the guard for cells a spreadsheet would run as a formula.
"""

from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import math
import re
from collections import Counter
from pathlib import Path

from judgekeeper.anchors import PAIRWISE, SINGLE, canonical_json, freeze
from judgekeeper.fingerprint import ENDPOINT_UNKNOWN, JudgeFingerprint, utc_now
from judgekeeper.redact import one_line, printable, scrub
from judgekeeper.textio import (
    lone_surrogate,
    make_private,
    read_utf8,
    shown_path,
    to_stderr,
    utf8_lines,
    write_replacing,
)

ID_LENGTH = 16
# Answers read from one table at most: a small file of tiny rows makes one answer per row,
# and each answer costs far more memory than its row
MAX_ROWS = 100_000
CAPPED = "Read the first {n:,} answers of {file}; the rest are left out."
_said_capped: set[str] = set()  # the tables CAPPED was said for, in this process
# Columns in one table at most: real tables have tens, and each cell of each row costs memory
# though an empty one is one byte on disk (100,000 rows of 200 take near 1 GB to read)
MAX_COLUMNS = 200
WIDE = "{file} has {n:,} columns; judgekeeper reads tables of up to {most:,}."
# A long answer or a RAG context fills one cell: Python's csv stops at 131,072 characters
csv.field_size_limit(2**31 - 1)  # the largest every platform takes (a C long on Windows)
_MAX_LISTED = 20
FINGERPRINT_KEYS = ("provider", "model", "snapshot", "endpoint", "prompt", "prompt_hash",
                    "rubric_version", "temperature")


# The column names judgekeeper looks for. In a file they match ignoring case and the spaces
# around them, as a spreadsheet's header is often typed ("Input", " Verdict").
KNOWN_COLUMNS = frozenset({
    "id", "run", "input", "output", "output_a", "output_b", "verdict", "judge_verdict",
    "judge", "label", "human_label", "reason", "notes", "score", "model", "judge_model",
    "app_version"})


def column_name(name):
    """`name` as judgekeeper knows it ("Input " is input); any other name as it is."""
    if isinstance(name, str):
        plain = name.strip().lower()
        if plain in KNOWN_COLUMNS:
            return plain
    return name


def _known_names(row: dict) -> dict:
    """The row with judgekeeper's own column names written as it knows them; when a file has
    both "input" and "Input", the one already named input is kept."""
    if all(column_name(k) == k for k in row):
        return row
    out = {}
    for k, v in row.items():
        name = column_name(k)
        if name in out and name != k:
            out.setdefault(k, v)
        elif name != k and name in row:
            out[k] = v
        else:
            out[name] = v
    return out


# marked-answers.csv's columns (fix.ANSWER_COLUMNS) graded again: in a file given to fix or
# check (check._graded_again) with a grade column but no input or output, input and output
AS_INPUT_OUTPUT = (("input", "question"), ("output", "answer"))
GRADE_NAMES = ("verdict", "judge_verdict", "judge")  # find.VERDICT_COLUMNS


def as_marked(names) -> list:
    """`names` as judgekeeper knows them (column_name); with a grade column, question as input
    and answer as output when the file has no column of that name (AS_INPUT_OUTPUT)."""
    out = [column_name(n) for n in names]
    if not any(g in out for g in GRADE_NAMES):
        return out
    for own, theirs in AS_INPUT_OUTPUT:
        if own in out or (own == "output" and "output_a" in out):
            continue
        same = [i for i, n in enumerate(out) if isinstance(n, str) and n.strip().lower() == theirs]
        if len(same) == 1:
            out[same[0]] = own
    return out


def as_marked_rows(rows: list[dict]) -> list[dict]:
    """`rows` with as_marked's names; the same rows when it renames nothing."""
    names = list(dict.fromkeys(k for row in rows for k in row))
    new = dict(zip(names, as_marked(names), strict=True))
    if all(k == v for k, v in new.items()):
        return rows
    return [{new[k]: v for k, v in row.items()} for row in rows]


class TableError(Exception):
    """The table cannot be read as judgments: a usage error."""


def _delimiter(text: str, suffix: str) -> str:
    """The separator of a spreadsheet file, from its header line.

    A .csv is not always comma-separated: Excel writes semicolons in locales where the comma
    is the decimal mark, and some exports write tabs. A header with no comma at all, but with
    semicolons or tabs, is read with that separator. A header with a comma is a comma CSV,
    whatever else is in it.
    """
    if suffix == ".tsv":
        return "\t"
    header = text.split("\n", 1)[0]
    if "," not in header:
        for other in (";", "\t"):
            if other in header:
                return other
    return ","


_DECIMAL_COMMA = re.compile(r"\s*-?\d+,\d+\s*")


def csv_rows(text: str, suffix: str) -> list[dict]:
    return [row for _, row in csv_numbered(text, suffix)]


def csv_numbered(text: str, suffix: str, limit: int | None = None) -> list[tuple[int, dict]]:
    """[(line number, row)] of a CSV or TSV text, each row a dict, without the rows where
    every cell is empty (a spreadsheet's trailing rows); at most `limit` and one more. In a
    `;` file (Excel where the comma is the decimal mark) a cell like 0,42 is the number 0.42,
    written 0.42."""
    delimiter = _delimiter(text, suffix)
    out = []
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
    for row in reader:
        cells = [v for k, v in row.items() if k is not None and isinstance(v, str)]
        if not any(v.strip() for v in cells):
            continue
        if delimiter == ";":
            row = {k: v.replace(",", ".") if isinstance(v, str) and _DECIMAL_COMMA.fullmatch(v)
                   else v for k, v in row.items()}
        out.append((reader.line_num, row))
        if limit is not None and len(out) > limit:
            break
    return out


def header(text: str, suffix: str) -> list[str]:
    """The first row of a CSV or TSV text: its column names."""
    try:
        return next(csv.reader(io.StringIO(text, newline=""),
                               delimiter=_delimiter(text, suffix)), [])
    except csv.Error:  # said when the rows are read
        return []


def written_header(path: str | Path) -> list[str]:
    """A CSV or TSV file's column names as written in it (the same name twice too), read one
    line at a time as read_kept does: a big file is never held. [] when it can't be read."""
    from contextlib import closing

    path = Path(path)
    try:
        with closing(utf8_lines(path, TableError)) as lines:
            first = next(lines, "")
            reader = csv.reader(itertools.chain([first], lines) if first else iter(()),
                                delimiter=_delimiter(first, path.suffix.lower()))
            return next(reader, [])
    except (OSError, TableError, csv.Error):
        return []


def columns(path: str | Path) -> list[str]:
    """The column names of a CSV, TSV or JSONL file as written in it (a JSONL file's first
    object's keys), or [] when it can't be read."""
    path = Path(path)
    try:
        text = read_utf8(path, TableError)
    except (OSError, TableError):
        return []
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv"):
        return header(text, suffix)
    line = next((line for _, line in _lines(text) if line.strip()), "")
    try:
        row = json.loads(line)
    except json.JSONDecodeError:
        return []
    return [k for k in row if isinstance(k, str)] if isinstance(row, dict) else []


def _lines(text: str):
    """(line number, line) of JSONL text, split at "\n" only (textio.jsonl_lines), one at a
    time: a big file is never held as a list of lines."""
    start, n = 0, 0
    while start <= len(text):
        end = text.find("\n", start)
        end = len(text) if end < 0 else end
        n += 1
        yield n, text[start:end].removesuffix("\r")
        start = end + 1


def too_wide(columns, path: str | Path, error: type[Exception]) -> None:
    """Raise `error` (WIDE) when a table's header or row has more than MAX_COLUMNS columns."""
    if len(columns) > MAX_COLUMNS:
        raise error(WIDE.format(file=Path(path).name, n=len(columns), most=MAX_COLUMNS) +
                    " Save a copy without the columns you don't need.")


def capped(rows: list, path: str | Path, say: bool = True) -> list:
    """`rows` cut to MAX_ROWS; CAPPED is said once for `path` (on stderr, as the reading
    lines are) when that leaves rows out."""
    if len(rows) <= MAX_ROWS:
        return rows
    key = str(Path(path).resolve())
    if say and key not in _said_capped:
        _said_capped.add(key)
        line = CAPPED.format(n=MAX_ROWS, file=Path(path).name)
        to_stderr(one_line(scrub(line)))  # as every line said
    return rows[:MAX_ROWS]


def _id_value(value) -> bool:
    """Whether a JSON value can be an item's id: text, a number (read as written, 1.0 as
    "1.0": pandas writes whole ids so when the column has a gap) or none (it is then
    derived). true, false, a list or an object would be read as other text ("True")."""
    return value is None or isinstance(value, str) or (
        isinstance(value, int | float) and not isinstance(value, bool))


def read_table(path: str | Path, say: bool = True, cap: bool = True) -> list[dict]:
    """Rows of a CSV, TSV or JSONL file as dicts, MAX_ROWS at most (`capped`: said once,
    unless `say` is False), or every row without `cap`. CSV values stay strings.

    The file must be UTF-8 (a byte order mark is fine); anything else is a TableError that
    says how to save it. A JSONL line holding a lone surrogate (\\ud800) is one too.
    """
    path = Path(path)
    if not path.is_file():
        raise TableError(f"file not found: {shown_path(path)}")
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv"):
        text = read_utf8(path, TableError)
        too_wide(header(text, suffix), path, TableError)
        rows = [r for _, r in csv_numbered(text, suffix, MAX_ROWS if cap else None)]
        return [_known_names(r) for r in (capped(rows, path, say) if cap else rows)]
    if suffix in (".jsonl", ".ndjson", ".json"):
        rows = []
        for n, line in _lines(read_utf8(path, TableError)):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                raise TableError(f"{path.name}: line {n}: invalid JSON") from None
            if not isinstance(row, dict):
                raise TableError(f"{path.name}: line {n}: each line must be a JSON object")
            if lone_surrogate(row):
                raise TableError(f"{path.name}: line {n} holds a character that isn't text (a "
                                 "lone surrogate such as \\ud800), so it can't be read.")
            too_wide(row, path, TableError)
            row = _known_names(row)
            if not _id_value(row.get("id")):  # true, [1] or {...}: no id anyone wrote
                raise TableError(f"{path.name}: line {n}: the id is not text or a number")
            rows.append(row)
            if cap and len(rows) > MAX_ROWS:
                break
        return capped(rows, path, say) if cap else rows
    raise TableError(f"{shown_path(path)}: expected a .csv, .tsv or .jsonl file")


def read_kept(path: str | Path, keep) -> list[dict]:
    """read_table(path, cap=False), one row at a time, each row holding only the columns
    `keep(name)` is true for (written as judgekeeper knows them): a big file's other cells
    are never held, nor the file's whole text."""
    from contextlib import closing

    path = Path(path)
    if not path.is_file():
        raise TableError(f"file not found: {shown_path(path)}")
    suffix = path.suffix.lower()
    rows = []
    if suffix in (".csv", ".tsv"):
        with closing(utf8_lines(path, TableError)) as lines:
            first = next(lines, "")
            delimiter = _delimiter(first, suffix)
            reader = csv.reader(itertools.chain([first], lines) if first else iter(()),
                                delimiter=delimiter)
            names = next(reader, [])
            too_wide(names, path, TableError)
            kept = [(i, name) for i, name in enumerate(names) if keep(name)]
            for cells in reader:  # as csv_numbered: a row with every cell empty is no row
                if not any(c.strip() for c in cells[:len(names)]):
                    continue
                row = {name: cells[i] if i < len(cells) else None for i, name in kept}
                if delimiter == ";":
                    row = {k: v.replace(",", ".") if isinstance(v, str)
                           and _DECIMAL_COMMA.fullmatch(v) else v for k, v in row.items()}
                rows.append(_known_names(row))
        return rows
    if suffix in (".jsonl", ".ndjson", ".json"):
        with closing(utf8_lines(path, TableError, newline="\n")) as lines:
            for n, line in enumerate(lines, 1):  # split at "\n" only, as _lines
                line = line.removesuffix("\n").removesuffix("\r")
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    raise TableError(f"{path.name}: line {n}: invalid JSON") from None
                if not isinstance(row, dict):
                    raise TableError(f"{path.name}: line {n}: each line must be a JSON object")
                if lone_surrogate(row):
                    raise TableError(f"{path.name}: line {n} holds a character that isn't text "
                                     "(a lone surrogate such as \\ud800), so it can't be read.")
                too_wide(row, path, TableError)
                rows.append(_known_names({k: v for k, v in row.items() if keep(k)}))
        return rows
    raise TableError(f"{shown_path(path)}: expected a .csv, .tsv or .jsonl file")


def problem(path: str | Path) -> str | None:
    """Why a table found in a folder can't be read as one, in a few words, or None. Read as
    `judgekeeper` reads it (read_table, open_quote), nothing said; of a CSV or TSV only the
    first row is made, as read_table makes them (the time goes in making every row)."""
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if open_quote(path) is not None:
            return "has a quote that never closes"
        if wide_row(path) is not None:
            return MORE_CELLS
        if suffix in (".csv", ".tsv"):
            text = read_utf8(path, TableError)
            too_wide(header(text, suffix), path, TableError)
            if not csv_numbered(text, suffix, 0):
                return "has no rows"
        elif not read_table(path, say=False):
            return "has no rows"
    except TableError as e:
        return "is not saved as UTF-8" if "UTF-8" in str(e) else "can't be read"
    except (OSError, ValueError, RecursionError, csv.Error):
        return "can't be read"
    return None


def open_quote(path: str | Path, loose: bool = False) -> int | None:
    """The line where a quoted cell of a CSV or TSV file starts that swallows the rows after
    it (its quote never closes, or closes only rows later), or None. A cell swallowed rows
    when a quote closes on a later line that began as a row, with text after it, or two
    lines or more inside it read as whole rows: one value per column, and a grade in the
    grade column (the verdict column; with none, the score or a labels file's label column);
    a table with none of these is not guessed at (an answer or a note over several lines,
    with commas, is not a row); with `loose`, when it holds a line break at all (a hint, not
    a finding)."""
    from judgekeeper.find import VERDICT_COLUMNS

    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".tsv"):
        return None
    from contextlib import closing

    with closing(utf8_lines(path, TableError)) as lines:  # never the whole text at once
        return _open_quote(path, lines, suffix, loose, VERDICT_COLUMNS)


def _open_quote(path: Path, lines, suffix: str, loose: bool, verdict_columns) -> int | None:
    first = next(lines, "")
    delimiter = _delimiter(first, suffix)
    reader = csv.reader(itertools.chain([first], lines) if first else iter(()),
                        delimiter=delimiter, strict=True)
    header, start, verdict, words = None, 1, None, False
    try:
        for row in itertools.islice(reader, MAX_ROWS + 1):  # the rows read_table reads
            if header is None:
                header = row
                verdict = next((i for i, c in enumerate(header)
                                if column_name(c) in verdict_columns), None)
                if verdict is None:  # find.grade_columns: with no verdict column, the score
                    verdict = next((i for i, c in enumerate(header)
                                    if column_name(c) == "score"), None)
                if verdict is None:  # a labels file: its label
                    verdict = next((i for i, c in enumerate(header)
                                    if column_name(c) in ("human_label", "label")), None)
            elif any(loose or (len(header) >= 3 and verdict is not None
                               and _rows_inside(cell, delimiter, len(header), verdict,
                                                words) >= 2)
                     for cell in row if "\n" in cell):
                return start
            elif verdict is not None and verdict < len(row):
                words = words or _grade_word(row[verdict])
            start = reader.line_num + 1
    except csv.Error as e:
        # loose: any quote out of place; else one that closes on a later line, on a line
        # that began as a row (a delimiter before the quote), swallowed the rows between
        if loose or "unexpected end of data" in str(e) or (
                reader.line_num > start and delimiter in _line(path, reader.line_num).split('"')[0]):
            return start
    return None


def cut_off(path: str | Path) -> bool:
    """Whether a CSV or TSV file ends inside a quote, as records.load_json says of JSON that
    stops inside a string: its last row's last cell, as written, is text holding a quote (one
    not at the cell's start, which the reader keeps as text) or text after a closing quote,
    and the file stops there or that row has fewer cells than the header. Rows where every
    cell is empty are not rows."""
    from contextlib import closing

    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".tsv"):
        return False
    held: list[str] = []  # the lines of the row being read, as the file has them

    def kept(lines):
        for line in lines:
            held.append(line)
            yield line

    with closing(utf8_lines(path, TableError)) as lines:  # never the whole text at once
        first = next(lines, "")
        delimiter = _delimiter(first, suffix)
        reader = csv.reader(kept(itertools.chain([first], lines)) if first else iter(()),
                            delimiter=delimiter)
        names, last = next(reader, None), ""
        held.clear()
        for row in reader:
            if any(c.strip() for c in row):
                last = "".join(held)
            held.clear()
    if not names or not last:
        return False
    cells, stray, stops = _last_cell(last, delimiter)
    return stray and (stops or cells < len(names))


def _last_cell(row: str, delimiter: str) -> tuple[int, bool, bool]:
    """Of one row as written: (its cells, whether its last cell is text holding a quote or
    text after a closing quote, whether it stops with no line break), read as the csv module
    reads it."""
    cells, state, stray = 1, "start", False
    for c in row:
        if c in "\r\n" and state != "quoted":
            return cells, stray, False
        if c == delimiter and state != "quoted":
            cells, state, stray = cells + 1, "start", False
        elif state == "start":
            state = "quoted" if c == '"' else "in"
        elif state == "in":
            stray = stray or c == '"'
        elif state == "quoted":
            state = "after" if c == '"' else "quoted"
        elif c == '"':  # after a quote in a quoted cell: a doubled quote
            state = "quoted"
        elif c not in " \t":  # or text after it, which the csv module reads on from with the
            # quote dropped; a space or tab alone after it is no text
            state, stray = "in", True
    return cells, stray, True


MORE_CELLS = "has more cells than its header"  # a quote closed in the wrong place made one row of two


def wide_row(path: str | Path) -> int | None:
    """The line a row of a CSV or TSV file starts on that has more cells with text than its
    header has columns, or None: a stray quote that a later quote closes reads two rows as
    one, and the second one's cells would be lost. Empty cells past the header (a
    spreadsheet's trailing commas) are fine. The rows read_table reads, read as it reads
    them."""
    found = wide_row_hint(path)
    return found and found[0]


QUOTE_HINT = ": a quote may be closed in the wrong place"


def wide_row_hint(path: str | Path) -> tuple[int, str] | None:
    """wide_row's line, and QUOTE_HINT when that row holds a quote ("" for a row with no
    quote: a cell too many, plainly)."""
    from contextlib import closing

    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".tsv"):
        return None
    held: list[str] = []  # the lines of the row being read, as the file has them

    def kept(lines):
        for line in lines:
            held.append(line)
            yield line

    with closing(utf8_lines(path, TableError)) as lines:
        first = next(lines, "")
        reader = csv.reader(kept(itertools.chain([first], lines)) if first else iter(()),
                            delimiter=_delimiter(first, suffix))
        names = next(reader, None)
        start = reader.line_num + 1
        held.clear()
        for cells in itertools.islice(reader, MAX_ROWS + 1):
            if names is not None and any(c.strip() for c in cells[len(names):]):
                return start, QUOTE_HINT if any('"' in line for line in held) else ""
            start = reader.line_num + 1
            held.clear()
    return None


def _line(path: Path, number: int) -> str:
    """Line `number` (from 1) of the file at `path`, split as csv.reader splits lines."""
    from contextlib import closing

    with closing(utf8_lines(path, TableError)) as lines:
        return next(itertools.islice(lines, number - 1, None), "")


def _grade_word(value: str) -> bool:
    """A verdict written as a word (pass, fail, true, yes...), not as a number."""
    from judgekeeper.mapper import _verdict_value, number

    return number(value) is None and _verdict_value(value)


_THOUSANDS = re.compile(r"(?<![\d,])\d{1,3}(?:,\d{3})+(?![\d,])")


def _rows_inside(cell: str, delimiter: str, columns: int, verdict: int,
                 words: bool = False) -> int:
    """How many lines of a cell read as a whole row of `columns` values, with a grade at
    `verdict`. A thousands separator (50,000) does not split a value, and where the rows
    hold grade words (`words`, or a line in the cell with one), a number is not a grade."""
    from judgekeeper.mapper import _verdict_value

    lines = cell.split("\n")
    if delimiter == ",":
        lines = [_THOUSANDS.sub(lambda m: m.group().replace(",", ""), x) for x in lines]
    rows = [next(csv.reader([line], delimiter=delimiter), []) for line in lines]
    whole = [r for r in rows if len(r) == columns]
    words = words or any(_grade_word(r[verdict]) for r in whole)
    return sum(_grade_word(r[verdict]) if words else _verdict_value(r[verdict]) for r in whole)


def kind_of(columns) -> str:
    return PAIRWISE if "output_a" in columns and "output_b" in columns else SINGLE


def derive_id(item: dict) -> str:
    """sha256 of the canonical input plus output(s), first 16 hex characters."""
    keys = ("input", "output_a", "output_b") if kind_of(item) == PAIRWISE else ("input", "output")
    content = {k: item.get(k, "") for k in keys}
    data = canonical_json(content).encode("utf-8", errors="surrogatepass")  # a lone \\ud800
    return hashlib.sha256(data).hexdigest()[:ID_LENGTH]


def make_fingerprint(known: dict | None, created_at: str | None = None) -> JudgeFingerprint:
    """A fingerprint from whatever the user knows; every other field is unknown."""
    known = dict(known or {})
    bad = sorted(set(known) - set(FINGERPRINT_KEYS))
    if bad:
        raise TableError(f"unknown fingerprint field(s) {bad}; allowed: "
                         f"{', '.join(FINGERPRINT_KEYS)}")
    prompt = known.pop("prompt", None)
    if prompt is not None and "prompt_hash" not in known:
        known["prompt_hash"] = hashlib.sha256(str(prompt).encode("utf-8")).hexdigest()
    known.setdefault("endpoint", ENDPOINT_UNKNOWN)
    if known.get("temperature") is not None:
        try:
            known["temperature"] = float(known["temperature"])
        except (TypeError, ValueError):  # "hot", [0.1]: kept as the results say it
            known["temperature"] = str(known["temperature"])
    return JudgeFingerprint(**known, created_at=created_at or utc_now())


def _blank(v) -> bool:
    if isinstance(v, float):
        return math.isnan(v)  # an empty cell in a pandas DataFrame
    return v is None or (isinstance(v, str) and not v.strip())


def _listed(values) -> str:
    values = list(values)
    more = f" and {len(values) - _MAX_LISTED} more" if len(values) > _MAX_LISTED else ""
    return ", ".join(repr(v) for v in values[:_MAX_LISTED]) + more


def write_anchor_file(path: Path, items: list[dict]) -> dict:
    make_private(path.parent)
    write_replacing(path, "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items),
                    newline="\n")  # the same bytes on every system
    return freeze(path)


TEMPLATE_COLUMNS = {SINGLE: ("id", "input", "output", "human_label", "notes"),
                    PAIRWISE: ("id", "input", "output_a", "output_b", "human_label", "notes")}


# A cell starting with one of these runs as a formula in Excel, Google Sheets and LibreOffice;
# some read the full-width forms, or spaces or characters no one sees before them, as the same.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\uff1d", "\uff0b", "\uff0d", "\uff20")


def _formula(text: str) -> bool:
    for i, ch in enumerate(text):
        if text.startswith(FORMULA_PREFIXES, i):
            return True
        if not ch.isspace() and printable(ch):  # any space or line break before it, and
            return False  # the unseen characters printable drops
    return False


def guard_cell(text: str) -> str:
    """Prefix a would-be formula with a quote, the way Excel marks a cell as text."""
    return "'" + text if _formula(text) else text


def unguard_cell(text: str) -> str:
    """Undo `guard_cell` when reading a sheet judgekeeper wrote."""
    return text[1:] if text.startswith("'") and _formula(text[1:]) else text


def _plain(value) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def sheet_id(value) -> str:
    """An id cell as the item's id: trimmed, and without the quote `guard_cell` put on it."""
    return unguard_cell(str(value).strip())


def _with_ids(rows: list[dict]) -> list[tuple[str, dict]]:
    out = []
    for row in rows:
        given = row.get("id")
        out.append((sheet_id(given) if not _blank(given) else derive_id(row), row))
    counts = Counter(i for i, _ in out)
    dups = [i for i, n in counts.items() if n > 1]
    if dups:
        raise TableError(f"duplicate ids: {_listed(dups)}; add a unique id column")
    return out

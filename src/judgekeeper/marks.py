""".judgekeeper/marks.jsonl: the person's marks, one stamped line per click on the page.

The first line is a header: the LLM-as-a-judge as it was when marking started (tool, model,
rule hash, pass mark, fingerprint), the pool sizes (`weighted` corrects for picking half from
each of the judge's groups) and the results files. Then one line per click: {"id", "mark":
"pass" | "fail" | "skip" | null, "group", "at", "seconds", "sitting", "by": "page"}, plus a
few optional fields. `at` is the server's UTC time; null clears a mark (undo). A label brought
with `--labels` (labels.py) is a line with "by": "file", "seconds" null, one "sitting" per
import and "from": the file's base name, or "results" for the labels already in the results.

A reason line (reasons.py) carries the same mark and changes only the reasons, so the mark
keeps its own time. The last line for an answer wins. A line without its stamps (`by`, `at`,
`sitting`) is not counted, and the result says how many; one that can't be read (cut by a full
disk or a power cut) is left out, and the run says so. The file holds no answer or input text:
that stays in pool.jsonl. A mark is a line added (append), never through a link, and a cut
last line gets its newline first. The whole file is written again, renamed into place, only
to start it (begin) or to change its header or ids (start_label._name_judge,
no_grades._to_id_column and _header).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import statistics
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from judgekeeper import __version__
from judgekeeper.fingerprint import utc_now
from judgekeeper.textio import (
    hard_linked,
    is_link,
    link_in,
    loads,
    not_marks_line,
    open_private,
    own_lines,
    write_replacing,
)

FILE = "marks.jsonl"
VERSION = 1
MARKS = ("pass", "fail", "skip", None)
MAX_SECONDS = 3600
BY = "page"
BY_FILE = "file"  # a label brought with --labels
BY_LABEL_STUDIO = "label-studio"  # a label brought from a Label Studio export
IMPORTED_BY = (BY_FILE, BY_LABEL_STUDIO)  # the marks that were not made on the page
COUNTED_BY = (BY, *IMPORTED_BY)
FROM_RESULTS = "results"  # "from" of the labels already in the results
STAMPS = ("by", "at", "sitting")
PRINTED = "printed"
BROWSER_ENV = "browser-env"  # the page was opened by the program named in BROWSER
ASKED = "asked"  # no longer stamped (a link printed at a terminal is not); still counted
LINKS = (PRINTED, BROWSER_ENV, ASKED)


class MarksError(OSError):
    """A mark can't be written: the folder or the file is a link (`link`; `hard`: a file
    with a second name)."""

    link: Path | None = None
    hard: bool = False


def header(*, judge: dict, pool: dict, results: list) -> dict:
    return {"marks": VERSION, "created_at": utc_now(), "judgekeeper_version": __version__,
            "judge": judge, "pool": {"pass": pool["pass"], "fail": pool["fail"]},
            "results": list(results)}


def new_sitting() -> str:
    return secrets.token_hex(8)


def new_import() -> str:
    """The "sitting" of one import of labels (--labels): never a page's."""
    return f"file-{secrets.token_hex(4)}"


def _seconds(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or math.isnan(value):
        raise ValueError("seconds must be a number")
    kept = min(max(float(value), 0.0), MAX_SECONDS)
    return int(kept) if kept == int(kept) else round(kept, 2)


def stamp(item_id: str, mark: str | None, group: str | None, seconds, sitting: str,
          note: str | None = None, link: str | None = None, why: dict | None = None,
          after_result: bool = False) -> dict:
    """One click as a line of marks.jsonl; `link` is PRINTED for a page whose link was printed
    where a coding agent could read it, BROWSER_ENV for a page the program named in BROWSER
    opened; `why`: a reason line's fields (reasons.check)."""
    if mark not in MARKS:
        raise ValueError("mark must be pass, fail, skip or null")
    line = {"id": item_id, "mark": mark, "group": group, "at": utc_now(),
            "seconds": _seconds(seconds), "sitting": sitting, "by": BY}
    if note is not None:
        line["note"] = note
    if link is not None:
        line["link"] = link
    if after_result:
        line["after_result"] = True
    if why is not None:
        line.update(why)
    return line


def repeat_line(item_id: str, mark: str | None, group: str | None, seconds, sitting: str,
                slot: int, link: str | None = None) -> dict:
    """A mark on an answer the page showed a second time (start_label.REPEAT_EVERY): a page
    line that never counts as a mark; `slot` is when it was shown (how many page marks
    there were), so it is shown once."""
    return {**stamp(item_id, mark, group, seconds, sitting, link=link), "repeat": True,
            "slot": slot}


def imported_line(item_id: str, mark: str, group: str | None, sitting: str, source: str,
                  by: str = BY_FILE, who=None, labeled_at: str | None = None, seconds=None,
                  annotation=None, supersedes=None) -> dict:
    """One label brought with --labels as a line of marks.jsonl: `source` the file's base name
    (never a path) or FROM_RESULTS; no seconds unless the file says how long the person took.
    From Label Studio (`by`), `who` is the number Label Studio gives the person (never more),
    `labeled_at` when they labelled, `annotation` its number there, and `supersedes` the
    number of the annotation of the same person this one replaced (that one is the line
    before it)."""
    if mark not in ("pass", "fail"):
        raise ValueError("an imported mark must be pass or fail")
    line = {"id": item_id, "mark": mark, "group": group, "at": utc_now(),
            "seconds": _seconds(seconds), "sitting": sitting, "by": by, "from": source}
    for key, value in (("who", who), ("labeled_at", labeled_at), ("annotation", annotation),
                       ("supersedes", supersedes)):
        if value is not None:
            line[key] = value
    return line


def _line(data: dict) -> str:
    """One JSON line; U+2028 and U+2029 escaped, so no reader splits it."""
    return (json.dumps(data, ensure_ascii=False).replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029") + "\n")


def _refused(link: Path, hard: bool = False, base: Path | None = None) -> MarksError:
    """The MarksError that names `link` (`hard`: a file with a second name), from `base` (this
    folder when None) when it is inside it, in the words start_label.refuse_links uses."""
    try:
        shown = Path(os.path.relpath(os.path.abspath(link), base)).as_posix()
    except ValueError:  # Windows: on another drive
        shown = Path(link).as_posix()
    if shown.startswith(".."):
        shown = Path(link).as_posix()
    what = ("is linked to another file" if hard else
            f"is a link to another {'folder' if os.path.isdir(link) else 'file'}")
    error = MarksError(f"{shown} {what}. judgekeeper does not write through links. Remove it, "
                       "then try again.")
    error.link, error.hard = Path(os.path.abspath(link)), hard
    return error


def unsaved_line(path: Path) -> str | None:
    """What --stop says when marks can't be written to `path` (a link there, as append
    refuses it): "Marks can't be saved: ..."; None when they can, or it is not there."""
    if not (Path(path).is_file() or Path(path).is_symlink()):  # a link to nothing is one too
        return None
    try:
        refuse_links_in(Path(path).parent)
        refuse_link(Path(path))
    except MarksError as e:
        return f"Marks can't be saved: {e}"
    return None


def said_from_project(error: MarksError, path: Path) -> str:
    """`error`'s words with its link named from the project whose .judgekeeper/ holds `path`:
    a page runs from another folder (background.start), so its own would be a full path."""
    top = next((f.parent for f in Path(os.path.abspath(path)).parents if f.name == WORKSPACE),
               None)
    if error.link is None or top is None:
        return str(error)
    return str(_refused(error.link, error.hard, top))


def refuse_links_in(folder: Path) -> None:
    """A MarksError when `folder`, or anything in it, is a link."""
    link = link_in(folder)
    if link is not None:
        raise _refused(link)


def refuse_link(path: Path) -> None:
    """A MarksError when the file `path` is a link, or hard linked (a file with a second name
    elsewhere would be written there too)."""
    if os.path.islink(path) or hard_linked(path):
        raise _refused(path, hard=not os.path.islink(path))


WORKSPACE = ".judgekeeper"  # start_label.FOLDER


def _refuse_links(path: Path) -> None:
    """A MarksError when `path`, its folder or a file in it is a link, or `path` is hard
    linked; and when any folder between the project's .judgekeeper/ (itself included) and
    `path` is one: a link at .judgekeeper/fix would take a write to fix/runs/x elsewhere."""
    path = Path(path)
    above = path.parent.parents
    top = next((i for i, folder in enumerate(above) if folder.name == WORKSPACE), None)
    for folder in reversed(above[:top + 1] if top is not None else ()):
        if is_link(folder):
            raise _refused(folder)
    refuse_links_in(path.parent)
    refuse_link(path)


def begin(path: str | Path, head: dict) -> None:
    """Start a new marks file with its header (a file already there is replaced)."""
    path = Path(path)
    _refuse_links(path)
    write_replacing(path, _line(head))


def update_header(path: str | Path, key: str, value: dict) -> None:
    """Set `key` of marks.jsonl's header (its first line) to `value` for the label set an
    import brought: each name under `key` (a file's base name) keeps its own entry. Every mark
    after the header stays as written."""
    path = Path(path)
    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return
    try:
        head = loads(lines[0]) if lines else None
    except ValueError:
        head = None
    if not isinstance(head, dict) or head.get("marks") != VERSION:
        return
    sets = head.get(key) if isinstance(head.get(key), dict) else {}
    head[key] = {**sets, **value}
    _refuse_links(path)
    write_replacing(path, _line(head) + "".join(lines[1:]))


def append(path: str | Path, data: dict) -> None:
    """Add one line to a JSONL file in .judgekeeper/ (marks.jsonl, history.jsonl)."""
    path = Path(path)
    _refuse_links(path)
    with open_private(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(_cut(path) + _line(data))


def append_all(path: str | Path, lines: list[dict]) -> None:
    """Add `lines` to a JSONL file in .judgekeeper/ at once (an import of labels)."""
    if not lines:
        return
    path = Path(path)
    _refuse_links(path)
    with open_private(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(_cut(path) + "".join(_line(x) for x in lines))


def _cut(path: Path) -> str:
    """"\n" when the file's last line was cut (no newline at its end: a full disk, a power
    cut during a write), so that the next line never joins it; else ""."""
    try:
        with open(path, "rb") as f:
            if f.seek(0, os.SEEK_END) == 0:
                return ""
            f.seek(-1, os.SEEK_END)
            return "" if f.read(1) == b"\n" else "\n"
    except FileNotFoundError:
        return ""


@dataclass
class Marks:
    header: dict | None = None
    last: dict[str, dict] = field(default_factory=dict)  # answer id -> its last stamped line
    not_counted: int = 0  # lines without their stamps
    unreadable: int = 0  # lines that can't be read (one cut by a full disk or a power cut)
    unreadable_at: list[int] = field(default_factory=list)  # their line numbers, from 1
    after_result: set[str] = field(default_factory=set)  # changed after the grades were shown
    gap: dict[str, float] = field(default_factory=dict)  # answer id -> seconds since the mark
    # before it in the same sitting, by `at`: the timing when the page sent no `seconds`
    repeats: dict[str, dict] = field(default_factory=dict)  # answer id -> its last repeat line
    slots: set[int] = field(default_factory=set)  # the repeats' slots: each is shown once
    slot_mark: dict[int, str | None] = field(default_factory=dict)  # slot -> its last repeat mark
    line_of: dict[str, int] = field(default_factory=dict)  # answer id -> its last mark's line
    first_mark: dict[str, int] = field(default_factory=dict)  # answer id -> its first Pass or
    # Fail mark's line (a skip before it is not one)
    fresh_mark: dict[str, int] = field(default_factory=dict)  # answer id -> its first Pass or
    # Fail mark's line after its last mark that is neither (taken back, or skipped)
    labels_files: list[str] = field(default_factory=list)  # the base names of the files
    # given with --labels, from every imported line (its "from"), first seen first

    def counted(self) -> dict[str, str]:
        """{answer id: "pass" or "fail"}: the marks that count."""
        return {i: x["mark"] for i, x in self.last.items() if x["mark"] in ("pass", "fail")}


def _stamped(x) -> bool:
    return (isinstance(x, dict) and isinstance(x.get("id"), str) and "mark" in x
            and x["mark"] in MARKS and x.get("by") in COUNTED_BY
            and all(isinstance(x.get(k), str) and x[k] for k in STAMPS))


def _with_reasons(before: dict | None, x: dict) -> dict:
    """An answer's line after `x`: a reason line with the same mark changes only the reasons;
    a line with the same mark keeps them; a new mark drops them."""
    from judgekeeper.reasons import FIELDS

    if before is None or before["mark"] != x["mark"]:
        return x
    if "reasons" in x:
        kept = {k: v for k, v in before.items() if k not in FIELDS}
        return {**kept, **{k: x[k] for k in FIELDS if k in x}}
    if any(k in x for k in FIELDS):
        return x
    return {**x, **{k: before[k] for k in FIELDS if k in before}}


_parsed: dict[str, tuple[bytes, Marks]] = {}  # path -> (its bytes' digest, its marks)
PARSED_KEPT = 4  # files whose last reading is kept


def read(path: str | Path) -> Marks:
    """The marks in `path` (none when it is missing). Parsed once per version of the file:
    a run reads marks.jsonl many times, and with many marks each parse takes seconds. The
    file's bytes decide (a digest), so any change is read again. Each caller gets its own
    copy of the containers."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return Marks()
    key, digest = os.path.abspath(path), hashlib.blake2b(data, digest_size=16).digest()
    hit = _parsed.get(key)
    if hit is None or hit[0] != digest:
        # line by line: a line that is not UTF-8, or holds a NUL, is one unreadable line
        hit = digest, _parse(own_lines(data))
        _parsed.pop(key, None)
        _parsed[key] = hit
        while len(_parsed) > PARSED_KEPT:
            _parsed.pop(next(iter(_parsed)))
    m = hit[1]
    return replace(m, header=dict(m.header) if m.header is not None else None,
                   last=dict(m.last), after_result=set(m.after_result), gap=dict(m.gap),
                   repeats=dict(m.repeats), slots=set(m.slots), slot_mark=dict(m.slot_mark),
                   line_of=dict(m.line_of), first_mark=dict(m.first_mark),
                   unreadable_at=list(m.unreadable_at),
                   fresh_mark=dict(m.fresh_mark), labels_files=list(m.labels_files))


def _parse(lines: list[str | None]) -> Marks:
    out = Marks()
    was: dict[str, str | None] = {}  # answer id -> its mark before the first change after
    last_at: dict[str, datetime] = {}  # sitting -> the time of its last mark
    for n, raw in enumerate(lines):
        if raw is not None and not raw.strip():
            continue
        try:
            if raw is None:
                raise ValueError("not UTF-8")
            x = loads(raw)
        except ValueError:
            out.unreadable += 1
            out.unreadable_at.append(n + 1)
            continue
        if n == 0 and isinstance(x, dict) and x.get("marks") == VERSION:
            out.header = x
        elif _stamped(x) and x.get("repeat") is True:
            out.repeats[x["id"]] = x
            if type(x.get("slot")) is int:
                out.slots.add(x["slot"])
                out.slot_mark[x["slot"]] = x["mark"]
            _timed(out, x, last_at, own=False)
        elif _stamped(x):
            source = x.get("from")
            if (x["by"] in IMPORTED_BY and isinstance(source, str) and source
                    and source != FROM_RESULTS and source not in out.labels_files):
                out.labels_files.append(source)
            before = out.last.get(x["id"])
            if x.get("after_result") is True and x["id"] not in was:
                was[x["id"]] = before and before["mark"]
            out.last[x["id"]] = _with_reasons(before, x)
            if "reasons" not in x:  # a mark, not a reason line
                _timed(out, x, last_at)
                out.line_of[x["id"]] = n
                if x["mark"] in ("pass", "fail"):
                    out.first_mark.setdefault(x["id"], n)
                    out.fresh_mark.setdefault(x["id"], n)
                else:
                    out.fresh_mark.pop(x["id"], None)
        else:
            out.not_counted += 1
    # changed after the grades were shown, and not back to the mark it had then
    out.after_result = {i for i, mark in was.items() if out.last[i]["mark"] != mark}
    return out


def _timed(out: Marks, x: dict, last_at: dict, own: bool = True) -> None:
    """The time since the mark before in the same sitting; `own` False (a repeat): only the
    time the next mark is timed from."""
    at = _at(x["at"])
    if at is None:
        return
    if own and x["sitting"] in last_at and at >= last_at[x["sitting"]]:
        out.gap[x["id"]] = (at - last_at[x["sitting"]]).total_seconds()
    elif own:
        out.gap.pop(x["id"], None)
    last_at[x["sitting"]] = at


_AT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def _at(text) -> datetime | None:
    """A mark's `at` as strptime("%Y-%m-%dT%H:%M:%SZ") reads it (None when it can't): the
    form judgekeeper writes is read directly, being 10 times quicker; any other is left to
    strptime."""
    try:
        if isinstance(text, str) and _AT.fullmatch(text):
            return datetime(int(text[:4]), int(text[5:7]), int(text[8:10]), int(text[11:13]),
                            int(text[14:16]), int(text[17:19]), tzinfo=UTC)
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def made(m: Marks, ids=None) -> dict:
    """How the marks that count (of the answers `ids`, default all) were made: how many, how
    many Pass and Fail, in how many sittings on the page, the middle value of their seconds
    (None when no mark has one), how many took under a second (by `seconds`, else by the time
    since the mark before), the lines not counted, how many were made through a printed link
    or a page the program named in BROWSER opened, how many the person wasn't sure about
    (reasons.UNSURE), how many were changed after the judge's grades were shown, and, when the
    page showed some answers a second time, how many of those (marked Pass or Fail both times
    on the page) were marked differently (`repeats`). Marks brought with --labels count in the
    totals only: their sitting is the import's ("file-..."), never a page's, and they have
    no time."""
    from judgekeeper.reasons import UNSURE

    lines = [m.last[i] for i in m.counted() if ids is None or i in ids]
    page = [x for x in lines if x["by"] == BY]
    seconds = [x["seconds"] for x in page if isinstance(x.get("seconds"), (int, float))]
    timed = seconds + [m.gap[x["id"]] for x in page  # no `seconds`: the time between marks
                       if not isinstance(x.get("seconds"), (int, float)) and x["id"] in m.gap]
    return {"marks": len(lines), "pass": sum(x["mark"] == "pass" for x in lines),
            "fail": sum(x["mark"] == "fail" for x in lines),
            "sittings": len({x["sitting"] for x in page}),
            "seconds": round(statistics.median(seconds)) if seconds else None,
            "under_second": sum(s < 1 for s in timed), "not_counted": m.not_counted,
            "printed": sum(x.get("link") == PRINTED for x in lines),
            "browser_env": sum(x.get("link") == BROWSER_ENV for x in lines),
            "unsure": sum(UNSURE in (x.get("reasons") or []) for x in lines),
            "after_result": sum(x["id"] in m.after_result for x in lines),
            # only when there are some: result.json stays as it was for everyone else
            **({"asked": asked} if (asked := sum(x.get("link") == ASKED for x in lines)) else {}),
            **({"repeats": repeats} if (repeats := _repeats(m, ids)) else {})}


def _repeats(m: Marks, ids=None) -> dict | None:
    """{"seen", "changed"}: the answers marked Pass or Fail on the page and again, as a
    repeat, and how many of them the second time differently; None when there are none."""
    pairs = [(m.last[i]["mark"], x["mark"]) for i, x in m.repeats.items()
             if (ids is None or i in ids) and x["mark"] in ("pass", "fail")
             and i in m.last and m.last[i]["mark"] in ("pass", "fail") and m.last[i]["by"] == BY]
    if not pairs:
        return None
    return {"seen": len(pairs), "changed": sum(a != b for a, b in pairs)}


def imported(m: Marks, ids=None) -> dict | None:
    """The marks that count (of the answers `ids`, default all) brought with --labels: how
    many, how many Pass and Fail, and where from (each import's "from", first seen first);
    None when there are none."""
    lines = [m.last[i] for i in m.counted() if (ids is None or i in ids)]
    lines = [x for x in lines if x["by"] in IMPORTED_BY]
    if not lines:
        return None
    sources = [x.get("from") for x in lines if isinstance(x.get("from"), str) and x["from"]]
    return {"marks": len(lines), "pass": sum(x["mark"] == "pass" for x in lines),
            "fail": sum(x["mark"] == "fail" for x in lines),
            "from": list(dict.fromkeys(sources))}


def not_counted_line(n: int) -> str | None:
    if not n:
        return None
    if n == 1:
        return f"1 line in {FILE} was not made on the page and is not counted."
    return f"{n} lines in {FILE} were not made on the page and are not counted."


def unreadable_line(m: Marks) -> str | None:
    """Said once by the run that reads the marks: which lines can't be read, left out."""
    if not m.unreadable_at:
        return None
    return not_marks_line(m.unreadable_at, f".judgekeeper/{FILE}")

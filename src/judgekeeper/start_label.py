"""Marking with `judgekeeper`: the queue, the `.judgekeeper/` folder, the session the marking
page writes to, and the result.

The queue: a seeded shuffle of the LLM-as-a-judge's passes and fails. It starts with blocks of
10 with 5 from each, so both kinds are seen early; the rest is spread to the end, so the last
answers hold both kinds and their place never gives the grade away. The seed is saved, so it
can be rebuilt.
`.judgekeeper/` holds start.json, pool.jsonl and pool-judge.jsonl (written when marking
starts or a batch joins), marks.jsonl (written by the page), the anchors, judge-check files,
result.json, report.html and history.jsonl, and fix/. Its .gitignore keeps the answers off Git.

report.html is written first, then the history line, then result.json, so a run stopped
half way is repaired by the next. A cloned project controls `.judgekeeper/`: a link in it
stops judgekeeper (`refuse_links`). Most files are written as a new file renamed over the old
one, which replaces a link instead of following it; marks.jsonl, history.jsonl and page.log
are added to, so a link there is refused before anything is written. Every string from a
results file is scrubbed of credentials before it is written.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import random
import re
import secrets
from pathlib import Path

from judgekeeper import __version__, batches, judge_check, marks, reasons, targets, weighted
from judgekeeper.anchors import canonical_hash
from judgekeeper.fingerprint import JudgeFingerprint, rule_hash, utc_now
from judgekeeper.judgments import judgment_to_record, write_run
from judgekeeper.label import LabelSession, item_keys
from judgekeeper.records import AGENT_FIELDS
from judgekeeper.redact import scrub, scrub_fingerprint, scrub_value, visible
from judgekeeper.runners.base import Judgment
from judgekeeper.table import guard_cell, write_anchor_file
from judgekeeper.textio import (
    file_stamp,
    hard_linked,
    jsonl_lines,
    link_in,
    loads,
    make_private,
    percent,
    plural,
    program,
    read_cached,
    shown_from_here,
    write_replacing,
)

FOLDER = ".judgekeeper"
BLOCK = 10
ROUGH = targets.ROUGH
GITIGNORE = ("# judgekeeper's files hold your answers. Commit them only if your data "
             "may live here.\n*\n!.gitignore\n!judge.json\n!history.jsonl\n")
# The exact text of an earlier .gitignore, by its SHA-256 (its first line has older words)
OLD_GITIGNORE_SHA256 = "fbefa615c803cdd5410b6da92a3d848d329dcb64930a47830f9e834fa4d44663"
LINK = ("{path} is a link to another {kind}. judgekeeper does not write through links. "
        "Remove it, then run `{program}` again.")
HARD_LINK = ("{path} is linked to another file. judgekeeper does not write through links. "
             "Remove it, then run `{program}` again.")
SAVED_NOTE = ("Saved in {folder}/. It holds your answers' text: commit it only if your data "
              "may live in your repo.")


def shown_folder(ws: Workspace) -> str:
    """The workspace folder as the person finds it from where they ran start: .judgekeeper
    here, else as a line names a path (textio.shown_from_here): from here when the two share
    a folder below the home folder's parents, else `~/...`, else its name. Never the whole
    path nor the user name."""
    here = Path.cwd().resolve() / FOLDER
    folder = ws.dir.resolve()
    if folder == here:
        return FOLDER
    return shown_from_here(folder)


# The three headlines, the same in the terminal and on the result page (report_page.STATES)
GOOD = "Your LLM-as-a-judge is good enough to use."
NEEDS = "Your LLM-as-a-judge needs work."
EARLY = "Too early to tell."
BEST_SO_FAR = "The numbers below are your best estimate so far."
NARROW = "Mark more answers to narrow the ranges."
MARK_MORE = f"{BEST_SO_FAR} {NARROW}"
TO_A_RESULT = "Mark more answers to get a result."  # the result page before any numbers; 1.1.0's
VERDICTS = {  # the result line (targets.level decides)
    "gate": GOOD,
    "check": f"{EARLY} {MARK_MORE}",
    "not_gate": NEEDS,
    "too_early": f"{EARLY} {MARK_MORE}",
    None: "Mark a few more answers to see your result.",
}
ALL_LABELED = "Every saved answer is marked. Run your eval again for more answers, then:"
# Every answer marked, and a result still needs more: the same words in the terminal, `mark`,
# the Measure screen, the marking page's end card and the result page
ALL_MARKED = "You've marked every answer: {marks}."
NEEDS_EACH = " A result needs at least {n} of each."
NEEDS_ONE = " Your result comes once you mark a new answer {other}."  # one grade for all
EVERY_MARKED = "You marked every answer."  # the page's line once a result is ready
# The marking page, once there is a coloured verdict (good enough or needs work) and, from the
# first numbers (ROUGH of each kind) until then, the line under its bar
READY = "Your result is ready."
FIRST_NUMBERS = "Your first numbers are in. Too early to tell: keep marking."
# The marking page while the LLM-as-a-judge's groups still lack marks: no count. A count by
# group moves only when the answer just marked is in that group, so it shows its hidden grade
KEEP_MARKING = "Keep marking. Your result needs more answers."
# Under the two main lines on the result page and in the terminal: why the result line can
# still say too early to tell when a range on screen is above the bar (weighted.VERDICT_LEVEL)
WIDER_ONLY = "The result line uses wider ranges than these, so a lucky streak can't decide it."
WIDER_PAGE = "The result uses wider ranges than these, so a lucky streak can't decide it."  # no line
AFTER_EVERY_MARK = " You can look after every mark."


def wider(r: dict, page: bool = False) -> str:
    """WIDER_ONLY (WIDER_PAGE on the result page and report.html, which have no result line)
    and AFTER_EVERY_MARK, without it while a new mark could only wait (only_wait)."""
    first = WIDER_PAGE if page else WIDER_ONLY
    return first if r.get("only_wait") else first + AFTER_EVERY_MARK
# Under the disagreements ({n}: how many), the terminal and report.html say these two lines
SAY_WHY_RUN = "To tell judgekeeper why you disagree on {n} of them{have}, run `{command}`."
SAY_WHY_RUN_ONE = "To tell judgekeeper why you disagree on this one{have}, run `{command}`."
SAY_WHY_HAVE = " ({k} more already {verb} a reason)"
SAY_WHY_FIX = "`{fix}` uses your reasons to find where your LLM-as-a-judge goes wrong."
NEXT_ALL_MARKED = ("run your eval on more questions, then run `{command}`. New answers are "
                   "added to the ones you marked.")
# Too early to tell, and only skipped answers left to mark (only_skipped): the result line in
# the terminal and report.html, the marking page's bar and end card, in the same words
ONLY_SKIPPED = ("The only {answers} left {are_is} {the_one} you skipped. Mark {them} now, or run "
                "your eval on more questions.")
ONLY_SKIPPED_CARD = ONLY_SKIPPED
NEXT_ONLY_SKIPPED = ("mark {the_one} you skipped with `{command}`. Or run your eval on more "
                     "questions, then run that command again. New answers are added to the ones "
                     "you marked.")
# ...said by `mark`, whose page is open: on the page, never the run just made again
NEXT_ONLY_SKIPPED_PAGE = "mark {the_one} you skipped on the page, or " + NEXT_ALL_MARKED
SAID = {"tpr": "Pass", "tnr": "Fail"}  # what the person said, per rate
DID = {"tpr": "passed", "tnr": "failed"}
TOO_EARLY = "too early to tell"
# How the numbers are worked out: one more whenever the Measure maths changes. A result saved
# with another (or none) is worked out again from the marks before it is shown.
NUMBERS_VERSION = 4
WORKED_OUT_AGAIN = "Your numbers were worked out again with this version of judgekeeper."


class Workspace:
    """The `.judgekeeper/` folder of one project, or (`folder`) another folder holding a
    check of its own, such as a new judge's confirmation check."""

    def __init__(self, root: str | Path, folder: str | Path | None = None):
        self.root = Path(root)
        self.dir = Path(folder) if folder is not None else self.root / FOLDER
        self.start = self.dir / "start.json"
        self.pool = self.dir / "pool.jsonl"
        self.pool_judge = self.dir / "pool-judge.jsonl"
        self.marks = self.dir / marks.FILE
        self.labels = self.dir / "labels.csv"  # marks file of an earlier layout: never read
        self.anchors = self.dir / "anchors.jsonl"
        self.result_json = self.dir / "result.json"
        self.report_html = self.dir / "report.html"
        self.result_html = self.dir / "result.html"  # the old name: removed when a result is saved
        self.history = self.dir / "history"
        self.history_jsonl = self.dir / "history.jsonl"
        self.ready_seen = self.dir / "ready-seen.json"  # the marking page showed a verdict
        self.link_said = self.dir / "link-said.json"  # the link notes the terminal said
        self.judge_check_json = self.dir / judge_check.JSON_FILE
        self.judge_check_csv = self.dir / judge_check.CSV_FILE

    def data(self) -> dict:
        return loads(self.start.read_text(encoding="utf-8"))

    def cached_data(self) -> dict:
        """start.json, parsed again only when it changed: for reading only (it is shared)."""
        return read_cached(self.start, _load_start)

    def cached_strata(self) -> tuple:
        """batches.strata of start.json, worked out again only when it changed: read only."""
        return read_cached(self.start, _start_strata)


def _load_start(path: Path) -> dict:
    return loads(path.read_text(encoding="utf-8"))


def _start_strata(path: Path) -> tuple:
    return batches.strata(read_cached(path, _load_start))


def refuse_links(ws: Workspace, command: str | None = None) -> None:
    """Stop (StartError) when `ws.dir`, or anything in it, is a link, or when page.log, which
    the page adds to, has a second name (a hard link). `command`: what to run again (the
    command as typed), else program()."""
    from judgekeeper.background import LOG
    from judgekeeper.start import StartError

    def shown(path: Path) -> str:
        try:
            return path.relative_to(ws.root).as_posix()
        except ValueError:
            return str(path)

    link = link_in(ws.dir)
    if link is not None:
        raise StartError(LINK.format(path=shown(link),
                                     kind="folder" if link.is_dir() else "file",
                                     program=command or program()))
    if hard_linked(ws.dir / LOG):
        raise StartError(HARD_LINK.format(path=shown(ws.dir / LOG),
                                          program=command or program()))


def check_writable(ws: Workspace) -> None:
    """StartError when judgekeeper can't write in `ws.dir` (a read-only .judgekeeper/): the
    same words wherever the first write would have failed."""
    from judgekeeper.start import StartError
    from judgekeeper.textio import WORKSPACE_DENIED, WORKSPACE_DENIED_NEXT

    try:
        if ws.dir.is_dir() and not ws.dir.is_symlink() and not os.access(ws.dir, os.W_OK):
            raise StartError(WORKSPACE_DENIED, WORKSPACE_DENIED_NEXT)
    except OSError:
        return


def make_folder(ws: Workspace) -> None:
    """Make `ws.dir` (after `refuse_links`), with its .gitignore when a first check starts in
    the project's own folder and it has none. One holding exactly the text of
    the earlier .gitignore (OLD_GITIGNORE_SHA256) is replaced; any other is left alone."""
    refuse_links(ws)
    make_private(ws.dir)
    gitignore = ws.dir / ".gitignore"
    if ws.dir != ws.root / FOLDER:
        return
    if not ws.start.is_file() and not os.path.lexists(gitignore):
        write_replacing(gitignore, GITIGNORE)
    elif gitignore.is_file() and not gitignore.is_symlink():
        try:  # the earlier .gitignore was written with the system's line endings
            text = gitignore.read_text(encoding="utf-8")
            old = hashlib.sha256(text.encode("utf-8")).hexdigest() == OLD_GITIGNORE_SHA256
        except (OSError, ValueError):
            old = False
        if old:
            write_replacing(gitignore, GITIGNORE)


def _scrubbed(value):
    """`value` with every string in it scrubbed of credentials."""
    return scrub_value(value)


def _write_json(path: Path, data) -> None:
    write_replacing(path, json.dumps(_scrubbed(data), indent=2, ensure_ascii=False) + "\n")


RECHECK = "recheck"  # start.json: the check a run gave as Next after the answers were graded again


def _last_check_time(ws: Workspace) -> str | None:
    from judgekeeper import check

    checks = check._history(ws)
    return str(checks[-1].get("time")) if checks else None


def keep_recheck(ws: Workspace, command: str | None) -> None:
    """The check a run gave as its Next after the answers were graded again (None: none),
    kept for the result page and report.html, which read no results: they name it too,
    until a check is made (recheck_of)."""
    try:
        data = ws.data()
    except (OSError, ValueError):
        return
    entry = {"command": command, "after": _last_check_time(ws)} if command else None
    if data.get(RECHECK) == entry:
        return
    if entry is None:
        data.pop(RECHECK, None)
    else:
        data[RECHECK] = entry
    _write_json(ws.start, data)


def recheck_of(ws: Workspace) -> str | None:
    """keep_recheck's command, while no check was made since; else None."""
    try:
        entry = ws.data().get(RECHECK)
    except (OSError, ValueError, AttributeError):
        return None
    if not (isinstance(entry, dict) and isinstance(entry.get("command"), str)):
        return None
    return entry["command"] if entry.get("after") == _last_check_time(ws) else None


# The queue -------------------------------------------------------------------------------

AHEAD = 100  # answers past the furthest one marked that the page gets at once
# Repeats: from REPEAT_FROM page marks on, one answer in about REPEAT_EVERY comes back a second
# time (its card says so; never one of the last REPEAT_GAP marked), so the result can say how
# often the person marks the same answer differently. Only the first mark counts.
REPEAT_FROM = 10
REPEAT_EVERY = 20
REPEAT_GAP = 5
SLIP_FROM = 20  # repeats before the result says what a perfect judge would show at that rate


def build_queue(answers, seed: int) -> list[dict]:
    """[{"id", "group"}] for every answer in the pool, in the order the page shows them.

    First the same number of each kind, 5 and 5 to a block: ROUGH of each (what a first
    result needs), or all but one of the smaller kind when it has no more than ROUGH, so one
    is left for the end. Then the rest in blocks of about BLOCK, each kind spread evenly over
    them, its last answer in the last block. Each block is shuffled."""
    rng = random.Random(seed)
    left = {g: sorted(a.id for a in answers if a.verdict == g) for g in ("pass", "fail")}
    for ids in left.values():
        rng.shuffle(ids)
    half = BLOCK // 2
    blocks = []
    first = max(0, min(ROUGH, *(len(ids) - 1 for ids in left.values())))
    for start in range(0, first, half):
        blocks.append([(g, i) for g in ("pass", "fail")
                       for i in left[g][start:min(start + half, first)]])
    rest = {g: ids[first:] for g, ids in left.items()}
    n = math.ceil(sum(map(len, rest.values())) / BLOCK)
    spread = [[] for _ in range(n)]
    for g, ids in rest.items():  # its k-th of m answers in block ceil(k * n / m)
        for k, i in enumerate(ids, 1):
            spread[math.ceil(k * n / len(ids)) - 1].append((g, i))
    queue = []
    for block in blocks + spread:
        rng.shuffle(block)
        queue += [{"id": i, "group": g} for g, i in block]
    return queue


# Starting to label -----------------------------------------------------------------------

def save_judge_check(ws: Workspace, found) -> None:
    """judge-check.json (the counts and each answer found) and judge-check.csv (the same
    answers with their text) for `found.check`, scrubbed; CSV cells guarded as labels.csv's."""
    check = found.check
    if check is None:
        return
    if not judge_check.has_rows(check.block()):  # nothing to list: no file, no stale list
        for stale in (ws.judge_check_json, ws.judge_check_csv):
            if stale.is_file() and not stale.is_symlink():
                stale.unlink()
        return
    make_folder(ws)
    _write_json(ws.judge_check_json, check.to_json())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(judge_check.CSV_COLUMNS)
    for x in check.findings:
        w.writerow([guard_cell(scrub(v) or "") for v in (
            x.id, x.problem, x.tool_counted_as or "", x.judge_decision, x.judge_reason,
            display(x.input), display(x.output))])
    write_replacing(ws.judge_check_csv, buf.getvalue(), newline="")


def prepare(found, say, ws: Workspace | None = None, keep_marks: bool = False) -> Workspace:
    """Write start.json, pool.jsonl and pool-judge.jsonl for `found` (a start.Found), in `ws`
    (default: the project's `.judgekeeper/`). Answers with no grade: no_grades.prepare.

    When start.json already holds the same pool (the same answers with the same verdicts),
    its seed and queue are kept, so labeling again carries on where it stopped. `keep_marks`:
    marks.jsonl stays as it is (marks made with no grade, no_grades.to_graded).
    """
    from judgekeeper import no_grades
    from judgekeeper.labels import left_kept
    from judgekeeper.start import StartError

    ws = ws or Workspace(found.root)
    refuse_links(ws)
    if not getattr(found, "graded", True):
        no_grades.prepare(found, ws)
        return ws
    answers = {a.id: a for a in found.pool.answers}
    old = ws.data() if ws.start.is_file() else None
    groups = {a.id: a.verdict for a in found.pool.answers}
    same = old is not None and {q["id"]: q["group"] for q in old["queue"]} == groups
    if same:
        seed, queue, started = old["seed"], old["queue"], old.get("started_at")
    else:
        if not keep_marks and ws.marks.is_file() and marks.read(ws.marks).counted():
            raise StartError(f"{FOLDER}/{marks.FILE} holds marks for other results; nothing "
                             f"was changed. To start over, run {program()} --new (your marks "
                             f"move to {FOLDER}/previous-<date>/).")
        seed = secrets.randbelow(2**31)
        queue, started = build_queue(found.pool.answers, seed), None
    first = old is None
    make_folder(ws)

    pool, records = [], []
    for q in queue:
        a = answers[q["id"]]
        pool.append({"id": a.id, "input": a.input, "output": a.output, **a.agent,
                     **({"case": a.case} if a.case else {}),  # project.same_questions
                     **({"turns": a.turns} if a.turns else {})})  # shown on the page
        records.append(judge_record(a, found))
    pool = _scrubbed(pool)
    write_replacing(ws.pool, "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in pool))
    pool_sha = canonical_hash(pool)
    source = {"kind": found.tool, "file": ", ".join(found.used), "metric": found.metric}
    write_run(ws.pool_judge, 1, pool_sha, JudgeFingerprint.from_dict(found.fingerprint),
              records, source=source)
    save_judge_check(ws, found)

    newest = found.results[0]
    p = found.pool
    _write_json(ws.start, {
        "judgekeeper_version": __version__,
        "tool": found.tool,
        "results_files": found.used,
        "results_date": f"{newest.date():%Y-%m-%d %H:%M}",
        "metric": found.metric,
        "judge": found.judge,
        "rule": found.rule,
        "description": found.description,
        "app_version": found.app_version,
        **({"mlflow_store": found.store} if found.store else {}),
        **({"experiment": found.experiment} if getattr(found, "experiment", None) else {}),
        **({"given": found.given} if getattr(found, "given", None) else {}),
        "fingerprint": scrub_fingerprint(found.fingerprint),
        "pass_mark": found.pass_mark,
        "one_rule": found.one_rule,
        **({"task_file": found.task_file} if found.task_file else {}),
        **({"rule_field": found.rule_field} if found.rule_field else {}),
        # --label-map as given: later runs without it read the results the same way
        **({"label_map": found.label_map} if getattr(found, "label_map", None) else {}),
        "pool": {"answers": len(p.answers), "pass": p.n_pass, "fail": p.n_fail},
        "pool_sha256": pool_sha,
        "left": left_kept(p.left),  # labels for these: not graded, after a regrade too
        "left_out": {"no_clear_verdict": p.n_unclear, "unmapped_values": p.unmapped,
                     "repeats_merged": p.n_merged, "human_labels_not_used": p.n_human},
        **({"judge_check": found.check.block()} if found.check is not None else {}),
        "seed": seed,
        "queue": queue,
        **({"runs": runs} if (runs := repeat_runs(p)) else {}),
        "started_at": started or utc_now(),
        "updated_at": utc_now(),
    })
    if not ws.marks.is_file() or not same and not keep_marks:
        begin_marks(ws)
    if first:
        say(SAVED_NOTE.format(folder=shown_folder(ws)))
    return ws


def repeat_runs(pool) -> dict:
    """{answer id: [its run, how many runs]} for each answer the LLM-as-a-judge graded more
    than once with different grades (start.build_pool's split: the first run keeps the id,
    run k is "<id>#k"). The marking page says "Run 2 of 3: graded differently" on its card;
    never the grade."""
    ids = {a.id for a in pool.answers}
    runs = {(key if k == 1 else f"{key}#{k}"): [k, n] for key, (n, _, _) in pool.split.items()
            for k in range(1, n + 1)}
    return {i: run for i, run in runs.items() if i in ids}


def judge_record(a, found) -> dict:
    """pool-judge.jsonl's line for the answer `a` (a start.Answer) of `found`: its verdict,
    score and reason, with its fingerprint (the model given by the person, when given)."""
    given = found.fingerprint.get("model_source") is not None
    fp = a.fingerprint.with_(model=found.fingerprint["model"]) if given else a.fingerprint
    return judgment_to_record(a.id, Judgment(verdict=a.verdict, raw_score=a.score,
                                             rationale=a.reason), fp)


def judge_of(data: dict) -> dict:
    """The judge as start.json keeps it, as marks.jsonl's header and history.jsonl say it."""
    fp = data.get("fingerprint") or {}
    return {"tool": data.get("tool"), "model": fp.get("model"),
            "rule_hash": rule_hash(data.get("rule")), "pass_mark": data.get("pass_mark"),
            "fingerprint": fp}


def write_model(ws: Workspace, found) -> None:
    """The model given with --judge-model (found.fingerprint) for a judge whose results name
    none, after marking started: start.json, pool-judge.jsonl, result.json and report.html
    name it now (judge.json: judge_setup.save). The same judge and grades, so nothing else."""
    from judgekeeper.judgments import read_run

    model = found.fingerprint["model"]
    data = ws.data()
    data.update(judge=found.judge, fingerprint=scrub_fingerprint(found.fingerprint))
    _write_json(ws.start, data)
    head, records = read_run(ws.pool_judge)
    lines = [{**rec, "fingerprint": {**rec["fingerprint"], "model": model}}
             for rec in records.values()]
    fp = JudgeFingerprint.from_dict({**head["fingerprint"], "model": model,
                                     "model_source": found.fingerprint.get("model_source")})
    write_run(ws.pool_judge, head.get("run", 1), head.get("anchors_sha256", ""), fp, lines,
              source=head.get("source"), normaliser=head.get("normaliser"))
    judge = judge_of(data)
    _name_judge(ws.marks, judge, lambda x: "marks" in x)  # the header
    _name_judge(ws.history_jsonl, judge, lambda x: x.get("kind") == "result")
    try:
        r = loads(ws.result_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(r, dict) and isinstance(r.get("judge"), dict):
        r.update(fingerprint=data["fingerprint"], judge={**r["judge"], "name": data["judge"]})
        _write_json(ws.result_json, r)
        write_report(ws)


def _name_judge(path: Path, judge: dict, which) -> None:
    """In marks.jsonl or history.jsonl, the judge of each line `which` picks that names no
    model yet becomes `judge` (write_model: the same judge and grades, its model now known).
    Every other line stays as written."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return
    out, changed = [], False
    for line in lines:
        try:
            x = loads(line)
        except ValueError:
            x = None
        if (isinstance(x, dict) and which(x) and isinstance(x.get("judge"), dict)
                and x["judge"].get("model") is None):
            line, changed = marks._line({**x, "judge": judge}), True
        out.append(line)
    if changed:
        marks._refuse_links(path)
        write_replacing(path, "".join(out))


def begin_marks(ws: Workspace) -> None:
    """A new marks.jsonl, its header from start.json: marking starts."""
    data = ws.data()
    marks.begin(ws.marks, _scrubbed(marks.header(judge=judge_of(data), pool=data["pool"],
                                                 results=data.get("results_files") or [])))


# The session the page writes to ----------------------------------------------------------

def display(value) -> str:
    """An input or output as text for the page: a string as written; a dict of fields (such
    as promptfoo's vars) as one `name: value` line each; chat messages (an Inspect AI input)
    as their text (_chat_text)."""
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    if isinstance(value, dict):
        return "\n".join(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}"
                         for k, v in value.items())
    chat = _chat_text(value)
    return chat if chat is not None else json.dumps(value, ensure_ascii=False, indent=2)


def conversation_text(raw: dict) -> str | None:
    """A DeepEval conversation's turns as text, one "role: text" line each, as the result page,
    report.html and fix's files show its answer; None for any other answer. As the marking
    page reads one (mark_page's turns()): no answer text of its own, and its turns beside a
    scenario (`turns`) or as JSON text in its question. Its scenario stays the question."""
    if display(raw.get("output")).strip():
        return None
    said = raw.get("turns")
    if not isinstance(said, list):
        value = raw.get("input")
        if not (isinstance(value, str) and value.startswith("[")):
            return None
        try:
            said = json.loads(value)
        except ValueError:
            return None
    if not (isinstance(said, list) and said and all(
            isinstance(t, dict) and isinstance(t.get("role"), str)
            and isinstance(t.get("content"), str) for t in said)):
        return None
    return "\n".join(f"{t['role']}: {t['content']}" for t in said)


def shown_answer(raw: dict, item_id: str) -> str:
    """The answer as the result page and the files show it: a conversation's turns
    (conversation_text), else as the marking page shows it (answer_or_id)."""
    return conversation_text(raw) or answer_or_id(raw, item_id)


def answer_or_id(raw: dict, item_id: str) -> str:
    """The answer as the pages show it; for an answer with no question, no answer text and no
    steps (a records line with only an id), its id, so each card tells itself apart."""
    output = display(raw.get("output"))
    if output.strip() or display(raw.get("input")).strip() or raw.get("trajectory"):
        return output
    return f"id: {item_id}"


# A chat message's part that is not text, as the page names it (one, several)
NOT_TEXT = {"image": ("image", "images"), "audio": ("audio clip", "audio clips"),
            "video": ("video", "videos"), "document": ("document", "documents")}


def _chat_text(value) -> str | None:
    """Chat messages (each a dict with a role and a content) as text: each text part in
    order (after its role, "user: ", when there are several messages), then the other parts
    counted, as "(1 image, not shown)". None when `value` is not such messages, or holds no
    part judgekeeper can name."""
    if not (isinstance(value, list) and value and all(
            isinstance(m, dict) and "role" in m and "content" in m for m in value)):
        return None
    texts, other = [], {}
    for m in value:
        parts = [{"type": "text", "text": m["content"]}] if isinstance(m["content"], str) \
            else m["content"] if isinstance(m["content"], list) else []
        for part in parts:
            kind = part.get("type") if isinstance(part, dict) else None
            if kind == "text" and isinstance(part.get("text"), str) and part["text"].strip():
                texts.append(f"{m['role']}: {part['text']}" if len(value) > 1 else part["text"])
            elif isinstance(kind, str):
                name = NOT_TEXT.get(kind, ("other part", "other parts"))
                other[name] = other.get(name, 0) + 1
    if other:
        texts.append("(" + ", ".join(f"{n} {name[n != 1]}" for name, n in other.items())
                     + ", not shown)")
    return "\n\n".join(texts) if texts else None


# A field that sets the scene goes last, even when its name also holds an asked word
# (system_prompt, agent_prompt, context_input); checked first.
BACKGROUND = frozenset({"system", "context", "agent", "assistant", "instruction",
                        "instructions", "persona", "policy", "document", "documents", "docs",
                        "guideline", "guidelines", "knowledge", "rules", "reference",
                        "background"})
# A field the user's question is in: first, those named question or query before the others.
# A bare `user` (often an id or a name) is none: user_message and user_input are by their
# other word.
ASKED_FIRST = frozenset({"question", "query"})
ASKED = ASKED_FIRST | {"input", "prompt", "message", "request", "ask"}
SHORT_FIELD = 140  # characters of a field that reads as one line


def _field_order(pair: list[str]) -> tuple[int, int, int]:
    """Where a named value goes: one that looks like the user's question first (its name has
    an ASKED word and no BACKGROUND word; question or query before the others, then the
    shorter), then short ones, then long ones and those that set the scene (BACKGROUND). The
    rest keep their order."""
    words = set(re.findall(r"[a-z]+", pair[0].lower()))
    if words & BACKGROUND:
        return 2, 0, 0
    if words & ASKED:
        return 0, 0 if words & ASKED_FIRST else 1, len(pair[1])
    return (1 if len(pair[1]) <= SHORT_FIELD and "\n" not in pair[1] else 2), 0, 0


def say_why_run(n: int, command: str, have: int = 0) -> str:
    """The line that asks why, for `n` disagreements: "on this one" for one; `have`: those
    listed that already have a reason."""
    said = SAY_WHY_HAVE.format(k=have, verb="has" if have == 1 else "have") if have else ""
    return (SAY_WHY_RUN_ONE if n == 1 else SAY_WHY_RUN).format(n=n, command=command,
                                                               have=said)


def question_view(value):
    """A question as the page shows it: text as written; of a set of named values (such as
    promptfoo's vars), one value alone, or several as [[name, value as text], ...], the
    question-like one first (_field_order; the rest as written). Only the reader's own named
    values are fields: text is never split by its "name:" lines."""
    if isinstance(value, dict) and len(value) > 1:
        return sorted([[str(k), v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)]
                       for k, v in value.items()], key=_field_order)
    if isinstance(value, dict) and value:
        value = next(iter(value.values()))
    return display(value)


def _fields_index(path: Path) -> dict[str, dict]:
    """{a question's text as matched: its named values} for every answer in pool.jsonl asked by
    two or more named values (such as promptfoo's vars), by its whole text and as
    marked-answers.csv holds it (check._marked_question)."""
    from judgekeeper.check import _marked_question

    out: dict[str, dict] = {}
    for line in jsonl_lines(path.read_text(encoding="utf-8")):
        if not line.strip():
            continue
        value = loads(line).get("input")
        if isinstance(value, dict) and len(value) > 1:
            for text in _marked_question(value):
                out.setdefault(text, value)
    return out


def shown_question(ws: Workspace, value, output=None):
    """A question as the pages show it (question_view), the marking page, its list and the
    result page alike: of the answer `output` graded again from marked-answers.csv, the
    question alone (fix.asked). A question that is exactly the text of one judgekeeper
    already holds as named values (a grade of marked-answers.csv again hands those back as
    one text) shows with those names. Text is never split by its own "name:" lines."""
    from judgekeeper.check import _questions
    from judgekeeper.fix import asked

    value = asked(value, output)
    texts = _questions(value)
    if any(": " in t for t in texts) and ws.pool.is_file():
        try:
            known = read_cached(ws.pool, _fields_index)
        except (OSError, ValueError, KeyError, AttributeError):
            known = {}
        for text in sorted(texts):
            if text in known and known[text] is not value:
                return question_view(known[text])
    return question_view(value)


def coloured(r: dict) -> bool:
    """Whether the result has a coloured verdict: good enough or needs work."""
    return r["check"] != "too_few" and r.get("verdict_level") in ("gate", "not_gate")


def without_mark_more(verdict: str) -> str:
    """The result line without its ask to mark more, in a saved result's older words too."""
    for ask in (MARK_MORE, BEST_SO_FAR, TO_A_RESULT):  # BEST_SO_FAR alone: exact numbers
        verdict = verdict.replace(f" {ask}", "")
    return verdict


def few_answers(session: StartSession) -> bool:
    """targets.few_answers for every answer to mark, each batch's too."""
    grades = list(session.groups.values())
    return targets.few_answers(grades.count("pass"), grades.count("fail"))


def status_line(r: dict) -> str:
    """How far along a check is, in the words the person reads (no targets, no numbers):
    ready only with a coloured verdict; from the first numbers until then, too early to tell.
    The count behind it is targets.check's."""
    if r["check"] == "too_few":
        return VERDICTS[None]
    return READY if coloured(r) else FIRST_NUMBERS


def progress_status(n_pool_pass: int, n_pool_fail: int, n_p: int, c_p: int, n_f: int,
                    c_f: int) -> dict:
    """The line under the meters on the labeling page (status_line), and whether a result is
    ready: from the marks in each group, as the result counts them (one batch)."""
    return strata_status([(1, "pass", n_pool_pass, n_p, c_p), (1, "fail", n_pool_fail, n_f, c_f)])


def has_result(strata: list[tuple[int, str, int, int, int]]) -> bool:
    """Whether the marks in these strata (batches.counted_strata) give a first result: the
    counts targets.check asks for, of each kind and in each of the judge's groups."""
    correct = sum(s[4] for s in strata)
    groups = {g: (sum(s[3] for s in strata if s[1] == g), sum(s[2] for s in strata if s[1] == g))
              for g in ("pass", "fail")}
    return targets.check(correct, sum(s[3] for s in strata) - correct, groups)["check"] != "too_few"


def strata_status(strata: list[tuple[int, str, int, int, int]]) -> dict:
    """progress_status from the marks in each stratum, as the result counts them
    (batches.counted_strata). Under ROUGH marks of each kind there is no result yet, a count
    rule (targets.check): no range is drawn. `first`: the first numbers are in; `ready`: a
    coloured verdict, whose words are `headline`."""
    if not has_result(strata):
        return {"text": VERDICTS[None], "first": False, "ready": False, "headline": None}
    return status_of(describe(weighted.stratified(strata)))


def status_of(r: dict) -> dict:
    """strata_status from a result's numbers (result_numbers)."""
    ready = coloured(r)
    return {"text": status_line(r), "first": r["check"] != "too_few", "ready": ready,
            "headline": r["verdict"] if ready else None}


def import_check(m: marks.Marks, data: dict, ids: set,
                 markable: bool = False) -> tuple[dict | None, int, dict | None]:
    """The marks brought with --labels among `ids` (marks.imported), the page marks a coloured
    verdict still needs to check them (labels.still_needed: from the answers left in the
    batches the result is on), and the group where they don't
    look like the page marks (labels.looks_off): (None, 0, None) without any. An answer whose
    mark waits (batches.graded) is still left, so the check holds while marks wait;
    `markable`: only the answers a page mark can count on now (the gate line's number)."""
    from judgekeeper import labels as labels_mod

    imported = marks.imported(m, ids=ids)
    if not imported:
        return None, 0, None
    counts, left = _import_left(m, data, ids, markable)
    needed = labels_mod.still_needed({g: sum(c["page"]) for g, c in counts.items()}, left)
    return imported, needed, labels_mod.looks_off(counts)


def stuck_groups(m: marks.Marks, data: dict, ids: set) -> list[str]:
    """The groups where the check of the imported marks (import_check) still needs page
    marks, but every answer left waits (earlier_grades): no page mark can finish the check
    until the new LLM-as-a-judge grades them. [] without imported marks."""
    from judgekeeper import labels as labels_mod

    if not data.get("earlier_grades") or not marks.imported(m, ids=ids):
        return []
    counts, every = _import_left(m, data, ids, markable=False)
    _, markable = _import_left(m, data, ids, markable=True)
    return [g for g in ("pass", "fail")
            if labels_mod.still_needed({g: sum(counts[g]["page"])}, {g: every[g]})
            and not markable[g]]


def _import_left(m: marks.Marks, data: dict, ids: set,
                 markable: bool) -> tuple[dict, dict[str, int]]:
    """import_check's counts per group (labels.by_group) and the answers left in each."""
    from judgekeeper import labels as labels_mod

    groups = {q["id"]: q["group"] for q in data["queue"]}
    counts = labels_mod.by_group(m, ids, groups)
    counted = m.counted()
    batch = batches.of(data)  # left: only in the batches the result is on
    on = set(batches.counting(data, {i: counted[i] for i in ids if i in counted}))
    never = set(data.get("earlier_grades") or ())  # not graded by the LLM-as-a-judge now

    def left_in(q: dict) -> bool:
        if markable:
            return q["id"] not in counted and q["id"] not in never
        return q["id"] not in counted or q["id"] in never

    left = {g: sum(q["group"] == g and batch.get(q["id"], 1) in on and left_in(q)
                   for q in data["queue"]) for g in ("pass", "fail")}
    return counts, left


def start_status(session: StartSession, run: str | None = None) -> dict:
    """The line under the meters for `start`'s labeling: from the session's labels. With
    every answer marked and no result yet, `done` holds what the end card says
    (all_marked_lines, with mark_command of `run`, the command that opened the page)."""
    from judgekeeper import no_grades

    ws = session.workspace
    data = ws.cached_data()
    if no_grades.is_off(data):
        return no_grades.status(session, run)
    graded = batches.graded(data, session.marked())  # a mark that waits counts for nothing
    known = ws.cached_strata()
    few = True  # too few marks for a result: a stuck group (stuck_groups) holds nothing yet
    if has_result(batches.counted_strata(data, graded, known)):  # as the result counts them
        numbers = result_numbers(data, batches.counted_labels(data, graded), known)
        status, few = status_of(numbers), numbers["check"] == "too_few"
    else:
        status = strata_status([])
    if status["ready"] and ws.marks.is_file():  # imported marks not yet checked: not ready
        ids = set(batches.counted_labels(data, graded))
        if import_check(marks.read(ws.marks), data, ids)[1]:
            status.update(text=FIRST_NUMBERS, ready=False, headline=None)
    every = bool(session.items) and all(i["label"] for i in session.items)
    if not status["ready"] and every:
        counts = session.counts()  # nothing left to mark: the end card says what comes next
        done = all_marked_lines({"correct": counts["correct"], "wrong": counts["wrong"]},
                                mark_command(run), data.get("pool"))
        status.update(text=done[0], done=done)
    elif every:  # never "keep marking": there is none left to mark
        status.update(text=EVERY_MARKED)
    labels = [i["label"] for i in session.items]
    if not status["first"] and min(labels.count("pass"), labels.count("fail")) >= targets.ROUGH:
        status["group"] = KEEP_MARKING  # enough of each kind: the groups' marks are missing
    from judgekeeper import check

    only = only_wait(data, session)
    group = None
    if not few and ws.marks.is_file() and data.get("earlier_grades"):
        m = marks.read(ws.marks)
        ids = set(batches.counted_labels(data, graded))
        if import_check(m, data, ids)[1] and (stuck := stuck_groups(m, data, ids)):
            only = True  # no page mark can finish the check of the imported marks
            group = {"wait_group": stuck[0] if len(stuck) == 1 else None,
                     "imported": marks.imported(m, ids=ids)}
    wait = check.wait_lines(ws, len(session.marked()) - len(graded), only,
                            check.no_grade_left(group or {}))
    if wait:  # said once, in the status area: else the result never moves, with no word why
        status["waiting"] = " ".join(wait)
    if only:  # no mark can move the result: the wait line is the step
        status["only_wait"] = True
        if not status["ready"]:
            status.pop("done", None)
            status["text"] = EARLY
    return status


def only_wait(data: dict, session: StartSession) -> bool:
    """Whether every answer left to mark is one the judge the marks test now never graded
    (earlier_grades), so a new mark could only wait (batches.graded): then no line asks for
    marks, and the step is to grade every answer, then `check` (check.WAIT_NEXT)."""
    never = set(data.get("earlier_grades") or ())
    return bool(never) and not any(not i["label"] and i["id"] not in never
                                   for i in session.items)


def _runs(runs) -> dict:
    """start.json's "runs" (repeat_runs) as read back: only [run, count] pairs of whole
    numbers, 1 <= run <= count; anything else is left out."""
    if not isinstance(runs, dict):
        return {}

    def whole(x) -> bool:
        return isinstance(x, int) and not isinstance(x, bool)

    return {i: [k, n] for i, v in runs.items() if isinstance(v, list) and len(v) == 2
            for k, n in [v] if whole(k) and whole(n) and 1 <= k <= n}


class StartSession(LabelSession):
    """The pool in queue order and the person's marks. Skip is the label session's defer. Each
    change is one stamped line in marks.jsonl (marks.py), with this session's `sitting` and
    the `seconds` the page sends; a session made again reads the marks back. The page gets
    ids, text, the person's labels, the line under the meters (`status`, by default
    start_status) and, for a repeat graded differently, its run and the count (repeat_runs)
    only."""

    def __init__(self, ws: Workspace, status=None):
        self.workspace = ws
        data = ws.data()
        self.groups = {q["id"]: q["group"] for q in data.get("queue", [])}
        self.runs = _runs(data.get("runs"))
        self.pool = data.get("pool", {})
        self.status = status or start_status
        self.sitting = marks.new_sitting()
        self.seed = data.get("seed")
        self.offer: dict | None = None  # an answer to show again, in the answer to the last change
        self.dropped: int | None = None  # a repeat card the last change took back (its slot)
        self.prompt: str | None = None  # the coding agent's prompt after a reason saved
        self.offered: dict[int, str] = {}  # slot -> the answer this page was asked to show again
        self.link: str | None = None  # marks.PRINTED once the page's link was printed with no terminal
        self.not_counted = 0  # lines of marks.jsonl not made on the page
        self.changes = 0  # counts every change to the marks in memory
        self._marks_seen: tuple | None = None  # marks.jsonl as last read or written
        self.before: str | None = None  # marks.jsonl's version before the last change (version)
        self._status: tuple | None = None  # (changes, start.json's stamp, the status)
        # read from marks.jsonl (_resume); no file is no marks
        self.page_marked: set[str] = set()
        self.slots: set[int] = set()
        self.repeated: set[str] = set()
        self.slot_mark: dict[int, str] = {}
        self.line_of: dict[str, int] = {}
        self.lines = 0
        super().__init__(ws.pool, ws.marks)
        raw = [loads(line) for line in jsonl_lines(ws.pool.read_text(encoding="utf-8"))
               if line.strip()]
        self.raw = {r["id"]: r for r in raw}
        # a batch whose adding stopped half way is in the pool, not the queue: added again later
        self.items = [x for x in self.items if x["id"] in self.groups]
        self.by_id = {x["id"]: x for x in self.items}
        self.by_key = item_keys(self.by_id)  # what the page sends: never the id (redact.item_key)

    def _resume(self) -> None:
        """The marks on disk: the last stamped line of each answer."""
        seen = file_stamp(self.out)
        m = marks.read(self.out)
        self._marks_seen, self.changes = seen, self.changes + 1
        self.not_counted = m.not_counted
        # for repeats (_due): the answers marked on the page, the slots shown and answers shown
        self.page_marked = {i for i, x in m.last.items()
                            if x["by"] == marks.BY and x["mark"] in ("pass", "fail")}
        self.slots, self.repeated = set(m.slots), set(m.repeats)
        self.slot_mark = dict(m.slot_mark)
        self.line_of = dict(m.line_of)  # answer id -> its last mark's place in marks.jsonl
        self.lines = max(self.line_of.values(), default=0)
        for item in self.items:
            line = m.last.get(item["id"]) or {}
            mark = line.get("mark")
            item["label"] = mark if mark in ("pass", "fail") else None
            item["deferred"] = mark == "skip"
            item["note"] = line.get("note") or ""

    def _reread(self) -> None:
        """The marks on disk, when marks.jsonl changed since this session last read or wrote
        it (another page or run wrote a line)."""
        if self.out.is_file() and file_stamp(self.out) != self._marks_seen:
            try:
                self._resume()
            except OSError:
                pass

    def current_status(self) -> dict:
        """The line under the meters (`status`), worked out again only after a change to the
        marks or to start.json: it draws the ranges."""
        key = (self.changes, file_stamp(self.workspace.start))
        if self._status is None or self._status[0] != key:
            self._status = (key, self.status(self))
        return self._status[1]

    def version(self) -> str:
        """marks.jsonl's version (its size and time), as the page holds it: when the version
        before a change is not the page's, someone else wrote marks (an import, another page)
        and the page takes its list and counts again (/state) before the next answer."""
        stamp = file_stamp(self.out)
        return f"{stamp[0]}-{stamp[1]}" if stamp else ""

    def update(self, body: dict) -> None:
        """Apply one change ({"id", "label"?, "deferred"?, "note"?, "seconds"?}) and add its
        stamped line. The marks on disk are read again first, so marks another page wrote are
        kept. A change with reasons and no mark (the result page) is a reason line
        (add_reasons). A mark changed after the judge's grades were shown is stamped so.
        A change that changes nothing (the page's own mark again) writes no line. A first
        mark changed drops a repeat card still due for that answer (`dropped`): it would be
        compared with a mark the person no longer gives. The last answer marked drops a
        repeat card still waiting, so the result shows at once."""
        self.before = self.version()
        self._reread()
        self.offer = self.dropped = self.prompt = None
        item = self.by_id[body["id"]]
        if "again" in body:
            self._repeat(item, body)
            return
        if any(k in body for k in ("reasons", "note", "rule_parts", "spans")):
            if "label" in body or "deferred" in body:
                raise ValueError("a reason is given on your result page, not with a mark")
            self.add_reasons(item, body)
            return
        self._seen(item, body)
        before = dict(item)
        try:
            self._apply(item, body)
            mark = item["label"] or ("skip" if item["deferred"] else None)
            if self._same(before, item):
                return  # nothing changed: no line, so a post sent again and again adds nothing
            changed = before["label"] in ("pass", "fail") and mark != before["label"]
            line = marks.stamp(item["id"], mark, self.groups.get(item["id"]),
                               body.get("seconds"), self.sitting, note=body.get("note"),
                               link=self.link,
                               after_result=changed and reasons.grades_shown(self.workspace))
            if not self.out.is_file():
                begin_marks(self.workspace)
            seen = file_stamp(self.out)
            marks.append(self.out, line)
            if seen == self._marks_seen:  # nobody else wrote in between: memory is the file
                self._marks_seen = file_stamp(self.out)
            self.changes += 1
            if mark in ("pass", "fail"):
                self.page_marked.add(item["id"])
            else:
                self.page_marked.discard(item["id"])
            self.lines += 1
            self.line_of[item["id"]] = self.lines
        except BaseException:
            item.update(before)  # memory matches the file on disk
            raise
        from judgekeeper import no_grades

        if no_grades.here(self.workspace):  # the answers failed, for a coding agent, at once
            no_grades.after_mark(self.workspace, self)
        done = self._all_marked()  # the result is there now: no repeat card in front of it
        if changed or done:  # a repeat card due for it would compare with the mark it had
            for slot, i in list(self.offered.items()):
                if (done or i == item["id"]) and slot not in self.slots:
                    del self.offered[slot]
                    self.dropped = slot
        if mark in ("pass", "fail") and before["label"] not in ("pass", "fail"):
            due = self._due()
            if due is not None and due[0] not in self.offered:
                self.offered[due[0]] = due[1]
                self.offer = {**self._again(due[1]), "slot": due[0]}

    def _same(self, before: dict, item: dict) -> bool:
        """Whether a change left `item` as it was (`before`): the same mark, skip and note,
        and a Pass or Fail made on the page (one from an import, marked the same on the page,
        is a page mark now: a change)."""
        if any(before[k] != item[k] for k in ("label", "deferred", "note")):
            return False
        return item["label"] not in ("pass", "fail") or item["id"] in self.page_marked

    def _due(self) -> tuple[int, str] | None:
        """(slot, answer) when an answer is to be shown again now, else None: one slot in each
        REPEAT_EVERY page marks from REPEAT_FROM on (where in each is seeded), at the count of
        answers marked Pass or Fail on the page, each slot once. The answer: one marked on the
        page, not one of the last REPEAT_GAP marked (by marks.jsonl) and never shown again
        before; the same whichever page asks."""
        if self._all_marked():
            return None  # every answer is marked: the result comes next, not a repeat
        page = sorted(i for i in self.page_marked if i in self.by_id)
        n = len(page)
        block = random.Random(f"{self.seed}:{n // REPEAT_EVERY}").randrange(REPEAT_EVERY)
        if n < REPEAT_FROM or n % REPEAT_EVERY != block or n in self.slots:
            return None
        if n in self.offered:
            return n, self.offered[n]
        recent = sorted(page, key=lambda i: self.line_of.get(i, -1))[-REPEAT_GAP:]
        shown = self.repeated | set(self.offered.values()) | set(recent)
        left = [i for i in page if i not in shown]
        return (n, random.Random(f"{self.seed}:{n}").choice(left)) if left else None

    def _all_marked(self) -> bool:
        """Whether every answer is marked Pass or Fail."""
        return all(i["label"] in ("pass", "fail") for i in self.items)

    def _again(self, item_id: str) -> dict:
        """An answer shown again, as the page shows any answer still to mark, with the mark
        that counts (`first`, never shown on the card)."""
        return {**self._shown(self.by_id[item_id]), "label": None, "skipped": False,
                "first": self.by_id[item_id]["label"]}

    def _repeat(self, item: dict, body: dict) -> None:
        """A mark on an answer shown again (`again`: its slot): a repeat line, never a mark. The
        first answer for a slot stays; a new one is written only after the person's undo of it
        (so a client that sends answers again and again adds nothing)."""
        slot = body["again"]
        if type(slot) is not int or self.offered.get(slot) != item["id"]:
            raise ValueError("not a repeat this page showed")
        label = body.get("label")
        if label not in ("pass", "fail", None):
            raise ValueError("label must be pass, fail or null")
        mark = "skip" if body.get("deferred") is True and label is None else label
        now = self.slot_mark.get(slot)
        if (mark is not None if now in ("pass", "fail") else mark == now):
            return  # an answered slot keeps its first answer until the person undoes it
        if not self.out.is_file():
            begin_marks(self.workspace)
        seen = file_stamp(self.out)
        marks.append(self.out, marks.repeat_line(item["id"], mark, self.groups.get(item["id"]),
                                                 body.get("seconds"), self.sitting, slot,
                                                 link=self.link))
        if seen == self._marks_seen:
            self._marks_seen = file_stamp(self.out)
        self.slots.add(slot)
        self.slot_mark[slot] = mark
        self.repeated.add(item["id"])

    def add_reasons(self, item: dict, body: dict) -> None:
        """Why the person disagrees with the judge on `item` (reasons.check), as a line with
        the same mark; the person's own button follows the "Other…" box, and report.html is
        drawn again with the reasons."""
        why = reasons.check(self.workspace, item["id"], item["label"],
                            self.groups.get(item["id"]), body,
                            marks.read(self.out).last.get(item["id"]))
        if "note" in body:  # the button first: the page says "Saved" only once both are
            m = marks.read(self.out)
            tapped = {k for i, x in m.last.items() if i != item["id"]
                      for k in x.get("reasons") or []}
            others = {i: reasons.of_line(x) for i, x in m.last.items()
                      if i != item["id"] and i in self.by_id}
            used = {k for w in others.values() for k in w["reasons"]} | {
                c["id"] for c in reasons.own_chips(self.workspace) for i, w in others.items()
                if w["note"] and (c.get("from") == i or reasons.same_words(c["text"], w["note"]))}
            reasons.sync_own(self.workspace, item["id"], why.get("note", ""), tapped, used)
        marks.append(self.out, marks.stamp(item["id"], item["label"],
                                           self.groups.get(item["id"]), None, self.sitting,
                                           link=self.link, why=why))
        try:
            write_report(self.workspace)
        except OSError:
            pass  # the reasons are saved; report.html catches up with the next result
        from judgekeeper import no_grades

        if no_grades.here(self.workspace) and no_grades.has_failed(self.workspace):
            self.prompt = no_grades.fix_prompt(self.workspace, True)  # the page's box follows

    def write(self) -> None:
        raise NotImplementedError("marks.jsonl gets one line per change: use update()")

    def counts(self) -> dict:
        labels = [i["label"] for i in self.items]
        return {"correct": labels.count("pass"), "wrong": labels.count("fail"),
                "skipped": sum(i["deferred"] for i in self.items)}

    def marked(self) -> dict[str, str]:
        """{id: "pass" or "fail"}: the answers marked."""
        return {i["id"]: i["label"] for i in self.items if i["label"]}

    def summary(self) -> dict:
        counts = self.counts()
        return {"n_items": len(self.items), "n_labeled": counts["correct"] + counts["wrong"],
                "counts": counts, "done": all(i["label"] or i["deferred"] for i in self.items),
                "status": self.current_status(), "version": self.version(),
                **({"before": self.before} if self.before is not None else {}),
                **({"again": self.offer} if self.offer else {}),
                **({"dropped": self.dropped} if self.dropped is not None else {}),
                **({"prompt": self.prompt} if self.prompt else {})}

    def _shown(self, i: dict) -> dict:
        """One answer as the page shows it."""
        raw = self.raw[i["id"]]
        return {"id": i["id"], "input": shown_question(self.workspace, raw.get("input"),
                                                       raw.get("output")),
                "output": answer_or_id(raw, i["id"]), "label": i["label"],
                "skipped": i["deferred"],
                **({"turns": raw["turns"]} if isinstance(raw.get("turns"), list) else {}),
                **({"run": self.runs[i["id"]]} if i["id"] in self.runs else {})}

    def state(self) -> dict:
        """What the page needs: the answers up to the furthest one marked or skipped and the
        next AHEAD after it (never the whole pool: it can hold 100,000 answers), and `total`.
        Past them the page asks again. Marks written since (an import) are read first."""
        self._reread()
        touched = max((n for n, i in enumerate(self.items) if i["label"] or i["deferred"]),
                      default=-1)
        shown = self.items[:touched + 1 + AHEAD]
        start = next((n for n, i in enumerate(shown)
                      if not i["label"] and not i["deferred"]), 0)
        items = [self._shown(i) for i in shown]
        due = self._due()  # shown again and not marked yet (the page closed): it comes first
        if due is not None:
            self.offered[due[0]] = due[1]
            items.insert(start, {**self._again(due[1]), "again": due[0]})
        status = self.current_status()
        self.pop_up(status)  # a page that opens with a verdict shows it without the pop-up
        counts = self.counts()
        marked = self.marked()
        graded = batches.graded(self.workspace.cached_data(), marked)
        if len(graded) < len(marked):  # the bar: only the marks that count (some wait)
            kinds = list(graded.values())
            counts["toward"] = {"correct": kinds.count("pass"), "wrong": kinds.count("fail")}
        from judgekeeper import no_grades

        if no_grades.is_off(self.workspace.cached_data()):  # full at its own first result
            counts["toward"] = no_grades.toward(len(marked))
        return {"items": items, "total": len(self.items) + (due is not None), "start": start,
                "counts": counts, "status": status, "version": self.version(),
                "intro": touched < 0}  # the welcome box: no answer marked or skipped yet

    def pop_up(self, status: dict) -> bool:
        """True the first time a marking page gets a coloured verdict (`status` ready): the
        page shows the pop-up then. Kept on disk (ready_seen), so a reload or a new page
        never shows it again, even when the verdict goes back to too early and returns. With
        no grade, once more for results that brought new answers (no_grades.ready_round)."""
        from judgekeeper import no_grades

        seen = self.workspace.ready_seen
        mine = no_grades.ready_round(self.workspace)  # new answers since: once more for them
        if not status.get("ready") or seen.is_file() and (mine is None or
                                                           _seen_round(seen) == mine):
            return False
        try:
            _write_json(seen, {"at": utc_now(), **({"round": mine} if mine else {})})
        except OSError:  # the mark is saved; the pop-up still shows on this page
            pass
        return True


def _seen_round(path: Path) -> str | None:
    """The results ready-seen.json was written for; None for the first ones, an older file or
    one that can't be read."""
    try:
        d = loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d.get("round") if isinstance(d, dict) and isinstance(d.get("round"), str) else None


# The result ------------------------------------------------------------------------------

def plain(x: float | None) -> float | None:
    """`x` rounded to 9 decimals, for comparing with a cut-off: 9/10 worked out in floating
    point is 0.8999999999999999, which is 0.90."""
    return None if x is None else round(x, 9)


def _level(r: dict) -> str | None:
    """The verdict from the wider verdict ranges (targets.level, weighted.VERDICT_LEVEL);
    None before a first result."""
    if r["check"] == "too_few":
        return None
    return targets.level(*(r.get(f"{k}_verdict_interval") or r[f"{k}_interval"]
                           for k in ("tpr", "tnr")))


def _verdict(r: dict) -> str:
    """The verdict's words; too early to tell with no range shown (exact numbers), without
    the ask to narrow the ranges."""
    from judgekeeper.report_page import shows_range

    words = VERDICTS[r["verdict_level"]]
    if r["verdict_level"] in ("check", "too_early") and not shows_range(r):
        return words.replace(f" {NARROW}", "")
    return words


def describe(corrected: dict) -> dict:
    """The corrected numbers plus the mark counts (`labels`: correct is marked Pass, wrong is
    marked Fail), how far along they are, and the one coloured line (`verdict`: from the two
    ranges, never a number alone, with wording that only says how often it agrees)."""
    g = corrected["groups"]
    correct = g["pass"]["correct"] + g["fail"]["correct"]
    wrong = g["pass"]["labeled"] + g["fail"]["labeled"] - correct
    r = dict(corrected)
    r["labels"] = {"correct": correct, "wrong": wrong}
    r.update(targets.check(correct, wrong, {k: (v["labeled"], v["pool"]) for k, v in g.items()}))
    r["verdict_level"] = _level(r)
    r["verdict"] = _verdict(r)
    return r


def _pct(x: float) -> str:
    return percent(x)


def marks_words(labels: dict) -> str:
    """"12 Pass, 9 Fail"."""
    return f"{labels['correct']} Pass, {labels['wrong']} Fail"


def short_words(labels: dict) -> str:
    """The kinds still under ROUGH marks: "3 Fail", or "9 Pass and 3 Fail"."""
    said = [f"{labels[k]} {word}" for k, word in (("correct", "Pass"), ("wrong", "Fail"))
            if labels[k] < ROUGH]
    return " and ".join(said)


def sentences(r: dict) -> list[str]:
    """The two sentences of the result; before a result, the one line that says to mark more,
    or, when every answer is marked and still a kind is short, why there is no result (the one
    place a count is said: it explains a stop, it is not a target)."""
    if r["check"] == "too_few":
        if all_labeled(r):
            from judgekeeper.start import command_from

            return all_marked_lines(r["labels"],
                                    mark_command(command_from(r.get("flags"), kept=True)),
                                    graded(r))
        return [f"{VERDICTS[None]} So far: {marks_words(r['labels'])}."]
    from judgekeeper.report_page import why_for

    return [side_sentence(key, r[key], r[f"{key}_interval"], why_for(r, key)) for key in SAID]


def too_early(value, interval) -> bool:
    """Whether a number can't be given yet: unknown. A wide range is still shown."""
    return value is None or not interval or interval[0] is None


def side_sentence(key: str, value, interval, why: str | None = None) -> str:
    """One side of the result, as the terminal says it: "You passed: your LLM-as-a-judge also
    passed about 61% (between 42% and 78%)."; too early to tell only with no number."""
    did = DID[key]
    if too_early(value, interval):
        return f"You {did}: {TOO_EARLY}."
    from judgekeeper.report_page import estimate

    shown, between = estimate(value, interval, why)  # the page's words and decimals
    said = shown if between == "–" else f"{shown} (between {between})"
    return f"You {did}: your LLM-as-a-judge also {did} {said}."


def graded(r: dict) -> dict:
    """How many answers the judge passed and failed, from a result's groups."""
    g = r.get("groups") or {}
    return {k: (g.get(k) or {}).get("pool") for k in ("pass", "fail")}


def all_labeled(r: dict) -> bool:
    return r.get("left") == 0


def _skipped_words(n: int) -> dict:
    one = n == 1
    return {"n": n, "answers": "answer" if one else "answers", "are_is": "is" if one else "are",
            "the_one": "the one" if one else f"the {n}", "them": "it" if one else "them"}


def only_skipped(n: int, words: str = ONLY_SKIPPED) -> str:
    """ONLY_SKIPPED (or ONLY_SKIPPED_CARD) for `n` skipped answers."""
    return words.format(**_skipped_words(n))


def next_only_skipped(n: int, command: str, on_page: bool = False) -> str:
    """The Next step, without "Next: ", with only `n` skipped answers left to mark (`command`:
    `mark`). `on_page`: said by that `mark`, its page open."""
    return (NEXT_ONLY_SKIPPED_PAGE if on_page else NEXT_ONLY_SKIPPED).format(
        command=command, **_skipped_words(n))


# The page's own flags: how it opens, never how the results are read
_PAGE_FLAGS = re.compile(r" --(?:port \d+|no-browser|wait|yes)(?= |$)")


def mark_command(run: str | None = None) -> str:
    """`judgekeeper mark` for the run that made the marks (`run`, start.Talk.command): its
    path and the flags that change how the results are read (start.REPEATED), never the
    page's own (--port, --no-browser, --wait, --yes). The same in the terminal, on the
    marking page's end card, the result page and report.html."""
    run = _PAGE_FLAGS.sub("", run or program())
    flags = run[len(program()):].strip() if run.startswith(program()) else ""
    if flags == "start" or flags.startswith("start "):  # older results keep `start`: drop it
        flags = flags[len("start"):].strip()
    return " ".join(x for x in (program("mark"), flags) if x)


def all_marked_lines(labels: dict, command: str | None = None,
                     pool: dict | None = None) -> list[str]:
    """Every answer is marked, so there is none left to mark: the line that says so (what a
    result needs: with every answer marked, only a kind under ROUGH can stop one; when `pool`,
    how many the judge passed and failed, has one grade for every answer, a new answer marked
    the other way), and the Next: line. New answers join the marks as a batch (batches.py): `command`
    (mark_command) adds them once the eval ran on more questions."""
    command = command or mark_command()
    pool = pool or {}
    one_grade = (bool(pool.get("pass")) != bool(pool.get("fail"))
                 and not (labels["correct"] and labels["wrong"]))
    other = "Fail" if pool.get("pass") else "Pass"
    needs = NEEDS_ONE.format(other=other) if one_grade else NEEDS_EACH.format(n=ROUGH)
    first = ALL_MARKED.format(marks=marks_words(labels)) + needs
    return [first, "Next: " + NEXT_ALL_MARKED.format(command=command)]


def _left_to_mark(ws: Workspace) -> int:
    """How many answers in the pool have no Pass or Fail mark; one past any need when that
    can't be read (every_marked)."""
    try:
        queue = ws.data().get("queue") or []
        counted = marks.read(ws.marks).counted()
    except (OSError, ValueError, AttributeError):
        return math.inf
    return sum(q["id"] not in counted for q in queue) if queue else math.inf


def _skipped_left(ws: Workspace) -> int:
    """How many answers in the pool were skipped last (and so have no Pass or Fail mark)."""
    try:
        queue = ws.data().get("queue") or []
        last = marks.read(ws.marks).last
    except (OSError, ValueError, AttributeError):
        return 0
    return sum((last.get(q["id"]) or {}).get("mark") == "skip" for q in queue)


def every_marked(ws: Workspace) -> bool:
    """Whether every answer in the pool has a Pass or Fail mark: none is left to mark."""
    try:
        queue = ws.data().get("queue") or []
        counted = marks.read(ws.marks).counted()
    except (OSError, ValueError, AttributeError):
        return False
    return bool(queue) and all(q["id"] in counted for q in queue)


def out_of_reach(ws: Workspace) -> str | None:
    """front.FAILS_OUT_OF_REACH, as the plain run says it, when the answers left to mark can't
    bring 15 marks of one kind, with ONLY_SKIPPED when each of them was skipped; else None."""
    from judgekeeper import front

    try:
        queue = ws.data().get("queue") or []
        counted = marks.read(ws.marks).counted()
    except (OSError, ValueError, AttributeError):
        return None
    groups = [q.get("group") for q in queue]
    left = sum(q["id"] not in counted for q in queue)
    marked = [counted[q["id"]] for q in queue if q["id"] in counted]
    side = front.side_out_of_reach(groups.count("fail"), len(groups), left,
                                   marked.count("fail"), marked.count("pass"))
    if not queue or not side or not left:  # none left: every answer is marked, said so
        return None
    line = front.FAILS_OUT_OF_REACH.format(
        left=f"{plural(left, 'answer')} {'is' if left == 1 else 'are'}", n=targets.ROUGH, side=side)
    skipped = _skipped_left(ws)
    return f"{line} {only_skipped(skipped)}" if skipped == left else line


def next_marks(ws: Workspace, step: str, need: int = 1) -> str:
    """The next step after Measure, Fix or Check that asks for more marks (`step`, without
    "Next: "), unless fewer than `need` answers in the pool are left to mark (a skipped one is
    left): then all_marked_lines' next step, as there are not enough left to mark until the
    eval runs on more questions; when every answer left is a skipped one, next_only_skipped's.
    The one place this is decided. Its command is made again from the flags result.json keeps,
    never its text, with the pass mark in use (start.json's, as check.mark_here), also with no
    result.json yet."""
    from judgekeeper.start import command_from

    left = _left_to_mark(ws)
    skipped = _skipped_left(ws) if left != math.inf else 0
    if left >= need and not 0 < left == skipped:
        return step
    try:
        flags = loads(ws.result_json.read_text(encoding="utf-8")).get("flags")
    except (OSError, ValueError, AttributeError):
        flags = None
    try:
        pm = ws.data().get("pass_mark") or {}
    except (OSError, ValueError, AttributeError):
        pm = {}
    if pm.get("source") == "pass_if" and isinstance(pm.get("rule"), str):
        flags = {**(flags if isinstance(flags, dict) else {}), "pass_if": pm["rule"]}
    from judgekeeper.check import _page_flags

    command = mark_command(command_from(flags)) + _page_flags(ws)  # opens as the page did
    if 0 < left == skipped:
        return next_only_skipped(skipped, command)
    return NEXT_ALL_MARKED.format(command=command)


_plural = plural  # textio.plural


def made_lines(made: dict | None, imported: dict | None = None,
               real_pass: float | None = None, estimates: tuple | None = None,
               links: bool = True) -> list[str]:
    """How the marks were made (marks.made; `imported`: marks.imported, the marks brought with
    --labels), and a note when more than a quarter of the page's marks took under a second each
    (more than half: it looks like a program), when lines of marks.jsonl are not counted, or
    when marks came through a page another program could have used (link_lines, unless
    `links` is False); then second_thoughts (`real_pass`: the result's real pass rate;
    `estimates`: its TPR and TNR)."""
    from judgekeeper.labels import names

    if not made or not made["marks"]:
        return []
    n = made["marks"]
    k = (imported or {}).get("marks") or 0
    counts = f"Your marks: {n} ({made['pass']} Pass, {made['fail']} Fail)"
    if k and k >= n:
        line = f"{counts}, all from {names(imported['from'])}"
    elif k:
        line = f"{counts}: {k} from {names(imported['from'])}, {n - k} marked on the page"
    else:
        line = (f"{counts}, marked on the page over "
                f"{_plural(made['sittings'], 'visit', 'visits')}")
        seconds = made.get("seconds")
        if seconds is not None:
            line += (", under a second each" if seconds == 0
                     else f", about {_plural(seconds, 'second', 'seconds')} each")
    out = [line + ".", *quick_lines(made, imported)]
    not_counted = marks.not_counted_line(made.get("not_counted") or 0)
    return (out + ([not_counted] if not_counted else []) + (link_lines(made) if links else [])
            + second_thoughts(made, real_pass, estimates))


def quick_lines(made: dict | None, imported: dict | None = None) -> list[str]:
    """The line on page marks made under a second each, when more than a quarter were (and
    "This looks like a program" past half): the same in the terminal, on the result page and
    report.html."""
    if not made or not made.get("marks"):
        return []
    quick = made.get("under_second") or 0
    n = made["marks"] - ((imported or {}).get("marks") or 0)  # the page's: an import has no time
    if not (quick and quick * 4 > n):
        return []
    return [f"{quick} of your marks took under a second each."
            + (" That is faster than a person reads, so a program may have made them."
               if quick * 2 > n else "")]


def second_thoughts(made: dict | None, real_pass: float | None = None,
                    estimates: tuple | None = None) -> list[str]:
    """How many marks the person wasn't sure about, how many they changed after seeing the
    judge's grades, and how often they marked an answer shown again differently (marks.made;
    `real_pass`: the result's real pass rate; `estimates`: the TPR and TNR it shows): the same
    in the terminal, on the result page and report.html."""
    made = made or {}
    out = []
    if made.get("unsure"):
        out.append(f"You weren't sure about {made['unsure']} of your marks.")
    if made.get("after_result"):
        out.append(f"You changed {_plural(made['after_result'], 'mark', 'marks')} after seeing "
                   "your LLM-as-a-judge's grades.")
    return out + repeat_lines(made.get("repeats"), real_pass, estimates)


def repeat_lines(repeats: dict | None, real_pass: float | None = None,
                 estimates: tuple | None = None) -> list[str]:
    """The answers shown twice and how many were marked differently the second time; from
    SLIP_FROM of them, with some marked differently, what even a perfect LLM-as-a-judge would
    show at that rate (targets.best_possible: the numbers stay as they are). Never when either
    ceiling is under the estimate shown for it (`estimates`: the TPR and TNR): that would put
    the ceiling below the LLM-as-a-judge's own result."""
    if not repeats or not repeats.get("seen"):
        return []
    n, k = repeats["seen"], repeats["changed"]
    seen = "1 answer" if n == 1 else f"{n} answers"
    if not k:
        return [(f"You saw {seen} twice and marked {'it' if n == 1 else 'each'} the same way "
                "both times.")]
    out = [(f"You saw {seen} twice and marked {'it' if n == 1 else k} differently the second "
           "time. Only your first mark counts.")]
    if n >= SLIP_FROM and real_pass is not None:
        best = targets.best_possible(real_pass, targets.slip_rate(k / n))
        shown = dict(zip(("tpr", "tnr"), estimates or (), strict=False))
        if any(shown[key] is not None and int(percent(best[key])[:-1])
               < int(percent(shown[key])[:-1]) for key in shown):
            return out
        out.append(f"At this rate, even a perfect LLM-as-a-judge would agree with you only "
                   f"about {percent(best['tpr'])} when you say Pass and "
                   f"{percent(best['tnr'])} when you say Fail.")
    return out


PRINTED_NOTE = ("{n} of your marks came through a link judgekeeper printed. That's expected "
                "if you opened it yourself.")
BROWSER_ENV_NOTE = ("{n} of your marks came through a page opened by the program named in "
                    "BROWSER, so a program could have made {them}. If you marked {them} "
                    "yourself, you can ignore this.")
LINK_NOTES = (("printed", PRINTED_NOTE), ("browser_env", BROWSER_ENV_NOTE))  # marks.made's key


def link_lines(made: dict | None) -> list[str]:
    """A note for the marks that came through a link printed with no terminal (page.show: a
    person at a terminal reads it there, else another program could), and one for those made
    on a page the program named in BROWSER opened: what each means. On the result page and in
    report.html, one line each; the terminal says them once a count changes (link_counts)."""
    out = []
    for key, note in LINK_NOTES:
        n = (made or {}).get(key) or 0
        if n:
            out.append(note.format(n=n, them="it" if n == 1 else "them"))
    return out  # a link printed at a terminal needs no note


def link_counts(made: dict | None) -> dict:
    """The counts link_lines speaks of, as the terminal keeps them (Workspace.link_said)."""
    return {key: (made or {}).get(key) or 0 for key, _ in LINK_NOTES}


def link_news(ws: Workspace, made: dict | None) -> bool:
    """Whether the terminal says link_lines this time: only when a count differs from the one
    it last said (kept in link-said.json), so the same note is not said on every run."""
    now = link_counts(made)
    try:
        said = loads(ws.link_said.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        said = None
    if not isinstance(said, dict):
        said = {key: 0 for key in now}
    if all(said.get(key) == n for key, n in now.items()):
        return False
    try:
        _write_json(ws.link_said, now)
    except OSError:  # said again next time
        pass
    return any(now.values())


def result_html(r: dict, back: str | None = None, fixing: dict | None = None,
                worse: str | None = None, last: dict | None = None,
                recheck: str | None = None) -> str:
    """The result page; `back`: the link to the marking page while it runs (the page then asks
    why on each disagreement); `fixing`: the mistakes the person can see
    (fix.report_section); `worse`: the next step after a check found the new judge worse
    (check.worse_step), and `last` that check (check.last_check); `recheck`: the check to run
    after the answers were graded again (recheck_of). No value on it holds a
    hidden character (redact.visible). Without `back` it is report.html, a file people share:
    its commands name the program plainly (textio.plainly), the next step's too."""
    from judgekeeper import textio
    from judgekeeper.report_page import no_grades_page, page

    if r.get("graded") is False:
        page = no_grades_page  # answers with no grade: their own page
        recheck = None
    more = {"recheck": recheck} if recheck else {}
    if back is not None:
        return visible(page(r, back, fixing, worse, last, **more))
    typed = textio.program()
    with textio.plainly():
        plain = textio.program()
        if typed != plain:  # made for the terminal too (check.worse_step, keep_recheck)
            worse = worse and worse.replace(f"{typed} ", f"{plain} ")
            more = {k: v.replace(typed, plain, 1) for k, v in more.items()}
        return visible(page(r, back, fixing, worse, last, started_else=typed != plain, **more))


def _fixing(ws: Workspace, r: dict, session: StartSession | None = None) -> dict | None:
    """The disagreements the page for the result `r` lists, after the hidden marks are set
    aside (fix.prepare_split): no mistake is shown from a mark that a later test hides. Once
    one is shown, a mark changed later is stamped (reasons.saw_grades). None while the page
    lists none. The answers' ids stay as they are: the page posts them. With no grade, the
    answers failed (no_grades.section; `session`: the marks, when the caller has them)."""
    from judgekeeper import fix, no_grades
    from judgekeeper.report_page import shows_disagreements

    if r.get("graded") is False:
        section = no_grades.section(ws, r, session)
    elif not shows_disagreements(r):
        return None
    else:
        section = fix.prepared_section(ws)
    if not section:
        return None
    if section["mistakes"] and r.get("graded") is not False:
        reasons.saw_grades(ws)
    ids = [m["id"] for m in section["mistakes"]]
    section = _scrubbed(section)
    for m, i in zip(section["mistakes"], ids, strict=True):
        m["id"] = i
    return section


def why_count(ws: Workspace, r: dict) -> int:
    """How many disagreements the result page lists with a reason box and no reason yet, for
    the result `r`: none while it is too early to tell (the page lists none), else the
    mistakes on the marks the person can see (fix.report_section), the hidden marks set
    aside first, with no reason given (fix.without_why)."""
    return why_counts(ws, r)[0]


def why_counts(ws: Workspace, r: dict) -> tuple[int, int]:
    """(why_count, how many of those listed already have a reason)."""
    from judgekeeper import fix
    from judgekeeper.report_page import shows_disagreements

    if not shows_disagreements(r):
        return 0, 0
    section = fix.prepared_section(ws)
    if not section:
        return 0, 0
    asked = len(fix.without_why(section["mistakes"]))
    return asked, len(section["mistakes"]) - asked


def kept_count(ws: Workspace, r: dict) -> int:
    """How many disagreements the result page says are kept aside on purpose (kept aside to test
    a new rule on), for the result `r`: none while it lists none."""
    from judgekeeper import fix
    from judgekeeper.report_page import counts, kept_count, shows_disagreements

    if not shows_disagreements(r):
        return 0
    section = fix.prepared_section(ws)
    return kept_count(counts(r), section["mistakes"]) if section else 0


def _now(ws: Workspace, r: dict) -> dict:
    """`r` with how the marks were made counted again: reasons added after the result change
    what the pages say, not the result."""
    try:
        ids = {q["id"] for q in ws.data().get("queue") or []}
        return {**r, "made": marks.made(marks.read(ws.marks), ids=ids)}
    except (OSError, ValueError, KeyError, TypeError):
        return r


def _last_check(ws: Workspace, worse: str | None) -> dict | None:
    """The check that found the new judge worse, for the top of report.html (only with its
    next step, `worse`)."""
    from judgekeeper import check

    return _scrubbed(check.last_check(ws)) if worse else None


def write_report(ws: Workspace, worse: str | None = None) -> None:
    """report.html again from the saved result (made again first when it was worked out
    another way: recompute_old); nothing when there is no result yet. With no grade, the result
    is made again first (no_grades.redraw)."""
    from judgekeeper import no_grades

    if no_grades.here(ws):
        return no_grades.redraw(ws)
    if recompute_old(ws, worse=worse):
        return
    try:
        r = loads(ws.result_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(r, dict) and r.get("graded") is not False:
        write_replacing(ws.report_html, result_html(_scrubbed(_now(ws, r)), fixing=_fixing(ws, r),
                                                    worse=worse, last=_last_check(ws, worse),
                                                    recheck=recheck_of(ws)))


def result_again(ws: Workspace, session: StartSession, flags: dict | None = None) -> None:
    """A result saved before a mark was taken back (the page's undo or skip): made again
    from the marks that stand (store_result), so result.json and report.html never keep a
    mark that is gone; under a result's marks, they say so, as the terminal does."""
    if ws.result_json.is_file():
        store_result(ws, session, flags)


def live_result(ws: Workspace, session: StartSession, flags: dict | None = None,
                back: str = "/") -> str:
    """The result page the marking page serves at /result: the result from the marks so far,
    with the reason boxes. `flags`: start.run_flags of the run that opened the page.
    While .judgekeeper/ can't be written, the result from the marks, not saved, and no
    disagreement listed: the hidden marks can't be set aside first. Before there is a result,
    nothing is written, as in the terminal: the page shows the numbers so far. A saved result
    is written again (a mark taken back since), so no file keeps the old one."""
    from judgekeeper import no_grades

    if no_grades.here(ws):
        ready = (len(session.marked()) >= no_grades.MIN_MARKS or ws.result_json.is_file())
        try:
            r = (no_grades.store(ws, session, flags) if ready
                 else no_grades.made(ws, session, flags))
        except OSError:
            r = no_grades.made(ws, session, flags)
        try:
            fixing = _fixing(ws, r, session)
        except OSError:
            fixing = None
        return result_html(_scrubbed(r), back, fixing=fixing)
    ready = (has_result(batches.counted_strata(ws.data(), batches.graded(ws.data(),
                                                                           session.marked())))
             or ws.result_json.is_file())
    try:
        r = store_result(ws, session, flags) if ready else _made(ws, session, flags)
    except OSError:
        r = _made(ws, session, flags)
    try:
        fixing = _fixing(ws, r)
    except OSError:
        fixing = None
    from judgekeeper import check

    worse = check.page_worse(ws)  # as report.html says it after a "Worse"
    return result_html(_scrubbed(_now(ws, r)), back, fixing=fixing, worse=worse,
                       last=_last_check(ws, worse), recheck=recheck_of(ws))


OWN_FILES = ("table", "mapped")  # results in the person's own format: no metric name


def page_template(about: dict | None = None, command: str | None = None,
                  held: list[str] | None = None) -> str:
    """The marking page for a check whose start.json is `about`: its judge's model and tool
    are shown in the top bar, its metric above the answer and its rule behind a button (only
    when every answer was graded by the same rule); never a grade. `command`: what the
    person runs to continue; `held`: the values it shows as NAME (start.held_values)."""
    from judgekeeper.front import tool_name
    from judgekeeper.mark_page import label_page

    command = command or program("mark")
    about = about or {}
    rule = about.get("rule") if about.get("one_rule", True) else None
    return label_page(about.get("description") or about.get("app_version"), command,
                      model=(about.get("fingerprint") or {}).get("model"),
                      tool=tool_name(about.get("tool"), about.get("results_files")),
                      held=held, metric=None if about.get("tool") in OWN_FILES
                      else about.get("metric"),  # an own file's metric is its grade column
                      rule=rule if isinstance(rule, str) else None)


def picked_numbers(picked: dict, labels: dict, verdicts: dict, pool: dict,
                   batch: dict | None = None, **draws) -> dict:
    """The numbers of marks made before the judge's verdicts changed (a re-check): weighted
    by the strata they were picked from (`picked`: {"pool", "groups"}; `batch`: {id: batch},
    batch 1 when not given) and those strata's sizes, against the new verdicts `verdicts` (of
    every answer in the pool) (weighted.general_strata). The real pass rate comes from the
    marks and their strata; the judge's own pass share from the new pool (`pool`). A mark made
    after the re-check counts in the group of its verdict now. `labels`: the marks of the
    batches that count; with one batch the sizes are `picked`'s pool."""
    from collections import Counter

    batch = batch or {}
    groups = picked.get("groups") or {}
    by = {i: (batch.get(i, 1), groups.get(i, verdicts[i])) for i in labels}
    if set(batch.values()) <= {1}:
        sizes = {(1, g): picked["pool"][g] for g in ("pass", "fail")}
    else:
        n = Counter((batch.get(i, 1), groups.get(i, v)) for i, v in verdicts.items())
        keep = {b for b, _ in by.values()} | {min(batch.values())}
        sizes = {(b, g): n[(b, g)] for b in sorted(keep) for g in ("pass", "fail")}
    rows = [(b, g, size, sum(by[i] == (b, g) for i in labels),
             sum(by[i] == (b, g) and labels[i] == "pass" for i in labels))
            for (b, g), size in sizes.items()]
    out = weighted.stratified(rows, **draws)
    new = weighted.general_strata([(by[i], labels[i], verdicts[i]) for i in labels], sizes,
                                  **draws)
    out.update({k: new[k] for k in ("tpr", "tnr", "kappa", "tpr_interval", "tnr_interval",
                                    "kappa_interval", "tpr_verdict_interval",
                                    "tnr_verdict_interval")})
    total = pool["pass"] + pool["fail"]
    out["judge_pass_rate"] = pool["pass"] / total if total else None
    return out


def result_numbers(data: dict, labels: dict[str, str], known: tuple | None = None) -> dict:
    """The result's numbers (describe) from `labels`, the marks it counts
    (batches.counted_labels); the marking page's status comes from them too. `known`:
    batches.strata(data), when the caller has it."""
    if not data.get("picked"):
        return describe(weighted.stratified(batches.counted_strata(data, labels, known)))
    # a re-check: the marks keep the groups they were picked by
    groups = {q["id"]: q["group"] for q in data["queue"]}
    r = describe(picked_numbers(data["picked"], labels, groups, data["pool"], batches.of(data)))
    r["groups"] = {g: {"pool": data["pool"][g],  # the counts: by the LLM-as-a-judge's grades
                       "labeled": sum(groups[i] == g for i in labels),
                       "correct": sum(groups[i] == g and m == "pass" for i, m in labels.items())}
                   for g in ("pass", "fail")}
    return r


def compute(ws: Workspace, session: StartSession) -> dict:
    """The result from the marks of the batches that count (batches.counting); for answers
    with no grade, no_grades.compute."""
    from judgekeeper import no_grades

    data = ws.data()
    if no_grades.is_off(data):
        return no_grades.compute(ws, session)
    groups = {q["id"]: q["group"] for q in data["queue"]}
    labels = batches.counted_labels(data, batches.graded(data, session.marked()))
    disagreements = sum(m != groups[i] for i, m in labels.items())
    r = result_numbers(data, labels)
    about = batches.about(data, session.marked())
    if about is not None:
        r["batches"] = about
        batch = batches.of(data)
        r["counted_left"] = sum(1 for item in session.items if not item["label"]
                                and batch.get(item["id"], 1) in about["counted"])
    r.update(skipped=session.counts()["skipped"], disagreements=disagreements,
             left=sum(1 for item in session.items if not item["label"]),
             made_at=utc_now(), numbers_version=NUMBERS_VERSION,
             judgekeeper_version=__version__, fingerprint=data["fingerprint"],
             judge={"name": data["judge"], "tool": data["tool"], "metric": data["metric"],
                    "rule": data.get("rule"), "one_rule": data.get("one_rule", True),
                    "description": data.get("description"),
                    "results_files": data["results_files"],
                    "results_date": data.get("results_date")})
    if data.get("judge_check"):
        r["judge_check"] = data["judge_check"]
    k = batches.waiting(data, session.marked())
    only = only_wait(data, session)
    m = marks.read(ws.marks)
    r["made"] = marks.made(m, ids=set(session.by_id))
    from judgekeeper import fix

    r["fix_ready"] = fix.can_run(ws)  # "What next" asks for marks until `fix` can run
    if block := people_block(ws, groups):  # how much the people agree, and the check vs each
        r["people"] = block
    imported, needed, off = import_check(m, data, set(labels))  # only the marks it counts
    if imported:
        r["imported"] = imported
    if needed and r["check"] != "too_few":  # imported marks not yet checked: no colour
        stuck = stuck_groups(m, data, set(labels))  # a group no page mark can move
        shown = (0 if stuck else import_check(m, data, set(labels), markable=True)[1]
                 if data.get("earlier_grades") else needed)
        r.update(import_gate=shown, verdict_level="too_early")  # 0: no page mark counts now
        r["verdict"] = _verdict(r)
        if stuck:
            only = True
            if len(stuck) == 1:  # both: none left to mark counts (NO_GRADE_LEFT)
                r["wait_group"] = stuck[0]
    if k or only:  # on answers the judge now never graded: kept, not counted (batches.graded)
        from judgekeeper import check, textio

        with textio.plainly():  # result.json and report.html name the program plainly
            r.update(waiting_check=check.wait_command(ws))
        if k:
            r["waiting"] = k
    if only:
        r["only_wait"] = True  # no mark can move the result: the wait line is the step
    if off:
        r["imports_off"] = off
    if (r["verdict_level"] in ("check", "too_early") and not only and not k
            and 0 < r["left"] == r["skipped"]):  # a mark more can only be on a skipped one
        r["only_skipped"] = r["left"]
        r["verdict"] = f"{EARLY} {only_skipped(r['left'])}"
    r["smallest_drop"] = targets.smallest_drop(r["labels"]["correct"], r["labels"]["wrong"],
                                               r["tpr"], r["tnr"])
    from judgekeeper import check

    r["picks"] = check.picks_lines(check.picks(ws), r["left"] == 0)  # changes the marks picked
    written = check.written_from_lines(ws, more=False if only else None)  # a rule check took
    # on was written from these marks
    if written:
        r["written_from"] = written
    return r


def people_block(ws: Workspace, groups: dict[str, str]) -> dict | None:
    """people.analyse of what each person said (people.jsonl, from a Label Studio import) on
    the answers of this check, against the check's grades (`groups`, {answer id: pass | fail});
    None when fewer than two people labelled anything."""
    from judgekeeper import people

    ratings = [x for x in people.load(ws.dir / people.FILE) if x[0] in groups]
    return people.analyse(ratings, groups) if ratings else None


def marks_digest(ws: Workspace, session: StartSession) -> str:
    """What a result is made from: the marks (answer and label, never a skip, and whether it
    was brought with --labels: a page mark can check it), the judge's verdicts, and the
    answers it has no grade on yet (earlier_grades: a mark there waits), when there are any."""
    import hashlib

    from judgekeeper import marks as marks_mod

    last = marks_mod.read(ws.marks).last if ws.marks.is_file() else {}
    marks = sorted([i["id"], i["label"], (last.get(i["id"]) or {}).get("by") in marks_mod.IMPORTED_BY]
                   for i in session.items if i["label"])
    verdicts = ws.pool_judge.read_bytes() if ws.pool_judge.is_file() else b""
    try:
        never = sorted(ws.cached_data().get("earlier_grades") or [])
    except (OSError, ValueError, AttributeError):
        never = []
    waits = b"\0" + json.dumps(never).encode("utf-8") if never else b""  # else as before
    from judgekeeper import people

    said = (b"\0" + (ws.dir / people.FILE).read_bytes()) if (ws.dir / people.FILE).is_file() \
        else b""  # what the people said is part of the result; none: as before
    return hashlib.sha256(json.dumps(marks).encode("utf-8") + b"\0" + verdicts
                          + waits + said).hexdigest()


def _same_result(ws: Workspace, digest: str) -> dict | None:
    """The saved result, when it was made from these same marks, with these numbers."""
    try:
        saved = loads(ws.result_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return saved if isinstance(saved, dict) and saved.get("marks_sha256") == digest and \
        saved.get("numbers_version") == NUMBERS_VERSION else None


def lost_marks_line(ws: Workspace) -> str | None:
    """Said when marks.jsonl holds fewer answers than the saved result counted: marks only ever
    add lines, so a mark taken back is still in the file and these went from outside it."""
    try:
        labels = loads(ws.result_json.read_text(encoding="utf-8"))["labels"]
        had = labels["correct"] + labels["wrong"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    m = marks.read(ws.marks)
    if not isinstance(had, int) or len(m.last) >= had:
        return None
    left = len(m.counted())
    said = f"Your last result had {plural(had, 'mark')}, but "
    if not left:
        return f"{said}none can be read now. They are gone from {FOLDER}/{marks.FILE}."
    return f"{said}only {left} can be read now. The rest are gone from {FOLDER}/{marks.FILE}."


def recompute_old(ws: Workspace, worse: str | None = None, flags: dict | None = None) -> bool:
    """When result.json was worked out another way (NUMBERS_VERSION): the result made again
    from start.json and the marks, with no AI call, the old one copied to history/. Whether it
    was. A result that can't be made again is left as it was saved. `flags`: those of the run
    that makes it again (start.run_flags), kept in it; else the old result's."""
    try:
        saved = loads(ws.result_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(saved, dict) or "labels" not in saved or \
            saved.get("numbers_version") == NUMBERS_VERSION:
        return False
    try:
        store_result(ws, StartSession(ws), saved.get("flags") if flags is None else flags,
                     worse=worse)
    except (OSError, ValueError, KeyError, TypeError, marks.MarksError):
        return False
    return True


def history_line(ws: Workspace, r: dict) -> dict:
    """The line history.jsonl gets for a new result: the judge as marks.jsonl's header keeps
    it, the counts and the numbers, and the verdict with the wider ranges it came from (so a
    past verdict can be traced). No answer text, no ids."""
    head = marks.read(ws.marks).header or {}

    def rate(key):
        lo, hi = r.get(f"{key}_interval") or (None, None)
        return {"value": r[key], "low": lo, "high": hi}

    labels = r["labels"]
    line = {"time": r["made_at"], "kind": "result", "judge": head.get("judge"),
            "marks": labels["correct"] + labels["wrong"], "pass": labels["correct"],
            "fail": labels["wrong"], "marks_hash": r["marks_sha256"], "tpr": rate("tpr"),
            "tnr": rate("tnr"), "kappa": r["kappa"], "smallest_drop": r.get("smallest_drop"),
            "verdict_level": r.get("verdict_level"),
            **{f"{k}_verdict_interval": r.get(f"{k}_verdict_interval") for k in ("tpr", "tnr")}}
    if r.get("batches"):  # which batches the result is on (batches.about)
        line["batches"] = r["batches"]
    return line


def _made(ws: Workspace, session: StartSession, flags: dict | None,
          digest: str | None = None) -> dict:
    """The result from the marks so far, with the flags (start.run_flags) it keeps and the
    command they make: what store_result saves."""
    from judgekeeper.start import kept_command, saved_flags

    flags = saved_flags(flags)
    r = compute(ws, session)
    r["command"] = kept_command(flags)
    r["flags"] = flags
    r["marks_sha256"] = digest or marks_digest(ws, session)
    return r


def store_result(ws: Workspace, session: StartSession,
                 flags: dict | None = None, worse: str | None = None,
                 redraw: bool = False) -> dict:
    """Make a result from the marks so far: anchors, result.json and report.html (the last
    result moves to history/; an old result.html is removed), and a line in history.jsonl.
    `flags` (start.run_flags) are kept in it, and the command they make (start.command_from):
    every next command it shows is made again from them.
    With no new marks since the saved result, that result stays as it is, and history.jsonl
    gets no line; `redraw` draws its report.html again. `worse`: the next step after a check
    found the new judge worse (check.worse_step), on report.html."""
    from judgekeeper import no_grades

    if no_grades.here(ws):
        return no_grades.store(ws, session, flags)
    digest = marks_digest(ws, session)
    same = _same_result(ws, digest)
    if same is not None:
        if redraw:
            write_report(ws, worse=worse)
        return same
    r = _made(ws, session, flags, digest)
    anchors = [{"id": i["id"], "input": session.raw[i["id"]].get("input", ""),
                "output": session.raw[i["id"]].get("output", ""), "human_label": i["label"],
                **{k: session.raw[i["id"]][k] for k in AGENT_FIELDS if k in session.raw[i["id"]]}}
               for i in session.items if i["label"]]
    if anchors:
        write_anchor_file(ws.anchors, _scrubbed(anchors))
    # report.html, the history line, then result.json: stopped half way (Ctrl-C), the saved
    # result is the old one, which the next run sees as not made from these marks (repair)
    write_replacing(ws.report_html, result_html(_scrubbed(r), fixing=_fixing(ws, r), worse=worse,
                                                last=_last_check(ws, worse),
                                                recheck=recheck_of(ws)))
    if ws.result_html.is_file() and not ws.result_html.is_symlink():
        ws.result_html.unlink()
    _add_history_line(ws, r)
    if ws.result_json.is_file():
        make_private(ws.history)
        try:
            text = ws.result_json.read_text(encoding="utf-8")
            made = loads(text).get("made_at")
        except (ValueError, AttributeError, RecursionError):
            made = None
        stamp = re.sub(r"[^0-9A-Za-z-]", "", str(made or "").replace(":", "-"))[:32] \
            or utc_now().replace(":", "-")  # from the file: never a path, never too long
        target = ws.history / f"result-{stamp}.json"
        n = 2
        while target.exists():
            target = ws.history / f"result-{stamp}-{n}.json"
            n += 1
        if os.path.dirname(os.path.abspath(target)) != os.path.abspath(ws.history):
            raise ValueError(f"{target.name} is not a file name in history/")
        write_replacing(target, text)  # a copy: result.json is replaced below in one rename
    _write_json(ws.result_json, r)
    _same_time(ws.report_html, ws.result_json)
    return r


def _same_time(path: Path, as_file: Path) -> None:
    """`path` gets `as_file`'s modified time: a report written with its result is not older."""
    try:
        st = as_file.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError:
        pass


def _has_line(ws: Workspace, digest: str | None) -> bool:
    """Whether history.jsonl holds the line of the result made from marks `digest`."""
    try:
        text = ws.history_jsonl.read_text(encoding="utf-8")
    except OSError:
        return False
    for raw in jsonl_lines(text):
        try:
            line = loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict) and line.get("kind") == "result" and \
                line.get("marks_hash") == digest:
            return True
    return False


def _add_history_line(ws: Workspace, r: dict) -> None:
    """The result's line in history.jsonl, once: the whole file written again and renamed over
    it, so it is never half written."""
    if _has_line(ws, r.get("marks_sha256")):
        return
    marks._refuse_links(ws.history_jsonl)
    try:
        text = ws.history_jsonl.read_text(encoding="utf-8")
    except OSError:
        text = ""
    if text and not text.endswith("\n"):
        text += "\n"
    write_replacing(ws.history_jsonl, text + marks._line(_scrubbed(history_line(ws, r))),
                    newline="")


def repair(ws: Workspace) -> None:
    """After a run stopped half way through saving a result: when result.json is newer than
    report.html, report.html is drawn again, and when history.jsonl has no line for it, the
    line is added."""
    try:
        r = loads(ws.result_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(r, dict) or "labels" not in r:
        return
    if r.get("graded") is False:  # answers with no grade: no history line
        try:
            if (not ws.report_html.is_file()
                    or ws.result_json.stat().st_mtime_ns > ws.report_html.stat().st_mtime_ns):
                write_report(ws)
        except (OSError, marks.MarksError):
            pass
        return
    try:
        stale = (not ws.report_html.is_file()
                 or ws.result_json.stat().st_mtime_ns > ws.report_html.stat().st_mtime_ns)
        if stale:
            write_report(ws)
            _same_time(ws.report_html, ws.result_json)
        if r.get("marks_sha256") and ws.marks.is_file():
            _add_history_line(ws, r)
    except (OSError, marks.MarksError):
        pass  # the next result writes them



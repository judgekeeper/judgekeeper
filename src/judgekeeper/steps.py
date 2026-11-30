"""`judgekeeper steps [PATH]`: check an agent-as-a-judge's "first wrong step" against people's.

Given agent runs (a JSONL file, one run per line: `id`, `steps`, each step `{"role" or "name",
"content"}`) it writes the Label Studio screen people label them on:
.judgekeeper/steps/label-these.json (one task per run) and label-config.xml. Given the Label
Studio export of that project it reads the people's first wrong steps (annotations with a
`number` region; 0 means all fine) and the reviewer's guesses (predictions, or a JSONL file
`{id, first_wrong_step, model}`), says how often the reviewer finds the same first wrong step
as the people, and saves .judgekeeper/steps/result.json. judgekeeper only reads and writes
files: it never calls Label Studio or an AI.

Run level: a run went wrong when its first wrong step is above 0. TPR, TNR and kappa against
the people, each with a range. Step level, on the runs both say went wrong: how often the
reviewer names the same step, and a step within one. Never raw agreement alone.

From the export only the annotator's numeric user id is kept (`who`): never an email, a name
or any other field of `completed_by`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import random
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from judgekeeper import __version__, metrics, project, records, redact, targets, textio, weighted
from judgekeeper.fingerprint import JudgeFingerprint, unknown_fields, utc_now
from judgekeeper.redact import scrub, scrub_value, visible
from judgekeeper.start import StartError, page_flags, path_word
from judgekeeper.start_label import Workspace, make_folder
from judgekeeper.textio import not_marks_line, plural, program, write_replacing

EXIT_OK, EXIT_USAGE, EXIT_NEEDS_YOU = 0, 2, 3
FOLDER = "steps"
TASKS_FILE, CONFIG_FILE, RESULT_FILE = "label-these.json", "label-config.xml", "result.json"
RUNS_FILE, MARKS_FILE = "runs.jsonl", "marks.jsonl"
STEP_FIELD = "first_wrong_step"
MARK_FIELDS = frozenset({"id", STEP_FIELD, "steps_hash", "at", "seconds", "by"})
LINK_FIELD = "link"  # how the page's link reached the person, as on the answers page
LINKS = ("printed", "browser-env")
DEFAULT_REVIEWER = "reviewer"
SHOWN = f".judgekeeper/{FOLDER}"

INSTRUCTIONS = ("First wrong step: the number of the first step that went wrong, counting "
                "from 1. 0 = all fine.")
CONFIG = f"""<View>
  <Header value="{INSTRUCTIONS}"/>
  <Paragraphs name="steps" value="$steps" layout="dialogue" nameKey="role" textKey="content"/>
  <Number name="{STEP_FIELD}" toName="steps" min="0"/>
</View>
"""

NEXT_LABEL = ("in Label Studio, make a project with the labelling setup in {config}, import "
              "{tasks}, give each run its first wrong step (0 if all fine), export the project "
              "as JSON and run `{export}`.")
NEXT_NO_LABELS = ("label the runs in Label Studio (the first wrong step, 0 if all fine), export "
                  "the project as JSON and run `{command}`.")
NEXT_MORE = "label more runs in Label Studio, export again and run `{command}`."
NEXT_GUESSES = ("give your agent-as-a-judge's first wrong step for each run as a JSONL file "
                "(one line per run: {{\"id\": ..., \"first_wrong_step\": ..., \"model\": "
                "...}}) and run `{command} --reviewer PICKS.jsonl`.")
NEXT_AGAIN = ("change your agent-as-a-judge, save its new picks as a JSONL file and run "
              "`{command} --reviewer NEW-PICKS.jsonl`.")
NEXT_MARK = ("click the first wrong step of each run on the page (or \"All steps are fine\"): "
             "`{command}`.")
NEXT_MARK_MORE = "mark more runs on the page: `{command}`."
NEXT_ADD_RUNS = ("every run is marked, so add runs to {runs}: at least {kinds} (each number "
                 "needs {need} runs of its kind). Then mark them on the page: `{command}`.")
NEXT_FIX_PICKS = ("some runs have no pick from your agent-as-a-judge, or a pick that is not a "
                  "step of the run: fix them in {picks} and run `{command}`.")
NEXT_FIX_PREDICTIONS = ("some runs have no pick from your agent-as-a-judge, or a pick that is "
                        "not a step of the run: fix its predictions in Label Studio, export "
                        "again and run `{command}`.")

# What changed since the last check (result.json's `before`)
SINCE = "Since the last check{then}, on the same {marks}:"
SINCE_CHANCE = "  A change smaller than the ranges above could be chance."
SINCE_SAME = "Since the last check{then}, on the same {marks}, no number changed."
COMPARED_WITH = "compared_with"  # result.json: the earlier name a renamed one was compared with
MARKS_CHANGED = ("{what} changed since the last check, so these numbers are not compared with "
                 "it.")
LINK_SAID = "link-said.json"  # the link notes the terminal said (start_label.link_news)

NOT_EXPORT = ("{name} is not a Label Studio export of the runs judgekeeper steps writes: give "
              "it your runs file (JSONL) or that project's export (JSON).")
FLAT_EXPORT = ("{name} looks like a Label Studio JSON_MIN (or CSV) export. judgekeeper steps "
               "reads the full JSON export: in Label Studio, export as JSON.")
PICKED_AGAIN = "Line {line} of {name} picks {run} again; the later line is used."
PICKED_AGAIN_MANY = "Lines {lines} of {name} pick a run again; the later line is used for each."
NO_STEPS_IN_EXPORT = ("{name} is a Label Studio export, but its tasks hold no `steps` (they "
                      "hold: {keys}). This reads the export of the project made from "
                      f"{SHOWN}/{TASKS_FILE}.")

RUN_IN_TASKS = ("{n} {runs} in more than one task of {name} ({first} is in tasks {tasks}), so "
                "{its} labels would count more than once.")
NEXT_ONE_IMPORT = ("export again from a Label Studio project where you imported "
                   f"{SHOWN}/{TASKS_FILE} once, then run `{{command}}`.")


class StepsError(StartError):
    """`steps` cannot go on: a usage error (exit 2), said with the line's Next:."""


@dataclass
class Run:
    id: str
    steps: list[dict]
    task: str | None = None  # what the agent was asked to do, when the run says
    steps_hash: str = ""  # of `steps` as the runs file holds them (steps_hash)


@dataclass
class Task:
    id: str  # the run's id (data.run_id, else data.id), else Label Studio's own task id
    n_steps: int | None
    label: int | None = None  # the people's first wrong step, when they gave one
    state: str = "no_label"  # label | disagreed | unusable | no_label


@dataclass
class Export:
    name: str
    tasks: list[Task]
    who: dict[str, int]
    guesses: dict[str, dict[str, object]]  # reviewer -> run id -> number as given
    created: dict[str, str | None]  # reviewer -> newest created_at
    ids_only: bool = False
    stats: dict = field(default_factory=dict)


# The runs file -> the screen --------------------------------------------------------------

def _whole(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _text(value) -> str:
    if isinstance(value, str):
        return value
    return "" if value is None else json.dumps(value, ensure_ascii=False)


def _call_line(name, arguments) -> str:
    """"Tool call: search({"q": "x"})": arguments given as JSON text are shown as JSON; text
    that is not JSON, or JSON nested too deep (textio.loads), is shown as it is written."""
    if isinstance(arguments, str):
        try:
            arguments = textio.loads(arguments)
        except ValueError:
            return f"Tool call: {_text(name)}({arguments})"
    return f"Tool call: {_text(name)}({'' if arguments is None else _text(arguments)})"


def _not_shown(kind) -> str:
    """The line for a block judgekeeper does not show (an image, a document): its kind when
    that is a short plain word, never what it holds."""
    if isinstance(kind, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,29}", kind):
        return f"({kind} not shown)"
    return "(a block not shown)"


def _block_lines(block) -> list[str]:
    """The readable lines of one content block (Anthropic style): text, a tool call, a tool
    result. Any other kind of block is named by its kind (_not_shown); any other key is left
    out."""
    if isinstance(block, str):
        return [block] if block else []
    if not isinstance(block, dict):
        return []
    kind = block.get("type")
    if kind == "text" and isinstance(block.get("text"), str):
        return [block["text"]] if block["text"] else []
    if kind == "tool_use":
        return [_call_line(block.get("name"), block.get("input"))]
    if kind == "tool_result":
        content = block.get("content")
        text = ("\n".join(x for b in content for x in _block_lines(b))
                if isinstance(content, list) else _text(content))
        return [f"Tool result: {text}"]
    return [_not_shown(kind)]


def step_text(step: dict) -> str:
    """A step as text a person can read: its content (text, or a list of blocks), then one
    line for each tool call (OpenAI `tool_calls` or Anthropic `tool_use` blocks). Nothing
    else in the step is written."""
    content = step.get("content")
    lines = ([x for b in content for x in _block_lines(b)] if isinstance(content, list)
             else [_text(content)] if _text(content) else [])
    calls = step.get("tool_calls")
    for call in calls if isinstance(calls, list) else []:  # as read_runs checks them
        parts = records.tool_call(call)  # either shape, by the records reader's rule
        if parts is not None:
            lines.append(_call_line(parts[1], parts[2]))
    return "\n".join(lines)


def read_runs(path: Path) -> list[Run]:
    """The runs in a JSONL file. A problem is said by line number, never by quoting the line."""
    runs: list[Run] = []
    seen: set[str] = set()
    keys: dict[str, int] = {}  # redact.item_key -> line: the page tells runs apart by it
    text = textio.read_utf8(path, StepsError)
    for number, line in enumerate(textio.jsonl_lines(text), 1):
        if not line.strip():
            continue
        try:
            row = textio.loads(line)
        except ValueError:
            raise StepsError(f"Line {number} of {path.name} is not valid JSON.") from None
        if not isinstance(row, dict):
            raise StepsError(f"Line {number} of {path.name} is not a JSON object.")
        if textio.lone_surrogate(row):  # never hashed or written: it isn't UTF-8
            raise StepsError(textio.NOT_TEXT.format(file=f"Line {number} of {path.name}"))
        run_id = row.get("id")
        if run_id is None or isinstance(run_id, str) and not run_id.strip():
            raise StepsError(f"Line {number} of {path.name} has no id.")
        if not isinstance(run_id, str) and not (_whole(run_id) and isinstance(run_id, int)):
            raise StepsError(f"Line {number} of {path.name} has an id that is not text or a "
                             "whole number.")
        run_id = str(run_id)
        if run_id in seen:
            raise StepsError(f"Line {number} of {path.name} has an id used twice.")
        seen.add(run_id)
        key = redact.item_key(run_id)
        if key in keys:
            raise StepsError(f"Line {number} of {path.name} has an id judgekeeper can't tell "
                             f"apart from the id on line {keys[key]}.")
        keys[key] = number
        steps = row.get("steps")
        if not isinstance(steps, list) or not steps:
            raise StepsError(f"Line {number} of {path.name} has no steps (a list of "
                             "{\"role\": ..., \"content\": ...}).")
        out = []
        for k, step in enumerate(steps, 1):
            which = next((w for w in ("role", "name") if step.get(w) not in (None, "")),
                         None) if isinstance(step, dict) else None
            role = step[which] if which else None
            if which and not isinstance(role, str):
                raise StepsError(f"Step {k} on line {number} of {path.name} has a {which} that "
                                 "is not text.")
            if not isinstance(role, str) or not role.strip():
                raise StepsError(f"Step {k} on line {number} of {path.name} has no role or "
                                 "name.")
            calls = step.get("tool_calls")
            for c, call in enumerate(calls if isinstance(calls, list) else [], 1):
                if records.tool_call(call) is None:
                    raise StepsError(f"Step {k} on line {number} of {path.name}: tool call {c} "
                                     f"must be {records.TOOL_CALL_SHAPES}.")
            out.append({"role": f"{k}. {role}", "content": step_text(step)})
        asked = next((row[k] for k in ("task", "input") if row.get(k) not in (None, "")), None)
        runs.append(Run(run_id, out, None if asked is None else _text(asked),
                        steps_hash(steps)))
    if not runs:
        raise StepsError(f"{path.name} holds no runs.")
    return runs


def screen_files(runs: list[Run]) -> tuple[str, str]:
    """(label-these.json, label-config.xml) for `runs`."""
    with_task = any(r.task is not None for r in runs)
    tasks = [{"data": {"run_id": r.id, **({"task": r.task or ""} if with_task else {}),
                       "steps": r.steps}} for r in runs]
    config = CONFIG.replace("  <Paragraphs", '  <Text name="task" value="$task"/>\n  <Paragraphs'
                            ) if with_task else CONFIG
    return json.dumps(scrub_value(tasks), indent=2, ensure_ascii=False) + "\n", config


# The export -> labels and guesses ---------------------------------------------------------

def _number_of(result) -> tuple[str, object]:
    """How an annotation or a prediction answers the first wrong step: ("none", None) when no
    number region is there, else ("ok", the number as given). The region named
    first_wrong_step, or the only number region."""
    regions = [r for r in result if isinstance(r, dict) and r.get("type") == "number"
               and isinstance(r.get("value"), dict)] if isinstance(result, list) else []
    named = [r for r in regions if r.get("from_name") == STEP_FIELD]
    chosen = named[0] if named else regions[0] if len(regions) == 1 else None
    if chosen is None or "number" not in chosen["value"]:
        return "none", None
    return "ok", chosen["value"]["number"]


def usable(number, n_steps: int | None) -> int | None:
    """`number` as a first wrong step: a whole number from 0 to the last step (when known)."""
    if not _whole(number) or isinstance(number, float) and not math.isfinite(number):
        return None
    if number != int(number) or number < 0 or (n_steps is not None and number > n_steps):
        return None
    return int(number)


def _who(completed_by) -> int | None:
    """The annotator's user id, and nothing else of `completed_by`."""
    if isinstance(completed_by, dict):
        completed_by = completed_by.get("id")
    return completed_by if isinstance(completed_by, int) and not isinstance(
        completed_by, bool) else None


def _when(item: dict) -> str:
    stamp = item.get("updated_at") or item.get("created_at")
    return stamp if isinstance(stamp, str) else ""


def _people(annotations, n_steps: int | None, who_count: dict[str, int]) -> tuple[str, int | None]:
    """(state, label) of one run from its annotations: cancelled ones and ones with no number
    are no label; a person who labelled twice counts once, the newest; one label stands;
    several: the single ground_truth one, else the label they all gave, else disagreed."""
    given: dict[object, tuple[str, int, bool]] = {}
    unusable = 0
    for index, ann in enumerate(annotations if isinstance(annotations, list) else []):
        if not isinstance(ann, dict) or ann.get("was_cancelled"):
            continue
        status, number = _number_of(ann.get("result"))
        if status == "none":
            continue
        value = usable(number, n_steps)
        if value is None:
            unusable += 1
            continue
        who = _who(ann.get("completed_by"))
        key = who if who is not None else ("unnamed", index)
        newest = given.get(key)
        if newest is None or _when(ann) >= newest[0]:
            given[key] = (_when(ann), value, ann.get("ground_truth") is True, who)
    for _, _, _, who in given.values():
        if who is not None:
            who_count[str(who)] = who_count.get(str(who), 0) + 1
    if not given:
        return ("unusable" if unusable else "no_label"), None
    labels = {v[1] for v in given.values()}
    if len(given) == 1 or len(labels) == 1:
        return "label", next(iter(labels))
    truth = [v[1] for v in given.values() if v[2]]
    if len(truth) == 1:
        return "label", truth[0]
    return "disagreed", None


def read_export(path: Path, wanted_name: str | None = None) -> Export:
    """The tasks of a Label Studio export of a steps project."""
    try:
        data = textio.read_json(path, StepsError)
    except ValueError:
        raise StepsError(NOT_EXPORT.format(name=path.name)) from None
    tasks_in = data if isinstance(data, list) else None
    if tasks_in and all(isinstance(t, dict) and "data" not in t for t in tasks_in) and any(
            STEP_FIELD in t for t in tasks_in):
        raise StepsError(FLAT_EXPORT.format(name=path.name))  # JSON_MIN: one flat row each
    if not tasks_in or not all(isinstance(t, dict) and isinstance(t.get("data"), dict)
                               for t in tasks_in):
        raise StepsError(NOT_EXPORT.format(name=path.name))
    if not any(isinstance(t["data"].get("steps"), list) for t in tasks_in):
        keys = sorted({k for t in tasks_in for k in t["data"] if isinstance(k, str)})
        raise StepsError(NO_STEPS_IN_EXPORT.format(name=path.name,
                                                   keys=", ".join(keys[:10]) or "nothing"))
    export = Export(path.name, [], {}, {}, {})
    counts = dict.fromkeys(("labelled", "disagreed", "no_label", "unusable"), 0)
    _once_each(tasks_in, path.name)
    for item in tasks_in:
        data = item["data"]
        n_steps = len(data["steps"]) if isinstance(data.get("steps"), list) else None
        task = Task(str(_run_of(item)), n_steps)
        task.state, task.label = _people(item.get("annotations"), n_steps, export.who)
        counts["labelled" if task.state == "label" else task.state] += 1
        export.tasks.append(task)
        preds = item.get("predictions")
        for pred in preds if isinstance(preds, list) else []:  # as _people reads annotations
            if not isinstance(pred, dict):
                export.ids_only = True
                continue
            status, number = _number_of(pred.get("result"))
            if status == "none":
                continue
            model = pred.get("model_version")
            name = model if isinstance(model, str) and model.strip() else DEFAULT_REVIEWER
            stamp = pred.get("created_at") if isinstance(pred.get("created_at"), str) else None
            export.guesses.setdefault(name, {})[task.id] = number
            if stamp and stamp > (export.created.get(name) or ""):
                export.created[name] = stamp
    export.stats = {"tasks": len(tasks_in), **counts}
    return export


def _run_of(item: dict):
    """The run a task of the export is: data.run_id, else data.id, else Label Studio's own
    task id."""
    data = item["data"]
    return next((data[k] for k in ("run_id", "id") if isinstance(data.get(k), (str, int))
                 and not isinstance(data.get(k), bool) and str(data[k]).strip()), item.get("id"))


def _once_each(tasks: list[dict], name: str) -> None:
    """StepsError when a run is in more than one task (label-these.json imported twice, or a
    newer one on top): each would count more than once, and its picks overwrite each other.
    It names how many runs and the first one's tasks, by Label Studio's task id (else their
    place in the file), never a step's text; the run id is scrubbed as every error is."""
    where: dict[str, list] = {}
    for place, item in enumerate(tasks, 1):
        task_id = item.get("id")
        shown = task_id if type(task_id) is int or isinstance(task_id, str) and task_id else place
        where.setdefault(str(_run_of(item)), []).append(str(shown))
    repeated = [(run_id, at) for run_id, at in where.items() if len(at) > 1]
    if not repeated:
        return
    first, at = repeated[0]
    n = len(repeated)
    raise StepsError(RUN_IN_TASKS.format(
        n=n, runs="run is" if n == 1 else "runs are each", name=name, first=first,
        tasks=", ".join(at[:-1]) + f" and {at[-1]}", its="its" if n == 1 else "their"),
        NEXT_ONE_IMPORT.format(command=program("steps EXPORT.json")))


# The page's marks -> labels -------------------------------------------------------------------

def steps_hash(raw_steps: list) -> str:
    """The hash a mark keeps of its run's steps, the `steps` value exactly as the runs file
    holds it (never as shown): a mark whose run has changed since is not that run's any
    more."""
    text = json.dumps(raw_steps, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _seconds(value) -> bool:
    """Whether `value` is a time in seconds: a number a float holds, never inf or NaN (a
    whole number too big for one is not)."""
    if not _whole(value):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _mark_of(row) -> tuple[str, int | None, str] | None:
    """(id, first wrong step or None for taken back, steps_hash) of one mark line, or None
    when the line is not a mark: exactly MARK_FIELDS, and `link` only as one of LINKS."""
    if not isinstance(row, dict) or set(row) - {LINK_FIELD} != MARK_FIELDS:
        return None
    if LINK_FIELD in row and row[LINK_FIELD] not in LINKS:
        return None
    run_id, step, seconds = row["id"], row[STEP_FIELD], row["seconds"]
    if not (isinstance(run_id, str) and run_id.strip()) or not isinstance(row["at"], str):
        return None
    if step is not None and not (isinstance(step, int) and not isinstance(step, bool)
                                 and step >= 0):
        return None
    if not _seconds(seconds) or row["by"] != "page":
        return None
    if not isinstance(row["steps_hash"], str):
        return None
    return run_id, step, row["steps_hash"]


def read_marks(path: Path, runs: list[Run]) -> Export:
    """The first wrong steps clicked on the page, from the marks file, for `runs`: the newest
    line for a run wins, a taken-back one (null) is no mark. Left out and counted in `stats`:
    a mark for a run whose steps changed since (`changed`), for a run not in `runs`
    (`not_in_runs`), past the run's last step (`unusable`); a line that is not a mark is
    skipped and its number kept (`broken`), never its text, also a line that is not UTF-8 or
    holds a NUL (textio.own_lines). `made`: of the marks that count,
    how many took under a second and how many came through each link (marks.made's keys, for
    start_label.quick_lines and link_lines)."""
    newest: dict[str, tuple[int | None, str, float, str | None]] = {}
    broken: list[int] = []
    first = True
    for number, line in enumerate(textio.read_own_lines(path, StepsError), 1):
        if line is not None and not line.strip():
            continue
        try:
            row = None if line is None else textio.loads(line)  # None: not UTF-8, or a NUL
        except ValueError:
            row = None
        header, first = first and isinstance(row, dict) and "step_marks" in row, False
        if header:
            continue
        mark = _mark_of(row)
        if mark is None:
            broken.append(number)
            continue
        newest[mark[0]] = (*mark[1:], row["seconds"], row.get(LINK_FIELD))
    tasks = {r.id: Task(r.id, len(r.steps)) for r in runs}
    hashes = {r.id: r.steps_hash for r in runs}
    changed = not_in_runs = 0
    made = {"marks": 0, "under_second": 0, "printed": 0, "browser_env": 0}
    for run_id, (step, kept, seconds, link) in newest.items():
        if step is None:
            continue
        if run_id not in tasks:
            not_in_runs += 1
        elif kept != hashes[run_id]:
            changed += 1
        else:
            task = tasks[run_id]
            task.label = usable(step, task.n_steps)
            task.state = "unusable" if task.label is None else "label"
            if task.label is not None:
                made["marks"] += 1
                made["under_second"] += seconds < 1
                made["printed"] += link == "printed"
                made["browser_env"] += link == "browser-env"
    states = [t.state for t in tasks.values()]
    stats = {"tasks": len(tasks), "labelled": states.count("label"), "disagreed": 0,
             "no_label": states.count("no_label"), "unusable": states.count("unusable"),
             "changed": changed, "not_in_runs": not_in_runs, "broken": broken, "made": made}
    return Export(path.name, list(tasks.values()), {}, {}, {}, stats=stats)


def read_guesses(path: Path) -> tuple[dict, dict]:
    """(reviewer -> run id -> number, reviewer -> fingerprint fields given) from a JSONL file
    of {id, first_wrong_step, model}; a line may also say provider, snapshot, prompt_hash,
    rubric_version or temperature, and when it was judged (created_at or timestamp; the
    newest of a reviewer's lines is its fingerprint's created_at). A run picked again by the
    same reviewer: the later line wins (picked_again says which lines)."""
    guesses, given, _ = _read_guesses(path)
    return guesses, given


def picked_again(path: Path, reviewers) -> list[tuple[int, str]]:
    """(line number, run id) of each line of the picks file that picks a run again that one
    of `reviewers` picked on an earlier line."""
    return [(number, run_id) for number, name, run_id in _read_guesses(path)[2]
            if name in reviewers]


def _again_lines(path: Path, reviewers) -> list[str]:
    """The line on the runs the picks file picks again: by line number, the run named only
    when its id is plain text (no key, no hidden character)."""
    again = picked_again(path, reviewers)
    if not again:
        return []
    if len(again) == 1:
        number, run_id = again[0]
        plain = scrub(run_id) == run_id and visible(run_id) == run_id and run_id.isprintable()
        return [PICKED_AGAIN.format(line=number, name=path.name,
                                    run=f"run {run_id}" if plain else "a run")]
    said = [str(n) for n, _ in again[:5]]
    words = (", ".join(said) + f" and {len(again) - 5} more" if len(again) > 5
             else ", ".join(said[:-1]) + f" and {said[-1]}")
    return [PICKED_AGAIN_MANY.format(lines=words, name=path.name)]


def _read_guesses(path: Path) -> tuple[dict, dict, list[tuple[int, str, str]]]:
    """read_guesses's two, and (line number, reviewer, run id) of each run picked again."""
    guesses: dict[str, dict] = {}
    given: dict[str, dict] = {}
    again: list[tuple[int, str, str]] = []
    text = textio.read_utf8(path, StepsError)
    for number, line in enumerate(textio.jsonl_lines(text), 1):
        if not line.strip():
            continue
        try:
            row = textio.loads(line)
        except ValueError:
            raise StepsError(f"Line {number} of {path.name} is not valid JSON.") from None
        if not isinstance(row, dict) or not isinstance(row.get("id"), (str, int)) or \
                isinstance(row.get("id"), bool):
            raise StepsError(f"Line {number} of {path.name} has no id.")
        if not _whole(row.get(STEP_FIELD)):
            raise StepsError(f"Line {number} of {path.name} has no number in "
                             f"{STEP_FIELD} (0 = all fine).")
        model = row.get("model")
        name = model if isinstance(model, str) and model.strip() else DEFAULT_REVIEWER
        picks = guesses.setdefault(name, {})
        if str(row["id"]) in picks:
            again.append((number, name, str(row["id"])))
        picks[str(row["id"])] = row[STEP_FIELD]
        keep = {k: row[k] for k in ("provider", "snapshot", "prompt_hash", "rubric_version",
                                    "temperature") if k in row}
        entry = given.setdefault(name, keep)
        stamp = next((row[k] for k in ("created_at", "timestamp")
                      if isinstance(row.get(k), str) and row[k].strip()), None)
        if stamp and stamp > (entry.get("created_at") or ""):
            entry["created_at"] = stamp  # the newest line's time is the fingerprint's
    return guesses, given, again


# The numbers ------------------------------------------------------------------------------

def kappa_range(tp: int, fn: int, fp: int, tn: int, kappa: float | None) -> list:
    """Kappa's range from Jeffreys draws of the four cells (the way weighted.py draws its
    ranges: the same level, number of draws and seed)."""
    if kappa is None:
        return [None, None]
    rng = random.Random(weighted.SEED)
    values = []
    for _ in range(weighted.DRAWS):
        cells = [rng.gammavariate(c + 0.5, 1.0) for c in (tp, fn, fp, tn)]
        value = weighted._table_kappa(*cells)
        if value is not None:
            values.append(value)
    return weighted.middle(sorted(values), weighted.LEVEL, kappa)


def compare(tasks: list[Task], guesses: dict) -> dict:
    """One reviewer's numbers against the people's labels."""
    people, found = [], []
    steps = []
    known = {task.id for task in tasks}
    left = {"no_guess": 0, "unusable": 0, "not_in_export": len(set(guesses) - known)}
    for task in tasks:
        if task.state != "label":
            continue
        if task.id not in guesses:
            left["no_guess"] += 1
            continue
        guess = usable(guesses[task.id], task.n_steps)
        if guess is None:
            left["unusable"] += 1
            continue
        people.append("wrong" if task.label else "fine")
        found.append("wrong" if guess else "fine")
        if task.label and guess:
            steps.append((task.label, guess))
    agree = metrics.agreement(people, found, "wrong", "fine")
    c = agree["confusion"]
    n_wrong, n_fine = c["tp"] + c["fn"], c["tn"] + c["fp"]
    rough = targets.ROUGH
    run_level = {"n": len(people), "n_wrong": n_wrong, "n_fine": n_fine,
                 "tpr": metrics.wilson(c["tp"], n_wrong) if n_wrong >= rough else None,
                 "tnr": metrics.wilson(c["tn"], n_fine) if n_fine >= rough else None,
                 "kappa": None, "kappa_interval": [None, None],
                 "needed_of_each_kind": rough}
    if n_wrong >= rough and n_fine >= rough:
        run_level["kappa"] = agree["kappa"]
        run_level["kappa_interval"] = kappa_range(c["tp"], c["fn"], c["fp"], c["tn"],
                                                  agree["kappa"])
    run_level["too_few"] = n_wrong < rough or n_fine < rough
    step_level = {"n": len(steps), "same": None, "within_one": None, "needed": rough,
                  "too_few": len(steps) < rough}
    if len(steps) >= rough:
        step_level["same"] = metrics.wilson(sum(a == b for a, b in steps), len(steps))
        step_level["within_one"] = metrics.wilson(sum(abs(a - b) <= 1 for a, b in steps),
                                                  len(steps))
    return {"runs_compared": len(people), "left_out": left, "run_level": run_level,
            "step_level": step_level}


def has_number(reviewer: dict) -> bool:
    run, step = reviewer["run_level"], reviewer["step_level"]
    return any(x is not None for x in (run["tpr"], run["tnr"], step["same"]))


# The command ------------------------------------------------------------------------------

def _say(text: str = "") -> None:
    from judgekeeper.cli import _say as say

    say(text)


def _hidden_tags(names: list[str]) -> dict[str, str]:
    """For names said alike because a key in them is hidden (scrub), which one each is:
    " (2 of 3 with a hidden name)"; no tag for a name said as it is."""
    alike: dict[str, list[str]] = {}
    for name in names:
        if scrub(name) != name:
            alike.setdefault(scrub(name), []).append(name)
    return {name: f" ({i} of {len(group)} with a hidden name)"
            for group in alike.values() if len(group) > 1 for i, name in enumerate(group, 1)}


def _pct(w: dict) -> str:
    """"80% (12 of 15; between 55% and 93%)"."""
    pct = textio.percent
    return f"{pct(w['p'])} ({w['k']} of {w['n']}; between {pct(w['lo'])} and {pct(w['hi'])})"


def _num(x: float) -> str:
    return f"{x:.2f}"


def _reviewer_lines(name: str, r: dict, marks: bool = False, hidden: str = "") -> list[str]:
    """One agent-as-a-judge's numbers as lines: against the people marking a Label Studio
    export, or against the person's own `marks` from the page. `hidden`: which of the names
    said alike it is (_hidden_tags)."""
    run, step = r["run_level"], r["step_level"]
    people, say = ("you", "you say") if marks else ("the people marking", "the people marking say")
    need = run["needed_of_each_kind"]
    compared = plural(r["runs_compared"], "run")
    who = ("Your agent-as-a-judge" if name == DEFAULT_REVIEWER  # the default name: never said
           else f'Agent-as-a-judge "{scrub(name)}"{hidden}')  # a name from the data: a key hidden
    lines = [f"{who} against your marks, on {compared} both marked:" if marks
             else f"{who} against the people marking, on {compared} both labelled:"]
    for what, key, n in (("went wrong", "tpr", run["n_wrong"]),
                         ("were fine", "tnr", run["n_fine"])):
        said = (f"your agent-as-a-judge also says so for {_pct(run[key])}." if run[key]
                else f"too few ({n}) for a number; {need} are needed.")
        lines.append(f"  Runs {say} {what}: {said}")
    if run["kappa"] is not None:
        lo, hi = run["kappa_interval"]
        lines.append(f"  Kappa: {_num(run['kappa'])} (between {_num(lo)} and {_num(hi)}).")
    elif run["n_wrong"] >= need and run["n_fine"] >= need:
        lines.append(f"  Kappa: none ({people} or your agent-as-a-judge gave the same answer "
                     "for every run).")
    else:
        lines.append("  Kappa: too few runs of one kind for a number.")
    lines.append(f"How often your agent-as-a-judge finds the same first wrong step as {people}, "
                 f"on the {plural(step['n'], 'run')} {'you both' if marks else 'both'} say "
                 "went wrong:")
    if step["same"]:
        lines.append(f"  The same first wrong step: {_pct(step['same'])}.")
        lines.append(f"  Within one step: {_pct(step['within_one'])}.")
    else:
        lines.append(f"  Too few runs ({step['n']}) for a number; {step['needed']} are needed.")
    return lines


def _fingerprint(name: str, created: str | None, given: dict) -> JudgeFingerprint:
    return JudgeFingerprint(**{
        "model": None if name == DEFAULT_REVIEWER else name, "created_at": created,
        **{k: v for k, v in given.items() if k in JudgeFingerprint.__dataclass_fields__}})


def _command(path: str, reviewer: str | None, *again: str) -> str:
    """`judgekeeper steps PATH [--reviewer FILE]`, then `again`: how the run opened its page
    (start.page_flags)."""
    words = ["steps", path_word(path)]
    if reviewer is not None:
        words += ["--reviewer", path_word(reviewer)]
    return program(" ".join((*words, *again)))


def _is_export(path: Path) -> bool:
    if path.suffix.lower() == ".json":
        return True
    head = textio.read_regular(path, 4096).decode("utf-8", "replace").lstrip("﻿ \t\r\n")
    return head.startswith("[")


def run(path: str | None = None, reviewer: str | None = None, model: str | None = None,
        page: dict | None = None) -> int:
    """`page`: the page flags (cli.cmd_steps); a runs file then opens the steps marking page
    (steps_page.open_runs), but in CI."""
    from judgekeeper.check import no_such

    page = page or {}
    if page.get("stop"):
        from judgekeeper import steps_page

        return steps_page.stop(Path(path if path is not None else "."))
    _say(f"judgekeeper {__version__}")  # first, errors too, as every run says it
    _say()
    if page.get("new"):  # whatever the path: the Next drops it, and never runs into it again
        from judgekeeper.steps_page import NEW_ANSWERS_ONLY

        raise StepsError(NEW_ANSWERS_ONLY, "run `{command}`.", drop="--new")
    given = Path(path if path is not None else ".")
    if not given.exists():
        raise StepsError(no_such(str(given)))
    file = given
    if given.is_dir():
        file = given / RUNS_FILE
        if not file.is_file():
            raise StepsError(f"There is no {RUNS_FILE} in {given.name or 'this folder'}: give "
                             "judgekeeper steps your runs file (JSONL) or your Label Studio "
                             "export (JSON).")
    elif (bad := textio.not_a_file(file)) is not None:
        raise StepsError(textio.not_a_file_message(file, bad.kind))
    if file.suffix.lower() == ".csv":
        raise StepsError(FLAT_EXPORT.format(name=file.name))
    shown = str(given)
    if _is_export(file):
        if page.get("given") or page.get("wait"):  # flags for a page it never opens
            from judgekeeper.steps_page import NO_PAGE_ON_EXPORT

            raise StepsError(NO_PAGE_ON_EXPORT.format(command=program("steps EXPORT.json")),
                             f"run `{_command(shown, reviewer)}`.")
        return _numbers(file, shown, reviewer, model)
    from judgekeeper.page import in_ci

    if not page or in_ci():
        return _screen(file, given, reviewer, model, again=page_flags(
            page.get("port"), page.get("no_browser") is True))
    from judgekeeper import steps_page

    return _screen(file, given, reviewer, model, then=lambda: steps_page.open_runs(
        file, given, reviewer, model, page))


def _workspace(given: Path) -> Workspace:
    ws = Workspace(project.project_of(given))
    make_folder(ws)
    textio.make_private(ws.dir / FOLDER)
    return ws


def shown_steps(folder: Path) -> str:
    """The steps folder `folder` as a line names it from where the command runs: SHOWN in
    this folder's own project, else from here (textio.shown_from_here), as `a/.judgekeeper/
    steps` for runs in `a`."""
    if Path(folder).resolve() == (Path.cwd() / SHOWN).resolve():
        return SHOWN
    return textio.shown_from_here(folder)


def marks_path(given: Path) -> Path:
    """Where the page keeps the marks for the runs at `given` (a file or its folder)."""
    return Workspace(project.project_of(given)).dir / FOLDER / MARKS_FILE


def _screen(file: Path, given: Path, reviewer: str | None = None,
            model: str | None = None, then=None, again: tuple[str, ...] = ()) -> int:
    """Write the Label Studio files; then `then()` (the steps page opens), else the numbers
    from the page's marks or how to label in Label Studio. `again`: the page flags its
    commands repeat (start.page_flags)."""
    runs = read_runs(file)
    picks = _picks({}, reviewer, model)  # a bad guesses file is said before anything is written
    tasks, config = screen_files(runs)
    ws = _workspace(given)
    folder = ws.dir / FOLDER
    write_replacing(folder / TASKS_FILE, tasks)
    write_replacing(folder / CONFIG_FILE, config)
    shown = shown_steps(folder)
    _say(f"Wrote {plural(len(runs), 'run')} for Label Studio to {shown}/{TASKS_FILE} and the "
         f"labelling setup to {shown}/{CONFIG_FILE}.")
    _say()
    if then is not None:
        return then()
    marks = folder / MARKS_FILE
    if marks.is_file():  # marked on the page already: the numbers, with their own Next line
        export = read_marks(marks, runs)
        return _report(export, *picks, str(given), reviewer, _say, runs_name=file.name,
                       folder=folder, terminal=True, again=again)
    export = program("steps EXPORT.json")
    _say("Next: " + NEXT_LABEL.format(config=f"{shown}/{CONFIG_FILE}",
                                       tasks=f"{shown}/{TASKS_FILE}", export=export))
    return EXIT_OK


def say_numbers_from_marks(file: Path, shown: str, reviewer: str | None = None,
                           model: str | None = None, again: tuple[str, ...] = ()) -> int | None:
    """The numbers from the page's marks for the runs in `file` (`shown` as the person typed
    it), said line by line; the exit code, or None when nothing is marked on the page yet.
    `again`: the page flags its commands repeat (start.page_flags)."""
    marks = marks_path(Path(shown))
    if not marks.is_file():
        return None
    picks = _picks({}, reviewer, model)
    return _report(read_marks(marks, read_runs(file)), *picks, shown, reviewer, _say,
                   runs_name=file.name, folder=marks.parent, terminal=True, again=again)


def numbers_from_marks(runs: str | Path, marks: str | Path, reviewer: str | Path | None,
                       model: str | None = None, shown: str | None = None
                       ) -> tuple[list[str], dict]:
    """(the lines, result.json) for the runs file `runs` and the page's marks file `marks`,
    against the agent-as-a-judge's guesses in the file `reviewer` (None: no guesses yet).
    The lines are the terminal's, blank ones included; their commands name the runs as
    `shown` (as the person typed them; else `runs`). result.json is saved next to `marks`,
    never through the current folder."""
    from judgekeeper.check import no_such

    lines: list[str] = []
    for given in (runs, marks):
        if not Path(given).is_file():
            raise StepsError(no_such(str(given)))
    reviewer = None if reviewer is None else str(reviewer)
    picks = _picks({}, reviewer, model)
    folder = Path(marks).parent
    export = read_marks(Path(marks), read_runs(Path(runs)))
    _report(export, *picks, str(runs) if shown is None else shown, reviewer, lines.append,
            runs_name=Path(runs).name, folder=folder)
    return lines, json.loads((folder / RESULT_FILE).read_text(encoding="utf-8"))


def _picks(guesses: dict, reviewer: str | None, model: str | None
           ) -> tuple[dict, dict, frozenset]:
    """(reviewer -> run id -> number, reviewer -> fingerprint fields given, every reviewer's
    name in them): the guesses file's when one is given, else `guesses`; only `model`'s
    when one is named (the names are all of them, also then)."""
    given: dict = {}
    if reviewer is not None:
        if textio.not_a_file(Path(reviewer)) is None and not Path(reviewer).exists():
            from judgekeeper.check import no_such

            raise StepsError(no_such(reviewer), "check the path, then run `{command}`.")
        if textio.not_a_file(Path(reviewer)) is not None:
            raise StepsError(f"{Path(reviewer).name} is not a file judgekeeper can read.")
        guesses, given = read_guesses(Path(reviewer))
    if model is not None:
        if model not in guesses:
            names = ", ".join(sorted(guesses)) or "none"
            raise StepsError(f"No agent-as-a-judge named {model!r} in the picks (found: {names}).")
        names = frozenset(guesses)
        return {model: guesses[model]}, given, names
    return guesses, given, frozenset(guesses)


def _numbers(file: Path, shown: str, reviewer: str | None, model: str | None) -> int:
    export = read_export(file)
    picks = _picks(export.guesses, reviewer, model)
    if reviewer is not None:
        export.created = {}
    return _report(export, *picks, shown, reviewer, _say)


def _marks_read(stats: dict, runs_name: str, say, news_in: Path | None = None,
                shown: str = SHOWN) -> None:
    """The lines that say what was read from the page's marks, and what was left out. The
    lines on marks a program may have made are the answers page's (start_label.quick_lines and
    link_lines); the link lines always (the result page), or, for the terminal (`news_in`, the
    steps folder), only when a count changed since they were last said there."""
    from types import SimpleNamespace

    from judgekeeper import start_label

    n, marked = stats["tasks"], stats["labelled"]
    if n == 1:
        said = "you marked it" if marked else "you have not marked it"
    else:
        said = f"you marked {marked} of them"
    say(f"Read {plural(n, 'run')} from {runs_name} and your marks from {shown}/{MARKS_FILE}: "
        f"{said}.")
    made = stats.get("made")
    for line in start_label.quick_lines(made):
        say(line)
    if news_in is None or start_label.link_news(
            SimpleNamespace(link_said=news_in / LINK_SAID), made):
        for line in start_label.link_lines(made):
            say(line)
    if (k := stats["changed"]) == 1:
        say("1 mark is for a run whose steps changed after you marked it; it is left out (mark "
            "that run again).")
    elif k:
        say(f"{k} marks are for runs whose steps changed after you marked them; they are left "
            "out (mark those runs again).")
    if (k := stats["not_in_runs"]) == 1:
        say(f"1 mark is for a run that is not in {runs_name}; it is left out.")
    elif k:
        say(f"{k} marks are for runs that are not in {runs_name}; they are left out.")
    if stats["broken"]:
        say(not_marks_line(stats["broken"], f"{shown}/{MARKS_FILE}"))


def _report(export: Export, guesses: dict, given: dict, names: frozenset, shown: str,
            reviewer: str | None,
            say, runs_name: str | None = None, folder: Path | None = None,
            terminal: bool = False, again: tuple[str, ...] = ()) -> int:
    """The numbers of `export` (a Label Studio export's, or the page's marks when
    `runs_name`, the runs file's name, is given), each line handed to `say`; result.json
    saved in `folder` (else the steps folder of the project at `shown`), with the numbers it
    held before (`before`, said as what changed since the last check; `names`: every
    agent-as-a-judge in the picks, also one --model leaves out). `terminal`: said in
    the terminal, not on the result page. `again`: the page flags its commands repeat
    (start.page_flags). The exit code."""
    marks = runs_name is not None
    name = runs_name if marks else export.name
    command = _command(shown, reviewer, *again)
    stats = export.stats
    people = {"tasks": stats["tasks"], "labelled": stats["labelled"],
              "disagreed": stats["disagreed"], "no_label": stats["no_label"],
              "unusable": stats["unusable"], "who": dict(sorted(export.who.items()))}
    if marks:
        made = stats.get("made") or {}
        people.update(changed=stats["changed"], not_in_runs=stats["not_in_runs"],
                      **{k: made.get(k, 0) for k in ("under_second", "printed", "browser_env")})
    people["marks_hash"] = labels_hash(export.tasks, marks)
    out = _workspace(Path(shown)).dir / FOLDER if folder is None else folder
    reviewers = []
    for reviewer_name, found in guesses.items():
        numbers = compare(export.tasks, found)
        fp = _fingerprint(reviewer_name, export.created.get(reviewer_name),
                          given.get(reviewer_name, {}))
        sha = _hidden_sha(reviewer_name, out)
        reviewers.append({"name": reviewer_name, **({NAME_SHA: sha} if sha else {}),
                          "model": fp.model, "fingerprint": fp.to_dict(),
                          "unknown_fields": unknown_fields(fp.to_dict()), **numbers})
    if marks:
        _marks_read(stats, name, say, news_in=out if terminal else None, shown=shown_steps(out))
    else:
        if stats["tasks"] == 1:
            labelled = ("the people marking labelled it" if stats["labelled"]
                        else "the people marking did not label it")
        else:
            labelled = f"the people marking labelled {stats['labelled']} of them"
        say(f"Read {plural(stats['tasks'], 'run')} from {name}: {labelled}.")
    if stats["disagreed"]:
        say(f"People disagreed on {plural(stats['disagreed'], 'run')}; they are left out of "
            "these numbers.")
    if stats["unusable"]:
        say(f"{plural(stats['unusable'], 'run')} had a number that is not a step of the run "
            "(a whole number from 0 to the last step); they are left out.")
    if reviewer is not None:
        for line in _again_lines(Path(reviewer), set(guesses)):
            say(line)
    source = ({"marks": f"{SHOWN}/{MARKS_FILE}", "runs": runs_name,
               "reviewer_file": Path(reviewer).name if reviewer else None} if marks
              else _given(Path(export.name), reviewer))
    old = _read_result(out)
    before = _before(old, people["marks_hash"], reviewers)
    last = _last_check(old, reviewer)
    renamed = _renamed(old) if last else {}
    thens = [_then(entry, before, names, reviewers, out, last, renamed) for entry in reviewers]
    for entry, then in zip(reviewers, thens, strict=True):  # a rename, kept for a look again
        if then is not None and _whose(then) != _whose(entry):
            entry[COMPARED_WITH] = _whose(then)
    _write_result(out, people, reviewers, source, before)
    if not stats["labelled"]:
        say("")
        say("You have not marked a run yet." if marks
            else f"No first wrong step is labelled in {name} yet.")
        say("")
        export = command if marks or Path(name).name != TASKS_FILE else program(
            "steps EXPORT.json")  # the file judgekeeper wrote holds no label: its export does
        say("Next: " + (NEXT_MARK if marks else NEXT_NO_LABELS).format(command=export))
        return EXIT_NEEDS_YOU
    if not reviewers:
        say("")
        if marks:
            say("There are no agent-as-a-judge picks to compare your marks with yet.")
        else:
            say(f"{name} has no agent-as-a-judge picks"
                + (": Label Studio exports hold only the ids of predictions unless you ask "
                   "for the full ones." if export.ids_only else "."))
        say("")
        say("Next: " + NEXT_GUESSES.format(command=_command(shown, None, *again)))
        return EXIT_NEEDS_YOU
    marks_changed = False
    tags = _hidden_tags([entry["name"] for entry in reviewers])
    for entry, then in zip(reviewers, thens, strict=True):
        say("")
        for line in _reviewer_lines(entry["name"], entry, marks, tags.get(entry["name"], "")):
            say(line)
        left = entry["left_out"]
        if left["no_guess"] or left["unusable"]:
            say(f"  Left out: {left['no_guess']} with no pick from this agent-as-a-judge, "
                f"{left['unusable']} with a pick that is not a step of the run.")
        if left["not_in_export"]:
            n = left["not_in_export"]
            say(f"  Left out: {n} pick is for a run that is not in {name}." if n == 1
                else f"  Left out: {n} picks are for runs that are not in {name}.")
        if then is not None and then["marks_hash"] == people["marks_hash"]:
            for line in _since_lines(entry, then, marks):
                say(line)
        marks_changed |= then is not None and then["marks_hash"] != people["marks_hash"]
    if marks_changed:
        say(MARKS_CHANGED.format(what="Your marks" if marks else "The labels"))
    say("")
    say(f"Saved in {shown_steps(out)}/{RESULT_FILE}.")
    say("")
    fix = _fix_picks(reviewers, reviewer, command)
    if marks:
        more = _more(reviewers, stats, command, runs_name, reviewer)
    else:  # an export: label the runs left first, then fix the picks
        more = NEXT_MORE.format(command=command) if (
            stats["labelled"] < stats["tasks"] or fix is None) else fix
    if not any(has_number(r) for r in reviewers):
        say("Next: " + more)
        return EXIT_NEEDS_YOU
    if any(r["run_level"]["too_few"] or r["step_level"]["too_few"] for r in reviewers):
        say("Next: " + more)
    else:  # every number given: picks left out are fixed in the picks, before a change
        say("Next: " + (fix or NEXT_AGAIN.format(command=_command(shown, None, *again))))
    return EXIT_OK


def _given(file: Path, reviewer: str | None) -> dict:
    return {"export": file.name, "reviewer_file": Path(reviewer).name if reviewer else None}


def _fix_picks(reviewers: list, reviewer: str | None, command: str) -> str | None:
    """The Next line (after "Next: ") that fixes the picks left out (none for a run, or one
    that is not a step of it): in the picks file, or the export's predictions; None when none
    was left out."""
    if not any(r["left_out"]["no_guess"] or r["left_out"]["unusable"] for r in reviewers):
        return None
    if reviewer is not None:
        return NEXT_FIX_PICKS.format(picks=path_word(reviewer), command=command)
    return NEXT_FIX_PREDICTIONS.format(command=command)


def _more(reviewers: list, stats: dict, command: str, runs_name: str,
          reviewer: str | None) -> str:
    """The Next line (after "Next: ") when a number is still too few for the page's marks:
    mark more runs; once every run is marked, fix the picks when some were left out, else add
    runs of the kinds that are short (how many: the same rule as "15 are needed")."""
    if stats["labelled"] < stats["tasks"]:
        return NEXT_MARK_MORE.format(command=command)
    if reviewer is not None and (fix := _fix_picks(reviewers, reviewer, command)):
        return fix
    need = targets.ROUGH
    wrong = max(max(need - r["run_level"]["n_wrong"], need - r["step_level"]["n"])
                for r in reviewers)
    fine = max(need - r["run_level"]["n_fine"] for r in reviewers)
    kinds = [f"{wrong} more that went wrong"] if wrong > 0 else []
    kinds += [f"{fine} more that were fine"] if fine > 0 else []
    return NEXT_ADD_RUNS.format(runs=runs_name, kinds=" and ".join(kinds), need=need,
                                command=command)


# What changed since the last check ----------------------------------------------------------

def labels_hash(tasks: list[Task], marks: bool) -> str:
    """The hash of the marks (or a Label Studio export's labels) the numbers are worked out
    on: each labelled run's id and first wrong step, and where they came from."""
    labels = sorted([t.id, t.label] for t in tasks if t.state == "label")
    text = json.dumps({"from": "page" if marks else "label-studio", "labels": labels},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_result(folder: Path) -> dict | None:
    """The result.json saved before in `folder`; None when there is none or it can't be read."""
    try:
        data = textio.loads((folder / RESULT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) and data.get("kind") == "agent-steps" else None


NAME_SHA = "name_sha256"  # result.json: a hidden name's salted hash (_hidden_sha)
NAME_SALT = "name-salt"  # in the steps folder: the salt of those hashes, made once, never said


def _salt(folder: Path) -> bytes:
    """The project's salt for hidden names (NAME_SALT), made the first time one is needed:
    a short secret used as a name can't be found from its hash without it."""
    path = folder / NAME_SALT
    try:
        salt = bytes.fromhex(path.read_text(encoding="utf-8").strip())
        if len(salt) >= 16:
            return salt
    except (OSError, ValueError):
        pass
    salt = secrets.token_bytes(32)
    write_replacing(path, salt.hex() + "\n")  # in the steps folder, its owner's only
    return salt


def _hidden_sha(name, folder: Path) -> str | None:
    """The first 16 hex digits of the HMAC-SHA256, with the project's salt (_salt), of a name
    result.json hides (a key pasted as an agent-as-a-judge's name shows as [REDACTED]): how
    its earlier numbers stay its own, never another's hidden the same way. None for a name
    kept as it is."""
    if not isinstance(name, str) or scrub(name) == name:
        return None
    return hmac.new(_salt(folder), name.encode("utf-8", "surrogatepass"),
                    hashlib.sha256).hexdigest()[:16]


def _whose(entry: dict):
    """Whose numbers an entry holds: its hidden name's hash, else its name."""
    sha = entry.get(NAME_SHA)
    return sha if isinstance(sha, str) and sha else entry.get("name")


def _kept_numbers(reviewers: list) -> list[dict]:
    """The numbers `before` keeps of each agent-as-a-judge, as result.json holds them."""
    kept = [{"name": r.get("name"), **({NAME_SHA: r[NAME_SHA]} if isinstance(
                 r.get(NAME_SHA), str) else {}), "model": r.get("model"),
             "runs_compared": r.get("runs_compared"), "run_level": r.get("run_level"),
             "step_level": r.get("step_level")} for r in reviewers if isinstance(r, dict)]
    return json.loads(json.dumps(scrub_value(kept), ensure_ascii=False))


def _valid_before(before) -> dict | None:
    ok = (isinstance(before, dict) and isinstance(before.get("marks_hash"), str)
          and isinstance(before.get("reviewers"), list)
          and all(isinstance(r, dict) and isinstance(r.get("run_level"), dict)
                  and isinstance(r.get("step_level"), dict) for r in before["reviewers"]))
    return before if ok else None


def _entries(before: dict | None) -> dict:
    """Name -> the earlier numbers `before` keeps of that agent-as-a-judge, each with the
    marks_hash and made_at of its check (an entry without them has the before's)."""
    if _valid_before(before) is None:
        return {}
    out = {}
    for r in before["reviewers"]:
        entry = {**r, "marks_hash": r.get("marks_hash", before["marks_hash"]),
                 "made_at": r.get("made_at", before.get("made_at"))}
        if isinstance(entry["marks_hash"], str):
            out[_whose(entry)] = entry
    return out


def _before(old: dict | None, marks_hash: str, reviewers: list) -> dict | None:
    """result.json's `before`: each agent-as-a-judge's numbers from the last check that had
    it, with that check's marks_hash and made_at. The last check's numbers go in, by name,
    over the ones kept, unless the check is looked at again (the same names, each with the
    same numbers on the same marks, as the result page does on every view): then the ones
    that name had stay. A name left out of a check (another --model) keeps its numbers."""
    if old is None:
        return None
    kept = _valid_before(old.get("before"))
    people = old.get("people") if isinstance(old.get("people"), dict) else {}
    last_hash = people.get("marks_hash")
    last = _kept_numbers(old["reviewers"]) if isinstance(old.get("reviewers"), list) else []
    if not isinstance(last_hash, str) or not last:
        return kept
    now = dict(zip((_whose(r) for r in reviewers), _kept_numbers(reviewers), strict=True))
    again = last_hash == marks_hash and {_whose(e) for e in last} <= set(now)
    merged, took = _entries(kept), False
    for entry in last:
        if again and now.get(_whose(entry)) == entry:
            continue
        merged[_whose(entry)] = {**entry, "marks_hash": last_hash, "made_at": old.get("made_at")}
        took = True
    if not took:
        return kept
    return {"made_at": old.get("made_at"), "marks_hash": last_hash,
            "reviewers": list(merged.values())}


def _last_check(old: dict | None, reviewer: str | None) -> frozenset:
    """Who the last check had numbers for (_whose), the names a rename can come from; none
    when its picks came from elsewhere (a Label Studio export's own, then a picks file, or
    the other way round): another source is no rename."""
    if old is None or not isinstance(old.get("reviewers"), list):
        return frozenset()
    source = old.get("source") if isinstance(old.get("source"), dict) else {}
    if (source.get("reviewer_file") is None) != (reviewer is None):
        return frozenset()
    return frozenset(_whose(r) for r in old["reviewers"] if isinstance(r, dict))


def _renamed(old: dict | None) -> dict:
    """Whose numbers each agent-as-a-judge of the last check was compared with as a rename
    (COMPARED_WITH), by _whose."""
    reviewers = old.get("reviewers") if isinstance(old, dict) else None
    return {_whose(r): r[COMPARED_WITH] for r in reviewers or []
            if isinstance(r, dict) and isinstance(r.get(COMPARED_WITH), str)}


def _then(entry: dict, before: dict | None, names: frozenset, reviewers: list,
          folder: Path, last: frozenset = frozenset(), renamed: dict | None = None) -> dict | None:
    """The earlier numbers `entry` is compared with: its own name's (_whose: a hidden name by
    its hash). Else, for a name the last check had, the ones it was compared with there as a
    rename (`renamed`, _renamed: the check looked at again says the same). Else, for a name
    the last check did not have (`last`, _last_check), when one name it had is in the picks
    no more (a rename), that one's, as long as one agent-as-a-judge now has no numbers of its
    own; else none."""
    entries = _entries(before)
    if _whose(entry) in entries:
        return entries[_whose(entry)]
    if _whose(entry) in last:  # not a new name: never another's numbers but its rename's
        return entries.get((renamed or {}).get(_whose(entry)))
    named = {_hidden_sha(name, folder) or name for name in names}
    gone = [e for who, e in entries.items() if who not in named and who in last]
    if len(gone) != 1 or sum(_whose(r) not in entries for r in reviewers) != 1:
        return None
    return gone[0]


def _rate(w) -> str | None:
    if not (isinstance(w, dict) and all(isinstance(w.get(k), (int, float)) for k in "pkn")):
        return None
    return f"{textio.percent(w['p'])} ({w['k']} of {w['n']})"


def _kappa(run: dict) -> str | None:
    kappa = run.get("kappa")
    return _num(kappa) if isinstance(kappa, (int, float)) and not isinstance(kappa, bool) \
        else None


def _since_lines(entry: dict, then: dict, marks: bool) -> list[str]:
    """What changed since the last check for one agent-as-a-judge, on the same marks: its
    numbers `then` (_then) and now, each `old -> new`. A number too few both times is left
    out; none left: no lines."""
    people = "you say" if marks else "the people marking say"
    rows = [(f"Runs {people} went wrong, caught", _rate(then["run_level"].get("tpr")),
             _rate(entry["run_level"]["tpr"])),
            (f"Runs {people} were fine, left alone", _rate(then["run_level"].get("tnr")),
             _rate(entry["run_level"]["tnr"])),
            ("Kappa", _kappa(then["run_level"]), _kappa(entry["run_level"])),
            ("The same first wrong step", _rate(then["step_level"].get("same")),
             _rate(entry["step_level"]["same"]))]
    moved = any(old is not None and new is not None and old != new for _, old, new in rows)
    rows = [(what, old or "too few", new or "too few") for what, old, new in rows
            if old is not None or new is not None]
    if not rows:
        return []
    was, now = then.get("runs_compared"), entry.get("runs_compared")
    if isinstance(was, int) and isinstance(now, int) and was != now:  # other runs, same marks
        rows.insert(0, ("Runs compared", str(was), str(now)))
    name = then.get("name")
    named = "" if _whose(then) == _whose(entry) else (
        " (then with no model name)" if name == DEFAULT_REVIEWER or not isinstance(name, str)
        else f' (then "{scrub(name)}")')  # as kept in result.json; a key hidden either way
    what = {"then": named, "marks": "marks" if marks else "labels"}
    if all(old == new for _, old, new in rows):
        return [SINCE_SAME.format(**what)]
    lines = [SINCE.format(**what)]
    lines += [f"  {what}: {old} -> {new}." for what, old, new in rows]
    if moved:  # a number both times, and another: "too few" on a side is no range
        lines.append(SINCE_CHANCE)
    return lines


def _write_result(folder: Path, people: dict, reviewers: list, source: dict,
                  before: dict | None = None) -> None:
    data = {"kind": "agent-steps", "judgekeeper": __version__, "made_at": utc_now(),
            "source": source, "people": people, "reviewers": reviewers,
            **({"before": before} if before is not None else {})}
    write_replacing(folder / RESULT_FILE,
                    json.dumps(scrub_value(data), indent=2, ensure_ascii=False) + "\n")

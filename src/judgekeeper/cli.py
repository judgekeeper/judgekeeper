"""Command-line entry point.

`judgekeeper` with no command (front.py) does the next step: finds the LLM-as-a-judge, checks
it, opens the marking page, and prints the result once there are enough marks. On results
with grades it also compares them with the last ones read (or `--before FILE`), question by
question (before_after.py): exit 1 when the change made it worse, 3 when nothing could be
compared. `mark`
(mark.py) opens the page to mark more; `check` (check.py) re-tests a changed judge on the marks
from its new results (exit 1 only when the drop's middle estimate is over 20 points, whichever
word it says); `fix` (fix.py) tests a new rule on marks it keeps hidden, from the results of
grading them again. judgekeeper only reads files: it never runs an eval tool or calls an AI.
Exit codes: 0 success, 1 made it worse (the plain run) or a drop (`check`), 2 usage error, 3
the person is needed (a link where judgekeeper writes, too, or nothing to compare), 130 Ctrl-C.

Every error is scrubbed (redact.scrub) and ends with one `Next:` line, printed here. A failure
with no better message never prints its own text, which can hold an answer's text: one line
says where to report it, and --debug adds each frame's file, line and function, never the
error's text. Removed commands (`REMOVED`) print one line that says so and exit 2; they are
not in the help.
"""

from __future__ import annotations

import argparse
import shutil
import signal
import sys
import textwrap
import threading
import traceback
from pathlib import Path

from judgekeeper import __version__, grader_words, project, textio
from judgekeeper.anchors import AnchorError
from judgekeeper.find import TOOLS
from judgekeeper.judgments import JudgmentsError
from judgekeeper.label import LabelError, PageBusy
from judgekeeper.mapper import MapError
from judgekeeper.marks import MarksError
from judgekeeper.normalise import NormaliseError
from judgekeeper.redact import one_line, printable, scrub
from judgekeeper.settings import SettingsError
from judgekeeper.start import StartError, trash_removed_at_end
from judgekeeper.table import TableError
from judgekeeper.textio import (
    describe_os_error,
    flush_stdout,
    held_lines,
    lenient_streams,
    program,
    quote_arg,
    started_by_uvx,
    tick,
)

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_NEEDS_YOU = 3
EXIT_STOPPED = 130  # Ctrl-C, as shells report it
ISSUES = "https://github.com/judgekeeper/judgekeeper/issues"
UNEXPECTED = ("judgekeeper hit a problem it didn't expect reading {what}. Please report it: "
              f"{ISSUES} (remove any answer text first).")
# The Next: line of an error; {command} is the command as it was run
NEXT_FIX = "fix what the line above says, then run `{command}`."
NEXT_REPORT = f"report it at {ISSUES.removeprefix('https://')} with the lines above."
NEXT_UNEXPECTED = NEXT_REPORT + " `--debug` shows where it went wrong, without your answers."
NEXT_WRITE = ("make this folder writable (judgekeeper keeps its files in .judgekeeper/ here), "
              "then run `{command}`.")
NEXT_PATH = "check the path, then run `{command}`."
NEXT_LINK = "remove that link, then run `{command}`."
NEXT_HELP = "run `{command}` to see the options."
NEXT_REMOVED = "run `{command}` in your project."
NEXT_STOPPED = "run `{command}` when you want to continue."  # as the --stop lines
NEXT_BUSY = "run `{command}` again."
NO_PAGE = "`{command}` opens no page, so it takes no --port or --no-browser."
PAGE_FLAGS = ("--port", "--no-browser")

MESSAGE = "Check agents and chatbots with human judgment."
STEPS = """\
Read. Measure. Fix. Re-check.

  1. Read      judgekeeper          reads your eval results; you mark answers
                                    Pass or Fail in your browser, or bring the
                                    labels you already have
  2. Measure   judgekeeper          shows how often your check agrees with you,
                                    and where it goes wrong
  3. Fix       judgekeeper fix      if your check needs work, change its rule,
                                    grade your marked answers again, and test
                                    the new rule on the marks kept aside
  4. Re-check  judgekeeper check    after you change your check, grade your
                                    marked answers again
                                    (.judgekeeper/fix/marked-answers.csv) and
                                    see if it still agrees with you"""
READS = """\
judgekeeper can read results from promptfoo, DeepEval, Inspect AI,
MLflow, or a CSV, TSV or JSONL file with these columns:
  input, output, and verdict if an LLM-as-a-judge graded them
  (input and output alone work too: you mark each answer Pass or Fail)"""
FIX_HELP = ("show where your LLM-as-a-judge goes wrong, help you write a better rule and test "
            "it on marks kept aside")
STEPS_HELP = ("for agents: mark the first wrong step of each run in your browser, then see "
              "how often your agent-as-a-judge picks the same one")
COMMANDS_HELP = (
    ("mark", "mark more answers"),
    ("fix", FIX_HELP),
    ("check", "see if your check still agrees with your marks after a change"),
    ("steps", STEPS_HELP),
)
HELP_WIDTH = 80
# Commands that no longer exist (the CI gate, setup, start and the rest): each prints one line
# and exits 2.
REMOVED = ("init", "judge", "validate", "baseline", "gate", "migrate", "import", "setup",
           "start")


class _Help(argparse.HelpFormatter):
    """argparse's help, with no line break inside a word with hyphens ("LLM-as-a-judge")."""

    def _split_lines(self, text, width):
        return textwrap.wrap(" ".join(text.split()), width, break_on_hyphens=False)

    def _fill_text(self, text, width, indent):
        return textwrap.fill(" ".join(text.split()), width, initial_indent=indent,
                             subsequent_indent=indent, break_on_hyphens=False)


class _Parser(argparse.ArgumentParser):
    """argparse echoes bad argument values in its errors; scrub them too. The Next: line that
    follows is said by `_main`."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("formatter_class", _Help)
        super().__init__(*args, **kwargs)

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {printable(scrub(message))}\n")


class _TopParser(_Parser):
    """The top-level help: the steps, what judgekeeper reads, the usage, the commands, then
    the options of `judgekeeper` itself."""

    def format_help(self) -> str:
        width = max(len(name) for name, _ in COMMANDS_HELP) + 3
        commands = [line for name, text in COMMANDS_HELP for line in textwrap.wrap(
            text, HELP_WIDTH, initial_indent=f"  {name:<{width}}",
            subsequent_indent=" " * (2 + width), break_on_hyphens=False)]
        usage, _, options = super().format_help().partition("\n\n")
        message = [textwrap.fill(line, HELP_WIDTH, break_on_hyphens=False)
                   for line in MESSAGE.splitlines()]
        lines = [*message, "", STEPS, "", READS, "", usage.strip(), "", "Commands:", *commands,
                 "", options.rstrip()]
        return "\n".join(lines) + "\n"


def version_lines(stream=None) -> list[str]:
    """What `--version` prints. In a terminal it is the install check: the install is ready,
    and what to run next. Piped (a script, CI), exactly `judgekeeper <version>`.

    When the `judgekeeper` command is not on the PATH, the next step names the form that runs
    (textio.off_path).
    """
    stream = sys.stdout if stream is None else stream
    try:
        terminal = stream.isatty()
    except (AttributeError, ValueError):  # no isatty, or a closed stream
        terminal = False
    if not terminal:
        return [f"judgekeeper {__version__}"]
    if started_by_uvx() or shutil.which("judgekeeper"):
        command = program()
    else:
        command = textio.off_path(any_start=True)
    return [f"{tick(stream)} judgekeeper {__version__} is ready", f"Next: run `{command}`."]


class _Version(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        for line in version_lines():  # a full disk: no traceback, as every line said
            _say(line)
        parser.exit()


def _say(text: str, file=None, end: str = "\n") -> None:
    """Print text that may quote an input file as one line: control characters are dropped,
    line breaks become spaces. A stream that can't take it (stderr closed by the program
    reading it) goes to the null device: the exit code stays the command's."""
    textio.said_next(text)
    text = grader_words.swap(text)
    if file is sys.stderr:
        flush_stdout()  # what stdout holds comes first where both streams are read as one
    try:
        print(one_line(text), file=file, end=end)
        for line in held_lines(text):  # a name left out of the command above, as data
            print(one_line(line), file=file)
    except OSError:
        flush_stdout(err=file is sys.stderr)


def _error(message: str) -> None:
    _say(f"error: {one_line(scrub(message))}", file=sys.stderr)


def _next(step: str, file=None) -> None:
    """The one Next: line an error ends with."""
    _say(f"Next: {one_line(scrub(step))}", file=sys.stderr if file is None else file)


def again(args_list: list[str], drop: str | None = None) -> str:
    """The command as it was run (without --debug, and without the flag `drop` and its
    value), to repeat in a Next: line; --port and --no-browser in the one order every other
    line says them (start.page_flags), where the first of them was typed."""
    words, skip = [], False
    for arg in _page_flags_in_order(args_list):
        if skip or arg == "--debug":
            skip = False
            continue
        if drop is not None and arg == drop:
            skip = True
            continue
        if drop is not None and arg.startswith(f"{drop}="):
            continue
        flag, eq, value = (arg.partition("=") if arg.startswith("--") and "=" in arg
                           else ("", "", arg))
        before = words[-1] if words else ""
        labels = "--labels" in (flag, before)
        path = labels or not (flag or arg.startswith("-") or _takes_value(before))
        # a path as it runs from here: `~/` outside the quotes, so the shell reads it
        words.append(flag + eq + (textio.runnable(value, labels) if path else quote_arg(value)))
    return " ".join((program(), *words))


def _page_flags_in_order(args: list[str]) -> list[str]:
    """`args` with --port (and its value) before --no-browser, both where the first was."""
    port, rest, at, k = [], [], None, 0
    while k < len(args):
        arg = args[k]
        if arg == "--port" and k + 1 < len(args) or arg.startswith("--port="):
            port = args[k:k + (1 if "=" in arg else 2)]
        elif arg != "--no-browser":
            rest.append(arg)
            k += 1
            continue
        at = len(rest) if at is None else at
        k += len(port) if arg.startswith("--port") else 1
    if at is None:
        return list(args)
    shown = [*port, *(["--no-browser"] if "--no-browser" in args else [])]
    return [*rest[:at], *shown, *rest[at:]]


ANOTHER_DRIVE = textio.ANOTHER_DRIVE
_ON_OFF: set[str] = set()


def _takes_value(word: str) -> bool:
    """Whether `word` is a flag the next word is the value of (an MLflow experiment named
    /Shared/..., say, is no path)."""
    if not _ON_OFF:
        parsers = [_front_parser(), *_parser().commands.values()]
        _ON_OFF.update(o for p in parsers for a in p._actions if a.nargs == 0
                       for o in a.option_strings)
    return word.startswith("-") and "=" not in word and word not in _ON_OFF


def _step(step: str, args_list: list[str], drop: str | None = None) -> str:
    return step.replace("{command}", again(args_list, drop))


def _port(value: str) -> int:
    """--port: a port number from 1 to 65535, or 0 for any free one (the link says which),
    checked before anything is read or written."""
    try:
        port = int(value)
    except ValueError:
        port = -1
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"{value!r} is not a port: give a number from 1 to "
                                         "65535 (or 0 for any free port)")
    return port


def _front_parser() -> argparse.ArgumentParser:
    """`judgekeeper` with no command. Each option answers a question its Next: line asks."""
    p = _TopParser(prog="judgekeeper", usage="judgekeeper [PATH] [options]",
                   formatter_class=lambda prog: _Help(prog, width=HELP_WIDTH))
    p._positionals.title, p._optionals.title = "Arguments", "Options"
    p.add_argument("path", nargs="?", default=None, metavar="PATH",  # None: not given
                   help="your project folder (default: this folder), one results file, or an "
                        "MLflow store (mlflow.db or an mlruns/ folder)")
    p.add_argument("--tool", choices=TOOLS,
                   help="which eval tool's results to read when several are found")
    p.add_argument("--metric", metavar="NAME",
                   help="the LLM-as-a-judge to look at when the results hold several")
    p.add_argument("--experiment", metavar="NAME_OR_ID",
                   help="MLflow: the experiment to read, when several have LLM-as-a-judge results")
    p.add_argument("--tracking-uri", metavar="URI",
                   help="MLflow: the local store to read (mlflow.db, sqlite:///..., an mlruns/ "
                        "folder or file:...)")
    _normaliser_args(p)
    _labels_arg(p)
    p.add_argument("--judge-model", metavar="NAME",
                   help="the LLM-as-a-judge's model, when the results do not record it")
    p.add_argument("--before", metavar="FILE",
                   help="results with grades to compare these with, question by question, "
                        "in place of the last results read here: exit 1 when the change "
                        "made it worse, 3 when nothing could be compared")
    p.add_argument("--yes", action="store_true",
                   help="without a terminal: yes to the questions judgekeeper printed")
    _page_args(p)
    p.add_argument("--version", action=_Version, nargs=0, help="show the version and exit")
    p.add_argument("--debug", action="store_true",
                   help="on an unexpected error, also print where it went wrong (files, lines "
                        "and the error's type, never its text)")
    return p


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="judgekeeper", description=MESSAGE)
    p.add_argument("--debug", action="store_true")
    # Also accepted after the command name; SUPPRESS keeps it from resetting the flag above.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--debug", action="store_true", default=argparse.SUPPRESS,
                        help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="command", metavar="command", parser_class=_Parser)

    mk = sub.add_parser("mark", parents=[common], description=COMMANDS_HELP[0][1],
                        help="open a page to mark answers Pass or Fail; with enough marks, "
                             "the result")
    mk._positionals.title, mk._optionals.title = "Arguments", "Options"
    mk.add_argument("path", nargs="?", default=None, metavar="PATH",  # None: not given
                    help="your project folder (default: this folder), one results file, or "
                         "an MLflow store (mlflow.db or an mlruns/ folder)")
    mk.add_argument("--tool", choices=TOOLS,
                    help="which eval tool's results to read when several are found")
    mk.add_argument("--metric", metavar="NAME",
                    help="the LLM-as-a-judge to look at when the results hold several")
    mk.add_argument("--experiment", metavar="NAME_OR_ID",
                    help="MLflow: the experiment to read, when several have LLM-as-a-judge results")
    mk.add_argument("--tracking-uri", metavar="URI",
                    help="MLflow: the local store to read (mlflow.db, sqlite:///..., an "
                         "mlruns/ folder or file:...)")
    _normaliser_args(mk)
    _labels_arg(mk)
    mk.add_argument("--judge-model", metavar="NAME",
                    help="the LLM-as-a-judge's model, when the results do not record it")
    mk.add_argument("--yes", action="store_true",
                    help="without a terminal: yes to the questions judgekeeper printed")
    _page_args(mk)

    p.commands = {"mark": mk}  # each command's parser: an unknown flag shows its own usage
    ck = sub.add_parser("check", parents=[common], description=COMMANDS_HELP[2][1],
                        help="when your LLM-as-a-judge changed, re-check it on your marks")
    ck._positionals.title, ck._optionals.title = "Arguments", "Options"
    ck.add_argument("path", nargs="?", default=".", metavar="PATH",
                    help="a new results file or MLflow store (mlflow.db or an mlruns/ "
                         "folder), or your project folder (default: this folder, with its "
                         "newest results)")
    ck.add_argument("--pass-if", metavar="RULE",
                    help="re-check with this pass mark for your LLM-as-a-judge's scores (the "
                         "one fix suggests), e.g. 'score>=0.7', instead of the one in use")
    p.commands["check"] = ck

    fx = sub.add_parser("fix", parents=[common], description=FIX_HELP, help=FIX_HELP)
    fx._positionals.title, fx._optionals.title = "Arguments", "Options"
    fx.add_argument("path", nargs="?", default=".", metavar="PATH",
                    help="the results of grading your marked answers again with a new rule "
                         "(for MLflow, the store: mlflow.db or an mlruns/ folder, read at its "
                         "newest run), or your project folder (default: this folder)")
    fx.add_argument("--new", action="store_true",
                    help="start a new set of marks kept aside, made of the next marks you make")
    p.commands["fix"] = fx

    st = sub.add_parser("steps", parents=[common], description=STEPS_HELP, help=STEPS_HELP)
    st._positionals.title, st._optionals.title = "Arguments", "Options"
    st.add_argument("path", nargs="?", default=".", metavar="PATH",
                    help="your agent runs (a JSONL file, one run per line with an id and its "
                         "steps) to mark on a page in your browser, or a Label Studio export "
                         "(JSON) of those runs to see the numbers")
    st.add_argument("--reviewer", metavar="FILE",
                    help="your agent-as-a-judge's picks as a JSONL file, one line per run: "
                         '{"id": ..., "first_wrong_step": ..., "model": ...}; else the '
                         "predictions in the export")
    st.add_argument("--model", metavar="NAME",
                    help="the agent-as-a-judge to look at, when the picks hold several")
    _page_args(st, new=False)  # a runs file opens the steps marking page
    p.commands["steps"] = st
    return p


def _page_args(p: argparse.ArgumentParser, new: bool = True) -> None:
    """The marking page's options, the same for `judgekeeper` and `mark`; `steps` takes them
    too, with --new left out of its help (`new` False: it is refused there)."""
    p.add_argument("--port", type=_port, default=8765,
                   help="port on 127.0.0.1 for the page (default 8765, or 0 for any free port)")
    p.add_argument("--no-browser", action="store_true",
                   help="print the page's link without opening a browser")
    what = p.add_mutually_exclusive_group()
    what.add_argument("--new", action="store_true",
                      help="start over: your marks move to .judgekeeper/previous-<date>/ "
                           "(asked first when you have marks; nothing is deleted)"
                      if new else argparse.SUPPRESS)
    what.add_argument("--wait", action="store_true",
                      help="serve the page in this terminal until Ctrl-C, instead of in the "
                           "background")
    what.add_argument("--stop", action="store_true", help="close the open page")


def _labels_arg(p: argparse.ArgumentParser) -> None:
    """--labels [FILE], on `judgekeeper` and `mark` only."""
    from judgekeeper.labels import IN_RESULTS

    p.add_argument("--labels", nargs="?", const=IN_RESULTS, metavar="FILE",
                   help="use Pass/Fail labels you already have as your marks: from FILE (CSV, "
                        "TSV or JSONL with an answer and a label column), or with no FILE the "
                        "human labels already in your results")


def _normaliser_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--pass-if", metavar="RULE",
                   help="when your LLM-as-a-judge gives scores: which scores pass, e.g. "
                        "'score>=0.5'")
    p.add_argument("--label-map", metavar="MAP",
                   help="more spellings of your LLM-as-a-judge's grades, e.g. 'good=pass,bad=fail' "
                        "(added to pass/fail, true/false, yes/no, correct/incorrect, right/wrong, "
                        "1/0); =error for a value that is no decision")


def cmd_mark(args) -> int:
    from judgekeeper import mark

    return mark.run(args.path or ".", tool=args.tool, metric=args.metric, experiment=args.experiment,
                    tracking_uri=args.tracking_uri, pass_if=args.pass_if,
                    label_map=args.label_map, judge_model=args.judge_model,
                    yes=args.yes, port=args.port,
                    no_browser=args.no_browser, new=args.new, wait=args.wait, stop=args.stop,
                    labels=args.labels, given=args.path is not None)


def cmd_check(args) -> int:
    from judgekeeper import check

    return check.run(args.path, pass_if=args.pass_if)


def cmd_fix(args) -> int:
    from judgekeeper import fix

    return fix.run(args.path, new=args.new)


def cmd_front(args) -> int:
    from judgekeeper import front

    return front.run(args.path or ".", tool=args.tool, metric=args.metric,
                     experiment=args.experiment,
                     tracking_uri=args.tracking_uri, pass_if=args.pass_if,
                     label_map=args.label_map, judge_model=args.judge_model,
                     yes=args.yes, port=args.port,
                     no_browser=args.no_browser, new=args.new, wait=args.wait, stop=args.stop,
                     labels=args.labels, given=args.path is not None, before=args.before)


def cmd_steps(args) -> int:
    from judgekeeper import steps

    page = {"port": args.port, "no_browser": args.no_browser, "new": args.new,
            "wait": args.wait, "stop": args.stop, "given": getattr(args, "page_given", False)}
    return steps.run(args.path, reviewer=args.reviewer, model=args.model, page=page)


COMMANDS = {"mark": cmd_mark, "check": cmd_check, "fix": cmd_fix, "steps": cmd_steps,
            None: cmd_front}


def keep_programs_out_of_project(path: str) -> None:
    """Never start a program that sits in the project (or the folder given) to name a command:
    the `python3` that might import judgekeeper is looked up on the PATH (textio)."""
    given = Path(path)
    textio._work.clear()  # the folders an earlier command in this process named
    try:
        textio.keep_programs_out_of(given if given.is_dir() else given.parent,
                                    project.project_of(given))
    except (OSError, ValueError, RuntimeError):
        pass


def refuse_linked_folder(path: str, command: str | None = None) -> None:
    """Stop (StartError) when the project's .judgekeeper/, or anything in it, is a link: once,
    before any command does its work, so none writes through it (`fix` writes in fix/).
    `command`: the program to run again, when not program() (`judgekeeper steps`)."""
    from judgekeeper import project, start_label

    given = Path(path)
    if given.exists():
        start_label.refuse_links(start_label.Workspace(project.project_of(given)), command)


def hide_project_keys(path: str) -> None:
    """The keys in the project's .env files and promptfoo configs hidden before any command
    reads an answer: an answer's id is made from its text as shown, so a key must be hidden
    from the first read on, not only once the results are chosen."""
    from judgekeeper import start

    given = Path(path)
    if given.is_file() or given.is_dir():  # never a device or a pipe: the command refuses those
        start._hide_keys(given)


# The options that take a value: the word after one is never the command
VALUED = ("--tool", "--metric", "--experiment", "--tracking-uri", "--pass-if", "--label-map",
          "--judge-model", "--port", "--reviewer", "--model")


def command_first(args_list: list[str]) -> list[str]:
    """The arguments with the command first, so options may come before it:
    `judgekeeper --no-browser mark` is `judgekeeper mark --no-browser`. The command is the
    first word that is no option and no option's value."""
    after_option = False
    for i, arg in enumerate(args_list):
        if after_option:
            after_option = False
        elif arg == "--":
            break
        elif arg.startswith("-"):
            after_option = arg in VALUED
        elif arg in (*COMMANDS, *REMOVED):
            return [arg, *args_list[:i], *args_list[i + 1:]]
        else:
            break
    return list(args_list)


def _command(args_list: list[str]) -> str | None:
    """The command named on the command line (command_first), when it is a command or a
    removed one."""
    name = next(iter(command_first(args_list)), None)
    return name if name in (*COMMANDS, *REMOVED) else None


def _without_page_flags(args_list: list[str]) -> list[str]:
    """The arguments with --port (and its value) and --no-browser left out."""
    out, skip = [], False
    for i, arg in enumerate(args_list):
        if skip:
            skip = False
        elif arg == "--":  # what follows is a path, never a flag
            return out + args_list[i:]
        elif arg == "--port":
            skip = True
        elif arg == "--no-browser" or arg.startswith("--port="):
            continue
        else:
            out.append(arg)
    return out


def parse_args(args_list: list[str]) -> argparse.Namespace:
    """The arguments as `main` reads them: a command's own, or those of `judgekeeper` with no
    command (`command` None). A removed command, or arguments that do not parse, raise
    SystemExit with argparse's code (0 after --help or --version)."""
    args_list = command_first(args_list)
    command = _command(args_list)
    if command in REMOVED:
        textio.to_stderr(f"judgekeeper {command} was removed. Run {program()} in your project.")
        _next(NEXT_REMOVED.replace("{command}", program()))
        raise SystemExit(EXIT_USAGE)
    if command in ("fix", "check") and (kept := _without_page_flags(args_list)) != args_list:
        _say(f"judgekeeper {__version__}")  # the first line, as every run of `check` says it
        _say("")
        textio.to_stderr(NO_PAGE.format(command=command))
        _next(f"run `{program(' '.join(textio.quote_arg(a) for a in kept))}`.")
        raise SystemExit(EXIT_USAGE)
    parser = _parser() if command else _front_parser()
    if command:  # an unknown flag is said by the command itself, with its own usage
        args, extra = parser.parse_known_args(args_list)
        if extra:
            parser.commands[command].error(f"unrecognized arguments: {' '.join(extra)}")
    else:
        args = parser.parse_args(args_list)
    if not command:
        args.command = None
    if command == "steps":  # an export opens no page: the page flags are refused there
        args.page_given = _without_page_flags(args_list) != args_list
    return args


def _forget_ctrl_c() -> None:
    """No Ctrl-C noted by an earlier run in this process reaches this one, or the next."""
    textio.ctrl_c.clear()
    reader = sys.modules.get("judgekeeper.readers.inspect_logs")
    if reader is not None:
        reader._stopping.clear()


def _ours(handler) -> bool:
    """A Ctrl-C handler judgekeeper puts in (textio.note_ctrl_c, the Inspect AI reader's)."""
    return handler is textio.note_ctrl_c or \
        getattr(handler, "__module__", None) == "judgekeeper.readers.inspect_logs"


def _note_ctrl_c():
    """Put textio.note_ctrl_c in for the run in place of Python's own Ctrl-C handler; the
    handler to put back afterwards, or None (not the main thread, or a handler of someone
    else's). One of judgekeeper's own left from before (a reader closed late) is Python's
    own again afterwards."""
    _forget_ctrl_c()
    if threading.current_thread() is not threading.main_thread():
        return None
    found = signal.getsignal(signal.SIGINT)
    if found is not signal.default_int_handler and not _ours(found):
        return None
    signal.signal(signal.SIGINT, textio.note_ctrl_c)
    return signal.default_int_handler


def _late(signum, frame) -> None:
    """A Ctrl-C once the command is done (its result being said and flushed, the entry
    point's last lines): only noted, so the result is printed whole and no traceback."""


def _late_in(held) -> None:
    """_late in place of judgekeeper's Ctrl-C handler, when main put one in (`held`)."""
    if held is not None:
        signal.signal(signal.SIGINT, _late)


def put_back() -> None:
    """Python's own Ctrl-C handler back in place of _late (the one _note_ctrl_c replaced):
    the very last step."""
    if signal.getsignal(signal.SIGINT) is _late:
        signal.signal(signal.SIGINT, signal.default_int_handler)


def main(argv: list[str] | None = None, last: bool = True) -> int:
    """The commands. `last`: put Python's Ctrl-C handler back before returning; else the
    caller (the entry point) does, as its very last step (put_back)."""
    project.forget()  # a test or a long session may run many commands in one process
    grader_words.use(grader_words.LLM)  # until the results say the check is something else
    held = _note_ctrl_c()
    try:
        try:
            try:
                code = _main(argv)
            finally:
                _late_in(held)  # done: a Ctrl-C from here is only noted
            if textio.ctrl_c and code != EXIT_STOPPED:  # swallowed after the last Next: line
                raise KeyboardInterrupt
        except BrokenPipeError:  # piped into a program that stopped reading (`| head`)
            code = EXIT_OK
        except KeyboardInterrupt:  # before a command started (the flags): as _main says it
            _late_in(held)  # pressed before the line above: "Stopped." is said whole
            try:
                code = _stopped(command_first(sys.argv[1:] if argv is None else argv))
            except OSError:  # stdout can't take "Stopped.": still stopped
                code = EXIT_STOPPED
    finally:
        _forget_ctrl_c()  # a note never outlives its run
    # A closed or broken stream shows here, not in Python's own flush at exit (exit 120): the
    # code stays
    flush_stdout()
    flush_stdout(err=True)
    if last:
        put_back()
    return code


def _stopped(args_list: list[str]) -> int:
    textio.ctrl_c.clear()  # said here: the Next: line below is the run's own
    if textio.next_said:  # the run was done: no second Next: line
        return EXIT_STOPPED
    _say("")
    _say("Stopped.")  # stdout can't take it: still stopped (130)
    _next(_step(NEXT_STOPPED, args_list), file=sys.stdout)
    return EXIT_STOPPED


def _main(argv: list[str] | None) -> int:
    textio._held.clear()  # a value an earlier command in this process held back is not said
    textio.next_said = False
    args_list = command_first(sys.argv[1:] if argv is None else argv)
    lenient_streams()  # a terminal that cannot show a character prints "?", never a crash
    try:
        args = parse_args(args_list)
    except SystemExit as e:
        if e.code in (0, None):
            return EXIT_OK
        if not textio.next_said:  # a removed command or a page flag said its Next: line
            _next(NEXT_HELP.replace("{command}", program(_command(args_list) or "") + " --help"))
        return EXIT_USAGE
    from judgekeeper import find

    find.labels_given.clear()  # an earlier run's --labels in this process: not this run's
    try:
        keep_programs_out_of_project(args.path or ".")
        try:
            if not getattr(args, "stop", False):  # --stop writes nothing: it closes the page
                refuse_linked_folder(args.path or ".",  # `steps` is its own page: named
                                     program("steps") if args.command == "steps" else None)
        except StartError:  # before any command: the version line it would have said first
            _say(f"judgekeeper {__version__}")
            _say("")
            raise
        hide_project_keys(args.path or ".")
        with trash_removed_at_end():  # MLflow's .trash, once the whole command is done
            return COMMANDS[args.command](args)
    except KeyboardInterrupt:  # Ctrl-C, often at a question: what was saved stays saved
        return _stopped(args_list)  # after the last Next: line, nothing more (_stopped)
    except BrokenPipeError:
        raise  # said by main: nothing went wrong
    except PageBusy as e:  # its page may be busy: never a second page for the project
        _say(str(e))
        _next(_step(NEXT_BUSY, args_list), file=sys.stdout)
        return EXIT_NEEDS_YOU
    except (AnchorError, JudgmentsError, NormaliseError, TableError,
            LabelError, StartError, SettingsError, MapError) as e:
        _error(str(e))
        _next(_step(getattr(e, "next_step", None) or NEXT_FIX, args_list,
                    getattr(e, "drop", None)))
        return EXIT_USAGE
    except MarksError as e:  # a link where judgekeeper writes: it says which (a place it
        _error(str(e))  # can't write, as a link start_label.refuse_links finds)
        _next(_step(NEXT_LINK, args_list))
        return EXIT_USAGE
    except Exception as e:  # noqa: BLE001 - the last line of defence for what users see
        if args.debug:
            try:
                textio.to_stderr(printable(scrub(_frames(e))), end="")
            except OSError:  # stderr can't take it: still an error (2)
                flush_stdout(err=True)
        workspace = textio.workspace_problem(e) if isinstance(e, OSError) else None
        if workspace:
            _error(workspace[0])
            _next(_step(workspace[1], args_list))
            return EXIT_USAGE
        file_problem = describe_os_error(e) if isinstance(e, OSError) else None
        if file_problem:
            _error(file_problem)
            _next(_step(NEXT_WRITE if file_problem.startswith("cannot write") else NEXT_PATH,
                        args_list))
            return EXIT_USAGE
        _error(UNEXPECTED.format(what=textio.last_read or "your results"))
        _next(NEXT_REPORT if args.debug else NEXT_UNEXPECTED)
        return EXIT_USAGE


def _frames(e: BaseException) -> str:
    """Where `e` went wrong, as a traceback without any text from the data: each frame's file,
    line and function, and each error's type, never its message or a line of source (an
    error's message can quote an answer). The errors it came from first."""
    chain, seen = [], set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        chain.append(e)
        e = e.__cause__ or (None if e.__suppress_context__ else e.__context__)
    out = []
    for n, err in enumerate(reversed(chain)):
        if n:
            out.append("\nThe error above led to this one:\n\n")
        out.append("Traceback (most recent call last):\n")
        for frame in traceback.extract_tb(err.__traceback__):
            out.append(f'  File "{frame.filename}", line {frame.lineno}, in {frame.name}\n')
        kind = type(err)
        module = "" if kind.__module__ == "builtins" else f"{kind.__module__}."
        out.append(f"{module}{kind.__qualname__}\n")
    return "".join(out)


if __name__ == "__main__":
    raise SystemExit(main())

"""A run that checks something other than an LLM-as-a-judge (a Label Studio prediction, a
rule in code) says "check" where its lines say "LLM-as-a-judge". The word was swapped after
the lines were wrapped and the re-check table was lined up, so its lines broke up to 9
characters early and the table's Old/New heads stood out of line."""

import re
from itertools import pairwise

import pytest

from judgekeeper import check, grader_words, textio
from judgekeeper.records import CODE, LLM
from tests.label_studio_projects import export
from tests.test_label_studio_run import PAGE, here, run, words  # noqa: F401  (here: a fixture)


@pytest.fixture
def a_check():
    grader_words.use(CODE)
    yield
    grader_words.use(LLM)


def _first(line: str) -> str:
    """The first piece of `line` that wrap keeps whole: a command in backticks, or a word."""
    line = line.lstrip()
    return line[:line.index("`", 1) + 1] if line.startswith("`") else line.split()[0]


def _full(lines: list[str]) -> None:
    """Every line but the last of one wrapped text is as full as it can be: the next line's
    first word would not have fit on it."""
    for line, after in pairwise(lines):
        assert len(line) + 1 + len(_first(after)) > textio.WIDTH, (line, after)


def _paragraph(out: str, start: str) -> list[str]:
    lines = out.splitlines()
    i = next(i for i, x in enumerate(lines) if x.lstrip().startswith(start))
    end = next((j for j in range(i, len(lines)) if not lines[j].strip()), len(lines))
    return lines[i:end]


def test_a_line_about_a_check_is_wrapped_with_the_word_said(a_check):
    text = ("Next: nothing to do. When you change your LLM-as-a-judge or update your eval "
            "tool, run `judgekeeper check export.json`.")
    said = [grader_words.swap(x) for x in textio.wrap(text)]
    assert said[0].startswith("Next: nothing to do. When you change your check or update"), said
    _full(said)


def test_the_re_check_table_lines_up_with_the_word_said(a_check):
    head, row = (grader_words.swap(x) for x in check.table_lines(
        check.groups({"a": "pass", "b": "fail"}, {"a": "pass", "b": "fail"},
                     {"a": "pass", "b": "fail"}))[:2])
    counts = [m.start() for m in re.finditer(r"\d+ of \d+", row)]
    assert [head.index("Old check"), head.index("New check")] == counts, (head, row)


def test_a_label_studio_check_says_full_lines_and_a_lined_up_table(here, capsys):  # noqa: F811
    people, judge = words(60, right=0.9)
    export(here / "export.json", people, judge)
    first = run(capsys, *PAGE)[1]
    run(capsys, "--stop")
    export(here / "new.json", people, judge, version="judge-v2")
    code, out = run(capsys, "check", "new.json")
    assert code == 0, out
    _full(_paragraph(first, "You passed")[:2])  # "You passed ...", then "You failed ..."
    _full(_paragraph(out, "Your check did not get worse"))
    _full(_paragraph(out, "Next:"))
    head = next(x for x in out.splitlines() if x.startswith("Agreed with you:"))
    row = next(x for x in out.splitlines() if "When you said Pass" in x)
    assert head.index("Old check") == re.search(r"\d+ of \d+", row).start(), (head, row)

"""`judgekeeper mark` with every answer marked, after the answers were graded again: it says
"Your numbers still use the grades from before. To compare, run `judgekeeper check`.", so its
one Next line is `check`, as the plain run's is, not the result's `fix`."""

import re

from tests.start_projects import table_project
from tests.test_newer_results_named import OLD, _newer, _run, _table_marked, here  # noqa: F401


def _next(said: str) -> list[str]:
    return re.findall(r"Next: (?:[^`.]|`[^`]*`)*\.", said)


def test_mark_after_grading_again_says_check_next_as_the_plain_run(here, capsys):  # noqa: F811
    _table_marked(here, capsys)
    assert "run `judgekeeper fix`" in _run(capsys, "mark")  # it needs work, all marked
    table_project(here, [(not v) if i % 10 == 0 else v for i, v in enumerate(OLD)])
    _newer(here / "results.csv")
    plain = _run(capsys)
    assert "`judgekeeper check`" in _next(plain)[-1], plain
    said = _run(capsys, "mark")
    assert "Your numbers still use the grades from before. To compare, run `judgekeeper check`." in said
    assert len(_next(said)) == 1, said
    assert _next(said) == _next(plain)[-1:], said

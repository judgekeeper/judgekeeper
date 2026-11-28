"""`judgekeeper mark` after the answers were graded again said "The numbers below still use the
grades from before", and then printed no numbers: it opens the marking page. It now says
"Your numbers"; a plain run, which prints them below, says it as before."""

from tests.start_projects import table_project
from tests.test_newer_results_named import OLD, _newer, _run, _table_marked, here  # noqa: F401


def test_mark_after_grading_again_in_place_says_your_numbers(here, capsys):  # noqa: F811
    _table_marked(here, capsys)
    table_project(here, [(not v) if i % 10 == 0 else v for i, v in enumerate(OLD)])
    _newer(here / "results.csv")
    said = _run(capsys, "mark")
    assert ("Your answers were graded again in results.csv, and 6 of your marked answers got "
            "a different grade. Your numbers still use the grades from before. To compare, run "
            "`judgekeeper check`.") in said, said
    assert "numbers below" not in said, said


def test_mark_with_newer_results_beside_says_your_numbers(here, capsys):  # noqa: F811
    _table_marked(here, capsys)
    table_project(here, [(not v) if i % 10 == 0 else v for i, v in enumerate(OLD)],
                  name="new-results.csv")
    _newer(here / "new-results.csv")
    said = _run(capsys, "mark")
    assert "Your numbers still use the grades in results.csv." in said, said
    assert "numbers below" not in said, said

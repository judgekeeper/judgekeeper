"""After the answers were graded again, the terminal's Next is the check that compares the
new grades with the marks. The result page the marking page serves and report.html said
"Next, in your project folder: judgekeeper fix", with no word of the new grades; they now
name the same check. Synthetic tables only; no test calls an LLM."""

import html
import re

import pytest

from judgekeeper.report_page import REGRADED_NEXT
from judgekeeper.start_label import StartSession, Workspace, live_result
from tests.start_projects import table_project
from tests.test_newer_results_named import OLD, _jk, _newer, _run, _table_marked, here  # noqa: F401

REGRADED = [(not v) if i % 10 == 0 else v for i, v in enumerate(OLD)]
BETTER = [(not v) if i % 8 == 1 else v for i, v in enumerate(OLD)]  # some wrong grades put right


def _what_next(page: str) -> str:
    at = page.index('id="next-h"')
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page[at:page.index("</section>", at)]))
                    .split())


def _report(folder) -> str:
    return _what_next(Workspace(folder).report_html.read_text(encoding="utf-8"))


def _live(folder) -> str:
    ws = Workspace(folder)
    return _what_next(live_result(ws, StartSession(ws)))


def _next_command(said: str) -> str:
    return re.findall(r"Next: (?:[^`.]|`[^`]*`)*\.", said)[-1].split("`")[1]


def test_a_regraded_table_sends_the_page_and_report_to_check(here, capsys):  # noqa: F811
    _table_marked(here, capsys)
    assert "judgekeeper fix" in _report(here)  # it needs work, every answer marked
    table_project(here, REGRADED)
    _newer(here / "results.csv")
    said = _run(capsys)
    assert _next_command(said) == "judgekeeper check", said
    for shown in (_report(here), _live(here)):
        assert "graded again" in shown, shown
        assert "judgekeeper check" in shown and "judgekeeper fix" not in shown, shown


def test_mark_after_the_regrade_leaves_them_on_check(here, capsys):  # noqa: F811
    _table_marked(here, capsys)
    table_project(here, REGRADED)
    _newer(here / "results.csv")
    _run(capsys)
    _run(capsys, "mark")
    for shown in (_report(here), _live(here)):
        assert "judgekeeper check" in shown and "judgekeeper fix" not in shown, shown


def test_a_regraded_file_with_new_answers_names_its_check(here, capsys):  # noqa: F811
    _table_marked(here, capsys)
    table_project(here, [*REGRADED, *([True, False] * 5)], name="new-results.csv")
    _newer(here / "new-results.csv")
    said = _run(capsys)
    command = _next_command(said)
    assert command.startswith("judgekeeper check"), said
    for shown in (_report(here), _live(here)):
        assert command in shown and "judgekeeper fix" not in shown, (command, shown)


def _page_text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


@pytest.mark.parametrize("grades", [REGRADED, BETTER], ids=["worse", "better"])
def test_once_checked_the_page_and_report_drop_it(here, capsys, grades):  # noqa: F811
    _table_marked(here, capsys)
    table_project(here, grades)
    _newer(here / "results.csv")
    _run(capsys)
    _, checked = _jk(capsys, "check")
    assert "Re-check" in checked, checked
    ws = Workspace(here)
    for page in (ws.report_html.read_text(encoding="utf-8"), live_result(ws, StartSession(ws))):
        assert REGRADED_NEXT not in _page_text(page), _page_text(page)

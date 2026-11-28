"""When the person and the agent-as-a-judge both said only one run went wrong, steps said
"on the 1 runs you both say went wrong". It now says "1 run"."""

from tests.test_steps import people_first
from tests.test_steps_key_names import here, said  # noqa: F401  (here: a fixture)
from tests.test_steps_marks import marked_project
from tests.test_steps_recheck import write_picks


def test_one_run_both_say_went_wrong_is_one_run(here, capsys):  # noqa: F811
    marked_project(here)  # the person says runs 20 to 39 went wrong
    write_picks(here, "picks.jsonl", lambda i: people_first(i) if i == 20 else 0)
    code, out = said(capsys, "runs.jsonl", "--reviewer", "picks.jsonl")
    flat = " ".join(out.split())
    assert code == 0, out
    assert "on the 1 run you both say went wrong:" in flat, out
    assert "the 1 runs" not in flat, out

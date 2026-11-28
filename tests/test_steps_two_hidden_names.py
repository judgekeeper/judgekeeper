"""Two agent-as-a-judges whose names look like keys were both said as
`Agent-as-a-judge "[REDACTED]"`, so their numbers could not be told apart. Each now also says
which of the hidden names it is. Fake keys only."""

from tests.test_steps import reviewer_first
from tests.test_steps_key_names import REDACTED, here, said  # noqa: F401  (here: a fixture)
from tests.test_steps_marks import marked_project
from tests.test_steps_recheck import better, write_picks

KEYS = ("sk-ant-api03-" + "Q" * 80, "sk-ant-api03-" + "Z" * 80)


def test_two_hidden_names_say_which_one_each_is(here, capsys):  # noqa: F811
    marked_project(here)
    one = write_picks(here, "one.jsonl", reviewer_first, model=KEYS[0]).read_text(encoding="utf-8")
    two = write_picks(here, "two.jsonl", better, model=KEYS[1]).read_text(encoding="utf-8")
    (here / "picks.jsonl").write_text(one + two, encoding="utf-8")
    code, out = said(capsys, "runs.jsonl", "--reviewer", "picks.jsonl")
    assert code == 0, out
    assert not any(k in out for k in KEYS) and "QQQQQQQQ" not in out, out
    heads = [x for x in out.splitlines() if x.startswith("Agent-as-a-judge")]
    assert heads == [f'Agent-as-a-judge "{REDACTED}" ({i} of 2 with a hidden name) against your '
                     f"marks, on 40 runs both marked:" for i in (1, 2)], heads


def test_one_hidden_name_is_said_as_before(here, capsys):  # noqa: F811
    marked_project(here)
    write_picks(here, "picks.jsonl", reviewer_first, model=KEYS[0])
    out = said(capsys, "runs.jsonl", "--reviewer", "picks.jsonl")[1]
    assert f'Agent-as-a-judge "{REDACTED}" against your marks' in out, out
    assert "with a hidden name" not in out, out

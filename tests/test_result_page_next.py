"""The result page's What next says what the terminal says. After a check that found the new
LLM-as-a-judge worse, the page the marking page serves said "Nothing more to do. Run
`judgekeeper check` ..." while the terminal and report.html said to go back to the old one.
Synthetic results only; no test calls an AI."""

from __future__ import annotations

import re

from judgekeeper.start_label import StartSession, live_result, store_result
from tests.test_check import (
    HAIKU,
    LENIENT,
    _marked,
    _results,
    here,  # noqa: F401
)
from tests.test_check import run as check_run


def _text(html: str) -> str:
    return " ".join(re.sub("<[^>]+>", " ", html).split())


def test_the_live_result_after_worse_says_to_go_back(here, capsys):  # noqa: F811
    ws = _marked(here)
    store_result(ws, StartSession(ws))
    _results(here, LENIENT, model=HAIKU)
    code, out = check_run(capsys)
    assert code == 1 and "Next: go back to your old LLM-as-a-judge" in " ".join(out.split()), out
    said = _text(live_result(ws, StartSession(ws), back="/?token=t"))
    assert "Nothing more to do" not in said, said
    assert re.search("[Gg]o back to your old LLM-as-a-judge", said), said
    assert len(re.findall("[Gg]o back to your old LLM-as-a-judge", said)) == 1, said

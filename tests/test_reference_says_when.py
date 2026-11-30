"""Four things the reference left unsaid: when `check` says whether a Label Studio (or other)
check moved, that the every-row stamp rule also leaves out an answer's number or code, that a
`--before` run keeps the newest results as a plain run does, and that a run stopped at a
question is no starting point."""

from pathlib import Path

import pytest

REFERENCE = Path(__file__).parent.parent / "docs" / "reference.md"


@pytest.mark.parametrize("words", [
    ("when the new results name another check than the one you marked with (another model, "
     "version or rule)"),
    ("So a number or code that is part of the answer, such as a total or a booking reference, "
     "is left out too when it changed on every answer"),
    "A `--before` run also keeps the newest results in the project, as a plain run does",
    ("like a plain run, it writes `start.json`, the pool files (`pool.jsonl`, "
     "`pool-judge.jsonl`), `result.json`, `report.html` and a line in `history.jsonl` again"),
    "A run that stops at a question it can't ask keeps nothing, so it does not say so.",
])
def test_the_reference_says_it(words):
    assert words in " ".join(REFERENCE.read_text(encoding="utf-8").split())

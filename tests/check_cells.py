"""One cell of what `check` says after it takes on (or holds back) a new LLM-as-a-judge: a
promptfoo project of P answers the person passes and F they fail, an old and a new
LLM-as-a-judge wrong on the first `a` of the passes and the first `b` of the fails (so the
new one only fixes or only breaks on each side), some or all answers marked; then `check`,
then the plain run right after. Used by test_check_next_matrix.py. No test calls an AI."""

from __future__ import annotations

import contextlib
import io
import json
import re
from pathlib import Path

from judgekeeper import judge_setup, start, start_label
from judgekeeper.cli import main
from judgekeeper.start_label import StartSession, Workspace
from tests.start_projects import answer
from tests.test_check import HAIKU, TAG, _quiet, _results

LEVELS = {"gate": "good enough", "not_gate": "needs work", "check": "too early",
          "too_early": "too early", None: "no result"}


def _grades(p: int, f: int, a: int, b: int) -> list[bool]:
    return [i >= a for i in range(p)] + [i < b for i in range(f)]


def _spread(n: int, k: int | None) -> list[int]:
    return list(range(n)) if k is None or k >= n else sorted({j * n // k for j in range(k)})


def _jk(*argv) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = main([str(a) for a in argv])
    return code, out.getvalue()


def next_of(out: str) -> str | None:
    """The run's last Next: paragraph, as one line."""
    lines, found = out.splitlines(), None
    for i, line in enumerate(lines):
        if line.startswith("Next:"):
            para = [line]
            for more in lines[i + 1:]:
                if not more.strip() or more.startswith("Next:"):
                    break
                para.append(more)
            found = " ".join(para)
    return found


def _level(ws: Workspace):
    try:
        return json.loads(ws.result_json.read_text(encoding="utf-8")).get("verdict_level")
    except OSError:
        return None


def cell(root: Path, p: int, f: int, a_old: int, b_old: int, a_new: int, b_new: int,
         mp: int | None = None, mf: int | None = None, given: bool = False) -> dict:
    """Run one cell in `root` (the working folder): what it is and what each run says.
    `given`: the new grades in new.json, given to `check`, as a new results file is."""
    (root / "promptfooconfig.yaml").write_text("description: support bot\n", encoding="utf-8")
    _results(root, _grades(p, f, a_old, b_old))
    found = start.find_judge(root)
    judge_setup.save(Workspace(root), judge_setup.of(found), found.metric)
    ws = start_label.prepare(found, say=_quiet)
    session = StartSession(ws)
    by_output = {json.loads(x)["output"]: json.loads(x)["id"]
                 for x in ws.pool.read_text(encoding="utf-8").splitlines()}
    marked = [i for i in _spread(p, mp)] + [p + i for i in _spread(f, mf)]
    for i in marked:
        session.update({"id": by_output[answer(i, TAG)], "label": "pass" if i < p else "fail",
                        "seconds": 5})
    _jk("--no-browser", "--port", "0")
    _jk("--stop")
    before = _level(ws)
    if given:
        (root / "new").mkdir()
        _results(root / "new", _grades(p, f, a_new, b_new), model=HAIKU)
        (root / "new" / "results.json").rename(root / "new.json")
        code, said = _jk("check", "new.json")
    else:
        _results(root, _grades(p, f, a_new, b_new), model=HAIKU)
        code, said = _jk("check")
    after = _level(ws)
    head = re.search(r"Compared with before: ([a-z' ]+)", " ".join(said.split()))
    _, plain = _jk("--no-browser", "--port", "0")
    _jk("--stop")
    return {"before": LEVELS[before], "after": LEVELS[after], "exit": code,
            "compared": head[1].strip() if head else None,
            "result_line": next((x for x in said.splitlines()
                                 if x.startswith("Your result is now")), None),
            "check_next": next_of(said), "plain_next": next_of(plain), "check": said,
            "plain": plain}

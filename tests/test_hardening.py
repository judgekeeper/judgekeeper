"""Odd and broken input: every run keeps the four rules.

Whatever the input: (1) no Python traceback; (2) the exit code is 0, 2, 3 or 130; (3) exactly
one `Next:` line; (4) no answer, input or reason text from the results in anything printed.
Every answer holds ZQOUT, every input ZQIN and every reason ZQWHY, so a leak is easy to see.
`main()` runs without a terminal, as a coding agent runs it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from judgekeeper.cli import main

SENTINELS = ("ZQIN", "ZQOUT", "ZQWHY")


def run(capsys, *args) -> tuple[int, str]:
    code = main([*args])
    printed = capsys.readouterr()
    return code, printed.out + printed.err


def flat(text: str) -> str:
    """Printed text with its lines joined: messages wrap at 80 columns."""
    return " ".join(text.split())


def assert_rules(code: int, text: str) -> None:
    assert "Traceback" not in flat(text), text
    assert code in (0, 2, 3, 130), (code, text)
    nexts = [line for line in text.splitlines() if line.startswith("Next:")]
    assert len(nexts) == 1, text
    for sentinel in SENTINELS:
        assert sentinel not in text, (sentinel, text)


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.chdir(root)
    return root


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# Messages ---------------------------------------------------------------------------------

def test_no_message_prints_a_placeholder(project, capsys):
    _write(project / "requirements.txt", "inspect-ai\n")
    code, text = run(capsys)
    assert_rules(code, text)
    assert "{program}" not in flat(text)
    assert "Next: run your eval once from this folder, then run `judgekeeper` again." in flat(text)


def test_a_link_in_judgekeepers_folder_names_the_main_command(project, capsys):
    from tests.start_projects import promptfoo_project, split
    from tests.test_links import _link

    promptfoo_project(project, split(20, 16))
    outside = project.parent / "outside"
    outside.mkdir()
    _link(project / ".judgekeeper", outside, folder=True)
    code, text = run(capsys, "--no-browser")
    assert code == 2
    assert "Remove it, then run `judgekeeper` again." in flat(text)


def test_the_free_check_says_what_it_saw_not_more(project, capsys):
    from tests.start_projects import promptfoo_project, split

    promptfoo_project(project, split(20, 16))
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert "Checked: your LLM-as-a-judge gave every answer a clear Pass or Fail." in flat(text)
    assert "real decision" not in flat(text)


def test_every_judge_call_failed_needs_the_person(project, capsys):
    from tests.test_judge_check import promptfoo_with_problems

    data = promptfoo_with_problems([True, False], errors=[0, 1])
    _write(project / "results.json", __import__("json").dumps(data))
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 3
    assert "The list is in .judgekeeper/judge-check.csv." in flat(text)
    assert flat(text).endswith(
        "Your LLM-as-a-judge's calls failed on every answer, so there is nothing to mark. Next: fix "
        "your LLM-as-a-judge's calls, run your eval again, then run `judgekeeper --no-browser`.")


# Every error ends with a Next: line ---------------------------------------------------------

def _promptfoo(root: Path) -> Path:
    from tests.start_projects import promptfoo_project, split

    return promptfoo_project(root, split(20, 16), tag=" ZQIN ZQOUT")


@pytest.mark.parametrize("args", [
    ["--tool", "nope"], ["--port", "99999"], ["--no-such-flag"], ["mark", "--tool", "nope"],
    ["check", "--no-such-flag"], ["start", "--rule-file", "rule.txt"], ["setup"], ["init"],
    ["no/such/folder"], ["mark", "no/such/folder"], ["--stop", "no/such/folder"]])
def test_a_usage_error_ends_with_a_next_line(project, capsys, args):
    code, text = run(capsys, *args)
    assert_rules(code, text)
    assert code == 2


def test_a_bare_word_is_not_taken_for_a_folder(project, capsys):
    code, text = run(capsys, "status")
    assert_rules(code, text)
    assert code == 2
    assert "`status` is not a judgekeeper command" in flat(text)
    assert "file or folder not found" not in flat(text)
    assert "Next: run `judgekeeper`, or `judgekeeper --help` to see the commands." in flat(text)


def test_a_judge_name_that_is_not_there_names_one_that_is(project, capsys):
    _promptfoo(project)
    code, text = run(capsys, "--metric", "nope", "--no-browser")
    assert_rules(code, text)
    assert code == 2
    assert "Next: run `judgekeeper --no-browser --metric llm-rubric`." in flat(text)


def test_an_unexpected_error_never_prints_its_text(project, capsys, monkeypatch):
    from judgekeeper import front

    _promptfoo(project)

    def broken(*args, **kwargs):
        raise ValueError("ZQOUT the answer text")

    monkeypatch.setattr(front, "find_found", broken)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 2
    assert "judgekeeper hit a problem it didn't expect" in flat(text)
    assert "https://github.com/judgekeeper/judgekeeper/issues" in flat(text)
    assert "ValueError" not in flat(text)


def test_ctrl_c_says_how_to_carry_on(project, capsys, monkeypatch):
    from judgekeeper import front

    def stopped(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(front, "find_found", stopped)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 130
    assert "Next: run `judgekeeper --no-browser` when you want to continue." in flat(text)


def test_ctrl_c_after_the_last_next_line_says_nothing_more(project, capsys, monkeypatch):
    """The run is done: a Ctrl-C while Python tidies up adds no second Next: line."""
    from judgekeeper import front

    def finished(talk, *args, **kwargs):
        talk.para("Next: nothing to do. When you change your LLM-as-a-judge, run "
                  "`judgekeeper check`.")
        raise KeyboardInterrupt

    monkeypatch.setattr(front, "_run", finished)
    code, text = run(capsys, "--no-browser")
    assert code == 130
    assert "Stopped." not in text and "when you want to continue" not in text
    assert flat(text).endswith("run `judgekeeper check`.")


@pytest.mark.skipif(__import__("os").name == "nt", reason="chmod does not stop writes there")
def test_a_folder_judgekeeper_cannot_write_in(project, capsys):
    import os

    _promptfoo(project)
    project.chmod(0o555)
    try:
        if os.access(project, os.W_OK):
            pytest.skip("running as a user that can write anywhere")
        code, text = run(capsys, "--no-browser")
    finally:
        project.chmod(0o755)
    assert_rules(code, text)
    assert code == 2
    assert "Next: make this folder writable" in flat(text)


def test_errors_are_printed_in_one_place():
    """Each `error:` line is printed by cli.main, which adds the Next: line; `judgekeeper`
    and `mark` never end with exit 2 on their own."""
    import re

    src = Path(__file__).parent.parent / "src" / "judgekeeper"
    printed = re.compile(r"""(["']|: )error: """)  # a line printed as an error
    for path in src.rglob("*.py"):
        if path.name != "cli.py":
            assert not printed.search(path.read_text(encoding="utf-8")), path
    for name in ("front.py", "mark.py"):
        lines = (src / name).read_text(encoding="utf-8").splitlines()
        assert not [x for x in lines if "EXIT_USAGE" in x and not x.startswith("EXIT_")], name
    cli = (src / "cli.py").read_text(encoding="utf-8").splitlines()
    for n, line in enumerate(cli):
        if line.strip().startswith("return EXIT_USAGE"):
            assert any("_next(" in x for x in cli[n - 3:n]), (n + 1, line)


# Whole files, damaged -----------------------------------------------------------------------

TAG = " ZQIN ZQOUT"  # start_projects puts the tag in every question and answer
WHY = "ZQWHY reason"


def _dump(path: Path, data) -> Path:
    return _write(path, __import__("json").dumps(data, indent=1))


def _promptfoo_file(root: Path) -> tuple[Path, dict]:
    from tests.start_projects import promptfoo_data, split

    data = promptfoo_data(split(10, 10), tag=TAG)
    for row in data["results"]["results"]:
        for c in row["gradingResult"]["componentResults"]:
            c["reason"] = WHY
        row["gradingResult"]["reason"] = WHY
    _write(root / "promptfooconfig.yaml",
           "description: support bot\nprompts:\n  - 'Answer: {{question}}'\n")
    return root / "results.json", data


def _deepeval_file(root: Path) -> tuple[Path, dict]:
    from tests.start_projects import deepeval_data, split

    data = deepeval_data(split(10, 10), tag=TAG)
    for case in data["testCases"]:
        for md in case["metricsData"]:
            md["reason"] = WHY
    return root / ".deepeval" / ".latest_test_run.json", data


def _inspect_file(root: Path) -> tuple[Path, dict]:
    from tests.start_projects import inspect_data, split

    data = inspect_data(split(10, 10), tag=TAG)
    for s in data["samples"]:
        for score in s["scores"].values():
            score["explanation"] = WHY
    return root / "logs" / "2026-10-02_support.json", data


JSON_TOOLS = {"promptfoo": _promptfoo_file, "deepeval": _deepeval_file,
              "inspect": _inspect_file}
NAMES = {"promptfoo": "promptfoo", "deepeval": "DeepEval", "inspect": "Inspect AI"}


def _file_damage(text: str) -> dict[str, str]:
    """The whole file damaged, the same way for every reader."""
    import json

    return {"cut off": text[:len(text) // 2],
            "empty": "  \n",
            "0 bytes": "",
            "a list at the top": json.dumps(["ZQIN", "ZQOUT"]),
            "a string at the top": json.dumps("ZQOUT"),
            "nested too deep": "[" * 100_000 + "]" * 100_000,
            "a number too long": "1" * 5000}


PARSER_WORDS = ("Expecting", "line 1 column", "JSONDecodeError", "char ", "Errno")


@pytest.mark.parametrize("tool", sorted(JSON_TOOLS))
def test_a_valid_file_keeps_the_rules(project, capsys, tool):
    path, data = JSON_TOOLS[tool](project)
    _dump(path, data)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code in (0, 3), text  # 20 answers: too few for a first result, it asks


FILE_CASES = [(tool, what) for tool in sorted(JSON_TOOLS) for what in _file_damage("")]


@pytest.mark.parametrize("tool,what", FILE_CASES)
def test_a_damaged_file_says_so_in_plain_words(project, capsys, tool, what):
    path, data = JSON_TOOLS[tool](project)
    _dump(path, data)
    path.write_text(_file_damage(path.read_text(encoding="utf-8"))[what], encoding="utf-8")
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code in (2, 3), text
    for words in PARSER_WORDS:
        assert words not in text, text


@pytest.mark.parametrize("tool", sorted(JSON_TOOLS))
def test_a_cut_off_file_says_where_to_save_it_again(project, capsys, tool):
    path, data = JSON_TOOLS[tool](project)
    _dump(path, data)
    path.write_text(path.read_text(encoding="utf-8")[:500], encoding="utf-8")
    code, text = run(capsys, path.relative_to(project).as_posix(), "--no-browser")
    assert_rules(code, text)
    assert code == 2, text
    assert (f"error: {path.name} is cut off or damaged (it ends in the middle). Save it again "
            f"from {NAMES[tool]}.") in flat(text)
    assert f"Next: save {path.name} again from {NAMES[tool]}, then run `judgekeeper " in flat(text)


# One damaged row ----------------------------------------------------------------------------

DAMAGED_ROW = 6  # the row damaged, counted from 0 (row 7 for the person)
NAN = float("nan")
HUGE = 10 ** 400  # too big for a float


def _deep(value, depth: int = 300):
    """`value` inside `depth` lists: under the depth a whole file is refused at."""
    for _ in range(depth):
        value = [value]
    return value


def _rows(tool: str, data):
    return {"promptfoo": lambda d: d["results"]["results"], "deepeval": lambda d: d["testCases"],
            "inspect": lambda d: d["samples"]}[tool](data)


# (what, how one row is damaged); None: the row itself is a number
ROW_DAMAGE = {
    "promptfoo": {
        "string for an object": lambda r: r.update(gradingResult="ZQWHY broken"),
        "list for an object": lambda r: r.update(response=["ZQOUT"]),
        "string for vars": lambda r: r.update(vars="ZQIN", testCase="ZQIN"),
        "list for a name": lambda r: r["gradingResult"]["componentResults"][0][
            "assertion"].update(metric=["ZQWHY"]),
        "string for the parts": lambda r: r["gradingResult"].update(componentResults="ZQWHY"),
        "huge number": lambda r: r["gradingResult"]["componentResults"][0].update(score=HUGE),
        "NaN": lambda r: r["gradingResult"]["componentResults"][0].update(score=NAN),
        "deep nesting": lambda r: r.update(vars={"question": _deep("ZQIN")}),
        "number for a row": None,
    },
    "deepeval": {
        "string for an object": lambda c: c.update(metricsData="ZQWHY"),
        "list for a name": lambda c: c["metricsData"][0].update(name=["ZQWHY"]),
        "object for a name": lambda c: c.update(name={"ZQIN": 1}),
        "list for a metric": lambda c: c.update(metricsData=["ZQWHY"]),
        "huge number": lambda c: c["metricsData"][0].update(score=HUGE),
        "NaN": lambda c: c["metricsData"][0].update(score=NAN),
        "deep nesting": lambda c: c.update(input=_deep("ZQIN")),
        "object for the model": lambda c: c["metricsData"][0].update(
            evaluationModel={"ZQWHY": 1}),
        "number for a row": None,
    },
    "inspect": {
        "string for an object": lambda s: s.update(scores="ZQWHY"),
        "list for an object": lambda s: s.update(output=["ZQOUT"]),
        "string for a score": lambda s: s["scores"].update(model_graded_qa="ZQWHY"),
        "string for the messages": lambda s: s.update(messages="ZQIN"),
        "huge number": lambda s: s["scores"]["model_graded_qa"].update(value=HUGE),
        "deep nesting": lambda s: s.update(input=_deep("ZQIN")),
        "list for an id": lambda s: s.update(id=["ZQIN"]),
        "number for a row": None,
    },
}
ROW_CASES = [(tool, what) for tool, kinds in sorted(ROW_DAMAGE.items()) for what in kinds]


@pytest.mark.parametrize("tool,what", ROW_CASES)
def test_one_damaged_row_is_left_out_and_counted(project, capsys, tool, what):
    import copy

    path, data = JSON_TOOLS[tool](project)
    data = copy.deepcopy(data)
    how = ROW_DAMAGE[tool][what]
    if how is None:
        _rows(tool, data)[DAMAGED_ROW] = 7
    else:
        how(_rows(tool, data)[DAMAGED_ROW])
    _dump(path, data)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code in (0, 3), text  # the other 19 rows are read
    assert f"1 answer in {path.name} was left out: row 7 has a damaged field." in flat(text)
    assert "19 answers" in flat(text)


def test_a_file_with_every_row_damaged_says_so(project, capsys):
    path, data = _promptfoo_file(project)
    for row in data["results"]["results"]:
        row["gradingResult"] = "ZQWHY"
    _dump(path, data)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 2
    assert ("results.json is damaged: each of its 20 rows has a damaged field. Save it again "
            "from promptfoo.") in flat(text)


def test_an_inspect_nan_score_is_no_decision(project, capsys):
    """Inspect writes NaN for a score it could not give: an answer with no decision."""
    path, data = _inspect_file(project)
    data["samples"][DAMAGED_ROW]["scores"]["model_graded_qa"]["value"] = NAN
    _dump(path, data)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert "Your LLM-as-a-judge passed 9 answers and failed 10." in flat(text)


# A table, the own format and judgekeeper.record() ------------------------------------------

def _table(root: Path) -> Path:
    import csv

    from tests.start_projects import split

    path = root / "results.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["input", "output", "verdict", "reason"])
        for i, v in enumerate(split(10, 10)):
            w.writerow([f"Question {i}?{TAG}", f"Answer {i}.{TAG}", "pass" if v else "fail",
                        WHY])
    return path


def test_a_valid_table_keeps_the_rules(project, capsys):
    _table(project)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code in (0, 3), text


def test_a_cut_off_table_keeps_the_rules(project, capsys):
    path = _table(project)
    text = path.read_text(encoding="utf-8")
    path.write_text(text[:len(text) // 2], encoding="utf-8")
    code, out = run(capsys, "--no-browser")
    assert_rules(code, out)


def _cut_in_a_quoted_cell(root: Path, last: str) -> Path:
    rows = [f'Question {i}?,"Answer {i}, in full.",{"pass" if i % 2 else "fail"}'
            for i in range(20)]
    path = root / "results.csv"
    path.write_text("\n".join(["input,output,verdict", *rows, last]), encoding="utf-8")
    return path


def test_a_table_cut_in_a_quoted_cell_just_after_a_quote_is_cut_off(project, capsys):
    """The csv module drops the quote and reads on: text after a closing quote, at the end."""
    from judgekeeper import table

    path = _cut_in_a_quoted_cell(project, 'Question 20?,"Answer 20, as our policy "unterminated')
    assert table.cut_off(path)
    code, out = run(capsys, "--no-browser")
    assert_rules(code, out)
    assert code == 2, out
    assert "error: results.csv is cut off or damaged (it ends in the middle)." in flat(out), out


@pytest.mark.parametrize("last", ['Question 20?,"Answer 20, a ""quoted"" word.",pass',
                                  'Question 20?,"Answer 20, a ""quoted"" word."',
                                  'Question 20?,"Answer 20, 5"" wide",fail'])
def test_a_table_ending_on_doubled_quotes_in_a_quoted_cell_is_whole(project, last):
    from judgekeeper import table

    assert not table.cut_off(_cut_in_a_quoted_cell(project, last))


def _own(root: Path, capsys) -> Path:
    """A file in a format of its own, one judged answer per line, its map saved in
    judgekeeper.toml (after the person's yes)."""
    import json

    from tests.start_projects import flat_jsonl

    path = flat_jsonl(root / "evals" / "graded.jsonl", 20)
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for line in lines:
        line.update(question=line["question"] + TAG, model_answer=line["model_answer"] + TAG,
                    explanation=WHY)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 3, text
    code, text = run(capsys, "--no-browser", "--yes")
    assert_rules(code, text)
    assert (root / "judgekeeper.toml").is_file(), text
    return path


OWN_DAMAGE = {
    "list for the grade": lambda d: d.update(grade=["ZQWHY"]),
    "huge number": lambda d: d.update(grade=HUGE),
    "deep nesting": lambda d: d.update(question=_deep("ZQIN")),
    "no answer": lambda d: d.pop("model_answer"),
    "number for a line": None,
    "not JSON": "not json ZQIN",
}


@pytest.mark.parametrize("what", sorted(OWN_DAMAGE))
def test_own_format_one_damaged_line(project, capsys, what):
    import json

    path = _own(project, capsys)
    lines = path.read_text(encoding="utf-8").splitlines()
    how = OWN_DAMAGE[what]
    if how is None:
        lines[DAMAGED_ROW] = "7"
    elif isinstance(how, str):
        lines[DAMAGED_ROW] = how
    else:
        d = json.loads(lines[DAMAGED_ROW])
        how(d)
        lines[DAMAGED_ROW] = json.dumps(d)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert "1 answer in graded.jsonl was left out: line 7 has a damaged field." in flat(text)


@pytest.mark.parametrize("what", sorted(_file_damage("")))
def test_own_format_damaged_file(project, capsys, what):
    path = _own(project, capsys)
    path.write_text(_file_damage(path.read_text(encoding="utf-8"))[what], encoding="utf-8")
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code in (2, 3), text


RECORD_DAMAGE = {
    "string for an object": lambda d: d.update(evaluator="ZQWHY"),
    "list for a name": lambda d: d.update(name=["ZQWHY"]),
    "text for a version": lambda d: d.update(schema_version="ZQWHY"),
    "text for a score": lambda d: d.update(score="ZQWHY"),
    "text for a kind": lambda d: d.update(annotator_kind="ZQWHY"),
    "huge number": lambda d: d.update(score=HUGE),
    "deep nesting": lambda d: d.update(input=_deep("ZQIN")),
    "number for a line": "7",
    "not JSON": "not json ZQIN",
}


def _records(root: Path) -> Path:
    import json

    from tests.start_projects import records_project, split

    path = records_project(root, split(10, 10), tag=TAG)
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for line in lines:
        line["explanation"] = WHY
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return path


@pytest.mark.parametrize("what", sorted(RECORD_DAMAGE))
def test_a_bad_record_line_is_left_out_and_counted(project, capsys, what):
    import json

    path = _records(project)
    lines = path.read_text(encoding="utf-8").splitlines()
    how = RECORD_DAMAGE[what]
    if isinstance(how, str):
        lines[DAMAGED_ROW] = how
    else:
        d = json.loads(lines[DAMAGED_ROW])
        how(d)
        lines[DAMAGED_ROW] = json.dumps(d)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code in (0, 3), text  # the other 19 lines are read
    assert f"1 answer in {path.name} was left out: line 7 has a damaged field." in flat(text)


# A seeded fuzzer ----------------------------------------------------------------------------

FUZZ_CASES = 50
# Values put in place of others: never a sentinel, since a value may land in a judge's name
VALUES = ["some text", "", None, True, 0, -1, HUGE, NAN, 1e308, [], {}, ["text"], {"k": 1},
          _deep("text", 50)]


def _places(value, at=()):
    """Every place in a JSON value: (its path from the top, its value)."""
    yield at, value
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _places(v, (*at, k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _places(v, (*at, i))


def _fuzzed(data, rnd):
    import copy

    data = copy.deepcopy(data)
    places = [p for p, _ in _places(data) if p]
    for _ in range(rnd.randint(1, 3)):
        at = rnd.choice(places)
        parent = data
        try:
            for key in at[:-1]:
                parent = parent[key]
            parent[at[-1]] = rnd.choice(VALUES)
        except (KeyError, IndexError, TypeError):  # an earlier change moved it
            continue
    return data


@pytest.mark.parametrize("tool", sorted(JSON_TOOLS))
def test_fuzzed_files_keep_the_rules(tmp_path, monkeypatch, capsys, tool):
    import json
    import random

    rnd = random.Random(f"judgekeeper-{tool}")
    for n in range(FUZZ_CASES):
        root = tmp_path / f"case-{n}"
        root.mkdir()
        monkeypatch.chdir(root)
        path, data = JSON_TOOLS[tool](root)
        text = json.dumps(_fuzzed(data, rnd), indent=1)
        if rnd.random() < 0.2:  # sometimes cut short too
            text = text[:rnd.randint(0, len(text))]
        _write(path, text)
        code, out = run(capsys, "--no-browser")
        assert_rules(code, out)


def test_fuzzed_record_lines_keep_the_rules(tmp_path, monkeypatch, capsys):
    import json
    import random

    rnd = random.Random("judgekeeper-records")
    for n in range(FUZZ_CASES):
        root = tmp_path / f"case-{n}"
        root.mkdir()
        monkeypatch.chdir(root)
        path = _records(root)
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        i = rnd.randrange(len(lines))
        lines[i] = _fuzzed(lines[i], rnd)
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        code, out = run(capsys, "--no-browser")
        assert_rules(code, out)


def test_fuzzed_own_format_lines_keep_the_rules(tmp_path, monkeypatch, capsys):
    import json
    import random

    rnd = random.Random("judgekeeper-own")
    root = tmp_path / "own"
    root.mkdir()
    monkeypatch.chdir(root)
    path = _own(root, capsys)
    good = path.read_text(encoding="utf-8").splitlines()
    for _ in range(FUZZ_CASES):
        lines = [json.loads(line) for line in good]
        i = rnd.randrange(len(lines))
        lines[i] = _fuzzed(lines[i], rnd)
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        code, out = run(capsys, "--no-browser")
        assert_rules(code, out)


# No answer text in any message ----------------------------------------------------------------

def test_a_record_problem_names_the_field_not_its_value():
    from judgekeeper.records import ScoreRecord, problems

    found = problems({"schema_version": "ZQWHY", "annotator_kind": "ZQWHY", "score": "ZQWHY",
                      "evaluator": {"temperature": "ZQWHY"}})
    found += problems({"evaluator": "ZQWHY not an object"})
    assert "schema_version is not a whole number, 1 or more" in found
    assert "score is not a number" in found
    assert "evaluator.temperature is not a number" in found
    assert "evaluator is not a JSON object" in found
    assert not [p for p in found if "ZQWHY" in p]
    with pytest.raises(Exception) as e:
        ScoreRecord.from_dict({"score": [1]})
    assert "[1]" not in str(e.value)


def _table_rows(root: Path, rows: list[str]) -> Path:
    """results.csv with a header and these lines as they are (to write broken CSV)."""
    return _write(root / "results.csv", "input,output,verdict\n" + "\n".join(rows) + "\n")


def _plain_rows(n: int, verdicts=("pass", "fail")) -> list[str]:
    return [f"Question {i} ZQIN,Answer {i} ZQOUT,{verdicts[i % len(verdicts)]}"
            for i in range(n)]


def test_short_unknown_grades_are_listed_but_never_in_the_next_line(project, capsys):
    _table_rows(project, _plain_rows(20, ("good", "bad", '"ok, sure"')))
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 3
    assert ("judgekeeper can't tell which of your LLM-as-a-judge's decisions mean Pass and which mean "
            'Fail: "ok, sure", bad, good.') in flat(text)
    next_line = flat(text[text.index("Next:"):])
    for value in ("good", "bad", "ok, sure"):
        assert value not in next_line
    assert '--label-map "VALUE=pass,VALUE=fail,VALUE=error"' in next_line


def test_long_text_grades_are_counted_not_shown(project, capsys):
    rows = [f"Question {i} ZQIN,Answer {i} ZQOUT,The answer is fine ZQWHY and polite"
            for i in range(20)]
    _table_rows(project, rows)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 3
    assert ("judgekeeper can't tell which of your LLM-as-a-judge's decisions mean Pass and which mean "
            "Fail: the verdict column holds long text in 20 rows.") in flat(text)


def test_a_quote_that_never_closes_is_named(project, capsys):
    rows = _plain_rows(20)
    rows[4] = 'Question 4 ZQIN,"Answer 4 ZQOUT,pass'  # line 6, counting the header
    _table_rows(project, rows)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 2
    assert "line 6 of results.csv has a quote that never closes" in flat(text)


def test_a_quote_closed_rows_later_is_named(project, capsys):
    rows = _plain_rows(20)
    rows[4] = 'Question 4 ZQIN,Answer 4 ZQOUT,"pass'  # line 6: its grade swallows 3 rows
    rows[7] = 'Question 7 ZQIN,Answer 7 ZQOUT,fail"'
    _table_rows(project, rows)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 2
    assert "line 6 of results.csv has a quote that never closes" in flat(text)


def test_long_text_from_a_quote_points_at_its_line(project, capsys):
    rows = _plain_rows(20)
    rows[4] = 'Question 4 ZQIN,Answer 4 ZQOUT,"the reply ZQWHY'  # swallows text, not rows
    rows[5] = 'is fine" and polite'
    _table_rows(project, rows)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 3
    assert ("the verdict column holds long text in 1 row (line 6 of results.csv may have a "
            "quote that never closes).") in flat(text)


def test_an_answer_over_several_lines_is_not_a_broken_quote(project, capsys):
    rows = _plain_rows(20)
    rows[4] = 'Question 4 ZQIN,"Answer 4 ZQOUT, first line,\nsecond, line\nthird line",pass'
    _table_rows(project, rows)
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert "quote" not in flat(text)


# Third-party loggers --------------------------------------------------------------------------

def test_a_bad_byte_in_an_mlflow_store_prints_no_answer_and_no_traceback(tmp_path, monkeypatch,
                                                                        capsys):
    """MLflow logs a traceback holding the stored text when a trace has a byte that isn't
    UTF-8: nothing of it reaches the output."""
    import logging
    import sqlite3

    from tests.conftest import build_mlflow_store

    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    root = tmp_path / "proj"
    root.mkdir()
    build_mlflow_store(root)
    db = sqlite3.connect(root / "mlflow.db")
    trace, span, content = db.execute("select trace_id, span_id, content from spans").fetchone()
    bad = content.encode("utf-8")
    bad = bad[:200] + b"\xff\xfe ZQOUT the stored answer" + bad[200:]
    db.execute("update spans set content = ? where trace_id = ? and span_id = ?",
               (bad, trace, span))
    db.commit()
    db.close()
    monkeypatch.chdir(root)
    handler = logging.StreamHandler(__import__("sys").stderr)  # as a person's setup may log
    logging.getLogger().addHandler(handler)
    try:
        code, text = run(capsys, "--no-browser")
    finally:
        logging.getLogger().removeHandler(handler)
    assert_rules(code, text)
    assert code == 2
    assert "mlflow.db is damaged: judgekeeper can't read one of its traces." in flat(text)


def test_mlflow_loggers_say_nothing_below_critical():
    import logging

    from judgekeeper.readers.mlflow_store import quiet

    with quiet():
        for name in ("mlflow", "mlflow.store.tracking", "alembic", "sqlalchemy"):
            assert not logging.getLogger(name).isEnabledFor(logging.ERROR), name


def test_inspect_loggers_say_nothing_below_critical():
    import logging

    from judgekeeper.readers.inspect_logs import quiet

    with quiet():
        assert not logging.getLogger("inspect_ai.log").isEnabledFor(logging.ERROR)
    assert logging.getLogger("inspect_ai").level == logging.NOTSET


# Hidden characters ------------------------------------------------------------------------

HIDDEN = ("\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068"
          "\u2069\ufeff\x1b")


def test_names_lose_bidi_and_zero_width_characters():
    from judgekeeper.redact import one_line, printable

    for show in (printable, one_line):
        assert show(f"safe{HIDDEN}name") == "safename"
    assert printable("tab\tand\nnew line") == "tab\tand\nnew line"


def test_report_and_page_show_no_hidden_characters(project, capsys):
    """A results file whose judge name, answers and reasons hold bidi controls, zero-width
    characters and ESC: none reach report.html or what the marking page is sent, but the two
    joiners (joined emoji and some scripts need them)."""

    from judgekeeper import label, start, start_label
    from tests.start_projects import promptfoo_data, save_result, split
    from tests.test_leak import _label_everything

    data = promptfoo_data(split(20, 16), metric=f"polite{HIDDEN}", tag=f" {HIDDEN}[31m",
                          model=f"openai:gpt-polite{HIDDEN}")
    for row in data["results"]["results"]:
        for c in row["gradingResult"]["componentResults"]:
            c["reason"] = f"why{HIDDEN}"
    _dump(project / "results.json", data)
    ws = start_label.prepare(start.find_judge(project), say=lambda line: None)
    save_result(ws, _label_everything(ws), say=lambda line: None)
    report = ws.report_html.read_text(encoding="utf-8")
    state = label.shown(start_label.StartSession(ws).state())
    for c in HIDDEN.replace("\u200c", "").replace("\u200d", ""):
        assert c not in report, hex(ord(c))
        assert c not in state, hex(ord(c))
    assert "\u200c\u200d" in report and "\u200c\u200d" in state
    assert "\\u001b" not in state and "[31m" in state
    assert "openai:gpt-polite" in report  # the judge's model, in the top bar


def _marking_page_answers(project, outputs) -> str:
    from judgekeeper import label, start, start_label
    from tests.start_projects import promptfoo_data, split

    verdicts = split(20, 16)
    outputs = [*outputs, *(f"answer {i}" for i in range(len(outputs), len(verdicts)))]
    _dump(project / "results.json", promptfoo_data(verdicts, outputs=outputs))
    ws = start_label.prepare(start.find_judge(project), say=lambda line: None)
    return label.shown(start_label.StartSession(ws).state())


def test_a_key_split_by_a_joiner_is_hidden_on_the_marking_page(project, monkeypatch):
    key = "sk-proj-" + "b" * 40
    monkeypatch.setenv("OPENAI_API_KEY", key)
    state = _marking_page_answers(project, [f"Call it with {key[:20]}‍{key[20:]} now."])
    assert "[REDACTED]" in state
    assert key[:20] not in state and key[20:] not in state


def test_a_word_with_a_joiner_keeps_it_on_the_marking_page(project):
    hindi, persian = "क्‍ष", "می‌خواهم"  # each reads wrong without its joiner
    state = _marking_page_answers(project, [f"{hindi} and {persian}"])
    assert hindi in state and persian in state


def test_a_damaged_mlflow_assessment_leaves_out_its_trace(tmp_path, monkeypatch, capsys):
    import sqlite3

    from tests.conftest import build_mlflow_store

    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    root = tmp_path / "proj"
    root.mkdir()
    build_mlflow_store(root)
    db = sqlite3.connect(root / "mlflow.db")
    (trace,) = db.execute("select trace_id from assessments where source_type = 'LLM_JUDGE' "
                          "order by trace_id limit 1").fetchone()
    db.execute("update assessments set value = '1e999' where trace_id = ? and "
               "source_type = 'LLM_JUDGE'", (trace,))
    db.commit()
    db.close()
    monkeypatch.chdir(root)
    capsys.readouterr()
    code, text = run(capsys, "--no-browser", "--metric", "correctness")
    assert_rules(code, text)
    assert f"1 answer in mlflow.db was left out: trace {trace} has a damaged field." in flat(text)


def test_own_format_file_with_a_lone_surrogate_is_refused_plainly(project, capsys):
    path = _own(project, capsys)
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[DAMAGED_ROW] = lines[DAMAGED_ROW].replace('"model_answer": "', '"model_answer": "\\ud800 ')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    code, text = run(capsys, "--no-browser")
    assert_rules(code, text)
    assert code == 2, text
    assert "graded.jsonl holds a character that isn't text" in flat(text), text

"""A records file with one line left out for a damaged tool call said its line twice: "line 1
has a damaged field (line 1: trajectory step 2, ...)". With one line left out, the line is
said once; with several, the reason still says which line it is about."""

import json

from judgekeeper.cli import main
from judgekeeper.records import left_out_note, read_records

BAD_CALL = {"tool": "x", "args": "{}"}  # neither {id, name, arguments} nor OpenAI's shape


def _records(path, bad: set[int], n: int = 40) -> None:
    rows = []
    for i in range(1, n + 1):
        call = BAD_CALL if i in bad else {"id": f"c{i}", "name": "search", "arguments": "{}"}
        rows.append({"target_id": f"run-{i}", "name": "Booked right", "annotator_kind": "LLM",
                     "label": "pass" if i % 2 else "fail", "input": f"Book flight {i}.",
                     "output": f"Booked flight {i}.",
                     "trajectory": [{"role": "user", "content": f"Book flight {i}"},
                                    {"role": "assistant", "content": "Searching.",
                                     "tool_calls": [call]}]})
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_one_damaged_line_is_said_once(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI", "true")
    _records(tmp_path / "results.jsonl", {1})
    main(["results.jsonl", "--no-browser", "--port", "0"])
    main(["--stop"])
    said = " ".join(capsys.readouterr().out.split())
    assert ("1 answer in results.jsonl was left out: line 1 has a damaged field (trajectory "
            "step 2, tool call 1 must be") in said, said
    assert "(line 1:" not in said, said


def test_several_damaged_lines_say_which_one_the_reason_is_about(tmp_path):
    _records(tmp_path / "results.jsonl", {3, 5})
    note = left_out_note(read_records(tmp_path / "results.jsonl", bad_lines_ok=True),
                         "results.jsonl")
    assert note.startswith("2 answers in results.jsonl were left out: line 3 and line 5 have a "
                           "damaged field (line 3: trajectory step 2, tool call 1 must be"), note

"""A DeepEval conversation shown again ("You saw this answer before"): the card showed its
scenario over "(empty answer)", with no turn, so the person marked it blind. It now shows the
turns under their roles, as the first view does. No test calls an AI."""

from __future__ import annotations

import json

from tests.test_mark_page_script import _data, _run

TURNS = [{"role": "user", "content": "I want a refund."},
         {"role": "assistant", "content": "Sure, it is on its way."}]


def test_the_card_shown_again_shows_the_turns():
    item = {"id": "a0", "label": None, "skipped": False, "input": "A customer asks for a refund.",
            "output": "", "turns": TURNS}
    data = _data(2, items=[item, {**item, "id": "a1", "turns": None}])
    got = _run("""
      fetch = function (url, opts) {
        sent.push({url: url, body: JSON.parse(opts.body)});
        return Promise.resolve({ok: true, json: function () { return Promise.resolve({summary: {
          counts: {correct: 1, wrong: 0, skipped: 0}, status: {text: "Keep going.", ready: false},
          again: {id: "a0", input: "A customer asks for a refund.", output: "", slot: 3,
                  first: "pass", turns: TURNS_JSON}}}); }});
      };
      key("ArrowRight"); await settle();
      console.log(JSON.stringify({q: ids["q-text"].textContent, a: ids["a-text"].textContent,
        again: !ids["a-again"].hidden}));""".replace("TURNS_JSON", json.dumps(TURNS)), data=data)
    assert got["again"], got
    assert got["q"] == ("scenarioA customer asks for a refund.userI want a refund."
                        "assistantSure, it is on its way."), got
    assert got["a"] == "(the conversation above is the answer)", got

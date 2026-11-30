"""The marking page's script, run in node against a small stand-in for the browser: marking by
keyboard alone, quick keys and the lock on clicks, held keys and Cmd/Ctrl/Alt keys, skipping and undo,
the welcome box, and no target number.

The stand-in has only what the page uses: elements by id, text, attributes, classes and
listeners; `fetch` records each request and answers as the server does. The tests skip where
node is not installed (CI's runners have it).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from judgekeeper import mark_page

NO_ANSWER = ("Not saved: judgekeeper's marking page isn't answering. To open it again, run "
             "the command at the bottom of this page. Your marks are kept.")  # gone, or no answer

DOM = r"""
var NOW = 1000000; Date.now = function () { return NOW; };
var sent = [], reloads = 0, stored = {}, storageWorks = true;
function El(tag) {
  this.tagName = (tag || "div").toUpperCase(); this.children = []; this.attrs = {};
  this.style = {}; this.hidden = false; this._text = ""; this.listeners = {};
  this.className = ""; this.parentNode = null; this.scrollTop = 0; this.clientHeight = 0;
  this.scrollHeight = 0; this.offsetTop = 0; this.offsetHeight = 0; this.disabled = false;
  var self = this;
  this.classList = {
    add: function (c) { if (!self.classList.contains(c)) { self.className += " " + c; } },
    remove: function (c) { self.className = self.className.split(" ").filter(
      function (x) { return x !== c; }).join(" "); },
    contains: function (c) { return self.className.split(" ").indexOf(c) > -1; },
    toggle: function (c, on) { if (on === undefined) { on = !self.classList.contains(c); }
      if (on) { self.classList.add(c); } else { self.classList.remove(c); } }
  };
}
Object.defineProperty(El.prototype, "textContent", {
  get: function () { return this._text + this.children.map(function (c) {
    return c.textContent; }).join(""); },
  set: function (v) { this._text = String(v); this.children = []; }
});
Object.defineProperty(El.prototype, "innerHTML", {
  get: function () { return this._html || ""; }, set: function (v) { this._html = v; } });
El.prototype.appendChild = function (c) {
  if (c.parentNode) { c.parentNode.removeChild(c); }
  this.children.push(c); c.parentNode = this; return c; };
El.prototype.removeChild = function (c) {
  this.children = this.children.filter(function (x) { return x !== c; }); c.parentNode = null; };
El.prototype.insertBefore = function (c, ref) {
  if (c.parentNode) { c.parentNode.removeChild(c); }
  var i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, c);
  c.parentNode = this; return c; };
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.addEventListener = function (t, f) {
  (this.listeners[t] = this.listeners[t] || []).push(f); };
El.prototype.focus = function () { document.activeElement = this; };
El.prototype.getBoundingClientRect = function () {
  return {top: 0, bottom: 100, left: 0, right: 100}; };
El.prototype.querySelector = function () { return null; };
El.prototype.closest = function (sel) {
  var e = this; while (e && e.tagName !== sel.toUpperCase()) { e = e.parentNode; } return e; };
El.prototype.fire = function (type, extra) {
  if (type === "click" && this.disabled) { return {type: type, defaultPrevented: false}; }  // as a browser
  var e = Object.assign({type: type, target: this, defaultPrevented: false,
    preventDefault: function () { this.defaultPrevented = true; }}, extra || {});
  (this.listeners[type] || []).slice().forEach(function (f) { f(e); });
  return e; };
var ids = {};
var main = new El("main"), section = new El("section");
var document = {
  activeElement: null, documentElement: new El("html"), listeners: {},
  getElementById: function (id) { if (!ids[id]) { ids[id] = new El(); ids[id].id = id; }
    return ids[id]; },
  createElement: function (t) { return new El(t); },
  createTextNode: function (t) { var e = new El("#text"); e._text = String(t); return e; },
  querySelectorAll: function () { return []; },
  addEventListener: function (t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
};
function key(k, extra) {
  var e = Object.assign({key: k, repeat: false, ctrlKey: false, metaKey: false, altKey: false,
    target: document.activeElement || ids["answer-card"], defaultPrevented: false,
    preventDefault: function () { this.defaultPrevented = true; }}, extra || {});
  (document.listeners.keydown || []).forEach(function (f) { f(e); });
  return e;
}
var window = {
  localStorage: {
    getItem: function (k) { if (!storageWorks) { throw new Error("blocked"); }
      return k in stored ? stored[k] : null; },
    setItem: function (k, v) { if (!storageWorks) { throw new Error("blocked"); }
      stored[k] = String(v); }
  },
  matchMedia: function () { return {matches: false, addEventListener: function () {}}; },
  location: {reload: function () { reloads += 1; }, href: ""},
  innerHeight: 800, innerWidth: 1400
};
var counts = {correct: 0, wrong: 0, skipped: 0}, status = {text: "Keep going.", ready: false};
var popped = !!(DATA.status && DATA.status.ready);  // as the server keeps it on disk
function fetch(url, opts) {
  var body = JSON.parse(opts.body);
  sent.push({url: url, body: body});
  if (body.label === "pass") { counts.correct += 1; }
  if (body.label === "fail") { counts.wrong += 1; }
  if (body.deferred) { counts.skipped += 1; }
  return Promise.resolve({ok: true, json: function () {
    var popup = status.ready && !popped;
    popped = popped || popup;
    return Promise.resolve({summary: {counts: Object.assign({}, counts),
      status: Object.assign({}, status), popup: popup}}); }});
}
function settle() { return new Promise(function (r) { setImmediate(r); }); }
function later(ms) { NOW += ms; }
// The result-ready box opens after a pause with no mark (READY_WAIT_MS, real time)
function pause() { return new Promise(function (r) { setTimeout(r, 1300); }); }
// The result opens OPEN_MS (1000, real time) after the last mark, if no Z takes it back
function opened() { return new Promise(function (r) { setTimeout(r, 1100); }); }
// The page's elements, placed as the page has them.
var card = document.getElementById("answer-card");
main.appendChild(section); section.appendChild(card);
card.appendChild(document.getElementById("decide"));
document.getElementById("intro").hidden = true;
document.getElementById("ready").hidden = true;
document.getElementById("keep").hidden = true;
function tags(e) {  // every tag under e, text as "#TEXT"
  return Array.prototype.concat.apply([e.tagName], e.children.map(tags)); }
document.getElementById("data")._text = JSON.stringify(DATA);
"""


def _script() -> str:
    page = mark_page.label_page("support bot", "judgekeeper mark",
                                model="gpt-4.1-mini", tool="promptfoo")
    return re.search(r'<script nonce="__NONCE__">\n(.*?)</script>', page, re.DOTALL)[1] \
        .replace("__TOKEN__", "t0k")


def _data(n: int = 6, **extra) -> dict:
    items = [{"id": f"a{i}", "input": f"Question {i}?", "output": f"Answer {i}.", "label": None,
              "skipped": False} for i in range(n)]
    return {"items": items, "total": n, "start": 0,
            "counts": {"correct": 0, "wrong": 0, "skipped": 0},
            "status": {"text": "Keep going.", "ready": False}, **extra}


def _run(scenario: str, data: dict | None = None, seen_intro: bool = True,
         before: str = "") -> dict:
    """Run the page's script (after `before`), then `scenario` (async JS that ends by printing
    one JSON line). `seen_intro` False: the project has no marks yet, so the server asks for
    the welcome box (state()'s `intro`)."""
    node = shutil.which("node")
    if node is None:
        if os.environ.get("JUDGEKEEPER_NEEDS_NODE"):  # CI installs node: no silent skip there
            pytest.fail("node is missing: the page's script must run here")
        pytest.skip("needs node to run the page's script")
    data = {**(data or _data()), **({} if seen_intro else {"intro": True})}
    code = (f"var DATA = {json.dumps(data)};\n{DOM}\n" + before
            + _script() + "\n(async function () {\n" + scenario + "\n})();")
    with tempfile.TemporaryDirectory() as folder:  # a file: too long for a command line
        script = Path(folder) / "page.js"
        script.write_text(code, encoding="utf-8")
        out = subprocess.run([node, str(script)], check=True, capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_arrow_keys_mark_pass_and_fail_and_the_next_answer_comes():
    got = _run("""
      var before = ids["q-text"].textContent;
      key("ArrowRight"); await settle();
      var after = ids["q-text"].textContent;
      later(400); key("ArrowLeft"); await settle();
      console.log(JSON.stringify({before: before, after: after, now: ids["q-text"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; }),
        url: sent[0].url, focus: document.activeElement === ids["answer-card"]}));""")
    assert got["before"] == "Question 0?" and got["after"] == "Question 1?" and got["now"] == "Question 2?"
    assert got["sent"] == [["a0", "pass"], ["a1", "fail"]]
    assert got["url"] == "/label?token=t0k" and got["focus"]


def test_a_second_key_soon_after_a_saved_mark_marks_the_next_answer():
    got = _run("""
      key("ArrowRight"); await settle();
      later(300); key("ArrowLeft"); await settle();
      console.log(JSON.stringify({sent: sent.map(function (s) { return [s.body.id, s.body.label]; }),
        at: ids["q-text"].textContent}));""")
    assert got == {"sent": [["a0", "pass"], ["a1", "fail"]], "at": "Question 2?"}


def test_two_presses_1_ms_apart_mark_one_answer():
    """The second press comes before anyone could read the next answer: it does nothing, so
    an answer is never marked unseen. A press 250 ms after it shows marks it."""
    got = _run("""
      key("ArrowRight"); await settle();
      later(1); key("ArrowLeft"); await settle();
      later(1); key("s"); await settle();
      var first = [sent.length, ids["q-text"].textContent];
      later(250); key("ArrowLeft"); await settle();
      console.log(JSON.stringify({first: first, at: ids["q-text"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""")
    assert got["first"] == [1, "Question 1?"]
    assert got["sent"] == [["a0", "pass"], ["a1", "fail"]] and got["at"] == "Question 2?"


def test_keys_pressed_while_a_mark_is_saved_never_mark_the_next_answer():
    got = _run("""
      var answer = [], real = fetch;
      fetch = function (url, opts) { var r = real(url, opts);
        return new Promise(function (ok) { answer.push(function () { ok(r); }); }); };
      key("ArrowRight"); key("ArrowLeft"); key("s"); await settle();
      var waiting = [sent.length, ids["q-text"].textContent];
      while (answer.length) { answer.shift()(); for (var n = 0; n < 4; n++) { await settle(); } }
      console.log(JSON.stringify({waiting: waiting, at: ids["q-text"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label || "skip"]; })}));""")
    assert got["waiting"] == [1, "Question 0?"]  # one save at a time
    assert got["sent"] == [["a0", "pass"]]  # the next answer was not on screen yet
    assert got["at"] == "Question 1?"


def test_the_ready_box_covers_no_answer_so_seconds_run_from_when_the_answer_showed():
    """The seconds a mark sends are the time its answer was on screen: the "Your result is
    ready" box sits beside the answer, so its time keeps running while the box is open."""
    got = _run("""
      status = {text: "Ready.", ready: true, headline: "Good enough"};
      key("ArrowRight"); await settle(); await pause();
      var box = !ids["ready"].hidden;
      later(14000); key("Escape"); await settle();
      later(2000); key("ArrowLeft"); await settle();
      console.log(JSON.stringify({box: box, closed: ids["ready"].hidden,
                                  seconds: sent[1].body.seconds}));""")
    assert got == {"box": True, "closed": True, "seconds": 16}


def test_a_double_click_marks_one_answer():
    got = _run("""
      ids["pass"].fire("click"); await settle();
      later(100); ids["pass"].fire("click"); await settle();
      console.log(JSON.stringify({sent: sent.length, at: ids["q-text"].textContent}));""")
    assert got == {"sent": 1, "at": "Question 1?"}


def test_twelve_clicks_0_3_s_apart_mark_twelve_answers_each_the_one_on_screen():
    got = _run("""
      var shown = [];
      for (var n = 0; n < 12; n++) {
        shown.push(ids["q-text"].textContent.replace("Question ", "a").replace("?", ""));
        ids[n % 3 ? "pass" : "fail"].fire("click"); await settle(); later(300);
      }
      console.log(JSON.stringify({shown: shown,
        sent: sent.map(function (s) { return s.body.id; })}));""", data=_data(14))
    assert got["sent"] == [f"a{i}" for i in range(12)] == got["shown"]


def test_the_ready_box_waits_for_a_pause_so_it_takes_no_click_meant_for_an_answer():
    """The result turns ready at the 2nd mark; clicks go on 0.3 s apart and all count. The
    box opens once marking stops for a moment, over the answer then on screen."""
    got = _run("""
      ids["pass"].fire("click"); await settle(); later(300);
      status.first = true; status.ready = true;
      var hidden = [];
      for (var n = 0; n < 6; n++) {
        ids["fail"].fire("click"); await settle(); later(300);
        hidden.push(ids["ready"].hidden);
        await new Promise(function (r) { setTimeout(r, 300); });
      }
      await pause();
      console.log(JSON.stringify({hidden: hidden, sent: sent.length,
        box: !ids["ready"].hidden, at: ids["q-text"].textContent}));""", data=_data(12))
    assert got["hidden"] == [True] * 6 and got["sent"] == 7
    assert got["box"] is True and got["at"] == "Question 7?"


def test_an_undo_during_the_wait_keeps_the_ready_box_shut_until_the_result_is_ready_again():
    """The result turns ready, then an undo in the wait takes it back below ready: the box
    stays shut, and opens once a later mark makes the result ready again."""
    got = _run("""
      ids["pass"].fire("click"); await settle(); later(300);
      status.first = true; status.ready = true;
      ids["fail"].fire("click"); await settle(); later(300);
      status.ready = false;  // the undo takes the result back below ready
      ids["undo"].fire("click"); await settle(); later(300);
      await pause();
      var shut = ids["ready"].hidden;
      status.ready = true;
      ids["fail"].fire("click"); await settle(); later(300);
      await pause();
      console.log(JSON.stringify({shut: shut, box: !ids["ready"].hidden}));""", data=_data(12))
    assert got == {"shut": True, "box": True}


def test_a_held_key_or_one_with_cmd_ctrl_or_alt_does_nothing():
    got = _run("""
      key("ArrowRight", {repeat: true}); later(500);
      key("ArrowRight", {metaKey: true}); later(500);
      key("ArrowLeft", {ctrlKey: true}); later(500);
      key("s", {altKey: true}); await settle();
      console.log(JSON.stringify({sent: sent.length}));""")
    assert got == {"sent": 0}


def test_skip_and_undo_by_key_and_skipped_answers_come_back_at_the_end():
    got = _run("""
      key("s"); await settle(); later(500);
      var skipped = sent[0].body;
      key("z"); await settle(); later(500);
      var undone = sent[1].body;
      var back = ids["q-text"].textContent;
      key("s"); await settle(); later(500);
      for (var i = 0; i < 2; i++) { key("ArrowRight"); await settle(); later(500); }
      var end = [ids["end"].hidden, ids["answer-card"].hidden, ids["again"].hidden,
                 ids["end-note"].hidden, ids["again"].textContent, ids["count"].textContent,
                 window.location.href];
      var title = ids["end-title"].textContent;
      ids["again"].fire("click"); await settle();
      console.log(JSON.stringify({skipped: skipped, undone: undone, back: back, end: end,
        title: title, again: ids["q-text"].textContent}));""", data=_data(3))
    assert got["skipped"] == {"deferred": True, "id": "a0", "seconds": 0, "was": None}
    assert got["undone"] == {"label": None, "deferred": False, "id": "a0", "seconds": 0,
                             "was": None}
    assert got["back"] == "Question 0?"
    # The end card in the answer card's place: the title, one button, no note, no result yet
    assert got["end"] == [False, True, False, True, "Mark it", "2 marked", ""]
    assert got["title"] == ("The only answer left is the one you skipped. Mark it now, or run "
                            "your eval on more questions.")
    assert got["again"] == "Question 0?"


def test_the_end_card_with_more_than_one_skipped_answer_left():
    got = _run("""
      key("s"); await settle(); later(500);
      key("s"); await settle(); later(500);
      key("ArrowRight"); await settle(); later(500);
      console.log(JSON.stringify({title: ids["end-title"].textContent,
        again: ids["again"].textContent}));""", data=_data(3))
    assert got == {"title": ("The only answers left are the 2 you skipped. Mark them now, or run "
                             "your eval on more questions."), "again": "Mark them"}


@pytest.mark.parametrize(("n", "title", "button"), [
    (1, "You skipped one answer. Go back to it, or leave it out.", "Go back to it"),
    (2, "You skipped 2 answers. Go back to them, or leave them out.", "Go back to them"),
])
def test_with_a_result_the_end_card_never_says_to_run_the_eval_for_skipped_answers(n, title,
                                                                                    button):
    """With a coloured result already, only skipped answers left: look again or leave them
    out. "Run your eval on more questions" is for a result that is too early to tell."""
    got = _run(f"""
      popped = true; status = {{text: "Ready.", ready: true, headline: "Good enough"}};
      for (var i = 0; i < {n}; i++) {{ key("s"); await settle(); later(500); }}
      for (var i = {n}; i < 3; i++) {{ key("ArrowRight"); await settle(); later(500); }}
      console.log(JSON.stringify({{title: ids["end-title"].textContent,
        again: ids["again"].hidden, button: ids["again"].textContent}}));""", data=_data(3))
    assert got == {"title": title, "again": False, "button": button}


def test_end_card_focus_and_enter():
    got = _run("""
      key("s"); await settle(); later(500);
      key("ArrowRight"); await settle(); later(500);
      var focus = [document.activeElement === ids["end"],
                   document.activeElement === ids["again"]];
      ids["end"].fire("keydown", {key: "Enter"}); await settle();
      console.log(JSON.stringify({focus: focus, at: ids["q-text"].textContent,
        card: ids["answer-card"].hidden}));""", data=_data(2))
    assert got == {"focus": [True, False], "at": "Question 0?", "card": False}  # no ring on open


def test_with_every_answer_marked_the_end_card_says_so_and_the_result_opens():
    got = _run("""
      for (var i = 0; i < 3; i++) { key("ArrowRight"); await settle(); later(500); }
      await opened();
      console.log(JSON.stringify({end: ids["end"].hidden, card: ids["answer-card"].hidden,
        title: ids["end-title"].textContent, note: ids["end-note"].hidden,
        again: ids["again"].hidden, href: window.location.href}));""", data=_data(3))
    assert got == {"end": False, "card": True, "title": "You marked every answer.",
                   "note": False, "again": True, "href": "/result?token=t0k"}


def test_opened_with_every_answer_marked_a_mark_can_be_changed_from_the_list():
    """`mark` with every answer marked: the page opens on a card that says how to change a
    mark, not on the result; a mark changed from the list keeps that card (the bar links to
    the result), and Z puts back the mark it had."""
    data = _data(3)
    for item in data["items"]:
        item["label"] = "pass"
    data["counts"] = {"correct": 3, "wrong": 0, "skipped": 0}
    got = _run("""
      var opened = {end: ids["end"].hidden, title: ids["end-title"].textContent,
        note: ids["end-note"].textContent, shown: !ids["end-note"].hidden,
        href: window.location.href};
      var link = new El("a"); link.setAttribute("data-k", "2");
      ids["queue"].fire("click", {target: link}); await settle();
      var picked = ids["ans-status"].textContent;
      counts.correct = 2;  // the server's counts: the 3 marks, one of them now changed
      key("ArrowLeft"); await settle(); later(500);
      var changed = {end: ids["end"].hidden, title: ids["end-title"].textContent,
        note: ids["end-note"].textContent, href: window.location.href};
      key("z"); await settle(); later(500);
      var undone = {card: ids["answer-card"].hidden, status: ids["ans-status"].textContent};
      console.log(JSON.stringify({opened: opened, picked: picked, changed: changed,
        undone: undone, sent: sent.map(function (s) { return [s.body.id, s.body.label]; }),
        end: ids["end"].hidden, href: window.location.href}));""", data=data)
    marked_all = {"end": False, "title": "You have marked all 3 answers.",
                  "note": "To change a mark, click it in the list."}
    assert got == {"opened": {**marked_all, "shown": True, "href": ""},
                   "picked": "Marked Pass", "changed": {**marked_all, "href": ""},
                   "undone": {"card": False, "status": "Marked Pass"},
                   "sent": [["a2", "fail"], ["a2", "pass"]],
                   "end": True, "href": ""}


def test_end_card_with_no_result_says_what_comes_next():
    """The server says every answer is marked and a kind is still short (status.done): the end
    card says it in the terminal's words, and no result opens."""
    lines = ["You've marked every answer: 3 Pass, 0 Fail. A result needs at least 15 of each.",
             "Next: run your eval on more questions, then run `judgekeeper --new`."]
    got = _run("""
      status = {text: "x", ready: false, done: DONE};
      for (var i = 0; i < 3; i++) { key("ArrowRight"); await settle(); later(500); }
      console.log(JSON.stringify({end: ids["end"].hidden, title: ids["end-title"].textContent,
        note: ids["end-note"].textContent, shown: !ids["end-note"].hidden,
        again: ids["again"].hidden, href: window.location.href}));""",
        data=_data(3), before=f"var DONE = {json.dumps(lines)};\n")
    assert got == {"end": False, "title": lines[0], "note": lines[1].replace("`", ""),
                   "shown": True,
                   "again": True, "href": ""}


def test_the_end_cards_command_shows_as_code_without_its_backticks():
    lines = ["You've marked every answer: 3 Pass, 0 Fail. A result needs at least 15 of each.",
             ("Next: run your eval on more questions, then run `judgekeeper --new` to mark "
              "the new results. `--new` moves your marks to .judgekeeper/previous-<date>/.")]
    got = _run("""
      status = {text: "x", ready: false, done: DONE};
      for (var i = 0; i < 3; i++) { key("ArrowRight"); await settle(); later(500); }
      console.log(JSON.stringify(ids["end-note"].children.map(function (c) {
        return [c.tagName, c.textContent]; })));""",
        data=_data(3), before=f"var DONE = {json.dumps(lines)};\n")
    assert got == [["#TEXT", "Next: run your eval on more questions, then run "],
                   ["CODE", "judgekeeper --new"],
                   ["#TEXT", " to mark the new results. "],
                   ["CODE", "--new"],
                   ["#TEXT", " moves your marks to .judgekeeper/previous-<date>/."]]


def test_going_back_to_a_marked_answer_says_its_mark():
    data = _data(3)
    data["items"][0]["label"] = "fail"
    data["start"] = 1
    got = _run("""
      var link = new El("a"); link.setAttribute("data-k", "0");
      ids["queue"].fire("click", {target: link}); await settle();
      console.log(JSON.stringify({status: ids["ans-status"].textContent,
        pressed: ids["fail"].getAttribute("aria-pressed")}));""", data=data)
    assert got == {"status": "Marked Fail", "pressed": "true"}


def test_after_a_mark_only_the_mark_word_is_coloured():
    data = _data(4)
    data["items"][0]["label"], data["items"][1]["label"] = "pass", "fail"
    data["items"][2]["skipped"] = True
    data["start"] = 3
    got = _run("""
      function state() { var st = ids["ans-status"];
        return [st.textContent, st.children.map(function (c) { return [c.className,
          c.textContent]; })]; }
      var open = state(), link = new El("a");
      function go(k) { link.setAttribute("data-k", String(k));
        ids["queue"].fire("click", {target: link}); }
      go(2); var skipped = state();
      go(0); var passed = state();
      go(1);
      console.log(JSON.stringify({open: open, skipped: skipped, passed: passed,
        failed: state()}));""", data=data)
    assert got["open"] == ["", []]  # not marked yet: nothing said
    assert got["skipped"] == ["Skipped", []]
    assert got["passed"] == ["Marked Pass", [["", "Marked "], ["said pass", "Pass"]]]
    assert got["failed"] == ["Marked Fail", [["", "Marked "], ["said fail", "Fail"]]]


def test_the_bar_follows_the_marks_toward_a_result_and_the_count_the_marks():
    got = _run("""
      var start = [ids["progress"].getAttribute("aria-valuenow"),
                   ids["progress"].getAttribute("aria-valuetext"), ids["count"].textContent];
      key("ArrowRight"); await settle(); later(500);
      key("s"); await settle(); later(500);
      var two = [ids["progress"].getAttribute("aria-valuenow"),
                 ids["progress"].getAttribute("aria-valuetext"), ids["see"].hidden,
                 ids["count"].textContent];
      status.first = true;
      key("ArrowLeft"); await settle(); later(500);
      var first = [ids["progress"].getAttribute("aria-valuenow"), ids["see"].hidden,
                   ids["see"].textContent];
      status.ready = true;
      key("ArrowLeft"); await settle();
      console.log(JSON.stringify({start: start, two: two, first: first,
        ready: [ids["progress"].getAttribute("aria-valuenow"), ids["see"].hidden,
                ids["count"].textContent, ids["see"].textContent],
        texts: [ids["q-text"].textContent, ids["ans-status"].textContent]}));""")
    assert got["start"] == ["0", "0 answers looked at", "0 marked"]
    share = round(1 / (2 * mark_page.ROUGH) * 100)  # one Pass; the skip counts for nothing
    assert got["two"] == [str(share), "2 answers looked at", True, "1 marked"]
    assert got["first"] == ["100", False, "See the numbers so far"]  # too early: no "ready"
    assert got["ready"] == ["100", False, "3 marked", "See your result"]
    assert got["texts"] == ["Question 4?", ""]  # not marked yet: no words


def test_the_undo_button_undoes_like_the_key():
    got = _run("""
      key("ArrowRight"); await settle(); later(500);
      ids["undo"].fire("click"); await settle();
      console.log(JSON.stringify({sent: sent.map(function (s) { return s.body.label; }),
        at: ids["q-text"].textContent}));""")
    assert got == {"sent": ["pass", None], "at": "Question 0?"}


def test_the_welcome_box_opens_once_and_keys_wait_until_it_is_closed():
    got = _run("""
      var open = !ids["intro"].hidden, focused = document.activeElement === ids["intro-box"];
      inert = ids["app"].getAttribute("inert");
      key("ArrowRight"); await settle();
      var whileOpen = sent.length;
      ids["intro-box"].fire("keydown", {key: "Enter"});
      later(500); key("ArrowRight"); await settle();
      console.log(JSON.stringify({open: open, focused: focused, whileOpen: whileOpen,
        closed: ids["intro"].hidden, stored: Object.keys(stored).length,
        after: sent.length, button: document.activeElement === ids["intro-ok"],
        inert: [inert, ids["app"].getAttribute("inert")]}));""",
               seen_intro=False, before="var inert = null;\n")
    assert got == {"open": True, "focused": True, "whileOpen": 0, "closed": True, "stored": 0,
                   "after": 1, "button": False,  # the box, not its button: no ring on open
                   "inert": ["", None]}  # the page behind: inert while the box is open


def test_the_first_answer_takes_no_key_in_the_first_250_ms_after_the_box_closes():
    got = _run("""
      ids["intro-box"].fire("keydown", {key: "Enter"});
      key("ArrowRight"); await settle();
      var at_once = sent.length;
      later(100); key("ArrowRight"); await settle();
      var soon = sent.length;
      later(250); key("ArrowRight"); await settle();
      console.log(JSON.stringify({at_once: at_once, soon: soon,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
               seen_intro=False)
    assert got == {"at_once": 0, "soon": 0, "sent": [["a0", "pass"]]}


def test_the_welcome_box_keeps_tab_on_its_button_and_esc_starts_too():
    got = _run("""
      var tab = ids["intro-box"].fire("keydown", {key: "Tab"});
      var onButton = document.activeElement === ids["intro-ok"];
      ids["intro-box"].fire("keydown", {key: "Escape"});
      console.log(JSON.stringify({kept: tab.defaultPrevented, onButton: onButton,
        closed: ids["intro"].hidden}));""", seen_intro=False)
    assert got == {"kept": True, "onButton": True, "closed": True}


def test_no_welcome_box_when_every_answer_is_marked():
    """A page the server asks the box on, with every answer marked: no "Start marking" box
    over "You have marked all N answers"; it still shows once answers are left."""
    data = _data(3)
    for item in data["items"]:
        item["label"] = "pass"
    data["counts"] = {"correct": 3, "wrong": 0, "skipped": 0}
    got = _run("""
      console.log(JSON.stringify({box: !ids["intro"].hidden, end: !ids["end"].hidden,
        title: ids["end-title"].textContent, inert: document.getElementById("app").getAttribute("inert") !== null,
        stored: Object.keys(stored).length}));""", data=data, seen_intro=False)
    assert got == {"box": False, "end": True, "title": "You have marked all 3 answers.",
                   "inert": False, "stored": 0}
    got = _run('console.log(JSON.stringify({box: !ids["intro"].hidden}));', seen_intro=False)
    assert got == {"box": True}


def test_a_blocked_storage_still_shows_the_page_and_the_box():
    got = _run("""
      console.log(JSON.stringify({open: !ids["intro"].hidden,
        shown: ids["q-text"].textContent}));""", seen_intro=False,
               before="storageWorks = false;\n")
    assert got == {"open": True, "shown": "Question 0?"}


def test_a_failed_save_says_so_and_keeps_the_answer():
    got = _run("""
      fetch = function () { return Promise.resolve({ok: false, json: function () {
        return Promise.resolve({error: "no space left"}); }}); };
      key("ArrowRight"); await settle(); await settle();
      console.log(JSON.stringify({status: ids["status"].textContent,
        at: ids["q-text"].textContent}));""")
    assert got == {"status": "Not saved: no space left", "at": "Question 0?"}


def test_a_save_with_no_answer_in_10_seconds_says_so_and_can_be_tried_again():
    got = _run("""
      var hung = fetch;
      fetch = function (url, opts) { return new Promise(function (ok, no) {
        opts.signal.addEventListener("abort", function () { no(new Error("aborted")); }); }); };
      key("ArrowRight"); await settle();
      var waiting = document.getElementById("status").textContent;
      timers.forEach(function (t) { t.f(); }); await settle(); await settle();
      var said = ids["status"].textContent, at = ids["q-text"].textContent;
      fetch = hung; later(500); key("ArrowRight"); await settle(); await settle();
      console.log(JSON.stringify({waiting: waiting, said: said, at: at,
        ms: timers.map(function (t) { return t.ms; }), then: sent.length}));""",
               before="""
      var timers = [], soon = setTimeout;
      setTimeout = function (f, ms) {
        if (ms >= 5000) { timers.push({f: f, ms: ms}); return 0; } return soon(f, ms); };
      """)
    assert got["waiting"] == ""
    assert got["said"] == NO_ANSWER
    assert got["at"] == "Question 0?" and got["then"] == 1  # tried again: saved
    assert got["ms"] == [10000, 10000]  # one wait per save


def _phone(width: int, still: bool = False) -> str:
    """A window `width` px wide (reduced motion when `still`); the scrolls of the bar above the
    card are kept."""
    return f"""
      window.innerWidth = {width};
      window.matchMedia = function (q) {{
        var m = /max-width: (\\d+)px/.exec(q);
        return {{matches: m ? window.innerWidth <= +m[1]
                         : q.indexOf("reduce") > -1 && {json.dumps(still)},
                addEventListener: function () {{}}}};
      }};
      var scrolled = [];
      El.prototype.scrollIntoView = function (o) {{
        if (this === ids["progress-box"]) {{ scrolled.push(o); }} }};
    """


_PICK = """
      scrolled.length = 0;
      var link = new El("a"); link.setAttribute("data-k", "4");
      ids["queue"].fire("click", {target: link}); await settle();
      console.log(JSON.stringify({at: ids["q-text"].textContent, scrolled: scrolled}));"""


def test_on_a_phone_an_answer_picked_from_the_list_scrolls_into_view():
    """At 390px the list sits below the card: the card picked comes into view, smoothly, with
    the bar, its link and its line above it."""
    got = _run(_PICK, before=_phone(390))
    assert got == {"at": "Question 4?", "scrolled": [{"behavior": "smooth", "block": "start"}]}


def test_on_a_phone_with_reduced_motion_the_card_comes_at_once():
    got = _run(_PICK, before=_phone(390, still=True))
    assert got["scrolled"] == [{"behavior": "auto", "block": "start"}]


def test_on_a_wide_screen_the_card_does_not_scroll():
    """Next to the list, the card is already in view: focus moves without a scroll."""
    got = _run(_PICK, before=_phone(1400))
    assert got == {"at": "Question 4?", "scrolled": []}


# The input shows once -------------------------------------------------------------------------

SHOWN = """
  function parts(e) { return e.children.filter(function (c) { return c.tagName !== "#TEXT"; })
    .map(function (c) { return [c.className, c.textContent]; }); }
  var side = ids["queue"].children[0].children[0].children.filter(function (c) {
    return c.className === "q"; })[0];
  console.log(JSON.stringify({heading: ids["q-label"].textContent, hidden: ids["q-row"].hidden,
    labelHidden: ids["q-label"].hidden,
    text: ids["q-text"].textContent, parts: parts(ids["q-text"]),
    answer: ids["a-text"].textContent, side: side.textContent}));"""


def _input(value, output: str) -> dict:
    data = _data(1)
    data["items"][0].update(input=value, output=output)
    return data


def test_a_part_that_is_the_answer_is_left_out_and_one_part_shows_as_plain_text():
    got = _run(SHOWN, data=_input([["question", "Q"], ["answer", " A "]], "A"))
    assert got["heading"] == "Question" and got["hidden"] is False
    assert got["text"] == "Q" and got["parts"] == [] and got["answer"] == "A"
    assert got["side"] == "Q"


def test_two_parts_left_show_with_their_names_and_no_label_above_them():
    got = _run(SHOWN, data=_input([["question", "Q"], ["context", "C"]], "X"))
    assert got["labelHidden"] is True and got["hidden"] is False  # no stacked labels
    assert got["parts"] == [["field-name", "question"], ["field", "Q"],
                            ["field-name", "context"], ["field", "C"]]
    assert got["side"] == "Q"


def test_an_input_that_is_only_the_answer_hides_the_question_row():
    got = _run(SHOWN, data=_input([["answer", "A"]], "A"))
    assert got["hidden"] is True and got["text"] == "" and got["answer"] == "A"
    assert got["side"] == ""


def test_a_plain_text_input_is_unchanged():
    got = _run(SHOWN, data=_input("Is it A?\nSecond line", "A"))
    assert got["heading"] == "Question" and got["hidden"] is False
    assert got["text"] == "Is it A?\nSecond line" and got["side"] == "Is it A?"


def test_the_next_answer_sets_the_heading_and_row_again():
    data = _data(2)
    data["items"][0].update(input=[["answer", "A"]], output="A")
    data["items"][1].update(input=[["question", "Q"], ["context", "C"]], output="X")
    got = _run("""
      key("ArrowRight"); await settle();
      console.log(JSON.stringify({label: ids["q-label"].hidden,
        hidden: ids["q-row"].hidden}));""", data=data)
    assert got == {"label": True, "hidden": False}


def test_a_repeat_graded_differently_says_its_run_and_nothing_else():
    """An answer the LLM-as-a-judge graded more than once, with different grades: its card
    says which run it is in one short line, never the grade; other cards say nothing."""
    data = _data(2)
    data["items"][0]["run"] = [2, 3]
    got = _run("""
      var first = [ids["a-run"].textContent, ids["a-run"].hidden];
      key("ArrowRight"); await settle();
      console.log(JSON.stringify({first: first,
        second: [ids["a-run"].textContent, ids["a-run"].hidden]}));""", data=data)
    assert got == {"first": ["Run 2 of 3: graded differently", False], "second": ["", True]}


AGAIN_LINE = "You saw this answer before. Mark it as you see it now."


def test_a_marked_answer_shown_again_says_so_on_its_card_and_no_other_card_does():
    """A repeat waiting when the page opened, and one the server offers after a mark: each
    card shows the line that the answer was seen before (its words are in the page, below);
    the cards around them hide it. Its mark is still sent with its slot, as a repeat."""
    data = _data(3, start=1)
    data["items"][0]["label"] = "pass"
    data["items"].insert(1, {"id": "a0", "input": "Question 0?", "output": "Answer 0.",
                             "label": None, "skipped": False, "again": 4})
    data["total"] = 4
    got = _run("""
      var real = fetch;
      fetch = function (url, opts) {
        return real(url, opts).then(function (r) {
          var body = JSON.parse(opts.body);
          if (body.id === "a1" && body.again === undefined) {
            return r.json().then(function (b) {
              b.summary.again = {id: "a1", slot: 7, input: "Question 1?", output: "Answer 1."};
              return {ok: true, json: function () { return Promise.resolve(b); }};
            });
          }
          return r;
        });
      };
      function line() { return [ids["q-text"].textContent, ids["a-again"].hidden]; }
      var seen = [line()];
      key("ArrowRight"); await settle(); seen.push(line());
      later(400); key("ArrowLeft"); await settle(); seen.push(line());
      later(400); key("ArrowRight"); await settle(); seen.push(line());
      console.log(JSON.stringify({seen: seen,
        sent: sent.map(function (s) { return [s.body.id, s.body.again]; })}));""", data=data)
    assert got["seen"] == [["Question 0?", False], ["Question 1?", True],
                                            ["Question 1?", False], ["Question 2?", True]]
    assert got["sent"] == [["a0", 4], ["a1", None], ["a1", 7]]


def test_the_seen_before_line_is_on_the_page_hidden_above_the_answer():
    page = mark_page.label_page("support bot", "judgekeeper mark")
    row = page.split('<div class="row row-a">', 1)[1].split("</div></div>", 1)[0]
    line = f'<p class="again-note" id="a-again" hidden>{AGAIN_LINE}</p>'
    assert line in row and row.index(line) < row.index('id="a-text"')


def test_the_run_line_is_on_the_page_hidden_until_an_answer_has_one():
    page = mark_page.label_page("support bot", "judgekeeper mark")
    assert '<p class="run" id="a-run" hidden></p>' in page


def _bar(counts: dict, ready: bool = False, first: bool | None = None) -> list:
    """[the bar's value, whether the line under it is hidden, that line]: `first`, the first
    numbers are in (with `ready`, a coloured verdict, too)."""
    first = ready if first is None else first
    return _run("""
      console.log(JSON.stringify([ids["progress"].getAttribute("aria-valuenow"),
                                  ids["keep"].hidden, ids["keep"].textContent]));""",
                data=_data(60, counts=counts,  # enough answers for a first result
                           status={"text": "x", "first": first, "ready": ready}))


def test_the_bar_counts_pass_and_fail_each_up_to_the_rough_number_and_never_fills_before_ready():
    rough = mark_page.ROUGH
    assert rough == 15
    assert _bar({"correct": 0, "wrong": 0, "skipped": 0})[0] == "0"
    assert _bar({"correct": 15, "wrong": 0, "skipped": 0})[0] == "50"
    assert _bar({"correct": 40, "wrong": 0, "skipped": 0})[0] == "50"  # more of one kind: no more
    assert _bar({"correct": 20, "wrong": 3, "skipped": 0})[0] == "60"
    assert _bar({"correct": 0, "wrong": 0, "skipped": 40})[0] == "0"  # skipped: nothing
    assert _bar({"correct": 15, "wrong": 15, "skipped": 0})[0] == "90"  # no numbers: not full
    assert _bar({"correct": 15, "wrong": 15, "skipped": 0}, first=True)[0] == "100"
    assert _bar({"correct": 15, "wrong": 15, "skipped": 0}, ready=True)[0] == "100"


def test_the_calm_line_shows_once_enough_are_looked_at_and_no_result_yet():
    first = mark_page.FIRST
    assert _bar({"correct": 5, "wrong": 5, "skipped": 0})[1] is True
    assert _bar({"correct": first, "wrong": 0, "skipped": 0})[1] is False
    assert _bar({"correct": 10, "wrong": 10, "skipped": first - 20})[1] is False  # skips look too
    assert _bar({"correct": first, "wrong": 0, "skipped": 0}, ready=True)[1] is True
    keep = "Keep going: your result appears once there are enough Pass and Fail marks."
    assert _bar({"correct": first, "wrong": 0, "skipped": 0})[2] == keep
    # the first numbers, too early to tell: the line says so, even before FIRST looked at
    shown = _bar({"correct": 15, "wrong": 15, "skipped": 0}, first=True)
    assert shown[1] is False
    assert shown[2] == "Your first numbers are in. Too early to tell: keep marking."
    page = mark_page.label_page(None)
    assert ('<p class="keep" id="keep" hidden>Keep going: your result appears once there are '
            "enough Pass and Fail marks.</p>") in page


def test_a_card_shown_again_still_lets_the_bar_say_only_a_skipped_answer_is_left():
    """An answer shown again adds a card, never an answer: with every other answer marked and
    one skipped, the line under the bar says what the end card says."""
    data = _data(60, counts={"correct": 30, "wrong": 29, "skipped": 1},
                 status={"text": "x", "first": False, "ready": False})
    for i, it in enumerate(data["items"]):
        it.update({"label": "pass" if i % 2 else "fail"} if i else {"skipped": True})
    data["items"].insert(1, {"id": "a5", "input": "Question 5?", "output": "Answer 5.",
                             "label": None, "skipped": False, "again": 0})
    data["total"], data["start"] = 61, 1
    got = _run("""
      console.log(JSON.stringify([ids["keep"].hidden, ids["keep"].textContent]));""",
               data=data)
    assert got == [False, ("The only answer left is the one you skipped. Mark it now, or run "
                           "your eval on more questions.")]


def _open_box() -> str:
    """Marks until the result turns ready, then the pause: the box is open over card 2."""
    return """
      key("ArrowRight"); await settle();
      status.first = true; status.ready = true; later(500);
      key("ArrowLeft"); await settle(); await pause(); later(1300);  // the page's clock too
      var opened = !ids["ready"].hidden, at = ids["q-text"].textContent;
    """


def test_the_ready_box_comes_once_takes_no_focus_and_leaves_the_page_working():
    title = re.search(r'<h2 id="ready-title">(.*?)</h2>', mark_page.label_page(None))[1]
    got = _run("""
      var before = ids["ready"].hidden;
      status.headline = "Your LLM-as-a-judge needs work.";  // still sent; the box never shows it
    """ + _open_box() + """
      await new Promise(function (r) { setTimeout(r, 200); });  // the status line, a moment later
      console.log(JSON.stringify({before: before, opened: opened, at: at,
        inert: document.getElementById("app").getAttribute("inert"),
        focus: document.activeElement === ids["answer-card"],
        href: ids["ready-see"].getAttribute("href"), sent: sent.length,
        words: document.getElementById("ready-box").textContent.indexOf("needs work"),
        heard: ids["done"].textContent}));""",
               before=f'document.getElementById("ready-title")._text = {json.dumps(title)};\n')
    assert got == {"before": True, "opened": True, "at": "Question 2?", "inert": None,
                   "focus": True,  # focus stays on the card: the box is not modal
                   "href": "/result?token=t0k", "sent": 2, "words": -1,
                   "heard": "Your result is ready."}  # the status line says so


@pytest.mark.parametrize("press", ['ids["pass"].fire("click")', 'key("ArrowRight")',
                                   'ids["fail"].fire("click")', 'key("ArrowLeft")'])
def test_with_the_ready_box_open_pass_or_fail_marks_the_card_on_screen_and_closes_it(press):
    """The click or key that comes as the box opens marks the card on screen, once."""
    got = _run(_open_box() + press + """; await settle();
      var after = [ids["ready"].hidden, sent.length, sent[2].body.id, ids["q-text"].textContent,
                   document.activeElement === ids["answer-card"]];
      later(500); key("ArrowRight"); await settle(); await pause();
      console.log(JSON.stringify({opened: opened, at: at, after: after,
        again: ids["ready"].hidden, sent: sent.length}));""")
    assert got["opened"] is True and got["at"] == "Question 2?"
    assert got["after"] == [True, 3, "a2", "Question 3?", True]
    assert got["again"] is True and got["sent"] == 4  # never again this round


@pytest.mark.parametrize("press", ['ids["skip"].fire("click")', 'key("s")',
                                   'ids["undo"].fire("click")', 'key("z")'])
def test_with_the_ready_box_open_skip_or_undo_works_and_closes_it(press):
    got = _run(_open_box() + press + """; await settle();
      console.log(JSON.stringify({opened: opened, closed: ids["ready"].hidden,
        sent: sent.length, last: sent[2].body}));""")
    assert got["opened"] is True and got["closed"] is True and got["sent"] == 3
    assert got["last"].get("deferred") is True or got["last"]["id"] == "a1"


def test_the_ready_box_does_not_open_again_after_an_undo_and_a_new_mark():
    """Undo takes the result back below ready and a new mark makes it ready again: the box
    came once this round, so it stays shut."""
    got = _run(_open_box() + """
      status.ready = false; key("z"); await settle();
      var shut = ids["ready"].hidden;
      status.ready = true; later(500); key("ArrowLeft"); await settle(); await pause();
      console.log(JSON.stringify({opened: opened, shut: shut, again: ids["ready"].hidden,
        sent: sent.length}));""")
    assert got == {"opened": True, "shut": True, "again": True, "sent": 4}


def test_when_the_ready_box_opens_the_shorter_list_keeps_the_current_answer_in_view():
    """The box takes the bottom of the list's column: the list scrolls so the answer being
    marked stays in view, as it does after each mark."""
    got = _run("""
      var list = ids["queue"], now = new El("a");
      now.offsetTop = 500; now.offsetHeight = 52;
      list.querySelector = function () { return now; };
      list.clientHeight = 728;
      var box = ids["ready"], shut = true;
      Object.defineProperty(box, "hidden", {get: function () { return shut; },
        set: function (v) { shut = v; list.clientHeight = v ? 728 : 458; }});
    """ + _open_box() + """
      var top = list.scrollTop;
      console.log(JSON.stringify({opened: opened, inView: now.offsetTop >= top &&
        now.offsetTop + now.offsetHeight <= top + list.clientHeight, top: top}));""")
    assert got["opened"] is True and got["inView"] is True and got["top"] > 0


def test_esc_closes_the_ready_box_from_the_card_and_keep_marking_does_too():
    got = _run(_open_box() + """
      var tab = key("Tab");  // not kept inside the box: it is not modal
      key("Escape");
      var esc = [ids["ready"].hidden, sent.length, document.activeElement === ids["answer-card"]];
      console.log(JSON.stringify({opened: opened, tab: tab.defaultPrevented, esc: esc}));""")
    assert got == {"opened": True, "tab": False, "esc": [True, 2, True]}
    got = _run(_open_box() + """
      ids["ready-keep"].fire("click");
      console.log(JSON.stringify({opened: opened, closed: ids["ready"].hidden,
        focus: document.activeElement === ids["answer-card"], sent: sent.length}));""")
    assert got == {"opened": True, "closed": True, "focus": True, "sent": 2}


def test_the_ready_box_does_not_come_when_the_page_opens_already_ready():
    got = _run("""
      key("ArrowRight"); await settle();
      console.log(JSON.stringify({hidden: ids["ready"].hidden}));""",
               data=_data(counts={"correct": 15, "wrong": 15, "skipped": 0},
                          status={"text": "x", "ready": True}),
               before="status.ready = true;\n")
    assert got == {"hidden": True}


def test_the_ready_box_sits_under_the_answer_list_and_keeps_its_words():
    """No layer over the page: the box is the last part of the answer list's column, which
    gets shorter while it shows, so it covers neither the answer nor Pass and Fail."""
    page = mark_page.label_page(None)
    side = page[page.index('<nav class="side"'):page.index("</nav>")]
    box = side[side.index('<div class="ready" id="ready" hidden>'):]
    assert side.index('id="queue"') < side.index('id="ready"')
    assert '<div class="scrim" id="ready"' not in page and "aria-modal" not in box
    assert 'class="intro" id="ready-box" role="region" aria-labelledby="ready-title"' in box
    assert "judgekeeper" in box and 'class="brand"' in box  # the logo
    assert '<h2 id="ready-title">Your result is ready.</h2>' in box
    assert "ready-note" not in box and 'class="note"' not in box  # no verdict line: the page has it
    assert '<a class="go" id="ready-see" href="#">See your result</a>' in box
    assert 'id="ready-keep">Keep marking</button>' in box
    rules = re.findall(r"^([^{}\n]*\.ready\b[^{}]*)\{([^}]*)\}", mark_page.STYLE, re.MULTILINE)
    assert rules and not any("fixed" in body or "absolute" in body for _, body in rules)
    assert "flex: none" in {sel.strip(): body for sel, body in rules}[".ready"]


def test_bold_and_bullets_in_an_answer_are_built_without_innerhtml_and_all_else_is_text():
    answer = ("**<img src=x onerror=alert(1)>** and <script>alert(1)</script>\n"
              "- <b>x</b>\n- **two** items\n**unclosed and * a star\nlast line")
    got = _run("""
      var a = ids["a-text"];
      console.log(JSON.stringify({tags: tags(a), text: a.textContent, html: a.innerHTML,
        strong: a.children.filter(function (c) { return c.tagName === "STRONG"; })
          .map(function (c) { return c.textContent; })}));""",
               data=_data(1, items=[{"id": "a0", "input": "Q?", "output": answer, "label": None,
                                      "skipped": False}]))
    assert set(got["tags"]) <= {"DIV", "#TEXT", "STRONG", "UL", "LI"}, got["tags"]
    assert got["html"] == ""
    assert "<script>alert(1)</script>" in got["text"] and "<b>x</b>" in got["text"]
    assert "**unclosed and * a star" in got["text"]  # an unclosed ** stays as stars
    assert got["strong"] == ["<img src=x onerror=alert(1)>"]
    assert got["tags"].count("LI") == 2 and got["tags"].count("UL") == 1


def test_bold_and_bullets_work_in_a_question_and_in_its_named_parts():
    got = _run("""
      var q = ids["q-text"];
      console.log(JSON.stringify({tags: tags(q), text: q.textContent}));""",
               data=_data(1, items=[{"id": "a0", "output": "A.", "label": None, "skipped": False,
                                      "input": [["Topic", "**Pass** if <i>kind</i>"],
                                                ["Rules", "- one\n- two"]]}]))
    assert set(got["tags"]) <= {"DIV", "SPAN", "#TEXT", "STRONG", "UL", "LI"}, got["tags"]
    assert got["tags"].count("STRONG") == 1 and got["tags"].count("LI") == 2
    assert "<i>kind</i>" in got["text"] and "**" not in got["text"]


def test_a_verdict_that_goes_back_to_too_early_changes_the_link_and_never_reopens_the_box():
    got = _run("""
      status.first = true; status.ready = true; status.headline = "x"; later(500);
      key("ArrowRight"); await settle(); await pause();
      var opened = !ids["ready"].hidden;
      key("Escape");
      status.ready = false; status.headline = null; later(500);
      key("ArrowRight"); await settle();
      var back = [ids["see"].textContent, ids["keep"].hidden, ids["keep"].textContent];
      status.ready = true; status.headline = "x"; later(500);
      key("ArrowRight"); await settle(); await pause();
      console.log(JSON.stringify({opened: opened, back: back, box: ids["ready"].hidden,
                                  link: ids["see"].textContent}));""")
    assert got["opened"] is True
    assert got["back"] == ["See the numbers so far", False,
                           "Your first numbers are in. Too early to tell: keep marking."]
    assert got["box"] is True  # once only
    assert got["link"] == "See your result"


# A page left open while marks are imported -----------------------------------------------------

STALE = """
  var stateAsked = 0;
  function answer(summary) { return Promise.resolve({ok: true, json: function () {
    return Promise.resolve({summary: summary}); }}); }
  fetch = function (url, opts) {
    if (url.indexOf("/state") === 0) {
      stateAsked += 1;
      var items = DATA.items.map(function (it, k) {  // a1 and a2 came in from the import
        return Object.assign({}, it, {label: k === 0 ? "pass" : (k < 3 ? "fail" : null)}); });
      return Promise.resolve({ok: true, json: function () { return Promise.resolve(
        {items: items, total: items.length, start: 3, version: "v3",
         counts: {correct: 1, wrong: 2, skipped: 0}, status: {text: "Keep going.", ready: false}});
      }});
    }
    var body = JSON.parse(opts.body); sent.push({url: url, body: body});
    return answer({counts: {correct: 1, wrong: 2, skipped: 0}, version: "v3",
                   before: BEFORE, status: {text: "Keep going.", ready: false}});
  };
"""


def test_an_answer_opened_from_the_list_has_no_word_from_the_mark_before():
    """"Marked Fail." is said after a mark, for a screen reader. Open another answer from the
    list and it is gone: it was about the answer before, not this one."""
    got = _run("""
      function wait(ms) { return new Promise(function (r) { realTimeout(r, ms); }); }
      key("ArrowLeft"); await settle(); await wait(250);
      var after = ids["done"].textContent;
      var link = new El("a"); link.setAttribute("data-k", "3");
      ids["queue"].fire("click", {target: link}); await settle(); await wait(250);
      console.log(JSON.stringify({after: after, opened: ids["done"].textContent,
        at: ids["q-text"].textContent}));""", before="var realTimeout = setTimeout;\n")
    assert got == {"after": "Marked Fail.", "opened": "", "at": "Question 3?"}


def test_a_page_whose_marks_changed_takes_the_new_list_before_the_next_answer():
    got = _run("var BEFORE = 'v2';" + STALE + """
      key("ArrowRight"); for (var n = 0; n < 6; n++) { await settle(); }
      console.log(JSON.stringify({at: ids["q-text"].textContent, stateAsked: stateAsked,
        reloads: reloads, heard: ids["done"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
               _data(version="v1"))
    assert got["sent"] == [["a0", "pass"]] and got["stateAsked"] == 1
    assert got["at"] == "Question 3?"  # not a1, which the import marked
    assert got["reloads"] == 0


def test_a_page_whose_marks_did_not_change_goes_on_as_before():
    got = _run("var BEFORE = 'v1';" + STALE + """
      key("ArrowRight"); for (var n = 0; n < 6; n++) { await settle(); }
      later(400); key("ArrowLeft"); for (var n = 0; n < 6; n++) { await settle(); }
      console.log(JSON.stringify({at: ids["q-text"].textContent, stateAsked: stateAsked}));""",
               _data(version="v1"))
    # the first mark's version before is the page's; the second's (still "v1") is not the
    # "v3" the first answer gave, so it takes the list again
    assert got == {"at": "Question 3?", "stateAsked": 1}


def test_a_server_that_says_no_version_never_makes_the_page_ask_again():
    got = _run("""
      key("ArrowRight"); await settle();
      console.log(JSON.stringify({at: ids["q-text"].textContent, reloads: reloads}));""")
    assert got == {"at": "Question 1?", "reloads": 0}


def test_z_on_a_first_mark_still_takes_it_back_and_on_a_changed_one_puts_the_old_back():
    got = _run("""
      key("ArrowRight"); await settle(); later(500);  // a0: Pass, a first mark
      key("z"); await settle(); later(500);           // taken back: a0 unmarked
      var first = ids["ans-status"].textContent;
      key("ArrowRight"); await settle(); later(500);  // a0: Pass again, a1 shows
      var link = new El("a"); link.setAttribute("data-k", "0");
      ids["queue"].fire("click", {target: link}); await settle();
      key("ArrowLeft"); await settle(); later(500);   // a0 changed to Fail
      key("z"); await settle(); later(500);           // back to Pass
      console.log(JSON.stringify({first: first, now: ids["ans-status"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
        data=_data(3))
    assert got == {"first": "", "now": "Marked Pass",
                   "sent": [["a0", "pass"], ["a0", None], ["a0", "pass"], ["a0", "fail"],
                            ["a0", "pass"]]}


def test_marks_that_wait_fill_no_bar_and_the_page_says_so_once():
    """Marks on answers the new LLM-as-a-judge never graded count for nothing in the bar; the
    line under it says how many wait and how to count them, with the command as code."""
    line = ("20 of your marks wait: your new LLM-as-a-judge has no Pass or Fail grade on those "
            "answers yet. To count them, grade all your answers with your new LLM-as-a-judge, "
            "then run `judgekeeper check <new results file>`.")
    counts = {"correct": 15, "wrong": 15, "skipped": 0, "toward": {"correct": 15, "wrong": 0}}
    got = _run("""
      var w = ids["waiting"];
      console.log(JSON.stringify([ids["progress"].getAttribute("aria-valuenow"), w.hidden,
        w.textContent, tags(w).filter(function (t) { return t === "CODE"; }).length]));""",
               data=_data(counts=counts, status={"text": "x", "first": False, "ready": False,
                                                 "waiting": line}))
    assert got == ["50", False, line.replace("`", ""), 1]
    got = _run('console.log(JSON.stringify([ids["waiting"].hidden]));',
               data=_data(counts={"correct": 1, "wrong": 1, "skipped": 0},
                          status={"text": "x", "first": False, "ready": False}))
    assert got == [True]


def test_with_only_marks_that_wait_left_the_page_never_says_keep_marking():
    """No answer the new LLM-as-a-judge graded is left to mark (status.only_wait): no mark can
    move the result, so the line under the bar is gone; the wait line is the step."""
    counts = {"correct": 20, "wrong": 20, "skipped": 0, "toward": {"correct": 15, "wrong": 15}}
    keep = 'console.log(JSON.stringify([ids["keep"].hidden, ids["waiting"].hidden]));'
    status = {"text": "x", "first": True, "ready": False, "waiting": "20 of your marks wait."}
    assert _run(keep, data=_data(counts=counts, status=status)) == [False, False]
    assert _run(keep, data=_data(counts=counts, status={**status, "only_wait": True})) == [
        True, False]


def test_a_saved_mark_keeps_the_list_rows_so_a_click_is_never_lost():
    """The answers list is updated in place after each save (each row's link kept, only its
    text, icon and state changed): a click pressed on a row while a mark is saved lands on the
    same row when it is let go, and opens it."""
    got = _run("""
      function rows() { return ids["queue"].children.map(function (li) {
        return li.children[0]; }); }
      function state(a) { return [a.getAttribute("aria-current"),
        a.children[a.children.length - 1].textContent, a.children[2].innerHTML]; }
      var before = rows(), icon = state(before[0])[2];
      key("ArrowRight"); await settle();  // saved: the list is drawn again
      var after = rows();
      var same = before.length === after.length && before.every(function (a, i) {
        return a === after[i]; });
      var states = [state(after[0]), state(after[1])];
      ids["queue"].fire("click", {target: before[3].children[1]}); await settle();
      console.log(JSON.stringify({same: same, n: after.length, states: states,
        iconChanged: states[0][2] !== icon, opened: ids["q-text"].textContent}));""")
    assert got["same"] and got["n"] == 6
    assert got["states"][0][:2] == [None, ", marked Pass"] and got["iconChanged"]
    assert got["states"][1][:2] == ["true", ", not marked"]
    assert got["opened"] == "Question 3?"


@pytest.mark.parametrize("n", [8, 4])
def test_the_list_grows_or_shrinks_with_the_answers_and_keeps_the_rows_it_has(n):
    """A new list from the server (marks written elsewhere, /state) with more or fewer
    answers: rows are added or taken away at the end; the rows kept are the same links."""
    got = _run(f"var NEWN = {n};" + """
      function rows() { return ids["queue"].children.map(function (li) {
        return li.children[0]; }); }
      fetch = function (url, opts) {
        if (url.indexOf("/state") === 0) {
          var items = [];
          for (var k = 0; k < NEWN; k++) { items.push({id: "a" + k, input: "Question " + k + "?",
            output: "Answer " + k + ".", label: k === 0 ? "pass" : null, skipped: false}); }
          return Promise.resolve({ok: true, json: function () { return Promise.resolve(
            {items: items, total: NEWN, start: 1, version: "v3",
             counts: {correct: 1, wrong: 0, skipped: 0},
             status: {text: "Keep going.", ready: false}}); }});
        }
        sent.push({url: url, body: JSON.parse(opts.body)});
        return Promise.resolve({ok: true, json: function () { return Promise.resolve(
          {summary: {counts: {correct: 1, wrong: 0, skipped: 0}, version: "v3", before: "v2",
                     status: {text: "Keep going.", ready: false}}}); }});
      };
      var before = rows();
      key("ArrowRight"); for (var n = 0; n < 6; n++) { await settle(); }
      var after = rows(), kept = Math.min(before.length, after.length);
      console.log(JSON.stringify({n: after.length, same: before.slice(0, kept).every(
        function (a, i) { return a === after[i]; }),
        last: after[after.length - 1].children[1].textContent}));""", _data(version="v1"))
    assert got == {"n": n, "same": True, "last": f"Question {n - 1}?"}


@pytest.mark.parametrize("first", [False, True])
def test_the_line_under_the_bar_says_only_skipped_answers_are_left_as_the_card_does(first):
    """59 of 60 marked and 1 skipped, no coloured result: the line under the bar says what
    the card in the middle says, never to keep going. With an answer left: keep going."""
    data = _data(60, counts={"correct": 45, "wrong": 14, "skipped": 1},
                 status={"text": "x", "first": first, "ready": False})
    for item in data["items"][:59]:
        item["label"] = "pass"
    data["items"][59]["skipped"] = True
    show = 'console.log(JSON.stringify([ids["keep"].hidden, ids["keep"].textContent]));'
    card = ("The only answer left is the one you skipped. Mark it now, or run your eval on more "
            "questions.")
    assert _run(show, data=data) == [False, card]
    data["counts"] = {"correct": 45, "wrong": 13, "skipped": 1}
    data["items"][58]["label"] = None
    said = _run(show, data=data)[1]
    assert said == (mark_page.KEEP_GOING if not first else
                    "Your first numbers are in. Too early to tell: keep marking.")


def test_the_line_under_the_bar_names_the_marks_a_group_still_needs():
    """Enough Pass and Fail marks, too few on the answers the LLM-as-a-judge failed: the line
    under the bar says so, as the terminal does, not only to keep going."""
    group = ("You marked 13 answers your LLM-as-a-judge failed. Your LLM-as-a-judge failed only "
             "14 answers, so a result needs your marks on all 14.")
    data = _data(60, counts={"correct": 20, "wrong": 16, "skipped": 0},
                 status={"text": "x", "first": False, "ready": False, "group": group})
    for item in data["items"][:36]:
        item["label"] = "pass"
    show = 'console.log(JSON.stringify([ids["keep"].hidden, ids["keep"].textContent]));'
    assert _run(show, data=data) == [False, group]


def test_the_line_under_the_bar_says_a_first_result_needs_more_answers():
    """24 answers, a few marked: no result can appear on the page, so the line under the bar
    says what the terminal says, never to keep going for one."""
    from judgekeeper import start

    data = _data(24, counts={"correct": 4, "wrong": 2, "skipped": 0},
                 status={"text": "x", "first": False, "ready": False, "few": True})
    for item in data["items"][:6]:
        item["label"] = "pass"
    show = 'console.log(JSON.stringify([ids["keep"].hidden, ids["keep"].textContent]));'
    assert _run(show, data=data) == [False, (
        f"A first result needs at least {start.MIN_POOL} answers. Your marks are kept for when "
        "more answers come.")]


def test_a_named_part_equal_to_the_answer_shows_unless_it_is_the_answer():
    def shown(parts):
        got = _run("""console.log(JSON.stringify({text: ids["q-text"].textContent}));""",
                   data=_data(1, items=[{"id": "a0", "output": "23", "label": None,
                                         "skipped": False, "input": parts}]))
        return got["text"]

    text = shown([["question", "What is 38 - 15?"], ["i", "23"]])
    assert text == "questionWhat is 38 - 15?i23", text  # each name above its value
    assert shown([["question", "What is 38 - 15?"], ["answer", "23"]]) == "What is 38 - 15?"


def test_a_conversations_turns_show_by_role_not_as_json():
    """A DeepEval conversation reaches the page as its turns in JSON text, with no output of
    its own (readers/deepeval): each turn shows under its role, and the answer is said to be
    the conversation, never "(empty answer)"."""
    turns = json.dumps([{"content": "I want a refund.", "order": 0, "role": "user"},
                        {"content": "Sure, it is on its way.", "order": 1, "role": "assistant"}],
                       separators=(",", ":"), sort_keys=True)

    def shown(item):
        return _run("""console.log(JSON.stringify({q: ids["q-text"].textContent,
            a: ids["a-text"].textContent, label: ids["q-label"].hidden}));""",
                    data=_data(1, items=[{"id": "a0", "label": None, "skipped": False, **item}]))

    got = shown({"input": turns, "output": ""})
    assert got["q"] == "userI want a refund.assistantSure, it is on its way.", got
    assert got["a"] == "(the conversation above is the answer)" and got["label"] is True, got
    # text that only looks like turns, or turns beside an answer of their own, show as written
    assert shown({"input": turns, "output": "Yes."})["q"] == turns
    plain = shown({"input": "[1, 2]", "output": ""})
    assert plain["q"] == "[1, 2]" and plain["a"] == "(empty answer)", plain


def test_the_moved_line_is_heard_once_and_stays_until_a_mark_is_saved():
    """Opened from a tab whose mark the other page refused (?moved=1): the line was put in both
    status regions, so a screen reader said it twice, and a Skip took it away though no mark
    was saved."""
    from judgekeeper import mark_page

    got = _run("""
      function now() { return [ids["status"].textContent, ids["done"].textContent]; }
      var seen = [];
      await new Promise(function (r) { setTimeout(r, 150); });  // past hear()'s 100 ms
      seen.push(now());
      key("s"); await settle(); later(500); await new Promise(function (r) { setTimeout(r, 150); });
      seen.push(now()[0]);
      key("z"); await settle(); later(500);
      seen.push(now()[0]);
      key("ArrowRight"); await settle(); later(500);
      seen.push(now()[0]);
      console.log(JSON.stringify({seen: seen, sent: sent.map(function (x) { return x.body; })}));""",
               before="""window.location.search = "?token=t0k&moved=1";
                         window.location.pathname = "/";
                         window.history = {replaceState: function () {}};""")
    moved = mark_page.MOVED
    assert got["seen"][0] == [moved, ""], got  # heard once, in the status line
    assert got["seen"][1] == moved and got["seen"][2] == moved, got  # a skip, an undo: no mark
    assert got["seen"][3] != moved, got  # a mark saved
    assert [bool(b.get("deferred")) for b in got["sent"]][:1] == [True], got


# Clicks and keys while a mark is saving -------------------------------------------------------

NOT_MARKED = ("Not marked: your last click or key came while a mark was saving. Showing now: "
              '"{shown}". Mark it again.')

# A save that takes SAVE_MS of the page's clock: `tick(ms)` moves the clock, and a save answers
# once the clock reaches its time. `pending` lists the saves not answered yet.
SLOW_SAVES = r"""
var SAVE_MS = %d, pending = [], seq = 0, answered = {}, lastAnswer = -1e9;
var realFetch = fetch;
fetch = function (url, opts) {
  var r = realFetch(url, opts), mine = {n: seq++, due: NOW + SAVE_MS};
  return new Promise(function (ok) { mine.ok = function () { ok(r); }; pending.push(mine); });
};
async function tick(ms) {
  var end = NOW + ms;
  for (;;) {
    var due = pending.filter(function (p) { return p.due <= end; })
      .sort(function (a, b) { return a.due - b.due; })[0];
    if (!due) { break; }
    NOW = Math.max(NOW, due.due); pending.splice(pending.indexOf(due), 1); due.ok();
    for (var n = 0; n < 6; n++) { await settle(); }
    answered[due.n] = {at: NOW, status: document.getElementById("status").textContent,
                       shown: document.getElementById("q-text").textContent}; lastAnswer = NOW;
  }
  NOW = end; await settle();
}
"""


@pytest.mark.parametrize("gap, save", [(150, 600), (500, 600), (1000, 1200)])
def test_clicks_while_a_mark_saves_land_on_the_answer_clicked_or_say_they_did_not(gap, save):
    """40 answers, Pass and Fail clicked `gap` ms apart on whatever is on screen, each save
    taking `save` ms. A click while a save runs is held for the answer it was made on: when
    the save ends that answer is gone, so it is not marked and the page says which answer
    is showing. Every other
    click marks the answer on screen, in the order clicked. Only a click within 250 ms of an
    answer showing does nothing without a word."""
    got = _run(SLOW_SAVES % save + """
      var GAP = __GAP__, clicks = [];
      for (var i = 0; i < 40; i++) {
        var on = ids["q-text"].textContent.replace("Question ", "a").replace("?", "");
        var btn = i % 2 ? "fail" : "pass", saving = pending.length ? pending[0].n : null;
        clicks.push({on: on, btn: btn, saving: saving,
                     guarded: saving === null && NOW - lastAnswer < 250});
        ids[btn].fire("click"); await settle();
        await tick(GAP);
      }
      await tick(5000);
      console.log(JSON.stringify({clicks: clicks, answered: answered,
        buttons: [ids["pass"].disabled, ids["fail"].disabled],
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""".replace(
                   "__GAP__", str(gap)), data=_data(45))
    clicks, sent = got["clicks"], got["sent"]
    # a click with no save running, on an answer shown 250 ms or more, lands: in order
    direct = [[c["on"], c["btn"]] for c in clicks if c["saving"] is None and not c["guarded"]]
    assert sent == direct and len(sent) > 5
    assert len({i for i, _ in sent}) == len(sent)  # no answer marked twice
    # a click made while a save ran: the end of that save says it was not used
    held = {c["saving"] for c in clicks if c["saving"] is not None}
    assert held
    for save_n in held:
        done = got["answered"][str(save_n)]
        assert done["status"] == NOT_MARKED.format(shown=done["shown"]), (gap, save_n)
    assert got["buttons"] == [False, False]


def test_a_skip_click_and_keys_while_a_mark_saves_are_said_not_dropped():
    got = _run(SLOW_SAVES % 600 + """
      ids["pass"].fire("click"); await settle();
      later(300); ids["skip"].fire("click"); key("ArrowLeft"); key("s"); await settle();
      var waiting = [sent.length, ids["q-text"].textContent, document.getElementById("status").textContent];
      await tick(1000);
      await new Promise(function (r) { setTimeout(r, 250); });  // the line read aloud comes a moment later
      console.log(JSON.stringify({waiting: waiting, at: ids["q-text"].textContent,
        status: document.getElementById("status").textContent,
        heard: document.getElementById("done").textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label || "skip"]; })}));""")
    assert got["waiting"] == [1, "Question 0?", ""]
    assert got["sent"] == [["a0", "pass"]] and got["at"] == "Question 1?"
    line = NOT_MARKED.format(shown="Question 1?")
    assert got["status"] == line
    assert got["heard"] == "Marked Pass. " + line  # said aloud, after the mark that was saved


def test_a_pass_click_while_an_undo_saves_marks_the_answer_that_stayed_on_screen():
    """Undo shows the answer again at once; a click made on it while the undo saves is for
    it, and it is still on screen when the save ends: it marks it."""
    got = _run("""
      ids["pass"].fire("click"); await settle(); later(500);
""" + SLOW_SAVES % 600 + """
      ids["undo"].fire("click"); await settle();
      var back = ids["q-text"].textContent;
      later(300); ids["fail"].fire("click"); await settle();
      await tick(1500);
      console.log(JSON.stringify({back: back, at: ids["q-text"].textContent,
        status: document.getElementById("status").textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""")
    assert got["back"] == "Question 0?"
    assert got["sent"] == [["a0", "pass"], ["a0", None], ["a0", "fail"]]
    assert got["at"] == "Question 1?" and got["status"] == ""


def test_an_undo_pressed_while_the_last_mark_saves_takes_it_back_and_no_result_opens():
    """Pass on the last answer and Z at once: the undo waits for the save, takes the mark
    back, and the result page never opens on a mark that no longer stands."""
    got = _run("""
      for (var i = 0; i < 2; i++) { key("ArrowRight"); await settle(); later(500); }
      var answer = [], real = fetch;
      fetch = function (url, opts) { var r = real(url, opts);
        return new Promise(function (ok) { answer.push(function () { ok(r); }); }); };
      key("ArrowRight"); key("z"); await settle();
      while (answer.length) { answer.shift()(); for (var n = 0; n < 4; n++) { await settle(); } }
      console.log(JSON.stringify({href: window.location.href, at: ids["q-text"].textContent,
        card: ids["answer-card"].hidden,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
               data=_data(3))
    assert got["sent"][-2:] == [["a2", "pass"], ["a2", None]]
    assert got["href"] == ""
    assert got["card"] is False and got["at"] == "Question 2?"


def test_a_second_pass_pressed_while_the_last_mark_saves_still_opens_the_result():
    """Pass twice at once on the last answer: the second, held while the mark saves, finds no
    answer left to mark, and the result opens on the marks that stand."""
    got = _run("""
      for (var i = 0; i < 2; i++) { key("ArrowRight"); await settle(); later(500); }
      var answer = [], real = fetch;
      fetch = function (url, opts) { var r = real(url, opts);
        return new Promise(function (ok) { answer.push(function () { ok(r); }); }); };
      key("ArrowRight"); key("ArrowRight"); await settle();
      while (answer.length) { answer.shift()(); for (var n = 0; n < 4; n++) { await settle(); } }
      await opened();
      console.log(JSON.stringify({href: window.location.href,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
               data=_data(3))
    assert got["sent"][-1] == ["a2", "pass"] and len(got["sent"]) == 3
    assert got["href"] == "/result?token=t0k"


def test_a_z_soon_after_the_last_mark_saved_takes_it_back_and_no_result_opens():
    """The save is done and the end card says the result is opening: for a moment a Z still
    takes the last mark back, and the result opens only on marks that stand."""
    got = _run("""
      for (var i = 0; i < 3; i++) { key("ArrowRight"); await settle(); later(500); }
      var end = [ids["end"].hidden, ids["end-note"].textContent, window.location.href];
      later(400); key("z"); await settle();
      var back = [ids["q-text"].textContent, ids["answer-card"].hidden, ids["end"].hidden];
      await opened();
      console.log(JSON.stringify({end: end, back: back, href: window.location.href,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""", data=_data(3))
    assert got["end"] == [False, UNDO_NOTE, ""]
    assert got["sent"][-2:] == [["a2", "pass"], ["a2", None]]
    assert got["back"] == ["Question 2?", False, True]
    assert got["href"] == ""


def test_the_result_opens_when_no_z_comes_and_a_z_after_that_says_so():
    """Every answer marked and a moment gone: the result is opening. Z then takes nothing back
    behind it; the page says the result is opening."""
    got = _run("""
      for (var i = 0; i < 3; i++) { key("ArrowRight"); await settle(); later(500); }
      var soon = window.location.href;
      await opened();
      var before = sent.length;
      key("z"); await settle();
      console.log(JSON.stringify({soon: soon, href: window.location.href, more: sent.length - before,
        said: ids["status"].textContent}));""", data=_data(3))
    assert got["soon"] == ""
    assert got["href"] == "/result?token=t0k"
    assert got["more"] == 0
    assert got["said"] == mark_page.OPENING


UNDO_NOTE = "Opening your result… Press Z to undo."


def test_the_end_card_keeps_an_undo_button_while_the_result_is_about_to_open():
    """In the moment after the last mark the card says the result is opening, and Undo is on it
    (a click was lost there before); once the page has left, or on any other end card, it is not."""
    got = _run("""
      var shown = function () { var b = ids["end-sub"]; return b ? !b.hidden : null; };
      for (var i = 0; i < 3; i++) { key("ArrowRight"); await settle(); later(500); }
      var window_ = [shown(), ids["end-note"].textContent];
      await opened();
      console.log(JSON.stringify({window: window_, href: window.location.href}));""", data=_data(3))
    assert got["window"] == [True, UNDO_NOTE]
    assert got["href"] == "/result?token=t0k"


def test_a_click_on_the_end_cards_undo_does_what_z_does():
    """The same mark goes back, the same lines are saved, no result opens, and the button goes.
    It works at once after the last mark, inside the clicks' short lock, as Z does."""
    def after(how):
        return _run(f"""
          for (var i = 0; i < 3; i++) {{ key("ArrowRight"); await settle(); later(500); }}
          later(10); {how}; await settle();
          var b = ids["end-sub"];
          var back = [ids["q-text"].textContent, ids["answer-card"].hidden, ids["end"].hidden,
                      b ? b.hidden : null, ids["count"].textContent];
          await opened();
          console.log(JSON.stringify({{back: back, href: window.location.href,
            sent: sent.map(function (s) {{ return [s.body.id, s.body.label]; }})}}));""",
                    data=_data(3))
    by_click = after('ids["end-undo"] && ids["end-undo"].fire("click")')
    by_key = after('key("z")')
    assert by_click == by_key
    assert by_click["sent"][-2:] == [["a2", "pass"], ["a2", None]]
    assert by_click["back"][:3] == ["Question 2?", False, True]
    assert by_click["back"][3] is True  # the button is gone with the end card
    assert by_click["href"] == ""


def test_the_end_cards_undo_is_only_on_the_card_that_is_opening_the_result():
    got = _run("""
      var shown = function () { var b = ids["end-sub"]; return b ? !b.hidden : null; };
      key("ArrowRight"); await settle(); later(500);
      key("s"); await settle(); later(500);
      key("ArrowRight"); await settle(); later(500);
      console.log(JSON.stringify({skipped: [ids["end"].hidden, shown()],
        note: ids["end-note"].hidden}));""", data=_data(3))
    assert got["skipped"] == [False, False]  # some skipped: the look-again card, no Undo on it


# A click that sends no `click` event ----------------------------------------------------------

# A mouse press that a tool sends with no click count (Chrome's DevTools Protocol, no
# `clickCount`) gives mousedown and mouseup on the button, and no click event.
def _press(button: str, up_on: str | None = None, clicks: bool = False) -> str:
    return (f'ids["{button}"].fire("mousedown", {{button: 0}}); '
            f'ids["{up_on or button}"].fire("mouseup", {{button: 0}}); '
            + (f'ids["{up_on or button}"].fire("click"); ' if clicks else ""))


@pytest.mark.parametrize("button, sent", [
    ("pass", [["a0", "pass", False]]), ("fail", [["a0", "fail", False]]),
    ("skip", [["a0", None, True]])])
def test_a_press_with_no_click_event_marks_the_answer_on_screen(button, sent):
    got = _run(f"""
      {_press(button)} await settle();
      console.log(JSON.stringify({{at: ids["q-text"].textContent,
        sent: sent.map(function (s) {{ return [s.body.id, s.body.label || null, !!s.body.deferred]; }})}}));""")
    assert got == {"at": "Question 1?", "sent": sent}


def test_a_press_with_no_click_event_undoes_the_last_mark():
    got = _run(f"""
      ids["pass"].fire("click"); await settle(); later(500);
      {_press("undo")} await settle();
      console.log(JSON.stringify({{at: ids["q-text"].textContent,
        sent: sent.map(function (s) {{ return [s.body.id, s.body.label || null]; }})}}));""")
    assert got == {"at": "Question 0?", "sent": [["a0", "pass"], ["a0", None]]}


def test_a_press_with_a_click_event_after_it_counts_once():
    """A real click gives mousedown, mouseup, then click: one mark, not two."""
    got = _run(f"""
      {_press("pass", clicks=True)} await settle(); later(500);
      {_press("fail", clicks=True)} await settle();
      console.log(JSON.stringify({{sent: sent.map(function (s) {{ return [s.body.id, s.body.label]; }})}}));""")
    assert got == {"sent": [["a0", "pass"], ["a1", "fail"]]}


def test_a_press_that_starts_on_one_button_and_ends_on_another_marks_nothing():
    got = _run(f"""
      {_press("pass", up_on="fail")} await settle();
      console.log(JSON.stringify({{sent: sent.length}}));""")
    assert got == {"sent": 0}


def test_a_click_with_no_mouse_events_still_marks():
    """A button activated from the keyboard gives a click and no mouse events."""
    got = _run("""
      ids["fail"].fire("click"); await settle();
      console.log(JSON.stringify({sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""")
    assert got == {"sent": [["a0", "fail"]]}


# An Undo while a mark saves -------------------------------------------------------------------

NOT_UNDONE = ("Not undone: the list changed while your last mark was saving. "
              "Press Undo again.")


def test_an_undo_click_during_the_first_save_waits_and_takes_that_mark_back():
    got = _run(SLOW_SAVES % 600 + """
      ids["pass"].fire("click"); await settle();
      later(300); ids["undo"].fire("click"); await settle();
      var waiting = [pending.length, document.getElementById("status").textContent];
      await tick(2500);
      console.log(JSON.stringify({waiting: waiting, at: ids["q-text"].textContent,
        status: document.getElementById("status").textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label || null]; })}));""")
    assert got["waiting"] == [1, ""]  # one save at a time, and nothing said yet
    assert got["sent"] == [["a0", "pass"], ["a0", None]]
    assert got["at"] == "Question 0?" and got["status"] == ""


def test_an_undo_click_during_a_later_save_takes_back_the_mark_just_made_not_an_older_one():
    got = _run(SLOW_SAVES % 600 + """
      ids["pass"].fire("click"); await settle(); await tick(1000);
      ids["pass"].fire("click"); await settle();
      later(300); ids["undo"].fire("click"); await settle();
      var shown = [ids["q-text"].textContent, pending.length];
      await tick(3000);
      console.log(JSON.stringify({shown: shown, at: ids["q-text"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label || null]; })}));""")
    assert got["shown"] == ["Question 1?", 1]  # the answer being marked stays; one save runs
    assert got["sent"] == [["a0", "pass"], ["a1", "pass"], ["a1", None]]
    assert got["at"] == "Question 1?"


@pytest.mark.parametrize("how", ['ids["undo"].fire("click");', 'key("z");'])
def test_an_undo_dropped_when_the_list_is_taken_again_says_so(how):
    got = _run("var BEFORE = 'v2';" + STALE + f"""
      key("ArrowRight"); {how}
      for (var n = 0; n < 6; n++) {{ await settle(); }}
      console.log(JSON.stringify({{status: document.getElementById("status").textContent,
        stateAsked: stateAsked, sent: sent.map(function (s) {{ return [s.body.id, s.body.label || null]; }})}}));""",
               _data(version="v1"))
    assert got["stateAsked"] == 1 and got["sent"] == [["a0", "pass"]]
    assert got["status"] == NOT_UNDONE


# Two tabs on one card -------------------------------------------------------------------------

OTHER_TAB_LINE = ("Not marked: this answer was already marked in another tab. "
                  "The list is up to date again.")

# The server refuses a mark: its card was marked in another tab (a0, Pass) since this page loaded.
OTHER_TAB = """
  var stateAsked = 0;
  fetch = function (url, opts) {
    if (url.indexOf("/state") === 0) {
      stateAsked += 1;
      var items = DATA.items.map(function (it, k) {
        return Object.assign({}, it, {label: k === 0 ? "pass" : null}); });
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve(
        {items: items, total: items.length, start: 1, version: "v3",
         counts: {correct: 1, wrong: 0, skipped: 0}, status: {text: "Keep going.", ready: false}});
      }});
    }
    var body = JSON.parse(opts.body); sent.push({url: url, body: body});
    return Promise.resolve({ok: false, status: 409, json: function () { return Promise.resolve(
      {error: "this answer was already marked in another tab", stale: true}); }});
  };
"""


def test_a_mark_says_what_the_page_saw_of_its_card():
    got = _run("""
      key("ArrowRight"); await settle(); later(500);
      ids["undo"].fire("click"); await settle();
      console.log(JSON.stringify({sent: sent.map(function (s) {
        return [s.body.id, s.body.label || null, "was" in s.body ? s.body.was : "absent"]; })}));""")
    # a first mark saw the card unmarked; the undo saw it marked Pass
    assert got == {"sent": [["a0", "pass", None], ["a0", None, "pass"]]}


def test_a_card_shown_again_says_nothing_of_what_it_saw():
    """Its mark is a repeat, never a change to the first mark: the server compares nothing."""
    data = _data()
    data["items"][0]["again"] = 7
    data["items"][0]["first"] = "pass"
    got = _run("""
      key("ArrowLeft"); await settle();
      console.log(JSON.stringify({body: sent[0].body}));""", data)
    assert got["body"]["again"] == 7 and "was" not in got["body"]


def test_a_mark_refused_because_its_card_was_marked_elsewhere_says_so_and_takes_the_list_again():
    got = _run(OTHER_TAB + """
      function wait(ms) { return new Promise(function (r) { realTimeout(r, ms); }); }
      key("ArrowLeft"); for (var n = 0; n < 6; n++) { await settle(); }
      await wait(250);
      console.log(JSON.stringify({status: document.getElementById("status").textContent,
        heard: document.getElementById("done").textContent, stateAsked: stateAsked,
        at: ids["q-text"].textContent, reloads: reloads,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
               before="var realTimeout = setTimeout;\n")
    assert got["status"] == OTHER_TAB_LINE and got["heard"] == OTHER_TAB_LINE
    assert got["stateAsked"] == 1 and got["reloads"] == 0
    assert got["at"] == "Question 1?"  # a0 is marked now, in the list
    assert got["sent"] == [["a0", "fail"]]


@pytest.mark.parametrize("presses", [
    'key("z"); later(100); key("z");',
    'key("z"); later(100); ids["undo"].fire("click");',
    'ids["undo"].fire("click"); later(100); ids["undo"].fire("click");',
    'key("z");',
], ids=["Z-Z", "Z-click", "click-click", "Z"])
def test_one_undo_waits_while_a_mark_saves_and_a_second_does_nothing(presses):
    """Three answers marked, the third save slow: Undo at +300 ms, and again at +400 ms,
    by key or button. The first waits for the save and takes that mark back; the second
    does nothing (both ran: two marks taken back without a word)."""
    got = _run(SLOW_SAVES % 2000 + """
      ids["pass"].fire("click"); await tick(2500); later(500);
      ids["fail"].fire("click"); await tick(2500); later(500);
      ids["pass"].fire("click"); await settle();
      later(300); """ + presses + """ await settle();
      await tick(9000);
      console.log(JSON.stringify({at: ids["q-text"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
               data=_data(6))
    assert got["sent"] == [["a0", "pass"], ["a1", "fail"], ["a2", "pass"], ["a2", None]]
    assert got["at"] == "Question 2?"  # back on the answer taken back, to mark again


@pytest.mark.parametrize("presses", [
    'key("z"); later(120); key("z");',
    'key("z"); later(120); ids["undo"].fire("click");',
    'ids["undo"].fire("click"); later(120); key("z");',
    'ids["undo"].fire("click"); later(120); ids["undo"].fire("click");',
], ids=["Z-Z", "Z-click", "click-Z", "click-click"])
def test_two_quick_undos_after_a_save_take_back_one_mark(presses):
    """Every save done: two Undos 120 ms apart, by key or button, take back one mark, as on
    the steps page (each key took one back: two marks without a word)."""
    got = _run("""
      ids["pass"].fire("click"); await settle(); later(1250);
      ids["fail"].fire("click"); await settle(); later(1250);
      ids["pass"].fire("click"); await settle(); later(1250);
      ids["fail"].fire("click"); await settle(); later(300); """ + presses + """
      await settle(); later(1000); await settle();
      console.log(JSON.stringify({at: ids["q-text"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
               data=_data(6))
    assert got["sent"][4:] == [["a3", None]], got["sent"]
    assert got["at"] == "Question 3?"  # back on the answer taken back, to mark again


def test_two_undos_further_apart_take_back_two_marks():
    """The lock is only against a double press: a second Undo after LOCK_MS takes the mark
    before back too."""
    got = _run("""
      ids["pass"].fire("click"); await settle(); later(1250);
      ids["fail"].fire("click"); await settle(); later(1250);
      key("z"); await settle(); later(500); key("z"); await settle();
      console.log(JSON.stringify({sent: sent.map(function (s) {
        return [s.body.id, s.body.label]; })}));""", data=_data(6))
    assert got["sent"][2:] == [["a1", None], ["a0", None]], got["sent"]


@pytest.mark.parametrize("presses", [
    'key("z"); later(120); key("z");',
    'key("z"); later(120); ids["undo"].fire("click");',
    'ids["undo"].fire("click"); later(120); key("z");',
    'ids["undo"].fire("click"); later(120); ids["undo"].fire("click");',
], ids=["Z-Z", "Z-click", "click-Z", "click-click"])
def test_a_second_quick_undo_while_the_first_one_saves_does_nothing(presses):
    """Every mark saved, then two Undos 120 ms apart while the first Undo's own save is slow
    (as once a result is shown): one mark is taken back. The second waited for that save
    and then took a second mark back, without a word."""
    got = _run(SLOW_SAVES % 600 + """
      ids["pass"].fire("click"); await tick(1300);
      ids["fail"].fire("click"); await tick(1300);
      ids["pass"].fire("click"); await tick(1300); """ + presses + """ await settle();
      await tick(5000);
      console.log(JSON.stringify({at: ids["q-text"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
               data=_data(6))
    assert got["sent"] == [["a0", "pass"], ["a1", "fail"], ["a2", "pass"], ["a2", None]]
    assert got["at"] == "Question 2?"


def test_two_undos_apart_while_one_saves_take_back_two_marks():
    """The same with the second Undo 500 ms after the first, past the 400 ms that makes a
    double press one: both are meant, and both take a mark back."""
    got = _run(SLOW_SAVES % 600 + """
      ids["pass"].fire("click"); await tick(1300);
      ids["fail"].fire("click"); await tick(1300);
      ids["pass"].fire("click"); await tick(1300);
      key("z"); await settle(); later(500); key("z"); await settle();
      await tick(5000);
      console.log(JSON.stringify({at: ids["q-text"].textContent,
        sent: sent.map(function (s) { return [s.body.id, s.body.label]; })}));""",
               data=_data(6))
    assert got["sent"] == [["a0", "pass"], ["a1", "fail"], ["a2", "pass"], ["a2", None],
                           ["a1", None]], got["sent"]

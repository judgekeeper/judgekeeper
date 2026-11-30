# Changelog

## 1.5.1 (2026-11-30)

- With a Label Studio prediction or a check in code, the lines that say "your check" no longer break early, and the "Old check" and "New check" heads of `check`'s table line up with their numbers.
- `check` names the side that got better in its first line ("..., and it agrees with you more on the answers you passed."), or says "Compared with before: better." when both did. It said only "no drop bigger than 20 percentage points" while its table said Better.
- `judgekeeper mark` after your answers were graded again says "Your numbers still use the grades ...": it prints no numbers below.
- A run that stops at a question it can't ask (in CI) no longer says "This run is the new starting point.": it keeps nothing. The run that answers it says so.
- A results file written again with other questions, before any mark, says it holds other questions than "the answers read before", not "the answers you marked".
- One records file that could not be read is named in the error, not "none of the records files". A file with one damaged line names that line once.
- `fix` names your file's `id` column too in "Save the new grades in a file like your first one, with its column names (...)".
- `judgekeeper steps`: a step whose role is a number says the role "is not text", not "has no role or name"; `--reviewer` with no file of that name says "There is no file named ... here."; and it says "1 run", not "1 runs".
- When newer answers wait for marks before they count, the result's Next line says to mark them (`judgekeeper mark`), not "nothing to do" and a `check` that can't use them.
- A run that compares with the results before says the comparison first and one Next line, last. It could say a Next line before the comparison and a second one after it.
- Two agent-as-a-judges whose names look like keys, both shown as "[REDACTED]", now say which is which: "(1 of 2 with a hidden name)".
- An error's Next line, the "Stopped." line after Ctrl-C and the busy-page line say `--port` before `--no-browser`, as every other line does.
- `judgekeeper steps` with a missing runs file, and a link refused in `.judgekeeper/`, start with the version line. The link error and the errors about a labels file put the command in backticks.
- Both marking pages answer a request whose body is not JSON with "expected a JSON object", not the JSON reader's own message.
- An `id` in a JSONL results file that is not text or a number (`true`, `false`, a list or an object) stops with its line number, on the website's browser check too. It was read as the text "True" or "[1]" without a word. Numbers read as before, `1.0` as "1.0".
- `--before` takes a copy of an MLflow store under any name, such as `old.db`, and its `sqlite:///...` address. Only a copy named `mlflow.db` was read, and the address was taken as a folder named "sqlite:".
- On the answers page, a DeepEval conversation shows each turn under its role, and the answer says it is the conversation above. It showed the turns as JSON text over "(empty answer)".
- On the answers page, the line that your last mark was not saved (a link that now opens the other page) stays until you mark an answer, not until you skip one, and a screen reader says it once, not twice.
- A plain run on results with new answers, too few of them marked to re-check, no longer says "there's nothing to compare" before it compares the grades: it says "Your eval wrote new answers, and your marks are on the old ones."
- `check`'s line on whether your LLM-as-a-judge moved says "you" when the marks are yours (made on the page or brought with `--labels`), as the table above it does: "now agrees with you more than before, on the 60 answers you marked." Marks from Label Studio keep "the people marking".
- For a DeepEval run of conversations, "judgekeeper has read from your file" names each conversation's turns (or its scenario) and "the conversation itself", not a test case's input and actual_output.
- `judgekeeper mark` with every answer marked, on an LLM-as-a-judge that needs work, says to run `judgekeeper fix`, as the result does, not to run your eval on more questions.
- After a check found your new LLM-as-a-judge worse, the result page the marking page serves says to go back to the old one, as report.html does, not "Nothing more to do".
- New answers in an older results file you named are said to be in that file, not in "your newest results".
- New answers that come with other grades from the same LLM-as-a-judge wait until "the new grades are checked", and the Next line says to check the new grades, not "your changed LLM-as-a-judge".
- The file given with `--labels` is never said to be a results file under other column names that "was not read". A newer results file under other column names is named on later runs too, not only on the first.
- The reference says which files a `--before` run writes again, as a plain run does.
- The reference says when `check` says whether your check moved, what a `--before` run keeps, and that a number or code in the answer that changed on every row is left out.
- Damaged lines in `.judgekeeper/marks.jsonl` (a byte that is not UTF-8, a NUL, a line that is not JSON) are said by their line numbers, as in the steps marks file: "Lines 82, 83 and 84 of .judgekeeper/marks.jsonl are not marks judgekeeper can read; they are left out." With no LLM-as-a-judge grades, and on `judgekeeper fix`, they were left out without a word.
- `judgekeeper steps` reads a step whose `tool_calls` is not a list as a step with no tool calls, and a Label Studio task whose `predictions` is not a list as one with no predictions, as it already did for `annotations`. Tool call arguments given as JSON text nested too deep are shown as written. Each stopped with "judgekeeper hit a problem it didn't expect".
- On Python 3.14, a request to a judgekeeper page with no HTTP version (such as `GET /`) is refused with the same 400 as any request a browser doesn't send. It printed a traceback to the page's log and got no answer.
- `judgekeeper steps`: picks left out (a run with no pick, or a pick that is not a step of it) end with a Next line to fix the picks, in the picks file or in Label Studio's predictions, not to mark or label more runs. `judgekeeper export.json` on a Label Studio export of agent runs says to run `judgekeeper steps export.json`, and `judgekeeper steps` on the `label-these.json` it wrote says to run it on that project's export. `judgekeeper steps --new` is refused before the runs file is looked for.
- The "Since the last check" block of `judgekeeper steps` says "no number changed" once when none did, says when fewer or more runs were compared ("Runs compared: 40 -> 32."), says "could be chance" only when a number moved, and takes a new name as a rename only of a name in the last check. Picks that moved from a Label Studio export to a picks file are no rename.
- The steps page: a step of only spaces shows as "(empty step)"; an image or other block judgekeeper does not show is named, "(image not shown)", not left out (on the website's browser check too); a runs or picks file gone while the page is open says to fix it and reload; `--port N` with a page open on another port says so, and the Next lines name the open page's port; with `--wait` into a pipe its lines come at once, not when the page closes; and `judgekeeper steps --stop` in a runs folder inside a project closes that folder's page.
- When a marks file (`.judgekeeper/marks.jsonl` or `.judgekeeper/steps/marks.jsonl`) is linked to another file while its page is open, the page's "Not saved" says so in judgekeeper's words, and `judgekeeper --stop` and `judgekeeper steps --stop` say the marks can't be saved and why. They said "Your marks are saved." while every mark was refused.

## 1.5.0 (2026-11-28)

- `judgekeeper steps runs.jsonl` now opens a page in your browser where you mark each agent run: click its first wrong step, or "All steps are fine", then Next. Keys: `1` to `9` for steps 1 to 9, `0` for all fine, Enter or `→` for Next, `Z` for Undo. The runs come in one random order, the same for the same runs file, and you see your agent-as-a-judge's picks only on the result page.
- Your marks are saved in `.judgekeeper/steps/marks.jsonl`, one line per mark, with a hash of the run's steps. A run whose steps changed loses its mark, and a line that is not a mark is said by its number and left out. The file holds no step text, name or email.
- `judgekeeper steps runs.jsonl --reviewer picks.jsonl` says how often your agent-as-a-judge picks the same first wrong step as you: TPR, TNR and kappa for the runs that went wrong or were fine, and the same step or one within a step, each with a range, as for a Label Studio export. On the page, "See the numbers so far" shows them, and on the last run to mark Next says "See your result".
- Run `judgekeeper steps runs.jsonl --reviewer new-picks.jsonl` again after a change and, on the same marks, it says how the numbers moved since the last check (`old -> new`), and keeps the earlier ones under `before` in `result.json`. Each agent-as-a-judge is compared only with its own earlier numbers, also when one picks file holds several. If your marks changed since, it says so instead.
- Once every run is marked and a number is still too few, the Next line says how many more runs of each kind to add to the runs file, or to fix the picks file when some picks were left out. Marks made in under a second or through a printed link are said as on the answers page.
- `judgekeeper steps` takes the page flags `--port`, `--no-browser`, `--wait` and `--stop`. In CI no page opens. `--new` is for answers only: to take back a step mark, use Undo on the page.
- Label Studio still works, as the way to bring in labels people already have: `judgekeeper steps runs.jsonl` still writes the import file and labelling setup, and `judgekeeper steps export.json` reads the export as before.
- A plain `judgekeeper` in a folder with agent runs and no eval results now says: "Next: mark where each agent run in runs.jsonl first went wrong: `judgekeeper steps runs.jsonl`."
- What judgekeeper prints for `steps` says "agent-as-a-judge" (the AI that checks an agent's steps) where it said "reviewer". The `--reviewer` flag and the keys `result.json` already had keep their names.
- What judgekeeper prints, its pages and `--help` now say "your agent or chatbot" where they said "your AI", and "the people marking" where they said "your people". Flags and file fields are unchanged.
- `judgekeeper --help`, the README and the PyPI summary now start with the website's headline, "Check agents and chatbots with human judgment."
- What `judgekeeper steps` prints says "picks" where it said "guesses", as in `--reviewer PICKS.jsonl` and `NEW-PICKS.jsonl`.
- Next lines, the lines after `--stop` and the pages' "To come back" commands repeat the `--port` and `--no-browser` you used, the same way everywhere.
- `judgekeeper steps a` run from the folder above `a`: `judgekeeper steps --stop` and `judgekeeper --stop` from that folder close its page, as for the answers page. They said "No marking page is open." while it kept running. The Next line after `--stop` names the runs from where you are, and the lines that name the Label Studio files, the marks and result.json say `a/.judgekeeper/steps/`, where they are.
- When the output is piped or read by a program, the "judgekeeper VERSION" line comes first, before any error.
- `--help` says that `--port 0` means any free port.
- On the answers result page, "Change a mark" says it opens the list of your answers.
- An answer or run whose id holds a hidden character (such as a zero-width space) is now marked as itself: the marking pages name each one by a key, never by its id. A tab opened before this update loads again instead of saving.
- A run id that is not text or a whole number (such as 1.5 or true) is now named as such, not as missing.
- A tab left open on the steps page after `judgekeeper` started the answers page (or the other way round) loads again at its next mark, which is not saved.
- The page that opens then says, until your next mark is saved: "Your last mark was not saved: this link now opens the page for answers." (or "... for agent runs.").
- A steps tab left open while `judgekeeper steps` runs again on changed runs (the runs file rewritten, or another runs file, under the same ids or other ones) loads again at its next mark or Undo, which is not saved, and says: "Your last mark was not saved: the runs changed, so this page loaded them again." A mark is saved only for steps you saw.
- `judgekeeper steps export.json` stops when a run is in more than one task of the export (`label-these.json` imported twice into the same project), instead of counting its labels more than once. It says how many runs and the first one's task ids, and to export from a project where `label-these.json` was imported once.
- One damaged line in a marks file (a byte that is not UTF-8, or a NUL) is left out and said by its number; the other marks are read. It no longer says the whole file is not UTF-8.
- After a run on a results file (such as `judgekeeper results.csv`), the Next line and the result pages name `judgekeeper fix`, which works from your marks. They named `judgekeeper fix results.csv`, which stopped with nothing to do.
- `.judgekeeper/fix/marked-answers.csv` keeps your results' `id` column when they have one, so answers graded again from it are compared with the earlier ones by id.
- When only one of the two results names its questions by an id, the run says so and compares nothing, with its own exit code. In CI and with `--before` it still exits 3.
- A picks file that picks the same run again says so by line number ("Line 9 of picks.jsonl picks run r1 again; the later line is used.").
- After `judgekeeper check` takes on a new LLM-as-a-judge, the next run is the new starting point ("Your LLM-as-a-judge setup changed since the last results...") instead of comparing its grades with the old one's and saying your change made it worse, also after a `--before` run in between. After a check finds the new one worse, the next run still compares with the grades you had.
- If your first run named the results file and `check new-results.csv` then took the new one on, later runs read new-results.csv and compare each change.
- On the answers page, pressing Undo twice while a mark is still saving takes back only that mark, not two without a word.
- On the answers page, a second Undo within 400 ms does nothing, by key as by click and also while the first one still saves, as on the steps page: a quick Z Z takes back one mark, not two.
- A question counts as fixed or broke only when its answers changed (the question, the answer, its steps or outcome, or what else the results hold that its grade follows, such as a table's context column, a DeepEval case's retrievalContext or turns and an MLflow trace's spans, but not ids, times or costs; an answer graded on something the results don't hold, such as a promptfoo agent assertion's run, is always compared), whether or not your results name the model that graded them; the questions left out because only their grades changed are said in a line of their own. When only the grades changed and every question and answer stayed word for word the same, a plain run says "Only the grades changed since the last results, not the answers, so there is nothing to compare." and starts again, and `--before` says it does not compare them and exits 3. A stricter LLM-as-a-judge on the same answers was "Your change made it worse" (exit 1).
- A column or field beside the answer counts by what it does. An LLM-as-a-judge's own columns (an explanation, a critique, a confidence, a score of its own, its own prompt: a column whose name says so, such as `judge_reason`, `llm_feedback` or `judge_prompt`; one that also names the answer's side, such as `evaluation_context` or `score_text`, only with a word that names nothing but the LLM-as-a-judge's own, such as critique or reason), clear telemetry (a latency, a timestamp, a request id, a cost, token counts, in any spelling), promptfoo's transport headers and a run's stamp the same on every row (a run number, a run id) don't count, so a pure re-grade says "Only the grades changed"; it read as "broke 10", exit 1. Any other column that changed on every question that has it, reworded answers too, is left out and said in one line, but only when every value looks like a stamp (a date, a number, an id); text, such as a context from a new retriever, is compared. A column that changed on some answers, such as a booking agent's wrong `date` on 10 rows, is compared; it read as "Only the grades changed". Its text is compared as the answer's, spaces at its ends and Windows line ends aside. A grade that reads parts of the run the file doesn't keep (a promptfoo `trajectory:goal-success` or `agent-rubric` assertion, a DeepEval conversation without its turns, MLflow traces without their spans) still counts as a changed answer when it changes, and the run now says why.
- After a take-on, a `--before` on results naming the LLM-as-a-judge you marked with (a `judge_model` column) is the same as one on results that name none: only the comparison, never "Your LLM-as-a-judge changed since your marks" or a Next to check it. Their new answers are said once to be added for marking when the LLM-as-a-judge `check` took on grades them.
- Right after a take-on, `judgekeeper results.csv` going back to the LLM-as-a-judge you marked with says only that. It also said "Your LLM-as-a-judge setup changed since the last results".
- A `--before` that can't tell whether the same LLM-as-a-judge graded both files says so, and asks for two files you know the same one graded. It said the two were "graded by different LLM-as-a-judge setups", which it doesn't know.
- A column renamed in your own results file (read with a saved map from then on) is the same LLM-as-a-judge: its answers compare, and your marks still count. It read as "Your LLM-as-a-judge setup changed", a new starting point.
- After going back to the LLM-as-a-judge you marked with (`judgekeeper results.csv`), later plain runs read that file until newer results are written. The next run read the newest file again and said "Only the grades changed" twice. Naming an older file to look at it never changes which file plain runs read.
- A `--before` on two results files graded by the LLM-as-a-judge you marked with, after a check took on another one, says only the comparison. It also said new answers "wait until your changed LLM-as-a-judge is checked" and asked to run a check that had nothing to do.
- The first plain run after updating from 1.4.0 or older compares nothing: "Your last results were saved by an older judgekeeper, so there is nothing to compare yet. This run is the new starting point." (exit 0). The results it kept hold no answers to tell an agent change from new grades.
- A run that finds every answer marked, with too few of one kind for a result (as `--labels` with all your answers can leave it), now keeps the results it read, so the next run compares with them. Before, the next run compared nothing: in CI, 10 answers that broke passed with exit 0.
- When your results don't say which model, rule or prompt graded them, reading the results your marks were made on again after `check` took on another LLM-as-a-judge is now going back to the one you marked with, told by the grades of the marked answers whose text is unchanged. Their new answers are added for marking; before, they were never added and `check` said worse.
- On such results, `--before` while that take-on holds tells the two files apart the same way, by the grades of the unchanged marked answers in each, so two files of the LLM-as-a-judge you marked with compare (a copy of the file `check` replaced was refused). When those grades can't tell a file, the file `check` replaced still counts as another setup than the one taken on. A `--before` run never goes back to the one you marked with.
- On such results, new answers are added for marking also when some of your marked answers got other grades: that alone doesn't show another LLM-as-a-judge, and your marks don't depend on it. They waited until a check.
- A key pasted as an agent-as-a-judge's name (a picks file's `model`, or a Label Studio prediction's `model_version`) is now shown as [REDACTED] in what `judgekeeper steps` prints, as it already was on the page and in result.json.
- An agent-as-a-judge named by a key is compared on a later check with its own earlier numbers, never another's. Its numbers were kept under [REDACTED], so a second agent-as-a-judge checked with `--model` was shown them ("Since the last check (then "[REDACTED]")"), and the same one checked again said "(then "[REDACTED]")" every time. `result.json` keeps a salted hash of the hidden name to tell them apart, never the key.
- A folder with DeepEval's saved runs right in it, under a name of its own, keeps its own project (`.judgekeeper/` and `judgekeeper.toml` in that folder), whether you run judgekeeper in it or name it from the folder above (`judgekeeper X`), unless a folder above it is already a project. Before, they went in the folder above it, so two such folders beside each other shared one: `--yes` in one moved the other's away, and naming one compared it with the other's results. A results folder named as one (`results/`, `logs/`...) still keeps its marks in the folder that holds it.
- In CI, a run that stops at a question it cannot ask, with nothing compared, exits 3 as it does without CI, so a pipeline never passes on nothing. Before, it exited 0.
- Records format v2: a tool call in `trajectory` can be OpenAI's `{"id", "type": "function", "function": {"name", "arguments"}}` as well as `{"id", "name", "arguments"}`. Before, OpenAI's shape made every line of the file read as damaged. The same call, with its arguments written the same way (as text or as an object), gives the answer the same id in either shape, and a change of shape alone never counts as a changed answer (it read as "broke 10" on a re-grade), a tool call in neither shape is named by its line and step with the two shapes it can take, and `judgekeeper steps` reads tool calls by the same rule.

## 1.4.0 (2026-11-23)

- New headline: "The keeper of human judgment for AI." The steps are Read. Measure. Fix. Re-check. An LLM-as-a-judge is now named as one kind of check. The README, the guide, the website and `judgekeeper --help` say so.
- Label Studio: judgekeeper reads a Label Studio export (JSON, JSON_MIN or CSV). The people's labels become your marks, so you don't mark those answers again, and the predictions are the check to measure. `--tool label-studio` names it, and `--metric NAME` picks the question when a project has more than one with choices.
- If an export saves its predictions as ids only, there is no check in it. judgekeeper says so and how to give the results of your check: `judgekeeper RESULTS --labels EXPORT`.
- A check that is not an LLM-as-a-judge (a Label Studio prediction, or a rule in your code in a records file) is called "your check" in what judgekeeper prints. Words for an LLM-as-a-judge are unchanged.
- After you change your LLM-as-a-judge or any other check, `judgekeeper check` says whether it moved on the answers your people labelled, when at least 15 of each kind were compared. For an LLM-as-a-judge it reads "Your LLM-as-a-judge moved: ...", "... did not get worse on ..." or "... now agrees with your people more than before, ..."; for another check, "Your check" in the same lines.
- A mark brought from Label Studio keeps the person's number (`who`), the time of the label (`labeled_at`) and the time the person took (`seconds`), never an email or a name. When a person labelled an answer again, the earlier label stays in `marks.jsonl` and the newest one says which it replaced (`supersedes`). `marks.jsonl` keeps a hash of the labels that were imported.
- Know your people: when two or more people labelled the same answers in a Label Studio export, judgekeeper says how much they agree with each other (Cohen's kappa for two people, Krippendorff's alpha for three or more, each with a range), how many answers each person labelled, and the check against each person. It is in the terminal and as `people` in `result.json`. With fewer than 10 answers labelled by more than one person it gives no number and says so.
- A Label Studio export with many people on each task (so `data` starts far into the file) is found as Label Studio, and how much your people agree is said and saved even when they agree on no answer.
- Ask only the few: when the labels from Label Studio are too few for a result, judgekeeper writes `.judgekeeper/ask/label-these.json` (the next answers the marking page would show, text only, no grades) and `label-config.xml` for Label Studio, and keeps each pick's chance in `picks.json`. The marking page is unchanged.
- New command `judgekeeper steps` for agents. On a JSONL file of agent runs it writes a Label Studio import file and labelling setup in `.judgekeeper/steps/`, where people label each run's first wrong step (0 if all fine). On the Label Studio export of that project it says how often your reviewer finds the same first wrong step as your people: for the runs that went wrong or were fine, TPR, TNR and kappa; for the step, how often it names the same one, and one within a step; each with a range. The reviewer's guesses come from the export's predictions or from a JSONL file given with `--reviewer`. The result is saved in `.judgekeeper/steps/result.json`. Of each annotation only the person's numeric user id is kept.
- `judgekeeper steps` now writes a step's tool calls and tool results as readable lines (OpenAI `tool_calls` and Anthropic content blocks), so the person labelling sees which tool was called.
- `judgekeeper steps` now says how many `--reviewer` guesses are for runs that are not in the export.
- `judgekeeper steps` now says plainly when it is given a Label Studio JSON_MIN or CSV export, and that it reads the full JSON export.

## 1.3.0 (2026-11-22)

- Did your change make it worse? On results with grades, `judgekeeper` now also compares the newest results with the last ones it read, question by question, using the grades in them, not your marks. It says how many were fixed, broke and stayed the same, then whether the change helped, made it worse, or can't tell yet, and exits 1 only when it made it worse. `--before FILE` compares with that file instead, such as the results from `main` in CI. A question is matched by its own test-case id where the results have one (an `id` column, promptfoo test descriptions, Inspect AI sample ids, DeepEval test case names, `judgekeeper.record()`'s `target_id`), else by its text. The last results are kept in `.judgekeeper/last-graded.json` as hashes and grades only.
- In CI, judgekeeper opens no marking page and no browser, and leaves no page running after the command ends. It says in one line that you can mark answers on your own computer. CI means one of `CI`, `GITHUB_ACTIONS`, `GITLAB_CI`, `BUILDKITE`, `TF_BUILD` or `JENKINS_URL` is set to something other than empty, `false` or `0`; having no terminal is not CI.
- A damaged or hand-edited file in `.judgekeeper/` (`fix/split-answers.json`, `fix/split.json`, `fix/before.json`, `result.json`) no longer stops every run: judgekeeper says it is damaged and starts it again, or makes the result again from your marks.
- judgekeeper no longer writes `fix/before.json` when `.judgekeeper/fix/` is a link to another folder.
- Files judgekeeper writes now also hide Stripe live keys, private key blocks, and a password after `password`, `passwd`, `pwd` or `secret` and `:` or `=` when it looks like one (8 characters or more, with a digit or a sign). Ordinary words after them stay as written, and so do a link, a domain or path, an email, a word in brackets, a menu path (`Settings>Account`), a version (`Python3.12`) and a word like `2-factor` or `8+characters`.
- In a records file, a HUMAN label with only a `target_id` now takes its answer from the LLM-as-a-judge line with the same `target_id`, so labels exported by other tools in the records format import. The labels can be in a file of their own (a records file with only HUMAN lines, in the project folder or in `.judgekeeper/records/`, or named with `--labels FILE`), and a label with no name labels the one LLM-as-a-judge the grades hold. A label for an answer that is not in your results is skipped, and labels for another name than your LLM-as-a-judge's are said, with how many. A line with a `target_id` and no `input` or `output` is its own answer, found by its id.
- On the marking page, a mark from a tab whose card was already marked in another tab is no longer saved over it: the page says so and loads the list again. An Undo click made while a mark is saving now waits for the save, as the Z key does. A press that sends no click event now counts as a click.
- A CSV whose answers have amounts such as `$50,000` is now read, not refused with "has a quote that never closes". A bare number in a file whose rows hold grade words is no longer taken as a grade.
- A command judgekeeper prints is now safe to paste into any shell. A file, folder, metric or model name with a backtick is shown as `NAME`, with the name on its own line below, the way it already was on Windows.
- A file or folder named like an option, such as `-x.csv`, is now printed as `./-x.csv` in a command, so the command reads it as a file.
- A `%`, `#` or `?` in a folder name no longer changes which MLflow store judgekeeper reads, and no longer makes it create a file outside your project.
- To name its own command, judgekeeper no longer starts a `python3` that sits in your project folder, however your PATH reaches it.
- `judgekeeper.record()` now writes `.judgekeeper/.gitignore` when it makes the folder, so `git add .` does not take your records, and it no longer writes to a records file that has a second name.
- On a machine with other users, the link to your marking page is no longer in the command line that starts your browser: where the browser would get it as an argument (the program in `BROWSER`, `xdg-open` on Linux), it gets a link with a one-time code instead. The page takes the code once, within 2 minutes, and sends the browser on to the page. The link printed in the terminal is the same.

## 1.2.0 (2026-11-16)

- No LLM-as-a-judge? judgekeeper now reads a CSV, TSV or JSONL file with `input` and `output` columns and no grades, and you mark your AI's answers Pass or Fail. From 10 marks it shows how many passed, with a range.
- The answers you fail that are not kept aside are saved in `.judgekeeper/fix/failed-answers.md` with your reasons, and judgekeeper prints a prompt for your coding agent to improve your AI's prompt. Half of the questions you marked Pass and half of those you marked Fail are kept aside, at random, to test the change.
- With answers and no grades, after 3 changes, new questions you mark before the next result now make a new set of questions kept aside, instead of joining the used-up set.
- After you change your AI and mark its new answers, judgekeeper counts how many were fixed, how many broke and how many stayed the same on the questions kept aside. It says whether the change helped, made it worse, or can't tell yet, and when it can't tell, how many more questions a clear answer needs.
- With answers and no grades, a question asked more than once that loses its failed answer, with the rest Pass, now counts as fixed, and as failed before your change, as the first result counted it.
- No answers yet? judgekeeper prints a prompt for your coding agent to write about 40 test questions and save your AI's answers.
- Each run first says what it checks, your LLM-as-a-judge or your AI's answers, and why: whether your results file has LLM-as-a-judge grades. It also says how to switch.
- Find's list of what judgekeeper reads, and `--help`, now say input and output, with a verdict column if an LLM-as-a-judge graded them.
- On the result page, a long reason is shown in full when its row is open. Your own reason buttons are cut to 2 lines, with the full text on hover.
- Text in answers can no longer fake the markers that fence answers off in files written for a coding agent; this also covers mistakes.md.
- The `inspect` extra keeps agent-client-protocol below 1, because Inspect AI 0.3.288 can't import with 1.0.0.
- Quick Pass and Fail clicks count now: only a click in the first quarter second after an answer shows does nothing, so no answer is marked before you see it.
- A Pass, Fail or Skip you click or press while the last mark is still saving is no longer lost without a word. It counts if its answer is still showing when the save ends; if not, the page says it was not marked and which answer is showing.
- The "Your result is ready." box no longer blocks the card: a Pass or Fail click marks the answer and closes it.
- Percentages round half up (23 of 40 is 58%).
- A folder you name (`judgekeeper PATH`, `mark PATH`), or a folder with code in it, is always the project: judgekeeper no longer reads results in the folder above it instead. Lines saved with `judgekeeper.record()` still come from the project root, where it saves them. A folder with a `requirements*.txt` file is a project of its own, so a run in the folder above no longer reads its results. `judgekeeper.record()` also takes a folder with `package.json` as the project root, so in a repository with such subfolders it saves in that subfolder's `.judgekeeper/`, not at the repository root.
- Run from the top of a repository, judgekeeper now also names the projects below whose answers have no grades. After reading results of its own there, it no longer says those results belong to a project below.
- A plain folder inside a repository names every project below it that holds a session, as the repository top does, its results file a link or answers with no grade included. A results file that can't be read, in a project named from the folder above (`judgekeeper q`), is named from where you run it (`q/results.csv`).
- Run from a folder above projects of their own, judgekeeper no longer mixes their results into one: it reads only the results that are in no project below, names the projects that hold the rest, and stops when every result is in one.
- With your own CSV, TSV or JSONL file, `fix/marked-answers.csv` now uses your file's column names (such as `input` and `output`), not `question` and `answer`, so your grader runs on it as it is.
- A marked answer that comes back to check your marks now says so on its card.
- On the result page, the kept-aside lines now say what they count: answers you failed, or questions that failed before your change.
- A metric, tool or experiment you pick when judgekeeper asks is now kept in the commands it prints, and judgekeeper no longer asks for it again or stops after a later question.
- Run from the top of a repository or from a folder above several evals, judgekeeper no longer reads files inside a project below that has its own `.judgekeeper/` or project file, and no longer mixes results from two folders that share no questions into one count: it names them and stops. This also holds in a folder with its own results or a tool's config (such as `promptfooconfig.yaml`) and with `--tool`. A file you name inside such a project is checked there, and projects two levels down are named too. A project below's files never change how the folder above it is read: a folder whose only results are in a project below reads the project above it (or its own file in a format of its own), as it would with no project below, and names that project.
- A run inside an Inspect AI logs folder, with no project above it, keeps its marks in the folder that holds the logs, as `judgekeeper logs` from there does (never in the home folder).
- A run in a subfolder that climbs to judgekeeper.record() files at the project root, where a session reads other results, reads with that session's tool, as a run there does, instead of offering the record() files as a tool to check.
- After reading the project folder above, the commands judgekeeper prints name that folder (`judgekeeper .. --tool deepeval`), so they work where you are. `--tool table` with no table found says "No CSV, TSV or JSONL results file found".
- A folder with answers and no grades reads them even when a project below has results; that project is named, never read.
- From an empty subfolder, judgekeeper no longer reads past the nearest project above.
- A newer unrelated file in a subfolder no longer replaces the answers you marked: judgekeeper says it looks like another eval, as it does for one beside your results.
- A project below with its own `.judgekeeper/` is named even when its results file is a link.
- Run from the top of a repository, judgekeeper names every project below the same way, whatever the folders beside them hold: a project whose session reads a linked file, or answers with no grade, is no longer left out or named by the project inside it.
- Run from the top of a repository with two folders of one eval and a project below that has results, judgekeeper no longer reads the two as one: it names all three and stops, as it does when their questions differ.
- An older results file of other questions, beside the newest or in a folder below, no longer joins its count because the same LLM-as-a-judge graded both: judgekeeper names it. A CSV in a folder named `logs/` or `mlruns/` counts as a plain folder's results. If the file you marked is overwritten by another eval, judgekeeper says so and adds none of its answers. `INSPECT_LOG_DIR`, `DEEPEVAL_RESULTS_FOLDER` or an MLflow store that points into a project below is not read from the folder above. Lines saved with `judgekeeper.record()` at the project root no longer win over a session in a nearer folder. An empty or too-big file in a project below no longer stops the folder above or is offered there. After reading a session in the folder above, the commands judgekeeper prints name files from where you are.
- A file of another eval, named from the folder above a project with a session, now says so at once, instead of sending you to that project to hear it.
- `INSPECT_LOG_DIR` or `DEEPEVAL_RESULTS_FOLDER` naming a folder with no results in it no longer hides a file of answers with no grades: the answers are read, from where you are and from every command judgekeeper prints.
- A results file too big to read, in a project you named (`judgekeeper p`), gets a command that reads it in that project's folder: the one before stopped with "These results belong to the project in p/".
- A folder that holds a project below it no longer climbs to a folder above that only lists other folders' results: a plain run says what `judgekeeper .` says. A folder above with its own session or results file is still read.
- The "Results in a folder above?" hint never names a folder past one that holds other projects' sessions.
- After a result with no LLM-as-a-judge, the Next line keeps the run's `--port` and `--no-browser`.
- `judgekeeper check --port N` says the version first, then that `check` takes no page flags; a first run's line about a project below now has a blank line after it.
- A CSV saved in `mlruns/` is found, as one in `logs/` is. From an empty folder, the plain run stops where `judgekeeper ..` stops instead of reading the folder above, and a folder holding only a link to a results file says the file is a link instead of reading the folder above.
- A folder with results of its own, below a folder whose first run stopped before marking, keeps its own run, as in 1.1.2: the results above are no longer called another eval. Files found beside the ones read ("Also found") are named from the folder you run in.
- After `--stop`, the command it prints to carry on repeats the file you named. After "No saved ... results found", the Next line says what to run instead of repeating the same command.
- After 3 changes, the result no longer asks for more of the questions kept aside: it says to add new questions.
- With answers and no grades, `judgekeeper fix` names your results file in its Next line, as the result page does.
- With answers and no grades, a result gives one next step everywhere, `fix` and the result page too: when too few kept-aside questions failed for a clear answer, the questions that "Can't tell yet" asks for, also with failed answers left to fix; with no answer failed, harder questions, instead of more answers to the same questions; and when no question kept aside has a new answer, the change to test.
- A damaged `.judgekeeper/fix/split-answers.json` is said and started again: the questions kept aside before no longer count as a fair test, and your failed answers stay listed.
- A CSV, TSV or JSONL file of answers under other column names, such as `question` and `answer`, with no grades: judgekeeper names its columns and says to rename them `input` and `output`, instead of asking for grades or printing the prompt that writes answers. With grades, the line on how to switch names the file's own grade column.
- `--tool table` with no results now says "your CSV, TSV or JSONL results file".
- `--tool table` reads a file of answers with no grades beside another tool's results, instead of saying it found no CSV, TSV or JSONL results file. `judgekeeper mark` on a port in use says to run `judgekeeper mark --port 0`, not `judgekeeper --port 0`.
- A tool's output folder (Inspect logs, DeepEval results) is never a project of its own: `judgekeeper logs` keeps your marks in the project that holds it, so clearing old logs no longer deletes them. Your session's results file is always read, however many other files the project has, and judgekeeper says when it stopped looking. From a code folder in a project with marks, every command points to the project above. A run inside `.judgekeeper/` never reads its files. `Logs/` is found once on a disk that ignores case.
- On the marking page, an Undo after your last mark makes your result again from the marks that stand. A different mark on an answer shown again now says "Noted. Your first mark (Pass) still counts.", since only the first mark counts. With answers and no grades, the result says when you marked a repeated answer differently, `fix` gives the result's next step instead of asking for grades, and once the questions kept aside are used up the result gives one next step: new questions.
- After your last mark, the result opens a second later, so an Undo (Z) pressed at once takes that mark back instead of being lost when the result page opens.
- In that second the card keeps the Undo button where it was, and a click on it takes the last mark back as Z does, instead of landing on nothing.
- Every command judgekeeper prints for another folder now works when you paste it there. `judgekeeper rag` reads rag/'s file after you named it there. A file of other questions a folder away is named as another eval. A file left out inside a project below names that project. The project named is the nearest one that holds the results. `--tool` with results only in a project below names that project. A folder with results of its own reads them, even when the folder above has only a judge set up (`.judgekeeper/judge.json`).
- Once you have marks, DeepEval's older run with other questions than the newest is named with a folder of its own to check it in, not a command that stops because it looks like another eval.
- Commands printed for another project keep `--no-browser` and leave out `--port`, so they never ask for the port of a page that is open. A run whose `--port` is taken now stops before it writes `.judgekeeper/`.
- When judgekeeper asks which LLM-as-a-judge, eval tool or MLflow experiment to check and there is no terminal, its Next line now prints one command per name that runs as printed (the first five, then "and N more"), instead of `--metric NAME`.
- An Inspect logs folder named from a folder beside it (`judgekeeper ../runs/logs`) keeps its marks in the project that holds it, as one named from above does.
- On Windows, a results file dated at or near 1970 (as the Nix store dates every file) no longer stops the run with an unexpected error: its date is shown in UTC.
- A folder that `MLFLOW_TRACKING_URI` names counts as MLflow only when it holds an MLflow experiment, so results beside it are read without a choice of tool that would read nothing.
- On the marking page, a line under the buttons (such as "Noted. Your first mark (Pass) still counts.") no longer moves Pass and Fail up, so a click at the buttons' lower edge still lands.
- When `.judgekeeper/fix/before.json` is damaged and new answers come, the run says it can't compare with your last answers, and the result after you mark them says so too, instead of comparing on less without a word.
- A table beside the results file it reads, newer than it and under other column names (such as `prompt`, `completion` and `label`), is now named, with the command that reads it, and no longer passed over without a word.
- A results file that is a link to a file that is not there is now named as such, with a step you can do. Before, the run said nothing about it and read another file of the project in its place.

## 1.1.2 (2026-11-08)

- New result page layout: three big numbers first, then the answers you disagreed on, then what to do next. Pass and Fail are in colour, with fewer small notes.
- The "Your result is ready." box on the marking page now shows only See your result and Keep marking.
- The Measure result in the terminal now shows kappa, as the result page does. It never decides the result.
- Counts of one read right, as in "You have marked the one answer."
- On the marking page, skipped answers now say "Go back to it" or "Go back to them".
- Lines that used "judge" as a verb now say "grade".
- The labels error says numbers can be 1 and 0, and names the numbers it found: "Labels must be Pass or Fail, or 1 and 0, not other numbers: 2." It now has a Next line, with `--label-map`.
- `regrade.yaml` is no longer written for a coding agent as the grader, such as Codex or Claude Code. `fix` prints the steps instead.
- A key or other secret right after a terminal colour code, or with one inside it, is now hidden.
- More secrets are hidden as tools write them: in JSON and `repr` text, after `-` or `_`, in `cat -A` output, AWS secrets under their other names, a URL password with `@` in it, and short `Basic` logins.
- A key near the end of a long line, such as an LLM-as-a-judge's rule, is now hidden before the line is cut short.
- A password in a URL that judgekeeper can't find is now hidden in the "There is no file named" line.
- `fix` no longer says grades are "the same as when you marked" when they are not.
- Labels in your results are now called "labels" until judgekeeper has read them, not "Pass/Fail labels".
- With an LLM-as-a-judge that gave every answer one grade, and every answer marked the same, judgekeeper now says a new answer marked the other way gives the result.
- The marking page no longer counts marks by the LLM-as-a-judge's grade, which showed the hidden grade of the answer just marked. It now says "Keep marking. Your result needs more answers."
- `check` now counts a repeated answer with a different grade the way Measure does.
- With your own CSV, TSV or JSONL file, `fix` and `check` now read `marked-answers.csv` back as it is, with a `verdict` column added. A file judgekeeper can't read now has its columns named in the error.
- After `--labels`, the Next lines keep a `--label-map` saved by an earlier run, and keep `--labels`.
- An MLflow experiment whose name looks like a secret stays hidden, and `fix` and `check` now find it.
- The result page says the same as the terminal when every answer is marked and the LLM-as-a-judge gave one grade: a new answer marked the other way gives the result.
- With every answer marked, Measure's Next line says to run your eval on more questions, as `fix` does.
- "Too early to tell" no longer asks to narrow the ranges when no number has a range.
- Answers that `--labels` marks in the same run are no longer called answers "you haven't seen".
- For an Inspect AI scorer of your own, `fix` names that scorer where the rule goes, not `model_graded_qa(...)`.
- `fix`'s long-answers clue says "usually" for the middle length, and names the answers it compares with.
- A field named after a key, such as a promptfoo var, is now hidden on the marking page and in the files judgekeeper writes.
- The README lists the `verdict` values that work.
- With 2 or more results files in the project folder, every plain run names the one it reads: "Reading results-v2.csv, the newest results here."

## 1.1.1 (2026-11-05)

- Run judgekeeper in a folder below your marks and it uses those marks, with no new empty session. A project already stuck this way recovers by itself.
- With a second results file of other questions, judgekeeper says to put it in its own folder and run judgekeeper there. The refusal has a Next line.
- A missing marks file means no marks, and the page opens. A page that stops by itself is no longer called a busy port: judgekeeper says what happened and points at `page.log`.
- When your marks file holds fewer marks than your last result, judgekeeper says how many of each.
- An LLM-as-a-judge that gave every answer one grade is no longer told it needs 30 answers. The page opens, and the result comes at the first mark the other way.
- "Too early to tell" now says the numbers are your best estimate so far, and that more marks narrow the ranges.
- `check --help` says `--pass-if` replaces the pass mark in use.
- `judgekeeper fix` now gives promptfoo your answers and questions as plain text, whatever characters they hold.
- `regrade.yaml` now carries only plain model graders, settings and rule variables. For anything else, `fix` writes no file and prints the steps.
- On Windows, judgekeeper no longer starts a Python found in the current folder.
- Text that looks like a key is now scrubbed from ids and file names before they are saved.
- The package is built with hatchling 1.33.0.

## 1.1.0 (2026-11-03)

- Bring labels you already have: `judgekeeper --labels <file>` or, for labels already in your results, `judgekeeper --labels`. Mark more on the page if needed.
- The result page links back to the marking page, and says how to mark more after closing it (`judgekeeper mark`).
- "Good enough" and "needs work" now need stronger evidence, so a lucky streak can't decide them. The first numbers wait for 20 marks on answers your LLM-as-a-judge passed and 20 on answers it failed (or all of them, if there are fewer).
- After your first 10 marks, about 1 in 20 marked answers comes back once, so you can see how often your own marks change.
- `fix` and `check` count each mark for its share of your answers, so "Safe to try" is said by mistake less often.
- When you mark every answer, the numbers show no range.
- With every answer marked, the result table has no "Between" column, and nothing asks you to mark more.
- Two range ends that look the same get a second decimal. A number or a range end shows as 100% or 0% only when it is 100% or 0%.
- Opening the result page before there is a result writes nothing. Its "What next" says the same as the terminal.
- "Its reason" shows only when some answers have a reason, and a saved reason closes its box. The marking page's status always agrees with the result page.
- A mark can always be changed. When every answer is marked, the result page links to the marking page.
- When the only answers left to mark are ones you skipped, judgekeeper says to mark those or run your eval on more questions.
- With too few answers left for a result, a plain run and `mark` exit 3, as `fix` and `check` do.
- A labels file is read row by row, with no row cap. An open marking page sees imported marks and skips those answers.
- An import that adds nothing says why. `--label-map WORD=error` skips rows with no decision.
- Labels match answers whose accents are written the other way. A label written `1.0` or `0.0` reads as 1 or 0.
- Scores edited in Inspect AI are not used. Inspect keeps a label only when a person changes a score, so they would be mostly disagreements.
- A labels file takes the same answer column names as a results file (`response`, ...). One with two label columns, both `output` and `answer`, or both `input` and `question` stops and asks you to keep one.
- A CSV whose notes have line breaks is read, not refused.
- A row with more cells than the header stops and names the line. A model column is read the same way in CSV and JSONL files.
- After `check`, labels for answers your LLM-as-a-judge didn't grade Pass or Fail are sorted as before. `--new --labels FILE` keeps `--labels FILE` in the commands it prints.
- What judgekeeper prints names a path from where you run it, or as `~/...`. On Windows, a command that can't run any other way gives the whole path.
- Lines that name a found file use the same form. A path is never split across two lines.
- No line shows a user name. A folder inside another user's home is shortened (`/…/project/`).
- File names in a terminal are plain text, no longer links. A link hid the whole path, user name included.
- Files in `.judgekeeper/` name paths from the project folder or as `~/...`, never with your user name. Older files still read.
- From `/`, a drive, or the folder above your home, judgekeeper no longer searches the folders below. It asks you to go to your project folder.
- Find skips devices, pipes and folders it can't open.
- Next lines name a command that runs as shown, also when `judgekeeper` is not on the PATH (`venv/bin/judgekeeper`, or `python3 -P -m judgekeeper`). They run on Windows in both cmd and PowerShell.
- Commands name plain `judgekeeper` only when that is the same program you ran. With another judgekeeper on the PATH, they name yours.
- A line that says to run a command in your project folder, or sends you to another folder, names the program and the folder as they are from there.
- On a project with scores, every printed command keeps the pass mark in use once there is a result, also after `--stop`.
- report.html and the files in `.judgekeeper/` name the program plainly, and report.html says when you started judgekeeper another way. Stop lines name the program as you started it.
- A folder with a project file (pyproject.toml, package.json, .git, ...) keeps its own marks and never reads the project above it. New results in a folder of their own get their own `.judgekeeper/`.
- A project folder given from another folder is read as the project. Results of the same eval, in the same folder as the marked results, use those marks from whichever folder you run judgekeeper.
- Another eval in that folder is never read or marked. judgekeeper says so and keeps reading the marked file, and `check FILE`, `mark FILE` and `fix FILE` on it exit 3.
- `--stop` also closes a page opened from the folder right below.
- On the marking page, a key pressed the moment a new answer shows, or as the welcome box closes, marks nothing. The welcome box shows while the project has no answer marked or skipped yet, on any port and in any browser.
- Long file names and commands wrap on the marking page. When most marks took under a second, the pages say so.
- A mark the page can't save says how to open it again. There is no welcome box once every answer is marked.
- For your own results file, the page names your LLM-as-a-judge the way the terminal does. Z after changing a mark puts back the earlier mark.
- The marking page's footer names the project folder. A page left open closes when `check` switches to a new LLM-as-a-judge.
- If `.judgekeeper/marks.jsonl` ends in a cut line, the next mark goes on a line of its own and is kept.
- An LLM-as-a-judge that gave every answer one grade gets its result at the first mark the other way.
- `fix` says which marks it used and how many are kept aside. It says to keep the old rule when the marks can't settle it, and names only the new results file in its next step.
- "Tell judgekeeper why you disagree" counts only disagreements with no reason yet. `fix` never asks for more marks than there are answers left.
- `fix` never suggests a pass mark that `check` would call worse, or one a check already found worse. `fix --port` or `--no-browser` says `fix` opens no page.
- mistakes.md names a typed reason by its words, keeps the rule you marked with, and calls a word common only when it is.
- A file graded with the same rule and model as one tested before gets that result. `fix` says on how many answers kept aside its grades differ.
- With Inspect AI, the command to grade your log again is one command. The lines on grading again link the eval tools page on GitHub.
- promptfoo's regrade.yaml keeps the grader's settings (temperature, max_tokens, ...), but never a field that may hold a key. It holds each answer word for word as marked.
- After "Safe to try" with promptfoo, `fix` says to copy the new rule from `.judgekeeper/fix/regrade.yaml` into your promptfoo config.
- When the numbers include marks you looked at to write the new rule, the result page, report.html and the terminal say so under the verdict.
- `check --pass-if RULE` re-checks the pass mark `fix` suggests on your marks. Once `check` switches to it, later `check` and `fix` runs read with it, and `mark` and a plain `judgekeeper` ask for the pass mark again with it as the default.
- A `mark` run on an older results file names the file your last check read in every command it prints.
- The `check` verdict starts "Compared with before:" and names the side that got worse. The worst end of a drop range is rounded up.
- When `check` changes your result, it says the new one, and if that is too early to tell, says to mark more. Its next step names a new results file, never the same one again.
- For a file with only some of your marked answers, `check` says to grade every marked answer again. "Your eval wrote new answers" is said only when it did.
- With results in two folders, `check` names a command for each. A missing file is named with its folder.
- After a Worse or Not sure check, or a check of a results file outside your project, the next runs name the right LLM-as-a-judge and the right next step.
- A plain `check` reads the file your last check read, as a plain `judgekeeper` does, unless your eval wrote newer results. A file outside your home folder is kept by its whole path for this, one in another person's home folder by its name only, and `check` says so.
- After `check` switches to a new LLM-as-a-judge that graded only some of your answers, marks on the other answers wait. They are kept, never counted with an older grade, and counted once `check` brings the new grades, each with its own reason, score and fingerprint.
- The terminal and every page say how many marks wait and what to do. Nothing asks you to mark answers whose marks could only wait.
- `check` on results graded again with the same model and rule compares them when grades on your marked answers changed, and says that your LLM-as-a-judge doesn't always grade the same answer the same way.
- A plain `judgekeeper` that reads a newer results file than last time says which one. "Your answers were graded again" is said once for new results, and never when the same results are read again.
- Some newer results count only once `check` switches to their grades. For these, with any eval tool, judgekeeper says whose grades the numbers still use and names the `check` that compares them (after a check found them worse, that check instead).
- A new `--pass-if` or LLM-as-a-judge given before any mark reads the results again at once. Without a terminal to ask in, the pass mark question names the pass mark in use.
- history.jsonl keeps each result's verdict.
- Ctrl-C always stops with exit code 130 and no Python traceback, also while judgekeeper starts or an Inspect AI log is read. It prints "Stopped." and a Next: line, unless the run had already printed its Next: line.
- An Inspect AI `.eval` log whose header lists no sample ids (one written with inspect_ai's `write_eval_log`) is read. judgekeeper reads the samples it holds.
- Large runs are faster. Marks and answers are read once per run.
- `record()`, `jk_record.py` and `jk_record.ts` name their records `LLM-as-a-judge` by default. Older records still read.
- The README and the start page now cover the MLflow and Inspect AI extras and `--no-browser` for coding agents.
- The reference says what 1.1.0 changed: marks that wait, starting from `/`, labels file rules, the promptfoo re-grade file, and `check --pass-if`.

## 1.0.2 (2026-10-31)
- The marking page's progress bar follows how close your result is, and a "Your result is ready" box tells you when it is.
- The result page says what is saved and what to do next.
- The result page explains why you can add a reason when you disagree, and what is hidden on purpose.
- The two main lines, "When you say Pass" and "When you say Fail", are shown open.
- Bold text and bullet lists in answers show on the marking page and in report.html (not yet in the live result page's rows with a reason box).
- `judgekeeper fix` writes a ready re-grade file for promptfoo (`.judgekeeper/fix/regrade.yaml`) and says the three steps to use it.
- Re-check says to grade your marked answers again, and when your eval wrote new answers it points you to the same steps.
- Re-check says "Better" when a group agrees with you clearly more.
- `judgekeeper fix` shows how the old and new rule agree with you on Pass and on Fail.
- The terminal says "Opening the marking page in your browser…" before it opens it.
- A printed link you asked for gets a softer note.

## 1.0.1 (2026-10-31)
- ™ on the judgekeeper name and logo in the README, on the website and on the marking and report pages, with the trademark notice at the end of the README. The README title's ™ is shown small.
- The example model names are neutral (`my-judge-v1`, `my-judge-v2`), and the example with two LLM-as-a-judge setups on JailbreakBench is now in `docs/examples/jailbreakbench-setups/`.
- The demo is recorded again, with the new frame and the ™.
- Wording fixes in the docs and the examples, and a line for people who use a coding agent, in the README and the Guide.
- No change to what judgekeeper does.

## 1.0.0 (2026-10-30)

The 5 steps: Find. Mark. Measure. Fix. Re-check. In your project folder, in its virtual environment, run `pip install judgekeeper`, then `judgekeeper`; or run `uvx judgekeeper`, which needs no virtual environment.

- `judgekeeper` finds your eval results and their LLM-as-a-judge: promptfoo, DeepEval, Inspect AI, MLflow, a CSV, TSV or JSONL file, or `judgekeeper.record()`.
- You mark answers Pass or Fail in your browser, with the grade hidden. The page accepts marks only from itself, so other websites can't send marks. A program already running on your computer could, just as it can edit your files.
- Then see how often your LLM-as-a-judge agrees with you: TPR and TNR with ranges, and kappa.
- `judgekeeper mark` marks more answers.
- `judgekeeper fix` shows where your LLM-as-a-judge goes wrong and keeps half your marks aside. Grade the marked answers again with your new rule in your eval tool, then `judgekeeper fix <new results file>` tests it on the marks kept aside.
- `judgekeeper check` re-checks it on your marks, from your new results, when something changes: its model, rule, grading prompt, pass mark or temperature, your eval tool's version, and more (the reference lists them all).
- `fix` and `check` find the answers you marked by their text and question. An answer kept aside that a new rule leaves ungraded counts as its mistake.
- judgekeeper only reads files. It never runs your eval tool, makes no AI call and needs no API key.
- It hides keys in what it prints and writes: the key variables in your shell, your project's `.env` and `.env.*` files and promptfoo's `env:` block, and anything shaped like a key.
- Very large Inspect AI logs and MLflow stores are refused with the limit named; the reference lists the limits.
- Reading results: a results file with a `score` column and no verdict column is read with `--pass-if`, or judgekeeper asks for a pass mark (exit 3), and the website's browser check says the same. A promptfoo assertion's `threshold` is its pass mark. In a file of your own format, the model field inside the judge object (`judge.grader`, ...) is offered as the model and written into every judgment's fingerprint, and a `response_time` column is not a second answer. A folder with results in two or more folders below it stops (exit 3) and names them. Long files no longer take time that grows with the square of their size. A CSV or TSV file with scores reads answers that run over many lines, and a quote that never closes, or closes only on a later row, stops with its line named, in the tool and the browser check. In the browser check, plain 1 and 0 scores count no Pass or Fail until a pass mark is given.
- `fix` and `check`: a `fix/split.json` changed by hand stops `fix` (exit 2, Next: `fix --new`). `check` on the results your marks were made from says "back to the one you marked with" every time, not "Worse" from the second run on. A DeepEval GEval's rule leaves out the steps its model wrote for each answer, so a plain re-run no longer says "rule changed". A model given later with `--judge-model` is written into the marks and the history too, and a new results file with its own model column is read (`check` names a model change). "Worse" next to a group that rose says which group dropped. With a wrong MLflow scorer name, `fix` and `check` give the same next step. The README, the reference and SECURITY.md say what the code does.
- Marking page and exits: `--wait` keeps the page open until Ctrl-C (exit 130) and leaves no lock; a second run opens no new tab and says the page is already running; a plain run reuses the `--label-map` kept with your marks; keys pressed while a mark is saved act once it is saved; a save with no answer after 10 seconds says it wasn't saved; only `http://127.0.0.1:<port>` may send marks. A file judgekeeper guessed and can't read exits 2, and Ctrl-C, `--debug` and `--version` keep their exit codes when the output can't be printed.
- Removed since 0.1.3: every 0.1 command, the built-in runners that called an AI, the pytest plugin, the GitHub Action and the agent skill.
- The license is now Apache-2.0 (was MIT).

Earlier versions (0.1.0 to 1.0.0b1) are no longer on PyPI.

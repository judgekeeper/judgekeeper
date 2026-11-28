# An agent-as-a-judge's first wrong step, against people's, on AgentProcessBench runs

People marked the first wrong step in 250 agent runs. A Claude agent-as-a-judge read the same runs, with no reference answer, and picked the first wrong step of each (0 means all fine). `judgekeeper steps` measured how often the two agree, on the 249 runs both labelled.

## The result

| | Agent-as-a-judge agrees with the people | Range |
|---|---|---|
| Runs the people say went wrong | 175 of 182 (96%) | 92% to 98% |
| Runs the people say were fine | 47 of 67 (70%) | 58% to 80% |
| Kappa | 0.71 | 0.58 to 0.80 |
| Same first wrong step (on 175 runs both say went wrong) | 100 of 175 (57%) | 50% to 64% |
| Within one step | 123 of 175 (70%) | 63% to 77% |

Kappa 0.71 (row three) is agreement beyond what chance would give: 0 is chance, 1 is full agreement. Each range is where the true value likely is.

This is what `judgekeeper steps label-studio-export.json --reviewer guesses-setup-a.jsonl` printed, in `outputs/steps.txt`. `outputs/result.json` holds only the numbers and the agent-as-a-judge's fingerprint.

## What it shows

- The agent-as-a-judge finds most runs that went wrong. But it also says 20 of the 67 runs the people called fine went wrong.
- When both say a run went wrong, it points at the same first wrong step a little more than half the time.
- This is one run of one agent-as-a-judge. How much a second run would change its picks is not measured here.

## How it was set up

- The runs: the `gaia_dev` runs of AgentProcessBench ([arXiv 2603.14465](https://arxiv.org/abs/2603.14465)). The dataset card says MIT; the GitHub repository has no LICENSE file. `load.py` downloads one pinned file, checks its SHA-256, and writes outside the repository. The dataset is not in this repository.
- A step is one agent turn with its tool calls and results. Step N is `steps[N - 1]` in `runs.jsonl`.
- The people's label is the smallest step number the dataset marks wrong (-1), or 0 if none is. A neutral 0 label is not wrong. In the Label Studio export it is a number region `first_wrong_step`.
- The agent-as-a-judge is `claude-sonnet-5-5`, effort high, with `prompt.txt` word for word, through the Anthropic API (`grade.py`). The API takes no temperature for this model, so none was set. Its picks are in `guesses-setup-a.jsonl`, read with `--reviewer`. The grades and fingerprints are in `grades-setup-a.csv`.
- Dates: the agent-as-a-judge made its picks on 2026-11-22. What judgekeeper printed (`outputs/`) was recorded from those picks with judgekeeper 1.5.0.

## Errors

- 250 runs were asked and 249 graded. One run (id 349) was too long for the model's context window. It is recorded as an error (`too_long`) and was not cut down or asked again. judgekeeper printed "Left out: 1 with no pick from this agent-as-a-judge".
- No refusals and no unreadable replies.

## Limits

- One agent-as-a-judge, one run, and a prompt we wrote. The agent-as-a-judge is not told the correct answer, which the people may have seen.
- The people's labels are the dataset's. How many people labelled each run, and how often they disagreed, is not in this file.
- The fingerprint in `result.json` is full except temperature (the API takes none).
- No task or step text is in the repository.

## Run it again

```
pip install anthropic
python3 -I load.py OUT
ANTHROPIC_API_KEY=... python3 -I grade.py --runs OUT/runs.jsonl --setup a --out OUT
python3 -I load.py OUT --guesses OUT/guesses-setup-a.jsonl
mkdir project && cp OUT/label-studio-export.json OUT/guesses-setup-a.jsonl project/ && cd project
judgekeeper steps label-studio-export.json --reviewer guesses-setup-a.jsonl
```

The grading calls cost money, and the agent-as-a-judge may pick differently the second time.

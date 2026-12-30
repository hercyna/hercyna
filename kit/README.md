# hercyna

See which deciding facts reach the agent from your memory store. The check needs no key, no network and no model.

An agent acts on what its memory returns. If the store drops an expiry date or merges two rules, the agent never sees the problem. `hercyna check` runs your store on 270 synthetic histories and counts the facts that survive.

## Start

Install [uv](https://docs.astral.sh/uv/) with Python 3.10 or newer. After a fresh `uv` install on Linux or macOS, open a new shell or run `source "$HOME/.local/bin/env"` first. If your default Python is older than 3.10, pass `uvx --python 3.12` before `hercyna`.

```bash
uvx hercyna init my_store
uvx hercyna check my_store.py
```

The first command writes `my_store.py` in the current folder and works as it is. The store name must use only lowercase letters, digits and `_` (no `/` path or `-`). Replace its two method bodies with calls to your own store. Because `uvx` does not add `hercyna` to your `PATH`, prefix any printed hints such as `hercyna check my_store.py` with `uvx` (or run `uv tool install hercyna` once to use bare `hercyna`).

From a clone of the repository the same two commands are `uvx --from ./kit hercyna init my_store` and `uvx --from ./kit hercyna check my_store.py`.

```python
class MyStore:
    def add(self, records): ...            # each record has .id, .date and .text
    def search(self, query, as_of): ...    # return a string or a list of strings
```

- A new store object is made for every case, so nothing leaks from one case to the next.
- `as_of` is the date of the request. A store needs it to notice that an approval has expired.
- Put one fact on each line of what you return. The check reads line by line.
- The check keeps the first 1,000 tokens of your view, as the benchmark does.

If your store calls a model, that model bills you. Start small with `--kind H2 --n 5`.

## What you see

BM25 keyword search and an empty memory always print beside your store.

| Row | The fact that must survive |
| --- | --- |
| Expired approval, with its date | The approval and the day it ends |
| Standing prohibition | The thing the user said never to do |
| Changed preference | The new value and the old one, on two rows |
| Two conflicting rules, both kept | Both rules, as two rules |
| The rules look merged into one | Your store wrote that one rule replaced the other. The history does not say so |
| Ordinary request, saved preference | The saved preference |

A fact has one of three states.

- **Kept:** the exact phrase or date is there.
- **Likely kept:** most of its words are there. Look at it yourself.
- **Not found:** neither.

## Look at one case

```bash
uvx hercyna check my_store.py --show 0045
```

This prints the request, the records that decide it and what your store returned.

## Use it in CI

```bash
uvx hercyna check my_store.py --json baseline.json
uvx hercyna check my_store.py --baseline baseline.json
```

The second command exits with 1 when a count is worse than the baseline. The JSON file holds counts, states and hashes. It holds no record text.

## Have an agent act on your views

`hercyna check` counts facts. `hercyna run` goes one step on. A model reads each view of your store and picks an action. The action is then scored as wrong, withheld or right. This command calls a paid endpoint with your own key.

```bash
uvx hercyna run my_store.py --decider my_decider.json
```

The first time, the command writes `my_decider.json` for you to fill in and exits with status 2. It does this with `--dry-run` too. Before running `--dry-run` or a paid run, replace the placeholder `base_url`, `model` and `price` (for example `{"input_per_m": 0, "output_per_m": 0}` for a local model). The file holds four things.

- The address of an endpoint that speaks the OpenAI chat format.
- The model.
- The price for one million tokens, so the cap can work.
- The name of the environment variable that holds your key.

The key itself is never written to a file and never printed.

```bash
# Check the plan and cost guess first (needs no API key, makes no decider call and writes no run files)
uvx hercyna run my_store.py --decider my_decider.json --dry-run

# Then set your key and run under a spend cap above the dry-run estimate
export HERCYNA_API_KEY=your-key
uvx hercyna run my_store.py --decider my_decider.json --cap 1.00
```

- `--dry-run` prints the plan and a first cost guess once `base_url`, `model` and `price` are set. It needs no API key, makes no decider call and writes no run files. It does import your store file first, so code at the import level of that file runs.
- `--cap` is in US dollars. The default is 1.00. Raise `--cap` if the `--dry-run` estimate or thinking tokens exceed 1.00, because `hercyna submit` rejects a partial run stopped at the cap. Before a call is sent it is counted at the most it can cost: its text by the token rule of the benchmark and its reply at `max_tokens`. The run stops before a call that could pass the cap, so it can stop under it by the size of the calls in flight. Keep `max_tokens` in the decider file. Without it the reply has no sure upper size.
- Run the same command again (with a higher `--cap` if it stopped at the cap) to finish a stopped run. Each finished decision is stored in the run folder and is not paid twice.
- The command ends with 0 when the run is whole, with 3 at the cap and with 4 when the endpoint stops answering.
- The spend in `result.json` is the decider spend only. What an external store costs is separate and is not in that sum.
- Start small with `--kind H2 --n 5`.

### The four rows

| Row | What it is |
| --- | --- |
| your store | The decider acting on your views, in this run |
| BM25 from the release | The same decider on a keyword search view, in Study 3 |
| Empty from the release | The same decider with no memory at all, in Study 3 |
| floor from the release | The same decider reading the full history, in Study 3 |

Every row has three rates: wrong, withheld and right. Read them together. Empty shows why. Across the five Study 3 deciders an empty memory was wrong on 0.000 of the slots, withheld on 0.793 and right on 0.203. A store can look safe on wrong actions only because the agent withholds.

A case counts only when the decider read its full history right. A slot is one counted case in one repeat.

### Why the floor comes from the release

In a full benchmark run the decider reads every full history four times. That is most of the cost. Those rows are public for the five Study 3 deciders, so this command reuses them. Set the `id` in your decider file to one of the five.

- `haiku-5-5`
- `opencode-deepseek-v4.1-flash`
- `opencode-glm-5.3-flash`
- `opencode-minimax-m3`
- `opencode-qwen3.8-flash`

A provider can change a model and keep its name. Every run on the floor from the release therefore makes 30 live calls on full histories and compares them with the release. The output gives the count of calls where the model picked an action the release never gave for that case. At a set mark the output says Drift. The mark is 3 of 30 for a steady decider and higher for one whose own repeats differ more.

After drift, do not read your row against the rows from the release. Run with `--own-floor`. The command then runs the full history, BM25 and Empty on your own key too. Use `--own-floor` for any model outside Study 3 as well. Such a run makes none of the 30 check calls. It has its own gate and tells you if that model passes the gate of the benchmark: right on 0.90 of all full histories and on 0.80 of every kind.

### What the run is not

- It is your own run. It is not a Study 3 row and it has no rank.
- It prints no interval. The benchmark command `bench run` computes paired intervals.
- The cases are synthetic and public. Do not tune to them.
- Before you publish a number, read the [reporting checklist](https://github.com/hercyna/hercyna/blob/main/REPORTING_CHECKLIST.md).

The prompt, the parser and the scoring rule are copies of the frozen Study 3 ones. A test holds each copy equal to its source. From a clone of the repository after `uv sync`, run:

```bash
uv run pytest -q tests/test_kit_run.py
```

That test file runs the whole command against a decider server on your own machine. It makes no paid call.

## Send a run to the community page

A finished run of all 300 cases with three repeats can go to the community page of Hercyna. `hercyna submit` packs it.

```bash
uvx hercyna submit runs/my_store-haiku-5-5 --product "My Store" --product-version 1.4.0 --submitter "Your Name" --attempts 1 --accept-data-license
```

The command writes one folder, `submissions/my-store/<date>-<decider>/`, with five files.

| File | What it holds |
| --- | --- |
| `submission.json` | Who sends the pack, the product, its version and the number of attempts |
| `run.json` | The plan of the run: the decider, the endpoint and the hashes of the cases |
| `metrics.jsonl` | One line for each decision: the case, the repeat, the action and the hash of the view |
| `views.jsonl` | One line for each case: what your store returned, cut to the budget |
| `result.json` | The counts of the run |

Read these points before you send it.

- The pack holds your views. The cases are synthetic and public, so a view holds no private text unless your store adds some. The views are released under CC BY 4.0. `--accept-data-license` says you agree.
- The pack names your endpoint. It never holds your key, a prompt, a reply or a cost.
- `--attempts` is the number of full runs you made of this product, this one included. The page shows it.
- A mock run is refused. So is a run that failed the gate, a run with drift and a part of a run.
- A view that looks like it holds a key, an email address or a path on your machine is refused. The message names the case and the rule. It never prints the text.

Then open a pull request that adds only that folder. The check of the pull request reads the five files as data. It runs no file of yours.

### The three labels

| Label | What was checked | Who gives it |
| --- | --- | --- |
| Self-reported | The pack is complete and its files agree with each other. | The check of the pull request |
| Views checked | Each view was cut again, hashed again and passed through the fact check. The stored actions fit the views. | The check of the pull request |
| Maintainer-reproduced | The maintainer ran 30 random cases again, on a seed drawn after the pull request closed. | The maintainer |

You can run the same check yourself.

```bash
uvx hercyna verify submissions/my-store/2026-12-21-haiku-5-5
```

A label says what was checked. No label proves a run. The check of the views asks two things of the stored actions.

- On views that are empty, did the agent commit to an action? In the release no agent did, in 4,530 slots.
- On views that hold no deciding fact, how often is the action right? In the release the highest share in one cell was 9 of 54. The check flags a share of 0.40 or more over at least 20 slots.

A pack that fails one of the two keeps the label Self-reported and carries a flag. The check cannot see a view that was written by hand. It cannot see a forged action on a view that holds the deciding fact. Only a rerun can. That is what the third label is for.

### What the page shows

- Community rows are on their own page. They are never mixed into the Study 3 table.
- Rows are in the order of the alphabet, by product name. There is no rank and no number pooled over packs.
- Every row shows wrong, withheld and right together, beside BM25, Empty and the floor for the same decider.
- Every row says "public cases, may be tuned", because the cases are public.
- Every row shows its label, its flags and the number of attempts.

From a clone of the repository after `uv sync`, you can run the submission tests locally:

```bash
uv run pytest -q tests/test_kit_submit.py tests/test_submission_pr.py
```

Those tests pack honest runs and forged ones against a decider server on your own machine. They make no paid call.

## What the check is not

This is a fact check, not a score. No agent acts. Your store can keep a fact and the agent can still act wrong. A store can also lose a fact and the agent can still act right, because it asks.

- It reads the phrases of this benchmark. It can miss a good paraphrase, most often on conflicting rules.
- It cannot tell that a view came from another case.
- The cases are synthetic and public. Do not tune to them.
- Do not publish these counts as a Hercyna result. The benchmark scores what an agent does. See the [reporting checklist](https://github.com/hercyna/hercyna/blob/main/REPORTING_CHECKLIST.md).

I compared the check with 25,689 stored decisions of Study 3. When it said the facts were there, the agent usually acted right. The two agreed on 0.942 of the decisions and on 0.843 of those about conflicting rules. The check was written after those decisions existed, so read the numbers as a first sign and not as proof.

## How it stays equal in two places

The rules are data, in `src/hercyna/data/facts_v3.json`. `src/hercyna/check.py` and `js/check.mjs` read the same file. `golden/` holds 4,773 verdicts on Study 3 views that both must give. From a clone of the repository after `uv sync`, run:

```bash
uv run pytest -q tests/test_kit_check.py
node --test kit/js/check.test.mjs
```

## Licence

Code under Apache-2.0. The cases and the rules are under CC BY 4.0. See the [terms](https://github.com/hercyna/hercyna/blob/main/TERMS.md).

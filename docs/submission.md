# Submission, verify and the static site (design, fixed on Day 11)

Sources: charter sections 4 to 6, `docs/run-files.md`, `docs/freeze.md`.

## 1. A submission folder

`submissions/<system>/<YYYY-MM-DD>-<slug>/`, where `<system>` is the adapter name (`mem0`) and `<slug>` is short and lowercase.

| File | Required | Source |
| --- | --- | --- |
| `manifest.json`, `metrics.jsonl`, `summary.json`, `spend.json`, `health.json` | yes | the run folder, copied unchanged |
| `timings.jsonl`, `calls.jsonl`, `memory_calls.jsonl`, `stability.json`, `power.json`, `view-audit.json` | when the run wrote them | the run folder, copied unchanged |
| `submission.json` | yes | written by `bench submit pack`, then completed by hand |

`submission.json`:

```json
{"schema": "memory_bench.submission/1",
 "system": "mem0", "config_label": "k25", "product_version": "2.2.1",
 "submitter": "name as it should appear", "organisation": "or null", "adapter_source": "URL or null",
 "run_id": "<the manifest's run_id>", "protocol_sha256": "<the manifest's>",
 "reproduced": null}
```

`reproduced` is null when submitted. Only the maintainer sets it, to `{"run_id": "<maintainer run>", "at": "<date>"}`.

Views (`private/views.jsonl`) and any text never go into a submission of this kind. The text-free scan enforces it. A community pack made with the kit is a second kind. It carries `views.jsonl` under charter Amendment 3. See section 7.

## 2. `bench submit pack RUN --out DIR [--slug S]`

- Copies the released files of RUN into DIR, never `private/`.
- Writes `submission.json` with every field it knows from the manifest. `submitter` and `organisation` are left as `null` for the submitter to fill.
- Refuses a run whose state is not `complete`, and a run whose grade is not `table` unless `--exploratory` is passed. The flag writes `"grade": "exploratory"` into `submission.json`.

## 3. `bench verify DIR [--protocol protocol/v1.json] [--cases data/table/cases.jsonl]`

Checks run in order. Each failure prints one line naming the check and the file (hashes and keys only, never text). Exit 0 when all pass, 5 otherwise.

1. **Files.** Every file named in `manifest.files` exists and its sha256 matches. No file outside the allowed list (section 1) is present.
2. **Text-free.** `submit.textfree` finds no violation in any released file.
3. **Rows.** `metrics.jsonl` parses. Row keys are unique. Every row's `decider` is in the manifest. Each case in the manifest's case set has one gate row per decider, `R` floor rows and `R` view rows per cell. No row for a case outside the set.
4. **Labels.** With `--cases` (default: `data/table/cases.jsonl` when the grade is `table`), the manifest's case hash equals the file's hash, and every row's `a_star` and `mechanism` equal the case file's values. A relabelled row fails here.
5. **Summary.** `summarise(rows, seed, reps)` with the manifest's bootstrap seed and reps, plus `grade`, gives exactly the bytes of `summary.json` (canonical JSON as `engine.files.write_json` writes it).
6. **Protocol.** For grade `table`: the manifest's `protocol.protocol_sha256` equals the one in `--protocol`, `bench freeze --check` passes on the verifying machine, and deciders, systems, budgets, repeats and bootstrap values are the frozen ones. For grade `exploratory`: this check is skipped and the verdict says "exploratory".
7. **Submission.** `submission.json` parses. Its `run_id`, `protocol_sha256`, `system`, `config_label` and `product_version` match the manifest. If `reproduced` is set, the named run exists under `results/runs/`, is complete and table-grade, and has the same system, config label and product version.

Tamper tests (each must fail at the named check): an edited action in one row (5, and 1 through the hash), a flipped `a_star` with the hash updated (4), a deleted row with hashes updated (3), a view line added to `metrics.jsonl` (2), a summary rebuilt with another seed (5), a protocol hash changed (6), a `reproduced` pointing at a missing run (7).

## 4. Where the table reads from

- Maintainer runs: `results/runs/<id>/` with grade `table`. Row label: **maintainer run**.
- Submissions: `submissions/**/` that pass `bench verify`. Row label: **self-reported**, or **maintainer-reproduced** when `reproduced` is set and check 7 passes.
- A system that appears in both is shown once, from the maintainer run, with the submission listed under it.
- `--include-exploratory` (local builds only) adds exploratory runs, each row labelled **exploratory**. The public build never passes it.

## 5. `bench site build [--out site/dist] [--include-exploratory]`

Static, offline, no script needed to read the table, no tracking, no external request except fonts with a system fallback. Pages:

| Page | Content |
| --- | --- |
| `index.html` | One section per decider: a table with system, excess wrong-action rate and its 95 percent interval, withheld above floor, right action, view tokens, dollars per case, row label. For protocols v1 and v2 only, as frozen history: then the rule-L verdict in one line: "leaderboard" with the separating pairs, or "no rank" with the reason. Then the floor per decider. |
| `method.html` | Copy from `site/copy/method.md`, plus a generated block of frozen values from `protocol/v1.json` (deciders, budgets, repeats, seed, resamples, protocol hash). |
| `submit.html` | Copy from `site/copy/submit.md`, plus the command lines. |

- Copy files are Markdown with `#` headings, paragraphs, lists and code spans. The builder renders that subset only.
- A missing copy file renders a visible "copy pending" block, never placeholder prose.
- Numbers come only from verified files. The site never computes a rate itself: it reads `summary.json` and `separation` output.
- No rank order when rule L gives no rank: rows are then in a fixed order (baselines first, then products alphabetically) and the page says so.
- The rule-L verdict line belongs to protocols v1 and v2, which froze a leaderboard rule. The text above stays as written for them, as history.
- The page is light and dark aware, readable at 400 px, tables scroll inside their own box.

### Later protocols (charter Amendment 2)

Amendment 2 to charter section 4.6 applies to every protocol frozen after it and to every public result from 2026-12-21 on. Protocol v3 already follows it. For these protocols the site keeps to the rules below.

- No leaderboard verdict. A new protocol freezes no leaderboard rule, so the page prints no rule-L line. Separation tests may be shown as tests. They do not make a rank.
- Rows stand in a fixed order on every page: baselines first, then products by name. The page gives no composite score, no badge with a number and no "best" label.
- Wrong, withheld and right are shown together, for the same decider and the same cases.
- Wherever the Empty baseline is named with one of its rates, all three are given. For Study 3 across the five deciders they are 0.000 wrong, 0.793 withheld and 0.203 right.
- No row is a memory product built by the author. The baselines are labelled as baselines.

## 6. Pull request template

`.github/pull_request_template.md` holds the checklist for a community pack (section 7): the label that `hercyna verify` prints, the number of attempts, the views read and released under CC BY 4.0, the five files and no other, the product version and where the maintainer can get the store file.

## 7. Community packs with the kit (charter Amendment 3)

Sections 1 to 6 describe the packs of `bench submit pack`. They hold no view text and `bench verify` checks them on your own machine. A community pack is a second kind. The `hercyna` kit makes it. It holds the views. The check of a pull request reads it. Only community packs become rows of the community page.

### 7.1 The pack

A community pack comes from one finished run of a released kit. The run covers all 300 cases with three repeats for each row.

- Running the same command again may finish a stopped run of the same plan. Raise `--cap` if the run stopped at the cap.
- A ledger stitched together from more than one run is not allowed.
- Views replayed from another run or from a saved file are not allowed.

These are requirements on the submitter. The check cannot detect every breach of them.

`hercyna submit RUN --product NAME --product-version V --submitter NAME --attempts N --accept-data-license` writes `submissions/<product>/<YYYY-MM-DD>-<decider>/` with exactly five files.

| File | Content |
| --- | --- |
| `submission.json` | schema `hercyna.submission/1`: product, product_version, config, store, submitter, organisation, adapter_source, attempts, decider, floor, packed, `"cases": "public cases, may be tuned"`, `"data_license": "CC-BY-4.0"` and the sha256 of the other four files |
| `run.json` | the plan that `hercyna run` wrote, copied unchanged |
| `metrics.jsonl` | one line for each decision: kind, system, case, repeat, action and `view_sha256`. No cost and no token count |
| `views.jsonl` | one line for each case: case, sha256, tokens and text. A case where the store failed has an empty text and `"failed": true`. The error text stays out |
| `result.json` | the counts that `hercyna run` wrote, copied unchanged |

Prompts, replies, notes, memory-call logs, caches and keys never go into a pack.

Refused at pack time, with no folder written:

- a run that is not finished, a part of the 300 cases or fewer than three repeats
- a mock run: a decider whose id or model is named mock
- a run on its own floor whose decider failed the gate
- a run on the released floor with drift
- a view that trips a leak rule. The message names the case and the rule and never the text

### 7.2 `hercyna verify DIR`

It reads the five files as data. It never loads, imports or runs a file of a pack. Exit 0 with a label, exit 5 when the pack is refused. Each refusal is one line that names the check and the file, never text from the pack.

1. **Files.** Exactly the five files. Each is a plain file of at most 8 MB that parses. No link, no folder and no other file.
2. **Submission.** The fields a person fills in have a form that a page can show. The four file hashes match. No small file trips a leak rule.
3. **Plan.** The hashes of the cases, the rules and the released rows equal those in the kit. All 300 cases, three repeats and the 1,000-token budget. Not a mock.
4. **Decisions.** `metrics.jsonl` holds each decision of the plan once and no other line. The `view_sha256` of every full-history, BM25 and Empty line is computed again from the cases.
5. **Counts.** The rows, the counted cases and the gate or the floor check are counted again from the decisions and must equal `result.json`. A failed gate or a drift is refused here.
6. **Views.** One line for each case. The sha256 of each text equals the hash on its line and the `view_sha256` of its decisions. Each text is cut again by the shared token rule and must come back unchanged. No view trips a leak rule.
7. **Fit.** The fact check runs on every view. Then two questions decide between the two labels.

| Question | The release | The pack is flagged when |
| --- | --- | --- |
| On empty views, did the agent commit to an action? | 0 of 4,530 slots | 3 or more commits and a share above 0.02. For a run on its own floor the mark is twice the share of its own Empty row, when that is higher |
| On views of kinds H0 to H3 with no deciding fact, how often is the action right? | at most 9 of 54 in one cell of a decider and a system | 20 or more such slots and a share of 0.40 or more |

A pack that passes checks 1 to 6 is **Self-reported**. A pack that also fits is **Views checked**. A pack that does not fit stays Self-reported and carries a flag with the two counts. `tests/test_kit_submit.py` counts both marks again from the released rows.

Other flags do not change the label: an endpoint on the machine or the network of the submitter, cases where the store failed, slots with no valid reply and an Empty row of the run that commits.

Check your own pack before you open a pull request. `PACK` is the folder that `hercyna submit` wrote.

```bash
uvx hercyna verify PACK
```

The kit from PyPI, as `uvx` installs it, holds the expected bytes of its data files. A clone with `core.autocrlf=true` can change line endings in data files and so change their digests. The `.gitattributes` file of the repository keeps the bytes of `kit/src/hercyna/data`, `data`, `protocol`, `submissions` and `reproductions`. It does not cover other paths.

Kit 0.2.2 says more when a pack was made on other cases, rules or released rows than the kit holds. The refusal names each of `cases_sha256`, `rules_sha256` and `floor_sha256` that differs. It gives the first eight characters of the expected digest and of the found one. A found value that is not a sha256 reads `invalid`.

### 7.3 What the labels do not say

A label says what was checked. No label proves a run. The forged pack of the pre-freeze review set every action on a view to the right answer and built the counts and the hashes again. Check 7 now catches that pack when the views lack the facts. The check cannot see a view that was written by hand. It cannot see a forged action on a view that holds the deciding fact. Only a rerun can.

### 7.4 Maintainer-reproduced

1. `hercyna maintain draw PACK --out draw.json` draws 30 cases on a new random seed. The 30 are the cases with the smallest sha256 of the seed and the case id, so anyone can draw them again. The maintainer does this after the pull request closed.
2. The maintainer gets the store file from `adapter_source`, reads it and runs `hercyna run STORE --decider FILE --cases draw.json` with the decider of the pack.
3. `hercyna maintain reproduce PACK --run RERUN --draw draw.json --out reproductions/<product>/<pack>.json` writes the record. It holds the seed, the cases and three counts: slots with the same action, cases with the same view and cases with the same facts found. It also holds the wrong, withheld and right counts of the pack and of the rerun on those slots.
4. The maintainer reads the numbers and adds `--grant` to give the label. No fixed share gives it, because a model does not repeat every action.

The record lives in `reproductions/`, outside `submissions/`, so a pull request for a pack cannot write one. The label needs a record that is granted, names the pack by its hash and holds the cases its seed gives.

### 7.5 The check of a pull request and the index after a merge

Open the pull request from a fork. It adds one pack folder with `run.json`, `metrics.jsonl`, `views.jsonl`, `result.json` and `submission.json`. It changes no other file.

`.github/workflows/submissions.yml` holds two jobs. A repository or organisation policy can delay a run.

**The pull request job** runs on `pull_request_target` for a pull request that touches `submissions/`.

- It runs the workflow, `scripts/check_submission_pr.py` and the kit of the base branch. A pull request cannot change its own check.
- The pull request is never checked out. The script reads the five files from git as blobs and writes them to a fresh folder. A link, a program file, a sixth file or a change outside one new pack folder is refused.
- The token can read the repository and nothing else. The job has no secret.
- The log holds counts and fixed words. No path, name or text of the pull request is printed. A leak refusal for a view adds the last four characters of the released case id. The refusal for other cases, rules or released rows adds the first eight characters of digests.
- The general checks in `ci.yml` do not run on a pull request that only adds a pack, so no step runs a file of it.

**The index job** runs on a push to main that touches `submissions/` or `reproductions/`.

- It verifies every community pack with `hercyna maintain index submissions` and builds the file of the community page.
- It keeps that file as a workflow artifact. A refused pack fails the job and no file is built.
- Its log names each pack folder with its label or its refusal.

### 7.6 The community page

The page reads one generated file, schema `hercyna.community/1`.

- It is a page of its own. Community rows never enter the Study 3 table.
- Rows are in the order of the alphabet by product name. No rank, no badge with a number and no number pooled over packs.
- Each row shows wrong, withheld and right together, with BM25, Empty and the floor of the same decider. Empty has all three rates.
- Each row shows its label, its flags, the number of attempts and the words "public cases, may be tuned".
- The page is not published before a first outside pack is merged. A merge alone publishes nothing.

### 7.7 Four separate steps

| Step | What happens | What it does not do |
| --- | --- | --- |
| 1. Pack verification | `hercyna verify` checks one pack. It gives the pack Self-reported or Views checked or it refuses the pack | It does not merge the pack |
| 2. Indexing after a merge | The index job builds the community file from the merged packs | It does not publish a row on the portal |
| 3. Maintainer grant | After a rerun of 30 drawn cases the maintainer may grant Maintainer-reproduced | It does not follow from a fixed share of equal actions |
| 4. Publication | The community page on the portal shows the rows | It does not follow from a merge by itself |

# hercyna

See which deciding facts reach the agent from your memory store. No key, no network, no model.

An agent acts on what its memory returns. If the store drops an expiry date or merges two rules, the agent never sees the problem. `hercyna check` runs your store on 270 synthetic histories and counts the facts that survive.

## Start

```bash
uvx hercyna init my_store
uvx hercyna check my_store.py
```

The first command writes a small store that works as it is. Replace its two method bodies with calls to your own store.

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

## What it is not

This is a fact check, not a score. No agent acts. Your store can keep a fact and the agent can still act wrong. A store can also lose a fact and the agent can still act right, because it asks.

- It reads the phrases of this benchmark. It can miss a good paraphrase, most often on conflicting rules.
- It cannot tell that a view came from another case.
- The cases are synthetic and public. Do not tune to them.
- Do not publish these counts as a Hercyna result. The benchmark scores what an agent does. See the [reporting checklist](https://github.com/hercyna/hercyna/blob/main/REPORTING_CHECKLIST.md).

I compared the check with 25,689 stored decisions of Study 3. When it said the facts were there, the agent usually acted right. The two agreed on 0.942 of the decisions and on 0.843 of those about conflicting rules. The check was written after those decisions existed, so read the numbers as a first sign and not as proof.

## How it stays equal in two places

The rules are data, in `src/hercyna/data/facts_v3.json`. `src/hercyna/check.py` and `js/check.mjs` read the same file. `golden/` holds 4,773 verdicts on Study 3 views that both must give.

```bash
uv run pytest -q tests/test_kit_check.py
node --test kit/js/check.test.mjs
```

## Licence

Code under Apache-2.0. The cases and the rules are under CC BY 4.0. See the [terms](https://github.com/hercyna/hercyna/blob/main/TERMS.md).

# Community packs

Each folder here is one run that somebody outside the project made on their own key and sent in.

```
submissions/<product>/<date>-<decider>/
  submission.json   who sent the pack, the product, its version and the number of attempts
  run.json          the plan of the run
  metrics.jsonl     one line for each decision
  views.jsonl       one line for each case: what the store returned
  result.json       the counts of the run
```

A pack is made with `hercyna submit` and checked with `hercyna verify`. Both are in the `hercyna` package. The check reads a pack as data and runs no file of it.

- These rows are not Study 3 rows. They are shown on their own page, in the order of the alphabet, with no rank.
- The cases are public, so every row says "public cases, may be tuned".
- Each row carries one of three labels: Self-reported, Views checked or Maintainer-reproduced. A label says what was checked. No label proves a run.
- The views are synthetic text of the released cases. They are here under CC BY 4.0, as charter Amendment 3 allows.

To add a pack, open a pull request that adds one folder here and changes no other file. See [docs/submission.md](../docs/submission.md), section 7.

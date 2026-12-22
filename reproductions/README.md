# Maintainer reruns

Each file here is the record of one rerun of a pack in `submissions/`. The maintainer makes it.

```
reproductions/<product>/<date>-<decider>.json
```

How a rerun goes:

1. The maintainer draws 30 cases of the pack. The seed is drawn after the pull request closed.
2. The maintainer runs the store of the submitter on those cases, with the same decider.
3. The record is written here.

A record holds these things.

- The seed and the 30 cases. Anyone can draw the cases again from the seed.
- Slots with the same action, cases with the same view and cases with the same facts found.
- The wrong, withheld and right counts of the pack and of the rerun on those slots.

A pack gets the label Maintainer-reproduced only when its record says `"granted": true`. The record must name the pack by its hash and hold the cases that the seed gives.

A pull request for a pack cannot add a file here. Only the maintainer writes these records.

No fixed share of equal actions gives the label. A model does not give the same action twice on every case. The counts are shown beside the label and the maintainer decides.

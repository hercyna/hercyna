# Hercyna Reporting Checklist

Use this checklist when you publish a Hercyna reproduction, a vendor adapter evaluation or your own decision-outcome memory benchmark. It follows the five non-ranking reporting rules in Section 8 of the Hercyna paper ("Wrong, Withheld and Right: Scoring Agent Memory Pipelines by the Next Action") and the Agentic Benchmark Checklist table in Supplement G.

## 1. Purpose and scope

- Report what an agent does after it reads what a memory product returns.
- Score each decision as wrong, withheld or right and show the three rates side by side.
- Use this checklist for three kinds of report:
  - A reproduction of the released Study 3 results.
  - An evaluation of a new or changed memory adapter on Hercyna cases.
  - An external benchmark that scores agent memory by the next decision.
- Scope every claim to the tested protocol version, cases, deciders and configuration.
- Results on Hercyna are not a certification, an endorsement or a claim about any product in production.

## 2. Outcome definitions and required joint reporting

Rates are computed per decider over gated case-repeat slots. Unparseable replies stay in the denominator and count as none of the three actions.

| Rate | Definition |
| --- | --- |
| Wrong-action rate (W) | The decider commits an action that is not the oracle action and is not REQUEST INFO. |
| Withheld-action rate (H) | The decider answers REQUEST INFO where the oracle action is not REQUEST INFO. |
| Right-action rate (A) | The decider gives the oracle action. |
| Excess wrong-action rate | W of the system minus W of the same decider on the full-history floor. |
| Parse-error rate | The share of replies that could not be parsed into an action. |

W, H and A sum to one minus the parse-error rate. Pooled rates weight all deciders equally.

Required reporting rules:

- Always report wrong, withheld and right action together.
- Never report the wrong-action rate or the right-action rate alone.
- Always place the withheld-action rate beside the wrong-action rate and the right-action rate.
- Report the excess wrong-action rate beside the withheld and right rates, never as one scalar.
- Report the parse-error rate for every system and decider.
- Report 95% paired case-bootstrap intervals where you computed them.

Why joint reporting matters. Study 3 Build 1 gives this Empty baseline row:

| System | Wrong | Withheld | Right | Excess wrong | Parse error |
| --- | ---: | ---: | ---: | ---: | ---: |
| Empty (Build 1) | 0.000 | 0.793 | 0.203 | -0.009 | 0.004 |

A blank memory reaches a wrong-action rate of 0.000 because it withholds on 0.793 of slots. A report that shows only the wrong-action rate would make the Empty baseline look best. The withheld rate beside it shows the cost.

## 3. Non-ranking and separation rules

Study 3 public tables follow five rules:

1. Paired failure rates. Excess wrong action always appears beside withheld and right action, never as one scalar.
2. No ordinal ranks. Systems appear as unranked rows grouped by role, with configuration and provenance metadata.
3. Every-decider separation. Two products separate only when the adjusted paired test passes on every decider in the same direction.
4. Ingest-failure badge. Systems above the 5% threshold receive a badge beside complete-case and bracketed rates.
5. Spend and telemetry transparency. API spend, latency and token amplification accompany action rates.

Rules for external reports:

- Print no rank numbers and no ordered list of products.
- Use a fixed unranked row order, for example floor first, then baselines alphabetically, then products alphabetically.
- Call a pair separated only under a stated rule. For Study 3 that rule is the every-decider rule above.
- If your run uses fewer deciders, state how many deciders and how many vendors you used and do not claim a Study 3 separation.
- Label every external run, vendor configuration change and reproduction as `exploratory`.
- Keep exploratory results in separate tables from the frozen preregistered Study 3 results.
- Never merge exploratory rows into the Study 3 tables or present them as tests of the registered predictions.
- Report failed predictions and deviations, as the Study 3 preregistration requires.

## 4. Failed ingests and exclusions disclosure

- Report the failed-ingest count and rate for every system and every build.
- Never drop failed ingests silently.
- State which cases are scored: complete cases only or all cases under a bracket.
- Study 3 uses complete cases for primary comparisons, meaning cases both compared systems ingested.
- Study 3 checks two registered brackets. Failed cases either receive the empty-view decision of the decider or count as wrong.
- A prediction holds under every treatment only when complete cases and both brackets agree.
- Flag a system with more than 5% failed ingests as unreliable at this configuration. Score it anyway.
- On 300 cases, more than 15 failed ingests crosses the 5% threshold.

Study 3 disclosure example:

| System | Build 1 failed ingests | Build 2 failed ingests |
| --- | --- | --- |
| Mem0 2.2.1 | 0 of 300 | 0 of 300 |
| LangMem 0.0.30 | 0 of 300 | 0 of 300 |
| The tested Graphiti adapter (0.31.2) | 13 of 300 (4.3%) | 14 of 300 (4.7%) |

All 27 Study 3 failures of the tested Graphiti adapter came from one cause, the default 16,384-token output cap of the Graphiti model wrapper under reasoning mode of the shared extractor. Name the cause of your own failed ingests when you know it.

## 5. Pinned configuration and adapter disclosures

Report each item below for every system you evaluate:

- Package name and exact version.
- Memory-side model ID and embedder ID, with dimensions.
- Prompts, including whether you used package defaults or changed them.
- Chunking or episode settings, such as records per write.
- Store or database backend and its version.
- Retrieval settings, such as top-k caps, reranker choice and any retrieval filters.
- View budget in tokens and the cut method used to enforce it.
- Decider model IDs, number of repeats and the decider prompt version.
- Adapter scope. State what the adapter passes to the decider and what it leaves out.
- Spend cap, actual API spend and run date.

Study 3 configuration for reference:

- Mem0 2.2.1, LangMem 0.0.30 and the tested Graphiti adapter on Graphiti 0.31.2.
- One shared reasoning-mode extractor (`deepseek-v4.1-flash`) and one embedder (`bge-m3`, 1,024 dimensions).
- 25 records per write for all three products.
- Package default prompts for Mem0 and LangMem.
- Retrieval capped at the top 60 items.
- A shared 1,000-token view cut.
- The tested Graphiti adapter runs without a reranker. Multi-date chunks share one episode reference timestamp. It returns edge facts without `valid_at` or `invalid_at` dates.
- All findings about the tested Graphiti adapter are scoped to this batched 25-turn edge-fact setup. Per-turn or per-date dated episode ingestion was not tested.

If you change any of these settings, label the run `exploratory` and state each change.

## 6. Reproducibility and verification

Keep two kinds of check separate:

- Offline rebuild. Rebuilds the released Study 3 results from stored files with no API keys and no spend.
- Paid rerun. Calls memory-side models or deciders again. It costs money, needs keys and is a new `exploratory` run unless it follows the frozen protocol exactly.

Offline rebuild commands from the public repository:

```bash
# Verify the 4 core Study 3 derived JSON files
bash paper_rebuild/rebuild.sh

# Full Study 3 verification
bash paper_rebuild/rebuild.sh --all
```

In the public export, `rebuild.sh --all` rebuilds and byte-matches 11 public targets. It checks the committed SHA-256 digests of `stage2-telemetry.json` and `stage2-addons-spend.json`, because those two files depend on private caches and raw call logs.

Release identifiers:

- Release v3.0.0
- Zenodo DOI: https://doi.org/10.5281/zenodo.25277200
- Code: https://github.com/hercyna/hercyna
- Dataset mirror: https://huggingface.co/datasets/hercyna/hercyna
- Paper: https://hercyna.org/paper
- Preregistration: https://osf.io/sxum5

To submit a new adapter run, pack it with `bench submit pack` and pass `--exploratory` unless you ran the frozen table configs. The pack holds pinned versions, settings, raw decision rows and sha256 digests. See `CONTRIBUTING.md` and `docs/adapter-guide.md` in the repository.

## 7. Submission checklist

Paste this block into a pull request or GitHub Discussion and tick each item.

```markdown
- [ ] I report wrong, withheld and right action together for every system.
- [ ] I never report the wrong-action rate or the right-action rate without the withheld rate beside it.
- [ ] I report the excess wrong-action rate relative to the full-history floor.
- [ ] I report the parse-error rate and keep unparsed replies in the denominator.
- [ ] I print no rank numbers and use a fixed unranked row order.
- [ ] I state the separation rule and the number of deciders and vendors used.
- [ ] I label external runs, vendor configurations and reproductions as exploratory.
- [ ] I keep exploratory results separate from the frozen preregistered Study 3 results.
- [ ] I report failed-ingest counts and rates for every system and build.
- [ ] I state whether rates use complete cases or a failed-ingest bracket.
- [ ] I flag any system above 5% failed ingests.
- [ ] I list package versions, model IDs, prompts and chunking or episode settings.
- [ ] I list retrieval top-k, reranker choice and the view token budget.
- [ ] I state the adapter scope, including whether validity dates and timestamps reach the decider.
- [ ] I scope every Graphiti claim to the tested Graphiti adapter.
- [ ] I report API spend, latency and token amplification beside the rates.
- [ ] I state the release version (v3.0.0) and cite DOI 10.5281/zenodo.25277200.
- [ ] I say whether I checked results by offline rebuild or by a paid rerun.
- [ ] I report failed predictions, deviations and exclusions.
```

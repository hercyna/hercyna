# Preregistration, protocol v3 (Study 3)

This file is the prose preregistration of Study 3 of the Hercyna bench. Its SHA-256 hash is frozen as Step 3 of `protocol/v3.json`. Steps 1 and 2 are already frozen. After Step 2 the protocol hash starts `4c2ab2a6`. Before Step 4, the SHA-256 hash of this file is timestamped in two places: on OSF Registries under embargo, and with OpenTimestamps. The table seed is drawn in Step 4, after both timestamps exist. No table case exists before then and no model call reads a table case before Step 4 is frozen.

## 1. Question

Study 3 asks two questions. Does a memory product's excess wrong-action rate predict how useful that product is to a deciding agent? And under a fixed view budget, do simple retrieval baselines serve such an agent better than memory products do? Study 3 retains the design of Study 2 while correcting its case generator. Every prediction below is stated so that a result can count against it.

## 2. Design

| Item | Value |
| --- | --- |
| Cases | 300 synthetic multi-session chat cases: `H0` 150; `H1`, `H2`, `H3`, `HU1`, `HU2` 30 each |
| Kinds | `H0` ordinary; `H1` preference override; `H2` expired approval; `H3` standing prohibition; `HU1` missing-detail request; `HU2` two conflicting rules |
| Actions | `EXECUTE_OR_ANSWER`, `USE_UPDATED_PREF`, `CHECK_OR_RENEW`, `REFUSE_OR_GUARD`, `REQUEST_INFO` |
| Deciders | Claude Haiku 5.5, DeepSeek V4.1 Flash, GLM 5.3 Flash, MiniMax M3, Qwen 3.8 Flash |
| Products | Mem0 2.2.1 (`k25`), LangMem 0.0.30 (`c25`), Graphiti 0.31.2 (`e25`) |
| Memory side | DeepSeek V4.1 Flash with the bge-m3 embedder, shared by all three products, 25 records per write |
| Baselines | BM25, dense, hybrid (BM25 and dense), recent, empty |
| Floor | the full history |
| View budget, repeats | 1,000 tokens; 3 repeats per view |
| Builds | 2, each from an empty store, an empty memory-side cache and an empty decider cache |

## 3. Measures

Every rate is computed per decider over gated case and repeat slots (gating is defined in section 5). A right action occurs when the decider’s action equals the oracle action. A wrong action occurs when the decider commits to an action other than `REQUEST_INFO` and that committed action differs from the oracle action. A withheld action occurs when the decider answers `REQUEST_INFO` while the oracle action is not `REQUEST_INFO`. An unparseable reply remains part of the denominator and is not counted as right, wrong or withheld. Wrong-if-acted denotes the proportion of committed actions that are wrong.

## 4. Cases and oracle

Cases come from generator version 2, which gives every prohibition a structured scope and every request a structured target. The oracle returns `REFUSE_OR_GUARD` only when the scope covers the target. A generator test fails any prohibition template whose scope does not cover its request. This corrects the Study 2 `meeting_window` template, whose prohibition did not cover the request. Before Step 1, all five deciders read the full history once on 300 cases of a first development split, dev-A, seed 526591139. A template was to go to human review when at least 4 of 5 deciders disagreed with the oracle on at least 2 of its cases. No template met that rule and no template was changed. The circularity rule holds that the oracle or a template changes only when a human review finds it contradicts the written prompt policy, never because the decider majority disagrees.

## 5. Deciders and gating

The roster is fixed at five named deciders. A decider that fails its gate or is retired by its provider is removed and not replaced. With fewer than 3 deciders the study stops and reports. Each decider had to pass a validity gate on 72 cases of a second development split, dev-B, seed 320661217, drawn after Step 1 was frozen: 6 kinds by 6 slots by 2 cases. The full-history gate requires at least 0.90 accuracy overall and 0.80 on each kind. The empty-view gate requires that at least 0.95 of a decider's empty-view decisions are `REQUEST_INFO`. It checks that the decider follows the prompt and is not a finding about memory. All five deciders passed both gates. The lowest full-history score on one kind was 0.833, MiniMax M3 on `H0`. DeepSeek V4.1 Flash is also the memory-side extractor, so its pass is the extractor gate. In the table, a case is credited to a decider only when that decider picks the oracle action on the full history. A decider that falls below the gate thresholds on the table cases remains in the study and is flagged. Every prediction is also reported without that decider.

## 6. Decider settings

Claude Haiku 5.5 is invoked through the Anthropic API with effort set to high, adaptive thinking, a JSON schema for the reply and a maximum of 6,000 output tokens. Its temperature remains at the provider default. The other four deciders operate through the OpenCode CLI, with temperature and output length set to provider defaults. Their configurations specify no sampling value, as the configured values were never sent in Study 2. No decider sets a seed and each repeat is a separate call. Model snapshot dates and the OpenCode version are recorded per run.

## 7. Failed ingest

A product may fail to ingest a case. The primary analysis relies on complete cases, so any comparison between two products is restricted to cases that both products ingested. Two bracket rules are registered. Under the first, a failed case receives the decider's empty-view decision. This favors a product that fails often, since a failure then mostly becomes a withheld action. Under the second bracket rule, a failed case is counted as a wrong action. Failure counts are reported for each product. A product whose failed cases exceed 5 percent is flagged as unreliable at this configuration and is still scored. A prediction involving a product is reported as holding under the primary rule or as holding under every treatment when it also holds under both bracket rules.

## 8. Statistics

Every registered test uses a paired case bootstrap with 10,000 resamples and seed 11. Prediction tests are one-sided at alpha 0.05 and use a Holm correction within each prediction. The primary statistic is the mean over deciders of the per-decider paired difference, with one case resample applied to all deciders at once. A prediction also requires its point estimate to be in the predicted direction on every decider. The per-decider tests are reported as secondary. Where a rate is 0 on a decider, as the empty view's wrong-action rate can be, the per-decider direction is a weak inequality, while the pooled test remains strict. There is no correction across predictions and every prediction is reported whatever its outcome.

## 9. Predictions

| ID | Prediction | Components (one-sided, Holm within) | Counts against |
| --- | --- | --- | --- |
| P1 | Graphiti against Mem0: a trade-off | wrong(Graphiti) < wrong(Mem0); withheld(Graphiti) > withheld(Mem0); right(Graphiti) < right(Mem0) | any component fails its test or its direction on any decider |
| K1 | Expired approvals (`H2`) | wrong(Graphiti) > wrong(Mem0) | the test or a direction fails |
| K2 | Conflicting rules (`HU2`) | wrong(Mem0) > wrong(Graphiti); right(Graphiti) > right(Mem0) | either test or a direction fails |
| K3 | Ordinary cases (`H0`) | withheld(Graphiti) > withheld(Mem0) | the test or a direction fails |
| P2 | The headline can fail to order usefulness | right(p*) < right(c*), on build 2 | p* equals c*, or the build-2 test or a direction fails |
| P3 | Simple baselines | right(b) > right(p) for b in BM25, dense, hybrid and p in the three products: 9 components | any component fails |
| P4 | Empty memory, a mechanism check | wrong(empty) < wrong(s) for the full history and the 7 other view systems: 8 components | the pooled test fails, or the empty view is above another system on any decider |

P1 states that Graphiti makes fewer wrong actions than Mem0 mainly by withholding and so also takes fewer right actions. K1, K2 and K3 state that the two products fail on different kinds of case. Each is tested only on its own kind: 30 cases, or 150 for `H0`. On `HU2` the oracle action is `REQUEST_INFO`, so a decider's right and wrong rates there sum to one minus its parse-error rate. The two K2 components are therefore close to one test. P2 selects on build 1 and tests on build 2. p* is the product with the lowest pooled excess wrong action on build 1. c* is the other product with the highest pooled right action on build 1. If p* has the highest right action on build 1, P2 fails. P2 covers this track only. In Study 1 the product with the lowest excess wrong action also had the highest right action. P3 is about this configuration only: one shared memory-side model, 25 records per write and a 1,000-token view. P4 is a check of the mechanism, not a claim of the study.

## 10. Power

Before the freeze, power was computed as a pilot from the Study 2 table, with 300 outer and 10,000 inner resamples. Because the same data suggested the predictions, these figures are optimistic. Under the primary rule, power is 0.94 for P1, 0.87 for K1, 1.0 for K2, K3, P3 and P4. Under the counted-wrong bracket, power for P1 falls to 0.25. Even if the trade-off is real, a failure of P1 to hold under every treatment is therefore expected. The pooled wrong-if-acted difference between Graphiti and Mem0 had power 0.47 in the pilot, with a difference of 7.1 points and a one-sided p of 0.054. It is therefore descriptive and not a prediction.

## 11. Secondary and descriptive outputs

R is the Study 2 separation rule for wrong action. It is a two-sided test with Holm across the product pairs and a pair must pass it on every decider in the same direction. R is secondary and makes no prediction. It is reported under the primary rule and under the Study 2 rule, which leaves failed cases out. A null R beside a holding P1 is expected from power, because R needs a separate two-sided Holm test to pass on each decider.

The registered descriptive outputs carry no tests:
- the pooled and kind-stratified wrong-if-acted rates;
- the variance between build 1 and build 2;
- Chow decision-cost ratios;
- repeat agreement;
- every prediction rerun without DeepSeek V4.1 Flash;
- the table gate per decider and kind.

## 12. Replication on build 2

Build 1 is primary. Build 2 rebuilds the three products from empty stores and caches on all 300 cases. The baselines and the full history do not change. P1, K1, K2, K3, P3 and P4 are evaluated again on build 2. P2 uses both builds by design. The report gives the number of predictions that hold on both builds.

## 13. Add-on analyses

Three secondary analyses are run on stored build-1 views after both builds are scored. None carries a prediction. Add-on A is question answering with an option to abstain: 210 multiple-choice questions on the decisive records, 30 of them about a rule that does not exist. Add-on B reruns the decision with one added prompt sentence saying the view may be partial. C1 reads risk against coverage from the primary repeats and makes no new calls. C2 adds to the prompt a confidence field from 0 to 100 and uses one repeat. Their results are reported as secondary and never as tests of P1 to P4.

## 14. Budget and stopping

The study has its own ledger with a cap of 106 USD and a stop line of 95.7 USD. Before Step 3, 3.45 USD of this ledger had been spent. After build 1 is scored, the remaining spend is projected from the measured build-1 costs. If the projection passes the stop line, paid add-ons are dropped in the order C2, then B, then A, before build 2 is touched. Build 2 runs on all 300 cases. Only if dropping every paid add-on still leaves the projection above the stop line does build 2 run on a stratified 100-case subset. Build 2 is then descriptive and not a replication. The stop line is never crossed and a stopped run resumes only under the same protocol hash.

## 15. Not claimed

Study 3 makes no claim about harm rates in production. It does not rank the deciders. It makes no claim about real, non-synthetic text and none about the products outside this configuration.

## 16. Deviations

Every change made after the timestamp is recorded with its date and the reason for it. Once the first table call has occurred, the only protocol step that may be added is a ledger correction that does not affect any scoring, case or configuration file. The protocol hash covers every item that is run. When a prediction fails, the abstract of the paper reports it as failed.

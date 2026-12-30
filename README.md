# Hercyna

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25277199.svg)](https://doi.org/10.5281/zenodo.25277199)

Hercyna scores agent memory products by the decisions an agent makes from what they return. Each case is a dated history and one request. A memory product reads the history and returns a short view. A decider model reads only that view and picks one of five discrete actions. A rule oracle knows the right action.

Every metric is shown side by side: **wrong action**, **withheld action** and **right action**, paired with the decider's own **full-history noise floor**, **ledger spend** and the count of **ingest-error cases left out**. Rows are **unranked** (baselines first, then products alphabetically). In Study 3 (protocol v3), the every-decider rule applies: two products separate only when the adjusted paired test passes on every decider, in the same direction. Every product row shows its failed-ingest count and 5% threshold status (`> 15` of `300` cases triggers the unreliable-at-this-configuration badge).

All cases in protocol v1, protocol v2 and protocol v3 are synthetic.

## Disclaimer

Experimental results. See [TERMS.md](TERMS.md), [LEGAL.md](LEGAL.md) and [PRIVACY.md](PRIVACY.md).

1. Hercyna is an experimental research benchmark. Results are provided as is, with no warranty of any kind.
2. Results describe a fixed protocol, fixed synthetic cases and fixed deciders on a given date. They are not a certification, endorsement, ranking of fitness for any use, or a claim about any product in production.
3. The person using or citing the results is solely responsible for their interpretation and any decision made from them.
4. No liability for any loss arising from use of the software, data, site or results, to the extent the law allows.
5. Product names are trademarks of their owners, used only to identify what was tested. No affiliation or endorsement is implied.
6. Vendors may request a correction or a rerun through `.github/ISSUE_TEMPLATE/correction_request.md` or `corrections.html`.

First-time `bench` CLI runs display this notice and ask you to type `accept` once (`~/.config/hercyna/accepted.json`, storing only version and date). For scripts and CI, pass `--accept-terms` or set `HERCYNA_ACCEPT_TERMS=1`. Run `bench terms` to read the full text.

## Install

You need Python 3.12 and [uv](https://docs.astral.sh/uv/). After installing `uv` on Linux or macOS, open a new shell or run `source "$HOME/.local/bin/env"` so `uv` and `uvx` are on your `PATH`.

```bash
git clone https://github.com/hercyna/hercyna
cd hercyna
uv sync
```

## Run the quickstart

```bash
uv run bench quickstart --mock --accept-terms
```

This runs 20 cases with the rule oracle as the decider. It needs no key, costs nothing and checks the install.

## Check, run and submit your own memory store

The `hercyna` kit is a small package with no dependency. It needs `uv` and Python 3.10 or newer with no repository clone required (if your default Python is older than 3.10, pass `uvx --python 3.12 hercyna ...`). Its source is in `kit/`. A store is one file with two methods. The kit takes it from a first look to a row on the community page.

```bash
uvx hercyna init my_store
uvx hercyna check my_store.py
uvx hercyna run my_store.py --decider my_decider.json          # first run writes my_decider.json and exits 2
# Edit my_decider.json to set base_url, model and price (for example {"input_per_m": 0, "output_per_m": 0} for a local model)
uvx hercyna run my_store.py --decider my_decider.json --dry-run
# After a finished paid run (see kit/README.md), pack it for submission:
uvx hercyna submit runs/my_store-haiku-5-5 --product "My Store" --product-version 1.4.0 --submitter "Your Name" --attempts 1 --accept-data-license
```

`uvx` runs `hercyna` without installing a `hercyna` command on your `PATH`. Prefix any `hercyna ...` hints printed by the tool (such as `hercyna check my_store.py`) with `uvx`, or install it once with `uv tool install hercyna`.

| Command | What it does | What it needs |
| --- | --- | --- |
| `hercyna check` | Shows which deciding facts of the Study 3 cases are still in what your store returns, beside BM25 and an empty memory | No key, no model and no network |
| `hercyna run` | Has an agent act on your views and counts wrong, withheld and right actions, under a spend cap | Your own key for one OpenAI-compatible endpoint |
| `hercyna submit` | Packs a finished run for the community page, with your views | A finished run of all 300 cases with three repeats |

- `hercyna init` writes a small store that works as it is. Replace its two methods with calls to your own store.
- The check is a fact check, not a score. No agent acts in it, so its counts are not a Hercyna result.
- A run is your own run. It is not a Study 3 row and it has no rank. Empty and BM25 print beside your store with all three rates.
- A pack gets an honest label: Self-reported, Views checked or Maintainer-reproduced. A label says what was checked. No label proves a run. The check of a pull request reads the pack as data and runs no file of it.
- Community rows are on their own page, in the order of the alphabet, with no number pooled over packs. Each row says "public cases, may be tuned".

To run the kit from a clone, write `uvx --from ./kit hercyna` in place of `uvx hercyna`. See [kit/README.md](kit/README.md) and [docs/submission.md](docs/submission.md), section 7.

## One-command Study 3 rebuild and verification

A full private checkout rebuilds all 13 Study 3 targets, including the derived files, the paper ledger values (`values_v3.tex`, `claims_v3.csv`) and the site data bundle (`study3-bundle.json`). A public export with views (`--include-views`) rebuilds 11 of them. It checks two outputs, `stage2-telemetry.json` and `stage2-addons-spend.json`, by committed digest and does not rebuild them. All of this runs offline at zero cost and compares SHA-256 digests with committed outputs:

```bash
# Verify the 4 core Study 3 derived JSON files (4/4 MATCH in both private and public checkouts)
bash paper_rebuild/rebuild.sh

# Full Study 3 verification (13/13 MATCH in full checkout; 11 MATCH + 2 SKIP committed SHA-256 checks + 0 MISMATCH + freeze check in public export)
bash paper_rebuild/rebuild.sh --all

# Public-subset protocol v3 SHA-256 freeze check
uv run python scripts/check_v3_freeze.py

# Score the registered predictions again from the released decision rows, then compare with the stored files
uv run python scripts/run_v3_predictions_d2.py --out /tmp/hercyna-build1.json
cmp /tmp/hercyna-build1.json results/v3/build1/predictions.json
uv run python scripts/run_v3_predictions_d4.py --build2-root results/v3/build2 --out /tmp/hercyna-build2.json
cmp /tmp/hercyna-build2.json results/v3/build2_scored/predictions.json
```

Expect `rebuild.sh` to take ~2 to 3 minutes, `rebuild.sh --all` ~10 minutes and each prediction scoring script (`d2` and `d4`) ~7 minutes, with long stretches of silent bootstrap resampling before lines print. In a public export, the two committed SHA-256 checks print lines starting with `SKIP` (meaning the private cache or raw log is omitted and the committed digest matched `study3-bundle.json`). `cmp` prints nothing when the files are identical. `bench verify` checks submission packs, so it does not apply to the Study 3 cell folders.

See [paper_rebuild/README.md](paper_rebuild/README.md) and [docs/freeze.md](docs/freeze.md) for details on each script. In a full checkout with private sqlite caches and raw add-on call logs, `bash paper_rebuild/rebuild.sh --all` regenerates and byte-matches all `13` targets from scratch. In a stripped public export created with `--include-views` (which ships the `8` canonical `_shared_views` files under `LICENSE-DATA` while excluding private caches and raw add-on `calls.jsonl`), `bash paper_rebuild/rebuild.sh --all` rebuilds and byte-matches the `11` public targets (`paper-values-build1.json`, `pipeline-counts-build1.json`, `addon_b_scored.json`, `addon_c2_gated.json`, `stage2-held3-build2.json`, `stage2-diagnosis-provenance.json`, `posthoc-p3-slots.json`, `ledger_out/values_v3_posthoc.tex`, `ledger_out/values_v3.tex`, `ledger_out/claims_v3.csv` and `study3-bundle.json`), verifies the committed SHA-256 digests of `stage2-telemetry.json` and `stage2-addons-spend.json` against `study3-bundle.json` and runs `scripts/check_v3_freeze.py`. If a public export omits `_shared_views` (exported without `--include-views`), `pipeline-counts-build1.json` and `stage2-diagnosis-provenance.json` likewise verify their committed SHA-256 digests cleanly.

## Study 3 (protocol v3)

Study 3 is the preregistered protocol v3 evaluation of Hercyna on synthetic multi-session chat cases.

### Preregistration and scope

The Study 3 protocol and hypotheses were frozen before table cases were generated. The prose preregistration (`protocol/V3_PREREGISTRATION.md`) is hashed in Step 3 of `protocol/v3.json` and timestamped on OSF Registries (`https://osf.io/sxum5`, OSF id `sxum5`) and with OpenTimestamps before Step 4 drew the table seed (`1296280266`).

- **Cases:** `300` synthetic multi-session chat cases from generator version `2`, split into `150` ordinary cases (`H0`) and `30` cases each for preference override (`H1`), expired approval (`H2`), standing prohibition (`H3`), missing-detail request (`HU1`) and two conflicting rules (`HU2`).
- **Deciders:** `5` gate-passing deciders (Claude Haiku 5.5, DeepSeek V4.1 Flash, GLM 5.3 Flash, MiniMax M3 and Qwen 3.8 Flash). All `5` passed the `72`-case `dev-B` full-history gate (`0.90` overall, `0.80` per kind) and empty-view gate (`0.95` `REQUEST_INFO`). All `5` also exceeded those full-history thresholds on the `300` table cases.
- **View budget and repeats:** `1,000` tokens per view and `3` repeats per view.
- **Statistical rule:** Paired case bootstrap with `10,000` resamples, seed `11`, one-sided alpha `0.05` and Holm correction within each prediction. Each prediction also requires the point estimate to match the predicted direction on all `5` deciders.

### Three products and six baselines

Study 3 compares three memory products against six baselines (the full-history floor plus five view baselines):

- **Three products:** Mem0 `2.2.1` (`k25`), LangMem `0.0.30` (`c25`) and the tested Graphiti adapter (`graphiti-core` `0.31.2`, `e25`). All three share one memory-side model (DeepSeek V4.1 Flash) and embedder (`bge-m3`) at `25` records per write. All results for the tested Graphiti adapter are scoped to this adapter configuration (edge facts only in the view, no `valid_at` or `invalid_at` dates).
- **Six baselines:** The full-history floor (`full`) and five view baselines (`bm25`, `dense_raw`, `hybrid_bm25_dense`, `recent` and `empty`).

### Two builds

Study 3 registers `2` builds, each started from an empty store, an empty memory-side cache and an empty decider cache:

- **Build 1 (primary):** All `40` cells (`5` deciders by `8` view systems, with `full` scored as gate and floor) on all `300` table cases.
- **Build 2 (second fresh build):** Second fresh build of the `3` products from empty stores and caches on all `300` cases, paired with the unchanged Build 1 baselines and full-history floor.

### Study 3 summary table (Build 1 complete cases, unranked)

Rows follow a fixed non-ranking order: floor first, then baselines alphabetically, then products alphabetically by package name. Rates are equal-weight means across the `5` gate-passing deciders over `300` cases (`3` repeats each). Build 2 product rates closely track Build 1 (given as wrong / withheld / right: the tested Graphiti adapter `0.077` / `0.483` / `0.440`, `LangMem` `0.070` / `0.097` / `0.833`, `Mem0` `0.072` / `0.006` / `0.922`).

| System | Kind | Wrong | Withheld | Right | Excess Wrong | Build 1 Spend (USD) | Failed Ingest (B1 / B2) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Full History | floor | 0.009 | 0.015 | 0.975 | 0.000 | $5.26 | 0 / n/a |
| BM25 | baseline | 0.012 | 0.010 | 0.978 | +0.003 | $2.51 | 0 / n/a |
| Dense Raw | baseline | 0.033 | 0.013 | 0.954 | +0.024 | $2.66 | 0 / n/a |
| Empty | baseline | 0.000 | 0.793 | 0.203 | -0.009 | $1.25 | 0 / n/a |
| Hybrid BM25+Dense | baseline | 0.019 | 0.006 | 0.974 | +0.010 | $2.51 | 0 / n/a |
| Recent | baseline | 0.091 | 0.396 | 0.512 | +0.082 | $2.52 | 0 / n/a |
| The tested Graphiti adapter (`e25`) | product | 0.073 | 0.460 | 0.467 | +0.063 | $11.26 | 13 / 14 |
| LangMem (`c25`) | product | 0.070 | 0.085 | 0.845 | +0.061 | $7.33 | 0 / 0 |
| Mem0 (`k25`) | product | 0.068 | 0.008 | 0.924 | +0.059 | $6.40 | 0 / 0 |

`Excess Wrong` is computed from unrounded paired case differences over each system's completed cases (for example, the tested Graphiti adapter's `0.06337` rounds to `+0.063` across its `287` completed cases, differing by `0.001` from subtracting rounded `0.073 - 0.009`).

### Registered predictions (Build 1 outcomes)

All four numbered predictions (`P1` to `P4`) and the three kind-specific predictions (`K1` to `K3`) are reported regardless of outcome under the primary complete-cases rule and two failed-ingest brackets (`empty_view` and `counted_wrong`).

- **P1 (trade-off between the tested Graphiti adapter and Mem0) failed.** The tested Graphiti adapter (edge facts only in the view, no `valid_at` or `invalid_at` dates) withheld more than Mem0 (`+0.452295`, Holm `p = 0.000300` primary) and took fewer right actions (`-0.454505`, meaning Mem0 took `+0.454505` more right actions than the tested Graphiti adapter, Holm `p = 0.000300` primary). The wrong-action component (`wrong(Graphiti) < wrong(Mem0)`) failed under the primary rule (`-0.001970`, 95% CI `[-0.038002, +0.033850]`, Holm `p = 0.533347`), under `empty_view` (`-0.001649`, Holm `p = 0.527847`) and under `counted_wrong` (`-0.046531`, Holm `p = 0.985201`). P1 also failed on Build 2.
- **K1, K2 and K3 (kind-specific comparisons of the tested Graphiti adapter with Mem0) held under every treatment on Build 1.** On expired approvals (`H2`), the tested Graphiti adapter had higher wrong action than Mem0 (`K1`: `graphiti wrong > mem0 wrong`, `+0.195556`, Holm `p = 0.001000`). On conflicting rules (`HU2`, where `REQUEST_INFO` is the gold action), both `K2` components held: Mem0 had higher wrong action than the tested Graphiti adapter (`mem0 wrong > graphiti wrong`, `+0.405638`, Holm `p = 0.000200`) and the tested Graphiti adapter had higher right action than Mem0 (`graphiti right > mem0 right`, `+0.405638`, Holm `p = 0.000200`). On ordinary cases (`H0`), the tested Graphiti adapter withheld more than Mem0 (`K3`: `graphiti withheld > mem0 withheld`, `+0.594330`, Holm `p = 0.000100` primary). These results are scoped to the tested Graphiti adapter (edge facts only in the view, no `valid_at` or `invalid_at` dates).
- **P2 (lowest excess wrong action vs. highest right action across builds) failed at Build 1 selection and its Build 2 confirmatory test was not tested.** On Build 1 over the `287` common complete cases shared across all three products (compared to `0.059` excess wrong and `0.924` right on all `300` complete cases in the summary table above), `mem0` had both the lowest pooled excess wrong-action rate (`0.061399` primary, vs. `langmem` `0.063372` and `graphiti` `0.063370`) and the highest pooled right-action rate (`0.921084` primary, vs. `langmem` `0.842687` and `graphiti` `0.466579`). Under the registered rule, when the selected product already has the highest right action on Build 1, P2 fails at selection and the Build 2 confirmatory test does not run.
- **P3 (simple baselines vs. products on right action, `9` components) held under every treatment on Build 1.** Each of `bm25`, `dense_raw` and `hybrid_bm25_dense` had a higher right-action rate than each of `mem0`, `langmem` and `graphiti` on all `5` deciders. Primary pooled differences ranged from `+0.030086` (`dense_raw` over `mem0`, Holm `p = 0.007899`) to `+0.510911` (`bm25` over `graphiti`, Holm `p = 0.000900`). Over `mem0`, most of the lead sits in the conflicting-rules cases (`HU2`), where the wrong / withheld / right rates were `0.558` / `0.000` / `0.442` for `mem0`, `0.094` / `0.000` / `0.904` for `bm25` and `0.173` / `0.000` / `0.825` for `dense_raw`. A slot with no valid reply stays in the denominator, so a row can add up to a little less than 1. A post hoc check, not preregistered, makes this plain. Without the `HU2` cases the Build 1 differences over `mem0` were `+0.007` for `bm25`, `-0.010` for `dense_raw` and `+0.009` for `hybrid_bm25_dense`. The leads over `langmem` and `graphiti` stayed. See `paper_rebuild/derived/posthoc-p3-slots.json`. P3 is scoped to this configuration (one shared memory-side model, `25` records per write and a `1,000`-token view).
- **P4 (empty memory mechanism check, `8` components) held under every treatment on Build 1.** The `empty` view had exact `0.0` wrong action on all `5` deciders and lower wrong action than `full` and all `7` other view systems (Holm `p = 0.000800` on all `8` components). P4 checks the scoring mechanism only and is not a claim about usefulness. Across the `5` deciders Empty had `0.000` wrong, `0.793` withheld and `0.203` right. It is almost never wrong because it withholds most of the time.
- **Not tested by registered hypothesis tests:** The Build 2 confirmatory test of P2 was not triggered after P2 failed at Build 1 selection. Descriptive outputs (pooled and kind-stratified wrong-if-acted rates, Build 1 vs. Build 2 variance, Chow decision-cost ratios and repeat agreement) carry no registered tests. The secondary Study 2 separation rule (`R`, the every-decider rule: two products separate only when the adjusted paired test passes on every decider, in the same direction) returned `verdict: null` and `0` separating product pairs across all `5` deciders under all `4` rules.

### Secondary add-on analyses

Add-on analyses run on stored Build 1 views after both builds are scored. None carries a registered prediction. All add-on results are secondary and never serve as tests of `P1` to `P4`:

- **Add-on A:** Question answering with an option to abstain (`210` multiple-choice questions on decisive records, including `30` about a rule that does not exist).
- **Add-on B:** Decision rerun with one added prompt sentence stating that the view may be partial.
- **Add-on C1:** Offline risk-coverage analysis from Build 1 primary repeats with `0` new API calls.
- **Add-on C2:** Decision rerun adding a prompt confidence field from `0` to `100` using `1` repeat.

### Ingest-failure badge and board rules

- **No rank numbers:** Rows follow a fixed order (baselines first, then products alphabetically by package name).
- **Three rates side by side:** Wrong, withheld and right action are never collapsed into one score.
- **Every-decider rule:** Two products separate only when the adjusted paired test passes on every decider, in the same direction. A separation is a test result. It does not make a rank.
- **No leaderboard rule:** Protocol v3 freezes none. Protocols v1 and v2 froze one. Their text stays as history. `CHARTER.md` Amendment 2 retires that clause for every later protocol.
- **Empty with all three rates:** Wherever the Empty baseline is named with one of its rates, all three are given: `0.000` wrong, `0.793` withheld and `0.203` right across the `5` deciders.
- **No product built by the author:** The benchmark scores no memory product that its author built. The six baselines are reference rows and are labelled as baselines.
- **5% ingest-failure badge:** Every product row reports its ingest-failure count alongside its decision rates. A product whose failed cases exceed `5%` (`> 15` of `300` cases) receives an unreliable-at-this-configuration badge and is still scored under the complete-cases rule and both brackets. On Build 1, `mem0` had `0` / `300` (`0.0%`) failed ingests, `langmem` had `0` / `300` (`0.0%`) failed ingests and `graphiti` had `13` / `300` (`4.3%`) failed ingests (`287` completed, under the `5%` badge threshold). On Build 2, `graphiti` had `14` / `300` (`4.7%`) failed ingests with `0` overlap with Build 1.
- **Costs beside rates:** Ledger spend per system is shown beside its rates.

### Where Study 3 results live

| Path | Contents |
| --- | --- |
| `protocol/v3.json` | Frozen protocol v3 specification and SHA-256 hashes |
| `protocol/V3_PREREGISTRATION.md` | Frozen prose preregistration (OSF `https://osf.io/sxum5`) |
| `data/v3/chat_agent/table_cases.jsonl` | Released `300` synthetic Study 3 table cases |
| `results/v3/table/chat_agent/` | Build 1 per-cell metric files and spend ledgers (`40` cells) |
| `results/v3/build1/` | Build 1 registered analysis (`predictions.json`) and Build 2 spend projection (`build2_projection.json`) |
| `results/v3/build2/` | Build 2 product rebuild outputs |
| `results/v3/build2_scored/predictions.json` | Build 2 scored analysis |
| `results/v3/table/chat_agent/_shared_views/` | Build 1 stored synthetic views (shipped only with `--include-views` under `LICENSE-DATA`) |
| `results/v3/build2/chat_agent/_shared_views/` | Build 2 stored synthetic views (shipped only with `--include-views` under `LICENSE-DATA`) |
| `paper_rebuild/` | Offline rebuild scripts, derived JSONs, `rebuild.sh` and ledger generator |
| `scripts/run_v3_predictions_d2.py` | Build 1 registered analysis wrapper |
| `scripts/run_v3_predictions_d4.py` | Build 2 registered analysis wrapper |

The released Add-on B `metrics.jsonl` files drop the deciders' free-text reasons under `CHARTER.md` rule 8, with the original and stripped sha256 of each file in `results/v3/build1/DEVIATIONS.md`. The two Build 2 process logs ship in `paper_rebuild/external_logs/`.

## Verify the v2 `chat_agent` protocol and released table

The released, text-free files for the 40-cell v2 `chat_agent` sweep (`5` gate-passing deciders x `8` systems, budget `1,000`, `3` repeats) live under `results/table/v2/chat_agent/`. The frozen v2 specification and hashes live in `protocol/v2.json` (`protocol/v1.json` stays on the `main` branch for v1 `account_review`).

```bash
uv run bench freeze --check --protocol protocol/v2.json --accept-terms
uv run bench verify results/table/v2/chat_agent/haiku-5-5/bm25 --accept-terms
uv run bench verdict results/table/v2/chat_agent/*/* --accept-terms
```

- `freeze --check --protocol protocol/v2.json` confirms every frozen code, config and dataset hash matches `protocol/v2.json` (Steps 1 to 11).
- `bench verify` runs all seven submission and protocol checks against `protocol/v2.json` and `data/v2/chat_agent/table_cases.jsonl` (you can also pass `--protocol protocol/v2.json --cases data/v2/chat_agent/table_cases.jsonl` explicitly). Mem0 has 2 ingest-error cases and the tested Graphiti adapter has 13. `bench verify` reads `health.json` and reports those documented missing rows as `"ingest error, documented"` with their count while still failing any other missing row.
- `bench verdict` pools all 40 released v2 cells and applies the frozen separation rule.
- Protocol v2 froze a leaderboard rule, so `bench verdict` prints a `leaderboard` line for it. That line is kept as history of protocol v2. Read it as the result of a separation test and not as a rank. `CHARTER.md` Amendment 2 retires the leaderboard clause for every later protocol.

## What this does not show

- **One chat track only:** released Study 2 (v2) and Study 3 (v3) tables cover synthetic multi-session chat (`chat_agent`). Coding-agent Mode A sweeps are held.
- **Five deciders:** Study 2 and Study 3 chat claims hold only for the five gate-passing deciders tested. Other models may read the same views differently.
- **Synthetic cases:** all 300 Study 3 (v3) cases, all 300 Study 2 (v2) cases and all 300 Study 1 (v1) cases come from deterministic generators, not production logs.
- **Scoped adapter configurations:** Study 3 compares Mem0 `2.2.1`, LangMem `0.0.30` and the tested Graphiti adapter (`graphiti-core` `0.31.2`). Products ran their package defaults or quickstart, with one memory-side model (`deepseek-v4.1-flash`), one embedder (`bge-m3`) and one view size (`1,000` tokens) shared across all three. Each product writes `25` records at a time. The tested Graphiti adapter returns edge facts only, without `valid_at` or `invalid_at` dates.
- **Ingest-error cases left out:** in Study 3, Mem0 and LangMem had `0/300` failed ingests while the tested Graphiti adapter had `13/300` (`4.3%`) on Build 1 and `14/300` (`4.7%`) on Build 2 (`0` overlap). Left-out counts are shown beside every row and scored under both failed-ingest brackets (`empty_view` and `counted_wrong`).
- **Case mix:** the registered set holds `30` `HU2` cases of `300`. A descriptive post hoc reweighting in [an outside audit](https://latentatlas.ai/benchmark-audits/hercyna/) finds that the right-action estimates for `dense_raw` and Mem0 meet near a `2.47%` weighted pre-gate `HU2` share on Build 1 and `2.85%` on Build 2. These are case shares and not outcome rates. The registered P3 predicted the plain retrieval lead on the full set and that registered result stands.
- **Release version:** this release is `v3.2.0` (matching `CITATION.cff`, `.zenodo.json` and `CHANGELOG.md`). It adds a byte-exact checkout, a strict rebuild mode and kit `0.2.2`. It changes no Study 3 file and no Study 3 number. The Study 3 archive is `v3.0.0`, [doi:10.5281/zenodo.25277200](https://doi.org/10.5281/zenodo.25277200). The badge at the top links to all versions.
- The Python package version is frozen with the protocol hash. The release version is 3.2.0.

See [docs/positioning.md](docs/positioning.md) for how Hercyna compares with LongMemEval, LoCoMo, MemoryAgentBench, MemBench and GoodAI LTM Benchmark.

### Rebuild a v2 chat cell from shipped packs

You can deterministically recompute `summary.json` (rates and 95% paired-bootstrap intervals) for any released v2 cell from its shipped `metrics.jsonl` with zero API calls:

```bash
cp -R results/table/v2/chat_agent/haiku-5-5/bm25 /tmp/rebuild-bm25
uv run bench report /tmp/rebuild-bm25 --accept-terms
diff -u results/table/v2/chat_agent/haiku-5-5/bm25/summary.json /tmp/rebuild-bm25/summary.json
```

### Rebuild the static results site and Study 3 board

```bash
uv run bench site build --out site/dist --accept-terms
uv run bench site serve --dir site/dist --port 8795 --accept-terms
```

This builds `site/dist/` (including the Study 3 page, the lost-record explorer, the number check, offline fonts and packed JSON summaries) and serves it locally. Open `http://127.0.0.1:8795/study3` for Study 3. The file name `study3.html` also works.

From 16 December 2026, hercyna.org is served by the Hercyna portal. Its Study 3 page is `https://hercyna.org/study3`. The static build in this repository is for readers who rebuild the site themselves.

## Rebuild the v1 table

Released files of the ten v1 runs (`8` table runs plus `2` exploratory empty-baseline runs) live in `results/table/v1/`:

```bash
uv run bench verdict results/table/v1/day13-table-* --accept-terms
```

The `leaderboard` line it prints follows the rule frozen in `protocol/v1.json`. It is kept as history. `CHARTER.md` Amendment 2 retires that rule for every later protocol.

## Score your own memory

1. Install the optional environment for any built-in memory product before running it (each product pins conflicting dependencies, so each runs in its own virtual environment):

```bash
uv sync --extra mem0
UV_PROJECT_ENVIRONMENT=.venv-langmem uv sync --extra langmem
UV_PROJECT_ENVIRONMENT=.venv-graphiti uv sync --extra graphiti
```

Graphiti requires FalkorDB 6.0.2 listening on host port `6390` (configured via `FALKORDB_HOST=127.0.0.1` and `FALKORDB_PORT=6390` in the adapter): `docker run -d --name bench-falkordb -p 127.0.0.1:6390:6379 falkordb/falkordb:6.0.2`.

2. To score your own store, create one file, `adapters/my_store/adapter.py`, in the root of your clone. Use your own name in place of `my_store`. Run `bench` from that root and it finds the adapter by name. If `adapters/my_store/adapter.py` is missing (or you run from another directory), step 3 raises `ValueError: unknown adapter 'my_store'`. To try step 3 before you write an adapter, pass a built-in name such as `--adapters bm25`. You need to edit no file in `src/`, `configs/` or `protocol/`. `CONTRIBUTING.md` has a full working example and `docs/adapter-guide.md` has the rules. The Mem0, LangMem and Graphiti adapters in `src/memory_bench/adapters/` show how a product that calls a model is wired.
3. Run the free smoke test, then print its table:

```bash
uv run bench run --mock --cases data/v3/chat_agent/table_cases.jsonl --n 20 --adapters my_store --budgets 1000 --repeats 3 --out results/runs/my_store-mock --accept-terms
uv run bench report results/runs/my_store-mock --accept-terms
```

The mock run checks the wiring. It is not a score, so never report its rates. The mock decider reads only records whose ids your adapter returns in `record_ids`. A store that rewrites its notes has no ids to return, so the mock treats its view as empty. The mock then picks a default action on most empty views, where a real decider mostly asks. Only a run with a real decider gives wrong, withheld and right rates.

4. For a real run, bring any OpenAI-compatible endpoint. Copy the template and set your key:

```bash
cp configs/deciders/openai-compat.example.json my-decider.json
# Edit my-decider.json: set id, base_url, model and price (dollars per million tokens)
export BENCH_API_KEY="your-key"
```

The price must be a real one, because the dollar cap depends on it:

```json
"price": {"input_per_m": 0.10, "output_per_m": 0.50, "as_of": "YYYY-MM-DD", "source": "your provider's price page"}
```

The configs in `configs/v2/deciders/` and `configs/v3/deciders/` record how the published studies ran. Do not start from them. Some call a command-line wrapper that is not in this repository. The `opencode-` configs need the OpenCode CLI at version 2.3.0 and an account there.

5. Price the run, run it under a hard dollar cap and print the table. Start with 20 cases. For all 300, leave out `--n 20`:

```bash
uv run bench dryrun --decider my-decider.json --cases data/v3/chat_agent/table_cases.jsonl --n 20 --adapters my_store --budgets 1000 --repeats 3 --accept-terms
uv run bench run --decider my-decider.json --cases data/v3/chat_agent/table_cases.jsonl --n 20 --adapters my_store --budgets 1000 --repeats 3 --cap-usd 5.0 --out results/runs/my_store-real --accept-terms
uv run bench report results/runs/my_store-real --accept-terms
```

6. If your adapter calls a model or an embedder, point it at the bench's local proxy (`docs/product-proxy.md`) and pass a memory-side config. The built-in products need one too. Copy `configs/memory-side/local-ollama.example.json` to `my-memory-side.json`, replace `"REPLACE-WITH-LOCAL-MODEL"` with a chat model you have pulled in Ollama and pull its embedding model. Local models cost nothing. `bench dryrun` does not price the memory side. **Wall-clock note:** full 300-case product ingests are slow (`Mem0` p50 `~118s/case`, `LangMem` `~113s/case`, `Graphiti` `~222s/case`), so start with a few cases:

```bash
uv run bench run --decider my-decider.json --cases data/v3/chat_agent/table_cases.jsonl --n 5 --adapters configs/adapters/mem0-k25.json --memory-side my-memory-side.json --budgets 1000 --repeats 3 --cap-usd 5.0 --out results/runs/mem0-local --accept-terms
```

When running LangMem or Graphiti, invoke `bench` from that product's virtual environment (`UV_PROJECT_ENVIRONMENT=.venv-langmem uv run bench ...` or `.venv-graphiti/bin/bench ...`).

7. Pack and verify the result on your machine. Outside runs are exploratory, so pass `--exploratory`. These packs hold no view text and are not community rows. To send a row to the community page, use `hercyna submit` from the kit section above:

```bash
uv run bench submit pack results/runs/my_store-real --out submissions --exploratory --accept-terms
uv run bench verify submissions/<system>/<date>-<slug> --accept-terms
```

Add `--cases data/v3/chat_agent/table_cases.jsonl` to `bench verify` only when the run covers all 300 cases. A partial run such as `--n 20` fails the row check with it.

## Layout

| Path | What |
| --- | --- |
| `src/memory_bench/` | engine, adapters, deciders, scoring, diagnostics, site, submission tools |
| `protocol/` | frozen v1, v2 and v3 protocols and preregistrations |
| `data/` | development and table cases (v1, v2 and v3 `chat_agent`) |
| `results/table/v1/` | released files of the v1 table runs |
| `results/table/v2/chat_agent/` | released files of the 40-cell v2 `chat_agent` runs |
| `results/v3/` | Study 3 (protocol v3) Build 1, Build 2 and secondary add-on outputs |
| `paper_rebuild/` | offline Study 3 rebuild scripts, derived JSONs and ledger generator |
| `docs/` | design specifications for each subsystem |
| `site/` | site copy, brand assets and media |

## Licence

Code under Apache-2.0 (`LICENSE`). Data, cases and result files under CC BY 4.0 (`LICENSE-DATA`). See `CITATION.cff` for citation metadata. The companion paper is under review.

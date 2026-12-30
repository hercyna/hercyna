# Paper rebuild scripts

This folder holds the 11 offline scripts (four core paper-rebuild scripts, four extended Stage 2 analysis scripts, one post hoc script, the Study 3 bundle builder and the ledger generator) that build the 10 derived Study 3 JSON files and ledger outputs from stored repository results. Every script runs offline at zero cost with no model calls and no network calls. Committed outputs live in `paper_rebuild/derived/`.

## One-command rebuild and check

Run from the repository root:

```bash
bash paper_rebuild/rebuild.sh
```

You can pass a custom repository path with `--repo-root`:

```bash
bash paper_rebuild/rebuild.sh --repo-root /path/to/repo
```

The script regenerates all four core JSON files into a temporary folder and compares each file by SHA-256 against the committed copy in `paper_rebuild/derived/`. It prints `MATCH` or `DIFF` for each output and takes ~2 to 3 minutes (mostly silent while running bootstrap resamples).

To verify the full Study 3 pipeline (all four core JSON files, the four extended analysis JSON files, the post hoc files `posthoc-p3-slots.json` and `values_v3_posthoc.tex`, the ledger files `values_v3.tex` and `claims_v3.csv`, `study3-bundle.json` and `scripts/check_v3_freeze.py`), run:

```bash
bash paper_rebuild/rebuild.sh --all
```

Expect `rebuild.sh --all` to take ~10 minutes, with long silent stretches while running bootstrap resamples. In a full checkout with private caches and raw addon call logs (`results/v3/cache/proxy_graphiti_b1.sqlite`, `results/v3/addons/addon_a/*/qa_metrics.jsonl` and `results/v3/addons/addon_b/*/calls.jsonl`), `--all` (`verify-v3`) regenerates and byte-matches all 13 targets from scratch. In a stripped public export where those private logs are omitted by `scripts/export_public.py`, `--all` prints `11` `MATCH` lines for the rebuilt public targets (`paper-values-build1.json`, `pipeline-counts-build1.json`, `addon_b_scored.json`, `addon_c2_gated.json`, `stage2-held3-build2.json`, `stage2-diagnosis-provenance.json`, `posthoc-p3-slots.json`, `ledger_out/values_v3_posthoc.tex`, `ledger_out/values_v3.tex`, `ledger_out/claims_v3.csv` and `study3-bundle.json`), prints `2` `SKIP` lines while verifying the committed SHA-256 digests of `stage2-telemetry.json` and `stage2-addons-spend.json` against `study3-bundle.json` and runs `scripts/check_v3_freeze.py` (`0` `MISMATCH`). Missing `ledger_out/values_v3.tex` or `ledger_out/claims_v3.csv` fails with a non-zero exit code.

The comparison is a plain byte match. The scripts write their stored path fields as repo-relative paths, or as `<repo root>`, so the same bytes come out in the private repo and in the public release.

### Strict mode

Without `--strict`, a target that cannot be rebuilt can still pass by a digest check. Add `--strict` to fail unless every required target was really rebuilt and matched:

```bash
bash paper_rebuild/rebuild.sh --strict
bash paper_rebuild/rebuild.sh --all --strict
```

The order of the arguments does not matter. `verify-v3` works in place of `--all`. Strict mode checks each target by its exact name:

- **Core scope (`--strict`).** The four core JSON files must match. This needs the Build 1 stored views.
- **Full scope (`--all --strict`).** The 11 public targets listed above must match and `scripts/check_v3_freeze.py` must pass. This needs the stored views of both builds.
- **Private targets (full scope).** `stage2-telemetry.json` and `stage2-addons-spend.json` must match when they are rebuilt. Each one may pass by its committed digest only when its own private inputs are absent. The input of the first is `results/v3/cache/proxy_graphiti_b1.sqlite`. The inputs of the second are the 15 private add-on logs. If only some of the 15 are present, strict mode fails.

A public export with the stored views passes the core scope with 4 matches. It passes the full scope with 11 matches and 2 digest checks. A full private checkout can pass the full scope with 13 matches. Private files are never required.

The last line gives the result, for example `STRICT PASS  scope all: 11 matched, 2 passed by digest check`. On a failure, each problem has its own `STRICT ERROR` line above it.

Exit codes, with or without `--strict`:

- `0`: every check passed
- `1`: a check failed
- `2`: an argument is unknown or `--repo-root` has no path after it

## What the release rebuilds

The public release holds every input these scripts and the ledger generator read:

- the Build 1 stored views (`results/v3/table/chat_agent/_shared_views/`), shipped under CHARTER amendment 1
- the Add-on B and Add-on C2 `metrics.jsonl` files and the Add-on A pilot `spend.json` and `calls.jsonl` files
- the two Build 2 process logs, `exits.txt` and `watchdog.log`, in `paper_rebuild/external_logs/` (byte-identical copies)

A downloader can rebuild the four core derived JSON files, two extended analysis JSON files (`stage2-held3-build2.json` and `stage2-diagnosis-provenance.json`), `study3-bundle.json` and the full ledger (`values_v3.tex` and `claims_v3.csv`), while verifying committed SHA-256 digests for `stage2-telemetry.json` and `stage2-addons-spend.json` (which depend on private caches and raw addon call logs omitted from public exports). Every ledger value then equals the paper's. The paper sources are not in the release, so a downloader cannot rebuild the PDF itself.

Two release records explain where the release copy differs from the private repo. Both are in `results/v3/build1/DEVIATIONS.md` under "Release records for the public v3 archive".

- **Add-on B metrics.** CHARTER rule 8 keeps view, note and prompt text out of released metric files. The Add-on B rows store a free-text decider reason next to the action token, so the release ships them with the reason dropped (`strip_addon_b_reasons.py`). The manifest `addon_b_rule8_strip.json` holds the original and the stripped sha256 of each file. Scores and unparsed counts read only the action token, so they do not change. `python3 paper_rebuild/strip_addon_b_reasons.py --check` reports which form a checkout holds.
- **Report sha256.** `paper-values-build1.json` stores the sha256 of the export-sanitized text of `results/v3/build1/REPORT-build1.md` (`d13bcacc...`). The earlier `209e0bce...` is superseded, as recorded in `results/v3/build1/DEVIATIONS.md`. The public copy of the report omits operational incident notes 1 to 4 of section 7.2, so it has its own sha256, `90901c1dd7180003fef0c0135230bc0384c3673d919e12ce58083fb601dc08fe`. The stored value is the sha256 of the complete sanitized report, which is not published. The rebuild computes the sha256 of the public copy and reports the stored value only when the two public values match. Any other edit shows as a mismatch. The `report_sha256_basis` text in `paper-values-build1.json` describes the complete report. It stays as written because the bundle records the sha256 of that file.

## Ledger generator

`tools/make_values_v3.py` writes every Study 3 number the paper prints, as `values_v3.tex` and `claims_v3.csv`. It is the single source of truth for the ledger. The paper folder runs this same file with `--out-dir` set to the paper folder.

Run from the repository root (output goes to `paper_rebuild/ledger_out/values_v3.tex` and `claims_v3.csv`, which are gitignored in development source checkouts and shipped directly in public exports):

```bash
python3 paper_rebuild/tools/make_values_v3.py
```

Options: `--repo-root <path>`, `--logs-root <path>` (default `paper_rebuild/external_logs`) and `--out-dir <dir>`. Each row of `claims_v3.csv` names its source file and that file's sha256 prefix. Run on the release, the generator writes `values_v3.tex` and `claims_v3.csv` byte-identical to the paper's copies.

## Scripts

### `paper_values_build1.py`

Computes Build 1 pooled rates, bootstrap intervals, per-system ledger costs, call-log audit totals and ingest chunk-size provenance from stored Build 1 files. It also cross-checks those values against `results/v3/build1/REPORT-build1.md` and `results/v3/build1/predictions.json`.

Command line (output goes to `paper_rebuild/derived/paper-values-build1.json`):

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/paper_values_build1.py \
  --repo . \
  --json-out paper_rebuild/derived/paper-values-build1.json
```

### `pipeline_counts_build1.py`

Computes descriptive Build 1 view sizes and decisive-record survival counts from `data/v3/chat_agent/table_cases.jsonl` and stored `_shared_views` files. This script reads paths relative to the current working directory and writes JSON to standard output.

Command line run from the repository root (output goes to `paper_rebuild/derived/pipeline-counts-build1.json`):

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/pipeline_counts_build1.py \
  > paper_rebuild/derived/pipeline-counts-build1.json
```

### `score_addon_b.py`

Scores Study 3 Add-on B (partial-view prompt) from Build 1 primary `metrics.jsonl` files and `results/v3/addons/addon_b` `metrics.jsonl` files.

Command line (output goes to `paper_rebuild/derived/addon_b_scored.json`):

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/score_addon_b.py \
  --repo-root . \
  --out paper_rebuild/derived/addon_b_scored.json
```

### `score_addon_c2_gated.py`

Scores Study 3 Add-on C2 (confidence threshold sweep) with full-history gating and complete-case alignment from Build 1 primary `metrics.jsonl` files, `results/v3/addons/addon_c2` `metrics.jsonl` files and `addon_c2_summary.json`.

Command line (output goes to `paper_rebuild/derived/addon_c2_gated.json`):

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/score_addon_c2_gated.py \
  --repo-root . \
  --out paper_rebuild/derived/addon_c2_gated.json
```

### `stage2_held3_and_build2.py`

Computes Build 2 pooled rates with 95% paired case-bootstrap intervals, paired Build 2 minus Build 1 deltas, per-decider Study 3 grids across all five deciders, 3-repeat decision agreement (unanimous rate, pairwise agreement and Fleiss' kappa), Build 1 vs Build 2 view digest change rates and Chow decision-cost ratios via `src/memory_bench/scoring/chow.py`. Rebuilds in both private checkouts and public exports.

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/stage2_held3_and_build2.py \
  --repo-root . \
  --out paper_rebuild/derived/stage2-held3-build2.json
```

### `stage2_telemetry.py`

Computes p50 and p95 ingest and retrieve latencies from `timings.jsonl`, memory-side token amplification from `memory_calls.jsonl`, pre-cut vs post-cut unit and token counts across Build 1 and Build 2, and the exact Graphiti ingest-failure taxonomy across Build 1 (13 failures) and Build 2 (14 failures). Rebuilds in full checkouts with `results/v3/cache/proxy_graphiti_b1.sqlite`. In stripped public exports, `rebuild.sh --all` verifies its committed SHA-256 digest against `study3-bundle.json`.

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/stage2_telemetry.py \
  --repo-root . \
  --out paper_rebuild/derived/stage2-telemetry.json
```

### `stage2_diagnosis_provenance.py`

Computes extended decisive-record survival across all six case kinds (`H0` to `HU2`), mid-item character truncation vs whole-item drops under the 1,000-token cut, structural dissection of `HU2` stored views, the four-stage provenance attribution partition by system, hazard kind, build and decider, and the deterministic post-hoc W3C PROV-DM chain audit on stored `H2` and `HU2` views. Rebuilds in both private checkouts and public exports.

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/stage2_diagnosis_provenance.py \
  --repo-root . \
  --out paper_rebuild/derived/stage2-diagnosis-provenance.json
```

### `stage2_addons_and_spend.py`

Computes paired case-bootstrap 95% intervals for Add-ons A, B, C1 and C2 (including the 7-kind Add-on A breakdown, Mem0 vs Dense QA-action contrast and Add-on B unparsed shifts) plus the full 91-folder call-log spend audit across pre-Build 1, Build 1, Build 2 and Add-ons A, B and C2 (`$90.75`). Rebuilds in full checkouts with private addon call and QA logs. In stripped public exports, `rebuild.sh --all` verifies its committed SHA-256 digest against `study3-bundle.json`.

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/stage2_addons_and_spend.py \
  --repo-root . \
  --out paper_rebuild/derived/stage2-addons-spend.json
```

### `posthoc_p3_and_slots.py`

Runs two post hoc checks that were not preregistered. The first repeats the nine P3 comparisons without the conflicting-rules cases (`HU2`). The second repeats every registered comparison tested on both builds with the six request slots as the resampling unit in place of the cases. Both use the frozen scorer. They report estimates and 95% intervals, with no p-value, and change no registered reading. Rebuilds in both private checkouts and public exports.

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/posthoc_p3_and_slots.py \
  --repo-root . \
  --out paper_rebuild/derived/posthoc-p3-slots.json
```

### `build_study3_bundle.py`

Emits the deterministic web and portal bundle `paper_rebuild/derived/study3-bundle.json` combining frozen Study 3 scorer outputs, Build 1 and Build 2 rates and per-decider grids, per-slice provenance and token counts, two sanitized worked `H2` and `HU2` cases, embedded SHA-256 digests and all rows of `claims_v3.csv`. Rebuilds in both private checkouts and public exports.

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python paper_rebuild/build_study3_bundle.py \
  --repo-root . \
  --out paper_rebuild/derived/study3-bundle.json
```

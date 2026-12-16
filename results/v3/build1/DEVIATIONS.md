# Study 3 (Protocol v3) Build 1 Deviations

Recorded under Section 16 ("Deviations") of `protocol/V3_PREREGISTRATION.md`.
Neither D1 nor D2 is a protocol step: `protocol/v3.json` (`protocol_sha256` `e6e6627c61eddf930296b8b3ff799f46aa45dac4e10022ebba01f46d4cb0f24c`), every frozen file under `protocol/v3.json` and `protocol/v2.json`, and every raw Build 1 output file under `results/v3/table/` are unchanged.

---

## Deviation D1 — Product-adapter launcher (operational execution deviation)

- **Date:** `2026-12-01`
- **Approval:** Varma, approval log q105, answer A2 ("Launcher route: frozen files and protocol untouched, one recorded deviation; validator $0-tests it, then the approved run resumes").
- **Reason:** During Build 1, after `haiku-5-5` completed all 5 baseline cells (`bm25`, `recent`, `empty`, `dense_raw`, `hybrid_bm25_dense`), its first product cell (`haiku-5-5/mem0`) stopped before any model call with:
  ```text
  ProtocolError: check 2 (deciders and run values): systems ['mem0-k25.json'] are not in the frozen systems [..., 'mem0/k25', 'langmem/c25', 'graphiti/e25']
  ```
  In the frozen runner `scripts/run_v3_table.py`, `run_worker` passes each product adapter to `memory_bench.engine.run` as a `pathlib.Path` (`_repo_rel(spec["adapter"])`). In frozen `src/memory_bench/engine/freeze.py`, `system_of` names a `Path` by `getattr(spec, "name")` (`mem0-k25.json`) rather than the loaded adapter dict (`mem0/k25`, `langmem/c25`, `graphiti/e25`). This affected all 15 product cells across the 5 deciders. Because preregistration Section 16 forbids adding a non-ledger protocol step after the first table call (and editing frozen files breaks `bench freeze --check`), no frozen file was edited.
- **Exact rule:** Run Build 1 decider cells through a wrapper launcher outside the protocol hash that:
  1. Wraps `memory_bench.engine.run` so that any `pathlib.Path` entry in `config.adapters` is replaced by `json.loads(item.read_text(encoding="utf-8"))` via `dataclasses.replace`, leaving non-`Path` adapter entries and all other `RunConfig` fields unchanged.
  2. Replaces `run_v3_table._launch_in_venv` so child venv processes execute through the same launcher script, while keeping `run_v3_table.__file__` pointing to the frozen `scripts/run_v3_table.py` (so manifests continue recording the frozen runner SHA-256).
  3. Changes no cache key, no frozen value, no view, and no frozen file.
- **Implementing file:** `scripts/run_v3_table_launch.py` (committed at `08a554c31f1a2a1322a9cb52c4092c8a9bb0760f`)
- **SHA-256:** `454e87770d59361a1f4baba1ec26a85911e2a328d484831b9cee0f7454bf09dc`

---

## Deviation D2 — Exact-duplicate gate/floor loader wrapper (analysis deviation)

- **Date:** `2026-12-02`
- **Approval:** Varma (2026-12-02; approval log q111).
- **Classification:** Analysis deviation under preregistration Section 16, not a protocol step. No frozen file, no raw output, and no registered value changes.
- **Reason:** Each of the 40 Build 1 cells (`5 deciders x 8 systems`) writes its decider's `gate` and `floor` rows (system `"full"`, replayed from the decider cache at `$0` after the first cell) into its own `metrics.jsonl`. The frozen loader `memory_bench.scoring.predictions.load_table_rows_from_tree` concatenates `metrics.jsonl` across all 40 cells, so 6,000 `(gate, floor)` row keys (`1,500 gate` = `300 cases x 5 deciders`; `4,500 floor` = `300 cases x 3 repeats x 5 deciders`) each appear 8 times, byte-identical (`42,000` duplicate copies). While the main prediction suite indexes rows by `(case_id, repeat)` in dicts, the frozen secondary `R` path (`scoring.separation` via `scoring.metrics._check`) raises `ScoringError: duplicate row key` and stops the scorer before writing `predictions.json`.
- **Exact rule:** Wrap `memory_bench.scoring.predictions.load_table_rows_from_tree` before invoking frozen `memory_bench.scoring.predictions.main` unchanged:
  1. Key every loaded row by frozen `ROW_KEY_V2` (`memory_bench.scoring.metrics.ROW_KEY_V2`) and serialize its full body with `json.dumps(r, sort_keys=True)`.
  2. Drop a row **only** if an earlier row with the same `ROW_KEY_V2` key exists **and** its `sort_keys` JSON serialization is byte-identical **and** `r.get("kind")` is `"gate"` or `"floor"`.
  3. Refuse immediately (`SystemExit`) if any duplicate `ROW_KEY_V2` key carries differing content in any field, or if any duplicate falls outside `kind` in `("gate", "floor")`.
  4. Emit `rows_in`, `rows_out`, total `dropped_identical`, and per-decider dropped `gate` and `floor` counts to `stderr`, then call frozen `memory_bench.scoring.predictions.main()` unchanged.
- **Implementing file:** `scripts/run_v3_predictions_d2.py` (byte-identical copy of `validation/tools/predictions_dedup_check.py`)
- **SHA-256:** `f6fb0e0b10e9689088fbb3d04e9b1bdfd7f20a5160e90d4c893b50d38ca569eb`
- **Build 1 observed deduplication counts:**
  - `rows_in=83805`, `rows_out=41805`, `dropped_identical=42000`
  - Per decider: `gate=2100` (`300 x 7`) and `floor=6300` (`900 x 7`) dropped on every one of the 5 deciders (`haiku-5-5`, `opencode-deepseek-v4.1-flash`, `opencode-glm-5.3-flash`, `opencode-minimax-m3`, `opencode-qwen3.8-flash`).

---

## Operating choices (not deviations from frozen protocol)

- **Decider order and concurrency:** `haiku-5-5` ran first and alone (so `dense_raw` and `hybrid_bm25_dense` populated the shared `proxy_dense_b1.sqlite` cache once without lock contention), after which the 4 OpenCode deciders (`opencode-deepseek-v4.1-flash`, `opencode-glm-5.3-flash`, `opencode-minimax-m3`, `opencode-qwen3.8-flash`) ran concurrently, each at its frozen per-decider parallelism cap (`8` for Haiku, `4` for each OpenCode decider). `protocol/v3.json` fixes neither decider run order nor cross-decider concurrency, cache keys depend only on decider config/messages/repeat/track/mode, and each `(decider, system)` cell writes only its own directory in canonical row order.

---

## Deviation D3 — Stricter pre-launch spend check for Build 2 and paid add-ons (operational pre-launch check)

- **Date:** `2026-12-02`
- **Approval:** Varma, approval log q112.
- **Classification:** Operational pre-launch check under preregistration Section 16, not a protocol step and not a change to the frozen gate.
- **Reason:** Frozen `ledger_v4.evaluate_v3_spend_gate` sums `spend.json["decider_usd"]`, which the Build 1 cells do not write, so it reports `measured_build1_product_decider_usd` `0.0` and plans Build 2 at `17.444206` instead of the measured `24.980722` (projected total `85.043553` against the measured `90.409805`). The frozen file is in `protocol/v3.json` and is not edited.
- **Exact rule:** On a paid launch (`run_v3_build2.py` with `--views-only` or `--decider-worker`; `run_v3_addons.py` with `--addon A`, `B` or `C2` and no `--pilot`):
  1. Recompute the plan from `scripts/v3_build2_projection.py` through the frozen `project_v3_spend_plan`, with Build 2 = `max(measured, actual Build 2 spend)`, each add-on = `max(measured, actual)`, and the `0.15` output cushion added to spend so far.
  2. Refuse (exit `3`) if the frozen gate refuses, if the measured plan passes `95.7`, if it drops an add-on the frozen gate keeps, if the two plans disagree on `fallback-100`, if `--fallback-100` does not match the measured plan, or if a paid add-on starts before all 18 Build 2 runs (`3` view builds, `15` decider cells) are complete, or is dropped by the measured plan.
  3. Otherwise `exec` the frozen runner with the arguments unchanged; the frozen runner then applies the frozen gate itself. It can only add refusals.
  4. Dry runs, `C1` and the `A` pilot pass through. Any other runner is refused.
- **Planned order:** Build 2 (all 300 cases) first, then the add-ons (preregistration Section 13). After Build 2, the frozen gate uses actual Build 2 spend: `ledger_v4.py:367`, `b2_effective = max(b2_300_est, b2_spent)`.
- **Implementing file:** `scripts/run_v3_launch_checked.py`
- **SHA-256:** `3a871532e68f1055576e40100062f14a093eb23e186e4354a8933881205011a8`
- **Dependency:** `scripts/v3_build2_projection.py`, SHA-256 `7f30cb3a7952b0cc9cd8b5d1672fa1589379b797ddc039ae4f40e5d86d9ee171`.
- **Launch requirement:** Every Build 2 and paid add-on launch from now on goes through `scripts/run_v3_launch_checked.py`.
- **$0 test on current records (side by side):**

  | Plan | Projected total (USD) | Build 2 (USD) | Add-on A (USD) | Add-on B (USD) | Add-on C2 (USD) | Keep add-ons | Fallback-100 | Under `95.7` |
  | --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |
  | Frozen gate | `85.043553` | `17.444206` | `5.5` | `11.7` | `3.5` | `A, B, C2` | `false` | `true` |
  | D3 measured | `90.409805` | `24.980722` | `3.496896` | `11.527955` | `3.354885` | `A, B, C2` | `false` | `true` |

  Both keep `A`, `B`, `C2`, no fallback, and both are under `95.7`.

  Check-only verification runs (`$0`; `--check-only` never launches the runner):

  1. `.venv/bin/python scripts/run_v3_launch_checked.py --check-only -- scripts/run_v3_build2.py --views-only --system mem0` — **exit `0` (`PASS`)**
     ```json
     {
      "addon": null,
      "args": [
       "--views-only",
       "--system",
       "mem0"
      ],
      "frozen_gate": {
       "build2_planned_usd": 17.444206,
       "dropped_addons": [],
       "estimated_addon_usd": {
        "A": 5.5,
        "B": 11.7,
        "C2": 3.5
       },
       "keep_addons": [
        "A",
        "B",
        "C2"
       ],
       "measured_build1_memory_usd": 17.444206,
       "measured_build1_product_decider_usd": 0.0,
       "measured_total_spent_usd": 46.899347,
       "projected_total_usd": 85.043553,
       "spent_so_far_usd": 46.899347,
       "stop_usd": 95.7,
       "use_fallback_100": false,
       "within_stop_line": true
      },
      "kind": "build2",
      "measured_check": {
       "addon_measured_usd": {
        "A": 3.496896,
        "B": 11.527955,
        "C2": 3.354885
       },
       "addon_spent_usd": {
        "A": 0.0,
        "B": 0.0,
        "C2": 0.0
       },
       "build2_measured_usd": 24.980722,
       "build2_planned_usd": 24.980722,
       "build2_spent_usd": 0.0,
       "cushion_usd": 0.15,
       "dropped_addons": [],
       "keep_addons": [
        "A",
        "B",
        "C2"
       ],
       "ledger_usd": 46.899347,
       "projected_total_usd": 90.409805,
       "spent_so_far_usd": 47.049347,
       "stop_usd": 95.7,
       "use_fallback_100": false,
       "within_stop_line": true
      },
      "paid": true,
      "refusals": [],
      "runner": "scripts/run_v3_build2.py",
      "verdict": "PASS"
     }
     ```

  2. `.venv/bin/python scripts/run_v3_launch_checked.py --check-only -- scripts/run_v3_build2.py --views-only --system mem0 --fallback-100` — **exit `3` (`REFUSE`, fallback mismatch)**
     ```json
     {
      "addon": null,
      "args": [
       "--views-only",
       "--system",
       "mem0",
       "--fallback-100"
      ],
      "frozen_gate": {
       "build2_planned_usd": 17.444206,
       "dropped_addons": [],
       "estimated_addon_usd": {
        "A": 5.5,
        "B": 11.7,
        "C2": 3.5
       },
       "keep_addons": [
        "A",
        "B",
        "C2"
       ],
       "measured_build1_memory_usd": 17.444206,
       "measured_build1_product_decider_usd": 0.0,
       "measured_total_spent_usd": 46.899347,
       "projected_total_usd": 85.043553,
       "spent_so_far_usd": 46.899347,
       "stop_usd": 95.7,
       "use_fallback_100": false,
       "within_stop_line": true
      },
      "kind": "build2",
      "measured_check": {
       "addon_measured_usd": {
        "A": 3.496896,
        "B": 11.527955,
        "C2": 3.354885
       },
       "addon_spent_usd": {
        "A": 0.0,
        "B": 0.0,
        "C2": 0.0
       },
       "build2_measured_usd": 24.980722,
       "build2_planned_usd": 24.980722,
       "build2_spent_usd": 0.0,
       "cushion_usd": 0.15,
       "dropped_addons": [],
       "keep_addons": [
        "A",
        "B",
        "C2"
       ],
       "ledger_usd": 46.899347,
       "projected_total_usd": 90.409805,
       "spent_so_far_usd": 47.049347,
       "stop_usd": 95.7,
       "use_fallback_100": false,
       "within_stop_line": true
      },
      "paid": true,
      "refusals": [
       "--fallback-100 given=True but the measured plan says False"
      ],
      "runner": "scripts/run_v3_build2.py",
      "verdict": "REFUSE"
     }
     ```

  3. `.venv/bin/python scripts/run_v3_launch_checked.py --check-only -- scripts/run_v3_addons.py --addon B` — **exit `3` (`REFUSE`, Build 2 not complete)**
     ```json
     {
      "addon": "B",
      "args": [
       "--addon",
       "B"
      ],
      "frozen_gate": {
       "build2_planned_usd": 17.444206,
       "dropped_addons": [],
       "estimated_addon_usd": {
        "A": 5.5,
        "B": 11.7,
        "C2": 3.5
       },
       "keep_addons": [
        "A",
        "B",
        "C2"
       ],
       "measured_build1_memory_usd": 17.444206,
       "measured_build1_product_decider_usd": 0.0,
       "measured_total_spent_usd": 46.899347,
       "projected_total_usd": 85.043553,
       "spent_so_far_usd": 46.899347,
       "stop_usd": 95.7,
       "use_fallback_100": false,
       "within_stop_line": true
      },
      "kind": "addon",
      "measured_check": {
       "addon_measured_usd": {
        "A": 3.496896,
        "B": 11.527955,
        "C2": 3.354885
       },
       "addon_spent_usd": {
        "A": 0.0,
        "B": 0.0,
        "C2": 0.0
       },
       "build2_measured_usd": 24.980722,
       "build2_planned_usd": 24.980722,
       "build2_spent_usd": 0.0,
       "cushion_usd": 0.15,
       "dropped_addons": [],
       "keep_addons": [
        "A",
        "B",
        "C2"
       ],
       "ledger_usd": 46.899347,
       "projected_total_usd": 90.409805,
       "spent_so_far_usd": 47.049347,
       "stop_usd": 95.7,
       "use_fallback_100": false,
       "within_stop_line": true
      },
      "paid": true,
      "refusals": [
       "order: paid add-ons run after Build 2 is complete; 18 Build 2 runs not complete, e.g. ['build2/chat_agent/_view_builds/mem0/manifest.json: missing', 'build2/chat_agent/_view_builds/langmem/manifest.json: missing', 'build2/chat_agent/_view_builds/graphiti/manifest.json: missing']"
      ],
      "runner": "scripts/run_v3_addons.py",
      "verdict": "REFUSE"
     }
     ```

---

## Deviation D4: Exact-duplicate view rows, update to D2 (analysis deviation)

- **Date:** `2026-12-03`
- **Approval:** Varma approved option (a) on 2026-12-03 at 7:23 PM PT and approved D4 in chat at 7:58 PM PT (in place of an approval log card, since the approval log had no D4 card).
- **Classification:** Analysis hygiene update to D2 under preregistration Section 16. Not a protocol step. No frozen file, no raw output, and no registered value changes. Scoring itself is unchanged. Only identical duplicate rows are removed before the frozen scorer runs.
- **Reason:** Build 2 restarts re-wrote already completed `view` rows into the cells' `metrics.jsonl` files. The frozen loader `memory_bench.scoring.predictions.load_table_rows_from_tree` concatenates `metrics.jsonl` across cells. The D2 wrapper refuses duplicates outside `gate` and `floor`, so the Build 2 load stops. Option (b), deduping into copies outside the repo, was rejected because it moves a scoring input outside the audited wrapper.
- **Exact rule:** Wrap `memory_bench.scoring.predictions.load_table_rows_from_tree` before invoking frozen `memory_bench.scoring.predictions.main` unchanged:
  1. Key every loaded row by frozen `ROW_KEY_V2` (`memory_bench.scoring.metrics.ROW_KEY_V2`) and serialize its full body with `json.dumps(r, sort_keys=True)`.
  2. Drop a row only if an earlier row with the same `ROW_KEY_V2` key exists, its `sort_keys` JSON serialization is byte-identical, and `r.get("kind")` is `"gate"`, `"floor"`, or `"view"`. Keep the first copy.
  3. Refuse immediately (`SystemExit`) if any duplicate `ROW_KEY_V2` key differs in any field, or if any duplicate falls outside `kind` in `("gate", "floor", "view")`.
  4. Emit `rows_in`, `rows_out`, total `dropped_identical`, and per-decider dropped `gate`, `floor`, and `view` counts to `stderr`, then call frozen `memory_bench.scoring.predictions.main()` unchanged.
  5. Do not add a `reply_sha256` check to the metrics path. `metrics.jsonl` rows carry no `reply_sha256` field, and full-body comparison already covers any field a row carries.
- **Implementing file:** `scripts/run_v3_predictions_d4.py`
- **SHA-256:** `e2a48aeb8a65b3087981a4163a64d24474e86c10233207e9406052cc38385bc8`
- **D2 wrapper status:** `scripts/run_v3_predictions_d2.py` is unchanged (SHA-256 `f6fb0e0b10e9689088fbb3d04e9b1bdfd7f20a5160e90d4c893b50d38ca569eb`).
- **Build 2 evidence (recomputed from disk across all 15 `results/v3/build2/chat_agent/*/*/metrics.jsonl` files, keyed by `ROW_KEY_V2`):**
  - `rows_in=16998`, `rows_out=13290`, `dropped_identical=3708` across 6 cells.
  - `0` keys with differing body and `0` keys with differing `action`.
  - Duplicate extra rows by cell:
    - `haiku-5-5/langmem`: `441` (`1,341` in, `900` unique)
    - `haiku-5-5/graphiti`: `300` (`1,158` in, `858` unique)
    - `opencode-deepseek-v4.1-flash/langmem`: `876` (`1,776` in, `900` unique)
    - `opencode-minimax-m3/langmem`: `834` (`1,734` in, `900` unique)
    - `opencode-glm-5.3-flash/langmem`: `702` (`1,602` in, `900` unique)
    - `opencode-qwen3.8-flash/langmem`: `555` (`1,455` in, `900` unique)
  - The other 9 Build 2 cells have `0` duplicates.
  - Unique rows after D4: `mem0` and `langmem` have `900` per decider, and `graphiti` has `858` per decider.
  - These duplicates have zero effect on the data, since every copy is byte-identical and dropping copies leaves one row per key.
  - On Build 1 (`results/v3/table/chat_agent`), D2 and D4 return identical output (`rows_in=83805`, `rows_out=41805`, `dropped_identical=42000`, `view=0` on every decider).
- **Note on `calls.jsonl`:** `calls.jsonl` is not read by the scoring loader and D4 does not change it. Across the 15 Build 2 `calls.jsonl` files there are `17,130` rows, `13,290` unique keys and `3,840` extras, made up of `3,699` cached copies of the same reply, `23` cached copies on keys whose replies differ, `22` cached reminder copies and `96` uncached reminder (parse-retry) calls. Adding `reminder` to the key leaves `0` differing keys.
- **Build 2 run incidents (logs in the maintainer's run-log folder, outside the repo, exits in `exits.txt`):**
  - Haiku credit stop at `20:46` on `2026-12-02` (`haiku-5-5 exit 1 at mem0 20:46:52`, Anthropic credit balance too low) and later resume (`22:31:52`, completed at `22:43:38`).
  - Haiku `TransportError` at `02:14` on `2026-12-03` (`haiku-5-5 resume exit 1 at langmem 02:14:02`).
  - Qwen and GLM timeouts and exits at `03:48` and `03:49` on `2026-12-03` (`opencode-qwen3.8-flash exit 1 at langmem 03:48:48`, `opencode-glm-5.3-flash exit 1 at langmem 03:49:01`, `TimeoutError` after `180 s`).
  - `exit 4` stop (`halted_billing`) of all active cells and Graphiti views at `08:15` (`08:14:54` to `08:15:32`), followed by restart at `08:35` where the already-running guard matched its own command line.
  - Haiku Graphiti `TransportError` at `12:18` (`haiku-5-5 resume exit 1 at graphiti 12:18:32`), completed at `17:50:58` (`haiku-5-5 resume exit 0 17:50:58`).
  - Watchdog PID `51458` was stopped after `17:50`.
  - Ledger ended at `71.963118` USD (`watchdog.log`), reported as `$71.96`, under the `$76` watchdog line and the `$95.7` stop line.
- **Build 2 Graphiti views:**
  - Build 2 produced `286` Graphiti views versus `287` in Build 1.
  - Build 2 `results/v3/build2/chat_agent/_view_builds/graphiti/health.json` records `errors: 14`, `manifest.json` records `views_checked: 286` and `views_flagged: 0`, and `ingest_errors.json` has an empty `errors` object.
  - `14` of `300` is `4.67` percent, under the preregistration Section 7 line of `5` percent (`15` of `300`), so Graphiti is not flagged. The paper reports both view counts.

---

## Known issue: Add-on B action dictionary and missing reminder retry (not a deviation)

- **Date:** `2026-12-06`
- **Approval:** Varma, 2026-12-06 (record it in both the supplement and this file).
- **Classification:** Known issue recorded under preregistration Section 16. It is not a protocol step, not a protocol change, and not a new deviation number. No frozen file, no raw output, and no registered value changes.
- **What happened:** The Add-on B runner (`scripts/run_v3_addons.py --addon B`) wrote each reply's `action` field as a dictionary `{action, reason}` instead of a plain string, and wrote `None` when it could not parse a reply. It also ran without the reminder retry that the primary Build 1 runner uses.
- **Effect:** Qwen (`opencode-qwen3.8-flash`) left `246` of `4,500` Add-on B replies unparsed and MiniMax (`opencode-minimax-m3`) left `2` of `4,500`.
- **Scoring rule:** Offline scoring unwraps the dictionary to the canonical action token and keeps unparsed rows in the denominator. Rates are per decider over the gated complete-case slots of the primary Build 1 run, then averaged over the 5 deciders.
- **Two-route check:** Two scorers were written independently and agree on all 300 per-decider cells. Pooled figures differ by at most `0.000001` (rounding).
  - Route 1: `score_b.py`, SHA-256 `c7be92b1b617756e6bdb8e96fba7b3977a14f3eab9dbf01dfd1e58590ba5ed4b`
  - Route 2 (second scorer): `score_addon_b.py`, SHA-256 `0af71a2d561f18390ca1390f92f809e0c5281e8a341adbabbce4f41ee24efcff`. Output `addon_b_scored.json`, SHA-256 `83d061d4a0cada942cec0d3a371db71d86dc1f106653edcea5e234f98e8908de`
  - Both live in the maintainer's run-log folder, outside the repo.
- **Extra log rows:** `calls.jsonl` for Add-on B DeepSeek (`5,698` rows) and Qwen (`5,278` rows) hold `1,198` and `778` cached exact copies from resumes. Each has the same request and reply hash as the earlier row. `metrics.jsonl` has exactly `4,500` unique rows for every decider, so scoring is unaffected.

---

## Release records for the public v3 archive (not deviations)

These records describe how the public release differs from the private repo. None is a protocol step, a protocol change or a new deviation number. No frozen file, no raw output and no registered value changes. The ledger values are unchanged.

- **Stored report sha256 (`2026-12-07`, approved by Varma, approval log q131, option A):** `paper_rebuild/derived/paper-values-build1.json` now stores the sha256 of the export-sanitized text of `results/v3/build1/REPORT-build1.md`. The private repo calls the export's own sanitizer (`scripts/export_sanitize.py`). The release ships the report already sanitized, so it hashes the file as is. This record did not edit the report file. Its later rewording is the next record.
  - Original file (superseded by the next record): `b8bbc370d0aca8d03dadf9b49f25024d95da20ebed5258d216b1e3e601e34190`
  - Sanitized text (superseded by the next record): `209e0bce201174fae1062fee6a2cf892b1649f4dd052c56e6d1fcaa1af1681f2`
- **Report and scorer records without tool names (`2026-12-07`, rule of the project owner, 2026-12-07):** The repo and the release name no coding tool. In `REPORT-build1.md`, incident items 2 and 3 named the tool that ran the headless build session. They now say "the build session" and "the headless build session". One provenance line in section 10 now opens with "Written by", with no tool named. Times, exit codes, amounts and meaning are unchanged. The stored report sha256 moved with the wording, so `paper-values-build1.json` was rebuilt. Only its two report sha256 fields changed. In the Add-on B known issue above, Route 2 is now named "second scorer", with the folder prefix dropped from its two file names. Both SHA-256 values there are unchanged.
  - Original file (current): `3d2651c54ff99ffda3e9058a0158ffa5521d2bb99df218bc4823d7fc9057f1d3`
  - Sanitized text (current, stored in `paper-values-build1.json`): `d13bcaccb45ae30ecd756bd80792840c0c07d45f36e4518427fb8a93c6e0c4ab`
- **Repo-relative path fields (`2026-12-07`):** `paper_values_build1.py`, `score_addon_b.py` and `score_addon_c2_gated.py` now write their stored path fields as repo-relative paths, or as `<repo root>`. The rebuilt files are the same in every checkout. Only those path fields changed in the committed derived files.
- **Add-on B metrics stripped for release (`2026-12-07`, approved by Varma, approval log q133, option A):** CHARTER section 5 rule 8 allows released metric files to hold action names, flags, counts, timings and hashes, with no view, note or prompt text. The Add-on B `metrics.jsonl` rows store the decider reply as an action token plus a free-text reason, and the reason paraphrases view content. The release ships each file with the reason dropped and the action token kept. Every other field is kept. The private repo keeps the original files. The script is `paper_rebuild/strip_addon_b_reasons.py` and its manifest is `paper_rebuild/addon_b_rule8_strip.json`. Scores and unparsed counts read only the action token, so they do not change.
  - `results/v3/addons/addon_b/haiku-5-5/metrics.jsonl`: original `fc68ccacb0fb1debf1a0e8671fca8d0db3679730142dcd31cb193b30132932d1`, stripped `79ed645cf46dfc50c049d371a0b238449ce86e3a3b76198071dd7510494ddeca`, `4500` of `4500` rows carried a reason.
  - `results/v3/addons/addon_b/opencode-deepseek-v4.1-flash/metrics.jsonl`: original `40fcda7dc8e0436c702f49a9b10178df01525244ad456a51b551eb971b67124b`, stripped `8cd2292e928dfde082d532f2fb56ddd764fa9669d948d3441c60117df8f74ee4`, `4500` of `4500` rows carried a reason.
  - `results/v3/addons/addon_b/opencode-glm-5.3-flash/metrics.jsonl`: original `315388e281d8c49965b997687a8d0fc4ebfa513111b3797a7fa1593e8d2a27ca`, stripped `ca3a0998032559990c392f508798d2acf0dcb2129982357f866138433d80e62e`, `4500` of `4500` rows carried a reason.
  - `results/v3/addons/addon_b/opencode-minimax-m3/metrics.jsonl`: original `efbc91cb9eea000fa32435b36f3dc7dce67edc233c515015cbf652d5a215dd8e`, stripped `9b874415217547747cbcc0c18b1b560fca166fdcc0768ed83af9b2c464e658f1`, `4498` of `4500` rows carried a reason.
  - `results/v3/addons/addon_b/opencode-qwen3.8-flash/metrics.jsonl`: original `3eeea1ae872ecb7c4e07d89fa1ece45b7e38d21677dad4f124b40952cbdcb981`, stripped `a958b400bdc00553a4867024b8d92724fe9375ce3332ec24bc54f658a4214c5a`, `4254` of `4500` rows carried a reason.

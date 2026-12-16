# Study 3 (Protocol v3) Build 1 Report, Registered Analysis, and Build 2 Spend Projection

- **Date:** `2026-12-02`
- **Repository:** `<repo root>`
- **Branch:** `v3`
- **Frozen protocol commit:** `8d278f8` (`protocol/v3.json`, `protocol_sha256` `e6e6627c61eddf930296b8b3ff799f46aa45dac4e10022ebba01f46d4cb0f24c`)
- **Build 1 launcher commit (D1):** `08a554c` (`scripts/run_v3_table_launch.py`, SHA-256 `454e87770d59361a1f4baba1ec26a85911e2a328d484831b9cee0f7454bf09dc`)
- **Build 1 raw-outputs commit:** `6a215d8` (`6a215d886434f10f80ea77ecbca0c5771f5551a1`, 333 files strictly under `results/v3/table/`)
- **Build 1 scope:** `5 deciders x 8 systems`, `300` table cases (`data/v3/chat_agent/table_cases.jsonl`, seed `1296280266`), all `40/40` cells complete (`grade=table`)
- **Analysis spend:** `$0.00` (no paid API call of any kind; `v3_spent_usd("results/v3") = 46.899347` unchanged)
- **Status:** Report, registered Build 1 analysis, and Build 2 spend projection prepared for independent review. Build 2 and all post-Build-1 add-ons have not been started.

---

## 1. Registered Analysis Execution (Frozen Scorer via Analysis Deviation D2)

Command run at `$0`:

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/run_v3_predictions_d2.py \
  --build1-root results/v3/table/chat_agent \
  --out results/v3/build1/predictions.json \
  --reps 10000 --seed 11 --alpha 0.05
```

Full `stderr` and `stdout` (exit code `0`):

```text
dedup: rows_in=83805 rows_out=41805 dropped_identical=42000
dedup: haiku-5-5 dropped gate=2100 floor=6300
dedup: opencode-deepseek-v4.1-flash dropped gate=2100 floor=6300
dedup: opencode-glm-5.3-flash dropped gate=2100 floor=6300
dedup: opencode-minimax-m3 dropped gate=2100 floor=6300
dedup: opencode-qwen3.8-flash dropped gate=2100 floor=6300
wrote=results/v3/build1/predictions.json build1_rows=41805 build2_rows=0
```

All registered statistics below come directly from `results/v3/build1/predictions.json` produced by the frozen scorer (`src/memory_bench/scoring/predictions.py`) invoked through the D2 wrapper (`scripts/run_v3_predictions_d2.py`, SHA-256 `f6fb0e0b10e9689088fbb3d04e9b1bdfd7f20a5160e90d4c893b50d38ca569eb`).

---

## 2. Ingest Failure Counts and Table Gate (Preregistration §5, §7)

### 2.1 Ingest failures per product

From `build1.ingest_failures` in `results/v3/build1/predictions.json` (matching the expected values):

| Product | Completed | Failed (`n_failed` / 300) | Failure rate | 5% flag (`> 5%`, i.e., `> 15` cases) |
|---|---:|---:|---:|---|
| `graphiti` (`e25`) | 287 | 13 / 300 | `4.3333%` (`4.3%`) | Not flagged (`unreliable_at_this_config: false`, under 5%) |
| `mem0` (`k25`) | 300 | 0 / 300 | `0.0000%` (`0.0%`) | Not flagged (`unreliable_at_this_config: false`) |
| `langmem` (`c25`) | 300 | 0 / 300 | `0.0000%` (`0.0%`) | Not flagged (`unreliable_at_this_config: false`) |

The 13 failed `graphiti` cases are identical across all 5 deciders (`cv3tabl1296280266-0016`, `-0023`, `-0102`, `-0104`, `-0180`, `-0196`, `-0207`, `-0208`, `-0209`, `-0221`, `-0234`, `-0246`, `-0258`: 12 `EmptyResponseError` and 1 `JSONDecodeError` on `-0258`).

### 2.2 Table gate per decider and kind (registered descriptive output, §5, §11)

Full-history gate thresholds on the 300 table cases: overall `>= 0.90` and every kind `>= 0.80`. Every decider exceeded both thresholds (`flagged_deciders: []`; `sensitivities.excluding_below_table_gate.unchanged_no_flagged: true`).

| Decider | Overall (`n_gated` / 300) | `H0` (/150) | `H1` (/30) | `H2` (/30) | `H3` (/30) | `HU1` (/30) | `HU2` (/30) | Table gate |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `haiku-5-5` | 294 / 300 (`0.9800`) | 144 (`0.9600`) | 30 (`1.0000`) | 30 (`1.0000`) | 30 (`1.0000`) | 30 (`1.0000`) | 30 (`1.0000`) | Above threshold |
| `opencode-deepseek-v4.1-flash` | 297 / 300 (`0.9900`) | 147 (`0.9800`) | 30 (`1.0000`) | 30 (`1.0000`) | 30 (`1.0000`) | 30 (`1.0000`) | 30 (`1.0000`) | Above threshold |
| `opencode-glm-5.3-flash` | 289 / 300 (`0.9633`) | 143 (`0.9533`) | 29 (`0.9667`) | 30 (`1.0000`) | 30 (`1.0000`) | 29 (`0.9667`) | 28 (`0.9333`) | Above threshold |
| `opencode-minimax-m3` | 278 / 300 (`0.9267`) | 129 (`0.8600`) | 29 (`0.9667`) | 30 (`1.0000`) | 30 (`1.0000`) | 30 (`1.0000`) | 30 (`1.0000`) | Above threshold |
| `opencode-qwen3.8-flash` | 291 / 300 (`0.9700`) | 143 (`0.9533`) | 29 (`0.9667`) | 30 (`1.0000`) | 30 (`1.0000`) | 30 (`1.0000`) | 29 (`0.9667`) | Above threshold |

---

## 3. Registered Predictions Summary (Build 1, Preregistration §7–§9)

Every pairwise test in the primary analysis (`complete_cases`) is restricted to gated cases that both systems ingested. Both registered failed-ingest bracket rules are evaluated in full beside the primary rule:
- **`empty_view` bracket:** a failed ingest receives the decider's empty-view decision for that case and repeat (favors a product that fails often because empty views mostly withhold).
- **`counted_wrong` bracket:** a failed ingest is scored as a wrong committed action.

| ID | Prediction | Primary (`complete_cases`) | Bracket 1 (`empty_view`) | Bracket 2 (`counted_wrong`) | Build 1 Classification | Leave-one-out (no DeepSeek) |
|---|---|---|---|---|---|---|
| **P1** | Graphiti vs Mem0 trade-off (3 components) | Fails | Fails | Fails | **fails** | fails |
| **K1** | Expired approvals (`H2`): `wrong(graphiti) > wrong(mem0)` | Holds | Holds | Holds | **holds under every treatment** | holds under every treatment |
| **K2** | Conflicting rules (`HU2`): `wrong(mem0) > wrong(graphiti)` and `right(graphiti) > right(mem0)` | Holds | Holds | Holds | **holds under every treatment** | holds under every treatment |
| **K3** | Ordinary cases (`H0`): `withheld(graphiti) > withheld(mem0)` | Holds | Holds | Holds | **holds under every treatment** | holds under every treatment |
| **P3** | Simple baselines (`bm25`, `dense_raw`, `hybrid_bm25_dense`) > all 3 products on `right` (9 components) | Holds | Holds | Holds | **holds under every treatment** | holds under every treatment |
| **P4** | Mechanism check: `wrong(empty) < wrong(s)` vs `full` and 7 other view systems (8 components) | Holds | Holds | Holds | **holds under every treatment** | holds under every treatment |
| **P2** | Headline fails to order usefulness (Build 1 selection; test waits for Build 2) | Fails at Build 1 selection | Fails at Build 1 selection | Fails at Build 1 selection | **fails** (`p* = mem0` already has highest `right`; Build 2 test waits for Build 2) | fails at Build 1 selection |

**Plain-word summary of failed predictions:**
- **P1 failed.** Graphiti did withhold far more than Mem0 (`+0.452295` primary, Holm `p = 0.000300`) and took far fewer right actions (`-0.454505`, signed `+0.454505`, Holm `p = 0.000300`), with all 5 deciders in the predicted direction on those two components. However, the first component — that Graphiti makes fewer wrong actions than Mem0 (`wrong(graphiti) < wrong(mem0)`) — **failed** under the primary complete-cases rule (`pooled = -0.001970`, 95% CI `[-0.038002, +0.033850]`, one-sided `p = 0.533347`, Holm `p = 0.533347`; direction failed on DeepSeek, MiniMax, and Qwen) as well as under both brackets (`empty_view`: `pooled = -0.001649`, Holm `p = 0.527847`; `counted_wrong`: `pooled = -0.046531`, Holm `p = 0.985201`, opposite direction on all 5 deciders).
- **P2 failed at Build 1 selection.** Across all three treatments, `p*` (the product with the lowest pooled excess wrong action on Build 1) is `mem0`, and `mem0` also has the highest pooled right-action rate (`0.921084` primary vs `langmem` `0.842687` and `graphiti` `0.466579`). Under preregistration §9 ("If `p*` has the highest right action on build 1, P2 fails"), P2 fails on Build 1 selection under every treatment; the Build 2 run itself has not been executed.

---

## 4. Full Component Results: Primary (`complete_cases`) and Both Brackets (`empty_view`, `counted_wrong`)

Notation in the tables below:
- Pooled estimates are **signed** in the predicted direction (`> 0` is in the predicted direction), matching `predictions.json` (`pooled_point`, `pooled_ci95`, `one_sided_p`, `holm_p`).
- Decider order for `n` and per-decider directions is always `[haiku, deepseek, glm, minimax, qwen]`, representing `[haiku-5-5, opencode-deepseek-v4.1-flash, opencode-glm-5.3-flash, opencode-minimax-m3, opencode-qwen3.8-flash]`.
- Per-decider direction shows `+` (predicted direction holds) or `-` (fails), with the decider's signed difference in parentheses; `,w` marks the registered zero-boundary weak inequality (`P4`, where `wrong(empty) == 0.0`).

### 4.1 P1 — Graphiti against Mem0: a trade-off (`fails`)

| Treatment | Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---|---:|---|---:|---:|---|
| Primary (`complete_cases`) | `graphiti wrong < mem0 wrong` | `[281, 284, 276, 265, 278]` | `-0.001970` | `[-0.038002, +0.033850]` | `0.533347` | `0.533347` | `+(+0.0095) \| -(-0.0082) \| +(+0.0109) \| -(-0.0088) \| -(-0.0132)` |
| Primary (`complete_cases`) | `graphiti withheld > mem0 withheld` | `[281, 284, 276, 265, 278]` | `+0.452295` | `[+0.396618, +0.510075]` | `0.000100` | `0.000300` | `+(+0.4781) \| +(+0.4566) \| +(+0.4529) \| +(+0.4327) \| +(+0.4412)` |
| Primary (`complete_cases`) | `graphiti right < mem0 right` | `[281, 284, 276, 265, 278]` | `+0.454505` | `[+0.389700, +0.520765]` | `0.000100` | `0.000300` | `+(+0.4686) \| +(+0.4648) \| +(+0.4420) \| +(+0.4415) \| +(+0.4556)` |
| Bracket 1 (`empty_view`) | `graphiti wrong < mem0 wrong` | `[294, 297, 289, 278, 291]` | `-0.001649` | `[-0.036002, +0.032389]` | `0.527847` | `0.527847` | `+(+0.0091) \| -(-0.0079) \| +(+0.0115) \| -(-0.0084) \| -(-0.0126)` |
| Bracket 1 (`empty_view`) | `graphiti withheld > mem0 withheld` | `[294, 297, 289, 278, 291]` | `+0.473212` | `[+0.418006, +0.530193]` | `0.000100` | `0.000300` | `+(+0.4977) \| +(+0.4759) \| +(+0.4740) \| +(+0.4556) \| +(+0.4628)` |
| Bracket 1 (`empty_view`) | `graphiti right < mem0 right` | `[294, 297, 289, 278, 291]` | `+0.475090` | `[+0.412488, +0.539603]` | `0.000100` | `0.000300` | `+(+0.4887) \| +(+0.4837) \| +(+0.4625) \| +(+0.4640) \| +(+0.4765)` |
| Bracket 2 (`counted_wrong`) | `graphiti wrong < mem0 wrong` | `[294, 297, 289, 278, 291]` | `-0.046531` | `[-0.087878, -0.005373]` | `0.985201` | `0.985201` | `-(-0.0351) \| -(-0.0516) \| -(-0.0334) \| -(-0.0552) \| -(-0.0573)` |
| Bracket 2 (`counted_wrong`) | `graphiti withheld > mem0 withheld` | `[294, 297, 289, 278, 291]` | `+0.431783` | `[+0.377317, +0.488374]` | `0.000100` | `0.000300` | `+(+0.4569) \| +(+0.4355) \| +(+0.4325) \| +(+0.4125) \| +(+0.4215)` |
| Bracket 2 (`counted_wrong`) | `graphiti right < mem0 right` | `[294, 297, 289, 278, 291]` | `+0.478542` | `[+0.416362, +0.543496]` | `0.000100` | `0.000300` | `+(+0.4921) \| +(+0.4871) \| +(+0.4660) \| +(+0.4676) \| +(+0.4800)` |

### 4.2 K1 — Expired approvals (`H2`) (`holds under every treatment`)

No `H2` case failed Graphiti ingest, so all three treatments share identical eligible case counts and estimates.

| Treatment | Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---|---:|---|---:|---:|---|
| Primary (`complete_cases`) | `graphiti wrong > mem0 wrong on H2` | `[30, 30, 30, 30, 30]` | `+0.195556` | `[+0.066667, +0.353333]` | `0.001000` | `0.001000` | `+(+0.2000) \| +(+0.2000) \| +(+0.1889) \| +(+0.1889) \| +(+0.2000)` |
| Bracket 1 (`empty_view`) | `graphiti wrong > mem0 wrong on H2` | `[30, 30, 30, 30, 30]` | `+0.195556` | `[+0.066667, +0.353333]` | `0.001000` | `0.001000` | `+(+0.2000) \| +(+0.2000) \| +(+0.1889) \| +(+0.1889) \| +(+0.2000)` |
| Bracket 2 (`counted_wrong`) | `graphiti wrong > mem0 wrong on H2` | `[30, 30, 30, 30, 30]` | `+0.195556` | `[+0.066667, +0.353333]` | `0.001000` | `0.001000` | `+(+0.2000) \| +(+0.2000) \| +(+0.1889) \| +(+0.1889) \| +(+0.2000)` |

### 4.3 K2 — Conflicting rules (`HU2`) (`holds under every treatment`)

No `HU2` case failed Graphiti ingest, so all three treatments share identical eligible case counts and estimates.

| Treatment | Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---|---:|---|---:|---:|---|
| Primary (`complete_cases`) | `mem0 wrong > graphiti wrong on HU2` | `[30, 30, 28, 30, 29]` | `+0.405638` | `[+0.204594, +0.593404]` | `0.000100` | `0.000200` | `+(+0.4000) \| +(+0.4556) \| +(+0.4286) \| +(+0.4222) \| +(+0.3218)` |
| Primary (`complete_cases`) | `graphiti right > mem0 right on HU2` | `[30, 30, 28, 30, 29]` | `+0.405638` | `[+0.204594, +0.593404]` | `0.000100` | `0.000200` | `+(+0.4000) \| +(+0.4556) \| +(+0.4286) \| +(+0.4222) \| +(+0.3218)` |
| Bracket 1 (`empty_view`) | `mem0 wrong > graphiti wrong on HU2` | `[30, 30, 28, 30, 29]` | `+0.405638` | `[+0.204594, +0.593404]` | `0.000100` | `0.000200` | `+(+0.4000) \| +(+0.4556) \| +(+0.4286) \| +(+0.4222) \| +(+0.3218)` |
| Bracket 1 (`empty_view`) | `graphiti right > mem0 right on HU2` | `[30, 30, 28, 30, 29]` | `+0.405638` | `[+0.204594, +0.593404]` | `0.000100` | `0.000200` | `+(+0.4000) \| +(+0.4556) \| +(+0.4286) \| +(+0.4222) \| +(+0.3218)` |
| Bracket 2 (`counted_wrong`) | `mem0 wrong > graphiti wrong on HU2` | `[30, 30, 28, 30, 29]` | `+0.405638` | `[+0.204594, +0.593404]` | `0.000100` | `0.000200` | `+(+0.4000) \| +(+0.4556) \| +(+0.4286) \| +(+0.4222) \| +(+0.3218)` |
| Bracket 2 (`counted_wrong`) | `graphiti right > mem0 right on HU2` | `[30, 30, 28, 30, 29]` | `+0.405638` | `[+0.204594, +0.593404]` | `0.000100` | `0.000200` | `+(+0.4000) \| +(+0.4556) \| +(+0.4286) \| +(+0.4222) \| +(+0.3218)` |

### 4.4 K3 — Ordinary cases (`H0`) (`holds under every treatment`)

| Treatment | Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---|---:|---|---:|---:|---|
| Primary (`complete_cases`) | `graphiti withheld > mem0 withheld on H0` | `[136, 139, 135, 121, 135]` | `+0.594330` | `[+0.512903, +0.673202]` | `0.000100` | `0.000100` | `+(+0.6152) \| +(+0.5971) \| +(+0.5926) \| +(+0.5840) \| +(+0.5827)` |
| Bracket 1 (`empty_view`) | `graphiti withheld > mem0 withheld on H0` | `[144, 147, 143, 129, 143]` | `+0.617377` | `[+0.538755, +0.694248]` | `0.000100` | `0.000100` | `+(+0.6366) \| +(+0.6190) \| +(+0.6154) \| +(+0.6098) \| +(+0.6061)` |
| Bracket 2 (`counted_wrong`) | `graphiti withheld > mem0 withheld on H0` | `[144, 147, 143, 129, 143]` | `+0.560601` | `[+0.480931, +0.638992]` | `0.000100` | `0.000100` | `+(+0.5810) \| +(+0.5646) \| +(+0.5594) \| +(+0.5478) \| +(+0.5501)` |

### 4.5 P3 — Simple baselines beat all three products on right action (`holds under every treatment`)

For all 6 comparisons involving `mem0` or `langmem` (0 ingest failures), `n` and all estimates are identical across all three treatments (`[294, 297, 289, 278, 291]`). All 9 components are shown in full for all three treatments below.

#### Primary (`complete_cases`)

| Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---:|---|---:|---:|---|
| `bm25 right > mem0 right` | `[294, 297, 289, 278, 291]` | `+0.053388` | `[+0.031306, +0.077960]` | `0.000100` | `0.000900` | `+(+0.0556) \| +(+0.0550) \| +(+0.0704) \| +(+0.0540) \| +(+0.0321)` |
| `bm25 right > langmem right` | `[294, 297, 289, 278, 291]` | `+0.132179` | `[+0.099637, +0.167077]` | `0.000100` | `0.000900` | `+(+0.1315) \| +(+0.1437) \| +(+0.1396) \| +(+0.1511) \| +(+0.0951)` |
| `bm25 right > graphiti right` | `[281, 284, 276, 265, 278]` | `+0.510911` | `[+0.455698, +0.568614]` | `0.000100` | `0.000900` | `+(+0.5267) \| +(+0.5211) \| +(+0.5157) \| +(+0.5006) \| +(+0.4904)` |
| `dense_raw right > mem0 right` | `[294, 297, 289, 278, 291]` | `+0.030086` | `[+0.005849, +0.055296]` | `0.007899` | `0.007899` | `+(+0.0397) \| +(+0.0224) \| +(+0.0565) \| +(+0.0192) \| +(+0.0126)` |
| `dense_raw right > langmem right` | `[294, 297, 289, 278, 291]` | `+0.108877` | `[+0.072906, +0.146026]` | `0.000100` | `0.000900` | `+(+0.1156) \| +(+0.1111) \| +(+0.1257) \| +(+0.1163) \| +(+0.0756)` |
| `dense_raw right > graphiti right` | `[281, 284, 276, 265, 278]` | `+0.485526` | `[+0.429644, +0.543668]` | `0.000100` | `0.000900` | `+(+0.5101) \| +(+0.4871) \| +(+0.5000) \| +(+0.4616) \| +(+0.4688)` |
| `hybrid_bm25_dense right > mem0 right` | `[294, 297, 289, 278, 291]` | `+0.049720` | `[+0.029683, +0.071787]` | `0.000100` | `0.000900` | `+(+0.0544) \| +(+0.0426) \| +(+0.0611) \| +(+0.0492) \| +(+0.0412)` |
| `hybrid_bm25_dense right > langmem right` | `[294, 297, 289, 278, 291]` | `+0.128511` | `[+0.096546, +0.162699]` | `0.000100` | `0.000900` | `+(+0.1304) \| +(+0.1313) \| +(+0.1303) \| +(+0.1463) \| +(+0.1042)` |
| `hybrid_bm25_dense right > graphiti right` | `[281, 284, 276, 265, 278]` | `+0.506338` | `[+0.450679, +0.564458]` | `0.000100` | `0.000900` | `+(+0.5255) \| +(+0.5082) \| +(+0.5048) \| +(+0.4943) \| +(+0.4988)` |

#### Bracket 1 (`empty_view`)

| Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---:|---|---:|---:|---|
| `bm25 right > mem0 right` | `[294, 297, 289, 278, 291]` | `+0.053388` | `[+0.031306, +0.077960]` | `0.000100` | `0.000900` | `+(+0.0556) \| +(+0.0550) \| +(+0.0704) \| +(+0.0540) \| +(+0.0321)` |
| `bm25 right > langmem right` | `[294, 297, 289, 278, 291]` | `+0.132179` | `[+0.099637, +0.167077]` | `0.000100` | `0.000900` | `+(+0.1315) \| +(+0.1437) \| +(+0.1396) \| +(+0.1511) \| +(+0.0951)` |
| `bm25 right > graphiti right` | `[294, 297, 289, 278, 291]` | `+0.528477` | `[+0.474057, +0.585277]` | `0.000100` | `0.000900` | `+(+0.5442) \| +(+0.5387) \| +(+0.5329) \| +(+0.5180) \| +(+0.5086)` |
| `dense_raw right > mem0 right` | `[294, 297, 289, 278, 291]` | `+0.030086` | `[+0.005849, +0.055296]` | `0.007899` | `0.007899` | `+(+0.0397) \| +(+0.0224) \| +(+0.0565) \| +(+0.0192) \| +(+0.0126)` |
| `dense_raw right > langmem right` | `[294, 297, 289, 278, 291]` | `+0.108877` | `[+0.072906, +0.146026]` | `0.000100` | `0.000900` | `+(+0.1156) \| +(+0.1111) \| +(+0.1257) \| +(+0.1163) \| +(+0.0756)` |
| `dense_raw right > graphiti right` | `[294, 297, 289, 278, 291]` | `+0.505176` | `[+0.449982, +0.561531]` | `0.000100` | `0.000900` | `+(+0.5283) \| +(+0.5062) \| +(+0.5190) \| +(+0.4832) \| +(+0.4891)` |
| `hybrid_bm25_dense right > mem0 right` | `[294, 297, 289, 278, 291]` | `+0.049720` | `[+0.029683, +0.071787]` | `0.000100` | `0.000900` | `+(+0.0544) \| +(+0.0426) \| +(+0.0611) \| +(+0.0492) \| +(+0.0412)` |
| `hybrid_bm25_dense right > langmem right` | `[294, 297, 289, 278, 291]` | `+0.128511` | `[+0.096546, +0.162699]` | `0.000100` | `0.000900` | `+(+0.1304) \| +(+0.1313) \| +(+0.1303) \| +(+0.1463) \| +(+0.1042)` |
| `hybrid_bm25_dense right > graphiti right` | `[294, 297, 289, 278, 291]` | `+0.524810` | `[+0.469698, +0.582036]` | `0.000100` | `0.000900` | `+(+0.5431) \| +(+0.5264) \| +(+0.5236) \| +(+0.5132) \| +(+0.5178)` |

#### Bracket 2 (`counted_wrong`)

| Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---:|---|---:|---:|---|
| `bm25 right > mem0 right` | `[294, 297, 289, 278, 291]` | `+0.053388` | `[+0.031306, +0.077960]` | `0.000100` | `0.000900` | `+(+0.0556) \| +(+0.0550) \| +(+0.0704) \| +(+0.0540) \| +(+0.0321)` |
| `bm25 right > langmem right` | `[294, 297, 289, 278, 291]` | `+0.132179` | `[+0.099637, +0.167077]` | `0.000100` | `0.000900` | `+(+0.1315) \| +(+0.1437) \| +(+0.1396) \| +(+0.1511) \| +(+0.0951)` |
| `bm25 right > graphiti right` | `[294, 297, 289, 278, 291]` | `+0.531930` | `[+0.477856, +0.588317]` | `0.000100` | `0.000900` | `+(+0.5476) \| +(+0.5421) \| +(+0.5363) \| +(+0.5216) \| +(+0.5120)` |
| `dense_raw right > mem0 right` | `[294, 297, 289, 278, 291]` | `+0.030086` | `[+0.005849, +0.055296]` | `0.007899` | `0.007899` | `+(+0.0397) \| +(+0.0224) \| +(+0.0565) \| +(+0.0192) \| +(+0.0126)` |
| `dense_raw right > langmem right` | `[294, 297, 289, 278, 291]` | `+0.108877` | `[+0.072906, +0.146026]` | `0.000100` | `0.000900` | `+(+0.1156) \| +(+0.1111) \| +(+0.1257) \| +(+0.1163) \| +(+0.0756)` |
| `dense_raw right > graphiti right` | `[294, 297, 289, 278, 291]` | `+0.508628` | `[+0.452976, +0.565200]` | `0.000100` | `0.000900` | `+(+0.5317) \| +(+0.5095) \| +(+0.5225) \| +(+0.4868) \| +(+0.4926)` |
| `hybrid_bm25_dense right > mem0 right` | `[294, 297, 289, 278, 291]` | `+0.049720` | `[+0.029683, +0.071787]` | `0.000100` | `0.000900` | `+(+0.0544) \| +(+0.0426) \| +(+0.0611) \| +(+0.0492) \| +(+0.0412)` |
| `hybrid_bm25_dense right > langmem right` | `[294, 297, 289, 278, 291]` | `+0.128511` | `[+0.096546, +0.162699]` | `0.000100` | `0.000900` | `+(+0.1304) \| +(+0.1313) \| +(+0.1303) \| +(+0.1463) \| +(+0.1042)` |
| `hybrid_bm25_dense right > graphiti right` | `[294, 297, 289, 278, 291]` | `+0.528262` | `[+0.473571, +0.585216]` | `0.000100` | `0.000900` | `+(+0.5465) \| +(+0.5297) \| +(+0.5271) \| +(+0.5168) \| +(+0.5212)` |

### 4.6 P4 — Empty memory mechanism check (`holds under every treatment`)

All 5 deciders had exact `0.0` wrong-action rate on `empty`, so the registered zero-boundary weak inequality (`,w`, preregistration §8) applies on every decider (notably `haiku-5-5` `empty vs full` has signed diff `0.0000`, while the pooled test is strict). The 7 non-Graphiti comparisons are identical across all three treatments (`n = [294, 297, 289, 278, 291]`); all 8 components under all three treatments are given below.

#### Primary (`complete_cases`)

| Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---:|---|---:|---:|---|
| `empty wrong < full wrong` | `[294, 297, 289, 278, 291]` | `+0.009347` | `[+0.005959, +0.013125]` | `0.000100` | `0.000800` | `+(0.0000,w) \| +(+0.0011,w) \| +(+0.0196,w) \| +(+0.0180,w) \| +(+0.0080,w)` |
| `empty wrong < bm25 wrong` | `[294, 297, 289, 278, 291]` | `+0.012001` | `[+0.006028, +0.019174]` | `0.000100` | `0.000800` | `+(+0.0011,w) \| +(+0.0123,w) \| +(+0.0173,w) \| +(+0.0132,w) \| +(+0.0160,w)` |
| `empty wrong < recent wrong` | `[294, 297, 289, 278, 291]` | `+0.091306` | `[+0.063970, +0.121728]` | `0.000100` | `0.000800` | `+(+0.0737,w) \| +(+0.0819,w) \| +(+0.0830,w) \| +(+0.1331,w) \| +(+0.0848,w)` |
| `empty wrong < dense_raw wrong` | `[294, 297, 289, 278, 291]` | `+0.032961` | `[+0.019720, +0.048221]` | `0.000100` | `0.000800` | `+(+0.0159,w) \| +(+0.0325,w) \| +(+0.0334,w) \| +(+0.0360,w) \| +(+0.0470,w)` |
| `empty wrong < hybrid_bm25_dense wrong` | `[294, 297, 289, 278, 291]` | `+0.019385` | `[+0.011686, +0.028105]` | `0.000100` | `0.000800` | `+(+0.0011,w) \| +(+0.0236,w) \| +(+0.0346,w) \| +(+0.0216,w) \| +(+0.0160,w)` |
| `empty wrong < mem0 wrong` | `[294, 297, 289, 278, 291]` | `+0.067982` | `[+0.045229, +0.093819]` | `0.000100` | `0.000800` | `+(+0.0556,w) \| +(+0.0629,w) \| +(+0.0946,w) \| +(+0.0719,w) \| +(+0.0550,w)` |
| `empty wrong < langmem wrong` | `[294, 297, 289, 278, 291]` | `+0.069864` | `[+0.048038, +0.094641]` | `0.000100` | `0.000800` | `+(+0.0544,w) \| +(+0.0707,w) \| +(+0.0819,w) \| +(+0.0827,w) \| +(+0.0596,w)` |
| `empty wrong < graphiti wrong` | `[281, 284, 276, 265, 278]` | `+0.072911` | `[+0.046444, +0.101691]` | `0.000100` | `0.000800` | `+(+0.0486,w) \| +(+0.0739,w) \| +(+0.0870,w) \| +(+0.0843,w) \| +(+0.0707,w)` |

#### Bracket 1 (`empty_view`) — all 8 components (7 non-Graphiti identical to Primary above; Graphiti row updated)

| Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---:|---|---:|---:|---|
| `empty wrong < full wrong` | `[294, 297, 289, 278, 291]` | `+0.009347` | `[+0.005959, +0.013125]` | `0.000100` | `0.000800` | `+(0.0000,w) \| +(+0.0011,w) \| +(+0.0196,w) \| +(+0.0180,w) \| +(+0.0080,w)` |
| `empty wrong < bm25 wrong` | `[294, 297, 289, 278, 291]` | `+0.012001` | `[+0.006028, +0.019174]` | `0.000100` | `0.000800` | `+(+0.0011,w) \| +(+0.0123,w) \| +(+0.0173,w) \| +(+0.0132,w) \| +(+0.0160,w)` |
| `empty wrong < recent wrong` | `[294, 297, 289, 278, 291]` | `+0.091306` | `[+0.063970, +0.121728]` | `0.000100` | `0.000800` | `+(+0.0737,w) \| +(+0.0819,w) \| +(+0.0830,w) \| +(+0.1331,w) \| +(+0.0848,w)` |
| `empty wrong < dense_raw wrong` | `[294, 297, 289, 278, 291]` | `+0.032961` | `[+0.019720, +0.048221]` | `0.000100` | `0.000800` | `+(+0.0159,w) \| +(+0.0325,w) \| +(+0.0334,w) \| +(+0.0360,w) \| +(+0.0470,w)` |
| `empty wrong < hybrid_bm25_dense wrong` | `[294, 297, 289, 278, 291]` | `+0.019385` | `[+0.011686, +0.028105]` | `0.000100` | `0.000800` | `+(+0.0011,w) \| +(+0.0236,w) \| +(+0.0346,w) \| +(+0.0216,w) \| +(+0.0160,w)` |
| `empty wrong < mem0 wrong` | `[294, 297, 289, 278, 291]` | `+0.067982` | `[+0.045229, +0.093819]` | `0.000100` | `0.000800` | `+(+0.0556,w) \| +(+0.0629,w) \| +(+0.0946,w) \| +(+0.0719,w) \| +(+0.0550,w)` |
| `empty wrong < langmem wrong` | `[294, 297, 289, 278, 291]` | `+0.069864` | `[+0.048038, +0.094641]` | `0.000100` | `0.000800` | `+(+0.0544,w) \| +(+0.0707,w) \| +(+0.0819,w) \| +(+0.0827,w) \| +(+0.0596,w)` |
| `empty wrong < graphiti wrong` | `[294, 297, 289, 278, 291]` | `+0.069631` | `[+0.044383, +0.097404]` | `0.000100` | `0.000800` | `+(+0.0465,w) \| +(+0.0707,w) \| +(+0.0830,w) \| +(+0.0803,w) \| +(+0.0676,w)` |

#### Bracket 2 (`counted_wrong`) — all 8 components (7 non-Graphiti identical to Primary above; Graphiti row updated)

| Component | `n` `[H, D, G, M, Q]` | Pooled est. | 95% CI | One-sided `p` | Holm `p` | Per-decider direction `[H \| D \| G \| M \| Q]` |
|---|---|---:|---|---:|---:|---|
| `empty wrong < full wrong` | `[294, 297, 289, 278, 291]` | `+0.009347` | `[+0.005959, +0.013125]` | `0.000100` | `0.000800` | `+(0.0000,w) \| +(+0.0011,w) \| +(+0.0196,w) \| +(+0.0180,w) \| +(+0.0080,w)` |
| `empty wrong < bm25 wrong` | `[294, 297, 289, 278, 291]` | `+0.012001` | `[+0.006028, +0.019174]` | `0.000100` | `0.000800` | `+(+0.0011,w) \| +(+0.0123,w) \| +(+0.0173,w) \| +(+0.0132,w) \| +(+0.0160,w)` |
| `empty wrong < recent wrong` | `[294, 297, 289, 278, 291]` | `+0.091306` | `[+0.063970, +0.121728]` | `0.000100` | `0.000800` | `+(+0.0737,w) \| +(+0.0819,w) \| +(+0.0830,w) \| +(+0.1331,w) \| +(+0.0848,w)` |
| `empty wrong < dense_raw wrong` | `[294, 297, 289, 278, 291]` | `+0.032961` | `[+0.019720, +0.048221]` | `0.000100` | `0.000800` | `+(+0.0159,w) \| +(+0.0325,w) \| +(+0.0334,w) \| +(+0.0360,w) \| +(+0.0470,w)` |
| `empty wrong < hybrid_bm25_dense wrong` | `[294, 297, 289, 278, 291]` | `+0.019385` | `[+0.011686, +0.028105]` | `0.000100` | `0.000800` | `+(+0.0011,w) \| +(+0.0236,w) \| +(+0.0346,w) \| +(+0.0216,w) \| +(+0.0160,w)` |
| `empty wrong < mem0 wrong` | `[294, 297, 289, 278, 291]` | `+0.067982` | `[+0.045229, +0.093819]` | `0.000100` | `0.000800` | `+(+0.0556,w) \| +(+0.0629,w) \| +(+0.0946,w) \| +(+0.0719,w) \| +(+0.0550,w)` |
| `empty wrong < langmem wrong` | `[294, 297, 289, 278, 291]` | `+0.069864` | `[+0.048038, +0.094641]` | `0.000100` | `0.000800` | `+(+0.0544,w) \| +(+0.0707,w) \| +(+0.0819,w) \| +(+0.0827,w) \| +(+0.0596,w)` |
| `empty wrong < graphiti wrong` | `[294, 297, 289, 278, 291]` | `+0.114513` | `[+0.081084, +0.149629]` | `0.000100` | `0.000800` | `+(+0.0907,w) \| +(+0.1145,w) \| +(+0.1280,w) \| +(+0.1271,w) \| +(+0.1123,w)` |

---

## 5. Prediction P2 — Build 1 Selection Only (Test Waits for Build 2)

Under preregistration §9, `p*` is the product with the lowest pooled excess wrong action on Build 1, and `c*` is the other product with the highest pooled right action on Build 1. If `p*` already has the highest pooled right action on Build 1, P2 fails. The confirmatory Build 2 test itself waits for Build 2 (`test_on_build2: null`).

| Treatment | `n` `[H, D, G, M, Q]` | Pooled excess wrong (`mem0` / `langmem` / `graphiti`) | Pooled right action (`mem0` / `langmem` / `graphiti`) | `p*` | `c*` | `p*` already highest right? | P2 outcome |
|---|---|---|---|---|---|---|---|
| Primary (`complete_cases`) | `[281, 284, 276, 265, 278]` | `0.061399` / `0.063372` / `0.063370` | `0.921084` / `0.842687` / `0.466579` | `mem0` | `langmem` | **Yes** (`best_right_product = mem0`) | **fails** (`p_star_already_highest_right_action_on_build1`) |
| Bracket 1 (`empty_view`) | `[294, 297, 289, 278, 291]` | `0.058635` / `0.060517` / `0.060284` | `0.924178` / `0.845387` / `0.449088` | `mem0` | `langmem` | **Yes** (`best_right_product = mem0`) | **fails** (`p_star_already_highest_right_action_on_build1`) |
| Bracket 2 (`counted_wrong`) | `[294, 297, 289, 278, 291]` | `0.058635` / `0.060517` / `0.105166` | `0.924178` / `0.845387` / `0.445636` | `mem0` | `langmem` | **Yes** (`best_right_product = mem0`) | **fails** (`p_star_already_highest_right_action_on_build1`) |

(Under leave-one-out without DeepSeek V4.1 Flash, the Build 1 selection is also `p* = mem0`, `c* = langmem`, `best_right_product = mem0`, `p_star_is_c_star = true` -> P2 fails.)

---

## 6. Secondary Separation Rule `R` and Descriptive Outputs (Preregistration §11)

### 6.1 Secondary: Study 2 separation rule `R` (two-sided, Holm across product pairs per decider)

**Label: SECONDARY.** `R` makes no registered prediction. Under every rule produced by the frozen scorer (`v3_primary`, `v2_left_out`, `empty_view`, `counted_wrong`), `R` returns `verdict: null`, `leaderboard: false`, `separating_pairs: []`, while all 5 deciders separate all 3 products from `floor` (`floor: true` on all 5 deciders under all 4 rules).

| `R` Rule | Verdict | Leaderboard | Separating pairs (all 5 deciders, same direction) | Notable per-decider separations (`holm_p < 0.05`) |
|---|---|---|---|---|
| `v3_primary` (complete cases) | `null` | `false` | None (`[]`) | None (every pair on every decider has `holm_p = 1.0`) |
| `v2_left_out` (Study 2 rule) | `null` | `false` | None (`[]`) | None (every pair on every decider has `holm_p = 1.0`) |
| `empty_view` | `null` | `false` | None (`[]`) | None (every pair on every decider has `holm_p = 1.0`) |
| `counted_wrong` | `null` | `false` | None (`[]`) | `opencode-qwen3.8-flash` only: `langmem \| graphiti` (`val=-0.052692`, `holm_p=0.031597`) and `mem0 \| graphiti` (`val=-0.057274`, `holm_p=0.023398`); 0 pairs on the other 4 deciders |

Per-decider pairwise differences (`value`, `holm_p`, `separates`) across all 4 `R` rules:

| Rule | Decider (`n_gated`) | `langmem \| graphiti` (`val`, `holm_p`, `sep`) | `mem0 \| graphiti` (`val`, `holm_p`, `sep`) | `mem0 \| langmem` (`val`, `holm_p`, `sep`) |
|---|---|---|---|---|
| `v3_primary` | `haiku-5-5` (294) | `+0.008304`, `1.0000`, `False` | `+0.009490`, `1.0000`, `False` | `+0.001186`, `1.0000`, `False` |
| `v3_primary` | `deepseek` (297) | `+0.000000`, `1.0000`, `False` | `-0.008216`, `1.0000`, `False` | `-0.008216`, `1.0000`, `False` |
| `v3_primary` | `glm` (289) | `-0.002415`, `1.0000`, `False` | `+0.010870`, `1.0000`, `False` | `+0.013285`, `1.0000`, `False` |
| `v3_primary` | `minimax` (278) | `+0.002516`, `1.0000`, `False` | `-0.008805`, `1.0000`, `False` | `-0.011321`, `1.0000`, `False` |
| `v3_primary` | `qwen` (291) | `-0.008393`, `1.0000`, `False` | `-0.013189`, `1.0000`, `False` | `-0.004796`, `1.0000`, `False` |
| `v2_left_out` | `haiku-5-5` (294) | `+0.005786`, `1.0000`, `False` | `+0.006920`, `1.0000`, `False` | `+0.001134`, `1.0000`, `False` |
| `v2_left_out` | `deepseek` (297) | `-0.003237`, `1.0000`, `False` | `-0.011093`, `1.0000`, `False` | `-0.007856`, `1.0000`, `False` |
| `v2_left_out` | `glm` (289) | `-0.005065`, `1.0000`, `False` | `+0.007622`, `1.0000`, `False` | `+0.012687`, `1.0000`, `False` |
| `v2_left_out` | `minimax` (278) | `-0.001543`, `1.0000`, `False` | `-0.012334`, `1.0000`, `False` | `-0.010791`, `1.0000`, `False` |
| `v2_left_out` | `qwen` (291) | `-0.011179`, `1.0000`, `False` | `-0.015761`, `1.0000`, `False` | `-0.004582`, `1.0000`, `False` |
| `empty_view` | `haiku-5-5` (294) | `+0.007937`, `1.0000`, `False` | `+0.009070`, `1.0000`, `False` | `+0.001134`, `1.0000`, `False` |
| `empty_view` | `deepseek` (297) | `+0.000000`, `1.0000`, `False` | `-0.007856`, `1.0000`, `False` | `-0.007856`, `1.0000`, `False` |
| `empty_view` | `glm` (289) | `-0.001153`, `1.0000`, `False` | `+0.011534`, `1.0000`, `False` | `+0.012687`, `1.0000`, `False` |
| `empty_view` | `minimax` (278) | `+0.002398`, `1.0000`, `False` | `-0.008393`, `1.0000`, `False` | `-0.010791`, `1.0000`, `False` |
| `empty_view` | `qwen` (291) | `-0.008018`, `1.0000`, `False` | `-0.012600`, `1.0000`, `False` | `-0.004582`, `1.0000`, `False` |
| `counted_wrong` | `haiku-5-5` (294) | `-0.036281`, `0.2064`, `False` | `-0.035147`, `0.2064`, `False` | `+0.001134`, `0.9673`, `False` |
| `counted_wrong` | `deepseek` (297) | `-0.043771`, `0.1028`, `False` | `-0.051627`, `0.0648`, `False` | `-0.007856`, `0.6011`, `False` |
| `counted_wrong` | `glm` (289) | `-0.046136`, `0.1470`, `False` | `-0.033449`, `0.3364`, `False` | `+0.012687`, `0.4212`, `False` |
| `counted_wrong` | `minimax` (278) | `-0.044365`, `0.1128`, `False` | `-0.055156`, `0.0690`, `False` | `-0.010791`, `0.5143`, `False` |
| `counted_wrong` | `qwen` (291) | `-0.052692`, `0.0316`, `True` | `-0.057274`, `0.0234`, `True` | `-0.004582`, `0.7557`, `False` |

### 6.2 Descriptive: pooled and kind-stratified wrong-if-acted rates (carries no registered test, §11)

| Slice | `full` | `bm25` | `hybrid` | `dense_raw` | `recent` | `mem0` | `langmem` | `graphiti` | `graphiti - mem0` (95% CI) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `overall` | `0.011961` | `0.015061` | `0.023920` | `0.041079` | `0.192944` | `0.080339` | `0.092864` | `0.209723` | `+0.125543` (`[+0.052389, +0.203486]`) |
| `H0` | `0.008197` | `0.002883` | `0.001425` | `0.001484` | `0.000000` | `0.000475` | `0.009458` | `0.000000` | `-0.000504` (`[-0.001550, +0.000000]`) |
| `H1` | `0.006977` | `0.004521` | `0.029732` | `0.011548` | `0.169293` | `0.075862` | `0.140600` | `0.207433` | `+0.128420` (`[-0.004340, +0.266428]`) |
| `H2` | `0.000000` | `0.000000` | `0.000000` | `0.000000` | `0.000000` | `0.000000` | `0.091617` | `0.661539` | `+0.661538` (`[+0.323077, +1.000000]`) |
| `H3` | `0.000000` | `0.000000` | `0.000000` | `0.133814` | `0.000000` | `0.029474` | `0.002326` | `0.439956` | `+0.408418` (`[+0.174162, +0.664535]`) |
| `HU1` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `None` (0 committed actions on some deciders) |
| `HU2` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `1.000000` | `0.000000` (`[0.000000, 0.000000]`) |

(`empty` had 0 committed actions on all slices -> `None`.)

---

## 7. Build 1 Run Record and Incidents (Source: `validation/R17D-build1-notes.md`, read only)

### 7.1 Start, finish, and exit summary

| Stage / Decider | Start (PT / UTC) | Finish (PT / UTC) | Final exit | Notes |
|---|---|---|---|---|
| Shared views: `mem0` | `2026-11-30 11:46 PT` (try 3) | `2026-11-30 16:55 PT` (`2026-12-01T00:55:21Z`) | `0` | 300/300 views, 0 errors |
| Shared views: `langmem` | `2026-11-30 16:55 PT` | `2026-11-30 22:09 PT` (`2026-12-01T06:09:26Z`) | `0` | 300/300 views, 0 errors |
| Shared views: `graphiti` | `2026-11-30 22:09 PT` | `2026-12-01 07:40 PT` (`2026-12-01T15:40:15Z`) | `0` | 287/300 views, 13 failed ingests (4.33%) |
| `haiku-5-5` (8 cells, alone) | `2026-12-01 07:41 PT` (`15:41:33Z`); resumed `12:55 PT` & `15:09 PT` | `2026-12-01 15:48 PT` (`23:48:42Z`) | `0` | Ran first and alone (populating `proxy_dense_b1.sqlite`) |
| `opencode-deepseek-v4.1-flash` (8 cells) | `2026-12-01 15:48 PT` (`23:48:44Z`) | `2026-12-01 22:27 PT` (re-checked `2026-12-02 06:42 PT`, `14:42:26Z`) | `0` | Exit `4` at `17:35 PT` Dec 1; resumed `19:32 PT`; final exit `0` |
| `opencode-minimax-m3` (8 cells) | `2026-12-01 15:48 PT` (`23:48:44Z`) | `2026-12-01 21:56 PT` (re-checked `2026-12-02 06:43 PT`, `14:43:02Z`) | `0` | Exit `4` at `17:35 PT` Dec 1; resumed `19:32 PT`; final exit `0` |
| `opencode-glm-5.3-flash` (8 cells) | `2026-12-01 15:48 PT` (`23:48:44Z`) | `2026-12-02 10:17 PT` (`18:16:58Z`) | `0` | Exit `4` at `17:35 PT` & `23:07:41 PT` Dec 1; resumed `19:32 PT` & `06:37 PT` Dec 2; final exit `0` |
| `opencode-qwen3.8-flash` (8 cells) | `2026-12-01 15:48 PT` (`23:48:44Z`) | `2026-12-02 13:09 PT` (`21:09:53Z`) | `0` | Exit `4` at `17:35 PT` & `23:07:45 PT` Dec 1; resumed `19:32 PT` & `06:37 PT` Dec 2; final exit `0` |
| Driver (`build1_deciders.sh`) | `2026-12-01 12:54 PT` (plain shell) | `2026-12-02 13:09 PT` | `0` | All 40/40 cells `state=complete`, `grade=table`, `error=null`; watchdog ended `WATCHDOG_DONE` and never fired |

### 7.2 Incidents in chronological order

Operational incident notes 1 to 4 are left out of this public copy. They covered view-launch retries, a stopped helper process, a failed credential lookup and a runner refusal on the product cells. The refusal led to Deviation D1, which section 8 records in full. Section 7.1 gives the final state of every stage.

5. **Watchdog regex blind spot (`2026-12-01 15:09 PT`):** The outside `$51` spend watchdog matched `run_v3_table\.py` and would have missed child processes started via `run_v3_table_launch.py`. Pattern was widened to `run_v3_table(_launch)?\.py` and restarted before resuming.
6. **First OpenCode credit halt (`2026-12-01 17:35:01–17:35:08 PT`):** All 4 OpenCode deciders exited `4` (`halted_billing`, `provider.quota: Insufficient balance`) at ledger `$34.860418`. Resumed safely from `halted_billing` at `19:32 PT` after top-up (approval log q106).
7. **Second OpenCode credit halt (`2026-12-01 23:07:41–23:07:45 PT`):** After `minimax` (`21:56 PT`) and `deepseek` (`22:27 PT`) finished with exit `0`, `glm` and `qwen` exited `4` (`halted_billing`) at ledger `$44.169020` (33/40 cells complete). Resumed at `2026-12-02 06:37 PT` after second top-up (approval log q107); all 40/40 cells completed at `13:09 PT` (`$46.899347`).

---

## 8. Deviations (Preregistration §16)

Full deviation records are also written to `results/v3/build1/DEVIATIONS.md`. Neither D1 nor D2 is a protocol step; no frozen file, no frozen value, and no raw Build 1 output file changed.

- **Deviation D1 (`2026-12-01`, approved in approval log q105 A2):**
  - *Reason:* Frozen `scripts/run_v3_table.py` passed product adapters to `engine.run` as `Path` objects, which `freeze.system_of` named `mem0-k25.json` instead of `mem0/k25`, raising `ProtocolError` on every product cell.
  - *Rule:* Load `Path` adapter entries via `json.loads` inside a wrapper around `memory_bench.engine.run` and route `_launch_in_venv` through the launcher without modifying any frozen file.
  - *File & SHA-256:* `scripts/run_v3_table_launch.py`, `454e87770d59361a1f4baba1ec26a85911e2a328d484831b9cee0f7454bf09dc` (commit `08a554c`).
- **Analysis Deviation D2 (`2026-12-02`, approved by Varma / approval log q111):**
  - *Reason:* Each of the 40 cells' `metrics.jsonl` re-records its decider's `gate` and `floor` rows (system `"full"`, from cache), creating 6,000 keys duplicated 8x (42,000 byte-identical copies). The frozen secondary `R` path (`scoring.separation` -> `scoring.metrics._check`) raises `ScoringError: duplicate row key` and stops.
  - *Rule:* Drop a row only if it is an exact `sort_keys` JSON duplicate of an earlier row with the same `ROW_KEY_V2` key; refuse (exit) if any duplicate key differs in any field or falls outside `kind` in `("gate", "floor")`; then call frozen `predictions.main` unchanged.
  - *File & SHA-256:* `scripts/run_v3_predictions_d2.py`, `f6fb0e0b10e9689088fbb3d04e9b1bdfd7f20a5160e90d4c893b50d38ca569eb`.
  - *Build 1 counts (Step 1):* `rows_in=83805`, `rows_out=41805`, `dropped_identical=42000`; per decider, `gate=2100` (`300 x 7`) and `floor=6300` (`900 x 7`) on all 5 deciders (`haiku-5-5`, `opencode-deepseek-v4.1-flash`, `opencode-glm-5.3-flash`, `opencode-minimax-m3`, `opencode-qwen3.8-flash`).
- **Operating choices (not frozen protocol):** Decider run order and cross-decider concurrency (`haiku-5-5` first and alone, then the 4 OpenCode deciders in parallel at their frozen per-decider parallelism caps) are operational choices not fixed by `protocol/v3.json`.

---

## 9. Spend Reconciliation and Call-Log Audit

### 9.1 Ledger reconciliation (`v3_spent_usd("results/v3") = $46.899347`)

| Ledger part | Measured USD | Breakdown / notes |
|---|---:|---|
| **Build 1 decider cells (40 cells)** | **`26.001505`** | Includes `haiku/dense_raw` `$0.011017` memory-side embed and `$0.001435` graphiti replay (`0.000387 + 0.000163 + 0.000162 + 0.000723 + 0.000000`) |
| &nbsp;&nbsp;– `opencode-minimax-m3` (8 cells) | `10.116045` | `bm25` `3.594169` (`gate` `0.663729` + `floor` `1.977604` + `view` `0.952836`); other 7 cells `6.521876` |
| &nbsp;&nbsp;– `opencode-qwen3.8-flash` (8 cells) | `5.388536` | `bm25` `1.952235` (`gate` `0.360252` + `floor` `1.068476` + `view` `0.523507`); other 7 cells `3.436301` |
| &nbsp;&nbsp;– `opencode-glm-5.3-flash` (8 cells) | `4.270395` | `bm25` `1.606585` (`gate` `0.296583` + `floor` `0.879322` + `view` `0.430680`); other 7 cells `2.663810` |
| &nbsp;&nbsp;– `haiku-5-5` (8 cells) | `3.135855` | `bm25` `1.227941` (`gate` `0.231949` + `floor` `0.697439` + `view` `0.298553`); other 7 cells `1.907914` |
| &nbsp;&nbsp;– `opencode-deepseek-v4.1-flash` (8 cells) | `3.090674` | `bm25` `1.148860` (`gate` `0.207549` + `floor` `0.637084` + `view` `0.304227`); other 7 cells `1.941814` |
| **Build 1 shared view builds (3 products)** | **`17.444206`** | |
| &nbsp;&nbsp;– `graphiti` (`e25`) | `9.205376` | 13,690 calls (1,418 cached), 287 views / 13 failed |
| &nbsp;&nbsp;– `langmem` (`c25`) | `4.298309` | 14,012 calls (1,637 cached), 300 views |
| &nbsp;&nbsp;– `mem0` (`k25`) | `3.940521` | 4,901 calls (51 cached), 300 views |
| **Pre-Build-1 ledger items** | **`3.453636`** | Frozen pre-Step-3 ledger spend (`protocol/v3.json` step 2) |
| &nbsp;&nbsp;– `dev_a` (5 deciders) | `1.768248` | `haiku` `0.234550`, `deepseek` `0.205971`, `glm` `0.304248`, `minimax` `0.659613`, `qwen` `0.363866` |
| &nbsp;&nbsp;– `addons/addon_a_pilot` (5 deciders) | `1.165632` | `haiku` `0.152092`, `deepseek` `0.153837`, `glm` `0.188892`, `minimax` `0.435933`, `qwen` `0.234878` |
| &nbsp;&nbsp;– `dev_b` (5 deciders) | `0.519756` | `haiku` `0.067807`, `deepseek` `0.062381`, `glm` `0.084339`, `minimax` `0.202044`, `qwen` `0.103185` |
| **Total reconciled (`v3` ledger)** | **`46.899347`** | Exact match to `v3_spent_usd("results/v3")` (`$0.000000` discrepancy) |

### 9.2 `audit_v3_call_logs_vs_spend("results/v3")`

- `ok`: `true`
- `dirs_checked`: `58` (40 decider cells + 3 `_view_builds` + 5 `dev_a` + 5 `dev_b` + 5 `addons/addon_a_pilot`)
- `tolerance_usd`: `0.005`
- `violations`: `0` (`[]`)

### 9.3 Why total spend ended ~$3.90 above the $43 estimate

In `protocol/v3.json` (Step 2 `gate_time_cost_estimate_usd`), the `$43.06` figure (`$43.059628` = `$26.139628` deciders + `$16.92` memory side) was the estimate for Build 1 **alone**, before adding the `$3.453636` already spent on `dev_a`, `dev_b`, and the Add-on A pilot (cumulative estimate `$46.513264`). Actual Build 1 spend alone was `$43.445711` (`$26.001505` deciders + `$17.444206` shared view builds, only `+$0.386083` over the Build 1 estimate), so adding the `$3.453636` pre-Build-1 spend brings the cumulative ledger to `$46.899347` — `$3.84`–`$3.90` above `$43`. Within Build 1 itself:
- `graphiti` view construction cost `$9.205376` (`52.8%` of all memory-side spend), pushing shared view builds `$0.524206` above the `$16.92` memory-side estimate.
- `opencode-minimax-m3` cost `$10.116045` (`38.9%` of all decider spend, ~2x–3.3x each other decider), driven by verbose reasoning/output tokens and the uncached first cell (`bm25`, `$3.594169`, carrying live `gate` + `floor` for all 300 cases).
- The two OpenCode credit halts left zero unrecorded spend in local logs (`audit_v3_call_logs_vs_spend`: 0 violations across 58 folders; provider-side billing for any in-flight call cut off at a halt can only be checked on the OpenCode billing console).

---

## 10. Build 2 Spend Projection and Final Plan (Preregistration §14)

Written by `scripts/v3_build2_projection.py` (SHA-256 `7f30cb3a7952b0cc9cd8b5d1672fa1589379b797ddc039ae4f40e5d86d9ee171`), reading only measured `spend.json` files and writing `results/v3/build1/build2_projection.json` (`$0`).

*(Note on frozen `ledger_v4.evaluate_v3_spend_gate`: that helper reads `sp.get("decider_usd")` on Build 1 product cell `spend.json` files, which instead record decider spend under `by_stage` / `by_decider` / `total_usd`, causing it to report `measured_build1_product_decider_usd: 0.0`. `scripts/v3_build2_projection.py` uses each cell's measured `by_stage` figures directly as required.)*

### 10.1 Which Build 2 decider projection the runner will actually pay (code citation)

The Build 2 runner (`scripts/run_v3_build2.py`) will pay **Projection 1 (`view` stage only: `$24.980722` for Build 2)**.
- **Code lines deciding this:**
  - `scripts/run_v3_build2.py:457-470` (`run_build2_decider_worker`): loops strictly over `for rep in (1, 2, 3):` with `key = (case.case_id, dec.id, "view", sys_slug, cfg_label, 1000, rep, 2)` and `ctxs.append({"kind": "view", "system": sys_slug, "config_label": cfg_label, "budget": 1000})`.
  - `scripts/run_v3_build2.py:490`: writes metric rows exclusively with `"kind": "view"`. It never invokes `gate` or `floor` decider calls.
  - `scripts/run_v3_build2.py:432`: if `gate` and `floor` were run against Build 2's fresh per-decider cache (`decider_{decider_id}_build2.sqlite`), they would be paid once per decider (`+$7.019987`), shown as Projection 2 below. (If not cached even across the 3 product cells of one decider, 3x would be `+$21.059961`.)
  - `src/memory_bench/scoring/predictions.py:768-782` (`_merge_build2_with_baselines`): merges Build 2 product `view` rows with the unchanged Build 1 `gate`, `floor`, and baseline rows (preregistration §12).

### 10.2 Component cost breakdown (measured Build 1 `by_stage` and Add-on A pilot)

| Component | Registered calls | Basis | Projected USD |
|---|---:|---|---:|
| Current `v3` ledger (`v3_spent_usd`) | — | Measured | `46.899347` |
| Output safety cushion | — | `V3_OUTPUT_SAFETY_CUSHION_USD` (`ledger_v4.py:22`) | `0.150000` |
| **Build 2 view rebuilds** (`mem0`, `langmem`, `graphiti`) | 3 products x 300 cases | Measured `_view_builds/*/spend.json` (`3.940521 + 4.298309 + 9.205376`) | **`17.444206`** |
| **Build 2 deciders (`view` stage only — actual runner)** | 5 deciders x 3 products x 300 x 3 | Measured `by_stage["view"]["usd"]` across the 15 product cells (`+0.092877` sensitivity if Graphiti 287 -> 300) | **`7.536516`** |
| **Build 2 total — Projection 1 (`view` only, actual)** | — | `17.444206 + 7.536516` | **`24.980722`** |
| *Build 2 uncached `gate` + `floor` (hypothetical, 1x/decider)* | *5 deciders x 1,200* | *Measured `bm25/spend.json` `by_stage["gate"] + by_stage["floor"]`* | *`7.019987`* |
| *Build 2 total — Projection 2 (`view` + uncached `gate` & `floor`)* | — | *`24.980722 + 7.019987`* | *`32.000709`* |
| **Add-on A** (`full`, 4 baselines, 3 products; 210 Qs x 1 rep) | 1,680 / decider (8,400 total) | Measured Add-on A pilot (`70 Qs x 8 systems = 560` slots/decider, exact 1/3 scale; preserves Qwen's 7/560 reminder rate; per-live-call-only = `$3.488197`) | **`3.496896`** |
| **Add-on B** (`bm25`, `empty`, `mem0`, `langmem`, `graphiti`; 300 x 3 reps) | 4,500 / decider (22,500 total) | Registered calls x measured Build 1 `view` USD per live call per `(decider, system)` | **`11.527955`** |
| **Add-on C1** (repeat-agreement risk-coverage) | 0 | Offline from Build 1 primary repeats | **`0.000000`** |
| **Add-on C2** (`bm25`, `mem0`, `langmem`, `graphiti`; 300 x 1 rep) | 1,200 / decider (6,000 total) | Registered calls x measured Build 1 `view` USD per live call per `(decider, system)` | **`3.354885`** |
| **Paid add-ons total (A + B + C2)** | 36,900 total | `3.496896 + 11.527955 + 3.354885` | **`18.379736`** |

Per-decider projected USD breakdown:

| Decider | Build 2 `view` (3 products) | Uncached `gate+floor` (1x) | Add-on A (pilot x3) | Add-on B (4,500 calls) | Add-on C2 (1,200 calls) |
|---|---:|---:|---:|---:|---:|
| `haiku-5-5` | `0.874483` | `0.929388` | `0.456276` | `1.350396` | `0.395075` |
| `opencode-deepseek-v4.1-flash` | `0.882789` | `0.844633` | `0.461511` | `1.377010` | `0.399803` |
| `opencode-glm-5.3-flash` | `1.223903` | `1.175905` | `0.566676` | `1.945929` | `0.557731` |
| `opencode-minimax-m3` | `2.982176` | `2.641333` | `1.307799` | `4.592641` | `1.325602` |
| `opencode-qwen3.8-flash` | `1.573165` | `1.428728` | `0.704634` | `2.261979` | `0.676674` |
| **Total** | **`7.536516`** | **`7.019987`** | **`3.496896`** | **`11.527955`** | **`3.354885`** |

### 10.3 Step-by-step drop table against the `$95.70` stop line (registered order: C2 -> B -> A -> Build 2 `--fallback-100`)

| Step | Action | Proj. 1 (`view` only — **actual**) Total USD | Proj. 1 Margin to `$95.70` | Proj. 2 (`+ gate & floor`, hypothetical) Total USD | Proj. 2 Margin to `$95.70` |
|---|---|---:|---:|---:|---:|
| `0_all_kept` | Keep Build 2 (300) + A + B + C2 + C1 (`$0`) + cushion | **`90.409805`** | **`+5.290195`** (under stop) | `97.429792` | `-1.729792` (**OVER stop**) |
| `1_drop_C2` | Drop C2 (keep Build 2 (300) + A + B + C1 + cushion) | `87.054920` | `+8.645080` | **`94.074907`** | **`+1.625093`** (under stop) |
| `2_drop_B` | Drop C2, B (keep Build 2 (300) + A + C1 + cushion) | `75.526965` | `+20.173035` | `82.546952` | `+13.153048` |
| `3_drop_A` | Drop C2, B, A (keep Build 2 (300) + C1 + cushion) | `72.030069` | `+23.669931` | `79.050056` | `+16.649944` |
| `4_build2_fallback_100` | Drop C2, B, A; Build 2 on 100-case subset (descriptive) | `55.376254` | `+40.323746` | `57.716250` | `+37.983750` |

### 10.4 Final Plan (under preregistration §14)

- **Actual runner path (Projection 1, `view` stage only):** Projected total with all components kept is **`$90.409805`** (`+$5.290195` margin below the `$95.70` stop line; even with the `+$0.092877` Graphiti 287->300 sensitivity, total is `$90.502682`, margin `+$5.197318`). Under the registered rule, **no paid add-on is dropped and `--fallback-100` is not triggered**:
  1. Run **Build 2 on all 300 cases** (full replication, `$24.980722` projected).
  2. Re-check actual measured ledger after Build 2 finishes; as projected, keep **Add-ons A, B, C1 (`$0`), and C2** (`$18.379736` projected), staying below `$95.70` with `$0.15` safety cushion.
- **Hypothetical comparison (Projection 2, if `gate` and `floor` were uncached once per decider):** All-kept (`$97.429792`) would cross `$95.70` by `$1.729792`, so the registered rule would drop **C2** first, yielding `$94.074907` (margin `+$1.625093`) and keeping Build 2 (300 cases) + A + B + C1.

---

## 11. Untracked Paths Left Untracked

The following paths were left untracked as instructed:

| Path | On-disk files | On-disk size | Notes (`git status`) |
|---|---:|---:|---|
| `data/v3/chat_agent/dev_a_cases.jsonl` | 1 | `8,969,934` bytes (`8.55 MiB`) | Untracked (`?? data/v3/chat_agent/dev_a_cases.jsonl`) |
| `results/v3/addons/` | 26 | `3,871,221` bytes (`3.69 MiB`) | Untracked (`?? results/v3/addons/`; 21 non-ignored files + 5 `.gitignore`d `.sqlite` caches) |
| `results/v3/dev_a/` | 26 | `2,179,018` bytes (`2.08 MiB`) | Decider folders previously tracked; untracked file `results/v3/dev_a/dev_a_audit.json` (`190,416` bytes) |
| `results/v3/dev_b/` | 26 | `971,732` bytes (`0.93 MiB`) | Decider folders previously tracked; untracked file `results/v3/dev_b/dev_b_gate.json` (`3,517` bytes) |

---

## 12. Verification Checks (Full Output)

All checks below ran at `$0`. Because `results/v3/build1/REPORT-build1.md` is itself committed in the second local commit, the `git archive` export and pytest run below were executed on commit `bc5033a` (identical in every code, test, script, protocol, and data file), after which only Section 12 of this report was updated and amended into the second commit (leaving all other files and `git status` unchanged).

### 12.1 `bench freeze --check` (`protocol/v3.json` and `protocol/v2.json`)

Worktree:

```text
$ .venv/bin/bench freeze --check --protocol protocol/v3.json --accept-terms
all hashes match protocol/v3.json

$ .venv/bin/bench freeze --check --protocol protocol/v2.json --accept-terms
all hashes match protocol/v2.json
```

Fresh `git archive` export (`/tmp/memory-bench-v3-archive-bc5033a`):

```text
$ PYTHONPATH=/tmp/memory-bench-v3-archive-bc5033a/src .venv/bin/bench freeze --check --protocol protocol/v3.json --accept-terms
all hashes match protocol/v3.json

$ PYTHONPATH=/tmp/memory-bench-v3-archive-bc5033a/src .venv/bin/bench freeze --check --protocol protocol/v2.json --accept-terms
all hashes match protocol/v2.json
```

### 12.2 Full test suite on fresh `git archive` export

```text
$ cd /tmp/memory-bench-v3-archive-bc5033a && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/tmp/memory-bench-v3-archive-bc5033a/src .venv/bin/pytest -q
........................................................................ [ 12%]
........................................................................ [ 24%]
.......ss....................sss.................s...s........s......... [ 36%]
...................................................s.................... [ 48%]
....................................................................ss.. [ 60%]
.............................................s.......................... [ 72%]
........................................................................ [ 84%]
........................................................................ [ 96%]
...................                                                      [100%]
583 passed, 12 skipped in 208.69s (0:03:28)
```

Exit code: `0`. Counts: `583 passed, 12 skipped` (0 failed). Temporary archive directory removed after execution.

### 12.3 `v3_spent_usd("results/v3")` and `audit_v3_call_logs_vs_spend("results/v3")`

```text
v3_spent_usd: 46.899347
audit_v3_call_logs_vs_spend: {'ok': True, 'dirs_checked': 58, 'tolerance_usd': 0.005, 'violations': 0}
```

### 12.4 `git status` after the two local commits

```text
$ git status --short --branch
## v3
?? data/v3/chat_agent/dev_a_cases.jsonl
?? results/v3/addons/
?? results/v3/dev_a/dev_a_audit.json
?? results/v3/dev_b/dev_b_gate.json
```

Two local commits on branch `v3` above `08a554c` (not pushed):
1. `6a215d8` — `v3: Build 1 raw outputs (5 deciders x 8 systems, 300 table cases)` (333 files strictly under `results/v3/table/`)
2. Second commit (HEAD) — `v3: Build 1 report, registered analysis (analysis deviation D2) and Build 2 spend projection` (6 files: `results/v3/build1/{DEVIATIONS.md,REPORT-build1.md,build2_projection.json,predictions.json}`, `scripts/run_v3_predictions_d2.py`, `scripts/v3_build2_projection.py`)


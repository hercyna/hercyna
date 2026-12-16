# Protocol freeze specification

This document specifies how Hercyna freezes benchmark code, adapter configs, decider configs and case datasets with SHA-256 manifests (`protocol/v3.json`, `protocol/v2.json` and `protocol/v1.json`) under `CHARTER.md` section 5.

## 1. Files and quick verification

| Protocol | Manifest | Preregistration | Verifier command |
| --- | --- | --- | --- |
| **v3 (Study 3, current)** | `protocol/v3.json` | `V3_PREREGISTRATION.md` (OSF `sxum5`) | `uv run python scripts/check_v3_freeze.py` (public export) or `uv run bench freeze --check --protocol protocol/v3.json --accept-terms` (full checkout) |
| **v2 (Study 2, archived)** | `protocol/v2.json` | `protocol/v2.spec.json` | `uv run bench freeze --check --protocol protocol/v2.json --accept-terms` |
| **v1 (Study 1, archived)** | `protocol/v1.json` | `protocol/PREREGISTRATION.md` | `uv run bench freeze --check --protocol protocol/v1.json --accept-terms` |

Each manifest records the frozen spec, a SHA-256 for every matched file, one `step_sha256` per step, the step timestamps, the git commit at freeze time and the top-level `protocol_sha256`.

### Protocol v3 walkthrough (current)

Protocol v3 (`protocol/v3.json`, `protocol_sha256` `e6e6627c...`) freezes Study 3 in 4 cumulative steps:
1. **Step 1:** frozen scoring code, decider configs (`5` gate-passing deciders), adapter configs (`mem0/k25`, `langmem/c25`, `graphiti/e25` sharing `deepseek-v4.1-flash` + `bge-m3`), and environment lock (`pyproject.toml`, `uv.lock`).
2. **Step 2:** `dev-B` gate cases and gate verification.
3. **Step 3:** prose preregistration (`V3_PREREGISTRATION.md`, OSF `sxum5`) and power analysis (`results/v3/power.json`).
4. **Step 4:** table seed (`1296280266`) and `300` synthetic `chat_agent` table cases (`data/v3/chat_agent/table_cases.jsonl`).

Use `uv run python scripts/check_v3_freeze.py` in public exports (it runs the same frozen SHA-256 verifier while forgiving only the omitted workstation script `scripts/v3_power.py`) or `uv run bench freeze --check --protocol protocol/v3.json --accept-terms` in full research checkouts.

Earlier protocols (`protocol/v2.json` for archived Study 2 and `protocol/v1.json` for archived Study 1) follow the same schema (`memory_bench.protocol_spec/1`), illustrated below for v1.

## 2. The spec

```json
{
  "schema": "memory_bench.protocol_spec/1",
  "version": "v1",
  "steps": {
    "1": {
      "title": "metric, deciders, adapter configs, separation rule",
      "files": ["src/memory_bench/scoring/*.py", "src/memory_bench/deciders/lifted.py", "src/memory_bench/deciders/prompts.py",
                "src/memory_bench/deciders/model.py", "src/memory_bench/deciders/transports.py",
                "src/memory_bench/adapters/base.py", "src/memory_bench/adapters/full.py", "src/memory_bench/adapters/bm25.py",
                "src/memory_bench/adapters/recent.py", "src/memory_bench/adapters/mem0.py", "src/memory_bench/adapters/langmem.py",
                "src/memory_bench/adapters/graphiti.py", "src/memory_bench/gateway/proxy.py",
                "configs/deciders/haiku-5-5.json", "configs/deciders/grok-4-20-r.json",
                "configs/adapters/mem0-k25.json", "configs/adapters/langmem-c25.json", "configs/adapters/graphiti-e25.json",
                "configs/memory-side/grok-4-20-nr-mem.json", "pyproject.toml", "uv.lock", "protocol/PREREGISTRATION.md"],
      "values": {
        "deciders": ["haiku-5-5", "grok-4-20-r"],
        "systems": ["full", "bm25", "recent", "mem0/k25", "langmem/c25", "graphiti/e25"],
        "budgets": [1000], "repeats": 3,
        "boot_seed": 11, "boot_reps": 1000, "ci_level": 0.95,
        "validity_gate": {"overall": 0.90, "per_mechanism": 0.80},
        "token_rule": "ceil(characters / 2.2)",
        "chunk_rule": 25,
        "memory_side": {"chat_model": "grok-4.20-0309-non-reasoning", "embedding_model": "nomic-embed-text", "embedding_dims": 768},
        "product_pins": {"mem0ai": "2.2.1", "langmem": "0.0.30", "graphiti-core": "0.31.2", "falkordb_image": "falkordb/falkordb:6.0.2"},
        "separation": {"test": "paired bootstrap p-value, Holm-adjusted across product pairs", "alpha": 0.05,
                       "floor_test": "95 percent interval of HEADLINE above zero",
                       "leaderboard": "at least one product pair separates on every frozen decider, same direction"}
      }
    },
    "2": {
      "title": "generator with Track 2, table cases and table seed",
      "files": ["src/memory_bench/cases/*.py", "data/table/cases.jsonl"],
      "values": {"table_seed": 1283645051, "n_table_cases": 300, "generator_version": 3, "case_id_prefix": "t1283645051"}
    }
  }
}
```

Step 2 was populated once the table seed was drawn (`2026-11-19`). Before that, `bench freeze --step 2` refuses while any step-2 value is null or a step-2 file is missing.

## 3. `bench freeze`

- `bench freeze --step N [--spec protocol/v1.spec.json] [--out protocol/v1.json]`
  - Refuses if the git working tree has uncommitted changes in any matched file (the hash must describe a commit).
  - Refuses if step `N-1` is not in `v1.json`. Refuses to redo a step already in `v1.json` (a change makes v2, charter section 5 rule 3).
  - Expands each glob in sorted order. A glob that matches nothing is an error.
  - Writes, for the step: `frozen_at` (UTC), `git_commit`, `files` {path: sha256}, `values` (copied from the spec), and `step_sha256` = sha256 of the canonical JSON of `{files, values}` (sorted keys, no spaces).
  - `protocol_sha256` at the top = sha256 of the canonical JSON of all frozen steps. It changes when step 2 is added; that is expected and recorded.
- `bench freeze --check [--protocol protocol/v1.json]`
  - Recomputes every hash of every frozen step. Prints one line per mismatch: path, expected, actual (hashes only, never contents). Exit 0 when all match, 4 otherwise.
  - **Public export exclusions (`scripts/run_phase1_table.py`, `scripts/v3_power.py`):** Two maintainer workstation orchestration scripts are hashed in `protocol/v2.json` (Step 8) and `protocol/v3.json`, respectively, and contain local workstation `PATH` prefixes that cannot be edited without changing their frozen hashes. Both are omitted from public exports. For protocol v2, `bench freeze --check --protocol protocol/v2.json` verifies every shipped frozen file, `step_sha256` and `protocol_sha256` while permitting `scripts/run_phase1_table.py` to be absent in public exports. For protocol v3, `scripts/check_v3_freeze.py` is the public-subset SHA-256 freeze verifier: it runs the same frozen verification logic against `protocol/v3.json` and forgives only a missing `scripts/v3_power.py` (an altered copy still fails).

Note on frozen decider configs: two configs in `configs/v2/deciders/` and one in `configs/v3/deciders/` record in their description that models under test are invoked through the API rather than a command-line wrapper. The files are frozen in the protocol manifests and ship byte-identical.

### Downloader verification checklist

Checks a downloader can run from the repository root (these match the public export's own self-checks):

1. `uv sync`
2. `uv run bench freeze --check --protocol protocol/v2.json --accept-terms`
3. `uv run python scripts/check_v3_freeze.py` (public-subset v3 freeze verifier)
4. `uv run bench verify results/table/v2/chat_agent/haiku-5-5/bm25 --protocol protocol/v2.json --cases data/v2/chat_agent/table_cases.jsonl --accept-terms`
5. `uv run bench verdict --accept-terms results/table/v1/day13-*`
6. `uv run bench quickstart --mock --accept-terms`
7. `uv run pytest -q`

To rebuild and verify the core derived numbers, run `bash paper_rebuild/rebuild.sh`. To run the full Study 3 verification (all derived JSONs, ledger `values_v3.tex` and `claims_v3.csv`, `study3-bundle.json`, and `scripts/check_v3_freeze.py`), run `bash paper_rebuild/rebuild.sh --all` (see `paper_rebuild/README.md`).

## 4. Run grade

`bench run` accepts `--protocol PATH`. Without it, every run is stamped `"grade": "exploratory"`.

With `--protocol PATH`, the engine checks before any model call:
1. `freeze --check` passes for all frozen steps.
2. The decider id is in `values.deciders`; the run's systems are a subset of `values.systems`; budgets, repeats, boot seed and reps equal the frozen values.
3. For product adapters: the installed package version equals `product_pins`, the adapter config file's SHA-256 equals the frozen hash and the memory-side config's SHA-256 equals the frozen hash.
4. Once the table-cases step is frozen, the cases file SHA-256 equals the frozen table cases file.

Any failure exits with code `2` naming the failed check (no silent downgrade when `--protocol` is passed). When all checks pass, the manifest and `summary.json` record `"grade": "table"` together with `protocol_sha256` and the frozen steps. Resumed runs re-verify these checks.

## 5. `bench stability RUN`

Writes `RUN/stability.json` (text-free): per decider and per system (`full` included), reports gated cases, cases with the same action on every repeat, the unanimous share and the share of later repeats that differ from repeat 1. Implemented by `repeat_stability(rows)` in `src/memory_bench/scoring/stability.py`.

## 6. `bench power RUN [--pairs K] [--power 0.8]`

Computes per-decider standard errors of each system's headline metric and each pair's paired difference over gated cases, plus the normal-approximation minimum detectable difference `(z(1 - a/2) + z(power)) * SE` at `a = 0.05` and at the Holm worst case `a = 0.05 / K` (default `K = 3`). Writes `RUN/power.json`.

## 7. Test coverage

`tests/test_freeze.py` covers protocol freezing, hash verification, single-byte tamper detection, dirty-tree refusal, re-freeze refusal, null step-value refusal, `--protocol` budget/decider validation, exploratory grading and `stability`/`power` scoring on deterministic fixtures.

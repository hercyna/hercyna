# Adapter guide

This guide states the facts an adapter author needs.

## 1. What an adapter is

An adapter is the only code between a memory product and the bench. It implements four methods (`docs/run-files.md` section 1):

```python
def reset(self, namespace: str) -> None        # an empty, isolated store for one case
def ingest(self, records: Sequence[Record])    # dated records in history order
def retrieve(self, query: str, budget_tokens: int) -> Retrieved
def close(self) -> None
```

It sees rendered records and the query string. It never sees a `Case`, the right action, the mechanism or planted ids. `tests/test_blind_records.py` enforces this.

## 2. The rules every product adapter follows

| # | Rule | Reason |
| --- | --- | --- |
| 1 | The default config is the product's own quickstart at the pinned version | A vendor cannot say the product was tuned badly. A vendor-tuned config is a second row |
| 2 | A setting departs from the quickstart only when the bench contract forces it. Each departure has a comment in the adapter's `DEFAULTS` | The same |
| 3 | Chat and embedding calls go through the product proxy (`docs/product-proxy.md`). The adapter builds its client from `scope.base_url` and `scope.api_key` | Same model for every product. Cost is measured |
| 4 | The adapter sends placeholder model names. The proxy pins the real ones | A product's name heuristics do not fire on our model |
| 5 | One scope and one local store per case. `reset` builds both, `close` removes both | No memory crosses cases |
| 6 | Records go in as rendered text, unchanged. The line already starts with the record id and date | The product gets what the full history shows |
| 7 | `retrieve` asks the product for more than fits the budget. The engine cuts to the budget | A product default of 20 results cannot fill 1,000 tokens. Under-filling would punish a default, not a product |
| 8 | `retrieve` returns the product's own text in the product's own order. The adapter adds no prefix, summary or re-ranking | The view is the product's output |
| 9 | `Retrieved.usage` comes from `scope.usage()` | Usage is measured, never self-reported |
| 10 | Product errors are not swallowed. The engine records them in `health.json` | A silent failure would score as a bad memory |
| 11 | The product package is imported on first use and pinned in an optional extra | The core keeps no runtime dependency |
| 12 | Telemetry is switched off before import | No run data leaves the machine |
| 13 | The chunking rule (`records_per_add` or its equal) is a config value, hashed into the manifest, and its effect is measured on five cases before it is fixed | Ingest cost is the largest unknown |

### What reaches the decider

A real decider gets the query and the view text after the cut to the budget, inside its own fixed prompt. It gets no separate metadata channel. A date, a validity range or a supersession note reaches it only when the view text holds it.

A default adapter keeps the native text and the native order of the product, as rules 1 and 8 say. A kit store or a new study configuration may write dates or supersession notes into the text, inside the budget. It then gets its own identifier and its own row. Its results are never merged with the `e25` configuration of the tested Graphiti adapter.

### What to document for a store

A kit store is sent with `hercyna submit`. Write these notes in the store file, then link that file with `--source`.

| Item | What to write |
| --- | --- |
| Source revision | The product version and the commit of the store file. `--source` links to that commit and not to a branch |
| Group isolation | What keeps one case apart from the next. The kit makes a new store object for each case, which does not clear a shared server or folder |
| As-of | What `search(query, as_of)` does with `as_of`, the date of the request: filter, mark or ignore. A `bench` adapter gets no such argument, only the query string |
| Ordering | The order of the returned items. A list becomes one line for each item |
| Truncation | Any limit the store sets. The kit then keeps the first 1,000 tokens by its character rule, so later text is lost |
| Missing metadata | What the text leaves out, such as dates or validity. Also what the store does when a record lacks it |

`--config` names the setup in a few words: 1 to 80 characters on one line, without `<`, `>` or a backtick. `--source` is an `https` link of at most 200 characters. It takes letters, digits and `. _ ~ / -`, with no query and no `#` part. Neither one changes the files or the schema of a pack.

## 3. Per product

| Product | Pin | Ingest path | Chat calls per case | Model needs | Store | Text that reaches the decider |
| --- | --- | --- | --- | --- | --- | --- |
| Mem0 | `mem0ai==2.2.1` | one `add` per 25 records, `infer` on | about 5 in Study 3 | JSON mode | Qdrant on disk, one temp folder per case | The `memory` text of each search hit, in search order |
| LangMem | `langmem==0.0.30` | memory store manager, 25 records per chunk | about 5 in Study 3 | tool calling | `InMemoryStore`, one per case | The text of each stored memory that the search returns, in search order |
| the tested Graphiti adapter | `graphiti-core[falkordb]==0.31.2` | one `add_episode` per 25 records, `group_id` per case | 27 to 28 in Study 3 | JSON-schema output | FalkorDB in Docker | The tested Graphiti adapter passes edge facts in search order, with no `valid_at` or `invalid_at` date and no node summary |
| Letta | `letta[sqlite]==0.16.8` (end-of-life) | `passages.create` per record | 0 | none on this path | SQLite | No adapter in this repository |

Sources: `configs/adapters/mem0-k25.json`, `configs/adapters/graphiti-e25.json` and `paper_rebuild/derived/stage2-telemetry.json`.

## 4. How the engine calls a product adapter

Once per case, in the view stage, at the largest budget, on its own thread's instance: see `docs/view-stage.md`.

## 5. Where the adapter goes and how to run it

Put a new adapter in `adapters/<name>/adapter.py` at the root of your clone. Run `bench` from that root and it finds the adapter by `<name>`. Do not add files under `src/memory_bench/adapters/`. That folder holds the built-in adapters, which are hashed in the frozen protocols.

Smoke-test on the version 3 cases, then print the table:

```bash
uv run bench run --mock --n 20 --cases data/v3/chat_agent/table_cases.jsonl --adapters <name> --budgets 1000 --repeats 3 --out results/runs/<name>-mock --accept-terms
uv run bench report results/runs/<name>-mock --accept-terms
```

The mock run checks the wiring. It is not a score, so never report its rates. The mock decider reads only records whose ids your adapter returns in `record_ids`. A store that rewrites its notes has no ids to return, so the mock treats its view as empty. The mock then picks a default action on most empty views, where a real decider mostly asks. Only a run with a real decider gives wrong, withheld and right rates. `CONTRIBUTING.md` shows how to set up a real decider.

## 6. Checklist for a new adapter

1. Read the product's current docs for the pinned version. Write the brief under `docs/research/`.
2. Write the adapter with a `DEFAULTS` dict and a comment on every departure from the quickstart.
3. Pass the shared adapter suite and the blind-record test.
4. Run five cases. Record seconds, calls, tokens and dollars per case, and every product error.
5. Run twenty cases for a first reading. Twenty cases are a smoke test, not a result.

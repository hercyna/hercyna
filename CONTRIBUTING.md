# Contributing to Hercyna

Hercyna scores agent memory products by the actions an agent takes from what the memory returns (right, withheld, or wrong), measured against each decider's own full-history noise floor.

You can add and verify a new adapter inside its own folder (`adapters/<name>/adapter.py`) without editing any file in `src/`, `configs/`, or `protocol/`.

## Submitting a New Memory Adapter

### 1. Install and check your environment (zero cost)

```bash
uv sync
uv run bench quickstart --mock --accept-terms
```

Review `TERMS.md` and `LEGAL.md` before running or submitting (`--accept-terms` or interactive `accept` once per version).

### 2. Create your adapter folder (`adapters/<name>/adapter.py`)

Create `adapters/<name>/adapter.py` (for example `adapters/my_store/adapter.py`). The CLI discovers any adapter under `./adapters/<name>/adapter.py` automatically by `<name>`. No edits to `src/memory_bench/` are needed.

Every adapter implements the four contract methods and five class attributes (`docs/adapter-guide.md`):

- `name`: short token matching `[A-Za-z0-9_.:/@+-]{1,64}` (must match your folder `<name>`)
- `product_version`: string version (not `"builtin"`, e.g. `"0.1.0"`)
- `config_label`: short config slug (e.g. `"default"`)
- `reference`: `False` (`True` is reserved for `full`)
- `needs_proxy`: `False` for pure local/algorithmic stores; `True` if the adapter calls an LLM or embedder via `proxy`

Only `Record` sequences (`id`, `date`, `text`) and the query string may enter your adapter. Never read `Case` metadata, `a_star`, `d_star`, or ground-truth fields. Always return verbatim `Record.id` and `Record.text` strings in `Retrieved(text=..., record_ids=..., units=...)` with `"\n".join(units) == text` and ascending history order.

Minimal zero-cost working template (`adapters/my_store/adapter.py`):

```python
from __future__ import annotations

from collections.abc import Sequence

from memory_bench.adapters.base import MemoryAdapter, Record, Retrieved


class MyStoreAdapter(MemoryAdapter):
    name = "my_store"
    product_version = "0.1.0"
    config_label = "default"
    reference = False
    needs_proxy = False

    def __init__(self) -> None:
        self._order: list[str] = []
        self._docs: dict[str, str] = {}

    def reset(self, namespace: str) -> None:
        self._order = []
        self._docs = {}

    def ingest(self, records: Sequence[Record]) -> None:
        for r in records:
            self._order.append(r.id)
            self._docs[r.id] = r.text

    def retrieve(self, query: str, budget_tokens: int) -> Retrieved:
        terms = {w.strip(".,?!:;").lower() for w in query.split() if w.strip(".,?!:;")}
        rank = {rid: i for i, rid in enumerate(self._order)}
        scored = [
            (sum(1 for t in terms if t in self._docs[rid].lower()), rank[rid], rid)
            for rid in self._order
        ]
        hits = [x for x in scored if x[0] > 0]
        hits.sort(key=lambda x: (-x[0], x[1]))
        chosen = sorted([rid for _, _, rid in hits[:25]], key=rank.__getitem__)
        units = [self._docs[rid] for rid in chosen]
        return Retrieved(text="\n".join(units), record_ids=chosen, units=units)

    def close(self) -> None:
        self._order = []
        self._docs = {}
```

If your product calls an LLM or embedder (`needs_proxy = True`), accept `proxy=None, config_label="default", **config` in `__init__` and point its client at `scope.base_url` and `scope.api_key` (`docs/product-proxy.md`, reference adapters in `src/memory_bench/adapters/mem0.py`, `langmem.py`, `graphiti.py`).

### 3. Smoke-test locally at zero cost, pack, verify, and preview the site

Run on 20 cases with the mock oracle (no key, $0), print the table, pack as exploratory, verify and build the site preview:

```bash
uv run bench run --mock --n 20 --cases data/v3/chat_agent/table_cases.jsonl \
  --adapters my_store --budgets 1000 --repeats 3 --out results/runs/my_store-mock --accept-terms
uv run bench report results/runs/my_store-mock --accept-terms
uv run bench submit pack results/runs/my_store-mock --out submissions --slug mock --exploratory --accept-terms
uv run bench verify submissions/my_store/<YYYY-MM-DD>-mock --accept-terms
uv run bench site build --out site/dist --accept-terms
```

**What the mock run tells you.** The mock run checks the wiring. It is not a score, so never report its rates. The mock decider reads only records whose ids your adapter returns in `record_ids`. A store that rewrites its notes has no ids to return, so the mock treats its view as empty. The mock then picks a default action on most empty views, where a real decider mostly asks. Only a run with a real decider gives wrong, withheld and right rates.

Notes:
- The mock pack only tests the packing. Leave the `-mock` folder out of your pull request.
- Outside runs are exploratory (do NOT pass `--protocol protocol/v2.json` to `bench run`, because table protocol checks allow only the frozen reference systems and deciders).
- When verifying a partial exploratory subset (like `--n 20`), omit `--cases` on `bench verify`; pass `--cases data/v3/chat_agent/table_cases.jsonl` only when your run covers all 300 cases in that file.
- Verify that `bench verify` exits `0` (`verify: pass, exploratory ...`) and that `site/dist/v1.html` renders your `my_store` row labelled `exploratory`.

### 4. Price and run with a real decider (optional, paid)

Bring any OpenAI-compatible endpoint. Copy the template and set your key:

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

Price the run first with `bench dryrun`, then run it under `--cap-usd`. Add `--memory-side` if `needs_proxy = True`. Start with 20 cases. For all 300, leave out `--n 20`:

```bash
uv run bench dryrun --decider my-decider.json \
  --cases data/v3/chat_agent/table_cases.jsonl --adapters my_store --n 20 --accept-terms
uv run bench run --decider my-decider.json \
  --cases data/v3/chat_agent/table_cases.jsonl --adapters my_store --n 20 \
  --budgets 1000 --repeats 3 --cap-usd 5 --out results/runs/my_store-real --accept-terms
uv run bench report results/runs/my_store-real --accept-terms
uv run bench submit pack results/runs/my_store-real --out submissions --exploratory --accept-terms
uv run bench verify submissions/my_store/<YYYY-MM-DD>-default --accept-terms
```

After a run on all 300 cases, add `--cases data/v3/chat_agent/table_cases.jsonl` to `bench verify`.

### 5. Open a pull request

For an adapter or another code change:

- Leave the packs of `bench submit pack` out of the pull request. They are for checks on your own machine.
- Confirm `uv run bench freeze --check --protocol protocol/v2.json` and `uv run python scripts/check_v3_freeze.py` pass untouched and tests pass (`uv run pytest -q`).

For a row on the community page, send a community pack made with the kit:

- Run all 300 cases with `hercyna run`, then pack the run with `hercyna submit`. The pack holds your views, under charter Amendment 3.
- Run `hercyna verify` on the pack folder and write the label it prints into the checklist (`.github/pull_request_template.md`).
- Open a pull request that adds only that one folder under `submissions/`. The check reads the pack as data and runs no file of it.
- See `docs/submission.md`, section 7, for the three labels and the rerun by the maintainer.

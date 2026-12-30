# Changelog

All notable changes to Hercyna, the agent-memory benchmark.

## Unreleased

These changes are on `main`. They change no Study 3 file and no Study 3 number. The `hercyna` package 0.2.1 on PyPI holds the kit changes. The check of a submission pull request runs the code of the repository, so it uses these rules now.

The entries marked as proposed are a candidate for v3.2.0 with `hercyna` 0.2.2. They are not released. The introduction above does not cover them. The last published release is v3.1.0 and the current version on PyPI is 0.2.1. The proposed entries change no Study 3 file and no Study 3 number.

### Added (proposed)

- **Byte-exact checkout (`.gitattributes`, `tests/test_checkout_bytes.py`):** Git no longer changes line endings in `kit/src/hercyna/data`, `data`, `protocol`, `submissions` and `reproductions`. The test makes an export with `core.autocrlf=true`, compares the files of these folders with their Git blobs and runs `hercyna verify` and `hercyna maintain index` from it. Other paths are not covered.
- **Strict rebuild (`paper_rebuild/rebuild.sh`, `paper_rebuild/README.md`, `tests/test_rebuild_strict.py`):** The new `--strict` flag fails unless each required target was checked once and matched. In the full scope `stage2-telemetry.json` and `stage2-addons-spend.json` may still pass by committed digest when their private inputs are absent. The freeze check must pass there too. Without the flag nothing changes. Huseyin Buldurgan of LatentAtlas suggested the strict mode. See the [LatentAtlas audit of Hercyna](https://latentatlas.ai/benchmark-audits/hercyna/).
- **Case mix note (`README.md`):** Under the limits, a note gives a descriptive post hoc reweighting of the `HU2` case share from the same [outside audit](https://latentatlas.ai/benchmark-audits/hercyna/). The registered result stands.

### Changed (proposed)

- **Refusal for other cases, rules or released rows (`kit/src/hercyna/submit.py`, `tests/test_kit_submit.py`):** `hercyna` 0.2.2 names each of `cases_sha256`, `rules_sha256` and `floor_sha256` that differs, with the first eight characters of the expected and the found digest. A found value that is not a sha256 reads `invalid`. When the rules and the released rows both differ, the line says that line endings may be the cause. The exit code is the same and the same packs are accepted.
- **Kit version (`kit/pyproject.toml`, `kit/src/hercyna/__init__.py`):** The proposed version is 0.2.2.
- **Dry run words (`kit/src/hercyna/cli.py`, `kit/src/hercyna/run.py`, `kit/README.md`, `tests/test_kit_run.py`):** `hercyna run --dry-run` now says that it makes no decider call and writes no run files. The help text and the kit guide say that it imports the store file. The guide also covers the missing decider file, the check calls with `--own-floor` and what the spend in `result.json` leaves out. The behavior is the same.
- **Names and rates (`README.md`, `tests/test_readme_study3.py`, `tests/test_v2_ingest_errors.py`):** The configuration that was run is now called the tested Graphiti adapter everywhere in the README. The Build 2 product rates and the Build 1 `HU2` rates now show wrong, withheld and right together.
- **Community pack guides (`docs/submission.md`, `.github/pull_request_template.md`):** A pack must come from one finished run of a released kit, with no stitched ledger and no replayed view. The check cannot detect every breach. The guide now separates the pull request job from the index job and lists verification, indexing, the maintainer grant and publication as four steps. The template asks for the product, the version and a pinned source of the store file.
- **Adapter guide (`docs/adapter-guide.md`):** It now says what text reaches the decider, what to document for a store and what each product adapter passes on.

### Fixed (proposed)

- **Rebuild claim on the front page (`README.md`):** A public export with views rebuilds 11 of the 13 Study 3 targets and checks the other two by committed digest.

### Fixed

- **`hercyna` 0.2.1 (`kit/`):** The pack check refuses malformed packs and the slow email rule is fixed.
- **Check of a community pack (`kit/src/hercyna/submit.py`, `kit/src/hercyna/_text.py`, `scripts/check_submission_pr.py`):** `hercyna verify` and the pull request check now refuse 48 malformed test packs that they took before. The list has duplicate JSON keys, `NaN` and `Infinity`, JSON nested more than 32 deep, a number of the wrong type, a missing or wrong `spend`, extra keys in `views.jsonl`, `metrics.jsonl`, `run.json`, `result.json` and `submission.json`, a date that is not on the calendar, a name with hidden or look-alike characters, a decider address that is not a plain `http` or `https` address and a folder that differs from an older one only by letter case. A pack that was right before is still right. `tests/test_pack_hardening_01.py` to `tests/test_pack_hardening_14.py` hold one test file per rule.
- **Slow email rule (`kit/src/hercyna/submit.py`):** The leak rule for an email address took more than 30 seconds on 200,000 letters with no `@`. It now reads the same text in linear time and finds the same addresses.
- **Browser fact check (`kit/js/check.mjs`, `kit/golden/edge_cases.json`):** The `replaced_wording` rule froze the page on a long pasted line. It now runs in linear time and gives the same verdicts as the Python check on spaces and word edges. The 4,773 golden verdicts are the same.

### Changed

- **First steps (`README.md`, `kit/README.md`, `paper_rebuild/README.md`):** The guides now say how to put `uv` on the `PATH`, that `uvx` does not install a `hercyna` command, that the first `hercyna run` writes `my_decider.json` and stops with status 2, how to use `--dry-run` before a paid run and how long each rebuild takes.

## v3.1.0 (2026-12-21)

This release adds the kit and community packs. It changes no Study 3 file and no Study 3 number.

### Added

- **`hercyna` kit (`kit/`, package `hercyna` 0.1.0):** A small command line tool with no dependency. `hercyna check my_store.py` runs a store with two methods on the 270 Study 3 cases that have a deciding fact. It counts which facts are still in the view, beside BM25 and an empty memory. It is a fact check, not a score. It changes no Study 3 file or number.
- **Shared rules (`kit/src/hercyna/data/facts_v3.json`, `kit/js/check.mjs`, `kit/golden/`):** The rules are data that a Python and a browser matcher both read. 4,773 golden verdicts on stored Study 3 views hold the two equal.
- **`hercyna run` (`kit/`, package `hercyna` 0.2.0):** An agent acts on the views of a store, on the key of the person who runs it. The kit has its own decider for one OpenAI-compatible HTTP endpoint and hands it over as an object, so no frozen file changes. It reuses the released full-history rows of the five Study 3 deciders, labels them "floor from the release" and makes 30 live floor calls to show provider drift. Empty and BM25 print beside the store with all three rates. A spend cap stops the run and the same command finishes it. `tests/test_kit_run.py` runs all of it against a decider server on the same machine, with no paid call.
- **Charter amendments 2 and 3 (`CHARTER.md`):** Amendment 2 sets no rank, no product built by the author, the three rates together and Empty always with all three, and it retires the leaderboard clause for new protocols. The frozen protocol v1 text stays as history. Amendment 3 lets an outside submission pack hold the synthetic view text in `views.jsonl`, so that a pack can be checked.
- **Community packs (`hercyna submit`, `hercyna verify`, `hercyna maintain`, `kit/src/hercyna/submit.py`):** A finished run of all 300 cases packs into five files, with the views of the store under Charter Amendment 3. A mock run, a failed gate, a drift, a part of a run and a view that trips a leak rule are refused at pack time. `hercyna verify` reads a pack as data and gives the label Self-reported or Views checked. The maintainer gives Maintainer-reproduced after a rerun of 30 cases drawn on a new seed (`reproductions/`). The forged pack of the pre-freeze review, with every action set right and the hashes built again, no longer gets Views checked when its views lack the facts. `tests/test_kit_submit.py` and `tests/test_submission_pr.py` cover it with no paid call.
- **Data-only check of submissions (`.github/workflows/submissions.yml`, `scripts/check_submission_pr.py`):** It runs only on pull requests that touch `submissions/`. It runs the code of the base branch with a read-only token and no secret. It reads the pack from git as five plain files and never checks out or runs a file of the pull request.
- **Publish workflow (`.github/workflows/publish-kit.yml`):** Run by hand. It builds the `hercyna` package from `kit/`, runs the built wheel on Python 3.10 and publishes it to PyPI. PyPI trusts the workflow by name, so no token is stored.

### Changed

- **No leaderboard verdict for later protocols (`README.md`, `docs/submission.md`):** Both files now follow Charter Amendment 2. The `leaderboard` line of `bench verdict` is described as frozen history of protocols v1 and v2. The Empty baseline is named with all three of its rates. No number and no frozen file changes.
- **Front page and guides (`README.md`, `CONTRIBUTING.md`, `docs/submission.md`, `.github/pull_request_template.md`):** The README shows the kit as three commands: `uvx hercyna check`, `uvx hercyna run` and `uvx hercyna submit`. The submission guide has a new section 7 on community packs, their labels and the limit of each label. The pull request checklist is the one for a community pack. `ci.yml` skips pull requests that only add a pack.
- **Outside runs (`README.md`, `CONTRIBUTING.md`, `docs/adapter-guide.md`):** A paid run now starts from the OpenAI-compatible decider template and the version 3 cases. The guides say that the mock run checks wiring and is not a score.

## v3.0.0 (2026-12-16)

### Added

- **Study 3 (`protocol/v3.json`, `V3_PREREGISTRATION.md`, `data/v3/chat_agent/table_cases.jsonl`, `results/v3/table/chat_agent/`, `results/v3/build1/predictions.json`):** Preregistered protocol v3 evaluation (OSF `https://osf.io/sxum5`) using generator version `2`. Covers `300` synthetic multi-session chat cases (`H0` `150`, plus `H1`, `H2`, `H3`, `HU1` and `HU2` `30` each) across `5` gate-passing deciders. Compares `3` memory products (`mem0`, `langmem` and `graphiti`) against the full-history floor and `5` view baselines at a `1,000`-token budget and `3` repeats. Ships Build 1 outputs (`40` cells), registered analysis via `scripts/run_v3_predictions_d2.py` and spend reconciliation.
- **Build 2 second fresh build (`results/v3/build2/`, `results/v3/build2_scored/predictions.json`, `scripts/run_v3_build2.py`, `scripts/run_v3_predictions_d4.py`):** Second fresh build of the `3` memory products from empty stores and empty caches on all `300` cases. Pairs rebuilt product views with unchanged Build 1 baselines and full-history floor, scored via `scripts/run_v3_predictions_d4.py`.
- **Secondary add-on analyses (Add-ons A, B, C1 and C2):** Post-Build-2 secondary analyses on stored Build 1 views carrying no registered predictions. Covers abstainable multiple-choice question answering (Add-on A, `210` questions), a partial-view prompt sentence rerun (Add-on B), offline risk-coverage from primary repeats (Add-on C1) and a `0`-to-`100` prompt confidence field on `1` repeat (Add-on C2).
- **One-command reproducibility bundle (`paper_rebuild/`):** Dedicated offline rebuild and verification suite. `bash paper_rebuild/rebuild.sh` verifies the `4` core derived JSON files; `bash paper_rebuild/rebuild.sh --all` additionally verifies Build 2 pooled rates, telemetry, provenance diagnosis, add-ons/spend audit, the full paper value ledger (`values_v3.tex`, `claims_v3.csv`), `study3-bundle.json`, and `scripts/check_v3_freeze.py`.
- **Study 3 Observatory UI (`study3.html`, `index.html`, `/v2/` archive):** Promoted Study 3 (`protocol/v3.json`, `v3.0.0`) to the primary landing page (`index.html`) and dedicated interactive Study 3 page (`study3.html`: unranked Build 1 / Build 2 / Delta board, 5-decider accordions, 4-stage provenance explorer, worked-case inspector, secondary Add-ons A/B/C1/C2 and searchable 5,022-claim verifier), while preserving Study 2 (`chat.html`) and `/v2/` permalinks as archived Protocol v2 views with explicit Study 3 `P1` refutation banners.
- **Public export checks (`scripts/export_public.py`, `CHARTER.md` amendment 1):** Added a narrowed protocol v3 freeze check to the export self-check (`scripts/check_v3_freeze.py`, forgiving only the omitted workstation script `scripts/v3_power.py`; see `docs/freeze.md`). Added leak-scan allow-listing for the two single documented legacy lines inside frozen `results/v3/power.json` and `scripts/v3_dev_audit.py` so both ship byte-identical to `protocol/v3.json`. Added opt-in `--include-views` export for the `8` canonical Study 3 stored synthetic view files under `LICENSE-DATA`.
- **Release copies of rebuild inputs (`paper_rebuild/`):** The released Add-on B `metrics.jsonl` files drop the deciders' free-text reasons under `CHARTER.md` rule 8, with the original and stripped sha256 of each file recorded in `results/v3/build1/DEVIATIONS.md`. The two Build 2 process logs (`exits.txt` and `watchdog.log`) ship in `paper_rebuild/external_logs/`.
- **Post hoc checks (`paper_rebuild/posthoc_p3_and_slots.py`):** Two checks that were not preregistered, on the stored rows only: P3 without the conflicting-rules cases, and request slots as the resampling unit. They change no registered result.
- **Exploratory E1 and E2 outputs (`results/v3/exploratory_posthoc/`):** Exploratory, post hoc and not preregistered: E1 and E2 outputs in results/v3/exploratory_posthoc/. They change no registered result.

### Release notes

- **Frozen protocol v3 files (`results/v3/power.json`, `scripts/v3_dev_audit.py`):** Both files are SHA-256 frozen in `protocol/v3.json` and ship byte-identical so independent freeze verification succeeds without altering recorded hashes. Each carries one documented legacy workstation comment/metadata line allow-listed in the export scanner.
- **Stored synthetic views (`--include-views`):** Under `CHARTER.md` section 5 rule 8 (amendment 1), the `8` canonical Study 3 stored synthetic view files (`results/v3/table/chat_agent/_shared_views/` and `results/v3/build2/chat_agent/_shared_views/`) may be released under `LICENSE-DATA` when exported with `--include-views`.

## v2.0.0-rc1 (2026-11-25)

Experimental results. See TERMS.md.

### Added

- **Legal & CLI terms gate (`TERMS.md`, `LEGAL.md`, `PRIVACY.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `terms.py`):** single-source-of-truth disclaimer, first-run interactive terms prompt (`bench terms`, `--accept-terms`, `HERCYNA_ACCEPT_TERMS=1`, versioned acceptance in `~/.config/hercyna/accepted.json` with zero PII), and per-page site disclaimer bar.
- **Updates & launch infrastructure (`site/assets_gen.py`, `Caddyfile`, `Dockerfile`, `railway.json`, `docs/deploy-railway.md`):** externalized CSS/JS with zero inline scripts or styles, `Get updates` panel with Atom feed (`feed.xml`), GitHub release link, and optional env-gated email form (`HERCYNA_NEWSLETTER_ACTION`), `changelog.html`, `corrections.html`, `terms.html`, `privacy.html`, `legal.html`, `404.html`, `/v2/` permalinks, neutral embeddable badges (`badge/*.svg`), 1200x630 PNG/SVG share cards, downloadable table CSV/JSON packs, and `robots.txt` / `sitemap.xml` / `.well-known/security.txt`.

- **Protocol v2 (`protocol/v2.json`, Steps 1–9):** `chat_agent` multi-session evaluation track (`300` table cases in `data/v2/chat_agent/table_cases.jsonl`, `6` causal mechanisms `H0–H3`, `HU1–HU2`, `5` discrete actions, balanced workflow slots and override lags).
- **Shared memory-side proxy & view stage (`Step 6`):** single-pass shared ingestion across deciders (`deepseek-v4.1-flash` + `bge-m3`), per-view audit (`view-audit.json`), and shared view reuse.
- **Released v2 `chat_agent` table (`results/table/v2/chat_agent/`):** `40` verified, text-free cells (`5` gate-passing deciders across Anthropic Haiku 5.5 and OpenCode DeepSeek V4.1 Flash, GLM 5.3 Flash, MiniMax M3, and Qwen 3.8 Flash x `8` systems at `1,000`-token budget, `3` repeats), plus pooled verdict (`results/verdicts/v2-chat-agent.json`).
- **Step 9 append-only ledger adjustments (`ledger_v3.py`, `ledger_adjustments.jsonl`):** reconciles every uncached call-log row against `spend.json` within `$0.005`.
- **Exploratory v2 Chat UI (`chat.html`):** full-row separating product pairs with `Lower wrong action` / `Higher wrong action` labels (no rank numbers), inclusion-exclusion gated-case split line (`validity fails + ingest errors − both → gated`), decider floors in table headers, Chow decision-cost grid, and ACBI conflict hazard panel.
- **Offline cause-split diagnostic (`diagnostics/cause_split.py`):** zero-cost cache-replay store dump (`Mem0`, `LangMem`, `Graphiti`) and 4-way cause attribution (`not_stored`, `stored_not_returned`, `returned_not_used`, `conflict_returned`) with paired-bootstrap 95% intervals.
- **Release metadata:** `CITATION.cff`, `CONTRIBUTING.md`, GitHub Actions workflow (`.github/workflows/ci.yml`), and v2 submission auto-detection in `submit/verify.py`.

### Fixed

- Updated `bench verify` (`submit/verify.py`) to accept valid cumulative v2 step prefixes (Steps 1–8 under Step 9 freeze) and auto-select `protocol/v2.json` and `data/v2/chat_agent/table_cases.jsonl` on v2 packs.
- Eliminated all em dashes and generated-media phrasing across built site pages (`chat.html`, `index.html`).

## v1.0.0-rc1 (2026-11-21)

### Added

- Protocol v1 freeze with hashed metric, deciders, adapters and table cases.
- Adapter contract for memory products, with one config file per adapter.
- Mem0, LangMem and Graphiti adapters, each with pinned package versions.
- Baselines: full, bm25, recent and empty.
- Two deciders: Claude Haiku 5.5 and Grok 4.20 reasoning, each with a validity check.
- Memory-side model config: non-reasoning Grok, 25 records per write.
- Product proxy: one OpenAI-compatible endpoint for every product, with a call cache and a text-free call log.
- View stage: product ingest runs once per case, in parallel, and resumed runs reuse stored views.
- Scoring with the floor, excess wrong-action rates and the paired bootstrap.
- Separation rule, applied to product pairs on each decider.
- Table cases from a fresh seed, plus a 20-case quickstart set.
- `bench quickstart`, `bench run`, `bench report`, `bench freeze` and `bench dryrun` commands.
- `bench stability` and `bench power` reports for repeat noise and detectable effects.
- Text-free run files, with a scanner that checks for model text.
- `bench verdict` pools table runs that share cases, protocol and calls, then applies the frozen rule.
- `bench verify` with seven checks, and `bench submit pack` for the submission bundle.
- Pull request template with submission checklist items.
- Static results site with index, method and submit pages.
- Health report: product log warnings counted per adapter, so dropped memories show.
- View audit and health rebuild.
- v1 table results in `results/table/v1`, released text-free, with empty baseline rows.
- Hercyna mark and favicon.

### Changed

- Site board uses two axes and shows no rank numbers. Baselines are unranked.
- Site rebuilt with a findings block and a limits section.
- Each product runs in its own environment, because product dependencies conflict.
- Quickstart prints a smoke-test line and no longer prints a validity verdict.

### Fixed

- Site: per-case cost now includes the memory-side model.
- Site: product cost includes the ingest paid in another run.
- Site: decider tabs stay in one scrolling row on phones.
- Site: anchor links jump to their section at once.
- Decider seeds start at 1, because the Grok API refuses seed 0.
- Verify: the label check uses table cases only for table-grade submissions.

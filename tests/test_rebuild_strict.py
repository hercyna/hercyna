"""paper_rebuild/rebuild.sh --strict, run on small copies with stub generators."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REBUILD = ROOT / "paper_rebuild/rebuild.sh"

CORE = ["paper-values-build1.json", "pipeline-counts-build1.json", "addon_b_scored.json", "addon_c2_gated.json"]
EXTENDED = [
    "stage2-held3-build2.json",
    "stage2-diagnosis-provenance.json",
    "posthoc-p3-slots.json",
    "ledger_out/values_v3_posthoc.tex",
    "ledger_out/values_v3.tex",
    "ledger_out/claims_v3.csv",
    "study3-bundle.json",
]
PRIVATE = ["stage2-telemetry.json", "stage2-addons-spend.json"]
FREEZE = "scripts/check_v3_freeze.py"

# Script name, then the option that names each output and the target written there.
STUBS = {
    "paper_values_build1.py": {"--json-out": ["paper-values-build1.json"]},
    "pipeline_counts_build1.py": {},
    "score_addon_b.py": {"--out": ["addon_b_scored.json"]},
    "score_addon_c2_gated.py": {"--out": ["addon_c2_gated.json"]},
    "stage2_held3_and_build2.py": {"--out": ["stage2-held3-build2.json"]},
    "posthoc_p3_and_slots.py": {
        "--out": ["posthoc-p3-slots.json"],
        "--tex-out": ["ledger_out/values_v3_posthoc.tex"],
    },
    "stage2_telemetry.py": {"--out": ["stage2-telemetry.json"]},
    "stage2_diagnosis_provenance.py": {"--out": ["stage2-diagnosis-provenance.json"]},
    "stage2_addons_and_spend.py": {"--out": ["stage2-addons-spend.json"]},
    "tools/make_values_v3.py": {"--out-dir": ["ledger_out/values_v3.tex", "ledger_out/claims_v3.csv"]},
    "build_study3_bundle.py": {"--out": ["study3-bundle.json"]},
}
STUB = """import shutil, sys
from pathlib import Path
for option, names in {outputs!r}.items():
    out = Path(sys.argv[sys.argv.index(option) + 1])
    for name in names:
        target = out / Path(name).name if option == "--out-dir" else out
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile({source!r} + "/" + name, target)
"""
FAILING = "import sys\nsys.exit(3)\n"

B1_VIEWS = "results/v3/table/chat_agent/_shared_views"
B2_VIEWS = "results/v3/build2/chat_agent/_shared_views"
SQLITE = "results/v3/cache/proxy_graphiti_b1.sqlite"
DECIDERS = ["haiku-5-5", "opencode-deepseek-v4.1-flash", "opencode-glm-5.3-flash", "opencode-minimax-m3",
            "opencode-qwen3.8-flash"]
PRIVATE_LOGS = [
    f"results/v3/addons/{log.format(d)}"
    for d in DECIDERS
    for log in ("addon_a/{}/qa_metrics.jsonl", "addon_b/{}/calls.jsonl", "addon_c2/{}/calls.jsonl")
]


def _put(path, text="{}\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class Checkout:
    """A small copy of the repository. The stubs write what source/ holds. The committed files start equal."""

    def __init__(self, base):
        self.base = base
        self.root = base / "repo"
        self.rebuild = self.root / "paper_rebuild/rebuild.sh"
        self.source = base / "source"
        self.bin = base / "bin"

        for name in CORE + EXTENDED + PRIVATE:
            _put(self.source / name, json.dumps({"target": name}) + "\n")
        digests = {
            name.removesuffix(".json").replace("-", "_") + "_json": self.sha(name)
            for name in CORE + EXTENDED + PRIVATE
            if name.endswith(".json") and name != "study3-bundle.json"
        }
        _put(self.source / "study3-bundle.json", json.dumps({"meta": {"digests": digests}}) + "\n")
        for name in CORE + EXTENDED + PRIVATE:
            _put(self.committed(name), (self.source / name).read_text())

        for script, outputs in STUBS.items():
            _put(self.script(script), STUB.format(outputs=outputs, source=str(self.source)))
        counts = str(self.source / "pipeline-counts-build1.json")
        _put(self.script("pipeline_counts_build1.py"), f"print(open({counts!r}).read(), end='')\n")
        _put(self.root / FREEZE, "print('OK  frozen files')\n")

        for system in ("dense_raw", "hybrid_bm25_dense", "mem0", "langmem", "graphiti"):
            _put(self.root / B1_VIEWS / system / "views.jsonl")
        for system in ("mem0", "langmem", "graphiti"):
            _put(self.root / B2_VIEWS / system / "views.jsonl")

        shutil.copyfile(REBUILD, self.rebuild)
        self.python()

    def python(self, before=""):
        """The python3 that run_py finds. -S keeps each start short."""
        _put(self.bin / "python3", f'#!/bin/sh\n{before}exec "{sys.executable}" -S "$@"\n')
        (self.bin / "python3").chmod(0o755)

    def sha(self, name):
        return hashlib.sha256((self.source / name).read_bytes()).hexdigest()

    def committed(self, name):
        return self.root / "paper_rebuild" / (name if name.startswith("ledger_out/") else f"derived/{name}")

    def script(self, name):
        return self.root / "paper_rebuild" / name

    def add_private(self):
        for name in [SQLITE, *PRIVATE_LOGS]:
            _put(self.root / name)

    def patch(self, old, new):
        text = self.rebuild.read_text()
        assert text.count(old) == 1, old
        self.rebuild.write_text(text.replace(old, new))

    def run(self, *args, script=None):
        env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}
        return subprocess.run(["bash", str(script or self.rebuild), *args], capture_output=True, text=True, env=env)


@pytest.fixture
def checkout(tmp_path):
    return Checkout(tmp_path)


def _problems(result):
    return dict(re.findall(r"^STRICT ERROR  (\S+)  (.+)$", result.stdout, re.M))


def _assert_pass(result, scope, matched, by_digest):
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1] == (
        f"STRICT PASS  scope {scope}: {matched} matched, {by_digest} passed by digest check"
    )
    assert _problems(result) == {}


def _assert_fail(result, *names):
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1].startswith("STRICT FAIL  scope ")
    assert set(_problems(result)) == set(names)


def _assert_checks_failed(result, *names):
    _assert_fail(result, *names)
    assert set(_problems(result).values()) == {"check failed"}


def _required_in_script():
    text = REBUILD.read_text()
    return {key: re.search(rf'^STRICT_{key}="([^"]+)"$', text, re.M).group(1).split()
            for key in ("CORE", "ALL", "PRIVATE")}


def test_required_names_are_the_thirteen_committed_targets():
    required = _required_in_script()
    assert required == {"CORE": CORE, "ALL": EXTENDED, "PRIVATE": PRIVATE}
    names = CORE + EXTENDED + PRIVATE
    real = [p.name for p in (ROOT / "paper_rebuild/derived").iterdir() if not p.name.startswith(".")]
    real += [f"ledger_out/{p.name}" for p in (ROOT / "paper_rebuild/ledger_out").iterdir()
             if not p.name.startswith(".")]
    assert len(names) == 13
    assert sorted(names) == sorted(real)


def test_strict_core_passes_with_four_matches(checkout):
    _assert_pass(checkout.run("--strict"), "core", 4, 0)


@pytest.mark.parametrize("args", [("--all", "--strict"), ("--strict", "--all"),
                                  ("verify-v3", "--strict"), ("--strict", "verify-v3")])
def test_strict_all_passes_on_a_public_export_in_either_order(checkout, args):
    result = checkout.run(*args)
    _assert_pass(result, "all", 11, 2)
    assert result.stdout.count("SKIP   ") == 2


def test_strict_all_passes_on_a_full_private_checkout(checkout):
    checkout.add_private()
    _assert_pass(checkout.run("--all", "--strict"), "all", 13, 0)


def test_strict_works_with_repo_root(checkout):
    _assert_pass(checkout.run("--strict", "--repo-root", str(checkout.root)), "core", 4, 0)


@pytest.mark.parametrize("args", [("--strict", "--nope"), ("--nope", "--strict"), ("--strict=1",),
                                  ("--strict", "--repo-root")])
def test_bad_arguments_exit_2(checkout, args):
    result = checkout.run(*args)
    assert result.returncode == 2
    assert result.stdout == ""


def test_help_names_strict(checkout):
    result = checkout.run("--help")
    assert result.returncode == 0
    assert "[--strict]" in result.stdout


def test_missing_build1_view_passes_by_digest_only_without_strict(checkout):
    (checkout.root / B1_VIEWS / "mem0/views.jsonl").unlink()
    default = checkout.run()
    assert default.returncode == 0
    assert "SKIP   pipeline-counts-build1.json" in default.stdout
    result = checkout.run("--strict")
    _assert_fail(result, "pipeline-counts-build1.json")
    assert "a rebuild is required" in _problems(result)["pipeline-counts-build1.json"]


def test_missing_build2_view_fails_strict_all_and_rejects_a_json_only_bundle(checkout):
    (checkout.root / B2_VIEWS / "langmem/views.jsonl").unlink()
    assert checkout.run("--all").returncode == 0
    result = checkout.run("--all", "--strict")
    _assert_fail(result, "stage2-diagnosis-provenance.json", "study3-bundle.json")
    assert "only parsed" in _problems(result)["study3-bundle.json"]
    checkout.committed("study3-bundle.json").write_text("{")
    assert _problems(checkout.run("--all", "--strict"))["study3-bundle.json"] == "check failed"
    _assert_pass(checkout.run("--strict"), "core", 4, 0)


def test_missing_committed_targets_fail(checkout):
    names = ["addon_b_scored.json", "stage2-telemetry.json", "ledger_out/values_v3_posthoc.tex",
             "ledger_out/claims_v3.csv"]
    for name in names:
        checkout.committed(name).unlink()
    _assert_checks_failed(checkout.run("--all", "--strict"), *names)


def test_altered_committed_targets_fail(checkout):
    names = ["paper-values-build1.json", "stage2-addons-spend.json", "ledger_out/values_v3.tex",
             "ledger_out/values_v3_posthoc.tex"]
    for name in names:
        _put(checkout.committed(name), '{"altered": true}\n')
    _assert_checks_failed(checkout.run("--all", "--strict"), *names)


def test_altered_digest_in_the_bundle_fails(checkout):
    for bundle in (checkout.committed("study3-bundle.json"), checkout.source / "study3-bundle.json"):
        bundle.write_text(bundle.read_text().replace(checkout.sha("stage2-telemetry.json"), "0" * 64))
    _assert_checks_failed(checkout.run("--all", "--strict"), "stage2-telemetry.json")


def test_failed_scripts_fail(checkout):
    for script in ("score_addon_c2_gated.py", "pipeline_counts_build1.py", "tools/make_values_v3.py"):
        _put(checkout.script(script), FAILING)
    _assert_checks_failed(checkout.run("--all", "--strict"), "addon_c2_gated.json", "pipeline-counts-build1.json",
                          "ledger_out/values_v3.tex", "ledger_out/claims_v3.csv")


@pytest.mark.parametrize("state", ["failed", "missing"])
def test_freeze_check_must_pass(checkout, state):
    if state == "failed":
        _put(checkout.root / FREEZE, FAILING)
    else:
        (checkout.root / FREEZE).unlink()
    _assert_checks_failed(checkout.run("--all", "--strict"), FREEZE)


@pytest.mark.parametrize("present", [PRIVATE_LOGS[-2:-1], PRIVATE_LOGS[:-1]])
def test_partial_private_logs_fail(checkout, present):
    for name in present:
        _put(checkout.root / name)
    result = checkout.run("--all", "--strict")
    _assert_fail(result, "stage2-addons-spend.json")
    assert "private inputs are present" in _problems(result)["stage2-addons-spend.json"]


def test_private_cache_without_views_fails_for_telemetry_too(checkout):
    _put(checkout.root / SQLITE)
    (checkout.root / B2_VIEWS / "mem0/views.jsonl").unlink()
    _assert_fail(checkout.run("--all", "--strict"),
                 "stage2-telemetry.json", "stage2-diagnosis-provenance.json", "study3-bundle.json")


def test_empty_digests_never_count_as_a_match(checkout):
    checkout.python(before='case "$2" in *hashlib*) exit 0 ;; esac\n')
    bundle = checkout.committed("study3-bundle.json")
    for name in PRIVATE:
        bundle.write_text(bundle.read_text().replace(checkout.sha(name), ""))
    assert checkout.run("--all").returncode == 0
    result = checkout.run("--all", "--strict")
    _assert_fail(result, *CORE, *EXTENDED, *PRIVATE)
    assert set(_problems(result).values()) == {"no valid SHA-256 to compare"}


def test_unrecorded_duplicate_and_unexpected_targets_fail(checkout):
    call = 'compare_output "addon_c2_gated.json" "$?"\n'
    checkout.patch(call, call + 'record "addon_c2_gated.json" match\nrecord "extra.json" match\n')
    checkout.patch('compare_output "addon_b_scored.json" "$?"\n', "")
    problems = _problems(checkout.run("--strict"))
    assert problems == {
        "addon_b_scored.json": "required but not checked",
        "addon_c2_gated.json": "checked 2 times, expected once",
        "extra.json": "checked but not in the required list",
    }


@pytest.fixture(scope="module")
def head_script():
    try:
        shown = subprocess.run(["git", "show", "HEAD:paper_rebuild/rebuild.sh"], cwd=ROOT, capture_output=True)
    except OSError:
        pytest.skip("git is not installed")
    if shown.returncode != 0:
        pytest.skip("no git history here")
    return shown.stdout


def _no_change(c):
    pass


def _no_views(c):
    shutil.rmtree(c.root / B1_VIEWS)
    shutil.rmtree(c.root / B2_VIEWS)


def _broken(c):
    _put(c.committed("paper-values-build1.json"), "{}\n")
    _put(c.committed("stage2-telemetry.json"), "{}\n")
    _put(c.script("score_addon_b.py"), FAILING)
    _put(c.root / FREEZE, FAILING)
    c.committed("addon_c2_gated.json").unlink()
    c.committed("ledger_out/values_v3_posthoc.tex").unlink()
    c.committed("ledger_out/claims_v3.csv").unlink()


@pytest.mark.parametrize("change, code", [(_no_change, 0), (Checkout.add_private, 0), (_no_views, 0), (_broken, 1)])
def test_default_output_is_unchanged(checkout, head_script, change, code):
    change(checkout)
    old = checkout.rebuild.with_name("rebuild_head.sh")
    old.write_bytes(head_script)
    for args in ((), ("--all",)):
        before, after = checkout.run(*args, script=old), checkout.run(*args)
        assert after.returncode == before.returncode == code
        assert after.stdout == before.stdout
        assert "STRICT" not in after.stdout

#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
VERIFY_ALL=0

while [ $# -gt 0 ]; do
  case "$1" in
    --repo-root|--repo)
      shift
      if [ $# -eq 0 ]; then
        echo "Missing path after --repo-root" >&2
        exit 2
      fi
      REPO_ROOT="$(cd "$1" && pwd)"
      shift
      ;;
    --all|verify-v3)
      VERIFY_ALL=1
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--repo-root <repo-root>] [--all|verify-v3]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

run_py() {
  if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
    "$REPO_ROOT/.venv/bin/python" "$@"
  elif command -v uv >/dev/null 2>&1 && [ -f "$REPO_ROOT/pyproject.toml" ]; then
    uv run --project "$REPO_ROOT" python "$@"
  else
    python3 "$@"
  fi
}

export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$REPO_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

DERIVED_DIR="$REPO_ROOT/paper_rebuild/derived"
LEDGER_OUT_DIR="$REPO_ROOT/paper_rebuild/ledger_out"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

sha256_of() {
  run_py -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$1"
}

has_b1_shared_views() {
  for s in dense_raw hybrid_bm25_dense mem0 langmem graphiti; do
    [ -f "$REPO_ROOT/results/v3/table/chat_agent/_shared_views/$s/views.jsonl" ] || return 1
  done
  return 0
}

has_b2_shared_views() {
  for s in mem0 langmem graphiti; do
    [ -f "$REPO_ROOT/results/v3/build2/chat_agent/_shared_views/$s/views.jsonl" ] || return 1
  done
  return 0
}

has_private_addon_logs() {
  for d in haiku-5-5 opencode-deepseek-v4.1-flash opencode-glm-5.3-flash opencode-minimax-m3 opencode-qwen3.8-flash; do
    [ -f "$REPO_ROOT/results/v3/addons/addon_a/$d/qa_metrics.jsonl" ] || return 1
    [ -f "$REPO_ROOT/results/v3/addons/addon_b/$d/calls.jsonl" ] || return 1
    [ -f "$REPO_ROOT/results/v3/addons/addon_c2/$d/calls.jsonl" ] || return 1
  done
  return 0
}

overall_rc=0

compare_output() {
  local name="$1"
  local rebuilt="$TMP_DIR/$name"
  local committed="$DERIVED_DIR/$name"
  local rc="$2"

  if [ "$rc" -ne 0 ] || [ ! -f "$rebuilt" ]; then
    echo "ERROR  $name  script exited with status $rc"
    overall_rc=1
    return
  fi
  if [ ! -f "$committed" ]; then
    echo "DIFF   $name  committed file missing"
    overall_rc=1
    return
  fi

  local h_comm h_rebuilt
  h_comm="$(sha256_of "$committed")"
  h_rebuilt="$(sha256_of "$rebuilt")"
  if [ "$h_comm" = "$h_rebuilt" ]; then
    echo "MATCH  $name  $h_rebuilt"
  else
    echo "DIFF   $name  committed=$h_comm rebuilt=$h_rebuilt"
    overall_rc=1
  fi
}

verify_committed_digest() {
  local name="$1"
  local digest_key="$2"
  local reason="$3"
  local committed="$DERIVED_DIR/$name"
  local bundle="$DERIVED_DIR/study3-bundle.json"

  if [ ! -f "$committed" ]; then
    echo "DIFF   $name  committed file missing ($reason)"
    overall_rc=1
    return
  fi

  local h_comm
  h_comm="$(sha256_of "$committed")"
  local check_out
  check_out="$(run_py -c '
import json, sys
committed_path, bundle_path, key, h_comm = sys.argv[1:5]
json.loads(open(committed_path, encoding="utf-8").read())
b = json.loads(open(bundle_path, encoding="utf-8").read())
exp = b.get("meta", {}).get("digests", {}).get(key)
if exp != h_comm:
    print(f"MISMATCH expected={exp} actual={h_comm}")
    sys.exit(1)
print("OK")
' "$committed" "$bundle" "$digest_key" "$h_comm" 2>&1)"
  if [ $? -eq 0 ]; then
    echo "SKIP   $name  $h_comm (public export: $reason; SHA-256 verified against study3-bundle.json)"
  else
    echo "DIFF   $name  $check_out"
    overall_rc=1
  fi
}

run_py "$SCRIPT_DIR/paper_values_build1.py" \
  --repo "$REPO_ROOT" \
  --json-out "$TMP_DIR/paper-values-build1.json" >/dev/null
compare_output "paper-values-build1.json" "$?"

if has_b1_shared_views; then
  (
    cd "$REPO_ROOT" && \
    run_py "$SCRIPT_DIR/pipeline_counts_build1.py" \
      > "$TMP_DIR/pipeline-counts-build1.json"
  )
  compare_output "pipeline-counts-build1.json" "$?"
else
  verify_committed_digest "pipeline-counts-build1.json" "pipeline_counts_build1_json" "Build 1 _shared_views omitted (export without --include-views)"
fi

run_py "$SCRIPT_DIR/score_addon_b.py" \
  --repo-root "$REPO_ROOT" \
  --out "$TMP_DIR/addon_b_scored.json" >/dev/null
compare_output "addon_b_scored.json" "$?"

run_py "$SCRIPT_DIR/score_addon_c2_gated.py" \
  --repo-root "$REPO_ROOT" \
  --out "$TMP_DIR/addon_c2_gated.json" >/dev/null
compare_output "addon_c2_gated.json" "$?"

if [ "$VERIFY_ALL" -eq 1 ]; then
  run_py "$SCRIPT_DIR/stage2_held3_and_build2.py" \
    --repo-root "$REPO_ROOT" \
    --out "$TMP_DIR/stage2-held3-build2.json" >/dev/null
  compare_output "stage2-held3-build2.json" "$?"

  run_py "$SCRIPT_DIR/posthoc_p3_and_slots.py" \
    --repo-root "$REPO_ROOT" \
    --out "$TMP_DIR/posthoc-p3-slots.json" \
    --tex-out "$TMP_DIR/posthoc/values_v3_posthoc.tex" >/dev/null
  compare_output "posthoc-p3-slots.json" "$?"
  if [ ! -f "$LEDGER_OUT_DIR/values_v3_posthoc.tex" ] || [ ! -f "$TMP_DIR/posthoc/values_v3_posthoc.tex" ]; then
    echo "DIFF   ledger_out/values_v3_posthoc.tex  committed or rebuilt file missing"
    overall_rc=1
  else
    h_comm="$(sha256_of "$LEDGER_OUT_DIR/values_v3_posthoc.tex")"
    h_rebuilt="$(sha256_of "$TMP_DIR/posthoc/values_v3_posthoc.tex")"
    if [ "$h_comm" = "$h_rebuilt" ]; then
      echo "MATCH  ledger_out/values_v3_posthoc.tex  $h_rebuilt"
    else
      echo "DIFF   ledger_out/values_v3_posthoc.tex  committed=$h_comm rebuilt=$h_rebuilt"
      overall_rc=1
    fi
  fi

  if [ -f "$REPO_ROOT/results/v3/cache/proxy_graphiti_b1.sqlite" ] && has_b1_shared_views && has_b2_shared_views; then
    run_py "$SCRIPT_DIR/stage2_telemetry.py" \
      --repo-root "$REPO_ROOT" \
      --out "$TMP_DIR/stage2-telemetry.json" >/dev/null
    compare_output "stage2-telemetry.json" "$?"
  else
    verify_committed_digest "stage2-telemetry.json" "stage2_telemetry_json" "private proxy_graphiti_b1.sqlite or _shared_views omitted"
  fi

  if has_b1_shared_views && has_b2_shared_views; then
    run_py "$SCRIPT_DIR/stage2_diagnosis_provenance.py" \
      --repo-root "$REPO_ROOT" \
      --out "$TMP_DIR/stage2-diagnosis-provenance.json" >/dev/null
    compare_output "stage2-diagnosis-provenance.json" "$?"
  else
    verify_committed_digest "stage2-diagnosis-provenance.json" "stage2_diagnosis_provenance_json" "Build 1/2 _shared_views omitted (export without --include-views)"
  fi

  if has_private_addon_logs; then
    run_py "$SCRIPT_DIR/stage2_addons_and_spend.py" \
      --repo-root "$REPO_ROOT" \
      --out "$TMP_DIR/stage2-addons-spend.json" >/dev/null
    compare_output "stage2-addons-spend.json" "$?"
  else
    verify_committed_digest "stage2-addons-spend.json" "stage2_addons_spend_json" "private addon call/qa logs omitted across 5 deciders"
  fi

  run_py "$SCRIPT_DIR/tools/make_values_v3.py" \
    --repo-root "$REPO_ROOT" \
    --out-dir "$TMP_DIR/ledger_out" >/dev/null
  rc_ledger="$?"
  if [ "$rc_ledger" -ne 0 ]; then
    echo "ERROR  ledger_out  make_values_v3.py exited with status $rc_ledger"
    overall_rc=1
  else
    for lname in values_v3.tex claims_v3.csv; do
      if [ -f "$LEDGER_OUT_DIR/$lname" ]; then
        h_comm="$(sha256_of "$LEDGER_OUT_DIR/$lname")"
        h_rebuilt="$(sha256_of "$TMP_DIR/ledger_out/$lname")"
        if [ "$h_comm" = "$h_rebuilt" ]; then
          echo "MATCH  ledger_out/$lname  $h_rebuilt"
        else
          echo "DIFF   ledger_out/$lname  committed=$h_comm rebuilt=$h_rebuilt"
          overall_rc=1
        fi
      else
        echo "DIFF   ledger_out/$lname  committed file missing"
        overall_rc=1
      fi
    done
  fi

  if has_b1_shared_views && has_b2_shared_views; then
    run_py "$SCRIPT_DIR/build_study3_bundle.py" \
      --repo-root "$REPO_ROOT" \
      --out "$TMP_DIR/study3-bundle.json" >/dev/null
    compare_output "study3-bundle.json" "$?"
  else
    if [ -f "$DERIVED_DIR/study3-bundle.json" ] && run_py -c 'import json,sys; json.loads(open(sys.argv[1], encoding="utf-8").read())' "$DERIVED_DIR/study3-bundle.json" >/dev/null 2>&1; then
      echo "SKIP   study3-bundle.json  $(sha256_of "$DERIVED_DIR/study3-bundle.json") (public export: _shared_views omitted; valid committed JSON present)"
    else
      echo "DIFF   study3-bundle.json  committed file missing or invalid"
      overall_rc=1
    fi
  fi

  if [ -f "$REPO_ROOT/scripts/check_v3_freeze.py" ]; then
    (cd "$REPO_ROOT" && run_py "$REPO_ROOT/scripts/check_v3_freeze.py")
    rc_frz="$?"
    if [ "$rc_frz" -ne 0 ]; then
      echo "ERROR  check_v3_freeze.py exited with status $rc_frz"
      overall_rc=1
    fi
  else
    echo "ERROR  scripts/check_v3_freeze.py missing"
    overall_rc=1
  fi
fi

exit "$overall_rc"

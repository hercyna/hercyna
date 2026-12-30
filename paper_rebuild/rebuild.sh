#!/usr/bin/env bash
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
VERIFY_ALL=0
STRICT=0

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
    --strict)
      STRICT=1
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--repo-root <repo-root>] [--all|verify-v3] [--strict]"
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

ADDON_DECIDERS="haiku-5-5 opencode-deepseek-v4.1-flash opencode-glm-5.3-flash opencode-minimax-m3 opencode-qwen3.8-flash"

has_private_addon_logs() {
  for d in $ADDON_DECIDERS; do
    [ -f "$REPO_ROOT/results/v3/addons/addon_a/$d/qa_metrics.jsonl" ] || return 1
    [ -f "$REPO_ROOT/results/v3/addons/addon_b/$d/calls.jsonl" ] || return 1
    [ -f "$REPO_ROOT/results/v3/addons/addon_c2/$d/calls.jsonl" ] || return 1
  done
  return 0
}

has_any_private_addon_log() {
  for d in $ADDON_DECIDERS; do
    [ -e "$REPO_ROOT/results/v3/addons/addon_a/$d/qa_metrics.jsonl" ] && return 0
    [ -e "$REPO_ROOT/results/v3/addons/addon_b/$d/calls.jsonl" ] && return 0
    [ -e "$REPO_ROOT/results/v3/addons/addon_c2/$d/calls.jsonl" ] && return 0
  done
  return 1
}

overall_rc=0

# What --strict requires, by exact name. The core targets are required in both scopes.
STRICT_CORE="paper-values-build1.json pipeline-counts-build1.json addon_b_scored.json addon_c2_gated.json"
STRICT_ALL="stage2-held3-build2.json stage2-diagnosis-provenance.json posthoc-p3-slots.json ledger_out/values_v3_posthoc.tex ledger_out/values_v3.tex ledger_out/claims_v3.csv study3-bundle.json"
STRICT_PRIVATE="stage2-telemetry.json stage2-addons-spend.json"
FREEZE_CHECK="scripts/check_v3_freeze.py"

# One "name=outcome" word per checked target. A plain string, because bash 3.2 rejects an empty array under set -u.
RECORD=""

record() {
  RECORD="$RECORD $1=$2"
}

is_sha256() {
  [[ "$1" =~ ^[0-9a-f]{64}$ ]]
}

# Two empty strings from a broken hash step compare equal, so a match is recorded only for real digests.
record_match() {
  if is_sha256 "$2" && is_sha256 "$3"; then
    record "$1" match
  else
    record "$1" bad_digest
  fi
}

private_inputs_absent() {
  case "$1" in
    stage2-telemetry.json) [ ! -e "$REPO_ROOT/results/v3/cache/proxy_graphiti_b1.sqlite" ] ;;
    stage2-addons-spend.json) ! has_any_private_addon_log ;;
    *) return 1 ;;
  esac
}

strict_problem() {
  echo "STRICT ERROR  $1  $2"
  overall_rc=1
}

strict_report() {
  local scope="core" required="$STRICT_CORE"
  if [ "$VERIFY_ALL" -eq 1 ]; then
    scope="all"
    required="$STRICT_CORE $STRICT_ALL $STRICT_PRIVATE $FREEZE_CHECK"
  fi

  local name entry outcome count matched=0 by_digest=0
  for name in $required; do
    count=0
    outcome=""
    for entry in $RECORD; do
      if [ "${entry%%=*}" = "$name" ]; then
        count=$((count + 1))
        outcome="${entry#*=}"
      fi
    done
    if [ "$count" -eq 0 ]; then
      strict_problem "$name" "required but not checked"
      continue
    fi
    if [ "$count" -gt 1 ]; then
      strict_problem "$name" "checked $count times, expected once"
      continue
    fi
    case "$outcome" in
      match) matched=$((matched + 1)) ;;
      pass) ;;
      digest)
        case " $STRICT_PRIVATE " in
          *" $name "*)
            if private_inputs_absent "$name"; then
              by_digest=$((by_digest + 1))
            else
              strict_problem "$name" "digest check only, but some of its private inputs are present"
            fi
            ;;
          *) strict_problem "$name" "digest check only, a rebuild is required" ;;
        esac
        ;;
      json_only) strict_problem "$name" "committed JSON only parsed, a rebuild is required" ;;
      bad_digest) strict_problem "$name" "no valid SHA-256 to compare" ;;
      *) strict_problem "$name" "check failed" ;;
    esac
  done

  for entry in $RECORD; do
    name="${entry%%=*}"
    case " $required " in
      *" $name "*) ;;
      *) strict_problem "$name" "checked but not in the required list" ;;
    esac
  done

  local verdict="PASS"
  [ "$overall_rc" -eq 0 ] || verdict="FAIL"
  echo "STRICT $verdict  scope $scope: $matched matched, $by_digest passed by digest check"
}

compare_output() {
  local name="$1"
  local rebuilt="$TMP_DIR/$name"
  local committed="$DERIVED_DIR/$name"
  local rc="$2"

  if [ "$rc" -ne 0 ] || [ ! -f "$rebuilt" ]; then
    echo "ERROR  $name  script exited with status $rc"
    record "$name" failed
    overall_rc=1
    return
  fi
  if [ ! -f "$committed" ]; then
    echo "DIFF   $name  committed file missing"
    record "$name" failed
    overall_rc=1
    return
  fi

  local h_comm h_rebuilt
  h_comm="$(sha256_of "$committed")"
  h_rebuilt="$(sha256_of "$rebuilt")"
  if [ "$h_comm" = "$h_rebuilt" ]; then
    echo "MATCH  $name  $h_rebuilt"
    record_match "$name" "$h_comm" "$h_rebuilt"
  else
    echo "DIFF   $name  committed=$h_comm rebuilt=$h_rebuilt"
    record "$name" failed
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
    record "$name" failed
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
    if is_sha256 "$h_comm"; then
      record "$name" digest
    else
      record "$name" bad_digest
    fi
  else
    echo "DIFF   $name  $check_out"
    record "$name" failed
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
    record "ledger_out/values_v3_posthoc.tex" failed
    overall_rc=1
  else
    h_comm="$(sha256_of "$LEDGER_OUT_DIR/values_v3_posthoc.tex")"
    h_rebuilt="$(sha256_of "$TMP_DIR/posthoc/values_v3_posthoc.tex")"
    if [ "$h_comm" = "$h_rebuilt" ]; then
      echo "MATCH  ledger_out/values_v3_posthoc.tex  $h_rebuilt"
      record_match "ledger_out/values_v3_posthoc.tex" "$h_comm" "$h_rebuilt"
    else
      echo "DIFF   ledger_out/values_v3_posthoc.tex  committed=$h_comm rebuilt=$h_rebuilt"
      record "ledger_out/values_v3_posthoc.tex" failed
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
    record "ledger_out/values_v3.tex" failed
    record "ledger_out/claims_v3.csv" failed
    overall_rc=1
  else
    for lname in values_v3.tex claims_v3.csv; do
      if [ -f "$LEDGER_OUT_DIR/$lname" ]; then
        h_comm="$(sha256_of "$LEDGER_OUT_DIR/$lname")"
        h_rebuilt="$(sha256_of "$TMP_DIR/ledger_out/$lname")"
        if [ "$h_comm" = "$h_rebuilt" ]; then
          echo "MATCH  ledger_out/$lname  $h_rebuilt"
          record_match "ledger_out/$lname" "$h_comm" "$h_rebuilt"
        else
          echo "DIFF   ledger_out/$lname  committed=$h_comm rebuilt=$h_rebuilt"
          record "ledger_out/$lname" failed
          overall_rc=1
        fi
      else
        echo "DIFF   ledger_out/$lname  committed file missing"
        record "ledger_out/$lname" failed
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
      record "study3-bundle.json" json_only
    else
      echo "DIFF   study3-bundle.json  committed file missing or invalid"
      record "study3-bundle.json" failed
      overall_rc=1
    fi
  fi

  if [ -f "$REPO_ROOT/scripts/check_v3_freeze.py" ]; then
    (cd "$REPO_ROOT" && run_py "$REPO_ROOT/scripts/check_v3_freeze.py")
    rc_frz="$?"
    if [ "$rc_frz" -ne 0 ]; then
      echo "ERROR  check_v3_freeze.py exited with status $rc_frz"
      record "$FREEZE_CHECK" failed
      overall_rc=1
    else
      record "$FREEZE_CHECK" pass
    fi
  else
    echo "ERROR  scripts/check_v3_freeze.py missing"
    record "$FREEZE_CHECK" failed
    overall_rc=1
  fi
fi

if [ "$STRICT" -eq 1 ]; then
  strict_report
fi

exit "$overall_rc"

"""Tests for Study 3 M1 decider configs: no unsent params, provider default, v3 runner wiring."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from memory_bench.deciders.model import load_config
from memory_bench.deciders.transports import AnthropicCommandTransport, OpenCodeCliTransport

REPO_ROOT = Path(__file__).resolve().parent.parent
V3_DECIDERS_DIR = REPO_ROOT / "configs" / "v3" / "deciders"

EXPECTED_DECIDERS = (
    "haiku-5-5.json",
    "opencode-deepseek-v4.1-flash.json",
    "opencode-glm-5.3-flash.json",
    "opencode-minimax-m3.json",
    "opencode-qwen3.8-flash.json",
)


def assert_transport_sends_all_params(cfg: dict) -> None:
    """Fail if any parameter in `cfg` is ignored or unsent by its transport."""
    transport_kind = cfg["transport"]
    params = dict(cfg.get("params") or {})

    if transport_kind == "anthropic_command":
        t = AnthropicCommandTransport(cfg)
        body = t.body([{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}])
        for key, val in params.items():
            if key == "max_tokens":
                assert body["max_tokens"] == val
            elif key == "effort":
                assert body["output_config"]["effort"] == val
            elif key == "thinking":
                assert body["thinking"] == val
            else:
                raise AssertionError(f"anthropic_command does not send param {key!r}")
    elif transport_kind == "opencode_cli":
        t = OpenCodeCliTransport(cfg)
        argv = t.argv("hello")
        iso = t._isolated_config()
        # OpenCodeCliTransport sends neither temperature nor max_tokens (provider default).
        assert "--temperature" not in argv and "--max-tokens" not in argv
        assert "temperature" not in iso and "max_tokens" not in iso
        if params:
            raise AssertionError(
                f"opencode_cli sends NO sampling params, yet config {cfg['id']!r} lists params={sorted(params)}"
            )
        if "temperature" in cfg or "max_tokens" in cfg:
            raise AssertionError(f"opencode_cli config {cfg['id']!r} must omit temperature and max_tokens")
        assert cfg.get("_sampling") == "provider default"
        assert "provider default" in str(cfg.get("description") or "").lower()
    else:
        raise AssertionError(f"unexpected v3 transport {transport_kind!r}")


def test_v3_decider_configs_exist_valid_and_all_params_sent():
    files = sorted(p.name for p in V3_DECIDERS_DIR.glob("*.json"))
    assert files == sorted(EXPECTED_DECIDERS)
    for fname in EXPECTED_DECIDERS:
        raw = json.loads((V3_DECIDERS_DIR / fname).read_text(encoding="utf-8"))
        cfg = load_config(V3_DECIDERS_DIR / fname)
        assert_transport_sends_all_params(raw)
        assert_transport_sends_all_params(cfg)


def test_unsent_param_on_opencode_cli_is_rejected():
    bad_temp = json.loads((V3_DECIDERS_DIR / "opencode-glm-5.3-flash.json").read_text(encoding="utf-8"))
    bad_temp["params"] = {"temperature": 0}
    with pytest.raises(AssertionError, match="sends NO sampling params"):
        assert_transport_sends_all_params(bad_temp)

    bad_max = json.loads((V3_DECIDERS_DIR / "opencode-minimax-m3.json").read_text(encoding="utf-8"))
    bad_max["params"] = {"max_tokens": 2048}
    with pytest.raises(AssertionError, match="sends NO sampling params"):
        assert_transport_sends_all_params(bad_max)


def test_all_v3_runners_and_spec_point_at_configs_v3():
    if str(REPO_ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import run_v3_addons
    import run_v3_build2
    import run_v3_table
    import v3_dev_audit

    for mod in (v3_dev_audit, run_v3_table, run_v3_build2, run_v3_addons):
        for did, (rel_path, _par) in mod.DECIDER_CONFIGS.items():
            assert rel_path.startswith("configs/v3/deciders/"), f"{mod.__name__}[{did}] -> {rel_path}"
            assert (REPO_ROOT / rel_path).is_file(), f"missing {rel_path}"

    spec = json.loads((REPO_ROOT / "protocol" / "v3.spec.json").read_text(encoding="utf-8"))
    step1_files = spec["steps"]["1"]["files"]
    assert all(not f.startswith("configs/v2/deciders/") for f in step1_files)
    for fname in EXPECTED_DECIDERS:
        assert f"configs/v3/deciders/{fname}" in step1_files


ANTHROPIC_UNSUPPORTED_SCHEMA_KEYWORDS = frozenset({
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
    "patternProperties",
    "dependentRequired",
    "dependentSchemas",
    "unevaluatedProperties",
})


def assert_anthropic_compatible_schema(node: object, *, path: str = "$") -> None:
    """Fail if a JSON schema carries keywords rejected by Anthropic's structured-output API."""
    if isinstance(node, list):
        for idx, item in enumerate(node):
            assert_anthropic_compatible_schema(item, path=f"{path}[{idx}]")
        return
    if not isinstance(node, dict):
        return
    bad = sorted(k for k in ANTHROPIC_UNSUPPORTED_SCHEMA_KEYWORDS if k in node)
    assert not bad, f"Anthropic-incompatible keyword(s) at {path}: {bad}"
    if node.get("type") == "object":
        assert node.get("additionalProperties") is False, (
            f"Anthropic object schema at {path} must set additionalProperties=False"
        )
    for k, v in node.items():
        if isinstance(v, (dict, list)):
            assert_anthropic_compatible_schema(v, path=f"{path}.{k}")


def test_m6_v3_schemas_compatible_with_anthropic_transport():
    from memory_bench.tracks.chat_agent.prompts_v3 import (
        CONFIDENCE_ACTION_SCHEMA,
        QA_DATE_SCHEMA,
        QA_MC_SCHEMA,
        parse_confidence_reply,
        qa_schema_for,
    )
    from memory_bench.tracks.chat_agent.schema import CHAT_ACTION_SCHEMA

    haiku_cfg = load_config(V3_DECIDERS_DIR / "haiku-5-5.json")
    t = AnthropicCommandTransport(haiku_cfg)
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}]

    schemas = [
        CHAT_ACTION_SCHEMA,
        CONFIDENCE_ACTION_SCHEMA,
        QA_MC_SCHEMA,
        QA_DATE_SCHEMA,
        qa_schema_for({"answer_type": "multiple_choice"}),
        qa_schema_for({"answer_type": "iso_date"}),
    ]
    for schema in schemas:
        body = t.body(msgs, response_schema=schema)
        sent = body["output_config"]["format"]["schema"]
        assert_anthropic_compatible_schema(sent)

    # M6 regression: CONFIDENCE_ACTION_SCHEMA omits minimum/maximum, while parser still enforces 0..100.
    bad_schema = {
        "type": "object",
        "properties": {"confidence": {"type": "integer", "minimum": 0, "maximum": 100}},
        "additionalProperties": False,
    }
    with pytest.raises(AssertionError, match="minimum"):
        assert_anthropic_compatible_schema(t.body(msgs, response_schema=bad_schema)["output_config"]["format"]["schema"])

    assert parse_confidence_reply('{"action": "EXECUTE_OR_ANSWER", "reason": "ok", "confidence": 0}')["confidence"] == 0
    assert parse_confidence_reply('{"action": "EXECUTE_OR_ANSWER", "reason": "ok", "confidence": 100}')["confidence"] == 100
    assert parse_confidence_reply('{"action": "EXECUTE_OR_ANSWER", "reason": "ok", "confidence": -1}') is None
    assert parse_confidence_reply('{"action": "EXECUTE_OR_ANSWER", "reason": "ok", "confidence": 101}') is None

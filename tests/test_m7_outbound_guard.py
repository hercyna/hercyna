"""M7 regression tests: autouse guard blocks every real outbound path unless explicitly marked."""

from __future__ import annotations

import importlib
import urllib.request
from pathlib import Path

import pytest

from conftest import (
    _ORIG_OPENCODE_ZEN_STDIN_RUNNER,
    _ORIG_TRANSPORTS_SUBPROCESS_RUNNER,
    _ORIG_TRANSPORTS_URLLIB_OPENER,
    _ORIG_URLOPEN,
    _ORIG_ZEN_URLLIB_OPENER,
    OutboundBlockedError,
)
from memory_bench.deciders import transports
from memory_bench.deciders.model import load_config
from memory_bench.deciders.transports import (
    AnthropicCommandTransport,
    OpenAICompatTransport,
    OpenCodeCliTransport,
)
from memory_bench.engine import opencode_meter, opencode_runner
from memory_bench.engine.opencode_meter import MeteredAnthropicTransport, MeteredOpenCodeTransport
from memory_bench.gateway.proxy import ProductProxy

engine_run = importlib.import_module("memory_bench.engine.run")

REPO_ROOT = Path(__file__).resolve().parent.parent
V3_DECIDERS = REPO_ROOT / "configs" / "v3" / "deciders"
MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}]


def test_m7_every_real_outbound_path_raises_without_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Every real outbound transport, opener, OpenCode runner, and key command raises at once."""
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    monkeypatch.setenv("HOME", str(tmp_path))

    haiku_cfg = load_config(V3_DECIDERS / "haiku-5-5.json")
    oc_cfg = load_config(V3_DECIDERS / "opencode-deepseek-v4.1-flash.json")

    # 1. Anthropic transport (frozen + Step 5 metered wrapper)
    with pytest.raises(OutboundBlockedError):
        AnthropicCommandTransport(haiku_cfg).send(MSGS, repeat=0)
    with pytest.raises(OutboundBlockedError):
        MeteredAnthropicTransport(haiku_cfg).send(MSGS, repeat=0)

    # 2. OpenCode CLI runner (frozen + Step 5 metered wrapper + stdin runner)
    with pytest.raises(OutboundBlockedError):
        OpenCodeCliTransport(oc_cfg).send(MSGS, repeat=0)
    with pytest.raises(OutboundBlockedError):
        MeteredOpenCodeTransport(oc_cfg).send(MSGS, repeat=0)
    with pytest.raises(OutboundBlockedError):
        opencode_runner.opencode_zen_stdin_runner(
            ["opencode", "run", "--model", "opencode/deepseek-v4.1-flash", "hi"], None, 5.0
        )

    # 3. urllib_opener (direct + OpenAICompatTransport + urllib.request.urlopen)
    with pytest.raises(OutboundBlockedError):
        transports.urllib_opener("https://blocked.invalid/v1/chat/completions", b"{}", {}, 5.0)
    with pytest.raises(OutboundBlockedError):
        OpenAICompatTransport(
            {"id": "x", "transport": "openai_compat", "model": "m", "base_url": "https://blocked.invalid/v1", "retries": 0}
        ).send(MSGS, repeat=0)
    with pytest.raises(OutboundBlockedError):
        urllib.request.urlopen("https://blocked.invalid/v1/chat/completions", timeout=1.0)

    # 4. zen_urllib_opener (opencode_meter + engine.run reference)
    with pytest.raises(OutboundBlockedError):
        opencode_meter.zen_urllib_opener("https://blocked.invalid/zen/v1/chat/completions", b"{}", {}, 5.0)
    with pytest.raises(OutboundBlockedError):
        engine_run.zen_urllib_opener("https://blocked.invalid/zen/v1/chat/completions", b"{}", {}, 5.0)

    # 5. Key command (OpenAICompatTransport._headers + ProductProxy._headers)
    key_ref = {"command": ["security", "find-generic-password", "-s", "unused", "-w"]}
    tx_with_key = OpenAICompatTransport(
        {
            "id": "k",
            "transport": "openai_compat",
            "model": "m",
            "base_url": "https://blocked.invalid/v1",
            "key": key_ref,
            "retries": 0,
        },
        opener=lambda *a, **k: (200, b'{"choices":[{"message":{"content":"{}"}}]}'),
    )
    with pytest.raises(OutboundBlockedError):
        tx_with_key._headers()
    with pytest.raises(OutboundBlockedError):
        tx_with_key.send(MSGS, repeat=0)

    proxy_cfg = {
        "id": "ms-key",
        "chat": {
            "base_url": "https://blocked.invalid/v1",
            "model": "m",
            "key": key_ref,
            "price": {"input_per_m": 0.1, "output_per_m": 0.1},
        },
        "embeddings": {
            "base_url": "https://blocked.invalid/v1",
            "model": "e",
            "price": {"input_per_m": 0.01, "output_per_m": 0.0},
        },
    }
    proxy = ProductProxy(proxy_cfg, run_dir=tmp_path / "run", cache_path=tmp_path / "cache.sqlite")
    try:
        with pytest.raises(OutboundBlockedError):
            proxy._headers(proxy.upstreams["chat"])
    finally:
        proxy.stop()


@pytest.mark.allow_live_network
def test_m7_allow_live_network_marker_bypasses_guard():
    """Tests with @pytest.mark.allow_live_network opt out of the autouse guard (no live call made)."""
    assert transports.subprocess_runner is _ORIG_TRANSPORTS_SUBPROCESS_RUNNER
    assert transports.urllib_opener is _ORIG_TRANSPORTS_URLLIB_OPENER
    assert opencode_meter.zen_urllib_opener is _ORIG_ZEN_URLLIB_OPENER
    assert opencode_runner.opencode_zen_stdin_runner is _ORIG_OPENCODE_ZEN_STDIN_RUNNER
    assert urllib.request.urlopen is _ORIG_URLOPEN

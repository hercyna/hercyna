"""Default session setup for tests: accept CLI terms and block accidental real outbound calls."""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import subprocess
import sys
import urllib.parse
import urllib.request
from typing import Any

import pytest

from memory_bench.deciders import transports
from memory_bench.engine import opencode_meter, opencode_runner

engine_run = importlib.import_module("memory_bench.engine.run")


class OutboundBlockedError(RuntimeError):
    """Raised when a test attempts a real outbound network/CLI/key call without opt-in marker."""


_ORIG_SUBPROCESS_RUN = subprocess.run
_ORIG_URLOPEN = urllib.request.urlopen
_ORIG_TRANSPORTS_SUBPROCESS_RUNNER = transports.subprocess_runner
_ORIG_TRANSPORTS_URLLIB_OPENER = transports.urllib_opener
_ORIG_OPENCODE_ZEN_STDIN_RUNNER = opencode_runner.opencode_zen_stdin_runner
_ORIG_ZEN_URLLIB_OPENER = opencode_meter.zen_urllib_opener

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "allow_live_network: allow real outbound transports, HTTP openers, and key commands",
    )


class _GuardedSubprocessModule:
    """Per-module subprocess proxy whose `.run` raises unless explicitly patched by a test."""

    def __init__(self, real_mod: Any, blocked_run: Any) -> None:
        self._real = real_mod
        self.run = blocked_run

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def _is_loopback_url(url_or_req: Any) -> bool:
    raw = getattr(url_or_req, "full_url", url_or_req)
    if not isinstance(raw, str):
        return False
    parsed = urllib.parse.urlparse(raw)
    return (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


def _is_test_tmp_python_script(argv: Any, tmp_path: Any) -> bool:
    """True only for local test-double scripts inside this test's `tmp_path` invoked via `sys.executable`."""
    if not isinstance(tmp_path, Path) or not isinstance(argv, (list, tuple)) or len(argv) < 2:
        return False
    try:
        if Path(str(argv[0])).resolve() != Path(sys.executable).resolve():
            return False
        tmp_resolved = tmp_path.resolve()
        for arg in argv[1:4]:
            s = str(arg)
            if s.startswith("-"):
                continue
            p = Path(s).resolve()
            return p.is_file() and (p == tmp_resolved or tmp_resolved in p.parents)
    except OSError:
        return False
    return False


@pytest.fixture(autouse=True, scope="session")
def _default_accept_terms_for_tests():
    had = "HERCYNA_ACCEPT_TERMS" in os.environ
    prev = os.environ.get("HERCYNA_ACCEPT_TERMS")
    if not had:
        os.environ["HERCYNA_ACCEPT_TERMS"] = "1"
    yield
    if not had:
        os.environ.pop("HERCYNA_ACCEPT_TERMS", None)
    elif prev is not None:
        os.environ["HERCYNA_ACCEPT_TERMS"] = prev


@pytest.fixture(autouse=True)
def _block_real_outbound_paths(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """Block all real outbound transport, HTTP opener, OpenCode CLI, and key-command paths."""
    if request.node.get_closest_marker("allow_live_network") is not None:
        yield
        return

    msg_suffix = " (mark test with @pytest.mark.allow_live_network to allow real outbound calls)"

    def _test_tmp_path() -> Any:
        return request.node.funcargs.get("tmp_path") if hasattr(request.node, "funcargs") else None

    def _blocked_tx_run(*args: Any, **kwargs: Any) -> Any:
        argv = args[0] if args else kwargs.get("args")
        if _is_test_tmp_python_script(argv, _test_tmp_path()):
            return _ORIG_SUBPROCESS_RUN(*args, **kwargs)
        raise OutboundBlockedError(f"blocked real subprocess call via transports: {argv!r}{msg_suffix}")

    def _blocked_oc_run(*args: Any, **kwargs: Any) -> Any:
        argv = args[0] if args else kwargs.get("args")
        raise OutboundBlockedError(f"blocked real subprocess call via opencode_runner: {argv!r}{msg_suffix}")

    tx_subproc = _GuardedSubprocessModule(subprocess, _blocked_tx_run)
    oc_subproc = _GuardedSubprocessModule(subprocess, _blocked_oc_run)
    monkeypatch.setattr(transports, "subprocess", tx_subproc)
    monkeypatch.setattr(opencode_runner, "subprocess", oc_subproc)

    def _guarded_subprocess_runner(
        argv: Any, stdin: str | None, timeout: float, env: dict[str, str] | None = None
    ) -> tuple[int, str, str]:
        if tx_subproc.run is not _blocked_tx_run or _is_test_tmp_python_script(argv, _test_tmp_path()):
            return _ORIG_TRANSPORTS_SUBPROCESS_RUNNER(argv, stdin, timeout, env=env)
        raise OutboundBlockedError(f"blocked real subprocess_runner call: {list(argv)!r}{msg_suffix}")

    def _guarded_opencode_zen_stdin_runner(
        argv: list[str], stdin: str | None, timeout: float, env: Any = None
    ) -> tuple[int, str, str]:
        if oc_subproc.run is not _blocked_oc_run:
            return _ORIG_OPENCODE_ZEN_STDIN_RUNNER(argv, stdin, timeout, env=env)
        raise OutboundBlockedError(f"blocked real opencode_zen_stdin_runner call: {list(argv)!r}{msg_suffix}")

    def _guarded_urllib_opener(
        url: str, data: bytes, headers: dict[str, str], timeout: float
    ) -> tuple[int, bytes]:
        if _is_loopback_url(url):
            return _ORIG_TRANSPORTS_URLLIB_OPENER(url, data, headers, timeout)
        raise OutboundBlockedError(f"blocked real outbound urllib_opener call to {url!r}{msg_suffix}")

    def _guarded_urlopen(url: Any, *args: Any, **kwargs: Any) -> Any:
        if _is_loopback_url(url):
            return _ORIG_URLOPEN(url, *args, **kwargs)
        target = getattr(url, "full_url", url)
        raise OutboundBlockedError(f"blocked real outbound urlopen call to {target!r}{msg_suffix}")

    def _blocked_zen_opener(
        url: str, data: bytes, headers: dict[str, str], timeout: float
    ) -> tuple[int, bytes]:
        raise OutboundBlockedError(f"blocked real zen_urllib_opener call to {url!r}{msg_suffix}")

    monkeypatch.setattr(transports, "subprocess_runner", _guarded_subprocess_runner)
    monkeypatch.setattr(opencode_meter, "subprocess_runner", _guarded_subprocess_runner)
    monkeypatch.setattr(opencode_runner, "opencode_zen_stdin_runner", _guarded_opencode_zen_stdin_runner)
    monkeypatch.setattr(transports, "urllib_opener", _guarded_urllib_opener)
    monkeypatch.setattr(urllib.request, "urlopen", _guarded_urlopen)
    monkeypatch.setattr(opencode_meter, "zen_urllib_opener", _blocked_zen_opener)
    monkeypatch.setattr(opencode_meter, "urllib_opener", _blocked_zen_opener)
    monkeypatch.setattr(engine_run, "zen_urllib_opener", _blocked_zen_opener)
    yield

"""Study 3 (protocol v3) memory-side proxy wrapper with billing/quota halt detection (M4).

Never modifies frozen `gateway/proxy.py` or `gateway/meter.py`.
Detects `provider.quota` / `Insufficient balance` / HTTP 402 upstream replies BEFORE any memory adapter
can swallow or downgrade them, sets `billing_halted` and `billing_halted_scopes`, and exposes
`BillingHalted` + `is_billing_error_exception` for `views.py` and Study 3 runners.
"""

from __future__ import annotations

import threading
from typing import Any, Callable

from ..gateway.proxy import ProductProxy

BILLING_HTTP_STATUSES: tuple[int, ...] = (401, 402, 403)

BILLING_MARKERS: tuple[str, ...] = (
    "provider.quota",
    "insufficient balance",
    "payment required",
)


class BillingHalted(RuntimeError):
    """A provider billing or quota error occurred. Never record as an ingest failure or store a view."""


def is_billing_error_reply(status: int, body: bytes | str) -> bool:
    """Return True if an upstream HTTP reply (401/402/403 or quota/billing wording) indicates billing/quota halt."""
    if int(status) in BILLING_HTTP_STATUSES:
        return True
    if isinstance(body, (bytes, bytearray)):
        text = body.decode("utf-8", "replace").lower()
    else:
        text = str(body).lower()
    return any(m in text for m in BILLING_MARKERS)


def is_billing_error_exception(exc: BaseException) -> bool:
    """Return True if a raised exception represents a billing/quota halt on memory or decider side."""
    if isinstance(exc, BillingHalted):
        return True
    msg = str(exc).lower()
    return any(m in msg for m in (*BILLING_MARKERS, "http 402", "error code: 402", "status 402"))


def make_billing_guard_opener(
    base_opener: Callable[[str, bytes, dict[str, str], float], tuple[int, bytes]],
) -> Callable[[str, bytes, dict[str, str], float], tuple[int, bytes]]:
    """Wrap an HTTP opener to flag `billing_halted` without dropping the proxy HTTP socket."""
    lock = threading.Lock()

    def _guarded(url: str, data: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
        with lock:
            if _guarded.billing_halted:  # type: ignore[attr-defined]
                return 402, b'{"error":{"type":"provider.quota","message":"billing halted"}}'
        status, body = base_opener(url, data, headers, timeout)
        if is_billing_error_reply(status, body):
            snip = body.decode("utf-8", "replace")[:260] if isinstance(body, (bytes, bytearray)) else str(body)[:260]
            with lock:
                _guarded.billing_halted = True  # type: ignore[attr-defined]
                _guarded.billing_detail = f"billing/quota exhausted (HTTP {status}): {snip}"  # type: ignore[attr-defined]
        return status, body

    _guarded.billing_halted = False  # type: ignore[attr-defined]
    _guarded.billing_detail = None  # type: ignore[attr-defined]
    return _guarded


class V3ProductProxy(ProductProxy):
    """ProductProxy subclass that halts cleanly on provider.quota / Insufficient balance and counts refusals."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.ingest_pass_tag: int | None = kwargs.pop("ingest_pass_tag", None)
        super().__init__(*args, **kwargs)
        self.refused_calls: int = 0
        self.billing_halted: bool = False
        self.billing_halted_scopes: set[tuple[str, str, str]] = set()
        self.billing_detail: str | None = None

    def _forward(self, scope: Any, route: str, raw: bytes) -> tuple[int, bytes]:
        with self.lock:
            if self.billing_halted:
                self.billing_halted_scopes.add((scope.adapter, scope.config_label, scope.case_id))
                detail = self.billing_detail or "billing/quota halted"
                return 402, f'{{"error":{{"type":"provider.quota","message":{detail!r}}}}}'.encode("utf-8")

        status, reply = super()._forward(scope, route, raw)
        if status == 400 and b"bench_cap_reached" in reply:
            with self.lock:
                self.refused_calls += 1
        elif is_billing_error_reply(status, reply):
            snip = reply.decode("utf-8", "replace")[:260] if isinstance(reply, (bytes, bytearray)) else str(reply)[:260]
            with self.lock:
                self.billing_halted = True
                self.billing_halted_scopes.add((scope.adapter, scope.config_label, scope.case_id))
                self.billing_detail = f"HTTP {status} on {scope.adapter}/{scope.case_id} ({route}): {snip}"
        return status, reply

    def _log(self, line: dict[str, Any]) -> None:
        if self.ingest_pass_tag is not None:
            line = {**line, "ingest_pass": int(self.ingest_pass_tag)}
        super()._log(line)

    def call_summary(self) -> dict[str, int]:
        with self.lock:
            live = sum(
                1 for x in self.lines if not x.get("cached") and int(x.get("status", 0)) in range(200, 300)
            )
            cached = sum(1 for x in self.lines if x.get("cached"))
            return {
                "live": live,
                "cached": cached,
                "logged_total": len(self.lines),
                "refused": int(self.refused_calls),
                "billing_halted": int(self.billing_halted),
            }


__all__ = [
    "BILLING_HTTP_STATUSES",
    "BILLING_MARKERS",
    "BillingHalted",
    "V3ProductProxy",
    "is_billing_error_exception",
    "is_billing_error_reply",
    "make_billing_guard_opener",
]
